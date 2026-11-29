/* stocks.js - symbol management */
let editingId = null;

async function loadStocks() {
  const { data } = await apiFetch('/api/stocks');
  if (!data || !data.ok) return;
  const tbody = document.getElementById('stocks-tbody');
  if (!data.stocks.length) {
    tbody.innerHTML = '<tr><td colspan="10" class="muted">نمادی پیکربندی نشده است</td></tr>';
    return;
  }
  tbody.innerHTML = data.stocks.map((s) => `<tr>
    <td><b>${escapeHtml(s.symbol)}</b></td>
    <td class="num">${faNum(s.target_quantity)}</td>
    <td class="num">${faMoney(s.order_price)}</td>
    <td class="num">${faMoney(s.allocated_amount)}</td>
    <td class="mono">${escapeHtml(s.execution_time)}</td>
    <td class="num small-note">${s.min_price ? faMoney(s.min_price) + ' - ' + faMoney(s.max_price) : '-'}</td>
    <td class="num">${faNum(s.open_orders)}</td>
    <td>${statusBadge(s.status)}</td>
    <td>${s.enabled ? '<span class="status-badge s-success">فعال</span>' : '<span class="status-badge s-secondary">غیرفعال</span>'}</td>
    <td>
      <button class="btn btn-sm btn-outline-secondary" data-act="edit" data-id="${s.id}">ویرایش</button>
      <button class="btn btn-sm ${s.enabled ? 'btn-outline-secondary' : 'btn-success-soft'}" data-act="toggle" data-id="${s.id}" data-enabled="${s.enabled}">
        ${s.enabled ? 'غیرفعال' : 'فعال'}</button>
      <button class="btn btn-sm btn-danger-soft" data-act="delete" data-id="${s.id}">حذف</button>
    </td>
  </tr>`).join('');
  tbody.querySelectorAll('button[data-act]').forEach((btn) => {
    btn.addEventListener('click', () => onStockAction(btn.dataset.act, +btn.dataset.id, btn.dataset.enabled));
  });
}

async function onStockAction(act, id, enabled) {
  if (act === 'toggle') {
    const { data } = await apiPost(`/api/stocks/${id}/toggle`);
    if (data && data.ok) toast(enabled === '1' ? 'نماد غیرفعال شد' : 'نماد فعال شد', 'success');
    loadStocks();
  } else if (act === 'delete') {
    if (!confirmAction('حذف نماد قابل بازگشت نیست. ادامه می‌دهید؟')) return;
    const { resp, data } = await apiFetch(`/api/stocks/${id}`, { method: 'DELETE' });
    if (data && data.ok) toast('نماد حذف شد', 'success');
    else toast((data && data.message) || 'حذف ناموفق', 'danger');
    loadStocks();
  } else if (act === 'edit') {
    const { data } = await apiFetch('/api/stocks');
    const stock = data.stocks.find((s) => s.id === id);
    if (!stock) return;
    editingId = id;
    openForm(stock);
  }
}

function openForm(stock) {
  const card = document.getElementById('stock-form-card');
  const form = document.getElementById('stock-form');
  document.getElementById('stock-form-title').textContent =
    stock ? `ویرایش نماد: ${stock.symbol}` : 'افزودن نماد جدید';
  form.symbol.value = stock ? stock.symbol : '';
  form.symbol.disabled = !!stock;
  form.target_quantity.value = stock ? stock.target_quantity : '';
  form.order_price.value = stock ? stock.order_price : '';
  form.allocated_amount.value = stock ? stock.allocated_amount : '';
  form.execution_time.value = stock ? stock.execution_time : '08:45:00';
  form.max_modifications.value = stock ? stock.max_modifications : 3;
  form.min_price.value = stock && stock.min_price ? stock.min_price : '';
  form.max_price.value = stock && stock.max_price ? stock.max_price : '';
  form.priority.value = stock ? stock.priority : 5;
  card.hidden = false;
  card.scrollIntoView({ behavior: 'smooth' });
}

document.addEventListener('DOMContentLoaded', () => {
  loadStocks();
  document.getElementById('btn-add-stock').addEventListener('click', () => {
    editingId = null;
    openForm(null);
  });
  document.getElementById('stock-cancel').addEventListener('click', () => {
    document.getElementById('stock-form-card').hidden = true;
  });
  document.getElementById('stock-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const f = ev.target;
    const payload = {
      symbol: f.symbol.value.trim(),
      target_quantity: +f.target_quantity.value,
      order_price: +f.order_price.value,
      allocated_amount: +f.allocated_amount.value,
      execution_time: f.execution_time.value,
      max_modifications: +f.max_modifications.value,
      min_price: f.min_price.value ? +f.min_price.value : null,
      max_price: f.max_price.value ? +f.max_price.value : null,
      priority: +f.priority.value,
    };
    const { resp, data } = editingId
      ? await apiFetch(`/api/stocks/${editingId}`, { method: 'PUT', body: JSON.stringify(payload) })
      : await apiPost('/api/stocks', payload);
    if (data && data.ok) {
      toast(editingId ? 'نماد به‌روزرسانی شد' : 'نماد افزوده شد', 'success');
      document.getElementById('stock-form-card').hidden = true;
      loadStocks();
    } else {
      toast((data && data.message) || `خطا (${resp.status})`, 'danger');
    }
  });
});
