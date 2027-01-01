# Dependency audit

آخرین بررسی محلی در ۱ ژانویهٔ ۲۰۲۷ با Python 3.10 و `pip-audit` روی
`requirements-lock.txt` انجام شد:

- نتیجه: **No known vulnerabilities found** برای dependencyهای PyPI موجود در lockfile.
- `shared-rag-core` با commit ثابت Git نصب می‌شود و چون روی PyPI نیست، توسط
  `pip-audit` قابل بررسی نیست؛ باید با تست‌های repository خودش و بازبینی commit
  کنترل شود.
- زنجیرهٔ بلااستفادهٔ `python-telegram-bot` حذف شد؛ VIH مستقیماً از
  `requests` برای Telegram API استفاده می‌کند.
- هشدار Dependabot/GitHub ممکن است alertهای تاریخی یا manifestهای جداگانه را
  شامل شود و باید در صفحهٔ Security مخزن با نسخه/manifest دقیق triage شود؛
  ارتقای اجباری بدون بررسی سازگاری انجام نمی‌شود.

برای تکرار:

```bash
pip-audit -r requirements-lock.txt --progress-spinner off
python -m pip install --requirement requirements-lock.txt
python -m pip check
```
