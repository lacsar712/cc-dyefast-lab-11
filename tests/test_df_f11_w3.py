# -*- coding: utf-8 -*-
"""df-f11 争用失败测（w3）：同一待点收批两名晒样员并发开窗，不得双成/双写。

口径：
- 两路并发对 LOT-朱红12 开窗：必须两路皆被联读锁拒回，light_window / light_fast
  均零行，坯布保持待点收（race_df_pendwash_11 脚本同构）。
- 反向 invariant：已点收批 LOT-靛蓝07 两路并发开窗，只允许一份「日晒中」现行窗
  （应用层事务 + 部分唯一索引双保险），禁止叠成双份。
- 仓库内须有 scripts/race_df_pendwash_11.py 两路抢测脚本，--inproc 自检通过。
"""
from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
BACKEND = REPO / "backend"
SCRIPT = REPO / "scripts" / "race_df_pendwash_11.py"
sys.path.insert(0, str(BACKEND))

from app_factory import create_app  # noqa: E402
from db import connect, ensure_db  # noqa: E402
from falcon import testing  # noqa: E402
from seed import seed_data  # noqa: E402
from services import light_svc  # noqa: E402
from services.dye_gate import latest_cloth  # noqa: E402
from session_util import _ser  # noqa: E402

LOT_PENDING = "LOT-朱红12"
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


def _run_two_clerks(lot_no: str, use_http: bool = False):
    """两路晒样员并发开窗，返回 [(outcome, payload...)]。"""
    outcomes: list[tuple] = []
    barrier = threading.Barrier(2)

    def clerk(actor: str) -> None:
        barrier.wait()
        if use_http:
            client = testing.TestClient(create_app())
            resp = client.simulate_post(
                "/api/lights/window/open",
                headers=dispatcher_headers(),
                json={"lot_no": lot_no, "note": f"并发抢窗-{actor}"},
            )
            if resp.status_code == 200:
                outcomes.append(("ok", resp.json.get("window", {})))
            else:
                outcomes.append(("deny", resp.json.get("detail", resp.text), resp.status_code))
            return
        try:
            win = light_svc.open_window(lot_no, actor, note=f"并发抢窗-{actor}")
            outcomes.append(("ok", win))
        except Exception as exc:  # noqa: BLE001 - 争用路径统一收集
            outcomes.append(("deny", str(exc), getattr(exc, "code", None)))

    t1 = threading.Thread(target=clerk, args=("晒样员乙1",), name="clerk-1")
    t2 = threading.Thread(target=clerk, args=("晒样员乙2",), name="clerk-2")
    t1.start()
    t2.start()
    t1.join(15)
    t2.join(15)
    assert not t1.is_alive() and not t2.is_alive(), "并发线程超时"
    return outcomes


def test_w3_pending_lot_two_clerks_concurrent_open_both_refused_service(db) -> None:
    outcomes = _run_two_clerks(LOT_PENDING)
    assert len(outcomes) == 2
    assert all(o[0] == "deny" for o in outcomes), outcomes
    assert all("待点收" in str(o[1]) for o in outcomes), outcomes

    with connect() as conn:
        win_rows = conn.execute(
            "SELECT * FROM light_window WHERE lot_no=?", (LOT_PENDING,)
        ).fetchall()
        light_n = conn.execute(
            "SELECT COUNT(*) AS c FROM light_fast WHERE lot_no=?", (LOT_PENDING,)
        ).fetchone()["c"]
        audit_denied = conn.execute(
            "SELECT COUNT(*) AS c FROM audit_trail WHERE action='window_denied' AND detail LIKE ?",
            (f"%{LOT_PENDING}%",),
        ).fetchone()["c"]
    assert len(win_rows) == 0
    assert light_n == 0
    assert audit_denied >= 2  # 两次拒回刷都烙进染程账册
    assert latest_cloth(LOT_PENDING)["status"] == "待点收"


def test_w3_pending_lot_two_http_requests_concurrent_both_400(db) -> None:
    outcomes = _run_two_clerks(LOT_PENDING, use_http=True)
    assert len(outcomes) == 2
    assert all(o[0] == "deny" and o[2] == 400 for o in outcomes), outcomes
    with connect() as conn:
        assert conn.execute(
            "SELECT COUNT(*) AS c FROM light_window WHERE lot_no=?", (LOT_PENDING,)
        ).fetchone()["c"] == 0
        assert conn.execute(
            "SELECT COUNT(*) AS c FROM light_fast WHERE lot_no=?", (LOT_PENDING,)
        ).fetchone()["c"] == 0


def test_w3_received_lot_concurrent_open_produces_single_active_window(db) -> None:
    outcomes = _run_two_clerks(LOT_RECEIVED)
    oks = [o for o in outcomes if o[0] == "ok"]
    denies = [o for o in outcomes if o[0] == "deny"]
    assert len(oks) == 1, outcomes
    assert len(denies) == 1, outcomes
    assert "开窗" in str(denies[0][1]) or "日晒中" in str(denies[0][1])

    with connect() as conn:
        active = conn.execute(
            "SELECT * FROM light_window WHERE lot_no=? AND status='日晒中'",
            (LOT_RECEIVED,),
        ).fetchall()
        all_windows = conn.execute(
            "SELECT * FROM light_window WHERE lot_no=?", (LOT_RECEIVED,)
        ).fetchall()
    assert len(active) == 1
    assert len(all_windows) == 1


def test_w3_race_script_exists_and_inproc_passes() -> None:
    assert SCRIPT.is_file(), f"缺少两路并发抢测脚本：{SCRIPT}"
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--inproc"],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"race 脚本失败\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
    assert "RACE_OK" in proc.stdout
