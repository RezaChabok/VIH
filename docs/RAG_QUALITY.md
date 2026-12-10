# Synthetic Persian/English FTS5 smoke evaluation

Date: 2026-12-08. This is a deterministic offline sanity check, not a representative retrieval benchmark.

## Setup

The test ingests six hand-written synthetic articles into a temporary `compact` SQLite FTS5 sidecar. It runs seven queries and checks whether the expected article appears in the top three results:

| Query | Expected article | Coverage |
| --- | --- | --- |
| `authentication bypass` | `eval-auth-en` | English exact-term retrieval |
| `دور زدن احراز هویت` | `eval-auth-fa` | Persian exact-term retrieval |
| `دور زدن احراز هويت` | `eval-auth-fa` | Arabic yeh variant normalized at query time |
| `SQL injection database` | `eval-sqli-en` | English exact-term retrieval |
| `تزریق SQL پایگاه داده` | `eval-sqli-fa` | Persian/mixed-script exact-term retrieval |
| `server-side request forgery internal` | `eval-ssrf-en` | English exact-term retrieval |
| `جعل درخواست سمت سرور سرویس داخلی` | `eval-ssrf-fa` | Persian exact-term retrieval |

Observed result: 7/7 expected articles were present in the top three (Recall@3 = 1.0) on this synthetic fixture. The test is `tests/test_rag_retrieval_quality.py::SyntheticRetrievalQualityTests.test_persian_and_english_lexical_queries_hit_expected_articles_at_three`.

Run it offline with:

```bash
python -m unittest tests.test_rag_retrieval_quality -v
```

## Interpretation and limitations

This confirms that the current exact-term FTS5 path and its Arabic-yeh/Persian-yeh normalization work on these constructed examples. It does not measure real user-query quality, relevance ranking over a production corpus, Persian-to-English semantic matching, synonyms/transliteration, no-answer precision, latency on Raspberry Pi/old hardware, or generated-answer quality. The query set is small and synthetic; it is not evidence that embeddings are unnecessary for broader semantic retrieval.

Do not add embeddings or hybrid ranking based on this smoke result alone. First build a user-reviewed gold set from realistic Persian and English queries with labeled relevant articles/chunks, then measure Recall@5/10, MRR@10, nDCG@10, and no-answer precision. Add a vector/hybrid backend only if FTS5 misses agreed thresholds on that set; retain FTS5 as a baseline and fallback.
