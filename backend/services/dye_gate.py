# -*- coding: utf-8 -*-
"""染程只读联检（与 coldspan linkage / assay chain 语义正交）。"""
from __future__ import annotations
from typing import Any
from db import connect

def _one(sql: str, args: tuple[Any, ...]) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute(sql, args).fetchone()
    return dict(r) if r else None

def latest_cloth(lot_no: str):
    return _one("SELECT * FROM cloth_lot WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,))

def latest_recipe(lot_no: str):
    return _one("SELECT * FROM dye_recipe WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,))

def latest_pad(lot_no: str):
    return _one("SELECT * FROM pad_run WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,))

def latest_wash(lot_no: str):
    return _one("SELECT * FROM wash_fast WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,))

def latest_rub(lot_no: str):
    return _one("SELECT * FROM rub_fast WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,))

def latest_light(lot_no: str):
    return _one("SELECT * FROM light_fast WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,))

def latest_grade(lot_no: str):
    return _one("SELECT * FROM delta_grade WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,))

def latest_card(lot_no: str):
    return _one("SELECT * FROM shade_card WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,))

def cloth_ready(lot_no: str) -> bool:
    c = latest_cloth(lot_no)
    return bool(c and c.get("status") == "已点收")

def recipe_fixed(lot_no: str) -> bool:
    r = latest_recipe(lot_no)
    return bool(r and r.get("status") == "定方")

def pad_fallen(lot_no: str) -> bool:
    p = latest_pad(lot_no)
    return bool(p and p.get("status") == "已落布")

def wash_ok(lot_no: str) -> bool:
    w = latest_wash(lot_no)
    return bool(w and w.get("status") == "达标")

def rub_ok(lot_no: str) -> bool:
    r = latest_rub(lot_no)
    return bool(r and r.get("status") == "达标")

def light_ok(lot_no: str) -> bool:
    l = latest_light(lot_no)
    return bool(l and l.get("status") == "达标")

# ---------------------------------------------------------------------------
# df-f11 · 日晒开窗联读锁（跨表联剔：cloth_lot 点收态 × light_fast/light_window）
# 本切口只挡「待点收坯布开日晒窗」；不叠加工序链上的配方/轧染闸。
# ---------------------------------------------------------------------------

LIGHT_WINDOW_ACTIVE = "日晒中"
LIGHT_WINDOW_CLOSED = "已关窗"


def latest_active_light_window(lot_no: str) -> dict[str, Any] | None:
    return _one(
        "SELECT * FROM light_window WHERE lot_no=? AND status=? "
        "ORDER BY id DESC LIMIT 1",
        (lot_no, LIGHT_WINDOW_ACTIVE),
    )


def light_receipt_gate(lot_no: str) -> dict[str, Any]:
    """联读锁第一闸：只认 cloth_svc 点收灯。待点收/不存在一律拒，且不给写口让路。"""
    from services.cloth_svc import receipt_lamp

    lamp = receipt_lamp(lot_no)
    if not lamp.get("found"):
        return {
            "ok": False,
            "code": "cloth_missing",
            "reason": lamp["reason"],
            "lamp": lamp,
        }
    if not lamp.get("can_open_light"):
        return {
            "ok": False,
            "code": "pending_receipt",
            "reason": lamp["reason"],
            "lamp": lamp,
        }
    return {"ok": True, "code": "ok", "reason": "", "lamp": lamp}


def light_window_gate(lot_no: str) -> dict[str, Any]:
    """开窗总闸 = 点收联读锁 + 同窗单份锁（现行窗不得叠成双份）。"""
    receipt = light_receipt_gate(lot_no)
    if not receipt["ok"]:
        return {**receipt, "active_window": None}
    active = latest_active_light_window(lot_no)
    if active:
        return {
            "ok": False,
            "code": "window_already_open",
            "reason": (
                f"日晒窗 {active.get('window_no')}（{lot_no}）仍在「日晒中」，"
                "同窗现行记录禁止叠开第二份"
            ),
            "lamp": receipt["lamp"],
            "active_window": active,
        }
    return {
        "ok": True,
        "code": "ok",
        "reason": "",
        "lamp": receipt["lamp"],
        "active_window": None,
    }


def light_joint_board() -> dict[str, Any]:
    """日晒栏联读读模型：以 cloth_lot 点收态为基表跨表联剔。

    - ready_collection：仅「已点收」批，附最新日晒测次与现行窗（日晒栏唯一可晒集合）；
    - pending_excluded：「待点收」批全部剔出，即使存在误写的 light_fast 也只作剔除留痕；
    - windows：日晒窗账册（日晒中/已关窗分开列，不与测次叠两套）；
    - stray_light：有日晒测次但坯布批缺失的孤儿记录，供账册核对。
    """
    with connect() as conn:
        cloths = [
            dict(r)
            for r in conn.execute("SELECT * FROM cloth_lot ORDER BY id DESC").fetchall()
        ]
        lights = [
            dict(r)
            for r in conn.execute("SELECT * FROM light_fast ORDER BY id DESC").fetchall()
        ]
        windows = [
            dict(r)
            for r in conn.execute("SELECT * FROM light_window ORDER BY id DESC").fetchall()
        ]

    latest_light_by_lot: dict[str, dict[str, Any]] = {}
    for row in lights:  # 已按 id DESC，首条即最新
        latest_light_by_lot.setdefault(str(row.get("lot_no")), row)
    active_window_by_lot: dict[str, dict[str, Any]] = {}
    closed_windows_by_lot: dict[str, list[dict[str, Any]]] = {}
    for row in windows:
        lot = str(row.get("lot_no"))
        if row.get("status") == LIGHT_WINDOW_ACTIVE:
            active_window_by_lot.setdefault(lot, row)
        else:
            closed_windows_by_lot.setdefault(lot, []).append(row)

    ready_collection: list[dict[str, Any]] = []
    pending_excluded: list[dict[str, Any]] = []
    known_lots: set[str] = set()
    for cloth in cloths:
        lot = str(cloth["lot_no"])
        known_lots.add(lot)
        base = {
            "lot_no": lot,
            "cloth_status": cloth.get("status"),
            "fabric": cloth.get("fabric"),
            "latest_light": latest_light_by_lot.get(lot),
            "active_window": active_window_by_lot.get(lot),
            "closed_windows": closed_windows_by_lot.get(lot, []),
        }
        if cloth.get("status") == "已点收":
            ready_collection.append(base)
        else:
            from services.cloth_svc import receipt_lamp

            lamp = receipt_lamp(lot)
            pending_excluded.append({**base, "lamp": lamp, "reason": lamp["reason"]})

    stray_light = [
        row for lot, row in latest_light_by_lot.items() if lot not in known_lots
    ]
    return {
        "ready_collection": ready_collection,
        "pending_excluded": pending_excluded,
        "windows": windows,
        "active_windows": list(active_window_by_lot.values()),
        "closed_windows": [
            w for ws in closed_windows_by_lot.values() for w in ws
        ],
        "stray_light": stray_light,
        "rule": "日晒栏只读已点收集合；待点收跨表联剔，不得涂成可晒；窗账与测次不叠两套。",
    }


def light_ready_lots() -> list[str]:
    """日晒可晒集合（仅已点收批），供各写口/验收脚本对位。"""
    return [row["lot_no"] for row in light_joint_board()["ready_collection"]]


def light_detail(lot_no: str) -> dict[str, Any]:
    """晒样详情条聚合：点收灯 + 联读锁裁决 + 坯布态 + 最新测次 + 现行窗。

    语义拆分：待点收/批号不存在 = 硬拒（refusal 非空，红条）；
    已点收且已有现行窗 = window_active（绿条展示现行窗，不算拒因）；
    已点收无现行窗 = ready（可开窗）。
    """
    gate = light_window_gate(lot_no)
    hard_deny = gate["code"] in ("pending_receipt", "cloth_missing")
    active = gate.get("active_window")
    if hard_deny:
        state = "denied"
        refusal = gate["reason"]
        notice = ""
    elif active:
        state = "window_active"
        refusal = ""
        notice = gate["reason"]  # 同窗单份锁提示，供重复开窗时对位
    else:
        state = "ready"
        refusal = ""
        notice = ""
    return {
        "lot_no": lot_no,
        "state": state,
        "lamp": gate.get("lamp"),
        "gate": {
            "ok": gate["ok"],
            "code": gate["code"],
            "reason": gate["reason"],
        },
        "refusal": refusal,
        "notice": notice,
        "cloth": latest_cloth(lot_no),
        "latest_light": latest_light(lot_no),
        "active_window": active,
        "board_rule": "待点收禁测日晒；拒因钉在晒样详情条；同窗现行禁叠双份。",
    }


def grade_pass(lot_no: str) -> bool:
    g = latest_grade(lot_no)
    return bool(g and g.get("status") == "已判" and g.get("rank") in ("A级", "B级"))

def explain_blockers(lot_no: str) -> list[str]:
    reasons: list[str] = []
    c = latest_cloth(lot_no)
    if not c:
        return ["坯布批号不存在"]
    if c.get("status") != "已点收":
        reasons.append("坯布仍待点收")
    r = latest_recipe(lot_no)
    if not r:
        reasons.append("尚无染液配方")
    elif r.get("status") != "定方":
        reasons.append("配方仍为试配")
    p = latest_pad(lot_no)
    if not p:
        reasons.append("尚无轧染开车")
    elif p.get("status") == "待开":
        reasons.append("轧染尚未开车")
    elif p.get("status") == "轧染中":
        reasons.append("轧染仍在开车中")
    for name, fn, ok_word in (
        ("皂洗", latest_wash, "达标"),
        ("摩擦", latest_rub, "达标"),
        ("日晒", latest_light, "达标"),
    ):
        row = fn(lot_no)
        if not row:
            reasons.append(f"尚无{name}牢度")
        elif row.get("status") == "未测":
            reasons.append(f"{name}牢度未测")
        elif row.get("status") != ok_word:
            reasons.append(f"{name}牢度未达标")
    g = latest_grade(lot_no)
    if not g:
        reasons.append("尚无色差判级")
    elif g.get("status") != "已判":
        reasons.append("色差仍待判")
    elif g.get("rank") == "退染":
        reasons.append("色差档为退染")
    return reasons

def can_seal_card(lot_no: str) -> dict[str, Any]:
    blockers = explain_blockers(lot_no)
    return {"ok": not blockers, "blockers": blockers, "lot_no": lot_no}

def snapshot(lot_no: str) -> dict[str, Any]:
    return {
        "lot_no": lot_no,
        "cloth": latest_cloth(lot_no),
        "recipe": latest_recipe(lot_no),
        "pad": latest_pad(lot_no),
        "wash": latest_wash(lot_no),
        "rub": latest_rub(lot_no),
        "light": latest_light(lot_no),
        "grade": latest_grade(lot_no),
        "card": latest_card(lot_no),
        "flags": {
            "cloth_ok": cloth_ready(lot_no),
            "recipe_ok": recipe_fixed(lot_no),
            "pad_ok": pad_fallen(lot_no),
            "wash_ok": wash_ok(lot_no),
            "rub_ok": rub_ok(lot_no),
            "light_ok": light_ok(lot_no),
            "grade_ok": grade_pass(lot_no),
        },
        "blockers": explain_blockers(lot_no),
    }

def lab_overview() -> dict[str, Any]:
    with connect() as conn:
        lots = [dict(r) for r in conn.execute("SELECT lot_no, status FROM cloth_lot ORDER BY id DESC LIMIT 40").fetchall()]
        pending_pad = int(conn.execute("SELECT COUNT(*) AS c FROM pad_run WHERE status!='已落布'").fetchone()["c"])
        fail_wash = int(conn.execute("SELECT COUNT(*) AS c FROM wash_fast WHERE status='未达标'").fetchone()["c"])
        draft_cards = int(conn.execute("SELECT COUNT(*) AS c FROM shade_card WHERE status='草稿色卡'").fetchone()["c"])
        reject = int(conn.execute("SELECT COUNT(*) AS c FROM delta_grade WHERE rank='退染'").fetchone()["c"])
    risky = [{"lot_no": x["lot_no"], "blockers": explain_blockers(x["lot_no"])} for x in lots[:15] if explain_blockers(x["lot_no"])]
    return {
        "lots": lots,
        "pending_pad": pending_pad,
        "fail_wash": fail_wash,
        "draft_cards": draft_cards,
        "reject_grades": reject,
        "risky": risky,
        "note": "总览只读；无扣留/贯验字段。",
    }

def evaluate(lot_no: str) -> dict[str, Any]:
    return {"snapshot": snapshot(lot_no), "seal": can_seal_card(lot_no), "blockers": explain_blockers(lot_no)}

def refusal_examples() -> list[str]:
    return [
        "待点收坯布不得定方",
        "试配配方不得轧染开车",
        "轧染中禁止测三项牢度",
        "三项牢度未测不得判色差",
        "退染色差不得封出厂色卡",
        "草稿色卡不得冒充已封样",
    ]

def self_check() -> dict[str, Any]:
    return {"helpers": ["cloth_ready", "recipe_fixed", "pad_fallen", "wash_ok", "rub_ok", "light_ok", "grade_pass", "explain_blockers", "can_seal_card"], "refusals": refusal_examples()}


def stage_matrix(lot_no: str) -> list[dict[str, Any]]:
    """八工序可读矩阵，供色卡页与验收脚本对照。"""
    rows = [
        ("坯布入厂", latest_cloth(lot_no), "已点收"),
        ("染液配方", latest_recipe(lot_no), "定方"),
        ("轧染开车", latest_pad(lot_no), "已落布"),
        ("皂洗牢度", latest_wash(lot_no), "达标"),
        ("摩擦牢度", latest_rub(lot_no), "达标"),
        ("日晒牢度", latest_light(lot_no), "达标"),
        ("色差判级", latest_grade(lot_no), "已判"),
        ("出厂色卡", latest_card(lot_no), "已封样"),
    ]
    out: list[dict[str, Any]] = []
    for name, row, expect in rows:
        st = str((row or {}).get("status") or "缺失")
        out.append({
            "stage": name,
            "status": st,
            "expect": expect,
            "ok": bool(row) and (st == expect or (name == "色差判级" and st == "已判" and (row or {}).get("rank") in ("A级", "B级"))),
            "present": bool(row),
        })
    return out


def fastness_bundle(lot_no: str) -> dict[str, Any]:
    """三项牢度并读；任一未测则判级口应拒。"""
    wash = latest_wash(lot_no)
    rub = latest_rub(lot_no)
    light = latest_light(lot_no)
    missing = []
    if not wash or wash.get("status") == "未测":
        missing.append("皂洗")
    if not rub or rub.get("status") == "未测":
        missing.append("摩擦")
    if not light or light.get("status") == "未测":
        missing.append("日晒")
    failed = []
    if wash and wash.get("status") == "未达标":
        failed.append("皂洗")
    if rub and rub.get("status") == "未达标":
        failed.append("摩擦")
    if light and light.get("status") == "未达标":
        failed.append("日晒")
    return {
        "lot_no": lot_no,
        "wash": wash,
        "rub": rub,
        "light": light,
        "missing": missing,
        "failed": failed,
        "all_ok": not missing and not failed,
    }


def pad_gate_for_fastness(lot_no: str) -> dict[str, Any]:
    """轧染未落布时三项牢度写口应拒。"""
    pad = latest_pad(lot_no)
    if not pad:
        return {"ok": False, "reason": "尚无轧染开车"}
    if pad.get("status") == "待开":
        return {"ok": False, "reason": "轧染尚未开车"}
    if pad.get("status") == "轧染中":
        return {"ok": False, "reason": "轧染仍在开车中，禁止测牢度"}
    if pad.get("status") != "已落布":
        return {"ok": False, "reason": f"轧染状态异常：{pad.get('status')}"}
    return {"ok": True, "reason": "", "run_no": pad.get("run_no")}


def recipe_gate_for_pad(lot_no: str) -> dict[str, Any]:
    if not cloth_ready(lot_no):
        return {"ok": False, "reason": "坯布未点收"}
    r = latest_recipe(lot_no)
    if not r:
        return {"ok": False, "reason": "尚无染液配方"}
    if r.get("status") != "定方":
        return {"ok": False, "reason": "配方仍为试配"}
    return {"ok": True, "reason": "", "recipe_no": r.get("recipe_no")}


def grade_gate_for_card(lot_no: str) -> dict[str, Any]:
    g = latest_grade(lot_no)
    if not g:
        return {"ok": False, "reason": "尚无色差判级"}
    if g.get("status") != "已判":
        return {"ok": False, "reason": "色差仍待判"}
    if g.get("rank") == "退染":
        return {"ok": False, "reason": "色差档为退染，不得封色卡"}
    if g.get("rank") not in ("A级", "B级"):
        return {"ok": False, "reason": f"色差档不可封样：{g.get('rank')}"}
    return {"ok": True, "reason": "", "grade_no": g.get("grade_no"), "rank": g.get("rank")}


def triage_queue(limit: int = 20) -> list[dict[str, Any]]:
    with connect() as conn:
        lots = [str(r["lot_no"]) for r in conn.execute(
            "SELECT lot_no FROM cloth_lot ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()]
    queue: list[dict[str, Any]] = []
    for lot in lots:
        blockers = explain_blockers(lot)
        if blockers:
            queue.append({"lot_no": lot, "blocker_count": len(blockers), "top": blockers[:3], "stages": stage_matrix(lot)})
    queue.sort(key=lambda x: (-x["blocker_count"], x["lot_no"]))
    return queue


def dye_report(lot_no: str) -> dict[str, Any]:
    return {
        "lot_no": lot_no,
        "stages": stage_matrix(lot_no),
        "fastness": fastness_bundle(lot_no),
        "pad_gate": pad_gate_for_fastness(lot_no),
        "recipe_gate": recipe_gate_for_pad(lot_no),
        "grade_gate": grade_gate_for_card(lot_no),
        "seal": can_seal_card(lot_no),
        "snapshot": snapshot(lot_no),
    }
