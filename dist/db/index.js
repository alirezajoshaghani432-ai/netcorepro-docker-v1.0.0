import { readFileSync } from 'fs';
import { join, dirname } from 'path';
import { fileURLToPath } from 'url';
const __dirname = dirname(fileURLToPath(import.meta.url));
// =====================================================================
//  Driver selection: MySQL/MariaDB (production default) or SQLite (dev)
//  DB_TYPE=mysql  -> synchronous mysql2 bridge (dist/db/mysql-sync.js)
//  DB_TYPE=sqlite -> better-sqlite3 (legacy / local development)
// =====================================================================
const SELECTED_DB = (process.env.DB_TYPE || 'mysql').toLowerCase();
let _db;
if (SELECTED_DB === 'mysql') {
    const { createMysqlSyncDb } = await import('./mysql-sync.js');
    _db = createMysqlSyncDb();
    // Initialize MySQL schema (idempotent: CREATE TABLE IF NOT EXISTS; index
    // creation errors on re-run are swallowed one-by-one)
    const mysqlSchema = readFileSync(join(__dirname, 'schema.mysql.sql'), 'utf-8');
    for (const stmt of mysqlSchema.split(';')) {
        const s = stmt.split('\n').filter((l) => !l.trim().startsWith('--')).join('\n').trim();
        if (!s)
            continue;
        try {
            _db.exec(s);
        }
        catch (e) {
            if (!/Duplicate key name|already exists|Duplicate entry/i.test(e.message))
                console.error('[db] mysql schema stmt error:', e.message.slice(0, 160));
        }
    }
}
else {
    const dbPath = process.env.DB_PATH || join(__dirname, '../../data/netcorepro.db');
    try {
        const { default: Database } = await import('better-sqlite3');
        _db = new Database(dbPath);
    }
    catch (nativeErr) {
        // Node 22+ fallback using built-in `node:sqlite` DatabaseSync when better-sqlite3 ABI differs
        const { DatabaseSync } = await import('node:sqlite');
        const raw = new DatabaseSync(dbPath);
        _db = {
            open: true,
            exec: (sql) => raw.exec(sql),
            pragma: (p) => raw.exec(`PRAGMA ${p}`),
            close: () => { try { raw.close(); } catch { } },
            prepare: (sql) => {
                const st = raw.prepare(sql);
                return {
                    get: (...args) => st.get(...args),
                    all: (...args) => st.all(...args),
                    run: (...args) => {
                        const r = st.run(...args);
                        return { changes: Number(r.changes || 0), lastInsertRowid: Number(r.lastInsertRowid || 0) };
                    },
                };
            },
            transaction: (fn) => (...args) => {
                raw.exec('BEGIN');
                try {
                    const out = fn(...args);
                    raw.exec('COMMIT');
                    return out;
                }
                catch (err) {
                    try { raw.exec('ROLLBACK'); } catch { }
                    throw err;
                }
            },
        };
    }
    _db.pragma('journal_mode = WAL');
    _db.pragma('foreign_keys = ON');
    const schema = readFileSync(join(__dirname, 'schema.sql'), 'utf-8');
    _db.exec(schema);
}
export const db = _db;
// ===== Lightweight migrations: add columns that may be missing on older DBs =====
function ensureColumn(table, column, definition) {
    try {
        const cols = SELECTED_DB === 'mysql'
            ? db.prepare(`SELECT COLUMN_NAME AS name FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = ?`).all(table)
            : db.prepare(`PRAGMA table_info(${table})`).all();
        if (!cols.some((c) => c.name === column)) {
            db.exec(`ALTER TABLE ${table} ADD COLUMN ${column} ${definition}`);
            console.log(`[db] migrated: added ${table}.${column}`);
        }
    }
    catch (e) {
        console.error(`[db] migration error (${table}.${column}):`, e.message);
    }
}
ensureColumn('categories', 'image', 'TEXT');
ensureColumn('brands', 'logo', 'TEXT');
ensureColumn('site_blocks', 'image', 'TEXT');
// ===== Phase 9: SEO + manual product ordering =====
ensureColumn('products', 'seo_title', 'TEXT');
ensureColumn('products', 'seo_description', 'TEXT');
ensureColumn('products', 'seo_keywords', 'TEXT');
ensureColumn('products', 'sort_order', 'INTEGER DEFAULT 0');
// Key features (bullet list shown under product title) — JSON array of strings
ensureColumn('products', 'key_features', 'TEXT');
// Guarantee type/name shown on the product page buy box (customer voice request)
ensureColumn('products', 'guarantee', 'TEXT');
// ===== SARV fashion transformation (2026-11-28) =====
// Variant support: sizes/colors are JSON arrays on the product; a chosen
// size+color travels with the cart line and is stored on order_items.variant.
ensureColumn('products', 'sizes', 'TEXT');
ensureColumn('products', 'colors', 'TEXT');
ensureColumn('order_items', 'variant', 'TEXT');
// Empty SKUs collide on the UNIQUE index (only one '' allowed) -> normalize to NULL
try { db.prepare(`UPDATE products SET sku = NULL WHERE sku = ''`).run(); } catch (e) { console.error('[db] sku normalize:', e.message); }
// 2026-11-03 (owner voice note): «غیرفعال کردن دسته‌بندی کلاً پاکش می‌کند».
// Categories get a real on/off switch. Inactive = hidden from the public site
// (menu, listings, home, sitemap) together with its sub-categories & products,
// but NOTHING is deleted and product status is never touched.
ensureColumn('categories', 'is_active', 'INTEGER NOT NULL DEFAULT 1');
// V4 menu-builder: per-category visibility switch for the header mega-menu.
// Older dev DBs (and any fresh SQLite DB created from schema.sql) lack it, so
// it must be ensured here — the layout queries COALESCE(show_in_menu, 1).
ensureColumn('categories', 'show_in_menu', 'INTEGER NOT NULL DEFAULT 1');
ensureColumn('categories', 'seo_title', 'TEXT');
ensureColumn('categories', 'seo_description', 'TEXT');
ensureColumn('categories', 'seo_keywords', 'TEXT');
ensureColumn('posts', 'seo_title', 'TEXT');
ensureColumn('posts', 'seo_description', 'TEXT');
ensureColumn('posts', 'seo_keywords', 'TEXT');
ensureColumn('site_pages', 'seo_title', 'TEXT');
ensureColumn('site_pages', 'seo_description', 'TEXT');
ensureColumn('site_pages', 'seo_keywords', 'TEXT');
// Product comments support (comments table originally only had post_id)
ensureColumn('comments', 'product_id', 'INTEGER');
// ===== v3 (2026-08-02) =====
// F5: accounts created by the OTP flow never chose a password (a random hash is
// stored so the row is valid). `password_set = 0` marks them, which lets the
// account panel show «تعیین رمز عبور» instead of a «تغییر رمز عبور» form the
// customer can never complete.
ensureColumn('users', 'password_set', 'INTEGER DEFAULT 1');
// F8: card-to-card payments need a place to record what the customer sent.
ensureColumn('orders', 'payment_ref', 'TEXT');
ensureColumn('orders', 'payment_note', 'TEXT');
ensureColumn('orders', 'payment_status', "TEXT DEFAULT 'pending'");
ensureColumn('orders', 'paid_at', 'TEXT');
// ===== v4 (2026-09-10) — voice n9 =====
// B: VAT support. Tax is applied ONLY at the payment step (not shown during
// checkout browsing) — orders store the computed tax amount so the payment
// page / gateway can show the final amount. Products may override the global
// percent (tax_percent NULL = use the global setting).
ensureColumn('orders', 'tax', 'INTEGER DEFAULT 0');
ensureColumn('orders', 'torob_clid', 'TEXT');
ensureColumn('products', 'tax_percent', 'REAL');
ensureColumn('otp_codes', 'attempts', 'INTEGER NOT NULL DEFAULT 0');
// A: multiple configurable home/landing pages (e.g. one per product family),
// fully managed from the admin dashboard.
if (SELECTED_DB === 'mysql') {
    try {
        db.exec(`CREATE TABLE IF NOT EXISTS home_pages (
            id INT AUTO_INCREMENT PRIMARY KEY,
            slug VARCHAR(190) NOT NULL UNIQUE,
            title VARCHAR(255) NOT NULL,
            tagline VARCHAR(500),
            hero_image VARCHAR(500),
            hero_title VARCHAR(255),
            hero_sub VARCHAR(500),
            hero_link VARCHAR(500),
            category_ids TEXT,
            brand_ids TEXT,
            show_in_nav TINYINT DEFAULT 1,
            sort_order INT DEFAULT 0,
            is_active TINYINT DEFAULT 1,
            seo_title VARCHAR(255),
            seo_description VARCHAR(500),
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci`);
    }
    catch (e) { console.error('[db] home_pages create error:', e.message.slice(0, 160)); }
}
else {
    db.exec(`CREATE TABLE IF NOT EXISTS home_pages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        slug TEXT NOT NULL UNIQUE,
        title TEXT NOT NULL,
        tagline TEXT,
        hero_image TEXT,
        hero_title TEXT,
        hero_sub TEXT,
        hero_link TEXT,
        category_ids TEXT,
        brand_ids TEXT,
        show_in_nav INTEGER DEFAULT 1,
        sort_order INTEGER DEFAULT 0,
        is_active INTEGER DEFAULT 1,
        seo_title TEXT,
        seo_description TEXT,
        created_at TEXT DEFAULT (datetime('now')),
        updated_at TEXT DEFAULT (datetime('now'))
    )`);
}
// ===== SMS log (Kavenegar integration, see utils/sms.js) =====
try {
    if (SELECTED_DB === 'mysql') {
        db.exec(`CREATE TABLE IF NOT EXISTS sms_logs (
            id INT AUTO_INCREMENT PRIMARY KEY,
            phone VARCHAR(32),
            event VARCHAR(40),
            kind VARCHAR(20),
            status VARCHAR(20),
            response VARCHAR(500),
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci`);
    } else {
        db.exec(`CREATE TABLE IF NOT EXISTS sms_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            phone TEXT, event TEXT, kind TEXT, status TEXT, response TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        )`);
    }
} catch (e) { console.error('[db] sms_logs create error:', String(e.message).slice(0, 160)); }
// ===== 2026-11-28: SMS panel — scheduled sending patterns (پترن‌های زمانی ارسال پیامک) =====
// Each row = one reusable pattern: what text, at which Tehran times (HH:MM list),
// on which weekdays (JS day numbers 0=Sun..6=Sat), to which recipients
// (groups = admin / all active customers, plus a manual 09xxxxxxxxx list).
try {
    if (SELECTED_DB === 'mysql') {
        db.exec(`CREATE TABLE IF NOT EXISTS sms_schedules (
            id INT AUTO_INCREMENT PRIMARY KEY,
            title VARCHAR(190) NOT NULL,
            message TEXT NOT NULL,
            times TEXT NOT NULL,
            weekdays TEXT NOT NULL,
            recipient_groups TEXT NOT NULL,
            recipients TEXT NOT NULL,
            is_active TINYINT DEFAULT 1,
            last_fired_at DATETIME NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci`);
    } else {
        db.exec(`CREATE TABLE IF NOT EXISTS sms_schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            times TEXT NOT NULL,
            weekdays TEXT NOT NULL,
            recipient_groups TEXT NOT NULL,
            recipients TEXT NOT NULL,
            is_active INTEGER DEFAULT 1,
            last_fired_at TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now'))
        )`);
    }
} catch (e) { console.error('[db] sms_schedules create error:', String(e.message).slice(0, 160)); }
// Extra sms_logs columns for schedule dedupe + history (idempotent ALTERs)
try {
    const smsLogCols = (SELECTED_DB === 'mysql'
        ? db.prepare(`SELECT COLUMN_NAME AS name FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'sms_logs'`).all()
        : db.prepare(`PRAGMA table_info(sms_logs)`).all()).map((c) => c.name);
    if (!smsLogCols.includes('schedule_id')) db.exec(`ALTER TABLE sms_logs ADD COLUMN schedule_id INT`);
    if (!smsLogCols.includes('message')) db.exec(`ALTER TABLE sms_logs ADD COLUMN message TEXT`);
    if (!smsLogCols.includes('send_date')) db.exec(`ALTER TABLE sms_logs ADD COLUMN send_date VARCHAR(12)`);
    if (!smsLogCols.includes('send_time')) db.exec(`ALTER TABLE sms_logs ADD COLUMN send_time VARCHAR(8)`);
} catch (e) { console.error('[db] sms_logs columns migration error:', e.message); }
// One-time default patterns (DISABLED, nothing sends until the owner activates them)
try {
    const smsSeedFlag = db.prepare(`SELECT value FROM settings WHERE key = 'sms_schedule_defaults_seeded'`).get();
    if (!smsSeedFlag) {
        const smsCnt = db.prepare(`SELECT COUNT(*) AS t FROM sms_schedules`).get().t;
        if (!smsCnt) {
            const insSms = db.prepare(`INSERT INTO sms_schedules (title, message, times, weekdays, recipient_groups, recipients, is_active) VALUES (?, ?, ?, ?, ?, ?, 0)`);
            insSms.run('گزارش روزانه به مدیر', 'گزارش روزانه {shop} — {date_jalali} ساعت {time}\nفروشگاه در حالت عادی است. موفق باشید!', JSON.stringify(['09:00']), JSON.stringify([0, 1, 2, 3, 4, 5, 6]), JSON.stringify(['admin']), '[]');
            insSms.run('خبر فروش ویژه پایان هفته', 'فروش ویژهٔ پایان هفته در {shop} آغاز شد!\nتا {time} فرصت دارید سفارش خود را ثبت کنید.', JSON.stringify(['17:00']), JSON.stringify([4]), JSON.stringify(['customers']), '[]');
            console.log('[db] migrated: seeded default sms_schedules patterns (2, غیرفعال)');
        }
        try { db.prepare(`INSERT INTO settings (key, value) VALUES ('sms_schedule_defaults_seeded', '1')`).run(); } catch (e) { /* concurrent boot */ }
    }
} catch (e) { console.error('[db] sms defaults seed error:', e.message); }
// ===== Round 2 (2026-11-03): undo for «تغییر گروهی قیمت» =====
// Every bulk price change stores the before/after prices of the affected
// products, so the LAST change can be reverted from the admin panel.
try {
    if (SELECTED_DB === 'mysql') {
        db.exec(`CREATE TABLE IF NOT EXISTS bulk_price_snapshots (
            id INT AUTO_INCREMENT PRIMARY KEY,
            user_name VARCHAR(190),
            summary VARCHAR(500),
            data LONGTEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            undone_at DATETIME NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci`);
    } else {
        db.exec(`CREATE TABLE IF NOT EXISTS bulk_price_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_name TEXT, summary TEXT, data TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            undone_at TEXT
        )`);
    }
} catch (e) { console.error('[db] bulk_price_snapshots create error:', String(e.message).slice(0, 160)); }

// Back-fill: rows created by OTP auto-registration used a placeholder e-mail.
try {
    db.prepare(`UPDATE users SET password_set = 0
                WHERE password_set IS NULL OR (password_set = 1 AND email LIKE '%@phone.sarvstyle.ir')`).run();
}
catch (e) { console.error('[db] password_set backfill error:', e.message); }
// Helpful indexes for sorting/filtering (idempotent)
try {
    db.exec(`CREATE INDEX IF NOT EXISTS idx_products_sort ON products(category_id, sort_order, id);
CREATE INDEX IF NOT EXISTS idx_categories_parent ON categories(parent_id, sort_order);`);
}
catch (e) { console.error('[db] index migration error:', e.message); }

// ===== Data migration: seed default editable banners on older DBs =====
// If a section has no rows yet (DB seeded before these blocks existed), insert sensible defaults
// so the home page side/mid banners become editable from the admin dashboard without a full re-seed.
function ensureBlockSection(page, section, rows) {
    try {
        const tbl = SELECTED_DB === 'mysql'
            ? db.prepare(`SELECT TABLE_NAME AS name FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'site_blocks'`).get()
            : db.prepare(`SELECT name FROM sqlite_master WHERE type='table' AND name='site_blocks'`).get();
        if (!tbl)
            return; // table not created yet (fresh DB before schema); seed.js will handle it
        const count = db.prepare(`SELECT COUNT(*) AS c FROM site_blocks WHERE page = ? AND section = ?`).get(page, section);
        if (count && count.c > 0)
            return; // already present, don't duplicate
        const insertBlock = db.prepare(`INSERT INTO site_blocks (page, section, icon, image, title, description, href, sort_order, is_active) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)`);
        rows.forEach((r, i) => insertBlock.run(page, section, r.icon ?? null, r.image ?? null, r.title ?? null, r.description ?? null, r.href ?? null, i));
        console.log(`[db] migrated: seeded default ${page}/${section} blocks (${rows.length})`);
    }
    catch (e) {
        console.error(`[db] block-seed migration error (${page}/${section}):`, e.message);
    }
}
ensureBlockSection('home', 'side_banner', [
    { icon: 'fa-shirt', title: 'کالکشن زنانه', description: 'استایل پاییزی', href: '/products?category=women', image: '/static/images/fx-banner-side-1.jpg' },
    { icon: 'fa-fire', title: 'حراج پایان فصل', description: 'تا ۴۰٪ تخفیف', href: '/products?sort=discount', image: '/static/images/fx-banner-side-2.jpg' },
]);
ensureBlockSection('home', 'mid_banner', [
    { icon: 'مشاهده', title: 'کالکشن مردانه', description: 'بسیک‌های هر روز', href: '/products?category=men', image: '/static/images/fx-banner-mid-1.jpg' },
    { icon: 'مشاهده', title: 'کیف و اکسسوری', description: 'جزئیاتی که استایل را کامل می‌کند', href: '/products?category=accessories', image: '/static/images/fx-banner-mid-2.jpg' },
]);

// ===== Data migration: backfill images for home-page sections on older DBs =====
// Idempotent: only fills rows that currently have no image (or the old duplicated hero image),
// so manual admin edits are never overwritten.
function ensureImagesByMatch(sql, rows) {
    try {
        const stmt = db.prepare(sql);
        let updated = 0;
        rows.forEach((r) => { const info = stmt.run(r.image, r.key); updated += info.changes || 0; });
        if (updated > 0)
            console.log(`[db] migrated: backfilled ${updated} image(s)`);
    }
    catch (e) {
        console.error('[db] image-backfill migration error:', e.message);
    }
}
// Categories: set image where currently NULL/empty, matched by slug
try {
    const hasImageCol = (SELECTED_DB === 'mysql'
        ? db.prepare(`SELECT COLUMN_NAME AS name FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'categories'`).all()
        : db.prepare(`PRAGMA table_info(categories)`).all()).some((c) => c.name === 'image');
    if (hasImageCol) {
        ensureImagesByMatch(`UPDATE categories SET image = ? WHERE slug = ? AND (image IS NULL OR image = '')`, [
            { key: 'women', image: '/static/images/fx-p-mantle-navy.jpg' },
            { key: 'dresses', image: '/static/images/fx-p-dress-black.jpg' },
            { key: 'tops', image: '/static/images/fx-p-blouse-white.jpg' },
            { key: 'men', image: '/static/images/fx-p-shirt-blue.jpg' },
            { key: 'tshirts', image: '/static/images/fx-p-tshirt-white.jpg' },
            { key: 'pants', image: '/static/images/fx-p-jeans-indigo.jpg' },
            { key: 'hoodies', image: '/static/images/fx-p-hoodie-black.jpg' },
            { key: 'shoes', image: '/static/images/fx-p-sneakers-white.jpg' },
            { key: 'accessories', image: '/static/images/fx-p-bag-black.jpg' },
        ]);
    }
}
catch (e) { console.error('[db] category image migration error:', e.message); }
// Side/mid banners: fill rows that have no image yet, matched by title
ensureImagesByMatch(`UPDATE site_blocks SET image = ? WHERE section = 'side_banner' AND title = ? AND (image IS NULL OR image = '')`, [
    { key: 'کالکشن زنانه', image: '/static/images/fx-banner-side-1.jpg' },
    { key: 'حراج پایان فصل', image: '/static/images/fx-banner-side-2.jpg' },
]);
ensureImagesByMatch(`UPDATE site_blocks SET image = ? WHERE section = 'mid_banner' AND title = ? AND (image IS NULL OR image = '')`, [
    { key: 'کالکشن مردانه', image: '/static/images/fx-banner-mid-1.jpg' },
    { key: 'کیف و اکسسوری', image: '/static/images/fx-banner-mid-2.jpg' },
]);
// Hero slides: replace the old single duplicated image with distinct images, matched by title
ensureImagesByMatch(`UPDATE site_blocks SET image = ? WHERE section = 'hero' AND title = ? AND (image IS NULL OR image = '' OR image = '/static/images/fx-hero-1.jpg')`, [
    { key: 'کالکشن پاییز و زمستان', image: '/static/images/fx-hero-1.jpg' },
    { key: 'بسیک‌های مردانه', image: '/static/images/fx-hero-2.jpg' },
    { key: 'استایل هفته', image: '/static/images/fx-hero-3.jpg' },
]);

// ===== 2026-11-17: Torob & SEO auto-fix for raw IP site_url =====
// Previously settings.site_url had a raw IP value, which broke canonical URLs
// and caused price-comparison crawlers to reject product URLs as cross-domain!
// Auto-upgrade raw IP to https://sarvstyle.ir (SARV fashion store).
try {
    const curUrl = db.prepare(`SELECT value FROM settings WHERE key = 'site_url'`).get();
    if (curUrl && curUrl.value && /^https?:\/\/(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?/i.test(String(curUrl.value).trim())) {
        db.prepare(`UPDATE settings SET value = 'https://sarvstyle.ir' WHERE key = 'site_url'`).run();
        console.log('[db] migrated settings.site_url from raw IP to https://sarvstyle.ir');
    }
} catch (e) { console.error('[db] site_url migration warning:', e.message); }

// ===== 2026-11-19: Persistent DB-backed uploaded_files table =====
// Guarantees admin image uploads NEVER fail with EACCES on root-owned Docker bind mounts
// and NEVER vanish across container recreations!
try {
    if (SELECTED_DB === 'mysql') {
        db.exec(`CREATE TABLE IF NOT EXISTS uploaded_files (
            fname VARCHAR(190) PRIMARY KEY,
            mime VARCHAR(64) NOT NULL,
            size INT NOT NULL DEFAULT 0,
            data LONGBLOB NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci`);
    } else {
        db.exec(`CREATE TABLE IF NOT EXISTS uploaded_files (
            fname TEXT PRIMARY KEY,
            mime TEXT NOT NULL,
            size INTEGER NOT NULL DEFAULT 0,
            data BLOB NOT NULL,
            created_at TEXT DEFAULT (datetime('now'))
        )`);
    }
} catch (e) { console.error('[db] uploaded_files create error:', String(e.message).slice(0, 160)); }

// Graceful close (called on SIGINT/SIGTERM from server.ts)
export function closeDatabase() {
    try {
        if (db.open) {
            if (SELECTED_DB !== 'mysql')
                db.pragma('wal_checkpoint(TRUNCATE)');
            db.close();
        }
    }
    catch (e) {
        console.error('[db] close error:', e);
    }
}
export default db;
// ===== Multi-driver helper (Phase 8.4) =====
// When DB_TYPE=mssql or mysql, prefer the corresponding driver via these helpers.
// The default `db` export above remains the better-sqlite3 instance for development.
export const DB_TYPE = (process.env.DB_TYPE || 'sqlite').toLowerCase();
export const isSqlite = DB_TYPE === 'sqlite';
export const isMysql = DB_TYPE === 'mysql';
export const isMssql = DB_TYPE === 'mssql';
