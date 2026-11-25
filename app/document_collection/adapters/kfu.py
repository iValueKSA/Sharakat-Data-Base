"""King Faisal University (KFU) investment notices: document discovery.

KFU publishes every investment notice as one accordion panel on a single official
listing page; there is no per-notice URL and no official notice identifier. The KFU
source adapter (app.adapters.KfuAdapter) derives each notice's provider ID from the
listing URL and the notice's normalized title. This adapter re-derives that identity
on the freshly fetched official page with the SAME helpers, and corroborates the
exact SourceOpportunity only when exactly one top-level panel carries it.

Documents are the PDF/Office links inside that one panel. A link that appears in more
than one notice panel has no single owner and is never opportunity-scoped. Label
hints never set the booklet/contract category on their own: the engine's composite
check (panel-scoped link, real PDF, first-page phrase) does. Nothing from this source
is published automatically (auto_publication_allowed = False): every candidate goes
to review.
"""
from __future__ import annotations

import hashlib
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import unquote, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from ...adapters import KfuAdapter
from ...normalization import normalize_arabic
from ..access import SAME_OPPORTUNITY_ROUTE, VERIFIED_PRICE_EVIDENCE
from ..contracts import DocumentObservation, IdentityNotCorroborated, PageCapture, SourceOpportunityContext

LISTING_URL = KfuAdapter.url
_NOTICE_FILTER = re.compile(r"(?:\d{4}/\d{1,2}/\d{1,2}|كراسة|تأجير|مزايدة|فرصة استثمارية|منافسة)", re.I)
_BOOKLET_HINT = re.compile(r"كراسة|الشروط\s*و\s*المواصفات|booklet|terms.?and.?conditions", re.I)
_CONTRACT_HINT = re.compile(r"مسودة\s*العقد|نموذج\s*العقد|مشروع\s*العقد|صيغة\s*العقد|draft.?contract|contract.?template", re.I)
_GUIDE_HINT = re.compile(r"رحلة\s*المستثمر|دليل\s*المستثمر|investor.?(?:guide|journey)", re.I)
_PURCHASE = re.compile(r"شراء\s+الكراسة|بيع\s+الكراسة|قيمة\s+الكراسة|سعر\s+الكراسة")
_PRICE_LABEL = re.compile(r"(?:قيمة|سعر|ثمن)\s+الكراسة")
# Other money terms that must never be read as the booklet price.
_OTHER_MONEY = re.compile(r"ضمان|تأمين|الإيجار|إيجار|الأجرة|قيمة\s+العقد|الاستثمار|رسوم|غرامة|العطاء|العربون", re.I)
_AMOUNT = re.compile(r"(?<![\d.])(\d[\d,٬]*(?:\.\d{1,2})?)(?![\d])")
_EXPLICIT_SAR = re.compile(r"(?<!\w)(SAR|ر\.س|ريال\s+سعودي)(?!\w)", re.I)
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def _text(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def _canonical(url: str | None) -> str | None:
    """Comparable form of a URL: no fragment, unquoted path, lower-case host."""
    if not url:
        return None
    parts = urlsplit(url)
    return urlunsplit((parts.scheme.lower(), (parts.hostname or "").lower(), unquote(parts.path), parts.query, ""))


def notice_identity(title: str) -> str:
    """Provider ID exactly as app.adapters.KfuAdapter derives it."""
    return "kfu-announcement:" + hashlib.sha256((LISTING_URL + "\n" + normalize_arabic(title)).encode()).hexdigest()[:24]


def _decimal(value: str) -> Decimal | None:
    try:
        result = Decimal(value.translate(_ARABIC_DIGITS).replace(",", "").replace("٬", ""))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() and result >= 0 else None


def booklet_price(panel_text: str) -> tuple[Decimal | None, Decimal | None, str | None, dict]:
    """(raw_amount, verified_amount, verified_currency, evidence) from the notice panel only.

    The amount must follow a booklet-price label ("قيمة الكراسة" / "سعر الكراسة") with no
    other money term (bid security, rent, contract value, fees...) in between. The
    currency counts only when it is explicit (SAR, ر.س, ريال سعودي) right after the amount;
    a bare "ريال" leaves the currency unverified, so no price is verified.
    """
    label = _PRICE_LABEL.search(panel_text)
    if not label:
        return None, None, None, {"raw_amount": None, "verification": "NO_BOOKLET_PRICE_LABEL"}
    window = panel_text[label.end():label.end() + 60]
    amount_match = _AMOUNT.search(window)
    if not amount_match:
        return None, None, None, {"raw_amount": None, "verification": "LABEL_WITHOUT_AMOUNT",
                                  "page_label": label.group(0)}
    between = window[:amount_match.start()]
    if _OTHER_MONEY.search(between):
        return None, None, None, {"raw_amount": None, "verification": "AMOUNT_BELONGS_TO_ANOTHER_TERM",
                                  "page_label": label.group(0)}
    amount = _decimal(amount_match.group(1))
    evidence = {"raw_field": "PAGE_BOOKLET_PRICE_LABEL", "raw_amount": str(amount) if amount is not None else None,
                "page_label": label.group(0), "page_excerpt": panel_text[label.start():label.end() + 60]}
    if amount is None:
        return None, None, None, {**evidence, "verification": "INVALID_AMOUNT"}
    after = window[amount_match.end():amount_match.end() + 20]
    currency_match = _EXPLICIT_SAR.match(after.lstrip())
    if not currency_match:
        return amount, None, None, {**evidence, "verification": "CURRENCY_NOT_EXPLICIT",
                                    "currency_evidence": _text(after)[:20] or None}
    return amount, amount, "SAR", {**evidence, "verification": VERIFIED_PRICE_EVIDENCE,
                                   "match_method": "KFU_NOTICE_PANEL_BOOKLET_PRICE_LABEL",
                                   "currency_evidence": currency_match.group(1)}


class KfuDocumentAdapter:
    """Parser for the official KFU investment-notices page, scoped to one notice panel."""
    source_key = "kfu"
    parser_version = "kfu-docs-1.0.0"
    capabilities = {
        "booklet": True, "draft_contract": True, "application_form": False,
        "additional_attachments": True, "purchase_requirement": True,
        "page_fallback": True, "gis_price_evidence": False, "lifecycle_evidence": False,
    }
    allowed_hosts = ("www.kfu.edu.sa",)
    tls_source_key = "kfu"                 # strict TLS with the Mozilla roots (app.tls)
    identity_from_page_body = True         # no per-notice route: identity is the notice panel
    auto_publication_allowed = False       # review only, whatever the environment policy says

    @staticmethod
    def official_page_url(source_url: str | None, raw_data: dict) -> str | None:
        """The official listing page (without fragment), only when the record points at it."""
        for candidate in (source_url, (raw_data or {}).get("source_listing_url")):
            if candidate and _canonical(candidate) == _canonical(LISTING_URL):
                return LISTING_URL
        return None

    @staticmethod
    def _notices(soup) -> list[tuple[object, str, str]]:
        """(panel, title, text) for every top-level notice panel, filtered like the source adapter."""
        notices = []
        for panel in KfuAdapter._top_level_notice_panels(soup):
            block = _text(panel.get_text(" ", strip=True))
            if 25 <= len(block) <= 9000 and _NOTICE_FILTER.search(block):
                title = KfuAdapter._notice_title(block)
                if title:
                    notices.append((panel, title, block))
        return notices

    @staticmethod
    def _hint(label: str, href: str) -> tuple[str | None, str, str]:
        """(category_hint, document_category, document_type) from a label/filename hint."""
        combined = f"{label} {unquote(href)}"
        if _CONTRACT_HINT.search(combined):
            return "DRAFT_CONTRACT", "UNKNOWN_DOCUMENT_TYPE", "UNKNOWN_DOCUMENT_TYPE"
        if _BOOKLET_HINT.search(combined):
            return "TERMS_AND_CONDITIONS_BOOKLET", "UNKNOWN_DOCUMENT_TYPE", "UNKNOWN_DOCUMENT_TYPE"
        if _GUIDE_HINT.search(combined):
            return None, "INVESTMENT_BROCHURE", "INVESTMENT_GUIDE"
        return None, "GENERAL_ATTACHMENT", "OTHER_OFFICIAL_ATTACHMENT"

    def route_scope(self, final_url: str, context: SourceOpportunityContext, observation: DocumentObservation) -> str:
        """Same-opportunity scope: the link sits in exactly this notice's panel and nowhere else,
        and the verified file is that same URL (no redirect elsewhere)."""
        evidence = observation.evidence or {}
        if (evidence.get("notice_panel_scoped") is True and not evidence.get("shared_across_notices")
                and evidence.get("notice_id") == context.provider_opportunity_id
                and _canonical(final_url) == _canonical(observation.document_url)):
            return SAME_OPPORTUNITY_ROUTE
        return "UNSCOPED"

    def discover(self, context: SourceOpportunityContext, page: PageCapture) -> list[DocumentObservation]:
        if context.source_key != self.source_key:
            raise ValueError("KFU adapter cannot process a different source namespace")
        if context.master_opportunity_id is None or context.master_merged:
            raise ValueError("Document association requires an existing non-merged Master")
        if _canonical(page.final_url) != _canonical(LISTING_URL):
            raise IdentityNotCorroborated("Not the official KFU investment-notices page")
        soup = BeautifulSoup(page.body, "html.parser")
        notices = self._notices(soup)
        ids: dict[str, list] = {}
        for panel, title, block in notices:
            ids.setdefault(notice_identity(title), []).append((panel, title, block))
        matches = ids.get(context.provider_opportunity_id, [])
        if len(matches) != 1:
            # Absent, or a title collision without an official identifier: never guess.
            raise IdentityNotCorroborated("Exactly one notice panel must carry the provider ID "
                                          f"(found {len(matches)})")
        panel, title, panel_text = matches[0]

        # Document URLs present in more than one notice panel have no single owner.
        owners: dict[str, set] = {}
        for other_panel, _t, _b in notices:
            for anchor in other_panel.select("a[href]"):
                reference = KfuAdapter._document_reference(anchor, LISTING_URL)
                if reference:
                    owners.setdefault(_canonical(reference["url"]), set()).add(id(other_panel))

        page_hash = hashlib.sha256(page.body).hexdigest()
        purchase_observed = bool(_PURCHASE.search(panel_text))
        participation = "PURCHASE_REQUIRED_FOR_PARTICIPATION" if purchase_observed else "UNKNOWN"
        raw_amount, verified_amount, verified_currency, price_evidence = booklet_price(panel_text)
        page_type_evidence = []
        if re.search(r"كراسة\s+(?:الشروط|المواصفات)", panel_text):
            page_type_evidence.append("PAGE_SECTION:كراسة الشروط والمواصفات")
        if _PRICE_LABEL.search(panel_text):
            page_type_evidence.append("PAGE_LABEL:قيمة الكراسة")
        provenance = {"source_key": self.source_key, "provider_opportunity_id": context.provider_opportunity_id,
                      "official_opportunity_page": LISTING_URL, "notice_title": title[:200],
                      "association_method": "TOP_LEVEL_ACCORDION_PANEL_CONTAINMENT",
                      "parser_version": self.parser_version}
        common = {"page_sha256": page_hash, "notice_id": context.provider_opportunity_id,
                  "page_excerpt": panel_text[:700], "page_type_evidence": page_type_evidence,
                  "purchase_action_observed": purchase_observed, "purchase_action_url": None,
                  "purchase_channel": "IN_PERSON_PROCUREMENT_OFFICE" if purchase_observed else None,
                  "price": price_evidence, "source_raw_status": context.raw_status}

        observations: list[DocumentObservation] = []
        seen: set[str] = set()
        for anchor in panel.select("a[href]"):
            reference = KfuAdapter._document_reference(anchor, LISTING_URL)
            if not reference:
                continue                                   # application forms, mail links, navigation
            url = reference["url"]
            key = _canonical(url)
            if key in seen:
                continue
            seen.add(key)
            label = _text(anchor.get_text(" ", strip=True)) or unquote(url.rsplit("/", 1)[-1])
            hint, category, doc_type = self._hint(label, url)
            shared = len(owners.get(key, ())) > 1
            is_booklet_hint = hint == "TERMS_AND_CONDITIONS_BOOKLET"
            observations.append(DocumentObservation(
                source_document_id=hashlib.sha256(key.encode("utf-8")).hexdigest(),
                original_title=label[:500], document_type=doc_type, document_category=category,
                document_scope="SOURCE" if shared else "OPPORTUNITY", document_url=url,
                access_status="UNKNOWN", rights_status="UNVERIFIED", participation_requirement=participation,
                raw_amount=raw_amount if is_booklet_hint else None,
                verified_amount=verified_amount if is_booklet_hint else None,
                verified_currency=verified_currency if is_booklet_hint else None,
                evidence={**common, "category_hint": hint, "category_hint_source": "LINK_LABEL_OR_FILENAME" if hint else None,
                          "booklet_type_evidence": [], "contract_type_evidence": [],
                          "notice_panel_scoped": True, "shared_across_notices": shared,
                          "route_scoped": not shared},
                provenance={**provenance, "source_document_href": url},
                missing_evidence=["DOCUMENT_ACCESS_NOT_VERIFIED"] + (["DOCUMENT_SHARED_ACROSS_NOTICES"] if shared else []),
                identity_verified=True, verification_status="IDENTITY_VERIFIED"))

        # The notice names a booklet but links none: the official page is the only route.
        if page_type_evidence and not any(o.evidence.get("category_hint") == "TERMS_AND_CONDITIONS_BOOKLET"
                                          for o in observations):
            observations.append(DocumentObservation(
                source_document_id="kfu-booklet:" + context.provider_opportunity_id,
                original_title="كراسة الشروط والمواصفات", document_type="TERMS_AND_SPECIFICATIONS_BOOKLET",
                document_category="TERMS_AND_CONDITIONS_BOOKLET", document_scope="OPPORTUNITY", document_url=None,
                access_status="PUBLIC_SOURCE_PAGE", rights_status="SOURCE_PAGE_LINK_ONLY",
                participation_requirement=participation, authentication_required=False,
                link_verification_status="VERIFIED_SOURCE_PAGE",
                raw_amount=raw_amount, verified_amount=verified_amount, verified_currency=verified_currency,
                evidence={**common, "booklet_section_observed": True, "booklet_type_evidence": list(page_type_evidence)},
                provenance={**provenance, "page_fallback": True},
                missing_evidence=["DIRECT_DOWNLOAD_UNAVAILABLE_OR_NOT_LINKED"],
                identity_verified=True, verification_status="ACCESS_VERIFIED"))
        return observations
