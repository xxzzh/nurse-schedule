from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Use isolated test SQLite database inside project directory (never C drive)
TEST_DB = Path(__file__).resolve().parent / "test_e2e_runtime.db"
if TEST_DB.exists():
    TEST_DB.unlink()
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB.as_posix()}"

from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c
    if TEST_DB.exists():
        try:
            TEST_DB.unlink()
        except OSError:
            pass


def login_token(client: TestClient, emp_no: str, pwd: str) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"employee_no": emp_no, "password": pwd})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_rbac_strict_isolation_and_privacy(client: TestClient):
    nurse_hdr = login_token(client, "N009", "nurse123")

    # 1. Nurse /me must NOT leak sensitive management fields
    me = client.get("/api/v1/auth/me", headers=nurse_hdr).json()
    assert me["role"] == "NURSE"
    assert "head_nurse_notes" not in me
    assert "emergency_skill" not in me
    assert "age" not in me

    # 2. Nurse can view ONLY her own schedule
    my_slots = client.get("/api/v1/my/schedule", headers=nurse_hdr)
    assert my_slots.status_code == 200
    assert len(my_slots.json()) >= 1

    # 3. Nurse MUST receive 403 Forbidden on ALL management endpoints
    for path in ["/api/v1/manage/nurses", "/api/v1/manage/plans", "/api/v1/manage/swap-requests", "/api/v1/manage/policy"]:
        res = client.get(path, headers=nurse_hdr)
        assert res.status_code == 403, f"Expected 403 on {path}, got {res.status_code}"


def test_head_nurse_profile_marking_and_audit(client: TestClient):
    hn_hdr = login_token(client, "HN001", "admin123")

    # List all 18 seeded nurses with age/capability/care tags
    nurses_resp = client.get("/api/v1/manage/nurses", headers=hn_hdr)
    assert nurses_resp.status_code == 200
    nurses = nurses_resp.json()
    assert len(nurses) == 18

    # Update N009 profile capability & notes
    n009 = next(n for n in nurses if n["employee_no"] == "N009")
    upd = client.put(
        f"/api/v1/manage/nurses/{n009['user_id']}/profile",
        headers=hn_hdr,
        json={
            "age": 29,
            "years_of_service": 7,
            "nursing_level": "N2",
            "emergency_skill": 5,
            "workload_capacity": 5,
            "communication_skill": 5,
            "can_mentor": True,
            "is_pregnant": False,
            "is_lactating": False,
            "no_night_shift": False,
            "is_recovery": False,
            "recovery_until": None,
            "is_float_pool": False,
            "commute_minutes": 10,
            "head_nurse_notes": "已评定为高抗压青年骨干",
        },
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["age"] == 29
    assert upd.json()["communication_skill"] == 5

    # Inspect initial seeded plan & run dual-dimension audit
    plans = client.get("/api/v1/manage/plans", headers=hn_hdr).json()
    assert len(plans) >= 1
    plan_id = plans[0]["id"]

    audit = client.post(f"/api/v1/manage/plans/{plan_id}/audit", headers=hn_hdr)
    assert audit.status_code == 200
    report = audit.json()
    assert report["is_valid"] is True
    assert report["hard_violation_cnt"] == 0
    assert report["humanity_score"] >= 80.0
    assert len(report["nurse_wellbeing"]) == 18


def test_emergency_swap_full_lifecycle_idempotency_and_concurrency(client: TestClient):
    nurse_hdr = login_token(client, "N009", "nurse123")
    hn_hdr = login_token(client, "HN001", "admin123")

    # 1. Nurse picks one of her active upcoming shifts
    my_slots = client.get("/api/v1/my/schedule", headers=nurse_hdr).json()
    active_slots = [s for s in my_slots if s["status"] == "ACTIVE"]
    assert len(active_slots) >= 1
    target = active_slots[0]

    # 2. Submit emergency leave with Idempotency-Key (test retry deduplication!)
    idem_hdr = {**nurse_hdr, "Idempotency-Key": "idem-e2e-swap-001"}
    r1 = client.post(
        "/api/v1/my/swap-requests",
        headers=idem_hdr,
        json={"target_slot_id": target["slot_id"], "reason": "突发急性肠胃炎需就诊休息", "urgency_level": "NORMAL"},
    )
    assert r1.status_code == 200, r1.text
    swap_id = r1.json()["id"]

    # Retry with exact same Idempotency-Key -> returns same request ID
    r2 = client.post(
        "/api/v1/my/swap-requests",
        headers=idem_hdr,
        json={"target_slot_id": target["slot_id"], "reason": "突发急性肠胃炎需就诊休息", "urgency_level": "NORMAL"},
    )
    assert r2.status_code == 200
    assert r2.json()["id"] == swap_id

    # 3. Head Nurse sees request with pre-computed candidate plans & notification
    swaps = client.get("/api/v1/manage/swap-requests", headers=hn_hdr).json()
    req_item = next(s for s in swaps if s["id"] == swap_id)
    assert req_item["status"] in ("CALCULATED", "NO_SOLUTION")
    assert len(req_item["candidate_plans"]) >= 1

    # 4. Head Nurse approves plan 0 atomically
    app_res = client.post(
        f"/api/v1/manage/swap-requests/{swap_id}/approve",
        headers=hn_hdr,
        json={"selected_plan_idx": 0, "review_comment": "已批准，注意休息，系统已安排好顶班与补班"},
    )
    assert app_res.status_code == 200, app_res.text
    app_data = app_res.json()
    assert app_data["status"] == "APPROVED"
    assert app_data["post_audit_valid"] is True

    # 5. Double-approve concurrency protection -> MUST reject with 409 Conflict
    dup_app = client.post(
        f"/api/v1/manage/swap-requests/{swap_id}/approve",
        headers=hn_hdr,
        json={"selected_plan_idx": 0, "review_comment": "重复点击"},
    )
    assert dup_app.status_code == 409

    # 6. Nurse checks her updated schedule, notifications & ledger
    my_slots_after = client.get("/api/v1/my/schedule", headers=nurse_hdr).json()
    relieved = next(s for s in my_slots_after if s["slot_id"] == target["slot_id"])
    assert relieved["status"] == "REST_APPROVED"

    notifs = client.get("/api/v1/my/notifications", headers=nurse_hdr).json()
    assert any(n["event_type"] == "SWAP_APPROVED" for n in notifs)
    ack_res = client.post(f"/api/v1/my/notifications/{notifs[0]['id']}/ack", headers=nurse_hdr)
    assert ack_res.status_code == 200

    ledger = client.get("/api/v1/my/ledger", headers=nurse_hdr).json()
    assert len(ledger["entries"]) >= 1


def test_hospital_app_sso_exchange_and_governance(client: TestClient):
    # Invalid ticket rejected
    bad = client.post(
        "/api/v1/auth/sso-exchange",
        json={"employee_no": "HN001", "hospital_app_ticket": "INVALID-123"},
    )
    assert bad.status_code == 401

    # Valid hospital App SSO ticket succeeds seamlessly for Director & Nurse
    sso_dir = client.post(
        "/api/v1/auth/sso-exchange",
        json={"employee_no": "DIR001", "hospital_app_ticket": "HOSP-SSO-DEMO-2026"},
    )
    assert sso_dir.status_code == 200
    dir_token = sso_dir.json()["access_token"]
    gov = client.get("/api/v1/manage/governance", headers={"Authorization": f"Bearer {dir_token}"})
    assert gov.status_code == 200
    assert gov.json()["total_nurses"] == 18

