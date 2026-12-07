"""Plain text from an uploaded resource (a job ad, CV, notes, a brief): .docx, .pdf, .txt or .md."""

from __future__ import annotations

import io
import re

MAX_BYTES = 15 * 1024 * 1024
EXTENSIONS = (".docx", ".pdf", ".txt", ".md")


class ExtractError(Exception):
    pass


def _tidy(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _docx(data: bytes) -> str:
    from docx import Document

    doc = Document(io.BytesIO(data))
    out: list[str] = []
    # Paragraphs and tables in document order (CVs often lay out sections in tables).
    body = doc.element.body
    for child in body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            out.append("".join(t.text or "" for t in child.iter() if t.tag.endswith("}t")))
        elif tag == "tbl":
            for row in child.iter():
                if row.tag.endswith("}tr"):
                    cells = []
                    for cell in row.iter():
                        if cell.tag.endswith("}tc"):
                            cells.append(" ".join("".join(t.text or "" for t in p.iter() if t.tag.endswith("}t"))
                                                  for p in cell.iter() if p.tag.endswith("}p")).strip())
                    out.append(" | ".join(c for c in cells if c))
    return "\n".join(out)


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as e:  # noqa: BLE001
                raise ExtractError("This PDF is password-protected.") from e
        return "\n\n".join((page.extract_text() or "") for page in reader.pages[:30])
    except ExtractError:
        raise
    except Exception as e:  # noqa: BLE001 - pypdf raises many kinds on bad files
        raise ExtractError(f"Couldn't read this PDF ({e.__class__.__name__}).") from e


def text_from_file(filename: str, data: bytes) -> str:
    name = filename.lower()
    if len(data) > MAX_BYTES:
        raise ExtractError("That file is too large (15 MB at most).")
    if name.endswith(".docx"):
        try:
            text = _docx(data)
        except Exception as e:  # noqa: BLE001
            raise ExtractError(f"Couldn't read this Word file ({e.__class__.__name__}).") from e
    elif name.endswith(".pdf"):
        text = _pdf(data)
    elif name.endswith((".txt", ".md")):
        text = data.decode("utf-8", errors="replace")
    elif name.endswith(".doc"):
        raise ExtractError("Old .doc files can't be read: save it as .docx or PDF first.")
    else:
        raise ExtractError("Use a .docx, .pdf, .txt or .md file.")
    text = _tidy(text)
    if not text:
        raise ExtractError("No text found in that file (a scanned PDF has none: paste the text instead).")
    return text
