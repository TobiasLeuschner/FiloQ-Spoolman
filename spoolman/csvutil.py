"""CSV output shared by every export: history, statistics, records.

Every cell goes through spoolman.export.escape_csv_value, so text that a spreadsheet would run
as a formula is neutralised (CWE-1236). German Excel expects a semicolon and, to read UTF-8, a
byte order mark; ``delimiter=semicolon`` and ``bom=true`` give it both.
"""

import csv
import io
from collections.abc import AsyncIterable, AsyncIterator, Iterable, Sequence
from datetime import datetime
from typing import Any, Final

from fastapi.responses import StreamingResponse

from spoolman.export import escape_csv_value

DELIMITERS: Final = {"comma": ",", "semicolon": ";", "tab": "\t"}
BOM: Final = "﻿"


def _cell(value: Any) -> Any:  # noqa: ANN401
    if isinstance(value, datetime):
        return value.isoformat() + ("Z" if value.tzinfo is None else "")
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return round(value, 4)
    return escape_csv_value(value)


def _line(row: Sequence[Any], delimiter: str) -> str:
    buffer = io.StringIO()
    csv.writer(buffer, delimiter=delimiter, lineterminator="\r\n").writerow([_cell(v) for v in row])
    return buffer.getvalue()


async def _lines(
    header: Sequence[str],
    rows: AsyncIterable[Sequence[Any]] | Iterable[Sequence[Any]],
    delimiter: str,
    bom: bool,  # noqa: FBT001
) -> AsyncIterator[str]:
    yield (BOM if bom else "") + _line(header, delimiter)
    if hasattr(rows, "__aiter__"):
        async for row in rows:  # type: ignore[union-attr]
            yield _line(row, delimiter)
    else:
        for row in rows:  # type: ignore[union-attr]
            yield _line(row, delimiter)


def response(
    filename: str,
    header: Sequence[str],
    rows: AsyncIterable[Sequence[Any]] | Iterable[Sequence[Any]],
    *,
    delimiter: str = "comma",
    bom: bool = False,
) -> StreamingResponse:
    """Stream rows as a CSV download."""
    separator = DELIMITERS.get(delimiter, ",")
    safe_name = "".join(ch for ch in filename if ch.isalnum() or ch in "-_.") or "export.csv"
    return StreamingResponse(
        _lines(header, rows, separator, bom),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
    )
