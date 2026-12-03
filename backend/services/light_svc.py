# -*- coding: utf-8 -*-
"""色牢度染厂台 · 日晒牢度（纺织印染主链，非冷链/坞检/矿样同骨）。"""
from __future__ import annotations

import sqlite3
import uuid
from typing import Any

from db import audit, connect, now_iso


WINDOW_ACTIVE = "日晒中"
WINDOW_CLOSED = "已关窗"


class LightWindowDenied(ValueError):
    """日晒开窗联读锁拒绝（待点收 / 批号不存在 / 同窗重复开窗）。"""

    def __init__(
        self,
        reason: str,
        code: str = "light_window_denied",
        detail: dict[str, Any] | None = None,
    ):
        super().__init__(reason)
        self.reason = reason
        self.code = code
        self.detail = detail or {}


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM light_fast ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM light_fast WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def get_window(window_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM light_window WHERE id=?", (window_id,)).fetchone()
    return dict(r) if r else None


def get_window_by_no(window_no: str) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM light_window WHERE window_no=?", (window_no,)).fetchone()
    return dict(r) if r else None


def list_windows(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM light_window ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def _new_window_no(lot_no: str) -> str:
    stamp = now_iso().replace("-", "").replace(":", "").replace("T", "").replace("Z", "")
    return f"LW-{lot_no}-{stamp}-{uuid.uuid4().hex[:6].upper()}"


def open_window(
    lot_no: str,
    actor: str,
    *,
    window_no: str | None = None,
    note: str = "",
    reason: str = "",
) -> dict[str, Any]:
    """晒样席点开日晒窗（df-f11 唯一开窗写口）。

    锁序：cloth_svc 点收灯 → dye_gate 联读锁（跨表联剔待点收 + 同窗预检）
    → 本函数窗账事务 ``BEGIN IMMEDIATE`` 复查 + 部分唯一索引
    ``ux_light_window_active`` 硬兜底。拒绝时先烙拒回审计再抛
    ``LightWindowDenied``（ValueError 子类，路由转 400）；任何拒绝路径都
    不产生 light_window / light_fast 行，日晒计数不涨、坯布保持原态。
    """
    lot_no = str(lot_no or "").strip()
    if not lot_no:
        raise LightWindowDenied("lot_no不能为空", code="bad_request")

    from services.dye_gate import light_window_gate

    gate = light_window_gate(lot_no)
    if not gate["ok"]:
        audit(
            "light_window",
            None,
            "window_denied",
            f"{gate['code']}: {gate['reason']}",
            actor or "system",
        )
        raise LightWindowDenied(gate["reason"], code=gate["code"], detail=gate)

    wno = str(window_no or _new_window_no(lot_no))
    ts = now_iso()
    try:
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT * FROM light_window WHERE lot_no=? AND status=? "
                "ORDER BY id DESC LIMIT 1",
                (lot_no, WINDOW_ACTIVE),
            ).fetchone()
            if existing is not None:
                conn.rollback()
                raise LightWindowDenied(
                    f"日晒窗 {existing['window_no']} 仍在日晒中，"
                    "同窗现行记录禁止叠开第二份",
                    code="window_already_open",
                )
            cur = conn.execute(
                "INSERT INTO light_window("
                "window_no, lot_no, actor, status, reason, note, "
                "opened_at, closed_at, created_at, updated_at"
                ") VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    wno,
                    lot_no,
                    actor or "system",
                    WINDOW_ACTIVE,
                    reason or "",
                    note or "",
                    ts,
                    None,
                    ts,
                    ts,
                ),
            )
            conn.commit()
            window_id = int(cur.lastrowid)
    except sqlite3.IntegrityError as exc:
        # 两路并发同时穿过预检：部分唯一索引兜底，同一批只留一份「日晒中」。
        existing_win: dict[str, Any] | None = None
        with connect() as conn:
            row = conn.execute(
                "SELECT * FROM light_window WHERE lot_no=? AND status=? "
                "ORDER BY id DESC LIMIT 1",
                (lot_no, WINDOW_ACTIVE),
            ).fetchone()
            existing_win = dict(row) if row else None
        audit(
            "light_window",
            existing_win["id"] if existing_win else None,
            "window_denied",
            "race_blocked: 并发开窗被唯一锁拦截 "
            f"{lot_no} {existing_win['window_no'] if existing_win else wno}",
            actor or "system",
        )
        raise LightWindowDenied(
            f"该批日晒窗已在开窗中"
            f"（{existing_win['window_no'] if existing_win else wno}），"
            "并发开窗被锁拦截，禁止双写",
            code="window_already_open",
            detail={"active_window": existing_win},
        ) from exc

    item = get_window(window_id)
    if not item:
        raise LightWindowDenied("开窗后读取窗账失败", code="read_after_write_failed")
    audit(
        "light_window",
        window_id,
        "window_open",
        f"开日晒窗 {wno}（{lot_no}，{WINDOW_ACTIVE}）",
        actor or "system",
    )
    return item


def close_window(item_id: int, actor: str, note: str = "") -> dict[str, Any]:
    old = get_window(item_id)
    if not old:
        raise ValueError("日晒窗记录不存在")
    if old.get("status") == WINDOW_CLOSED:
        return old
    ts = now_iso()
    with connect() as conn:
        conn.execute(
            "UPDATE light_window SET status=?, closed_at=?, note=?, updated_at=? WHERE id=?",
            (WINDOW_CLOSED, ts, note or old.get("note") or "", ts, item_id),
        )
        conn.commit()
    audit(
        "light_window",
        item_id,
        "window_close",
        f"日晒窗 {old.get('window_no')} 关窗",
        actor or "system",
    )
    item = get_window(item_id)
    if not item:
        raise ValueError("关窗后读取失败")
    return item


# 命名别名：抢测脚本/验收方可按 open_light_window 对位调用。
open_light_window = open_window


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '未测')
    data.setdefault("note", '')
    data.setdefault("actor", 'system')
    if data.get("test_no") in (None, ""):
        raise ValueError("test_no不能为空")
    if data.get("lot_no") in (None, ""):
        raise ValueError("lot_no不能为空")
    if data.get("hours") in (None, ""):
        raise ValueError("hours不能为空")
    if data.get("grade") in (None, ""):
        raise ValueError("grade不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")
    data["hours"] = float(data["hours"])
    data["grade"] = float(data["grade"])

    # df-f11 联读锁：待点收坯布不得写出日晒测次（跨表联剔，正式计数不涨）。
    from services.dye_gate import light_receipt_gate

    lot_key = str(data.get("lot_no") or "").strip()
    receipt = light_receipt_gate(lot_key)
    if not receipt["ok"]:
        audit(
            "light_fast",
            None,
            "write_denied",
            f"{receipt['code']}: {receipt['reason']}",
            actor or "system",
        )
        raise ValueError(receipt["reason"])

    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    if 'actor' in ['test_no', 'lot_no', 'hours', 'grade', 'status', 'note', 'actor', 'created_at', 'updated_at']:
        data["actor"] = actor or data.get("actor") or "system"
    cols = ['test_no', 'lot_no', 'hours', 'grade', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO light_fast (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        conn.commit()
        item_id = int(cur.lastrowid)
    audit("light_fast", item_id, "create", "日晒牢度写入", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status
    validate_status("light_fast", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    # df-f11：待点收批的日晒测次同样不许推进状态（读引用已跨表联剔）。
    from services.dye_gate import light_receipt_gate

    receipt = light_receipt_gate(str(old.get("lot_no") or ""))
    if not receipt["ok"]:
        audit(
            "light_fast",
            item_id,
            "status_denied",
            f"{receipt['code']}: {receipt['reason']}",
            actor or "system",
        )
        raise ValueError(receipt["reason"])
    with connect() as conn:
        conn.execute(
            "UPDATE light_fast SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    audit("light_fast", item_id, "status", transition_note("light_fast", str(old.get("status")), status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
    return {"title": "日晒牢度", "total": len(rows), "by_status": by}


def page_bundle() -> dict[str, Any]:
    return {
        "service": "light_svc.py",
        "title": "日晒牢度",
        "table": "light_fast",
        "summary": summarize(),
        "note": "日晒牢度写口只服务本工序；下游可读须走 dye_gate 联读。",
    }


def lot_snapshot(lot_no: str) -> dict[str, Any]:
    with connect() as conn:
        cloth = conn.execute("SELECT * FROM cloth_lot WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,)).fetchone()
        recipe = conn.execute("SELECT * FROM dye_recipe WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,)).fetchone()
        pad = conn.execute("SELECT * FROM pad_run WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,)).fetchone()
        wash = conn.execute("SELECT * FROM wash_fast WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,)).fetchone()
        rub = conn.execute("SELECT * FROM rub_fast WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,)).fetchone()
        light = conn.execute("SELECT * FROM light_fast WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,)).fetchone()
        grade = conn.execute("SELECT * FROM delta_grade WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,)).fetchone()
        card = conn.execute("SELECT * FROM shade_card WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,)).fetchone()
    return {
        "lot_no": lot_no,
        "cloth": dict(cloth) if cloth else None,
        "recipe": dict(recipe) if recipe else None,
        "pad": dict(pad) if pad else None,
        "wash": dict(wash) if wash else None,
        "rub": dict(rub) if rub else None,
        "light": dict(light) if light else None,
        "grade": dict(grade) if grade else None,
        "card": dict(card) if card else None,
    }


def loom_check_01() -> str:
    """织机值班核对 1：日晒牢度与邻工序对照。"""
    s = summarize()
    return '日晒牢度核对1 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_02() -> str:
    """织机值班核对 2：日晒牢度与邻工序对照。"""
    s = summarize()
    return '日晒牢度核对2 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_03() -> str:
    """织机值班核对 3：日晒牢度与邻工序对照。"""
    s = summarize()
    return '日晒牢度核对3 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_04() -> str:
    """织机值班核对 4：日晒牢度与邻工序对照。"""
    s = summarize()
    return '日晒牢度核对4 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_05() -> str:
    """织机值班核对 5：日晒牢度与邻工序对照。"""
    s = summarize()
    return '日晒牢度核对5 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_06() -> str:
    """织机值班核对 6：日晒牢度与邻工序对照。"""
    s = summarize()
    return '日晒牢度核对6 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_07() -> str:
    """织机值班核对 7：日晒牢度与邻工序对照。"""
    s = summarize()
    return '日晒牢度核对7 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_08() -> str:
    """织机值班核对 8：日晒牢度与邻工序对照。"""
    s = summarize()
    return '日晒牢度核对8 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_09() -> str:
    """织机值班核对 9：日晒牢度与邻工序对照。"""
    s = summarize()
    return '日晒牢度核对9 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_10() -> str:
    """织机值班核对 10：日晒牢度与邻工序对照。"""
    s = summarize()
    return '日晒牢度核对10 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_11() -> str:
    """织机值班核对 11：日晒牢度与邻工序对照。"""
    s = summarize()
    return '日晒牢度核对11 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_12() -> str:
    """织机值班核对 12：日晒牢度与邻工序对照。"""
    s = summarize()
    return '日晒牢度核对12 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_13() -> str:
    """织机值班核对 13：日晒牢度与邻工序对照。"""
    s = summarize()
    return '日晒牢度核对13 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_14() -> str:
    """织机值班核对 14：日晒牢度与邻工序对照。"""
    s = summarize()
    return '日晒牢度核对14 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_15() -> str:
    """织机值班核对 15：日晒牢度与邻工序对照。"""
    s = summarize()
    return '日晒牢度核对15 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_16() -> str:
    """织机值班核对 16：日晒牢度与邻工序对照。"""
    s = summarize()
    return '日晒牢度核对16 total=' + str(s['total']) + ' by=' + str(s['by_status'])


def loom_bundle() -> list[str]:
    return [fn() for fn in [loom_check_01, loom_check_02, loom_check_03, loom_check_04, loom_check_05, loom_check_06, loom_check_07, loom_check_08, loom_check_09, loom_check_10, loom_check_11, loom_check_12, loom_check_13, loom_check_14, loom_check_15, loom_check_16]]
