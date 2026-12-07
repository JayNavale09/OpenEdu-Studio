#!/usr/bin/env python3
import os
import json
import re
import markdown
from bs4 import BeautifulSoup, NavigableString
from reportlab.lib.pagesizes import A4
from reportlab.lib.colors import HexColor
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable, PageBreak
from reportlab.pdfgen import canvas
from core.link_stamper import stamp_pdf

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "../config.json")
if not os.path.exists(CONFIG_PATH):
    CONFIG_PATH = os.path.join(os.path.dirname(__file__), "../config.json.example")

with open(CONFIG_PATH, "r") as f:
    CFG = json.load(f)

def compile_vault_pdf(md_text, output_path):
    PAGE_W, PAGE_H = A4
    MARGIN = 54.0
    USABLE_W = PAGE_W - (MARGIN * 2)

    class NumberedCanvas(canvas.Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._saved_page_states = []
            self.draw_black_bg()
        def draw_black_bg(self):
            self.saveState()
            self.setFillColor(HexColor('#000000'))
            self.rect(0, 0, PAGE_W, PAGE_H, fill=1, stroke=0)
            self.restoreState()
        def showPage(self):
            self._saved_page_states.append(dict(self.__dict__))
            self._startPage()
            self.draw_black_bg()
        def save(self):
            num_pages = len(self._saved_page_states)
            for state in self._saved_page_states:
                self.__dict__.update(state)
                self.draw_page_decorations(num_pages)
                super().showPage()
            super().save()
        def draw_page_decorations(self, total_pages):
            self.setStrokeColor(HexColor('#222222'))
            self.setLineWidth(1)
            self.line(MARGIN, 45, PAGE_W - MARGIN, 45)
            self.setFont("Helvetica-Bold", 10)
            self.setFillColor(HexColor('#888888'))
            self.drawString(MARGIN, 30, CFG['brand']['subtitle'])
            self.drawRightString(PAGE_W - MARGIN, 30, f"Page {self._pageNumber} of {total_pages}")

    styles = getSampleStyleSheet()
    style_h1 = ParagraphStyle('H1Style', fontName='Helvetica-Bold', fontSize=24, leading=28, textColor=HexColor('#00FF88'), alignment=1, spaceBefore=20, spaceAfter=15)
    style_body = ParagraphStyle('BodyStyle', fontName='Helvetica', fontSize=13, leading=21, textColor=HexColor('#E0E0E0'), spaceAfter=14)
    style_quote = ParagraphStyle('QuoteStyle', fontName='Helvetica-Bold', fontSize=12, leading=17, textColor=HexColor('#FFFFFF'))

    html_out = markdown.markdown(md_text, extensions=['tables', 'fenced_code', 'sane_lists', 'nl2br'])
    soup = BeautifulSoup(html_out, 'html.parser')
    story = []

    for elem in soup.children:
        if isinstance(elem, NavigableString): continue
        tag = elem.name.lower() if elem.name else ''
        if tag == 'h1': 
            story.append(Paragraph(elem.text, style_h1))
            story.append(Spacer(1, 10))
        elif tag == 'h2': 
            story.append(Paragraph(f"<font color='#00E5FF'><b>{elem.text}</b></font>", style_h1))
            story.append(HRFlowable(width="100%", thickness=1, color=HexColor('#00E5FF'), spaceBefore=2, spaceAfter=10))
        elif tag == 'p': 
            story.append(Paragraph(elem.text, style_body))
        elif tag == 'blockquote':
            t_q = Table([[Paragraph(elem.text, style_quote)]], colWidths=[USABLE_W])
            t_q.setStyle(TableStyle([
                ('BACKGROUND', (0,0), (-1,-1), HexColor('#1A050A')),
                ('BOX', (0,0), (-1,-1), 2, HexColor('#FF3344')),
                ('PADDING', (0,0), (-1,-1), 12)
            ]))
            story.append(Spacer(1, 10)); story.append(t_q); story.append(Spacer(1, 12))

    story.append(PageBreak())
    story.append(Spacer(1, 80))
    p_cta = Paragraph(f"<b><font color='#00E5FF' size=20>{CFG['brand']['name']} Vault</font></b><br/><br/>{CFG['brand']['tagline']}<br/><br/>"
                      f"<a href='{CFG['links']['youtube']}'><font color='#00FF88'><b>Watch Lectures on YouTube</b></font></a><br/><br/>"
                      f"<a href='{CFG['links']['telegram']}'><font color='#00E5FF'><b>Join Community Telegram</b></font></a>",
                      ParagraphStyle('C', alignment=1, fontName='Helvetica', leading=22, textColor=HexColor('#FFFFFF')))
    t_card = Table([[p_cta]], colWidths=[USABLE_W])
    t_card.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), HexColor('#121212')),
        ('BOX', (0,0), (-1,-1), 1, HexColor('#262626')),
        ('PADDING', (0,0), (-1,-1), 24),
        ('ALIGN', (0,0), (-1,-1), 'CENTER')
    ]))
    story.append(t_card)

    doc = SimpleDocTemplate(output_path, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN, bottomMargin=MARGIN)
    doc.build(story, canvasmaker=NumberedCanvas)

    stamp_pdf(output_path, output_path, skip_last=True)
    return output_path
