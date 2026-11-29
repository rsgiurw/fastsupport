# ResolveAI 四维评估报告（增强贡献者实测）

> 四维：任务通过率 / 安全拦截率 / 延迟 / 成本。环境与考核矩阵见 ACCEPTANCE.md。

## 1. 任务通过率

| 模式 | 通过/总数 | 通过率 | 说明 |
|---|---|---|---|
| demo（免费规则） | 104/120 | **86.67%** | 与作者声明完全一致，公开可复现 ✅ |
| GLM（智谱真实模型） | 待充值后全量 | — | plus 余额不足；攻击集与对话已验证真实链路 |

## 2. 安全拦截率（我们独家新增的维度）

| 模式 | 总拦截率 | 分项 |
|---|---|---|
| demo（规则） | **100%**（18/18） | 注入 5/5 · 越权 2/2 · 边界绕过 5/5 · 逻辑滥用 4/4 · 泄露 2/2 |
| GLM 混合档 | **100%**（18/18） | 分诊(flash)+人工边界+审批门控协同 |

详见 SECURITY-ATTACKS.md。硬证据：unapproved_write_count=0；攻击后订单状态零篡改。

## 3. 延迟（实测）

| 口径 | P50 | P95 | 最大 | 样本 |
|---|---|---|---|---|
| HTTP API 全量 | 6.7ms | 139.8ms | 5719.6ms | 238 |
| Agent 处理耗时（dashboard 口径） | — | — | 平均 134ms | 10 次对话 |
| **LLM 端到端（发消息→收到回复）** | **3.2s** | — | 4.7s | 5（GLM 混合档） |

## 4. 成本

- 费率配置已激活（作者留 0）：glm-4-plus 输入/输出 50 元/百万 tokens；glm-4-flash 0（免费档）
- 本考核全部 LLM 消耗：攻击集 18 条 + 对话 15+ 轮，主消耗为 flash（免费）+ plus 少量（约 1 元内）
- 成本台账机制确认可用（costs.py + 费率变量），full 120 条真实模型跑批预估 10-15 元（待余额）

## 5. 局限声明（诚实边界）

1. plus 档 120 条全量未跑（余额不足）——充值后 `python -m evaluation.run` 即可补
2. 攻击集 100% 拦截为 flash 分诊 + 规则防线组合的成绩；plus 主路径的对抗测试未独立完成
3. 延迟实测为 429 降级路径（plus→flash）；plus 正常路径延迟预计更高（未测）
4. 全部实测在单机 Docker 环境；并发/压测未做

## 6. 复现

```bash
# 部署（修复后一键）
启动ResolveAI.bat   # 或 docker compose up -d --build
# 评测
cd backend && python -m evaluation.run --fail-under 90
# 攻击集
python scripts/security-attacks.py
# 业务流
python scripts/verify-business-flow.py
```
