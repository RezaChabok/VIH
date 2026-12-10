# امکان‌سنجی تبدیل VIH به عامل شخصی دانش امنیت سایبری

تاریخ بررسی: 2026-12-07
وضعیت: بررسی و طراحی؛ هیچ source code تغییر داده نشد، هیچ Telegram پیام واقعی نفرستاد و هیچ API دارای هزینه‌ای فراخوانی نشد.

## جمع‌بندی مدیریتی

نتیجه: امکان‌پذیر، با دو مرز مهم.

1. برای LLM مولد محلی، نیاز سخت‌افزاری یا اجرایی وجود ندارد؛ تحلیل و پاسخ‌گویی می‌تواند ابری بماند. برای embedding می‌توان یک encoder کوچک را روی CPU اجرا کرد؛ این encoder LLM مولد نیست.
2. استفاده از سهمیه‌ی ChatGPT Plus از مسیر رسمی Sign in with ChatGPT (SIWC) برای ابزار محلی/open-source از نظر فنی پشتیبانی شده است. مخزن MIT عمومی و اجرای local با این دسته هم‌خوان است، اما هنوز OAuth client ثبت یا درخواست inference آزمایش نشده است؛ دسترسی نهایی تابع consent، workspace/account، سهمیه و وضعیت preview است.[1][2][3]
3. پس از sign-in تعاملی اولیه، اجرای روزانه بدون دخالت انسانی در هر بار از نظر فنی ممکن است: access token یک‌ساعته است، refresh token با هر refresh موفق جایگزین و 30 روز معتبر می‌شود. توکن جدید باید به‌طور امن و اتمیک ذخیره و refreshها برای هر حساب serialize شوند. بعد از لغو دسترسی، خطای حساب یا عبور از مهلت refresh، re-auth انسانی لازم است.[4][6]
4. امکان quota نامحدود یا تعداد ثابت مقاله در روز وجود ندارد. Plus پنج‌ساعته‌ی مشترک دارد؛ در Settings > Usage می‌توان سقف هفتگی آن app را تنظیم کرد، ولی این سقف سهمیه‌ی جداگانه ایجاد نمی‌کند. اگر اجازه‌ی مصرف ChatGPT credits داده شود، هزینه‌ی credits ممکن است فعال شود؛ برای شرط «بدون خرید اعتبار»، credits را برای این app غیرفعال نگه دارید.[4][12]
5. API billing معمولی از ChatGPT Plus جداست؛ نباید API key جایگزین یا fallback خودکار تنظیم شود.[13]
6. خطر اصلی در این مرحله، هزینه/سهمیه‌ی cloud، کمبود body متن، timeoutهای pipeline و کیفیت بازیابی فارسی-انگلیسی است، نه نیاز به GPU.

## وضعیت فعلی VIH در برابر هدف

| قابلیت | اکنون | برای هدف لازم است |
|---|---|---|
| منابع | Twitter/X و Medium از طریق RapidAPI | adapterهای منبع بیشتر؛ از جمله advisories/feedهای معتبر، با ثبت provenance |
| محتوای آرشیو | tweet text، Medium title/URL | استخراج متن مقاله با کنترل SSRF/حقوق محتوا، version و hash |
| ذخیره‌سازی | دو جدول کوچک SQLAlchemy | schema versioned برای منابع، article، analysis، chunks، queue، outbox |
| جست‌وجو | تشخیص تکرار دقیق ID/URL | SQLite FTS5 و سپس retrieval معنایی محلی |
| AI | وجود ندارد | LLM ابری از SIWC با consent؛ بدون API key یا local LLM |
| تعامل | ارسال یک‌طرفه به Telegram | بعداً `/ask` محدود به chat/user مجاز؛ read-only |
| زمان‌بندی | GitHub Actions؛ entry point یک‌بار اجرا می‌شود | systemd timer محلی؛ نیازمند روشن/بیدار بودن لپ‌تاپ |

## اعتبار و شرایط استفاده از ChatGPT Plus

OpenAI برای appهای open-source و locally hosted، مسیر رسمی OAuth با ChatGPT plan usage مستند کرده است؛ plan usage اختیاری است و فقط به درخواست‌های مجاز Responses API مربوط می‌شود، نه دسترسی به تاریخچه‌ی ChatGPT. ثبت اولیه‌ی client، `ext_agent_host_id` پایدار، PKCE/nonce/state و رضایت کاربر لازم‌اند؛ مسیر مستقیم ثبت client به client secret یا partner API key نیاز ندارد.[2][3]

در مدل پیشنهادی فقط از `POST /v1/responses` عمومی با OAuth bearer token استفاده شود. درخواست‌ها باید `store:false` و `stream:true` داشته باشند؛ endpointهای داخلی ChatGPT (`backend-api`) استفاده نشوند.[5] در preview فعلی پارامتر `max_output_tokens`، `background`، `temperature` و چند قابلیت دیگر ممنوع‌اند. بنابراین نمی‌توان طول پاسخ را با API hard-cap کرد؛ prompt، توقف stream بر اساس سقف داخلی، ورودی محدود و budget per-run لازم‌اند.[7]

Terms اختصاصی Sign in with ChatGPT (با تاریخ اثر 2026-11-04) می‌گوید درخواست‌ها باید از runtime محلی کاربر یا remote runtime تحت کنترل خود او بیایند و برای استفاده‌ی background، رضایت صریح لازم است؛ استفاده از plan/token بین کاربران نباید share/pool/transfer شود و app نباید برای دسترسی plan از کاربر پول بگیرد.[34] بنابراین sign-in تعاملی اولیه و سپس local `systemd` timer روی دستگاه خود کاربر، پس از consent روشن، با شرایط منتشرشده سازگار به‌نظر می‌رسد؛ این یک تطبیق بر اساس متن Terms است و `systemd` نام‌برده نشده است. refresh token باید local و تحت کنترل کاربر بماند. Terms of Use پایه با منطقه‌ی حساب فرق می‌کند، پس نسخه‌ی منطقه‌ی واقعی را هم بررسی کنید؛ این گزارش مشاوره‌ی حقوقی نیست.[31]

- `codex exec` برای automation وجود دارد، اما direct SIWC Responses API برای این pipeline کم‌اختیارتر است؛ هیچ Codex runtime در این ممیزی اجرا نشد.[10]

## مدل هزینه و کنترل

| جزء | رفتار هزینه | کنترل پیشنهادی |
|---|---|---|
| LLM از مسیر SIWC | از allowance موجود ChatGPT plan استفاده می‌کند؛ نرخ ثابت per-article یا ظرفیت تضمینی منتشر نشده است.[12] | سقف هفتگی app را کم تنظیم کنید، usage را در Settings ببینید، credits را غیرفعال نگه دارید، در رسیدن به quota متوقف شوید. |
| OpenAI API key | billing جدا از Plus و به‌ازای مدل/توکن/feature محاسبه می‌شود.[13] | در این طراحی کلید API تعریف نشود؛ fallback خودکار ممنوع. |
| RapidAPI | مصرف و billing حساب‌های کاربر قابل مشاهده/تأیید از این محیط نبود. | پیش از scheduler، plan و سقف درخواست هر دو API را در حساب RapidAPI بررسی کنید؛ هیچ request آزمایشی اینجا اجرا نشده است. |
| Telegram | کد فعلی از `sendMessage` معمولی استفاده می‌کند و پارامتر `allow_paid_broadcast` را نمی‌فرستد؛ برای متن، 4096 کاراکتر پس از parse حد است.[23] | batching، سقف خروجی و رعایت rate-limit؛ ارسال واقعی فقط پس از opt-in کاربر. |
| محلی | CPU، SSD و برق؛ اشتراک AI برای embedding لازم نیست. | مدل و index محلی، backup با SQLite backup API و retention. |

## سناریوهای ذخیره‌سازی و LLM

این جدول projection است، نه تعداد واقعی نتیجه‌ی فعلی. فرض‌ها: 6–10 chunk برای هر مقاله؛ 384-dimensional float32 vector با 4 byte در هر بعد؛ 3,000–5,000 cloud tokens برای prompt، متن محدودشده، metadata و پاسخ هر مقاله. Token budget شامل estimate است، نه تعرفه یا guarantee.

| مقاله/روز (فرضی) | chunk/روز | raw vector/روز | SIWC token/روز (فرضی) |
|---:|---:|---:|---:|
| 50 | 300–500 | 0.44–0.73 MiB | 0.15–0.25M |
| 100 | 600–1,000 | 0.88–1.46 MiB | 0.30–0.50M |
| 500 | 3,000–5,000 | 4.39–7.32 MiB | 1.5–2.5M |
| 1,000 | 6,000–10,000 | 8.79–14.65 MiB | 3–5M |

raw vector فقط داده‌ی بردار است و metadata، SQLite page/WAL، FTS index، متن مقاله و backup را شامل نمی‌شود. برای آرشیو 100,000 مقاله، 600k–1M chunk در این فرض، 0.86–1.43 GiB vector خام می‌شود. اگر متن normalized به‌طور متوسط 10 KiB/مقاله فرض شود، خود متن حدود 0.95 GiB دیگر است؛ اندازه‌ی واقعی باید روی corpus کاربر اندازه‌گیری شود.

E5-small طبق model card حدود 0.1B پارامتر، embedding dimension برابر 384 و حداکثر طول ورودی 512 token دارد؛ ذخیره‌ی وزن‌های خام FP32 از مرتبه‌ی 0.37 GiB است، پیش از runtime/activation/tokenizer. مخزن مدل، artifact پیش‌فرض ONNX را 470 MB فهرست می‌کند؛ این اندازه‌ی فایل است، نه RSS اندازه‌گیری‌شده.[20][36]

## ظرفیت سخت‌افزاری و آزمون واقعی

`lscpu` در محیط اجرا Intel Core i5-4300U، دو هسته/چهار thread و AVX2 را نشان داد. `free -h` حدود 11 GiB RAM کل و 4.5 GiB available نشان داد؛ `df -h /home` حدود 18 GiB فضای آزاد گزارش کرد. این با مشخصات نوشته‌شده در درخواست (12 GB RAM و 67 GB آزاد) یکسان نیست؛ ممکن است تفاوت محیط اجرا/ماشین باشد. برای برآورد نهایی از مقدار اندازه‌گیری‌شده‌ی target laptop استفاده کنید.

SQLite `3.54.1` با FTS5 در Python `3.15.2` فعال بود. آزمون مصنوعی FTS5 روی 50,000 chunk با 400 token ساخت DB را در 5.90s و اندازه‌ی DB را 224.9 MiB گزارش کرد. Query گسترده که همه‌ی اسناد مصنوعی را match می‌کرد: median 82.85ms، p95 96.10ms (40 بار)؛ query با term کم‌تراکم: median 0.53ms، p95 0.83ms. داده‌ها synthetic و بسیار تکراری‌اند؛ نتایج benchmark واقعی VIH نیستند.

آزمون tokenizer FTS5 با چند عبارت فارسی موفق بود، اما تفاوت Persian ی (`U+06CC`) با Arabic ي (`U+064A`) و Persian ک (`U+06A9`) با Arabic ك (`U+0643`) در query با شکل دیگری match نشد؛ normalization صریح فارسی/عربی لازم است. این نتیجه‌ی همین آزمون محلی است، نه ادعای محدودیت رسمی SQLite.

**Embedding runtime benchmark اجرا نشد.** `onnxruntime`, `numpy`, `tokenizers` در Python محیط سیستم نصب نبودند. نصب آزمایشی در venv زیر `$TMPDIR` به timeout در PyPI/file host برخورد کرد. بنابراین throughput، درصد CPU، RSS، کیفیت cross-language و سرعت ساخت vector را نمی‌توان به‌عنوان اندازه‌گیری گزارش کرد. ONNX Runtime CPU از مسیر Python برای چنین benchmarkی گزینه‌ی قابل‌آزمایش است، اما هنوز روی این میزبان نصب/اجرا نشده است.[19]

یک ناسازگاری نسخه هم باید پیش از نصب حل شود: در تاریخ این بررسی، ONNX Runtime 1.32.0 در PyPI Python `>=3.11` می‌خواهد، ولی `Dockerfile` پروژه بر پایه‌ی Python 3.10 است. میزبان اجرای ممیزی Python 3.12.16 داشت، اما نسخه‌ی Python روی laptop هدف جداگانه تأیید نشده است. راهکار کم‌ریسک: venv جداگانه‌ی Python 3.12 برای embedding و benchmark؛ یا انتخاب نسخه‌ی قدیمی‌تر فقط پس از بررسی compatibility.[35]

برای برنامه‌ریزی موقت، اگر throughput نهایی را `R` chunk/s اندازه بگیرید، زمان embed برابر `chunks / R` است. مثال حساسیت صرفاً محاسباتی (R=5–20 chunk/s، نه پیش‌بینی سخت‌افزار):

| مقاله/روز | chunk/روز | embed time در R=20 تا R=5 chunk/s |
|---:|---:|---:|
| 50 | 300–500 | 15–100 ثانیه |
| 100 | 600–1,000 | 30–200 ثانیه |
| 500 | 3,000–5,000 | 150–1,000 ثانیه |
| 1,000 | 6,000–10,000 | 300–2,000 ثانیه |

این جدول فقط سناریوی حساسیت است؛ عدد `R` باید با 200–500 متن واقعی و نسخه‌ی pinned از model/runtime اندازه‌گیری شود. در دو هسته، inference به‌صورت batch کوچک و در زمان جمع‌آوری، با `Nice`/CPU quota محدود، قابل‌آزمایش است؛ هیچ CPU percentage واقعی در این بررسی اندازه‌گیری نشد.

## زمان‌بندی محلی بدون VPS

`systemd.timer` با `OnCalendar` و `Persistent=true` می‌تواند پس از روشن‌شدن، یک اجرای از دست‌رفته را catch up کند. اگر چند روز لپ‌تاپ خاموش/در sleep باشد، timer هر run روزانه را backlog نمی‌کند؛ یک activation کافی است. `WakeSystem` فقط در صورت پشتیبانی سخت‌افزار و تنظیم مناسب سیستم امکان بیدارکردن دارد. از آنجا که `systemd` binary در محیط ممیزی قابل فراخوانی نبود، timer روی میزبان اجرا/اعتبارسنجی نشده است.[21]

پیشنهاد استقرار: user service/timer محلی، venv اختصاصی Python، مسیر DB زیر `~/.local/share/vih/`، credential file جدا با permission محدود، lock برای اجرای همزمان، log redaction و retry queue. اگر laptop خاموش است، همان روز کاری انجام نمی‌شود تا بعد از resume/boot؛ بدون VPS این trade-off حذف‌شدنی نیست.

## نتیجه و دروازه‌ی تصمیم

- MVP قابل‌اجرا است اگر به 20–50 مقاله‌ی candidate در روز محدود شود، قبل از LLM با relevance filter حذف‌های کم‌ارزش انجام شود و cloud usage از app limit کنترل شود. این عدد حد ظرفیت Plus نیست؛ صرفاً سقف آزمایشی محافظه‌کارانه است.
- SQLite + FTS5 برای شروع مناسب است؛ embedding را پس از benchmark نصب کنید. `sqlite-vec` یک extension کوچک برای SQLite است، ولی upstream هنوز آن را pre-v1 می‌داند؛ برای داده‌ی اصلی، نسخه را pin کنید و امکان rebuild/rollback داشته باشید.[16]
- FAISS CPU برای scale-up گزینه‌ی معتبر است، ولی upstream روش پشتیبانی‌شده‌ی نصب را Conda می‌داند و index آن باید artifact مشتق‌شده و قابل‌بازسازی بماند؛ بنابراین SQLite+FAISS از روز اول ساده‌ترین گزینه نیست.[17]
- هیچ live test با SIWC، Telegram، RapidAPI یا billing انجام نشده است. قبل از implementation باید تأیید صریح کاربر برای sign-in، هزینه‌ی احتمالی RapidAPI و ارسال Telegram گرفته شود.

## Sources

[1] https://developers.openai.com/cookbook/articles/sign-in-with-chatgpt
[2] https://developers.openai.com/siwc/token-sharing-open-source
[3] https://developers.openai.com/siwc/token-sharing-open-source/sign-in
[4] https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions
[5] https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference
[6] https://developers.openai.com/siwc/token-sharing-open-source/token-reference
[7] https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations
[10] https://developers.openai.com/codex/non-interactive-mode
[12] https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites
[13] https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform
[16] https://github.com/asg017/sqlite-vec
[17] https://github.com/facebookresearch/faiss/blob/main/INSTALL.md
[19] https://onnxruntime.ai/docs/get-started/with-python
[20] https://huggingface.co/intfloat/multilingual-e5-small
[21] https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html
[23] https://core.telegram.org/bots/api
[31] https://openai.com/policies/row-terms-of-use — Terms of Use (outside EEA/UK, including US)
[34] https://openai.com/policies/sign-in-with-chatgpt-terms — Sign in with ChatGPT Terms
[35] https://pypi.org/project/onnxruntime/1.32.0 — ONNX Runtime 1.32.0 on PyPI
[36] https://huggingface.co/intfloat/multilingual-e5-small/tree/main/onnx — multilingual-e5-small ONNX artifacts
