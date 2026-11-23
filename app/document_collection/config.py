"""Fail-closed feature switches for the document collection subsystem."""
from __future__ import annotations

import os
from dataclasses import dataclass


def _enabled(name: str) -> bool:
    return os.getenv(name, "false").strip().casefold() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class CollectionFeatureFlags:
    engine: bool
    manual_collection: bool
    scheduled_collection: bool
    candidate_staging: bool
    automatic_approval: bool
    automatic_publication: bool

    @classmethod
    def from_environment(cls) -> "CollectionFeatureFlags":
        return cls(
            engine=_enabled("DOCUMENT_COLLECTION_ENGINE_ENABLED"),
            manual_collection=_enabled("DOCUMENT_COLLECTION_MANUAL_ENABLED"),
            scheduled_collection=_enabled("DOCUMENT_COLLECTION_SCHEDULED_ENABLED"),
            candidate_staging=_enabled("DOCUMENT_COLLECTION_STAGING_ENABLED"),
            automatic_approval=_enabled("DOCUMENT_COLLECTION_AUTO_APPROVAL_ENABLED"),
            automatic_publication=_enabled("DOCUMENT_COLLECTION_AUTO_PUBLICATION_ENABLED"),
        )

    def manual_tasks_allowed(self) -> bool:
        return self.engine and self.manual_collection and self.candidate_staging


def feature_flags() -> CollectionFeatureFlags:
    return CollectionFeatureFlags.from_environment()


# Hard ceiling regardless of configuration; a run can never publish more than this.
AUTO_PUBLISH_ABSOLUTE_MAX_PER_RUN = 200


@dataclass(frozen=True)
class AutoPublishPolicy:
    """Strict-gated automatic publication. Default: OFF, empty allowlist, cap 0."""
    enabled: bool
    sources: frozenset[str]
    max_per_run: int

    @classmethod
    def from_environment(cls) -> "AutoPublishPolicy":
        sources = frozenset(item.strip().casefold() for item in os.getenv("DOCUMENT_AUTO_PUBLISH_SOURCES", "").split(",")
                            if item.strip())
        raw_cap = os.getenv("DOCUMENT_AUTO_PUBLISH_MAX_PER_RUN", "").strip()
        try:
            cap = int(raw_cap) if raw_cap else 0
        except ValueError:
            cap = 0
        return cls(enabled=_enabled("DOCUMENT_AUTO_PUBLISH_ENABLED"), sources=sources,
                   max_per_run=max(0, min(cap, AUTO_PUBLISH_ABSOLUTE_MAX_PER_RUN)))

    def source_allowed(self, source_key: str) -> bool:
        return (source_key or "").casefold() in self.sources


def auto_publish_policy() -> AutoPublishPolicy:
    """Read on every decision so flipping the flag off stops publication immediately."""
    return AutoPublishPolicy.from_environment()


def refresh_schedule_enabled() -> bool:
    """Beat entry for document refresh exists only when explicitly enabled (default OFF)."""
    return _enabled("DOCUMENT_REFRESH_SCHEDULE_ENABLED")
