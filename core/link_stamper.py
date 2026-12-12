#!/usr/bin/env python3
"""Coordinate-based clickable PDF link stamper (pypdf + ReportLab overlay)."""

from __future__ import annotations

import io
import os
import tempfile
from pathlib import Path
from typing import Sequence

from pypdf import PageObject, PdfReader, PdfWriter, Transformation
from pypdf.annotations import Link
from reportlab.lib.colors import HexColor
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from core.config import load_config

CFG = load_config()

LINKS: list[tuple[str, str, str]] = [
    (f"Watch full lectures: YouTube @{CFG['brand']['name']}", CFG["links"]["youtube"], "#00FF88"),
    ("Free study resources: Community Vault", CFG["links"]["telegram"], "#00E5FF"),
]

FONT = "Helvetica-Bold"
STAMP_KEY = "/OpenEduStamped"


def _build_links_from_cfg(cfg: dict) -> list[tuple[str, str, str]]:
    brand = cfg.get("brand", {})
    links = cfg.get("links", {})
    out: list[tuple[str, str, str]] = []
    if links.get("youtube"):
        out.append((f"Watch full lectures: YouTube @{brand.get('name', 'OpenEdu')}", links["youtube"], "#00FF88"))
    if links.get("telegram"):
        out.append(("Free study resources: Community Vault", links["telegram"], "#00E5FF"))
    return out or LINKS


def stamp_pdf(
    src: str | os.PathLike[str],
    dst: str | os.PathLike[str],
    mode: str = "overlay",
    odd_only: bool = False,
    skip_last: bool = True,
    force: bool = False,
    links: Sequence[tuple[str, str, str]] | None = None,
    config_path: str | os.PathLike[str] | None = None,
) -> bool:
    """Stamp clickable links onto every selected PDF page with atomic safe-write."""
    src_path = Path(src)
    dst_path = Path(dst)

    reader = PdfReader(str(src_path))
    meta = dict(reader.metadata or {})
    if STAMP_KEY in meta and not force:
        return False

    active_links = list(links) if links is not None else (
        _build_links_from_cfg(load_config(config_path)) if config_path is not None else LINKS
    )

    writer = PdfWriter()
    n = len(reader.pages)
    for i, page in enumerate(reader.pages):
        w = float(page.mediabox.width)
        h = float(page.mediabox.height)
        on = True
        if odd_only and i % 2 == 1:
            on = False
        if skip_last and i == n - 1:
            on = False

        if mode == "band":
            band = round(h * 0.055, 1)
            attached = writer.add_blank_page(width=w, height=h + band)
            attached.merge_transformed_page(page, Transformation().translate(0, band))
            ov_bytes, rects = make_overlay(w, h + band, band, on, links=active_links)
            attached.merge_page(PdfReader(io.BytesIO(ov_bytes)).pages[0])
        else:
            attached = writer.add_page(page)
            if not on:
                continue
            ov_bytes, rects = make_overlay(w, h, 0, True, links=active_links)
            attached.merge_page(PdfReader(io.BytesIO(ov_bytes)).pages[0])

        idx = len(writer.pages) - 1
        for rect, url in rects:
            writer.add_annotation(page_number=idx, annotation=Link(rect=rect, url=url))

    meta[STAMP_KEY] = "1"
    writer.add_metadata(meta)

    dst_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".openedu_stamp_", suffix=".pdf", dir=str(dst_path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            writer.write(fh)
        os.replace(tmp_name, dst_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return True


def make_overlay(
    width: float,
    height: float,
    band: float,
    links_on: bool,
    links: Sequence[tuple[str, str, str]] | None = None,
) -> tuple[bytes, list[tuple[tuple[float, float, float, float], str]]]:
    active_links = list(links) if links is not None else LINKS
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(width, height))
    rects: list[tuple[tuple[float, float, float, float], str]] = []
    if band:
        c.setFillColor(HexColor("#000000"))
        c.rect(0, 0, width, band, fill=1, stroke=0)
    if links_on and active_links:
        if band:
            fs = band * 0.40
            y = band * 0.5 - fs * 0.30
        else:
            landscape = width > height
            fs = width * (0.012 if landscape else 0.0165)
            y = max(8.0, height * 0.014)

        gap_k = 3.0
        widths = [stringWidth(t, FONT, fs) for t, _, _ in active_links]
        total = sum(widths) + gap_k * fs * (len(active_links) - 1)
        x = (width - total) / 2.0

        for (text, url, color), w in zip(active_links, widths):
            c.setFillColor(HexColor(color))
            c.setStrokeColor(HexColor(color))
            c.setFont(FONT, fs)
            c.drawString(x, y, text)
            c.setLineWidth(max(0.5, fs * 0.06))
            c.line(x, y - fs * 0.15, x + w, y - fs * 0.15)
            rects.append(((x, y - fs * 0.30, x + w, y + fs * 1.0), url))
            x += w + gap_k * fs

    c.showPage()
    c.save()
    return buf.getvalue(), rects
