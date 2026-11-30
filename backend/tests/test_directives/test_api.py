"""
API for user-directed analysis: upload fields, GET/PUT directives, ownership and limits,
and the service step that stores verified outcomes.
"""

import io
import json
from unittest.mock import patch

import pytest

from app.models.session import AnalysisSession
from app.models.user import User
from app.services.analysis_service import _directives_result
from app.services.auth_service import create_access_token, hash_password

from tests.test_directives.helpers import ScriptedLLM, directive

CSV = (
    "salary,department,gender,age\n"
    + "\n".join(f"{40000 + i * 900},{['Sales', 'IT', 'HR'][i % 3]},{['M', 'F'][i % 2]},{25 + i % 30}"
                for i in range(30))
    + "\n"
)


def _upload(client, headers, **data):
    files = {"file": ("pay.csv", io.BytesIO(CSV.encode()), "text/csv")}
    return client.post("/api/v1/upload", files=files, data=data, headers=headers)


@pytest.fixture
def no_llm():
    """The interpreter LLM is unavailable: requests are matched by keyword (deterministic)."""
    with patch("app.services.directive_service.get_llm", side_effect=RuntimeError("no LLM in tests")) as m:
        yield m


@pytest.fixture(autouse=True)
def no_minio():
    with patch("app.services.upload_service.upload_file_to_minio", return_value="datasets/x/pay.csv"):
        yield


def test_plain_upload_stores_no_directives_and_never_calls_the_interpreter(client, auth_headers, no_llm, db_session):
    r = _upload(client, auth_headers, query="Analyze monthly salary trends")
    assert r.status_code == 201
    assert r.json()["analysis_directives"] is None
    assert db_session.get(AnalysisSession, r.json()["session_id"]).analysis_directives is None
    no_llm.assert_not_called()


def test_upload_with_method_fields_interprets_and_stores_directives(client, auth_headers, no_llm, db_session):
    r = _upload(client, auth_headers, query="Compare pay",
                stat_tests="Mann-Whitney U of salary by gender at 1%",
                charts="violin plot of salary by department; t-test of salary by department",
                directive_scope="only")
    assert r.status_code == 201
    doc = r.json()["analysis_directives"]
    assert doc["scope"] == "only" and doc["interpreter"] == "rules" and doc["editable"] is True
    by_method = {d["method"]: d for d in doc["directives"]}
    assert by_method["mann_whitney_u"]["parameters"] == {"alpha": 0.01}
    assert by_method["violin_plot"]["group_by"] == "department"
    assert by_method["independent_t_test"]["validation"] == "rejected"   # 3 departments
    assert "schema" not in doc                                           # internal, not exposed
    stored = db_session.get(AnalysisSession, r.json()["session_id"]).analysis_directives
    assert stored["schema"][0]["name"] == "salary"


def test_upload_uses_the_llm_interpreter_when_available(client, auth_headers):
    llm = ScriptedLLM(json.dumps({"directives": [
        {"method": "box_plot", "agent": "visualizer", "columns": ["salary"], "group_by": "gender",
         "source_text": "box plot of pay by gender", "source_field": "query"}]}))
    with patch("app.services.directive_service.get_llm", return_value=llm) as factory:
        r = _upload(client, auth_headers, query="Show a box plot of pay by gender")
    factory.assert_called_once_with(light=True)
    doc = r.json()["analysis_directives"]
    assert doc["interpreter"] == "llm" and doc["directives"][0]["method"] == "box_plot"


@pytest.mark.parametrize("data,detail", [
    ({"charts": "x" * 2001}, "longer than"),
    ({"directive_scope": "everything"}, "directive_scope"),
])
def test_upload_rejects_invalid_request_fields(client, auth_headers, data, detail):
    r = _upload(client, auth_headers, **data)
    assert r.status_code == 422 and detail in r.json()["detail"]


def test_get_and_put_directives(client, auth_headers, no_llm):
    sid = _upload(client, auth_headers, charts="histogram of age").json()["session_id"]
    got = client.get(f"/api/v1/analysis/{sid}/directives", headers=auth_headers).json()
    assert [d["method"] for d in got["directives"]] == ["histogram"]

    put = client.put(f"/api/v1/analysis/{sid}/directives", headers=auth_headers,
                     json={"stat_tests": "kruskal-wallis of salary by department", "scope": "augment"})
    assert put.status_code == 200
    assert [d["method"] for d in put.json()["directives"]] == ["kruskal_wallis"]

    cleared = client.put(f"/api/v1/analysis/{sid}/directives", headers=auth_headers, json={})
    assert cleared.status_code == 200 and cleared.json()["directives"] == []


def test_put_updates_the_goal_text_when_given(client, auth_headers, no_llm, db_session):
    sid = _upload(client, auth_headers, charts="histogram of age").json()["session_id"]
    client.put(f"/api/v1/analysis/{sid}/directives", headers=auth_headers,
               json={"query": "New goal: box plot of salary"})
    assert db_session.get(AnalysisSession, sid).user_query == "New goal: box plot of salary"


def test_put_after_the_run_started_is_rejected(client, auth_headers, no_llm, db_session):
    sid = _upload(client, auth_headers, charts="histogram of age").json()["session_id"]
    db_session.get(AnalysisSession, sid).status = "completed"
    db_session.commit()
    r = client.put(f"/api/v1/analysis/{sid}/directives", headers=auth_headers, json={"charts": "pie of gender"})
    assert r.status_code == 409


def test_directives_of_another_user_are_not_found(client, auth_headers, no_llm, db_session):
    sid = _upload(client, auth_headers, charts="histogram of age").json()["session_id"]
    other = User(email="other@example.com", hashed_password=hash_password("Password123!"), full_name="O")
    db_session.add(other)
    db_session.commit()
    headers = {"Authorization": f"Bearer {create_access_token(data={'sub': str(other.id), 'email': other.email})}"}
    assert client.get(f"/api/v1/analysis/{sid}/directives", headers=headers).status_code == 404
    assert client.put(f"/api/v1/analysis/{sid}/directives", headers=headers, json={}).status_code == 404


def test_put_reprofiles_the_dataset_when_no_schema_is_stored(client, auth_headers, no_llm, db_session, tmp_path):
    sid = _upload(client, auth_headers, query="Analyze pay").json()["session_id"]   # no directives doc
    local = tmp_path / "pay.csv"
    local.write_text(CSV)
    with patch("app.services.directive_service.download_dataset_to_temp", return_value=str(local)):
        r = client.put(f"/api/v1/analysis/{sid}/directives", headers=auth_headers,
                       json={"charts": "scatter of age and salary"})
    assert r.status_code == 200
    assert r.json()["directives"][0]["columns"] == ["age", "salary"]


# ── service: stored outcomes ──────────────────────────────────────────────────

def test_directives_result_merges_outcomes_and_summarises():
    doc = {"scope": "augment", "directives": [directive("D1", "statistician", "mann_whitney_u"),
                                               directive("D2", "visualizer", "box_plot")]}
    final_state = {"directive_outcomes": [
        {"id": "D1", "outcome": "fulfilled", "reason": None, "finding_ids": ["S1"], "checks": {}}]}
    result = _directives_result(doc, final_state)
    assert [d["outcome"] for d in result["directives"]] == ["fulfilled", "not_performed"]
    assert result["summary"] == {"total": 2, "fulfilled": 1, "not_performed": 1}
    assert "completed_at" in result and result["scope"] == "augment"


def test_directives_result_is_none_without_directives():
    assert _directives_result(None, {}) is None
    assert _directives_result({"directives": []}, {}) is None
