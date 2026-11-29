/* history.js - executed trades */
async function loadTrades() {
  const { data } = await apiFetch('/api/trades');
  if (!data || !data.ok) return;
  const tbody = document.getElementById('trades-tbody');
  if (!data.trades.length) {
    tbody.innerHTML = '<tr><td colspan="8" class="muted">معامله‌ای ثبت نشده است</td></tr>';
    return;
  }
  tbody.innerHTML = data.trades.map((t) => `<tr>
    <td class="mono">${t.id}</td>
    <td class="mono">${t.order_id}</td>
    <td><b>${escapeHtml(t.symbol)}</b></td>
    <td class="${t.side}-side">${sideLabel(t.side)}</td>
    <td class="num">${faMoney(t.price)}</td>
    <td class="num">${faNum(t.quantity)}</td>
    <td class="num">${faMoney(t.price * t.quantity)}</td>
    <td class="small-note">${faDate(t.executed_at, true)}</td>
  </tr>`).join('');
}

document.addEventListener('DOMContentLoaded', () => {
  loadTrades();
  setInterval(loadTrades, 5000);
  if (TTP.socket) TTP.socket.on('trade_update', loadTrades);
});
