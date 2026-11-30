"""Run-scoped declarations for tools which need a client control or renderer."""
from contextvars import ContextVar

from fastapi import Request


CLIENT_TOOLS = {'ask_user': 'X-Nautilus-Study-Questions', 'chart_display': 'X-Nautilus-Study-Charts'}
accepted_client_tools = ContextVar('accepted_client_tools', default=frozenset())


async def study_tool_client(request: Request):
    # The generation task inherits the request context when the HTTP route starts it.
    names = frozenset(name for name, header in CLIENT_TOOLS.items() if request.headers.get(header) == '1')
    token = accepted_client_tools.set(names)
    try:
        yield
    finally:
        accepted_client_tools.reset(token)
