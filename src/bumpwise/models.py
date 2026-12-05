"""Shared data models and verdict rules."""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass, field


def normalize_name(name: str) -> str:
    """PEP 503 name normalization."""
    return re.sub(r"[-_.]+", "-", name).lower()


# Changelog section label of a migration guide, shown instead of a version.
GUIDE_LABEL = "migration guide"


@dataclass(frozen=True)
class PackageUpdate:
    name: str
    old: str
    new: str


@dataclass(frozen=True)
class Location:
    path: str
    line: int


@dataclass(frozen=True)
class SignatureFinding:
    symbol: str
    kind: str
    detail: str
    locations: tuple[Location, ...]


@dataclass(frozen=True)
class BehaviorFinding:
    symbol: str
    nature: str
    source_sentence: str
    version: str
    location: Location
    explanation: str


class Verdict(enum.IntEnum):
    NO_IMPACT = 0
    CHECK = 1
    BREAKING = 2

    @property
    def emoji(self) -> str:
        return _EMOJIS[self]


_EMOJIS = {
    Verdict.NO_IMPACT: "✅",
    Verdict.CHECK: "🔎",
    Verdict.BREAKING: "⚠️",
}


class BehaviorStatus(enum.StrEnum):
    ANALYZED = "analyzed"
    NO_KEY = "no_key"
    NOT_ANALYZED = "not_analyzed"


@dataclass(frozen=True)
class Reason:
    """Why an analysis step could not run; `key` is translated by `bumpwise.i18n`."""

    key: str
    detail: str = ""


@dataclass
class PackageReport:
    update: PackageUpdate
    used: bool = True
    signatures: list[SignatureFinding] = field(default_factory=list)
    signature_error: Reason | None = None
    behavior: list[BehaviorFinding] = field(default_factory=list)
    behavior_status: BehaviorStatus = BehaviorStatus.NO_KEY
    behavior_reason: Reason | None = None


def verdict(report: PackageReport) -> Verdict:
    if report.signatures:
        return Verdict.BREAKING
    if report.behavior or report.signature_error:
        return Verdict.CHECK
    return Verdict.NO_IMPACT


def overall_verdict(reports: list[PackageReport]) -> Verdict:
    return max((verdict(r) for r in reports), default=Verdict.NO_IMPACT)
