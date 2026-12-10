# ممیزی مخزن VIH

تاریخ بررسی: 2026-12-07
دامنه: بررسی ایستای کد و پیکربندیِ درخت کاری محلی `/home/work/VIH`؛ بدون تغییر کد، بدون اجرای API واقعی، بدون ارسال Telegram و بدون عملیات دارای هزینه.

## نتیجه اجرایی

VIH در وضعیت فعلی یک گردآورنده‌ی ترتیبی OSINT است، نه عامل هوشمند یا سامانه‌ی RAG. `main.py` با 73 عبارت جست‌وجو، Twitter/X را از طریق RapidAPI می‌خواند، سپس Medium را از طریق RapidAPI جست‌وجو می‌کند؛ رکوردهای جدید را با SQLAlchemy در SQLite یا PostgreSQL ثبت می‌کند و به یک chat مشخص در Telegram می‌فرستد. کد فعلی نه متن کامل مقاله را آرشیو می‌کند، نه embedding یا LLM دارد، نه پرس‌وجوی تعاملی از Telegram.

آزمون regression موجود، کامپایل Python و اعتبارسنجی پیکربندی Compose موفق بودند. Ruff خطاهای lint گزارش کرد. بررسی آسیب‌پذیری dependencyها به‌علت timeout شبکه کامل نشد؛ بنابراین درباره‌ی پاک‌بودن dependencyها از advisory نتیجه‌گیری نمی‌شود.

## دامنه و اعتبار نتیجه

- بررسی روی `main` و commit محلی `5e3afb5` انجام شد؛ remote در این کار دوباره fetch نشد.
- در شروع، 9 فایل tracked تغییر محلی داشتند و `Dockerfile`، `.dockerignore` و `tests/` untracked بودند. این تغییرها به این ممیزی نسبت داده نمی‌شوند. بعد از ساخت گزارش‌ها، فایل‌های همین پوشه نیز افزوده می‌شوند.
- منبع بررسی، محتوای فعلی working tree است، نه صرفاً نسخه‌ی commit یا آخرین نسخه‌ی GitHub.
- `tests/test_regressions.py` با mock اجرا شد؛ سرویس‌های RapidAPI، OpenAI و Telegram فراخوانی نشدند.
- هیچ secret واقعی در این گزارش درج نشده است. `.env.example` فقط placeholder داشت؛ اسکن کامل secret در تاریخچه‌ی Git اجرا نشده است.

## ساختار و جریان داده‌ی فعلی

1. `config.py:1-7` پنج مقدار اجباری را از `python-decouple` می‌خواند.
2. `main.py:8-11` دو scraper و یک `SecurityBot` می‌سازد.
3. `main.py:13-87` شامل 73 کلیدواژه است.
4. `main.py:89-105` برای هر واژه ابتدا یک جست‌وجوی Twitter، سپس یک جست‌وجوی Medium و حداکثر پنج درخواست اطلاعات مقاله انجام می‌دهد؛ جریان ترتیبی است.
5. `scrapers/twitter_scraper.py:14-26,67-117` پاسخ JSON را با چند کلید احتمالی و جست‌وجوی بازگشتی استخراج می‌کند؛ فقط متن کوتاه tweet و ID را ذخیره می‌کند.
6. `scrapers/medium_scraper.py:16-50,52-85` حداکثر پنج ID مقاله را می‌گیرد و برای هر کدام title و URL را استخراج می‌کند؛ body مقاله ذخیره نمی‌شود.
7. `database.py:29-40` فقط دو جدول `tweets(id,text)` و `posts(link,title)` دارد؛ `create_all()` هنگام import اجرا می‌شود.
8. `bot/telegram_bot.py:10-40` با درخواست HTTPS پیام خروجی می‌فرستد و موفقیت را بر اساس `ok: true` گزارش می‌کند.
9. `.github/workflows/daily_security_feed.yml:3-60` روزانه اجرا می‌شود؛ دیتابیس SQLite را از cache برمی‌گرداند و پس از موفقیت دوباره cache می‌کند. مستندات GitHub می‌گویند cache برای فایل‌های قابل‌بازتولید است، نه ذخیره‌سازی دائمی؛ run باید بتواند در نبود cache هم کار کند.[24]

## یافته‌های تأییدشده

### R-01 — ریسک عبور از timeout زمان‌بندی

شدت: متوسط، قابلیت اطمینان/دسترس‌پذیری؛ نه آسیب‌پذیری امنیتی مستقیم.
مسیرها: `main.py:89-108` و `.github/workflows/daily_security_feed.yml:17-18`.

حلقه 73 واژه را ترتیبی اجرا می‌کند. بر مبنای کد، هر واژه یک درخواست Twitter، یک search Medium و حداکثر پنج درخواست جزئیات مقاله دارد: حداکثر نظری 511 درخواست HTTP. با timeout تنظیم‌شده‌ی 15 ثانیه، جمع ساده‌ی timeoutهای این درخواست‌ها 7,665 ثانیه است. sleepهای مشخص 219 ثانیه و sleepهای Medium حداکثر 365 ثانیه‌ی دیگر می‌افزایند؛ جمع ساده حدود 8,249 ثانیه، یا 137.5 دقیقه، در برابر timeout بیست‌دقیقه‌ای workflow است. این یک کران محاسباتی بر مبنای تنظیمات است، نه latency اندازه‌گیری‌شده؛ تعداد نتایج واقعی می‌تواند کمتر یا بیشتر از فرض میانگین باشد و زمان ارسال Telegram نیز در این محاسبه نیست. Twitter result cap کلی ندارد، بنابراین تعداد پیام‌های Telegram نیز محدودیت صریحی ندارد.

اثر: run شلوغ یا کند ممکن است پیش از پایان توسط GitHub Actions متوقف شود؛ بخشی از روز پردازش نشود. پیشنهاد: pagination/حداکثر نتایج، بودجه‌ی زمانی، cursor/overlap، backoff و resume پایدار، و محدودیت تعداد پیام در هر run.

### R-02 — داده‌ی فعلی برای پایگاه دانش RAG کافی نیست

شدت: متوسط، محدودیت قابلیت.
مسیرها: `scrapers/medium_scraper.py:24-41`، `database.py:29-37`، `scrapers/twitter_scraper.py:40-56`.

ذخیره‌سازی فعلی فقط tweet text/ID و Medium title/URL را نگه می‌دارد. متن کامل مقاله، عنوان/مؤلف/تاریخ انتشار به‌صورت مدل یکپارچه، قطعه‌بندی، زبان، hash محتوا، source provenance یا نسخه‌ی تحلیل وجود ندارد. بنابراین پاسخ‌دهی مبتنی بر شواهد از بدنه‌ی مقاله با کد فعلی ممکن نیست. پیشنهاد: استخراج body با رعایت قوانین وب‌سایت منبع، ثبت URL و تاریخ، hash/dedup، و metadata؛ سپس افزودن FTS/embedding به‌صورت فاز جداگانه.

### R-03 — schema فقط با `create_all` مدیریت می‌شود

شدت: متوسط، یکپارچگی و نگهداشت داده.
مسیر: `database.py:39-44`.

`Base.metadata.create_all(engine)` هنگام import جدول‌های مفقود را می‌سازد، اما تغییر schemaهای موجود را مهاجرت نمی‌دهد. با افزودن article/analysis/chunk/vector tableها یا تغییر ستون‌ها، نسخه‌های قدیمی DB خودکار upgrade نمی‌شوند. پیشنهاد: migration versioned (مثلاً Alembic) و آزمون round-trip روی backup؛ `create_all` را از import side effect جدا کنید.

### R-04 — رفتار خطاها کامل و قابل مشاهده نیست

شدت: متوسط، قابلیت اطمینان.
مسیرها: `scrapers/twitter_scraper.py:14-26,58-65`، `scrapers/medium_scraper.py:52-85`، `bot/telegram_bot.py:25-40`.

درخواست‌های HTTP timeout دارند و پاسخ HTTP بررسی می‌شود؛ اما retry/backoff برای 429/5xx وجود ندارد. مهم‌تر اینکه `main.py:91-103` خطای هر source را log می‌کند و ادامه می‌دهد و `main.py:107-108` پس از loop بدون توجه به نتیجه‌ی جمع‌آوری پیام «completed» می‌فرستد. چون خطاها بلعیده می‌شوند، process می‌تواند با exit code موفق تمام شود؛ `.github/workflows/daily_security_feed.yml:53,55-60` در این حالت run را موفق می‌بیند و snapshot حتی اگر partial باشد ذخیره می‌کند. README در `:150-151` این رفتار ادامه‌دادن را resilience می‌نامد، اما partial completion را از complete جدا نمی‌کند. همچنین هر دو scraper پیام Telegram را پیش از commit رکورد می‌فرستند (`twitter_scraper.py:50-56`, `medium_scraper.py:35-41`)، پس crash یا commit failure پس از ارسال می‌تواند در run بعد duplicate بسازد. پیشنهاد: per-source outcome/status، complete message فقط برای run کامل، exit/status صریح برای partial run، save policy صریح و transactional outbox با semantics at-least-once؛ سپس retry queue، `Retry-After` و budget محدود اضافه شود.

### R-05 — dependencyها مستقیم pin شده‌اند، اما lock و audit کامل ندارند

شدت: متوسط برای reproducibility؛ وضعیت vulnerability نامعلوم.
مسیر: `requirements.txt:1-6`.

شش dependency مستقیم نسخه‌ی ثابت دارند، اما transitive dependencyها و hashها lock نشده‌اند. `beautifulsoup4` و `python-telegram-bot` در مسیرهای Python خوانده‌شده استفاده نمی‌شوند؛ در test venv نیز هر دو نصب نبودند و `pip check` با «No broken requirements found» تمام شد. تلاش `pip-audit` به‌علت timeout در `pypi.org`/`files.pythonhosted.org` نتیجه‌ی advisory نداد. از این رو این ممیزی نه «آسیب‌پذیری پیدا کرد» می‌گوید و نه «آسیب‌پذیری وجود ندارد». پیشنهاد: lock/hash، حذف package بلااستفاده و اجرای `pip-audit` در محیطی با دسترسی معتبر.

### R-06 — README در دو بخش ادعای دقیق/اثبات‌نشده دارد

شدت: پایین، دقت مستندات.
مسیرها: `README.md:53-54,145-146`.

`full article details` در این پیاده‌سازی title و URL است و متن کامل مقاله را شامل نمی‌شود. ادعای «completely bypasses Cloudflare» در README با کد یا آزمایش مستقل این ممیزی تأیید نشد؛ آن را به‌عنوان قابلیت اثبات‌شده در برنامه‌ریزی لحاظ نکنید.

## یافته‌های احتمالی/تأییدنشده

### POT-01 — URL variantها ممکن است از dedup دقیق عبور کنند

شدت احتمالی: پایین.
مسیرها: `scrapers/medium_scraper.py:29-41`, `database.py:34-37`.

Medium با URL خام به‌عنوان primary key/dedup key کار می‌کند. اگر API برای یک مقاله URLهای canonical/redirect/tracking متفاوت برگرداند، ممکن است همان مقاله دوباره ثبت یا ارسال شود. در این بررسی هیچ live response گرفته نشد، پس وجود و فراوانی variantها تأیید نشده است. راهکار: normalize URL، ثبت original و canonical جدا، و تست با fixtures شامل query tracking.

### POT-02 — بخشی از dependency tree از نظر بازتولیدپذیری pin نشده است

شدت احتمالی: پایین تا متوسط.
مسیرها: `Dockerfile:1`, `docker-compose.yml:3`, `requirements.txt:1-6`.

Base imageهای `python:3.10-slim` و `postgres:15-alpine` با tag نام‌دارند نه immutable digest، و `requirements.txt` direct pins دارد اما lock/hash برای dependencyهای transitive ندارد. Docker هم توضیح می‌دهد که image tagها mutable هستند و ممکن است به image تازه‌ای اشاره کنند.[38] هیچ image/package compromise یا CVE مشخصی شناسایی نشده؛ این فقط ریسک تغییر build ورودی‌ها بین اجراهاست. راهکار: digest imageها، lockfile/hash و updateهای بازبینی‌شده.

## کنترل‌های مثبت مشاهده‌شده

- `bot/telegram_bot.py:29-35` متن کامل HTTP exception را چاپ نمی‌کند، چون URL Bot API شامل token است؛ آزمون `tests/test_regressions.py:51-64` با mock بررسی می‌کند token در stdout ظاهر نشود.
- هر دو scraper فقط پس از موفقیت Telegram آیتم را در DB ثبت می‌کنند؛ آزمون‌های `:77-111` این حالت را پوشش می‌دهند.
- `.env.example` مقادیر placeholder است. `.dockerignore:1-10` `.env.*` را حذف و `.env.example` را مجاز می‌کند.
- `README.md:129,148-149` به‌درستی هشدار می‌دهد که GitHub cache best-effort است و ممکن است evict شود؛ گزارش R-04 جداگانه خطر partial-success signaling را ثبت می‌کند.
- `.github/workflows/daily_security_feed.yml:12-13` حداقل `contents: read` می‌دهد.
- `docker-compose.yml:7,10-16,28-33` رمز DB را اجباری می‌کند و پورت DB را فقط روی loopback bind می‌کند.
- `Dockerfile:15-16` برنامه را با کاربر غیر root اجرا می‌کند.

## آزمون‌های اجراشده و محدودیت‌ها

- Python 3.10: `compileall` موفق.
- Python 3.10 venv: 7/7 تست regression موفق.
- `docker compose config --quiet`: موفق با placeholderهای آزمایشی؛ containerها اجرا نشدند.
- Ruff: 12 lint finding؛ جزئیات در گزارش test output و خلاصه‌ی `SECURITY_REVIEW.md`.
- pip-audit: ناموفق به‌علت timeout شبکه؛ inventory vulnerability به‌دست نیامد. `pip check`: «No broken requirements found» در test venv؛ دو dependency بلااستفاده‌ی فوق در آن venv نصب نبودند.
- FTS5: آزمون microbenchmark مصنوعی 50,000 chunk در گزارش امکان‌سنجی آمده است؛ این benchmark، بدنه‌ی واقعی VIH یا embedding نیست.
- نصب آزمایشی `onnxruntime`, `numpy`, `tokenizers` در venv زیر scratch نیز به timeout package index خورد؛ هیچ مدل یا LLM اجرا نشد.
- `systemd` در محیط اجرای این ممیزی قابل فراخوانی نبود؛ unit/timer واقعی اجرا نشد.

## وضعیت کاری پیش از افزودن این گزارش‌ها

شاخه `main` در `5e3afb5` بود. تغییرهای محلی موجود هنگام آغاز، از جمله فایل‌های modified و untracked ذکرشده، حفظ شده‌اند. این کار فقط فایل‌های مستندات ممیزی/معماری را می‌افزاید و source/config اصلی را تغییر نمی‌دهد.

## یادداشت ارجاع

ارجاعات بیرونی فقط برای ادعاهای مربوط به ابزارها و سیاست‌ها آمده‌اند؛ یافته‌های کد با مسیر و خط در مخزن قابل بازبینی‌اند.

## Sources

[24] https://docs.github.com/en/actions/concepts/workflows-and-actions/dependency-caching
[38] https://docs.docker.com/build/building/best-practices — Docker Build Best Practices: Pin Base Image Versions
