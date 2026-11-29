"""Study room filing and trash operations for the authenticated learner."""
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from ..conversation_hub import Hub
from ..conversations import ConversationConflict, ConversationError
from ..dependencies import current_identity
from ..learning_domain import DomainError
from .home import private

router = APIRouter(prefix='/api/learning/home/conversation-hub', dependencies=[Depends(private)])
Source = Literal['conversation','discussion']


class Body(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Name(Body):
    name: str = Field(min_length=1,max_length=80)


class Ref(Body):
    source: Source
    id: str = Field(min_length=1,max_length=200)


class Order(Body):
    items: list[Ref]


class Filters(Body):
    categories: list[str]
    types: list[Literal['independent','task','plan','coach','discussion']]
    days: Literal[0,1,7,30]
    sort: Literal['recent','oldest','newest','first','manual']


class Organization(Body):
    operation: Literal['pin','category','rename']
    value: bool | str | None


class Move(Body):
    action: Literal['archive','unarchive','trash','restore']


class Confirm(Body):
    confirm: Literal[True]


def hub(request: Request, identity=Depends(current_identity)):
    return Hub(request.app.state,identity)


def invoke(call,*args):
    try:
        return call(*args)
    except ConversationError as error:
        raise HTTPException(409 if isinstance(error,ConversationConflict) else 404,detail={'message':str(error)}) from error
    except DomainError as error:
        raise HTTPException(error.status,detail={'message':'对话已变化，请重新读取。'}) from error


@router.get('')
def read(service=Depends(hub)):
    return invoke(service.list)


@router.post('/categories')
def create_category(payload:Name,service=Depends(hub)):
    return invoke(service.category,None,payload.name)


@router.patch('/categories/{identifier}')
def rename_category(identifier:str,payload:Name,service=Depends(hub)):
    return invoke(service.category,identifier,payload.name)


@router.delete('/categories/{identifier}')
def delete_category(identifier:str,service=Depends(hub)):
    return invoke(service.category,identifier,None)


@router.put('/filters')
def filters(payload:Filters,service=Depends(hub)):
    return invoke(service.filters,payload)


@router.put('/order')
def order(payload:Order,service=Depends(hub)):
    return invoke(service.reorder,payload.items)


@router.patch('/{source}/{identifier}')
def organize(source:Source,identifier:str,payload:Organization,service=Depends(hub)):
    op,value=payload.operation,payload.value
    if (op=='pin' and type(value) is not bool or op=='category' and value is not None and type(value) is not str
            or op=='rename' and (type(value) is not str or not value.strip() or len(value)>120)):
        raise HTTPException(422,detail={'message':'请输入有效的内容。'})
    return invoke(service.organize,source,identifier,op,value)


@router.post('/{source}/{identifier}/move')
def move(source:Source,identifier:str,payload:Move,service=Depends(hub)):
    return invoke(service.move,source,identifier,payload.action)


@router.post('/{source}/{identifier}/purge')
async def purge(source:Source,identifier:str,payload:Confirm,service=Depends(hub)):
    from ..conversation_hub_purge import purge_trashed
    try:
        return await purge_trashed(service,source,identifier)
    except ConversationError as error:
        raise HTTPException(409 if isinstance(error,ConversationConflict) else 404,detail={'message':str(error)}) from error
    except DomainError as error:
        raise HTTPException(error.status,detail={'message':'请重新核对清除范围。'}) from error
