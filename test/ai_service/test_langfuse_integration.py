import requests
import os
import time
import pytest

LANGFUSE_BASE_URL = os.environ.get("LANGFUSE_BASE_URL", "http://localhost:3002")
LANGFUSE_PUBLIC_KEY = os.environ.get("LANGFUSE_PUBLIC_KEY", "")
LANGFUSE_SECRET_KEY = os.environ.get("LANGFUSE_SECRET_KEY", "")
AI_SERVICE_URL = os.environ.get("AI_SERVICE_URL", "http://localhost:8000")


@pytest.mark.integration
def test_langfuse_traces_agentic_auto_mode():
    """
    Integration test: send a chat message (auto mode) and verify a LangChain
    trace appears in Langfuse containing the full agentic flow.
    """
    # 1. Send chat message
    payload = {
        "message": "Show me failed SSH logins from 185.220.101.33",
        "execution_mode": "auto",
    }
    resp = requests.post(f"{AI_SERVICE_URL}/api/v1/chat", json=payload, timeout=60)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "thread_id" in data
    thread_id = data["thread_id"]

    # 2. Wait for trace to be ingested (Langfuse ingestion is asynchronous)
    time.sleep(8)

    # 3. Query Langfuse public API for recent traces
    auth = (LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY)
    traces_url = f"{LANGFUSE_BASE_URL}/api/public/traces?limit=10"
    traces_resp = requests.get(traces_url, auth=auth, timeout=30)
    assert traces_resp.status_code == 200, (
        f"Langfuse API error {traces_resp.status_code}: {traces_resp.text}"
    )
    body = traces_resp.json()
    traces = body.get("data", body) if isinstance(body, dict) else body
    assert traces, "No traces found in Langfuse — check DEBUG_MODE and credentials"

    # 4. Verify at least one trace has observations (LLM/tool spans)
    # The CallbackHandler creates observations for every LLM call in the graph.
    latest_trace = traces[0]
    trace_id = latest_trace.get("id")
    assert trace_id, "Trace missing 'id' field"

    obs_url = f"{LANGFUSE_BASE_URL}/api/public/observations?traceId={trace_id}&limit=50"
    obs_resp = requests.get(obs_url, auth=auth, timeout=30)
    assert obs_resp.status_code == 200, obs_resp.text
    obs_body = obs_resp.json()
    observations = obs_body.get("data", obs_body) if isinstance(obs_body, dict) else obs_body
    assert observations, (
        f"No observations found for trace {trace_id} — "
        "LangGraph node/LLM calls were not captured"
    )
