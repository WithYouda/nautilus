"""Synchronization status and optional local-host controls; all authenticated."""
from fastapi import APIRouter,Depends,Request,HTTPException,Response
from ..dependencies import current_identity
from pydantic import BaseModel,Field,ConfigDict

def no_cache(response:Response):response.headers['Cache-Control']='no-store'

router=APIRouter(prefix='/api/sync',dependencies=[Depends(no_cache)])


@router.get('/revision')
def revision(request: Request, identity=Depends(current_identity)):
    """An invalidation token, read only after all business partitions are ready."""
    runtime = getattr(request.app.state, 'sync_capture', None)
    if runtime is None:
        return {'revision': None}
    import hashlib
    import json
    with runtime.access():
        if identity['id'] not in runtime.owner_mapping:
            raise HTTPException(403, detail='sync_owner_scope')
        generations = [(name, store.db.fetchone(
            'SELECT generation FROM sync_transport_notify WHERE singleton=1')[0])
            for name, store in sorted(runtime.stores.items())]
        value = json.dumps([runtime.workspace, generations]).encode()
        return {'revision': hashlib.sha256(value).hexdigest()}


@router.get('/status')
def status(request:Request,identity=Depends(current_identity)):
    service=getattr(request.app.state,'sync_transport',None)
    if service is None:return {'enabled':False,'complete_sync_supported':False,'peers':[]}
    return service.status()


@router.get('/purges/{kind}/{identifier}/preview')
def purge_preview(kind:str,identifier:str,request:Request,identity=Depends(current_identity)):
    runtime=getattr(request.app.state,'sync_capture',None)
    if runtime is None:return dict(enabled=False)
    from ..learning_domain import DomainError
    from ..sync_storage import SyncStorageError
    try:
        value=(runtime.purges.preview_material(identity,identifier) if kind=='material'
               else runtime.purges.preview_domain(identity,kind,identifier))
        return dict(enabled=True,digest=value['digest'],target_devices=value['scope']['target_devices'])
    except DomainError as error:raise HTTPException(error.status,detail=error.code) from error
    except SyncStorageError as error:raise HTTPException(409,detail=str(error)) from error


@router.get('/purges/{kind}/{identifier}')
def purge_progress(kind:str,identifier:str,request:Request,identity=Depends(current_identity)):
    runtime=getattr(request.app.state,'sync_capture',None)
    if runtime is None:return dict(enabled=False)
    from ..learning_domain import DomainError
    from ..sync_storage import SyncStorageError
    try:return dict(enabled=True,**runtime.purges.report(identity,kind,identifier))
    except DomainError as error:raise HTTPException(error.status,detail=error.code) from error
    except SyncStorageError as error:raise HTTPException(409,detail=str(error)) from error


@router.get('/conflicts')
def conflicts(request:Request,identity=Depends(current_identity)):
    runtime=getattr(request.app.state,'sync_capture',None)
    if runtime is None:return dict(enabled=False,items=[])
    from ..sync_conflicts import KINDS
    with runtime.access():
        items=[]
        for partition,store in runtime.stores.items():
            for row in store.db.fetchall('''SELECT h.kind,h.object_id,count(*) AS versions FROM sync_head h
                JOIN sync_object_owner o ON o.kind=h.kind AND o.object_id=h.object_id WHERE o.owner_id=?
                GROUP BY h.kind,h.object_id HAVING count(*)>1 ORDER BY h.kind,h.object_id''',(identity['id'],)):
                items.append(dict(kind=row['kind'],object_id=row['object_id'],versions=row['versions'],
                                  partition=partition,resolvable=row['kind'] in KINDS))
        return dict(enabled=True,items=items)


@router.get('/conflicts/preview')
def conflict_preview(kind:str,identifier:str,request:Request,identity=Depends(current_identity)):
    runtime=getattr(request.app.state,'sync_capture',None)
    if runtime is None:raise HTTPException(409,detail='sync_not_enabled')
    from ..sync_conflicts import preview
    from ..sync_storage import SyncStorageError
    try:return preview(runtime,identity,kind,identifier)
    except SyncStorageError as error:raise HTTPException(409,detail=str(error)) from error


class ConflictResolution(BaseModel):
    model_config=ConfigDict(extra='forbid')
    kind:str
    object_id:str
    expected_heads:list[str]=Field(min_length=2,max_length=256)
    selected_head:str


@router.post('/conflicts/resolve')
def resolve_conflict(payload:ConflictResolution,request:Request,identity=Depends(current_identity)):
    runtime=getattr(request.app.state,'sync_capture',None)
    if runtime is None:raise HTTPException(409,detail='sync_not_enabled')
    from ..sync_conflicts import resolve
    from ..sync_storage import SyncStorageError
    try:return resolve(runtime,identity,payload.kind,payload.object_id,payload.expected_heads,payload.selected_head)
    except SyncStorageError as error:raise HTTPException(409,detail=str(error)) from error


class DeviceCommand(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: str
    code: str | None = Field(default=None, max_length=96*1024)
    name: str | None = Field(default=None, min_length=1, max_length=80)
    peer_id: str | None = Field(default=None, max_length=256)
    pairing_id: str | None = Field(default=None, max_length=256)
    digest: str | None = Field(default=None, max_length=64)


def control_error(error):
    from ..sync_registry import SyncRegistryError
    code = error.code if isinstance(error, SyncRegistryError) else str(error)
    messages = {
        'sync_control_review_changed': '预览已失效，请重新查看后确认。',
        'sync_host_preview_changed': '本机内容已有变化，请重新查看后确认。',
        'sync_control_request_changed': '配对请求已变化，请重新发送请求。',
        'sync_pairing_request_changed': '配对请求已过期或变化，请重新发送请求。',
        'sync_pairing_workspace_mismatch': '这两台设备已加入不同的数据集合，不能直接合并。',
        'sync_pairing_incompatible_code': '配对码版本不兼容，请更新另一台设备。',
        'sync_pairing_invalid_code': '配对码无效，请重新复制。',
        'sync_pairing_request_rejected': '配对码已失效或被拒绝，请重新生成。',
        'sync_pairing_already_paired': '这台设备已经配对。',
        'sync_pairing_same_device': '不能与本机配对。',
        'sync_control_owner_scope': '本机身份范围不匹配，暂不能配对。',
        'sync_inventory_unavailable': '请保持当前页面打开后重试。',
        'sync_inventory_timeout': '读取本机设置超时，请重试。',
        'sync_control_transport_stopped': '同步连接已停止，请重试连接。',
        'sync_blob_budget': '暂存空间不足，请释放空间后重试。',
        'sync_transport_staging_budget': '暂存空间不足，请释放空间后重试。',
    }
    message = ('本机设置尚不能完整同步，请更新应用后重试。' if isinstance(error, SyncRegistryError)
               else messages.get(code, '同步操作未完成，请重试。'))
    raise HTTPException(409, detail={'kind':code, 'message':message}) from error


@router.get('/devices')
async def devices(request: Request, identity=Depends(current_identity)):
    control = getattr(request.app.state, 'sync_control', None)
    if control is None:
        return {'available': False}
    from ..sync_storage import SyncStorageError
    from ..sync_registry import SyncRegistryError
    try:
        return await control.status(identity)
    except (SyncStorageError, SyncRegistryError) as error:
        control_error(error)


@router.post('/devices')
async def device_command(payload: DeviceCommand, request: Request, identity=Depends(current_identity)):
    control = getattr(request.app.state, 'sync_control', None)
    if control is None:
        raise HTTPException(409, detail='本机暂不支持设备配对。')
    required = {'review':set(), 'cancel-review':set(), 'retry':set(), 'invite':set(),
        'confirm-review':{'digest'}, 'join':{'code'}, 'rename':{'name'},
        'confirm':{'peer_id','pairing_id'}, 'reject':{'peer_id','pairing_id'}, 'unpair':{'peer_id','pairing_id'}}
    values = payload.model_dump(exclude_none=True, exclude={'action'})
    if payload.action not in required or set(values) != required[payload.action]:
        raise HTTPException(422, detail='同步请求不完整。')
    from ..sync_storage import SyncStorageError
    from ..sync_registry import SyncRegistryError
    try:
        result = await control.command(identity, payload.action, **values)
        return {**result, 'status': await control.status(identity)}
    except (SyncStorageError, SyncRegistryError) as error:
        control_error(error)
