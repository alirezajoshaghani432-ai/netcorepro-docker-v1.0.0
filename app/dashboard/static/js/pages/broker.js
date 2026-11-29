/* broker.js - broker connection page (Mofid EasyTrader live integration) */
function setText(id, value) {
  const el = document.getElementById(id);
  if (el) el.textContent = value;
}

async function loadBrokerInfo() {
  const { data } = await apiFetch('/api/broker/info');
  if (!data || !data.ok) return;
  const providerFa = { simulator: 'شبیه‌ساز', mofid: 'مفید (EasyTrader MTS)', generic: 'سفارشی' };
  setText('bk-provider', providerFa[data.provider] || escapeHtml(data.provider));
  setText('bk-connected', data.connected ? 'متصل' : 'قطع');
  setText('bk-rate', faNum(data.rate_limit_per_sec));
  const tokenRow = data.provider === 'mofid'
    ? (data.token_ready
        ? `<span class="status-badge s-success">توکن تنظیم شده است</span>` +
          (data.token_minutes_left != null
            ? ` · ${faNum(data.token_minutes_left)} دقیقه تا انقضا` : '')
        : `<span class="status-badge s-danger">توکن تنظیم نشده</span>`)
    : '-';
  const rows = [
    ['آداپتر فعال', data.adapter],
    ['حالت پیکربندی', data.configured ? 'بروکر واقعی' : 'شبیه‌ساز'],
    ['آدرس پایه API', data.api_base_url ? `<span class="mono">${escapeHtml(data.api_base_url)}</span>` : '-'],
    ['مهلت پاسخ (timeout)', faNum(data.timeout_sec) + ' ثانیه'],
    ['محدودیت نرخ', faNum(data.rate_limit_per_sec) + ' درخواست/ثانیه'],
    ['وضعیت توکن', tokenRow],
    ['اجازه ثبت خارج از پنجره', data.allow_outside_window ? 'بله (غیرتوصیه‌شده)' : 'خیر'],
  ];
  document.getElementById('broker-config-tbody').innerHTML = rows
    .map(([k, v]) => `<tr><td class="muted">${k}</td><td><b>${v}</b></td></tr>`).join('');
}

async function testBroker() {
  const box = document.getElementById('broker-test-result');
  box.textContent = 'در حال آزمون اتصال...';
  const { data } = await apiPost('/api/broker/test');
  if (data && data.ok) {
    setText('bk-connected', data.connected ? 'متصل' : 'قطع');
    if (data.balance) {
      setText('bk-cash', faMoneyRial(data.balance.cash));
      setText('bk-available', faMoneyRial(data.balance.available));
    }
    let extra = '';
    if (data.mofid) {
      const m = data.mofid;
      extra += `<div class="small-note mt-1">`
        + `پنجره معاملات: <b>${m.window_open ? 'باز' : 'بسته'}</b>`
        + ` (${escapeHtml(m.window_message || '')})`;
      if (m.token_minutes_left != null) {
        extra += ` · توکن: ${faNum(m.token_minutes_left)} دقیقه مانده`;
      }
      if (m.open_orders != null) {
        extra += ` · سفارش‌های باز کارگزار: ${faNum(m.open_orders)}`;
      }
      if (m.clock_offset_ms != null) {
        extra += ` · اختلاف ساعت سرور: ${faNum(m.clock_offset_ms)} ms`;
      }
      extra += '</div>';
    }
    box.innerHTML = `<div class="alert-box">
      ${data.connected ? 'اتصال برقرار است' : 'اتصال برقرار نشد'} -
      احراز هویت: ${data.authenticated ? 'موفق' : 'ناموفق'} -
      تأخیر: ${faNum(data.latency_ms)} ms
      <div class="small-note mt-1">${escapeHtml(data.message || '')}</div>
      ${extra}
    </div>`;
  } else {
    box.innerHTML = `<div class="alert-box danger">${escapeHtml((data && data.message) || 'آزمون ناموفق بود')}</div>`;
  }
}

/* ---- live market data from Mofid's public Bourse View gateway ---- */
async function loadMofidMarket() {
  const tbody = document.getElementById('mofid-market-tbody');
  if (!tbody) return;
  const { data } = await apiFetch('/api/broker/market');
  if (!data || !data.ok) {
    tbody.innerHTML = `<tr><td colspan="7" class="muted">${escapeHtml((data && data.message) || 'دریافت ناموفق')}</td></tr>`;
    return;
  }
  if (data.gateway) {
    setText('bk-gateway', `درگاه بازار: ${data.gateway.ok ? 'متصل' : 'قطع'} · تأخیر ${faNum(data.gateway.latency_ms)} ms`);
  }
  if (!data.stocks || !data.stocks.length) {
    tbody.innerHTML = '<tr><td colspan="7" class="muted">داده‌ای برای نمادهای فعال یافت نشد</td></tr>';
    return;
  }
  tbody.innerHTML = data.stocks.map(s => {
    const chg = s.change_pct;
    const chgHtml = chg == null ? '-' :
      `<span class="${chg >= 0 ? 'value-pos' : 'value-neg'}">${chg >= 0 ? '+' : ''}${faNum(chg)}٪</span>`;
    return `<tr>
      <td><b>${escapeHtml(s.symbol)}</b></td>
      <td>${faNum(s.last ?? s.close)}</td>
      <td>${faNum(s.prev_close)}</td>
      <td>${chgHtml}</td>
      <td>${faNum(s.low_allowed)}</td>
      <td>${faNum(s.high_allowed)}</td>
      <td class="mono small-note">${escapeHtml(s.isin)}</td>
    </tr>`;
  }).join('');
}

document.addEventListener('DOMContentLoaded', () => {
  loadBrokerInfo();
  loadMofidMarket();
  document.getElementById('btn-broker-test').addEventListener('click', testBroker);
  setInterval(loadBrokerInfo, 5000);
  setInterval(loadMofidMarket, 10000);
});
