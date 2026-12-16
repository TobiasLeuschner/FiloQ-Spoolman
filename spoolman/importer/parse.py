"""Reading CSV files and the values in their cells.

Spreadsheets in German write `1.234,5` and `31.12.2026`, English ones `1,234.5` and `12/31/2026`;
Excel picks `;` as the delimiter where the comma is the decimal separator. Everything here
accepts both, and a file-wide setting decides what cannot be told apart from one cell alone.
"""

# Parsing many spellings of the same value is branchy by nature.
# ruff: noqa: C901, PLR0912

import codecs
import csv
import io
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Final
from zoneinfo import ZoneInfo

MAX_BYTES: Final = 10 * 1024 * 1024
MAX_ROWS: Final = 50_000
MAX_COLUMNS: Final = 200
MAX_CELL: Final = 65_535

DELIMITERS: Final = (",", ";", "\t", "|")
ENCODINGS: Final = ("utf-8", "windows-1252", "iso-8859-1", "utf-16")
NUMBER_FORMATS: Final = ("auto", "de", "en")
DATE_FORMATS: Final = ("auto", "dmy", "mdy", "ymd")


class ParseError(ValueError):
    """A file or a cell that cannot be read."""


@dataclass
class Table:
    """A decoded CSV file."""

    encoding: str
    delimiter: str
    headers: list[str]
    rows: list[tuple[int, list[str]]]
    """(line number in the file, cells). Line numbers count the header as line 1."""


def decode(content: bytes, encoding: str | None = None) -> tuple[str, str]:
    """Decode the file, detecting the encoding unless one is given."""
    if len(content) > MAX_BYTES:
        raise ParseError(f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    if encoding and encoding != "auto":
        try:
            codecs.lookup(encoding)
        except LookupError:
            raise ParseError(f"Unknown encoding {encoding}.") from None
        try:
            text = content.decode(encoding)
        except UnicodeDecodeError as exc:
            raise ParseError(f"The file is not valid {encoding}: {exc.reason} at byte {exc.start}.") from None
        return text.removeprefix("﻿"), encoding
    if content.startswith(codecs.BOM_UTF8):
        return content[len(codecs.BOM_UTF8) :].decode("utf-8", errors="replace"), "utf-8"
    if content.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return content.decode("utf-16").removeprefix("﻿"), "utf-16"
    try:
        return content.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    # Excel on Windows saves "CSV" in the ANSI code page, which is windows-1252 in Western Europe.
    return content.decode("windows-1252", errors="replace"), "windows-1252"


def detect_delimiter(text: str) -> str:
    """Pick the delimiter that splits the first lines most consistently."""
    lines = [line for line in text.splitlines()[:20] if line.strip()]
    if not lines:
        return ","
    best, best_score = ",", -1.0
    for delimiter in DELIMITERS:
        counts = [len(next(csv.reader([line], delimiter=delimiter))) for line in lines]
        if counts[0] < 2:  # noqa: PLR2004
            continue
        consistent = sum(1 for c in counts if c == counts[0]) / len(counts)
        score = consistent * 100 + counts[0]
        if score > best_score:
            best, best_score = delimiter, score
    return best


def read(content: bytes, *, encoding: str | None = None, delimiter: str | None = None) -> Table:
    """Read a CSV file with a header row."""
    text, used_encoding = decode(content, encoding)
    if delimiter in (None, "", "auto"):
        delimiter = detect_delimiter(text)
    elif delimiter not in DELIMITERS:
        raise ParseError("The delimiter must be one of , ; tab |.")
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        headers = next(reader)
    except StopIteration:
        raise ParseError("The file is empty.") from None
    except csv.Error as exc:
        raise ParseError(f"Line 1: {exc}") from None
    headers = [h.strip() for h in headers]
    if len(headers) > MAX_COLUMNS:
        raise ParseError(f"The file has more than {MAX_COLUMNS} columns.")
    if not any(headers):
        raise ParseError("The first line must name the columns.")
    seen: set[str] = set()
    for header in headers:
        if header and header.casefold() in seen:
            raise ParseError(f"The column '{header}' appears twice.")
        seen.add(header.casefold())
    rows: list[tuple[int, list[str]]] = []
    try:
        for cells in reader:
            if not any(c.strip() for c in cells):
                continue
            if len(rows) >= MAX_ROWS:
                raise ParseError(f"The file has more than {MAX_ROWS} rows.")
            if any(len(c) > MAX_CELL for c in cells):
                raise ParseError(f"Line {reader.line_num}: a cell is longer than {MAX_CELL} characters.")
            rows.append((reader.line_num, [c.strip() for c in cells]))
    except csv.Error as exc:
        raise ParseError(f"Line {reader.line_num}: {exc}") from None
    return Table(encoding=used_encoding, delimiter=delimiter, headers=headers, rows=rows)


# Values.

_CURRENCY = re.compile(r"(?i)^(?:€|\$|£|¥|chf|eur|usd|gbp)\s*|\s*(?:€|\$|£|¥|chf|eur|usd|gbp)$")
_UNIT = re.compile(r"(?i)\s*(kg|g|mm|m)$")
_DE_THOUSANDS = re.compile(r"^-?\d{1,3}(\.\d{3})+(,\d+)?$")
_EN_THOUSANDS = re.compile(r"^-?\d{1,3}(,\d{3})+(\.\d+)?$")


def guess_number_format(samples: list[str]) -> str:
    """Decide de or en from cells that can only be read one way."""
    de = en = 0
    for sample in samples:
        s = _UNIT.sub("", _CURRENCY.sub("", sample.replace(" ", "").replace("\u00a0", "")))
        if "," in s and "." in s:
            if s.rfind(",") > s.rfind("."):
                de += 1
            else:
                en += 1
        elif "," in s:
            if _EN_THOUSANDS.match(s) and s.count(",") > 1:
                en += 1
            elif not _EN_THOUSANDS.match(s):
                de += 1
        elif s.count(".") > 1 and _DE_THOUSANDS.match(s):
            de += 1
        elif "." in s and not re.match(r"^-?\d{1,3}\.\d{3}$", s):
            # 1.234 could be either; 1.24 or 12.5 cannot.
            en += 1
    if de > en:
        return "de"
    return "en" if en else "auto"


def number(text: str, number_format: str = "auto") -> tuple[float, str | None]:
    """Read a number. Returns the value and the unit written after it (g, kg, m, mm), if any."""
    s = text.strip().replace("\u00a0", "").replace(" ", "").replace("'", "").replace("\u2019", "")
    s = _CURRENCY.sub("", s)
    unit_match = _UNIT.search(s)
    unit = unit_match.group(1).lower() if unit_match else None
    if unit_match:
        s = s[: unit_match.start()]
    if not s:
        raise ParseError(f"'{text}' is not a number.")
    if number_format == "de":
        s = s.replace(".", "").replace(",", ".")
    elif number_format == "en":
        s = s.replace(",", "")
    elif "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif s.count(",") > 1:
        s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    try:
        value = float(s)
    except ValueError:
        raise ParseError(f"'{text}' is not a number.") from None
    if not math.isfinite(value):
        raise ParseError(f"'{text}' is not a number.")
    return value, unit


def weight(text: str, number_format: str = "auto", default_unit: str = "g") -> float:
    """Read a weight in grams. `1,2 kg` and `1200 g` are both 1200."""
    value, unit = number(text, number_format)
    if unit in ("m", "mm"):
        raise ParseError(f"'{text}' is a length, not a weight.")
    if (unit or default_unit) == "kg":
        value *= 1000
    return value


def integer(text: str, number_format: str = "auto") -> int:
    """Read a whole number."""
    value, _ = number(text, number_format)
    if value != int(value):
        raise ParseError(f"'{text}' is not a whole number.")
    return int(value)


_TRUE: Final = {"1", "true", "yes", "y", "x", "ja", "j", "wahr", "on", "✓"}
_FALSE: Final = {"0", "false", "no", "n", "nein", "falsch", "off", "-"}


def boolean(text: str) -> bool:
    """Read yes or no, in English or German."""
    lowered = text.strip().casefold()
    if lowered in _TRUE:
        return True
    if lowered in _FALSE:
        return False
    raise ParseError(f"'{text}' is neither yes nor no.")


_DATE_PATTERNS: Final = {
    "dmy": ("%d.%m.%Y", "%d.%m.%y", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y"),
    "mdy": ("%m/%d/%Y", "%m/%d/%y", "%m-%d-%Y"),
    "ymd": ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"),
}
_TIME_SUFFIXES: Final = ("", " %H:%M", " %H:%M:%S", ", %H:%M", " %I:%M %p")


def date_time(text: str, date_format: str = "auto", zone: ZoneInfo | timezone = timezone.utc) -> datetime:
    """Read a date or a date and time. Returns naive UTC, like everything stored.

    A value without an offset is taken to be in `zone`. In auto mode, `01/02/2026` is read day
    first, as in most of the world; it is read month first only when the second number
    cannot be a month (`12/31/2026`).
    """
    s = text.strip()
    try:
        moment = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        moment = None
    if moment is None:
        orders = [date_format] if date_format in _DATE_PATTERNS else ["ymd", "dmy", "mdy"]
        if date_format == "auto" and re.match(r"^\d{1,2}/\d{1,2}/", s):
            first, second = (int(p) for p in s.split("/")[:2])
            if first <= 12 < second:  # noqa: PLR2004
                orders = ["mdy"]
        for order in orders:
            for pattern in _DATE_PATTERNS[order]:
                for suffix in _TIME_SUFFIXES:
                    try:
                        moment = datetime.strptime(s, pattern + suffix)  # noqa: DTZ007 - zone applied below
                    except ValueError:
                        continue
                    break
                if moment is not None:
                    break
            if moment is not None:
                break
    if moment is None:
        raise ParseError(f"'{text}' is not a date.")
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=zone)
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


_HEX: Final = re.compile(r"^#?([0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")


def color(text: str) -> str:
    """Read a colour as RRGGBB or RRGGBBAA, with or without #."""
    match = _HEX.match(text.strip())
    if match is None:
        raise ParseError(f"'{text}' is not a colour like #1A2B3C.")
    return match.group(1).upper()


def colors(text: str) -> str:
    """Read several colours, separated by commas, spaces or semicolons."""
    parts = [p for p in re.split(r"[,;\s]+", text.strip()) if p]
    return ",".join(color(p) for p in parts)


def items(text: str) -> list[str]:
    """Split a list cell: comma, semicolon or pipe separated."""
    return [p.strip() for p in re.split(r"[,;|]", text) if p.strip()]


def json_value(text: str) -> object:
    """Read a cell that holds a JSON value, as the exports write extra fields."""
    try:
        return json.loads(text)
    except ValueError:
        raise ParseError(f"'{text}' is not valid JSON.") from None
