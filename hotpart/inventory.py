"""Read the keyspace inventory and refuse anything it cannot trust."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


class InventoryError(ValueError):
    """Raised when the keyspace inventory cannot be read."""


@dataclass(frozen=True)
class Partition:
    """One partition and the keys it holds."""

    id: str
    keys: int
    capacity: int

    @property
    def headroom(self) -> int:
        return self.capacity - self.keys


@dataclass(frozen=True)
class Table:
    """One table and its partitions."""

    name: str
    partitions: tuple[Partition, ...]

    @property
    def total_keys(self) -> int:
        return sum(part.keys for part in self.partitions)

    @property
    def total_capacity(self) -> int:
        return sum(part.capacity for part in self.partitions)

    @property
    def mean_keys(self) -> float:
        return self.total_keys / len(self.partitions) if self.partitions else 0.0

    @property
    def max_keys(self) -> int:
        return max((part.keys for part in self.partitions), default=0)

    @property
    def skew(self) -> float:
        """How far the fullest partition sits above an even split."""

        mean = self.mean_keys
        return self.max_keys / mean if mean > 0 else 0.0


@dataclass(frozen=True)
class Keyspace:
    """Every table the run knows about, and how fast the keys arrive."""

    growth_pct_per_month: float
    horizon_months: int
    tables: tuple[Table, ...]

    @property
    def growth_factor(self) -> float:
        """How much bigger a partition is at the horizon."""

        return (1 + self.growth_pct_per_month / 100.0) ** self.horizon_months

    def table(self, name: str) -> Table | None:
        for item in self.tables:
            if item.name == name:
                return item
        return None


def _require(payload: dict, key: str, where: str):
    if key not in payload:
        raise InventoryError(f"{where} is missing {key}")
    return payload[key]


def _text(value, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InventoryError(f"{where} must be a non-empty string")
    return value.strip()


def _whole(value, where: str, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InventoryError(f"{where} is not a number")
    number = int(value)
    if number != value:
        raise InventoryError(f"{where} must be a whole number")
    if number < minimum:
        raise InventoryError(f"{where} must be at least {minimum}")
    return number


def _partition(payload: dict, table: str, position: int) -> Partition:
    where = f"partition {position} of {table}"
    if not isinstance(payload, dict):
        raise InventoryError(f"{where} must be a JSON object")
    ident = _text(_require(payload, "id", where), f"{where} id")
    keys = _whole(payload.get("keys", 0), f"{ident} keys", minimum=0)
    capacity = _whole(_require(payload, "capacity", f"partition {ident}"), f"{ident} capacity")
    if keys > capacity:
        raise InventoryError(f"{ident} holds {keys} keys in a partition sized for {capacity}")
    return Partition(ident, keys, capacity)


def _table(payload: dict, position: int) -> Table:
    where = f"table {position}"
    name = _text(_require(payload, "name", where), f"{where} name")
    raw_partitions = _require(payload, "partitions", f"table {name}")
    if not isinstance(raw_partitions, list) or not raw_partitions:
        raise InventoryError(f"table {name} needs a non-empty partitions list")
    partitions = tuple(_partition(entry, name, index) for index, entry in enumerate(raw_partitions, start=1))
    ids = [part.id for part in partitions]
    if len(set(ids)) != len(ids):
        raise InventoryError(f"table {name} has two partitions with the same id")
    return Table(name, partitions)


def load_keyspace(path: str | Path) -> Keyspace:
    """Read the keyspace inventory from a JSON file."""

    try:
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
    except json.JSONDecodeError as exc:
        raise InventoryError(f"the inventory is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise InventoryError("the inventory must be a JSON object")

    growth = payload.get("growth_pct_per_month", 0)
    if isinstance(growth, bool) or not isinstance(growth, (int, float)):
        raise InventoryError("growth_pct_per_month is not a number")
    if growth < 0:
        raise InventoryError("growth_pct_per_month cannot be negative")
    if growth >= 100:
        raise InventoryError("growth_pct_per_month of 100 or more is a doubling every month, not a growth rate")
    horizon = _whole(payload.get("horizon_months", 6), "horizon_months", minimum=1)
    if horizon > 60:
        raise InventoryError("horizon_months above 60 is not a planning horizon")

    raw_tables = _require(payload, "tables", "the inventory")
    if not isinstance(raw_tables, list) or not raw_tables:
        raise InventoryError("the inventory needs a non-empty tables list")

    tables: list[Table] = []
    seen: set[str] = set()
    for position, entry in enumerate(raw_tables, start=1):
        if not isinstance(entry, dict):
            raise InventoryError(f"table {position} must be a JSON object")
        table = _table(entry, position)
        if table.name in seen:
            raise InventoryError(f"table {table.name} appears twice")
        seen.add(table.name)
        tables.append(table)

    return Keyspace(float(growth), horizon, tuple(tables))
