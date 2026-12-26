from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class MissingField:
    name: str
    reason: str
    required_for: str = ""


@dataclass(slots=True)
class DecompositionResult:
    intent: str = "search"
    entities: list[dict[str, str]] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    constraints: list[dict[str, Any]] = field(default_factory=list)
    standard_refs: list[dict[str, str]] = field(default_factory=list)
    scenario: dict[str, Any] = field(default_factory=dict)
    keywords: list[str] = field(default_factory=list)
    confidence: float = 0.0
    valid: bool = False
    source: str = "fallback"
    errors: list[str] = field(default_factory=list)
    missing_fields: list[MissingField] = field(default_factory=list)
    raw_output: str = ""
    # None denotes a legacy/local decomposer, never an accepted online plan.
    operations: list[dict[str, Any]] | None = None
    queries: list[dict[str, Any]] | None = None
    # None means the model did not declare whole-request control restrictions.
    request_controls: dict[str, Any] | None = None
    # What the user wants returned, independent of the evidence/retrieval route.
    requested_output: dict[str, str] | None = None
    context_facts: list[dict[str, Any]] = field(default_factory=list)
    analysis_facts: list[dict[str, Any]] = field(default_factory=list)
    historical_facts: list[dict[str, Any]] = field(default_factory=list)
    prohibitions: list[dict[str, Any]] = field(default_factory=list)
    clarifications: list[str] = field(default_factory=list)
    retrieval_terms: list[str] = field(default_factory=list)
    normalization_notes: list[str] = field(default_factory=list)
    # Server-owned provenance, never populated from a model or request JSON.
    clause_context: dict[str, Any] | None = None
    # Server-owned per-item generation vetoes, never read from remote output.
    generation_diagnostics: list[dict[str, Any]] = field(default_factory=list)

    # Derived from this request's visible catalog only, never serialized or persisted.
    question_aliases: dict[str, list[str]] = field(default_factory=dict, repr=False)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop('question_aliases', None)
        data["missing_fields"] = [asdict(item) for item in self.missing_fields]
        return data

    def to_lunwen_parsed_json(self) -> dict[str, Any]:
        return {
            "entities": self.entities,
            "actions": self.actions,
            "constraints": self.constraints,
            "standard_refs": self.standard_refs,
            "scenario": self.scenario,
            "keywords": self.keywords,
            "retrieval_terms": self.retrieval_terms,
            "rules": [],
            "relations": [],
        }
