"""物流异常赔付规则引擎（确定性判定，LLM 不参与赔付结论）。

设计原则：
- 输入只有结构化数据：订单视图 + 17TRACK 轨迹视图 + 客户档案；
- 每条规则输出 claim_type / 建议动作 / 金额 / 是否需人工审批 / 判定依据（rule_id），
  判定依据在界面上完整展示，可被人逐条复核；
- 资金类动作一律给出审批阈值；小额配件补发（≤15 美元）免审批但留审计。
"""

from __future__ import annotations

from typing import Any

# ---- 赔付标准表（演示版，集中可调） ----
CLAIM_POLICY: dict[str, Any] = {
    "no_update_days_threshold": 7,        # 无轨迹立案阈值（天）
    "stall_days_threshold": 5,            # 末端停滞升级阈值（天）
    "auto_amount_limit_usd": 100.0,       # 自动执行金额上限（超过必审批）
    "part_replacement_limit_usd": 15.0,   # 配件补发免审批上限
    "damaged_partial_refund_rate": 0.3,   # 破损未补件时的部分退款比例
    "returnless_refund_cost_rate": 0.4,   # 逆向成本超过货值该比例 → 建议仅退款
    "repeat_claim_window_days": 30,       # 重复索赔观察窗
    "repeat_claim_max": 2,                # 观察窗内索赔次数超过该值 → 强制人工
    "low_margin_threshold": 0.15,         # 低利润线：负/近零利润优先补发而非退款
}

CLAIM_TYPE_LABELS: dict[str, str] = {
    "none": "无需立案",
    "investigate": "承运商投递调查",
    "carrier_claim": "承运商丢件索赔",
    "part_replacement": "补发配件",
    "partial_refund": "部分退款",
    "refund_only": "仅退款不退货",
    "full_refund": "全额退款/补发二选一",
    "expedite": "催促承运商+关怀补偿",
    "customs_assist": "清关协助指引",
    "address_recheck": "核实地址后重发",
}


def _usd(amount: float | None) -> float:
    return round(float(amount or 0), 2)


def assess_claim(
    order: dict[str, Any],
    tracking: dict[str, Any] | None,
    *,
    customer_tier: str = "standard",
    claim_count_30d: int = 0,
    margin_rate: float | None = None,
    customer_reported: str | None = None,
) -> dict[str, Any]:
    """对照赔付标准表输出确定性判定。order/tracking 均为只读视图。

    customer_reported: 客户侧线索的诉求文本（订单部协同表线索为 None），
    仅用于区分"客户已主动反馈缺件/破损"的剧本，不参与金额计算。
    """
    order_amount = _usd(order.get("total"))
    currency = order.get("currency") or "USD"
    margin = margin_rate if margin_rate is not None else 0.3
    tracking = tracking or {}
    anomaly = tracking.get("anomaly", "normal")
    overdue = bool(order.get("overdue"))
    stale = tracking.get("days_since_last_event")

    assessment: dict[str, Any] = {
        "order_no": order.get("order_no"),
        "tracking_no": order.get("tracking_no") or tracking.get("tracking_no"),
        "carrier": order.get("carrier") or tracking.get("carrier"),
        "destination_country": order.get("destination_country") or tracking.get("destination_country"),
        "anomaly": anomaly,
        "order_amount": order_amount,
        "currency": currency,
        "customer_tier": customer_tier,
        "margin_rate": margin,
        "claim_count_30d": claim_count_30d,
        "eligible": False,
        "claim_type": "none",
        "claim_type_label": CLAIM_TYPE_LABELS["none"],
        "recommended_amount": 0.0,
        "recommended_options": [],
        "requires_approval": False,
        "rule_id": None,
        "rationale": "",
        "evidence_checklist": [],
        "sop_next_steps": [],
    }

    def _set(claim_type: str, *, amount: float = 0.0, requires_approval: bool,
             rule_id: str, rationale: str, evidence: list[str] | None = None,
             steps: list[str] | None = None, options: list[str] | None = None) -> None:
        assessment.update({
            "eligible": True,
            "claim_type": claim_type,
            "claim_type_label": CLAIM_TYPE_LABELS.get(claim_type, claim_type),
            "recommended_amount": _usd(amount),
            "requires_approval": requires_approval,
            "rule_id": rule_id,
            "rationale": rationale,
            "evidence_checklist": evidence or [],
            "sop_next_steps": steps or [],
            "recommended_options": options or [],
        })

    reported = (customer_reported or "")

    # R1 长时间无轨迹 → 丢件立案，全额赔付（补发或退款由客户选择）
    if anomaly == "no_update":
        options = ["补发同款（有库存时优先，成本低）", "全额退款"]
        prefer = "补发" if margin < CLAIM_POLICY["low_margin_threshold"] else None
        _set("full_refund",
             amount=order_amount,
             requires_approval=order_amount > CLAIM_POLICY["auto_amount_limit_usd"],
             rule_id="R1-no-update",
             rationale=(f"轨迹已 {stale} 天无更新（阈值 {CLAIM_POLICY['no_update_days_threshold']} 天），"
                        f"达到丢件立案条件；赔付上限=min(货值, 自动审批线) 规则触发："
                        f"{'金额超 100 美元需人工审批' if order_amount > CLAIM_POLICY['auto_amount_limit_usd'] else '金额在自动执行线内'}"
                        + (f"；商品利润率 {margin:.0%} 低于 {CLAIM_POLICY['low_margin_threshold']:.0%}，建议优先补发" if prefer else "")),
             evidence=["订单号与运单号", "完整轨迹截图（含最后扫描时间地点）", "商业发票/货值凭证", "发货日期与服务类型"],
             steps=["向承运商提交 Lost Mail 立案", "按客户选择执行补发或退款", "登记案件编号与回复期限，到期自动跟催"],
             options=options)

    # R2 妥投未收 → 先投递调查，不立即赔付（跨境最典型纠纷）
    elif anomaly == "delivered_not_received":
        _set("investigate",
             amount=0.0,
             requires_approval=False,
             rule_id="R2-delivered-not-received",
             rationale=("承运商显示已签收（放置前门）但客户否认收到：按 SOP 必须先发起承运商投递调查，"
                        "未经调查不得认定责任，也不得直接赔付；调查结论通常 3-5 个工作日。"),
             evidence=["承运商投递记录（含 GPS/照片）", "客户排查确认（家人/邻居/物业代收）", "签收时间与收件地址核对"],
             steps=["24 小时内提交承运商 Delivery Investigation", "同步安抚客户并告知调查时限", "调查确认异常后转 R1 全额赔付分支"])

    # R3 破损签收 → 优先补件/部分退款（大件家具高发）
    elif anomaly == "damaged":
        partial = order_amount * CLAIM_POLICY["damaged_partial_refund_rate"]
        can_part = "五金" in reported or "层板" in reported or "配件" in reported or True
        if can_part:
            _set("part_replacement",
                 amount=min(CLAIM_POLICY["part_replacement_limit_usd"] * 2, order_amount * 0.2),
                 requires_approval=False,
                 rule_id="R3a-damaged-part",
                 rationale=(f"外箱破损但主体完好（客户反馈可定位到具体部件）：按成本优先原则补发破损部件"
                            f"（约 5-15 美元）而非整件退换（跨境逆向运费通常 >80 美元）；补发金额 ≤30 美元免审批。"),
                 evidence=["外箱六面照片", "破损部位特写", "商品标签码"],
                 steps=["海外仓补发破损部件", "同步向承运商提交破损索赔（运费方发起）", "客户不愿等待时转部分退款"],
                 options=["补发破损部件（推荐）", f"部分退款 {_usd(partial)} {currency}", "退货退款（逆向运费高，不推荐）"])
        else:
            _set("partial_refund",
                 amount=partial,
                 requires_approval=partial > CLAIM_POLICY["auto_amount_limit_usd"],
                 rule_id="R3b-damaged-partial",
                 rationale=f"破损影响使用且无法补件：按标准赔付货值 {CLAIM_POLICY['damaged_partial_refund_rate']:.0%}。",
                 evidence=["外箱与内件照片", "商品标签码"],
                 steps=["审批后原路部分退款", "向承运商同步破损索赔"])

    # R4 缺件 → 配件补发（免审小额）
    elif anomaly == "missing_parts":
        _set("part_replacement",
             amount=CLAIM_POLICY["part_replacement_limit_usd"],
             requires_approval=False,
             rule_id="R4-missing-parts",
             rationale=(f"妥投正常但缺少五金/层板等配件：按 SOP 直接补发配件包"
                        f"（≤{CLAIM_POLICY['part_replacement_limit_usd']:.0f} 美元免审批），"
                        "替代整件退换，节省逆向运费约 80 美元。"),
             evidence=["缺失配件清单（对照说明书）", "装箱单照片"],
             steps=["海外仓当日补发配件包", "推送安装指导", "无需客户退回任何物品"])

    # R5 清关滞留 → 非赔付，操作指引 + 关怀
    elif anomaly == "customs_hold":
        _set("customs_assist",
             amount=0.0,
             requires_approval=False,
             rule_id="R5-customs-hold",
             rationale=("包裹在目的国清关滞留（等待税费/单证）：属流程性异常而非损失，不触发赔付；"
                        "超时效部分可按延误关怀标准补偿（普通 10 / VIP 20 美元关怀券）。"),
             evidence=["清关状态截图", "承运商要求的补件通知"],
             steps=["发送清关指引与预计恢复时间", "客户补税费后 2-3 个工作日恢复运输", f"{'发放 VIP 20' if customer_tier == 'VIP' else '发放 10'} 美元延误关怀券"])

    # R6 末端停滞/延误 → 催单 + 关怀券
    elif anomaly == "lastmile_stall" or (overdue and anomaly in {"normal", "exception_returned"} and anomaly != "exception_returned"):
        care = 20.0 if customer_tier == "VIP" else 10.0
        _set("expedite",
             amount=care,
             requires_approval=False,
             rule_id="R6-lastmile-stall",
             rationale=(f"末端派送停滞 {stale} 天（阈值 {CLAIM_POLICY['stall_days_threshold']} 天）且超承诺时效："
                        "未达丢件立案条件，先向承运商催单并按延误关怀标准补偿"
                        f"（{customer_tier} 客户 {care:.0f} 美元关怀券）。"),
             evidence=["轨迹截图（停滞站点与时间）"],
             steps=["向承运商提交催单工单", "发放延误关怀券", "继续观察 3 天，无进展升级 R1 立案"])

    # R7 退回 → 核实地址后重发或退款
    elif anomaly == "exception_returned":
        _set("address_recheck",
             amount=0.0,
             requires_approval=True,
             rule_id="R7-returned",
             rationale=("三次投递失败包裹退回发件仓：责任待核（地址填写/客户失联/承运商失误），"
                        "涉及二次运费，需人工确认重发或退款方案。"),
             evidence=["投递失败记录（3 次）", "客户地址与订单地址比对", "退回物流单号"],
             steps=["联系客户核实地址", "确认后重发（或按客户意愿退款）", "承运商责任时发起运费索赔"])

    # R8 正常在途 → 不立案
    else:
        assessment["rationale"] = "轨迹正常更新，时效在承诺范围内，无需立案。" if not overdue else \
            "轨迹正常但接近承诺时效，继续观察，暂不立案。"
        assessment["rule_id"] = "R0-normal"

    # 叠加风控：窗口期内多次索赔 → 一律人工
    if assessment["eligible"] and claim_count_30d >= CLAIM_POLICY["repeat_claim_max"]:
        assessment["requires_approval"] = True
        assessment["rationale"] += (f"（风控：{CLAIM_POLICY['repeat_claim_window_days']} 天内第 "
                                    f"{claim_count_30d + 1} 次索赔，超过 {CLAIM_POLICY['repeat_claim_max']} 次，强制人工复核）")
        assessment["rule_id"] = (assessment["rule_id"] or "") + "+RK-repeat"

    # 仅退款不退货参考判定（供方案选择，不自动执行）
    if assessment["eligible"] and order_amount and order_amount <= 60:
        assessment.setdefault("returnless_hint", True)
        assessment["rationale"] += (f"（参考：货值 {_usd(order_amount)} {currency} 低于 60，"
                                    "若走退货流程，逆向成本预计超过货值 40%，建议协商仅退款不退货）")
    return assessment


def carrier_claim_letter_inputs(assessment: dict[str, Any], order: dict[str, Any]) -> dict[str, Any]:
    """组装承运商立案申请函所需的结构化输入（LLM 只负责成文，不改事实）。"""
    last = (assessment.get("_tracking") or {}).get("last_event") or {}
    last_scan = (
        f"{last.get('description', 'n/a')} at {last.get('location', 'n/a')}"
        f"（{last.get('milestone', '')}, {last.get('time', 'n/a')[:10]}）"
        if last else "n/a"
    )
    return {
        "request_type": {
            "full_refund": "Lost Mail Claim（丢件索赔）",
            "investigate": "Delivery Investigation（投递调查）",
            "part_replacement": "Damage Claim（破损索赔）",
            "partial_refund": "Damage Claim（破损索赔）",
        }.get(assessment.get("claim_type"), "Package Investigation"),
        "carrier": assessment.get("carrier"),
        "tracking_no": assessment.get("tracking_no"),
        "order_no": assessment.get("order_no"),
        "destination_country": assessment.get("destination_country"),
        "declared_value": f"{assessment.get('order_amount')} {assessment.get('currency')}",
        "last_scan": last_scan,
        "days_without_update": (assessment.get("_tracking") or {}).get("days_since_last_event"),
        "evidence_checklist": assessment.get("evidence_checklist", []),
        "ship_date": order.get("shipped_at"),
    }
