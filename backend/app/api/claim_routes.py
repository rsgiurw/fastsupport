"""索赔与巡检 API（商户后台）：判定、登记、审批、执行、承运商立案函、看板。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.models import ClaimTicket
from app.services.auth import authorize_request, current_actor, require_role
from app.services.claim_service import (
    compose_carrier_letter,
    submit_carrier_case,
    update_carrier_case,
    dashboard_stats,
    decide_claim,
    evaluate_order,
    execute_claim,
    patrol_orders,
    register_claim,
)
from app.services.claim_rules import CLAIM_POLICY

router = APIRouter(dependencies=[Depends(authorize_request)], tags=["claims"])


class EvaluateRequest(BaseModel):
    order_no: str = Field(min_length=2, max_length=30)
    customer_reported: str | None = Field(default=None, max_length=500, description="客户侧诉求原文（订单部线索可留空）")
    auto_register: bool = Field(default=False, description="判定符合条件时是否立即登记索赔单")
    ticket_id: str | None = Field(default=None, max_length=36, description="来源客服工单（审计与关联展示用）")


class PatrolRequest(BaseModel):
    limit: int = Field(default=50, ge=1, le=200)
    auto_register: bool = True


class DecisionRequest(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    note: str = Field(default="", max_length=500)


def _get_claim(claim_id: str, session: Session) -> ClaimTicket:
    claim = session.get(ClaimTicket, claim_id)
    if not claim:
        raise HTTPException(404, "索赔单不存在")
    return claim


@router.get("/claims")
def list_claims(status: str = "", session: Session = Depends(get_db)):
    require_role("admin")
    stmt = select(ClaimTicket).order_by(ClaimTicket.created_at.desc()).limit(200)
    if status:
        stmt = stmt.where(ClaimTicket.status == status)
    from app.services.claim_service import claim_view
    return [claim_view(c) for c in session.scalars(stmt).all()]


@router.get("/claims/policy")
def claim_policy():
    """赔付标准表（规则引擎的可视化口径，界面直接渲染）。"""
    require_role("admin")
    from app.services.claim_rules import CLAIM_TYPE_LABELS
    return {"policy": CLAIM_POLICY, "claim_type_labels": CLAIM_TYPE_LABELS}


@router.post("/claims/evaluate")
def evaluate(payload: EvaluateRequest, session: Session = Depends(get_db)):
    require_role("admin")
    assessment = evaluate_order(session, payload.order_no, customer_reported=payload.customer_reported)
    if assessment is None:
        raise HTTPException(404, "订单不存在")
    claim = None
    if payload.auto_register and assessment.get("eligible"):
        from app.services.claim_service import claim_view
        registered = register_claim(session, assessment, source="agent", ticket_id=payload.ticket_id)
        claim = claim_view(registered) if registered else None
    assessment.pop("_tracking", None)
    return {"assessment": assessment, "registered_claim": claim}


@router.post("/claims/patrol")
def patrol(payload: PatrolRequest, session: Session = Depends(get_db)):
    """主动巡检在途订单：规则判定 + 自动登记 + 主动预警邮件草稿。"""
    require_role("admin")
    return patrol_orders(session, limit=payload.limit, auto_register=payload.auto_register)


@router.post("/claims/{claim_id}/decision")
def decide(claim_id: str, payload: DecisionRequest, session: Session = Depends(get_db)):
    require_role("admin")
    claim = _get_claim(claim_id, session)
    reviewer = current_actor().username if get_settings().auth_enabled else "admin"
    try:
        claim = decide_claim(session, claim, payload.decision, reviewer, payload.note)
    except ValueError as error:
        raise HTTPException(409, str(error))
    from app.services.claim_service import claim_view
    return claim_view(claim)


@router.post("/claims/{claim_id}/execute")
def execute(claim_id: str, session: Session = Depends(get_db)):
    """执行已批准的索赔（资金类动作此前必须经过人工审批）。"""
    require_role("admin")
    claim = _get_claim(claim_id, session)
    if claim.requires_approval and claim.status == "registered":
        raise HTTPException(409, "该索赔需要人工审批后才能执行")
    try:
        claim = execute_claim(session, claim)
    except ValueError as error:
        raise HTTPException(409, str(error))
    from app.services.claim_service import claim_view
    return claim_view(claim)


class CarrierSubmitRequest(BaseModel):
    case_no: str = Field(min_length=2, max_length=60)
    channel: str = Field(min_length=2, max_length=40, description="提交渠道：17TRACK / 承运商官网 / 邮件")
    submitted_days_ago: int = Field(default=0, ge=0, le=90, description="演示参数：提交时间回拨 N 天（预置超期案件用）")


class CarrierUpdateRequest(BaseModel):
    carrier_status: str = Field(pattern="^(submitted|chasing|paid|rejected)$")
    recovered_amount: float | None = Field(default=None, ge=0, le=100_000)
    note: str = Field(default="", max_length=300)


@router.post("/claims/{claim_id}/carrier-submit")
def carrier_submit(claim_id: str, payload: CarrierSubmitRequest, session: Session = Depends(get_db)):
    """向承运商提交索赔后登记案件：案件编号/渠道/回复期限（+14 天）。"""
    require_role("admin")
    claim = _get_claim(claim_id, session)
    try:
        claim = submit_carrier_case(session, claim, payload.case_no, payload.channel,
                                    submitted_days_ago=payload.submitted_days_ago)
    except ValueError as error:
        raise HTTPException(409, str(error))
    from app.services.claim_service import claim_view
    return claim_view(claim)


@router.post("/claims/{claim_id}/carrier-update")
def carrier_update(claim_id: str, payload: CarrierUpdateRequest, session: Session = Depends(get_db)):
    """更新承运商案件结果：chasing/paid（含追回金额）/rejected。"""
    require_role("admin")
    claim = _get_claim(claim_id, session)
    try:
        claim = update_carrier_case(session, claim, payload.carrier_status,
                                    payload.recovered_amount, payload.note)
    except ValueError as error:
        raise HTTPException(409, str(error))
    from app.services.claim_service import claim_view
    return claim_view(claim)


@router.get("/claims/carrier-cases")
def carrier_cases(session: Session = Depends(get_db)):
    """承运商案件台账：全部已提交案件 + 期限倒计时 + 按承运商汇总。"""
    require_role("admin")
    from app.services.claim_service import carrier_cases_view
    return carrier_cases_view(session)


@router.post("/claims/{claim_id}/carrier-letter")
def carrier_letter(claim_id: str, session: Session = Depends(get_db)):
    """生成承运商立案申请函（LLM 依据规则判定的事实成文，结果缓存）。"""
    require_role("admin")
    claim = _get_claim(claim_id, session)
    letter = compose_carrier_letter(session, claim)
    return {"claim_no": claim.claim_no, "letter": letter}


class ComplianceRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    order_age_days: int | None = Field(default=None, ge=0, le=3650)
    customer_language: str | None = Field(default=None, pattern="^(zh|en)$")


@router.post("/claims/message-compliance")
def message_compliance(payload: ComplianceRequest):
    """亚马逊站内信合规哨兵（确定性规则检查，走 MCP 工具边界）。"""
    require_role("admin")
    from app.services.commerce import CommerceGateway
    from app.tools.contracts import ToolPermission

    import asyncio

    return asyncio.run(CommerceGateway().acall_tool(
        "check_message_compliance",
        {"message": payload.message, "order_age_days": payload.order_age_days,
         "customer_language": payload.customer_language},
        granted_permissions={ToolPermission.READ},
    ))


@router.get("/claims/dashboard")
def claims_dashboard(session: Session = Depends(get_db)):
    """复盘看板：索赔结构、价值量化（补发替代整退省运费等）。"""
    require_role("admin")
    return dashboard_stats(session)
