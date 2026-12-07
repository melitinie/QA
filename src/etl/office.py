"""Извлечение текста из офисных файлов: docx/docm (python-docx), doc (Word COM), xls (xlrd)."""
from __future__ import annotations

from pathlib import Path

from .parsers import ParsingError

_NS_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _extract_ooxml_zip_text(path: Path) -> str:
    """Резервный парсер OOXML (docm и т.п.) без валидации content-type."""
    import zipfile
    from xml.etree import ElementTree as ET

    def q(tag: str) -> str:
        return f"{{{_NS_W}}}{tag}"

    try:
        with zipfile.ZipFile(path) as zf:
            xml_bytes = zf.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError, OSError) as exc:
        raise ParsingError(f"Failed to open {path}: {exc}") from exc

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ParsingError(f"Invalid XML in {path}: {exc}") from exc

    body = root.find(q("body"))
    if body is None:
        raise ParsingError(f"No <w:body> in {path}")

    def paragraph_text(element) -> str:
        return "".join(node.text or "" for node in element.iter(q("t"))).strip()

    blocks: list[str] = []
    for child in body:
        if child.tag == q("p"):
            text = paragraph_text(child)
            if text:
                blocks.append(text)
        elif child.tag == q("tbl"):
            for tr in child.iter(q("tr")):
                cells: list[str] = []
                for tc in tr.iter(q("tc")):
                    cell = " ".join(
                        paragraph_text(p) for p in tc.iter(q("p")) if paragraph_text(p)
                    ).strip()
                    if cell:
                        cells.append(cell)
                if cells:
                    blocks.append(" | ".join(cells))
    return "\n".join(blocks)


def extract_docx_text(path: Path) -> str:
    """docx и docm (OOXML) -> текст с учётом вложенных таблиц в порядке документа."""
    try:
        import docx
        from docx.oxml.ns import qn
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError as exc:  # pragma: no cover
        raise ParsingError("python-docx is not installed") from exc

    try:
        document = docx.Document(str(path))
    except Exception:  # noqa: BLE001 - любой сбой python-docx -> zip-парсер
        return _extract_ooxml_zip_text(path)

    blocks: list[str] = []
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            text = Paragraph(child, document).text.strip()
            if text:
                blocks.append(text)
        elif child.tag == qn("w:tbl"):
            table = Table(child, document)
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells]
                row_text = " | ".join(c for c in cells if c)
                if row_text:
                    blocks.append(row_text)
    return "\n".join(blocks)


class WordComBatch:
    """Пакетное извлечение текста из legacy .doc через Word COM (одна сессия)."""

    def __init__(self) -> None:
        self._app: object | None = None

    def _ensure_app(self):
        if self._app is None:
            try:
                import win32com.client
            except ImportError as exc:  # pragma: no cover
                raise ParsingError("pywin32 is not installed") from exc
            app = win32com.client.Dispatch("Word.Application")
            app.Visible = False
            app.DisplayAlerts = 0
            self._app = app
        return self._app

    def extract(self, path: Path) -> str:
        app = self._ensure_app()
        doc = app.Documents.Open(str(path.resolve()), ReadOnly=True)
        try:
            paragraphs = [p.Range.Text.rstrip("\r\x07\n") for p in doc.Paragraphs]
        except Exception as exc:
            raise ParsingError(f"Failed to extract text from {path}: {exc}") from exc
        finally:
            doc.Close(False)
        return "\n".join(text for text in paragraphs if text.strip())

    def close(self) -> None:
        if self._app is not None:
            try:
                self._app.Quit()
            finally:
                self._app = None


def extract_xls_text(path: Path) -> str:
    """xls (BIFF) -> текст по листам и ячейкам (xlrd)."""
    try:
        import xlrd
    except ImportError as exc:  # pragma: no cover
        raise ParsingError("xlrd is not installed") from exc

    try:
        workbook = xlrd.open_workbook(str(path))
    except Exception as exc:
        raise ParsingError(f"Failed to open {path}: {exc}") from exc

    blocks: list[str] = []
    for sheet in workbook.sheets():
        rows: list[str] = []
        for row_index in range(sheet.nrows):
            values = [str(value).strip() for value in sheet.row_values(row_index)]
            row_text = " | ".join(value for value in values if value)
            if row_text:
                rows.append(row_text)
        if rows:
            blocks.append(f"[Лист: {sheet.name}]")
            blocks.extend(rows)
    return "\n".join(blocks)


def ocr_pdf_text(path: Path, dpi: int = 300) -> str:
    """OCR скана (PDF без текстового слоя) через Windows.Media.Ocr (WinRT).

    Использует встроенный в Windows движок распознавания (русский язык),
    PyMuPDF для рендера страниц и PIL для авто-контраста перед распознаванием.
    """
    import asyncio
    import io

    try:
        import fitz
        from PIL import Image, ImageOps
        from winrt.windows.graphics.imaging import BitmapDecoder
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import (
            DataWriter,
            InMemoryRandomAccessStream,
        )
    except ImportError as exc:  # pragma: no cover
        raise ParsingError("OCR deps (pymupdf, pillow, winrt) are not installed") from exc

    async def _ocr_png(png_bytes: bytes, engine) -> str:
        stream = InMemoryRandomAccessStream()
        writer = DataWriter(stream)
        writer.write_bytes(png_bytes)
        await writer.store_async()
        stream.seek(0)
        decoder = await BitmapDecoder.create_async(stream)
        bitmap = await decoder.get_software_bitmap_async()
        result = await engine.recognize_async(bitmap)
        return "\n".join(line.text for line in result.lines)

    async def _ocr_pages() -> str:
        engine = None
        for lang in OcrEngine.available_recognizer_languages:
            if lang.language_tag.lower().startswith("ru"):
                engine = OcrEngine.try_create_from_language(lang)
                break
        if engine is None:
            engine = OcrEngine.try_create_from_user_profile_languages()
        pages: list[str] = []
        document = fitz.open(str(path))
        try:
            for page in document:
                pix = page.get_pixmap(dpi=dpi)
                img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("L")
                img = ImageOps.autocontrast(img)
                buffer = io.BytesIO()
                img.save(buffer, format="PNG")
                text = await _ocr_png(buffer.getvalue(), engine)
                if text.strip():
                    pages.append(text)
        finally:
            document.close()
        return "\n\n".join(pages)

    try:
        return asyncio.run(_ocr_pages())
    except Exception as exc:
        raise ParsingError(f"OCR failed for {path}: {exc}") from exc