"""Record the booklet price and its currency on published Furas booklet documents (owner decision, 2026-12-08).

Furas states the booklet price in RFPPRICE without a unit; the owner confirmed the unit is SAR, and the source
policy that holds that decision is app/booklet_price.py (`currency_for`). The published document rows carry the
price as a stored field, and every one of them is empty, so the amount never reaches the API, the UI or the
exports from that row.

Selection is by CONDITION, never by id: an APPROVED booklet document of a Furas source record whose Master has a
stated Furas Investment price (class PAID or FREE, i.e. RFPPRICE present), and whose booklet_price_amount is still
NULL. A Master with no stated price ("غير محدد") is never written: an absent field is not a free booklet.

Each change writes one AuditEvent (BOOKLET_PRICE_RECORDED). Dry-run by default, idempotent, refuses while any sync
job is RUNNING or RETRYING.

  python scripts/backfill_booklet_price_currency.py            # dry-run (default)
  python scripts/backfill_booklet_price_currency.py --apply
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app.booklet_price import FREE, PAID, UNKNOWN, currency_for, price_by_master  # noqa: E402
from app.models import AuditEvent, OpportunityDocument, Source, SyncJob  # noqa: E402

RULE_VERSION = "booklet-price-currency-2026-12-08"
ACTOR = "SYSTEM:backfill_booklet_price_currency"
BLOCKING_SYNC_STATES = ("RUNNING", "RETRYING")
FURAS = "furas"


class SyncRunning(RuntimeError):
    pass


def ensure_no_sync_running(db) -> None:
    running = db.scalars(select(SyncJob.id).where(SyncJob.job_state.in_(BLOCKING_SYNC_STATES))).all()
    if running:
        raise SyncRunning(f"Refused: {len(running)} sync job(s) RUNNING/RETRYING (ids {sorted(running)}).")


def classify(db) -> dict:
    """The documents to write, plus the price class of every APPROVED booklet (for the report)."""
    furas_id = db.scalar(select(Source.id).where(Source.source_key == FURAS))
    documents = db.scalars(select(OpportunityDocument).where(
        OpportunityDocument.publication_status == "APPROVED").order_by(OpportunityDocument.id)).all()
    prices = price_by_master(db, [d.opportunity_id for d in documents]) if documents else {}
    plan, classes = [], Counter()
    for document in documents:
        price = prices.get(document.opportunity_id) or {}
        price_class = price.get("class", UNKNOWN)
        classes[price_class] += 1
        if document.source_id != furas_id or price_class not in (PAID, FREE):
            continue
        amount = Decimal("0") if price_class == FREE else price.get("amount")
        if amount is None or document.booklet_price_amount is not None:
            continue                                            # idempotent: already recorded
        plan.append({"document_id": document.id, "master_id": document.opportunity_id,
                     "amount": float(amount), "currency": currency_for(FURAS), "price_class": price_class})
    return {"plan": plan, "classes": dict(classes), "approved_documents": len(documents)}


def apply_plan(db, plan: list[dict], now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    written = 0
    for item in plan:
        document = db.get(OpportunityDocument, item["document_id"])
        if document is None or document.booklet_price_amount is not None:
            continue
        document.booklet_price_amount = item["amount"]
        document.currency = item["currency"]
        document.updated_at = now
        db.add(AuditEvent(user_id=None, event_type="BOOKLET_PRICE_RECORDED", entity_type="opportunity_document",
                          entity_id=str(document.id),
                          before_json={"booklet_price_amount": None, "currency": None},
                          after_json={"booklet_price_amount": item["amount"], "currency": item["currency"]},
                          request_metadata={"actor": ACTOR, "actor_role": "system", "decision_kind": "OWNER_DECISION",
                                            "rule_version": RULE_VERSION, "rule": "furas_booklet_price_sar_v1",
                                            "price_class": item["price_class"], "master_id": item["master_id"]},
                          created_at=now))
        written += 1
    db.flush()
    return written


def run(*, apply: bool, session_factory=None) -> dict:
    from app.database import SessionLocal
    factory = session_factory or SessionLocal
    with factory() as db:
        ensure_no_sync_running(db)
        found = classify(db)
        plan = found["plan"]
        result = {"mode": "apply" if apply else "dry-run", "rule_version": RULE_VERSION,
                  "approved_documents": found["approved_documents"], "price_classes": found["classes"],
                  "selected": len(plan), "items": plan}
        if apply and plan:
            ensure_no_sync_running(db)
            result["applied"] = apply_plan(db, plan)
            db.commit()
        else:
            db.rollback()
            result["applied"] = 0
    return result


def main_cli(argv=None) -> dict:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="plan only (default)")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--output", help="also write the full result as JSON to this path")
    args = parser.parse_args(argv)
    try:
        result = run(apply=args.apply)
    except SyncRunning as exc:
        raise SystemExit(str(exc))
    print(f"mode={result['mode']} approved_documents={result['approved_documents']} "
          f"price_classes={result['price_classes']} selected={result['selected']} applied={result['applied']}")
    for item in result["items"][:10]:
        print(f"  document={item['document_id']} master={item['master_id']} "
              f"{item['price_class']} {item['amount']} {item['currency']}")
    if args.output:
        Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return result


if __name__ == "__main__":
    main_cli()
