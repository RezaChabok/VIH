# طراحی پایگاه‌داده‌ی محلی VIH

وضعیت: طرح پیشنهادی برای DB اصلی؛ هیچ migration یا DB واقعی اجرا نشده است. FTS5 MVP جداگانه در `vih_rag` از فایل SQLite sidecar مستقل استفاده می‌کند و schema مدل‌های فعلی را تغییر نمی‌دهد.

## وضعیت فعلی

`database.py:29-37` دو ORM model دارد:

- `Tweet`: کلید اصلی `BigInteger id` و ستون `text`.
- `Post`: کلید اصلی `String link` و ستون `title`.

`database.py:7-24` بین `DATABASE_URL`, `DATABASE_HOST` و SQLite انتخاب می‌کند. `database.py:39-40` در import، engine را می‌سازد و `Base.metadata.create_all()` را اجرا می‌کند. این برای schema اولیه ساده است، اما migration/versioning ندارد و import side effect ایجاد می‌کند.

## اصول طراحی

1. SQLite فایل محلی canonical store باشد؛ PostgreSQL برای این کاربرد تک‌کاربره فعلاً غیرضروری است.
2. هر رکورد قابل trace تا source URL، source ID، تاریخ جمع‌آوری و content hash باشد.
3. analysis/chunk/vector نسخه‌دار باشند؛ با تغییر model یا prompt بتوان دوباره پردازش کرد.
4. tokenهای OAuth و API credential داخل DB مقاله ذخیره نشوند.
5. FTS index و vector index قابل‌بازسازی باشند؛ داده‌ی article و source canonical بماند.
6. migration و backup قبل از هر schema تغییر اجرا شود.

## جداول پیشنهادی

| جدول | کلید/قید | محتوای اصلی |
|---|---|---|
| `sources` | `source_id` unique | اسم/دامنه، نوع adapter، trust tier، enabled, terms note |
| `articles` | PK; unique (`source_id`,`source_item_id`), unique canonical URL per policy | title, author, published/collected time, canonical/original URL, language, normalized text, content hash, status |
| `analyses` | FK `article_id`; unique `(article_id, model_id, prompt_version)` | summary_fa, topics, products, CVEs, confidence, evidence chunk IDs, model metadata, status |
| `chunks` | PK; unique `(article_id, chunker_version, ordinal)` | text, token count, offsets, hash, language |
| `chunk_embeddings` | FK `chunk_id`; unique `(chunk_id, embedding_model, revision)` | vector blob or backend key, dimension, dtype, normalized flag |
| `article_fts` | FTS5 external-content table keyed by `article_id` or `chunk_id` | title, body/summary, tags, CVEs |
| `jobs` | PK; unique idempotency key | type, status, attempt count, next retry, last error code, created/updated time |
| `delivery_outbox` | unique `(article_id, destination, message_kind)` | pending/sending/sent/failed, attempt, sent message ID, retry time |
| `schema_meta` | `name` unique | schema/model/index versions and migration markers |

`error` fields must be redacted and bounded; do not persist request headers, OAuth tokens, RapidAPI keys or full Telegram URLs.

## SQLite config و transaction

- WAL mode و `busy_timeout` را برای concurrent reader/one writer بررسی کنید؛ WAL حالت هم‌زمانی reader/writer را بهبود می‌دهد.[33]
- برای backup سازگار از SQLite Online Backup API استفاده کنید، نه کپی خام فایل در زمان فعال بودن DB.[32]
- `foreign_keys=ON`; unique constraints روی source IDs، canonical URL و content hash policy.
- `article_fts` با external content + triggers یا explicit transactional update؛ index rebuild script داشته باشد. FTS5 در این host فعال بود و از `unicode61`/BM25 پشتیبانی می‌کند.[15]
- هر article + job row در transaction کوتاه commit شود. HTTP/LLM calls در transaction باز نگه داشته نشوند.
- برای Telegram، ابتدا outbox را commit کنید، سپس ارسال؛ پس از response success، status را sent کنید. شبکه‌ی ambiguous ممکن است duplicate بدهد؛ semantics را at-least-once اعلام کنید و duplicate guard داشته باشید.
- فایل `.db` را از filesystem live copy نکنید؛ SQLite backup API، snapshot سازگار یا DB بسته‌شده استفاده شود.

## Migration از جداول موجود

1. در حالت متوقف، `sqlite3.Connection.backup()` یا روش سازگار برای backup؛ integrity check و شمارش rows را ثبت کنید.
2. migration نسخه‌دار `articles`/`sources`/`jobs` بسازد؛ `tweets` و `posts` را نگه دارید.
3. هر tweet را با `source_id='x'`, `source_item_id=str(id)`, متن فعلی و URL تولیدشده منتقل کند؛ URL ساختگی با نشانگر `url_quality='constructed'` ثبت شود، چون کد فعلی از `https://x.com/user/status/{tweet_id}` استفاده می‌کند.
4. هر Medium row را با `source_id='medium'`, `source_item_id=link`, `canonical_url=link`, `title` منتقل کند؛ body خالی را صریحاً `content_status='metadata_only'` بزنید.
5. count/hash checks؛ legacy tables را read-only نگه دارید تا acceptance تأیید شود.
6. FTS5 را rebuild کنید؛ embeddings فقط برای text واقعی ساخته شوند، نه placeholder.
7. rollback: بازگرداندن backup و اجرای نسخه‌ی قبل از migration.

Migrationها باید در temporary copy و روی هر backend هدف آزموده شوند؛ `create_all` به‌تنهایی migration نیست.

## Vector index persistence

اگر `sqlite-vec` انتخاب شود، vector و metadata در همان فایل DB قرار می‌گیرند؛ اما پروژه‌ی upstream خود را pre-v1 می‌داند و breaking changes را محتمل اعلام می‌کند.[16] نسخه‌ی دقیق pin شود؛ schema migration و restore test الزامی.

اگر FAISS انتخاب شود:

- SQLite `chunk_embeddings`/`chunk_id` mapping منبع حقیقت باقی بماند.
- sidecar index metadata داشته باشد: model ID/revision, dimension, dtype, normalization, chunk count, build timestamp, content checksum.
- ساخت index در temp file؛ validate و atomic rename؛ سپس state marker در DB.
- mismatch/corruption یا model revision change → rebuild از DB، نه از state نامعلوم.
- `IndexFlatIP` + unit normalized vector برای cosine exact جست‌وجو؛ index حذف‌پذیری و mapping طبق نوع انتخابی مدیریت شود.
- FAISS CPU upstream نصب پشتیبانی‌شده را از Conda channel مستند می‌کند؛ packaging را جدا از `requirements.txt` فعلی آزمایش کنید.[17]

## اندازه و backup

با 384-d float32، بردار خام 1,536 byte/chunk است. فرض 6–10 chunk/article برای 100k مقاله برابر 0.86–1.43 GiB raw vectors است؛ text, FTS, index, SQLite WAL و backup جدا هستند. جدول سناریوها در `RAG_DESIGN.md` است.

توصیه‌ی backup:

- روزانه SQLite backup API به مسیر خارج از DB اصلی؛ retention محدود و checksum.
- FAISS sidecar backup اختیاری است؛ قابل rebuild بودن را تست کنید.
- restore drill با copy جداگانه؛ live DB را overwrite نکنید.
- backup integrity: `PRAGMA integrity_check`, table counts و FTS/vector counts.
- GitHub Actions cache را برای DB canonical استفاده نکنید؛ GitHub آن را cache برای فایل‌های قابل‌بازتولید تعریف می‌کند و می‌گوید کار باید در نبود cache هم قابل‌اجرا باشد.[24]

## Sources

[15] https://www.sqlite.org/fts5.html
[16] https://github.com/asg017/sqlite-vec
[17] https://github.com/facebookresearch/faiss/blob/main/INSTALL.md
[24] https://docs.github.com/en/actions/concepts/workflows-and-actions/dependency-caching
[32] https://www.sqlite.org/backup.html — SQLite Online Backup API
[33] https://www.sqlite.org/wal.html — SQLite Write-Ahead Logging
