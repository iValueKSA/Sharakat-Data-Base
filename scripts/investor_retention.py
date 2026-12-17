"""Investor retention: purge unverified accounts, anonymise inactive and deletion-requested accounts. Dry-run by default.

Rules (owner decision 2026-12-10, design section 2.4):
  PURGE      PENDING_VERIFICATION accounts older than 7 days, and PENDING_APPROVAL accounts not decided within 30 days:
             the account row is DELETED, and its own answers, sessions, email tokens and consent records go with it.
             Its pending-approval alert is resolved (reason "purged"). Nothing else is touched.
  ANONYMISE  ACTIVE accounts with no sign-in for 24 months (or never signed in and created 24 months ago), and
             accounts whose deletion grace period (30 days) has ended: name, mobile and organisation are cleared, the
             email is replaced by a non-routable placeholder, the password hash is removed, the status becomes DELETED,
             and answers, sessions and tokens are deleted. The row and its consent history stay, with no personal values.

Only investor tables are written, plus one anonymous audit line per erasure (INVESTOR_ERASED). Staff users, opportunities,
sources and every other audit row are never changed.
The dry-run prints counts and investor ids only (no names, emails or mobiles).

  python scripts/investor_retention.py            # dry-run (default)
  python scripts/investor_retention.py --apply    # performs the rules above
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import delete, select  # noqa: E402

from app.investors.settings import APPROVAL_PURGE_DAYS, INACTIVE_ANONYMISE_MONTHS, UNVERIFIED_PURGE_DAYS  # noqa: E402
from app.models import (AuditEvent, InvestorAccount, InvestorConsent, InvestorDeletionRequest,  # noqa: E402
                        InvestorEmailToken, InvestorProfileAnswer, InvestorSession)


def _aware(value):
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


PENDING_APPROVAL = "PENDING_APPROVAL"   # = app.investors.approval.STATUS_PENDING (not imported here: it loads the database layer)


def select_targets(db, now: datetime) -> dict:
    purge_before = now - timedelta(days=UNVERIFIED_PURGE_DAYS)
    approval_before = now - timedelta(days=APPROVAL_PURGE_DAYS)
    inactive_before = now - timedelta(days=30 * INACTIVE_ANONYMISE_MONTHS)
    purge, anonymise = [], []
    for account in db.scalars(select(InvestorAccount)).all():
        created = _aware(account.created_at)
        last = _aware(account.last_login_at) or created
        if account.status == "PENDING_VERIFICATION" and created and created < purge_before:
            purge.append(account.id)
        elif account.status == PENDING_APPROVAL and created and created < approval_before:
            purge.append(account.id)
        elif account.status == "DELETION_REQUESTED":
            request = db.scalar(select(InvestorDeletionRequest).where(InvestorDeletionRequest.investor_id == account.id,
                                                                      InvestorDeletionRequest.completed_at.is_(None)))
            if request is not None and _aware(request.due_at) <= now:
                anonymise.append(account.id)
        elif account.status == "ACTIVE" and last and last < inactive_before:
            anonymise.append(account.id)
    return {"purge": sorted(purge), "anonymise": sorted(anonymise)}


def _anonymise(db, account_id: int, now: datetime) -> None:
    account = db.get(InvestorAccount, account_id)
    account.display_name = "حساب محذوف"
    account.mobile = "0000000000"
    account.organization_name = None
    account.email = f"deleted-{account.id}@deleted.invalid"
    account.password_hash = "!deleted"
    account.status = "DELETED"
    account.is_active = False
    account.updated_at = now
    db.execute(delete(InvestorProfileAnswer).where(InvestorProfileAnswer.investor_id == account_id))
    db.execute(delete(InvestorSession).where(InvestorSession.investor_id == account_id))
    db.execute(delete(InvestorEmailToken).where(InvestorEmailToken.investor_id == account_id))
    for request in db.scalars(select(InvestorDeletionRequest).where(InvestorDeletionRequest.investor_id == account_id,
                                                                    InvestorDeletionRequest.completed_at.is_(None))).all():
        request.completed_at = now
    # One anonymous audit line: the event, the internal id and the time. No name, email, mobile or answers.
    db.add(AuditEvent(user_id=None, event_type="INVESTOR_ERASED", entity_type="investor_account", entity_id=str(account_id),
                      before_json={}, after_json={"erased": True}, request_metadata={"actor": "SYSTEM:investor_retention"},
                      created_at=now))


def run(*, apply: bool, session_factory=None, now: datetime | None = None) -> dict:
    from app.database import SessionLocal
    factory = session_factory or SessionLocal
    now = now or datetime.now(timezone.utc)
    with factory() as db:
        targets = select_targets(db, now)
        report = {"mode": "apply" if apply else "dry-run", "as_of": now.isoformat(),
                  "purge_accounts": len(targets["purge"]), "purge_ids": targets["purge"],
                  "anonymise_accounts": len(targets["anonymise"]), "anonymise_ids": targets["anonymise"],
                  "deleted_rows": "investor_accounts (purge) with cascade: answers, sessions, tokens, consents",
                  "anonymised_rows": "investor_accounts kept, personal fields cleared; answers, sessions, tokens deleted",
                  "applied": 0}
        if apply:
            for account_id in targets["anonymise"]:
                _anonymise(db, account_id, now)
            for account_id in targets["purge"]:
                # Children first, explicitly, so the result does not depend on the database enforcing ON DELETE CASCADE.
                for model in (InvestorProfileAnswer, InvestorSession, InvestorEmailToken, InvestorConsent):
                    db.execute(delete(model).where(model.investor_id == account_id))
                account = db.get(InvestorAccount, account_id)
                if account is not None:
                    if account.status == PENDING_APPROVAL:
                        from app.investors import approval  # lazy: only an apply run needs the database layer
                        approval.resolve_pending_alert(db, account_id, "purged", now=now)
                    db.delete(account)
            report["applied"] = len(targets["purge"]) + len(targets["anonymise"])
            db.commit()
        return report


def main_cli(argv=None) -> dict:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="report only (default)")
    mode.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    result = run(apply=args.apply)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return result


if __name__ == "__main__":
    main_cli()
