#!/usr/bin/env python3
"""
Dual-Backend Dark-Mode PDF Compiler (WeasyPrint HTML/CSS + ReportLab).

Compiles structured Markdown or rich HTML/CSS into OLED dark-mode A4 study
vault PDFs with automatic link stamping via `core/link_stamper.py` and atomic
safe-writes. Gracefully falls back from WeasyPrint to ReportLab when system
Pango/Cairo libraries are unavailable (e.g., minimal Termux environments).
"""

from __future__ import annotations

import html as html_lib
import os
import re
import tempfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

import markdown
from bs4 import BeautifulSoup, NavigableString, Tag
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    HRFlowable,
    Image,
    PageBreak,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from core.config import load_config
from core.link_stamper import stamp_pdf

CFG = load_config()

_WEASYPRINT_MOD: Any | None = None
_WEASYPRINT_CHECKED = False


def _load_weasyprint() -> Any | None:
    global _WEASYPRINT_MOD, _WEASYPRINT_CHECKED
    if not _WEASYPRINT_CHECKED:
        _WEASYPRINT_CHECKED = True
        try:
            import weasyprint  # type: ignore[import-not-found]

            _WEASYPRINT_MOD = weasyprint
        except (ImportError, OSError):
            _WEASYPRINT_MOD = None
    return _WEASYPRINT_MOD


def weasyprint_available() -> bool:
    """Return True if WeasyPrint and its native Pango/Cairo libraries can load."""
    return _load_weasyprint() is not None


def _classify_callout(text: str) -> str:
    upper = text.upper()
    if any(k in upper for k in ("CRITICAL TRAP", "CRITICAL WARNING", "EXAM TRAP", "[TRAP]", "WRONG RUBRIC")):
        return "trap"
    if any(k in upper for k in ("MODEL RUBRIC", "FULL MARKS", "VERIFIED", "RIGHT RUBRIC", "CORRECT")):
        return "rubric"
    return "note"


def _build_weasyprint_css(subtitle: str, extra_css: str = "") -> str:
    safe_sub = subtitle.replace("\\", "\\\\").replace('"', '\\"')
    return f"""
@page {{
  size: A4;
  margin: 18mm 18mm 22mm 18mm;
  background-color: #000000;
  @bottom-left {{
    content: "{safe_sub}";
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    font-size: 8.5pt;
    color: #85858b;
    border-top: 0.75pt solid #222226;
    padding-top: 6pt;
    vertical-align: top;
  }}
  @bottom-right {{
    content: "Page " counter(page) " of " counter(pages);
    font-family: ui-monospace, "SF Mono", Menlo, Consolas, monospace;
    font-size: 8.5pt;
    color: #85858b;
    border-top: 0.75pt solid #222226;
    padding-top: 6pt;
    vertical-align: top;
  }}
}}

@page cta_page {{
  @bottom-left {{ content: none; border-top: none; }}
  @bottom-right {{ content: none; border-top: none; }}
}}

html, body {{
  margin: 0;
  padding: 0;
  background-color: #000000;
  color: #ededed;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  font-size: 11pt;
  line-height: 1.6;
}}

h1 {{
  color: #00FF88;
  font-size: 21pt;
  font-weight: 600;
  line-height: 1.25;
  text-align: center;
  margin: 4pt 0 14pt 0;
  letter-spacing: -0.02em;
}}

h2 {{
  color: #00E5FF;
  font-size: 14.5pt;
  font-weight: 600;
  line-height: 1.3;
  margin: 18pt 0 8pt 0;
  padding-bottom: 4pt;
  border-bottom: 1pt solid #00E5FF;
  page-break-after: avoid;
}}

h3 {{
  color: #ededed;
  font-size: 12pt;
  font-weight: 600;
  margin: 14pt 0 6pt 0;
  page-break-after: avoid;
}}

p {{
  margin: 0 0 10pt 0;
  color: #e0e0e4;
}}

ul, ol {{
  margin: 0 0 12pt 0;
  padding-left: 18pt;
  color: #e0e0e4;
}}

li {{
  margin-bottom: 5pt;
}}

strong {{
  color: #ffffff;
  font-weight: 600;
}}

code {{
  font-family: ui-monospace, "SF Mono", Menlo, Consolas, monospace;
  font-size: 9.5pt;
  background: #141418;
  color: #38bdf8;
  padding: 1pt 4pt;
  border-radius: 3pt;
  border: 0.5pt solid #26262c;
}}

pre {{
  background: #0e0e12;
  border: 0.75pt solid #26262c;
  border-radius: 6pt;
  padding: 10pt 12pt;
  margin: 10pt 0 12pt 0;
  white-space: pre-wrap;
  overflow-wrap: break-word;
  page-break-inside: avoid;
}}

pre code {{
  background: transparent;
  border: none;
  padding: 0;
  color: #ededed;
  font-size: 9pt;
  line-height: 1.5;
}}

blockquote {{
  margin: 10pt 0 12pt 0;
  padding: 10pt 12pt;
  border-radius: 6pt;
  background: #1a060b;
  border: 1.25pt solid #e5484d;
  color: #ffffff;
  page-break-inside: avoid;
}}

blockquote.callout-rubric {{
  background: #071911;
  border-color: #4cc38a;
}}

blockquote.callout-note {{
  background: #08151d;
  border-color: #00E5FF;
}}

blockquote p:last-child {{
  margin-bottom: 0;
}}

table {{
  width: 100%;
  border-collapse: collapse;
  margin: 10pt 0 14pt 0;
  font-size: 9.5pt;
  page-break-inside: avoid;
}}

th {{
  background: #15151a;
  color: #00E5FF;
  text-align: left;
  font-weight: 600;
  padding: 7pt 8pt;
  border: 0.75pt solid #2a2a32;
}}

td {{
  padding: 6.5pt 8pt;
  border: 0.75pt solid #24242b;
  color: #e0e0e4;
  vertical-align: top;
}}

tr:nth-child(even) td {{
  background: #0b0b0f;
}}

figure {{
  margin: 12pt 0;
  padding: 8pt;
  background: #0e0e10;
  border: 0.75pt solid #26262c;
  border-radius: 6pt;
  text-align: center;
  page-break-inside: avoid;
}}

figure img, img {{
  max-width: 100%;
  max-height: 95mm;
  height: auto;
  border-radius: 4pt;
}}

figcaption {{
  margin-top: 5pt;
  font-size: 8.5pt;
  color: #a1a1a6;
}}

.rubric-compare {{
  display: flex;
  gap: 10pt;
  margin: 10pt 0 14pt 0;
  page-break-inside: avoid;
}}

.rubric-compare > div {{
  flex: 1;
  padding: 10pt;
  border-radius: 6pt;
  font-size: 9.5pt;
}}

.rubric-wrong {{
  background: #1a060b;
  border: 1pt solid #e5484d;
}}

.rubric-right {{
  background: #071911;
  border: 1pt solid #4cc38a;
}}

.cta-page {{
  page: cta_page;
  page-break-before: always;
  padding-top: 56mm;
}}

.cta-card {{
  background: #121214;
  border: 1pt solid #26262a;
  border-radius: 10pt;
  padding: 26pt 24pt;
  text-align: center;
}}

.cta-title {{
  color: #00E5FF;
  font-size: 19pt;
  font-weight: 600;
  margin: 0 0 12pt 0;
}}

.cta-tagline {{
  color: #e0e0e4;
  font-size: 11.5pt;
  margin: 0 0 18pt 0;
}}

.cta-links a {{
  display: block;
  text-decoration: none;
  font-weight: 600;
  font-size: 11.5pt;
  margin: 8pt 0;
}}

.cta-links a.yt {{ color: #00FF88; }}
.cta-links a.tg {{ color: #00E5FF; }}

{extra_css}
"""


def render_vault_html(
    md_text: str,
    *,
    config_path: str | os.PathLike[str] | None = None,
    include_cta: bool = True,
    custom_css: str = "",
) -> str:
    """Convert Markdown into styled dark-mode OLED HTML ready for WeasyPrint."""
    cfg = load_config(config_path) if config_path is not None else CFG
    body_html = markdown.markdown(
        md_text,
        extensions=["tables", "fenced_code", "sane_lists", "nl2br"],
    )
    soup = BeautifulSoup(body_html, "html.parser")

    for bq in soup.find_all("blockquote"):
        kind = _classify_callout(bq.get_text(" ", strip=True))
        existing = list(bq.get("class") or [])
        existing.append(f"callout-{kind}")
        bq["class"] = existing

    brand = cfg.get("brand", {})
    links = cfg.get("links", {})
    cta_block = ""
    if include_cta:
        b_name = html_lib.escape(str(brand.get("name", "OpenEdu")))
        b_tag = html_lib.escape(str(brand.get("tagline", "")))
        yt_url = html_lib.escape(str(links.get("youtube", "")))
        tg_url = html_lib.escape(str(links.get("telegram", "")))
        cta_block = f"""
<section class="cta-page">
  <div class="cta-card">
    <div class="cta-title">{b_name} Vault</div>
    <p class="cta-tagline">{b_tag}</p>
    <div class="cta-links">
      <a class="yt" href="{yt_url}">Watch Lectures on YouTube</a>
      <a class="tg" href="{tg_url}">Join Community Telegram</a>
    </div>
  </div>
</section>
"""

    css = _build_weasyprint_css(str(brand.get("subtitle", "Open Education Initiative")), custom_css)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<style>{css}</style>
</head>
<body>
{str(soup)}
{cta_block}
</body>
</html>
"""


def _compile_with_weasyprint(
    html_text: str,
    output_path: Path,
    *,
    base_dir: Path | None = None,
) -> None:
    wp = _load_weasyprint()
    if wp is None:
        raise RuntimeError(
            "WeasyPrint is unavailable (missing python package or system Pango/Cairo libraries)."
        )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".openedu_wp_", suffix=".pdf", dir=str(output_path.parent))
    os.close(fd)
    try:
        base_url = str(base_dir.resolve()) if base_dir is not None else os.getcwd()
        wp.HTML(string=html_text, base_url=base_url).write_pdf(tmp_name)
        os.replace(tmp_name, output_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _inline_html_to_rl(elem: Tag) -> str:
    """Convert basic inline HTML tags to safe ReportLab Paragraph XML."""
    parts: list[str] = []
    for child in elem.children:
        if isinstance(child, NavigableString):
            parts.append(xml_escape(str(child)))
        elif isinstance(child, Tag):
            name = child.name.lower()
            inner = _inline_html_to_rl(child)
            if name in ("strong", "b"):
                parts.append(f"<b>{inner}</b>")
            elif name in ("em", "i"):
                parts.append(f"<i>{inner}</i>")
            elif name == "code":
                parts.append(f"<font name='Courier' color='#38BDF8'>{inner}</font>")
            elif name == "a" and child.get("href"):
                href = xml_escape(str(child["href"]))
                parts.append(f"<a href='{href}'><font color='#00E5FF'>{inner}</font></a>")
            elif name == "br":
                parts.append("<br/>")
            else:
                parts.append(inner)
    return "".join(parts)


def _compile_with_reportlab(
    md_text: str,
    output_path: Path,
    *,
    cfg: dict[str, Any],
    base_dir: Path | None = None,
    include_cta: bool = True,
) -> None:
    PAGE_W, PAGE_H = A4
    MARGIN = 54.0
    USABLE_W = PAGE_W - (MARGIN * 2)
    subtitle = str(cfg.get("brand", {}).get("subtitle", "Open Education Initiative"))

    class NumberedCanvas(canvas.Canvas):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._saved_page_states: list[dict[str, Any]] = []
            self.draw_black_bg()

        def draw_black_bg(self) -> None:
            self.saveState()
            self.setFillColor(HexColor("#000000"))
            self.rect(0, 0, PAGE_W, PAGE_H, fill=1, stroke=0)
            self.restoreState()

        def showPage(self) -> None:
            self._saved_page_states.append(dict(self.__dict__))
            self._startPage()
            self.draw_black_bg()

        def save(self) -> None:
            num_pages = len(self._saved_page_states)
            for state in self._saved_page_states:
                self.__dict__.update(state)
                self.draw_page_decorations(num_pages)
                super().showPage()
            super().save()

        def draw_page_decorations(self, total_pages: int) -> None:
            self.setStrokeColor(HexColor("#222222"))
            self.setLineWidth(1)
            self.line(MARGIN, 45, PAGE_W - MARGIN, 45)
            self.setFont("Helvetica-Bold", 10)
            self.setFillColor(HexColor("#888888"))
            self.drawString(MARGIN, 30, subtitle)
            self.drawRightString(PAGE_W - MARGIN, 30, f"Page {self._pageNumber} of {total_pages}")

    getSampleStyleSheet()
    style_h1 = ParagraphStyle(
        "H1Style",
        fontName="Helvetica-Bold",
        fontSize=22,
        leading=27,
        textColor=HexColor("#00FF88"),
        alignment=1,
        spaceBefore=14,
        spaceAfter=12,
    )
    style_h2 = ParagraphStyle(
        "H2Style",
        fontName="Helvetica-Bold",
        fontSize=15,
        leading=20,
        textColor=HexColor("#00E5FF"),
        spaceBefore=14,
        spaceAfter=4,
    )
    style_h3 = ParagraphStyle(
        "H3Style",
        fontName="Helvetica-Bold",
        fontSize=12.5,
        leading=17,
        textColor=HexColor("#EDEDED"),
        spaceBefore=10,
        spaceAfter=4,
    )
    style_body = ParagraphStyle(
        "BodyStyle",
        fontName="Helvetica",
        fontSize=11.5,
        leading=18,
        textColor=HexColor("#E0E0E0"),
        spaceAfter=10,
    )
    style_list = ParagraphStyle(
        "ListStyle",
        parent=style_body,
        leftIndent=14,
        spaceAfter=6,
    )
    style_quote = ParagraphStyle(
        "QuoteStyle",
        fontName="Helvetica-Bold",
        fontSize=11,
        leading=16,
        textColor=HexColor("#FFFFFF"),
    )
    style_code = ParagraphStyle(
        "CodeStyle",
        fontName="Courier",
        fontSize=9,
        leading=13,
        textColor=HexColor("#EDEDED"),
    )
    style_cell = ParagraphStyle(
        "CellStyle",
        fontName="Helvetica",
        fontSize=9.5,
        leading=13,
        textColor=HexColor("#E0E0E0"),
    )
    style_cell_hdr = ParagraphStyle(
        "CellHdrStyle",
        fontName="Helvetica-Bold",
        fontSize=9.5,
        leading=13,
        textColor=HexColor("#00E5FF"),
    )

    html_out = markdown.markdown(md_text, extensions=["tables", "fenced_code", "sane_lists", "nl2br"])
    soup = BeautifulSoup(html_out, "html.parser")
    story: list[Any] = []

    callout_palettes = {
        "trap": ("#1A050A", "#FF3344"),
        "rubric": ("#071911", "#4CC38A"),
        "note": ("#08151D", "#00E5FF"),
    }

    for elem in soup.children:
        if isinstance(elem, NavigableString):
            continue
        if not isinstance(elem, Tag):
            continue
        tag = elem.name.lower()

        if tag == "h1":
            story.append(Paragraph(_inline_html_to_rl(elem), style_h1))
            story.append(Spacer(1, 8))
        elif tag == "h2":
            story.append(Paragraph(_inline_html_to_rl(elem), style_h2))
            story.append(HRFlowable(width="100%", thickness=1, color=HexColor("#00E5FF"), spaceBefore=2, spaceAfter=10))
        elif tag == "h3":
            story.append(Paragraph(_inline_html_to_rl(elem), style_h3))
        elif tag == "p":
            img = elem.find("img")
            if img and img.get("src"):
                img_src = Path(str(img["src"]))
                if not img_src.is_absolute() and base_dir is not None:
                    img_src = (base_dir / img_src).resolve()
                if img_src.exists() and img_src.is_file():
                    rl_img = Image(str(img_src))
                    if rl_img.drawWidth > USABLE_W:
                        scale = USABLE_W / float(rl_img.drawWidth)
                        rl_img.drawWidth *= scale
                        rl_img.drawHeight *= scale
                    if rl_img.drawHeight > 280:
                        scale = 280.0 / float(rl_img.drawHeight)
                        rl_img.drawWidth *= scale
                        rl_img.drawHeight *= scale
                    story.append(rl_img)
                    story.append(Spacer(1, 8))
            text_markup = _inline_html_to_rl(elem).strip()
            if text_markup:
                story.append(Paragraph(text_markup, style_body))
        elif tag in ("ul", "ol"):
            for idx, li in enumerate(elem.find_all("li", recursive=False), start=1):
                prefix = f"{idx}. " if tag == "ol" else "• "
                story.append(Paragraph(prefix + _inline_html_to_rl(li), style_list))
            story.append(Spacer(1, 4))
        elif tag == "pre":
            code_text = elem.get_text()
            t_code = Table([[Preformatted(code_text, style_code)]], colWidths=[USABLE_W])
            t_code.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, -1), HexColor("#0E0E12")),
                        ("BOX", (0, 0), (-1, -1), 1, HexColor("#26262C")),
                        ("PADDING", (0, 0), (-1, -1), 10),
                    ]
                )
            )
            story.append(Spacer(1, 4))
            story.append(t_code)
            story.append(Spacer(1, 10))
        elif tag == "blockquote":
            raw_txt = elem.get_text(" ", strip=True)
            bg_hex, border_hex = callout_palettes[_classify_callout(raw_txt)]
            t_q = Table([[Paragraph(_inline_html_to_rl(elem), style_quote)]], colWidths=[USABLE_W])
            t_q.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, -1), HexColor(bg_hex)),
                        ("BOX", (0, 0), (-1, -1), 1.5, HexColor(border_hex)),
                        ("PADDING", (0, 0), (-1, -1), 12),
                    ]
                )
            )
            story.append(Spacer(1, 8))
            story.append(t_q)
            story.append(Spacer(1, 10))
        elif tag == "table":
            rows_data: list[list[Any]] = []
            for r_idx, tr in enumerate(elem.find_all("tr")):
                cells = tr.find_all(["th", "td"])
                if not cells:
                    continue
                row_style = style_cell_hdr if (r_idx == 0 and cells[0].name == "th") else style_cell
                rows_data.append([Paragraph(_inline_html_to_rl(c), row_style) for c in cells])
            if rows_data:
                ncols = max(len(r) for r in rows_data)
                col_w = USABLE_W / float(ncols)
                tbl = Table(rows_data, colWidths=[col_w] * ncols)
                tbl.setStyle(
                    TableStyle(
                        [
                            ("BACKGROUND", (0, 0), (-1, 0), HexColor("#15151A")),
                            ("BACKGROUND", (0, 1), (-1, -1), HexColor("#0B0B0F")),
                            ("GRID", (0, 0), (-1, -1), 0.75, HexColor("#26262C")),
                            ("PADDING", (0, 0), (-1, -1), 7),
                            ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ]
                    )
                )
                story.append(Spacer(1, 6))
                story.append(tbl)
                story.append(Spacer(1, 10))

    if include_cta:
        story.append(PageBreak())
        story.append(Spacer(1, 80))
        brand = cfg.get("brand", {})
        links = cfg.get("links", {})
        p_cta = Paragraph(
            f"<b><font color='#00E5FF' size=20>{xml_escape(str(brand.get('name', 'OpenEdu')))} Vault</font></b><br/><br/>"
            f"{xml_escape(str(brand.get('tagline', '')))}<br/><br/>"
            f"<a href='{xml_escape(str(links.get('youtube', '')))}'><font color='#00FF88'><b>Watch Lectures on YouTube</b></font></a><br/><br/>"
            f"<a href='{xml_escape(str(links.get('telegram', '')))}'><font color='#00E5FF'><b>Join Community Telegram</b></font></a>",
            ParagraphStyle("C", alignment=1, fontName="Helvetica", leading=22, textColor=HexColor("#FFFFFF")),
        )
        t_card = Table([[p_cta]], colWidths=[USABLE_W])
        t_card.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), HexColor("#121212")),
                    ("BOX", (0, 0), (-1, -1), 1, HexColor("#262626")),
                    ("PADDING", (0, 0), (-1, -1), 24),
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ]
            )
        )
        story.append(t_card)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".openedu_rl_", suffix=".pdf", dir=str(output_path.parent))
    os.close(fd)
    try:
        doc = SimpleDocTemplate(
            tmp_name,
            pagesize=A4,
            leftMargin=MARGIN,
            rightMargin=MARGIN,
            topMargin=MARGIN,
            bottomMargin=MARGIN,
        )
        doc.build(story, canvasmaker=NumberedCanvas)
        os.replace(tmp_name, output_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def compile_vault_html(
    html_text: str,
    output_path: str | os.PathLike[str],
    *,
    base_dir: str | os.PathLike[str] | None = None,
    stamp: bool = True,
    stamp_mode: str = "overlay",
    skip_last: bool = True,
    config_path: str | os.PathLike[str] | None = None,
) -> str:
    """Compile a custom HTML/CSS document directly via WeasyPrint and stamp links."""
    out = Path(output_path)
    _compile_with_weasyprint(
        html_text,
        out,
        base_dir=Path(base_dir) if base_dir is not None else None,
    )
    if stamp:
        stamp_pdf(out, out, mode=stamp_mode, skip_last=skip_last, config_path=config_path)
    return str(out)


def compile_vault_pdf(
    md_text: str,
    output_path: str | os.PathLike[str],
    *,
    engine: str | None = None,
    base_dir: str | os.PathLike[str] | None = None,
    stamp: bool | None = None,
    stamp_mode: str | None = None,
    include_cta: bool = True,
    custom_css: str = "",
    config_path: str | os.PathLike[str] | None = None,
) -> str:
    """
    Compile Markdown into a styled dark-mode A4 PDF using WeasyPrint or ReportLab.

    `engine` may be `"auto"` (prefer WeasyPrint, fall back to ReportLab),
    `"weasyprint"`, or `"reportlab"`.
    """
    cfg = load_config(config_path) if config_path is not None else CFG
    pdf_cfg = cfg.get("pdf", {})
    chosen_engine = (engine or pdf_cfg.get("engine") or "auto").lower()
    do_stamp = pdf_cfg.get("stamp_links", True) if stamp is None else stamp
    resolved_stamp_mode = stamp_mode or pdf_cfg.get("stamp_mode", "overlay")

    out = Path(output_path)
    resolved_base = Path(base_dir) if base_dir is not None else None

    if chosen_engine == "weasyprint":
        html_doc = render_vault_html(
            md_text,
            config_path=config_path,
            include_cta=include_cta,
            custom_css=custom_css,
        )
        _compile_with_weasyprint(html_doc, out, base_dir=resolved_base)
    elif chosen_engine == "reportlab":
        _compile_with_reportlab(
            md_text,
            out,
            cfg=cfg,
            base_dir=resolved_base,
            include_cta=include_cta,
        )
    elif chosen_engine == "auto":
        if weasyprint_available():
            html_doc = render_vault_html(
                md_text,
                config_path=config_path,
                include_cta=include_cta,
                custom_css=custom_css,
            )
            _compile_with_weasyprint(html_doc, out, base_dir=resolved_base)
        else:
            _compile_with_reportlab(
                md_text,
                out,
                cfg=cfg,
                base_dir=resolved_base,
                include_cta=include_cta,
            )
    else:
        raise ValueError(f"Unsupported PDF engine: '{chosen_engine}'. Use 'auto', 'weasyprint', or 'reportlab'.")

    if do_stamp:
        stamp_pdf(
            out,
            out,
            mode=resolved_stamp_mode,
            skip_last=include_cta,
            config_path=config_path,
        )
    return str(out)
