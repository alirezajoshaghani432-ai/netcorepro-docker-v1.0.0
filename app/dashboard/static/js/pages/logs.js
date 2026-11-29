/* logs.js - system log viewer */
function renderLogs(lines) {
  const box = document.getElementById('log-box');
  box.innerHTML = lines.map((line) => {
    let cls = '';
    if (line.includes('ERROR')) cls = 'log-line-error';
    else if (line.includes('WARNING')) cls = 'log-line-warning';
    return `<div class="${cls}">${escapeHtml(line)}</div>`;
  }).join('') || 'لاگی موجود نیست';
  box.scrollTop = box.scrollHeight;
}

async function loadLogs() {
  const { resp, data } = await apiFetch('/api/logs');
  const box = document.getElementById('log-box');
  if (!data || !data.ok) {
    box.textContent = resp.status === 403
      ? 'مشاهده لاگ فقط برای مدیر مجاز است'
      : 'بارگذاری لاگ ناموفق بود';
    return;
  }
  renderLogs(data.lines);
}

document.addEventListener('DOMContentLoaded', () => {
  loadLogs();
  let timer = setInterval(loadLogs, 4000);
  document.getElementById('logs-autorefresh').addEventListener('change', (ev) => {
    clearInterval(timer);
    if (ev.target.checked) timer = setInterval(loadLogs, 4000);
  });
  document.getElementById('btn-refresh-logs').addEventListener('click', loadLogs);
});
