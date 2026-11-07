# Nautilus Harness：总体设计

日期：2026-11-07。状态：设计基线；实现分阶段推进，**不是已交付能力**。

作者确认的目标：参考优秀 harness 的实际设计，直接复用适合的开源产品代码，先建立可靠的 agent loop，再逐步形成完备、高效的 Nautilus harness；效率必须通过数据和强产品对照证明。命名参考为 DeepSeek Harness、Codex CLI 开源部分、OpenCode、Claude Code。

本设计服从 [PRD V2](2026-09-02-nautilus-prd-v2.md)、[产品决定](../../progress/nautilus-product-design-decisions.md)及 [Sync V3](2026-10-25-nautilus-sync-v3.md)。配套 [实施计划](../plans/2026-11-07-nautilus-harness-implementation.md)、[评测协议](2026-11-07-nautilus-harness-evaluation.md)。该工作是当前客户端/交互学习完善中的运行能力建设，不代表长期学习效果、真机或同步阶段验收完成。

## 1. 目标与完成定义

Harness 是模型之外使任务能够持续执行的系统：准备上下文、开放工具、执行与反馈、检查结果、保存进度、处理取消/故障、控制权限与资源。可靠循环是底座；生成漂亮或教学有效的作品还需要相应能力、反馈和评测，不能由循环成功替代。

本轮总体目标落实为六项可观察结果：

1. 同一循环支持直接回答、多步工具调用、错误反馈后修正；不会吞掉合法模型能力或把未完成响应当成功。
2. 中断后事实可查、部分内容可读、写操作不因重试重复；显式继续可从可靠边界恢复。保持现有“进程重启不自动重发”的语义。
3. 模型可读取当前作品及状态，修改候选作品，取得实际行为检查结果后修正，再发布保留历史的新版本。
4. 普通聊天、联网检索、所选资料、教学/教练、交互作品共用执行合同；保留各自领域权限与证据语义。
5. 电脑和 Android 本机具有同一核心行为，不能为复用桌面产品而要求手机依赖电脑服务。
6. 冻结任务集上提供成功率、可靠性、时间、费用、返工及质量的数据；对照四个指定产品，可比范围和不能比较的部分分别报告。

“完备”以这些合同及阶段门为界，不指无限工具、无限自治或能够证明模型的理论最大能力。工作台、任意 shell、自动派生多代理、远程执行平台、插件市场均不是可靠循环的前置条件。

## 2. 现状与需要补齐的部分

| 当前代码 | 已有能力 | 本次缺口 |
| --- | --- | --- |
| `backend/app/ai_runtime.py` / `AiRunManager` | 运行与 SSE 分离；重复提交保护；配置快照；超时/取消；部分结果保留；重启后终止遗留运行 | 通用步骤日志、可靠继续、工具执行恢复；目前生成入口仍在搜索/普通回答两条流之间分支 |
| `backend/app/function_tools.py` / `ToolSession` | 四类模型协议的工具调用、结果及原生协议历史 | 它是协议层，不应承载领域权限、重试决策或循环调度 |
| `backend/app/search_runtime.py` / `external_stream` | 有预算的联网/资料工具循环、外发审查、所选资料检查、最后一轮解释 | 通用工具注册、持久步骤与检查反馈；目前工具范围主要是搜索/资料 |
| `backend/app/agent_runtime.py` | 全局 Agent 的学习权限请求、批准、撤销与审计 | 名称并不表示通用 agent loop 已经存在；保留其领域职责 |
| `generative_ui.py` / `interactive_learning.py` | Jev 或当前模型决策、v1/v2 作品解析、作品状态和回答版本 | 主要是生成后解析，模型缺少实际执行反馈与有目标的修正闭环 |
| `generation_trace.py` / `generation_usage.py` | 用户可见过程、用量投影 | 投影不能充当恢复执行的事实日志；缺失用量不能当零 |
| 现有领域命令、同步与清除规则 | 幂等命令、历史版本、来源与授权、received/applied 区分 | 新日志必须纳入这些边界，不能另建不受清除规则约束的内容档案 |

已发生的代表性失败是修改棋盘时遗漏状态保存、改变“重新开始”的含义。解决方法是让模型读取原作品、约束和验证结果，并以真实状态判定完成；不依靠不断加长生成提示。

## 3. 上游研究与复用决策

固定 2026-11-07 核查的提交，不把浮动分支或旧记录当稳定依赖。下表区分源码事实、复用方案及待验证部分。

| 上游 / 固定提交 | 实际证据 | 采用方式 |
| --- | --- | --- |
| [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness/tree/fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159)，MIT；core 包 `0.2.2-rc.1` | `packages/core/agent-loop`、`core/tools`、`core/session`、`llm/llm-retry`、`session/session-persistence`；公开 headless host API、可替换模型/工具/存储服务 | **首选完整循环复用候选**。先以原包和宿主 adapter 做可运行试验；不把文档思想借鉴称为代码复用 |
| [Codex](https://github.com/openai/codex/tree/0768988e5563dd78a6802be5bdffc9cc3eceee09)，Apache-2.0 | `codex-rs/core/src/session/turn.rs`、`responses_retry.rs`、`compact_token_budget.rs`、`session/daemon_recovery.rs` | 对照步骤、续跑/取消、错误和上下文预算；可隔离模块才移植，保留出处和许可。整个 Rust core 不直接成为 Android 依赖 |
| [OpenCode](https://github.com/anomalyco/opencode/tree/33460499968933f01445c0754bbaa86b524da25e)，MIT | 当前实现在 `packages/ai/src/loop.ts`、`tool-runtime.ts` 与 `packages/core/src/session/runner/`，不同于旧教程路径 | 对照终止、工具结果关联、用量累计及调度；作为第二个可运行候选。完整产品和独立 AI 包的依赖分别核查 |
| [Claude Code 仓库](https://github.com/anthropics/claude-code) | 核查的 `LICENSE.md` 为 All rights reserved / Commercial Terms；公开仓库不等于公开可复用核心 | 通过公开 SDK/CLI 与官方工程文章做行为和产品对照；不声称已审阅或复制私有核心 |

### 3.1 不能跳过的部署选择

DeepSeek 的 `AgentLoop` 必需 `agents/sessions/llm/tools/systemPrompt/sessionProjections`，可用自定义存储而不带 CLI/JSONL；但入口引用 `node:crypto`，必需 agent 包使用 `AsyncLocalStorage`，session 包引用 `node:path`。Python SDK 也不能在未核查的情况下视为 Python 原生循环。普通 WebView/JS 引擎不天然满足这些依赖。

H1已取得原包、四协议Python桥和Android本机子进程证据，**采用路线1进入H2开发，尚未启用生产入口**；以下保留选型顺序和替代条件：

1. 原样组合 DeepSeek headless core + Nautilus Python宿主适配，Node运行在独立子进程。Android复用已安装只读native executable的托管模式，不在主应用JVM内常驻Node；x86_64模拟器已实跑，具体数据见[复用记录](../../../experiments/harness-headless/REUSE.md)。当前Node Mobile预发布构建仅作开发候选；发行前仍须完成来源/构建/许可、ARM64、实际App和资源影响验证。
2. 若完整 core 的移动端代价不合适，评估可独立复用的 OpenCode loop 模块及依赖闭包。不能因为用了 TypeScript 就假定能放入 WebView。
3. 前两条均不符合本机约束时，从已定位的许可源码做**明确标记的窄移植**，复用上游算法与行为夹具，在现有 Python 宿主运行；列出原文件、变更和差分测试。此路线是源码衍生移植，不写成“原包集成”，也不另造通用插件框架。

选择依据是总维护成本及测量，不是语言偏好、下载量或代码行数。需记录被否决路线的具体失败，不能未经试验直接退回自写循环；也不为了“复用率”移入整个桌面开发平台。若必须改变安卓本机产品边界、用户权限或恢复语义，再交作者决定；普通内部适配由工程判断完成。

### 3.2 复用登记

每项落地代码记录 `repo + commit + path + license + upstream hash + local changes + upstream tests reused`。原包锁版本及完整依赖；拷贝保留版权/许可证，Apache 派生文件保留必要 NOTICE。业务代码与上游代码分开，升级先运行差分夹具。当前研究文件位于忽略的临时目录，尚不是生产供应链。

## 4. 架构与所有权

```mermaid
flowchart TD
    A[现有聊天与学习入口] --> B[AiRunManager 运行宿主]
    B --> C[RunContext 不变快照]
    B --> D[可替换的开源循环适配]
    D --> E[模型协议适配]
    D --> F[工具调度与结果反馈]
    F --> G[Nautilus 权限和领域命令]
    F --> H[候选作品与检查器]
    D --> I[执行日志与可靠检查点]
    I --> J[现有消息和过程投影]
    J --> A
```

循环负责“下一步是什么”，宿主负责“允许执行什么、结果如何落地”。模型密钥留在现有 Provider/KeyStore 边界内；上游循环不能自行读取配置目录、启用 shell、查找凭据或打开网络。所有模型请求经过现有模型配置和出站路径。

### 4.1 最小合同

| 合同 | 必需字段/行为 |
| --- | --- |
| `RunContext` | owner、conversation、run、response version、device、frozen provider/model/reasoning、source scope、presentation choice、tool manifest version、budget、cancellation token；不含可复制到日志的密钥 |
| `ModelStep` | 输入上下文与工具 schema；流式文本/提供方原生块；完整 tool calls；finish reason；已知/未知用量；请求结束明确性。分片参数未完整前不得执行 |
| `ToolDefinition` | name、version、input/output schema、effect class、authorization check、execute、cancel、receipt lookup；并发须显式声明，与资源冲突规则合并判定 |
| `ToolOutcome` | call ID、状态、结构化结果/错误、可反馈文本、资源引用、receipt ID、duration、可否重试；错误也是模型可使用的观察 |
| `ExecutionStore` | 原子追加步骤及序号、可靠边界 flush、单运行 writer/lease、按版本读回、终态 CAS、删除/清除；不能仅在内存广播后声称已保存 |
| `Verifier` | 输入候选版本及已声明要求，返回实际检查、失败定位、环境版本；不把“模型说成功”当执行成功 |

首片只实现当前需要的工具；上述是兼容边界，不要求先搭一套泛化注册服务。现有外发批准、所选资料检查、ProviderLease 和会话访问控制继续由宿主执行。

H1实际接线采用专属父子管道，无监听端口；容量检查沿用当前可用内存，不截断正文。Python保留单个ToolSession及四协议原生历史，Node仅携带不透明step引用；每次续传核对冻结前缀、实际assistant投影和宿主工具回执，再回填原ToolTurn对象。未知结束状态不得映射为成功，取消等待真实请求/工具退出，用量未知和失败尝试保留。尚未支持运行中编辑/压缩/新系统消息，出现时明确拒绝；H4需实现显式上下文重建，不能静默忽略。malformed JSON保持旧协议失败；合法JSON的schema错误已能反馈修正，后续延迟语法校验须按协议单独设计，不能伪造签名或原始输入。

### 4.2 运行与步骤状态

运行内部状态为 `queued → running → succeeded/failed/canceled`，可从 running 暂停在 `waiting_approval` 或 `interrupted`；旧 API 投影保持兼容，不能未经迁移把新状态写入旧 CHECK 约束。

一次循环：

1. 读取冻结配置和最新合法运行状态，组装上下文，确认剩余预算。
2. 请求模型并流式呈现；完整响应后保存该模型步骤及原生继续信息。
3. 无工具且明确正常结束时，检查任务要求/候选状态，再结束；length、连接中断、协议不完整分别处理。
4. 有工具时校验名称/参数/权限/预算，记录调用意图，执行允许的调用并保存结果；将成功或具体错误反馈模型。
5. 重建下一步上下文，继续至完成、取消、待用户决定或预算耗尽。最后说明依据已取得的事实，不能无限循环或假装成功。

模型返回未知工具、坏参数或可修复执行错误时，消费一次受控尝试并返回具体原因；协议截断与应用错误分开。重复相同无效调用且状态不变时停止无效重试，保留轨迹及失败原因。阈值属于可测策略配置，不能静默改变用户现有超时/搜索额度。

## 5. 工具执行、恢复与数据安全

### 5.1 效果分类与并发

| 类别 | 例子 | 恢复与调度 |
| --- | --- | --- |
| 只读 | 授权资料检索、读取作品状态 | 重查访问权后可重新执行；旧结果引用已撤销时不可继续投喂 |
| 可重复的外部读取 | 公开搜索/网页读取 | 不等于免费或结果稳定；记录尝试、预算和实际来源，再按策略重试 |
| 幂等本地写入 | 新候选版本、已批准领域命令 | 稳定操作键 + 参数摘要 + 回执；重复相同键返回旧结果，不再产生副作用 |
| 不确定外部写入 | 将来可能的外部服务操作 | 先查询回执；无法核实时标记结果未知并停止自动重放，不能用重试制造重复效果 |

无依赖只读工具可有限并行，默认写入串行；同一资源冲突按序执行。完成可以乱序，提交给模型的结果按调用顺序配对。取消停止派发，等待已开始任务退出或标记未知；“发出取消信号”不是“副作用不存在”。

### 5.2 持久化边界

058已新增设备本地执行表；跨主库的ai_run采用owner/运行引用核对，不伪称跨文件SQL外键：

- `learning_harness_run`：既有 ai_run 引用、实现/配置摘要、状态、writer/fence、可靠序号、来源引用与宿主检查点。
- `learning_harness_event`：owner + run + stream + sequence 唯一；原版core事件及中断模型片段，正文可使用宿主引用编码。
- `learning_harness_effect`：owner + run + stable operation key 唯一，工具版本、参数摘要及结果/领域命令回执。

此为最小逻辑模型，H2 根据所选上游存储接口定物理结构，不复制一份完整用户对话。模型可见上下文是投影，领域事实仍由既有服务持有。跨学习库和对话库不假装具有单库事务：领域写与其幂等回执在同一目标库完成，执行日志通过稳定键查询并补记；崩溃注入覆盖“两边只完成一边”的窗口。

实际普通聊天的初始prompt引用已有消息ID、冻结context_snapshot、人格版本和资料版本，使用与实时发送相同的组装/协议编码；摘要不一致即停止。知识库结果用已登记版本/行段重建，既不读取磁盘新正文冒充旧依据，也不在journal再保存原笔记。预算/seen仅保留计数与参数摘要；策略时间和原检索词来自所属运行的配置事实，不恢复过去的外发批准。引用编码对普通用户数据作明确转义，用户提供的“引用形状”不会被执行。

知识库选择变更同事务失效可续跑记录，重选不复活旧执行；普通成功回答提交后保留计数而释放临时恢复正文，启动只协调已提交回答的清理。尚未确认结果的读取可在明确继续时解除其去重项，但不退还额度/恢复批准；未知外部写仍禁止盲重放。未完成模型步骤可由一次明确继续替代一次尝试，全部尝试与未知用量保留，完整违规失败不获得该补偿。明确继续的用户显示/版本语义待作者选择，尚未实现入口；图片/老师/原生搜索专用路径及移动端恢复仍分阶段接入。

工具开始前持久化意图；具副作用工具使用本地回执后确认结果；模型下一次请求之前持久化本步结果与预算。不能用 DeepSeek 的 pending-call repair 来宣称 exactly-once。修复缺失工具结果只保证历史结构完整，不证明外部效果。

### 5.3 故障和显式继续

- SSE 断开：继续服务端当前运行，重连先发送权威投影；沿用现有行为。
- 提供方失败：尚未提交完整步骤时，根据传输状态进行有限重试；部分正文保留，重试文本不重复拼接为一个成功回答。
- 工具结果前崩溃：区分未派发、已开始、已提交回执。先恢复回执和参数一致性，再决定重新执行或报未知。
- 宿主/Android 进程死亡：保持中断状态和部分结果；**不自动调用付费模型、不自动重放写入**。用户显式继续后重查身份、权限、资源版本、模型配置兼容和预算，再从可靠边界恢复。
- 原目标已被编辑/删除/清除、授权撤销、提供方签名上下文不兼容：停止该继续路径，给出具体原因；旧事实和合法历史保留，不能以猜测补齐。
- 多端同步：日志/lease/执行授权属于设备本地，不让接收端自动续跑；用户可见终态回答及合法作品版本通过既有同步合同传播，保持 received/applied 区别。

清除/删除须覆盖日志、候选、私有缓存和反向引用；日志不得保留已经撤销的资料正文作为第二档案。评测只用合成/公开内容，生产轨迹默认不出设备。

11-08 N11 已接受检作品结果恢复。域工具可用确切参数读回已提交结果，未完成的写意图不能当作选定或成功；相同正向检查可复用原收据。显式继续可查看本轮已核对的候选、检查与选定，完成的运行在原授权有效且内容未被释放时可重读，不再派发模型或变更答复。步骤内工具序号与提供方原生 ID 分开，旧运行按冻结的合同恢复。普通聊天最终呈现仍留给作者选择，未设置公开操作入口。[N11 实测](../../../experiments/harness-headless/results/2026-11-08-interrupted-work/README.md)。

学习教练的新文本运行已接设备本地持久执行。冻结教练摘要使用原运行的提示引用；日志按身份从当前回答及历史回答的计划来源反向登记清除依赖。发送与显式继续复核同一计划版本、角色和提供方，教练只返回原领域验证过的正文与导航。确定发表失败的已完成循环记为失败，成功发表释放临时内容，进程重开只协调状态。此项工程能力不决定面向用户的续跑入口和回答版本呈现。[两端恢复与真实成绩](../../../experiments/harness-headless/results/2026-11-08-coach-recovery/README.md)

单题讨论沿用原验证、提交、回合与教学状态。文本主请求用尝试编号绑定设备日志，共用提示组装与原版循环。明确继续跳过已完成的辅助选择，并复核来源、配置、知识库范围与当前的外发授权。新读取的行段和可读网址在本机执行中登记，原中断回答、教学位置及正式证据保持可追溯。仅在取得完整输出后返回解码的正文与教学结果；题目验证清除同时擦除受影响的讨论执行。输入图像和主请求前的准备阶段仍遵守原路线。[两端恢复与实测](../../../experiments/harness-headless/results/2026-11-08-discussion-recovery/README.md)

## 6. 上下文、模型能力与资源

保留原生协议历史中的 call IDs、工具结果、签名/不透明块和 finish reason；跨 Provider/模型不伪造续传。沿用 `ToolSession` 对所选资料的限制，不把原始私有工具结果再永久归档。

上下文由稳定系统约束、用户目标、冻结设置、必要历史、任务状态/作品引用、当前工具结果组成。工具与技能按任务开放；不在每轮塞所有文档，也不以固定模板限制模型的合理布局和交互表达。已有 OpenIntelligentUI 的可用实现继续复用，Jev/当前模型呈现决策选择保持。

压缩只处理可派生的模型上下文，不删除用户历史或证据。检查点包含目标、约束、已完成要求、未完成事项、权威资源引用及版本、已验证结果、下一步；摘要是派生材料，不是授权或事实来源。工具调用与结果成组保留；不可压缩的提供方块保留原样或明确停止该续传路径。压缩正确性通过长任务恢复验证，不以字数更少判成功。

预算统一记账但分域执行：运行墙钟时间、模型请求数/用量、搜索/资料额度、工具并发、作品检查次数、产物大小。尊重现有用户设置，审批等待沿用既有等待语义。模型未返回 usage 记 unknown；不能把估计 token、订阅配额百分比或本地速度当真实账单。

11-07 H4 首片已在桌面与 Android v29 启用。保留冻结的原始问题、协议原文和签名；DeepSeek 原包给出安全工具组边界，Python 核对本轮每个工具 ID、真实结果与索引。只有当前组之前、已确认且有实际节省的大输出可在出站请求中缩短。模型可在当前权限下按旧步骤/调用取回全文或字面匹配片段；相关资料可带新近结果中唯一匹配的原句。正式策略使用冻结容量与最近的提供方用量，明确容量拒绝时仅在还未输出、仍能缩短且预算足够时补试一次。旧历史、未知费用与失败尝试保留；恢复重查来源和配置。不兼容模型配置停止原续传。此片不覆盖整段助手历史、工具参数或通用摘要。[R12/N10 结果](../../../experiments/harness-headless/results/2026-11-07-context-window/README.md)。

11-08 新运行在压力下还可缩短旧步骤里的长参数、助手公开正文，以及冻结历史中可独立重建的助手回答。保留用户原话、最新工具组、原生签名及来源绑定。模型可按步骤、调用和字段以原文匹配或字符位置取回；作品的待办来自本轮真实回执。未识别的原生块及缺少确认回执的步骤保持原文。此策略不增加摘要模型请求；脚本提供方验证恢复合同，四产品效率仍使用独立的实测口径。

11-08 新运行的公开检索使用原版步骤及工具组边界。后续查询可引用上一模型步骤已核对的具体资料及原词，宿主按原生历史位置、摘要和实际回执验证；同组、失败与其他运行的来源不能作证。未声明依据的查询可单列先前来源中唯一的字面匹配，两类记录均保留实际顺序。执行编号不会作为搜索参数外发，跨设备历史仅接收公开证据与回答。已用一次真实学习室任务和三份既有轨迹的离线核对，范围见[公开检索记录](../../../experiments/harness-headless/results/2026-11-08-public-search/README.md)。

11-08 作品检查扩展至新运行中的相对图形位置。模型可将图形的横向起止位置与指定元素的实际边界比较，诊断失败和候选验证使用同一宿主。Android 和桌面的原生滑块支持相同的 fill 检查语义；独立像素评分另行核对用户真正看到的图形与数字。电脑试用与 Android 模拟器 v33 已加载。[真实 N09 和保留的首版分](../../../experiments/harness-headless/results/2026-11-08-speed-distance/README.md)。

11-08 选取已通过的修改。六组正式配对中，五次新入口运行在提交环节返工。隔离评测的适配版本 13 在候选检查通过的持久回执中分配本轮整数编号。编号与回执同事务写入，复用同一检查或中断后读回时保持一致；原版诊断及失败不提供可选编号。模型仍须显式选择。宿主用该编号定位本轮回执，按既有合同复核候选、父版本及提交状态，再写一次选定记录。旧运行恢复时沿用冻结的工具形状；多候选情况下仍可选择较早通过的版本。实测减少提交返工，但两份修复作品漏保随手记，普通运行沿用版本 12。[成绩与决定](../../../experiments/harness-headless/results/2026-11-08-receipt-choice/README.md)。[修改等待与返工的实测](../../../experiments/harness-headless/results/2026-11-08-artifact-pairs/README.md)

原作品诊断的隔离版本 14 沿用版本 13 的回执编号。检查器只在执行原作品副本时给函数和各表达式附本次临时脚本标识；原有调试标识不覆盖。复用 Websandbox 的分段执行和本机浏览器的原生错误事件，只向模型返回与当前源匹配的字段、行列和有限原文。该位置帮助选择局部修改，不能计为候选通过检查，也不改变原作品或学习状态。桌面与 Android 模拟器取得相同的原代码位置；三次真实修复有一次通过独立检查，普通运行沿用版本 12。[定位结果与采用条件](../../../experiments/harness-headless/results/2026-11-08-source-location/README.md)

## 7. 首个有价值的能力：作品修改与反馈

以“删除无意义备注，同时保留棋子、轮次、撤销、重新开始和刷新恢复”为第一条真实验收任务。不是再生成一个外观相似的静态棋盘。

最小能力面：

1. `artifact.read`：读取明确授权的当前作品定义、版本、可提交状态、约束和既有检查；不读取其他 iframe/私有草稿。
2. `artifact.propose`：创建候选定义或修改，带 parent version 和 state compatibility；不覆盖当前作品及旧回答。
3. `artifact.verify`：实际载入候选，检查解析、渲染错误、声明的行为与状态往返，返回结构化失败和定位信息。
4. `artifact.commit`：校验父版本及检查收据，将候选按既有回答/作品版本机制发布；重复提交复用回执，旧版和旧状态可回看。

检查器由宿主控制，生成代码只能在现有隔离环境执行。不能修改评分器、提升权限或用作品自报“passed”作为检查结果。Android 检查桥和桌面浏览器检查使用同一案例合同；浏览器通过不能替代手机生命周期或视觉验收。

11-07 实现进展：桌面用 Chromium；Android v26 用私有 WebView 进程加载同一正式渲染器。手机检查使用浏览器生成的子帧快照、实时控件值、原生触摸和重载取得证据，受检候选与回答发布复用同一套回执合同。正式模拟器 App 的真实模型样本与独立七步验收见[设备结果](../../../experiments/harness-headless/results/2026-11-07-android-artifact-runtime.json)。

N08 已增加 `artifact_inspect`。它只在本轮绑定原版及已提交状态上重放操作，回执仅作诊断。局部修复可用 `artifact_edit` 在原版或本轮候选的指定文本字段内做精确替换。全部片段匹配成功后产生候选，仍须经验证、提交才能发布；需要大量结构改动时保留完整提案。用户未提交的设备草稿不进入原版诊断。旧运行按冻结的工具和提示继续。[N08 实测](../../../experiments/harness-headless/results/2026-11-07-curve-repair/README.md)。

N05 已接 v4 独立新建。普通聊天可以直接提交结构化作品与 1 至 16 项实际操作或断言，至少一项为肯定断言。校验失败保留当前候选摘要，支持只改检查计划或唯一匹配的字段片段；每轮最多三个候选、三次浏览器检查。候选在回答事务内核对摘要、呈现权限及清除状态，不带父作品、设备私有草稿或已提交棋局。直接围栏保留兼容入口，V2 须通过可见渲染与重载，回执区分 render_reload 与 actions。旧执行继续使用冻结的工具和提示；重开时提示只重建一次。见[N05 实测](../../../experiments/harness-headless/results/2026-11-07-new-board/README.md)。

模型可以先直接完成简单任务；需要时再调用检查和修正，不强制每次都计划/自评多轮。已有作品输入是功能的一部分时应保留；不得统一删除输入控件。视觉检查另评层级、分组、留白、文字、色彩与触控，不把“通过 DOM 检查”写成“好看”。颜色和手机交互遵守已确认产品原则，任何 UI/UX 工作由主 Agent 独立完成。

## 8. 观察、评测及发布

内部事件可投影到现有过程显示，默认界面只显示用户需要理解的进度和操作，不展示框架名、版本号、调试状态或防御性标语。完成判断来自真实结果和检查；用户在等待期间应能取消，原草稿不丢失。

每次运行有不可混淆的实现版本、模型/参数、任务、环境、费用来源和失败分类。统一协议上的同模型比较估计 harness 增益；各产品推荐配置的比较说明产品整体体验，两者分表。完整方法、公式、样本和阶段门见 [评测协议](2026-11-07-nautilus-harness-evaluation.md)。

逐阶段启用：隔离夹具 → 合成数据桌面 → 独立 Android 检查 → 既有 trial/模拟器代表流程 → 作者体验。新路径可按运行版本回退到旧入口，已开始运行用原实现结束；回退不删除新历史、不将未知写入重放。运行日志迁移遵守现有备份和停写规则，正式 App 更新依据实际影响决定，不为研究文档重建 APK。

## 9. 当前决定、待实验项与真实完成边界

已确认：源码复用优先、可靠循环先行、完整设计后分阶段实现、用强产品与实际数据比较效率、保持既有学习事实与安卓本机能力。

工程方案：循环与领域宿主分离；DeepSeek 是完整复用首选候选；源码固定版本；事件/回执恢复；显式继续；双轨评测；先用作品修改闭环产生用户价值。

待实验：最终循环依赖路线、Android 嵌入代价、压缩/重试/并发策略的最优参数、同模型接入四产品的真实可比性、真实费用可得性。这些不包装成已经实现或已经证明高效。

总体完成须 H1—H6 的合同、真实运行证据和对照数据齐备。设计完成、模拟工具通过、单个作品成功均不等于总体目标完成。

## 10. 核查来源

- DeepSeek：[host API 与循环](https://github.com/deepseek-ai/deepseek-harness/blob/fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159/packages/core/agent-loop/README.md)、[headless 组合夹具](https://github.com/deepseek-ai/deepseek-harness/blob/fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159/packages/test-support/agent-loop-testkit/src/index.ts)、[工具批次](https://github.com/deepseek-ai/deepseek-harness/blob/fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159/packages/core/tools/src/batch.ts)、[存储接口](https://github.com/deepseek-ai/deepseek-harness/blob/fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159/packages/session/session-persistence/src/index.ts)。
- Codex：[turn](https://github.com/openai/codex/blob/0768988e5563dd78a6802be5bdffc9cc3eceee09/codex-rs/core/src/session/turn.rs)、[retry](https://github.com/openai/codex/blob/0768988e5563dd78a6802be5bdffc9cc3eceee09/codex-rs/core/src/responses_retry.rs)、[recovery](https://github.com/openai/codex/blob/0768988e5563dd78a6802be5bdffc9cc3eceee09/codex-rs/core/src/session/daemon_recovery.rs)。
- OpenCode：[loop](https://github.com/anomalyco/opencode/blob/33460499968933f01445c0754bbaa86b524da25e/packages/ai/src/loop.ts)、[tool runtime](https://github.com/anomalyco/opencode/blob/33460499968933f01445c0754bbaa86b524da25e/packages/ai/src/tool-runtime.ts)。
- Anthropic：[long-running harnesses](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents)、[agent evals](https://www.anthropic.com/research/demystifying-evals-for-ai-agents)。这些是官方公开方法，不作为私有代码已复用的证据。
