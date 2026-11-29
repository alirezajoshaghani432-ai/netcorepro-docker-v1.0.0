import bcrypt from 'bcryptjs';
import db from './index.js';
// ===== SAFETY GUARD: never wipe an existing database by accident =====
// The container runs `node dist/db/seed.js || true` at every boot; if real
// data already exists we must NOT reseed. Pass --force to reseed explicitly.
const FORCE = process.argv.includes('--force');
try {
    const existing = db.prepare('SELECT COUNT(*) AS c FROM users').get();
    if (existing && existing.c > 0 && !FORCE) {
        console.log(`ℹ️ Database already has data (${existing.c} users) — skipping seed. Use --force to reseed.`);
        process.exit(0);
    }
}
catch (e) { /* tables may not exist yet — proceed with seeding */ }
console.log('🌱 Seeding سِرو (SARV) fashion database...');
const IS_MYSQL = (process.env.DB_TYPE || 'mysql').toLowerCase() === 'mysql';
// Reset autoincrement counters BEFORE the transaction (FKs are off only during clear)
if (IS_MYSQL) {
    db.exec('SET FOREIGN_KEY_CHECKS = 0');
}
else {
    db.pragma('foreign_keys = OFF');
}
db.exec(`
  DELETE FROM activity_logs;
  DELETE FROM ticket_replies;
  DELETE FROM tickets;
  DELETE FROM order_items;
  DELETE FROM orders;
  DELETE FROM comments;
  DELETE FROM posts;
  DELETE FROM messages;
  DELETE FROM newsletter_subscribers;
  DELETE FROM products;
  DELETE FROM brands;
  DELETE FROM categories;
  DELETE FROM users;
  DELETE FROM settings;
  DELETE FROM site_blocks;
  DELETE FROM site_pages;
  DELETE FROM uploaded_files;
`);
if (IS_MYSQL) {
    for (const t of ['activity_logs', 'ticket_replies', 'tickets', 'order_items', 'orders', 'comments', 'posts', 'messages', 'newsletter_subscribers', 'products', 'brands', 'categories', 'users', 'site_blocks', 'site_pages']) {
        try { db.exec(`ALTER TABLE ${t} AUTO_INCREMENT = 1`); } catch (e) { /* ignore */ }
    }
    db.exec('SET FOREIGN_KEY_CHECKS = 1');
}
else {
    try { db.exec('DELETE FROM sqlite_sequence'); } catch (e) { /* ignore */ }
    db.pragma('foreign_keys = ON');
}
const tx = db.transaction(() => {
    // Users
    const adminPass = bcrypt.hashSync('admin123', 10);
    const customerPass = bcrypt.hashSync('123456', 10);
    db.prepare(`INSERT INTO users (email, password, full_name, phone, role, company, address, city)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?)`).run('admin@sarvstyle.ir', adminPass, 'مدیر فروشگاه سِرو', '021-91009100', 'admin', 'سِرو', 'تهران، خیابان ولیعصر، برج آفتاب', 'تهران');
    db.prepare(`INSERT INTO users (email, password, full_name, phone, role, company, address, city)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?)`).run('customer@example.com', customerPass, 'مشتری نمونه', '09121234567', 'customer', '', 'تهران، خیابان آزادی، کوچه بهار، پلاک ۱۲', 'تهران');
    // ================================================================
    // Categories — SARV fashion catalog (parents + children)
    // ================================================================
    const cats = [
        { name: 'زنانه', slug: 'women', icon: 'fa-shirt', desc: 'مانتو، پیراهن، بلوز و پالتو زنانه با طراحی مینیمال و پارچهٔ درجه‌یک', img: '/static/images/fx-p-mantle-navy.jpg', parent: null },
        { name: 'مانتو و پیراهن', slug: 'dresses', icon: 'fa-person-dress', desc: 'مانتوی روزمره و پیراهن‌های مجلسی، از کژوال تا فرم', img: '/static/images/fx-p-dress-black.jpg', parent: 'women' },
        { name: 'بلوز، شومیز و دامن', slug: 'tops', icon: 'fa-vest', desc: 'شومیز و بلوزهای کلاسیک و دامن‌های حساب‌شده برای هر فصل', img: '/static/images/fx-p-blouse-white.jpg', parent: 'women' },
        { name: 'مردانه', slug: 'men', icon: 'fa-user-tie', desc: 'تی‌شرت، پیراهن، شلوار، هودی و پالتو مردانه با فرم‌های تمیز', img: '/static/images/fx-p-shirt-blue.jpg', parent: null },
        { name: 'تی‌شرت و پیراهن', slug: 'tshirts', icon: 'fa-shirt', desc: 'بسیک‌های نخی و پیراهن‌های رسمی و نیمه‌رسمی', img: '/static/images/fx-p-tshirt-white.jpg', parent: 'men' },
        { name: 'شلوار و جین', slug: 'pants', icon: 'fa-vest-patches', desc: 'جین راحتی و شلوارهای پارچه‌ای با فرم استاندارد', img: '/static/images/fx-p-jeans-indigo.jpg', parent: 'men' },
        { name: 'هودی و سویشرت', slug: 'hoodies', icon: 'fa-mitten', desc: 'هودی و سویشرت‌های پنبه‌ای گرم برای روزهای سرد', img: '/static/images/fx-p-hoodie-black.jpg', parent: 'men' },
        { name: 'کفش', slug: 'shoes', icon: 'fa-shoe-prints', desc: 'کتانی مینیمال و بوت چرم؛ پایه‌ی هر استایل خوب', img: '/static/images/fx-p-sneakers-white.jpg', parent: null },
        { name: 'کیف و اکسسوری', slug: 'accessories', icon: 'fa-bag-shopping', desc: 'کیف چرم، شال، کمربند و جزئیاتی که استایل را کامل می‌کنند', img: '/static/images/fx-p-bag-black.jpg', parent: null },
    ];
    const idBySlug = {};
    const insertCat = db.prepare(`INSERT INTO categories (name, slug, icon, description, parent_id, sort_order, image) VALUES (?, ?, ?, ?, ?, ?, ?)`);
    // insert roots first, then children (parent lookup by slug)
    for (const c of cats.filter(c => !c.parent)) idBySlug[c.slug] = insertCat.run(c.name, c.slug, c.icon, c.desc, null, cats.filter(x => !x.parent).findIndex(x => x.slug === c.slug), c.img).lastInsertRowid;
    for (const c of cats.filter(c => c.parent)) idBySlug[c.slug] = insertCat.run(c.name, c.slug, c.icon, c.desc, idBySlug[c.parent], 0, c.img).lastInsertRowid;
    // ================================================================
    // Brands — SARV in-house lines
    // ================================================================
    const brands = [
        { name: 'سِرو بیسیک', slug: 'sarv-basic' },
        { name: 'دیبا', slug: 'diba' },
        { name: 'ماهور', slug: 'mahour' },
        { name: 'ترمه', slug: 'termeh' },
        { name: 'آویژه', slug: 'avijeh' },
        { name: 'زرین‌تار', slug: 'zarrintar' },
    ];
    const insertBrand = db.prepare(`INSERT INTO brands (name, slug) VALUES (?, ?)`);
    brands.forEach(b => idBySlug['b:' + b.slug] = insertBrand.run(b.name, b.slug).lastInsertRowid);
    const B = s => idBySlug['b:' + s];
    const C = s => idBySlug[s];
    // ================================================================
    // Products — toman prices, fa numerals shown via formatPrice.
    // sizes: JSON array of size labels | colors: JSON [{name,hex}]
    // ================================================================
    const SZ_CL = JSON.stringify(['S', 'M', 'L', 'XL', 'XXL']);
    const SZ_PN = JSON.stringify(['30', '32', '34', '36', '38']);
    const SZ_SH = JSON.stringify(['39', '40', '41', '42', '43']);
    const NAVY = [{ name: 'سرمه‌ای', hex: '#1f2a44' }, { name: 'مشکی', hex: '#141414' }, { name: 'کرم', hex: '#e8e1d4' }];
    const BLACK = [{ name: 'مشکی', hex: '#141414' }, { name: 'زغالی', hex: '#3a3a3c' }];
    const WHITE = [{ name: 'سفید', hex: '#f7f5f0' }, { name: 'آبی روشن', hex: '#c6d4e4' }];
    const BEIGE = [{ name: 'بژ', hex: '#d9c9ae' }, { name: 'کرم', hex: '#e8e1d4' }, { name: 'قهوه‌ای', hex: '#6b4a33' }];
    const products = [
        // ----- Featured / sale (کالکشن‌های ویژه) -----
        { name: 'مانتو کرپ بلند سرمه‌ای دیبا', slug: 'diba-navy-crepe-mantle', sku: 'SV-DN-101', cat: 'dresses', brand: 'diba', price: 2850000, dprice: 2398000, stock: 14, sold: 26, image: '/static/images/fx-p-mantle-navy.jpg', sizes: SZ_CL, colors: NAVY, featured: 1,
          short: 'مانتوی بلند جلوباز با پارچهٔ کرپ نخی، مناسب محیط کار و مهمانی‌های نیمه‌رسمی',
          desc: 'مانتوی بلند دیبا از پارچهٔ کرپ نخی درجه‌یک دوخته شده است؛ پارچه‌ای خنک، افتاده و بدون پرزدهی که فرم مانتو را حتی بعد از چند بار شست‌وشو حفظ می‌کند.\nیقهٔ هفت گشاد و دکمه‌های مخفی جلو، به این مانتو ظاهری تمیز و مینیمال داده و کمربند جدا‌شدنی امکان تنظیم فرم روی اندام را می‌دهد.\nقد این مدل برای اندام متوسط حدود ۱۳۰ سانتی‌متر است و با شلوار پارچه‌ای و جین هر دو هماهنگی خوبی دارد.\nمانتوها در بسته‌بندی مخصوص سِرو ارسال می‌شوند و تا هفت روز امکان تعویض سایز دارید.' },
        { name: 'پیراهن مجلسی میدی ساتن مشکی ماهور', slug: 'mahour-black-satin-midi-dress', sku: 'SV-MB-201', cat: 'dresses', brand: 'mahour', price: 3480000, dprice: 2890000, stock: 9, sold: 31, image: '/static/images/fx-p-dress-black.jpg', sizes: SZ_CL, colors: BLACK, featured: 1,
          short: 'پیراهن میدی ساتن با برش آستین بلند، انتخاب مطمئن مهمانی‌های شب',
          desc: 'پیراهن میدی ماهور از ساتن ضخیم و مات ساخته شده که برخلاف ساتن‌های براق معمول، ظاهری لوکس و اداری دارد.\nبرش میدی تا زیر زانو، آستین بلند و یقهٔ بسته، این مدل را به گزینه‌ای محافظه‌کارانه و شیک برای مجالس رسمی تبدیل کرده است.\nپشت پیراهن زیپ نامرئی دارد و قسمت کمر با کش‌بری ظریف فرم گرفته است.\nبرای ست‌کردن، کیف و کفش مشکی یا متالیک پیشنهاد می‌شود.' },
        { name: 'پالتو بلند کاملاش زنانه ترمه', slug: 'termeh-camel-wool-coat', sku: 'SV-TW-301', cat: 'women', brand: 'termeh', price: 5900000, dprice: 5120000, stock: 6, sold: 12, image: '/static/images/fx-p-coatw-camel.jpg', sizes: SZ_CL, colors: BEIGE, featured: 1,
          short: 'پالتوی پشمی بلند رنگ کاملاش با آستر ساتن؛ گرم، سبک و همیشه شیک',
          desc: 'پالتوی کاملاش ترمه از مخلوط پشم و ویسکوز بافته شده؛ ترکیبی که هم گرما را تأمین می‌کند و هم از سنگینی جلوگیری می‌کند.\nآستر ساتن سبز-تیره پوشیدن و درآوردن آن را راحت می‌کند و یقهٔ انگلیسی بزرگ، فرصت استایل با شال و روسری را می‌دهد.\nدو جیب مخفی کناری و دکمه‌های چوبی طبیعی از جزئیاتی هستند که این پالتو را از نمونه‌های مشابه متمایز می‌کنند.\nرنگ کاملاش این مدل با پالت پاییزی سِرو هماهنگ است و روی همهٔ رنگ‌های پایه می‌نشیند.' },
        { name: 'هودی اورسایز مشکی سِرو بیسیک', slug: 'sarv-basic-black-oversize-hoodie', sku: 'SV-BH-401', cat: 'hoodies', brand: 'sarv-basic', price: 1750000, dprice: 1480000, stock: 22, sold: 64, image: '/static/images/fx-p-hoodie-black.jpg', sizes: SZ_CL, colors: BLACK, featured: 1,
          short: 'هودی اورسایز پنبه‌ای با یقهٔ دوجداره و کتانی مقاوم؛ روزمرهٔ تمام‌فصل',
          desc: 'هودی سِرو بیسیک از فلیس پنبه‌ای ۳۲۰ گرمی تولید شده؛ ضخیمی که گرمای قابل توجهی می‌دهد بدون آنکه حس پلاستیکی بدهد.\nفرم اورسایز با شانه‌های افتاده طراحی شده و یقهٔ دوجداره بعد از شست‌وشو تغییر شکل نمی‌دهد.\nجیب کانگورویی با دوخت تقویت‌شده و بند سینهٔ بافته، جزئیاتی هستند که در استفادهٔ روزمره به‌چشم می‌آیند.\nاین هودی با جین و کتانی سفید، راحت‌ترین ست آخر هفتهٔ شماست.' },
        { name: 'کتانی سفید مینیمال چرم آویژه', slug: 'avijeh-white-minimal-sneakers', sku: 'SV-AS-501', cat: 'shoes', brand: 'avijeh', price: 3250000, dprice: 2790000, stock: 11, sold: 45, image: '/static/images/fx-p-sneakers-white.jpg', sizes: SZ_SH, colors: WHITE, featured: 1,
          short: 'کتانی چرم طبیعی با کف طبی و طراحی مینیمال؛ بدون لوگو، فقط تمیزی',
          desc: 'کتانی آویژه از چرم طبیعی گاوی با روکش ضدلک ساخته شده و کف آن از فوم طبی ریزی است که ضربه‌های پیاده‌روی طولانی را می‌گیرد.\nطراحی مینیمال و بدون لوگو، این کتانی را با هر چیزی از جین کاجوال تا شلوار پارچه‌ای هماهنگ می‌کند.\nکفی قابل‌جدا شدن به راحتی شسته می‌شود و درزبندی دوخت، آبرفت در باران سبک را تا حد زیادی مهار می‌کند.\nبرای انتخاب سایز درست، جدول راهنمای سایز صفحهٔ مجله را ببینید.' },
        { name: 'کیف دستی چرم مشکی زرین‌تار', slug: 'zarrintar-black-leather-handbag', sku: 'SV-ZB-601', cat: 'accessories', brand: 'zarrintar', price: 3980000, dprice: 3480000, stock: 8, sold: 19, image: '/static/images/fx-p-bag-black.jpg', sizes: null, colors: BLACK, featured: 1,
          short: 'کیف چرم طبیعی با قفل طلایی مات و بند قابل تنظیم',
          desc: 'کیف زرین‌تار از چرم طبیعی دباغی گیاهی ساخته شده که با گذر زمان رنگی گرم‌تر و شخصیت‌دار پیدا می‌کند.\nقفل طلایی مات و بند شانه‌ای قابل تنظیم، امکان استفاده به‌صورت دستی و دوشی را هم‌زمان می‌دهد.\nداخل کیف یک جیب زیپ‌دار و دو جیب کوچک برای موبایل و کارت دارد و کف آن با پین‌های فلزی محافظ تقویت شده است.\nابعاد ۲۵×۱۸×۹ سانتی‌متر؛ برای استفادهٔ روزمره و مهمانی‌های نیمه‌رسمی.' },
        { name: 'شومیز سفید آستین‌پفی سِرو بیسیک', slug: 'sarv-basic-white-puff-blouse', sku: 'SV-WB-701', cat: 'tops', brand: 'sarv-basic', price: 1290000, dprice: 1090000, stock: 18, sold: 38, image: '/static/images/fx-p-blouse-white.jpg', sizes: SZ_CL, colors: WHITE, featured: 1,
          short: 'شومیز پنبه‌ای سفید با آستین‌پفی و یقهٔ ایستاده؛ پایهٔ استایل اداری',
          desc: 'شومیز سفید سِرو بیسیک از پنبهٔ پاپلین با گرماژ مناسب دوخته شده؛ پارچه‌ای که شفاف نیست و اتوکردنش راحت است.\nآستین‌پفی جمع‌شده در مچ، به این شومیز حالتی رمانتیک ولی حساب‌شده می‌دهد و یقهٔ ایستادهٔ کوچک آن را برای محیط کار مناسب می‌کند.\nاز روی دامن پلیسه تا جین تیره، این شومیز با اکثر پایین‌تن‌ها ست می‌شود.\nقابل شست‌وشو در ماشین با برنامهٔ ملایم.' },
        { name: 'شلوار جین استریت ایندیگو سِرو بیسیک', slug: 'sarv-basic-indigo-straight-jeans', sku: 'SV-JN-801', cat: 'pants', brand: 'sarv-basic', price: 2350000, dprice: 1990000, stock: 16, sold: 52, image: '/static/images/fx-p-jeans-indigo.jpg', sizes: SZ_PN, colors: [{ name: 'ایندیگو', hex: '#2c3a5c' }, { name: 'مشکی', hex: '#141414' }], featured: 1,
          short: 'جین فورم استریت با دنیم سنگ‌شور؛ فرم‌پذیر و ماندگار',
          desc: 'این جین از دنیم ۱۳ اونس سنگ‌شور تولید شده؛ دنیم ضخیمی که با هر بار پوشیدن بیشتر به فرم بدن شما می‌نشیند.\nفرم استریت با نشیمن متوسط، برای اندام‌های مختلف قابل پیش‌بینی است و کمربند باریک روی آن عالی می‌نشیند.\nدوخت‌ها با نخ مقاوم و یراق‌های فلزی ضدزنگ انجام شده است.\nسایزها بر اساس دور کمر اینچی انتخاب می‌شوند؛ برای اندازه‌گیری دقیق، راهنمای سایز را ببینید.' },
        // ----- Weekly picks / best sellers -----
        { name: 'مانتو جلوباز خاکستری دیبا', slug: 'diba-gray-open-mantle', sku: 'SV-DG-102', cat: 'dresses', brand: 'diba', price: 2650000, dprice: 2180000, stock: 12, sold: 21, image: '/static/images/fx-p-mantle-gray.jpg', sizes: SZ_CL, colors: BLACK,
          short: 'مانتوی جلوباز با کمربند جداگانه و پارچهٔ کرپ ضخیم',
          desc: 'مانتوی خاکستری دیبا با پارچهٔ کرپ ضخیم و افتاده دوخته شده و کمربند جداگانه آن امکان دو نوع استایل را می‌دهد: بسته و فرم‌دار یا باز و راحت.\nجیب‌های داخلی کاربردی و درز آستر تمیز، از جزئیاتی هستند که کیفیت دوخت را نشان می‌دهند.\nرنگ خاکستری زغالی این مدل با اکثر رنگ‌های کمد هماهنگ است.' },
        { name: 'پیراهن کوتاه پرینت پاییزی ماهور', slug: 'mahour-autumn-print-dress', sku: 'SV-MA-202', cat: 'dresses', brand: 'mahour', price: 2150000, dprice: null, stock: 10, sold: 17, image: '/static/images/fx-p-dress-floral.jpg', sizes: SZ_CL, colors: BEIGE,
          short: 'پیراهن کوتاه با پرینت گل پاییزی و آستین بلند',
          desc: 'پیراهن ماهور با پرینت اختصاصی گل‌های پاییزی روی پارچهٔ ویسکوز نرم چاپ شده است؛ طرحی که در تیراژ محدود تولید می‌شود.\nکمر کش‌بری و دامن حالت‌دار، روی اندام‌های مختلف فرم خوبی می‌دهد.\nبا بوت و جاورساق پاییزی ست جذابی می‌سازد.' },
        { name: 'بلوز کرپ بژ آویژه', slug: 'avijeh-beige-crepe-blouse', sku: 'SV-AB-702', cat: 'tops', brand: 'avijeh', price: 1450000, dprice: null, stock: 15, sold: 24, image: '/static/images/fx-p-blouse-beige.jpg', sizes: SZ_CL, colors: BEIGE,
          short: 'بلوز کرپ بژ با فرم آزاد و مچ کشی',
          desc: 'بلوز بژ آویژه از کرپ سبک با افت عالی ساخته شده و فرم آزاد آن برای روزهای پرکاربرد کمد مناسب است.\nمچ کشی و یقهٔ گرد ساده، امکان استایل لایه‌ای زیر پالتو را می‌دهد.\nرنگ بژ گرم این مدل در پالت پاییزی سِرو یکی از رنگ‌های پایه است.' },
        { name: 'دامن پلیسه مشکی ماهور', slug: 'mahour-black-pleated-skirt', sku: 'SV-MK-203', cat: 'tops', brand: 'mahour', price: 1680000, dprice: 1390000, stock: 13, sold: 29, image: '/static/images/fx-p-skirt-black.jpg', sizes: SZ_CL, colors: BLACK,
          short: 'دامن پلیسهٔ میدی با کش کمر و چین‌های ماندگار',
          desc: 'دامن پلیسهٔ ماهور از پارچه‌ای دوخته شده که چین‌هایش بعد از شست‌وشو به‌هم نمی‌ریزد؛ پلیسه‌ها با حرارت ثابت‌سازی شده‌اند.\nکمر کشی پشت و برش میدی، هم راحتی می‌دهد و هم رسمیت.\nبا شومیز سفید و بوت مشکی، یک ست کلاسیک می‌سازد.' },
        { name: 'تی‌شرت سفید نخی سِرو بیسیک', slug: 'sarv-basic-white-cotton-tshirt', sku: 'SV-TW-402', cat: 'tshirts', brand: 'sarv-basic', price: 490000, dprice: 420000, stock: 40, sold: 96, image: '/static/images/fx-p-tshirt-white.jpg', sizes: SZ_CL, colors: WHITE,
          short: 'تی‌شرت پنبهٔ ۱۰۰٪ با گرماژ ۱۸۰ و یقهٔ گرد مقاوم',
          desc: 'تی‌شرت سفید سِرو بیسیک از پنبهٔ خالص با گرماژ ۱۸۰ بافته شده؛ ضخیم‌تر از تی‌شرت‌های معمول بازار و کاملاً بدون شفافیت.\nیقهٔ گرد با روبان داخلی تقویت شده تا بعد از شست‌وشوهای متعدد باز نشود.\nفرم ریلکس با شانهٔ درست، زیر پیراهن‌های مردانه هم قابل استفاده است.\nپیشنهاد ما: یک سایز بزرگ‌تر برای فرم اورسایز.' },
        { name: 'تی‌شرت سرمه‌ای یقه‌گرد سِرو بیسیک', slug: 'sarv-basic-navy-cotton-tshirt', sku: 'SV-TN-403', cat: 'tshirts', brand: 'sarv-basic', price: 520000, dprice: null, stock: 35, sold: 71, image: '/static/images/fx-p-tshirt-navy.jpg', sizes: SZ_CL, colors: NAVY,
          short: 'تی‌شرت نخی سرمه‌ای با رنگ‌ثباتی بالا',
          desc: 'تی‌شرت سرمه‌ای سِرو بیسیک با همان پنبهٔ خالص گرماژ ۱۸۰ و رنگ‌ثباتی تاییدشده تولید می‌شود؛ رنگ سرمه‌ای بعد از شست‌وشوهای متعدد خاکستری نمی‌شود.\nفرم ریلکس و درز شانهٔ تمیز، آن را به بیسیکی قابل‌اعتماد برای هر روز هفته تبدیل می‌کند.' },
        { name: 'پیراهن مردانه آکسفورد آبی روشن ترمه', slug: 'termeh-lightblue-oxford-shirt', sku: 'SV-TS-303', cat: 'tshirts', brand: 'termeh', price: 1150000, dprice: 980000, stock: 14, sold: 33, image: '/static/images/fx-p-shirt-blue.jpg', sizes: SZ_CL, colors: WHITE,
          short: 'پیراهن آکسفورد با فرم رگولار و پارچهٔ نفس‌کش',
          desc: 'پیراهن آکسفورد ترمه از بافت آکسفورد نخی با تهویهٔ طبیعی تولید شده و برای ساعت‌های طولانی محیط کار راحتی می‌دهد.\nفرم رگولار نه تنگ است و نه گشاد؛ یقهٔ کلاسیک با کنف تقویتی، با و بدون کراوات جواب می‌دهد.\nقابل استفاده به‌صورت تک و زیر پالتو.' },
        { name: 'شلوار پارچه‌ای خاکستری زرین‌تار', slug: 'zarrintar-gray-chino-trousers', sku: 'SV-ZP-602', cat: 'pants', brand: 'zarrintar', price: 1890000, dprice: null, stock: 12, sold: 26, image: '/static/images/fx-p-pants-gray.jpg', sizes: SZ_PN, colors: BLACK,
          short: 'شلوار چینو با فرم تیپرد و پارچهٔ ضدچین‌ومچ',
          desc: 'شلوار خاکستری زرین‌تار از پارچهٔ چینو ضدچین‌ومچ ساخته شده؛ روز کاری کامل می‌پوشید و شکل اولیه را حفظ می‌کند.\nفرم تیپرد با نشیمن متوسط و کمر با کمربندنگهدار پهن، مناسب استایل رسمی و نیمه‌رسمی.\nجیب‌های جلو برش ایتالیایی و جیب پشت با دکمهٔ مخفی است.' },
        { name: 'سویشرت بژ یقه‌گرد سِرو بیسیک', slug: 'sarv-basic-beige-crewneck-sweatshirt', sku: 'SV-SB-404', cat: 'hoodies', brand: 'sarv-basic', price: 1560000, dprice: null, stock: 17, sold: 28, image: '/static/images/fx-p-sweat-beige.jpg', sizes: SZ_CL, colors: BEIGE,
          short: 'سویشرت پنبه‌ای یقه‌گرد با داخل برس‌خورده',
          desc: 'سویشرت بژ سِرو بیسیک داخلش برس‌خورده است؛ یعنی سطح داخلی نرم و گرم است بدون آنکه بیرون لباس حالت پرزدار داشته باشد.\nیقهٔ گرد دوجداره و مچ‌ها با روبان مقاوم تولید شده‌اند.\nرنگ بژ این مدل با جین آبی و کتانی سفید ست محبوب فصل است.' },
        { name: 'جکت جین کلاسیک آبی سِرو بیسیک', slug: 'sarv-basic-classic-denim-jacket', sku: 'SV-DJ-405', cat: 'men', brand: 'sarv-basic', price: 2890000, dprice: 2450000, stock: 10, sold: 22, image: '/static/images/fx-p-jacket-denim.jpg', sizes: SZ_CL, colors: NAVY,
          short: 'جکت جین با دنیم سنگ‌شور و فرم کلاسیک تروکِت',
          desc: 'جکت جین سِرو بیسیک بر اساس فرم کلاسیک تروکِت طراحی شده؛ دنیم ۱۲ اونس با کمی الاستیک برای راحتی حرکت شانه‌ها.\nدکمه‌های فلزی برنجی و دوخت دوطرفهٔ مقاوم، ماندگاری این جکت را تضمین می‌کنند.\nروی هودی و زیر پالتو قابل استفاده است؛ یک لایهٔ میانی همیشگی.' },
        { name: 'پالتو بلند مردانه مشکی ترمه', slug: 'termeh-black-mens-overcoat', sku: 'SV-TM-304', cat: 'men', brand: 'termeh', price: 6800000, dprice: null, stock: 5, sold: 9, image: '/static/images/fx-p-coatm-black.jpg', sizes: SZ_CL, colors: BLACK,
          short: 'پالتو پشمی بلند با یقهٔ انگلیسی و آستر کامل',
          desc: 'پالتوی مشکی ترمه از مخلوط پشم بافته شده و آستر کامل ساتن دارد؛ بلندی فرم آن تا زیر زانو است و روی کت و شلوار هم جا می‌گیرد.\nیقهٔ انگلیسی پهن و جیب‌های مخفی دوطرفه، ظاهری رسمی و ماندگار به آن داده‌اند.\nیک سرمایه‌گذاری چندفصلی برای کمد مردانه.' },
        { name: 'بوت چرم قهوه‌ای آویژه', slug: 'avijeh-brown-leather-boots', sku: 'SV-AB-502', cat: 'shoes', brand: 'avijeh', price: 4650000, dprice: null, stock: 0, sold: 14, image: '/static/images/fx-p-boots-brown.jpg', sizes: SZ_SH, colors: BEIGE,
          short: 'بوت چلسی چرم طبیعی با کف دوخت‌شده',
          desc: 'بوت چلسی آویژه از چرم طبیعی قهوه‌ای با کف دوخت‌شده (نه چسبی) تولید شده؛ همین تفاوت دوخت، عمر مفید بوت را چند برابر می‌کند.\nکش‌های کناری نرم هستند و پوشیدن آن را آسان می‌کنند و زیرهٔ لاستیکی، زمین‌های خیس را کنترل می‌کند.\nبا جین تیره و پالتو کاملاش، ست پاییزی کامل است.' },
        { name: 'شال نخی کرم سِرو بیسیک', slug: 'sarv-basic-cream-cotton-scarf', sku: 'SV-SC-703', cat: 'accessories', brand: 'sarv-basic', price: 640000, dprice: null, stock: 0, sold: 87, image: '/static/images/fx-p-scarf-cream.jpg', sizes: null, colors: WHITE,
          short: 'شال نخی سبک با لبهٔ دوجداره؛ مناسب همهٔ فصل‌ها',
          desc: 'شال کرم سِرو بیسیک از نخ پنبه‌ای سبک بافته شده و ابعاد ۷۵×۱۹۰ سانتی‌متر آن، انواع بستن را ممکن می‌کند.\nلبه‌ها دوجداره دوخته شده‌اند تا بعد از شست‌وشو موج نزنند.\nرنگ کرم این شال با همهٔ پالت سِرو ست می‌شود.' },
        { name: 'کمربند چرم مشکی زرین‌تار', slug: 'zarrintar-black-leather-belt', sku: 'SV-ZC-603', cat: 'accessories', brand: 'zarrintar', price: 890000, dprice: 750000, stock: 25, sold: 41, image: '/static/images/fx-p-belt-black.jpg', sizes: null, colors: BLACK,
          short: 'کمربند چرم طبیعی با سگک مات ضدخش',
          desc: 'کمربند زرین‌تار از چرم طبیعی یک‌تکه ساخته شده و سگک مات آن ضدخش است؛ عرض ۳.۵ سانتی‌متر برای شلوار پارچه‌ای و جین هر دو مناسب است.\nقابل کوتاه کردن در کوتاهی چرم با ضمانت سِرو.' },
    ];
    const insertProduct = db.prepare(`INSERT INTO products (name, slug, sku, category_id, brand_id, price, discount_price, stock, views, image, sizes, colors, short_description, description, key_features, specs, guarantee, featured, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active')`);
    products.forEach(p => {
        const feats = JSON.stringify([
            'پارچهٔ درجه‌یک با کنترل کیفی سِرو',
            'دوخت تمیز و آستر کامل',
            'امکان تعویض سایز تا ۷ روز',
            'بسته‌بندی مخصوص برند سِرو',
        ]);
        const specRows = JSON.stringify([
            { group: 'جنس و دوخت', key: 'جنس پارچه', value: p.cat === 'shoes' || p.cat === 'accessories' ? 'چرم طبیعی / پنبه' : 'پنبه، ویسکوز و کرپ (بسته به مدل)' },
            { group: 'جنس و دوخت', key: 'نوع دوخت', value: 'دوخت صنعتی با کنترل کیفی' },
            { group: 'سایز و فرم', key: 'سایزهای موجود', value: p.sizes ? JSON.parse(p.sizes).join('، ') : 'تک‌سایز' },
            { group: 'سایز و فرم', key: 'فرم لباس', value: p.cat === 'hoodies' ? 'اورسایز' : 'ریگولار' },
            { group: 'نگهداری', key: 'شست‌وشو', value: p.cat === 'shoes' ? 'تمیزکردن با دستمال نمناک' : 'ماشین لباسشویی، دمای ۳۰ درجه' },
            { group: 'نگهداری', key: 'اتو', value: p.cat === 'shoes' ? '—' : 'دمای متوسط، از رو آستر' },
        ]);
        insertProduct.run(p.name, p.slug, p.sku, C(p.cat), B(p.brand), p.price, p.dprice, p.stock, p.sold, p.image, p.sizes, JSON.stringify(p.colors), p.short, p.desc, feats, specRows, 'ضمانت اصالت و کیفیت سِرو', p.featured || 0);
    });
    // Posts — مجله سِرو
    const posts = [
        { title: 'رنگ‌های پاییز ۱۴۰۵؛ پالت این فصل را بشناسید', slug: 'autumn-1405-color-palette', excerpt: 'از کاملاش و بژ تا سرمه‌ای و زغالی؛ با پالت رنگی این فصل، ست‌کردن را ساده کنید.', content: '<p>هر فصل یک پالت رنگی دارد و پاییز ۱۴۰۵ سالِ رنگ‌های گرم و خاکی است. اگر بخواهیم کل فصل را در پنج رنگ خلاصه کنیم، این پنج رنگ را داریم: <strong>کاملاش، بژ گرم، زغالی، سرمه‌ای و یک قرمز عمیق</strong> برای تاکید.</p><h3>قانون سه‌رنگ</h3><p>ساده‌ترین راه برای ست‌کردنِ بدون استرس، قانون سه‌رنگ است: دو رنگ پایه (مثلاً بژ و زغالی) و یک رنگ تاکیدی (مثلاً قرمز عمیق در شال یا کیف). بیشتر از این، استایل را شلوغ می‌کند.</p><h3>چطور رنگ تاکیدی را انتخاب کنیم؟</h3><p>اگر کمد شما خنثی است، هر رنگ تاکیدی جواب می‌دهد. اگر لباس‌های رنگی زیاد دارید، قرمز عمیق و خردلی امن‌ترین انتخاب‌ها هستند.</p><p>در کالکشن پاییز سِرو، همهٔ محصولات حول همین پالت طراحی شده‌اند؛ یعنی هر دو محصول از فروشگاه به‌راحتی با هم ست می‌شوند.</p>', cover: '/static/images/fx-blog-1.jpg', cat: 'استایل' },
        { title: 'راهنمای انتخاب سایز؛ دیگر اشتباه نکنید', slug: 'size-guide-no-more-mistakes', excerpt: 'یک متر، پنج دقیقه و جدول سایز؛ با این روش دیگر سایز اشتباه سفارش نمی‌دهید.', content: '<p>بیشترین دلیل مرجوعی‌های سایز، حدس‌زدن است. با یک متر خیاطی و پنج دقیقه وقت، می‌توانید سایز درست خود را دقیق پیدا کنید.</p><h3>سه اندازهٔ اصلی</h3><p>برای بالاتنه، <strong>دور سینه</strong> را در پرترین قسمت اندازه بگیرید. برای پایین‌تنه، <strong>دور کمر</strong> در باریک‌ترین نقطه و <strong>دور باسن</strong> در پرترین قسمت. متر باید نرم و نه کشیده روی بدن باشد.</p><h3>جدول سایز سِرو</h3><p>در صفحهٔ هر محصول، جدول مشخصات شامل سایزهای موجود است. اگر بین دو سایز مردد بودید، برای فرم اورسایز سایز بزرگ‌تر و برای فرم ریگولار سایز دقیق‌تر را انتخاب کنید.</p><p>هر سفارش سِرو تا هفت روز امکان تعویض سایز دارد؛ پس با خیال راحت سفارش دهید.</p>', cover: '/static/images/fx-blog-2.jpg', cat: 'راهنمای خرید' },
        { title: 'کمد کپسولی چیست و چطور بسازیم؟', slug: 'capsule-wardrobe-guide', excerpt: 'با بیست لباس هوشمندانه، یک ماه استایل بدون تکرار داشته باشید.', content: '<p>کمد کپسولی یعنی مجموعه‌ای کوچک از لباس‌هایی که همه با هم ست می‌شوند. نتیجه؟ صبح‌ها دیگر سرِ «امروز چی بپوشم» وقت تلف نمی‌کنید.</p><h3>شروع با بیسیک‌ها</h3><p>پایهٔ کمد کپسولی، بیسیک‌های خنثی هستند: دو تی‌شرت باکیفیت، یک شلوار جین تیره، یک شلوار پارچه‌ای، یک پیراهن آکسفورد و یک پالتو خنثی. همهٔ این‌ها باید در پالت رنگی واحدی باشند تا هر ترکیبی جواب دهد.</p><h3>لایه‌های تاکیدی</h3><p>بعد از بیسیک‌ها، دو یا سه لایهٔ تاکیدی اضافه کنید: هودی، جکت جین و یک شومیز حساب‌شده. همین بیست قطعه، بیش از سی ست متفاوت می‌سازد.</p><p>بیسیک‌های سِرو دقیقاً برای همین هدف طراحی شده‌اند: رنگ‌های هماهنگ، فرم‌های استاندارد و کیفیت ماندگار.</p>', cover: '/static/images/fx-blog-3.jpg', cat: 'سبک زندگی' },
    ];
    const insertPost = db.prepare(`INSERT INTO posts (title, slug, excerpt, content, cover_image, author_id, category, status) VALUES (?, ?, ?, ?, ?, 1, ?, 'published')`);
    posts.forEach(p => insertPost.run(p.title, p.slug, p.excerpt, p.content, p.cover, p.cat));
    // Settings
    const settings = [
        { k: 'site_name', v: 'سِرو' },
        { k: 'site_tagline', v: 'مد و پوشاک' },
        { k: 'site_title', v: 'سِرو | فروشگاه آنلاین مد و پوشاک' },
        { k: 'site_description', v: 'فروشگاه آنلاین پوشاک سِرو؛ خرید مانتو، پیراهن، بلوز، تی‌شرت، شلوار، هودی، کفش و اکسسوری با ضمانت اصالت کالا، تعویض سایز و ارسال سریع' },
        { k: 'phone', v: '۰۲۱-۹۱۰۰۹۱۰۰' },
        { k: 'mobile', v: '۰۹۱۲-۳۴۵-۶۷۸۹' },
        { k: 'email', v: 'hello@sarvstyle.ir' },
        { k: 'address', v: 'تهران، خیابان ولیعصر، نرسیده به پارک ساعی، برج آفتاب، طبقهٔ دوم، واحد ۱۲' },
        { k: 'shipping_cost', v: '68000' },
        { k: 'currency', v: 'تومان' },
        { k: 'footer_about', v: 'سِرو برند پوشاک ایرانی است که با تمرکز بر پارچهٔ درجه‌یک، دوخت تمیز و طراحی مینیمال، لباس‌های هر روز و مجلسی را برای خانم‌ها و آقایان تولید می‌کند. هر محصول پیش از ارسال کنترل کیفی می‌شود.' },
        { k: 'og_image', v: '/static/images/og-default.png' },
        { k: 'instagram', v: 'https://instagram.com/sarv.style' },
        { k: 'telegram', v: 'https://t.me/sarv_style' },
        { k: 'whatsapp', v: '+989121234567' },
        { k: 'stat_years', v: '12' },
        { k: 'stat_customers', v: '48000' },
        { k: 'stat_projects', v: '32000' }
    ];
    const insertSetting = db.prepare(`INSERT INTO settings (key, value) VALUES (?, ?)`);
    settings.forEach(s => insertSetting.run(s.k, s.v));
    // ----- Site content blocks (editable from admin) -----
    const insertBlock = db.prepare(`INSERT INTO site_blocks (page, section, icon, image, title, description, href, sort_order, is_active) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)`);
    // Home → hero slider
    [
        { img: '/static/images/fx-hero-1.jpg', title: 'کالکشن پاییز و زمستان سِرو', sub: 'پالت گرم کاملاش و بژ؛ استایلی که ماندگار است', cta: 'مشاهدهٔ کالکشن', href: '/products?category=women' },
        { img: '/static/images/fx-hero-2.jpg', title: 'بسیک‌های مردانه سِرو', sub: 'تی‌شرت، پیراهن و پالتو با فرم‌های استاندارد', cta: 'خرید مردانه', href: '/products?category=men' },
        { img: '/static/images/fx-hero-3.jpg', title: 'حراج پایان فصل', sub: 'تا ۴۰٪ تخفیف روی منتخب کالکشن‌ها', cta: 'دیدن تخفیف‌ها', href: '/products?sort=discount' },
    ].forEach((s, i) => insertBlock.run('home', 'hero', s.cta, s.img, s.title, s.sub, s.href, i));
    // Home → side banners
    [
        { icon: 'fa-shirt', title: 'کالکشن زنانه', sub: 'استایل پاییزی', href: '/products?category=women', img: '/static/images/fx-banner-side-1.jpg' },
        { icon: 'fa-fire', title: 'حراج پایان فصل', sub: 'تا ۴۰٪ تخفیف', href: '/products?sort=discount', img: '/static/images/fx-banner-side-2.jpg' },
    ].forEach((s, i) => insertBlock.run('home', 'side_banner', s.icon, s.img || null, s.title, s.sub, s.href, i));
    // Home → mid banners
    [
        { cta: 'مشاهده', title: 'کالکشن مردانه', sub: 'بسیک‌های هر روز', href: '/products?category=men', img: '/static/images/fx-banner-mid-1.jpg' },
        { cta: 'مشاهده', title: 'کیف و اکسسوری', sub: 'جزئیاتی که استایل را کامل می‌کند', href: '/products?category=accessories', img: '/static/images/fx-banner-mid-2.jpg' },
    ].forEach((s, i) => insertBlock.run('home', 'mid_banner', s.cta, s.img || null, s.title, s.sub, s.href, i));
    // Home → features
    [
        { icon: 'fa-truck-fast', title: 'ارسال سریع', desc: 'رایگان برای خرید بالای ۳ میلیون تومان' },
        { icon: 'fa-shield-halved', title: 'ضمانت اصالت', desc: 'کنترل کیفی تک‌به‌تک محصولات' },
        { icon: 'fa-rotate-left', title: '۷ روز تعویض سایز', desc: 'تغییر سایز بدون دغدغه' },
        { icon: 'fa-credit-card', title: 'پرداخت امن', desc: 'درگاه معتبر و کارت‌به‌کارت' },
    ].forEach((f, i) => insertBlock.run('home', 'features', f.icon, null, f.title, f.desc, null, i));
    // About → why us
    [
        { icon: 'fa-check', title: 'پارچهٔ درجه‌یک با تامین‌کنندگان ثابت', desc: '' },
        { icon: 'fa-check', title: 'کنترل کیفی تک‌به‌تک پیش از ارسال', desc: '' },
        { icon: 'fa-check', title: 'طراحی مینیمال و ماندگار، نه مدِ یک‌ماهه', desc: '' },
        { icon: 'fa-check', title: 'تعویض سایز آسان تا ۷ روز', desc: '' },
        { icon: 'fa-check', title: 'بسته‌بندی شکیل و ارسال سریع به سراسر کشور', desc: '' },
    ].forEach((f, i) => insertBlock.run('about', 'why_us', f.icon, null, f.title, f.desc, null, i));
    // Footer → quick links
    [
        { title: 'تازه‌ترین‌ها', href: '/products?sort=newest' },
        { title: 'پرفروش‌ها', href: '/products?sort=popular' },
        { title: 'حراج پایان فصل', href: '/products?sort=discount' },
        { title: 'مجلهٔ سِرو', href: '/blog' },
        { title: 'دربارهٔ ما', href: '/about' },
    ].forEach((f, i) => insertBlock.run('footer', 'quick_links', null, null, f.title, null, f.href, i));
    // Instagram grid (home)
    [
        { img: '/static/images/fx-p-dress-black.jpg' },
        { img: '/static/images/fx-p-sneakers-white.jpg' },
        { img: '/static/images/fx-p-coatw-camel.jpg' },
        { img: '/static/images/fx-p-hoodie-black.jpg' },
        { img: '/static/images/fx-p-bag-black.jpg' },
        { img: '/static/images/fx-p-tshirt-white.jpg' },
    ].forEach((s, i) => insertBlock.run('home', 'instagram', null, s.img, 'استایل سِرو', '@sarv.style', 'https://instagram.com/sarv.style', i));
    // ----- Site pages (rich content) -----
    const insertPage = db.prepare(`INSERT INTO site_pages (page, section, title, subtitle, body, is_active) VALUES (?, ?, ?, ?, ?, 1)`);
    insertPage.run('home', 'hero',
        'استایل تو، <span class="accent-text">امضای سِرو</span>',
        'از بیسیک‌های هر روز تا لباس‌های حساب‌شدهٔ مهمانی؛ همهٔ آنچه کمد شما لازم دارد.',
        null);
    insertPage.run('about', 'intro',
        'داستان سِرو',
        'برند پوشاک ایرانی با تمرکز بر کیفیت و مینیمالیسم',
        '<p>سِرو در سال ۱۳۹۳ با یک ایدهٔ ساده شروع شد: لباسی بسازیم که آدم‌ها سال‌ها بپوشند، نه یک فصل. در بازار شلوغ پوشاک، بیشتر برندها یا روی قیمت وسوسه می‌شوند یا روی طرح‌های زودگذر؛ ما مسیر سوم را انتخاب کردیم: <strong>پارچهٔ درجه‌یک، دوخت تمیز و طراحی مینیمال</strong>.</p><p>کارگاه ما در تهران از روز اول با تامین‌کنندگان ثابت پارچه کار می‌کند و هر محصول پیش از بسته‌بندی، تک‌به‌تک کنترل کیفی می‌شود. همین سخت‌گیری است که مشتری‌های سِرو را به مشتری‌های همیشگی تبدیل کرده است.</p>');
    insertPage.run('about', 'mission',
        'فلسفهٔ طراحی ما',
        null,
        '<p>ما معتقدیم لباس خوب سه ویژگی دارد: راحت است، بعد از ده بار شست‌وشو هم سرِ حرفش می‌ماند، و با بقیهٔ کمد شما ست می‌شود. به همین دلیل همهٔ کالکشن‌های سِرو حول یک پالت رنگی مشترک طراحی می‌شوند؛ هر دو محصول از فروشگاه، به‌راحتی کنار هم می‌نشینند.</p><p>در کنار طراحی، پاسخ‌گویی برای ما یک بخش پشتیبانی نیست؛ بخشی از محصول است. تعویض سایز تا هفت روز، مشاورهٔ استایل در شبکه‌های اجتماعی و بسته‌بندی‌ای که هدیه‌دادن را آسان می‌کند، بخشی از همان قول ما هستند.</p>');
    insertPage.run('privacy', 'body',
        'حریم خصوصی کاربران',
        'سیاست حفظ اطلاعات در سِرو',
        '<h3>اطلاعات جمع‌آوری‌شده</h3><p>ما تنها اطلاعاتی را دریافت می‌کنیم که برای پردازش سفارش ضروری است: نام، شماره تماس، ایمیل (اختیاری) و آدرس ارسال. اطلاعات کارت بانکی هرگز در سایت شما ثبت یا ذخیره نمی‌شود؛ پرداخت در درگاه بانکی معتبر انجام می‌گیرد.</p><h3>استفاده از اطلاعات</h3><p>اطلاعات شما فقط برای پردازش سفارش، هماهنگی ارسال و اطلاع‌رسانی‌های مرتبط با خرید استفاده می‌شود و به هیچ شخص ثالثی فروخته یا واگذار نمی‌شود.</p><h3>خبرنامه و پیامک</h3><p>عضویت در خبرنامه اختیاری است و در هر پیام می‌توانید عضویت را لغو کنید.</p>');
    insertPage.run('terms', 'body',
        'شرایط استفاده، ارسال و بازگشت کالا',
        'قوانین خرید از فروشگاه سِرو',
        '<h3>پذیرش قوانین</h3><p>ثبت سفارش در فروشگاه سِرو به منزلهٔ پذیرش کامل این شرایط است.</p><h3>قیمت‌ها و موجودی</h3><p>همهٔ قیمت‌ها به تومان و شامل مالیات بر ارزش افزوده نیستند؛ مالیات در مرحلهٔ پرداخت محاسبه می‌شود. در صورت اتمام موجودی پس از ثبت سفارش، مبلغ ظرف حداکثر ۷۲ ساعت کاری بازگردانده می‌شود.</p><h3>ارسال سفارش‌ها</h3><p>سفارش‌های تهران با پیک، و سفارش‌های شهرستان با پست پیشتاز یا تیپاکس ارسال می‌شوند. هزینهٔ ارسال ۶۸٬۰۰۰ تومان است و برای خریدهای بالای ۳٬۰۰۰٬۰۰۰ تومان رایگان است. سفارش‌های تا ساعت ۱۴، همان روز پردازش می‌شوند.</p><h3>تعویض سایز و بازگشت کالا</h3><p>تا هفت روز پس از دریافت، امکان تعویض سایز یا بازگشت کالا وجود دارد؛ به شرطی که محصول استفاده نشده، پلاک‌ها جدا نشده و بسته‌بندی سالم باشد. لباس‌های زیر و شال‌های پوشیده‌شده به دلایل بهداشتی قابل بازگشت نیستند.</p><h3>ضمانت اصالت</h3><p>همهٔ محصولات سِرو تولید همین برند هستند و در صورت هرگونه ایراد دوخت، تعمیر یا تعویض رایگان انجام می‌شود.</p>');
    // Sample comments (approved) on posts
    db.prepare(`INSERT INTO comments (post_id, author_name, author_email, content, status) VALUES (1, 'نگار محمدی', 'negar@example.com', 'مقالهٔ پالت رنگی خیلی به من کمک کرد، ممنون از تیم سِرو.', 'approved')`).run();
    db.prepare(`INSERT INTO comments (post_id, author_name, author_email, content, status) VALUES (2, 'سعید کریمی', 'saeed@example.com', 'لطفاً جدول سایز پالتوها هم اضافه کنید.', 'pending')`).run();
    // Sample order (fashion)
    const orderRes = db.prepare(`INSERT INTO orders (order_number, user_id, customer_name, customer_phone, customer_email, shipping_address, shipping_city, subtotal, shipping_cost, total, status) VALUES (?, 2, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')`).run('SRV-' + Date.now().toString().slice(-8), 'مشتری نمونه', '09121234567', 'customer@example.com', 'تهران، خیابان آزادی، کوچه بهار، پلاک ۱۲', 'تهران', 3878000, 68000, 3946000);
    db.prepare(`INSERT INTO order_items (order_id, product_id, product_name, product_sku, variant, unit_price, quantity, total) VALUES (?, ?, ?, ?, ?, ?, 1, ?)`).run(orderRes.lastInsertRowid, C('hoodies'), 'هودی اورسایز مشکی سِرو بیسیک', 'SV-BH-401', 'سایز: L • رنگ: مشکی', 1480000, 1480000);
    db.prepare(`INSERT INTO order_items (order_id, product_id, product_name, product_sku, variant, unit_price, quantity, total) VALUES (?, ?, ?, ?, ?, ?, 1, ?)`).run(orderRes.lastInsertRowid, C('tshirts') , 'تی‌شرت سفید نخی سِرو بیسیک', 'SV-TW-402', 'سایز: M • رنگ: سفید', 420000, 420000);
    // Sample ticket / message / newsletter
    db.prepare(`INSERT INTO tickets (ticket_number, user_id, subject, message, status) VALUES (?, 2, ?, ?, 'open')`).run('TKT-' + Date.now().toString().slice(-6), 'سوال درباره تعویض سایز', 'سلام، اگر سایز هودی تنگ باشد، مراحل تعویض چطور است؟');
    db.prepare(`INSERT INTO messages (name, email, phone, subject, body) VALUES (?, ?, ?, ?, ?)`).run('مریم احمدی', 'maryam@test.com', '09131111111', 'درخواست همکاری در فروش', 'سلام، من فروشگاه پوشاک در شیراز دارم و علاقه‌مند به همکاری عمده با سِرو هستم.');
    db.prepare(`INSERT INTO newsletter_subscribers (email) VALUES (?)`).run('subscriber@example.com');
});
tx();
// Fix sample order subtotal/total to match its items (computed with code, not head math)
try {
    const o = db.prepare(`SELECT id FROM orders ORDER BY id DESC LIMIT 1`).get();
    if (o) {
        const rows = db.prepare(`SELECT unit_price, quantity FROM order_items WHERE order_id = ?`).all(o.id);
        const subtotal = rows.reduce((s, r) => s + r.unit_price * r.quantity, 0);
        const ship = parseInt(db.prepare(`SELECT value FROM settings WHERE key = 'shipping_cost'`).get()?.value || '68000', 10);
        db.prepare(`UPDATE orders SET subtotal = ?, shipping_cost = ?, total = ?, tax = 0 WHERE id = ?`).run(subtotal, ship, subtotal + ship, o.id);
    }
}
catch (e) { console.error('[seed] order total fix:', e.message); }
console.log('✅ SARV fashion database seeded successfully!');
console.log('   Admin:    admin@sarvstyle.ir / admin123');
console.log('   Customer: customer@example.com / 123456');
process.exit(0);
