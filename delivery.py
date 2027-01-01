"""Transactional delivery queue for the feed database."""

import argparse
import hashlib
import os
import time
from datetime import datetime, timedelta

from sqlalchemy import func, select

from database import Delivery, get_session


class RejectedDelivery(ValueError):
    """A permanent validation failure that needs operator review."""


class UncertainDelivery(ValueError):
    """The remote send may have succeeded without returning a receipt."""


def enabled():
    return os.getenv("VIH_DELIVERY_OUTBOX") == "1"


def telegram_enabled():
    return enabled() or os.getenv("VIH_TELEGRAM_OUTBOX") == "1"


def enqueue(session, article, message, bot_number):
    """Use the same transaction that stores the collected record."""
    if article is not None:
        session.add(Delivery(destination="taprepo", payload=article))
    if message is not None:
        session.add(Delivery(destination="telegram", payload={"message": message, "bot_number": bot_number}))


def _source_hash(payload):
    source_url = payload["message"].rpartition("\n")[2]
    return hashlib.sha256(source_url.encode("utf-8")).hexdigest()


def drain(destination, deliver, *, limit=100, track_receipts=False, held_retry=None):
    """Drain in order in the serialized workflow; keep failures for the next run."""
    with get_session() as session:
        selection = select(Delivery).where(
            Delivery.destination == destination, Delivery.delivered_at.is_(None),
            Delivery.rejected_at.is_(None),
        )
        if held_retry:
            held_id, source_hash = held_retry
            selection = selection.where(Delivery.id == held_id)
        rows = session.scalars(selection.order_by(Delivery.id).limit(limit)).all()
        if held_retry and (
            len(rows) != 1
            or rows[0].last_error != "telegram_unconfirmed"
            or _source_hash(rows[0].payload) != source_hash
        ):
            raise SystemExit("Held Telegram delivery does not match the approved source")
        sent = 0
        for row in rows:
            now = datetime.utcnow()
            if track_receipts and row.last_error == "telegram_unconfirmed" and not held_retry:
                print(f"Skipping Telegram delivery {row.id} until its receipt is reconciled")
                continue
            if row.retry_at is not None and row.retry_at > now:
                break
            if track_receipts:
                row.last_error = "telegram_unconfirmed"
                session.commit()
            try:
                receipt = deliver(row.id, row.payload)
            except UncertainDelivery:
                print(f"::warning::Telegram delivery {row.id} requires receipt reconciliation")
                break
            except RejectedDelivery as exc:
                row.rejected_at = now
                row.last_error = type(exc).__name__
                session.commit()
                continue
            except (ValueError, OSError) as exc:
                row.attempts += 1
                row.last_error = type(exc).__name__
                row.retry_at = now + timedelta(minutes=min(2 ** min(row.attempts, 10), 720))
                session.commit()
                break
            row.delivered_at = datetime.utcnow()
            if track_receipts:
                row.payload = {**row.payload, "telegram_message_id": receipt}
            row.retry_at = None
            row.last_error = None
            session.commit()
            if track_receipts:
                print(f"Telegram acknowledged delivery {row.id}")
            sent += 1
        pending = session.scalars(select(Delivery).where(
            Delivery.destination == destination, Delivery.delivered_at.is_(None),
            Delivery.rejected_at.is_(None),
        ).order_by(Delivery.id).limit(1)).first()
        oldest = pending.created_at.isoformat(timespec="seconds") if pending else None
        counts = dict(session.execute(select(
            Delivery.rejected_at.is_not(None), func.count()
        ).where(
            Delivery.destination == destination, Delivery.delivered_at.is_(None),
        ).group_by(Delivery.rejected_at.is_not(None))).all())
        print(f"Outbox {destination}: sent={sent}, pending={counts.get(False, 0)}, "
              f"rejected={counts.get(True, 0)}, oldest_pending_utc={oldest}")
        return sent


def inspect_telegram_queue():
    from bot.telegram_bot import telegram_text_units, MAX_TELEGRAM_TEXT_UNITS

    with get_session() as session:
        rows = session.scalars(select(Delivery).where(
            Delivery.destination == "telegram",
        ).order_by(Delivery.id)).all()
        pending = [row for row in rows if row.delivered_at is None and row.rejected_at is None]
        delivered = [row for row in rows if row.delivered_at is not None]
        receipt_count = sum("telegram_message_id" in row.payload for row in delivered)
        rejected_count = len(rows) - len(pending) - len(delivered)
        prefix = "::notice::" if os.getenv("GITHUB_ACTIONS") == "true" else ""
        print(f"{prefix}Telegram ledger: delivered={len(delivered)}, receipts={receipt_count}, "
              f"pending={len(pending)}, rejected={rejected_count}")
        for row in pending:
            if row.last_error != "telegram_unconfirmed":
                continue
            source_hash = _source_hash(row.payload)
            print(f"{prefix}Telegram held delivery {row.id}: source_sha256={source_hash}")
        if pending:
            first = pending[0]
            units = telegram_text_units(first.payload["message"])
            print(f"{prefix}Telegram queue head: id={first.id}, attempts={first.attempts}, "
                  f"length={units}, oversized={units > MAX_TELEGRAM_TEXT_UNITS}")
        return len(pending), rejected_count


def main(argv=None):
    import requests

    from bot.telegram_bot import SecurityBot, TelegramDeliveryError
    from rag_core.contracts import Article, ChangeEvent
    from vih_rag.export_feed import _sync_endpoint

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--telegram-only", action="store_true")
    parser.add_argument("--inspect-telegram", action="store_true")
    parser.add_argument("--recover-telegram", action="store_true")
    parser.add_argument("--retry-held-id", type=int)
    parser.add_argument("--expected-source-sha256")
    args = parser.parse_args(argv)
    held_retry = None
    if args.retry_held_id is not None or args.expected_source_sha256 is not None:
        if not args.recover_telegram or not args.retry_held_id or not args.expected_source_sha256:
            parser.error("Held recovery requires --recover-telegram, an ID, and a source SHA-256")
        held_retry = (args.retry_held_id, args.expected_source_sha256)
    if args.inspect_telegram:
        inspect_telegram_queue()
        return
    bot = SecurityBot()
    next_send = 0.0

    def send_telegram(_sequence, payload):
        nonlocal next_send
        for attempt in range(4):
            time.sleep(max(0, next_send - time.monotonic()))
            spacing = 3.2
            try:
                receipt, chat_type = bot.send_message_with_receipt(
                    payload["message"], bot_number=payload["bot_number"]
                )
                if chat_type in ("private", "channel"):
                    spacing = 1.1
                return receipt
            except TelegramDeliveryError as exc:
                print(f"::warning::Telegram delivery {_sequence}: {exc}")
                if exc.uncertain:
                    raise UncertainDelivery from None
                if (
                    not args.recover_telegram
                    or exc.status != 429
                    or type(exc.retry_after) is not int
                    or not 0 < exc.retry_after <= 90
                    or attempt == 3
                ):
                    raise
                next_send = time.monotonic() + exc.retry_after + 1
            finally:
                next_send = max(next_send, time.monotonic() + spacing)

    def send_article(sequence, payload):
        article = Article.from_record(payload)
        event = ChangeEvent("vih", article.article_id, sequence, "upsert", article)
        response = requests.post(
            _sync_endpoint(os.environ["TAPREPO_BASE_URL"]),
            json={"events": [dict(source=event.source, article_id=event.article_id,
                                  sequence=event.sequence, operation=event.operation,
                                  article=article.as_record())]},
            headers={"X-VIH-Ingest-Token": os.environ["TAPREPO_VIH_INGEST_TOKEN"]},
            timeout=(5, 45), allow_redirects=False,
        )
        if response.status_code in (400, 413, 422):
            raise RejectedDelivery("TAPRepo rejected the record")
        if response.status_code != 200 or response.json().get("results") != ["applied"]:
            raise ValueError("TAPRepo has not acknowledged delivery")

    if args.recover_telegram:
        pending, rejected = inspect_telegram_queue()
        if pending > 257 or rejected:
            raise SystemExit("Telegram recovery snapshot requires review")
        if held_retry and pending != 1:
            raise SystemExit("Targeted recovery requires exactly one remaining delivery")
        drain("telegram", send_telegram, limit=257, track_receipts=True, held_retry=held_retry)
        if any(inspect_telegram_queue()):
            raise SystemExit("Telegram recovery did not empty the queue")
    elif args.telegram_only:
        drain("telegram", send_telegram, limit=30, track_receipts=True)
    else:
        drain("taprepo", send_article)
        drain("telegram", send_telegram, track_receipts=True)


if __name__ == "__main__":
    main()
