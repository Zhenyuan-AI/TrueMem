#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cross-organ contracts for Team Squads, Bot Display Aliases, and Implicit Ecology Routing."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class TeamRecord:
    team_id: str
    name: str
    lead: str = ""
    members: tuple[str, ...] = ()
    project_goal: str = ""
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "team_id": self.team_id,
            "name": self.name,
            "lead": self.lead,
            "members": list(self.members),
            "project_goal": self.project_goal,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class EcologyTag:
    primary_element: str
    scores: dict[str, float]
    confidence: float = 0.5
    advisory_only: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "primary_element": self.primary_element,
            "scores": dict(self.scores),
            "confidence": round(float(self.confidence), 4),
            "advisory_only": bool(self.advisory_only),
        }


@dataclass(frozen=True)
class DispatchProposal:
    ticket_id: str
    recommended_bot: str
    recommended_reviewer: str = ""
    match_mode: str = "specialize"  # specialize | complement | balance | neutral
    score: float = 0.0
    rationale: str = ""
    circuit_tripped: bool = False
    advisory_only: bool = True
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out = {
            "ticket_id": self.ticket_id,
            "recommended_bot": self.recommended_bot,
            "recommended_reviewer": self.recommended_reviewer,
            "match_mode": self.match_mode,
            "score": round(float(self.score), 4),
            "rationale": self.rationale,
            "circuit_tripped": bool(self.circuit_tripped),
            "advisory_only": bool(self.advisory_only),
        }
        if self.extra:
            out.update(self.extra)
        return out
