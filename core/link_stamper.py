#!/usr/bin/env python3
import io
import os
import sys
import json
from pypdf import PdfReader, PdfWriter, PageObject, Transformation
from pypdf.annotations import Link
from reportlab.pdfgen import canvas
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.lib.colors import HexColor

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "../config.json")
if not os.path.exists(CONFIG_PATH):
    CONFIG_PATH = os.path.join(os.path.dirname(__file__), "../config.json.example")

with open(CONFIG_PATH, "r") as f:
    CFG = json.load(f)

LINKS = [
    (f"Watch full lectures: YouTube @{CFG['brand']['name']}", CFG['links']['youtube'], "#00FF88"),
    ("Free study resources: Community Vault", CFG['links']['telegram'], "#00E5FF"),
]

FONT = "Helvetica-Bold"
STAMP_KEY = "/OpenEduStamped"

def stamp_pdf(src, dst, mode="overlay", odd_only=False, skip_last=True, force=False):
    reader = PdfReader(src)
    meta = dict(reader.metadata or {})
    if STAMP_KEY in meta and not force:
        return False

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
            base = PageObject.create_blank_page(width=w, height=h + band)
            base.merge_transformed_page(page, Transformation().translate(0, band))
            ov_bytes, rects = make_overlay(w, h + band, band, on)
        else:
            base = page
            if not on:
                writer.add_page(base)
                continue
            ov_bytes, rects = make_overlay(w, h, 0, True)

        base.merge_page(PdfReader(io.BytesIO(ov_bytes)).pages[0])
        writer.add_page(base)
        idx = len(writer.pages) - 1
        for rect, url in rects:
            writer.add_annotation(page_number=idx, annotation=Link(rect=rect, url=url))

    meta[STAMP_KEY] = "1"
    writer.add_metadata(meta)

    with open(dst, "wb") as f:
        writer.write(f)
    return True

def make_overlay(width, height, band, links_on):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(width, height))
    rects = []
    if band:
        c.setFillColor(HexColor("#000000"))
        c.rect(0, 0, width, band, fill=1, stroke=0)
    if links_on:
        if band:
            fs = band * 0.40
            y = band * 0.5 - fs * 0.30
        else:
            landscape = width > height
            fs = width * (0.012 if landscape else 0.0165)
            y = max(8.0, height * 0.014)

        gap_k = 3.0
        widths = [stringWidth(t, FONT, fs) for t, _, _ in LINKS]
        total = sum(widths) + gap_k * fs * (len(LINKS) - 1)
        x = (width - total) / 2.0

        for (text, url, color), w in zip(LINKS, widths):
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
