"""Transactional delivery queue for the feed database."""

import argparse
import os
from datetime import datetime, timedelta

from sqlalchemy import func, select

from database import Delivery, get_session


class RejectedDelivery(ValueError):
    """A permanent validation failure that needs operator review."""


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


def drain(destination, deliver, *, limit=100):
    """Drain in order in the serialized workflow; keep failures for the next run."""
    with get_session() as session:
        rows = session.scalars(select(Delivery).where(
            Delivery.destination == destination, Delivery.delivered_at.is_(None),
            Delivery.rejected_at.is_(None),
        ).order_by(Delivery.id).limit(limit)).all()
        sent = 0
        for row in rows:
            now = datetime.utcnow()
            if row.retry_at is not None and row.retry_at > now:
                break
            try:
                deliver(row.id, row.payload)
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
            row.delivered_at = now
            row.retry_at = None
            row.last_error = None
            session.commit()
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


def main(argv=None):
    import requests

    from bot.telegram_bot import SecurityBot
    from rag_core.contracts import Article, ChangeEvent
    from vih_rag.export_feed import _sync_endpoint

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--telegram-only", action="store_true")
    args = parser.parse_args(argv)
    bot = SecurityBot()

    def send_telegram(_sequence, payload):
        if not bot.send_message(payload["message"], bot_number=payload["bot_number"]):
            raise ValueError("Telegram has not acknowledged delivery")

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

    if args.telegram_only:
        drain("telegram", send_telegram, limit=30)
    else:
        drain("taprepo", send_article)
        drain("telegram", send_telegram)


if __name__ == "__main__":
    main()
