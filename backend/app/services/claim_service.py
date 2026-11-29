"""索赔工单服务：规则引擎判定 → 登记 → 人工审批 → 执行（含承运商立案函成文）。

审计与幂等约定：
- 同一订单存在未完结（registered/approved）索赔单时，登记幂等跳过；
- 执行写 PaymentLedger / OrderEvent，均带幂等键，重复执行不产生重复资金记录；
- 每次登记/审批/执行写 AuditEvent（关联客服工单时挂到工单，否则挂订单维度日志）。
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditEvent, ClaimTicket, OrderEvent, PaymentLedger, Product, StoreOrder, Ticket, utc_now
from app.services.claim_rules import CLAIM_POLICY, assess_claim, carrier_claim_letter_inputs
from app.services.numbering import next_number
from app.services.store import order_view
from app.services.tracking_library import build_tracking_view

ACTIVE_CLAIM_STATUSES = ("registered", "approved")
MONEY_CLAIM_TYPES = {"full_refund", "partial_refund", "refund_only"}


def _claim_no(session: Session) -> str:
    # next_number 对非 ticket 命名空间返回 "ORD-yy-mm-dd-N"，改写成索赔单号前缀
    return "CLM-" + next_number(session, "claim").replace("ORD-", "")


def _order_row(session: Session, order_no: str) -> StoreOrder | None:
    return session.scalar(select(StoreOrder).where(StoreOrder.order_no == order_no))


def _customer_tier(session: Session, order: StoreOrder) -> str:
    row = session.scalar(select(Ticket).where(Ticket.order_id == order.order_no).order_by(Ticket.created_at.desc()))
    return (row.customer_tier if row else "") or "standard"


def _claim_count_30d(session: Session, order: StoreOrder) -> int:
    since = utc_now() - timedelta(days=CLAIM_POLICY["repeat_claim_window_days"])
    same_owner_orders = select(StoreOrder.id).where(StoreOrder.owner_id == order.owner_id)
    return len(session.scalars(select(ClaimTicket.id).where(
        ClaimTicket.order_id.in_(same_owner_orders),
        ClaimTicket.created_at >= since,
    )).all())


def evaluate_order(
    session: Session,
    order_no: str,
    *,
    customer_reported: str | None = None,
) -> dict[str, Any] | None:
    """对单个订单执行规则判定（只读，不落库）。"""
    order = _order_row(session, order_no)
    if not order:
        return None
    tracking_view = build_tracking_view(order.tracking_no, shipped_at=order.shipped_at) if order.tracking_no else None
    product = session.get(Product, order.product_id)
    assessment = assess_claim(
        order_view(session, order),
        tracking_view,
        customer_tier=_customer_tier(session, order),
        claim_count_30d=_claim_count_30d(session, order),
        margin_rate=product.margin_rate if product else None,
        customer_reported=customer_reported,
    )
    assessment["_tracking"] = tracking_view or {}
    return assessment


def register_claim(
    session: Session,
    assessment: dict[str, Any],
    *,
    source: str = "patrol",
    ticket_id: str | None = None,
) -> ClaimTicket | None:
    """把 eligible 判定登记为索赔单（同订单幂等）。"""
    if not assessment.get("eligible"):
        return None
    order = _order_row(session, assessment["order_no"])
    if not order:
        return None
    # 幂等（防重复赔付）：同一订单存在未驳回的索赔单（登记中/待批/已执行）一律不再新登记。
    # 已执行的单也在内——否则执行完成后再次触发判定会登记第二张，批准后又执行一遍（双倍赔付）。
    # 仅人工驳回（rejected）的除外：驳回后如有新证据可重新走流程。
    existing = session.scalars(select(ClaimTicket).where(
        ClaimTicket.order_id == order.id,
        ClaimTicket.status.in_(("registered", "approved", "executed")))).all()
    if existing:
        active = max(existing, key=lambda c: c.created_at)
        # 补写来源工单关联（此前由巡检登记的单可能无 ticket_id）
        if ticket_id and not active.ticket_id:
            active.ticket_id = ticket_id
            session.commit()
            session.refresh(active)
        return active
    payload = {k: v for k, v in assessment.items() if k != "_tracking"}
    claim = ClaimTicket(
        claim_no=_claim_no(session), workspace_id=order.workspace_id, ticket_id=ticket_id,
        order_id=order.id, order_no=order.order_no, tracking_no=order.tracking_no,
        carrier=order.carrier, destination_country=order.destination_country,
        customer_name=order.customer_name, customer_tier=assessment.get("customer_tier", "standard"),
        anomaly=assessment.get("anomaly", "normal"), claim_type=assessment.get("claim_type", "none"),
        claim_type_label=assessment.get("claim_type_label", ""),
        amount_cents=int(round((assessment.get("recommended_amount") or 0) * 100)),
        currency=assessment.get("currency", "USD"),
        requires_approval=bool(assessment.get("requires_approval")),
        rule_id=assessment.get("rule_id", ""), rationale=assessment.get("rationale", ""),
        assessment=payload, source=source, status="registered",
    )
    session.add(claim)
    session.add(OrderEvent(order_id=order.id, status="claim_registered",
                           description=f"规则引擎判定[{claim.rule_id}]：{claim.claim_type_label}，已登记索赔单 {claim.claim_no}"))
    if ticket_id:
        session.add(AuditEvent(ticket_id=ticket_id, agent="索赔规则引擎", action="登记索赔单",
                               summary=f"{claim.claim_no} {claim.claim_type_label}（{claim.rule_id}）",
                               details={"rationale": claim.rationale, "amount": claim.amount_cents / 100}))
    session.commit()
    session.refresh(claim)
    return claim


def decide_claim(session: Session, claim: ClaimTicket, decision: str, reviewer: str, note: str = "") -> ClaimTicket:
    """人工审批：approve 时免审小额自动可执行标记，其余等待执行。"""
    if claim.status not in ("registered",):
        raise ValueError("只有待审状态的索赔单可以审批")
    claim.status = "approved" if decision == "approve" else "rejected"
    claim.approved_by = reviewer or "admin"
    claim.approved_at = utc_now()
    if note:
        claim.rationale += f"（审批意见：{note}）"
    session.add(OrderEvent(order_id=claim.order_id, status=f"claim_{claim.status}",
                           description=f"索赔单 {claim.claim_no} 已由 {claim.approved_by} {('批准' if claim.status == 'approved' else '驳回')}"))
    session.commit()
    session.refresh(claim)
    return claim


def execute_claim(session: Session, claim: ClaimTicket) -> ClaimTicket:
    """执行索赔：资金类写 PaymentLedger（幂等），全部写 OrderEvent。

    分级审批：需审批单必须先过人工批准（status=approved）；
    免审小额单（配件补发等，requires_approval=False）可从 registered 直接执行，
    系统自动留痕 approved_by=auto-policy，保持审计链完整。
    """
    if claim.status == "registered" and not claim.requires_approval:
        claim.status = "approved"
        claim.approved_by = "auto-policy"
        claim.approved_at = utc_now()
        session.add(OrderEvent(order_id=claim.order_id, status="claim_approved",
                               description=f"索赔单 {claim.claim_no} 免审额度内自动放行（{claim.rule_id}）"))
    if claim.status != "approved":
        raise ValueError("只有已批准的索赔单可以执行")
    action_text = {
        "full_refund": f"全额退款 {claim.amount_cents / 100:.2f} {claim.currency}",
        "partial_refund": f"部分退款 {claim.amount_cents / 100:.2f} {claim.currency}",
        "refund_only": f"仅退款不退货 {claim.amount_cents / 100:.2f} {claim.currency}",
        "part_replacement": f"海外仓补发配件（预算 {claim.amount_cents / 100:.2f} {claim.currency}）",
        "investigate": "已向承运商提交投递调查（Delivery Investigation）",
        "expedite": f"已催促承运商并发放关怀补偿 {claim.amount_cents / 100:.2f} {claim.currency}",
        "customs_assist": "已发送清关协助指引",
        "address_recheck": "已联系客户核实地址，待确认后重发",
    }.get(claim.claim_type, "已处理")
    if claim.claim_type in MONEY_CLAIM_TYPES and claim.amount_cents > 0:
        key = f"claim:{claim.id}"
        if not session.scalar(select(PaymentLedger).where(PaymentLedger.idempotency_key == key)):
            session.add(PaymentLedger(order_id=claim.order_id, kind="claim_refund",
                                      amount_cents=claim.amount_cents, idempotency_key=key))
    claim.status = "executed"
    claim.executed_action = action_text
    claim.executed_at = utc_now()
    session.add(OrderEvent(order_id=claim.order_id, status="claim_executed",
                           description=f"索赔单 {claim.claim_no} 已执行：{action_text}"))
    session.commit()
    session.refresh(claim)
    return claim


def compose_carrier_letter(session: Session, claim: ClaimTicket) -> str:
    """生成承运商立案申请函（LLM 成文，事实来自规则判定），缓存进 assessment。"""
    cached = (claim.assessment or {}).get("carrier_letter")
    if cached:
        return cached
    order = session.get(StoreOrder, claim.order_id)
    tracking_view = build_tracking_view(claim.tracking_no, shipped_at=order.shipped_at) if (order and claim.tracking_no) else None
    assessment = dict(claim.assessment or {})
    assessment["_tracking"] = tracking_view or {}
    inputs = carrier_claim_letter_inputs(assessment, order_view(session, order) if order else {})
    from app.services.llm import LLMService
    letter = LLMService().compose_carrier_letter(inputs)
    assessment.pop("_tracking", None)
    assessment["carrier_letter"] = letter
    claim.assessment = assessment
    session.commit()
    session.refresh(claim)
    return letter


PROACTIVE_EMAIL_TEMPLATES: dict[str, str] = {
    "customs_hold": (
        "Subject: Your parcel is awaiting customs clearance\n\n"
        "Hi {name}, your order {order} arrived in {country} and is held briefly at customs "
        "(usually tax/payment confirmation). The carrier may contact you for the few documents; "
        "once cleared, delivery typically resumes in 2-3 business days. We're watching it for you."
    ),
    "lastmile_stall": (
        "Subject: A quick update on your delivery\n\n"
        "Hi {name}, your parcel {order} reached the local facility and the final delivery is "
        "taking longer than planned. We've pushed the carrier to prioritize it and added a small "
        "care voucher for the wait. Sorry for the delay!"
    ),
    "no_update": (
        "Subject: We're investigating your shipment\n\n"
        "Hi {name}, we noticed your parcel {order} hasn't updated for a while. We've already "
        "opened an inquiry with the carrier and will follow up with a solution within 48 hours — "
        "no action needed from you yet."
    ),
    "delivered_not_received": (
        "Subject: About your marked-as-delivered parcel\n\n"
        "Hi {name}, the carrier shows your order {order} was delivered, but we want to make sure "
        "you actually have it. Could you check with family/neighbors or safe-drop spots? We've "
        "started a carrier delivery investigation in parallel."
    ),
}


def patrol_orders(session: Session, *, limit: int = 50, auto_register: bool = True) -> dict[str, Any]:
    """主动巡检：扫描全部在途订单 → 规则判定 → 登记符合条件者，并生成主动预警邮件草稿。

    对应"订单部协同表（16 单/日）+ 客户线索（50 单/日）"中的内部巡检队列：
    在客户开口之前发现异常，是唯一能降低进线量的手段。
    """
    orders = session.scalars(select(StoreOrder).where(
        StoreOrder.status.in_(["in_transit", "delivered", "signed"])).order_by(StoreOrder.created_at.desc()).limit(limit)).all()
    # 已进入索赔处理体系（登记/审批/执行/驳回）的订单不再重复上报——
    # 轨迹异常是既成事实，重复判定只会让坐席反复批准同一单。
    order_ids = [o.id for o in orders]
    handled_order_ids: set[str] = set()
    if order_ids:
        claim_rows = session.scalars(select(ClaimTicket).where(
            ClaimTicket.order_id.in_(order_ids))).all()
        handled_order_ids = {c.order_id for c in claim_rows}
    results, registered, proactive = [], [], []
    skipped = 0
    for order in orders:
        if not order.tracking_no:
            continue
        if order.id in handled_order_ids:
            skipped += 1
            continue
        tracking_view = build_tracking_view(order.tracking_no, shipped_at=order.shipped_at)
        if not tracking_view or tracking_view.get("anomaly") == "normal":
            continue
        product = session.get(Product, order.product_id)
        assessment = assess_claim(
            order_view(session, order), tracking_view,
            customer_tier=_customer_tier(session, order),
            claim_count_30d=_claim_count_30d(session, order),
            margin_rate=product.margin_rate if product else None,
        )
        assessment["_tracking"] = tracking_view
        row = {
            "order_no": order.order_no, "tracking_no": order.tracking_no,
            "customer": order.customer_name, "carrier": order.carrier,
            "anomaly": assessment["anomaly"], "claim_type": assessment["claim_type_label"],
            "rule_id": assessment["rule_id"], "rationale": assessment["rationale"],
            "amount": assessment["recommended_amount"], "currency": assessment["currency"],
            "requires_approval": assessment["requires_approval"],
        }
        results.append(row)
        if auto_register and assessment["eligible"]:
            claim = register_claim(session, assessment, source="patrol")
            if claim and claim.claim_no not in {c.get("claim_no") for c in registered}:
                registered.append({"claim_no": claim.claim_no, "order_no": order.order_no,
                                   "claim_type": claim.claim_type_label, "status": claim.status})
        template = PROACTIVE_EMAIL_TEMPLATES.get(assessment["anomaly"])
        if template:
            proactive.append({
                "order_no": order.order_no, "customer": order.customer_name,
                "anomaly": assessment["anomaly"],
                "draft": template.format(name=order.customer_name.split()[0] if order.customer_name else "customer",
                                         order=order.order_no, country=order.destination_country),
            })
    chased = check_carrier_deadlines(session)
    return {"scanned": len(orders), "skipped_handled": skipped, "flagged": len(results), "results": results,
            "carrier_chased": chased,
            "registered": registered, "proactive_emails": proactive}


def claim_view(claim: ClaimTicket) -> dict[str, Any]:
    return {
        "id": claim.id, "claim_no": claim.claim_no, "order_no": claim.order_no,
        "tracking_no": claim.tracking_no, "carrier": claim.carrier,
        "destination_country": claim.destination_country, "customer_name": claim.customer_name,
        "customer_tier": claim.customer_tier, "anomaly": claim.anomaly,
        "claim_type": claim.claim_type, "claim_type_label": claim.claim_type_label,
        "amount": claim.amount_cents / 100, "currency": claim.currency,
        "requires_approval": claim.requires_approval, "rule_id": claim.rule_id,
        "rationale": claim.rationale, "assessment": claim.assessment, "source": claim.source,
        "status": claim.status, "executed_action": claim.executed_action,
        "carrier_case_no": claim.carrier_case_no, "carrier_channel": claim.carrier_channel,
        "carrier_submitted_at": f"{claim.carrier_submitted_at:%Y-%m-%d}" if claim.carrier_submitted_at else None,
        "carrier_deadline": f"{claim.carrier_deadline:%Y-%m-%d}" if claim.carrier_deadline else None,
        "carrier_status": claim.carrier_status,
        "recovered": claim.recovered_cents / 100,
        "follow_ups": claim.follow_ups or [],
        "executed_at": claim.executed_at, "approved_by": claim.approved_by,
        "approved_at": claim.approved_at, "ticket_id": claim.ticket_id, "created_at": claim.created_at,
    }


def submit_carrier_case(
    session: Session,
    claim: ClaimTicket,
    case_no: str,
    channel: str,
    *,
    submitted_days_ago: int = 0,
) -> ClaimTicket:
    """向承运商提交索赔后登记案件：记录案件编号/渠道/提交日期，回复期限 = 提交 +14 天。

    submitted_days_ago 为演示参数：把提交时间回拨 N 天，使期限"已过期"以演示自动跟催。
    """
    if claim.carrier_status not in ("not_submitted",):
        raise ValueError("该索赔单已提交过承运商案件")
    from datetime import timedelta

    submitted_at = utc_now() - timedelta(days=submitted_days_ago)
    claim.carrier_case_no = case_no.strip()
    claim.carrier_channel = channel.strip()
    claim.carrier_submitted_at = submitted_at
    claim.carrier_deadline = submitted_at + timedelta(days=14)
    claim.carrier_status = "submitted"
    session.add(OrderEvent(order_id=claim.order_id, status="carrier_submitted",
                           description=f"索赔单 {claim.claim_no} 已向承运商 {claim.carrier} 提交，案件号 {case_no}，回复期限 {claim.carrier_deadline:%Y-%m-%d}"))
    if claim.ticket_id:
        session.add(AuditEvent(ticket_id=claim.ticket_id, agent="索赔规则引擎", action="承运商案件提交",
                               summary=f"{claim.claim_no} → {claim.carrier} 案件 {case_no}（期限 14 天）",
                               details={"case_no": case_no, "channel": channel}))
    session.commit()
    session.refresh(claim)
    return claim


def update_carrier_case(
    session: Session,
    claim: ClaimTicket,
    carrier_status: str,
    recovered_amount: float | None = None,
    note: str = "",
) -> ClaimTicket:
    """更新承运商案件结果：受理中/已拒赔/已赔付（含追回金额）。"""
    if carrier_status not in ("submitted", "chasing", "paid", "rejected"):
        raise ValueError(f"未知承运商案件状态 {carrier_status!r}")
    claim.carrier_status = carrier_status
    if carrier_status == "paid":
        claim.recovered_cents = int(round((recovered_amount or claim.amount_cents / 100) * 100))
    session.add(OrderEvent(order_id=claim.order_id, status=f"carrier_{carrier_status}",
                           description=(f"承运商案件 {claim.carrier_case_no} 状态更新为 {carrier_status}"
                                        + (f"，追回 {claim.recovered_cents / 100:.2f} {claim.currency}" if carrier_status == "paid" else "")
                                        + (f"（{note}）" if note else ""))))
    if claim.ticket_id:
        session.add(AuditEvent(ticket_id=claim.ticket_id, agent="索赔规则引擎", action="承运商案件更新",
                               summary=f"{claim.claim_no} 承运商案件 {claim.carrier_case_no} → {carrier_status}"
                                       + (f" 追回 {claim.recovered_cents / 100:.2f}" if carrier_status == "paid" else ""),
                               details={"carrier_status": carrier_status, "note": note}))
    session.commit()
    session.refresh(claim)
    return claim


def check_carrier_deadlines(session: Session) -> list[dict[str, Any]]:
    """到期跟催：已提交且回复期限已过、仍未有结果的案件 → chasing + 英文跟催函。"""
    now = utc_now()
    overdue = session.scalars(select(ClaimTicket).where(
        ClaimTicket.carrier_status == "submitted",
        ClaimTicket.carrier_deadline.is_not(None),
        ClaimTicket.carrier_deadline < now)).all()
    chased: list[dict[str, Any]] = []
    if not overdue:
        return chased
    from app.services.llm import LLMService
    llm = LLMService()
    for claim in overdue:
        letter = llm.compose_follow_up_letter({
            "carrier": claim.carrier, "case_no": claim.carrier_case_no,
            "tracking_no": claim.tracking_no, "order_no": claim.order_no,
            "claim_type": claim.claim_type_label,
            "submitted": f"{claim.carrier_submitted_at:%Y-%m-%d}" if claim.carrier_submitted_at else "n/a",
            "deadline": f"{claim.carrier_deadline:%Y-%m-%d}" if claim.carrier_deadline else "n/a",
            "declared_value": f"{claim.amount_cents / 100:.2f} {claim.currency}",
        })
        claim.carrier_status = "chasing"
        follow_ups = list(claim.follow_ups or [])
        follow_ups.append({"date": f"{now:%Y-%m-%d}", "letter": letter})
        claim.follow_ups = follow_ups
        claim.assessment = {**(claim.assessment or {}), "follow_up_letter": letter}
        if claim.ticket_id:
            session.add(AuditEvent(ticket_id=claim.ticket_id, agent="索赔规则引擎", action="承运商案件跟催",
                                   summary=f"{claim.claim_no} 承运商案件 {claim.carrier_case_no} 期限已过，自动跟催",
                                   details={"case_no": claim.carrier_case_no}))
        chased.append({"claim_no": claim.claim_no, "carrier": claim.carrier,
                       "case_no": claim.carrier_case_no, "follow_up_letter": letter})
    session.commit()
    for c in overdue:
        session.refresh(c)
    return chased


def carrier_cases_view(session: Session) -> dict[str, Any]:
    """承运商案件台账：全部已提交案件 + 期限倒计时 + 按承运商汇总。"""
    rows = session.scalars(select(ClaimTicket).where(
        ClaimTicket.carrier_status != "not_submitted").order_by(ClaimTicket.carrier_deadline.asc())).all()
    now = utc_now()
    cases = []
    for c in rows:
        days_left = None
        if c.carrier_deadline:
            days_left = (c.carrier_deadline - now).days
        cases.append({
            "claim_no": c.claim_no, "order_no": c.order_no, "tracking_no": c.tracking_no,
            "carrier": c.carrier, "case_no": c.carrier_case_no, "channel": c.carrier_channel,
            "submitted_at": f"{c.carrier_submitted_at:%Y-%m-%d}" if c.carrier_submitted_at else None,
            "deadline": f"{c.carrier_deadline:%Y-%m-%d}" if c.carrier_deadline else None,
            "days_left": days_left, "overdue": bool(days_left is not None and days_left < 0 and c.carrier_status == "submitted"),
            "carrier_status": c.carrier_status, "amount": c.amount_cents / 100,
            "currency": c.currency, "recovered": c.recovered_cents / 100,
            "follow_up_count": len(c.follow_ups or []),
        })
    by_carrier: dict[str, dict[str, Any]] = {}
    for c in cases:
        agg = by_carrier.setdefault(c["carrier"], {"carrier": c["carrier"], "cases": 0, "chasing": 0, "recovered": 0.0})
        agg["cases"] += 1
        if c["carrier_status"] in ("submitted", "chasing"):
            agg["chasing"] += 1
        agg["recovered"] += c["recovered"]
    return {"cases": cases, "by_carrier": list(by_carrier.values())}


def dashboard_stats(session: Session) -> dict[str, Any]:
    """复盘看板：索赔结构 + 价值量化（场景D）+ 双向索赔净成本。"""
    claims = session.scalars(select(ClaimTicket).order_by(ClaimTicket.created_at.desc()).limit(200)).all()
    by_type: dict[str, int] = {}
    saved_return_shipping = 0.0  # 补发配件替代整退省下的逆向运费（按 80 美元/单估算）
    part_count = refund_count = intercepted = 0
    paid_out = 0.0          # 对客户赔付支出（资金类已执行）
    recovered = 0.0         # 从承运商追回
    carrier_cases = {"submitted": 0, "chasing": 0, "paid": 0, "rejected": 0}
    for c in claims:
        by_type[c.claim_type] = by_type.get(c.claim_type, 0) + 1
        if c.claim_type == "part_replacement" and c.status == "executed":
            part_count += 1
            saved_return_shipping += 80.0
        if c.claim_type in MONEY_CLAIM_TYPES and c.status == "executed":
            refund_count += 1
            paid_out += c.amount_cents / 100
        if c.status in ("registered", "approved", "executed"):
            intercepted += 1
        if c.carrier_status in carrier_cases:
            carrier_cases[c.carrier_status] += 1
        recovered += c.recovered_cents / 100
    return {
        "total": len(claims), "by_type": by_type, "intercepted": intercepted,
        "part_replacement_count": part_count, "refund_count": refund_count,
        "saved_return_shipping_usd": round(saved_return_shipping, 2),
        "paid_out_usd": round(paid_out, 2),
        "recovered_usd": round(recovered, 2),
        "net_cost_usd": round(paid_out - recovered, 2),
        "carrier_cases": carrier_cases,
    }

def maybe_register_claim_from_ticket(session: Session, ticket) -> "ClaimTicket | None":
    """对话→索赔流水线联动：工单关联的订单存在可赔付异常且无在途索赔单时，
    自动登记索赔单（source=agent，带 ticket_id 审计关联）。

    登记 ≠ 执行：资金类动作仍需人工审批（或免审额度策略），审批闸不受影响。
    """
    if not ticket.order_id:
        return None
    active = session.scalar(select(ClaimTicket).where(
        ClaimTicket.ticket_id == ticket.id, ClaimTicket.status.in_(ACTIVE_CLAIM_STATUSES)))
    if active:
        return None
    assessment = evaluate_order(session, ticket.order_id, customer_reported=ticket.message)
    if not assessment or not assessment.get("eligible"):
        return None
    claim = register_claim(session, assessment, source="agent", ticket_id=ticket.id)
    return claim
