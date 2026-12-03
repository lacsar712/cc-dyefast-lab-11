# -*- coding: utf-8 -*-
"""df-f11 失败测甲（w1）：待点收坯布偷测日晒必须见红被拒。

工单口径（LOT-朱红12）：
- 本切口只收「待点收坯布禁测日晒」；点收未完不得开日晒窗。
- 收口只认：日晒计数不涨、拒因钉在晒样详情条、坯布保持待点收。
- 写口（service + HTTP 通用 /api/lights）与开窗口（/api/lights/window/open）
  都不得为待点收批写出日晒测次。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
BACKEND = REPO / "backend"
sys.path.insert(0, str(BACKEND))

from app_factory import create_app  # noqa: E402
from db import connect, count_table, ensure_db  # noqa: E402
from falcon import testing  # noqa: E402
from seed import seed_data  # noqa: E402
from services import light_svc  # noqa: E402
from services.dye_gate import latest_cloth  # noqa: E402
from session_util import _ser  # noqa: E402

LOT = "LOT-朱红12"
COOKIE_NAME = "dyefast_session"


def dispatcher_headers() -> dict[str, str]:
    cookie = _ser.dumps(
        {"user": {"username": "dispatcher", "role": "dispatcher", "label": "染厂调度"}}
    )
    return {"Cookie": f"{COOKIE_NAME}={cookie}"}


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("DYEFAST_DATA", str(tmp_path))
    ensure_db()
    seed_data()
    return tmp_path


def _light_count() -> int:
    return count_table("light_fast")


def _lot_light_rows() -> list[dict]:
    with connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM light_fast WHERE lot_no=?", (LOT,)
            ).fetchall()
        ]


def test_w1_service_create_rejects_pending_and_official_count_holds(db) -> None:
    before = _light_count()
    with pytest.raises(ValueError) as exc_info:
        light_svc.create_item(
            {
                "test_no": "LT-PEND-W1-01",
                "lot_no": LOT,
                "hours": 20.0,
                "grade": 4.0,
                "status": "未测",
                "note": "待点收偷测日晒",
            },
            "晒样员甲",
        )
    assert "待点收" in str(exc_info.value)
    # 正式日晒列计数一寸不涨，测次表无该批行
    assert _light_count() == before
    assert _lot_light_rows() == []
    # 坯布详情仍是待点收
    assert latest_cloth(LOT)["status"] == "待点收"


def test_w1_open_window_rejects_pending_without_any_window(db) -> None:
    before_light = _light_count()
    with pytest.raises(ValueError) as exc_info:
        light_svc.open_window(LOT, "晒样员甲")
    assert "待点收" in str(exc_info.value)
    assert _light_count() == before_light
    with connect() as conn:
        win_count = conn.execute(
            "SELECT COUNT(*) AS c FROM light_window WHERE lot_no=?", (LOT,)
        ).fetchone()["c"]
    assert win_count == 0
    assert latest_cloth(LOT)["status"] == "待点收"


def test_w1_http_generic_light_post_returns_400_and_count_holds(db) -> None:
    client = testing.TestClient(create_app())
    before = _light_count()
    resp = client.simulate_post(
        "/api/lights",
        headers=dispatcher_headers(),
        json={
            "test_no": "LT-PEND-W1-HTTP",
            "lot_no": LOT,
            "hours": 20,
            "grade": 4,
            "status": "未测",
        },
    )
    assert resp.status_code == 400, resp.text
    assert "待点收" in resp.json["detail"]
    assert _light_count() == before

    listing = client.simulate_get("/api/lights", headers=dispatcher_headers())
    assert listing.status_code == 200
    assert "LT-PEND-W1-HTTP" not in [r["test_no"] for r in listing.json["items"]]

    search = client.simulate_get(
        "/api/lights/search", params={"q": LOT}, headers=dispatcher_headers()
    )
    assert search.status_code == 200
    assert search.json["items"] == []


def test_w1_http_open_window_refusal_is_pinned_in_detail(db) -> None:
    client = testing.TestClient(create_app())
    resp = client.simulate_post(
        "/api/lights/window/open",
        headers=dispatcher_headers(),
        json={"lot_no": LOT},
    )
    assert resp.status_code == 400, resp.text
    assert "待点收" in resp.json["detail"]

    detail = client.simulate_get(
        "/api/lights/readiness",
        params={"lot_no": LOT},
        headers=dispatcher_headers(),
    )
    assert detail.status_code == 200
    data = detail.json
    assert data["gate"]["ok"] is False
    assert data["gate"]["code"] == "pending_receipt"
    assert "待点收" in data["refusal"]
    assert data["lamp"]["status"] == "待点收"


def test_w1_detail_bar_contract_wired_in_lights_page() -> None:
    """拒因必须钉在晒样详情条：页面要有详情条/开窗按钮，脚本要打开窗口并回填拒因。"""
    html = (REPO / "frontend" / "lights.html").read_text(encoding="utf-8")
    js = (REPO / "frontend" / "js" / "pages" / "lights.js").read_text(encoding="utf-8")
    assert 'id="light-detail-bar"' in html
    assert 'id="btn-open-window"' in html
    assert 'id="light-lamp"' in html
    assert "/api/lights/window/open" in js
    assert "light-detail-bar" in js
    assert "readiness" in js
