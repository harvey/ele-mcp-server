"""Turn files from ELE into text an assistant can read: PDF, PowerPoint, Word, Excel, HTML and plain text.

Text comes back in numbered units (PDF pages, slides, sheets, or ~3000-character blocks for flowing text)
so the assistant can cite "slide 12" or "page 3", and so a long file can be read in parts with `start`.
Nothing is executed: macros, embedded objects and scripts are ignored.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from bs4 import BeautifulSoup

PDF = "pdf"
PPTX = "pptx"
DOCX = "docx"
XLSX = "xlsx"
HTML = "html"
TEXT = "text"

_EXT_KINDS = {
    ".pdf": PDF,
    ".pptx": PPTX,
    ".ppsx": PPTX,
    ".docx": DOCX,
    ".xlsx": XLSX,
    ".html": HTML,
    ".htm": HTML,
    ".txt": TEXT,
    ".md": TEXT,
    ".csv": TEXT,
    ".py": TEXT,
    ".java": TEXT,
    ".c": TEXT,
    ".cpp": TEXT,
    ".h": TEXT,
    ".js": TEXT,
    ".ts": TEXT,
    ".hs": TEXT,
    ".sql": TEXT,
    ".r": TEXT,
    ".m": TEXT,
    ".json": TEXT,
    ".xml": TEXT,
    ".tex": TEXT,
    ".ipynb": TEXT,
}
_MIME_KINDS = {
    "application/pdf": PDF,
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": PPTX,
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": DOCX,
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": XLSX,
    "text/html": HTML,
}
# Old binary Office formats need a converter (e.g. LibreOffice headless) - a deployment add-on.
LEGACY = {".ppt", ".doc", ".xls"}


class UnsupportedDocument(Exception):
    pass


@dataclass
class Document:
    kind: str
    unit: str  # "page", "slide", "sheet" or "part"
    units: list[str]
    notes: list[str] = field(default_factory=list)

    def render(self, *, start: int = 1, max_chars: int = 60_000) -> dict:
        """Units from `start` (1-based) until max_chars; says where to continue if cut short."""
        out, used, last = [], 0, start - 1
        for i in range(start - 1, len(self.units)):
            block = f"--- {self.unit} {i + 1} ---\n{self.units[i].strip()}\n"
            if out and used + len(block) > max_chars:
                break
            if not out and len(block) > max_chars:
                block = block[:max_chars] + "\n[...this " + self.unit + " was cut short...]\n"
            out.append(block)
            used += len(block)
            last = i + 1
        result = {
            "kind": self.kind,
            f"{self.unit}s_total": len(self.units),
            "showing": f"{self.unit}s {start}-{last}" if last >= start else "nothing",
            "text": "".join(out),
        }
        if last < len(self.units):
            result["continue_with_start"] = last + 1
        if self.notes:
            result["notes"] = self.notes
        return result


def detect_kind(filename: str | None, mimetype: str | None) -> str | None:
    ext = PurePosixPath((filename or "").lower().split("?")[0]).suffix
    if ext in LEGACY:
        raise UnsupportedDocument(
            f"{ext} is an old binary Office format; this server reads .pptx/.docx/.xlsx. "
            "(A deployment can add LibreOffice conversion for these.)"
        )
    if ext in _EXT_KINDS:
        return _EXT_KINDS[ext]
    mime = (mimetype or "").split(";")[0].strip().lower()
    if mime in _MIME_KINDS:
        return _MIME_KINDS[mime]
    if mime.startswith("text/"):
        return TEXT
    return None


def extract(data: bytes, *, filename: str | None = None, mimetype: str | None = None) -> Document:
    kind = detect_kind(filename, mimetype)
    if kind is None and data[:5] == b"%PDF-":
        kind = PDF
    if kind == PDF:
        return _pdf(data)
    if kind == PPTX:
        return _pptx(data)
    if kind == DOCX:
        return _docx(data)
    if kind == XLSX:
        return _xlsx(data)
    if kind == HTML:
        return paged_text(HTML, html_to_text(data.decode("utf-8", "replace")))
    if kind == TEXT:
        return paged_text(TEXT, data.decode("utf-8", "replace"))
    raise UnsupportedDocument(f"Cannot read this file type ({mimetype or filename or 'unknown'}).")


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    for a in soup.find_all("a", href=True):
        if a.get_text(strip=True) and a["href"].startswith("http"):
            a.append(f" <{a['href']}>")
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for li in soup.find_all("li"):
        li.insert(0, "- ")
    for tag in soup.find_all(_BLOCK_TAGS):
        tag.insert_before("\n")
        tag.insert_after("\n")
    text = soup.get_text()
    return "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())


_BLOCK_TAGS = [
    "p",
    "div",
    "li",
    "tr",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "table",
    "ul",
    "ol",
    "section",
    "article",
    "blockquote",
    "pre",
    "hr",
]


def paged_text(kind: str, text: str, size: int = 3000) -> Document:
    """Split flowing text into ~`size`-character parts on line boundaries."""
    parts, buf = [], ""
    for para in text.split("\n"):
        if buf and len(buf) + len(para) > size:
            parts.append(buf)
            buf = ""
        buf += para + "\n"
    if buf.strip():
        parts.append(buf)
    return Document(kind, "part", parts or [""])


def _pdf(data: bytes) -> Document:
    import pymupdf

    with pymupdf.open(stream=data, filetype="pdf") as doc:
        if doc.needs_pass:
            raise UnsupportedDocument("This PDF is password-protected.")
        pages = [page.get_text("text") for page in doc]
    notes = []
    blank = sum(1 for p in pages if not p.strip())
    if pages and blank / len(pages) > 0.5:
        notes.append(
            "Most pages have no text layer (scanned or image-only); text may be missing. "
            "OCR is a possible deployment add-on."
        )
    return Document(PDF, "page", pages, notes)


def _pptx(data: bytes) -> Document:
    from pptx import Presentation

    prs = Presentation(io.BytesIO(data))
    slides = []
    for slide in prs.slides:
        lines: list[str] = []
        title = slide.shapes.title.text_frame.text.strip() if slide.shapes.title is not None else ""
        if title:
            lines.append(f"# {title}")
        for shape in slide.shapes:
            lines.extend(_shape_text(shape, skip=slide.shapes.title))
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip() if slide.notes_slide.notes_text_frame else ""
            if notes:
                lines.append(f"[Speaker notes] {notes}")
        slides.append("\n".join(lines))
    return Document(PPTX, "slide", slides)


def _shape_text(shape, skip=None) -> list[str]:
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    if skip is not None and shape.shape_id == skip.shape_id:
        return []
    out: list[str] = []
    if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
        for child in shape.shapes:
            out.extend(_shape_text(child))
    elif getattr(shape, "has_table", False) and shape.has_table:
        for row in shape.table.rows:
            out.append(" | ".join(cell.text.strip() for cell in row.cells))
    elif getattr(shape, "has_text_frame", False) and shape.has_text_frame:
        for para in shape.text_frame.paragraphs:
            text = "".join(run.text for run in para.runs).strip()
            if text:
                out.append("  " * para.level + "- " + text)
    elif shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
        alt = shape.element.xpath("./p:nvPicPr/p:cNvPr/@descr")
        out.append(f"[Image: {alt[0]}]" if alt and alt[0].strip() else "[Image]")
    return out


def _docx(data: bytes) -> Document:
    import docx

    d = docx.Document(io.BytesIO(data))
    lines = []
    body = d.element.body
    for child in body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            para = docx.text.paragraph.Paragraph(child, d)
            text = para.text.strip()
            if not text:
                continue
            style = (para.style.name or "").lower() if para.style is not None else ""
            if style.startswith("heading"):
                level = "".join(ch for ch in style if ch.isdigit()) or "1"
                text = "#" * int(level) + " " + text
            lines.append(text)
        elif tag == "tbl":
            table = docx.table.Table(child, d)
            for row in table.rows:
                lines.append(" | ".join(cell.text.strip() for cell in row.cells))
    return paged_text(DOCX, "\n".join(lines))


def _xlsx(data: bytes, max_rows: int = 500) -> Document:
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    sheets = []
    for ws in wb.worksheets:
        rows = []
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i >= max_rows:
                rows.append(f"[...{ws.max_row - max_rows} more rows...]")
                break
            if any(v is not None for v in row):
                rows.append(" | ".join("" if v is None else str(v) for v in row))
        sheets.append(f"Sheet: {ws.title}\n" + "\n".join(rows))
    wb.close()
    return Document(XLSX, "sheet", sheets)
