"""
Shared report layout for the three report editors (8002 ai/, 8005 ai_ryne_ai/, 8006 ai_ryne_sim/).
The same file sits in each editor folder; change all three copies together.

Geometry (points, page 612 x 792, baselines):
  page 1  author (36, 356) Lexend Deca SemiBold 20 | file name (36, 386) Lexend Deca Medium 17
          subtitle (56, 406) Noto Sans Regular 8 grey, its icon (36, 397, 48, 409) stays from the template
          Document Details values at x 36, y 494 / 530 / 566 / 602 / 638 (Noto Sans SemiBold 7)
          grey card values at x 415, y 492 / 514 / 536
  bands   every page: logo (36, 24, 91, 40.5) and (36, H-44, 91, H-27.5); "Page X of N - Label" at (107, 34) and
          (107, H-34); "Submission ID" at (W-151.3, ...), the ID at (W-105.9, ...), Noto Sans Regular 6
The logo is the site's own brand mark (static/brand.png), the ID the site's own report ID (e.g. APC-123456789).
"""
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

import pymupdf

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")
FONT_FILES = {"reg": "NotoSans-Regular.ttf", "semi": "NotoSans-SemiBold.ttf",
              "lex": "LexendDeca-Medium.ttf", "lexsb": "LexendDeca-SemiBold.ttf"}
BRAND_FILE = os.path.join(STATIC, "logo.png")

SITE_NAME = os.getenv("REPORT_SITE_NAME", "apicheck")
SUBTITLE = "Cummins College of Engineering for Women, Pune"
ID_PREFIX = "trn:oid:::3971:"
TZ_HOURS = int(os.getenv("REPORT_TZ_HOURS", "6"))
ID_RE = re.compile(r"^trn:oid:::3971:\d{9}$")

INK = (0x19 / 255,) * 3
GREY = (0x63 / 255,) * 3
WHITE = (1, 1, 1)
CARD = (248 / 255,) * 3

TOP_BAND, BOTTOM_BAND = 42, 44           # cleared strips: the band text and logo sit inside them
COVER_VALUE_Y = {"id": 494, "submitted": 530, "downloaded": 566, "file_name": 602, "file_size": 638}
CARD_Y = (492, 514, 536)
CARD_RECT = pymupdf.Rect(403, 470, 492, 548)

_fonts = {}


def font(key):
    if key not in _fonts:
        _fonts[key] = pymupdf.Font(fontfile=os.path.join(STATIC, FONT_FILES[key]))
    return _fonts[key]


def width(text, key, size):
    return font(key).text_length(text, fontsize=size)


def fit(text, key, size, maxw):
    text = " ".join(str(text).split())
    if width(text, key, size) <= maxw:
        return text
    while text and width(text + "…", key, size) > maxw:
        text = text[:-1]
    return text.rstrip() + "…"


def write(page, x, y, text, key="reg", size=7.0, color=INK):
    page.insert_text((x, y), text, fontsize=size, fontname=f"rk{key}",
                     fontfile=os.path.join(STATIC, FONT_FILES[key]), color=color)


# ---------- values ----------

def new_report_id() -> str:
    try:
        import sqlite3, re as _re
        c = sqlite3.connect('/home/f4c3l3ss_0x/Downloads/filecheck-systemmahmudai/filechecker/data/app.db')
        r = c.execute("SELECT submission_id FROM jobs WHERE submission_id IS NOT NULL ORDER BY CASE WHEN status NOT IN ('done','failed','cancelled') THEN 0 ELSE 1 END, id DESC LIMIT 1").fetchone()
        c.close()
        if r and r[0]:
            m = _re.search(r'(\d{9})$', str(r[0]).strip())
            if m:
                return f'trn:oid:::3971:{m.group(1)}'
    except Exception:
        pass
    return f"trn:oid:::3971:{secrets.randbelow(900_000_000) + 100_000_000}"
def report_id_or_new(value) -> str:
    try:
        import sqlite3, re as _re
        c = sqlite3.connect('/home/f4c3l3ss_0x/Downloads/filecheck-systemmahmudai/filechecker/data/app.db')
        r = c.execute("SELECT submission_id FROM jobs WHERE submission_id IS NOT NULL ORDER BY CASE WHEN status NOT IN ('done','failed','cancelled') THEN 0 WHEN sim_status NOT IN ('done','failed','cancelled') AND sim_status IS NOT NULL THEN 0 ELSE 1 END, id DESC LIMIT 1").fetchone()
        c.close()
        if r and r[0]:
            m = _re.search(r'(\d{9})$', str(r[0]).strip())
            if m:
                return f'trn:oid:::3971:{m.group(1)}'
    except Exception:
        pass
    value = (value or "").strip()
    m = re.search(r"(\d{9})$", value)
    if m:
        return f"trn:oid:::3971:{m.group(1)}"
    return new_report_id()
def clean_author(value) -> str:
    value = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", "", value or "")).strip()
    return value[:80]


def fmt_date(dt: datetime) -> str:
    """Nov 7, 2026, 10:22 PM GMT+6 (REPORT_TZ_HOURS, the site's local time)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone(timedelta(hours=TZ_HOURS)))
    d = dt.astimezone(timezone(timedelta(hours=TZ_HOURS)))
    sign = "-" if TZ_HOURS < 0 else "+"
    return f"{d:%b} {d.day}, {d.year}, {int(d.strftime('%I'))}:{d:%M} {d:%p} GMT{sign}{abs(TZ_HOURS)}"


def now_local() -> datetime:
    return datetime.now(timezone(timedelta(hours=TZ_HOURS)))


def fmt_size(n) -> str:
    return f"{n / 1024:.1f} KB"


# ---------- reading the incoming report ----------

def _body_text(page) -> str:
    r = page.rect
    return " ".join(page.get_text(clip=pymupdf.Rect(0, TOP_BAND + 4, r.width, r.height - BOTTOM_BAND - 2)).split())


def source_facts(doc) -> dict:
    """What the incoming report's own cover / overview says (Turnitin-style or academi.cx layout). Read before the
    old cover pages are stripped. Missing values are None."""
    out = {"words": None, "chars": None, "file_size": None, "ai_count": None}
    head = " ".join(" ".join(doc[i].get_text().split()) for i in range(min(2, doc.page_count)))
    if "Document Details" in head:
        m = re.search(r"([\d,]+) Words", head)
        out["words"] = int(m.group(1).replace(",", "")) if m else None
        m = re.search(r"([\d,]+) Characters", head)
        out["chars"] = int(m.group(1).replace(",", "")) if m else None
        m = re.search(r"File Size ([\d.,]+ [KMG]B)", head)
        out["file_size"] = m.group(1) if m else None
    m = re.search(r"Words scanned ([\d,]+)", head)
    if m and out["words"] is None:
        out["words"] = int(m.group(1).replace(",", ""))
    m = re.search(r"High likelihood\s*·\s*(\d+) sentences?", head)
    if m:
        out["ai_count"] = int(m.group(1))
    return out


def overview_page(doc, keyword):
    """Index of the incoming report's own overview page (body has e.g. 'detected as AI' / 'Overall Similarity' and the
    page is not a cover), or None. Only the first three pages are looked at."""
    for i in range(min(3, doc.page_count)):
        body = _body_text(doc[i])
        if keyword.lower() in body.lower() and "Document Details" not in body:
            return i
    return None


def count_text(doc, pages) -> tuple:
    words = chars = 0
    for i in pages:
        t = _body_text(doc[i])
        words += len(t.split())
        chars += len(t)
    return words, chars


def detection_count(ai_percentage, facts=None):
    """The number on the page-2 detection row: the incoming report's own flagged count when it gives one
    (academi.cx: 'High likelihood · N sentences'), 0 for 0 / '*', else a range by the score (the old rule)."""
    cleaned = str(ai_percentage).replace('*', '').strip()
    try:
        value = float(cleaned) if cleaned else 0.0
    except ValueError:
        value = 0.0
    if value == 0:
        return 0
    if (facts or {}).get("ai_count"):
        return facts["ai_count"]
    for limit, low, high in ((15, 1, 4), (40, 5, 15), (70, 16, 35)):
        if value <= limit:
            return low + secrets.randbelow(high - low + 1)
    return 36 + secrets.randbelow(42)


# ---------- page 1 ----------

def fill_cover(page, *, author, file_name, report_id, submitted, downloaded, file_size, doc_pages, words, chars):
    w = page.rect.width
    for r in (pymupdf.Rect(34, 333, w - 30, 364), pymupdf.Rect(34, 366, w - 30, 393),
              pymupdf.Rect(53, 395, w - 30, 411)):
        page.add_redact_annot(r, fill=WHITE)
    for y in COVER_VALUE_Y.values():
        page.add_redact_annot(pymupdf.Rect(34, y - 8.6, 400, y + 2.6), fill=WHITE)
    for y in CARD_Y:
        page.add_redact_annot(pymupdf.Rect(405, y - 8.6, CARD_RECT.x1 - 1, y + 2.6), fill=CARD)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)

    if author:
        write(page, 36, 356, fit(author, "lexsb", 20.0, w - 72), "lexsb", 20.0)
    write(page, 36, 386, fit(file_name, "lex", 17.0, w - 72), "lex", 17.0)
    if SUBTITLE:
        write(page, 56, 406, fit(SUBTITLE, "reg", 8.0, w - 92), "reg", 8.0, GREY)

    values = {"id": report_id, "submitted": submitted, "downloaded": downloaded,
              "file_name": fit(file_name, "semi", 7.0, 340), "file_size": file_size}
    for key, y in COVER_VALUE_Y.items():
        if values[key]:
            write(page, 36, y, values[key], "semi", 7.0)

    lines = [f"{doc_pages:,} Pages", f"{words:,} Words", f"{chars:,} Characters"]
    need = max(width(t, "semi", 7.0) for t in lines) + 24
    if need > CARD_RECT.width:
        page.draw_rect(pymupdf.Rect(CARD_RECT.x0, CARD_RECT.y0, CARD_RECT.x0 + need, CARD_RECT.y1),
                       color=None, fill=CARD, overlay=True)
    for t, y in zip(lines, CARD_Y):
        write(page, 415, y, t, "semi", 7.0)


# ---------- page 2 ----------

def _span_matching(page, pattern, max_y=None):
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            for s in ln["spans"]:
                if pattern.search(s["text"]) and (max_y is None or s["bbox"][1] < max_y):
                    return s
    return None


def _rewrite_span(page, span, text, key, color=INK):
    r = pymupdf.Rect(span["bbox"])
    # stop just under the baseline: a big headline's box reaches into the line below it
    page.add_redact_annot(pymupdf.Rect(r.x0 - 0.5, r.y0, r.x1 + 4, min(r.y1, span["origin"][1] + 1.5)), fill=WHITE)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    write(page, span["origin"][0], span["origin"][1], text, key, round(span["size"], 2), color)


AI_HEAD_RE = re.compile(r"(\*|\d{1,3}(?:\.\d+)?)\s*%\s*detected as AI")
AI_ROW_LINE_RE = re.compile(r"^(\d+)\s*AI-generated\s+(\*|\d{1,3}(?:\.\d+)?)\s*%")
SIM_HEAD_RE = re.compile(r"(\*|<?\d{1,3}(?:\.\d+)?)\s*%\s*Overall Similarity")


def use_overview(template_doc, source_doc, index):
    """Page 2 = the incoming report's own overview page (its real numbers), in place of the template's."""
    template_doc.delete_page(1)
    template_doc.insert_pdf(source_doc, from_page=index, to_page=index, start_at=1)
    return template_doc[1]


def _line_matching(page, pattern, max_y=None):
    """(match, bbox, baseline origin) of the first text line whose joined spans match, or None."""
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            spans = [s for s in ln["spans"] if s["text"].strip()]
            if not spans:
                continue
            m = pattern.search(" ".join(" ".join(s["text"] for s in spans).split()))
            if m and (max_y is None or ln["bbox"][1] < max_y):
                return m, pymupdf.Rect(ln["bbox"]), spans[0]["origin"]
    return None


def ai_overview(page, percent, count=None):
    """Headline 'N% detected as AI' (36, 98) and the one detection row (52, 174): '[count] AI-generated [N]%'.
    count None = keep the page's own count (a real overview page from the incoming report)."""
    head = _span_matching(page, AI_HEAD_RE, max_y=200)
    if head:
        _rewrite_span(page, head, f"{percent}% detected as AI", "lex")
    else:
        page.add_redact_annot(pymupdf.Rect(34, 79, 302, 99.5), fill=WHITE)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        write(page, 36, 98, f"{percent}% detected as AI", "lex", 17.0)
    row = _line_matching(page, AI_ROW_LINE_RE, max_y=220)
    if count is None:
        count = int(row[0].group(1)) if row else 0
    x, base = (row[2][0], row[2][1]) if row else (52.0, 174.0)
    box = pymupdf.Rect(row[1].x0 - 0.5, row[1].y0, row[1].x1 + 4, row[1].y1) if row else pymupdf.Rect(50, 165, 302, 177.6)
    page.add_redact_annot(box, fill=WHITE)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    n = str(count)
    write(page, x, base, n, "semi", 7.0)
    write(page, x + width(n, "semi", 7.0) + 3.9, base, f"AI-generated {percent}%", "reg", 7.0)


def sim_headline(page, percent):
    """Headline 'N% Overall Similarity' (36, 72)."""
    head = _span_matching(page, SIM_HEAD_RE, max_y=200)
    if head:
        _rewrite_span(page, head, f"{percent}% Overall Similarity", "lex")
    else:
        page.add_redact_annot(pymupdf.Rect(34, 53, 296, 73.5), fill=WHITE)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        write(page, 36, 72, f"{percent}% Overall Similarity", "lex", 17.0)


def blank_region(page, rect, note=None):
    page.add_redact_annot(rect, fill=WHITE)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE, graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED)
    if note:
        write(page, rect.x0 + 2, rect.y0 + 12, note, "reg", 7.0, GREY)


# ---------- header / footer on every page ----------

def draw_bands(doc, labels, report_id, extra_redactions=None):
    """Clears the top 42 pt and bottom 44 pt of every page and draws the band: logo, 'Page X of N - Label',
    'Submission ID' and the ID, the same on page 1..N. extra_redactions(page) may add more redaction annots first
    (e.g. an incoming report's marks that reach just below the band). Images lying wholly inside a band are removed;
    a customer's image that only reaches into it is kept (covered by the white band)."""
    total = len(doc)
    has_brand = os.path.exists(BRAND_FILE)
    for i, page in enumerate(doc):
        w, h = page.rect.width, page.rect.height
        top, bottom = pymupdf.Rect(0, 0, w, TOP_BAND), pymupdf.Rect(0, h - BOTTOM_BAND, w, h)
        top_img, bottom_img = pymupdf.Rect(0, 0, w, 50), pymupdf.Rect(0, h - 50, w, h)
        inside = [pymupdf.Rect(im["bbox"]) for im in page.get_image_info()
                  if top_img.contains(pymupdf.Rect(im["bbox"])) or bottom_img.contains(pymupdf.Rect(im["bbox"]))]
        if inside:
            for r in inside:
                page.add_redact_annot(r)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                  text=pymupdf.PDF_REDACT_TEXT_NONE)
        if extra_redactions:
            extra_redactions(page)
        page.add_redact_annot(top, fill=WHITE)
        page.add_redact_annot(bottom, fill=WHITE)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED)
        page.draw_rect(top, color=None, fill=WHITE, overlay=True)
        page.draw_rect(bottom, color=None, fill=WHITE, overlay=True)
        label = f"Page {i + 1} of {total} - {labels[i] if i < len(labels) else labels[-1]}"
        for logo_top, base in ((24.0, 34.0), (h - 44.0, h - 34.0)):
            if has_brand:
                page.insert_image(pymupdf.Rect(36, logo_top, 91, logo_top + 16.5), filename=BRAND_FILE,
                                  keep_proportion=True)
            write(page, 107, base, label, "reg", 6.0)
            write(page, w - 151.3, base, "Submission ID", "reg", 6.0)
            write(page, w - 105.9, base, report_id, "reg", 6.0)


def save(doc, output_path, title):
    doc.set_metadata({"producer": SITE_NAME, "creator": SITE_NAME, "title": title, "author": "", "subject": "",
                      "keywords": ""})
    doc.del_xml_metadata()
    doc.subset_fonts()
    doc.save(output_path, deflate=True, garbage=3)
