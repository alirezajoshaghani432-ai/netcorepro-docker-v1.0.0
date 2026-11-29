/* reports.js - period & per-symbol reports */
let currentPeriod = 'daily';

async function loadPeriod() {
  const { data } = await apiFetch(`/api/reports/period?kind=${currentPeriod}`);
  if (!data || !data.ok) return;
  const tbody = document.getElementById('period-tbody');
  if (!data.rows.length) {
    tbody.innerHTML = '<tr><td colspan="9" class="muted">داده‌ای برای این دوره وجود ندارد</td></tr>';
    return;
  }
  tbody.innerHTML = data.rows.map((r) => `<tr>
    <td><b>${faDate(r.period + 'T00:00:00')}</b></td>
    <td class="num">${faNum(r.orders)}</td>
    <td class="num">${faNum(r.filled)}</td>
    <td class="num">${faNum(r.partial)}</td>
    <td class="num">${faNum(r.failed)}</td>
    <td class="num">${faNum(r.cancelled)}</td>
    <td class="num">${faMoney(r.buy_value)}</td>
    <td class="num">${faMoney(r.sell_value)}</td>
    <td class="num">${faNum(r.avg_api_ms)} ms</td>
  </tr>`).join('');
}

async function loadPerSymbol() {
  const { data } = await apiFetch('/api/reports/per-symbol');
  if (!data || !data.ok) return;
  const tbody = document.getElementById('symbol-perf-tbody');
  if (!data.rows.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="muted">داده‌ای موجود نیست</td></tr>';
    return;
  }
  tbody.innerHTML = data.rows.map((s) => `<tr>
    <td><b>${escapeHtml(s.symbol)}</b></td>
    <td class="num">${faNum(s.orders)}</td>
    <td class="num">${faNum(s.filled)}/${faNum(s.partial)}</td>
    <td class="num">${faMoney(s.buy_value)}</td>
    <td class="num">${faMoney(s.sell_value)}</td>
    <td class="num ${s.net_flow >= 0 ? 'side-buy' : 'side-sell'}">${faMoney(s.net_flow)}</td>
  </tr>`).join('');
}

document.addEventListener('DOMContentLoaded', () => {
  loadPeriod();
  loadPerSymbol();
  document.querySelectorAll('[data-period]').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('[data-period]').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      currentPeriod = btn.dataset.period;
      loadPeriod();
    });
  });
  setInterval(loadPeriod, 10000);
});
