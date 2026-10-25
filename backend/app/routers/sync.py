"""Read-only device synchronization status on the existing authenticated API."""
from fastapi import APIRouter,Depends,Request
from ..dependencies import current_identity

router=APIRouter(prefix='/api/sync')


@router.get('/status')
def status(request:Request,identity=Depends(current_identity)):
    service=getattr(request.app.state,'sync_transport',None)
    if service is None:return {'enabled':False,'complete_sync_supported':False,'peers':[]}
    return service.status()
