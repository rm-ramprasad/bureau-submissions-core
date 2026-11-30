"""What the format engines render from: the records of one validated batch and the validation drops."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Drops:
    """Field and segment drops from validation findings, with their account restriction (None = all records)."""

    fields: dict[tuple[str | None, int, str], list[str | None]] = field(default_factory=lambda: defaultdict(list))
    segments: dict[tuple[str | None, int], list[str | None]] = field(default_factory=lambda: defaultdict(list))

    def field_dropped(self, entity: str | None, row_id: int, column: str, account_key: str | None) -> bool:
        return any(a is None or a == account_key for a in self.fields.get((entity, row_id, column), []))

    def segment_dropped(self, entity: str | None, row_id: int, account_key: str | None) -> bool:
        return any(a is None or a == account_key for a in self.segments.get((entity, row_id), []))


@dataclass
class SnapshotData:
    # records are database rows (or stand-ins in tests): read by column name, so Any
    parties: Mapping[str, Any]
    accounts: Mapping[str, Any]
    holders: Mapping[tuple[str, str], Any]
    children: Mapping[str, Mapping[Any, list[Any]]]  # entity -> party_key / account_key -> rows (in row_id order)
    accepted: list[tuple[str, str]]  # (account_key, party_key), one record each
    rejected: int
    drops: Drops
