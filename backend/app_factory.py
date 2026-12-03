# -*- coding: utf-8 -*-
"""Falcon application factory for 色牢度染厂台."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import falcon

from auth import can_write, verify
from services import (
    card_svc,
    cloth_svc,
    grade_svc,
    light_svc,
    pad_svc,
    recipe_svc,
    rub_svc,
    wash_svc,
)
from services import dye_gate
from services.policy import policy_bundle
from session_util import clear_cookie, read_session, set_cookie

FRONTEND = Path(os.environ.get("DYEFAST_FRONTEND", str(Path(__file__).resolve().parents[1] / "frontend")))

RESOURCES = {
    "cloths": cloth_svc,
    "recipes": recipe_svc,
    "pads": pad_svc,
    "washes": wash_svc,
    "rubs": rub_svc,
    "lights": light_svc,
    "grades": grade_svc,
    "cards": card_svc,
}

PAGES = {
    "/": "login.html",
    "/login": "login.html",
    "/cloths": "cloths.html",
    "/recipes": "recipes.html",
    "/pads": "pads.html",
    "/washes": "washes.html",
    "/rubs": "rubs.html",
    "/lights": "lights.html",
    "/grades": "grades.html",
    "/cards": "cards.html",
}
PROTECTED = {p for p in PAGES if p not in ("/", "/login")}


STATUS_MAP = {
    200: falcon.HTTP_200,
    400: falcon.HTTP_400,
    401: falcon.HTTP_401,
    403: falcon.HTTP_403,
    404: falcon.HTTP_404,
}


def _json(resp: falcon.Response, data: Any, status: int = 200) -> None:
    resp.status = STATUS_MAP.get(status, falcon.HTTP_200)
    resp.content_type = "application/json; charset=utf-8"
    resp.text = json.dumps(data, ensure_ascii=False)


def _body(req: falcon.Request) -> dict[str, Any]:
    raw = req.bounded_stream.read()
    if not raw:
        return {}
    return json.loads(raw.decode("utf-8"))


def _user(req: falcon.Request, resp: falcon.Response) -> dict[str, Any]:
    u = read_session(req).get("user")
    if not u:
        # Falcon 3 的 HTTPStatus 只接受 text/body；用 JSON 文本保住 {"detail": ...} 契约，
        # 避免旧写法传 description 触发 TypeError 反成 500。
        raise falcon.HTTPStatus(
            falcon.HTTP_401,
            text=json.dumps({"detail": "未登录"}, ensure_ascii=False),
        )
    return u


def _write_user(req: falcon.Request, resp: falcon.Response) -> dict[str, Any]:
    u = _user(req, resp)
    if not can_write(u.get("role", "")):
        raise falcon.HTTPStatus(
            falcon.HTTP_403,
            text=json.dumps({"detail": "观察员只读"}, ensure_ascii=False),
        )
    return u


class PageResource:
    def on_get(self, req: falcon.Request, resp: falcon.Response) -> None:
        path = req.path
        if path in PROTECTED and not read_session(req).get("user"):
            raise falcon.HTTPFound("/login")
        name = PAGES.get(path)
        if not name:
            raise falcon.HTTPNotFound()
        html = (FRONTEND / name).read_text(encoding="utf-8")
        resp.content_type = "text/html; charset=utf-8"
        resp.set_header("Cache-Control", "no-store")
        resp.text = html


class SessionResource:
    def on_get(self, req: falcon.Request, resp: falcon.Response) -> None:
        u = read_session(req).get("user")
        if not u:
            _json(resp, {"ok": False})
            return
        _json(resp, {"ok": True, "user": u, "can_write": can_write(u.get("role", ""))})


class LoginResource:
    def on_post(self, req: falcon.Request, resp: falcon.Response) -> None:
        data = _body(req)
        u = verify(str(data.get("username") or ""), str(data.get("password") or ""))
        if not u:
            _json(resp, {"detail": "账号或密码错误"}, 400)
            return
        set_cookie(resp, {"user": u})
        _json(resp, {"ok": True, "user": u, "can_write": can_write(u["role"])})


class LogoutResource:
    def on_post(self, req: falcon.Request, resp: falcon.Response) -> None:
        clear_cookie(resp)
        _json(resp, {"ok": True})


class CrossResource:
    def on_get(self, req: falcon.Request, resp: falcon.Response, lot_no: str) -> None:
        _user(req, resp)
        _json(resp, {
            "notes": cloth_svc.lot_snapshot(lot_no),
            "snapshot": dye_gate.snapshot(lot_no),
            "seal": dye_gate.can_seal_card(lot_no),
        })


class OverviewResource:
    def on_get(self, req: falcon.Request, resp: falcon.Response) -> None:
        _user(req, resp)
        _json(resp, dye_gate.lab_overview())


class EvalResource:
    def on_post(self, req: falcon.Request, resp: falcon.Response) -> None:
        _user(req, resp)
        data = _body(req)
        lot_no = str(data.get("lot_no") or "").strip()
        if not lot_no:
            _json(resp, {"detail": "lot_no不能为空"}, 400)
            return
        _json(resp, dye_gate.evaluate(lot_no))


class PolicyResource:
    def on_get(self, req: falcon.Request, resp: falcon.Response) -> None:
        _user(req, resp)
        _json(resp, policy_bundle())


class HealthResource:
    def on_get(self, req: falcon.Request, resp: falcon.Response) -> None:
        from db import health_snapshot, recent_audit
        _user(req, resp)
        snap = health_snapshot()
        snap["recent_audit"] = recent_audit(12)
        _json(resp, snap)


class SelfResource:
    def on_get(self, req: falcon.Request, resp: falcon.Response) -> None:
        _user(req, resp)
        _json(resp, dye_gate.self_check())


class TriageResource:
    def on_get(self, req: falcon.Request, resp: falcon.Response) -> None:
        _user(req, resp)
        _json(resp, {"items": dye_gate.triage_queue()})


class ReportResource:
    def on_get(self, req: falcon.Request, resp: falcon.Response, lot_no: str) -> None:
        _user(req, resp)
        _json(resp, dye_gate.dye_report(lot_no))


class CrudResource:
    def __init__(self, svc: Any, name: str) -> None:
        self.svc = svc
        self.name = name

    def on_get(self, req: falcon.Request, resp: falcon.Response) -> None:
        _user(req, resp)
        if req.path.endswith("/search"):
            kw = req.get_param("q") or ""
            _json(resp, {"items": self.svc.search_keyword(kw), "resource": self.name})
            return
        _json(resp, {
            "items": self.svc.list_items(),
            "summary": self.svc.summarize(),
            "page": self.svc.page_bundle(),
        })

    def on_post(self, req: falcon.Request, resp: falcon.Response) -> None:
        u = _write_user(req, resp)
        data = _body(req)
        try:
            item = self.svc.create_item(data, u["username"])
        except ValueError as exc:
            _json(resp, {"detail": str(exc)}, 400)
            return
        _json(resp, {"ok": True, "item": item})


class StatusResource:
    def __init__(self, svc: Any) -> None:
        self.svc = svc

    def on_post(self, req: falcon.Request, resp: falcon.Response, item_id: str) -> None:
        u = _write_user(req, resp)
        data = _body(req)
        try:
            item = self.svc.update_status(int(item_id), str(data.get("status") or ""), u["username"])
        except ValueError as exc:
            _json(resp, {"detail": str(exc)}, 400)
            return
        _json(resp, {"ok": True, "item": item})


class LightWindowOpenResource:
    """df-f11 晒样席开窗：服务端再过点收联读锁 + 同窗单份锁。"""

    def on_post(self, req: falcon.Request, resp: falcon.Response) -> None:
        u = _write_user(req, resp)
        data = _body(req)
        lot_no = str(data.get("lot_no") or "").strip()
        if not lot_no:
            _json(resp, {"detail": "lot_no不能为空"}, 400)
            return
        window_no = data.get("window_no")
        try:
            window = light_svc.open_window(
                lot_no,
                u["username"],
                window_no=str(window_no).strip() if window_no else None,
                note=str(data.get("note") or ""),
            )
        except ValueError as exc:
            _json(
                resp,
                {
                    "detail": str(exc),
                    "code": getattr(exc, "code", "light_denied"),
                    "lot_no": lot_no,
                },
                400,
            )
            return
        _json(resp, {"ok": True, "window": window, "detail": dye_gate.light_detail(lot_no)})


class LightReadinessResource:
    """日晒齐套灯/晒样详情条数据源：点收灯 + 联读裁决 + 现行窗。"""

    def on_get(self, req: falcon.Request, resp: falcon.Response) -> None:
        _user(req, resp)
        lot_no = (req.get_param("lot_no") or "").strip()
        if not lot_no:
            _json(resp, {"detail": "lot_no不能为空"}, 400)
            return
        _json(resp, dye_gate.light_detail(lot_no))


class LightBoardResource:
    """日晒栏跨表联读板：已点收可晒集合 vs 待点收剔出集合。"""

    def on_get(self, req: falcon.Request, resp: falcon.Response) -> None:
        _user(req, resp)
        _json(resp, dye_gate.light_joint_board())


class ClothLampResource:
    """cloth_svc 点收灯：坯布入厂页与日晒页共用同一灯语。"""

    def on_get(self, req: falcon.Request, resp: falcon.Response, lot_no: str) -> None:
        _user(req, resp)
        _json(resp, {"lot_no": lot_no, "lamp": cloth_svc.receipt_lamp(lot_no)})


def create_app() -> falcon.App:
    app = falcon.App()
    page = PageResource()
    for path in PAGES:
        app.add_route(path, page)
    app.add_route("/api/session", SessionResource())
    app.add_route("/api/login", LoginResource())
    app.add_route("/api/logout", LogoutResource())
    app.add_route("/api/lot/{lot_no}/cross", CrossResource())
    app.add_route("/api/dye/overview", OverviewResource())
    app.add_route("/api/dye/evaluate", EvalResource())
    app.add_route("/api/dye/self", SelfResource())
    app.add_route("/api/dye/triage", TriageResource())
    app.add_route("/api/dye/report/{lot_no}", ReportResource())
    app.add_route("/api/policy", PolicyResource())
    app.add_route("/api/health", HealthResource())
    for name, svc in RESOURCES.items():
        crud = CrudResource(svc, name)
        app.add_route(f"/api/{name}", crud)
        app.add_route(f"/api/{name}/search", crud)
        app.add_route(f"/api/{name}/{{item_id}}/status", StatusResource(svc))
    # df-f11 · 待点收坯布禁测日晒：开窗锁 / 齐套灯 / 跨表联读板 / 点收灯
    light_open = LightWindowOpenResource()
    app.add_route("/api/lights/window/open", light_open)
    app.add_route("/api/lights/open", light_open)
    app.add_route("/api/lights/readiness", LightReadinessResource())
    app.add_route("/api/lights/board", LightBoardResource())
    app.add_route("/api/cloths/lamp/{lot_no}", ClothLampResource())
    # Falcon 3.1 无 path 转换器；静态目录直接挂到前端根（css/js）
    app.add_static_route("/static", str(FRONTEND.resolve()))
    return app
