# راه‌اندازی PoC Sign in with ChatGPT (SIWC)

وضعیت: PoC SIWC به‌صورت ایزوله و با تست‌های آفلاین/mock تأیید شده است. فرمان `analyze` می‌تواند پس از gate تعاملی inference زنده بزند، اما در این نوبت ورود واقعی OpenAI، درخواست فهرست مدل، inference، ارسال Telegram، درخواست RapidAPI، migration دیتابیس یا فعال‌سازی scheduler انجام نشد.

این PoC از جریان رسمی OAuth در Sign in with ChatGPT و Responses API عمومی استفاده می‌کند. از Platform API key، endpoint غیررسمی ChatGPT، cookie مرورگر، fallback خودکار به API billing یا مدل زبانی محلی استفاده نمی‌کند.[1][4][5]

## پیش‌نیازها و ذخیره‌سازی محلی

- Linux/Fedora و Python 3.10 یا جدیدتر. پیش از نصب، نسخهٔ Python ماشین مقصد را بررسی کنید.
- `requests` در `requirements.txt` موجود است؛ `requirements-siwc.txt` فقط وابستگی اختیاری `PyJWT[crypto]` را برای اعتبارسنجی OIDC ID token اضافه می‌کند. این وابستگی‌ها LLM محلی، PyTorch، ONNX Runtime یا vector database نصب نمی‌کنند.
- مسیر خصوصی پیش‌فرض `~/.config/vih` با mode `0700` است. Credentialهای OAuth به‌صورت اتمی در `siwc-credentials.json` با mode `0600` نوشته می‌شوند و فایل profile نیز mode `0600` دارد. در ورود identity-only، ID token تأییدشده برای `id_token_hint` در profile نگه داشته می‌شود؛ access/refresh token ذخیره نمی‌شود و plan usage فعال نمی‌شود. Logout محلی ID token و access/refresh tokenها را حذف می‌کند، اما client ID صادرشده و ثبت host را نگه می‌دارد.[1]
- این PoC تک‌کاربره است. دایرکتوری credential را کپی نکنید و token را میان کاربران یا ماشین‌ها share نکنید. Tokenهای ذخیره‌شده باید محلی و تحت کنترل کاربر باشند؛ اجرای پس‌زمینه به consent صریح نیاز دارد.[6]

## نصب و آزمون آفلاین در Fedora

دستورهای زیر را از ریشهٔ مخزن اجرا کنید. بررسی فضای دیسک و نصب Python package به OpenAI وصل نمی‌شود و ChatGPT plan usage مصرف نمی‌کند؛ نصب package ممکن است به PyPI وصل شود.

```bash
cd /home/work/VIH
python3 --version
df -h "$HOME"
mkdir -p "$HOME/.venvs"
python3 -m venv "$HOME/.venvs/vih-siwc"
source "$HOME/.venvs/vih-siwc/bin/activate"
python -m pip install -r requirements.txt -r requirements-siwc.txt
python -m vih_ai.cli --help
python -m unittest discover -s tests -v
```

فرمان status فقط فایل‌های محلی موجود را می‌خواند؛ درخواست شبکه نمی‌فرستد و اگر دایرکتوری credential وجود نداشته باشد آن را ایجاد نمی‌کند:

```bash
python -m vih_ai.cli status
```

Token، API key، password یا callback code را در command، environment variable، test fixture یا log قرار ندهید. مسیر fallback با `OPENAI_API_KEY` وجود ندارد.

## پیش از بررسی زنده، مصرف credit را کنترل کنید

تا وقتی صاحب حساب `Settings > Usage` را بررسی نکرده، هیچ فرمان زنده‌ای اجرا نکنید. در plan شخصی واجدشرایط، اگر نمایش داده می‌شود، تنظیم اجازهٔ استفادهٔ app از credits پس از پایان سهمیهٔ included usage را خاموش کنید. خرید خودکار credit را هم جداگانه خاموش کنید. پیش از inference، app limit مربوط به VIH را کمتر از ۱۰۰٪ بگذارید؛ حد کمتر از ۱۰۰٪ مانع مصرف credits توسط آن app می‌شود، اما به‌تنهایی credit use را فعال نمی‌کند.[5]

App limit سقف استفاده از plan است، نه یک سهمیهٔ جداگانه. حتی با خاموش‌بودن credits، تست زنده ممکن است included ChatGPT plan usage مصرف کند. اگر VIH تا بعد از sign-in در فهرست appها دیده نمی‌شود، فقط sign-in را کامل کنید؛ سپس limit را بررسی کنید و تا تأیید آن مدل‌ها را فهرست نکنید و inference نفرستید. پس از تست نیز `Settings > Usage` را بررسی کنید؛ CLI امکان تأیید تنظیمات billing حساب را ندارد.[5]

در Business، مدیر Workspace مجوز plan usage هر app و sharing limit را کنترل می‌کند. عضو مجاز ممکن است پس از رسیدن به limit از credits موجود Workspace استفاده کند؛ اعضای usage-based فقط از credits Workspace استفاده می‌کنند. تنظیم شخصی credit-use جایگزین کنترل Workspace نیست. از مدیر بخواهید مجوز VIH، limit و وضعیت credit را بررسی کند؛ اگر نمی‌تواند مصرف‌نشدن credits تأییدنشده را تضمین کند، inference اجرا نکنید.[5]

این PoC API billing fallback ندارد. مصرف ChatGPT plan را با صورتحساب جداگانهٔ API Platform اشتباه نگیرید؛ CLI در خطا متوقف می‌شود و billing path را عوض نمی‌کند.[5]

## فرمان‌های زنده — هر اقدام gate جدا دارد

هر فرمان زنده به `--confirm-live`، terminal تعاملی و تایپ دقیق عبارت نمایش‌داده‌شده نیاز دارد. این فقط safeguard در CLI است و eligibility حساب را ثابت نمی‌کند. پیش از اجرا، مالک حساب باید eligibility، scopeهای دریافتی، تنظیم credit و limit را بررسی کند.[2][5]

۱. شروع OAuth تعاملی. صفحهٔ consent مرورگر plan usage را درخواست می‌کند. فقط وقتی آمادهٔ مجازکردن sign-in هستید، `CONNECT` را تایپ کنید:

```bash
python -m vih_ai.cli login --confirm-live
```

جریان OAuth از PKCE، `state`, `nonce`، callback loopback، client ID صادرشده و host ID پایدار استفاده می‌کند و client secret یا partner API key لازم ندارد.[1]

اگر هر یک از scopeهای لازم برای plan usage (`offline_access`, `resource.invoke`, `chatgpt.tokens.use.direct`) اعطا نشود، CLI profile حساب و ID token تأییدشده را نگه می‌دارد، اما access/refresh credential ذخیره نمی‌شود و plan usage غیرفعال می‌ماند. در sign-in بعدی، ID token به‌صورت `id_token_hint` فرستاده می‌شود و برای این حالت identity-only از `prompt=consent` استفاده می‌شود. از `force_reconsent=true` استفاده نکنید مگر اینکه OpenAI فعال‌بودن آن را برای این integration تأیید کرده باشد.[1][2]

۲. فهرست‌کردن مدل‌های قابل‌مشاهدهٔ همین حساب. `FETCH` را تایپ کنید؛ CLI یک درخواست احراز‌شدهٔ `GET /v1/models` می‌فرستد و مدل‌های با visibility=`list` را به ترتیب دریافتی نشان می‌دهد. نمایش مدل در فهرست، مجازبودن inference را تضمین نمی‌کند.[4]

```bash
python -m vih_ai.cli models --confirm-live
```

۳. ارسال یک درخواست آزمایشی با متن مصنوعی و کوتاه فارسی. CLI شناسهٔ دقیق مدل را نشان می‌دهد و `SEND` می‌خواهد. prompt مقاله یا دادهٔ خصوصی ندارد. درخواست از OAuth bearer token، `store:false` و `stream:true` استفاده می‌کند و فیلدهای ناسازگار با SIWC preview را حذف می‌کند. خروجی فقط پس از تکمیل stream و اعتبارسنجی سخت‌گیرانهٔ JSON پذیرفته می‌شود.[3][4]

```bash
python -m vih_ai.cli test --model <MODEL_ID> --confirm-live
```

این inference زنده ممکن است included ChatGPT plan usage مصرف کند. کد retry خودکار، انتقال به API billing یا fallback برای مصرف credit انجام نمی‌دهد.[2][5]

## ۴. تحلیل دستی یک مقاله (یک inference زنده)

این فرمان فقط یک فایل محلیِ انتخاب‌شدهٔ کاربر را می‌خواند؛ فایل باید UTF-8 JSON با همین پنج فیلد باشد. متن excerptها در مجموع حداکثر ۱۲٬۰۰۰ نویسه است؛ حداکثر ۱۲ excerpt با شناسه‌های یکتا و حداکثر ۴٬۰۰۰ نویسه برای هرکدام پذیرفته می‌شود. کل فایل حداکثر ۶۴ KiB است:

```json
{
  "id": "fixture-1",
  "title": "Synthetic security advisory",
  "source": "Synthetic feed",
  "published_at": "2025-01-01",
  "excerpts": [
    {"id": "e1", "text": "Synthetic excerpt used for a deliberate one-item analysis."}
  ]
}
```

```bash
python -m vih_ai.cli analyze --input ./article.json --model <MODEL_ID> --confirm-live
```

فرمان پس از نمایش هشدار، عبارت دقیق `ANALYZE` را در terminal تعاملی می‌خواهد. عنوان، نام منبع، تاریخ انتشار، شناسه‌های excerpt، متن excerptها و نسخهٔ prompt به OpenAI از مسیر SIWC فرستاده می‌شود؛ شناسهٔ مدلِ انتخاب‌شده با `--model` نیز در درخواست استفاده می‌شود. `id` محلی مقاله، URL و credential ارسال نمی‌شود. CLI فقط ساختار/اندازهٔ فایل و excerpt ID را بررسی می‌کند و اصالت، مجوز استفاده یا provenance متن را تأیید نمی‌کند؛ پیش از اجرا محتوای فایل را بازبینی کنید. نتیجه باید contract پیشنهادی `docs/architecture/AI_ARCHITECTURE.md` را بگذراند: زبان، خلاصهٔ فارسی، برچسب‌ها، CVEها، محصولات، `evidence` محدود به excerpt IDهای ورودی، confidence و limitations. این یک inference زنده است و ممکن است از plan usage استفاده کند؛ پیش از اجرا گیت‌های Usage بالا را انجام دهید. هیچ fetch، DB write، پیام Telegram، retry خودکار یا fallback به API billing انجام نمی‌شود. تست‌های خودکار فقط provider را mock می‌کنند؛ این فرمان در این پیاده‌سازی اجرا نشده است.

## ۵. بررسی status محلیِ بدون token و بدون شبکه:

```bash
python -m vih_ai.cli status
```

## ۶. حذف credentialهای محلی. این کار ID token ذخیره‌شده را نیز حذف می‌کند، ولی ثبت حساب محلی و host ID پایدار را نگه می‌دارد. هنگام prompt، `LOGOUT` را تایپ کنید:

```bash
python -m vih_ai.cli logout --confirm-local
```

Remote refresh-token revocation جداگانه است و به `--revoke` و `--confirm-live`، سپس تایپ `LOGOUT` و `REVOKE` نیاز دارد. اگر revocation از راه دور تأیید نشود، در تنظیمات connected-app حساب آن را بررسی کنید. در آزمون آفلاین هیچ logout/revocation زنده‌ای انجام نشد.[1][2]

## رسیدگی به خطا

- پاسخ `429` مربوط به usage limit درخواست را متوقف می‌کند؛ rate limit جداگانه گزارش می‌شود. هیچ‌کدام retry خودکار یا billing fallback ایجاد نمی‌کنند.[2][5]
- خطای `400` برای capability پشتیبانی‌نشده، status، code/parameter، شکل body و request ID پاک‌سازی‌شده را در صورت وجود گزارش می‌کند؛ همان درخواست نامعتبر retry نمی‌شود.[2]
- پاسخ direct-route از نوع `401`، از جمله `subscription_sharing_invalid_user`، از خطای terminal مربوط به refresh token جداست. Credential محلی حفظ می‌شود تا مالک حساب account و scope را بررسی کند؛ شکست admission به‌تنهایی دلیل پاک‌کردن credential نیست.[2]
- خطای `403` مربوط به permission context، بررسی client/grant configuration را پیشنهاد می‌کند. خطای موقت `503` در plan usage یا unavailable بودن account، credential را حفظ می‌کند و فقط امکان retry دستیِ بعدی را می‌دهد.[2]
- فقط خطاهای terminal مستندشدهٔ refresh token باعث پاک‌کردن credential غیرقابل‌استفاده و نیاز به sign-in تعاملی می‌شوند. کل stream خام حداکثر ۱ MiB و هر خط SSE حداکثر ۱۲۸ KiB است؛ این سقف‌ها پیش از UTF-8 و JSON parsing اعمال می‌شوند. قطع stream، UTF-8/JSON نامعتبر، نبودن رویداد completion و خروجی ناقص fail-closed رد می‌شوند؛ JSON ناقص پذیرفته نمی‌شود.[2][4]

## مرز background و integration

SIWC PoC اکنون فقط یک مسیر دستیِ یک‌موردی دارد: فرمان `analyze` با فایل محلی، model id صریح، `--confirm-live` و تایپ دقیق `ANALYZE`. این مسیر از `main.py`، `bot/telegram_bot.py`، دیتابیس تولید، GitHub Actions، cron یا `systemd` فراخوانی نمی‌شود و خودش هیچ داده‌ای را ذخیره نمی‌کند. فایل `.github/workflows/daily_security_feed.yml` همچنان اجرای زمان‌بندی‌شدهٔ فعلی RapidAPI/Telegram را تعریف می‌کند؛ در این کار workflow را dispatch یا غیرفعال نکردم و وضعیت GitHub remote بررسی نشده است. OAuth token را به GitHub Actions منتقل نکنید. اتصال روزانهٔ SIWC به یک local runner، persistence و budget/recovery جداگانه نیاز دارد و هنوز پیاده‌سازی یا فعال نشده است؛ هر background use نیازمند رضایت صریح است.[6]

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
