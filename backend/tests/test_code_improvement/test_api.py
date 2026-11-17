"""API tests: upload validation, persistence of prompt/methodology, auth, ownership, start, results, downloads, WS."""

import io

import pytest
from starlette.websockets import WebSocketDisconnect

import app.api.routes.code_improvement as routes
from app.models.user import User
from app.services.auth_service import create_access_token, hash_password
from app.services.code_improvement_service import run_code_improvement
from tests.conftest import TestingSessionLocal
from tests.test_code_improvement.fakes import FakeArtifacts, ScriptedLLM, ScriptedSandbox, gen
from tests.test_code_improvement.test_workflow import ORIGINAL, V_GOOD_1, V_GOOD_2, V_GOOD_3

BASE = "/api/v1/code-improvement"


@pytest.fixture
def fake_artifacts(monkeypatch):
    store = FakeArtifacts()
    monkeypatch.setattr(routes, "artifacts", store)
    return store


@pytest.fixture
def fake_runner(monkeypatch, fake_artifacts):
    """Replace the background job with the real workflow driven by scripted doubles."""
    llm = ScriptedLLM(generations=[gen(V_GOOD_1), gen(V_GOOD_2), gen(V_GOOD_3)])

    def runner(session_id):
        from app.services.code_report_service import build_code_report_pdf
        run_code_improvement(session_id, llm_factory=llm.factory, sandbox=ScriptedSandbox(),
                             session_factory=TestingSessionLocal, artifacts=fake_artifacts, emitter=lambda e: None,
                             pdf_builder=build_code_report_pdf)
    monkeypatch.setattr(routes, "run_code_improvement", runner)
    return llm


def upload(client, headers, name="stats.py", content=ORIGINAL, task="Make mean() robust.", **form):
    files = {"file": (name, io.BytesIO(content.encode() if isinstance(content, str) else content), "text/plain")}
    return client.post(f"{BASE}/upload", files=files, data={"task_prompt": task, **form}, headers=headers)


@pytest.fixture
def other_headers(db_session):
    u = User(email="other@example.com", hashed_password=hash_password("Password123!"), full_name="Other")
    db_session.add(u)
    db_session.commit()
    return {"Authorization": f"Bearer {create_access_token(data={'sub': str(u.id), 'email': u.email})}"}


def test_upload_persists_prompt_and_methodologies(client, auth_headers, fake_artifacts):
    r = upload(client, auth_headers, technical_methodology="Use Welford's algorithm",
               analytical_methodology="Arithmetic mean only")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["programming_language"] == "python" and body["status"] == "pending"
    assert body["task_prompt"] == "Make mean() robust."
    assert body["technical_methodology"] == "Use Welford's algorithm"
    assert body["analytical_methodology"] == "Arithmetic mean only"
    assert body["line_count"] == 8 and body["file_size_bytes"] == len(ORIGINAL)
    assert any(k.endswith("original/stats.py") for k in fake_artifacts.objects)   # original preserved in storage
    detail = client.get(f"{BASE}/{body['id']}", headers=auth_headers).json()
    assert detail["iterations"] == [] and detail["report_status"] is None


@pytest.mark.parametrize("name,content,task,code", [
    ("data.ipynb", "{}", "Improve it", 422),
    ("empty.py", "", "Improve it", 422),
    ("ok.py", "print(1)\n", "", 422),            # task prompt required
    ("big.py", "x = 1\n" * 200_000, "Improve it", 413),
], ids=["notebook", "empty", "no-task", "too-large"])
def test_upload_rejections(client, auth_headers, fake_artifacts, name, content, task, code):
    r = upload(client, auth_headers, name=name, content=content, task=task)
    assert r.status_code == code, r.text


def test_requires_authentication(client):
    assert client.get(f"{BASE}/sessions").status_code in (401, 403)
    assert upload(client, {}).status_code in (401, 403)


def test_ownership_is_enforced(client, auth_headers, other_headers, fake_artifacts):
    sid = upload(client, auth_headers).json()["id"]
    for path in ("", "/iterations", "/versions", "/history", "/report", "/download/original"):
        assert client.get(f"{BASE}/{sid}{path}", headers=other_headers).status_code == 404, path
    assert client.post(f"{BASE}/{sid}/start", headers=other_headers).status_code == 404
    assert client.delete(f"{BASE}/{sid}", headers=other_headers).status_code == 404
    assert client.get(f"{BASE}/sessions", headers=other_headers).json()["total"] == 0


def test_full_run_through_api(client, auth_headers, fake_runner, fake_artifacts):
    sid = upload(client, auth_headers, technical_methodology="Pure Python only").json()["id"]
    r = client.post(f"{BASE}/{sid}/start", headers=auth_headers)
    assert r.status_code == 200 and r.json()["status"] == "running"
    # background task ran synchronously inside TestClient
    detail = client.get(f"{BASE}/{sid}", headers=auth_headers).json()
    assert detail["status"] == "completed" and detail["final_status"] == "validated"
    assert [i["iteration_number"] for i in detail["iterations"]] == [1, 2, 3]
    assert detail["environment"]["sandbox_available"] is True
    assert detail["comparative_metrics"]["rows"]

    its = client.get(f"{BASE}/{sid}/iterations", headers=auth_headers).json()
    assert its["baseline"]["is_baseline"] is True
    assert all(len(i["attempts"]) == 1 for i in its["iterations"])
    assert its["iterations"][0]["attempts"][0]["validation_results"]["runtime"]["status"] == "passed"

    versions = client.get(f"{BASE}/{sid}/versions", headers=auth_headers).json()
    assert [v["key"] for v in versions] == ["original", "v1", "v2", "v3"]
    assert versions[3]["source"] == V_GOOD_3

    hist = client.get(f"{BASE}/{sid}/history", headers=auth_headers).json()
    assert {c["origin"] for c in hist["changes"]} == {"diff_measured", "llm_described"}
    assert [d["iteration"] for d in hist["diffs"]] == [1, 2, 3, None]   # per-iteration + original → final

    rep = client.get(f"{BASE}/{sid}/report", headers=auth_headers).json()
    assert rep["status"] == "completed" and rep["has_pdf"] and len(rep["recommendations"]) == 2
    pdf = client.get(f"{BASE}/{sid}/report/pdf", headers=auth_headers)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

    final = client.get(f"{BASE}/{sid}/download/final", headers=auth_headers)
    assert final.status_code == 200 and final.text == V_GOOD_3
    assert 'filename="stats.v3.py"' in final.headers["content-disposition"]
    orig = client.get(f"{BASE}/{sid}/download/original", headers=auth_headers)
    assert orig.text == ORIGINAL and 'filename="stats.py"' in orig.headers["content-disposition"]
    assert client.get(f"{BASE}/{sid}/download/v9", headers=auth_headers).status_code == 404

    # restarting a finished session is rejected
    assert client.post(f"{BASE}/{sid}/start", headers=auth_headers).status_code == 409

    regen = client.post(f"{BASE}/{sid}/report/regenerate", headers=auth_headers)
    assert regen.status_code == 200 and regen.json()["status"] == "completed"

    assert client.delete(f"{BASE}/{sid}", headers=auth_headers).status_code == 204
    assert client.get(f"{BASE}/{sid}", headers=auth_headers).status_code == 404
    assert not [k for k in fake_artifacts.objects if sid in k]


def test_only_one_running_session_per_user(client, auth_headers, fake_artifacts, db_session):
    from app.models.code_improvement import CodeImprovementSession
    a = upload(client, auth_headers).json()["id"]
    b = upload(client, auth_headers).json()["id"]
    db_session.query(CodeImprovementSession).filter_by(id=a).update({"status": "running"})
    db_session.commit()
    assert client.post(f"{BASE}/{a}/start", headers=auth_headers).status_code == 409
    r = client.post(f"{BASE}/{b}/start", headers=auth_headers)
    assert r.status_code == 409 and "Another" in r.json()["detail"]


def test_report_not_ready(client, auth_headers, fake_artifacts):
    sid = upload(client, auth_headers).json()["id"]
    assert client.get(f"{BASE}/{sid}/report", headers=auth_headers).status_code == 404
    assert client.get(f"{BASE}/{sid}/download/final", headers=auth_headers).status_code == 404
    assert client.post(f"{BASE}/{sid}/report/regenerate", headers=auth_headers).status_code == 409


def test_stale_running_session_is_marked_interrupted(client, auth_headers, fake_artifacts, db_session):
    from datetime import datetime, timedelta, timezone
    from app.models.code_improvement import CodeImprovementSession
    sid = upload(client, auth_headers).json()["id"]
    db_session.query(CodeImprovementSession).filter_by(id=sid).update(
        {"status": "running", "updated_at": datetime.now(timezone.utc) - timedelta(hours=2)})
    db_session.commit()
    body = client.get(f"{BASE}/{sid}", headers=auth_headers).json()
    assert body["status"] == "interrupted" and "preserved" in body["error_message"]


def test_websocket_requires_owner_token(client, auth_headers, other_headers, fake_artifacts):
    sid = upload(client, auth_headers).json()["id"]
    token = auth_headers["Authorization"].split()[1]
    other = other_headers["Authorization"].split()[1]
    for bad in ("", "garbage", other):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(f"/ws/code-improvement/{sid}?token={bad}") as ws:
                ws.receive_json()
    with client.websocket_connect(f"/ws/code-improvement/{sid}?token={token}") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "connected" and msg["session_id"] == sid
