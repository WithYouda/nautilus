import json

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from ..credentials import CredentialError
from ..dependencies import current_identity
from ..generative_ui import GenerativeUIError


router = APIRouter(prefix='/api/generative-ui')


@router.get('')
def settings(request: Request, response: Response, identity=Depends(current_identity)):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return request.app.state.conversations.generative_ui.get(identity['id'])
    except (GenerativeUIError, CredentialError):
        raise HTTPException(503, '交互演示设置暂时无法读取') from None


@router.put('')
async def configure(request: Request, response: Response, identity=Depends(current_identity)):
    response.headers['Cache-Control'] = 'no-store'
    raw = bytearray()
    async for part in request.stream():
        raw.extend(part)
        if len(raw) > 8192:
            raise HTTPException(413, '交互演示设置过大')
    try:
        payload = json.loads(raw)
        return request.app.state.conversations.generative_ui.configure(identity['id'], payload)
    except GenerativeUIError as error:
        raise HTTPException(422, str(error)) from None
    except (ValueError, TypeError):
        raise HTTPException(422, '交互演示设置格式不正确') from None
    except CredentialError:
        raise HTTPException(503, '交互演示设置暂时无法保存') from None
