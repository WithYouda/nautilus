"""Read-only device synchronization status on the existing authenticated API."""
from fastapi import APIRouter,Depends,Request,HTTPException
from ..dependencies import current_identity
from pydantic import BaseModel,Field,ConfigDict

router=APIRouter(prefix='/api/sync')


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
