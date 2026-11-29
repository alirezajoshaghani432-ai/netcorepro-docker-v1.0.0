/* network.js - network monitoring */
let latencyChart = null;
const METRIC_FA = {
  latency_ms: 'تأخیر', public_ip: 'IP عمومی', connectivity: 'اتصال',
  api_response_ms: 'پاسخ API', dns: 'DNS',
};

function setText(id, value) {
  const el = document.getElementById(id);
  if (el) el.textContent = value;
}

async function loadNetwork() {
  const { data } = await apiFetch('/api/network');
  if (!data || !data.ok) return;
  if (data.last) {
    setText('nw-connectivity', data.last.connected ? 'برقرار' : 'قطع');
    setText('nw-current-ip', data.last.public_ip || '-');
    setText('nw-latency', data.last.latency_ms ? faNum(data.last.latency_ms) + ' ms' : '-');
  }
  setText('nw-fixed-ip', data.configured_ip || 'تنظیم نشده');
  const match = data.last && data.configured_ip
    ? (data.last.public_ip === data.configured_ip)
    : null;
  setText('nw-match', match === null ? '-' : (match ? 'تطبیق کامل' : 'عدم تطبیق'));
  const box = document.getElementById('nw-match-box');
  if (box) {
    box.classList.toggle('value-pos', match === true);
    box.classList.toggle('value-neg', match === false);
  }

  const latency = data.recent.filter((m) => m.metric === 'latency_ms'
    && m.ok === 1).slice(0, 30).reverse();
  renderLatencyChart(latency.map((m) => Number(m.value)));

  const tbody = document.getElementById('metrics-tbody');
  if (!data.recent.length) {
    tbody.innerHTML = '<tr><td colspan="4" class="muted">داده‌ای ثبت نشده است</td></tr>';
  } else {
    tbody.innerHTML = data.recent.map((m) => `<tr>
      <td>${METRIC_FA[m.metric] || escapeHtml(m.metric)}</td>
      <td class="mono">${escapeHtml(m.value || '-')}</td>
      <td>${m.ok ? '<span class="status-badge s-success">سالم</span>' : '<span class="status-badge s-danger">مشکل</span>'}</td>
      <td class="small-note">${faDate(m.recorded_at, true)}</td>
    </tr>`).join('');
  }
}

function renderLatencyChart(values) {
  const el = document.getElementById('latency-chart');
  if (!el || typeof Chart === 'undefined') return;
  const t = chartTheme();
  const chartData = {
    labels: values.map((_, i) => faNum(i + 1)),
    datasets: [{
      label: 'تأخیر (ms)',
      data: values,
      borderColor: t.accent,
      backgroundColor: 'transparent',
      tension: .3,
      pointRadius: 2,
    }],
  };
  if (latencyChart) { latencyChart.data = chartData; latencyChart.update(); return; }
  latencyChart = new Chart(el, {
    type: 'line', data: chartData,
    options: {
      plugins: { legend: { labels: { color: t.text, font: { family: 'Vazirmatn' } } } },
      scales: {
        x: { ticks: { color: t.text, font: { family: 'Vazirmatn' } }, grid: { color: t.grid } },
        y: { ticks: { color: t.text, font: { family: 'Vazirmatn' } }, grid: { color: t.grid } },
      },
    },
  });
}

document.addEventListener('DOMContentLoaded', () => {
  loadNetwork();
  setInterval(loadNetwork, 6000);
  document.getElementById('btn-refresh-network').addEventListener('click', loadNetwork);
  document.getElementById('btn-diagnose').addEventListener('click', async () => {
    const box = document.getElementById('diagnose-result');
    box.textContent = 'در حال اجرای تشخیص کامل...';
    const { data } = await apiPost('/api/network/diagnose');
    if (data && data.ok) {
      box.innerHTML = `<div class="alert-box">
        اتصال: ${data.connected ? 'برقرار' : 'قطع'} |
        IP عمومی: <span class="mono">${escapeHtml(data.public_ip || '-')}</span> |
        تأخیر: ${faNum(data.latency_ms)} ms |
        DNS: ${escapeHtml(data.dns_status || '-')}
      </div>`;
    } else {
      box.innerHTML = `<div class="alert-box danger">${escapeHtml((data && data.message) || 'تشخیص ناموفق بود')}</div>`;
    }
    loadNetwork();
  });
  document.getElementById('btn-save-ip').addEventListener('click', async () => {
    const ip = document.getElementById('fixed-ip-input').value.trim();
    const { data } = await apiPost('/api/network/ip', { ip });
    toast(data && data.ok ? 'IP ثابت ذخیره شد' : ((data && data.message) || 'ذخیره ناموفق'),
          data && data.ok ? 'success' : 'danger');
    loadNetwork();
  });
  if (TTP.socket) TTP.socket.on('network_update', loadNetwork);
});
