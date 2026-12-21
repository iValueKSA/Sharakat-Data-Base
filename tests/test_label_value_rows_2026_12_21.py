"""Label/value rows (2026-12-21): labels and values must never run together.

Owner report (signed-in «مراقبة النظام»): «الإصدارb8675e7», «الحالةتعمل», «مزامنة المصادر المستحقةالموعد القادم: غير محدد».
Rules checked here:
- no text node joins a label to its value (the label and the value are separate elements);
- every label/value row is laid out with a gap and a separator (the .sys-pair rule);
- labels use #AEB7C8 and values #F8FAFC; technical values stay monospace and dir="ltr".
"""
import re
from pathlib import Path

from app import system_monitor

ROOT = Path(__file__).resolve().parents[1]
MONITOR_JS = (ROOT / "app/static/system-monitor-page.js").read_text(encoding="utf-8")
OPS_JS = (ROOT / "app/static/operations-page.js").read_text(encoding="utf-8")
EXEC_JS = (ROOT / "app/static/executive-briefing.js").read_text(encoding="utf-8")
CSS = (ROOT / "app/static/ui-theme.css").read_text(encoding="utf-8")
SYSTEM_MONITOR_PY = (ROOT / "app/system_monitor.py").read_text(encoding="utf-8")


def css_rule(selector: str) -> str:
    match = re.search(r"(?m)^" + re.escape(selector) + r" \{([^}]*)\}", CSS)
    assert match, f"no CSS rule for {selector}"
    return match.group(1)


def test_monitor_never_joins_a_label_and_a_value_in_one_text_node():
    # The three strings that caused the report. Each label and its value now come from separate elements.
    for joined in ['"آخر فحص: "', '"الموعد القادم: "', '"آخر تشغيل: "', '"الإصدار" +', '+ " · " + row.name']:
        assert joined not in MONITOR_JS, f"label and value joined in one string: {joined}"
    assert not re.search(r'["\']\s*:\s*["\']\s*\+', MONITOR_JS), "a label ending in ':' is joined to a value"


def test_monitor_pair_helper_puts_label_and_value_in_separate_elements():
    helper = re.search(r"function pair\(label, value, options\) \{(.*?)\n  \}", MONITOR_JS, re.S)
    assert helper, "pair() helper missing"
    body = helper.group(1)
    assert 'el("span", "sys-pair-label", label)' in body
    assert "sys-pair-value" in body
    assert body.count("row.append(") == 2, "label and value must be appended as two children"


def test_every_monitor_row_uses_the_pair_helper():
    # Card rows, the strip's «آخر فحص», source rows, and security rows all go through pair().
    assert MONITOR_JS.count("pair(") >= 8
    assert 'pair("الحالة"' in MONITOR_JS and 'pair("آخر تشغيل"' in MONITOR_JS
    assert "row.success_label, row.success_value" in MONITOR_JS
    assert 'pair(row.at, row.text, { tag: "li", cls: "sys-pair-event" })' in MONITOR_JS


def test_scheduled_task_row_reads_name_dash_next_run():
    # «<task name> — الموعد القادم: …» as separate elements, the dash hidden from screen readers.
    assert 'el("span", "sys-task-name", item.label)' in MONITOR_JS
    assert 'dash.setAttribute("aria-hidden", "true")' in MONITOR_JS
    assert 'el("span", "sys-task-next-label", "الموعد القادم:")' in MONITOR_JS
    assert 'el("span", "sys-task-next-value", item.next_run)' in MONITOR_JS


def test_pair_row_has_a_gap_and_a_separator_rule():
    rule = css_rule(".sys-pair")
    gap = re.search(r"column-gap: (\d+)px", rule)
    assert gap and int(gap.group(1)) >= 10, "label and value need a visible gap"
    assert "border-bottom: 1px dotted" in rule, "rows need a thin separator"
    assert "justify-content: space-between" in rule


def test_pair_colours_follow_the_owner_palette():
    assert "color: #AEB7C8" in css_rule(".sys-pair-label")
    assert "color: #F8FAFC" in css_rule(".sys-pair-value")
    assert "color: #AEB7C8" in css_rule(".sys-task-sep") or "color: #AEB7C8" in css_rule(".sys-task-next-label")


def test_technical_values_are_monospace_and_ltr():
    assert 'ltr("b", "sys-pair-value sys-mono", value)' in MONITOR_JS
    assert "font-family: Consolas" in css_rule(".sys-mono") or "font-family" in css_rule(".sys-mono")
    assert ' ["الإصدار", version.commit, true]' in MONITOR_JS
    assert ' ["نسخة قاعدة البيانات", version.revision, true]' in MONITOR_JS


def test_source_success_row_is_a_label_and_a_value():
    # The server keeps success_text (existing tests), and adds the label and the value for the page.
    assert system_monitor.success_value(31, 35) == "89% (31 من 35)"
    assert f"نسبة النجاح {system_monitor.success_value(31, 35)}" == system_monitor.success_line(31, 35)
    assert system_monitor.success_value(0, 0) == "لا توجد محاولات خلال 30 يوماً"
    assert '"success_label": "نسبة النجاح"' in SYSTEM_MONITOR_PY
    assert '"success_value": success_value(' in SYSTEM_MONITOR_PY


def test_operations_oldest_row_has_a_separator_between_title_and_age():
    assert 'el("span", "ops-oldest-sep", "·")' in OPS_JS
    assert 'sep.setAttribute("aria-hidden", "true")' in OPS_JS
    assert "gap: 6px 12px" in css_rule(".ops-oldest-row")


def test_other_pages_never_join_a_label_to_a_value_in_one_string():
    # Executive briefing, operations and the strategy/role pages: no «label: » + value concatenation.
    for name, text in [("executive-briefing.js", EXEC_JS), ("operations-page.js", OPS_JS)]:
        assert not re.search(r'["\']\s*:\s*["\']\s*\+', text), f"{name} joins a label to a value"
        assert not re.search(r'\+\s*["\'][^"\']*:\s*["\']', text), f"{name} joins a value to a label"


def test_operations_stat_labels_use_the_label_colour():
    assert "color: #AEB7C8" in css_rule(".ops-stat span")
    assert "margin-top: 4px" in css_rule(".ops-stat span")


def test_strategy_remainder_line_splits_label_and_count():
    text = (ROOT / "app/static/strategy-houses.js").read_text(encoding="utf-8")
    assert "${label}: ${voInt(count)}" not in text, "strategy remainder line joins its label and count"
    assert 'stEl("span", "st-rem-label", label), stEl("b", "st-rem-value", voInt(count))' in text
