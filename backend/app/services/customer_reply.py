"""Customer-facing language, separate from citations and internal audit explanations."""

import re


CUSTOMER_REPLY_INSTRUCTION = (
    "客户话术：draft_response直接面向顾客，以本店客服身份说明答案和下一步。"
    "不要使用‘商家给的说明’‘商家知识库中写到’‘根据检索文档’等第三方或内部视角，"
    "不要向顾客展示知识库、RAG、检索阈值、质检或生成过程；来源和判断依据保留在citations/rationale等后台字段。"
    "已确认的优惠直接说明领取条件、金额和限制，不能删减条件或自行添加优惠。"
    "信息不足时自然说明具体哪项暂时无法确认，必要时追问，不说‘资料中未写明，我不会自行猜测’。"
    "普通咨询不要附加‘本轮未执行退款/发券’等无关操作清单，也不承诺之后必定查到、通知或执行。"
    "不因调整措辞隐瞒交易性质：成功的非真实资金操作仍须明确不处理真实资金，不代表真实到账。"
)

_INTERNAL_WORDING = re.compile(
    r"知识库|检索(?:文档|结果|阈值)|可靠性阈值|\bRAG\b|"
    r"(?:商家|商户)(?:给|提供|公布|发布)的?(?:优惠|促销|商品|活动)?(?:说明|资料|信息|规则)|"
    r"(?:根据|依据|以上为?)(?:商家|商户)(?:的)?(?:说明|资料)|"
    r"资料中未写明|不会自行猜测|"
    r"(?:本轮|当前)(?:尚未|未|没有)执行",
    re.IGNORECASE,
)


def uses_customer_language(reply: str) -> bool:
    """Check generated prose only; provenance remains available in backend fields."""
    return _INTERNAL_WORDING.search(reply) is None


def direct_faq_reply(answer: str) -> str:
    """Keep the canonical answer (including conditions) without exposing its storage."""
    answer = answer.strip()
    return answer if re.match(r"^(?:您好|你好|亲)[，,！!。\s]", answer) else f"您好，{answer}"


def human_handoff_reply(reasons=(), language: str = "zh") -> str:
    """Explain the customer-relevant reason, never dump internal policy flags."""
    reason_text = "；".join(reasons)
    if language == "en":
        if "退款或资金" in reason_text:
            explanation = "refunds and money operations need to be verified by a human agent"
        elif "重复扣款" in reason_text:
            explanation = "this charge needs to be checked by a human agent"
        elif "运输天数" in reason_text:
            explanation = "your parcel has exceeded the promised delivery window, so a human agent will take it from here"
        elif "发券" in reason_text:
            explanation = "issuing a voucher needs to be verified by a human agent"
        else:
            explanation = "this needs a human agent to assist further"
        return (f"Hello, {explanation}. We've transferred your case — you can keep adding details here, "
                "no need to submit again.")
    if "退款或资金" in reason_text:
        explanation = "退款等资金操作需要由人工客服核验后处理"
    elif "重复扣款" in reason_text:
        explanation = "这笔扣款需要由人工客服进一步核对"
    elif "运输天数" in reason_text:
        explanation = "包裹运输已超过预计时效，需要人工客服进一步协助"
    elif "发券" in reason_text:
        explanation = "发放优惠券需要由人工客服核验后处理"
    else:
        explanation = "这个问题需要人工客服进一步协助"
    return f"您好，{explanation}，已为您转接。您可以继续在这里补充情况，无需重复提交。"


def refund_handoff_reply(ticket: dict, context: dict, reasons=(), language: str = "zh") -> str:
    """资金类诉求转人工时的初步响应：先给客户"已核实的状态 + 政策选项 + 挽留"，
    再说明方案将由人工确认后执行——不让客户干等一句"等待人工"。

    安全边界：只描述政策与选项，不承诺退款金额或执行结果。
    """
    name = ticket.get("customer_name") or "您好"
    order_no = context.get("order_id") or ticket.get("order_id")
    product = context.get("product_name") or ""
    status = context.get("order_status_label") or ""
    tier = (context.get("customer_level") or ticket.get("customer_tier") or "standard")
    status_value = context.get("order_status") or ""
    delivered = status_value in {"delivered", "signed"}
    vip_line = "作为 VIP 客户，您的申请会进入优先处理队列。" if tier == "VIP" else ""

    if not order_no:
        # 客户未指定订单：先要单号再核实，不展示"订单 None"
        if language == "en":
            return ("Hello, I've received your return/refund request. To prioritize your case, please reply with "
                    "the order number (find it under 'My Orders'); it has been transferred to our human team with "
                    "your full message. " + vip_line)
        return ("您好，已收到您的退货/退款申请。为优先处理，请回复订单编号（可在“我的订单”页查看）；"
                "申请已连同您的情况转入人工队列，收到单号后我们会立即为您核实并准备方案。" + vip_line)

    if language == "en":
        head = f"Hello {name}, I've checked order {order_no}" + (f" ({product}, {status})" if product or status else "") + ". "
        if delivered:
            body = ("According to our return policy, undamaged items can be returned within 30 days of delivery "
                    "as long as they are unused and in original condition. Our human agent will issue a Return "
                    "Authorization (RA number) and a prepaid return label first; the refund goes back to your "
                    "original payment method (3-5 business days after the warehouse receives the item). ")
        else:
            body = ("Your parcel hasn't been delivered yet, so you can choose: (1) wait for delivery and inspect "
                    "it before deciding, or (2) request a return-and-refund now — we will first try to intercept "
                    "or redirect the parcel with the carrier, and process the refund once interception or return "
                    "is confirmed. ")
        tail = ("Since refunds are money operations, the final plan needs human verification — your case has been "
                "transferred with full context. " + vip_line +
                "Feel free to add your reason for return so we can prepare the solution in advance.")
        return head + body + tail

    head = f"您好，{name}。已为您核实订单 {order_no}" + (f"（{product}，{status}）" if product or status else "") + "。"
    if delivered:
        body = ("按退货政策：签收后 30 天内、商品完好未安装使用可申请退货。人工客服会先为您发放退货授权（RA 号）"
                "与退货面单，海外仓验收商品后退款原路返回（信用卡渠道通常 3-5 个工作日到账）。")
    else:
        body = ("包裹尚未妥投，您可以二选一：① 等包裹送达后签收验货再决定；② 现在申请退货退款——"
                "我们会优先尝试联系承运商拦截/退回包裹，拦截或退回确认后为您办理退款。")
    tail = ("退款属于资金操作，最终方案需人工客服核验后执行，您的工单已带着全部核实信息转入人工队列。" + vip_line +
            "您可以补充退货原因（如质量问题/不想要了），我们会提前为您准备好方案。")
    return head + body + tail
