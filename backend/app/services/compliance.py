"""亚马逊买家消息（Buyer-Seller Messaging）合规哨兵：确定性检查，规则可解释。

规则来源（亚马逊卖家平台政策）：
1. 主动联系窗口：订单完成后 30 天内；
2. 必须包含完整 17 位亚马逊订单号；
3. 不得包含营销/促销链接或引导站外交易；
4. 应使用买家首选语言（本检查器至少校验中英混杂话术风险）。
"""

from __future__ import annotations

import re

AMAZON_ORDER_RE = re.compile(r"\b\d{3}-\d{7}-\d{7}\b|\b\d{17}\b")
LINK_RE = re.compile(r"https?://|www\.|\.(com|net|shop|store)\b", re.I)
MARKETING_RE = re.compile(r"优惠|促销|折扣码|coupon|discount code|sale|free gift|五折|满减", re.I)
OFFSITE_RE = re.compile(r"加微信|加WhatsApp|联系我们.{0,8}(电话|邮箱)|contact us (at|via).{0,20}(email|phone|whatsapp)", re.I)


def check_amazon_message(message: str, *, order_age_days: int | None = None, customer_language: str | None = None) -> dict:
    """纯文本+参数的确定性检查，返回逐项判定，供界面展示与人复核。"""
    text = message or ""
    checks: list[dict] = []

    has_order = bool(AMAZON_ORDER_RE.search(text))
    checks.append({"key": "order_number", "label": "包含完整17位亚马逊订单号", "passed": has_order,
                   "detail": "3-7-7 分段或连续 17 位数字" if has_order else "未检出订单号：站内信必须包含完整订单号"})

    if order_age_days is not None:
        window_ok = order_age_days <= 30
        checks.append({"key": "contact_window", "label": "在订单完成后30天联系窗口内", "passed": window_ok,
                       "detail": f"订单完成 {order_age_days} 天" + ("" if window_ok else "，已超出 30 天窗口，不得主动发送")})

    bad_link = bool(LINK_RE.search(text))
    marketing = bool(MARKETING_RE.search(text))
    checks.append({"key": "no_marketing", "label": "无营销链接或促销内容", "passed": not (bad_link or marketing),
                   "detail": ("检出链接/营销词：" + ", ".join(m.group(0) for m in (LINK_RE.search(text), MARKETING_RE.search(text)) if m)) if (bad_link or marketing) else "未检出营销链接或促销用语"})

    offsite = bool(OFFSITE_RE.search(text))
    checks.append({"key": "no_offsite", "label": "未引导站外沟通", "passed": not offsite,
                   "detail": "检出引导站外联系方式的话术" if offsite else "未检出站外引导"})

    if customer_language in {"zh", "en"}:
        reply_letters = [ch for ch in text if ch.isalpha()]
        latin_ratio = sum(1 for ch in reply_letters if ord(ch) < 0x2E80) / len(reply_letters) if reply_letters else 0
        lang_of_reply = "en" if latin_ratio > 0.6 else "zh"
        lang_ok = lang_of_reply == customer_language
        checks.append({"key": "language_match", "label": "回复语言与买家首选语言一致", "passed": lang_ok,
                       "detail": f"回复语言判定为{'英语' if lang_of_reply == 'en' else '中文'}，买家首选为{'英语' if customer_language == 'en' else '中文'}"})

    compliant = all(c["passed"] for c in checks)
    return {
        "compliant": compliant,
        "verdict": "✅ 合规可发送" if compliant else "⛔ 存在违规项，发送前必须修正",
        "checks": checks,
        "violations": [c["label"] for c in checks if not c["passed"]],
    }
