"""Turn a messy file into clean, typed tables.

Steps: read cells as raw text -> find the header -> clean names -> infer types.
"""
import csv
import io
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

import pandas as pd

NULLS = {"", "n/a", "na", "null", "none", "nan", "nat", "-", "--", "#n/a", "missing"}
# A column gets a type when at least this share of its values fit it.
TYPE_THRESHOLD = 0.9
NUMBER = re.compile(r"^(\()?([-+])?([$€£])?\s*([-+])?(\d{1,3}(?:,\d{3})+|\d+)?(\.\d+)?\s*(%|[A-Za-z]{1,8})?(\))?$")
DATE_FORMATS = [
    "%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%m/%d/%y", "%d/%m/%y", "%Y/%m/%d",
    "%m-%d-%Y", "%d-%m-%Y", "%d-%b-%Y", "%d %b %Y", "%b %d, %Y", "%B %d, %Y", "%d %B %Y",
]
TIME_FORMATS = ["%H:%M:%S", "%H:%M", "%I:%M %p", "%H:%M:%S.%f"]
TIMESTAMP_FORMATS = [f"{d}{sep}{t}" for d in DATE_FORMATS for sep in (" ", "T") for t in TIME_FORMATS]


class IngestError(ValueError):
    """The file can't be read; the message is safe to show the user."""


@dataclass
class Column:
    name: str
    original: str
    type: str
    nulls: int
    samples: list[str]
    unit: str = ""
    notes: list[str] = field(default_factory=list)


@dataclass
class Table:
    name: str
    columns: list[Column]
    rows: list[list[str | None]]  # canonical text, ready to CAST to each column type
    notes: list[str] = field(default_factory=list)


def ingest(filename: str, data: bytes) -> list[Table]:
    stem, _, ext = filename.rpartition(".")
    ext = ext.lower()
    if ext in ("csv", "tsv", "txt"):
        grids = {stem: _read_delimited(data)}
    elif ext in ("xlsx", "xlsm"):
        grids = _read_excel(stem, data)
    elif ext in ("json", "jsonl", "ndjson"):
        grids = {stem: _read_json(data)}
    else:
        raise IngestError("Unsupported file type. Use CSV, TSV, TXT, XLSX, JSON or JSONL.")

    tables, used = [], set()
    for name, grid in grids.items():
        table = _build_table(_unique(_snake(name, "data"), used), grid)
        if table:
            tables.append(table)
    if not tables:
        raise IngestError("No rows of data were found in this file.")
    return tables


# ---------- Reading ----------

def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _read_delimited(data: bytes) -> list[list[str]]:
    text = _decode(data)

    def parse(delimiter):
        return list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))

    def score(delimiter):
        # The right delimiter gives many rows with the same width, more than one cell wide.
        widths = Counter(len(r) for r in parse(delimiter)[:200] if len(r) > 1)
        if not widths:
            return (0, 0)
        width, count = widths.most_common(1)[0]
        return (count, width)

    try:
        return parse(max(",;\t|", key=score))
    except csv.Error as error:
        raise IngestError(f"Could not parse this file: {error}") from error


def _read_excel(stem: str, data: bytes) -> dict[str, list[list[str]]]:
    try:
        sheets = pd.read_excel(io.BytesIO(data), sheet_name=None, header=None, dtype=object)
    except Exception as error:
        raise IngestError("Could not open this Excel file. It may be damaged or password-protected.") from error
    return {
        (stem if len(sheets) == 1 else str(name)): [[_text(v) for v in row] for row in df.itertuples(index=False)]
        for name, df in sheets.items()
    }


def _read_json(data: bytes) -> list[list[str]]:
    text = _decode(data)
    try:
        try:
            content = json.loads(text)
        except json.JSONDecodeError:
            content = [json.loads(line) for line in text.splitlines() if line.strip()]
    except json.JSONDecodeError as error:
        raise IngestError(f"This is not valid JSON: {error}") from error
    if isinstance(content, dict):  # e.g. {"results": [...]}
        lists = [v for v in content.values() if isinstance(v, list) and v and isinstance(v[0], dict)]
        content = max(lists, key=len) if lists else [content]
    if not isinstance(content, list) or not all(isinstance(r, dict) for r in content):
        raise IngestError("JSON must be a list of objects.")
    df = pd.json_normalize(content).astype(object)
    return [list(df.columns)] + [[_text(v) for v in row] for row in df.itertuples(index=False)]


def _text(value) -> str:
    if isinstance(value, (list, dict)):
        return json.dumps(value)
    if value is None or pd.isna(value):
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d" if value.time() == datetime.min.time() else "%Y-%m-%d %H:%M:%S")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


# ---------- Structure ----------

def _build_table(name: str, grid: list[list[str]]) -> Table | None:
    grid = [[str(c).strip() for c in row] for row in grid]
    grid = [row for row in grid if any(row)]
    if not grid:
        return None
    width = max(len(row) for row in grid)
    grid = [row + [""] * (width - len(row)) for row in grid]
    notes = []

    # Title lines above the real table have fewer filled cells than a typical row.
    typical = Counter(sum(map(bool, row)) for row in grid[:200]).most_common(1)[0][0]
    start = next(i for i, row in enumerate(grid) if sum(map(bool, row)) >= 0.7 * typical)
    if start:
        notes.append(f"Skipped {start} line(s) above the table.")
    if _looks_like_header(grid[start]):
        header, rows = grid[start], grid[start + 1:]
    else:
        header, rows = [""] * width, grid[start:]
        notes.append("No header row found, so columns are numbered.")

    repeated = len(rows)
    rows = [row for row in rows if row != header]
    if repeated != len(rows):
        notes.append(f"Removed {repeated - len(rows)} repeated header row(s).")
    if not rows:
        return None
    duplicates = len(rows) - len({tuple(row) for row in rows})
    if duplicates:
        notes.append(f"{duplicates} exact duplicate row(s) were kept.")

    columns, cells, used = [], [], set()
    for i in range(width):
        values = [None if row[i].lower() in NULLS else row[i] for row in rows]
        if not header[i] and not any(values):
            continue
        column, clean = _infer(values)
        column.original = header[i]
        column.name = _unique(_snake(header[i], f"column_{i + 1}"), used)
        columns.append(column)
        cells.append(clean)
    return Table(name, columns, [list(row) for row in zip(*cells)], notes)


def _looks_like_header(row: list[str]) -> bool:
    is_year = re.compile(r"^(19|20)\d\d$").match
    return not any(cell and not is_year(cell) and (_number(cell) or _date(cell)) for cell in row)


def _snake(text: str, fallback: str) -> str:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)
    text = re.sub(r"\W+", "_", text).strip("_").lower()
    if not text:
        return fallback
    return f"c_{text}" if text[0].isdigit() else text


def _unique(name: str, used: set[str]) -> str:
    candidate, n = name, 2
    while candidate in used:
        candidate, n = f"{name}_{n}", n + 1
    used.add(candidate)
    return candidate


# ---------- Types ----------

def _infer(values: list[str | None]) -> tuple[Column, list[str | None]]:
    present = [v for v in values if v is not None]
    column = Column("", "", "VARCHAR", len(values) - len(present), [])
    clean = values
    for attempt in (_as_boolean, _as_number, _as_date):
        result = attempt(present)
        if not result:
            continue
        type_, converted, unit = result
        bad = [v for v, c in zip(present, converted) if c is None]
        if len(bad) > (1 - TYPE_THRESHOLD) * len(present):
            continue
        column.type, column.unit = type_, unit
        if bad:
            column.notes.append(f"{len(bad)} value(s) did not fit and became empty, e.g. {bad[0]!r}")
        remaining = iter(converted)
        clean = [None if v is None else next(remaining) for v in values]
        break
    column.samples = [v[:60] for v in dict.fromkeys(v for v in clean if v is not None)][:5]
    return column, clean


def _as_boolean(values):
    words = {"yes": "true", "true": "true", "no": "false", "false": "false"}
    letters = {"y": "true", "t": "true", "n": "false", "f": "false"}
    seen = {v.lower() for v in values}
    # A lone "Y" or "F" is more likely a code than a flag, so letters need both values.
    if seen and (seen <= words.keys() or (len(seen) > 1 and seen <= words.keys() | letters.keys())):
        return "BOOLEAN", [{**words, **letters}[v.lower()] for v in values], ""
    return None


def _number(text: str) -> tuple[str, str] | None:
    """'($1,200.50)' -> ('-1200.50', '$'); '45 min' -> ('45', 'min')."""
    m = NUMBER.match(text)
    if not m or not (m[5] or m[6]) or bool(m[1]) != bool(m[8]) or (m[3] and m[7]):
        return None
    sign = "-" if m[1] or "-" in (m[2], m[4]) else ""
    return sign + (m[5] or "0").replace(",", "") + (m[6] or ""), m[3] or m[7] or ""


def _as_number(values):
    if not values:
        return None
    # Leading zeros mean an identifier, such as a ZIP code, not a quantity.
    if any(re.match(r"^0\d+$", v) for v in values):
        return None
    parsed = [_number(v) for v in values]
    units = {p[1] for p in parsed if p and p[1]}
    if len(units) > 1:  # Mixed units ($ and €, or min and hr) can't be compared safely.
        return None
    converted = [p[0] if p else None for p in parsed]
    numbers = [c for c in converted if c is not None]
    is_integer = all("." not in n and len(n) < 18 for n in numbers)
    return "BIGINT" if is_integer else "DOUBLE", converted, next(iter(units), "")


def _parse(text: str, formats: list[str]) -> datetime | None:
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass
    return None


def _date(text: str) -> datetime | None:
    return _parse(text, DATE_FORMATS) or _parse(text, TIMESTAMP_FORMATS)


def _as_date(values):
    if not values:
        return None
    sample = values[:200]
    for type_, formats, out in (("DATE", DATE_FORMATS, "%Y-%m-%d"),
                                ("TIMESTAMP", TIMESTAMP_FORMATS, "%Y-%m-%d %H:%M:%S")):
        # Try the format that fits most values first: 25/12/2026 elsewhere in the
        # column tells us that 03/04/2026 is day-first.
        hits = {f: sum(_parse(v, [f]) is not None for v in sample) for f in formats}
        ranked = sorted((f for f in formats if hits[f]), key=lambda f: -hits[f])
        if not ranked:
            continue
        parsed = [_parse(v, ranked) for v in values]
        if sum(p is not None for p in parsed) >= TYPE_THRESHOLD * len(values):
            return type_, [p.strftime(out) if p else None for p in parsed], ""
    return None
