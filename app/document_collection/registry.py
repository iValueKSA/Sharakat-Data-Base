from __future__ import annotations

from dataclasses import asdict, dataclass

from .adapters.furas import FurasDocumentAdapter
from .adapters.kfu import KfuDocumentAdapter


@dataclass(frozen=True)
class SourceCapability:
    source_key: str
    status: str
    adapter: str | None
    capabilities: tuple[str, ...]
    note: str


FURAS = FurasDocumentAdapter()
_CAPABILITIES = {
    "discovery": True,
    "booklet": True,
    "draft_contract": True,
    "application_form": True,
    "additional_attachments": True,
    "purchase_requirement": True,
    "page_fallback": True,
    "gis_price_evidence": True,
    "lifecycle_evidence": True,
}


KFU = KfuDocumentAdapter()
_ADAPTERS = {"furas": FURAS, "kfu": KFU}
_NOTES = {
    "furas": "Official opportunity detail page; allowlisted existing records only.",
    "kfu": "Official KFU investment-notices page; identity is the exact notice panel; review only (no auto-publication).",
}


def adapter_for(source_key: str):
    return _ADAPTERS.get(source_key)


def ssl_context_for(source_key: str):
    """Strict source-scoped TLS context for adapters that need one (None: system default)."""
    adapter = adapter_for(source_key)
    key = getattr(adapter, "tls_source_key", None)
    if not key:
        return None
    from ..tls import create_source_ssl_context
    return create_source_ssl_context(key)


def capability_for(source_key: str) -> SourceCapability:
    adapter = adapter_for(source_key)
    if adapter is not None:
        capabilities = _CAPABILITIES if source_key == "furas" else adapter.capabilities
        return SourceCapability(source_key, "IMPLEMENTED", type(adapter).__name__,
                                tuple(k for k, enabled in capabilities.items() if enabled), _NOTES[source_key])
    return SourceCapability(source_key, "NOT_CONFIGURED", None, (),
                            "No document adapter is configured; no document results are synthesized.")


def capability_matrix(source_keys: list[str] | tuple[str, ...]) -> list[dict]:
    return [asdict(capability_for(key)) for key in sorted(set(source_keys))]

