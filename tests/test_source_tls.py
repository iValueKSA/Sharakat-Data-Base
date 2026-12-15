from urllib.parse import urlparse

import ssl

from app.adapters import MwanAdapter
from app.tls import _MWAN_INTERMEDIATE, create_source_ssl_context


def test_mwan_context_keeps_strict_tls_and_loads_only_pinned_source_issuer():
    context = create_source_ssl_context("mwan")
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert context.verify_flags & ssl.VERIFY_X509_PARTIAL_CHAIN
    # The pinned issuer itself must be a trust anchor of the MWAN context. Comparing certificate counts
    # failed on machines whose OS store already holds this DigiCert intermediate (53 > 53).
    pinned = ssl.PEM_cert_to_DER_cert(_MWAN_INTERMEDIATE.read_text(encoding="ascii"))
    assert pinned in context.get_ca_certs(binary_form=True)


def test_ahda_uses_the_same_pinned_digicert_intermediate_as_mwan():
    context = create_source_ssl_context("ahda")
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert context.verify_flags & ssl.VERIFY_X509_PARTIAL_CHAIN
    subjects = {dict(item[0] for item in cert["subject"]).get("commonName") for cert in context.get_ca_certs()}
    assert "DigiCert Global G2 TLS RSA SHA256 2020 CA1" in subjects


def test_non_mwan_sources_keep_the_default_strict_trust_configuration():
    context = create_source_ssl_context("ncp")
    default = ssl.create_default_context()
    assert context.verify_mode == default.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is default.check_hostname is True
    assert context.verify_flags == default.verify_flags
    assert len(context.get_ca_certs()) == len(default.get_ca_certs())


def test_mwan_configured_endpoints_remain_official_https_hosts():
    adapter = MwanAdapter()
    listing = urlparse(adapter.url)
    portal = urlparse(adapter.portal_url)
    assert (listing.scheme, listing.hostname, listing.path) == (
        "https", "mwan.gov.sa", "/en/investment-opportunities"
    )
    assert (portal.scheme, portal.hostname, portal.path) == (
        "https", "mwared.mwan.gov.sa", "/en/investor/opportunities/cards"
    )


def test_kfu_and_rcjy_trust_the_mozilla_root_bundle_with_strict_verification():
    import certifi
    for source_key in ("kfu", "rcjy-investment-opportunities", "zatca-elan"):
        context = create_source_ssl_context(source_key)
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname is True
        subjects = {dict(item[0] for item in cert["subject"]).get("commonName") for cert in context.get_ca_certs()}
        assert "GlobalSign Root R46" in subjects and "DigiCert TLS RSA4096 Root G5" in subjects
        assert len(context.get_ca_certs()) >= len(ssl.create_default_context(cafile=certifi.where()).get_ca_certs())
