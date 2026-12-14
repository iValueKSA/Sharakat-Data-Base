"""Record classes that are not opportunities. A news or press article about a project is not a tender, a call or an
investment offer, so it never becomes an opportunity and never counts toward any total.

Rule (2026-12): an NCP record whose page is a MediaCenter news article (en or ar) is NEWS_ARTICLE.
"""
from __future__ import annotations

import re

NEWS_ARTICLE = "NEWS_ARTICLE"
_NEWS_PAGE = re.compile(r"/mediacenter/news/", re.IGNORECASE)


def classify_record(source_key: str | None, url: str | None) -> str | None:
    if source_key == "ncp" and url and _NEWS_PAGE.search(url):
        return NEWS_ARTICLE
    return None
