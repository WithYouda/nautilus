import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from ..dependencies import current_identity
from ..profile_workspaces import claim_switch

router = APIRouter(prefix='/api/profiles', dependencies=[Depends(current_identity)])


class Rename(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str


class Create(Rename):
    switch: bool = False


@router.get('')
def profiles(request: Request, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return request.app.state.profiles.listing()


async def check_switch(request):
    if not request.app.state.profile_host:
        raise HTTPException(503, '本机服务暂时无法切换用户。')
    await claim_switch(request.app)


def stage_switch(request, target):
    state = request.app.state
    native = state.profile_host == 'android'
    state.pending_profile_id = target
    if native:
        # Recover if the WebView disappears before invoking the native bridge.
        def expire():
            if state.pending_profile_id == target:
                state.pending_profile_id = None
                state.profile_changing = False
        asyncio.get_running_loop().call_later(30, expire)
    else:
        request.scope['nautilus.profile_switch'] = target
    return dict(active_profile_id=target, switched=True, requires_native_restart=native)


@router.post('', status_code=201)
async def create(payload: Create, request: Request):
    state = request.app.state
    if payload.switch:
        await check_switch(request)
    try:
        item = await run_in_threadpool(state.profiles.create, payload.name)
        active = item['id'] if payload.switch else state.profile_id
        profile = await run_in_threadpool(state.profiles.describe, item, active)
        result = (stage_switch(request, active) if payload.switch else
                  dict(active_profile_id=active, switched=False, requires_native_restart=False))
        return dict(profile=profile, **result)
    except BaseException:
        if payload.switch:
            state.profile_changing = False
        raise


@router.patch('/{profile_id}')
def rename(profile_id: str, payload: Rename, request: Request):
    state = request.app.state
    return state.profiles.rename(profile_id, payload.name, state)


@router.post('/{profile_id}/switch')
async def switch(profile_id: str, request: Request):
    state = request.app.state
    with state.profiles.locked() as data:
        state.profiles.find(data, profile_id)
    if profile_id == state.profile_id:
        return dict(active_profile_id=profile_id, switched=False, requires_native_restart=False)
    await check_switch(request)
    return stage_switch(request, profile_id)
