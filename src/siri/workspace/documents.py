"""Read document content without running embedded code or resolving linked resources."""

from __future__ import annotations

import re
import struct
from io import BytesIO
from zipfile import ZipFile

from bs4 import BeautifulSoup
from defusedxml.ElementTree import fromstring

DOCUMENTS = {"doc", "docx", "xlsx", "xls", "pptx", "pdf", "html", "htm"}
MAX_TEXT = 1_000_000


def html_text(data: bytes) -> str:
    soup = BeautifulSoup(data, "html.parser")
    for el in soup.select("script,style,template,noscript,iframe,svg,object,[hidden]"):
        el.decompose()
    return soup.get_text("\n", strip=True)


def _check_archive(data: bytes) -> None:
    with ZipFile(BytesIO(data)) as z:
        entries = z.infolist()
        if len(entries) > 3000 or sum(e.file_size for e in entries) > 32 * 1024**2:
            raise ValueError("Expanded document is too large.")
        if any(e.flag_bits & 1 for e in entries):
            raise ValueError("Unlock the document first.")


def _office(data: bytes, ext: str) -> str:
    _check_archive(data)
    rows = []
    with ZipFile(BytesIO(data)) as z:
        if ext == "docx":
            names = ["word/document.xml"]
        else:
            names = sorted(
                (n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                key=lambda s: int(re.findall(r"\d+", s)[0]),
            )
            if (
                "ppt/presentation.xml" in z.namelist()
                and "ppt/_rels/presentation.xml.rels" in z.namelist()
            ):
                rels = {
                    x.get("Id"): "ppt/" + x.get("Target", "")
                    for x in fromstring(z.read("ppt/_rels/presentation.xml.rels"))
                }
                slide_ids = fromstring(z.read("ppt/presentation.xml")).findall(".//{*}sldId")
                ordered = [
                    rels.get(
                        s.get(
                            "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
                        )
                    )
                    for s in slide_ids
                ]
                if ordered and set(ordered) == set(names):
                    names = [n for n in ordered if isinstance(n, str)]
        for num, name in enumerate(names, 1):
            for j, para in enumerate(fromstring(z.read(name)).iterfind(".//{*}p"), 1):
                line = "".join(t.text or "" for t in para.iterfind(".//{*}t")).strip()
                if line:
                    locator = f"Slide {num}" if ext == "pptx" else f"Paragraph {j}"
                    rows.append(f"{locator} · {line}")
    return "\n".join(rows)


def _doc(data: bytes) -> str:
    """Word 97–2003 main story. Read the FIB and CLX piece table from the compound file."""
    from olefile import OleFileIO

    with OleFileIO(BytesIO(data)) as ole:
        word = ole.openstream("WordDocument").read()
        flags = struct.unpack_from("<H", word, 10)[0]
        if flags & 0x8100 or word[:2] != b"\xec\xa5":
            raise ValueError("Encrypted or unsupported Word document.")
        content_len = struct.unpack_from("<I", word, 76)[0]
        table = ole.openstream("1Table" if flags & 512 else "0Table").read()
        start, size = struct.unpack_from("<II", word, 418)
        clx = table[start : start + size]
        i = 0
        while clx[i] == 1:
            i += 3 + struct.unpack_from("<H", clx, i + 1)[0]
        if clx[i] != 2:
            raise ValueError("Missing Word text index.")
        length = struct.unpack_from("<I", clx, i + 1)[0]
        pieces = clx[i + 5 : i + 5 + length]
        n = (length - 4) // 12
        if length != len(pieces) or n < 1 or n > 50000 or content_len > MAX_TEXT:
            raise ValueError("Invalid Word text index.")
        parts = []
        for k in range(n):
            first, last = struct.unpack_from("<II", pieces, 4 * k)
            if first >= content_len:
                break
            pos = struct.unpack_from("<I", pieces, 4 * (n + 1) + 8 * k + 2)[0]
            compressed = bool(pos & 0x40000000)
            offset = (pos & 0x3FFFFFFF) // (2 if compressed else 1)
            count = (min(last, content_len) - first) * (1 if compressed else 2)
            if count < 0 or offset + count > len(word):
                raise ValueError("Invalid Word text offset.")
            parts.append(
                word[offset : offset + count].decode(
                    "cp1252" if compressed else "utf-16le", errors="replace"
                )
            )
        return re.sub(
            r"[\x00-\x08\x0b-\x1f]", " ", "".join(parts).replace("\r", "\n").replace("\x07", "\t")
        )


def _workbook(data: bytes) -> str:
    from python_calamine import CalamineWorkbook

    if data.startswith(b"PK"):
        _check_archive(data)
    book = CalamineWorkbook.from_filelike(BytesIO(data))
    rows = []
    for title in book.sheet_names:
        sheet = book.get_sheet_by_name(title)
        if sheet.width * sheet.height > 300000:
            raise ValueError("Sheet is too large.")
        r, c = sheet.start or (0, 0)
        for i, row in enumerate(sheet.to_python(), r + 1):
            cells = []
            for j, value in enumerate(row, c + 1):
                if value == "" or value is None:
                    continue
                col = ""
                while j:
                    j, d = divmod(j - 1, 26)
                    col = chr(65 + d) + col
                cells.append(f"{col}{i}={value}")
            if cells:
                rows.append(f"{title} · " + " | ".join(cells))
    return "\n".join(rows)


def _pdf(data: bytes) -> str:
    import pypdfium2 as pdf

    from siri.workspace.media import frame_text

    pages = []
    with pdf.PdfDocument(data) as book:
        if len(book) > 500:
            raise ValueError("PDF exceeds 500 pages.")
        for num, page in enumerate(book, 1):
            text = page.get_textpage().get_text_bounded().strip()
            if not text:
                scale = min(2.0, 1600 / max(page.get_size()))
                image = page.render(scale=scale).to_pil()
                text = frame_text(image)[0]
            if text:
                pages.append(f"Page {num} · {text}")
            page.close()
    return "\n".join(pages)


def document(data: bytes, ext: str) -> str:
    if ext in {"html", "htm"}:
        return html_text(data)
    if ext in {"docx", "pptx"}:
        return _office(data, ext)
    if ext in {"xls", "xlsx"}:
        return _workbook(data)
    if ext == "doc":
        return _doc(data)
    if ext == "pdf":
        return _pdf(data)
    raise ValueError("Unsupported document.")
