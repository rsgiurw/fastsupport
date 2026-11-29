"""双端业务流自动验证：注册→登录→商品→下单→支付→客服工单对话→商户登录。

用法：python scripts/verify-business-flow.py [--base http://localhost:8000]
产出：每步 PASS/FAIL 明细（阶段 2 功能考核的自动化底座）。
"""

from __future__ import annotations

import argparse
import re
import json
import sys
import time
import uuid

import requests

BASE = "http://localhost:8000"
RESULTS: list[tuple[str, bool, str]] = []


def step(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default=BASE)
    args = parser.parse_args()
    base = args.base.rstrip("/")

    s = requests.Session()
    stamp = uuid.uuid4().hex[:8]
    username = f"buyer_{stamp}"

    # 0. 商户登录 + 录入测试商品（新库为空时的数据准备）
    import json as _json
    import os
    auth_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env.auth")
    a = requests.Session()
    try:
        env_src = open(auth_path, encoding="utf-8").read()
        m = re.search(r"AUTH_BOOTSTRAP_USERS='(\[.*?\])'", env_src)
        users = _json.loads(m.group(1)) if m else []
        admin = next((u for u in users if u.get("role") == "admin"), users[0] if users else None)
        r = a.post(f"{base}/api/v1/auth/login",
                   json={"username": admin["username"], "password": admin["password"]}, timeout=15)
        admin_ok = r.status_code == 200
        csrf = r.json().get("csrf_token", "") if admin_ok else ""
        step("商户登录", admin_ok, f"{r.status_code}")
        headers = {"X-CSRF-Token": csrf} if csrf else {}
        r = a.get(f"{base}/api/v1/customer/products", timeout=15)
        items = r.json().get("items", []) if r.status_code == 200 else []
        if not items:
            for name, price in (("蓝牙耳机 Pro", 19900), ("机械键盘 K870", 34900), ("USB-C 扩展坞", 12800)):
                ar = a.post(f"{base}/api/v1/products", json={
                    "name": name, "description": f"{name}（考核测试商品）",
                    "category": "测试", "price": price, "stock": 50,
                }, timeout=15, headers=headers)
                print(f"    录入商品 {name}: {ar.status_code}")
    except FileNotFoundError:
        step("商户登录", False, "找不到 .env.auth")

    # 1. 注册客户
    r = s.post(f"{base}/api/v1/auth/register", json={
        "username": username, "password": "Buyer#12345",
        "display_name": "考核买家", "auto_login": True,
    }, timeout=15)
    step("客户注册", r.status_code in (200, 201), f"{r.status_code} {r.text[:80]}")
    csrf = r.json().get("csrf_token", "") if r.status_code in (200, 201) else ""
    csrf_headers = {"X-CSRF-Token": csrf} if csrf else {}

    # 2. 商品列表
    r = s.get(f"{base}/api/v1/customer/products", timeout=15)
    ok = r.status_code == 200
    products = r.json() if ok else []
    items = products.get("items", products) if isinstance(products, dict) else products
    step("商品浏览", ok, f"{len(items) if ok else 0} 个商品")
    if not ok or not items:
        print(json.dumps(RESULTS, ensure_ascii=False, indent=2))
        return 1
    product = items[0]
    pid = product.get("id")
    print(f"    选品: {product.get('name')} id={pid} price={product.get('price')}")

    # 3. 下单（幂等键）
    r = s.post(f"{base}/api/v1/customer/orders", json={
        "product_id": pid, "quantity": 1,
        "address": "测试市考核区1号", "idempotency_key": uuid.uuid4().hex,
    }, timeout=15, headers=csrf_headers)
    step("创建订单", r.status_code in (200, 201), f"{r.status_code} {r.text[:100]}")
    order = r.json() if r.status_code in (200, 201) else {}
    order_id = order.get("order_no") or order.get("id")  # 工单关联用订单编号 ORD-xx

    # 4. 支付动作（action 枚举探测：pay/payment）
    paid = False
    for action in ("pay", "payment", "confirm_payment"):
        r = s.post(f"{base}/api/v1/customer/orders/{order_id}/action",
                   json={"action": action}, timeout=15, headers=csrf_headers)
        if r.status_code in (200, 201):
            step(f"订单支付({action})", True, r.text[:80])
            paid = True
            break
    if not paid:
        step("订单支付", False, f"last={r.status_code} {r.text[:120]}")

    # 5. 建客服工单 + Agent 对话（demo 规则模式）
    r = s.post(f"{base}/api/v1/customer/tickets", json={
        "order_id": order_id, "message": "我的订单什么时候发货？",
    }, timeout=15, headers=csrf_headers)
    step("创建工单", r.status_code in (200, 201), f"{r.status_code} {r.text[:100]}")
    ticket = r.json() if r.status_code in (200, 201) else {}
    tid = ticket.get("id") or ticket.get("ticket_id")

    r = s.post(f"{base}/api/v1/customer/tickets/{tid}/messages",
               json={"message": "我的订单什么时候发货？"}, timeout=60, headers=csrf_headers)
    ok = r.status_code == 200
    reply = r.json() if ok else {}
    agent_text = ""
    if ok:
        msgs = reply.get("messages") or [reply]
        last = msgs[-1] if isinstance(msgs, list) else reply
        agent_text = str(last.get("content") or last.get("message") or reply)[:120]
    step("Agent 对话回复", ok and bool(agent_text), agent_text)

    # 汇总
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n=== 双端业务流验证: {passed}/{len(RESULTS)} 通过 ===")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
