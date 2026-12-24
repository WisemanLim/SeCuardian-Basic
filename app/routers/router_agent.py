"""AI 채팅 라우터 — SSE 스트리밍 (F1, F7).

참조: SmartHaccp-MultiAgent app/routers/router_chat.py
"""
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel

from app.agents.orchestrator import Orchestrator
from app.core.deps import _bearer, get_current_user

router = APIRouter(prefix="/api/agent", tags=["agent"])


def _get_token(creds: HTTPAuthorizationCredentials = Depends(_bearer)) -> str:
    return creds.credentials


class ChatRequest(BaseModel):
    message: str
    history: list[dict] = []
    model: str | None = None
    agent_key: str | None = None  # addon 채팅 페이지 컨텍스트 — 기능안내 공통룰 대상 지정


@router.post("/chat")
async def chat(
    req: ChatRequest,
    user: dict = Depends(get_current_user),
    token: str = Depends(_get_token),
):
    orch = Orchestrator()
    result = await orch.run(
        req.message, req.history, req.model,
        user_id=user.get("sub"), token=token, agent_key=req.agent_key,
    )
    return {"response": result}


@router.post("/chat/stream")
async def chat_stream(
    req: ChatRequest,
    user: dict = Depends(get_current_user),
    token: str = Depends(_get_token),
):
    orch = Orchestrator()

    async def _gen():
        async for chunk in orch.stream(
            req.message, req.history, req.model,
            user_id=user.get("sub"), token=token, agent_key=req.agent_key,
        ):
            yield chunk

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
