"""The shared-database rules of ADR 0005, checked on every migration after the baseline (034): Submissions and the
LOS share one schema, so a migration may add tables and columns but may not take away or change what is there.

Refused, on a table created by an earlier migration:
- DROP TABLE, DROP COLUMN, a rename (sp_rename);
- ALTER COLUMN (narrowing a type or making it NOT NULL breaks existing data; widening is allowed, with the override);
- ADD of a column that is NOT NULL without a DEFAULT (existing inserts would fail).
Always refused: DROP VIEW (the views feed Submissions).

A reviewed exception is listed in migrations/azure/guard_exceptions.txt (one "<migration>: <table>: <rule>" per
line). CI refuses a change to that file unless the PR carries the owner's label db-override.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from canonical.migrate import AZURE_MIGRATIONS, split_statements

BASELINE = 34  # the last migration before ADR 0005 (owner 2026-12-23): earlier files are frozen and not checked
EXCEPTIONS_FILE = "guard_exceptions.txt"

_NAME = r"(?:\[?\w+\]?\.)?\[?(\w+)\]?"  # automn.x, [automn].[x], x
_CREATE = re.compile(rf"\bCREATE\s+TABLE\s+{_NAME}", re.I)
_DROP_TABLE = re.compile(rf"\bDROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?{_NAME}", re.I)
_DROP_VIEW = re.compile(rf"\bDROP\s+VIEW\s+(?:IF\s+EXISTS\s+)?{_NAME}", re.I)
_ALTER = re.compile(rf"\bALTER\s+TABLE\s+{_NAME}\s+(.*)", re.I | re.S)
_DROP_COLUMN = re.compile(r"^\s*DROP\s+COLUMN\b", re.I)
_ALTER_COLUMN = re.compile(r"^\s*ALTER\s+COLUMN\s+\[?(\w+)", re.I)
_ADD = re.compile(r"^\s*ADD\b(.*)", re.I | re.S)
_RENAME = re.compile(r"\bsp_rename\b", re.I)


@dataclass(frozen=True)
class Violation:
    migration: str
    table: str
    rule: str

    def __str__(self) -> str:
        return f"{self.migration}: {self.table}: {self.rule}"


def _number(path: Path) -> int:
    head = path.stem.split("_", 1)[0]
    return int(head) if head.isdigit() else 0


def _split_top_level(text: str) -> list[str]:
    """'a INT NULL, b DECIMAL(5,2) NOT NULL' -> the column definitions (commas inside brackets kept)."""
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    for ch in text:
        depth += ch == "("
        depth -= ch == ")"
        if ch == "," and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
    parts.append("".join(current))
    return [p.strip() for p in parts if p.strip()]


def check_statement(statement: str, existing: set[str], migration: str) -> list[Violation]:
    """The rules for one statement; `existing` = tables created by earlier migrations (lower case)."""
    found: list[Violation] = []
    if _RENAME.search(statement):
        found.append(Violation(migration, "-", "renames are not allowed (add a new column or table instead)"))
    if m := _DROP_VIEW.search(statement):
        found.append(Violation(migration, m.group(1), "a view Submissions reads may not be dropped"))
    if (m := _DROP_TABLE.search(statement)) and m.group(1).lower() in existing:
        found.append(Violation(migration, m.group(1), "an existing table may not be dropped"))
    m = _ALTER.search(statement)
    if m is None or m.group(1).lower() not in existing:
        return found
    table, rest = m.group(1), m.group(2)
    if _DROP_COLUMN.search(rest):
        found.append(Violation(migration, table, "an existing column may not be dropped"))
    if c := _ALTER_COLUMN.search(rest):
        found.append(Violation(migration, table, f"ALTER COLUMN {c.group(1)}: only widening is allowed (db-override)"))
    if add := _ADD.search(rest):
        for column in _split_top_level(add.group(1)):
            upper = column.upper()
            if upper.startswith(("CONSTRAINT", "PRIMARY", "UNIQUE", "FOREIGN", "INDEX", "CHECK")):
                continue
            if "NOT NULL" in upper and "DEFAULT" not in upper:
                name = column.split()[0].strip("[]")
                found.append(Violation(migration, table, f"new column {name} must allow NULL or have a DEFAULT"))
    return found


def check_migrations(migrations_dir: Path = AZURE_MIGRATIONS, baseline: int = BASELINE) -> list[Violation]:
    """Every rule broken by a migration after the baseline, in file order."""
    existing: set[str] = set()
    found: list[Violation] = []
    for path in sorted(migrations_dir.glob("*.sql")):
        statements = split_statements(path.read_text("utf-8"))
        if _number(path) > baseline:
            for statement in statements:
                found += check_statement(statement, existing, path.stem)
        for statement in statements:  # this file's new tables count as existing for the next file
            existing |= {m.group(1).lower() for m in _CREATE.finditer(statement)}
    return found


def accepted(migrations_dir: Path = AZURE_MIGRATIONS) -> set[str]:
    """The owner's reviewed exceptions: lines of guard_exceptions.txt, '#' starts a comment."""
    path = migrations_dir / EXCEPTIONS_FILE
    if not path.exists():
        return set()
    lines = (ln.split("#", 1)[0].strip() for ln in path.read_text("utf-8").splitlines())
    return {ln for ln in lines if ln}
