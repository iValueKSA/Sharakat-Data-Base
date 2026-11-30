"""Single-file executive dashboard: one self-contained HTML document.

Inline CSS and JavaScript, the data snapshot as JSON, and the logo as an inline <svg>. No external
requests: no http(s) URLs, no fonts, no images from other origins. The font is not embedded: the
Ahda Text files have no license note in the repository, so the page uses the platform stack with
system fallbacks (see the font note in the report).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent / "static"


def logo_fragment() -> str:
    svg = (STATIC / "brand" / "ahda-logo-inverse.svg").read_text(encoding="utf-8")
    svg = re.sub(r'\s+xmlns="[^"]*"', "", svg, count=1)   # an HTML <svg> needs no namespace declaration
    return svg.replace("<svg ", '<svg class="ex-logo" role="img" aria-label="هيئة تطوير الأحساء" ', 1)


def build_html(rows, *, as_of: str, last_update: str) -> str:
    payload = json.dumps({"rows": rows, "as_of": as_of, "last_update": last_update}, ensure_ascii=False)
    payload = payload.replace("</", "<\\/")                # keep the data from closing the script element
    css = (STATIC / "executive.css").read_text(encoding="utf-8")
    js = (STATIC / "executive.js").read_text(encoding="utf-8")
    logo = logo_fragment()
    return f"""<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>لوحة الفرص الاستثمارية – محافظة الأحساء</title>
<style>
html, body {{ margin: 0; height: 100%; overflow: hidden; background: #F6F3EC; }}
{css}
</style>
</head>
<body>
<div id="executiveRoot" class="ex-root"></div>
<script>window.AHDA_EXEC_DATA = {payload};</script>
<script>
{js}
</script>
<script>
(function () {{
  var logo = {json.dumps(logo, ensure_ascii=False)};
  AHDAExecutive.mount(document.getElementById("executiveRoot"), {{ mode: "embedded", data: window.AHDA_EXEC_DATA, logoHtml: logo }});
}})();
</script>
</body>
</html>
"""
