# معماری پیشنهادی عامل هوشمند VIH

وضعیت: این معماری هدف هنوز پیاده‌سازی نشده است؛ فقط slice دستی و تک‌موردی SIWC در `docs/IMPLEMENTATION_ROADMAP.md` و `docs/SIWC_SETUP.md` موجود است. اتصال روزانه، persistence، extraction یا Telegram delivery پیاده‌سازی نشده‌اند.
تاریخ مبنا: 2026-12-07.

## تصمیم‌های معماری

- هیچ generative LLM محلی اجرا نشود.
- embedding encoder کوچک روی CPU محلی مجاز است؛ embedding مدل مولد نیست.
- LLM فقط از مسیر رسمی SIWC/ChatGPT plan usage و با رضایت حساب‌دار استفاده شود؛ API key و fallback پولی تعریف نشود.
- موتور، pipeline قطعی با چند مرحله‌ی کنترل‌شده باشد، نه agent دارای shell/browser/MCP.
- SQLite منبع حقیقت محلی بماند؛ index برداری قابل‌بازسازی باشد.
- هر خلاصه/پاسخ به source، URL، تاریخ و chunkهای مرجع وصل شود.

## بلوک‌ها

```text
systemd timer
   |
   v
Job runner + per-run budget + lock
   |
   +--> Source adapters (RapidAPI now; additional public feeds later)
   |
   v
Parser / canonicalizer / source-trust / dedupe
   |
   +--> SQLite: articles, source metadata, FTS5, jobs, outbox
   |
   +--> Safe article text extraction (HTTPS allowlist, redirect/IP checks)
   |
   v
Local CPU: multilingual-e5-small ONNX encoder
   |
   v
Local vector index (adapter; FTS5 first, vector pilot later)
   |
   +--> SIWC Responses API (only selected article/context; consent & quota)
   |
   v
Validate response JSON/schema + verify source IDs + store analysis
   |
   +--> Telegram outbox (opt-in, chat allowlist, length/rate control)
   |
   +--> local /ask retrieval (future; read-only)
```

## مسئولیت اجزا

### 1. Scheduler / job runner

- systemd timer محلی، service یک‌باراجرا و lock برای جلوگیری از overlap.
- برای هر run، `max_articles`, `max_requests`, `max_wall_time`, `max_model_calls` و `max_telegram_messages` صریح باشد.
- state checkpoint شود: source cursor، آخرین item پردازش‌شده، retry queue و run status.
- timer خاموشی laptop را جبران کامل نمی‌کند؛ `Persistent=true` فقط missed activation را بعد از روشن‌شدن catch up می‌کند.[21]

### 2. Source adapters و ingestion

Adapter هر منبع، metadata یکسان بدهد: `source_id`, `source_item_id`, `canonical_url`, `title`, `author`, `published_at`, `collected_at`, `language`, `content_hash`, `raw_text`, `source_trust`. هر adapter باید timeout، request cap، rate-limit/backoff، schema validation و `source_terms` مستند داشته باشد.

متن Medium در scraper فعلی گرفته نمی‌شود. اگر body extraction اضافه شود، URL خروجی منبع را مستقیم بدون validation fetch نکنید: SSRF protection، allowlist domain، DNS/IP check، redirect validation، size limit و HTML content-type لازم است.[22][26]

### 3. Canonicalizer / dedupe / filtering

- URL normalization source-specific باشد؛ original URL نیز نگه داشته شود.
- duplicate exact content با SHA-256 و near-duplicate با similarity جدا تشخیص داده شود.
- 73 query فعلی برای retrieval query expansion مستقیم استفاده نشود؛ source collection keywords و user query دو مسئله‌ی جدا هستند.
- relevance/filtering deterministic و cheap قبل از LLM انجام شود؛ حداقل CVE، product/vendor، date، source trust و language tags.

### 4. CPU embedding encoder

پیشنهاد آزمایشی: `intfloat/multilingual-e5-small` از مدل card رسمی، با 384-d output، 512-token input سقف و prefixهای `query: ` و `passage: `؛ card کارکرد 100 زبان و افت احتمالی در زبان‌های کم‌منبع را ذکر می‌کند. کیفیت Persian-to-English باید روی queryهای VIH سنجیده شود؛ این ممیزی embedding quality را benchmark نکرد.[20]

ONNX Runtime CPU از نظر طراحی برای inference محلی قابل‌استفاده است، اما نصب و benchmark در این محیط به‌دلیل timeout package index انجام نشد.[19] در تاریخ این ممیزی، ONNX Runtime 1.32.0 به Python `>=3.11` نیاز دارد؛ پروژه‌ی فعلی در Docker از Python 3.10 استفاده می‌کند و میزبان اجرا Python 3.12.16 هم دارد. embedding را در venv جداگانه‌ی Python 3.12 آزمایش کنید، بدون ارتقای runtime اصلی تا وقتی tests تأیید شوند.[35] artifact ONNX پیش‌فرض مدل 470 MB فهرست شده است، اما دانلود و RSS آن اندازه‌گیری نشد.[36] مدل/version/export باید checksum و license ثبت‌شده داشته باشد؛ از artifact ناشناس یا quantization نامستند در production استفاده نکنید.

### 5. LLM adapter از مسیر SIWC

SIWC برای open-source/local app، OAuth و درخواست Responses API را مستند می‌کند. initial registration برای هر app/account، host ID پایدار، `state`, `nonce`, PKCE و consent کاربر می‌خواهد؛ dynamic client flow به client secret/partner API key نیاز ندارد. تنها `openid profile email` برای هویت کافی نیست؛ درخواست plan usage scope جداگانه می‌خواهد. issued client ID و host ID را ثابت نگه دارید.[2][3]

درخواست inference:

- `POST https://api.openai.com/v1/responses`
- OAuth access token در `Authorization: Bearer ...`
- `store:false`, `stream:true`
- مصرف و بررسی eventها تا `response.completed`; خطا یا قطع stream نباید تحلیل موفق ثبت شود.[5]
- tokenها در protected local storage؛ در log، command-line، URL، source control یا Telegram قرار نگیرند. refresh token باید بعد از هر refresh موفق با مقدار replacement عوض شود؛ refreshها serialize شوند.[4][6]
- SIWC Terms درخواست را به runtime محلی کاربر یا remote runtime تحت کنترل او محدود می‌کند، background use به express consent نیاز دارد، و token/plan usage نباید بین کاربران share/pool شود؛ token پایدار فقط در storage محلی تحت کنترل همان کاربر بماند.[34]
- ChatGPT Plus usage با app limit کنترل شود، اما limit سهمیه‌ی جدا نمی‌سازد؛ اگر limit/allowance تمام شد، job بدون خرید credit متوقف شود.[4][12]
- API billing از Plus جداست؛ هیچ API key fallback نیاید.[13]

SIWC preview، `max_output_tokens` و `background` را نمی‌پذیرد و `temperature` نیز در فهرست unsupported است؛ بنابراین خروجی باید با prompt کوچک، حداکثر اندازه‌ی input، cancellation محلی و سقف candidateها کنترل شود. لغو stream هزینه/مصرف را به صفر تضمین نمی‌کند؛ فقط درخواست‌های بعدی را محدود کنید.[7]

### 6. AI analyzer: ورودی و خروجی محدود

Input یک article منتخب باشد، نه کل archive. فقط title, source, published date, validated excerpts و prompt-version به cloud ارسال شود. اگر داده حساس/غیرعمومی است، تا زمانی که data handling مشخص نشده، ارسال نشود. Terms مسئولیت داشتن حق ارائه‌ی Input را بر عهده‌ی کاربر قرار می‌دهد؛ متن منبع را بدون مجوز بازنشر نکنید.[31]

Output contract پیشنهادی:

```json
{
  "language": "fa|en|...",
  "summary_fa": "...",
  "topic_tags": ["..."],
  "cve_ids": ["CVE-..."],
  "products": ["..."],
  "evidence": ["chunk_id"],
  "confidence": "low|medium|high",
  "limitations": ["..."]
}
```

SIWC preview در inference route بعضی structured features را محدود می‌کند؛ schema در client-side validate شود، `additionalProperties=false` در validator باشد، fieldهای نامعتبر رد شوند، و هیچ actionی بر اساس output خام اجرا نشود.[7]

### 7. Retrieval / chat layer

`/ask` باید فقط اطلاعات محلی را بخواند. ابتدا chat ID و user ID allowlist، سپس query normalization، FTS/vector retrieval، context assembly و در صورت نیاز پاسخ SIWC. هیچ `sendMessage`, database write یا tool call به model واگذار نشود. پاسخ باید citation IDs را به article ID/title/source/date/URL نگاشت کند و وقتی evidence کافی نیست، صریحاً «اطلاعات کافی در آرشیو نیست» بگوید.

### 8. Telegram outbox

Outbound ارسال تا زمان رضایت user disabled بماند. پس از opt-in، outbox هر پیام را `pending/sending/sent/failed` نگه دارد. `sendMessage` متن 1–4096 character پس از entity parsing می‌پذیرد؛ متن user/source untrusted است، پس plain text ترجیح دارد؛ تقسیم پیام در حد امن (مثلاً 3,500 chars) و retry با `retry_after` لازم است.[23]

## امنیت و حریم خصوصی

- محتوای مقاله third-party و untrusted است. اگر مدل آن را ببیند، indirect prompt injection ممکن است؛ prompt engineering به‌تنهایی دفاع نیست.[27]
- هیچ tool, shell, browser, filesystem write, MCP, deploy, external scan یا email permission برای LLM فراهم نشود.
- metadata و source citation همراه هر chunk نگه داشته شود تا poisoning و پاسخ بی‌منبع قابل پیگیری باشد.[28]
- tokenها جدا از SQLite مقاله‌ها نگه داشته شوند؛ mode محدود، rotate/revoke، عدم logging.
- Cloud model فقط public excerptهای لازم را بگیرد؛ `store:false` الزام SIWC است، اما آن را به‌عنوان تضمین zero retention تعبیر نکنید.[5][31]
- Data Controls در personal Plus امکان opt-out از model improvement برای ChatGPT activity را نشان می‌دهد؛ اسناد بررسی‌شده روشن نمی‌کنند که این setting دقیقاً بر SIWC direct Responses requests چگونه اعمال می‌شود. بنابراین تنظیم را بررسی کنید، اما private pentest notes/credentials را به این integration نفرستید مگر policy/data handling روشن شده باشد.[30]

## Failure policy

| حالت | رفتار |
|---|---|
| RapidAPI timeout / 429 | retry محدود با backoff، record partial run؛ هیچ summary «موفق کامل» چاپ نشود |
| laptop offline/sleep | timer بعد از resume/boot یک missed run را فعال کند؛ cursor/overlap برای backfill |
| SIWC quota exhausted | pending articles حفظ شوند، LLM calls متوقف؛ هیچ API billing fallback |
| refresh invalid/revoked | stop inference، alert محلی برای re-auth؛ credential را log نکن |
| invalid JSON / missing evidence | store as failed/needs-review؛ retry فقط با budget مشخص |
| Telegram send failure | outbox retry با سقف و status؛ از duplicate جلوگیری best-effort |

## معیار پذیرش معماری قبل از ساخت

1. End-to-end mock run بدون network خارج از test doubles.
2. SIWC browser sign-in/refresh فقط پس از رضایت صریح؛ token rotation/restart test، بدون نمایش token.
3. No-cost test plan: ChatGPT credits disabled، API key absent، app weekly cap معلوم.
4. Embedding CPU benchmark و Persian-English retrieval evaluation روی corpus sample.
5. No-tool prompt-injection exercise؛ خروجی LLM هیچ مسیر write/execute ندارد.
6. SQLite backup/restore + migration test و DB integrity.
7. Telegram DRY_RUN پیش‌فرض؛ ارسال واقعی فقط پس از تأیید explicit.

## Sources

[2] https://developers.openai.com/siwc/token-sharing-open-source
[3] https://developers.openai.com/siwc/token-sharing-open-source/sign-in
[4] https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions
[5] https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference
[6] https://developers.openai.com/siwc/token-sharing-open-source/token-reference
[7] https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations
[12] https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites
[13] https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform
[19] https://onnxruntime.ai/docs/get-started/with-python
[20] https://huggingface.co/intfloat/multilingual-e5-small
[21] https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html
[22] https://trafilatura.readthedocs.io/en/latest/usage-python.html
[23] https://core.telegram.org/bots/api
[26] https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html
[27] https://genai.owasp.org/llm2026/llm012026-prompt-injection
[28] https://genai.owasp.org/llm2026/llm052026-data-and-model-poisoning
[30] https://help.openai.com/en/articles/7730893-data-controls-faq
[31] https://openai.com/policies/row-terms-of-use — Terms of Use (outside EEA/UK, including US)
[34] https://openai.com/policies/sign-in-with-chatgpt-terms — Sign in with ChatGPT Terms
[35] https://pypi.org/project/onnxruntime/1.32.0 — ONNX Runtime 1.32.0 on PyPI
[36] https://huggingface.co/intfloat/multilingual-e5-small/tree/main/onnx — multilingual-e5-small ONNX artifacts
