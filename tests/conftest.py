import pytest


@pytest.fixture(autouse=True)
def no_document_retry_delay(monkeypatch):
    """Official-source retry delays (404 and identity) are real-time waits; tests run without them."""
    monkeypatch.setenv("SHARAKAT_DOCUMENT_NOT_FOUND_RETRY_DELAY_SECONDS", "0")
    monkeypatch.setenv("SHARAKAT_DOCUMENT_IDENTITY_RETRY_DELAY_SECONDS", "0")
