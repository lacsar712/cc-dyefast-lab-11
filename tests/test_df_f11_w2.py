# -*- coding: utf-8 -*-
"""df-f11 失败测乙（w2）：日晒齐套灯不得把待点收坯布涂成「可晒」。

口径：
- cloth_svc 点收灯只认 cloth_lot 最新态：LOT-朱红12=待点收 → 红灯/不可晒；
  LOT-靛蓝07=已点收 → 绿灯/可开日晒窗。
- dye_gate 联读锁跨表联剔：日晒只读「已点收集合」，待点收批进 pending_excluded，
  绝不出现在 ready_collection / 可晒集合。
- 前端日晒页齐套灯与详情条必须消费同一盏灯，红态文案含「待点收」。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
BACKEND = REPO / "backend"
sys.path.insert(0, str(BACKEND))

from app_factory import create_app  # noqa: E402
from db import ensure_db  # noqa: E402
from falcon import testing  # noqa: E402
from seed import seed_data  # noqa: E402
from services import cloth_svc, dye_gate  # noqa: E402
from session_util import _ser  # noqa: E402

LOT_PENDING = "LOT-朱红12"
LOT_PENDING_2 = "LOT-藕荷08"
LOT_RECEIVED = "LOT-靛蓝07"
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


def test_w2_cloth_receipt_lamp_paints_pending_red(db) -> None:
    lamp = cloth_svc.receipt_lamp(LOT_PENDING)
    assert lamp["found"] is True
    assert lamp["received"] is False
    assert lamp["status"] == "待点收"
    assert lamp["lamp"] == "red"
    assert lamp["can_open_light"] is False
    assert "待点收" in lamp["label"]
    assert "禁测日晒" in lamp["label"]
    assert "待点收" in lamp["reason"]

    lamp2 = cloth_svc.receipt_lamp(LOT_RECEIVED)
    assert lamp2["received"] is True
    assert lamp2["lamp"] == "green"
    assert lamp2["can_open_light"] is True
    assert lamp2["reason"] == ""

    missing = cloth_svc.receipt_lamp("LOT-不存在99")
    assert missing["found"] is False
    assert missing["can_open_light"] is False


def test_w2_dye_gate_joint_board_cross_table_excludes_pending(db) -> None:
    board = dye_gate.light_joint_board()
    ready_lots = [row["lot_no"] for row in board["ready_collection"]]
    excluded = {row["lot_no"]: row for row in board["pending_excluded"]}

    assert LOT_RECEIVED in ready_lots
    assert LOT_PENDING not in ready_lots
    assert LOT_PENDING_2 not in ready_lots
    assert LOT_PENDING in excluded
    assert LOT_PENDING_2 in excluded
    # 剔出条目必须带点收态与拒因，供详情条钉死
    assert excluded[LOT_PENDING]["cloth_status"] == "待点收"
    assert "待点收" in excluded[LOT_PENDING]["reason"]

    gate = dye_gate.light_receipt_gate(LOT_PENDING)
    assert gate["ok"] is False
    assert gate["code"] == "pending_receipt"
    assert "待点收" in gate["reason"]
    assert dye_gate.light_receipt_gate(LOT_RECEIVED)["ok"] is True

    assert LOT_PENDING not in dye_gate.light_ready_lots()
    assert LOT_RECEIVED in dye_gate.light_ready_lots()


def test_w2_http_readiness_and_board_lamp_consistent(db) -> None:
    client = testing.TestClient(create_app())
    headers = dispatcher_headers()

    readiness = client.simulate_get(
        "/api/lights/readiness", params={"lot_no": LOT_PENDING}, headers=headers
    )
    assert readiness.status_code == 200
    data = readiness.json
    assert data["lamp"]["lamp"] == "red"
    assert data["lamp"]["can_open_light"] is False
    assert data["lamp"]["status"] == "待点收"
    assert data["gate"]["ok"] is False
    assert data["refusal"] == data["gate"]["reason"]

    cloth_lamp = client.simulate_get(
        f"/api/cloths/lamp/{LOT_PENDING}", headers=headers
    )
    assert cloth_lamp.status_code == 200
    assert cloth_lamp.json["lamp"]["lamp"] == "red"
    assert cloth_lamp.json["lamp"]["can_open_light"] is False

    board = client.simulate_get("/api/lights/board", headers=headers)
    assert board.status_code == 200
    payload = board.json
    assert LOT_PENDING in [r["lot_no"] for r in payload["pending_excluded"]]
    assert LOT_PENDING not in [r["lot_no"] for r in payload["ready_collection"]]


def test_w2_lights_page_lamp_contract_and_css() -> None:
    html = (REPO / "frontend" / "lights.html").read_text(encoding="utf-8")
    js = (REPO / "frontend" / "js" / "pages" / "lights.js").read_text(encoding="utf-8")
    css = (REPO / "frontend" / "css" / "dyefast.css").read_text(encoding="utf-8")
    # 齐套灯本体与灯色样式
    assert 'id="light-lamp"' in html
    assert "lamp-red" in css
    assert "lamp-green" in css
    # 脚本按 readiness 渲染灯态，红态不得写成可晒
    assert "renderLightLamp" in js or "light-lamp" in js
    assert "can_open_light" in js or "canLight" in js
    # 坯布入厂页也要有点收灯对位
    cloth_html = (REPO / "frontend" / "cloths.html").read_text(encoding="utf-8")
    cloth_js = (REPO / "frontend" / "js" / "pages" / "cloths.js").read_text(encoding="utf-8")
    assert 'id="receipt-lamp"' in cloth_html
    assert "/api/cloths/lamp/" in cloth_js
