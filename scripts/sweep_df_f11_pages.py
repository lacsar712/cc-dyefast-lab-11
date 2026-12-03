#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sweep_df_f11_pages · 五页巡扫（df-f11）。

巡页顺序（工单锁定 LOT-朱红12）：
  日晒牢度 /lights → 坯布入厂 /cloths → 轧染开车 /pads → 染液配方 /recipes → 摩擦牢度 /rubs

每页核对：HTML 200、页题/h1 对位、导航五页齐全、本页 JS 与公共资源 200；
并跨表联剔核对 LOT-朱红12：点收灯红、开窗拒因、通用写口拒、联读板剔出、
染程报告中坯布态仍为待点收。全部通过打印 SWEEP_OK，否则 SWEEP_FAIL 非零退出。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar

LOT = "LOT-朱红12"
COOKIE_NAME = "dyefast_session"

PAGES = [
    ("/lights", "日晒牢度", "/static/js/pages/lights.js"),
    ("/cloths", "坯布入厂", "/static/js/pages/cloths.js"),
    ("/pads", "轧染开车", "/static/js/pages/pads.js"),
    ("/recipes", "染液配方", "/static/js/pages/recipes.js"),
    ("/rubs", "摩擦牢度", "/static/js/pages/rubs.js"),
]
NAV_LABELS = ["日晒牢度", "坯布入厂", "轧染开车", "染液配方", "摩擦牢度"]


class Client:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.cj = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))

    def login(self, user: str, password: str) -> None:
        req = urllib.request.Request(
            f"{self.base}/api/login",
            data=json.dumps({"username": user, "password": password}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        with self.opener.open(req, timeout=10) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        assert body.get("ok"), body

    def get(self, path: str, *, raw: bool = False):
        url = f"{self.base}{path}"
        try:
            with self.opener.open(url, timeout=15) as resp:
                text = resp.read().decode("utf-8", "replace")
                return resp.status, (text if raw else json.loads(text or "{}"))
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", "replace")
            try:
                return exc.code, (text if raw else json.loads(text or "{}"))
            except json.JSONDecodeError:
                return exc.code, {"detail": text}

    def post(self, path: str, payload: dict):
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        try:
            with self.opener.open(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            try:
                return exc.code, json.loads(body or "{}")
            except json.JSONDecodeError:
                return exc.code, {"detail": body}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default=os.environ.get("DYEFAST_BASE_URL", "http://127.0.0.1:13400"))
    parser.add_argument("--user", default="dispatcher")
    parser.add_argument("--password", default="dyefast")
    args = parser.parse_args()

    cli = Client(args.base)
    failures: list[str] = []
    checks = 0

    def check(cond: bool, label: str) -> None:
        nonlocal checks
        checks += 1
        print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
        if not cond:
            failures.append(label)

    try:
        cli.login(args.user, args.password)
        print(f"登录 {args.user} @ {args.base} OK")
    except Exception as exc:  # noqa: BLE001
        print(f"SWEEP_FAIL 登录失败：{exc}")
        return 2

    print("\n== 第一道：五页依次巡扫 ==")
    # 导航是 common.js 的 DF.NAV 客户端渲染进 #loom-rail，静态 HTML 里只有占位；
    # 故单独拉一次 common.js 核对五页标签 + href 契约。
    nav_status, common_js = cli.get("/static/js/common.js", raw=True)
    check(nav_status == 200, f"/static/js/common.js 200（实际 {nav_status}）")
    nav_contract_ok = nav_status == 200 and all(
        label in common_js for label in NAV_LABELS
    ) and all(href in common_js for href in
               ("/lights", "/cloths", "/pads", "/recipes", "/rubs"))
    check(nav_contract_ok, "common.js DF.NAV 含五道页标签与 href（客户端渲染导航契约）")

    for path, title, js_asset in PAGES:
        print(f"-- {path}（{title}）--")
        status, html = cli.get(path, raw=True)
        check(status == 200, f"{path} HTML 200（实际 {status}）")
        check(title in html, f"{path} 页题/h1 含「{title}」")
        check('id="loom-rail"' in html, f"{path} 含客户端导航挂载点 #loom-rail")
        check("/static/js/common.js" in html, f"{path} 引用 common.js")
        js_status, page_js = cli.get(js_asset, raw=True)
        check(js_status == 200, f"{js_asset} 200（实际 {js_status}）")
        css_status, _ = cli.get("/static/css/dyefast.css", raw=True)
        check(css_status == 200, f"/static/css/dyefast.css 200（实际 {css_status}）")
        if path == "/lights":
            check('id="light-detail-bar"' in html and 'id="btn-open-window"' in html
                  and 'id="light-lamp"' in html,
                  "日晒页含详情条/开窗按钮/点收灯三锚点")
            check("/api/lights/window/open" in page_js and "light-detail-bar" in page_js
                  and "renderLightLamp" in page_js,
                  "lights.js 接开窗锁/详情条/灯渲染")
        if path == "/cloths":
            check('id="receipt-lamp"' in html and 'id="btn-receipt-lamp"' in html,
                  "坯布页含点收灯与读灯按钮")
            check("/api/cloths/lamp/" in page_js, "cloths.js 接 /api/cloths/lamp/")

    print("\n== 第二道：LOT-朱红12 跨表联剔 ==")
    q = urllib.parse.quote(LOT)
    st, lamp_resp = cli.get(f"/api/cloths/lamp/{q}")
    lamp = lamp_resp.get("lamp", {})
    check(st == 200 and lamp.get("lamp") == "red" and lamp.get("can_open_light") is False,
          f"cloth_svc 点收灯红灯（{lamp.get('status')} / {lamp.get('label')}）")

    st, readiness = cli.get(f"/api/lights/readiness?lot_no={q}")
    gate = readiness.get("gate", {})
    check(st == 200 and gate.get("ok") is False and gate.get("code") == "pending_receipt",
          f"dye_gate 联读锁裁决 pending_receipt（{gate.get('reason')}）")
    check("待点收" in readiness.get("refusal", ""), "晒样详情条拒因含「待点收」")

    st, opened = cli.post("/api/lights/window/open", {"lot_no": LOT, "note": "五页巡扫开窗尝试"})
    check(st == 400 and "待点收" in opened.get("detail", ""),
          f"开窗端点拒回 400 且拒因钉因（{st} {opened.get('detail')}）")

    st, created = cli.post("/api/lights", {
        "test_no": "LT-SWEEP-PEND-11", "lot_no": LOT, "hours": 20, "grade": 4, "status": "未测",
    })
    check(st == 400 and "待点收" in created.get("detail", ""),
          f"通用日晒写口拒写待点收（{st} {created.get('detail')}）")

    st, board = cli.get("/api/lights/board")
    pending = {r.get("lot_no"): r for r in board.get("pending_excluded", [])}
    ready = {r.get("lot_no") for r in board.get("ready_collection", [])}
    check(LOT in pending, "联读板把 LOT-朱红12 列入 pending_excluded")
    check(LOT not in ready, "联读板可晒集合（已点收）不含 LOT-朱红12")
    check(not [w for w in board.get("windows", []) if w.get("lot_no") == LOT],
          "联读板无 LOT-朱红12 窗账行")

    st, report = cli.get(f"/api/dye/report/{q}")
    cloth = (report.get("snapshot") or {}).get("cloth") or {}
    check(st == 200 and cloth.get("status") == "待点收",
          f"染程报告坯布详情保持待点收（实际 {cloth.get('status')}）")

    st, listing = cli.get(f"/api/lights/search?q={q}")
    check(st == 200 and listing.get("items") == [], "日晒列表/搜索无 LOT-朱红12 测次")

    print(f"\n巡扫断言 {checks} 项，失败 {len(failures)} 项")
    if failures:
        for f in failures:
            print(f"  - FAIL: {f}")
        print("SWEEP_FAIL")
        return 1
    print("SWEEP_OK 五页扫完；LOT-朱红12 待点收禁测日晒三层联锁全部对位")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
