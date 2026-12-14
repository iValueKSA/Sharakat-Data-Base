"""Feature flag, outbox, size-tier thresholds and retention periods for investor accounts."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

ENV_FLAG = "INVESTOR_REGISTRATION_ENABLED"
ENV_ACTIVATION = "INVESTOR_ACCOUNT_ACTIVATION"
ACTIVATION_MODES = ("email", "admin_approval", "email_and_approval")
DEFAULT_ACTIVATION = "email"
ENV_OUTBOX = "INVESTOR_OUTBOX_DIR"
SETTING_TIERS = "investor_size_thresholds"
SETTING_RADIUS = "investor_location_radius_km"

# Owner decision, 2026-12-10: defaults taken from the data audit (docs/proposals/investor-registration-design-20261210.md).
DEFAULT_TIERS = {
    "investment": {"small_below": 1000, "large_from": 20000},    # صغيرة < 1,000 م² ; متوسطة ; كبيرة ≥ 20,000 م²
    "rental": {"small_max": 400, "large_above": 1500},          # صغيرة ≤ 400 م² ; متوسطة ; كبيرة > 1,500 م²
}

VERIFY_HOURS = 24
SESSION_HOURS = 8
UNVERIFIED_PURGE_DAYS = 7
APPROVAL_PURGE_DAYS = 30   # PENDING_APPROVAL accounts not decided within this many days are purged (dry-run first)
INACTIVE_ANONYMISE_MONTHS = 24
DELETION_GRACE_DAYS = 30
FORM_MIN_SECONDS = 3
FORM_MAX_SECONDS = 2 * 3600
REGISTER_LIMIT_PER_HOUR = 5
VERIFY_LIMIT_PER_HOUR = 20
MIN_CELL = 5  # admin demand dashboard: cells with fewer investors are masked (re-identification guard)


def registration_enabled() -> bool:
    """Default OFF. Live stays OFF until SMTP is configured (owner decision)."""
    return os.getenv(ENV_FLAG, "false").strip().lower() in ("1", "true", "yes", "on")


def activation_mode() -> str:
    """How new accounts are activated: email (default), admin_approval, or email_and_approval.

    An unknown value falls back to the default (email), which is the stricter of the modes that need no admin.
    """
    value = os.getenv(ENV_ACTIVATION, DEFAULT_ACTIVATION).strip().lower()
    return value if value in ACTIVATION_MODES else DEFAULT_ACTIVATION


def environment() -> str:
    return os.getenv("ENVIRONMENT", os.getenv("ENV", "development")).lower()


def is_protected_environment() -> bool:
    return environment() in ("production", "staging")


def outbox_dir() -> Path:
    """DEV verification mail: written to a local folder instead of SMTP. Refused in production and staging."""
    if is_protected_environment():
        raise RuntimeError("the investor outbox is not available in production or staging")
    folder = Path(os.getenv(ENV_OUTBOX) or Path(tempfile.gettempdir()) / "sharakat-investor-outbox")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def tier_thresholds(db=None) -> dict:
    """Thresholds from SystemSetting (admin-editable), falling back to the audited defaults."""
    if db is None:
        return json.loads(json.dumps(DEFAULT_TIERS))
    from sqlalchemy import select
    from ..models import SystemSetting
    row = db.scalar(select(SystemSetting).where(SystemSetting.key == SETTING_TIERS))
    if row is None:
        return json.loads(json.dumps(DEFAULT_TIERS))
    try:
        stored = json.loads(row.value)
        merged = json.loads(json.dumps(DEFAULT_TIERS))
        for kind in merged:
            merged[kind].update({k: v for k, v in stored.get(kind, {}).items() if k in merged[kind]})
        return merged
    except (ValueError, AttributeError):
        return json.loads(json.dumps(DEFAULT_TIERS))


def validate_thresholds(value: dict) -> dict:
    """Refuse nonsense: positive numbers, and small < large in each kind."""
    clean = json.loads(json.dumps(DEFAULT_TIERS))
    for kind, keys in (("investment", ("small_below", "large_from")), ("rental", ("small_max", "large_above"))):
        for key in keys:
            number = (value.get(kind) or {}).get(key, clean[kind][key])
            if isinstance(number, bool) or not isinstance(number, (int, float)) or number <= 0:
                raise ValueError(f"{kind}.{key} must be a positive number")
            clean[kind][key] = number
        if clean[kind][keys[0]] >= clean[kind][keys[1]]:
            raise ValueError(f"{kind}: the small threshold must be below the large threshold")
    return clean


def location_radius_km(db=None) -> float:
    """Admin-editable distance for location matching; the default is in towns.DEFAULT_RADIUS_KM."""
    from .towns import DEFAULT_RADIUS_KM, validate_radius
    if db is None:
        return DEFAULT_RADIUS_KM
    from sqlalchemy import select
    from ..models import SystemSetting
    row = db.scalar(select(SystemSetting).where(SystemSetting.key == SETTING_RADIUS))
    if row is None:
        return DEFAULT_RADIUS_KM
    try:
        return validate_radius(json.loads(row.value))
    except (ValueError, TypeError):
        return DEFAULT_RADIUS_KM
