/* core.js - Tehran Trading Bot dashboard client toolkit
 * Persian RTL helpers, CSRF-aware API client, Socket.IO live updates,
 * Jalali (Shamsi) date conversion, Persian number formatting, themes,
 * notification center. Fully offline (local vendor assets only). */

/* ------------------------------------------------------------------ *
 * Jalali calendar (port of jalaali-js, MIT, Behrang Norouzinia)
 * ------------------------------------------------------------------ */
const JALALI_BREAKS = [-61, 9, 38, 199, 426, 686, 756, 818, 1111, 1181,
  1210, 1635, 2060, 2097, 2192, 2262, 2324, 2394, 2456, 3178];

function _div(a, b) { return ~~(a / b); }
function _mod(a, b) { return a - ~~(a / b) * b; }

function _jalCal(jy) {
  const bl = JALALI_BREAKS.length;
  const gy = jy + 621;
  let leapJ = -14;
  let jp = JALALI_BREAKS[0];
  let jm, jump = 0, leap, leapG, march, n, i;
  for (i = 1; i < bl; i += 1) {
    jm = JALALI_BREAKS[i];
    jump = jm - jp;
    if (jy < jm) break;
    leapJ = leapJ + _div(jump, 33) * 8 + _div(_mod(jump, 33), 4);
    jp = jm;
  }
  n = jy - jp;
  leapJ = leapJ + _div(n, 33) * 8 + _div(_mod(n, 33) + 3, 4);
  if (_mod(jump, 33) === 4 && jump - n === 4) leapJ += 1;
  leapG = _div(gy, 4) - _div((_div(gy, 100) + 1) * 3, 4) - 150;
  march = 20 + leapJ - leapG;
  if (jump - n < 6) n = n - jump + _div(jump + 4, 33) * 33;
  leap = _mod(_mod(n + 1, 33) - 1, 4);
  if (leap === -1) leap = 4;
  return { leap, gy, march };
}

function _g2d(gy, gm, gd) {
  let d = _div((gy + _div(gm - 8, 6) + 100100) * 1461, 4)
    + _div(153 * _mod(gm + 9, 12) + 2, 5) + gd - 1;
  d = d - _div(_div(gy + 100100 + _div(gm - 8, 6), 100) * 3, 4) + 752;
  return d;
}

function _d2g(jdn) {
  let j = 4 * jdn + 139361631;
  j = j + _div(_div(4 * jdn + 183187720, 146097) * 3, 4) * 4 - 3908;
  const i = _div(_mod(j, 1461), 4) * 5 + 308;
  const gd = _div(_mod(i, 153), 5) + 1;
  const gm = _mod(_div(i, 153), 12) + 1;
  const gy = _div(j, 1461) - 100100 + _div(8 - gm, 6);
  return { gy, gm, gd };
}

function _d2j(jdn) {
  const gy = _d2g(jdn).gy;
  let jy = gy - 621;
  const r = _jalCal(jy);
  const jdn1f = _g2d(gy, 3, r.march);
  let k = jdn - jdn1f, jm, jd;
  if (k >= 0) {
    if (k <= 185) {
      jm = 1 + _div(k, 31);
      jd = _mod(k, 31) + 1;
      return { jy, jm, jd };
    }
    k -= 186;
  } else {
    jy -= 1;
    k += 179;
    if (r.leap === 1) k += 1;
  }
  jm = 7 + _div(k, 30);
  jd = _mod(k, 30) + 1;
  return { jy, jm, jd };
}

function toJalaali(gy, gm, gd) { return _d2j(_g2d(gy, gm, gd)); }

const JALALI_MONTHS = ['فروردین', 'اردیبهشت', 'خرداد', 'تیر', 'مرداد', 'شهریور',
  'مهر', 'آبان', 'آذر', 'دی', 'بهمن', 'اسفند'];

/** Convert ISO timestamp (UTC, e.g. 2026-11-26T08:45:00) to Persian date string. */
function faDate(iso, withTime = false) {
  if (!iso) return '-';
  const d = new Date(iso);
  if (isNaN(d)) return String(iso);
  const j = toJalaali(d.getFullYear(), d.getMonth() + 1, d.getDate());
  const base = `${faNum(j.jy)}/${faNumPad(j.jm)}/${faNumPad(j.jd)} (${JALALI_MONTHS[j.jm - 1]})`;
  if (!withTime) return base;
  const hh = faNumPad(d.getHours()), mm = faNumPad(d.getMinutes()), ss = faNumPad(d.getSeconds());
  return `${base} - ${hh}:${mm}:${ss}`;
}

/* ------------------------------------------------------------------ *
 * Persian numbers
 * ------------------------------------------------------------------ */
const FA_DIGITS = '۰۱۲۳۴۵۶۷۸۹';
function faNum(value) {
  return String(value).replace(/\d/g, (d) => FA_DIGITS[+d]);
}
function faNumPad(value) { return faNum(String(value).padStart(2, '0')); }
function faMoney(value) {
  const n = Number(value || 0);
  const sign = n < 0 ? '-' : '';
  const parts = Math.abs(n).toFixed(0).split('.');
  parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return sign + faNum(parts.join('.'));
}
function faMoneyRial(value) { return faMoney(value) + ' ریال'; }

/* ------------------------------------------------------------------ *
 * CSRF-aware API client
 * ------------------------------------------------------------------ */
const TTP = {
  csrfToken: null,
  socket: null,
  pollingTimer: null,
};

async function ensureCsrf() {
  if (TTP.csrfToken) return TTP.csrfToken;
  const resp = await fetch('/api/csrf');
  const data = await resp.json();
  TTP.csrfToken = data.token;
  return TTP.csrfToken;
}

async function apiFetch(url, options = {}) {
  const method = (options.method || 'GET').toUpperCase();
  const headers = { ...(options.headers || {}) };
  if (method !== 'GET') headers['X-CSRF-Token'] = await ensureCsrf();
  if (options.body && !headers['Content-Type']) headers['Content-Type'] = 'application/json';
  const resp = await fetch(url, { ...options, method, headers, credentials: 'same-origin' });
  if (resp.status === 401 && !url.startsWith('/api/login')) {
    window.location.href = '/login';
    throw new Error('unauthenticated');
  }
  let data = null;
  try { data = await resp.json(); } catch (e) { /* non-JSON */ }
  return { resp, data, ok: resp.ok && (!data || data.ok !== false) };
}

async function apiPost(url, body) {
  const { resp, data } = await apiFetch(url, {
    method: 'POST', body: body ? JSON.stringify(body) : '{}',
  });
  return { resp, data };
}

/* ------------------------------------------------------------------ *
 * Socket.IO live updates with automatic REST-polling fallback
 * ------------------------------------------------------------------ */
function connectSocket(handlers = {}) {
  if (typeof io !== 'undefined') {
    TTP.socket = io({ transports: ['websocket', 'polling'] });
    TTP.socket.on('connect', () => setLiveStatus(true));
    TTP.socket.on('disconnect', () => setLiveStatus(false));
    TTP.socket.on('connect_error', () => setLiveStatus(false));
    for (const [evt, fn] of Object.entries(handlers)) {
      if (typeof fn === 'function') TTP.socket.on(evt, fn);
    }
  } else {
    // vendored client missing - degrade to REST polling
    setLiveStatus(false);
    console.warn('socket.io unavailable - falling back to polling');
  }
}

function setLiveStatus(live) {
  document.querySelectorAll('.live-indicator').forEach((el) => {
    el.classList.toggle('on', live);
    el.title = live ? 'اتصال زنده فعال است' : 'حالت دوره‌ای (بدون اتصال زنده)';
  });
}

/* ------------------------------------------------------------------ *
 * Theme manager
 * ------------------------------------------------------------------ */
function applyTheme(theme) {
  document.documentElement.setAttribute('data-theme', theme);
  localStorage.setItem('ttp-theme', theme);
  const slot = document.getElementById('theme-icon');
  if (slot) slot.innerHTML = theme === 'dark' ? ICON_SUN : ICON_MOON;
  document.dispatchEvent(new CustomEvent('themechange', { detail: { theme } }));
}

const ICON_SUN = '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5 19 19M5 19l1.5-1.5M17.5 6.5 19 5"/></svg>';
const ICON_MOON = '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M20 13A8 8 0 1 1 11 4a6.5 6.5 0 0 0 9 9z"/></svg>';

function initTheme() {
  const btn = document.getElementById('theme-toggle');
  if (!btn) return;
  applyTheme(localStorage.getItem('ttp-theme') || 'dark');
  btn.addEventListener('click', () => {
    const cur = document.documentElement.getAttribute('data-theme') || 'dark';
    applyTheme(cur === 'dark' ? 'light' : 'dark');
  });
}

/* ------------------------------------------------------------------ *
 * Notification center
 * ------------------------------------------------------------------ */
function renderNotification(n, prepend = true) {
  const list = document.getElementById('notif-list');
  if (!list) return;
  const empty = list.querySelector('.notif-empty');
  if (empty) empty.remove();
  const item = document.createElement('div');
  item.className = `notif-item level-${n.level || 'info'} ${n.read ? '' : 'unread'}`;
  item.dataset.id = n.id || '';
  const time = n.created_at ? faDate(n.created_at, true) : '';
  item.innerHTML = `
    <div class="notif-item-head"><b>${escapeHtml(n.title || '')}</b>
      <small>${time}</small></div>
    ${n.message ? `<div class="notif-item-msg">${escapeHtml(n.message)}</div>` : ''}
    <small class="notif-src">${escapeHtml(n.source || '')}</small>`;
  if (prepend) list.prepend(item); else list.appendChild(item);
}

async function refreshNotifications() {
  const { data } = await apiFetch('/api/notifications?limit=30');
  if (!data || !data.ok) return;
  const list = document.getElementById('notif-list');
  list.innerHTML = '';
  if (!data.notifications.length) {
    list.innerHTML = '<div class="notif-empty">اعلانی وجود ندارد</div>';
  } else {
    [...data.notifications].reverse().forEach((n) => renderNotification(n, false));
  }
  updateNotifBadge(data.unread);
}

function updateNotifBadge(unread) {
  const badge = document.getElementById('notif-badge');
  if (!badge) return;
  badge.hidden = !unread;
  badge.textContent = faNum(unread);
}

function initNotifications() {
  const btn = document.getElementById('bell-btn');
  const panel = document.getElementById('notif-panel');
  if (!btn || !panel) return;
  btn.addEventListener('click', () => { panel.hidden = !panel.hidden; });
  document.addEventListener('click', (e) => {
    if (!panel.hidden && !panel.contains(e.target) && e.target !== btn) panel.hidden = true;
  });
  const readAll = document.getElementById('notif-readall');
  readAll.addEventListener('click', async () => {
    const { data } = await apiPost('/api/notifications/read', {});
    if (data && data.ok) {
      panel.querySelectorAll('.notif-item.unread').forEach((el) => el.classList.remove('unread'));
      updateNotifBadge(0);
    }
  });
  refreshNotifications();
  if (TTP.socket) TTP.socket.on('notification', (n) => {
    renderNotification(n);
    updateNotifBadge((parseInt(badgeCount() || '0', 10) || 0) + 1);
    toast(`${n.title}`, n.level);
  });
}

function badgeCount() {
  const badge = document.getElementById('notif-badge');
  return badge && !badge.hidden ? badge.textContent : null;
}

/* ------------------------------------------------------------------ *
 * Engine status pill / mode badge
 * ------------------------------------------------------------------ */
const ENGINE_LABELS = {
  running: 'در حال اجرا',
  stopped: 'متوقف',
  emergency: 'توقف اضطراری',
};

function setEngineState(status) {
  const pill = document.getElementById('engine-pill');
  if (!pill || !status) return;
  const state = status.state || 'stopped';
  pill.dataset.state = state;
  const text = document.getElementById('engine-pill-text');
  text.textContent = ENGINE_LABELS[state] || state;
  const badge = document.getElementById('mode-badge');
  if (badge) badge.textContent = `حالت: ${status.mode === 'live' ? 'واقعی' : 'شبیه‌ساز'}`;
}

async function refreshEnginePill() {
  try {
    const { data } = await apiFetch('/api/bot/status');
    if (data && data.ok) setEngineState(data.engine);
  } catch (e) { /* page may be login */ }
}

/* ------------------------------------------------------------------ *
 * Toasts
 * ------------------------------------------------------------------ */
function toast(message, level = 'info', ms = 4500) {
  const container = document.getElementById('toast-container');
  if (!container) return;
  const el = document.createElement('div');
  el.className = `toast-msg t-${level}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => el.classList.add('show'), 10);
  setTimeout(() => {
    el.classList.remove('show');
    setTimeout(() => el.remove(), 300);
  }, ms);
}

/* ------------------------------------------------------------------ *
 * misc helpers
 * ------------------------------------------------------------------ */
function escapeHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

const STATUS_FA = {
  pending: ['در انتظار', 'secondary'],
  submitted: ['ارسال‌شده', 'info'],
  accepted: ['پذیرفته‌شده', 'info'],
  partial: ['اجرای جزئی', 'warning'],
  filled: ['اجرای کامل', 'success'],
  cancelled: ['لغو‌شده', 'secondary'],
  rejected: ['رد‌شده', 'danger'],
  failed: ['ناموفق', 'danger'],
  modifying: ['در حال اصلاح', 'warning'],
};

function statusBadge(status) {
  const [label, kind] = STATUS_FA[status] || [status, 'secondary'];
  return `<span class="status-badge s-${kind}">${label}</span>`;
}

function sideLabel(side) { return side === 'buy' ? 'خرید' : 'فروش'; }

function confirmAction(message) {
  return window.confirm(message);
}

function initLogout() {
  const btn = document.getElementById('logout-btn');
  if (!btn) return;
  btn.addEventListener('click', async () => {
    await apiPost('/api/logout');
    window.location.href = '/login';
  });
}

function initMenuToggle() {
  const btn = document.getElementById('menu-toggle');
  const sidebar = document.getElementById('sidebar');
  if (!btn || !sidebar) return;
  const overlay = document.getElementById('sidebar-overlay');
  const setOpen = (open) => {
    sidebar.classList.toggle('open', open);
    if (overlay) overlay.classList.toggle('show', open);
  };
  btn.addEventListener('click', () => setOpen(!sidebar.classList.contains('open')));
  if (overlay) overlay.addEventListener('click', () => setOpen(false));
  /* auto-close after tapping a nav item on mobile */
  sidebar.querySelectorAll('a.nav-item').forEach((a) => {
    a.addEventListener('click', () => setOpen(false));
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') setOpen(false);
  });
}

/* boot */
document.addEventListener('DOMContentLoaded', () => {
  initTheme();
  initMenuToggle();
  initLogout();
  const roleEl = document.getElementById('user-role');
  const ROLE_FA = { admin: 'مدیر', operator: 'اپراتور', viewer: 'ناظر' };
  if (roleEl && ROLE_FA[roleEl.textContent]) roleEl.textContent = ROLE_FA[roleEl.textContent];
  refreshEnginePill();
  setInterval(refreshEnginePill, 5000);
});

/* chart theme colors */
function chartTheme() {
  const styles = getComputedStyle(document.documentElement);
  return {
    text: styles.getPropertyValue('--c-text').trim() || '#e8eef7',
    grid: styles.getPropertyValue('--c-border').trim() || '#1f2d42',
    accent: styles.getPropertyValue('--c-accent').trim() || '#2f81f7',
    success: styles.getPropertyValue('--c-success').trim() || '#2ea56d',
    danger: styles.getPropertyValue('--c-danger').trim() || '#e5534b',
    warning: styles.getPropertyValue('--c-warning').trim() || '#d9a53a',
  };
}
