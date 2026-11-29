"""跨境物流轨迹模拟库：以 17TRACK 风格的事件流支撑物流咨询与索赔判定。

设计要点：
- 剧本时间戳不写死日期，而是以订单 shipped_at 为锚的"天数偏移"，
  现场演示时轨迹永远新鲜（无论何时启动，"已停滞 9 天"都是相对当前的真实值）。
- 每个剧本带异常判定结论（anomaly），供场景二话术解读与场景一规则引擎复用。
- 数据仅用于演示，接口形态对齐 17TRACK 官方 API 的 milestone/status 字段。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any


# ---------------------------------------------------------------------------
# 轨迹事件与剧本
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TrackingEvent:
    day_offset: float          # 相对 shipped_at 的天数偏移
    status: str                # 17TRACK 风格状态码
    milestone: str             # 承运商里程碑
    description: str           # 中文描述（面向客服/客户话术）
    location: str              # 事件发生地

    def at(self, shipped_at: datetime) -> datetime:
        base = shipped_at if shipped_at.tzinfo else shipped_at.replace(tzinfo=timezone.utc)
        return base + timedelta(days=self.day_offset)

    def as_dict(self, shipped_at: datetime | None = None) -> dict[str, Any]:
        happened = self.at(shipped_at) if shipped_at else None
        return {
            "day_offset": self.day_offset,
            "time": happened.isoformat() if happened else None,
            "status": self.status,
            "milestone": self.milestone,
            "description": self.description,
            "location": self.location,
        }


@dataclass(frozen=True)
class TrackingScript:
    key: str                          # 剧本标识（异常类型）
    carrier: str                      # 承运商
    service: str                      # 服务类型
    destination_country: str          # 目的国（ISO 2 位）
    transit_days: int                 # 建议模拟运输天数（配合 ERP 发货记录）
    expected_delivery_days: int       # 承诺时效
    anomaly: str                      # 异常结论：normal / customs_hold / ...
    anomaly_summary: str              # 异常判定依据（供规则引擎与界面展示）
    events: tuple[TrackingEvent, ...] = field(default_factory=tuple)


def _ev(day: float, status: str, milestone: str, description: str, location: str) -> TrackingEvent:
    return TrackingEvent(day, status, milestone, description, location)


# 8 个演示剧本：覆盖跨境售后的主要异常形态
TRACKING_SCRIPTS: dict[str, TrackingScript] = {
    # 1. 正常在途（海外仓已发货，末端派送中）
    "normal_transit": TrackingScript(
        key="normal_transit", carrier="UPS", service="Ground",
        destination_country="US", transit_days=6, expected_delivery_days=8,
        anomaly="normal", anomaly_summary="轨迹连续更新，时效在承诺范围内，无异常。",
        events=(
            _ev(0.0, "INFO_RECEIVED", "Info Received", "卖家已交接承运商，包裹信息已录入", "US - Columbus, OH"),
            _ev(0.3, "IN_TRANSIT", "In Transit", "包裹已到达承运商转运中心", "US - Columbus, OH"),
            _ev(2.1, "IN_TRANSIT", "In Transit", "包裹已离开枢纽，发往目的城市", "US - Chicago, IL"),
            _ev(4.6, "ARRIVED", "Arrived at Local Facility", "包裹已到达目的地派送站点", "US - Dayton, OH"),
            _ev(5.2, "OUT_FOR_DELIVERY", "Out for Delivery", "包裹已交由末端派送", "US - Dayton, OH"),
        ),
    ),
    # 2. 清关扣留（欧洲线路高发）
    "customs_hold": TrackingScript(
        key="customs_hold", carrier="DHL", service="Parcel International",
        destination_country="DE", transit_days=12, expected_delivery_days=10,
        anomaly="customs_hold",
        anomaly_summary="包裹在目的国清关环节滞留超过 5 天，疑似等待缴税或单证补充，超出承诺时效。",
        events=(
            _ev(0.0, "INFO_RECEIVED", "Info Received", "卖家已交接承运商，包裹信息已录入", "CN - Shenzhen"),
            _ev(0.8, "IN_TRANSIT", "In Transit", "包裹已启运离港", "CN - Shenzhen"),
            _ev(3.2, "IN_TRANSIT", "In Transit", "包裹到达欧洲转运枢纽", "DE - Leipzig"),
            _ev(4.5, "CUSTOMS", "Customs Clearance", "包裹进入海关查验，等待清关", "DE - Leipzig"),
            _ev(10.9, "EXCEPTION", "Customs Hold", "清关滞留：待收件人配合补充税费或单证", "DE - Leipzig"),
        ),
    ),
    # 3. 末端派送停滞（"派送中"卡住不动）
    "lastmile_stall": TrackingScript(
        key="lastmile_stall", carrier="USPS", service="Priority Mail",
        destination_country="US", transit_days=11, expected_delivery_days=9,
        anomaly="lastmile_stall",
        anomaly_summary="包裹到达末端站点后 5 天无新轨迹，超出承诺时效 2 天以上，疑似站点积压或丢扫。",
        events=(
            _ev(0.0, "INFO_RECEIVED", "Info Received", "卖家已交接承运商，包裹信息已录入", "US - Los Angeles, CA"),
            _ev(1.4, "IN_TRANSIT", "In Transit", "包裹在区域转运中心分拣中", "US - Phoenix, AZ"),
            _ev(5.0, "ARRIVED", "Arrived at Local Facility", "包裹已到达目的地派送站点", "US - Austin, TX"),
            _ev(5.9, "OUT_FOR_DELIVERY", "Out for Delivery", "包裹已交由末端派送", "US - Austin, TX"),
            _ev(6.8, "EXCEPTION", "Delivery Delay", "当日派送未成功，原因：收件地址无法确认", "US - Austin, TX"),
        ),
    ),
    # 4. 妥投未收到（显示签收但客户否认收到——跨境最典型纠纷）
    "delivered_not_received": TrackingScript(
        key="delivered_not_received", carrier="FedEx", service="Home Delivery",
        destination_country="US", transit_days=7, expected_delivery_days=8,
        anomaly="delivered_not_received",
        anomaly_summary="承运商轨迹显示已签收（放至前门），但客户反馈未收到；需先发起承运商投递调查，不得直接认定责任。",
        events=(
            _ev(0.0, "INFO_RECEIVED", "Info Received", "卖家已交接承运商，包裹信息已录入", "US - Newark, NJ"),
            _ev(2.3, "IN_TRANSIT", "In Transit", "包裹已离开发货仓", "US - Newark, NJ"),
            _ev(5.1, "OUT_FOR_DELIVERY", "Out for Delivery", "包裹已交由末端派送", "US - Portland, OR"),
            _ev(5.9, "DELIVERED", "Delivered", "已签收：放置于前门（无人在场）", "US - Portland, OR"),
        ),
    ),
    # 5. 长时间无轨迹（丢件嫌疑，超 7 天无更新）
    "no_update": TrackingScript(
        key="no_update", carrier="Royal Mail", service="Tracked 48",
        destination_country="GB", transit_days=15, expected_delivery_days=9,
        anomaly="no_update",
        anomaly_summary="离港后 7 天以上无任何轨迹更新，超出承诺时效 6 天，达到丢件立案条件。",
        events=(
            _ev(0.0, "INFO_RECEIVED", "Info Received", "卖家已交接承运商，包裹信息已录入", "GB - Lichfield"),
            _ev(0.9, "IN_TRANSIT", "In Transit", "包裹已到达分拣中心", "GB - Lichfield"),
            _ev(1.8, "IN_TRANSIT", "In Transit", "包裹已离港，运输中", "GB - Lichfield"),
        ),
    ),
    # 6. 破损签收（大件家具高发：外箱破损/面板开裂）
    "damaged_signed": TrackingScript(
        key="damaged_signed", carrier="FedEx", service="LTL Freight",
        destination_country="US", transit_days=8, expected_delivery_days=10,
        anomaly="damaged",
        anomaly_summary="客户当面签收大件时发现外箱破损与面板开裂，已拍照留证；按赔付标准可走破损索赔（补发配件或部分退款）。",
        events=(
            _ev(0.0, "INFO_RECEIVED", "Info Received", "卖家已交接承运商，包裹信息已录入", "US - Columbus, OH"),
            _ev(3.4, "IN_TRANSIT", "In Transit", "零担干线运输中", "US - Columbus, OH"),
            _ev(6.2, "OUT_FOR_DELIVERY", "Out for Delivery", "已预约送仓上门，等待客户收货", "US - Dayton, OH"),
            _ev(7.1, "DELIVERED", "Delivered", "已签收（客户备注：外箱破损，面板角裂）", "US - Dayton, OH"),
        ),
    ),
    # 7. 缺件反馈（家具缺五金/层板——补发配件场景）
    "missing_parts": TrackingScript(
        key="missing_parts", carrier="UPS", service="Ground",
        destination_country="US", transit_days=6, expected_delivery_days=8,
        anomaly="missing_parts",
        anomaly_summary="包裹正常妥投，客户安装时发现五金包缺失；按 SOP 优先补发配件包而非整件退换，节省逆向运费。",
        events=(
            _ev(0.0, "INFO_RECEIVED", "Info Received", "卖家已交接承运商，包裹信息已录入", "US - Columbus, OH"),
            _ev(2.0, "IN_TRANSIT", "In Transit", "包裹运输中", "US - Columbus, OH"),
            _ev(5.4, "OUT_FOR_DELIVERY", "Out for Delivery", "包裹已交由末端派送", "US - Dayton, OH"),
            _ev(6.0, "DELIVERED", "Delivered", "已签收（客户次日反馈：缺少五金配件包）", "US - Dayton, OH"),
        ),
    ),
    # 8. 派送失败退回（地址异常三次投递失败）
    "returned_to_sender": TrackingScript(
        key="returned_to_sender", carrier="USPS", service="Priority Mail",
        destination_country="US", transit_days=14, expected_delivery_days=9,
        anomaly="exception_returned",
        anomaly_summary="三次派送失败后包裹被退回发件仓；需核实地址后重新发出或按客户意愿退款，不得直接归责客户。",
        events=(
            _ev(0.0, "INFO_RECEIVED", "Info Received", "卖家已交接承运商，包裹信息已录入", "US - Los Angeles, CA"),
            _ev(2.2, "IN_TRANSIT", "In Transit", "包裹运输中", "US - Los Angeles, CA"),
            _ev(5.0, "OUT_FOR_DELIVERY", "Out for Delivery", "第 1 次投递失败：地址不完整", "US - Sacramento, CA"),
            _ev(6.1, "EXCEPTION", "Delivery Failed", "第 2 次投递失败：无法联系收件人", "US - Sacramento, CA"),
            _ev(8.3, "EXCEPTION", "Delivery Failed", "第 3 次投递失败，包裹将退回", "US - Sacramento, CA"),
            _ev(12.5, "RETURN", "Returning to Sender", "包裹已启运退回发件仓", "US - Sacramento, CA"),
        ),
    ),
}


# tracking_no 前缀 → 剧本 key 的映射规则：
# 演示单号形如 TB73001（T+剧本序号），便于现场口播与预置卡片。
SCRIPT_ORDER: list[str] = [
    "normal_transit", "customs_hold", "lastmile_stall", "delivered_not_received",
    "no_update", "damaged_signed", "missing_parts", "returned_to_sender",
]


def script_for_tracking(tracking_no: str) -> TrackingScript | None:
    """按演示单号规则解析剧本：TB73xyz 后三位映射剧本。

    001-008 依次对应 8 个剧本；009-016 循环复用同一批剧本（补量数据用新单号，
    避免多订单共用同一运单号造成轨迹混淆）。
    """
    digits = "".join(ch for ch in (tracking_no or "") if ch.isdigit())
    if len(digits) < 3:
        return None
    index = int(digits[-3:])
    total = len(SCRIPT_ORDER)
    if 1 <= index <= 2 * total:
        return TRACKING_SCRIPTS[SCRIPT_ORDER[(index - 1) % total]]
    return None


def build_tracking_view(
    tracking_no: str,
    *,
    shipped_at: datetime | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """生成 17TRACK 风格的轨迹查询结果（事件时间以 shipped_at 锚定）。"""
    script = script_for_tracking(tracking_no)
    if script is None:
        return None
    now = now or datetime.now(timezone.utc)
    events = [e.as_dict(shipped_at) for e in script.events]
    visible = [e for e in events if shipped_at is None or (e["time"] and e["time"] <= now.isoformat())]
    # 全部事件都已发生才暴露 anomaly；否则仍在滚动更新中
    fully_rolled = len(visible) == len(events)
    last = visible[-1] if visible else None
    stale_days = None
    if last and last["time"]:
        happened = datetime.fromisoformat(last["time"])
        stale_days = max(0, (now - happened).days)
    return {
        "tracking_no": tracking_no,
        "carrier": script.carrier,
        "service": script.service,
        "destination_country": script.destination_country,
        "milestone": last["milestone"] if last else "Info Received",
        "status": last["status"] if last else "INFO_RECEIVED",
        "last_event": last,
        "last_event_time": last["time"] if last else None,
        "days_since_last_event": stale_days,
        "expected_delivery_days": script.expected_delivery_days,
        "transit_days": script.transit_days,
        "anomaly": script.anomaly if fully_rolled else "normal",
        "anomaly_summary": script.anomaly_summary if fully_rolled else "轨迹仍在正常更新中。",
        "events": visible,
        "source": "17track-sandbox",
    }


__all__ = [
    "TRACKING_SCRIPTS",
    "SCRIPT_ORDER",
    "TrackingEvent",
    "TrackingScript",
    "build_tracking_view",
    "script_for_tracking",
]
