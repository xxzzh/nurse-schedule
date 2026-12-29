from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from app.api import auth, manage, my_portal
from app.core.security import decode_token
from app.db.seed import seed_initial_data
from app.db.session import SessionLocal, init_db
from app.services.notification_hub import notification_hub


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    with SessionLocal() as db:
        seed_initial_data(db)
    yield


app = FastAPI(
    title="护士智能排班与应急调班系统 (Nurse Schedule AI)",
    version="1.0.0",
    description="基于 Google OR-Tools CP-SAT 的医院三班倒(上2休2)智能排班、突发应急重排与双维人性化审查系统",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(my_portal.router)
app.include_router(manage.router)


@app.get("/api/v1/health")
def health() -> dict:
    return {"status": "ok", "service": "nurse-schedule-ai"}


@app.websocket("/ws/notifications")
async def ws_notifications(websocket: WebSocket, token: str = ""):
    try:
        payload = decode_token(token)
        user_id = int(payload["sub"])
    except Exception:
        await websocket.close(code=4001)
        return

    await notification_hub.connect(user_id, websocket)
    try:
        while True:
            # Keep-alive ping/pong
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        notification_hub.disconnect(user_id, websocket)
