"""Display-only rules for asset types. Stored data is never changed here.

- The source value "أخرى" (the platform's own "other" asset type) is not a chart row of its own. In the
  charts it is merged into the grouped row "أنواع أخرى", which is always the last row.
- Spelling: "الاراضي" is shown as "الأراضي".
Used by the executive summary (API and PDF), the Excel appendix and, through /api/dashboard, the overview chart.
"""
from __future__ import annotations

from collections import Counter

OTHER_SOURCE_LABEL = "أخرى"
GROUP_LABEL = "أنواع أخرى"
TOP_NAMED = 4
SPELLING = {"الاراضي": "الأراضي"}


def display_asset_label(label: str) -> str:
    return SPELLING.get(label, label)


def asset_chart_rows(pairs, top: int = TOP_NAMED):
    """pairs: (label, count) from the stored labels. Returns (named rows, grouped count).

    Named rows: the largest named types, merged by display label, ties by name. The grouped count is every
    other named type plus the source value "أخرى". The grouped row is shown last by the caller whatever its size.
    """
    counts: Counter = Counter()
    for label, count in pairs:
        counts[display_asset_label(label)] += int(count)
    named = sorted(((label, count) for label, count in counts.items() if label != OTHER_SOURCE_LABEL),
                   key=lambda item: (-item[1], item[0]))
    shown, rest = named[:top], named[top:]
    grouped = sum(count for _label, count in rest) + counts.get(OTHER_SOURCE_LABEL, 0)
    return [{"name": label, "count": count} for label, count in shown], grouped
