/* portfolio.js - portfolio positions & composition */
let portfolioChart = null;

async function loadPortfolio() {
  const { data } = await apiFetch('/api/portfolio');
  if (!data || !data.ok) return;
  setText('pf-market', faMoneyRial(data.market_value));
  setText('pf-cost', faMoneyRial(data.invested_cost));
  setText('pf-unreal', faMoneyRial(data.unrealized_pnl));
  setText('pf-real', faMoneyRial(data.realized_pnl));
  document.getElementById('pf-unreal-box').classList.toggle('value-pos', data.unrealized_pnl >= 0);
  document.getElementById('pf-unreal-box').classList.toggle('value-neg', data.unrealized_pnl < 0);
  document.getElementById('pf-real-box').classList.toggle('value-pos', data.realized_pnl >= 0);
  document.getElementById('pf-real-box').classList.toggle('value-neg', data.realized_pnl < 0);

  const counts = await apiFetch('/api/summary');
  if (counts.data && counts.data.ok) {
    const pc = counts.data.portfolio;
    setText('pf-trades', faNum(pc.total_trades));
    setText('pf-trades-sub', `خرید: ${faNum(pc.buy_trades)} | فروش: ${faNum(pc.sell_trades)}`);
  }

  const tbody = document.getElementById('positions-tbody');
  if (!data.positions.length) {
    tbody.innerHTML = '<tr><td colspan="7" class="muted">موقعیت بازی وجود ندارد</td></tr>';
  } else {
    tbody.innerHTML = data.positions.map((p) => `<tr>
      <td><b>${escapeHtml(p.symbol)}</b></td>
      <td class="num">${faNum(p.quantity)}</td>
      <td class="num">${faMoney(p.avg_price)}</td>
      <td class="num">${faMoney(p.current_price)}</td>
      <td class="num">${faMoney(p.market_value)}</td>
      <td class="num ${p.unrealized_pnl >= 0 ? 'side-buy' : 'side-sell'}">${faMoney(p.unrealized_pnl)}</td>
      <td class="num">${faNum(p.unrealized_pnl_pct.toFixed(1))}٪</td>
    </tr>`).join('');
  }
  renderComposition(data.positions);
}

function renderComposition(positions) {
  const el = document.getElementById('portfolio-chart');
  if (!el || typeof Chart === 'undefined') return;
  const t = chartTheme();
  const palette = [t.accent, t.success, t.warning, t.danger, '#6c5ce7', '#00b8d4'];
  const chartData = {
    labels: positions.map((p) => p.symbol),
    datasets: [{
      data: positions.map((p) => p.market_value),
      backgroundColor: positions.map((_, i) => palette[i % palette.length]),
      borderWidth: 0,
    }],
  };
  if (portfolioChart) { portfolioChart.data = chartData; portfolioChart.update(); return; }
  portfolioChart = new Chart(el, {
    type: 'pie', data: chartData,
    options: {
      plugins: { legend: { position: 'bottom', labels: { color: t.text, font: { family: 'Vazirmatn' } } } },
    },
  });
}

function setText(id, value) {
  const el = document.getElementById(id);
  if (el) el.textContent = value;
}

document.addEventListener('DOMContentLoaded', () => {
  loadPortfolio();
  setInterval(loadPortfolio, 6000);
});
