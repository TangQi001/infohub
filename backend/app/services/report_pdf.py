"""Daily report -> PDF.

WeasyPrint rather than a headless browser: the report is a document, not a page,
and paged media is the one thing WeasyPrint is better at -- running headers,
page numbers and page-break control come from the stylesheet instead of from
Chrome flags, and there is no browser process to supervise.

The import is deferred on purpose. WeasyPrint pulls in Pango and Cairo through
cffi, so a missing system library is an ImportError at module load, and at
module load that takes the whole API down over one optional button. Deferred, it
becomes a 503 on the download with a message saying what to install.
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from html import escape

logger = logging.getLogger(__name__)

WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


class PdfUnavailable(RuntimeError):
    pass


# Print-only styling. Deliberately not shared with the screen stylesheet: the
# reader is a dark-capable three-pane app and this is black text on A4, and the
# two have almost no decisions in common.
STYLESHEET = """
@page {
  size: A4;
  margin: 18mm 16mm 20mm 16mm;
  @bottom-center {
    content: counter(page) " / " counter(pages);
    font-size: 8.5pt;
    color: #999;
  }
}
/* The cover page carries the title, so it must not also carry a page number. */
@page :first { @bottom-center { content: ""; } }

body {
  font-family: "Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC",
               "WenQuanYi Zen Hei", "DejaVu Sans", sans-serif;
  font-size: 10.5pt;
  line-height: 1.7;
  color: #1a1a1a;
}
h1 { font-size: 22pt; line-height: 1.3; margin: 0 0 6mm; letter-spacing: -0.01em; }
h2 {
  font-size: 13pt;
  margin: 9mm 0 3mm;
  padding-bottom: 1.5mm;
  border-bottom: 0.6pt solid #d8d8d8;
  /* A category heading alone at the foot of a page is the classic paged-media
     failure; keep it with what it introduces. */
  break-after: avoid;
}
h3 { font-size: 11pt; margin: 5mm 0 1mm; break-after: avoid; }

.masthead { color: #c0392b; font-size: 9pt; letter-spacing: 0.18em; text-transform: uppercase; }
.dateline { color: #777; font-size: 9.5pt; margin-bottom: 10mm; }
.headline { font-size: 13pt; line-height: 1.55; color: #000; margin: 0 0 5mm; }

.overview {
  background: #f6f6f4;
  border-left: 2.5pt solid #c0392b;
  padding: 4mm 5mm;
  margin: 0 0 8mm;
  break-inside: avoid;
}
.label {
  font-size: 8pt; letter-spacing: 0.16em; text-transform: uppercase;
  color: #999; margin: 0 0 2mm;
}
ol.outline { margin: 0 0 8mm; padding-left: 6mm; }
ol.outline li { margin-bottom: 1.5mm; }
ol.outline .hint { color: #777; font-size: 9.5pt; }

.section-summary { color: #444; margin: 0 0 4mm; }
.item { margin: 0 0 4mm; break-inside: avoid; }
.item .title { font-weight: 600; }
.item .meta { color: #888; font-size: 9pt; }
.item .note { color: #333; margin-top: 0.8mm; }
.item a { color: #1a1a1a; text-decoration: none; }

ul.watchlist { margin: 0; padding-left: 6mm; }
ul.watchlist li { margin-bottom: 1.5mm; }
.empty { color: #999; }
"""


def _fmt_date(day: date) -> str:
    return f"{day.year} 年 {day.month} 月 {day.day} 日 · {WEEKDAYS[day.weekday()]}"


def build_html(payload: dict, *, generated_at: datetime | None = None, model: str | None = None) -> str:
    """The report as a standalone printable document."""
    try:
        day = date.fromisoformat(str(payload.get("date")))
        dateline = _fmt_date(day)
    except (TypeError, ValueError):
        dateline = str(payload.get("date") or "")

    parts: list[str] = [
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>",
        f"<title>InfoHub 日报 {escape(str(payload.get('date') or ''))}</title>",
        f"<style>{STYLESHEET}</style></head><body>",
        "<p class='masthead'>InfoHub 日报</p>",
        f"<h1>{escape(str(payload.get('headline') or '每日信息汇总'))}</h1>",
        f"<p class='dateline'>{escape(dateline)}</p>",
    ]

    overview = str(payload.get("overview") or "").strip()
    if overview:
        parts.append(
            "<div class='overview'><p class='label'>今日概览</p>"
            f"<div>{escape(overview)}</div></div>"
        )

    outline = payload.get("outline") or []
    if outline:
        parts.append("<p class='label'>大纲</p><ol class='outline'>")
        for row in outline:
            title = escape(str(row.get("title") or ""))
            hint = str(row.get("hint") or "").strip()
            hint_html = f" <span class='hint'>— {escape(hint)}</span>" if hint else ""
            parts.append(f"<li>{title}{hint_html}</li>")
        parts.append("</ol>")

    for section in payload.get("sections") or []:
        parts.append(f"<h2>{escape(str(section.get('category') or ''))}</h2>")
        summary = str(section.get("summary") or "").strip()
        if summary:
            parts.append(f"<p class='section-summary'>{escape(summary)}</p>")
        for item in section.get("items") or []:
            title = escape(str(item.get("title") or ""))
            url = item.get("url")
            title_html = f"<a href='{escape(str(url))}'>{title}</a>" if url else title
            parts.append("<div class='item'>")
            parts.append(f"<div class='title'>{title_html}</div>")
            source = str(item.get("source") or "").strip()
            if source:
                parts.append(f"<div class='meta'>{escape(source)}</div>")
            note = str(item.get("note") or "").strip()
            if note:
                parts.append(f"<div class='note'>{escape(note)}</div>")
            parts.append("</div>")

    watchlist = payload.get("watchlist") or []
    if watchlist:
        parts.append("<h2>值得继续跟</h2><ul class='watchlist'>")
        parts.extend(f"<li>{escape(str(w))}</li>" for w in watchlist)
        parts.append("</ul>")

    stamp = (generated_at or datetime.now()).strftime("%Y-%m-%d %H:%M")
    footer = f"由 InfoHub 于 {stamp} 生成"
    if model:
        footer += f" · 模型 {model}"
    parts.append(f"<p class='dateline' style='margin-top:10mm'>{escape(footer)}</p>")

    parts.append("</body></html>")
    return "".join(parts)


def render(payload: dict, *, generated_at: datetime | None = None, model: str | None = None) -> bytes:
    try:
        from weasyprint import HTML  # noqa: PLC0415 - see module docstring
    except (ImportError, OSError) as exc:
        raise PdfUnavailable(
            f"服务器缺少 PDF 渲染依赖（WeasyPrint 及 pango/cairo）：{exc}"
        ) from exc

    html = build_html(payload, generated_at=generated_at, model=model)
    return HTML(string=html).write_pdf()
