from fastapi.testclient import TestClient

from app.main import app


def test_full_handoff_flow():
    with TestClient(app) as client:
        assert client.get("/api/health").json()["mode"] == "offline"
        conv = client.post("/api/conversations", json={"user_id": "u1003"}).json()["conversation_id"]

        r = client.post(f"/api/conversations/{conv}/messages", json={"message": "What's my balance?"}).json()
        assert r["outcome"] == "answered" and "89.10" in r["reply"]

        r = client.post(f"/api/conversations/{conv}/messages", json={"message": "I want to speak to a human"}).json()
        assert r["outcome"] == "escalated"

        esc = client.get("/api/escalations").json()[0]
        assert esc["conversation_id"] == conv
        client.post(f"/api/escalations/{esc['id']}/reply", json={"message": "Hi, Sara here.", "close": True})

        msgs = client.get(f"/api/conversations/{conv}").json()["messages"]
        assert msgs[-1] == {**msgs[-1], "role": "human_agent", "content": "Hi, Sara here."}
        assert client.get("/api/escalations").json() == []
        assert client.get("/api/stats").json()["total_messages"] == 2


def test_validation():
    with TestClient(app) as client:
        assert client.post("/api/conversations", json={"user_id": "nope"}).status_code == 404
        conv = client.post("/api/conversations", json={"user_id": "u1001"}).json()["conversation_id"]
        assert client.post(f"/api/conversations/{conv}/messages", json={"message": ""}).status_code == 422
