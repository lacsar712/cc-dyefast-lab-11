#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""race_df_pendwash_11 · LOT-朱红12 待点收批两路晒样员并发抢开日晒窗。

工单口径（df-f11）：
- LOT-朱红12 仍为「待点收」时，两名晒样员并发开窗必须双双被联读锁拒回；
- 不得写出 light_window / light_fast，正式日晒计数不涨，坯布保持待点收；
- 若实现退化为「先写后拦」或单点假绿，本脚本以非零退出码见红。

两种跑法：
  python scripts/race_df_pendwash_11.py                 # 打活服务（默认 127.0.0.1:13400）
  python scripts/race_df_pendwash_11.py --inproc        # 进程内服务层并发自检（自带临时库）
  python scripts/race_df_pendwash_11.py --base http://127.0.0.1:13410
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BACKEND = REPO / "backend"
DEFAULT_LOT = "LOT-朱红12"
COOKIE_NAME = "dyefast_session"


def _emit(line: str) -> None:
    print(f"[race_df_pendwash_11 {time.strftime('%H:%M:%S')}] {line}", flush=True)


# ---------------------------------------------------------------------------
# 进程内模式：直接调 light_svc.open_window，两路线程 + Barrier 同时抢窗
# ---------------------------------------------------------------------------
def run_inproc(lot_no: str = DEFAULT_LOT) -> int:
    tmp_dir = tempfile.mkdtemp(prefix="race_df_pendwash_11_")
    os.environ["DYEFAST_DATA"] = tmp_dir
    sys.path.insert(0, str(BACKEND))

    from db import connect, ensure_db  # noqa: E402
    from seed import seed_data  # noqa: E402
    from services import light_svc  # noqa: E402
    from services.dye_gate import latest_cloth  # noqa: E402

    ensure_db()
    seed_data()
    _emit(f"inproc 临时库={tmp_dir} lot={lot_no} 坯布态={latest_cloth(lot_no)['status']}")

    outcomes: list[tuple] = []
    barrier = threading.Barrier(2)

    def clerk(actor: str) -> None:
        barrier.wait()
        t0 = time.time()
        try:
            win = light_svc.open_window(lot_no, actor, note="两路并发抢测")
            outcomes.append(("ok", win.get("window_no"), round((time.time() - t0) * 1000, 1)))
        except Exception as exc:  # noqa: BLE001
            outcomes.append(
                ("deny", str(exc), getattr(exc, "code", None),
                 round((time.time() - t0) * 1000, 1))
            )

    threads = [
        threading.Thread(target=clerk, args=("晒样员甲-race11",), name="clerk-A"),
        threading.Thread(target=clerk, args=("晒样员乙-race11",), name="clerk-B"),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    if any(t.is_alive() for t in threads):
        _emit("RACE_FAIL 并发线程超时")
        return 2

    for i, o in enumerate(outcomes, 1):
        _emit(f"晒样员{i} 结果={o}")

    with connect() as conn:
        win_n = conn.execute(
            "SELECT COUNT(*) AS c FROM light_window WHERE lot_no=?", (lot_no,)
        ).fetchone()["c"]
        light_n = conn.execute(
            "SELECT COUNT(*) AS c FROM light_fast WHERE lot_no=?", (lot_no,)
        ).fetchone()["c"]
        cloth_status = latest_cloth(lot_no)["status"]

    _emit(f"账册核对 light_window={win_n} light_fast={light_n} cloth_status={cloth_status}")

    ok = (
        len(outcomes) == 2
        and all(o[0] == "deny" for o in outcomes)
        and all("待点收" in str(o[1]) for o in outcomes)
        and win_n == 0
        and light_n == 0
        and cloth_status == "待点收"
    )
    if ok:
        _emit("RACE_OK 两路并发抢窗双双拒回；计数不涨；坯布仍待点收；无叠双份")
        return 0
    _emit("RACE_FAIL 待点收批出现开窗/测次/状态漂移或并发双成")
    return 1


# ---------------------------------------------------------------------------
# HTTP 模式：登录活服务，两路真实并发 POST /api/lights/window/open
# ---------------------------------------------------------------------------
def _request(method: str, url: str, payload: dict | None = None,
             cookie: str | None = None, timeout: int = 20) -> tuple[int, dict]:
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, json.loads(raw or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            body = json.loads(raw or "{}")
        except json.JSONDecodeError:
            body = {"detail": raw}
        return exc.code, body
    except urllib.error.URLError as exc:
        return 0, {"detail": f"连接失败：{exc}"}


def _login(base: str, user: str, password: str) -> str:
    cj = CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    req = urllib.request.Request(
        f"{base}/api/login",
        data=json.dumps({"username": user, "password": password}).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    with opener.open(req, timeout=10) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    if not body.get("ok"):
        raise RuntimeError(f"登录失败：{body}")
    for ck in cj:
        if ck.name == COOKIE_NAME:
            return f"{COOKIE_NAME}={ck.value}"
    raise RuntimeError("登录后未取得会话 Cookie")


def run_http(base: str, user: str, password: str, lot_no: str) -> int:
    base = base.rstrip("/")
    cookie = _login(base, user, password)
    _emit(f"已登录 {user} @ {base}；并发目标 lot={lot_no}")

    outcomes: list[tuple] = []
    barrier = threading.Barrier(2)

    def clerk(actor: str) -> None:
        barrier.wait()
        t0 = time.time()
        status, body = _request(
            "POST",
            f"{base}/api/lights/window/open",
            {"lot_no": lot_no, "note": f"两路并发抢测-{actor}"},
            cookie=cookie,
        )
        outcomes.append(
            (actor, status, body.get("code"), body.get("detail") or body,
             round((time.time() - t0) * 1000, 1))
        )

    threads = [
        threading.Thread(target=clerk, args=("晒样员甲-race11",), name="http-clerk-A"),
        threading.Thread(target=clerk, args=("晒样员乙-race11",), name="http-clerk-B"),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(25)
    if any(t.is_alive() for t in threads):
        _emit("RACE_FAIL HTTP 并发线程超时")
        return 2

    for o in outcomes:
        _emit(f"请求 {o[0]} status={o[1]} code={o[2]} ms={o[4]} detail={o[3]}")

    # 战后对账：详情条/联读板/日晒列表
    _, readiness = _request(
        "GET", f"{base}/api/lights/readiness?lot_no={urllib.parse.quote(lot_no)}",
        cookie=cookie,
    )
    _, board = _request("GET", f"{base}/api/lights/board", cookie=cookie)
    _, listing = _request("GET", f"{base}/api/lights/search?q={urllib.parse.quote(lot_no)}", cookie=cookie)

    pending_lots = {r.get("lot_no") for r in board.get("pending_excluded", [])}
    ready_lots = {r.get("lot_no") for r in board.get("ready_collection", [])}
    win_for_lot = [w for w in board.get("windows", []) if w.get("lot_no") == lot_no]
    light_rows = [r for r in listing.get("items", []) if r.get("lot_no") == lot_no]
    lamp = (readiness.get("lamp") or {})
    gate = readiness.get("gate") or {}

    _emit(
        f"对账 lamp={lamp.get('lamp')}/{lamp.get('status')} gate={gate.get('code')} "
        f"refusal={readiness.get('refusal')}"
    )
    _emit(
        f"对账 pending_excluded含目标={lot_no in pending_lots}；"
        f"ready集合含目标={lot_no in ready_lots}；窗账行={len(win_for_lot)}；"
        f"日晒测次行={len(light_rows)}"
    )

    ok = (
        len(outcomes) == 2
        and all(o[1] == 400 and "待点收" in str(o[3]) for o in outcomes)
        and gate.get("ok") is False
        and gate.get("code") == "pending_receipt"
        and lamp.get("lamp") == "red"
        and lot_no in pending_lots
        and lot_no not in ready_lots
        and len(win_for_lot) == 0
        and len(light_rows) == 0
    )
    if ok:
        _emit("RACE_OK 两路 HTTP 并发开窗双双 400 拒回；详情条钉因；跨表联剔；零双写")
        return 0
    _emit("RACE_FAIL HTTP 争用收口不满足（可能双成/计数上涨/灯被涂绿）")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="df-f11 LOT-朱红12 两路并发抢测")
    parser.add_argument("--inproc", action="store_true", help="进程内服务层并发自检")
    parser.add_argument("--base", default=os.environ.get("DYEFAST_BASE_URL", "http://127.0.0.1:13400"))
    parser.add_argument("--user", default=os.environ.get("DYEFAST_USER", "dispatcher"))
    parser.add_argument("--password", default=os.environ.get("DYEFAST_PASSWORD", "dyefast"))
    parser.add_argument("--lot", default=os.environ.get("RACE_LOT", DEFAULT_LOT))
    args = parser.parse_args(argv)
    if args.inproc:
        return run_inproc(args.lot)
    return run_http(args.base, args.user, args.password, args.lot)


if __name__ == "__main__":
    raise SystemExit(main())
