from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from ..dependencies import current_identity
from ..harness_study_tools import Answer, pending_questions

router = APIRouter(prefix='/api/study-questions')


def _owned(request, owner, request_id):
    item = pending_questions(request.app.state.conversations).get(request_id)
    if item is None or item.owner != owner or not item.live():
        raise HTTPException(404, '这次提问已结束。')
    return item


@router.get('')
async def list_questions(request: Request, response: Response, kind: Literal['conversation', 'discussion'],
                         scope_id: str, identity=Depends(current_identity)):
    response.headers['Cache-Control'] = 'no-store'
    items = [{'id': key, 'run_id': item.journal.run_id, 'call_id': item.call_id, **item.question.model_dump()}
             for key, item in pending_questions(request.app.state.conversations).items()
             if (item.owner, item.kind, item.scope_id) == (identity['id'], kind, scope_id) and item.live()]
    return {'items': items}


@router.post('/{request_id}/answer')
async def answer_question(request_id: str, answer: Answer, request: Request, identity=Depends(current_identity)):
    item = _owned(request, identity['id'], request_id)
    choices = answer.selections
    if (not choices and not answer.text or len(set(choices)) != len(choices)
            or any(choice not in item.question.options for choice in choices)
            or item.question.mode == 'single' and len(choices) > 1):
        raise HTTPException(422, '请填写回答或选择有效选项。')
    item.answer.set_result(answer.model_dump())
    return {'status': 'answered'}


@router.delete('/{request_id}')
async def cancel_question(request_id: str, request: Request, identity=Depends(current_identity)):
    item = _owned(request, identity['id'], request_id)
    item.journal.study_question_canceled = True
    item.answer.cancel()
    return {'status': 'canceled'}
