"use client";

import { useEffect, useState } from "react";
import {
  Activity,
  Coins,
  Cpu,
  Gauge,
  LoaderCircle,
  Route,
  ShieldCheck,
} from "lucide-react";
import { PageHeader } from "@/components/PageHeader";
import { api } from "@/lib/api";
import type {
  HealthData,
  ObservabilityData,
  PerformanceMetrics,
} from "@/lib/types";

const providerChain = [
  { label: "主模型", value: "glm-4-plus", vendor: "智谱 BigModel", rate: "$50 / 百万 tokens（输入与输出）" },
  { label: "快模型（分诊/改写）", value: "glm-4-flash", vendor: "智谱 BigModel", rate: "免费档 · $0" },
];

const fallbackChain = [
  { label: "主模型", value: "deterministic-rules", vendor: "内置离线规则", rate: "$0" },
];

export function AgentOperations() {
  const [health, setHealth] = useState<HealthData | null>(null);
  const [observability, setObservability] = useState<ObservabilityData | null>(null);
  const [performance, setPerformance] = useState<PerformanceMetrics | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let alive = true;
    Promise.all([
      api.health(),
      api.observability(),
      api.performanceMetrics(),
    ])
      .then(([h, o, p]) => {
        if (!alive) return;
        setHealth(h);
        setObservability(o);
        setPerformance(p);
      })
      .catch((e) => alive && setError(String(e)))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, []);

  const chain = health?.model === "deterministic-demo" ? fallbackChain : providerChain;
  const http = performance?.http;
  const models = performance?.models;

  return (
    <section className="panel own-account-panel">
      <PageHeader
        title="模型与成本"
        description="供应商路由、费率与响应延迟一览。当前供应商配置位于 .env（AGENT_MODE 与 *_BASE_URL），切换后自动生效。"
      />
      {loading && (
        <p>
          <LoaderCircle size={16} className="inline animate-spin" /> 正在加载运行数据…
        </p>
      )}
      {error && <p>加载失败：{error}</p>}

      {!loading && health && (
        <>
          <div className="provider-cards">
            <div className="provider-card">
              <div className="provider-card-title">
                <Route size={16} /> 运行模式与路由
              </div>
              <p>
                AGENT_MODE：<b>{health.agent_mode}</b>
                {health.agent_mode === "deepseek" && (
                  <>（OpenAI 兼容路由 → <b>智谱 BigModel</b>）</>
                )}
                {health.agent_mode === "demo" && <>（离线确定性规则）</>}
              </p>
              <p>主模型：<b>{health.model}</b></p>
              <p>知识库文档：{health.knowledge_documents} 篇 · MCP：{health.mcp_enabled ? "已启用" : "关闭"}</p>
            </div>

            <div className="provider-card">
              <div className="provider-card-title">
                <Cpu size={16} /> 模型档位与费率
              </div>
              {chain.map((c) => (
                <p key={c.label}>
                  {c.label}：<b>{c.value}</b>（{c.vendor}）<br />
                  <small>费率：{c.rate}</small>
                </p>
              ))}
              <p>
                <small>费率来源：MODEL_*/FAST_MODEL_*_COST_PER_MILLION_USD 环境变量，成本台账按调用量自动折算。</small>
              </p>
            </div>

            <div className="provider-card">
              <div className="provider-card-title">
                <Gauge size={16} /> 响应延迟（HTTP）
              </div>
              {http ? (
                <>
                  <p>P50：<b>{http.p50_ms.toFixed(1)} ms</b></p>
                  <p>P95：<b>{http.p95_ms.toFixed(1)} ms</b></p>
                  <p>最大：{http.max_ms.toFixed(0)} ms · 样本 {http.samples} 条 · 5xx：{http.server_errors}</p>
                </>
              ) : (
                <p>暂无数据</p>
              )}
            </div>

            <div className="provider-card">
              <div className="provider-card-title">
                <Coins size={16} /> 模型调用量与成本台账
              </div>
              {performance?.models ? (
                <>
                  <p>调用次数：<b>{performance?.models?.calls}</b></p>
                  <p>总 tokens：<b>{performance?.models?.total_tokens.toLocaleString()}</b>（平均 {performance?.models?.average_tokens_per_call.toFixed(0)}/次）</p>
                  <p>
                    估算成本：
                    <b>
                      {performance?.models?.estimated_cost_usd
                        ? `$${performance.models.estimated_cost_usd.toFixed(4)}`
                        : "费率未配置或暂无调用"}
                    </b>
                  </p>
                </>
              ) : (
                <p>暂无数据</p>
              )}
            </div>

            <div className="provider-card">
              <div className="provider-card-title">
                <ShieldCheck size={16} /> 可观测与隐私
              </div>
              {observability && (
                <>
                  <p>链路追踪：<b>{observability.provider}</b>（{observability.exporter}）</p>
                  <p>
                    追踪面板：<a href={observability.ui_url} target="_blank" rel="noreferrer">{observability.ui_url}</a>
                  </p>
                  <p>
                    <small>
                      原始提示词导出：{observability.privacy?.raw_prompts_exported ? "开" : "关"} ·
                      客户原话导出：{observability.privacy?.raw_customer_messages_exported ? "开" : "关"} ·
                      密钥导出：{observability.privacy?.secrets_exported ? "开" : "关"}
                    </small>
                  </p>
                </>
              )}
            </div>

            <div className="provider-card">
              <div className="provider-card-title">
                <Activity size={16} /> 安全防线（攻击集）
              </div>
              <p>
                提示注入 / 越权 / 边界绕过 / 逻辑滥用 / 泄露 五类 18 条攻击用例，
                拦截率报告见 <b>docs/SECURITY-ATTACKS.md</b>。
              </p>
            </div>
          </div>
        </>
      )}
    </section>
  );
}
