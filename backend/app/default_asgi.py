"""Uvicorn host. Drain the switch request before releasing the old lifespan."""
from contextlib import asynccontextmanager
import fcntl

from starlette.responses import JSONResponse, Response
from starlette.routing import Router

from .config import Settings
from .main import create_app
from .profile_workspaces import ProfileWorkspaces, active_profile_id


def resume_binding(materials, gate, identity):
    from .sync_host import HostBinding
    return HostBinding(materials.conversations.credentials).resume(materials)


class WorkspaceHost:
    def __init__(self, settings=None, **services):
        self.registry = ProfileWorkspaces(settings or Settings.from_env())
        self.services = {'sync_runtime_factory': resume_binding, **services}
        self.application = self.context = None
        self.router = Router(default=self.dispatch, lifespan=self.lifespan)

    async def start(self, profile_id):
        application = create_app(self.registry.settings(profile_id), profile_registry=self.registry,
                                 profile_id=profile_id, profile_host='desktop', **self.services)
        context = application.router.lifespan_context(application)
        await context.__aenter__()
        self.application, self.context = application, context

    async def stop(self):
        context = self.context
        self.context = self.application = None
        if context:
            await context.__aexit__(None, None, None)

    @asynccontextmanager
    async def lifespan(self, _):
        # Keep the same device host lease while the per-workspace gate changes.
        # A second Uvicorn process must not enter the old workspace during a swap.
        self.registry.root.mkdir(exist_ok=True, parents=True, mode=0o700)
        with (self.registry.root / '.profiles-host.lock').open('a') as lease:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                await self.start(active_profile_id(self.registry.root))
                yield
            finally:
                await self.stop()

    async def swap(self, target):
        previous = self.application.state.profile_id
        try:
            await self.stop()
            # Publish the selection only after both startup and authorization succeed.
            await self.start(target)
            state = self.application.state
            state.profile_changing = True
            auth, settings = state.auth, state.settings
            session, _ = auth.authorize(auth.runtime_access_token)
            cookie = Response()
            cookie.set_cookie(settings.cookie_name, session, httponly=True, secure=settings.cookie_secure,
                              samesite='strict', max_age=settings.session_cookie_max_age_seconds, path='/')
            self.registry.select(target, previous=previous)
            state.profile_changing = False
            return cookie.headers['set-cookie'].encode('latin-1')
        except BaseException:
            await self.stop()
            await self.start(previous)
            raise

    async def dispatch(self, scope, receive, send):
        if self.application is None:
            if scope['type'] == 'websocket':
                return await send({'type': 'websocket.close', 'code': 1012})
            return await JSONResponse({'detail': '正在切换用户。'}, status_code=503)(scope, receive, send)

        messages = []

        async def capture(message):
            if 'nautilus.profile_switch' in scope:
                messages.append(message)
            else:
                await send(message)

        application = self.application
        try:
            await application(scope, receive, capture)
        except BaseException:
            if 'nautilus.profile_switch' in scope:
                application.state.profile_changing = False
            raise
        if messages and messages[0]['status'] >= 400:
            application.state.profile_changing = False
            for message in messages:
                await send(message)
        elif messages:
            target = scope['nautilus.profile_switch']
            try:
                cookie = await self.swap(target)
            except Exception:
                detail = ('用户已创建，切换失败，请从列表重试。' if scope['path'] == '/api/profiles'
                          else '用户切换失败，请重试。')
                return await JSONResponse({'detail': detail}, status_code=503)(scope, receive, send)
            messages[0]['headers'] = [*messages[0]['headers'], (b'set-cookie', cookie)]
            for message in messages:
                await send(message)

    async def __call__(self, scope, receive, send):
        await self.router(scope, receive, send)


app = WorkspaceHost()
