"""NLI 端口。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol


class NliLabel(StrEnum):
    ENTAILMENT = "entailment"
    NEUTRAL = "neutral"
    CONTRADICTION = "contradiction"


@dataclass(frozen=True)
class NliResult:
    label: NliLabel
    scores: dict[str, float] = field(default_factory=dict)

    @property
    def contradiction_score(self) -> float:
        return float(self.scores.get(NliLabel.CONTRADICTION.value, 0.0))


class NliClient(Protocol):
    def classify(self, pairs: list[tuple[str, str]]) -> list[NliResult]: ...


__all__ = ["NliClient", "NliLabel", "NliResult"]
