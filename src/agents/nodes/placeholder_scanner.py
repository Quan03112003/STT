"""Deterministic scanner for free-form placeholders in Word templates.

This module deliberately has no LLM dependency. It only identifies candidate positions and
their nearby text; semantic naming and rejection belong to ``TemplateFieldParser``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from io import BytesIO

from docx import Document
from docx.text.paragraph import Paragraph

from src.core.logging import get_logger

logger = get_logger(__name__)

_PLACEHOLDER_RE = re.compile(r"[.…]{4,}|…{2,}|_{3,}|\[([^\]]{1,40})\]")
_ADJACENT_SEPARATOR_RE = re.compile(r"[\s/.,;:–—-]*")
_CONTEXT_CHARS = 80
_MAX_HITS = 60


@dataclass(frozen=True, slots=True)
class PlaceholderPosition:
    """Stable coordinates for locating a hit again inside the Word document."""

    para_index: int | None = None
    table_index: int | None = None
    row: int | None = None
    col: int | None = None
    run_index: int | None = None
    start: int | None = None
    end: int | None = None


@dataclass(frozen=True, slots=True)
class PlaceholderHit:
    raw: str
    context_truoc: str
    context_sau: str
    vi_tri: PlaceholderPosition
    goi_y: str | None = None


class PlaceholderScanner:
    """Find placeholder candidates in paragraphs and table cells using Python only."""

    def quet(self, docx_bytes: bytes) -> list[PlaceholderHit]:
        document = Document(BytesIO(docx_bytes))
        hits: list[PlaceholderHit] = []

        for para_index, paragraph in enumerate(document.paragraphs):
            hits.extend(self._quet_paragraph(paragraph, para_index=para_index))

        for table_index, table in enumerate(document.tables):
            for row_index, row in enumerate(table.rows):
                for col_index, cell in enumerate(row.cells):
                    for para_index, paragraph in enumerate(cell.paragraphs):
                        hits.extend(
                            self._quet_paragraph(
                                paragraph,
                                para_index=para_index,
                                table_index=table_index,
                                row=row_index,
                                col=col_index,
                            )
                        )

                    if cell.text.strip():
                        continue
                    label = self._nhan_o_trong(table, row_index, col_index)
                    if label:
                        hits.append(
                            PlaceholderHit(
                                raw="",
                                context_truoc=label[-_CONTEXT_CHARS:],
                                context_sau="",
                                vi_tri=PlaceholderPosition(
                                    table_index=table_index,
                                    row=row_index,
                                    col=col_index,
                                ),
                            )
                        )

        if len(hits) > _MAX_HITS:
            logger.warning(
                "PlaceholderScanner: phát hiện %s hit, cắt còn tối đa %s",
                len(hits),
                _MAX_HITS,
            )
            return hits[:_MAX_HITS]
        return hits

    def _quet_paragraph(
        self,
        paragraph: Paragraph,
        *,
        para_index: int,
        table_index: int | None = None,
        row: int | None = None,
        col: int | None = None,
    ) -> list[PlaceholderHit]:
        text = paragraph.text
        hits: list[PlaceholderHit] = []
        run_offset = 0

        for run_index, run in enumerate(paragraph.runs):
            matches = self._gop_khop_lien_ke(run.text)
            for start, end, raw, goi_y in matches:
                absolute_start = run_offset + start
                absolute_end = run_offset + end
                if not self._co_nhan_gan(text[:absolute_start]):
                    continue
                hits.append(
                    PlaceholderHit(
                        raw=raw,
                        context_truoc=text[
                            max(0, absolute_start - _CONTEXT_CHARS) : absolute_start
                        ],
                        context_sau=text[
                            absolute_end : absolute_end + _CONTEXT_CHARS
                        ],
                        vi_tri=PlaceholderPosition(
                            para_index=para_index,
                            table_index=table_index,
                            row=row,
                            col=col,
                            run_index=run_index,
                            start=start,
                            end=end,
                        ),
                        goi_y=goi_y,
                    )
                )
            run_offset += len(run.text)
        return hits

    @staticmethod
    def _co_nhan_gan(text_truoc: str) -> bool:
        gan = text_truoc[-_CONTEXT_CHARS:]
        colon_index = gan.rfind(":")
        if colon_index < 0:
            return False
        nhan = gan[:colon_index].strip()
        return len(nhan) >= 3

    @staticmethod
    def _gop_khop_lien_ke(text: str) -> list[tuple[int, int, str, str | None]]:
        matches = list(_PLACEHOLDER_RE.finditer(text))
        if not matches:
            return []

        groups: list[list[re.Match[str]]] = [[matches[0]]]
        for match in matches[1:]:
            previous = groups[-1][-1]
            between = text[previous.end() : match.start()]
            if _ADJACENT_SEPARATOR_RE.fullmatch(between):
                groups[-1].append(match)
            else:
                groups.append([match])

        result: list[tuple[int, int, str, str | None]] = []
        for group in groups:
            start = group[0].start()
            end = group[-1].end()
            hints = [match.group(1).strip() for match in group if match.group(1)]
            result.append((start, end, text[start:end], hints[0] if hints else None))
        return result

    @staticmethod
    def _nhan_o_trong(table, row: int, col: int) -> str | None:
        if col > 0:
            left = table.cell(row, col - 1).text.strip()
            if left:
                return left
        if row > 0:
            above = table.cell(row - 1, col).text.strip()
            if above:
                return above
        return None
