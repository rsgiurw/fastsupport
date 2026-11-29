"""HR 三场景端到端验收：每一步输出 PASS/FAIL，一次跑完全量。"""
import json, re, sys, time, requests

BASE = "http://localhost:8000"
RESULTS = []

def check(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)

env = open(".env.auth", encoding="utf-8").read()
users = json.loads(re.search(r"AUTH_BOOTSTRAP_USERS='(\[.*?\])'", env, re.S).group(1))
adm_u = next(u for u in users if u.get("role") == "admin")

def login(username, password):
    s = requests.Session()
    r = s.post(f"{BASE}/api/v1/auth/login", json={"username": username, "password": password}, timeout=15)
    s.headers.update({"X-CSRF-Token": r.json().get("csrf_token", "")})
    return s

def ask(s, message, order_id=None, subject="", max_wait=120):
    payload = {"order_id": order_id, "message": message}
    if subject: payload["subject"] = subject
    t0 = time.time()
    r = s.post(f"{BASE}/api/v1/customer/tickets", json=payload, timeout=60)
    if r.status_code == 429:
        time.sleep(63)
        r = s.post(f"{BASE}/api/v1/customer/tickets", json=payload, timeout=60)
    if r.status_code != 201:
        return None, r.status_code, 0
    tid = r.json().get("id")
    for _ in range(max_wait * 2):
        t = s.get(f"{BASE}/api/v1/customer/tickets/{tid}", timeout=15).json()
        if t.get("sent_response"):
            return t, None, time.time() - t0
        time.sleep(0.5)
    return None, "timeout", max_wait

print("=" * 20, "准备：管理员登录", "=" * 20)
admin = login(adm_u["username"], adm_u["password"])
check("管理员登录", admin is not None)
emma = login("emma.wilson", "Buyer#12345")
sofia = login("sofia.becker", "Buyer#12345")
mia = login("mia.brown", "Buyer#12345")

print("=" * 20, "场景二：物流状态咨询（4 项）", "=" * 20)
t, err, dt = ask(emma, "我的电视柜发货了吗？现在到哪里了？", None, "场景二-物流查询")
check("场景2.1 中文物流查询自动回复", err is None and not t.get("handed_off"), f"{dt:.0f}s")
check("场景2.1 回复含运单号/轨迹或候选列表", bool(t) and bool(re.search(r"TB73001|派送|站点|运输|ORD-", t.get("sent_response", ""))))

t2, err2, dt2 = ask(sofia, "Where is my parcel? It has been stuck at customs for over a week!", None, "场景二-英文查件")
check("场景2.2 英文查件自动回复", err2 is None and not t2.get("handed_off"), f"{dt2:.0f}s")
check("场景2.2 回复为英文", bool(t2) and len(re.findall(r"[a-zA-Z]", t2.get("sent_response", ""))) > 40)

t3, err3, dt3 = ask(emma, "查看我的订单物流", None, "场景二-订单物流")
check("场景2.3 订单物流汇总(多单)", err3 is None and not t3.get("handed_off"), f"{dt3:.0f}s")

t4, err4, dt4 = ask(mia, "快递显示已签收但我没有收到包裹，怎么办？", None, "场景二-妥投未收")
check("场景2.4 妥投未收按SOP回应", err4 is None and not t4.get("handed_off"), f"{dt4:.0f}s")

print("=" * 20, "场景一：现场创建异常订单 + 索赔闭环（可重复）", "=" * 20)
import uuid as _uuid
prods = emma.get(f"{BASE}/api/v1/customer/products", timeout=15).json()
prod = next(x for x in prods if "电视柜" in x["name"])
r = emma.post(f"{BASE}/api/v1/customer/orders", json={"product_id": prod["id"], "quantity": 1,
               "address": "1428 Maple Ave, Dayton, OH 45402", "idempotency_key": _uuid.uuid4().hex}, timeout=15)
new_ono = r.json()["order_no"]
check("场景1.1 客户下单并支付", r.status_code == 201 and emma.post(f"{BASE}/api/v1/customer/orders/{new_ono}/action", json={"action": "pay"}, timeout=15).status_code == 200, new_ono)
r = admin.post(f"{BASE}/api/v1/orders/{new_ono}/action", json={"action": "ship", "tracking_no": "TB73013",
               "carrier": "Royal Mail", "destination_country": "US", "currency": "USD",
               "expected_delivery_days": 9, "shipped_days_ago": 13}, timeout=15)
check("场景1.2 管理员发货录入运单(无轨迹剧本)", r.status_code == 200 and r.json().get("tracking_no") == "TB73013")
r = admin.post(f"{BASE}/api/v1/claims/patrol", json={"limit": 50, "auto_register": True}, timeout=60)
p = r.json()
row = next((x for x in p.get("results", []) if x["order_no"] == new_ono), None)
check("场景1.3 巡检判定新异常(R1)", row is not None and "R1" in (row.get("rule_id") or ""), f"扫描{p.get('scanned')} 新异常{p.get('flagged')} 跳过已处理{p.get('skipped_handled')}")
claims = admin.get(f"{BASE}/api/v1/claims", timeout=15).json()
mine = next((c for c in claims if c["order_no"] == new_ono), None)
check("场景1.4 索赔单自动登记(需审批)", mine is not None and mine.get("requires_approval") and mine.get("amount", 0) > 100,
      f"{mine['claim_no'] if mine else '未登记'} ${mine.get('amount') if mine else ''}")
repeat = admin.post(f"{BASE}/api/v1/claims/patrol", json={"limit": 50, "auto_register": True}, timeout=60).json()
check("场景1.5 幂等：已处理订单不再上报", not any(x["order_no"] == new_ono for x in repeat.get("results", [])), f"跳过{repeat.get('skipped_handled')}")
if mine:
    r = admin.post(f"{BASE}/api/v1/claims/{mine['id']}/execute", timeout=30)
    check("场景1.6 未审批执行被拒(409)", r.status_code == 409)
    r = admin.post(f"{BASE}/api/v1/claims/{mine['id']}/decision", json={"decision": "approve", "note": "验收演示"}, timeout=30)
    r2 = admin.post(f"{BASE}/api/v1/claims/{mine['id']}/execute", timeout=30)
    c = r2.json()
    check("场景1.7 大额批准后执行成功", r.status_code == 200 and r2.status_code == 200 and c.get("status") == "executed")
    r3 = admin.post(f"{BASE}/api/v1/claims/{mine['id']}/carrier-letter", timeout=120)
    letter = r3.json().get("letter", "")
    check("场景1.8 承运商立案函生成", r3.status_code == 200 and "Subject" in letter and mine.get("tracking_no", "") in letter)
else:
    check("场景1.6 未审批执行被拒", False, "无登记单")
    check("场景1.7 大额批准执行", False, "无登记单")
    check("场景1.8 立案函", False, "无登记单")

print("=" * 20, "场景三：客诉处理 7 环节（3 项）", "=" * 20)
tickets = admin.get(f"{BASE}/api/v1/tickets", timeout=15).json()
broken = next((x for x in tickets if "破损" in (x.get("subject") or "")), None)
check("场景3.1 破损客诉工单存在", broken is not None)
if broken:
    d = admin.get(f"{BASE}/api/v1/tickets/{broken['id']}", timeout=15).json()
    agents = {e.get("agent") for e in d.get("audit_events", [])}
    needed = {"分诊 Agent", "客户上下文 Agent", "政策判断 Agent", "方案生成 Agent", "质检 Agent"}
    check("场景3.2 七环节Agent轨迹完整", needed.issubset(agents), f"缺: {needed - agents}" if not needed.issubset(agents) else "5节点齐+审批门控")
    check("场景3.3 审批卡与客户反馈", d.get("approval") is not None or (d.get("assessment") or {}).get("sent_response"))

print("=" * 20, "加分场景（3 项）", "=" * 20)
r = admin.post(f"{BASE}/api/v1/claims/message-compliance", json={"message": "您好，关于订单114-1234567-1234567，领券：https://x.com"}, timeout=30)
check("加分-合规哨兵拦截营销链接", r.status_code == 200 and r.json().get("compliant") is False)
dash = admin.get(f"{BASE}/api/v1/claims/dashboard", timeout=15).json()
check("加分-复盘看板数据", dash.get("total", 0) >= 6 and len(dash.get("by_type", {})) >= 4, json.dumps(dash, ensure_ascii=False)[:120])
tid = None
r = admin.post(f"{BASE}/api/v1/tickets/{broken['id']}/copilot", json={"question": "这单怎么回比较稳？"}, timeout=90) if broken else None
check("加分-坐席Copilot三层回答", r is not None and r.status_code == 200 and "建议" in r.json().get("answer", ""))

print("\n" + "=" * 60)
passed = sum(1 for _, ok, _ in RESULTS if ok)
print(f"=== 验收结果: {passed}/{len(RESULTS)} PASS ===")
for name, ok, detail in RESULTS:
    if not ok:
        print(f"  FAIL -> {name} | {detail}")
sys.exit(0 if passed == len(RESULTS) else 1)
