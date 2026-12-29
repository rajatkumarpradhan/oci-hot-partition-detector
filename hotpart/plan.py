"""Project the keys forward and find the partitions that run out first."""

from __future__ import annotations

from dataclasses import dataclass

from .inventory import Keyspace, Partition, Table

SEVERITIES = ("low", "medium", "high")
_RANK = {name: position for position, name in enumerate(SEVERITIES)}

RULES = {
    "HPT001": ("a partition holds more than twice its share", "high"),
    "HPT002": ("a partition runs out of room inside the horizon", "high"),
    "HPT003": ("the table runs out of room inside the horizon", "medium"),
    "HPT004": ("a partition is nearly empty", "low"),
    "HPT005": ("the table is imbalanced without a single hot partition", "medium"),
}

HOT_SKEW = 2.0
IMBALANCE_SKEW = 1.5
IDLE_SHARE = 0.20
REBALANCE_AT = 1.5


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str
    subject: str
    message: str

    def as_row(self) -> dict:
        return {"code": self.code, "severity": self.severity, "subject": self.subject, "message": self.message}


@dataclass(frozen=True)
class PartitionProjection:
    partition: Partition
    projected: int
    over_capacity: bool

    @property
    def headroom(self) -> int:
        return self.partition.capacity - self.projected


@dataclass(frozen=True)
class TableReport:
    table: Table
    projections: tuple[PartitionProjection, ...]
    projected_total: int

    @property
    def over_capacity(self) -> bool:
        return self.projected_total > self.table.total_capacity

    @property
    def hottest(self) -> PartitionProjection | None:
        return max(self.projections, key=lambda item: item.projected, default=None)


@dataclass(frozen=True)
class Move:
    """Keys that have to leave one partition for another."""

    table: str
    source: str
    destination: str
    keys: int

    def as_row(self) -> dict:
        return {"table": self.table, "from": self.source, "to": self.destination, "keys": self.keys}


@dataclass(frozen=True)
class Plan:
    keyspace: Keyspace
    reports: tuple[TableReport, ...]
    moves: tuple[Move, ...]
    findings: tuple[Finding, ...]

    @property
    def counts(self) -> dict[str, int]:
        counts = {name: 0 for name in SEVERITIES}
        for finding in self.findings:
            counts[finding.severity] += 1
        return counts

    @property
    def growth_factor(self) -> float:
        return self.keyspace.growth_factor

    def at_or_above(self, severity: str) -> list[Finding]:
        floor = _RANK[severity]
        return [item for item in self.findings if _RANK[item.severity] >= floor]

    def as_dict(self) -> dict:
        return {
            "growth_factor": round(self.growth_factor, 4),
            "horizon_months": self.keyspace.horizon_months,
            "tables": [
                {
                    "table": report.table.name,
                    "total_keys": report.table.total_keys,
                    "projected_keys": report.projected_total,
                    "total_capacity": report.table.total_capacity,
                    "mean_keys": round(report.table.mean_keys, 1),
                    "skew": round(report.table.skew, 2),
                    "partitions": [
                        {
                            "id": item.partition.id,
                            "keys": item.partition.keys,
                            "projected": item.projected,
                            "capacity": item.partition.capacity,
                        }
                        for item in report.projections
                    ],
                }
                for report in self.reports
            ],
            "moves": [move.as_row() for move in self.moves],
            "counts": self.counts,
            "findings": [finding.as_row() for finding in self.findings],
        }


def project(table: Table, factor: float) -> TableReport:
    """Keys each partition holds at the horizon."""

    if factor <= 0:
        raise ValueError("the growth factor has to be positive")
    projections = tuple(
        PartitionProjection(part, int(part.keys * factor), int(part.keys * factor) > part.capacity)
        for part in table.partitions
    )
    return TableReport(table, projections, sum(item.projected for item in projections))


def rebalance(table: Table) -> tuple[Move, ...]:
    """Move keys off the full partitions onto the empty ones.

    Every partition ends at the even split or within one key of it, and a
    partition that is already under its share never gives anything up.
    """

    count = len(table.partitions)
    if count < 2 or table.skew < REBALANCE_AT:
        return ()
    target = table.total_keys // count
    surplus = [
        [part.id, part.keys - target]
        for part in table.partitions
        if part.keys > target
    ]
    deficit = [
        [part.id, target - part.keys]
        for part in table.partitions
        if part.keys < target
    ]
    moves: list[Move] = []
    for source in surplus:
        for destination in deficit:
            if source[1] <= 0:
                break
            if destination[1] <= 0:
                continue
            moved = min(source[1], destination[1])
            moves.append(Move(table.name, source[0], destination[0], moved))
            source[1] -= moved
            destination[1] -= moved
    return tuple(moves)


def analyse(keyspace: Keyspace) -> Plan:
    """Project every table, then report the partitions that will not fit."""

    factor = keyspace.growth_factor
    findings: list[Finding] = []
    reports: list[TableReport] = []
    moves: list[Move] = []

    for table in keyspace.tables:
        report = project(table, factor)
        reports.append(report)
        mean = table.mean_keys
        for item in report.projections:
            part = item.partition
            if mean > 0 and part.keys > HOT_SKEW * mean:
                findings.append(
                    Finding(
                        "HPT001",
                        RULES["HPT001"][1],
                        f"{table.name}/{part.id}",
                        f"holds {part.keys} keys against an even share of {mean:.0f}, "
                        f"{part.keys / mean:.1f} times the mean, so it fills first",
                    )
                )
            if item.over_capacity:
                findings.append(
                    Finding(
                        "HPT002",
                        RULES["HPT002"][1],
                        f"{table.name}/{part.id}",
                        f"reaches {item.projected} keys in {keyspace.horizon_months} months against a capacity "
                        f"of {part.capacity}, {item.projected - part.capacity} over",
                    )
                )
            if mean > 0 and part.keys < IDLE_SHARE * mean:
                findings.append(
                    Finding(
                        "HPT004",
                        RULES["HPT004"][1],
                        f"{table.name}/{part.id}",
                        f"holds {part.keys} keys against an even share of {mean:.0f}, so it is paying for "
                        f"capacity it never uses",
                    )
                )
        if report.over_capacity:
            findings.append(
                Finding(
                    "HPT003",
                    RULES["HPT003"][1],
                    table.name,
                    f"reaches {report.projected_total} keys in {keyspace.horizon_months} months against "
                    f"{table.total_capacity} of total capacity",
                )
            )
        if IMBALANCE_SKEW <= table.skew < HOT_SKEW:
            findings.append(
                Finding(
                    "HPT005",
                    RULES["HPT005"][1],
                    table.name,
                    f"the fullest partition holds {table.skew:.2f} times the mean, which is enough to make "
                    f"one partition the first to fill and none of them obviously wrong",
                )
            )
        moves.extend(rebalance(table))

    findings.sort(key=lambda finding: (-_RANK[finding.severity], finding.code, finding.subject))
    return Plan(keyspace, tuple(reports), tuple(moves), tuple(findings))
