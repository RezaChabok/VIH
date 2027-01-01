# نقشهٔ راه اجرای VIH

تاریخ: ۸ دسامبر ۲۰۲۶

وضعیت فعلی: فاز ۰ تکمیل شده است. فازهای ۱ و ۲ در کد اصلی پیاده‌سازی و با تست آفلاین تأیید شده‌اند؛ فاز ۴ صف، receipt و digest bounded دارد؛ فاز ۵ FTS5 و benchmark مصنوعی دارد؛ فاز ۶ orchestration hybrid/RRF بدون مدل خارجی آماده است؛ فاز ۷ قرارداد retrieval-only، پاسخ no-evidence و policy allowlist/rate-limit دارد؛ فاز ۸ روی PythonAnywhere با MySQL، پراکسی و task روزانه مستقر شده است. اتصال live دستیار و embedding model هنوز عمداً فعال نشده‌اند و اولین اجرای هر تغییر عملیاتی باید جداگانه پایش شود.

## مرز ایمنی سراسری

- تا تأیید جداگانهٔ کاربر، هیچ درخواست زنده به RapidAPI، OpenAI یا Telegram، هیچ inference، ارسال پیام، migration روی DB اصلی یا فعال‌سازی timer/سرویس انجام نشود.
- `.github/workflows/daily_security_feed.yml` در فایل محلی همچنان `schedule: '0 6 * * *'` و اجرای pipeline فعلی RapidAPI/Telegram را تعریف می‌کند. در این کار workflow را dispatch یا غیرفعال نکردم و وضعیت فعلی workflow در GitHub بررسی نشده است؛ بنابراین خاموش‌بودن اجرای زمان‌بندی‌شدهٔ remote تأیید نشده است.
- پیش از هر اجرای زنده، صاحب حساب باید eligibility، scopeهای OAuth، سقف مصرف و تنظیمات اعتبار را در حساب/Workspace بررسی کند. در حساب شخصی، تنظیمات app usage و خرید خودکار credits را جداگانه بررسی کنید؛ app limit کمتر از ۱۰۰٪ مانع مصرف credits توسط آن app می‌شود، اما سهمیهٔ plan جداگانه‌ای ایجاد نمی‌کند.[5] در Business، مدیر Workspace مجوز app و sharing limit را کنترل می‌کند؛ اعضای مجاز ممکن است پس از limit از credits موجود Workspace استفاده کنند و اعضای usage-based فقط از credits Workspace استفاده می‌کنند. تنظیم شخصی credit-use جایگزین این کنترل‌ها نیست؛ اگر مدیر نمی‌تواند مجوز app، limit و وضعیت credits را بررسی کند، inference اجرا نشود.[5]
- هیچ fallback خودکار از SIWC به API Platform یا هزینهٔ دیگر مجاز نیست؛ صورتحساب ChatGPT و API Platform جداست.[5]
- هر تغییری ابتدا روی fixture یا نسخهٔ copy‌شده از DB انجام شود. Backup/restore و rollback باید قبل از migration اصلی تمرین و تأیید شوند.[7]

## فاز ۰ — PoC مستقل Sign in with ChatGPT (تکمیل‌شده، فقط آفلاین)

دامنهٔ فاز فقط اثبات کد و تست آفلاین SIWC است؛ نه تصمیم‌های محصول VIH، نه live sign-in و نه integration با pipeline.

- پیاده‌سازی OAuth/PKCE، `state`, `nonce`, callback loopback و client/host registration طبق مستندات رسمی.[1]
- جداسازی identity-only از دسترسی استفاده از ChatGPT plan؛ ID token تأییدشده برای `id_token_hint` نگهداری می‌شود، ولی بدون scopeهای plan usage هیچ access/refresh token یا مجوز inference ذخیره نمی‌شود.[1][2]
- پیاده‌سازی Responses API و model discovery با رعایت محدودیت‌های preview، streaming و fail-closed validation.[3][4]
- دسته‌بندی خطاهای OAuth/Responses API بدون پاک‌کردن credential در خطاهای admission/permission یا خطای موقت؛ بدون billing fallback.[2]
- معیار پذیرش فاز: تست‌های آفلاین، mock، storage permission/atomicity، logout محلی و gateهای صریح CLI. اتصال واقعی عمداً انجام نشده است.

## فاز ۱ — Core Reliability & Security (پیاده‌سازی‌شده؛ پایش تولیدی باقی است)

- تعیین contract برای وضعیت هر run: `complete`, `partial`, `failed`; افزودن run ID، structured logs با redaction و summary قابل audit.
- تعیین budget برای درخواست، زمان، تعداد نتایج و پیام‌ها؛ retry محدود فقط برای خطاهای transient و با `Retry-After`/backoff؛ عدم retry برای ورودی نامعتبر یا خطای permission.
- افزودن idempotency/dedupe، checkpoint و quarantine برای ورودی‌های خراب؛ تست crash window و بازیابی بدون تکرار ناخواسته.
- مدیریت امن secrets، dependency inventory/lock، بررسی vulnerability و تست نبودن secrets در log/artifact.
- سخت‌سازی CI؛ برای GitHub Actions از dependency lockfile در صورت پشتیبانی استفاده شود و در غیر این صورت Actionها به full-length commit SHA pin شوند.[10]

معیار خروج: تست‌ها خطا و اجرای ناقص را از موفقیت کامل جدا کنند؛ retry محدود باشد؛ runهای تکراری نتایج/پیام‌های تکراری نسازند؛ log و artifact هیچ credential نداشته باشند.

## فاز ۲ — Persistent Knowledge Base & Article Extraction (هسته پیاده‌سازی‌شده؛ استخراج live opt-in)

- تثبیت مدل داده برای `sources`, `articles`, استخراج، تحلیل و delivery state؛ قبل از migration، DB copy، شمارش و backup/restore ایجاد شود.
- وضعیت فعلی پروژه: SQLAlchemy با `tweets` و `posts`؛ SQLite به‌صورت پیش‌فرض، PostgreSQL در Docker Compose، و snapshotهای GitHub Actions به‌عنوان state best-effort. انتخاب DB پایدار/محلی و نحوهٔ مهاجرت نیازمند تصمیم صریح است.
- برای SQLite از Online Backup API و rehearsal مستقل استفاده شود؛ برای PostgreSQL روش backup/restore مستقل آن DB انتخاب شود، نه استفادهٔ مستقیم از SQLite API.[7]
- طراحی extraction روی fixture/sample مجاز؛ پیش از هر URL fetch، allowlist، بررسی DNS/IP و redirect، منع شبکه‌های خصوصی، محدودیت bytes/timeout و مقابله با DNS rebinding پیاده شود.[9]
- ثبت provenance، URL canonicalization، attribution و retention policy برای متن و log.

معیار خروج: backup/restore و rollback روی copy موفق؛ شمارش/یکپارچگی داده تأیید؛ آزمون URLهای SSRF رد شوند؛ هیچ fetch زنده بدون اجازه انجام نشود.

## فاز ۳ — Cloud AI Analysis Pipeline (slice دستی اولیه؛ ادامه متوقف/در انتظار فازهای پایه)

- پیاده‌سازی فعلی فقط یک فرمان دستی `analyze` برای یک فایل JSON محلی دارد؛ فقط title/source/published_at/user-provided excerpt IDs and text و prompt-version به provider می‌رسند، داده untrusted است و provenance در این فرمان بررسی نمی‌شود؛ خروجی مطابق contract `AI_ARCHITECTURE.md` با evidence محدود به excerpt IDهای ورودی validate می‌شود.
- provider عمومی JSON از همان مسیر SIWC استفاده می‌کند: OAuth bearer، Responses API، `store:false`, streaming و بدون هیچ API-key/billing fallback.[3][4][5]
- فرمان نیازمند `--confirm-live`، terminal تعاملی و تایپ دقیق `ANALYZE` است؛ تست‌ها provider را mock می‌کنند و اجرای زنده نشده است.
- هنوز هیچ persistence، budget/retry/run-state، اتصال به scrapers، daily batching یا Telegram delivery وجود ندارد. این slice production-ready نیست و فازهای ۱ و ۲ همچنان پیش‌نیازهای اجرا/گسترش pipeline هستند.
- استفادهٔ SIWC فقط پس از تکمیل gate حساب/Workspace، consent و limit؛ Responses API با `store:false`, streaming و محدودیت‌های preview.[3][4][5]
- حداقل‌سازی دادهٔ ارسالی؛ ارسال متن خصوصی یا محتوای خارج از scope ممنوع تا تعیین policy و رضایت لازم.
- خطاهای auth، quota، rate-limit، permission و outage باید وضعیت تحلیل را pending/failed نگه دارند؛ هیچ مسیر API-key یا billing fallback اضافه نشود.[2][5]
- استفاده از inference زنده، حتی برای تست، نیازمند تأیید مجزای صاحب حساب و بررسی Usage پیش/پس از اجراست.[5]

معیار خروج: خروجی ساخت‌یافته validate شود؛ provider failure دادهٔ منبع را از بین نبرد؛ رفتار budget/retry ثبت و تست شود؛ هیچ inference زنده در این roadmap به‌طور ضمنی مجاز نیست.

## فاز ۴ — Telegram Daily Digest (صف و digest پیاده‌سازی‌شده؛ فعال‌سازی digest opt-in)

- ساخت digest فقط از دادهٔ پایدار و تحلیل‌های پذیرفته‌شده؛ outbox، dedupe و state ارسال.
- `DRY_RUN` پیش‌فرض، سقف پیام/حجم هر run، allowlist مقصد و خطایابی بدون چاپ bot token.
- تست قالب‌بندی، شکست ارسال، retry کنترل‌شده و جلوگیری از علامت‌گذاری زودهنگام آیتم به‌عنوان ارسال‌شده.
- Telegram live delivery فقط با تأیید جداگانه؛ این مرحله به معنی فعال‌کردن schedule نیست.

معیار خروج: تست‌های mock ثابت کنند شکست ارسال قابل بازیابی است و پیام تکراری/به مقصد ناشناس ارسال نمی‌شود.

## فاز ۵ — Full-Text Search with FTS5 (MVP محلی پیاده‌سازی‌شده؛ benchmark کیفیت باقی است)

- package مستقل `vih_rag` یک SQLite sidecar را فقط با ingest دستی از فایل JSON کاربر می‌سازد؛ main DB، scrapers، workflow و Telegram دست‌نخورده‌اند.
- پروفایل خودکار بر اساس RAM قابل‌دسترس و CPU، بودجهٔ cache و سقف ingest/query را بین compact/balanced/performance تنظیم می‌کند؛ override دستی ممکن است. همهٔ پروفایل‌ها FTS5 محلی‌اند و هیچ مدل یا dependency سنگینی نصب نمی‌کنند.
- جست‌وجوی lexical با SQLite FTS5 روی title, source, URL, publication date و chunk text؛ نتایج excerpt دقیق، metadata و citation قابل‌بازسازی برمی‌گردانند.
- Persian/Arabic normalization و chunking whitespace-token با overlap پیاده‌سازی شده‌اند؛ tokenizer مدل نیستند و باید روی gold set واقعی ارزیابی شوند.
- هنوز ingest زنده، article extraction، source-trust/date filters، gold-set benchmark یا deployment نداریم. این sidecar جایگزین engine موجود PostgreSQL نیست.

معیار خروج کامل فاز: index قابل rebuild، query results قابل‌تکرار، benchmark و آستانه‌های کیفیت مورد توافق، بدون migration روی DB اصلی.

## فاز ۶ — Local Embedding Benchmark & Hybrid RAG (RRF آماده؛ انتخاب مدل باقی است)

- پیش از انتخاب مدل، benchmark محلی CPU روی corpus آزمایشی: کیفیت retrieval فارسی/انگلیسی، latency، RAM، startup و هزینهٔ نگه‌داری.
- مقایسهٔ FTS-only، vector-only و hybrid retrieval؛ تعیین نسخه/checksum مدل و روش rebuild index.
- نصب/download مدل یا runtime فقط پس از بررسی فضای دیسک، معماری/نسخهٔ Python و تأیید صریح؛ benchmark با دادهٔ خصوصی انجام نشود مگر مجاز.

معیار خروج: نتیجهٔ کمی و قابل‌بازتولید و تصمیم مستند دربارهٔ ادامه یا توقف embeddings؛ در صورت شکست، FTS5 fallback حفظ شود.

## فاز ۷ — Interactive Telegram Assistant (قرارداد retrieval و policy آماده؛ اتصال live باقی است)

- پیاده‌سازی command routing محدود، allowlist کاربر/chat، rate limit و فقط retrieval از پایگاه دانش مجاز.
- پاسخ‌ها به article/source محلی ارجاع دهند؛ در بازیابی ضعیف پاسخ «شواهد کافی نیست» یا درخواست شفاف‌سازی.
- متن article و ورودی کاربر غیرقابل‌اعتماد تلقی شود؛ prompt injection نباید فرمان، اجرای کد، پیام‌رسانی یا تست امنیتی ایجاد کند.
- هیچ عملیات write/admin یا درخواست بیرونی از چت انجام نشود.

معیار خروج: تست‌های منفی دسترسی کاربر ناشناس و prompt injection را رد کنند؛ live bot فقط با اجازهٔ مجزا.

## فاز ۸ — Production Deployment (PythonAnywhere مستقر؛ پایش و recovery drill باقی است)

- استقرار کنترل‌شده، secrets management، user service/timer فقط پس از تأیید زمان‌بندی، logs/rotation، health checks، backup/restore و rollback.
- مستندسازی `--once`, `--dry-run`, `--status`, `--rebuild-index` و `--backup` و recovery procedure؛ یک منبع canonical برای state انتخاب شود.
- فعال‌سازی schedule، CI workflow یا پیام‌رسانی production اقدام مجزا و نیازمند تأیید صریح است؛ وضعیت remote workflow باید جداگانه بررسی شود.

معیار خروج: restore/rollback تمرین‌شده، alert و recovery تست‌شده، محدودیت مصرف و مالکیت credential مستند، و تأیید نهایی کاربر برای هر integration زنده.

## گیت‌های باز

1. وضعیت جاری schedule در GitHub remote نامشخص است؛ فایل محلی هنوز schedule روزانه دارد.
2. مالک باید مشخص کند کدام DB منبع اصلی است (SQLite محلی یا PostgreSQL) و آیا FTS5 یک sidecar مستقل خواهد بود.
3. RapidAPI plan، هزینه/limits، منابع مجاز و شروط استخراج هنوز نیازمند تأیید مالک حساب هستند.
4. حریم خصوصی دادهٔ ارسالی به cloud، واجدشرایط‌بودن SIWC و دسترسی credits در Workspace تأیید نشده است.
5. مقصد Telegram، دسترسی کاربرهای assistant، ظرفیت روزانه و policy نگه‌داری داده تعیین نشده‌اند.

## Sources

[1] https://developers.openai.com/siwc/token-sharing-open-source/sign-in — Registration and sign-in — Sign in with ChatGPT
    > "This direct flow needs neither a client secret nor a partner API key."
    > "Start your callback listener and generate a fresh random `state`, OIDC `nonce`, and PKCE verifier for each attempt."
    > "For reauthorization, the ID token retained from this account’s previous successful sign-in."
[2] https://developers.openai.com/siwc/token-sharing-open-source/errors-and-recovery — Errors and recovery — Sign in with ChatGPT
    > "Request consent with `force_reconsent=true` only after OpenAI confirms deployment for your integration; the existing OAuth `prompt=consent` mechanism remains supported before that rollout."
    > "Ask the user to sign in again after confirmed revocation or a terminal refresh error."
    > "Unusable refresh token: `invalid_grant` on refresh, `invalid_refresh_token`, `token_expired`, `refresh_token_expired`, `refresh_token_invalidated`, or `refresh_token_reused`."
    > "User/workspace information is temporarily unavailable. Preserve credentials and retry with bounded backoff."
    > "The signed permission context does not authorize the operation. Check the client and grant configuration rather than retrying or changing billing."
[3] https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations — Preview limitations — Sign in with ChatGPT
    > "HTTP requests: Set `store: false` and `stream: true`."
    > "Unsupported fields include `max_output_tokens`, `background`, `conversation`, and `temperature`."
[4] https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference — Models and inference — Sign in with ChatGPT
    > "The model-list response contains a `models` array."
    > "Treat inference as successful only after receiving `response.completed`."
[5] https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites — Using your ChatGPT plan in other apps and sites
    > "A lower app limit prevents credit use for that app."
    > "Review the credit-use preference separately from automatic credit purchases: allowing apps to use credits and buying more credits are different actions."
    > "Business uses workspace credits and the permissions set for your membership."
    > "Members with permission can use available workspace credits after reaching this sharing limit. Usage-based members use workspace credits only."
[7] https://sqlite.org/backup.html — SQLite Online Backup API
    > "The Online Backup API was created to address these concerns. The online backup API allows the contents of one database to be copied into another database file, replacing any original contents of the target database."
[8] https://www.sqlite.org/fts5.html — SQLite FTS5 Extension
    > "FTS5 is an SQLite virtual table module that provides full-text search functionality to database applications."
[9] https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html — OWASP Server-Side Request Forgery Prevention Cheat Sheet
    > "Domain allowlisting alone does not prevent DNS rebinding. Validate the resolved destination IP addresses against the application's permitted networks, then ensure the HTTP client connects only to validated addresses."
[10] https://docs.github.com/en/actions/reference/security/secure-use — GitHub Actions Secure Use Reference
    > "Pin actions to a full-length commit SHA"
    > "The best measure is to lock your workflow dependencies with a lockfile."
