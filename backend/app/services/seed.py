from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Approval, KnowledgeDocument, Ticket
from app.services.embeddings import EmbeddingService


RISK_POLICY_CONTENT = (
    "退款、退货及其他资金写操作均需转人工处理，不设自动退款金额豁免。"
    "物流运输天数超过订单预计送达天数或用户明确要求人工时，转交人工客服并保留上下文与路由记录。"
    "不因对话轮数增加而自动转人工；安全风险、依据不足及流程异常仍按原规则处理。"
)


KNOWLEDGE_BASE = [
    {
        "title": "30天退货与退款政策（跨境）",
        "source": "policy://after-sales/7-day-return",
        "category": "refund",
        "content": "海外仓直发订单签收后30天内，商品完好、未组装使用且包装配件齐全可申请退货退款；质量问题不受30天限制。跨境退货需先获取客服发放的退货授权（RA号）与退货面单，未经授权寄回的包裹不予受理。退款原路返回，信用卡渠道通常3至5个工作日到账。",
    },
    {
        "title": "退款审批与风控规范",
        "source": "policy://risk/refund-approval",
        "category": "refund",
        "content": RISK_POLICY_CONTENT,
    },
    {
        "title": "物流延误关怀补偿标准",
        "source": "policy://logistics/delay-care",
        "category": "logistics",
        "content": "包裹超过承诺送达时效时，普通客户可发放10美元关怀券，VIP客户可发放20美元关怀券；超时72小时以上可升级物流专员并向承运商发起查询。延误关怀不替代后续的丢件立案或破损赔付，两笔补偿不可叠加。",
    },
    {
        "title": "重复扣款处理流程",
        "source": "sop://payment/duplicate-charge",
        "category": "payment",
        "content": "先核验支付流水和订单数量，跨境支付需同时核对币种与汇率扣款金额。确认重复扣款后，重复部分应原路退回。任何资金操作都要写入审计记录，异常流水转交支付专员。",
    },
    {
        "title": "多语言客服沟通语气指南",
        "source": "guide://service/tone",
        "category": "general",
        "content": "回复应先表达理解，再说明已完成的核验，最后给出明确动作和预计时间。避免推诿和绝对承诺；对愤怒用户提供清晰升级路径。英语、德语客户使用其母语回复，避免中式直译；时差较大的市场应在首封信说明当地工作时间的响应节奏。",
    },
    {
        "title": "退款到账时效与异常排查",
        "source": "sop://refund/arrival-troubleshooting",
        "category": "refund",
        "content": "退款审核通过后，原路退回至支付卡组织通常需要3至5个工作日，跨境卡组织与汇率结算最长可达10个工作日。超过预计时效时，应先核对退款流水号、支付渠道和发卡行处理状态；退款失败或原支付账户异常时转交支付专员处理，不得要求客户提供完整银行卡号。",
    },
    {
        "title": "质量问题退换货规范",
        "source": "policy://after-sales/quality-return",
        "category": "refund",
        "content": "家具存在破损、板材开裂、五金缺失或与描述明显不符时，客户可申请补发配件、换货、部分退款或退货。客服应记录问题描述和必要凭证，审核通过后由公司承担跨境运费或采用仅退款方案。涉及结构安全、批量故障或高价值订单（超过300美元）时必须升级售后专员。",
    },
    {
        "title": "特殊商品售后限制",
        "source": "policy://after-sales/special-goods",
        "category": "refund",
        "content": "定制尺寸家具、已通电使用的灯具、清仓特价品及影响二次销售的组装商品通常不适用无理由退货。若商品本身存在质量问题，仍应按质量售后流程处理。拒绝申请时必须说明具体商品类型和适用条款，并提供替代补偿方案。",
    },
    {
        "title": "包裹丢失与破损赔付流程",
        "source": "sop://logistics/lost-damaged-package",
        "category": "logistics",
        "content": "物流超过7天无轨迹、承运商确认丢件或客户收到明显破损包裹时，应创建物流核查单并对照赔付标准表判定。核实后可选择补发或退款；高价值商品（超过300美元）、签收争议及多次索赔账户需要人工复核。补偿结果与物流凭证必须写入工单审计记录。",
    },
    {
        "title": "收货地址修改与物流拦截",
        "source": "sop://logistics/address-intercept",
        "category": "logistics",
        "content": "订单未从海外仓出库时可核验身份后修改收货地址；已出库订单只能尝试联系承运商（USPS/FedEx/UPS/DHL）拦截或改派，不得承诺一定成功。涉及跨国改址、大件LTL订单或收件人信息整体变更时，应取消原单并建议客户重新下单。",
    },
    {
        "title": "签收争议核验标准",
        "source": "policy://logistics/delivery-dispute",
        "category": "logistics",
        "content": "客户反馈显示签收但未收到时，应核对签收时间、签收方式（放至前门/代收点/邻居签收）、承运商配送照片及GPS投递记录，并在2小时内通过承运商渠道发起投递调查（Delivery Investigation）。未经核验不得直接认定客户或承运商责任；调查期间应先安抚客户并同步订单状态。",
    },
    {
        "title": "支付失败与冻结款处理",
        "source": "sop://payment/failed-frozen",
        "category": "payment",
        "content": "支付失败但账户显示扣款时，先区分实际入账与发卡行预授权冻结。未生成支付流水的冻结款通常会在1至7个工作日自动释放；存在成功流水但订单未创建时，转交支付专员对账。客服不得要求客户重复支付以验证问题。",
    },
    {
        "title": "电子发票开具与红冲规范",
        "source": "policy://payment/invoice",
        "category": "payment",
        "content": "订单完成后可按实际支付金额与币种申请电子发票或收据。抬头、税号等信息应由客户确认；发票已开具后需要修改时，先完成原发票红冲再重新开具。退款订单仅对未退款的实际支付金额保留开票资格。",
    },
    {
        "title": "组合支付退款拆分规则",
        "source": "policy://payment/mixed-refund",
        "category": "payment",
        "content": "订单使用礼品卡、优惠券与信用卡组合支付时，退款按原支付构成分别退回。信用卡部分原路返还，礼品卡余额退回账户，优惠券是否返还取决于活动条款。跨境退款涉及汇率时按支付日汇率结算，客服应分别说明各部分金额与预计到账时间。",
    },
    {
        "title": "账号登录与密码重置流程",
        "source": "sop://account/login-reset",
        "category": "account",
        "content": "登录失败时依次检查账号状态、验证码时效、设备时间和客户端版本。密码重置必须通过已绑定邮箱完成；无法使用原验证方式时进入人工身份核验，不得通过客服直接查询、修改或告知用户密码。",
    },
    {
        "title": "账号安全与身份核验规范",
        "source": "policy://account/security-verification",
        "category": "account",
        "content": "修改绑定邮箱、关闭二次验证、查询敏感交易或处理疑似盗号时，必须完成增强身份核验。客服仅收集完成核验所必需的信息，不得索取密码、短信验证码、支付密码或完整证件号码。疑似盗号账户应立即限制高风险操作并升级安全团队。",
    },
    {
        "title": "客户等级与权益补发规则",
        "source": "policy://account/membership-benefits",
        "category": "account",
        "content": "客户等级依据年度消费额自动计算（标准/银卡/金卡/VIP），退款可能导致等级回退。权益未到账时应核验领取条件、有效期和使用记录；确认系统异常后可补发同等权益。人工调整等级或补发高价值权益需要主管审批。VIP客诉优先响应并优先采用补发而非退款挽留。",
    },
    {
        "title": "家具缺件与错发处理流程",
        "source": "sop://product/missing-wrong-item",
        "category": "product",
        "content": "安装时发现五金包、层板、说明书缺失或型号错发时，应核对订单明细、出库记录和客户提供的照片。确认后优先从海外仓补发配件包（成本约5-15美元），而非整件退换（跨境逆向运费常超过80美元）；客户不愿等待时可按缺失部分比例退款。高价值或连续异常订单进入人工复核。",
    },
    {
        "title": "家具质量问题证据采集指南",
        "source": "guide://product/quality-evidence",
        "category": "product",
        "content": "处理面板破损、五金故障或规格不符时，只收集判断责任与解决问题所需的最少材料：包裹外箱照片、问题部位特写、商品标签码。不得反复要求客户提交相同材料；明显可判断的问题应先给方案（补发配件/部分退款），再由内部完成承运商与工厂责任追溯。",
    },
    {
        "title": "客服工单 SLA 与升级机制（跨境时区版）",
        "source": "policy://service/sla-escalation",
        "category": "general",
        "content": "紧急、高、中、低优先级工单的首次响应目标分别为2、4、8和24小时（覆盖美东/欧洲时差）。涉及资金安全、人身安全、舆情风险、差评威胁或同一问题重复联系三次以上时立即升级。升级后原处理人仍需跟踪结果，不得以已转交为由中断沟通。",
    },
    {
        "title": "用户隐私与敏感信息处理规范",
        "source": "policy://service/privacy",
        "category": "general",
        "content": "客服仅可在解决当前问题所必需的范围内访问和记录用户信息。密码、短信验证码、支付密码、完整银行卡号等信息禁止索取和保存。工单中出现敏感信息时应脱敏展示，并限制无关人员访问与导出。欧美客户数据还需遵循 GDPR 删除与导出请求流程。",
    },
    # ---- 跨境业务专属 SOP（新增） ----
    {
        "title": "关税与清关政策说明（欧美线路）",
        "source": "policy://logistics/customs-duty",
        "category": "logistics",
        "content": "关税 customs duty 清关 customs clearance：美英线路灯具与家具订单通常由公司预缴关税（DDP, duty paid），客户无需另行支付 import tax；德国及欧盟线路订单可能产生进口增值税（import VAT / Einfuhrumsatzsteuer），承运商（DHL等）会提前邮件或短信通知收件人代缴。客户问“Do I need to pay customs duty / import tax for my order?”时：英美订单答复已预缴无需支付，欧盟订单说明可能产生 VAT 及代缴流程。收到海关或承运商缴税通知时请勿忽略，配合提交后通常 2-3 个工作日恢复派送（parcel released from customs）。对关税金额有异议可联系人工客服核对申报价值。",
    },
    {
        "title": "17TRACK 轨迹查询与解读 SOP",
        "source": "guide://logistics/tracking-interpretation",
        "category": "logistics",
        "content": "客户咨询物流状态时，先以订单号关联运单号，查询17TRACK聚合轨迹，再按承运商官网核对末端事件。解读话术：用里程碑节点（揽收/干线/清关/到达/派送/签收）向客户解释当前位置，停滞类事件（清关查验、地址核验、站点积压）需说明常见原因与预计恢复时间，不得承诺精确到小时的送达时间。",
    },
    {
        "title": "承运商索赔立案材料清单",
        "source": "sop://logistics/carrier-claim-kit",
        "category": "logistics",
        "content": "向承运商立案索赔需准备：订单号与运单号、买卖双方信息、发货日期与服务类型、完整轨迹截图（含最后扫描时间与地点）、商品描述与货值凭证（商业发票）、破损照片（外箱六面+内件）、海关文件。索赔由运费支付方（公司）发起，需记录案件编号、提交日期与承运商回复期限，到期未回复自动跟催。常见拒赔原因：证据不足、超时效、存在签收扫描未先做投递调查。",
    },
    {
        "title": "仅退款不退货判定规则",
        "source": "policy://logistics/returnless-refund",
        "category": "refund",
        "content": "当逆向运费+仓储处理成本超过商品货值的40%，或商品为低货值小件（灯具、五金配件）时，优先协商仅退款不退货（客户留存商品）。判定需结合产品利润率：负利润或近零利润订单必须人工审批。仅退款方案须在工单中记录判定依据（货值、运费报价、利润率），禁止对同一客户短期内反复使用。",
    },
    {
        "title": "亚马逊站内信合规规范",
        "source": "sop://compliance/amazon-messaging",
        "category": "general",
        "content": "通过亚马逊买家与卖家消息服务沟通时：必须包含完整17位亚马逊订单号；只能在订单完成后30天内主动联系买家；必须使用买家首选语言；不得发送营销链接、促销信息或引导至站外交易。自动回复上线前必须校验以上合规项，违规会导致卖家账号绩效受损。",
    },
]


def seed_database(session: Session) -> None:
    """Initialize shared knowledge only; never insert example business records."""
    embeddings = EmbeddingService()
    existing_sources = set(session.scalars(select(KnowledgeDocument.source)).all())
    for item in KNOWLEDGE_BASE:
        if item["source"] not in existing_sources:
            session.add(
                KnowledgeDocument(
                    **item,
                    embedding=embeddings.legacy_embed(f"{item['title']}\n{item['content']}"),
                )
            )
    # Upgrade only the original seeded rule; leave manually edited documents alone.
    rule = session.scalar(select(KnowledgeDocument).where(KnowledgeDocument.source == "policy://risk/refund-approval"))
    previous_seed_versions = {
        "单笔退款金额不高于100元且无风险标记可自动执行。超过100元、命中近期退款风险或订单信息不一致时，必须进入人工审批并记录审批人。",
        "退款、退货及其他资金写操作均需转人工处理，不设自动退款金额豁免。物流运输天数超过订单预计送达天数、同一会话超过五轮仍未解决或用户明确要求人工时，转交人工客服并保留上下文与路由记录。",
    }
    rule_upgraded = bool(rule and rule.content in previous_seed_versions)
    if rule_upgraded:
        rule.content = RISK_POLICY_CONTENT
        rule.embedding = embeddings.legacy_embed(f"{rule.title}\n{RISK_POLICY_CONTENT}")

    session.commit()
    if rule_upgraded:
        from app.services.retrieval import invalidate_retrieval_cache
        invalidate_retrieval_cache()


def normalize_legacy_ticket_statuses(session: Session) -> None:
    """Repair tickets that older workflow versions resolved before customer confirmation."""
    legacy_resolved = list(
        session.scalars(select(Ticket).where(Ticket.status == "resolved")).all()
    )
    changed = False

    for ticket in legacy_resolved:
        assessment = dict(ticket.assessment or {})
        confirmation = assessment.get("customer_confirmation") or {}
        if confirmation.get("resolved") is True:
            continue

        approval = session.scalar(select(Approval).where(Approval.ticket_id == ticket.id))
        conversation = assessment.get("conversation") or []
        last_role = conversation[-1].get("role") if conversation else None

        if approval and approval.state == "pending":
            ticket.status = "pending_approval"
        elif last_role == "support" or assessment.get("sent_response"):
            ticket.status = "awaiting_customer"
        elif assessment.get("confidence_breakdown") or ticket.category or ticket.draft_response:
            ticket.status = "in_progress"
        else:
            ticket.status = "new"
        changed = True

    if changed:
        session.commit()
