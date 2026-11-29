import { getAllSettings, resolveSiteBaseUrl, toAbsoluteUrl } from '../../utils/helpers.js';
import { ncImg } from '../../utils/img.js';
import { getBlocks, getHomePages } from '../../api/content.js';
import { getChannels, primaryChannel } from '../../utils/contact.js';
import db from '../../db/index.js';
import { hiddenCategoryIds, catVisSql } from '../../utils/catvis.js';

/**
 * SARV (سِرو) — premium fashion storefront layout.
 * Self-hosted assets. NO external CDN.
 * All files are served from /static/* by the same Hono server.
 */
// Bump ASSET_V on every CSS/JS change: /static/* is served with
// "immutable, max-age=1y", so without a version query browsers keep
// the old files forever.
export const ASSET_V = '20261128c';
/**
 * The storefront loads ONE render-blocking stylesheet (`nc-site.min.css`,
 * built by `scripts/perf/build_css.py`): fonts + FA subset + Tailwind + app.css
 * + fashion.css (SARV design layer). /admin/* keeps the legacy head.
 */
const LOCAL_HEAD = `
<link rel="preload" href="/static/fonts/vazirmatn/Vazirmatn-var.sub.woff2?v=${ASSET_V}" as="font" type="font/woff2" crossorigin>
<link rel="preload" href="/static/webfonts/fa-solid-900.sub.woff2?v=${ASSET_V}" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="/static/css/nc-site.min.css?v=${ASSET_V}">
<script src="/static/js/axios.min.js" defer></script>
`;

/**
 * bidi-safe product counts: label and count are separate flex boxes.
 */
function faDigits(n) {
    return String(n).replace(/[0-9]/g, d => '۰۱۲۳۴۵۶۷۸۹'[+d]);
}

function getNavCategories() {
    try {
        const all = db.prepare(`SELECT id, parent_id, name, slug, icon FROM categories
                                WHERE COALESCE(show_in_menu, 1) = 1
                                ORDER BY sort_order, name`).all()
            .filter((h => c => !h.has(c.id))(hiddenCategoryIds())); // inactive categories never appear in the menu
        const roots = all.filter(c => !c.parent_id);
        const byParent = {};
        for (const c of all) {
            if (c.parent_id) {
                (byParent[c.parent_id] = byParent[c.parent_id] || []).push(c);
            }
        }
        const countStmt = db.prepare(`SELECT COUNT(*) AS n FROM products WHERE status = 'active'${catVisSql('category_id')} AND category_id IN (SELECT id FROM categories WHERE id = ? OR parent_id = ?)`);
        return roots.map(r => ({
            ...r,
            children: (byParent[r.id] || []).map(ch => ({ ...ch, count: countStmt.get(ch.id, ch.id).n })),
            count: countStmt.get(r.id, r.id).n
        }));
    } catch { return []; }
}

// SARV: brands have no logo files — render as elegant text chips
function getNavBrands() {
    try {
        return db.prepare("SELECT name, slug FROM brands ORDER BY id LIMIT 8").all();
    } catch { return []; }
}
export function siteLayout(opts, content) {
    const settings = getAllSettings();
    const siteName = settings.site_name || 'سِرو';
    const tagline = settings.site_tagline || 'مد و پوشاک';
    // Brand logo: admin-uploaded one wins, otherwise the bundled default.
    const logoSrc = settings.site_logo || '/static/images/logo.png';
    const logoNum = (v, d, lo, hi) => { const n = parseInt(v, 10); return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : d; };
    const logoStyle = `--nc-logo-h:${logoNum(settings.logo_height, 56, 24, 140)}px;--nc-logo-y:${logoNum(settings.logo_offset_y, 0, -40, 40)}px;--nc-logo-hm:${logoNum(settings.logo_height_mobile, 40, 20, 90)}px`;
    const logoDims = settings.site_logo ? '' : 'width="120" height="120"';
  // e-Namad link: editable from the admin settings; empty value hides the seal.
  const enamadUrl = ((settings.enamad_url ?? '') + '').trim();
    const desc = opts.description || settings.site_description || '';
    const path = opts.currentPath || '/';
    const phone = settings.phone || '۰۲۱-۹۱۰۰۹۱۰۰';
    const navCats = getNavCategories();
    const navBrands = getNavBrands();
    // F1: every contact/chat button below is data-driven from /admin/settings
    const channels = getChannels(settings);
    const expert = primaryChannel(settings);
    const callCh = channels.find(c => c.key === 'call') || channels.find(c => c.key === 'mobile');
    const telHref = callCh ? callCh.href : 'tel:' + String(phone).replace(/[^+0-9]/g, '');
    const expertLabel = (settings.chan_expert_label || '').trim() || 'مشاورهٔ استایل';
    const chanLink = (c, cls) => `<a href="${escapeAttr(c.href)}"${c.external ? ' target="_blank" rel="noopener"' : ''} class="${cls}" aria-label="${escapeAttr(c.label)}"><i class="${c.icon}"></i></a>`;

    const isActive = (p) => path === p || (p !== '/' && path.startsWith(p));
    const topNav = (href, label, icon) => `<a href="${href}" class="nc-topnav-link ${isActive(href) ? 'is-active' : ''}">${icon ? `<i class="fas ${icon} ml-1.5 text-[12px]"></i>` : ''}${label}</a>`;

    const baseUrl = resolveSiteBaseUrl(settings, opts.reqOrigin || '');
    const cleanSiteSuffix = ` | ${siteName}`;
    const rawTitle = String(opts.title || '').trim();
    const fullTitle = rawTitle.endsWith(cleanSiteSuffix) ? rawTitle : `${rawTitle}${cleanSiteSuffix}`;
    const ogTitle = fullTitle;
    const ogDesc = (desc || 'فروشگاه آنلاین مد و پوشاک سِرو — خرید مانتو، پیراهن، تی‌شرت، شلوار، کفش و اکسسوری با ضمانت اصالت').replace(/\s+/g, ' ').trim();
    const rawOgImage = opts.ogImage || settings.og_image || '/static/images/og-default.png';
    const safeOgImageRel = /\.svg(\?|$)/i.test(String(rawOgImage)) ? '/static/images/og-default.png' : rawOgImage;
    const ogImageAbs = toAbsoluteUrl(safeOgImageRel, baseUrl);
    const ogType = opts.ogType || 'website';
    const metaKeywords = opts.keywords ? `<meta name="keywords" content="${escapeAttr(opts.keywords)}">` : '';
    const canonicalHref = opts.canonicalUrl || (baseUrl ? baseUrl + path : path);
    const canonicalTag = `<link rel="canonical" href="${escapeAttr(canonicalHref)}">`;
    const ogUrlTag = `<meta property="og:url" content="${escapeAttr(canonicalHref)}">`;
    const jsonLdSafe = opts.jsonLd ? JSON.stringify(opts.jsonLd).replace(/</g, '\\u003c').replace(/>/g, '\\u003e').replace(/&/g, '\\u0026') : '';
    const jsonLdTag = jsonLdSafe ? `<script type="application/ld+json">${jsonLdSafe}</script>` : '';

    return `<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
${opts.torobHead ? opts.torobHead + '\n' : ''}<meta name="theme-color" content="#17161a">
<title>${escapeHtml(fullTitle)}</title>
<meta name="description" content="${escapeHtml(ogDesc)}">
<meta name="robots" content="index, follow">${metaKeywords}
<meta name="format-detection" content="telephone=no">
<meta property="og:type" content="${escapeAttr(ogType)}">
<meta property="og:site_name" content="${escapeHtml(siteName)}">
<meta property="og:title" content="${escapeHtml(ogTitle)}">
<meta property="og:description" content="${escapeHtml(ogDesc)}">
<meta property="og:image" content="${escapeAttr(ogImageAbs)}">
${ogUrlTag}
<meta property="og:locale" content="fa_IR">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="${escapeHtml(ogTitle)}">
<meta name="twitter:description" content="${escapeHtml(ogDesc)}">
<meta name="twitter:image" content="${escapeAttr(ogImageAbs)}">
${canonicalTag}${jsonLdTag}
<link rel="icon" type="image/png" sizes="32x32" href="/static/images/favicon-32.png">
<link rel="icon" type="image/png" sizes="192x192" href="/static/images/favicon-192.png">
<link rel="apple-touch-icon" href="/static/images/apple-touch-icon.png">
${LOCAL_HEAD}
${opts.extraHead || ''}
<script>
  /* ncpReady(cb): run cb only after the site runtime (window.NCPCart from site.js,
     loaded with defer) is available. Inline page scripts execute before deferred
     scripts, so calling NCPCart directly at parse time throws
     "Cannot read properties of undefined". This guard waits for readiness. */
  (function () {
    window.ncpReady = function (cb) {
      if (typeof cb !== 'function') return;
      function ready() { return window.NCPCart && typeof window.NCPCart.get === 'function'; }
      function run() {
        if (ready()) { try { cb(); } catch (e) { console.error('[ncpReady]', e); } return true; }
        return false;
      }
      if (run()) return;
      var tries = 0;
      var timer = setInterval(function () {
        if (run() || ++tries > 100) clearInterval(timer); // up to ~5s
      }, 50);
      // also hook DOMContentLoaded (fires after deferred scripts complete)
      document.addEventListener('DOMContentLoaded', function () { if (ready()) { clearInterval(timer); run(); } });
    };
  })();
</script>
</head>
<body class="${opts.bodyClass || ''} nc-body">

<a href="#main-content" class="skip-link">پرش به محتوای اصلی</a>

<!-- ===== Announcement / promo bar ===== -->
<div class="nc-announce">
  <div class="nc-container nc-announce-inner">
    <span><i class="fas fa-truck-fast"></i> ارسال رایگان برای خرید بالای ۳٬۰۰۰٬۰۰۰ تومان</span>
    <span class="nc-announce-sep"></span>
    <span><i class="fas fa-rotate-left"></i> تعویض سایز تا ۷ روز</span>
    <a href="/products?sort=discount" class="nc-announce-hot"><i class="fas fa-bolt"></i> حراج پایان فصل — تا ۴۰٪</a>
  </div>
</div>

<!-- ===== Top utility bar (desktop) ===== -->
<div class="nc-topbar">
  <div class="nc-container nc-topbar-inner">
    <div class="flex items-center gap-5">
      <span class="nc-topbar-item"><i class="far fa-clock"></i> شنبه تا پنجشنبه، ساعت ۱۰ تا ۲۰ پاسخگوی شما هستیم</span>
    </div>
    <div class="flex items-center gap-5">
      ${expert ? `<a href="${escapeAttr(expert.href)}"${expert.external ? ' target="_blank" rel="noopener"' : ''} class="nc-topbar-item"><i class="far fa-comment-dots"></i> ${escapeHtml(expertLabel)}</a>` : ''}
      <a href="${escapeAttr(telHref)}" class="nc-topbar-item"><i class="fas fa-phone-volume"></i> ${escapeHtml(phone)}</a>
    </div>
  </div>
</div>

<!-- ===== Main header ===== -->
<header class="nc-header" role="banner">
  <div class="nc-container nc-header-inner">
    <!-- right: logo -->
    <a href="/" class="nc-logo nc-logo--img" style="${logoStyle}" aria-label="صفحه اصلی ${escapeHtml(siteName)}">
      ${ncImg(logoSrc, { alt: siteName, cls: 'nc-logo-img', sizes: '120px', ratio: false, loading: 'eager', fetchpriority: 'high', attrs: logoDims })}
    </a>

    <!-- center: search -->
    <form class="nc-search" id="nc-search-form" role="search">
      <button type="submit" class="nc-search-btn" aria-label="جستجو"><i class="fas fa-search"></i></button>
      <input id="nc-search-input" type="text" name="q" placeholder="جستجوی محصول، برند یا رنگ..." autocomplete="off" aria-label="جستجوی محصول">
    </form>

    <!-- sale badge (desktop) -->
    <a href="/products?sort=discount" class="nc-offer-badge">
      <span class="nc-offer-icon"><i class="fas fa-percent"></i></span>
      <span class="nc-offer-text"><b>حراج پایان فصل</b><i>تا ۴۰٪ تخفیف</i></span>
    </a>

    <!-- left: actions -->
    <div class="nc-actions">
      <a href="/account" class="nc-icon-btn nc-hide-mobile" title="علاقه‌مندی‌ها" aria-label="علاقه‌مندی‌ها"><i class="far fa-heart"></i></a>
      <a href="/cart" class="nc-icon-btn nc-cart-btn" title="سبد خرید" aria-label="سبد خرید">
        <i class="fas fa-shopping-bag"></i>
        <span id="cart-count" class="nc-cart-badge hidden">0</span>
      </a>
      <div id="header-user-area" class="nc-hide-mobile"></div>
    </div>
  </div>

  <!-- ===== Nav row (desktop) ===== -->
  <nav class="nc-navrow nc-hide-mobile" role="navigation" aria-label="منوی اصلی">
    <div class="nc-container nc-navrow-inner">
      <div class="nc-cats" id="nc-cats">
        <button class="nc-cats-btn" id="nc-cats-btn" aria-haspopup="true" aria-expanded="false">
          <i class="fas fa-bars"></i> همهٔ دسته‌بندی‌ها <i class="fas fa-chevron-down text-[11px] mr-1"></i>
        </button>
        <div class="nc-cats-menu nc-megamenu nc-megaboard" id="nc-cats-menu">
          <div class="nc-megaboard-cols">
            ${navCats.map(c => `
            <div class="nc-megacol">
              <a href="/products?category=${escapeAttr(c.slug)}" class="nc-megacol-head">${escapeHtml(c.name)}</a>
              <ul class="nc-megacol-links">
                ${(c.children || []).map(sc => `<li><a href="/products?category=${escapeAttr(sc.slug)}"><span class="nc-megalabel">${escapeHtml(sc.name)}</span>${sc.count ? `<span class="nc-megacount">${faDigits(sc.count)}</span>` : ''}</a></li>`).join('')}
                <li class="more"><a href="/products?category=${escapeAttr(c.slug)}"><span class="nc-megalabel">مشاهده همه</span> <i class="fas fa-angle-left"></i></a></li>
              </ul>
            </div>`).join('')}
          </div>
          ${navBrands.length ? `<div class="nc-megaboard-brands">${navBrands.map(b => `<a href="/products?brand=${escapeAttr(b.slug)}" title="${escapeAttr(b.name)}"><span>${escapeHtml(b.name)}</span></a>`).join('')}</div>` : ''}
        </div>
      </div>
      <div class="nc-topnav">
        ${topNav('/products?category=women', 'زنانه')}
        ${topNav('/products?category=men', 'مردانه')}
        ${topNav('/products?category=shoes', 'کفش')}
        ${topNav('/products?category=accessories', 'اکسسوری')}
        ${topNav('/products?sort=discount', 'حراج')}
        ${topNav('/products?sort=newest', 'تازه‌ها')}
        ${getHomePages(true).map(h => topNav('/h/' + h.slug, h.title)).join('')}
        ${topNav('/blog', 'مجله')}
        ${topNav('/about', 'دربارهٔ سِرو')}
        ${topNav('/contact', 'تماس')}
      </div>
      <a href="${escapeAttr(telHref)}" class="nc-navphone"><i class="fas fa-phone"></i> ${escapeHtml(phone)}</a>
    </div>
  </nav>

  <!-- ===== Mobile top bar ===== -->
  <div class="nc-mobilebar nc-show-mobile">
    <button id="mobile-menu-btn" class="nc-icon-btn" aria-label="منو"><i class="fas fa-bars"></i></button>
    <a href="/" class="nc-mobile-logo" style="${logoStyle}" aria-label="${escapeAttr(siteName)}">${ncImg(logoSrc, { alt: siteName, cls: 'nc-mobile-logo-img', sizes: '60px', ratio: false, loading: 'eager', attrs: logoDims })}</a>
    <div class="nc-mobilebar-actions">
      <a href="/cart" class="nc-icon-btn" aria-label="سبد خرید"><i class="fas fa-shopping-bag"></i><span id="cart-count-m2" class="nc-cart-badge hidden">0</span></a>
      <a href="/account" class="nc-icon-btn" aria-label="حساب کاربری"><i class="far fa-user"></i></a>
    </div>
  </div>
  <form class="nc-search nc-search-mobile nc-show-mobile" id="nc-search-form-m" role="search">
    <button type="submit" class="nc-search-btn" aria-label="جستجو"><i class="fas fa-search"></i></button>
    <input type="text" name="q" placeholder="جستجوی محصول، برند یا رنگ..." autocomplete="off" aria-label="جستجوی محصول">
  </form>
</header>

<!-- ===== Mobile drawer ===== -->
<div id="nc-drawer-overlay" class="nc-drawer-overlay"></div>
<aside id="nc-drawer" class="nc-drawer" aria-label="منوی موبایل">
  <div class="nc-drawer-head">
    <span class="nc-drawer-brand">${escapeHtml(siteName)}<small>${escapeHtml(tagline)}</small></span>
    <button id="nc-drawer-close" class="nc-icon-btn" aria-label="بستن"><i class="fas fa-times"></i></button>
  </div>
  <div id="nc-drawer-user" class="nc-drawer-user"></div>
  <div class="nc-drawer-section-title">دسته‌بندی‌ها</div>
  <div class="nc-drawer-cats">
    ${navCats.map(c => `<a href="/products?category=${escapeAttr(c.slug)}" class="nc-drawer-link"><i class="fas ${escapeAttr(c.icon || 'fa-shirt')} ml-2"></i>${escapeHtml(c.name)}</a>`).join('')}
  </div>
  <div class="nc-drawer-section-title">دسترسی سریع</div>
  <a href="/products" class="nc-drawer-link"><i class="fas fa-bag-shopping ml-2"></i>همهٔ محصولات</a>
  <a href="/products?sort=discount" class="nc-drawer-link"><i class="fas fa-bolt ml-2"></i>حراج پایان فصل</a>
  <a href="/blog" class="nc-drawer-link"><i class="fas fa-newspaper ml-2"></i>مجلهٔ سِرو</a>
  <a href="/about" class="nc-drawer-link"><i class="fas fa-circle-info ml-2"></i>دربارهٔ سِرو</a>
  <a href="/contact" class="nc-drawer-link"><i class="fas fa-envelope ml-2"></i>تماس با ما</a>
  <a href="/terms" class="nc-drawer-link"><i class="fas fa-rotate-left ml-2"></i>ارسال و بازگشت کالا</a>
  ${channels.length ? `
  <div class="nc-drawer-section-title">${escapeHtml(expertLabel)}</div>
  <div class="nc-drawer-chans">
    ${channels.map(c => `<a href="${escapeAttr(c.href)}"${c.external ? ' target="_blank" rel="noopener"' : ''} class="nc-chan-chip ${c.cls}"><i class="${c.icon}"></i><span>${escapeHtml(c.display || c.label)}</span></a>`).join('')}
  </div>` : ''}
</aside>

<main id="main-content" class="flex-1" role="main" tabindex="-1">
${content}
</main>

<!-- ===== Footer ===== -->
<footer class="nc-footer" role="contentinfo">
  <div class="nc-container nc-footer-grid">
    <div>
      <h4 class="nc-footer-title">${escapeHtml(siteName)}</h4>
      <p class="nc-footer-about">${escapeHtml(settings.footer_about || `${siteName} برند پوشاک ایرانی با تمرکز بر پارچهٔ درجه‌یک، دوخت تمیز و طراحی مینیمال. هر محصول پیش از ارسال کنترل کیفی می‌شود.`)}</p>
      <div class="nc-footer-social">
        ${channels.map(c => chanLink(c, `nc-social-${c.cls}`)).join('')}
      </div>
    </div>
    <div>
      <h4 class="nc-footer-title">دسترسی سریع</h4>
      <ul class="nc-footer-links">
        ${(() => {
            const links = getBlocks('footer', 'quick_links');
            const fallback = [
                { title: 'تازه‌ترین‌ها', href: '/products?sort=newest' },
                { title: 'پرفروش‌ها', href: '/products?sort=popular' },
                { title: 'حراج پایان فصل', href: '/products?sort=discount' },
                { title: 'مجلهٔ سِرو', href: '/blog' },
                { title: 'دربارهٔ ما', href: '/about' }
            ];
            const items = links.length ? links : fallback;
            return items.map(l => `<li><a href="${escapeAttr(l.href || '#')}">${escapeHtml(l.title)}</a></li>`).join('');
        })()}
      </ul>
    </div>
    <div>
      <h4 class="nc-footer-title">راهنمای مشتریان</h4>
      <ul class="nc-footer-links">
        <li><a href="/terms">شرایط ارسال و بازگشت کالا</a></li>
        <li><a href="/terms">ضمانت اصالت محصول</a></li>
        <li><a href="/contact#faq">پرسش‌های متداول</a></li>
        <li><a href="/account">حساب کاربری</a></li>
        <li><a href="/account?tab=orders">پیگیری سفارش</a></li>
        <li><a href="/privacy">حریم خصوصی</a></li>
      </ul>
    </div>
    <div>
      <h4 class="nc-footer-title">تماس با ما</h4>
      <ul class="nc-footer-contact">
        ${settings.phone   ? `<li><i class="fas fa-phone"></i><span>${escapeHtml(settings.phone)}</span></li>` : ''}
        ${settings.email   ? `<li><i class="far fa-envelope"></i><span>${escapeHtml(settings.email)}</span></li>` : ''}
        ${settings.address ? `<li><i class="fas fa-location-dot"></i><span>${escapeHtml(settings.address)}</span></li>` : ''}
      </ul>
      <form id="newsletter-form" class="nc-newsletter">
        <input type="email" name="email" required placeholder="ایمیل خود را وارد کنید" aria-label="ایمیل">
        <button type="submit" class="nc-newsletter-btn">عضویت <i class="fas fa-arrow-left mr-1"></i></button>
      </form>
      <p class="nc-newsletter-hint">اول از همه از کالکشن‌های جدید و تخفیف‌ها باخبر شوید.</p>
    </div>
  </div>
  <div class="nc-container nc-footer-trust">
    ${enamadUrl ? `<div class="nc-enamad-box"><a href="${escapeHtml(enamadUrl)}" target="_blank" rel="noopener" title="نماد اعتماد الکترونیکی"><img src="/static/images/enamad.png" width="126" height="150" alt="نماد اعتماد الکترونیکی" decoding="async"></a></div>` : ''}
  </div>
  <div class="nc-footer-bottom">
    <span>© ${new Date().getFullYear()} ${escapeHtml(siteName)} — تمام حقوق محفوظ است.</span>
    <span>طراحی و تولید در ایران</span>
  </div>
</footer>

<!-- ===== Mobile bottom nav ===== -->
<nav class="nc-bottomnav nc-show-mobile" aria-label="ناوبری موبایل">
  <a href="/" class="nc-bottomnav-item ${path === '/' ? 'is-active' : ''}"><i class="fas fa-house"></i><span>خانه</span></a>
  <a href="/products?category=women" class="nc-bottomnav-item ${isActive('/products') ? 'is-active' : ''}"><i class="fas fa-shirt"></i><span>فروشگاه</span></a>
  <a href="/products?sort=discount" class="nc-bottomnav-item"><i class="fas fa-bolt"></i><span>حراج</span></a>
  <a href="/cart" class="nc-bottomnav-item nc-bottomnav-cart ${isActive('/cart') ? 'is-active' : ''}"><i class="fas fa-shopping-bag"></i><span id="cart-count-m" class="nc-bottomnav-badge hidden">0</span><span>سبد</span></a>
  <a href="/account" class="nc-bottomnav-item ${isActive('/account') ? 'is-active' : ''}"><i class="far fa-user"></i><span>حساب</span></a>
</nav>

<div id="toast-container" class="fixed top-24 left-4 z-[200] space-y-2" role="region" aria-live="polite" aria-label="اعلان‌ها"></div>

<script>
  document.addEventListener('DOMContentLoaded', function () {
    // mobile drawer
    var openBtn = document.getElementById('mobile-menu-btn');
    var drawer = document.getElementById('nc-drawer');
    var overlay = document.getElementById('nc-drawer-overlay');
    var closeBtn = document.getElementById('nc-drawer-close');
    function openDrawer(){ drawer.classList.add('open'); overlay.classList.add('open'); document.body.style.overflow='hidden'; }
    function closeDrawer(){ drawer.classList.remove('open'); overlay.classList.remove('open'); document.body.style.overflow=''; }
    if (openBtn) openBtn.addEventListener('click', openDrawer);
    if (closeBtn) closeBtn.addEventListener('click', closeDrawer);
    if (overlay) overlay.addEventListener('click', closeDrawer);

    // ================================================================
    // Categories mega-menu (desktop) — V4 rebuild, 2026-08-05
    // ================================================================
    var catsBtn = document.getElementById('nc-cats-btn');
    var cats = document.getElementById('nc-cats');
    if (catsBtn && cats) {
      var catsMenu = document.getElementById('nc-cats-menu');
      var closeT = null;

      function setExpanded(v){ try { catsBtn.setAttribute('aria-expanded', v ? 'true' : 'false'); } catch(e){} }
      function openCats(){
        clearTimeout(closeT);
        cats.classList.remove('nc-force-closed');
        cats.classList.add('open');
        setExpanded(true);
      }
      function closeCats(){
        clearTimeout(closeT);
        cats.classList.remove('open');
        setExpanded(false);
        var inside = false;
        try { inside = cats.matches(':hover'); } catch(e){}
        if (inside) {
          cats.classList.add('nc-force-closed');
          var release = function(){
            cats.classList.remove('nc-force-closed');
            cats.removeEventListener('mouseleave', release);
          };
          cats.addEventListener('mouseleave', release);
        }
      }
      window.NCPCloseCats = closeCats;

      catsBtn.addEventListener('click', function(e){
        e.preventDefault();
        cats.classList.contains('open') ? closeCats() : openCats();
      });
      cats.addEventListener('mouseenter', openCats);
      cats.addEventListener('mouseleave', function(){
        clearTimeout(closeT);
        closeT = setTimeout(function(){ cats.classList.remove('open'); setExpanded(false); }, 240);
      });
      if (catsMenu) {
        catsMenu.addEventListener('click', function(e){
          var a = e.target && e.target.closest ? e.target.closest('a') : null;
          if (a) closeCats();
        });
      }
      document.addEventListener('click', function(e){ if(!cats.contains(e.target)) closeCats(); });
      document.addEventListener('keydown', function(e){ if(e.key === 'Escape') closeCats(); });
    }

    // search submit -> products page
    function bindSearch(formId){
      var f = document.getElementById(formId);
      if(!f) return;
      f.addEventListener('submit', function(e){
        e.preventDefault();
        var inp = f.querySelector('input[name=q]');
        var q = (inp && inp.value || '').trim();
        location.href = '/products' + (q ? ('?q=' + encodeURIComponent(q)) : '');
      });
    }
    bindSearch('nc-search-form');
    bindSearch('nc-search-form-m');
  });
</script>
<script src="/static/js/site.js?v=${ASSET_V}" defer></script>
</body>
</html>`;
}

function escapeHtml(s) {
    if (s === null || s === undefined) return '';
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}
function escapeAttr(s) { return escapeHtml(s); }
