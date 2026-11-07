# 来源和证据

## 原包复用

- 官方仓库：[deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness)。源码审阅固定提交：`fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159`。
- 实际执行对象：npm 发布的 `@deepseek-ai/dsh-agent-loop` 及配套 `0.2.2-rc.1`，`@deepseek-ai/cordis` 为 `4.1.0`。发布包和所审源码提交分别标识，不仅凭版本号宣称二者构建内容完全一致。
- 许可证：DeepSeek core/Cordis 为 MIT；各传递依赖的许可证由 `package-lock.json` 及包内 LICENSE 标明。原包未修改，未将其代码拷入产品目录。
- 宿主装配参考：[公开 host API](https://github.com/deepseek-ai/deepseek-harness/blob/fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159/packages/core/agent-loop/README.md) 和 [service mounting fixture](https://github.com/deepseek-ai/deepseek-harness/blob/fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159/packages/test-support/agent-loop-testkit/src/index.ts)。`smoke.mjs` 适配其服务装配顺序，使用公开 `ctx.agents.create()`；未导入私有循环类或测试包。
- 首次smoke只新增脚本模型、合成工具、断言与报告；后续Python协议桥与持久适配见下文。真实质量和正式入口仍单列。
- 保留上游许可于 [DeepSeek-LICENSE](DeepSeek-LICENSE)。

## 验证状态

2026-11-07：Linux x64 / Node 24.21.0 三项通过。工具往返使用2次脚本模型调用；坏参数先被上游 schema 校验阻止，反馈后修正共3次模型调用且只执行1次有效工具；执行中取消共1次模型调用，工具退出后记录 aborted/user 终态。原包21个依赖经 lockfile 固定；无付费请求，内存Session。

Android独立包 `com.nautilus.harnesscheck` 在 `Nautilus_S5_Check / emulator-5556` 的x86_64环境，以Node 24.22.1运行相同三项并通过。不是WebView模拟Node，不经过电脑服务；无INTERNET或生产App权限。原包1090个文件共7112977字节，入包前逐文件与已锁定依赖相同；完整目录打包，未修改上游对相对package.json的读取。原先单文件bundle方案因该读取路径失效而弃用。

Node宿主采用独立维护的 [fogtape/nodejs-mobile预发布24.22.1-0](https://github.com/fogtape/nodejs-mobile/releases/tag/v24.22.1-0)，源配方提交 `d4aedf536d035bf4eeab7a7a6e18b73d154d0ea5`，发布包SHA-256 `d6fd9f610fe5d81fede8f0d400c5a62723247725a19831835f15abf4f0604250` 已核对。它不是nodejs-mobile原仓库已发布的稳定24版本；原仓库现场最新发布仍是2024年的18.20.4。本试验不等于正式采用该fork作为生产依赖。

首个x86_64检查APK为44949155字节，其中libnode.so压缩后41716545字节/展开115709840字节；第一次运行含文件展开共4070ms，加载库40ms，三个案例分别202.241/55.119/27.665ms。宿主PSS从加载前35041KiB到执行后88964KiB，读取进程时VmHWM为205060KiB；PSS与RSS不可混加，单次模拟器观测不构成性能分布。这里的整个检查APK大小不是正式App精确增量，不能将含文件展开时间称为agent loop自身延迟。

宿主重启检查亦通过：明确结束旧进程后启动新PID，当前报告PID与存活进程一致，三项重新完成。增加了旧报告清除与分项计时；初次读报告碰到写入瞬间的空文件，随后读取同一次运行的完整结果，未因此重跑。该检查只证明宿主可重开，不证明先前agent执行恢复。完整合成数据见 [机器可读结果](results/2026-11-07-host-spike.json)。

首次宿主试验时的待验项包括App实际模型、新增执行恢复、ARM64/真机与发布成本；后续协议桥和桌面恢复进展以下文为准，手机持久恢复和正式依赖仍未验收。


## H1 模型协议桥与独立进程（11-07）

新增 `backend/app/harness_model.py`、`harness_process.py`、`harness_usage.py` 和 `bridge.mjs`。Python持有原ProviderConfig、单个ToolSession、原生签名/continuation、权限检查和真实工具回执；Node只使用固定模型路由与工具清单，消息及工具通过私有父子管道传送。取消等待实际HTTP流/工具退出；H1仅允许冻结前缀后的本轮工具追加，编辑/压缩/新系统消息明确拒绝，不静默忽略。没有改旧ToolSession或现有搜索行为；malformed JSON仍按旧协议失败，已修正的参数案例指合法JSON中的schema错误。

16项不同bridge检查通过（分批复用，未重复已通过项）：四种实际Python协议适配器的原生续传、签名、call ID保持；schema错误后修正；unknown/truncated不报成功；工具/模型流取消及启动前取消；撤权阻止结果和下一请求；前缀/系统消息/回执/step篡改拒绝。模拟API响应不代表真实服务账号验收。用量模块另有34项手算检查通过，区分未缓存/缓存/推理桶；缺失或矛盾计数不补零，不把失败调用排除在记录外。

用电脑现有默认 `deepseek-flash` 做一次真实合成请求，3891ms后在network_error结束，1个模型步骤、0次工具执行，凭据文件摘要不变，费用/用量未知。没有用此失败代表App的Openai/gpt-6.1-sol配置，也没有改网络/Provider设置或反复尝试相同失败。

手机另验证已安装只读native runner托管Node的独立进程方式，沿用项目Sync V3的部署模式；无CLI/shell工具或额外权限。x86_64模拟器中parent PID17035、child PID17092，三条脚本流均通过，子进程退出0。节点执行614ms；主进程PSS由35752到41578KiB，子进程采样RSS80015360字节、峰值RSS123764KiB。文件展开3034ms，总检查3663ms；这些是单次观测，不作性能分布或与JNI的严格配对比较。当前增量构建检查APK46758068字节，libnode压缩后41716545字节；APK容器大小不是正式App的精确增量。

**工程路线：继续直接复用DeepSeek原版循环，由Python作为业务/模型宿主，手机使用独立本机执行进程。** 正式发行仍须完成Node Mobile来源/构建与许可清单、ARM64及实际App验证；此次未把预发布二进制加入正式App。下一项H2执行日志、检查点与幂等回执。完整合成与失败数据见 [接线结果](results/2026-11-07-provider-bridge.json)。原v24不变，检查包已停止并回到原App。

## H2 执行存储与中断恢复首片（11-07）

直接加载原版`@deepseek-ai/dsh-session-persistence`与`dsh-session-checkpoint-policy` 0.2.2-rc.1。`persistence.mjs`仅实现公开存储接口，复用原校验器及模型/工具前检查点；`ctx.agents.resume()`仍由原包关闭中断尾部。Python用自己的原生ToolSession快照与领域回执恢复提供方历史，原包合成的unknown结果不能覆盖已提交事实。恢复首个core前缀只用于随后顺序校验，不拷入提供方请求，不重构或丢弃opaque签名。

新增迁移058的3张设备本地表，117表/1052列；FULL事务、已有工作区内核锁及每次写入权epoch。序号追加只接受下一位置，事件不可更新；坏摘要、配置/权限变化或清除均阻止恢复。事务工具的业务写与回执原子提交，操作键绑定运行/工具版本/领域操作及参数摘要；非事务外部写的未确认效果不盲重放。工具尝试在执行前记账，失败/中断模型步骤保留且未知usage不补零。最终正文已存但子进程未送finish时，宿主可恢复原正文，不再调用模型。

真实进程检查使用`test_harness_recovery.py`：每例启动Python父进程及原版Node子进程，实际SIGKILL整个进程组，再从同一隔离库重新打开。9例覆盖写入前、事务中、写入已提交未回传、4协议续传、外部效果未知、部分模型输出、最终完成输出；明确继续前零新模型请求；已提交合成领域效果只有1条。活跃父进程的工作区锁不可被第二宿主取得，退出后才释放。四协议保留实际Python适配器的签名和原生历史；API响应仍是合成夹具，不是四家真实账户验收。

日志合同9项通过，含原版模型/工具检查点落库在副作用之前、存储失败阻止执行、写入权/序号、不批准正文、清除fence、操作键参数冲突、恢复重查和取消迟到结果。清除入口5项通过，覆盖普通对话删除、managed范围、讨论/资料派生闭包、owner隔离及已登记实际备份；修复备份递归扫描把同后缀锁目录当数据库的具体失败。恢复候选1项检查涵盖干净副本允许、旧running正文回滚拒绝、保留purged标记篡回正文仍拒绝；现有恢复比较纳入三张执行表，检查本身不写候选或原库。首次导出快照和迁入阶段都剔除3张执行表，2项检查证明原库保留、跨端副本正文消失和学习原件不变；迁入阶段在备份/升级前过滤，旧版升级1项通过。

受影响bridge16项重新通过，schema/registry36项已有有效证据，未改用量34项不重跑。检查分批执行，只在代码修改影响原证据时重验；机器可读范围见[结果](results/2026-11-07-persistence-recovery.json)。没有付费模型请求、真实学习数据迁移、App构建或发布。

边界：本片仅支持获准持久正文，当前图片上下文拒绝持久复制；正确source refs由宿主建立，不能靠字符串检索补猜。只读核对电脑trial仍050，v24正式入口没有替换；工具目前串行，H2运行状态/过程投影、读取调度与预算/真实外发批准边界未完成。Android尚未运行本片恢复；正式Node依赖、ARM64、作品反馈、真实模型质量与四强产品效率对照仍待后续。

## H2 调度、过程及实际聊天入口（11-07）

复用原版tools/batch的rolling pool、exclusive barrier与模型顺序结果提交，没有自写调度器。宿主只开放显式安全读取（上限由宿主给定，默认4）；写入及现有搜索/知识库依旧独占，保留外发等待释放ProviderLease和暂停截止时间的原语义。宿主同时拒绝冲突/超额并发，取消停止原版池的补充派发并等待已开始调用退出。冻结工具清单只允许按领域额度/拒绝缩小，不扩权；重复同一无效调用两次后留一个关闭工具的解释步骤，忽略预算的额外调用不会执行。

`harness_stream.py`把真实模型delta、工具开始/结果和明确完成映射到既有ProviderChunk/GenerationRecorder；AiRunManager继续管理SSE重连、幂等提交、取消和回答版本。工具schema预检拒绝也显示实际失败事件；搜索/知识库使用其原有安全metadata，不复制私有原文到过程记录。主应用以`NAUTILUS_HARNESS_NODE`显式启用，运行快照记录executor/adapter2；没有改标题/界面或另建会话管理器。原生内置搜索保留原协议路径。

SearchToolset机械提取旧external_stream中的政策/工具执行，旧loop也使用同一实现。新增9项工具集检查通过；兼容选集共有18通过（含这9项）、7失败。7项逐项用提取前HEAD原函数对照复现：4项knowledge旧cfg缺idle_timeout_seconds、2项模拟响应错误依赖额度耗尽后的非空tools、1项unknown-tool期望failed但原finish为not_used。它们没有被本次改成另一套规则，不能将该选集报告成全部通过。

新增调度5项、流投影4项、实际App入口6项通过。App用当前ProviderConfig与实际API/SSE/本地知识库文件，模型/搜索HTTP为合成传输；覆盖普通回答与搜索、单份工具过程、重复提交、批准仅一次/错误digest/不同owner、拒绝、取消、撤权/资料清除、不可变知识版本/分支引用和清除后不重现。新增知识库检查最初因后台标题/建议混进回答请求序列失败；只隔离这些非stream夹具后，原断言通过。受影响bridge16项与9例真实SIGKILL恢复通过；上轮未变日志/清除/导入证据复用。冻结配置更新为adapter2，旧实验配置不能被当作同一配置自动恢复。

电脑trial原先已停止，学习库050；通过既有升级工具到058，自动前后备份均完整，完整性/FK通过，111张旧学习表全部原字段值逐项比对一致，主库行数保持。已启动原launcher并配置Node24.21.0，0.0.0.0:8018/5188服务及网页正常，现有构建资源字节一致，现场WSL地址172.17.253.105。没有创建试用对话、真实模型调用、网页重建或APK交付。

**仍未完成：** 当前App中的源资料运行使用内存执行，不额外持久保存私有工具原文；源引用重建、领域预算持久化、App明确继续与Android持久恢复后续接线。因此不能把独立恢复用例等同用户已可点击续跑。作品反馈闭环、真实模型质量、正式移动端依赖及四强产品效率对比仍待后续。详细范围见[接线结果](results/2026-11-07-runtime-wiring.json)。
