import importlib
import json

import pytest


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DPR_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DPR_API_TOKEN", raising=False)
    monkeypatch.delenv("DPR_ALLOW_JSON_UPLOAD", raising=False)
    import dpr.config as config
    importlib.reload(config)
    import dpr.audit as audit
    importlib.reload(audit)
    import dpr.api.store as store
    importlib.reload(store)
    import dpr.demo as demo
    importlib.reload(demo)
    import dpr.pipeline as pipeline
    importlib.reload(pipeline)
    import dpr.api.app as app_mod
    importlib.reload(app_mod)
    from fastapi.testclient import TestClient
    return TestClient(app_mod.app), tmp_path, monkeypatch


def test_api_demo_roundtrip(client):
    c, _tmp, _mp = client
    assert c.get("/api/health").json()["ok"]
    made = c.post("/api/demo").json()
    assert len(made) == 5
    assert len(c.get("/api/reviews").json()) == 5
    rec = c.get(f"/api/reviews/{made[3]['id']}").json()
    assert rec["labels"] and rec["result"]["counts"].get("flag", 0) >= 3
    pdf = c.get(f"/api/reviews/{made[1]['id']}/pdf")
    assert pdf.status_code == 200 and pdf.content[:5] == b"%PDF-"
    assert c.post(f"/api/reviews/{made[1]['id']}/recheck").status_code == 200
    assert c.get("/api/reviews/not-a-real-id").status_code == 404
    assert c.get("/api/audit").json()["ok"]


def test_r13_token_required_when_set(client):
    c, _tmp, mp = client
    mp.setenv("DPR_API_TOKEN", "s3cret")
    assert c.get("/api/reviews").status_code == 401
    assert c.get("/api/reviews", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert c.get("/api/reviews", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    assert c.get("/api/health").status_code == 200


def test_r13_delete_is_soft_and_audited_and_tamper_detected(client):
    c, tmp, _mp = client
    made = c.post("/api/demo").json()
    rid = made[0]["id"]
    p = tmp / "reviews" / rid / "review.json"
    rec = json.loads(p.read_text())
    rec["result"]["counts"]["flag"] = 0
    p.write_text(json.dumps(rec))
    got = c.get(f"/api/reviews/{rid}").json()
    assert "integrity_warning" in got
    assert c.post(f"/api/reviews/{rid}/recheck").status_code == 409
    assert c.delete(f"/api/reviews/{made[1]['id']}").status_code == 200
    assert any((tmp / "reviews" / "_deleted").iterdir())
    events = [json.loads(l)["event"] for l in (tmp / "audit.log.jsonl").read_text().splitlines()]
    assert "delete" in events
    lines = (tmp / "audit.log.jsonl").read_text().splitlines()
    e = json.loads(lines[2])
    e["actor"] = "someone-else"
    lines[2] = json.dumps(e, sort_keys=True)
    (tmp / "audit.log.jsonl").write_text("\n".join(lines) + "\n")
    assert c.get("/api/audit").json()["ok"] is False


def test_r1_json_upload_disabled_by_default_and_trust_fields_stripped(client):
    c, _tmp, mp = client
    from dpr.synth import generate
    d = generate(42, stage="dpr")
    d.economics.eirr_pct.value = 8
    d.ungrounded = ["economics"]
    d.confirmed = ["stage"]
    body = d.model_dump_json().encode()
    files = {"file": ("x.json", body, "application/json")}
    assert c.post("/api/reviews/json", files=files).status_code == 403
    mp.setenv("DPR_ALLOW_JSON_UPLOAD", "1")
    rec = c.post("/api/reviews/json", files={"file": ("x.json", body, "application/json")}).json()
    assert rec["dpr"]["ungrounded"] == [] and rec["dpr"]["confirmed"] == [] and rec["dpr"]["provenance"] == "json"
    flagged = {f["rule_id"] for f in rec["result"]["findings"] if f["decision"] == "flag"}
    assert "LM-EIRR" in flagged


def test_r8_reviewer_confirms_context(client):
    c, _tmp, mp = client
    mp.setenv("DPR_ALLOW_JSON_UPLOAD", "1")
    from dpr.synth import generate
    d = generate(42, stage="dpr")
    d.meta.stage.value = "feasibility"
    d.boq.bills = []
    d.sections.present = [h for h in d.sections.present if h.key not in ("boq", "geotechnical_investigation")]
    rec = c.post("/api/reviews/json", files={"file": ("x.json", d.model_dump_json().encode(), "application/json")}).json()
    reviews = {f["rule_id"] for f in rec["result"]["findings"] if f["decision"] == "review"}
    assert "CP-GEOTECHNICAL_INVESTIGATION" in reviews
    rec2 = c.post(f"/api/reviews/{rec['id']}/context", json={"stage": "feasibility"}).json()
    ids = {f["rule_id"] for f in rec2["result"]["findings"]}
    assert "CP-GEOTECHNICAL_INVESTIGATION" not in ids
    assert c.post(f"/api/reviews/{rec['id']}/context", json={"ungrounded": []}).status_code == 400


def test_n14_proxied_request_refused_without_token(client):
    c, _tmp, _mp = client
    assert c.get("/api/reviews").status_code == 200
    assert c.get("/api/reviews", headers={"X-Forwarded-For": "203.0.113.9"}).status_code == 403
