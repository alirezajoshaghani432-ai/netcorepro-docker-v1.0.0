/* security.js - users, password, backups, audit */
let myRole = null;

async function fetchMe() {
  const { data } = await apiFetch('/api/me');
  if (data && data.ok) myRole = data.role;
}

function setText(id, value) {
  const el = document.getElementById(id);
  if (el) el.textContent = value;
}

const ROLE_FA = { admin: 'مدیر', operator: 'اپراتور', viewer: 'ناظر' };

async function loadUsers() {
  const { resp, data } = await apiFetch('/api/users');
  const tbody = document.getElementById('users-tbody');
  if (!data || !data.ok) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted">${resp.status === 403 ? 'دسترسی فقط برای مدیر' : 'بارگذاری ناموفق'}</td></tr>`;
    return;
  }
  tbody.innerHTML = data.users.map((u) => `<tr>
    <td><b>${escapeHtml(u.username)}</b></td>
    <td><select class="form-select form-select-sm" data-user="${u.id}" ${u.role === 'admin' ? 'data-is-admin="1"' : ''}>
      ${['admin', 'operator', 'viewer'].map((r) =>
        `<option value="${r}" ${u.role === r ? 'selected' : ''}>${ROLE_FA[r]}</option>`).join('')}
    </select></td>
    <td class="small-note">${faDate(u.created_at)}</td>
    <td class="small-note">${u.last_login ? faDate(u.last_login, true) : '-'}</td>
    <td><span class="status-badge s-secondary">${faNum(u.id)}</span></td>
  </tr>`).join('');
  tbody.querySelectorAll('select[data-user]').forEach((sel) => {
    sel.addEventListener('change', async () => {
      const { data: d } = await apiPost(`/api/users/${sel.dataset.user}/role`, { role: sel.value });
      toast(d && d.ok ? 'نقش به‌روزرسانی شد' : ((d && d.message) || 'تغییر نقش ناموفق'),
            d && d.ok ? 'success' : 'danger');
      loadUsers();
    });
  });
}

async function loadAudit() {
  const { resp, data } = await apiFetch('/api/audit');
  const tbody = document.getElementById('audit-tbody');
  if (!data || !data.ok) {
    tbody.innerHTML = `<tr><td colspan="6" class="muted">${resp.status === 403 ? 'دسترسی فقط برای مدیر' : 'بارگذاری ناموفق'}</td></tr>`;
    return;
  }
  if (!data.audit.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="muted">رکوردی ثبت نشده است</td></tr>';
    return;
  }
  tbody.innerHTML = data.audit.slice(0, 80).map((a) => `<tr>
    <td class="mono">${a.id}</td>
    <td>${escapeHtml(a.username || '-')}</td>
    <td class="mono">${escapeHtml(a.action)}</td>
    <td class="small-note">${escapeHtml(a.details || '')}</td>
    <td class="mono">${escapeHtml(a.ip || '-')}</td>
    <td class="small-note">${faDate(a.created_at, true)}</td>
  </tr>`).join('');
}

async function loadBackups() {
  const { resp, data } = await apiFetch('/api/backups');
  const tbody = document.getElementById('backups-tbody');
  if (!data || !data.ok) {
    tbody.innerHTML = `<tr><td colspan="3" class="muted">${resp.status === 403 ? 'دسترسی فقط برای مدیر' : 'بارگذاری ناموفق'}</td></tr>`;
    return;
  }
  if (!data.backups.length) {
    tbody.innerHTML = '<tr><td colspan="3" class="muted">پشتیبانی وجود ندارد</td></tr>';
    return;
  }
  tbody.innerHTML = data.backups.map((b) => `<tr>
    <td class="mono">${escapeHtml(b.name)}</td>
    <td class="num">${faNum((b.size / 1024).toFixed(0))} KB</td>
    <td class="small-note">${faDate(new Date(b.modified * 1000).toISOString(), true)}</td>
  </tr>`).join('');
}

document.addEventListener('DOMContentLoaded', () => {
  fetchMe();
  loadUsers();
  loadAudit();
  loadBackups();
  document.getElementById('btn-change-pass').addEventListener('click', async () => {
    const cur = document.getElementById('cur-pass').value;
    const np = document.getElementById('new-pass').value;
    const np2 = document.getElementById('new-pass2').value;
    if (np !== np2) { toast('تکرار رمز مطابقت ندارد', 'warning'); return; }
    const { data } = await apiPost('/api/auth/password', { current_password: cur, new_password: np });
    toast(data && data.ok ? 'رمز عبور تغییر کرد' : ((data && data.message) || 'تغییر ناموفق'),
          data && data.ok ? 'success' : 'danger');
  });
  document.getElementById('btn-backup').addEventListener('click', async () => {
    const { data } = await apiPost('/api/backups/run');
    toast(data && data.ok ? 'پشتیبان ایجاد شد' : ((data && data.message) || 'پشتیبان‌گیری ناموفق'),
          data && data.ok ? 'success' : 'danger');
    loadBackups();
  });
  document.getElementById('btn-add-user').addEventListener('click', async () => {
    const username = window.prompt('نام کاربری جدید:');
    if (!username) return;
    const password = window.prompt('رمز عبور (حداقل ۸ نویسه شامل حرف و رقم):');
    if (!password) return;
    const role = window.prompt('نقش (admin / operator / viewer):', 'viewer');
    if (!role) return;
    const { data } = await apiPost('/api/users', { username, password, role });
    toast(data && data.ok ? 'کاربر ایجاد شد' : ((data && data.message) || 'ایجاد ناموفق'),
          data && data.ok ? 'success' : 'danger');
    loadUsers();
  });
  setInterval(loadAudit, 8000);
});
