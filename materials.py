"""Slides presented in a meeting, used as reference when the report is written.

The text of each .pptx or .pdf is read once, when it is uploaded, and kept next to the
original. When the report is written, reference() turns that text into one block for the
prompt, shared fairly between files when it has to be shortened."""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

KINDS = {".pptx": "pptx", ".pdf": "pdf"}
MAX_FILES = 20                       # slide files per meeting
MAX_BYTES = 100 * 1024 * 1024        # per file; decks full of photos are large
MAX_UNPACKED = 600 * 1024 * 1024     # a .pptx is a zip; refuse ones that unpack to more than this
MAX_PAGES = 400                      # pages read from one PDF
LIMIT = 150_000                      # characters of slide text in one prompt, about 40,000 tokens
SMALL_CONTEXT_LIMIT = 6_000          # for writers with a short context (local and GPU models)

NO_TEXT = ("No text could be read from this file; it looks like pictures of slides. "
           "Upload the original .pptx, or export the slides from PowerPoint as PDF.")


def _clean(text: str) -> str:
    lines = (re.sub(r"[ \t ]+", " ", line).strip() for line in (text or "").splitlines())
    return "\n".join(line for line in lines if line)


def _number(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _shape_lines(shape) -> list[str]:
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    lines: list[str] = []
    if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
        for inner in shape.shapes:
            lines += _shape_lines(inner)
        return lines
    if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
        lines.append(shape.text_frame.text)
    if getattr(shape, "has_table", False) and shape.has_table:
        for row in shape.table.rows:
            cells = [_clean(cell.text).replace("\n", " ") for cell in row.cells]
            if any(cells):
                lines.append(" | ".join(cells))
    if getattr(shape, "has_chart", False) and shape.has_chart:
        # Chart values live inside the file, so the figures behind a bar chart can be read.
        try:
            chart = shape.chart
            if chart.has_title and chart.chart_title.has_text_frame:
                lines.append(f"Chart: {chart.chart_title.text_frame.text}")
            for plot in chart.plots:
                categories = [str(c) for c in plot.categories]
                for series in plot.series:
                    values = list(series.values)
                    pairs = ", ".join(f"{c} {_number(v)}" for c, v in zip(categories, values))
                    lines.append(f"{series.name}: {pairs}" if series.name else pairs)
        except Exception:  # an unusual chart should not stop the rest of the slide being read
            pass
    return lines


def _read_pptx(path: Path) -> list[str]:
    try:
        with zipfile.ZipFile(path) as archive:
            if sum(info.file_size for info in archive.infolist()) > MAX_UNPACKED:
                raise ValueError("This file is too large to read once unpacked.")
    except zipfile.BadZipFile:
        raise ValueError("This file could not be opened as a PowerPoint .pptx. "
                         "Open it in PowerPoint and save it again as .pptx or PDF.") from None
    from pptx import Presentation

    try:
        deck = Presentation(str(path))
    except Exception:
        raise ValueError("This file could not be opened as a PowerPoint .pptx. "
                         "Open it in PowerPoint and save it again as .pptx or PDF.") from None
    pages = []
    for slide in deck.slides:
        lines: list[str] = []
        title = slide.shapes.title
        if title is not None and title.has_text_frame:
            lines.append(title.text_frame.text)
        for shape in slide.shapes:
            if title is not None and shape.shape_id == title.shape_id:
                continue
            lines += _shape_lines(shape)
        if slide.has_notes_slide:
            notes = _clean(slide.notes_slide.notes_text_frame.text).replace("\n", " ")
            if notes:
                lines.append(f"Speaker notes: {notes}")
        pages.append(_clean("\n".join(lines)))
    return pages


def _read_pdf(path: Path) -> list[str]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ValueError("This PDF is password protected. Remove the password and upload it again.")
        pages = []
        for index, page in enumerate(reader.pages):
            if index >= MAX_PAGES:
                break
            pages.append(_clean(page.extract_text() or ""))
        return pages
    except ValueError:
        raise
    except Exception:
        raise ValueError("This file could not be opened as a PDF. Export the slides again and retry.") from None


def extract(path: Path) -> list[str]:
    """Text of each slide or page, in order. Raises ValueError with advice the user can act on."""
    path = Path(path)
    kind = KINDS.get(path.suffix.lower())
    if kind is None:
        raise ValueError("Upload a PowerPoint .pptx or PDF file. "
                         "Older .ppt decks can be saved as .pptx from PowerPoint.")
    pages = _read_pptx(path) if kind == "pptx" else _read_pdf(path)
    if not any(pages):
        raise ValueError(NO_TEXT)
    return pages


def words(pages: list[str]) -> int:
    return sum(len(page.split()) for page in pages)


def _render(item: dict, budget: int | None = None) -> str:
    unit = "Slide" if item["kind"] == "pptx" else "Page"
    count = len(item["pages"])
    head = f"=== {item['name']} ({count} {unit.lower()}{'' if count == 1 else 's'}) ==="
    lines, used, left_out = [head], len(head), 0
    for number, text in enumerate(item["pages"], 1):
        if not text:
            continue
        line = f"[{unit} {number}] {text}"
        if left_out or (budget is not None and used + 1 + len(line) > budget):
            left_out += 1
            continue
        lines.append(line)
        used += 1 + len(line)
    if left_out:
        lines.append(f"[{left_out} more {unit.lower()}{'' if left_out == 1 else 's'} left out: text limit reached]")
    return "\n".join(lines)


def reference(items: list[dict], limit: int = LIMIT) -> tuple[str, bool]:
    """One block of slide text for the prompt, and whether any of it had to be left out.

    items: [{"name", "kind", "pages"}]. When the whole text is too long, each file gets an
    equal share, and what a short file does not use goes to the longer ones."""
    full = [_render(item) for item in items]
    if sum(len(text) + 2 for text in full) <= limit:
        return "\n\n".join(full), False
    budgets: dict[int, int] = {}
    remaining = limit - 2 * len(full)
    pending = sorted(range(len(full)), key=lambda i: len(full[i]))
    while pending:
        share = remaining // len(pending)
        if len(full[pending[0]]) <= share:
            index = pending.pop(0)
            budgets[index] = len(full[index])
            remaining -= len(full[index])
        else:
            for index in pending:
                budgets[index] = share
            break
    texts = [full[i] if budgets[i] >= len(full[i]) else _render(items[i], budgets[i]) for i in range(len(full))]
    return "\n\n".join(texts), True
