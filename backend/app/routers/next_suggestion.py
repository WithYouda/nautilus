from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from ..dependencies import current_identity
from ..conversations import ConversationError
from ..learning_domain import DomainError

router = APIRouter(prefix='/api/next-suggestion')


@router.api_route('/{kind}/{scope_id}/{answer_id}', methods=['GET', 'POST'])
async def suggestion(kind: Literal['conversation', 'discussion'], scope_id: str, answer_id: str,
                     request: Request, response: Response, identity=Depends(current_identity)):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return request.app.state.next_suggestions.read(identity['id'], kind, scope_id, answer_id, start=request.method == 'POST')
    except DomainError as error:
        raise HTTPException(error.status, error.code) from None
    except ConversationError:
        raise HTTPException(404, '对话不可用') from None
