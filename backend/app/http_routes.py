"""The public API in dispatch order, shared by desktop and the embedded host."""
from functools import wraps
from importlib import import_module
from threading import Lock

from fastapi import APIRouter
from starlette.routing import Match


ROUTERS = (
    'diagnostics', 'initial_import', 'system', 'sync', 'auth', 'profiles',
    'plans', 'layouts', 'learning', 'home', 'conversation_hub', 'background_coach', 'coach_conversation',
    'outcome_graph', 'plan_organization', 'learning_paths', 'commitments',
    'commitments.feedback_router', 'practice', 'delayed_follow_up', 'provider_status', 'ai',
    'conversation_state', 'model_control', 'search', 'outbound', 'materials',
    'material_ocr', 'obsidian', 'next_suggestion', 'preferences', 'generative_ui',
    'adaptive_preferences', 'personas', 'python_execution', 'branch_comparisons', 'study_questions',
    'study_tools',
)

# Startup home endpoints remain explicitly exported for compatibility checks.
HOME_REQUESTS = {
    ('GET', '/api/health'): 'system',
    ('GET', '/api/auth/status'): 'auth',
    ('GET', '/api/me'): 'auth',
    ('GET', '/api/learning/home/clock'): 'home',
    ('GET', '/api/learning/home/overview'): 'home',
    ('GET', '/api/learning/home/statistics'): 'home',
    ('GET', '/api/preferences'): 'preferences',
    ('GET', '/api/sync/revision'): 'sync',
    ('GET', '/api/learning/coach'): 'background_coach',
    ('GET', '/api/learning/coach/reminders'): 'coach_conversation',
    ('GET', '/api/diagnostics/settings'): 'diagnostics',
    ('GET', '/api/ai/provider'): 'provider_status',
    ('POST', '/api/ai/balance-tick'): 'provider_status',
}

# Prefix-based route owners keep deferred Android routing O(1) across all 5
# modules without cascading imports of unrelated routers. Paths outside this
# map fall back to the exact desktop route order.
EXACT_OWNERS = {
    **{key: frozenset((owner,)) for key, owner in HOME_REQUESTS.items()},
    ('GET', '/api/search/page-preview'): frozenset(('search',)),
    ('HEAD', '/api/health'): frozenset(('system',)),
}

SIMPLE_PREFIX_OWNERS = (
    ('/api/diagnostics', frozenset(('diagnostics',))),
    ('/api/initial-import', frozenset(('initial_import',))),
    ('/api/sync', frozenset(('sync',))),
    ('/api/profiles', frozenset(('profiles',))),
    ('/api/auth', frozenset(('auth',))),
    ('/api/me', frozenset(('auth',))),
    ('/api/plans', frozenset(('plans',))),
    ('/api/tasks', frozenset(('plans',))),
    ('/api/subjects', frozenset(('plans',))),
    ('/api/topics', frozenset(('plans',))),
    ('/api/dashboard', frozenset(('plans',))),
    ('/api/ws/timers', frozenset(('plans',))),
    ('/api/layout', frozenset(('layouts',))),
    ('/api/conversation-state', frozenset(('conversation_state',))),
    ('/api/model-config', frozenset(('model_control',))),
    ('/api/search', frozenset(('search',))),
    ('/api/study-questions', frozenset(('study_questions',))),
    ('/api/outbound', frozenset(('outbound',))),
    ('/api/materials', frozenset(('materials',))),
    ('/api/material-ocr', frozenset(('material_ocr',))),
    ('/api/obsidian', frozenset(('obsidian',))),
    ('/api/study-tools', frozenset(('study_tools',))),
    ('/api/next-suggestion', frozenset(('next_suggestion',))),
    ('/api/preferences', frozenset(('preferences',))),
    ('/api/generative-ui', frozenset(('generative_ui',))),
    ('/api/adaptive-learning', frozenset(('adaptive_preferences',))),
    ('/api/personas', frozenset(('personas',))),
    ('/api/plugins/python', frozenset(('python_execution',))),
    ('/api/branch-comparisons', frozenset(('branch_comparisons',))),
)


def _matches_prefix(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + '/')


def _owners_for_scope(scope) -> frozenset[str] | None:
    path = scope.get('path') or ''
    if path != '/api' and not path.startswith('/api/'):
        return frozenset()
    method = scope.get('method')
    exact = EXACT_OWNERS.get((method, path))
    if exact is not None:
        return exact
    if path == '/api/health':
        return frozenset(('system',))
    if _matches_prefix(path, '/api/ai'):
        if path in ('/api/ai/provider', '/api/ai/balance-tick'):
            return frozenset(('provider_status', 'ai'))
        return frozenset(('ai',))
    if _matches_prefix(path, '/api/learning'):
        if _matches_prefix(path, '/api/learning/home/conversation-hub'):
            return frozenset(('conversation_hub',))
        if _matches_prefix(path, '/api/learning/home'):
            return frozenset(('home',))
        if _matches_prefix(path, '/api/learning/coach/conversations') or _matches_prefix(path, '/api/learning/coach/reminders'):
            return frozenset(('coach_conversation',))
        if _matches_prefix(path, '/api/learning/coach'):
            return frozenset(('background_coach', 'coach_conversation'))
        if _matches_prefix(path, '/api/learning/outcome-graph'):
            return frozenset(('outcome_graph',))
        if _matches_prefix(path, '/api/learning/plans'):
            if '/commitments' in path:
                return frozenset(('commitments',))
            if '/path' in path:
                return frozenset(('learning_paths',))
            return frozenset(('plan_organization', 'learning_paths', 'commitments'))
        if _matches_prefix(path, '/api/learning/sessions'):
            if '/feedback' in path:
                return frozenset(('commitments.feedback_router',))
            return frozenset(('learning',))
        if _matches_prefix(path, '/api/learning/practices') or (
            _matches_prefix(path, '/api/learning/verifications') and '/practices' in path
        ):
            return frozenset(('practice',))
        if _matches_prefix(path, '/api/learning/delayed-follow-ups') or (
            _matches_prefix(path, '/api/learning/outcomes') and '/delayed-follow-ups' in path
        ):
            return frozenset(('delayed_follow_up',))
        return frozenset(('learning',))
    for prefix, owners in SIMPLE_PREFIX_OWNERS:
        if _matches_prefix(path, prefix):
            return owners
    return None


def _router(name):
    module, _, attribute = name.partition('.')
    return getattr(import_module('.routers.' + module, __package__), attribute or 'router')


class _EmbeddedRouter(APIRouter):
    """A live included router on the FastAPI version pinned in the Android APK."""
    def __init__(self, name):
        super().__init__()
        self.group = name
        self.loaded = False
        self.load_lock = Lock()

    def load(self):
        if not self.loaded:
            with self.load_lock:
                if not self.loaded:
                    self.include_router(_router(self.group))
                    self.loaded = True

    def matches(self, scope):
        if not self.loaded:
            owners = _owners_for_scope(scope)
            if owners is not None and self.group not in owners:
                return Match.NONE, {}
            self.load()
        return super().matches(scope)


def install_routes(app, *, defer):
    if not defer:
        for name in ROUTERS:
            app.include_router(_router(name))
        return

    groups = [_EmbeddedRouter(name) for name in ROUTERS]
    for group in groups:
        app.include_router(group)

    def complete_before(method):
        @wraps(method)
        def call(*args, **kwargs):
            for group in groups:
                group.load()
            return method(*args, **kwargs)
        return call

    app.openapi = complete_before(app.openapi)
    app.router.url_path_for = complete_before(app.router.url_path_for)
