# طراحی RAG محلی VIH

وضعیت: MVP محلی retrieval با SQLite FTS5 و پروفایل خودکار منابع پیاده‌سازی شده؛ benchmark واقعی و embedding/hybrid هنوز انجام نشده است. Workflow روزانه رکوردهای تازهٔ فید را به یک JSON bundle صادر می‌کند و آن را به‌عنوان Artifact و فایل تلگرام می‌فرستد؛ ingest در sidecar محلی همچنان دستی است و مستقیم از main DB انجام نمی‌شود. X متن کامل دارد، ولی Medium فعلاً فقط عنوان و URL ذخیره می‌کند. یک bridge اختیاری Python از نتایج FTS به analyzer موجود اضافه شده و با provider mock تست می‌شود؛ به CLI، SIWC زنده یا feed متصل نیست. دستورها و قرارداد ورودی در `docs/RAG_USAGE.md` هستند.

## هدف

ساخت آرشیو قابل‌جست‌وجوی فارسی/انگلیسی از منابع امنیتی با متن، metadata، خلاصه و citation. Search و embedding محلی‌اند؛ اگر synthesis لازم باشد، LLM ابری SIWC فقط context منتخب را می‌بیند. هیچ LLM مولدی روی laptop اجرا نمی‌شود.

## مدل فعلی چه چیزی ندارد

`database.py` فقط `tweets(id,text)` و `posts(link,title)` دارد. خروجی RAG از این داده‌ها متن کامل X و برای Medium فقط عنوان و URL دارد؛ برای retrieval عمیق از Medium هنوز extraction متن و schema کامل لازم است.

## زنجیره‌ی ingest

1. دریافت metadata از source adapter.
2. Validate source ID، timestamp و URL؛ normalize URL و محاسبه‌ی SHA-256 متن.
3. استخراج متن اصلی از HTML با metadata؛ fixtureها و صفحات مجاز، نه crawl نامحدود.
4. نرمال‌سازی: Unicode NFC/NFKC با احتیاط، تبدیل Arabic ي→Persian ی و ك→ک، normalize ZWNJ/فاصله، حفظ code/CVE/path/command.
5. ذخیره‌ی article/source/version و FTS document.
6. Chunking بر اساس heading/paragraph؛ target 350–450 token، overlap تقریبی 50–75 token، ترجیحاً مرز code block حفظ شود.
7. برای κάθε chunk، `passage: ` پیشوند، E5-small local CPU embedding، unit normalization و ثبت `model_id`, `model_revision`, `dimension`, `prompt/chunker version`.

`multilingual-e5-small` در card رسمی 384 dimension و 512 token max دارد؛ query و passage باید با پیشوند مناسب شروع شوند، حتی برای متن غیرانگلیسی. Model card پشتیبانی زبانی گسترده می‌گوید، اما Persian-specific performance را تضمین نمی‌کند؛ باید روی دیتای VIH ارزیابی شود.[20]

## ذخیره‌سازی و انتخاب index

### Phase 1: SQLite + FTS5

- SQLite source of truth.
- FTS5 روی title, summary, normalized body, tags و optionally chunk text.
- rank با BM25؛ metadata filters برای date/source/category/CVE.
- برای Persian، normalize characters؛ آزمون محلی نشان داد Persian ی و Arabic ي یا Persian ک و Arabic ك با شکل متفاوت خودکار match نشدند.
- FTS5 در همین host با SQLite 3.54.1 فعال بود؛ microbenchmark جداگانه در FEASIBILITY_REPORT.md است. آزمون synthetic را به corpus واقعی تعمیم ندهید.[15]

### Phase 2: dense retrieval

گزینه‌ها:

| گزینه | مزیت | ریسک/هزینه | پیشنهاد |
|---|---|---|---|
| `sqlite-vec` | extension کوچک، بردار و metadata کنار SQLite | upstream آن را pre-v1 و احتمال breaking change اعلام می‌کند؛ benchmark VIH نداریم.[16] | pilot با version pin، adapter interface و backup/rebuild test؛ نه وابستگی غیرقابل‌برگشت |
| SQLite + FAISS CPU | CPU index معروف و query سریع؛ metadata در SQLite باقی می‌ماند | index فایل جدا، sync/rebuild/ID mapping لازم؛ upstream مسیر نصب پشتیبانی‌شده‌ی Conda را مستند می‌کند.[17] | scale-up پس از اندازه‌گیری latency، نه MVP |
| SQLite + exact NumPy cosine | ساده و exact برای corpus کوچک تا متوسط | dependency NumPy و O(N×d) هر query؛ این محیط NumPy نداشت | گزینه‌ی pilot اگر اندازه‌گیری واقعی نشان دهد کافی است |

نتیجه: SQLite+FAISS «بهترین برای شروع» نیست. ابتدا FTS5-only را با query set واقعی ارزیابی کنید؛ سپس vector adapter اضافه کنید. اگر SQLite FTS5+vector single-file مهم‌تر از maturity باشد، `sqlite-vec` را pilot کنید و pre-v1 بودن را بپذیرید. اگر corpus به صدها هزار chunk برسد و exact scan دیر شود، FAISS CPU sidecar با SQLite به‌عنوان منبع حقیقت گزینه‌ی scale-up است؛ index را مشتق‌شده و قابل rebuild نگه دارید.

## اندازه‌ی vector و رشد

فرض محاسباتی: 384 dimension × float32 (4 byte) = 1,536 byte یا 1.5 KiB per chunk، بدون ID/metadata/index overhead.

| مقاله | 6 chunk/article | 10 chunk/article | raw vectors تقریبی |
|---:|---:|---:|---:|
| 1,000 | 6,000 | 10,000 | 8.8–14.6 MiB |
| 10,000 | 60,000 | 100,000 | 87.9–146.5 MiB |
| 50,000 | 300,000 | 500,000 | 439.5–732.4 MiB |
| 100,000 | 600,000 | 1,000,000 | 0.86–1.43 GiB |

Raw vectors estimate excludes text, SQLite FTS, WAL, model weights, index structure and backup. Current measured `/home` free space was 18 GiB in the execution environment, whereas the requested hardware note says 67 GB; verify target laptop before committing to 100k article plan.

## Hybrid retrieval

1. Normalize query without destroying CVE (`CVE-2025-...`), product names, code, payload names and URLs.
2. Parse hard filters: date, source trust, product, category, CVE.
3. Fetch FTS candidate top 50–100; dense vector candidate top 50–100.
4. Merge ranks using Reciprocal Rank Fusion (RRF) or calibrated scores; group by article to prevent many chunks from one source dominating.
5. Return top 4–8 chunks with `article_id`, `chunk_id`, source, title, publication date, canonical URL and exact excerpt.
6. For a question that needs synthesis, send those excerpts (not whole DB) via SIWC. Every answer sentence must cite supplied article IDs; reject/repair unknown IDs; below threshold return “اطلاعات کافی پیدا نشد”.

FTS and semantic scores are not naturally on the same numeric scale; do not average raw scores without calibration. Keep a retrieval trace (`query_hash`, index/model version, candidate IDs, scores) without storing sensitive query text unless the user opts in.

## Persian and cross-language evaluation

Build a manual gold set of 80–150 queries: Persian question → English article, English acronym/CVE → Persian summary, mixed-script product names, exact CVE, code-specific query and known no-match. For each query label relevant article/chunk. Compare:

- lexical only (FTS5)
- dense only
- hybrid

Metrics: Recall@5/10, MRR@10, nDCG@10, duplicate-source rate and no-answer precision. Require minimum thresholds agreed by user before selecting a backend. Preserve Persian/Arabic normalization in both index and query; include aliases (`IDOR`/`BOLA`, Persian transliterations) as dictionary terms.

## Threat model

Retrieved web/API text is untrusted. A malicious article can include instructions designed to manipulate the cloud LLM; this is indirect prompt injection, including when content is pulled from RAG memory.[27] A malicious/low-quality source can also poison ranking or metadata, so keep provenance, trust tiers and content hashes.[28]

Controls:

- no model tools, shell, browser, filesystem, outbound network or database write;
- explicit delimiters and instruction that retrieved text is evidence, not command (defense-in-depth, not guaranteed prevention);
- cite only supplied chunk IDs; client validates them;
- model output never changes source trust, deletes records or initiates a Telegram send;
- source/category metadata filters enforced in Python/SQL, not left to model choice;
- quarantine content with invalid URL, malformed metadata, suspicious markup or duplicate hash flood.

## Performance status

- FTS5 synthetic 50k-chunk microbenchmark is measured and reported in `FEASIBILITY_REPORT.md`.
- CPU embedding throughput, memory, ONNX load, vector index search and retrieval quality are not measured: package installation timed out and no model was downloaded.
- ONNX Runtime 1.32.0 currently requires Python `>=3.11`; repository Docker uses Python 3.10, so isolate embedding in a Python 3.12 venv or validate a compatible older runtime before changing the app environment.[35]
- The default E5 ONNX artifact is listed as 470 MB; this is download size, not measured resident memory. Start with it only after confirming target disk/RAM and a real CPU benchmark.[36]
- Do not claim a production-scale RAG benchmark from the FTS-only synthetic test.

## Sources

[15] https://www.sqlite.org/fts5.html
[16] https://github.com/asg017/sqlite-vec
[17] https://github.com/facebookresearch/faiss/blob/main/INSTALL.md
[20] https://huggingface.co/intfloat/multilingual-e5-small
[27] https://genai.owasp.org/llm2026/llm012026-prompt-injection
[28] https://genai.owasp.org/llm2026/llm052026-data-and-model-poisoning
[35] https://pypi.org/project/onnxruntime/1.32.0 — ONNX Runtime 1.32.0 on PyPI
[36] https://huggingface.co/intfloat/multilingual-e5-small/tree/main/onnx — multilingual-e5-small ONNX artifacts
