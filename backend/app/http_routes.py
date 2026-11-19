"""The public API in dispatch order, shared by desktop and the embedded host."""
from functools import wraps
from importlib import import_module
from threading import Lock

from fastapi import APIRouter
from starlette.routing import Match


ROUTERS = (
    'diagnostics', 'initial_import', 'system', 'sync', 'auth',
    'plans', 'layouts', 'learning', 'home', 'background_coach', 'coach_conversation',
    'outcome_graph', 'plan_organization', 'learning_paths', 'commitments',
    'commitments.feedback_router', 'practice', 'delayed_follow_up', 'provider_status', 'ai',
    'conversation_state', 'model_control', 'search', 'outbound', 'materials',
    'material_ocr', 'obsidian', 'next_suggestion', 'preferences', 'generative_ui',
    'adaptive_preferences', 'personas', 'python_execution', 'branch_comparisons',
)

# Exact startup calls have a known owner. Other requests walk the same route
# order as the desktop application, including method, parameter and WS matching.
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
            owner = HOME_REQUESTS.get((scope.get('method'), scope['path']))
            if owner is not None and owner != self.group:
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
