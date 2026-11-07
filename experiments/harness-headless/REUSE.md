# 来源和证据

## 原包复用

- 官方仓库：[deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness)。源码审阅固定提交：`fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159`。
- 实际执行对象：npm 发布的 `@deepseek-ai/dsh-agent-loop` 及配套 `0.2.2-rc.1`，`@deepseek-ai/cordis` 为 `4.1.0`。发布包和所审源码提交分别标识，不仅凭版本号宣称二者构建内容完全一致。
- 许可证：DeepSeek core/Cordis 为 MIT；各传递依赖的许可证由 `package-lock.json` 及包内 LICENSE 标明。原包未修改，未将其代码拷入产品目录。
- 宿主装配参考：[公开 host API](https://github.com/deepseek-ai/deepseek-harness/blob/fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159/packages/core/agent-loop/README.md) 和 [service mounting fixture](https://github.com/deepseek-ai/deepseek-harness/blob/fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159/packages/test-support/agent-loop-testkit/src/index.ts)。`smoke.mjs` 适配其服务装配顺序，使用公开 `ctx.agents.create()`；未导入私有循环类或测试包。
- 本地新增只有脚本模型、合成工具、断言与报告；实际模型决策、生成质量、协议适配与持久化尚未接入。
- 保留上游许可于 [DeepSeek-LICENSE](DeepSeek-LICENSE)。

## 验证状态

2026-11-07：Linux x64 / Node 24.21.0 三项通过。工具往返使用2次脚本模型调用；坏参数先被上游 schema 校验阻止，反馈后修正共3次模型调用且只执行1次有效工具；执行中取消共1次模型调用，工具退出后记录 aborted/user 终态。原包21个依赖经 lockfile 固定；无付费请求，内存Session。

Android独立包 `com.nautilus.harnesscheck` 在 `Nautilus_S5_Check / emulator-5556` 的x86_64环境，以Node 24.22.1运行相同三项并通过。不是WebView模拟Node，不经过电脑服务；无INTERNET或生产App权限。原包1090个文件共7112977字节，入包前逐文件与已锁定依赖相同；完整目录打包，未修改上游对相对package.json的读取。原先单文件bundle方案因该读取路径失效而弃用。

Node宿主采用独立维护的 [fogtape/nodejs-mobile预发布24.22.1-0](https://github.com/fogtape/nodejs-mobile/releases/tag/v24.22.1-0)，源配方提交 `d4aedf536d035bf4eeab7a7a6e18b73d154d0ea5`，发布包SHA-256 `d6fd9f610fe5d81fede8f0d400c5a62723247725a19831835f15abf4f0604250` 已核对。它不是nodejs-mobile原仓库已发布的稳定24版本；原仓库现场最新发布仍是2024年的18.20.4。本试验不等于正式采用该fork作为生产依赖。

首个x86_64检查APK为44949155字节，其中libnode.so压缩后41716545字节/展开115709840字节；第一次运行含文件展开共4070ms，加载库40ms，三个案例分别202.241/55.119/27.665ms。宿主PSS从加载前35041KiB到执行后88964KiB，读取进程时VmHWM为205060KiB；PSS与RSS不可混加，单次模拟器观测不构成性能分布。这里的整个检查APK大小不是正式App精确增量，不能将含文件展开时间称为agent loop自身延迟。

宿主重启检查亦通过：明确结束旧进程后启动新PID，当前报告PID与存活进程一致，三项重新完成。增加了旧报告清除与分项计时；初次读报告碰到写入瞬间的空文件，随后读取同一次运行的完整结果，未因此重跑。该检查只证明宿主可重开，不证明先前agent执行恢复。完整合成数据见 [机器可读结果](results/2026-11-07-host-spike.json)。

待验：App实际模型配置的成功闭环、跨进程执行恢复/幂等回执、ARM64实际运行与真机、正式App包体和内存影响、维护/发布策略与真实模型对照。尚未完成H1全部阶段门。


## H1 模型协议桥与独立进程（11-07）

新增 `backend/app/harness_model.py`、`harness_process.py`、`harness_usage.py` 和 `bridge.mjs`。Python持有原ProviderConfig、单个ToolSession、原生签名/continuation、权限检查和真实工具回执；Node只使用固定模型路由与工具清单，消息及工具通过私有父子管道传送。取消等待实际HTTP流/工具退出；H1仅允许冻结前缀后的本轮工具追加，编辑/压缩/新系统消息明确拒绝，不静默忽略。没有改旧ToolSession或现有搜索行为；malformed JSON仍按旧协议失败，已修正的参数案例指合法JSON中的schema错误。

16项不同bridge检查通过（分批复用，未重复已通过项）：四种实际Python协议适配器的原生续传、签名、call ID保持；schema错误后修正；unknown/truncated不报成功；工具/模型流取消及启动前取消；撤权阻止结果和下一请求；前缀/系统消息/回执/step篡改拒绝。模拟API响应不代表真实服务账号验收。用量模块另有34项手算检查通过，区分未缓存/缓存/推理桶；缺失或矛盾计数不补零，不把失败调用排除在记录外。

用电脑现有默认 `deepseek-flash` 做一次真实合成请求，3891ms后在network_error结束，1个模型步骤、0次工具执行，凭据文件摘要不变，费用/用量未知。没有用此失败代表App的Openai/gpt-6.1-sol配置，也没有改网络/Provider设置或反复尝试相同失败。

手机另验证已安装只读native runner托管Node的独立进程方式，沿用项目Sync V3的部署模式；无CLI/shell工具或额外权限。x86_64模拟器中parent PID17035、child PID17092，三条脚本流均通过，子进程退出0。节点执行614ms；主进程PSS由35752到41578KiB，子进程采样RSS80015360字节、峰值RSS123764KiB。文件展开3034ms，总检查3663ms；这些是单次观测，不作性能分布或与JNI的严格配对比较。当前增量构建检查APK46758068字节，libnode压缩后41716545字节；APK容器大小不是正式App的精确增量。

**工程路线：继续直接复用DeepSeek原版循环，由Python作为业务/模型宿主，手机使用独立本机执行进程。** 正式发行仍须完成Node Mobile来源/构建与许可清单、ARM64及实际App验证；此次未把预发布二进制加入正式App。下一项H2执行日志、检查点与幂等回执。完整合成与失败数据见 [接线结果](results/2026-11-07-provider-bridge.json)。原v24不变，检查包已停止并回到原App。
