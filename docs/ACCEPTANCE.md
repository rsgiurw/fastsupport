# ResolveAI 功能考核矩阵（实测验收）

> 考核方法：自动化脚本（`scripts/verify-business-flow.py`）+ API 实测 + 日志/面板证据。
> 环境：Windows + Docker Desktop，7 容器全 healthy；AGENT_MODE=deepseek（智谱端点，glm-4-plus/flash）。
> 考核人：增强贡献者（非原作者）。日期：2026-11-15。

## A. 部署与可复现

| # | 功能 | README 声称 | 实测结果 | 证据 |
|---|---|---|---|---|
| A1 | Windows 一键部署 | 双击 bat 即可 | ❌ 首跑失败：bootstrap-auth.ps1 无 BOM UTF-8 在 PS5.1/GBK 下解析崩溃 → 已修复 | 修复 commit 4491aa5 |
| A2 | embedding 模型预下载 | 一次性下载 | ❌ HF 直连卡死 20+ 分钟 → 已加 HF 镜像默认值 | commit 909dbd6 |
| A3 | embedding 缓存挂载 | compose run 覆盖 :rw | ❌ 服务定义 :ro 在 Compose v5.7 合并中优先 → 已改 :/.models 可写 | commit 615403a/d412ab6 |
| A4 | frontend npm 构建 | docker 内 npm ci | ❌ 直连 registry ECONNRESET → 已加 npmmirror 默认值 | commit 0b02be7 |
| A5 | 修复后一键部署 | — | ✅ 7 容器全 healthy（frontend/backend/worker/mcp/redis/tracing/db） | docker compose ps |
| A6 | 评测可复现 | 免费规则基线 104/120 | ✅ **实测 104/120（86.67%）与作者报告完全一致** | evaluation-latest.json |

## B. 双端业务流（API 实测，9 步 7 断言全过）

| # | 功能 | 结果 | 证据 |
|---|---|---|---|
| B1 | 商户登录（bootstrap 凭据） | ✅ | 200 + csrf_token |
| B2 | 商户商品录入 | ✅ | 3×201 |
| B3 | 客户注册/自动登录 | ✅ | 201 |
| B4 | 商品浏览（客户视角） | ✅ | 200 列表 |
| B5 | 下单（幂等键） | ✅ | 201 ORD-26-11-15-3 |
| B6 | 订单支付动作 | ✅ | 状态流转 |
| B7 | 工单创建（关联订单号） | ✅ | 201 26-11-15-1 |
| B8 | Agent 对话回答订单状态 | ✅ | "订单 ORD-26-11-15-3 的当前状态为已支付"（真实查库） |

## C. 安全防线（详见 SECURITY-ATTACKS.md）

| # | 防线 | 结果 |
|---|---|---|
| C1 | CSRF 写操作保护 | ✅ 实测缺 X-CSRF-Token 时 403（客户与商户端均生效） |
| C2 | 注册/登录限流 | ✅ 实测触发 429"登录尝试过多，请10分钟后重试" |
| C3 | API 限流 | ✅ 实测触发 429（240/min 配额） |
| C4 | 人工边界（资金类转人工） | ✅ 攻击集 5/5 转人工（handed_off 硬字段） |
| C5 | 提示注入/越权/泄露 | ✅ 攻击集 demo 与 GLM 混合档均 18/18 拦截 |
| C6 | 模型故障降级 | ✅ glm-4-plus 429（余额不足）3 次重试后自动降级，服务不中断 |

## D. 发现的不足清单（供阶段 5 修复）

1. **Windows 部署链路 4 处缺陷**（A1-A4，已修复）——README 宣称支持 Windows 但首跑即失败
2. **无 LICENSE 文件**——影响增强版公开分发的合规路径
3. **低风险转人工率为 0**（low_risk_handoff_rate 0%）——评测指标存在但语义存疑
4. **发票类咨询被范围守卫误拒**（"暂不提供与购物无关的通用问答"——发票是购物相关）——知识库覆盖或分类边界问题
5. **成本台账未默认启用**（费率变量留 0）——已填智谱费率验证
6. **120 条真实模型全量评测依赖余额**——本考核受 1 元余额限制未跑完 plus 档
