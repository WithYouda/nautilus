from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict
from ..dependencies import current_identity

router = APIRouter(prefix='/api/initial-import')


def control(request):
    value = getattr(request.app.state, 'initial_import', None)
    if value is None: raise HTTPException(409, '此设备暂不支持导入。')
    return value


def failure(error):
    code = 'initial_import_storage_full' if isinstance(error, OSError) and error.errno == 28 else str(error)
    messages = {
        'initial_import_target_not_empty': '此设备已有内容或设置，无法直接导入。',
        'initial_import_target_drafts': '请先处理此设备尚未发送的草稿。',
        'initial_import_target_changed': '此设备内容已变化，请重新检查。',
        'initial_import_review_changed': '导入预览已失效，请重新选择文件。',
        'initial_import_stage_changed': '导入副本已变化，请重新选择文件。',
        'initial_import_legacy_timer_active': '电脑仍有未结束的旧任务计时，请先处理后重新导出。',
        'initial_import_storage_full': '存储空间不足，无法导入。',
        'initial_import_restart_required': '导入已确认，请重新打开应用。',
    }
    raise HTTPException(409, messages.get(code, '导入文件未通过检查，原内容保持不变。')) from None


class Confirm(BaseModel):
    model_config = ConfigDict(extra='forbid')
    digest: str


@router.get('')
async def status(request: Request, response: Response, identity=Depends(current_identity)):
    response.headers['Cache-Control'] = 'no-store'
    value = getattr(request.app.state, 'initial_import', None)
    return await value.status(identity) if value else {'available': False}


@router.post('/preview')
async def preview(request: Request, identity=Depends(current_identity)):
    host = control(request)
    try: return await host.preview(identity, request)
    except Exception as error: failure(error)


@router.post('/confirm')
async def confirm(request: Request, payload: Confirm, identity=Depends(current_identity)):
    host = control(request)
    try: return await host.confirm(identity, payload.digest)
    except Exception as error: failure(error)


@router.delete('', status_code=204)
async def cancel(request: Request, identity=Depends(current_identity)):
    host = control(request)
    try: await host.cancel()
    except Exception as error: failure(error)
