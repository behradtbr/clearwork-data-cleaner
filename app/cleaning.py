"""Streaming, explicit, auditable CSV transformations. No inferred destructive rules."""
import csv
import hashlib
import json
import re
import sqlite3
import unicodedata
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_ROWS = 1_000_000
MAX_COLUMNS = 200
MAX_CELL = 65_536
csv.field_size_limit(MAX_CELL)


class ColumnRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    column: str = Field(min_length=1, max_length=200)
    kind: Literal["text", "number"] = "text"
    trim: bool = True
    collapse_spaces: bool = False
    case: Literal["preserve", "lower", "upper", "title"] = "preserve"
    unicode_normalize: bool = False
    fill_missing: str | None = Field(default=None, max_length=1000)
    invalid: Literal["keep", "blank", "reject"] = "keep"
    minimum: Decimal | None = None
    maximum: Decimal | None = None

    @model_validator(mode="after")
    def valid_bounds(self):
        for value in (self.minimum, self.maximum):
            if value is not None and not value.is_finite():
                raise ValueError("Bounds must be finite")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("Minimum exceeds maximum")
        return self


class Recipe(BaseModel):
    model_config = ConfigDict(extra="forbid")
    columns: list[ColumnRule] = Field(default_factory=list, max_length=MAX_COLUMNS)
    deduplicate: bool = False
    drop_empty_rows: bool = False
    safe_export: bool = True

    @model_validator(mode="after")
    def unique_columns(self):
        if len({r.column for r in self.columns}) != len(self.columns):
            raise ValueError("Duplicate column rules")
        return self


def read_rows(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        headers = next(reader, None)
        if not headers or any(not h.strip() or len(h) > 200 for h in headers):
            raise ValueError("CSV needs nonempty headers, each at most 200 characters")
        if len(headers) > MAX_COLUMNS or len(set(headers)) != len(headers):
            raise ValueError("CSV headers must be unique, at most 200 columns")
        yield headers
        for index, row in enumerate(reader, 1):
            if index > MAX_ROWS:
                raise ValueError("CSV exceeds 1,000,000 rows")
            if len(row) != len(headers):
                raise ValueError(f"Row {index + 1}: expected {len(headers)} cells, got {len(row)}")
            if any(len(value.encode("utf-8")) > MAX_CELL for value in row):
                raise ValueError(f"Row {index + 1}: cells must be at most 64 KiB UTF-8")
            yield row


def parse_number(value: str) -> Decimal:
    value = value.strip()
    # Avoid guessing decimal commas; only explicitly grouped thousands are accepted.
    if not re.fullmatch(r"[+-]?[$€£]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", value):
        raise ValueError("Invalid numeric value")
    value = re.sub(r"[$€£,]", "", value)
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("Invalid numeric value") from exc
    if not result.is_finite():
        raise ValueError("Numeric value must be finite")
    return result


def profile(path: Path) -> dict:
    rows = read_rows(path)
    headers = next(rows)
    stats = [{"name": h, "missing": 0, "numeric": 0, "nonempty": 0} for h in headers]
    preview, count = [], 0
    for row in rows:
        count += 1
        if len(preview) < 20:
            preview.append(row)
        for stat, value in zip(stats, row):
            if not value.strip():
                stat["missing"] += 1
            else:
                stat["nonempty"] += 1
                try:
                    parse_number(value)
                    stat["numeric"] += 1
                except ValueError:
                    pass
    return {"headers": headers, "rows": count, "columns": stats, "preview": preview}


def transform(value: str, rule: ColumnRule, issues: dict) -> str:
    if rule.unicode_normalize:
        value = unicodedata.normalize("NFKC", value)
    if rule.trim:
        value = value.strip()
    if rule.collapse_spaces:
        value = re.sub(r"\s+", " ", value)
    if not value.strip() and rule.fill_missing is not None:
        value = rule.fill_missing
    if not value.strip():
        return value
    if rule.kind == "text":
        if rule.case != "preserve":
            value = getattr(value, rule.case)()
        return value
    try:
        number = parse_number(value)
        if (rule.minimum is not None and number < rule.minimum) or (rule.maximum is not None and number > rule.maximum):
            issues["out_of_range"] += 1
            return value
        return format(number, "f")
    except ValueError:
        issues["invalid_numeric"] += 1
        if rule.invalid == "reject":
            raise ValueError(f"Invalid numeric value in column {rule.column!r}; run rejected")
        return "" if rule.invalid == "blank" else value


def escape_formula(value: str) -> str:
    if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        # Valid signed decimals are safe numeric spreadsheet cells.
        if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", value):
            return value
        return "'" + value
    return value


def clean(source: Path, target: Path, recipe: Recipe) -> dict:
    rows = read_rows(source)
    headers = next(rows)
    rules = {r.column: r for r in recipe.columns}
    unknown = set(rules) - set(headers)
    if unknown:
        raise ValueError("Unknown columns: " + ", ".join(sorted(unknown)))
    report = {"input_rows": 0, "output_rows": 0, "duplicates_removed": 0, "empty_rows_removed": 0,
              "changed_cells": 0, "formula_cells_escaped": 0, "invalid_numeric": 0, "out_of_range": 0,
              "recipe": recipe.model_dump(mode="json"), "preview": [], "headers": headers}
    dedup_path = target.with_suffix(".dedup.sqlite")
    connection = sqlite3.connect(dedup_path)
    try:
        connection.execute("PRAGMA journal_mode=OFF")
        connection.execute("CREATE TABLE seen (value TEXT PRIMARY KEY) WITHOUT ROWID")
        with target.open("w", encoding="utf-8", newline="") as output:
            writer = csv.writer(output)
            writer.writerow([escape_formula(h) if recipe.safe_export else h for h in headers])
            for row in rows:
                report["input_rows"] += 1
                result = [transform(v, rules[h], report) if h in rules else v for h, v in zip(headers, row)]
                report["changed_cells"] += sum(a != b for a, b in zip(row, result))
                if recipe.drop_empty_rows and all(not v.strip() for v in result):
                    report["empty_rows_removed"] += 1
                    continue
                if recipe.deduplicate:
                    # Store the full canonical row: no probabilistic hash collisions.
                    added = connection.execute("INSERT OR IGNORE INTO seen VALUES (?)", (json.dumps(result, ensure_ascii=False),)).rowcount
                    if not added:
                        report["duplicates_removed"] += 1
                        continue
                if recipe.safe_export:
                    escaped = [escape_formula(v) for v in result]
                    report["formula_cells_escaped"] += sum(a != b for a, b in zip(result, escaped))
                    result = escaped
                writer.writerow(result)
                report["output_rows"] += 1
                if len(report["preview"]) < 20:
                    report["preview"].append(result)
        report["output_sha256"] = file_hash(target)
        return report
    except Exception:
        target.unlink(missing_ok=True)
        raise
    finally:
        connection.close()
        dedup_path.unlink(missing_ok=True)


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
