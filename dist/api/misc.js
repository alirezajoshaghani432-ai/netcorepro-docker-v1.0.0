import { Hono } from 'hono';
import { z } from 'zod';
import fs from 'node:fs';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
const __PROJ_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
import db from '../db/index.js';
import { adminRequired } from '../middleware/auth.js';
import { getAllSettings, setSetting, logActivity, friendlyDbError } from '../utils/helpers.js';
import { sendText, sendTemplate, accountInfo, smsEnabled, SMS_MASK } from '../utils/sms.js';
import { sendScheduleNow, tehranNow } from '../utils/sms-scheduler.js';
import { generateVariantsFor } from '../utils/imggen.js';
import { saveUploadedImageHybrid, readUploadedImageFromDb } from '../utils/torob.js';
const misc = new Hono();
// Newsletter subscribe
misc.post('/newsletter/subscribe', async (c) => {
    const body = await c.req.json().catch(() => ({}));
    // Normalize (trim + lowercase) BEFORE validating so whitespace/case variants of the
    // same address don't create duplicate subscribers and padded input is still accepted.
    const schema = z.object({ email: z.string().trim().toLowerCase().pipe(z.string().max(190, 'ایمیل بیش از حد طولانی است').email('ایمیل معتبر نیست')) }); // Round 13: 190 = column size
    const parsed = schema.safeParse(body);
    if (!parsed.success)
        return c.json({ success: false, message: parsed.error.issues[0].message, code: 400 }, 400);
    const email = parsed.data.email;
    try {
        // Re-subscribe if previously unsubscribed; insert if new.
        db.prepare(`INSERT INTO newsletter_subscribers (email, status) VALUES (?, 'active')
                    ON CONFLICT(email) DO UPDATE SET status = 'active'`).run(email);
        logActivity({ action: 'create', entity_type: 'newsletter', details: { email }, ip_address: c.req.header('x-forwarded-for') || 'local' });
        return c.json({ success: true, message: 'ایمیل شما در خبرنامه ثبت شد', code: 200 });
    }
    catch (e) {
        return c.json({ success: false, message: 'خطا در ثبت', code: 500 }, 500);
    }
});
// Newsletter unsubscribe (public, by email). Idempotent: unknown email still returns success
// to avoid leaking which addresses are subscribed.
misc.post('/newsletter/unsubscribe', async (c) => {
    const body = await c.req.json().catch(() => ({}));
    // Normalize (trim + lowercase) BEFORE validating to match how subscriptions are stored.
    const schema = z.object({ email: z.string().trim().toLowerCase().pipe(z.string().max(190, 'ایمیل بیش از حد طولانی است').email('ایمیل معتبر نیست')) }); // Round 13: 190 = column size
    const parsed = schema.safeParse(body);
    if (!parsed.success)
        return c.json({ success: false, message: parsed.error.issues[0].message, code: 400 }, 400);
    const email = parsed.data.email;
    try {
        db.prepare(`UPDATE newsletter_subscribers SET status = 'unsubscribed' WHERE email = ?`).run(email);
        logActivity({ action: 'update', entity_type: 'newsletter', details: { email, status: 'unsubscribed' }, ip_address: c.req.header('x-forwarded-for') || 'local' });
        return c.json({ success: true, message: 'اشتراک شما در خبرنامه لغو شد', code: 200 });
    }
    catch (e) {
        return c.json({ success: false, message: 'خطا در لغو اشتراک', code: 500 }, 500);
    }
});
// Contact message
misc.post('/messages', async (c) => {
    const body = await c.req.json().catch(() => ({}));
    const schema = z.object({
        // Round 8: limits = DB column sizes (longer input used to crash with a MySQL error)
        name: z.string().min(2, 'نام معتبر نیست').max(190, 'نام بیش از حد طولانی است'),
        email: z.string().max(190, 'ایمیل بیش از حد طولانی است').email('ایمیل معتبر نیست').optional().or(z.literal('')),
        phone: z.string().max(32, 'شماره تماس معتبر نیست').optional(),
        subject: z.string().max(255, 'موضوع بیش از حد طولانی است').optional(),
        body: z.string().min(5, 'متن پیام معتبر نیست').max(5000, 'متن پیام بیش از حد طولانی است (حداکثر ۵۰۰۰ کاراکتر)')
    });
    const parsed = schema.safeParse(body);
    if (!parsed.success)
        return c.json({ success: false, message: parsed.error.issues[0].message, code: 400 }, 400);
    const d = parsed.data;
    const r = db.prepare(`INSERT INTO messages (name, email, phone, subject, body) VALUES (?, ?, ?, ?, ?)`).run(d.name, d.email || null, d.phone || null, d.subject || null, d.body);
    logActivity({ action: 'create', entity_type: 'message', entity_id: r.lastInsertRowid, ip_address: c.req.header('x-forwarded-for') || 'local' });
    return c.json({ success: true, message: 'پیام شما با موفقیت ارسال شد', code: 200 });
});
// === Admin: Newsletter ===
misc.get('/admin/newsletter', adminRequired, (c) => {
    const items = db.prepare(`SELECT * FROM newsletter_subscribers ORDER BY created_at DESC`).all();
    return c.json({ success: true, data: items, code: 200 });
});
misc.delete('/admin/newsletter/:id', adminRequired, (c) => {
    const user = c.get('user');
    const id = parseInt(c.req.param('id') || '0');
    db.prepare(`DELETE FROM newsletter_subscribers WHERE id = ?`).run(id);
    logActivity({ user_id: user.id, user_name: user.full_name, action: 'delete', entity_type: 'newsletter', entity_id: id });
    return c.json({ success: true, message: 'حذف شد', code: 200 });
});
// === Admin: Messages ===
misc.get('/admin/messages', adminRequired, (c) => {
    const items = db.prepare(`SELECT * FROM messages ORDER BY created_at DESC`).all();
    return c.json({ success: true, data: items, code: 200 });
});
misc.put('/admin/messages/:id/read', adminRequired, (c) => {
    const id = parseInt(c.req.param('id') || '0');
    db.prepare(`UPDATE messages SET status = 'read' WHERE id = ?`).run(id);
    return c.json({ success: true, message: 'علامت‌گذاری شد', code: 200 });
});
misc.delete('/admin/messages/:id', adminRequired, (c) => {
    const user = c.get('user');
    const id = parseInt(c.req.param('id') || '0');
    db.prepare(`DELETE FROM messages WHERE id = ?`).run(id);
    logActivity({ user_id: user.id, user_name: user.full_name, action: 'delete', entity_type: 'message', entity_id: id });
    return c.json({ success: true, message: 'حذف شد', code: 200 });
});
// === Admin: Settings ===
misc.get('/admin/settings', adminRequired, (c) => {
    const all = getAllSettings();
    // never send the stored API key back to the browser
    if (all.sms_api_key) all.sms_api_key = SMS_MASK;
    return c.json({ success: true, data: all, code: 200 });
});
misc.put('/admin/settings', adminRequired, async (c) => {
    const user = c.get('user');
    const body = await c.req.json().catch(() => ({}));
    if (!body || typeof body !== 'object')
        return c.json({ success: false, message: 'داده نامعتبر', code: 400 }, 400);
    Object.entries(body).forEach(([k, v]) => {
        // the masked placeholder means "unchanged"
        if (k === 'sms_api_key' && String(v ?? '').trim() === SMS_MASK) return;
        setSetting(k, String(v ?? '').trim() === '' ? '' : String(v));
    });
    logActivity({ user_id: user.id, user_name: user.full_name, action: 'update', entity_type: 'settings', details: { keys: Object.keys(body) } });
    return c.json({ success: true, message: 'تنظیمات ذخیره شد', code: 200 });
});
// === Admin: SMS service (Kavenegar) ===
misc.post('/admin/sms/test', adminRequired, async (c) => {
    const body = await c.req.json().catch(() => ({}));
    const phone = String(body.phone || '').replace(/[^0-9]/g, '');
    if (!/^09\d{9}$/.test(phone))
        return c.json({ success: false, message: 'شماره موبایل معتبر نیست (مثال: 09123456789)', code: 400 }, 400);
    if (!smsEnabled())
        return c.json({ success: false, message: 'ابتدا سرویس پیامک را «فعال» و کلید API را ذخیره کنید', code: 400 }, 400);
    const r = await sendText(phone, 'پیامک آزمایشی از پنل مدیریت - اتصال سرویس پیامک برقرار است.', 'test');
    return c.json({ success: r.ok, message: r.ok ? 'پیامک آزمایشی ارسال شد' : ('ارسال ناموفق: ' + (r.message || 'خطای نامشخص')), code: r.ok ? 200 : 502 }, r.ok ? 200 : 502);
});
misc.get('/admin/sms/credit', adminRequired, async (c) => {
    const r = await accountInfo();
    if (!r.ok) return c.json({ success: false, message: 'دریافت اعتبار ناموفق: ' + (r.message || ''), code: 502 }, 502);
    const e = r.entries || {};
    return c.json({ success: true, data: { remaincredit: e.remaincredit, type: e.type, expiredate: e.expiredate }, code: 200 });
});
misc.get('/admin/sms/logs', adminRequired, (c) => {
    let limit = parseInt(c.req.query('limit') || '30', 10);
    if (!Number.isFinite(limit) || limit < 1) limit = 30;
    if (limit > 200) limit = 200;
    const items = db.prepare(`SELECT id, phone, event, kind, status, response, schedule_id, message, send_date, send_time, created_at FROM sms_logs ORDER BY id DESC LIMIT ?`).all(limit);
    return c.json({ success: true, data: items, code: 200 });
});

// =====================================================================
// 2026-11-28: SMS panel — پترن‌های زمانی ارسال پیامک (scheduled patterns)
// The owner defines reusable patterns: text + Tehran times + weekdays +
// recipients (admin / all customers / manual numbers). The 30s dispatcher
// in utils/sms-scheduler.js fires them; everything configurable from here.
// =====================================================================
const SMS_PHONE_RE = /^09\d{9}$/;
const smsScheduleSchema = z.object({
    title: z.string().trim().min(2, 'عنوان حداقل ۲ حرف باشد').max(190, 'عنوان حداکثر ۱۹۰ حرف باشد'),
    message: z.string().trim().min(2, 'متن پیام حداقل ۲ حرف باشد').max(1000, 'متن پیام حداکثر ۱۰۰۰ کاراکتر باشد'),
    times: z.array(z.string().regex(/^([01]\d|2[0-3]):[0-5]\d$/, 'ساعت باید به شکل HH:MM باشد')).min(1, 'حداقل یک ساعت ارسال تعیین کنید').max(10, 'حداکثر ۱۰ ساعت در روز'),
    weekdays: z.array(z.number().int().min(0).max(6)).min(1, 'حداقل یک روز هفته را انتخاب کنید').max(7),
    groups: z.array(z.enum(['admin', 'customers'])).max(2).default([]),
    recipients: z.array(z.string().trim()).max(200, 'حداکثر ۲۰۰ شماره دستی').default([]),
    is_active: z.union([z.boolean(), z.number().int().min(0).max(1)]).optional()
}).refine((d) => d.groups.length > 0 || d.recipients.length > 0, { message: 'حداقل یک گیرنده انتخاب کنید (مدیر، مشتریان یا شماره دستی)' });

/** Validate + normalise the manual phone list; returns { ok, list, error } */
function normalisePhones(list) {
    const out = new Set();
    for (const raw of list) {
        const p = String(raw || '').replace(/[^0-9]/g, '');
        if (!SMS_PHONE_RE.test(p)) return { ok: false, error: `شماره «${String(raw).slice(0, 20)}» معتبر نیست — شماره‌ها باید با 09 شروع شوند (مثال: 09123456789)` };
        out.add(p);
    }
    return { ok: true, list: [...out] };
}
function parseScheduleRow(r) {
    if (!r) return r;
    let times = [], weekdays = [], groups = [], recipients = [];
    try { times = JSON.parse(r.times || '[]'); } catch (e) { }
    try { weekdays = JSON.parse(r.weekdays || '[]'); } catch (e) { }
    try { groups = JSON.parse(r.recipient_groups || '[]'); } catch (e) { }
    try { recipients = JSON.parse(r.recipients || '[]'); } catch (e) { }
    return { ...r, times, weekdays, groups, recipients, recipient_groups: undefined, is_active: !!r.is_active };
}
// Persian labels for the JS weekday numbers (0=Sunday..6=Saturday)
export const SMS_WEEKDAY_FA = { 6: 'شنبه', 0: 'یکشنبه', 1: 'دوشنبه', 2: 'سه‌شنبه', 3: 'چهارشنبه', 4: 'پنج‌شنبه', 5: 'جمعه' };

misc.get('/admin/sms/schedules', adminRequired, (c) => {
    const rows = db.prepare(`SELECT * FROM sms_schedules ORDER BY created_at DESC, id DESC`).all();
    return c.json({ success: true, data: rows.map(parseScheduleRow), code: 200 });
});
misc.post('/admin/sms/schedules', adminRequired, async (c) => {
    const user = c.get('user');
    const body = await c.req.json().catch(() => ({}));
    const parsed = smsScheduleSchema.safeParse(body);
    if (!parsed.success)
        return c.json({ success: false, message: parsed.error.issues[0].message, code: 400 }, 400);
    const d = parsed.data;
    const ph = normalisePhones(d.recipients);
    if (!ph.ok) return c.json({ success: false, message: ph.error, code: 400 }, 400);
    const r = db.prepare(`INSERT INTO sms_schedules (title, message, times, weekdays, recipient_groups, recipients, is_active)
                          VALUES (?, ?, ?, ?, ?, ?, ?)`)
        .run(d.title, d.message, JSON.stringify([...new Set(d.times)].sort()), JSON.stringify([...new Set(d.weekdays)]), JSON.stringify(d.groups), JSON.stringify(ph.list), d.is_active === undefined || d.is_active === true || d.is_active === 1 ? 1 : 0);
    logActivity({ user_id: user.id, user_name: user.full_name, action: 'create', entity_type: 'sms_schedule', entity_id: r.lastInsertRowid, details: { title: d.title } });
    return c.json({ success: true, data: { id: r.lastInsertRowid }, message: 'پترن پیامک ایجاد شد', code: 200 });
});
misc.put('/admin/sms/schedules/:id', adminRequired, async (c) => {
    const user = c.get('user');
    const id = parseInt(c.req.param('id') || '0');
    const body = await c.req.json().catch(() => ({}));
    const exists = db.prepare(`SELECT id FROM sms_schedules WHERE id = ?`).get(id);
    if (!exists) return c.json({ success: false, message: 'پترن یافت نشد', code: 404 }, 404);
    const parsed = smsScheduleSchema.safeParse(body);
    if (!parsed.success)
        return c.json({ success: false, message: parsed.error.issues[0].message, code: 400 }, 400);
    const d = parsed.data;
    const ph = normalisePhones(d.recipients);
    if (!ph.ok) return c.json({ success: false, message: ph.error, code: 400 }, 400);
    db.prepare(`UPDATE sms_schedules SET title = ?, message = ?, times = ?, weekdays = ?, recipient_groups = ?, recipients = ?, is_active = ?, updated_at = datetime('now') WHERE id = ?`)
        .run(d.title, d.message, JSON.stringify([...new Set(d.times)].sort()), JSON.stringify([...new Set(d.weekdays)]), JSON.stringify(d.groups), JSON.stringify(ph.list), d.is_active === undefined || d.is_active === true || d.is_active === 1 ? 1 : 0, id);
    logActivity({ user_id: user.id, user_name: user.full_name, action: 'update', entity_type: 'sms_schedule', entity_id: id, details: { title: d.title } });
    return c.json({ success: true, message: 'پترن به‌روزرسانی شد', code: 200 });
});
misc.patch('/admin/sms/schedules/:id/active', adminRequired, async (c) => {
    const user = c.get('user');
    const id = parseInt(c.req.param('id') || '0');
    const body = await c.req.json().catch(() => ({}));
    const row = db.prepare(`SELECT id, title FROM sms_schedules WHERE id = ?`).get(id);
    if (!row) return c.json({ success: false, message: 'پترن یافت نشد', code: 404 }, 404);
    const flag = (body.is_active === true || body.is_active === 1) ? 1 : 0;
    db.prepare(`UPDATE sms_schedules SET is_active = ?, updated_at = datetime('now') WHERE id = ?`).run(flag, id);
    logActivity({ user_id: user.id, user_name: user.full_name, action: flag ? 'activate' : 'deactivate', entity_type: 'sms_schedule', entity_id: id, details: { title: row.title } });
    return c.json({ success: true, data: { id, is_active: flag }, message: flag ? `پترن «${row.title}» فعال شد و در ساعت‌های تعیین‌شده ارسال می‌شود` : `پترن «${row.title}» غیرفعال شد`, code: 200 });
});
misc.delete('/admin/sms/schedules/:id', adminRequired, (c) => {
    const user = c.get('user');
    const id = parseInt(c.req.param('id') || '0');
    const row = db.prepare(`SELECT id, title FROM sms_schedules WHERE id = ?`).get(id);
    if (!row) return c.json({ success: false, message: 'پترن یافت نشد', code: 404 }, 404);
    db.prepare(`DELETE FROM sms_schedules WHERE id = ?`).run(id);
    logActivity({ user_id: user.id, user_name: user.full_name, action: 'delete', entity_type: 'sms_schedule', entity_id: id, details: { title: row.title } });
    return c.json({ success: true, message: 'پترن حذف شد', code: 200 });
});
// Manual «send now» — bypasses the clock, respects nothing but the recipient list
misc.post('/admin/sms/schedules/:id/run', adminRequired, async (c) => {
    const user = c.get('user');
    const id = parseInt(c.req.param('id') || '0');
    const row = db.prepare(`SELECT id, title FROM sms_schedules WHERE id = ?`).get(id);
    if (!row) return c.json({ success: false, message: 'پترن یافت نشد', code: 404 }, 404);
    const r = await sendScheduleNow(id);
    logActivity({ user_id: user.id, user_name: user.full_name, action: 'update', entity_type: 'sms_schedule', entity_id: id, details: { title: row.title, manual_run: r } });
    const msg = !r.total ? 'پترن گیرنده‌ای نداشت — گروه یا شماره‌ای انتخاب کنید'
        : r.skipped && !r.ok && !r.failed ? 'سرویس پیامک غیرفعال است؛ اجرا در تاریخچه با وضعیت «بلاک‌شده» ثبت شد'
            : r.failed && !r.ok ? `ارسال به همهٔ ${r.total} گیرنده ناموفق بود`
                : `ارسال انجام شد — موفق: ${r.ok} از ${r.total}${r.failed ? ` | ناموفق: ${r.failed}` : ''}`;
    return c.json({ success: r.ok > 0 || (!r.total && r.fired), data: r, message: msg, code: 200 });
});
// Panel summary for the status cards
misc.get('/admin/sms/panel', adminRequired, (c) => {
    const all = getAllSettings();
    const today = tehranNow().date;
    return c.json({
        success: true,
        data: {
            enabled: all.sms_enabled === 'فعال',
            has_key: !!String(all.sms_api_key || '').trim(),
            sender: all.sms_sender || '',
            admin_phone: all.sms_admin_phone || '',
            patterns_total: db.prepare(`SELECT COUNT(*) AS t FROM sms_schedules`).get().t,
            patterns_active: db.prepare(`SELECT COUNT(*) AS t FROM sms_schedules WHERE is_active = 1`).get().t,
            fired_today: db.prepare(`SELECT COUNT(*) AS t FROM sms_logs WHERE event = 'schedule' AND send_date = ? AND status IN ('sent','partial')`).get(today).t,
            failed_7d: db.prepare(`SELECT COUNT(*) AS t FROM sms_logs WHERE event = 'schedule' AND status = 'failed' AND created_at >= datetime('now','-7 days')`).get().t
        }, code: 200
    });
});

// === Admin: Users CRUD ===
misc.get('/admin/users', adminRequired, (c) => {
    const role = c.req.query('role') || '';
    const items = db.prepare(`SELECT id, email, full_name, phone, role, company, status, created_at FROM users ${role ? 'WHERE role = ?' : ''} ORDER BY created_at DESC`).all(...(role ? [role] : []));
    return c.json({ success: true, data: items, code: 200 });
});
misc.put('/admin/users/:id/status', adminRequired, async (c) => {
    const user = c.get('user');
    const id = parseInt(c.req.param('id') || '0');
    const body = await c.req.json().catch(() => ({}));
    const schema = z.object({ status: z.enum(['active', 'blocked']) });
    const parsed = schema.safeParse(body);
    if (!parsed.success)
        return c.json({ success: false, message: 'وضعیت نامعتبر', code: 400 }, 400);
    // Round 7 (2026-11-03): never lock the panel out — an admin cannot block their
    // own account, and the LAST active admin cannot be blocked.
    const target = db.prepare(`SELECT id, role, status FROM users WHERE id = ?`).get(id);
    if (!target)
        return c.json({ success: false, message: 'کاربر یافت نشد', code: 404 }, 404);
    if (parsed.data.status === 'blocked') {
        if (id === user.id)
            return c.json({ success: false, message: 'نمی‌توانید حساب خودتان را مسدود کنید', code: 400 }, 400);
        if (target.role === 'admin' && target.status !== 'blocked') {
            const activeAdmins = Number(db.prepare(`SELECT COUNT(*) AS t FROM users WHERE role = 'admin' AND status <> 'blocked'`).get().t) || 0;
            if (activeAdmins <= 1)
                return c.json({ success: false, message: 'این تنها مدیر فعال سیستم است و مسدود کردنش دسترسی به پنل را قطع می‌کند', code: 400 }, 400);
        }
    }
    db.prepare(`UPDATE users SET status = ? WHERE id = ?`).run(parsed.data.status, id);
    logActivity({ user_id: user.id, user_name: user.full_name, action: 'update_status', entity_type: 'user', entity_id: id, details: { new_status: parsed.data.status } });
    return c.json({ success: true, message: parsed.data.status === 'blocked' ? 'کاربر مسدود شد (دیگر نمی‌تواند وارد شود)' : 'کاربر فعال شد', code: 200 });
});
misc.delete('/admin/users/:id', adminRequired, (c) => {
    const user = c.get('user');
    const id = parseInt(c.req.param('id') || '0');
    if (id === user.id)
        return c.json({ success: false, message: 'نمی‌توانید حساب خود را حذف کنید', code: 400 }, 400);
    const target = db.prepare(`SELECT id FROM users WHERE id = ?`).get(id);
    if (!target)
        return c.json({ success: false, message: 'کاربر یافت نشد', code: 404 }, 404);
    // A user referenced by orders or tickets cannot be hard-deleted (FK -> 500) and
    // deleting them would orphan business records. Block (soft-delete) instead.
    const orderCount = db.prepare(`SELECT COUNT(*) AS t FROM orders WHERE user_id = ?`).get(id).t;
    const ticketCount = db.prepare(`SELECT COUNT(*) AS t FROM tickets WHERE user_id = ?`).get(id).t;
    if (orderCount > 0 || ticketCount > 0) {
        db.prepare(`UPDATE users SET status = 'blocked' WHERE id = ?`).run(id);
        logActivity({ user_id: user.id, user_name: user.full_name, action: 'block', entity_type: 'user', entity_id: id, details: { reason: 'has_orders_or_tickets', orders: orderCount, tickets: ticketCount } });
        return c.json({ success: true, message: 'این کاربر سفارش/تیکت دارد و به‌جای حذف، مسدود شد', code: 200 });
    }
    const tx = db.transaction(() => {
        // Detach every nullable FK that references this user before removing the
        // account. Missing any of these throws SQLITE_CONSTRAINT_FOREIGNKEY -> 500.
        db.prepare(`UPDATE activity_logs SET user_id = NULL WHERE user_id = ?`).run(id);
        db.prepare(`UPDATE comments SET user_id = NULL WHERE user_id = ?`).run(id);
        db.prepare(`UPDATE posts SET author_id = NULL WHERE author_id = ?`).run(id);
        db.prepare(`UPDATE ticket_replies SET user_id = NULL WHERE user_id = ?`).run(id);
        db.prepare(`DELETE FROM users WHERE id = ?`).run(id);
    });
    tx();
    logActivity({ user_id: user.id, user_name: user.full_name, action: 'delete', entity_type: 'user', entity_id: id });
    return c.json({ success: true, message: 'کاربر حذف شد', code: 200 });
});
// === Admin: Categories CRUD (nested + SEO) ===
const categorySchema = z.object({
    name: z.string().min(2),
    slug: z.string().min(2),
    description: z.string().optional().nullable(),
    icon: z.string().optional().nullable(),
    image: z.string().optional().nullable(),
    parent_id: z.number().int().positive().optional().nullable(),
    sort_order: z.number().int().optional().nullable(),
    // V4: owner-controlled visibility in the header mega-menu.
    // Accepts boolean or 0/1 so the checkbox and the API both work.
    show_in_menu: z.union([z.boolean(), z.number().int().min(0).max(1)]).optional().nullable(),
    // 2026-11-03: real on/off switch (inactive = hidden on the site, never deleted)
    is_active: z.union([z.boolean(), z.number().int().min(0).max(1)]).optional().nullable(),
    seo_title: z.string().optional().nullable(),
    seo_description: z.string().optional().nullable(),
    seo_keywords: z.string().optional().nullable()
});

/** Normalise show_in_menu to 0/1; default = visible. */
function menuFlag(v) {
    if (v === undefined || v === null) return 1;
    return (v === true || v === 1) ? 1 : 0;
}
// prevent a category from being its own ancestor (would create a cycle)
function isDescendantOf(candidateParentId, categoryId) {
    let cur = candidateParentId;
    const seen = new Set();
    while (cur) {
        if (cur === categoryId)
            return true;
        if (seen.has(cur))
            return true; // safety: existing cycle
        seen.add(cur);
        const row = db.prepare(`SELECT parent_id FROM categories WHERE id = ?`).get(cur);
        cur = row ? row.parent_id : null;
    }
    return false;
}
// چک‌سام محتوای فایل عکس — برای تشخیص عکس تکراری حتی وقتی نام فایل متفاوت است
const __imgHashCache = new Map();
function imageContentHash(webPath) {
    if (!webPath || typeof webPath !== 'string')
        return null;
    if (!webPath.startsWith('/static/'))
        return null;
    try {
        const abs = path.join(__PROJ_ROOT, 'public', webPath.replace(/^\/+/, ''));
        const st = fs.statSync(abs);
        const key = webPath + ':' + st.size + ':' + st.mtimeMs;
        if (__imgHashCache.has(key))
            return __imgHashCache.get(key);
        const h = createHash('md5').update(fs.readFileSync(abs)).digest('hex').slice(0, 12);
        if (__imgHashCache.size > 500)
            __imgHashCache.clear();
        __imgHashCache.set(key, h);
        return h;
    }
    catch {
        if (webPath.startsWith('/static/uploads/') || webPath.startsWith('/uploads/')) {
            const dbHit = readUploadedImageFromDb(webPath);
            if (dbHit && dbHit.buffer) {
                return createHash('md5').update(dbHit.buffer).digest('hex').slice(0, 12);
            }
        }
        return null;
    }
}

misc.get('/admin/categories', adminRequired, (c) => {
    const items = db.prepare(`SELECT c.*, (SELECT COUNT(*) FROM products WHERE category_id = c.id) AS product_count, (SELECT name FROM categories p WHERE p.id = c.parent_id) AS parent_name FROM categories c ORDER BY sort_order, name`).all();
    // image_hash: دسته‌هایی که این مقدار یکسان دارند، عکسشان واقعاً یکی است
    for (const it of items)
        it.image_hash = imageContentHash(it.image);
    return c.json({ success: true, data: items, code: 200 });
});
misc.post('/admin/categories', adminRequired, async (c) => {
    const user = c.get('user');
    const body = await c.req.json();
    const parsed = categorySchema.safeParse(body);
    if (!parsed.success)
        return c.json({ success: false, message: parsed.error.issues[0].message, code: 400 }, 400);
    const d = parsed.data;
    if (d.parent_id) {
        const p = db.prepare(`SELECT id FROM categories WHERE id = ?`).get(d.parent_id);
        if (!p)
            return c.json({ success: false, message: 'دسته مادر یافت نشد', code: 400 }, 400);
    }
    try {
        const r = db.prepare(`INSERT INTO categories (name, slug, description, icon, image, parent_id, sort_order, show_in_menu, is_active, seo_title, seo_description, seo_keywords) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`).run(d.name, d.slug, d.description || null, d.icon || null, d.image || null, d.parent_id || null, d.sort_order ?? 0, menuFlag(d.show_in_menu), menuFlag(d.is_active), d.seo_title || null, d.seo_description || null, d.seo_keywords || null);
        logActivity({ user_id: user.id, user_name: user.full_name, action: 'create', entity_type: 'category', entity_id: r.lastInsertRowid });
        return c.json({ success: true, data: { id: r.lastInsertRowid }, message: 'دسته ایجاد شد', code: 200 });
    }
    catch (e) {
        return c.json({ success: false, message: /UNIQUE|Duplicate/i.test(e?.message || '') ? 'این نامک (slug) قبلاً برای دستهٔ دیگری استفاده شده است' : friendlyDbError(e, 'خطا در ایجاد دسته'), code: 400 }, 400);
    }
});
misc.put('/admin/categories/:id', adminRequired, async (c) => {
    const user = c.get('user');
    const id = parseInt(c.req.param('id') || '0');
    const body = await c.req.json().catch(() => ({}));
    const parsed = categorySchema.safeParse(body);
    if (!parsed.success)
        return c.json({ success: false, message: parsed.error.issues[0].message, code: 400 }, 400);
    const exists = db.prepare(`SELECT id FROM categories WHERE id = ?`).get(id);
    if (!exists)
        return c.json({ success: false, message: 'دسته یافت نشد', code: 404 }, 404);
    const d = parsed.data;
    if (d.parent_id) {
        if (d.parent_id === id)
            return c.json({ success: false, message: 'دسته نمی‌تواند مادر خودش باشد', code: 400 }, 400);
        const p = db.prepare(`SELECT id FROM categories WHERE id = ?`).get(d.parent_id);
        if (!p)
            return c.json({ success: false, message: 'دسته مادر یافت نشد', code: 400 }, 400);
        if (isDescendantOf(d.parent_id, id))
            return c.json({ success: false, message: 'نمی‌توان یک زیرشاخه را به‌عنوان مادر انتخاب کرد (حلقه ایجاد می‌شود)', code: 400 }, 400);
    }
    try {
        // is_active changes only when actually sent (older clients never silently re-activate)
        const activeVal = (d.is_active === undefined || d.is_active === null) ? null : menuFlag(d.is_active);
        db.prepare(`UPDATE categories SET name = ?, slug = ?, description = ?, icon = ?, image = ?, parent_id = ?, sort_order = ?, show_in_menu = ?, is_active = COALESCE(?, is_active), seo_title = ?, seo_description = ?, seo_keywords = ? WHERE id = ?`)
            .run(d.name, d.slug, d.description || null, d.icon || null, d.image || null, d.parent_id || null, d.sort_order ?? 0, menuFlag(d.show_in_menu), activeVal, d.seo_title || null, d.seo_description || null, d.seo_keywords || null, id);
        logActivity({ user_id: user.id, user_name: user.full_name, action: 'update', entity_type: 'category', entity_id: id });
        return c.json({ success: true, message: 'دسته به‌روزرسانی شد', code: 200 });
    }
    catch (e) {
        return c.json({ success: false, message: friendlyDbError(e), code: 400 }, 400);
    }
});
/** 2026-11-03 (owner voice note): activate / deactivate a category WITHOUT deleting it.
 *  Inactive = category + sub-categories + their products disappear from the public site;
 *  products keep their own status, so re-activating restores everything as before. */
misc.patch('/admin/categories/:id/active', adminRequired, async (c) => {
    const user = c.get('user');
    const id = parseInt(c.req.param('id') || '0');
    const body = await c.req.json().catch(() => ({}));
    if (body.is_active === undefined || body.is_active === null)
        return c.json({ success: false, message: 'وضعیت (is_active) ارسال نشده است', code: 400 }, 400);
    const flag = menuFlag(body.is_active);
    const row = db.prepare(`SELECT id, name FROM categories WHERE id = ?`).get(id);
    if (!row)
        return c.json({ success: false, message: 'دسته یافت نشد', code: 404 }, 404);
    db.prepare(`UPDATE categories SET is_active = ? WHERE id = ?`).run(flag, id);
    const kids = db.prepare(`SELECT COUNT(*) AS t FROM categories WHERE parent_id = ?`).get(id).t;
    logActivity({ user_id: user.id, user_name: user.full_name, action: flag ? 'activate' : 'deactivate', entity_type: 'category', entity_id: id, details: { name: row.name } });
    const msg = flag
        ? `دستهٔ «${row.name}» فعال شد و دوباره در سایت نمایش داده می‌شود`
        : `دستهٔ «${row.name}» غیرفعال شد${kids ? ' (همراه زیرشاخه‌هایش)' : ''} — چیزی حذف نشده و هر زمان بخواهید قابل فعال‌سازی است`;
    return c.json({ success: true, data: { id, is_active: flag }, message: msg, code: 200 });
});
misc.delete('/admin/categories/:id', adminRequired, (c) => {
    const user = c.get('user');
    const id = parseInt(c.req.param('id') || '0');
    const exists = db.prepare(`SELECT id FROM categories WHERE id = ?`).get(id);
    if (!exists)
        return c.json({ success: false, message: 'دسته یافت نشد', code: 404 }, 404);
    // Guard FK integrity: category referenced by products or sub-categories cannot be hard-deleted
    const prodCount = db.prepare(`SELECT COUNT(*) AS t FROM products WHERE category_id = ?`).get(id).t;
    if (prodCount > 0)
        return c.json({ success: false, message: `این دسته ${prodCount} محصول دارد و حذف نمی‌شود؛ اگر می‌خواهید در سایت نمایش داده نشود، از دکمهٔ «فعال/غیرفعال» استفاده کنید`, code: 400 }, 400);
    const childCount = db.prepare(`SELECT COUNT(*) AS t FROM categories WHERE parent_id = ?`).get(id).t;
    if (childCount > 0)
        return c.json({ success: false, message: `این دسته ${childCount} زیرشاخه دارد؛ ابتدا زیرشاخه‌ها را حذف کنید`, code: 400 }, 400);
    db.prepare(`DELETE FROM categories WHERE id = ?`).run(id);
    logActivity({ user_id: user.id, user_name: user.full_name, action: 'delete', entity_type: 'category', entity_id: id });
    return c.json({ success: true, message: 'حذف شد', code: 200 });
});
/* =====================================================================
   V4 (2026-08-05) — Menu Builder endpoints
   ---------------------------------------------------------------------
   Owner voice note: "make me a panel where I can change these names myself,
   add or remove a category, so I don't have to keep calling you."
   These three light endpoints power /admin/menu-builder and are deliberately
   narrow (one concern each) so a mis-click can never damage other fields.
   ===================================================================== */

/** Inline rename — only the display name changes; slug/SEO/links stay intact
 *  so existing Google rankings and shared links keep working. */
misc.patch('/admin/categories/:id/name', adminRequired, async (c) => {
    const user = c.get('user');
    const id = parseInt(c.req.param('id') || '0');
    const body = await c.req.json().catch(() => ({}));
    const name = String(body.name ?? '').trim();
    if (name.length < 2)
        return c.json({ success: false, message: 'نام باید حداقل ۲ حرف باشد', code: 400 }, 400);
    if (name.length > 80)
        return c.json({ success: false, message: 'نام حداکثر ۸۰ حرف باشد', code: 400 }, 400);
    const row = db.prepare(`SELECT id, name FROM categories WHERE id = ?`).get(id);
    if (!row)
        return c.json({ success: false, message: 'دسته یافت نشد', code: 404 }, 404);
    db.prepare(`UPDATE categories SET name = ? WHERE id = ?`).run(name, id);
    logActivity({ user_id: user.id, user_name: user.full_name, action: 'update', entity_type: 'category', entity_id: id, details: `نام: «${row.name}» → «${name}»` });
    return c.json({ success: true, message: 'نام دسته تغییر کرد', code: 200 });
});

/** Show / hide a category in the header mega-menu without deleting it. */
misc.patch('/admin/categories/:id/menu-visibility', adminRequired, async (c) => {
    const user = c.get('user');
    const id = parseInt(c.req.param('id') || '0');
    const body = await c.req.json().catch(() => ({}));
    const flag = menuFlag(body.show_in_menu);
    const row = db.prepare(`SELECT id, name FROM categories WHERE id = ?`).get(id);
    if (!row)
        return c.json({ success: false, message: 'دسته یافت نشد', code: 404 }, 404);
    db.prepare(`UPDATE categories SET show_in_menu = ? WHERE id = ?`).run(flag, id);
    logActivity({ user_id: user.id, user_name: user.full_name, action: 'update', entity_type: 'category', entity_id: id, details: `${flag ? 'نمایش' : 'پنهان‌سازی'} «${row.name}» در منو` });
    return c.json({ success: true, message: flag ? 'در منو نمایش داده می‌شود' : 'از منو پنهان شد', code: 200 });
});

/** Bulk reorder from the drag-and-drop list. Written in ONE transaction so a
 *  half-applied order can never be persisted. */
misc.post('/admin/categories/reorder', adminRequired, async (c) => {
    const user = c.get('user');
    const body = await c.req.json().catch(() => ({}));
    const items = Array.isArray(body.items) ? body.items : null;
    if (!items || !items.length)
        return c.json({ success: false, message: 'لیست ترتیب خالی است', code: 400 }, 400);
    if (items.length > 500)
        return c.json({ success: false, message: 'تعداد آیتم‌ها بیش از حد مجاز است', code: 400 }, 400);
    const upd = db.prepare(`UPDATE categories SET sort_order = ? WHERE id = ?`);
    const run = db.transaction((rows) => {
        for (const it of rows) {
            const id = parseInt(it.id);
            const so = parseInt(it.sort_order);
            if (!Number.isInteger(id) || !Number.isInteger(so)) continue;
            upd.run(so, id);
        }
    });
    try {
        run(items);
        logActivity({ user_id: user.id, user_name: user.full_name, action: 'update', entity_type: 'category', entity_id: 0, details: `ترتیب ${items.length} دسته در منو تغییر کرد` });
        return c.json({ success: true, message: 'ترتیب منو ذخیره شد', code: 200 });
    }
    catch (e) {
        return c.json({ success: false, message: friendlyDbError(e), code: 400 }, 400);
    }
});

// === Admin: Brands CRUD ===
misc.get('/admin/brands', adminRequired, (c) => {
    const items = db.prepare(`SELECT b.*, (SELECT COUNT(*) FROM products WHERE brand_id = b.id) AS product_count FROM brands b ORDER BY name`).all();
    return c.json({ success: true, data: items, code: 200 });
});
misc.post('/admin/brands', adminRequired, async (c) => {
    const user = c.get('user');
    const body = await c.req.json();
    const schema = z.object({ name: z.string().min(2), slug: z.string().min(2), logo: z.string().optional().nullable() });
    const parsed = schema.safeParse(body);
    if (!parsed.success)
        return c.json({ success: false, message: parsed.error.issues[0].message, code: 400 }, 400);
    try {
        const r = db.prepare(`INSERT INTO brands (name, slug, logo) VALUES (?, ?, ?)`).run(parsed.data.name, parsed.data.slug, parsed.data.logo || null);
        logActivity({ user_id: user.id, user_name: user.full_name, action: 'create', entity_type: 'brand', entity_id: r.lastInsertRowid });
        return c.json({ success: true, data: { id: r.lastInsertRowid }, message: 'برند ایجاد شد', code: 200 });
    }
    catch (e) {
        return c.json({ success: false, message: friendlyDbError(e), code: 400 }, 400);
    }
});
misc.put('/admin/brands/:id', adminRequired, async (c) => {
    const user = c.get('user');
    const id = parseInt(c.req.param('id') || '0');
    const body = await c.req.json().catch(() => ({}));
    const schema = z.object({ name: z.string().min(2), slug: z.string().min(2), logo: z.string().optional().nullable() });
    const parsed = schema.safeParse(body);
    if (!parsed.success)
        return c.json({ success: false, message: parsed.error.issues[0].message, code: 400 }, 400);
    const exists = db.prepare(`SELECT id FROM brands WHERE id = ?`).get(id);
    if (!exists)
        return c.json({ success: false, message: 'برند یافت نشد', code: 404 }, 404);
    try {
        db.prepare(`UPDATE brands SET name = ?, slug = ?, logo = ? WHERE id = ?`).run(parsed.data.name, parsed.data.slug, parsed.data.logo || null, id);
        logActivity({ user_id: user.id, user_name: user.full_name, action: 'update', entity_type: 'brand', entity_id: id });
        return c.json({ success: true, message: 'برند به‌روزرسانی شد', code: 200 });
    }
    catch (e) {
        return c.json({ success: false, message: friendlyDbError(e), code: 400 }, 400);
    }
});
misc.delete('/admin/brands/:id', adminRequired, (c) => {
    const user = c.get('user');
    const id = parseInt(c.req.param('id') || '0');
    const exists = db.prepare(`SELECT id FROM brands WHERE id = ?`).get(id);
    if (!exists)
        return c.json({ success: false, message: 'برند یافت نشد', code: 404 }, 404);
    // Guard FK integrity: brand referenced by products cannot be hard-deleted
    const prodCount = db.prepare(`SELECT COUNT(*) AS t FROM products WHERE brand_id = ?`).get(id).t;
    if (prodCount > 0)
        return c.json({ success: false, message: `این برند ${prodCount} محصول دارد؛ ابتدا محصول‌ها را جابه‌جا یا حذف کنید`, code: 400 }, 400);
    db.prepare(`DELETE FROM brands WHERE id = ?`).run(id);
    logActivity({ user_id: user.id, user_name: user.full_name, action: 'delete', entity_type: 'brand', entity_id: id });
    return c.json({ success: true, message: 'حذف شد', code: 200 });
});
// === Admin: Dashboard summary + badges + sales/profit stats ===
misc.get('/admin/dashboard', adminRequired, (c) => {
    // Sales analytics: sold vs unsold, revenue vs lost (cancelled) amounts
    const soldQty = db.prepare(`SELECT COALESCE(SUM(oi.quantity),0) AS t FROM order_items oi JOIN orders o ON oi.order_id = o.id WHERE o.status != 'cancelled'`).get().t;
    const soldProducts = db.prepare(`SELECT COUNT(DISTINCT oi.product_id) AS t FROM order_items oi JOIN orders o ON oi.order_id = o.id WHERE o.status != 'cancelled'`).get().t;
    const activeProducts = db.prepare(`SELECT COUNT(*) AS t FROM products WHERE status = 'active'`).get().t;
    const revenueDelivered = db.prepare(`SELECT COALESCE(SUM(total),0) AS t FROM orders WHERE status = 'delivered'`).get().t;
    const revenueInProgress = db.prepare(`SELECT COALESCE(SUM(total),0) AS t FROM orders WHERE status IN ('pending','confirmed','shipping')`).get().t;
    const lostCancelled = db.prepare(`SELECT COALESCE(SUM(total),0) AS t FROM orders WHERE status = 'cancelled'`).get().t;
    // Weekly report (last 7 days) — for the donut chart at the top of dashboard
    const week = {
        orders: db.prepare(`SELECT COUNT(*) AS t FROM orders WHERE created_at >= datetime('now','-7 days')`).get().t,
        income: db.prepare(`SELECT COALESCE(SUM(total),0) AS t FROM orders WHERE created_at >= datetime('now','-7 days') AND status != 'cancelled'`).get().t,
        loss: db.prepare(`SELECT COALESCE(SUM(total),0) AS t FROM orders WHERE created_at >= datetime('now','-7 days') AND status = 'cancelled'`).get().t,
        by_status: db.prepare(`SELECT status, COUNT(*) AS cnt, COALESCE(SUM(total),0) AS amount FROM orders WHERE created_at >= datetime('now','-7 days') GROUP BY status`).all(),
        daily: db.prepare(`SELECT date(created_at) AS day, COUNT(*) AS cnt, COALESCE(SUM(CASE WHEN status != 'cancelled' THEN total ELSE 0 END),0) AS income FROM orders WHERE created_at >= datetime('now','-7 days') GROUP BY date(created_at) ORDER BY day`).all()
    };
    const stats = {
        products: activeProducts,
        products_low_stock: db.prepare(`SELECT COUNT(*) AS t FROM products WHERE stock < 5`).get().t,
        customers: db.prepare(`SELECT COUNT(*) AS t FROM users WHERE role = 'customer'`).get().t,
        orders_total: db.prepare(`SELECT COUNT(*) AS t FROM orders`).get().t,
        orders_revenue: db.prepare(`SELECT COALESCE(SUM(total), 0) AS t FROM orders WHERE status != 'cancelled'`).get().t,
        posts: db.prepare(`SELECT COUNT(*) AS t FROM posts WHERE status = 'published'`).get().t,
        sales: {
            sold_qty: soldQty,
            sold_products: soldProducts,
            unsold_products: Math.max(0, activeProducts - soldProducts),
            revenue_delivered: revenueDelivered,
            revenue_in_progress: revenueInProgress,
            lost_cancelled: lostCancelled
        },
        week,
        badges: {
            orders_pending: db.prepare(`SELECT COUNT(*) AS t FROM orders WHERE status = 'pending'`).get().t,
            tickets_open: db.prepare(`SELECT COUNT(*) AS t FROM tickets WHERE status = 'open'`).get().t,
            messages_unread: db.prepare(`SELECT COUNT(*) AS t FROM messages WHERE status = 'unread'`).get().t,
            comments_pending: db.prepare(`SELECT COUNT(*) AS t FROM comments WHERE status = 'pending'`).get().t
        },
        recent_orders: db.prepare(`SELECT id, order_number, customer_name, total, status, created_at FROM orders ORDER BY created_at DESC LIMIT 5`).all(),
        recent_activity: db.prepare(`SELECT * FROM activity_logs ORDER BY created_at DESC LIMIT 8`).all()
    };
    return c.json({ success: true, data: stats, code: 200 });
});
// === Admin: Activity Logs ===
misc.get('/admin/activity-logs', adminRequired, (c) => {
    let page = parseInt(c.req.query('page') || '1', 10);
    let limit = parseInt(c.req.query('limit') || '50', 10);
    if (!Number.isFinite(page) || page < 1) page = 1;
    if (!Number.isFinite(limit) || limit < 1) limit = 50;
    if (limit > 200) limit = 200;
    const offset = (page - 1) * limit;
    const items = db.prepare(`SELECT * FROM activity_logs ORDER BY created_at DESC LIMIT ? OFFSET ?`).all(limit, offset);
    const total = db.prepare(`SELECT COUNT(*) AS t FROM activity_logs`).get().t;
    return c.json({ success: true, data: { items, total, page, limit }, code: 200 });
});
// === Admin: Image Upload ===
// Accepts either multipart/form-data (field "file") OR JSON { data: "data:image/...;base64,...", filename }
const UPLOAD_DIR = path.resolve(__PROJ_ROOT, 'public/static/uploads');
// NOTE: SVG is intentionally excluded — SVG files can embed <script> and would
// execute as stored XSS when opened directly from /static/uploads/. Raster only.
const ALLOWED_EXT = { 'image/jpeg': 'jpg', 'image/jpg': 'jpg', 'image/png': 'png', 'image/webp': 'webp', 'image/gif': 'gif' };
const MAX_IMG_BYTES = 10 * 1024 * 1024; // 10MB server limit (browser also compresses to <700KB WebP/JPEG automatically)
function sniffBufferExt(buf) {
    if (!buf || buf.length < 12) return null;
    if (buf[0] === 0xFF && buf[1] === 0xD8 && buf[2] === 0xFF) return { ext: 'jpg', mime: 'image/jpeg' };
    if (buf[0] === 0x89 && buf[1] === 0x50 && buf[2] === 0x4E && buf[3] === 0x47) return { ext: 'png', mime: 'image/png' };
    if (buf[0] === 0x47 && buf[1] === 0x49 && buf[2] === 0x46) return { ext: 'gif', mime: 'image/gif' };
    if (buf.slice(0, 4).toString() === 'RIFF' && buf.slice(8, 12).toString() === 'WEBP') return { ext: 'webp', mime: 'image/webp' };
    return null;
}
function ensureUploadDir() {
    try { fs.mkdirSync(UPLOAD_DIR, { recursive: true }); } catch { /* ignore EACCES */ }
}
function safeName(ext) {
    const rnd = Math.random().toString(36).slice(2, 8);
    return `up-${Date.now()}-${rnd}.${ext}`;
}
misc.post('/admin/upload', adminRequired, async (c) => {
    const user = c.get('user');
    ensureUploadDir();
    const ctype = c.req.header('content-type') || '';
    try {
        let buffer = null;
        let ext = null;
        let mime = 'image/jpeg';
        if (ctype.includes('multipart/form-data')) {
            const form = await c.req.parseBody();
            const file = form['file'];
            if (!file || typeof file === 'string')
                return c.json({ success: false, message: 'فایلی ارسال نشد', code: 400 }, 400);
            const ab = await file.arrayBuffer();
            buffer = Buffer.from(ab);
            const sniffed = sniffBufferExt(buffer);
            ext = ALLOWED_EXT[String(file.type || '').toLowerCase()] || (sniffed && sniffed.ext) || null;
            mime = (sniffed && sniffed.mime) || file.type || 'image/jpeg';
            if (!ext)
                return c.json({ success: false, message: 'فرمت تصویر مجاز نیست (فقط JPG, PNG, WebP, GIF)', code: 400 }, 400);
        }
        else {
            const body = await c.req.json().catch(() => ({}));
            const dataUrl = body.data || '';
            const m = /^data:([^;]+);base64,(.+)$/s.exec(dataUrl);
            if (!m)
                return c.json({ success: false, message: 'داده تصویر معتبر نیست', code: 400 }, 400);
            buffer = Buffer.from(m[2], 'base64');
            const sniffed = sniffBufferExt(buffer);
            ext = ALLOWED_EXT[String(m[1] || '').toLowerCase()] || (sniffed && sniffed.ext) || null;
            mime = (sniffed && sniffed.mime) || m[1] || 'image/jpeg';
            if (!ext)
                return c.json({ success: false, message: 'فرمت تصویر مجاز نیست (فقط JPG, PNG, WebP, GIF)', code: 400 }, 400);
        }
        if (!buffer || !buffer.length)
            return c.json({ success: false, message: 'فایل خالی است', code: 400 }, 400);
        if (buffer.length > MAX_IMG_BYTES)
            return c.json({ success: false, message: 'حجم تصویر بیش از ۱۰ مگابایت است', code: 400 }, 400);
        const fname = safeName(ext);
        const storage = saveUploadedImageHybrid(fname, mime, buffer);
        const url = `/static/uploads/${fname}`;
        if (storage.savedDisk) {
            generateVariantsFor(url).catch(() => { });
        }
        logActivity({ user_id: user.id, user_name: user.full_name, action: 'upload', entity_type: 'image', details: { url, size: buffer.length, db: storage.savedDb, disk: storage.savedDisk } });
        return c.json({ success: true, data: { url, size: buffer.length }, message: 'تصویر با موفقیت آپلود و ذخیره شد', code: 200 });
    }
    catch (e) {
        console.error('[upload]', e?.message);
        return c.json({ success: false, message: 'خطا در آپلود تصویر: ' + (e?.message || 'فایل را بررسی کنید'), code: 500 }, 500);
    }
});
// list uploaded images (media library)
misc.get('/admin/uploads', adminRequired, (c) => {
    ensureUploadDir();
    const byName = new Map();
    const scanDir = (dir) => {
        try {
            if (!fs.existsSync(dir)) return;
            for (const f of fs.readdirSync(dir)) {
                if (!/\.(jpg|jpeg|png|webp|gif|svg)$/i.test(f) || byName.has(f)) continue;
                const st = fs.statSync(path.join(dir, f));
                if (st.size > 200) byName.set(f, { url: `/static/uploads/${f}`, name: f, mtime: st.mtimeMs });
            }
        } catch { /* ignore */ }
    };
    scanDir(UPLOAD_DIR);
    scanDir(path.resolve(__PROJ_ROOT, 'uploads'));
    try {
        const dbFiles = db.prepare('SELECT fname, size, created_at FROM uploaded_files ORDER BY created_at DESC LIMIT 500').all();
        for (const r of dbFiles) {
            if (r && r.fname && Number(r.size) > 200 && !byName.has(r.fname)) {
                const ts = r.created_at ? (new Date(r.created_at).getTime() || Date.now()) : Date.now();
                byName.set(r.fname, { url: `/static/uploads/${r.fname}`, name: r.fname, mtime: ts });
            }
        }
    } catch { /* ignore */ }
    const files = [...byName.values()].sort((a, b) => b.mtime - a.mtime);
    return c.json({ success: true, data: files, code: 200 });
});
export default misc;
