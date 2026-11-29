/* orders.js - order management */
let symbolList = [];

async function loadSymbols() {
  const { data } = await apiFetch('/api/stocks');
  if (!data || !data.ok) return;
  symbolList = data.stocks.map((s) => s.symbol);
  const sel = document.getElementById('manual-symbol');
  sel.innerHTML = symbolList.map((s) => `<option>${escapeHtml(s)}</option>`).join('');
  const filter = document.getElementById('filter-symbol');
  const current = filter.value;
  filter.innerHTML = '<option value="">همه نمادها</option>' +
    symbolList.map((s) => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`).join('');
  filter.value = current;
}

async function loadOrders() {
  const status = document.getElementById('filter-status').value;
  const symbol = document.getElementById('filter-symbol').value;
  const qs = new URLSearchParams();
  if (status) qs.set('status', status);
  if (symbol) qs.set('symbol', symbol);
  const { data } = await apiFetch('/api/orders?' + qs.toString());
  if (!data || !data.ok) return;
  const tbody = document.getElementById('orders-tbody');
  if (!data.orders.length) {
    tbody.innerHTML = '<tr><td colspan="11" class="muted">سفارشی یافت نشد</td></tr>';
    return;
  }
  tbody.innerHTML = data.orders.map((o) => {
    const open = ['pending', 'submitted', 'partial', 'modifying'].includes(o.status);
    return `<tr>
      <td class="mono">${o.id}</td>
      <td><b>${escapeHtml(o.symbol)}</b></td>
      <td class="${o.side}-side">${sideLabel(o.side)}</td>
      <td class="num">${faMoney(o.price)}</td>
      <td class="num">${faNum(o.quantity)}</td>
      <td class="num">${faNum(o.filled_quantity)}</td>
      <td class="num">${o.avg_fill_price ? faMoney(o.avg_fill_price) : '-'}</td>
      <td>${statusBadge(o.status)}</td>
      <td class="num">${o.api_response_ms ? faNum(o.api_response_ms) + 'ms' : '-'}</td>
      <td class="small-note">${faDate(o.updated_at || o.created_at, true)}</td>
      <td>${open ? `
        <button class="btn btn-sm btn-outline-secondary" data-act="cancel" data-id="${o.id}">لغو</button>
        <button class="btn btn-sm btn-outline-secondary" data-act="modify" data-id="${o.id}" data-price="${o.price}" data-qty="${o.quantity}">اصلاح</button>`
        : '-'}</td>
    </tr>`;
  }).join('');
  tbody.querySelectorAll('button[data-act="cancel"]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      if (!confirmAction('سفارش لغو شود؟')) return;
      const { data } = await apiPost(`/api/orders/${btn.dataset.id}/cancel`);
      toast(data && data.ok ? 'لغو انجام شد' : ((data && data.message) || 'لغو ناموفق'),
            data && data.ok ? 'success' : 'danger');
      loadOrders();
    });
  });
  tbody.querySelectorAll('button[data-act="modify"]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const newPrice = window.prompt('قیمت جدید (ریال):', btn.dataset.price);
      if (newPrice === null) return;
      const newQty = window.prompt('تعداد جدید:', btn.dataset.qty);
      if (newQty === null) return;
      const { data } = await apiPost(`/api/orders/${btn.dataset.id}/modify`,
        { price: +newPrice, quantity: +newQty });
      toast(data && data.ok ? 'اصلاح ثبت شد' : ((data && data.message) || 'اصلاح ناموفق'),
            data && data.ok ? 'success' : 'danger');
      loadOrders();
    });
  });
}

document.addEventListener('DOMContentLoaded', () => {
  const legend = document.getElementById('status-legend');
  legend.innerHTML = Object.entries(STATUS_FA)
    .map(([k, [label, kind]]) => statusBadge(k)).join(' ');
  loadSymbols();
  loadOrders();
  document.getElementById('filter-status').addEventListener('change', loadOrders);
  document.getElementById('filter-symbol').addEventListener('change', loadOrders);
  document.getElementById('btn-manual-submit').addEventListener('click', async () => {
    const side = document.getElementById('manual-side').value;
    const payload = {
      symbol: document.getElementById('manual-symbol').value,
      price: +document.getElementById('manual-price').value,
      quantity: +document.getElementById('manual-qty').value,
    };
    if (!payload.symbol || !payload.price || !payload.quantity) {
      toast('نماد، قیمت و تعداد الزامی است', 'warning');
      return;
    }
    const { data } = await apiPost(`/api/orders/manual-${side}`, payload);
    if (data && data.ok) toast('سفارش دستی ثبت شد', 'success');
    else toast((data && data.message) || 'ثبت سفارش ناموفق بود', 'danger');
    loadOrders();
  });
  setInterval(loadOrders, 4000);
  if (TTP.socket) TTP.socket.on('order_update', () => loadOrders());
});
