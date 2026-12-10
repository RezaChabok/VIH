# گزارش اجرایی PoC احراز هویت SIWC

تاریخ: ۷ دسامبر ۲۰۲۶

## تصمیم اجرایی

- GO برای ادامهٔ توسعه و اعتبارسنجی آفلاین PoC.
- NO-GO برای ورود واقعی، دریافت فهرست مدل، inference، استفادهٔ زنده از ChatGPT plan یا ادغام تولیدی تا تأیید جداگانهٔ کاربر و بررسی account/workspace eligibility، scopeهای مجاز و تنظیمات Usage/credits.
- در این کار هیچ اتصال واقعی به OpenAI، درخواست RapidAPI، inference، ارسال Telegram، درخواست پولی، migration دیتابیس اصلی یا dispatch workflow انجام نشد.
- فایل محلی `.github/workflows/daily_security_feed.yml` همچنان schedule روزانهٔ `0 6 * * *` و اجرای pipeline فعلی RapidAPI/Telegram را دارد. من آن را dispatch یا غیرفعال نکردم و وضعیت GitHub remote بررسی نشده است؛ بنابراین نمی‌توان ادعا کرد schedule موجود خاموش است.

## دامنه و نتیجهٔ پیاده‌سازی

این PoC از SIWC و Responses API رسمی استفاده می‌کند؛ از Platform API key، endpoint غیررسمی ChatGPT، cookie مرورگر یا billing fallback خودکار استفاده نمی‌کند.[1][4][5]

- OAuth با PKCE S256، `state`, `nonce`, callback loopback، client ID صادرشده و host ID پایدار پیاده‌سازی شده است.[1]
- ID token با امضا و claimهای لازم اعتبارسنجی می‌شود. در حالت identity-only، ID token در profile محلی خصوصی برای `id_token_hint` نگهداری می‌شود؛ بدون scopeهای لازم، access/refresh token ذخیره نمی‌شود و plan usage غیرفعال می‌ماند. Logout محلی ID/access/refresh tokenها را حذف می‌کند.[1][2]
- Credential storage اتمی است و از mode `0700` برای دایرکتوری و `0600` برای فایل‌ها، قفل محلی و اعتبارسنجی schema استفاده می‌کند.
- Model discovery فقط مدل‌های با visibility=`list` را نگه می‌دارد. درخواست آزمایشی از OAuth bearer، `store:false`, `stream:true` و محدودیت‌های preview استفاده می‌کند؛ خروجی ناقص یا JSON نامعتبر fail-closed رد می‌شود.[3][4]
- خطاهای direct `401` مربوط به admission/account scope از انقضای refresh token تفکیک می‌شوند؛ خطاهای permission، usage limit، rate limit و outage نیز جدا گزارش می‌شوند. متن خام خصوصی provider در پیام خطا چاپ نمی‌شود و fallback پولی وجود ندارد.[2]
- فرمان‌های زندهٔ CLI به `--confirm-live`، terminal تعاملی و عبارت تأیید دقیق نیاز دارند؛ `status` آفلاین است و token را نمایش نمی‌دهد.

## آزمون‌های اجراشده

وابستگی اختیاری `requirements-siwc.txt` به venv آزمایشی ایزوله نصب شد تا آزمون‌های رمزنگاری ID token نیز اجرا شوند. سپس مجموعهٔ کامل:

```text
/home/work/.hermes/cache/scratch/vih-test-py310/bin/python -m unittest discover -s tests -v
Ran 69 tests in 2.674s
OK
```

هر ۶۹ آزمون گذشتند و آزمون skip‌شده‌ای باقی نماند. تست‌ها از پاسخ‌های مصنوعی/mock استفاده می‌کنند؛ callback آزمایشی فقط روی loopback محلی انجام می‌شود، نه سرویس OpenAI. این نتیجه، eligibility حساب یا رفتار سرویس زنده را ثابت نمی‌کند.

## اعتبار، سهمیه و consent

تنظیمات حساب کاربر از این محیط قابل مشاهده یا اثبات نیست. برای حساب شخصی، پیش از inference باید app credit use پس از پایان سهمیهٔ plan و خرید خودکار credits جداگانه بررسی/خاموش شوند؛ سقف app کمتر از ۱۰۰٪ مانع مصرف credits توسط آن app است، اما ممکن است خود سهمیهٔ included plan مصرف شود.[5] در Business، مجوز استفاده از plan و sharing limit را مدیر Workspace تعیین می‌کند؛ عضو مجاز ممکن است پس از آن limit از credits موجود Workspace استفاده کند و اعضای usage-based فقط از credits Workspace استفاده می‌کنند. تنظیم شخصی credit-use این کنترل را جایگزین نمی‌کند؛ اگر مدیر نتواند مجوز اپ، limit و وضعیت credits را بررسی کند، inference اجرا نشود.[5] ChatGPT و API Platform صورتحساب جدا دارند.[5]

شرایط SIWC، کنترل کاربر و consent صریح برای اجرای پس‌زمینه را لازم می‌داند.[6] این PoC به pipeline، Telegram یا scheduler متصل نشده است؛ اما schedule موجود در workflow روزانهٔ مخزن، به‌صورت محلی، همچنان تعریف شده و وضعیت remote آن نامعلوم است.

## فایل‌های SIWC تحویل‌شده

- `vih_ai/auth/siwc.py`
- `vih_ai/auth/token_store.py`
- `vih_ai/providers/siwc_provider.py`
- `vih_ai/cli.py`
- `tests/test_siwc_auth.py`, `tests/test_token_store.py`, `tests/test_siwc_provider.py`, `tests/test_siwc_cli.py`
- `requirements-siwc.txt`
- `docs/SIWC_SETUP.md`
- `docs/IMPLEMENTATION_ROADMAP.md`

تغییرات commit یا push نشده‌اند. هیچ درخواست live یا تغییر دیتابیس اصلی انجام نشده است. وضعیت remote workflow، eligibility حساب، scopes واقعی و credit settings هنوز باید توسط مالک/مدیر مربوطه بررسی شود.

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
[6] https://openai.com/policies/sign-in-with-chatgpt-terms — Sign in with ChatGPT Terms
    > "Keep account information and Authentication Tokens secure. Any persistent storage of Authentication Tokens must be local and under the user’s control, not in a remote or managed environment."
    > "User authorization. Requests must be for the authenticated user and arise from their activity or expressly authorized automations or background processes. Obtain express consent before background use."
