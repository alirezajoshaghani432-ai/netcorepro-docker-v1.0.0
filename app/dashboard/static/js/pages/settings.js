/* settings.js - application settings */
function setText(id, value) {
  const el = document.getElementById(id);
  if (el) el.textContent = value;
}

async function loadSettings() {
  const { data } = await apiFetch('/api/settings');
  if (!data || !data.ok) return;
  const s = data.settings;
  document.getElementById('s-poll').value = s.order_poll_interval_sec;
  document.getElementById('s-warn').value = s.api_response_warn_ms;
  document.getElementById('s-daily').value = s.max_daily_orders;
  document.getElementById('s-dashpoll').value = s.dashboard_poll_ms;
  const rows = [
    ['محیط اجرا', s.app_env === 'production' ? 'تولید' : 'توسعه'],
    ['پایگاه داده', s.database_backend === 'postgresql' ? 'PostgreSQL' : 'SQLite (WAL)'],
    ['ارائه‌دهنده بروکر', s.broker_provider === 'simulator' ? 'شبیه‌ساز' : escapeHtml(s.broker_provider)],
    ['حداکثر سرمایه‌گذاری کل', faMoneyRial(s.max_total_investment)],
    ['حد ضرر', faMoneyRial(s.max_loss_limit)],
    ['کارمزد خرید / فروش', `${faNum((s.commission_buy_rate * 100))}٪ / ${faNum((s.commission_sell_rate * 100))}٪`],
    ['محدودیت نرخ بروکر', `${faNum(s.broker_rate_limit_per_sec)} req/s`],
    ['مهلت پاسخ بروکر', `${faNum(s.broker_timeout_sec)} ثانیه`],
  ];
  document.getElementById('sysinfo-tbody').innerHTML = rows
    .map(([k, v]) => `<tr><td class="muted">${k}</td><td class="num"><b>${v}</b></td></tr>`).join('');
}

document.addEventListener('DOMContentLoaded', () => {
  loadSettings();
  document.getElementById('btn-save-settings').addEventListener('click', async () => {
    const payload = {
      order_poll_interval_sec: +document.getElementById('s-poll').value,
      api_response_warn_ms: +document.getElementById('s-warn').value,
      max_daily_orders: +document.getElementById('s-daily').value,
      dashboard_poll_ms: +document.getElementById('s-dashpoll').value,
    };
    const { data } = await apiPost('/api/settings', payload);
    toast(data && data.ok ? 'تنظیمات ذخیره شد' : ((data && data.message) || 'ذخیره ناموفق'),
          data && data.ok ? 'success' : 'danger');
    loadSettings();
  });
});
