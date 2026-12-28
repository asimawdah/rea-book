"""Shared pytest fixtures and book fixture builders for REA Book tests."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# tiny fixtures (independent of the workspace being tested)
# ---------------------------------------------------------------------------


def make_png(color: tuple[int, int, int] = (40, 90, 160), size: tuple[int, int] = (32, 20)) -> bytes:
    from PIL import Image

    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


BOOK_MD = """---
title: The Art of Clear Thinking
author: Ada Example
language: en
---

# The Art of Clear Thinking

## Chapter 1: First Principles

Thinking clearly begins with noticing **assumptions**. Good reasoning is *iterative* and honest.

- Question the premise
- Separate observation from inference
- Write down the argument

> Simplicity is the ultimate sophistication.

| Step | Description |
| --- | --- |
| Observe | Collect the facts |
| Explain | Build a model |

![A diagram](pic.png)

```python
print("hello")
```

## Chapter 2: Practice

Practice matters more than talent. Reflect on mistakes and revise the plan.

1. Try a small experiment
2. Record the result
3. Adjust the model

See the [reference site](https://example.com/ref) for more.

### Section 2.1: Deep Work

Deep work requires uninterrupted time. [^note1]

[^note1]: A footnote about focus.

## Chapter 3: Conclusion

Clear thinking can be learned by anyone who is willing to practice deliberately.
"""

ARABIC_MD = """---
title: مدخل إلى الفلسفة
author: أحمد الكاتب
language: ar
---

# مدخل إلى الفلسفة

## الفصل الأول: المعرفة

تبدأ المعرفة بالسؤال قبل الجواب، فالفلسفة ليست حفظاً بل **تفكيراً نقدياً** في الافتراضات.

- ما الذي نعرفه حقاً؟
- كيف نبرر اعتقادنا؟

> الحكمة ضالة المؤمن.

| المرحلة | الوصف |
| --- | --- |
| السؤال | يفتح المجال للتفكير |
| التحليل | يفحص المفاهيم |

## الفصل الثاني: الأخلاق

الأخلاق بحث في كيف ينبغي أن نعيش، وهي قريبة من المعرفة والعمل معاً.
"""

HTML_BOOK = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Web Book</title>
  <meta name="author" content="Web Author">
  <style>body { font-family: Georgia, serif; font-size: 12pt; color: #222; }</style>
</head>
<body>
  <h1>Web Book</h1>
  <h2>Chapter One</h2>
  <p>First paragraph with <strong>bold</strong> and <em>italic</em> text.</p>
  <ul>
    <li>First item</li>
    <li>Second item</li>
  </ul>
  <blockquote>A quoted line.</blockquote>
  <table>
    <tr><th>Name</th><th>Value</th></tr>
    <tr><td>Alpha</td><td>1</td></tr>
  </table>
  <img src="pic.png" alt="A small picture">
  <h2>Chapter Two</h2>
  <p>Second chapter text.</p>
</body>
</html>
"""

TEXT_BOOK = """The Text Book
by Plain Author

Chapter 1: Beginnings

This is the first paragraph of the text. It has more than one sentence, so
that the reader can see how paragraphs are joined across line breaks.

This is the second paragraph.

Chapter 2: Endings

And this is the final chapter with a last thought.
"""


def build_docx(path: Path, *, arabic: bool = False) -> Path:
    from docx import Document
    from docx.shared import Inches

    doc = Document()
    if arabic:
        doc.add_heading("مقدمة في الفلسفة", level=0)
        doc.add_heading("الفصل الأول: المعرفة", level=1)
        p = doc.add_paragraph()
        r = p.add_run("تبدأ المعرفة بالسؤال قبل الجواب، وهي ")
        r2 = p.add_run("تفكير نقدي")
        r2.bold = True
        p2 = doc.add_paragraph("الفلسفة ليست حفظاً بل بحث عن المعنى.")
        doc.add_paragraph("ما الذي نعرفه حقاً؟", style="List Bullet")
        table = doc.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "المرحلة"
        table.cell(0, 1).text = "الوصف"
        table.cell(1, 0).text = "السؤال"
        table.cell(1, 1).text = "يفتح التفكير"
        doc.add_heading("الفصل الثاني: الأخلاق", level=1)
        doc.add_paragraph("الأخلاق بحث في كيف ينبغي أن نعيش.")
    else:
        doc.add_heading("The Sample Document", level=0)
        doc.add_heading("Chapter One", level=1)
        p = doc.add_paragraph()
        p.add_run("This is a ")
        bold = p.add_run("bold statement")
        bold.bold = True
        p.add_run(" and a ")
        italic = p.add_run("slanted phrase")
        italic.italic = True
        p.add_run(" in one paragraph.")
        doc.add_heading("A Subsection", level=2)
        doc.add_paragraph("Bullet one", style="List Bullet")
        doc.add_paragraph("Bullet two", style="List Bullet")
        table = doc.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "Key"
        table.cell(0, 1).text = "Value"
        table.cell(1, 0).text = "Alpha"
        table.cell(1, 1).text = "One"
        img_path = path.parent / "_docx_pic.png"
        img_path.write_bytes(make_png())
        doc.add_picture(str(img_path), width=Inches(1.0))
        doc.add_heading("Chapter Two", level=1)
        doc.add_paragraph("Second chapter body text for extraction.")
    doc.save(path)
    return path


def build_pdf(path: Path, *, arabic: bool = False) -> Path:
    import fitz

    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    if arabic:
        # Arabic shaping requires a font with Arabic glyphs; PyMuPDF ships one.
        fontfile = None
        try:
            import pymupdf_fonts  # type: ignore  # optional
        except Exception:
            pymupdf_fonts = None
        if pymupdf_fonts is not None:
            fontfile = pymupdf_fonts.fontfile("noto")
        kwargs = {}
        if fontfile:
            kwargs["fontfile"] = fontfile
        page.insert_text((72, 90), "مقدمة في الفلسفة", fontsize=24, **kwargs)
        page.insert_text((72, 150), "الفصل الأول: المعرفة", fontsize=16, **kwargs)
        page.insert_text((72, 190), "تبدأ المعرفة بالسؤال قبل الجواب.", fontsize=11, **kwargs)
    else:
        page.insert_text((72, 90), "The PDF Book", fontsize=24, fontname="helv")
        page.insert_text((72, 150), "Chapter 1: Getting Started", fontsize=16, fontname="helv")
        page.insert_text((72, 190), "This is the first paragraph of the PDF book for extraction.", fontsize=11, fontname="helv")
        page.insert_text((72, 208), "It continues on a second line with more details.", fontsize=11, fontname="helv")
        page.insert_text((72, 250), "Chapter 2: Moving On", fontsize=16, fontname="helv")
        page.insert_text((72, 290), "And this is the second chapter with a closing remark.", fontsize=11, fontname="helv")
    doc.set_metadata({"title": "The PDF Book", "author": "PDF Author"})
    doc.save(path)
    doc.close()
    return path


def build_epub(path: Path) -> Path:
    container = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>"""
    opf = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="bookid">urn:uuid:test-1234</dc:identifier>
    <dc:title>The EPUB Book</dc:title>
    <dc:creator>EPUB Author</dc:creator>
    <dc:language>en</dc:language>
    <dc:publisher>Test Press</dc:publisher>
    <dc:date>2024-01-01</dc:date>
  </metadata>
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="ch1" href="chapter1.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch2" href="chapter2.xhtml" media-type="application/xhtml+xml"/>
    <item id="css" href="style.css" media-type="text/css"/>
    <item id="pic" href="pic.png" media-type="image/png"/>
  </manifest>
  <spine>
    <itemref idref="ch1"/>
    <itemref idref="ch2"/>
  </spine>
</package>"""
    nav = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="en">
<head><title>Contents</title></head>
<body><nav epub:type="toc"><ol>
<li><a href="chapter1.xhtml">Chapter One</a></li>
<li><a href="chapter2.xhtml">Chapter Two</a></li>
</ol></nav></body></html>"""
    ch1 = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" lang="en">
<head><title>Chapter One</title><link rel="stylesheet" href="style.css"/></head>
<body>
<h1>Chapter One</h1>
<p>This is the <strong>first</strong> chapter of the EPUB book.</p>
<ul><li>Point one</li><li>Point two</li></ul>
<img src="pic.png" alt="epub picture"/>
</body></html>"""
    ch2 = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" lang="en">
<head><title>Chapter Two</title></head>
<body>
<h1>Chapter Two</h1>
<p>Second chapter content &amp; more text.</p>
<blockquote>A quoted passage.</blockquote>
</body></html>"""
    css = "body { font-family: Georgia, serif; font-size: 11pt; direction: ltr; }"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/nav.xhtml", nav, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/chapter1.xhtml", ch1, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/chapter2.xhtml", ch2, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/style.css", css, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/pic.png", make_png(), compress_type=zipfile.ZIP_DEFLATED)
    return path


@pytest.fixture
def book_md(tmp_path: Path) -> Path:
    d = tmp_path / "src_md"
    d.mkdir()
    (d / "pic.png").write_bytes(make_png())
    path = d / "book.md"
    path.write_text(BOOK_MD, encoding="utf-8")
    return path


@pytest.fixture
def arabic_md(tmp_path: Path) -> Path:
    d = tmp_path / "src_ar"
    d.mkdir()
    path = d / "arabic.md"
    path.write_text(ARABIC_MD, encoding="utf-8")
    return path


@pytest.fixture
def book_html(tmp_path: Path) -> Path:
    d = tmp_path / "src_html"
    d.mkdir()
    (d / "pic.png").write_bytes(make_png())
    path = d / "book.html"
    path.write_text(HTML_BOOK, encoding="utf-8")
    return path


@pytest.fixture
def book_txt(tmp_path: Path) -> Path:
    path = tmp_path / "book.txt"
    path.write_text(TEXT_BOOK, encoding="utf-8")
    return path


@pytest.fixture
def book_docx(tmp_path: Path) -> Path:
    return build_docx(tmp_path / "book.docx")


@pytest.fixture
def book_docx_ar(tmp_path: Path) -> Path:
    return build_docx(tmp_path / "arabic.docx", arabic=True)


@pytest.fixture
def book_pdf(tmp_path: Path) -> Path:
    return build_pdf(tmp_path / "book.pdf")


@pytest.fixture
def book_epub(tmp_path: Path) -> Path:
    return build_epub(tmp_path / "book.epub")


@pytest.fixture
def ws_md(book_md: Path, tmp_path: Path) -> Path:
    from rea_book import pipeline

    ws = tmp_path / "ws_md"
    pipeline.analyze_book(book_md, ws)
    return ws


@pytest.fixture
def authorized_ws(ws_md: Path) -> Path:
    from rea_book import pipeline

    pipeline.set_rights(ws_md, authorized=True, note="test fixture owns the copy")
    return ws_md
