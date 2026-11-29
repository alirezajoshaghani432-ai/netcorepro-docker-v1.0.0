/* capital.js - capital management */
const EVENT_FA = {
  reserve: 'رزرو', release: 'آزادسازی', fee: 'کارمزد', buy: 'خرید', sell: 'فروش',
  deposit: 'واریز', withdraw: 'برداشت', allocation: 'تخصیص',
};

async function loadCapital() {
  const { data } = await apiFetch('/api/summary');
  if (!data || !data.ok) return;
  const c = data.capital;
  setText('cap-total', faMoneyRial(c.total_capital));
  setText('cap-available', faMoneyRial(c.available));
  setText('cap-reserved', faMoneyRial(c.reserved));
  setText('cap-invested', faMoneyRial(c.invested));
  const allocRows = await apiFetch('/api/stocks');
  if (allocRows.data && allocRows.data.ok) {
    const tbody = document.getElementById('alloc-tbody');
    const stocks = allocRows.data.stocks;
    if (!stocks.length) {
      tbody.innerHTML = '<tr><td colspan="4" class="muted">نمادی تعریف نشده است</td></tr>';
    } else {
      tbody.innerHTML = stocks.map((s) => {
        const pct = (s.allocated_amount / c.total_capital) * 100;
        const used = pct > 100;
        return `<tr>
          <td><b>${escapeHtml(s.symbol)}</b></td>
          <td class="num">${faMoney(s.allocated_amount)}</td>
          <td class="num">${faNum(pct.toFixed(1))}٪</td>
          <td>${used ? '<span class="status-badge s-danger">بیش از سهم کل</span>' : '<span class="status-badge s-success">مجاز</span>'}</td>
        </tr>`;
      }).join('');
    }
  }
  const events = await apiFetch('/api/capital-events');
  if (events.data && events.data.ok) {
    const tbody = document.getElementById('events-tbody');
    const rows = events.data.events.slice(0, 60);
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="5" class="muted">رویدادی ثبت نشده است</td></tr>';
    } else {
      tbody.innerHTML = rows.map((e) => `<tr>
        <td class="mono">${e.id}</td>
        <td>${EVENT_FA[e.type] || e.type}</td>
        <td class="num">${faMoney(e.amount)}</td>
        <td class="small-note">${escapeHtml(e.description || '')}</td>
        <td class="small-note">${faDate(e.created_at, true)}</td>
      </tr>`).join('');
    }
  }
}

async function loadParams() {
  const { data } = await apiFetch('/api/settings');
  if (!data || !data.ok) return;
  const s = data.settings;
  const rows = [
    ['حداکثر سرمایه‌گذاری کل', faMoneyRial(s.max_total_investment)],
    ['حد ضرر روزانه', faMoneyRial(s.max_loss_limit)],
    ['حداکثر سفارش روزانه', faNum(s.max_daily_orders)],
    ['کارمزد خرید', faNum((s.commission_buy_rate * 100)) + '٪'],
    ['کارمزد فروش', faNum((s.commission_sell_rate * 100)) + '٪'],
    ['ارائه‌دهنده بروکر', s.broker_provider === 'simulator' ? 'شبیه‌ساز' : escapeHtml(s.broker_provider)],
  ];
  document.getElementById('params-tbody').innerHTML = rows
    .map(([k, v]) => `<tr><td class="muted">${k}</td><td class="num"><b>${v}</b></td></tr>`).join('');
}

document.addEventListener('DOMContentLoaded', () => {
  loadCapital();
  loadParams();
  setInterval(loadCapital, 5000);
  if (TTP.socket) TTP.socket.on('capital_update', loadCapital);
});
