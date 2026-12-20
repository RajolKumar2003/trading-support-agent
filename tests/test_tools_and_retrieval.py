import json

from app import tools
from app.retrieval import get_index


def test_retrieval_finds_right_article():
    top = get_index().search("how do I reset my password")[0]
    assert top["source"] == "security_login.md"
    top = get_index().search("documents needed to verify")[0]
    assert top["source"] == "account_verification.md"


def test_tool_uses_session_user_not_llm_input():
    # The schema has no user_id parameter; passing one is rejected as bad arguments.
    ctx = {"user_id": "u1001", "conversation_id": 1}
    out = tools.run_tool(ctx, "get_account_summary", json.dumps({"user_id": "u1002"}))
    assert "error" in out
    out = tools.run_tool(ctx, "get_account_summary", "{}")
    assert out["name"] == "Aisha Khan"


def test_withdrawal_lookup_is_scoped_to_user():
    ctx = {"user_id": "u1001", "conversation_id": 1}
    out = tools.run_tool(ctx, "get_withdrawal_status", json.dumps({"withdrawal_id": "W-5003"}))
    assert "error" in out  # W-5003 belongs to u1003


def test_bad_json_and_unknown_tool_do_not_crash():
    ctx = {"user_id": "u1001", "conversation_id": 1}
    assert "error" in tools.run_tool(ctx, "get_withdrawal_status", "{not json")
    assert "error" in tools.run_tool(ctx, "delete_everything", "{}")


def test_price_tool_reports_source():
    ctx = {"user_id": "u1001", "conversation_id": 1}
    out = tools.run_tool(ctx, "get_live_price", json.dumps({"market": "Volatility 100 Index"}))
    assert out["symbol"] == "R_100" and out["source"].startswith("simulated")
