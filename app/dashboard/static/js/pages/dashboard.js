/* dashboard.js - overview page */
let capitalChart = null;

function renderCapitalChart(snap) {
  const el = document.getElementById('capital-chart');
  if (!el || typeof Chart === 'undefined') return;
  const t = chartTheme();
  const data = {
    labels: ['قابل استفاده', 'رزروشده', 'سرمایه‌گذاری فعال'],
    datasets: [{
      data: [snap.available, snap.reserved, snap.invested],
      backgroundColor: [t.success, t.warning, t.accent],
      borderWidth: 0,
    }],
  };
  if (capitalChart) { capitalChart.data = data; capitalChart.update(); return; }
  capitalChart = new Chart(el, {
    type: 'doughnut', data,
    options: {
      plugins: { legend: { position: 'bottom', labels: { color: t.text, font: { family: 'Vazirmatn' } } } },
      cutout: '62%',
    },
  });
}

async function loadSummary() {
  const { data } = await apiFetch('/api/summary');
  if (!data || !data.ok) return;
  const c = data.capital;
  setText('kpi-capital', faMoneyRial(c.total_capital));
  setText('kpi-available', faMoneyRial(c.available));
  setText('kpi-reserved', faMoneyRial(c.reserved));
  setText('kpi-invested', faMoneyRial(c.invested));
  setText('kpi-pnl', faMoneyRial(c.realized_pnl));
  document.getElementById('kpi-pnl-box').classList.toggle('value-pos', c.realized_pnl >= 0);
  document.getElementById('kpi-pnl-box').classList.toggle('value-neg', c.realized_pnl < 0);
  const r = data.reports_summary;
  setText('kpi-orders', faNum(r.total_orders));
  setText('kpi-orders-sub', `اجرای کامل: ${faNum(r.filled)} | جزئی: ${faNum(r.partial)} | ناموفق: ${faNum(r.failed)}`);
  setText('kpi-success', faNum(r.success_rate_pct) + '٪');
  setText('kpi-api', faNum(r.avg_api_response_ms) + ' ms');
  if (data.network) {
    setText('kpi-network', data.network.connected ? 'برقرار' : 'قطع');
    setText('kpi-latency', data.network.latency_ms ? faNum(data.network.latency_ms) + ' ms' : '-');
  }
  renderCapitalChart(c);
  renderWorkers(data.engine);
}

function setText(id, value) {
  const el = document.getElementById(id);
  if (el) el.textContent = value;
}

const PHASE_FA = {
  idle: 'آماده', scheduled: 'زمان‌بندی‌شده', submitting: 'در حال ارسال',
  monitoring: 'پایش سفارش', done: 'انجام‌شده', failed: 'ناموفق',
};

function renderWorkers(engine) {
  setEngineState(engine);
  const tbody = document.getElementById('workers-tbody');
  if (!tbody) return;
  if (!engine.stocks.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="muted">کارگر فعالی وجود ندارد (ربات متوقف است)</td></tr>';
    return;
  }
  tbody.innerHTML = engine.stocks.map((s) => {
    const order = s.order;
    return `<tr>
      <td><b>${escapeHtml(s.symbol)}</b></td>
      <td>${PHASE_FA[s.phase] || s.phase}</td>
      <td>${order ? statusBadge(order.status) : '-'}</td>
      <td class="num">${order ? faNum(order.filled_quantity) + '/' + faNum(order.quantity) : '-'}</td>
      <td class="muted small-note">${escapeHtml(s.last_error || '')}</td>
    </tr>`;
  }).join('');
}

async function loadRecentOrders() {
  const { data } = await apiFetch('/api/orders');
  if (!data || !data.ok) return;
  const rows = data.orders.slice(0, 8);
  const tbody = document.getElementById('recent-orders-tbody');
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="8" class="muted">سفارشی ثبت نشده است</td></tr>';
    return;
  }
  tbody.innerHTML = rows.map((o) => `<tr>
    <td class="mono">${o.id}</td>
    <td><b>${escapeHtml(o.symbol)}</b></td>
    <td class="${o.side}-side">${sideLabel(o.side)}</td>
    <td class="num">${faMoney(o.price)}</td>
    <td class="num">${faNum(o.quantity)}</td>
    <td class="num">${faNum(o.filled_quantity)}</td>
    <td>${statusBadge(o.status)}</td>
    <td class="small-note">${faDate(o.created_at, true)}</td>
  </tr>`).join('');
}

async function loadWarnMs() {
  const { data } = await apiFetch('/api/settings');
  if (data && data.ok) setText('warn-ms', faNum(data.settings.api_response_warn_ms));
}

document.addEventListener('DOMContentLoaded', () => {
  loadWarnMs();
  loadSummary();
  loadRecentOrders();
  setInterval(loadSummary, 3000);
  setInterval(loadRecentOrders, 4000);
  if (TTP.socket) {
    TTP.socket.on('engine_state', (s) => renderWorkers(s));
    TTP.socket.on('order_update', () => loadRecentOrders());
  }
});
