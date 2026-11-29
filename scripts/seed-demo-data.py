"""演示环境种子数据脚本（跨境家居版）：商品 / 订单 / 物流轨迹 / 工单 / 满意度。

全部通过正规业务 API 生成（下单→支付→发货(含运单录入)→签收、工单→Agent 回复→客户确认评分），
每条数据都有完整审计轨迹；重复运行会跳过已存在的商品（按名称幂等）。

演示运单号规则：TB73001-TB73008 分别对应 8 个物流剧本（正常在途/清关扣留/末端停滞/
妥投未收/无轨迹/破损签收/缺件/退回），供「物流咨询」「异常索赔」「客诉处理」三场景演示。

用法：python scripts/seed-demo-data.py [--base http://localhost:8000]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import uuid

import requests

RESULTS: list[tuple[str, bool, str]] = []


def step(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"  [{'OK' if ok else 'SKIP/FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def load_admin(base: str) -> requests.Session:
    env = open(".env.auth", encoding="utf-8").read()
    users = json.loads(re.search(r"AUTH_BOOTSTRAP_USERS='(\[.*?\])'", env, re.S).group(1))
    admin = next(u for u in users if u.get("role") == "admin")
    s = requests.Session()
    r = s.post(f"{base}/api/v1/auth/login",
               json={"username": admin["username"], "password": admin["password"]}, timeout=15)
    s.headers.update({"X-CSRF-Token": r.json().get("csrf_token", "")})
    return s


def login_customer(base: str, username: str, password: str) -> requests.Session:
    s = requests.Session()
    r = s.post(f"{base}/api/v1/auth/login",
               json={"username": username, "password": password}, timeout=15)
    if r.status_code == 429:  # 限流窗口，等一次
        print("    登录限流，等待 63 秒…")
        time.sleep(63)
        r = s.post(f"{base}/api/v1/auth/login",
                   json={"username": username, "password": password}, timeout=15)
    csrf = r.json().get("csrf_token", "") if r.status_code == 200 else ""
    s.headers.update({"X-CSRF-Token": csrf})
    return s


def register_customer(base: str, username: str, password: str, display_name: str) -> requests.Session:
    r = requests.post(f"{base}/api/v1/auth/register",
                      json={"username": username, "password": password, "display_name": display_name},
                      timeout=15)
    if r.status_code == 429:
        time.sleep(63)
        r = requests.post(f"{base}/api/v1/auth/register",
                          json={"username": username, "password": password, "display_name": display_name},
                          timeout=15)
    return login_customer(base, username, password)


def post_with_retry(s: requests.Session, url: str, payload: dict):
    r = s.post(url, json=payload, timeout=90, headers=s.headers)
    if r.status_code == 429:
        time.sleep(63)
        r = s.post(url, json=payload, timeout=90, headers=s.headers)
    return r


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://localhost:8000")
    args = parser.parse_args()
    base = args.base.rstrip("/")

    admin = load_admin(base)

    # ---------- 0. 海外客户账号（幂等注册） ----------
    buyers = [
        ("emma.wilson", "Emma Wilson"),      # 美国 VIP 复购客户
        ("sofia.becker", "Sofia Becker"),    # 德国
        ("liam.johnson", "Liam Johnson"),    # 美国
        ("mia.brown", "Mia Brown"),          # 美国
        ("oliver.smith", "Oliver Smith"),    # 英国
        ("noah.davis", "Noah Davis"),        # 美国
        ("grace.thompson", "Grace Thompson"),  # 美国 VIP 大额客户（审批演示）
        ("ava.martinez", "Ava Martinez"),    # 美国（正常对照）
        ("ethan.clark", "Ethan Clark"),      # 美国（停滞对照）
    ]
    sessions = {}
    for name, display in buyers:
        sessions[name] = register_customer(base, name, "Buyer#12345", display)
        time.sleep(0.4)

    # ---------- 1. 家具/灯饰商品（缺哪个补哪个，美元计价） ----------
    catalog = [
        # (名称, 价格USD分, 描述, 库存, 类目, 利润率)
        ("Tribesigns 70英寸电视柜", 18999, "现代工业风客厅电视柜，实木颗粒板+黑钢框架，适配78寸电视", 120, "大件家具", 0.42),
        ("Tribesigns 5层开放式书架", 8999, "塔式阶梯书架，承重每层35磅，免工具快装结构", 200, "大件家具", 0.45),
        ("Tribesigns 55英寸电动升降桌", 24999, "双电机升降办公桌，记忆高度档位，桌面防刮贴面", 80, "大件家具", 0.35),
        ("Tribesigns 白色梳妆台带镜", 12999, "三抽屉梳妆台，LED化妆镜，小户型卧室友好", 100, "大件家具", 0.38),
        ("黄铜现代壁灯", 3999, "北欧风黄铜壁灯，E26灯口，含安装五金与说明书", 500, "灯饰", 0.55),
        ("三头吊扇灯", 7999, "遥控三档风速吊扇灯，静音电机，适合客厅餐厅", 300, "灯饰", 0.48),
        ("简约翻门鞋柜", 6999, "双层翻门鞋柜，容纳8-12双鞋，防潮贴面", 260, "收纳家具", 0.40),
        ("庭院路径灯 6 只装", 4999, "太阳能防水路径灯，暖光自动亮灯，含地插", 400, "户外灯饰", 0.50),
    ]
    pr = sessions[buyers[0][0]].get(f"{base}/api/v1/customer/products", timeout=15)
    items = pr.json().get("items", []) if isinstance(pr.json(), dict) else (pr.json() or [])
    existing_names = {p.get("name") for p in items}
    for name, price, desc, stock, category, margin in catalog:
        if name in existing_names:
            continue
        r = admin.post(f"{base}/api/v1/products", json={
            "name": name, "description": desc, "category": category,
            "price": price / 100, "stock": stock, "margin_rate": margin,
        }, timeout=15, headers=admin.headers)
        step(f"商品上架 {name}", r.status_code in (200, 201), str(r.status_code))
        time.sleep(0.3)

    # 刷新商品表
    pr = sessions[buyers[0][0]].get(f"{base}/api/v1/customer/products", timeout=15)
    raw = pr.json() if pr.status_code == 200 else []
    items = raw.get("items", []) if isinstance(raw, dict) else raw
    by_name = {p["name"]: p for p in items}

    # ---------- 2. 跨境订单：一单一个物流剧本 ----------
    # (buyer, product, qty, 运单号, 承运商, 目的国, 期望时效d, 模拟发货天数前, 终态)
    order_plans = [
        # TB73001 正常在途：海外仓发出6天，末端派送中
        ("emma.wilson", "Tribesigns 70英寸电视柜", 1, "TB73001", "UPS", "US", 8, 6, "shipped"),
        # TB73002 清关扣留：德国线路清关卡住12天
        ("sofia.becker", "黄铜现代壁灯", 2, "TB73002", "DHL", "DE", 10, 12, "shipped"),
        # TB73003 末端停滞：站点积压11天
        ("liam.johnson", "三头吊扇灯", 1, "TB73003", "USPS", "US", 9, 11, "shipped"),
        # TB73004 妥投未收：显示签收但客户否认
        ("mia.brown", "Tribesigns 白色梳妆台带镜", 1, "TB73004", "FedEx", "US", 8, 7, "delivered"),
        # TB73005 无轨迹：离港后无更新15天（丢件嫌疑）
        ("oliver.smith", "简约翻门鞋柜", 1, "TB73005", "Royal Mail", "GB", 9, 15, "shipped"),
        # oliver 同买家另一单：无运单录入的正常签收单（对照组）
        ("oliver.smith", "庭院路径灯 6 只装", 1, "", "UPS", "GB", 8, 5, "signed"),
        # TB73006 破损签收：书架外箱破损层板角裂
        ("emma.wilson", "Tribesigns 5层开放式书架", 1, "TB73006", "FedEx", "US", 10, 8, "signed"),
        # TB73007 缺件：办公桌缺五金包
        ("noah.davis", "Tribesigns 55英寸电动升降桌", 1, "TB73007", "UPS", "US", 8, 6, "signed"),
        # TB73008 退回：三次投递失败退回发件仓
        ("mia.brown", "庭院路径灯 6 只装", 2, "TB73008", "USPS", "US", 9, 14, "shipped"),
        # ---- 验收补量批次（TB73009-TB73016 循环映射同一批剧本） ----
        # VIP 大额丢件：升降桌 $249.99 无轨迹 13 天 → R1 全额退款超过自动审批线，强制人工审批
        ("grace.thompson", "Tribesigns 55英寸电动升降桌", 1, "TB73013", "Royal Mail", "US", 9, 13, "shipped"),
        # 正常在途对照单
        ("ava.martinez", "黄铜现代壁灯", 3, "TB73009", "UPS", "US", 8, 5, "shipped"),
        # 末端停滞对照单
        ("ethan.clark", "简约翻门鞋柜", 1, "TB73011", "USPS", "US", 9, 11, "shipped"),
    ]

    def order_exists(s, tracking: str | None, product_name: str | None = None):
        rows = s.get(f"{base}/api/v1/customer/orders", timeout=15).json()
        rows = rows.get("items", rows) if isinstance(rows, dict) else rows
        for o in rows:
            if tracking and o.get("tracking_no") == tracking:
                return o
            if not tracking and product_name and o.get("product_name") == product_name:
                return o
        return None

    created_orders: dict[str, dict] = {}
    for username, product_name, qty, tracking, carrier, country, eta, days_ago, target in order_plans:
        s = sessions[username]
        dup = order_exists(s, tracking, product_name)
        if dup:
            created_orders[tracking] = dup
            step(f"订单已存在 {tracking}", True, dup.get("order_no"))
            continue
        product = by_name.get(product_name)
        if not product:
            step(f"订单 {product_name}", False, "商品不存在")
            continue
        r = post_with_retry(s, f"{base}/api/v1/customer/orders", {
            "product_id": product["id"], "quantity": qty,
            "address": {"US": "1428 Maple Ave, Dayton, OH 45402, United States",
                        "DE": "Königsallee 45, 40212 Düsseldorf, Germany",
                        "GB": "27 Baker Street, London NW1 6XE, United Kingdom"}[country],
            "idempotency_key": uuid.uuid4().hex,
        })
        if r.status_code not in (200, 201):
            step(f"订单 {product_name}({username})", False, f"{r.status_code} {r.text[:60]}")
            continue
        order = r.json()
        order_no = order.get("order_no")
        status_label = "已创建"
        if target in ("shipped", "delivered", "signed"):
            r = post_with_retry(s, f"{base}/api/v1/customer/orders/{order_no}/action", {"action": "pay"})
            status_label = "已支付" if r.status_code in (200, 201) else f"支付失败{r.status_code}"
        if target in ("shipped", "delivered", "signed") and "已支付" in status_label:
            ship_payload = {
                "action": "ship", "expected_delivery_days": eta,
                "destination_country": country, "currency": "USD",
                "shipped_days_ago": days_ago,
            }
            if tracking:
                ship_payload.update(tracking_no=tracking, carrier=carrier)
            r = admin.post(f"{base}/api/v1/orders/{order_no}/action", json=ship_payload, timeout=15)
            status_label = "已发货" if r.status_code in (200, 201) else f"发货失败{r.status_code} {r.text[:80]}"
        if target in ("delivered", "signed") and "已发货" in status_label:
            r = admin.post(f"{base}/api/v1/orders/{order_no}/action",
                           json={"action": "deliver", "transit_days": days_ago}, timeout=15)
            status_label = "已送达" if r.status_code in (200, 201) else status_label
        if target == "signed" and ("已送达" in status_label or "已发货" in status_label):
            for act in ("sign", "receive", "confirm_receipt"):
                r = post_with_retry(s, f"{base}/api/v1/customer/orders/{order_no}/action", {"action": act})
                if r.status_code in (200, 201):
                    status_label = "已签收"
                    break
        full = {**order, "order_no": order_no, "tracking_no": tracking}
        created_orders[tracking] = full
        step(f"订单 {product_name}×{qty}（{username}）→ {status_label} [{tracking}]", True, order_no)
        time.sleep(0.4)

    # ---------- 3. 跨境工单 + 满意度 ----------
    def create_ticket(s, order_no, message, subject=None):
        payload = {"order_id": order_no, "message": message}
        if subject:
            payload["subject"] = subject
        r = post_with_retry(s, f"{base}/api/v1/customer/tickets", payload)
        if r.status_code not in (200, 201):
            return None, None
        t = r.json()
        tid = t.get("id")
        for _ in range(60):
            cur = s.get(f"{base}/api/v1/customer/tickets/{tid}", timeout=15).json()
            if cur.get("sent_response"):
                return tid, cur
            time.sleep(1)
        return tid, cur

    def confirm(s, tid, resolved, rating, feedback):
        return post_with_retry(s, f"{base}/api/v1/customer/tickets/{tid}/confirmation",
                               {"resolved": resolved, "rating": rating, "feedback": feedback})

    def order_no_of(tracking):
        o = created_orders.get(tracking) or {}
        return o.get("order_no")

    # 售后工单：覆盖三场景（评分数据走客户确认接口）
    after_sales = [
        # 场景二：物流状态咨询（正常在途）
        ("emma.wilson", "TB73001", "我的电视柜发货了吗？现在到哪里了？", "物流查询", 5, "回复很快，还给了预计送达日"),
        # 场景二：英文咨询（多语言）
        ("sofia.becker", "TB73002", "Where is my parcel? It has been stuck at Leipzig customs for more than a week!", "Where is my parcel", 4, "Got a clear explanation about customs"),
        # 场景一：末端停滞延误
        ("liam.johnson", "TB73003", "说好9天送达，现在11天了物流还显示派送中，到底什么时候到？", "物流延误", 4, "给了延误补偿券，能接受"),
        # 场景一：妥投未收（核心剧本）
        ("mia.brown", "TB73004", "快递显示已签收放在前门，但我今天全天在家，根本没有收到包裹！", "妥投未收", 5, "当天就发起承运商调查，处理专业"),
        # 场景一：无轨迹丢件嫌疑
        ("oliver.smith", "TB73005", "鞋柜两周没有任何物流更新了，是不是丢了？我要求退款。", "疑似丢件", 5, "核实后直接给了解决方案，爽快"),
        # 场景三：破损客诉（愤怒客户）
        ("emma.wilson", "TB73006", "书架收到时外箱都压变形了，拆开发现一块层板角裂！质量太差了，我要退货退款！", "商品破损", 4, "最后选择补发层板+部分退款，可以"),
        # 加分：缺件补发
        ("noah.davis", "TB73007", "办公桌装到一半发现五金包缺失，螺丝一颗都没有，怎么装？能补发配件吗？", "缺件", 5, "直接补发五金包，不用退货，效率高"),
        # 场景二：多单查询（VIP 客户两个包裹）
        ("emma.wilson", "TB73001", "对了，我上个月还买过一个书架已经收到了，这次电视柜到哪了？顺便都帮我看看。", "多单查询", 5, "一次帮我查清楚两个单"),
    ]
    for username, tracking, question, subject, rating, feedback in after_sales:
        s = sessions[username]
        order_no = order_no_of(tracking)
        tid, t = create_ticket(s, order_no, question, subject)
        if not tid:
            step(f"工单 {question[:14]}…", False, "创建失败")
            continue
        r = confirm(s, tid, True, rating, feedback)
        ok = r.status_code in (200, 201)
        step(f"售后工单「{subject}」评分 {rating} 星", ok, f"{r.status_code}")
        time.sleep(0.5)

    # 咨询工单：自动应答不评分（填充知识库问答量）
    consultations = [
        ("mia.brown", None, "你们家的家具退货政策是什么？跨回中国运费谁出？"),
        ("noah.davis", None, "亚马逊上买的和独立站买的一样发货吗？"),
        ("sofia.becker", None, "Do I need to pay customs duty for lighting orders to Germany?"),
    ]
    for username, tracking, question in consultations:
        s = sessions[username]
        order_no = order_no_of(tracking) if tracking else None
        tid, t = create_ticket(s, order_no, question)
        step(f"咨询工单「{question[:16]}…」", bool(tid), f"handed_off={t.get('handed_off') if t else '?'}")
        time.sleep(0.5)

    # ---------- 4. 汇总验证 ----------
    sat = admin.get(f"{base}/api/v1/dashboard/satisfaction", timeout=15).json()
    print("\n=== 满意度聚合 ===")
    print(json.dumps(sat, ensure_ascii=False))
    dash = admin.get(f"{base}/api/v1/dashboard", timeout=15).json()
    for m in dash.get("metrics", []):
        print(f"  {m['label']}: {m['value']}")

    # ---------- 3.5 巡检登记索赔 + 预置超期承运商案件 + 触发跟催 ----------
    print("\n=== 索赔流水线预置 ===")
    r = admin.post(f"{base}/api/v1/claims/patrol", json={"limit": 50, "auto_register": True}, timeout=120)
    p = r.json()
    print(f"  巡检①: 扫描 {p['scanned']} 单 · 异常 {p['flagged']} · 登记 {len(p['registered'])}")
    r = admin.post(f"{base}/api/v1/claims/patrol", json={"limit": 50, "auto_register": True}, timeout=120)
    p = r.json()
    claims_r = admin.get(f"{base}/api/v1/claims", timeout=15).json()
    # 预置：一张丢件索赔单登记承运商案件（提交时间回拨 16 天 → 期限已过）
    letter_claim = next((c for c in claims_r if c.get("claim_type") == "full_refund" and c.get("tracking_no") == "TB73005"), None)
    if letter_claim and letter_claim.get("carrier_status") == "not_submitted":
        r = admin.post(f"{base}/api/v1/claims/{letter_claim['id']}/carrier-submit", json={
            "case_no": "RM-2026-0417", "channel": "Royal Mail 官网", "submitted_days_ago": 16}, timeout=30)
        step(f"预置超期承运商案件（{letter_claim['claim_no']} → RM-2026-0417）", r.status_code == 200)
    # 第二轮巡检：触发到期跟催
    r = admin.post(f"{base}/api/v1/claims/patrol", json={"limit": 50, "auto_register": True}, timeout=120)
    p = r.json()
    chased = p.get("carrier_chased", [])
    step(f"巡检③: 到期跟催触发 {len(chased)} 件（英文跟催函已生成）", True)
    print(f"  演示提示: 跟催函在 /claims 台账区块可查看；CLM 编号 {chased[0]['claim_no'] if chased else '—'}")

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n=== 种子数据完成: {passed}/{len(RESULTS)} 步成功 ===")
    print("演示线索：TB73001 正常在途 / TB73002 清关 / TB73003 停滞 / TB73004 妥投未收 / "
          "TB73005 无轨迹 / TB73006 破损 / TB73007 缺件 / TB73008 退回")
    return 0


if __name__ == "__main__":
    sys.exit(main())
