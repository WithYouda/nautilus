"""Provider status and periodic balance checks used by the foreground app."""
from typing import Any

from fastapi import APIRouter, Depends, Request

from ..dependencies import conversation_service, current_identity


router = APIRouter(prefix="/api/ai")


@router.get("/provider")
def get_provider(
    request: Request, identity: dict[str, Any] = Depends(current_identity)
) -> dict[str, Any]:
    return {"provider": conversation_service(request).provider_public(identity["id"])}


@router.post("/balance-tick")
async def balance_tick(request: Request, identity=Depends(current_identity)):
    return await conversation_service(request).balances.tick(identity['id'])
