from __future__ import annotations
from copy import copy

from ..domain import Entity
from .models import EntityHit
from .applicability import incompatible_devices
from .text import cosine, normalize, tokens


class EntityLinker:
    def __init__(self, threshold: float = 0.3) -> None:
        self.threshold = threshold
        self._prepared: dict[str, tuple[str, object]] = {}
        self._name_entities: dict[str, list[Entity]] = {}
        self._token_names: dict[str, set[str]] = {}

    def prepare(self, candidates: list[Entity]) -> None:
        """Build a reusable lexical shortlist instead of scanning all entities."""
        if self._name_entities:
            return
        for entity in candidates:
            raw = entity.normalized_name or entity.name
            name = normalize(raw)
            self._name_entities.setdefault(name, []).append(entity)
            self._prepared.setdefault(raw, (name, tokens(name)))
        for name in self._name_entities:
            for token in tokens(name):
                self._token_names.setdefault(token, set()).add(name)

    def extended(self, candidates: list[Entity]):
        delta = EntityLinker(self.threshold);delta.prepare(candidates)
        result = copy(self)
        result._prepared = {**self._prepared, **delta._prepared}
        result._name_entities = dict(self._name_entities)
        for key, values in delta._name_entities.items():
            result._name_entities[key] = [*self._name_entities.get(key, []), *values]
        result._token_names = dict(self._token_names)
        for key, values in delta._token_names.items():
            result._token_names[key] = self._token_names.get(key, set()) | values
        return result

    def _shortlist(self, name: str, candidates: list[Entity]) -> list[Entity]:
        if not self._name_entities:
            self.prepare(candidates)
        if name in self._name_entities:
            return self._name_entities[name]
        keys = list(tokens(name))
        postings = [self._token_names[key] for key in keys if key in self._token_names]
        if not postings:
            return []
        intersection = set.intersection(*postings)
        names = intersection or set.union(*sorted(postings, key=len)[:3])
        return [entity for candidate_name in sorted(names) for entity in self._name_entities[candidate_name]]

    def _similarity(self, a: str, left_tokens, right: str) -> float:
        if not a:
            return 0.0
        b, counter = self._prepared.setdefault(right, (normalize(right), tokens(right)))
        if not b:
            return 0.0
        if a == b:
            return 1.0
        if a in b or b in a:
            return min(len(a), len(b)) / max(len(a), len(b))
        return cosine(left_tokens, counter)

    def link(self, names: list[str], candidates: list[Entity], top_k: int = 26, *, encoder=None,
             semantic_weight: float = .5) -> list[EntityHit]:
        if not 0 <= semantic_weight <= 1:
            raise ValueError("实体语义权重必须在 0 到 1 之间")
        best: dict[str, EntityHit] = {}
        for index, name in enumerate(dict.fromkeys(names)):
            normalized = normalize(name)
            prepared = tokens(normalized)
            shortlist = self._shortlist(normalized, candidates)
            lexical = {raw: self._similarity(normalized, prepared, raw)
                       for raw in dict.fromkeys(e.normalized_name or e.name for e in shortlist)}
            semantic = {}
            # Bound CPU cost independently of duplicate graph nodes. Exact names
            # stay authoritative; semantic evidence may rescue a weak alias.
            if encoder and semantic_weight and index < 4 and lexical and max(lexical.values()) < 1:
                texts = sorted(lexical, key=lambda t: (-lexical[t], t))[:32]
                result = encoder.semantic_scores(name, texts)
                if result is not None:
                    semantic = dict(zip(texts, result[0]))
            for entity in shortlist:
                raw = entity.normalized_name or entity.name
                score = lexical[raw]
                if raw in semantic:
                    if incompatible_devices(name, raw):
                        continue
                    similarity = max(0., min(1., float(semantic[raw])))
                    score = (1 - semantic_weight) * score + semantic_weight * similarity
                if score >= self.threshold and (entity.entity_id not in best or score > best[entity.entity_id].score):
                    best[entity.entity_id] = EntityHit(entity, score, 'lexical+sbert' if raw in semantic else 'lexical')
        return sorted(best.values(), key=lambda item: item.score, reverse=True)[:top_k]
