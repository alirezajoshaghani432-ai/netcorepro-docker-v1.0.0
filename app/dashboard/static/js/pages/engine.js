/* engine.js - trading engine control & simulator scenarios */
const SCENARIO_STATE = { running: false };

function renderEmergency(engine) {
  const wrap = document.getElementById('emergency-banner-wrap');
  if (engine.state === 'emergency') {
    wrap.innerHTML = '<div class="emergency-banner">توقف اضطراری فعال است - ثبت سفارش جدید مسدود شده است. برای ادامه، توقف اضطراری را رفع کنید.</div>';
  } else {
    wrap.innerHTML = '';
  }
}

async function loadEngine() {
  const { data } = await apiFetch('/api/bot/status');
  if (!data || !data.ok) return;
  const e = data.engine;
  setEngineState(e);
  renderEmergency(e);
  setText('w-state', ENGINE_LABELS[e.state] || e.state);
  setText('w-count', faNum(e.stocks.length));
  setText('w-broker', e.broker_connected ? 'متصل' : 'قطع');
  setText('w-mode', e.mode === 'live' ? 'واقعی' : 'شبیه‌ساز');
  const tbody = document.getElementById('workers-tbody');
  if (!e.stocks.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="muted">کارگری در حال اجرا نیست</td></tr>';
    return;
  }
  tbody.innerHTML = e.stocks.map((s) => `<tr>
    <td><b>${escapeHtml(s.symbol)}</b></td>
    <td>${PHASE_FA[s.phase] || s.phase}</td>
    <td>${s.order ? statusBadge(s.order.status) : '-'}</td>
    <td class="small-note">${s.submitted_at ? faDate(s.submitted_at, true) : '-'}</td>
    <td class="small-note">${escapeHtml(s.last_error || '')}</td>
  </tr>`).join('');
}

function setText(id, value) {
  const el = document.getElementById(id);
  if (el) el.textContent = value;
}

async function engineAction(url, body, confirmMsg) {
  if (confirmMsg && !confirmAction(confirmMsg)) return;
  const { data } = await apiPost(url, body || {});
  const box = document.getElementById('engine-result');
  if (data && data.ok) {
    toast(data.message || 'انجام شد', 'success');
    if (box) box.innerHTML = '';
  } else {
    const msg = (data && data.message) || 'عملیات ناموفق بود';
    toast(msg, 'danger');
    if (box) box.innerHTML = `<div class="alert-box danger">${escapeHtml(msg)}</div>`;
  }
  loadEngine();
}

async function runScenarios() {
  if (SCENARIO_STATE.running) return;
  SCENARIO_STATE.running = true;
  const tbody = document.getElementById('scenarios-tbody');
  tbody.innerHTML = '<tr><td colspan="4" class="muted">در حال اجرای ۱۱ سناریو... (حدود یک دقیقه)</td></tr>';
  const { data } = await apiPost('/api/scenarios/run');
  SCENARIO_STATE.running = false;
  if (!data || !data.ok) {
    tbody.innerHTML = `<tr><td colspan="4" class="muted">${escapeHtml((data && data.message) || 'اجرای سناریوها ناموفق بود')}</td></tr>`;
    return;
  }
  tbody.innerHTML = data.results.map((r, i) => `<tr>
    <td class="mono">${i + 1}</td>
    <td>${escapeHtml(r.name)}</td>
    <td>${r.passed ? '<span class="status-badge s-success">موفق</span>' : '<span class="status-badge s-danger">ناموفق</span>'}</td>
    <td class="small-note">${escapeHtml(r.detail || '')}</td>
  </tr>`).join('');
  toast(`سناریوها: ${faNum(data.passed)}/${faNum(data.total)} موفق`,
        data.passed === data.total ? 'success' : 'warning');
}

document.addEventListener('DOMContentLoaded', () => {
  loadEngine();
  setInterval(loadEngine, 2500);
  document.getElementById('btn-start').addEventListener('click', () => {
    const mode = document.getElementById('start-mode').value;
    if (mode === 'live') {
      engineAction('/api/bot/start', { mode: 'live', confirmed: true },
        'شروع معاملات واقعی با پول واقعی را تأیید می‌کنید. مطمئن هستید؟');
    } else {
      engineAction('/api/bot/start', { mode: 'simulation' });
    }
  });
  document.getElementById('btn-stop').addEventListener('click', () => engineAction('/api/bot/stop'));
  document.getElementById('btn-emergency').addEventListener('click',
    () => engineAction('/api/bot/emergency-stop', {}, 'توقف اضطراری فعال شود؟'));
  document.getElementById('btn-clear-emergency').addEventListener('click',
    () => engineAction('/api/bot/clear-emergency'));
  document.getElementById('btn-run-scenarios').addEventListener('click', runScenarios);
  if (TTP.socket) {
    TTP.socket.on('engine_state', loadEngine);
    TTP.socket.on('notification', () => loadEngine());
  }
});
