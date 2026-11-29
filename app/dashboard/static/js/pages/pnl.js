/* pnl.js - profit & loss page */
let pnlChart = null;

function setText(id, value) {
  const el = document.getElementById(id);
  if (el) el.textContent = value;
}

function setPnl(id, boxId, value) {
  setText(id, faMoneyRial(value));
  const box = document.getElementById(boxId);
  if (box) {
    box.classList.toggle('value-pos', value >= 0);
    box.classList.toggle('value-neg', value < 0);
  }
}

async function loadPnl() {
  const { data } = await apiFetch('/api/reports/pnl');
  if (!data || !data.ok) return;
  setPnl('pnl-realized', 'kpi-realized-box', data.realized_total);
  setText('pnl-fees', faMoneyRial(data.fees_total));
  setText('pnl-open-count', faNum(data.open_lots.length));
  setText('pnl-symbol-count', faNum(Object.keys(data.realized_by_symbol).length));

  const lotsTbody = document.getElementById('open-lots-tbody');
  if (!data.open_lots.length) {
    lotsTbody.innerHTML = '<tr><td colspan="4" class="muted">موقعیت بازی وجود ندارد</td></tr>';
  } else {
    lotsTbody.innerHTML = data.open_lots.map((l) => `<tr>
      <td><b>${escapeHtml(l.symbol)}</b></td>
      <td class="num">${faNum(l.quantity)}</td>
      <td class="num">${faMoney(l.avg_price)}</td>
      <td class="mono">${l.order_id}</td>
    </tr>`).join('');
  }

  const realTbody = document.getElementById('realized-tbody');
  if (!data.realized_rows.length) {
    realTbody.innerHTML = '<tr><td colspan="6" class="muted">فروشی برای محاسبه وجود ندارد</td></tr>';
  } else {
    realTbody.innerHTML = data.realized_rows.map((r) => `<tr>
      <td class="mono">${r.trade_id}</td>
      <td><b>${escapeHtml(r.symbol)}</b></td>
      <td class="num">${faNum(r.quantity)}</td>
      <td class="num">${faMoney(r.sell_price)}</td>
      <td class="num ${r.realized_pnl >= 0 ? 'side-buy' : 'side-sell'}">${faMoney(r.realized_pnl)}</td>
      <td class="small-note">${faDate(r.executed_at, true)}</td>
    </tr>`).join('');
  }
  renderPnlChart(data.realized_by_symbol);

  const port = await apiFetch('/api/portfolio');
  if (port.data && port.data.ok) {
    setPnl('pnl-unrealized', 'kpi-unrealized-box', port.data.unrealized_pnl);
  }
}

function renderPnlChart(bySymbol) {
  const el = document.getElementById('pnl-chart');
  if (!el || typeof Chart === 'undefined') return;
  const t = chartTheme();
  const entries = Object.entries(bySymbol);
  const chartData = {
    labels: entries.map(([sym]) => sym),
    datasets: [{
      label: 'سود/زیان محقق (ریال)',
      data: entries.map(([, v]) => v),
      backgroundColor: entries.map(([, v]) => (v >= 0 ? t.success : t.danger)),
      borderRadius: 6,
    }],
  };
  if (pnlChart) { pnlChart.data = chartData; pnlChart.update(); return; }
  pnlChart = new Chart(el, {
    type: 'bar', data: chartData,
    options: {
      plugins: { legend: { display: false } },
      scales: {
        x: { ticks: { color: t.text, font: { family: 'Vazirmatn' } }, grid: { color: t.grid } },
        y: { ticks: { color: t.text, font: { family: 'Vazirmatn' } }, grid: { color: t.grid } },
      },
    },
  });
}

document.addEventListener('DOMContentLoaded', () => {
  loadPnl();
  setInterval(loadPnl, 8000);
});
