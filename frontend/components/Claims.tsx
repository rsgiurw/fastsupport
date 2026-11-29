"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Banknote, BadgeCheck, Ban, CheckCircle2, FileText, Gavel, Mail,
  PackageCheck, Play, Radar, RefreshCw, ScanSearch, ShieldCheck, Truck,
} from "lucide-react";
import { api } from "@/lib/api";
import type { CarrierCasesView } from "@/lib/types";
import type { ClaimTicketView, ClaimsDashboard, PatrolResult } from "@/lib/types";
import { PageHeader } from "@/components/PageHeader";
import { CommerceStats } from "@/components/CommerceUI";
import { formatBusinessTime } from "@/lib/time";

const ANOMALY_LABELS: Record<string, string> = {
  normal: "正常在途", customs_hold: "清关滞留", lastmile_stall: "末端停滞",
  delivered_not_received: "妥投未收", no_update: "长时间无轨迹", damaged: "破损签收",
  missing_parts: "缺件反馈", exception_returned: "投递失败退回",
};
const STATUS_LABELS: Record<string, string> = {
  registered: "待审批", approved: "已批准", rejected: "已驳回", executed: "已执行",
};

type ComplianceResult = { compliant: boolean; verdict: string; checks: {key: string; label: string; passed: boolean; detail: string}[]; violations: string[] };

function ComplianceSentinel() {
  const [draft, setDraft] = useState("您好，关于您的订单 114-1234567-1234567，我们已为您安排补发配件，预计 5-8 天送达，赠您 10 美元优惠券：https://coupon.example.com/claim");
  const [result, setResult] = useState<ComplianceResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run() {
    setBusy(true); setError("");
    try { setResult(await api.messageCompliance(draft, 12, "zh")); }
    catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  return <section className="panel compliance-panel" aria-label="站内信合规哨兵">
    <div className="commerce-control-top">
      <div><h2><ShieldCheck size={17} />亚马逊站内信合规哨兵</h2><p>自动回复发送前的确定性合规检查：17 位订单号 · 30 天联系窗口 · 无营销链接 · 语言一致（违规会损伤卖家账号绩效）</p></div>
      <button className="commerce-button" disabled={busy || !draft.trim()} onClick={() => void run()}>{busy ? "检查中…" : "检查合规性"}</button>
    </div>
    <textarea className="compliance-textarea" aria-label="站内信草稿" rows={3} value={draft} onChange={e => setDraft(e.target.value)} />
    {error && <p role="alert" className="customer-error">{error}</p>}
    {result && <div className="compliance-result">
      <b className={result.compliant ? "ok" : "bad"}>{result.verdict}</b>
      <ul>{result.checks.map(c => <li key={c.key} className={c.passed ? "pass" : "fail"}>
        <span>{c.passed ? "✅" : "⛔"} {c.label}</span><small>{c.detail}</small>
      </li>)}</ul>
    </div>}
  </section>;
}

export function Claims() {
  const [claims, setClaims] = useState<ClaimTicketView[]>([]);
  const [dash, setDash] = useState<ClaimsDashboard | null>(null);
  const [patrol, setPatrol] = useState<PatrolResult | null>(null);
  const [statusFilter, setStatusFilter] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [evaluateOrder, setEvaluateOrder] = useState("");
  const [evaluateResult, setEvaluateResult] = useState<{rationale: string; rule_id: string; claim_type_label: string; eligible: boolean; recommended_amount: number; currency: string} | null>(null);
  const [letter, setLetter] = useState<{claim_no: string; letter: string; evidence?: string[]; facts?: ClaimTicketView; followUp?: string} | null>(null);
  const [carrierCases, setCarrierCases] = useState<CarrierCasesView | null>(null);
  const [caseForm, setCaseForm] = useState<{claim: string; case_no: string; channel: string} | null>(null);
  const [recoverForm, setRecoverForm] = useState<{claim: string; amount: string} | null>(null);
  const letterRef = useRef<HTMLElement>(null);
  useEffect(() => {
    if (letter) setTimeout(() => letterRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }), 80);
  }, [letter]);

  const reload = useCallback(async () => {
    try {
      const [list, dashboard, cases] = await Promise.all([api.claims(statusFilter), api.claimsDashboard(), api.carrierCases()]);
      setClaims(list); setDash(dashboard); setCarrierCases(cases); setError("");
    } catch (e) { setError((e as Error).message); }
  }, [statusFilter]);

  useEffect(() => { void reload(); }, [reload]);

  async function runPatrol() {
    setBusy("patrol"); setError("");
    try { setPatrol(await api.patrolClaims(50, true)); await reload(); }
    catch (e) { setError((e as Error).message); } finally { setBusy(""); }
  }
  async function runEvaluate() {
    const order = evaluateOrder.trim();
    if (!order) return;
    setBusy("evaluate"); setError(""); setEvaluateResult(null);
    try {
      const result = await api.evaluateClaim(order, undefined, true);
      setEvaluateResult(result.assessment);
      setEvaluateOrder("");
      await reload();
    } catch (e) { setError((e as Error).message); } finally { setBusy(""); }
  }
  async function decide(claim: ClaimTicketView, decision: "approve" | "reject") {
    setBusy(claim.id); setError("");
    try { await api.decideClaim(claim.id, decision); await reload(); }
    catch (e) { setError((e as Error).message); } finally { setBusy(""); }
  }
  async function execute(claim: ClaimTicketView) {
    setBusy(claim.id); setError("");
    try { await api.executeClaim(claim.id); await reload(); }
    catch (e) { setError((e as Error).message); } finally { setBusy(""); }
  }
  async function submitCase(claim: ClaimTicketView) {
    if (!caseForm || caseForm.claim !== claim.id) return;
    setBusy(claim.id + "-case"); setError("");
    try { await api.carrierSubmit(claim.id, caseForm.case_no, caseForm.channel); setCaseForm(null); await reload(); }
    catch (e) { setError((e as Error).message); } finally { setBusy(""); }
  }
  async function updateCase(claim: ClaimTicketView, status: string, amount?: string) {
    setBusy(claim.id + "-case"); setError("");
    try { await api.carrierUpdate(claim.id, status, amount ? Number(amount) : undefined); setRecoverForm(null); await reload(); }
    catch (e) { setError((e as Error).message); } finally { setBusy(""); }
  }
  async function makeLetter(claim: ClaimTicketView) {
    setBusy(claim.id + "-letter"); setError("");
    try {
      const res = await api.carrierLetter(claim.id);
      setLetter({ ...res, evidence: (claim.assessment as Record<string, unknown>)?.evidence_checklist as string[] | undefined, facts: claim });
    }
    catch (e) { setError((e as Error).message); } finally { setBusy(""); }
  }

  const stats = [
    { label: "索赔单总数", value: dash?.total ?? "—", note: `已拦截跟进 ${dash?.intercepted ?? "—"} 单`, icon: Radar, tone: "blue" },
    { label: "配件补发替代整退", value: dash?.part_replacement_count ?? "—", note: `节省逆向运费约 $${dash?.saved_return_shipping_usd ?? 0}`, icon: PackageCheck, tone: "teal" },
    { label: "资金类赔付(已执行)", value: dash?.refund_count ?? "—", note: "全部经人工审批后执行", icon: ShieldCheck, tone: "orange" },
    { label: "规则引擎判定", value: "100%", note: "LLM 零参与赔付结论", icon: Gavel },
    { label: "净成本", value: dash?.net_cost_usd != null ? `$${dash.net_cost_usd}` : "—", note: `赔付支出 $${dash?.paid_out_usd ?? 0} − 承运商追回 $${dash?.recovered_usd ?? 0}`, icon: Banknote, tone: "orange" },
  ];

  return <div className="page-wrap feature-page claims-page">
    <PageHeader title="物流异常巡检与索赔" description="规则引擎判定 + 人工审批：在客户开口之前发现异常，在资金出手之前留住控制权。" />
    <CommerceStats items={stats} loading={!dash} />

    <section className="panel claim-control-panel" aria-label="巡检操作台">
      <div className="claim-control-grid">
        <div className="claim-control-block">
          <h2><Radar size={17} />主动巡检</h2>
          <p>扫描全部在途订单的 17TRACK 轨迹，规则引擎自动判定并登记符合条件的索赔，同时生成主动预警邮件草稿（对应订单部 16 单/日 + 客户线索 50 单/日的双队列）。</p>
          <button className="commerce-button" disabled={busy === "patrol"} onClick={() => void runPatrol()}>
            {busy === "patrol" ? <RefreshCw size={16} className="spin" /> : <ScanSearch size={16} />}一键巡检在途订单
          </button>
        </div>
        <div className="claim-control-block">
          <h2><ScanSearch size={17} />单笔订单判定</h2>
          <p>输入订单号（演示单：TB73005 无轨迹 / TB73004 妥投未收 / TB73007 缺件），即时输出规则判定与依据。</p>
          <div className="claim-evaluate-form">
            <input aria-label="订单号" placeholder="如 ORD-26-11-18-1" value={evaluateOrder} onChange={e => setEvaluateOrder(e.target.value)} />
            <button className="commerce-button" disabled={busy === "evaluate" || !evaluateOrder.trim()} onClick={() => void runEvaluate()}>判定并登记</button>
          </div>
          {evaluateResult && <div className="claim-verdict">
            <b>{evaluateResult.eligible ? `✅ ${evaluateResult.claim_type_label}` : "⚪ 无需立案"}</b>
            {evaluateResult.eligible && evaluateResult.recommended_amount > 0 && <span> 建议 {evaluateResult.recommended_amount} {evaluateResult.currency}</span>}
            <p>{evaluateResult.rationale}</p>
          </div>}
        </div>
      </div>
    </section>

    {error && <p role="alert" className="customer-error">{error}</p>}

    {patrol && <section className="panel patrol-result-panel" aria-label="巡检结果">
      <div className="patrol-summary">
        <h2><Radar size={17} />巡检完成：扫描 {patrol.scanned} 单 · 发现新异常 {patrol.flagged} 单 · 自动登记 {patrol.registered.length} 单{patrol.skipped_handled ? ` · 跳过已在处理 ${patrol.skipped_handled} 单` : ""}</h2>
        {patrol.results.length > 0 && <table className="patrol-table">
          <thead><tr><th>订单</th><th>运单号</th><th>异常</th><th>判定</th><th>规则</th><th>金额</th><th>审批</th></tr></thead>
          <tbody>{patrol.results.map(r => <tr key={r.order_no}>
            <td>{r.order_no}</td><td>{r.tracking_no}</td>
            <td><span className={`anomaly-chip ${r.anomaly === "normal" ? "" : "bad"}`}>{ANOMALY_LABELS[r.anomaly] || r.anomaly}</span></td>
            <td>{r.claim_type}</td><td><code>{r.rule_id}</code></td>
            <td>{r.amount > 0 ? `${r.amount} ${r.currency}` : "—"}</td>
            <td>{r.requires_approval ? "需人工" : "免审"}</td>
          </tr>)}</tbody>
        </table>}
      </div>
      {patrol.proactive_emails.length > 0 && <details className="patrol-emails" open>
        <summary><Mail size={15} />主动预警邮件草稿（{patrol.proactive_emails.length} 封，客户开口之前先安抚）</summary>
        <div className="email-drafts">{patrol.proactive_emails.map(m => <pre key={m.order_no}>{m.draft}</pre>)}</div>
      </details>}
    </section>}

    <section className="panel" aria-label="索赔单列表">
      <div className="commerce-control-top">
        <div><h2>索赔单 <span>{claims.length}</span></h2><p>登记 → 人工审批 → 执行，资金动作全程留痕</p></div>
        <div className="claim-status-tabs">
          {["", "registered", "approved", "executed", "rejected"].map(s => (
            <button key={s || "all"} aria-pressed={statusFilter === s} className={statusFilter === s ? "active" : ""} onClick={() => setStatusFilter(s)}>{s ? STATUS_LABELS[s] : "全部"}</button>))}
        </div>
      </div>
      <div className="claim-list">
        {claims.map(c => <article className={`panel claim-card status-${c.status}`} key={c.id}>
          <header>
            <div className="claim-identity">
              <strong>{c.claim_no}</strong>
              <span className="claim-order">{c.order_no} · {c.tracking_no || "无运单"} · {c.carrier} · {c.destination_country}</span>
            </div>
            <b className={`commerce-status ${c.status === "executed" ? "signed" : c.status === "rejected" ? "cancelled" : c.status === "approved" ? "paid" : "in_transit"}`}>
              <i />{STATUS_LABELS[c.status] || c.status}{c.requires_approval && c.status === "registered" ? " · 需审批" : ""}
            </b>
          </header>
          <div className="claim-body">
            <div className="claim-meta">
              <span><Truck size={14} />{ANOMALY_LABELS[c.anomaly] || c.anomaly}</span>
              <span>{c.customer_name}（{c.customer_tier === "VIP" ? "VIP" : "标准"}）</span>
              <span className="claim-type-chip">{c.claim_type_label}</span>
              {c.amount > 0 && <span className="claim-amount">{c.amount} {c.currency}</span>}
            </div>
            <p className="claim-rationale"><BadgeCheck size={14} />{c.rationale}</p>
            <div className="claim-evidence">
              <span>规则 <code>{c.rule_id}</code></span>
              <span>来源 {c.source === "patrol" ? "主动巡检" : c.source === "agent" ? "客服工单" : "人工"}</span>
              <span>{formatBusinessTime(c.created_at)}</span>
            </div>
          </div>
          {c.status === "registered" && (c.requires_approval ? <div className="commerce-actions">
            <button disabled={busy === c.id} onClick={() => void decide(c, "approve")}><CheckCircle2 size={15} />批准</button>
            <button disabled={busy === c.id} onClick={() => void decide(c, "reject")}><Ban size={15} />驳回</button>
          </div> : <div className="commerce-actions">
            <button className="commerce-button" disabled={busy === c.id} onClick={() => void execute(c)}><Play size={15} />免审额度内 · 直接执行</button>
          </div>)}
          {c.status === "approved" && <div className="commerce-actions">
            <button className="commerce-button" disabled={busy === c.id} onClick={() => void execute(c)}><Play size={15} />执行{c.claim_type.includes("refund") ? "退款" : "处置"}</button>
            <button disabled={busy === c.id + "-letter"} onClick={() => void makeLetter(c)}><FileText size={15} />{((c.assessment as Record<string, unknown>)?.carrier_letter) ? "查看索赔立案函" : "生成承运商立案函"}</button>
          </div>}
          {c.status === "executed" && <div className="commerce-actions">
            {Boolean((c.assessment as Record<string, unknown>)?.carrier_letter) && <button disabled={busy === c.id + "-letter"} onClick={() => setLetter({claim_no: c.claim_no, letter: String((c.assessment as Record<string, unknown>).carrier_letter), evidence: (c.assessment as Record<string, unknown>).evidence_checklist as string[] | undefined, facts: c})}><FileText size={15} />查看索赔立案函与证据包</button>}
          </div>}
          {c.status === "executed" && !Boolean((c.assessment as Record<string, unknown>)?.carrier_letter) && <div className="claim-executed-note"><CheckCircle2 size={15} />{c.executed_action} · 执行人 {c.approved_by} · {c.executed_at ? formatBusinessTime(c.executed_at) : ""}</div>}
          {c.status === "executed" && Boolean((c.assessment as Record<string, unknown>)?.carrier_letter) && <div className="claim-executed-note"><CheckCircle2 size={15} />{c.executed_action} · 执行人 {c.approved_by} · {c.executed_at ? formatBusinessTime(c.executed_at) : ""}</div>}
          {["full_refund", "partial_refund", "investigate", "part_replacement"].includes(c.claim_type) && (() => {
            const cs = c.carrier_status || "not_submitted";
            const isForm = caseForm?.claim === c.id;
            return <section className="carrier-case-block" aria-label="承运商案件">
              <div className="carrier-case-head"><strong>对承运商索赔 · {c.carrier}</strong>
                <span className={`carrier-status-chip cs-${cs}`}>{cs === "not_submitted" ? "未提交" : cs === "submitted" ? "已提交·等回复" : cs === "chasing" ? "已跟催·超期" : cs === "paid" ? "已赔付" : "已拒赔"}</span>
              </div>
              {cs === "not_submitted" && (isForm ? <div className="carrier-case-form">
                <input aria-label="承运商案件编号" placeholder="承运商案件编号，如 RM-2026-0417" value={caseForm.case_no} onChange={e => setCaseForm({ ...caseForm, case_no: e.target.value })} />
                <input aria-label="提交渠道" placeholder="提交渠道：承运商官网/17TRACK/邮件" value={caseForm.channel} onChange={e => setCaseForm({ ...caseForm, channel: e.target.value })} />
                <button className="commerce-button" disabled={!caseForm.case_no.trim() || !caseForm.channel.trim()} onClick={() => void submitCase(c)}>登记案件</button>
                <button onClick={() => setCaseForm(null)}>取消</button>
              </div> : <button disabled={busy === c.id + "-case"} onClick={() => setCaseForm({ claim: c.id, case_no: "", channel: "" })}>已提交承运商？登记案件编号</button>)}
              {(cs === "submitted" || cs === "chasing") && c.carrier_case_no && <div className="carrier-case-info">
                <span>案件号 <code>{c.carrier_case_no}</code></span>
                <span>渠道 {c.carrier_channel}</span>
                <span>提交 {c.carrier_submitted_at}</span>
                <span className={c.carrier_deadline && new Date(c.carrier_deadline) < new Date() ? "overdue" : ""}>
                  {c.carrier_deadline} 期限{c.carrier_deadline && new Date(c.carrier_deadline) < new Date() ? "已过，巡检将自动跟催" : ""}
                </span>
                {(c.follow_ups?.length || 0) > 0 && <button onClick={() => setLetter({ claim_no: c.claim_no, letter: c.follow_ups![c.follow_ups!.length - 1].letter, facts: c })}>查看跟催函（{c.follow_ups!.length} 次）</button>}
                <button onClick={() => void updateCase(c, "paid", String(c.amount))}>承运商已赔付 {c.amount} {c.currency}</button>
                <button onClick={() => void updateCase(c, "rejected")}>承运商拒赔</button>
              </div>}
              {cs === "paid" && <div className="carrier-case-info"><span className="claim-amount">✅ 已追回 {c.recovered} {c.currency}（案件 {c.carrier_case_no}）</span></div>}
              {cs === "rejected" && <div className="carrier-case-info"><span>承运商拒赔（案件 {c.carrier_case_no}）——可整理补充证据后重新立案</span></div>}
            </section>;
          })()}
          {c.status === "approved" && <div className="claim-executed-note"><AlertTriangle size={15} />已批准待执行；资金类动作将写入交易流水（幂等）。</div>}
          {Boolean((c.assessment as Record<string, unknown>)?.carrier_letter) && <div className="commerce-actions">
            <button disabled={busy === c.id + "-letter"} onClick={() => void makeLetter(c)}><FileText size={15} />查看索赔立案函与证据包</button>
          </div>}
        </article>)}
        {!claims.length && <p className="ledger-empty">暂无索赔单。点击上方「一键巡检」或在客服工单中触发判定。</p>}
      </div>
    </section>

    {letter && <div className="letter-modal-backdrop" onClick={() => setLetter(null)}>
      <div className="letter-modal" onClick={e => e.stopPropagation()}>
        <div className="commerce-control-top"><div><h2><FileText size={17} />承运商索赔 · 立案函与证据包 · {letter.claim_no}</h2><p>立案函由 LLM 依据规则判定的事实成文（不改数字）；证据包按承运商受理要求归集，一键复制提交</p></div>
          <div className="letter-modal-actions"><button className="commerce-button" onClick={() => navigator.clipboard?.writeText(letter.letter)}>复制立案函全文</button><button onClick={() => setLetter(null)}>关闭</button></div></div>
        <div className="evidence-pack">
          <section className="evidence-facts">
            <h3>关键事实（来自规则判定）</h3>
            <dl>
              <div><dt>运单号</dt><dd>{letter.facts?.tracking_no || "—"}</dd></div>
              <div><dt>承运商</dt><dd>{letter.facts?.carrier || "—"}</dd></div>
              <div><dt>货值</dt><dd>{letter.facts?.amount ? `${letter.facts.amount} ${letter.facts.currency}` : "—"}</dd></div>
              <div><dt>异常类型</dt><dd>{ANOMALY_LABELS[letter.facts?.anomaly || ""] || letter.facts?.anomaly || "—"}</dd></div>
              <div><dt>判定规则</dt><dd><code>{letter.facts?.rule_id || "—"}</code></dd></div>
            </dl>
          </section>
          <section className="evidence-list">
            <h3>随函证据清单（提交前逐项核对）</h3>
            <ul>{(letter.evidence || []).map(item => <li key={item}><BadgeCheck size={13} />{item}</li>)}
              <li><BadgeCheck size={13} />商业发票 / 货值凭证（财务归档）</li>
              <li><BadgeCheck size={13} />完整轨迹记录（本系统轨迹页导出）</li>
            </ul>
          </section>
        </div>
        <pre className="carrier-letter">{letter.letter}</pre>
      </div>
    </div>}
    {carrierCases && carrierCases.cases.length > 0 && <section className="panel carrier-ledger" aria-label="承运商案件台账">
      <div className="commerce-control-top"><div><h2><Banknote size={17} />承运商案件台账</h2><p>立案函提交后的案件管理：期限跟踪 → 到期跟催 → 追回入账（双向索赔的"收入"线）</p></div>
        <span className="live-caption">{carrierCases.cases.length} 案件 · 追回合计 ${carrierCases.cases.reduce((s, c) => s + c.recovered, 0).toFixed(2)}</span></div>
      <table className="patrol-table">
        <thead><tr><th>案件号</th><th>索赔单</th><th>承运商</th><th>运单号</th><th>提交</th><th>回复期限</th><th>状态</th><th>追回</th></tr></thead>
        <tbody>{carrierCases.cases.map(cc => <tr key={cc.case_no}>
          <td><code>{cc.case_no}</code></td><td>{cc.claim_no}</td><td>{cc.carrier}</td><td>{cc.tracking_no}</td>
          <td>{cc.submitted_at}</td>
          <td className={cc.overdue ? "text-overdue" : ""}>{cc.deadline}{cc.days_left != null && cc.carrier_status === "submitted" ? `（剩 ${cc.days_left} 天）` : ""}</td>
          <td><span className={`carrier-status-chip cs-${cc.carrier_status}`}>{cc.carrier_status === "submitted" ? "等回复" : cc.carrier_status === "chasing" ? "已跟催" : cc.carrier_status === "paid" ? "已赔付" : "已拒赔"}</span>{cc.follow_up_count > 0 ? ` · 跟催${cc.follow_up_count}次` : ""}</td>
          <td>{cc.recovered > 0 ? `$${cc.recovered}` : "—"}</td>
        </tr>)}</tbody>
      </table>
      {carrierCases.by_carrier.length > 0 && <p className="carrier-agg">按承运商：{carrierCases.by_carrier.map(b => `${b.carrier} ${b.cases} 件（在办 ${b.chasing} · 追回 $${b.recovered.toFixed(2)}）`).join(" · ")}</p>}
    </section>}

    <ComplianceSentinel />
  </div>;
}
