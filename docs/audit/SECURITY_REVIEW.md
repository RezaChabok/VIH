# بازبینی امنیتی VIH

تاریخ: 2026-12-07
دامنه: تحلیل ایستا و آزمون‌های mock روی working tree محلی؛ بدون scan شبکه، بدون فراخوانی RapidAPI/OpenAI/Telegram، بدون اجرای کانتینر و بدون تغییر source code.

## خلاصه

در فایل‌های بررسی‌شده، exploit مستقیم SQL injection، command injection یا endpoint ورودی Telegram مشاهده نشد. این به معنی اثبات نبود آسیب‌پذیری نیست: آزمون dynamic روی سرویس‌ها انجام نشده، secret scan تاریخچه‌ی Git اجرا نشده و audit dependency به دلیل timeout شبکه نتیجه نداده است.

سطح خطر اصلیِ فعلی، اتکای workflow به actionهای mutable tag، reliability در برابر workload ترتیبی/timeout، نبود retry/backoff و مدیریت ساده‌ی schema است. ریسک‌های SSRF، prompt injection و poisoning فقط پس از افزودن article extraction/RAG/LLM ایجاد می‌شوند؛ در کد فعلی LLM و RAG وجود ندارد.

## یافته‌های تأییدشده

### SEC-01 — GitHub Actions به action tagهای mutable متکی است

شدت: متوسط (supply-chain).
مسیر: `.github/workflows/daily_security_feed.yml:21-27,34-36,55-58`.

`actions/checkout@v4`, `actions/cache/restore@v4`, `actions/setup-python@v5` و `actions/cache/save@v4` با version tag ارجاع داده شده‌اند، نه full-length commit SHA. اگر tag upstream جابه‌جا یا مخزن action compromise شود، workflow‌ای که secrets دارد ممکن است کد متفاوت اجرا کند. GitHub مستنداً pin کردن به SHA کامل را برای کاهش این خطر توصیه می‌کند.[25]

راهکار: pin به SHA کامل تأییدشده از repo اصلی، comment با version متناظر، Dependabot برای به‌روزرسانی، و بررسی permission هر action.

### SEC-02 — `.gitignore` فقط `.env` دقیق را مستثنا می‌کند

شدت: پایین تا متوسط، مشروط به ساخت فایل‌های secret دیگر.
مسیر: `.gitignore:152-160` در برابر `.dockerignore:1-4`.

Git ignore برای `.env` است، نه `.env.*`; `.dockerignore` پوشش گسترده‌تری دارد و `.env.example` را allowlist می‌کند. اگر کاربر ` .env.production`, `.env.local` یا فایل مشابه بسازد، Docker build آن را حذف می‌کند اما Git ممکن است آن را ignore نکند. در این بررسی وجود secret واقعی در آن نام‌ها اثبات نشد.

راهکار: به `.gitignore` الگوی `.env.*` و exception صریح `!.env.example` اضافه شود؛ قبل از commit، status و secret scanning اجرا شود؛ در صورت افشا، rotate/revoke.

### SEC-03 — درخواست‌های بیرونی بدون retry/backoff و run budget

شدت: متوسط (availability و از دست‌رفتن پوشش داده).
مسیر: `main.py:89-108`, `scrapers/twitter_scraper.py:14-26`, `scrapers/medium_scraper.py:52-85`, `bot/telegram_bot.py:25-40`.

Network errors/HTTP errors به log تبدیل می‌شوند ولی retry، `Retry-After`, exponential backoff یا checkpoint وجود ندارد. 73 واژه به‌ترتیب اجرا می‌شوند و حداکثر نظری 511 درخواست scraper با timeout 15 ثانیه دارند؛ workflow timeout 20 دقیقه دارد. مهم‌تر اینکه `main.py:91-103` خطاهای هر source را می‌گیرد و ادامه می‌دهد و `main.py:107-108` بدون بررسی نتیجه پیام «completed» می‌فرستد؛ workflow در `:53,55-60` خروج موفق را به‌عنوان `success()` می‌پذیرد و snapshot ذخیره می‌کند. پس شکست جزئی می‌تواند در CI به‌صورت موفق/کامل گزارش شود. این محاسبه latency واقعی نیست.

راهکار: per-source request budget، cap نتایج و پیام‌ها، retry محدود و jitter، checkpoint روزانه، queue با `next_retry_at`, health/status summary؛ completion فقط برای run کامل و status/exit صریح برای partial run. Snapshot save policy باید partial state را مشخص کند.

### SEC-04 — schema migration و startup side effect ندارند

شدت: متوسط (داده و عملیات).
مسیر: `database.py:7-24,39-44`.

`create_engine` و `create_all` در import path انجام می‌شود. `create_all` جدول جدید را می‌سازد، اما ستون/constraint موجود را versioned migration نمی‌کند. اتصال اولیه‌ی DB نیز بخشی از import است. این مشکل exploit مستقیم نیست، اما refactor RAG با DB قدیمی می‌تواند نیاز به migration دستی/نامطمئن ایجاد کند.

راهکار: migration versioned، backup قبل از migration، آزمون migrate-forward و restore، و جداسازی initialization از module import.

### SEC-05 — dependency inventory ناقص و advisory وضعیت نامعلوم

شدت: متوسط برای supply-chain/reproducibility؛ CVE مشخصی تأیید نشده.
مسیر: `requirements.txt:1-6`.

پین نسخه‌ی مستقیم وجود دارد اما transitive dependencyها/hashها lock نیستند. `beautifulsoup4` و `python-telegram-bot` در کدهای بررسی‌شده استفاده نمی‌شوند. `pip-audit` به‌دلیل timeout در `pypi.org`/`files.pythonhosted.org` نتیجه نداد؛ هیچ نتیجه‌ای برای وجود/عدم وجود CVE گزارش نمی‌شود.

راهکار: packageهای بلااستفاده حذف، dependency lock/hash تولید، audit در شبکه‌ی معتبر، و خروجی SBOM نگهداری شود.

### SEC-06 — cache در workflow مخزن اصلی دیتابیس پایدار نیست

شدت: متوسط برای durability؛ امنیتی به‌تنهایی نیست.
مسیر: `.github/workflows/daily_security_feed.yml:24-32,55-60`.

workflow فایل `vih.db` را از cache برمی‌گرداند. GitHub cache برای فایل‌های قابل‌بازتولید در نظر گرفته شده و job باید در نبود cache هم قادر به ادامه باشد؛ cache همچنین state مشترک است و داده‌ی برگشتی باید untrusted تلقی شود. در SQLite این DB داده‌ی مشتق‌شده/محتوای منابع بیرونی است، نه محل ذخیره‌ی secret.[24] README در `:129,148-149` به‌درستی هشدار best-effort/eviction می‌دهد؛ این finding درباره‌ی پیامد فنی استفاده از cache به‌عنوان state پایدار است، نه نقص آگاهی مستندات.

راهکار: اجرای اصلی را روی SQLite محلی پایدار قرار دهید؛ اگر GitHub Actions ادامه یافت، cache را فقط accelerator بدانید، نه canonical store. SQLite backup API و integrity check به‌کار ببرید.

### SEC-07 — Base imageها به digest ثابت نشده‌اند

شدت: پایین، بازتولیدپذیری زنجیره‌ی build.
مسیرها: `Dockerfile:1`, `docker-compose.yml:3`.

Build از `python:3.10-slim` و `postgres:15-alpine` tag استفاده می‌کند، نه image digest. Tag می‌تواند بعداً به image دیگری اشاره کند و همان commit ممکن است image متفاوت بسازد؛ Docker pin کردن base image را برای build قابل‌بازتولید توصیه می‌کند.[38] هیچ compromise/CVE مشخصی در imageها شناسایی نشده است.

راهکار: digest pinning، به‌روزرسانی با review و rebuild test.

## یافته‌های احتمالی/تأییدنشده

### POT-01 — canonical URL variantها ممکن است از Medium dedupe عبور کنند

شدت احتمالی: پایین.
مسیرها: `scrapers/medium_scraper.py:29-41`, `database.py:34-37`.

کلید dedupe، URL خام API است. اگر URLهای tracking/canonical مختلف به یک مقاله اشاره کنند، duplicate record/notification ممکن است. چون live response نگرفتیم، وجود این variantها در feed تأیید نشده است. راهکار: نگه‌داشتن original/canonical URL، normalization و fixture tests.

## ریسک‌های معماری آینده، نه باگ فعلی

### FUT-01 — SSRF در استخراج URL مقاله

اکنون extractor صفحه‌ی دلخواه نمی‌گیرد؛ پس SSRF تأییدشده‌ای وجود ندارد. اگر Medium/API/محتوای کاربر به downloader URL بدهد، پذیرش URL کامل می‌تواند localhost/private/metadata service را هدف بگیرد. OWASP ترجیح allowlist، کنترل IP پس از DNS و بررسی redirectها را توصیه می‌کند.[26]

پیشگیری: محدودکردن scheme به HTTPS، allowlist domainهای قابل‌قبول هر source، رد IPهای loopback/private/link-local, DNS rebinding protection، validate هر redirect، size/time limits، و عدم ارسال cookie/credential.

### FUT-02 — indirect prompt injection در مقاله/RAG

اکنون LLM وجود ندارد. بعداً متن public webpage، third-party API، یا chunk بازیابی‌شده می‌تواند دستور مخرب داشته باشد؛ prompt به‌تنهایی مرز امنیتی قابل‌اتکا نیست. OWASP این الگو را indirect prompt injection می‌داند و شدت را به اختیار ابزارهای agent وابسته می‌کند.[27]

پیشگیری: محتوا را داده‌ی untrusted علامت‌گذاری، هیچ shell/browser/MCP/write tool به مدل ندهید، خروجی را schema-validate کنید، prompt/output را log نکنید، و هیچ تصمیم ارسال/حذف/اجرای کد را به LLM واگذار نکنید.

### FUT-03 — poisoning و metadata/filter failure در vector index

RAG corpus از منابع بیرونی می‌آید؛ article ناقص یا poisoned می‌تواند رتبه‌ی بازیابی را منحرف کند. OWASP این دسته را برای data/model/vector-store weaknesses جداگانه لحاظ می‌کند.[28]

پیشگیری: source provenance و trust tier، content hash/dedup، query filters، index version، re-embedding tests، و answer citations به article/chunk.

## کنترل‌های مثبت و مواردی که نباید به‌عنوان finding شمرده شوند

- `bot/telegram_bot.py:29-35` عمداً فقط نوع exception را log می‌کند، نه request URL دارای token. آزمون regression `tests/test_regressions.py:51-64` این redaction را پوشش می‌دهد.
- GitHub secrets به‌صورت environment variables به job داده می‌شوند (`workflow:45-53`)، و `permissions: contents: read` تنظیم شده است (`workflow:12-13`).
- `Dockerfile:15` از non-root user استفاده می‌کند؛ `docker-compose.yml:10-11` DB port را روی `127.0.0.1` bind می‌کند.
- در کد فعلی Telegram bot فقط پیام outbound می‌فرستد؛ update polling/webhook و command execution وجود ندارد. پس «دسترسی غیرمجاز به command bot» با وضعیت فعلی اثبات نشده است.
- SQLAlchemy `filter_by` برای جست‌وجوی ID/URL استفاده شده؛ raw SQL دیده نشد.

## آزمون‌های امنیتی و محدودیت پوشش

- 7/7 regression tests با mocks موفق شدند؛ این tests کنترل‌های اعلام‌شده را می‌سنجند، نه penetration test واقعی.
- `compileall` و Compose config موفق.
- Ruff: 12 lint finding؛ شامل import-order و broad exception handling، نه scanner امنیتی.
- `pip-audit` ناموفق به‌علت timeout؛ dependency advisory audit باز می‌ماند.
- secret scan تاریخچه‌ی Git، `actionlint`, container scan, live API testing و network testing اجرا نشدند.
- هیچ پیام واقعی Telegram و هیچ درخواست RapidAPI/OpenAI فرستاده نشد.

## اولویت اصلاح

1. Pin کردن actionها به commit SHA و اصلاح `.gitignore`.
2. run budget, output cap, retry/backoff و گزارش partial failure.
3. migration/backup قبل از افزودن tables.
4. dependency lock و audit در محیط دسترس‌پذیر.
5. پیش از downloader یا LLM: SSRF boundary, prompt-injection isolation و provenance.

## Sources

[24] https://docs.github.com/en/actions/concepts/workflows-and-actions/dependency-caching
[25] https://docs.github.com/en/actions/security-for-github-actions/security-guides/security-hardening-for-github-actions
[26] https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html
[27] https://genai.owasp.org/llm2026/llm012026-prompt-injection
[28] https://genai.owasp.org/llm2026/llm052026-data-and-model-poisoning
[38] https://docs.docker.com/build/building/best-practices — Docker Build Best Practices: Pin Base Image Versions
