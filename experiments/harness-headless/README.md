# DeepSeek headless core 可行性试验

H1/H2 的隔离试验，直接运行固定的官方 npm core 包。`smoke.mjs`使用脚本模型和内存Session；Python桥检查使用隔离学习库，循环、工具校验/执行、Session和检查点策略来自原包。电脑trial与Android v30均已接原版循环、原作品诊断、局部编辑、独立新建和受检发布。真实模型配对和四产品运行见[首轮评测](results/2026-11-07-product-pilot/README.md)。

```sh
npm ci --ignore-scripts --no-audit --no-fund --registry=https://registry.npmjs.org
node smoke.mjs --output /absolute/path/to/report.json
```

测试工具往返、坏参数反馈后修正、正在执行的工具取消。命令失败应返回非零；输出记录事件类型、模型调用次数、终态与实际运行环境。`elapsed_ms` 仅是本机脚本模型试验耗时，不代表真实模型速度或产品效率。

需要支持这些上游包的 Node 宿主。具体已验版本和结果见 [复用记录](REUSE.md)。无 CLI、shell、文件工具或 JSONL 存储插件；模型密钥和现有 App 设置不参与。依赖安装禁用生命周期脚本，lockfile 保留完整性摘要。

当前桌面与x86_64安卓独立宿主三项通过，检查宿主重启通过。四协议Python桥与独立Android子进程也已有工程证据，见复用记录；H2新增持久日志/回执和真实进程终止恢复检查；内存smoke与持久恢复证据分别记录，均不代表真实模型质量或生产可用。

## Android 独立检查

`android/` 是独立包 `com.nautilus.harnesscheck`，不与正式应用共享身份、文件或凭据，没有网络权限。下载固定预发布Node Mobile运行库并校验摘要，编译一个JNI入口，保留原npm目录结构；不是把Node包放进WebView。版本、来源与实际通过范围见 [REUSE.md](REUSE.md)。

```sh
python3 experiments/harness-headless/android/prepare.py --abi x86_64
# 使用项目现有JDK 21、Android SDK及Gradle 9.6.1环境
gradle -p experiments/harness-headless/android assembleDebug
```

APK路径从 `android/build/outputs/apk/debug/output-metadata.json` 的 `outputFile` 读取。只安装到明确的检查模拟器；启动 `com.nautilus.harnesscheck/.MainActivity`。应用私有 `no_backup/report.json` 保存三个案例结果，`host.json` 保存当前PID、加载/执行/展开时间及PSS，失败写入 `host-error.txt` 或 `native.log`。每次进程启动清除旧报告，检查者仍须验证报告PID等于当前进程，避免把旧结果当本次成功。

只支持每个进程调用一次 `node::Start()`；重做宿主启动检查需停止此独立包进程再打开。原学习App不参与测试。`--abi arm64-v8a` 可准备对应库，但目前实际运行证据仅覆盖x86_64模拟器。


## Python 模型与工具桥

`bridge.mjs` 仍使用原版循环；`backend/app/harness_model.py` 保留现有四种协议的ToolSession，不向Node传密钥或提供方原生不透明块。`harness_process.py` 使用专属父子管道，无监听端口。通过`harness_stream.py`可接既有聊天入口，需要宿主提供实时权限检查、工具验证/执行函数和步骤预算。

```sh
PYTHONPATH=backend .venv/bin/python -m pytest backend/tests/test_harness_bridge.py backend/tests/test_harness_usage.py
```

新环境运行前安装固定npm依赖，并用 `NAUTILUS_HARNESS_NODE` 指向可用Node；缺运行条件时集成检查会明确skip，不算通过。已执行的有效证据无需因交接重跑。

安卓另打包只读 `libharness_runner.so`。以 `--ez subprocess true` 启动检查Activity时，Node在独立进程运行，结果中的Node PID须与Java宿主PID不同；默认JNI模式保留作原可行性证据。正式App v25已沿用同一只读native runner；见下文实际App恢复检查。

## 持久化与恢复

`persistence.mjs`实现原版SessionPersistence的公开后端接口，复用上游检查点策略与恢复尾部修复。Python journal把事件、协议快照及本地写入回执放在学习库058内，沿用工作区锁；重开不执行模型/工具，`resume_journal(continue_authorized=True)`是明确继续入口，调用方必须重新核实实时scope及冻结binding。仅宿主批准的可持久正文可进入journal，当前图片输入拒绝持久复制。

`backend/tests/test_harness_recovery.py`启动真实Python+Node进程组并SIGKILL，随后从同一隔离库重新打开。其他合同检查位于`test_harness_journal.py`、`test_harness_purge.py`、`test_harness_import.py`。首次跨端快照排除journal；本机保全备份保留它，但参与已授权内容清除。普通聊天已使用来源引用和领域预算检查点，初始消息/资料正文从既有权威记录重建；成功提交后清理临时恢复正文。手机持久恢复已有v25的独立设备检查；安卓作品检查桥继续实施。

## 电脑试用接线

`NAUTILUS_HARNESS_NODE=/absolute/path/to/node`启动后，为普通聊天、外部搜索和知识库启用原版循环；未配置时保留旧入口，原生内置搜索仍走原协议专用路径。代码中脚本路径固定为本目录`bridge.mjs`，不从模型或请求选择可执行文件。已有trial launcher已设置Node24.21.0；省略设置的新进程不默认启用。

`SearchToolset`同时供旧循环与新循环使用，保持既有搜索/知识库额度、去重、URL及外发批准。只有显式声明`concurrent_safe=True`的纯读取可加入原版并行池；其他工具形成原版独占屏障。`harness_stream`复用ProviderChunk/GenerationRecorder，SSE仍只是AiRunManager的订阅者；模型终止未确认时不会输出成功/协议归档。

当前普通聊天已开启引用journal，并用实际App记录验证了重新打开与明确继续；用户端保存/呈现语义尚待选择，续跑端点和入口仍未交付。图片、老师对话与原生搜索专用路径仍分开接入。配置、通过范围和旧失败见[复用记录](REUSE.md)。

`conversation_prompt.py`共用实时与恢复的prompt组装；`harness_conversation.py`将执行绑定到现有owner/run；`harness_references.py`只解析宿主登记的精确引用。知识库恢复核对连接/当前选择及原始字节摘要，游标仅存版本ID和查询摘要。`knowledge-sources/2`要求可持久撤权fence，不把缺少该合同的早期实验记录当作等价权限。明确继续保留已消耗工具额度和模型尝试；未完成模型步骤可补一次，完整违规步骤不能借此越过预算。

## N06 棋盘修改的工程试跑

从项目根运行，沿用现有前端依赖、Chromium 和固定的原版 core 包。自装 Chromium 时设置 `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH`。默认使用故意损坏“重新开始”的脚本模型，返回逐步检查结果和选定版本。只使用公开棋盘，浏览器草稿在临时上下文中。

```sh
PYTHONPATH=backend .venv/bin/python experiments/harness-headless/n06.py
```

真实配置通过 `--live` 运行，使用 `N06_PROTOCOL`、`N06_BASE_URL`、`N06_MODEL`、`N06_API_KEY`。工具和评分器由宿主固定，每次最多9个模型步骤、3次浏览器检查、240秒。选定候选只产生评测输出；带有本地Chromium和前端依赖的电脑聊天已接通实际候选检查与回答发布，见REUSE中H3发布一节。N06独立评分器的格子、重开及旧版检查只适用于冻结的公开棋盘。

## Android 实际 App 的进程恢复检查

在项目根目录使用既有安卓构建环境和已验证的网页目录，为 `runtime` 指定 `-PruntimeAbi=x86_64 -PruntimeCheckSuffix=.harnesscheck` 后构建 `:runtime:assembleDebug :runtime:assembleDebugAndroidTest`。在测试模拟器 `install -r` 两个 APK。在 ADB 服务所在主机执行：

```sh
python experiments/harness-headless/android/check_app_recovery.py --serial emulator-5556
```

可用 `--adb` 指定平台工具。脚本只访问独立 `.harnesscheck` 包和临时合成模型。它打开空对话，等模型实际收到作品读取结果后结束应用进程，再打开同一回答并验证幂等。随后 instrumentation 根据同一日志主动续跑并返回合成结果；正式聊天的续跑呈现仍待作者选择。发布包不包含这个测试入口。

## 从空白对话新建棋盘

N05 使用正式聊天、原生外部客户端、实际 Chromium/WebView 和独立八组操作。逐次结果、成本观察和运行限制见[N05 实测](results/2026-11-07-new-board/README.md)，运行方式见[评测入口](evaluation/README.md)。

## R12 压缩边界试跑

`r12-boundaries.mjs` 直接使用上游 Session 与压缩包，不改变 App 配置。使用 Node 24、已安装的本项目依赖，在临时目录安装固定版本即可复现。

```sh
R12_PACKAGES="$(mktemp -d)"
npm install --prefix "$R12_PACKAGES" --ignore-scripts @deepseek-ai/dsh-compaction@0.2.2-rc.1
node experiments/harness-headless/r12-boundaries.mjs "$R12_PACKAGES/node_modules/@deepseek-ai/dsh-compaction/lib/index.js"
```

[工程结果](results/2026-11-07-compaction-boundaries.json)记录成组截断、来源引用、重新载入与重复调用 ID 反例。完整 R12 仍需应用内的回执、授权和原生协议历史重建。

N10 已在真实 App 及四个原生客户端运行；R12 已把较早工具结果的压缩和取回接进桌面及 Android，详见[运行结果、配对统计与限制](results/2026-11-07-context-window/README.md)。

N11 原生会话重开、App 逐调用回执恢复及本地可交互结果见[中断作品](results/2026-11-08-interrupted-work/README.md)；公开答复版本仍待作者决定。
