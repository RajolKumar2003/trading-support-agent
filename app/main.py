"""FastAPI app: customer chat API, human-agent console API and the two web pages."""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app import agent, config, db

STATIC = Path(__file__).parent / "static"



@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    yield


app = FastAPI(title="Trading Support Agent", version="1.0", lifespan=lifespan)


class NewConversation(BaseModel):
    user_id: str


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class HumanReply(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    close: bool = False   # hand the conversation back to the bot after replying


@app.get("/")
def chat_page():
    return FileResponse(STATIC / "index.html")


@app.get("/console")
def console_page():
    return FileResponse(STATIC / "console.html")


@app.get("/api/health")
def health():
    return {"status": "ok", "mode": "llm" if config.llm_enabled() else "offline",
            "model": config.LLM_MODEL if config.llm_enabled() else None}


@app.get("/api/users")
def users():
    return db.list_users()


@app.post("/api/conversations")
def new_conversation(body: NewConversation):
    if not db.get_user(body.user_id):
        raise HTTPException(404, "unknown user")
    return {"conversation_id": db.create_conversation(body.user_id)}


@app.post("/api/conversations/{conv_id}/messages")
def send_message(conv_id: int, body: ChatIn):
    if not db.get_conversation(conv_id):
        raise HTTPException(404, "conversation not found")
    return agent.handle_message(conv_id, body.message)


@app.get("/api/conversations/{conv_id}")
def get_conversation(conv_id: int):
    conv = db.get_conversation(conv_id)
    if not conv:
        raise HTTPException(404, "conversation not found")
    return {**conv, "messages": db.get_messages(conv_id)}


# ---------- human agent console ----------

@app.get("/api/escalations")
def escalations(status: str = "open"):
    return db.list_escalations(status)


@app.post("/api/escalations/{esc_id}/reply")
def human_reply(esc_id: int, body: HumanReply):
    esc = next((e for e in db.list_escalations("open") if e["id"] == esc_id), None)
    if not esc:
        raise HTTPException(404, "open escalation not found")
    db.add_message(esc["conversation_id"], "human_agent", body.message)
    if body.close:
        db.close_escalation(esc_id)
    return {"ok": True}


@app.get("/api/stats")
def stats():
    return db.stats()
