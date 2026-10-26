"""Carry an already displayed scope digest through existing purge routes."""
from contextvars import ContextVar
from .learning_domain import DomainError

scope_digest = ContextVar('sync_purge_scope_digest', default=None)


def confirmed_digest():
    value=scope_digest.get()
    if type(value) is not str or len(value)!=64 or any(c not in '0123456789abcdef' for c in value):
        raise DomainError('sync_purge_preview_required',409)
    return value
