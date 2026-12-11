"""A request-local hard cap shared by all AI review calls and retries."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from ..decomposition.model_errors import ModelCallError


LIMIT = 3
_active = ContextVar('request_review_budget', default=None)


@dataclass
class ReviewBudget:
    used: int = 0
    counts: dict = field(default_factory=dict)

    def summary(self):
        return {'used': self.used, 'limit': LIMIT, 'counts': dict(self.counts)}


@contextmanager
def review_scope():
    current = _active.get()
    if current is not None:
        yield current
        return
    state = ReviewBudget()
    token = _active.set(state)
    try:
        yield state
    finally:
        _active.reset(token)


def review_completion(client, system, user, *, kind):
    with review_scope() as state:
        if state.used >= LIMIT:
            raise ModelCallError('review_limit_reached')
        state.used += 1  # A failed network request also consumes its attempt.
        state.counts[kind] = state.counts.get(kind, 0) + 1
        return client.complete(system, user)
