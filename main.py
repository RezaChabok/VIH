import datetime
import json
import os
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from bot.telegram_bot import SecurityBot
from feed_control import FeedBudgetExceeded, FeedRunBudget
from feed_quota import DailyQuota, ProviderBudget, SourceLimited
from scrapers.medium_scraper import MediumScraper
from scrapers.twitter_scraper import TwitterScraper


@dataclass(frozen=True)
class FeedRunSummary:
    status: str
    requests_used: int
    keywords_completed: int
    total_keywords: int
    failures: tuple[str, ...]
    next_keyword_index: int
    reason: str | None = None
    run_id: str = ""
    started_at_utc: str = ""
    finished_at_utc: str = ""

    def as_dict(self):
        return asdict(self)


def run_feed(
    bot,
    twitter,
    medium,
    keywords,
    *,
    start_index=0,
    sleep_fn=None,
    budget: FeedRunBudget | None = None,
    quota: DailyQuota | None = None,
):
    """Run the feed within its request/time budget and classify its outcome."""
    sleep_fn = time.sleep if sleep_fn is None else sleep_fn
    budget = budget or FeedRunBudget()
    keywords = list(keywords)
    if not keywords:
        return FeedRunSummary("complete", budget.requests_used, 0, 0, (), 0)

    start_index = start_index % len(keywords)
    order = list(range(start_index, len(keywords))) + list(range(start_index))
    failures = []
    completed = {"Twitter": set(), "Medium": set()}
    successful_operations = 0
    stop_reason = None
    stopped_index = None

    limited = {}
    cursors = quota.state["cursors"] if quota else {}
    for position, index in enumerate(order):
        try:
            budget.check_time()
        except FeedBudgetExceeded as exc:
            stop_reason = exc.reason
            stopped_index = index
            failures.append(f"budget:{exc.reason}")
            break

        for source_name, source_method in (
            ("Twitter", twitter.process),
            ("Medium", medium.fetch_and_process),
        ):
            if source_name in limited:
                continue
            source_index = cursors.get(source_name, start_index) % len(keywords)
            keyword = keywords[source_index]
            before = budget.requests_used
            try:
                outcome = source_method(keyword, bot)
            except SourceLimited as exc:
                limited[source_name] = exc.reason
                # A Medium search may spend the last slot on article details.
                # Repeating that search forever would starve later keywords.
                if exc.reason == "daily_limit" and budget.requests_used > before:
                    cursors[source_name] = (source_index + 1) % len(keywords)
                continue
            except FeedBudgetExceeded as exc:
                stop_reason = exc.reason
                stopped_index = index
                failures.append(f"budget:{exc.reason}")
                break
            except Exception as exc:  # noqa: BLE001 - any scraper exception must affect run status
                outcome = False
                failure = f"{source_name}:{type(exc).__name__}"
                if failure not in failures:
                    failures.append(failure)
            else:
                if outcome is False:
                    failure = f"{source_name}:reported_failure"
                    if failure not in failures:
                        failures.append(failure)
                else:
                    successful_operations += 1
                    completed[source_name].add(source_index)

            cursors[source_name] = (source_index + 1) % len(keywords)

            try:
                budget.check_time()
            except FeedBudgetExceeded as exc:
                stop_reason = exc.reason
                stopped_index = index
                failures.append(f"budget:{exc.reason}")
                break

        if stop_reason or len(limited) == 2:
            break

        if position < len(order) - 1:
            try:
                budget.sleep(1, sleep_fn)
                budget.sleep(2, sleep_fn)
            except FeedBudgetExceeded as exc:
                stop_reason = exc.reason
                stopped_index = order[position + 1]
                failures.append(f"budget:{exc.reason}")
                break

    completed_indices = completed["Twitter"] & completed["Medium"]
    all_complete = len(completed_indices) == len(keywords) and not failures
    status = "complete" if all_complete else "partial" if successful_operations else "failed"
    if all_complete:
        next_keyword_index = 0
    elif stopped_index is not None:
        next_keyword_index = stopped_index
    else:
        next_keyword_index = next(
            (index for index in order if index not in completed_indices), start_index
        )
    reason = None if all_complete else stop_reason or ("source_failures" if failures else "incomplete")
    if quota:
        quota.save()
    if limited:
        print("::notice::Feed limits " + json.dumps(limited, sort_keys=True))
        if not failures:
            status = "limited"
            reason = "provider_limit"
    return FeedRunSummary(
        status=status,
        requests_used=budget.requests_used,
        keywords_completed=len(completed_indices),
        total_keywords=len(keywords),
        failures=tuple(failures),
        next_keyword_index=next_keyword_index,
        reason=reason,
    )


def _read_feed_state(path: Path) -> int:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        index = state.get("next_keyword_index", 0) if isinstance(state, dict) else 0
        return index if isinstance(index, int) and not isinstance(index, bool) and index >= 0 else 0
    except (OSError, ValueError, json.JSONDecodeError):
        return 0


def _write_feed_state(path: Path, summary: FeedRunSummary) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(summary.as_dict(), sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)


def _write_github_output(summary: FeedRunSummary) -> None:
    output_path = os.environ.get("GITHUB_OUTPUT")
    if not output_path:
        return
    with Path(output_path).open("a", encoding="utf-8") as handle:
        handle.write(f"status={summary.status}\n")
        handle.write(f"requests_used={summary.requests_used}\n")
        handle.write(f"keywords_completed={summary.keywords_completed}\n")
        handle.write(f"next_keyword_index={summary.next_keyword_index}\n")
        if summary.run_id:
            handle.write(f"run_id={summary.run_id}\n")


def _write_run_audit(state_path: Path, summary: FeedRunSummary) -> None:
    """Append a redacted, bounded JSONL record for hosted-run diagnosis."""
    audit_path = Path(
        os.environ.get("VIH_RUN_AUDIT_PATH", state_path.with_name(".vih-run-audit.jsonl"))
    )
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    with audit_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(summary.as_dict(), ensure_ascii=False, sort_keys=True) + "\n")
    try:
        lines = audit_path.read_text(encoding="utf-8").splitlines()
        if len(lines) > 100:
            temporary = audit_path.with_name(audit_path.name + ".tmp")
            temporary.write_text("\n".join(lines[-100:]) + "\n", encoding="utf-8")
            os.replace(temporary, audit_path)
    except OSError:
        # Audit retention must not turn a successful feed into a failed run.
        return


def main():
    run_id = uuid.uuid4().hex
    started_at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    bot = SecurityBot()
    budget = FeedRunBudget()
    state_path = Path(os.environ.get("FEED_STATE_PATH", ".vih-feed-state.json"))
    quota = DailyQuota.current(state_path.with_name(".vih-quota.json"))
    twitter = TwitterScraper(request_budget=ProviderBudget(budget, quota, "Twitter", 1000))
    medium = MediumScraper(request_budget=ProviderBudget(budget, quota, "Medium", 150))

    keywords = [
    'web penetration testing',
    'injection',
    'Cross Site Scripting',
    'SQL Injection',
    'Cross Site Request Forgery',
    'Denial of Service',
    'Buffer Overflow',
    'zero day',
    'web security standards',
    'web security controls',
    'web security awareness',
    'web security training',
    'web security compliance',
    'OWASP',
    'تست نفوذ وب',
    'اینجکشن',
    'اینجکشن SQL',
    'CSRF',
    'رایت اپ',
    'باگ',
    'SQLi',
    'bug',
    'Mass Assignment',
    'cache deception',
    'Subdomain Discovery',
    'Asset discovery',
    'Service discovery',
    'DNS brute force',
    'Reverse whois',
    'Reverse lookup',
    'Host Header Fuzzing',
    'ASN discovery',
    'behind CDN',
    'XSS',
    'http smuggling',
    'writeup',
    'write_up',
    'Wordpress vulnerability',
    'django vulnerability',
    'waf bypass',
    'payload',
    'bunty',
    'information disclosure',
    'Broken Access Control',
    'Insecure Design',
    'Security Misconfiguration',
    'XXE',
    'XML External Entities',
    'Insecure Deserialization',
    'open redirect',
    'CORS Misconfiguration',
    'Cache Poisoning',
    'IDOR',
    'SSTI',
    'RCE',
    'Command injection',
    'server side template injection',
    'remote code execution',
    'verb tampering',
    'Virtual Host Discovery',
    'Resource discovery',
    'CIDR Discovery',
    'hunt methodology',
    'CVE',
    'Improper Token Generation', 
    'Insecure Email Verification', 
    'Weak Password Reset Mechanisms',
    'Insecure Magic Links',
    'Weak Passwords',
    'DOM XSS',
    'Reflected XSS',
    'PII leakage',
    'Insecure Direct Object Refence'
]

    summary = run_feed(
        bot,
        twitter,
        medium,
        keywords,
        start_index=_read_feed_state(state_path),
        budget=budget,
        quota=quota,
    )
    summary = FeedRunSummary(
        **{
            **summary.as_dict(),
            "run_id": run_id,
            "started_at_utc": started_at,
            "finished_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        }
    )
    _write_feed_state(state_path, summary)
    _write_run_audit(state_path, summary)
    _write_github_output(summary)
    print(json.dumps(summary.as_dict(), ensure_ascii=False, sort_keys=True))

    if summary.status == "limited":
        return 0
    if summary.status == "complete":
        completed_at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")  # noqa: UP017 - Python 3.10 support
        bot.send_message(f"Daily security feed completed at {completed_at}")
        bot.send_message(f"Daily security feed completed at {completed_at}", 2)
        return 0
    return 2 if summary.status == "partial" else 1

if __name__ == "__main__":
    from database import migrate_database

    migrate_database()
    raise SystemExit(main())
