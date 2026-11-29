/**
 * SMS scheduler — پترن‌های زمانی ارسال پیامک (SMS panel, 2026-11-28).
 *
 * Reads the sms_schedules table every 30 seconds and fires each ENABLED pattern
 * at its configured Asia/Tehran times (HH:MM list) on its configured weekdays.
 * Recipients = admin mobile (sms_admin_phone setting) + all active customers
 * + a manual 09xxxxxxxxx list. Message placeholders:
 *   {shop} {date} (Gregorian) {date_jalali} (Persian calendar) {time}
 *
 * Dedupe: one batch log row per (schedule × date × time) in sms_logs, written
 * synchronously BEFORE the async sends, so a slow send can never double-fire
 * and a server restart within the same minute cannot re-send a slot.
 *
 * Sending itself goes through utils/sms.js (Kavenegar). While the SMS service
 * is disabled (no API key / master switch off) fires are logged as «skipped»
 * — the schedule still runs, nothing leaves the server.
 */
import db from '../db/index.js';
import { getSetting } from './helpers.js';
import { sendText } from './sms.js';

const TZ = 'Asia/Tehran';
let timer = null;
let firing = false;

// ---- Tehran clock (built-in ICU, no dependency needed) ----
const dayFmt = new Intl.DateTimeFormat('en-US', { timeZone: TZ, weekday: 'short' });
const hmFmt = new Intl.DateTimeFormat('en-GB', { timeZone: TZ, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
const dateFmt = new Intl.DateTimeFormat('en-CA', { timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit' });
const jDateFmt = new Intl.DateTimeFormat('fa-IR-u-nu-latn', { timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit' });

/** Current Tehran wall clock: { weekday 0=Sun..6=Sat, hhmm "HH:MM", date "YYYY-MM-DD", dateJalali } */
export function tehranNow(date = new Date()) {
    const weekday = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'].indexOf(dayFmt.format(date));
    const [h, m] = hmFmt.format(date).split(':');
    return {
        weekday,
        hhmm: `${String(Number(h)).padStart(2, '0')}:${m}`,
        date: dateFmt.format(date),
        dateJalali: jDateFmt.format(date)
    };
}

function fillTpl(tpl, vars) {
    return String(tpl || '').replace(/\{(\w+)\}/g, (m, k) => (vars[k] !== undefined ? String(vars[k]) : m));
}

/** Resolve the final recipient list: groups + manual numbers, normalised + de-duplicated. */
export function resolveRecipients(groups, manual) {
    const out = new Set();
    for (const g of (Array.isArray(groups) ? groups : [])) {
        if (g === 'admin') {
            const a = String(getSetting('sms_admin_phone', '')).replace(/[^0-9]/g, '');
            if (/^09\d{9}$/.test(a)) out.add(a);
        } else if (g === 'customers') {
            let rows = [];
            try {
                rows = db.prepare(`SELECT DISTINCT phone AS p FROM users WHERE role = 'customer' AND status = 'active' AND phone IS NOT NULL AND phone != ''`).all();
            } catch (e) { /* table may be empty/migrating */ }
            for (const r of rows) {
                const p = String(r.p || '').replace(/[^0-9]/g, '');
                if (/^09\d{9}$/.test(p)) out.add(p);
            }
        }
    }
    for (const p of (Array.isArray(manual) ? manual : [])) {
        const c = String(p || '').replace(/[^0-9]/g, '');
        if (/^09\d{9}$/.test(c)) out.add(c);
    }
    return [...out];
}

/**
 * Fire one pattern once. Returns a summary: { fired, total, ok, failed, skipped }.
 * trigger = 'schedule' (deduped by date+time) or 'manual' (run-now button, always sends).
 */
export async function fireSchedule(s, now = tehranNow(), trigger = 'schedule', slotTime = null) {
    const res = { fired: false, total: 0, ok: 0, failed: 0, skipped: 0 };
    const time = trigger === 'manual' ? now.hhmm : slotTime;
    if (trigger !== 'manual') {
        const dup = db.prepare(`SELECT id FROM sms_logs WHERE event = 'schedule' AND schedule_id = ? AND send_date = ? AND send_time = ?`)
            .get(s.id, now.date, time);
        if (dup) return res; // already fired for this slot
    }
    res.fired = true;
    let recipients = [];
    let groups = [];
    try { groups = JSON.parse(s.recipient_groups || '[]'); } catch (e) { }
    try { recipients = JSON.parse(s.recipients || '[]'); } catch (e) { }
    const list = resolveRecipients(groups, recipients);
    res.total = list.length;
    const msg = fillTpl(s.message, { shop: getSetting('site_name', 'فروشگاه'), date: now.date, date_jalali: now.dateJalali, time });
    // Batch row written synchronously — this is the dedupe anchor AND the panel's history entry
    const batchIns = db.prepare(`INSERT INTO sms_logs (phone, event, kind, status, response, schedule_id, message, send_date, send_time)
                                 VALUES (?, 'schedule', 'batch', 'queued', ?, ?, ?, ?, ?)`)
        .run(list.length ? `_batch_${list.length}` : '-', `پترن «${s.title}» — ${list.length} گیرنده`, s.id, msg.slice(0, 480), now.date, time);
    const batchId = batchIns.lastInsertRowid;
    if (!list.length) {
        db.prepare(`UPDATE sms_logs SET status = 'skipped', response = ? WHERE id = ?`)
            .run(`پترن «${s.title}» اجرا شد اما گیرنده‌ای نداشت (گروه یا شماره‌ای انتخاب نشده)`, batchId);
    } else {
        for (const phone of list) {
            try {
                const r = await sendText(phone, msg, 'schedule'); // each send gets its own delivery log row
                if (r.ok) res.ok++;
                else if (r.skipped) res.skipped++;
                else res.failed++;
            } catch (e) { res.failed++; }
        }
        const state = res.skipped && !res.ok && !res.failed ? 'skipped'
            : res.failed && !res.ok ? 'failed'
                : res.failed ? 'partial' : 'sent';
        const summary = `پترن «${s.title}» — ${list.length} گیرنده | موفق: ${res.ok} ناموفق: ${res.failed} بلاک‌شده (سرویس خاموش): ${res.skipped}`;
        db.prepare(`UPDATE sms_logs SET status = ?, response = ? WHERE id = ?`).run(state, summary, batchId);
    }
    try { db.prepare(`UPDATE sms_schedules SET last_fired_at = datetime('now') WHERE id = ?`).run(s.id); } catch (e) { }
    return res;
}

function tick() {
    if (firing) return;
    firing = true;
    (async () => {
        try {
            const rows = db.prepare(`SELECT * FROM sms_schedules WHERE is_active = 1`).all();
            const now = tehranNow();
            for (const s of rows) {
                let times = [], weekdays = [];
                try { times = JSON.parse(s.times || '[]'); } catch (e) { }
                try { weekdays = JSON.parse(s.weekdays || '[]'); } catch (e) { }
                if (!weekdays.includes(now.weekday)) continue;
                if (!times.includes(now.hhmm)) continue;
                try {
                    const r = await fireSchedule(s, now, 'schedule', now.hhmm);
                    if (r.fired) console.log(`[sms-scheduler] pattern #${s.id} «${s.title}» fired at ${now.hhmm} (${r.ok} sent / ${r.failed} failed / ${r.skipped} skipped)`);
                } catch (e) { console.error('[sms-scheduler] fire error:', e && e.message); }
            }
        } catch (e) {
            console.error('[sms-scheduler] tick error:', e && e.message);
        } finally {
            firing = false;
        }
    })();
}

/** Start the 30s dispatcher (idempotent). */
export function startSmsScheduler() {
    if (timer) return;
    timer = setInterval(tick, 30000);
    setTimeout(tick, 4000); // first pass shortly after boot
    console.log('[sms-scheduler] started — checking sms_schedules every 30s (Asia/Tehran)');
}

/** Manual «run now» from the panel: no dedupe, always attempts a real send. */
export function sendScheduleNow(id) {
    const s = db.prepare(`SELECT * FROM sms_schedules WHERE id = ?`).get(id);
    if (!s) return null;
    return fireSchedule(s, tehranNow(), 'manual');
}
