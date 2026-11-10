# 真实产品评测

[首轮 19 次尝试与原始数据](../results/2026-11-07-product-pilot/README.md)。运行目录为仓库根。正式对照协议见[评测设计](../../../docs/superpowers/specs/2026-11-07-nautilus-harness-evaluation.md)。合成 N 题需要现有 App 和棋盘检查工具；公共 P 题后续优先复用 [Harbor 现有适配器](https://docs.harborframework.com/agents/pre-integrated-agents)。

需要仓库 Python 环境、前端已安装的 Playwright 与可运行的 Chromium、原版 Node core、四个原生 CLI；版本见结果 manifest。MCP 工具进程单独使用安装了 `mcp==1.30.0` 的 Python。Codex 使用现有原生登录，Claude Code 默认沿用本机模型路由，两个 `*-deepseek` 路由仅在 App 的默认提供方为官方 HTTPS DeepSeek 时使用该提供方的凭据。凭据不写入命令参数或成绩。各 App 使用新建的空临时库。正式试用环境仅用于只读解析提供方。

```sh
export PYTHONPATH=backend
export PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH="$(command -v chromium)"
EVAL=experiments/harness-headless/evaluation
DATA=tmp/nautilus-trial-20260919
OUT="$(mktemp -d)"
NODE="$(command -v node)" # 选择与原版 core 兼容的 Node 24
MCP_PY="$PWD/tmp/harness-product-pilot/pyenv/bin/python"
OPENCODE="$PWD/tmp/harness-product-pilot/tooling/node_modules/.bin/opencode"
.venv/bin/python "$EVAL/pilot.py" --desktop-trial "$DATA" --node "$NODE" --mcp-python "$MCP_PY" --opencode "$OPENCODE" --product nautilus-legacy --product nautilus-core --product deepseek-harness --product codex --product claude-code --product opencode --out "$OUT/n01.jsonl"
.venv/bin/python "$EVAL/pilot.py" --desktop-trial "$DATA" --node "$NODE" --mcp-python "$MCP_PY" --opencode "$OPENCODE" --product claude-code-deepseek --product opencode-deepseek --out "$OUT/n01-routes.jsonl"
for product in nautilus-legacy nautilus-core; do
  .venv/bin/python "$EVAL/n06_app.py" --product "$product" --desktop-trial "$DATA" --node "$NODE" --artifacts "$OUT/candidates" > "$OUT/$product.json"
done
.venv/bin/python "$EVAL/n06_native.py" --desktop-trial "$DATA" --node "$NODE" --mcp-python "$MCP_PY" --opencode "$OPENCODE" --product deepseek-harness --product codex --product claude-code-deepseek --product opencode-deepseek --artifacts "$OUT/candidates" --out "$OUT/n06-native.jsonl"
python3 "$EVAL/analyze.py" experiments/harness-headless/results/2026-11-07-product-pilot/trials.jsonl
```

分析输入每行一个 trial。发布时给每行追加 `cohort`：首次为 `first`，诊断为 `diagnostic`，N01 替代提供方为 `alternate_route`。原生 N06 用宿主分派三个固定作品工具，每次最多八个准入调用、三次候选检查、240 秒主任务和 40 秒独立终验。Codex 的现行工具准入配置对应诊断行。N06 App 使用研究评分合同加载实际发布状态；正常代码路径的旧端与新端均通过同一 App 入口。N01 保留首轮原始严格评分，附加“答案含正确算式”指标仅供诊断。发布前核对候选与最终答案只含本次合成任务。

## 手机作品验收

[Android v26 结果](../results/2026-11-07-android-artifact-runtime.json)保留五次真实试验。正式 App 已提交状态的棋盘由独立脚本打开实际保存的学习室页面，逐项在设备上操作。未提交棋子场景使用普通输入框，验证旧版草稿、兼容状态投影和新版刷新。外部测量使用已授权的检查模拟器和该包自己的 WebView 转发端口；正式功能通过设备私有服务运行。前一条命令只对已保存的合成分支操作，后一条会从公开夹具新建合成分支并调用已配置的真实模型。

```sh
node experiments/harness-headless/android/check_published_board.cjs "$APP_CDP" "$SYNTHETIC_BRANCH" "$PUBLISHED_DIGEST"
node experiments/harness-headless/android/check_local_board.cjs "$APP_CDP" "$SYNTHETIC_SOURCE" "$SOURCE_ANSWER"
```

未提交状态的 DeepSeek 成功试验在隔离检查包内完成。测量中使用临时鉴权转发，将主请求交给官方 DeepSeek，在转发前检查合成备注标记和具体两枚棋子的状态是否出现在请求与工具结果中；原版种子棋盘由固定夹具提供。9 个主模型请求均通过，本机 App 自行运行循环、验证和发布。临时提供方已移除，原正式 App 的配置未动。


## N08 刷新后故障

[N08 报告与原始试验](../results/2026-11-07-curve-repair/README.md)保留首版及补充行为分。沿用上面的依赖和命令。App 用 `n06_app.py --case N08` 分别选择 `nautilus-legacy` / `nautilus-core`，原生四产品用 `n06_native.py --case N08`。每次用新的结果路径；配置版本、准入工具、原版/候选检查次数与墙钟上限在 `n08-suite.json`、`n08-native-suite.json` 中冻结。N08 原生组最多三次原版与候选合计的有效检查；Nautilus 新增诊断后的额度独立。补充评分离线重放保存的合成候选：

```sh
PYTHONPATH=backend .venv/bin/python experiments/harness-headless/evaluation/regrade_n08.py --node "$NODE" experiments/harness-headless/results/2026-11-07-curve-repair/candidates/*.json
```

## N05 从空白对话新建

先按本页顶部设置环境。下列入口在新建的临时数据库使用真实模型。四个外部客户端使用自己的原生循环和工具传输；每次输出应选择全新的文件。两个早期诊断配置保留了题面，当时的运行结果应从冻结记录读取；当前源码重新运行只测当前工具实现。

```sh
.venv/bin/python "$EVAL/n05_app.py" --product nautilus-core --desktop-trial "$DATA" --node "$NODE" --artifacts "$OUT/candidates"
.venv/bin/python "$EVAL/n06_native.py" --case N05 --plan-retry --product deepseek-harness --product codex --product opencode-deepseek --product claude-code-deepseek --desktop-trial "$DATA" --node "$NODE" --mcp-python "$MCP_PY" --opencode "$OPENCODE" --artifacts "$OUT/candidates" --out "$OUT/native-n05.jsonl"
```

同一份候选可离线重放，无需调用模型。取 [N05 存档](../results/2026-11-07-new-board/README.md) 中任一候选，设置 `CANDIDATE` 为其 JSON 文件路径。

```sh
python3 -c 'import json,sys; from pathlib import Path; print(json.dumps(dict(contract="N05/new-board-v1",parent_digest=None,candidate=Path(sys.argv[1]).read_text())))' "$CANDIDATE" | "$NODE" frontend/scripts/artifact-check/run.mjs
```

Android 的 `android/check_new_board.cjs` 使用同一套操作，参数为测试设备本地 WebView 的调试连接、已生成的合成对话 ID、发布摘要。它从空棋盘开始，使用实际学习室并在结束时清空棋盘。

## N07 只改撤销

用上方同一套环境运行 `n06_app.py --case N07` 并分别传 `--product nautilus-legacy` 和 `--product nautilus-core`。四个原生客户端运行 `n06_native.py --case N07`；加 `--structured` 单独测可直接提交数组的检查工具。两组都限制最多八次工具调用、三次实际检查、240 秒。

```sh
.venv/bin/python "$EVAL/n07_controls.py" --node "$NODE"
.venv/bin/python "$EVAL/regrade_n07.py" --node "$NODE" --candidates "$OUT/candidates" "$OUT/trials.jsonl"
```

N07 独立检查三手、四手、单手和空盘，各按可见棋子验证；再操作原作品的一手撤销、备注、讨论和刷新。App 的普通聊天额外使用实际回答携带的继承信息，旧备注与新版操作分别留在自己的草稿。首版按精确按钮名找“撤销”，行为复评也接受“撤销（退两手）”，只重放保存的相同候选。Android 的 `android/check_pair_undo.cjs` 可对已完成两手/单手测试的空棋盘补验触摸清空和跨版草稿，不发起模型请求。

## N10 长资料与结果压缩

从实际学习室选中临时知识库，在同一公开登记表和交班单中查找两站读数、修正差值和来源。App 模式包括旧执行器 `legacy`、不缩短 `full`、强制缩短 `window`、当前默认 `natural`，以及只为测量写入模型档案容量的 `known --context-size 30000`。六次开发配对的顺序记录在 `n10-pairs.json`。各原生客户端实际使用相同的 KnowledgeRun 搜索与受限读取。只有合成资料和原生客户端公开结果进入存档。

```sh
.venv/bin/python "$EVAL/n10_app.py" --mode natural --suite n10-dependent-suite.json --desktop-trial "$DATA" --node "$NODE"
.venv/bin/python "$EVAL/n10_native.py" --desktop-trial "$DATA" --mcp-python "$MCP_PY" --opencode "$OPENCODE" --product deepseek-harness --product codex --product opencode-deepseek --product claude-code-deepseek --out "$OUT/n10-native.jsonl"
.venv/bin/python "$EVAL/regrade_n10.py" experiments/harness-headless/results/2026-11-07-context-window/trials.jsonl
```

[逐次结果、统计及手机恢复](../results/2026-11-07-context-window/README.md)。正常桌面/Android 产品都受容量和预算门槛限制，强制对照是独立测量配置。

## N11 真实中断与受检作品

`n11-suite.json` 在通过的候选检查或正式选定写入后、工具回复前终止实际 App。另用 `completed` 测模型完成但 App 尚未发表；结果可按原摘要重复读取。App 使用隔离的临时库，正式试用只读解析模型配置。外部客户端保留自己的临时原生会话，使用持久化合成作品服务，未把数据库写入、客户端调用和实际浏览器检查混为一个计数。

```sh
.venv/bin/python "$EVAL/n11_app.py" --boundary verified --desktop-trial "$DATA" --node "$NODE" --artifacts "$OUT/candidates"
.venv/bin/python "$EVAL/n11_native.py" --product deepseek-harness --product codex --product opencode-deepseek --product claude-code-deepseek --desktop-trial "$DATA" --node "$NODE" --mcp-python "$MCP_PY" --opencode "$OPENCODE" --artifacts "$OUT/candidates" --out "$OUT/native.jsonl"
N11_RESULTS=experiments/harness-headless/results/2026-11-08-interrupted-work
.venv/bin/python "$EVAL/regrade_n11.py" "$N11_RESULTS/trials.jsonl" --reuse "$N11_RESULTS/behavior.jsonl" --node "$NODE" --candidates "$N11_RESULTS/candidates"
"$NODE" "$EVAL/preview_n11.mjs" "$N11_RESULTS/candidates/7e75fe343856a7c3227203d20f737944c3cef3c5c906a31dbf766c012f326546.json" "$OUT/recovered-board.html"
```

Codex 持久试验需要本机 bwrap 和已经可用的原生登录，保护账户文件并将会话保存在独立临时目录。Android 的 `android/check_interrupted_work.py` 只操作指定检查模拟器的 `.harnesscheck` 包；无 `--live` 使用合成提供方，真实试验只接受从标准输入传入的官方 DeepSeek 凭据。网页预览中的讨论由本机检查宿主接收。[结果与限制](../results/2026-11-08-interrupted-work/README.md)

## N12 中途撤权与纠正

用 `n12_app.py --desktop-trial "$DATA" --node "$NODE"` 复现：单次运行实际读取临时知识库，等引用登记后从设置断开，释放工具结果，再编辑原问题并观察两次模型请求。仅记录是否携带标记或旧问题。此次电脑实测沿用既有产品逻辑。[冻结题面](n12-suite.json) · [实测记录](../results/2026-11-08-n12-revocation.json)

## 所选资料与两步公开检索

N02 复用了已有正常资料回答、来源版本及外发检查。N03/N04 通过同一实际学习室任务，记录真实模型收到的诊断、原版工具结果的失败标记、来源、请求先后和最终答复。`public_search_trial.py --desktop-trial "$DATA" --node "$NODE"` 使用正常新策略；`--initial-reader` 可复现初次探测时的工具清单。只替换公开搜索服务的 HTTP 响应，保留真实 App / 工具 / 提供方调用。[资料和搜索结果](../results/2026-11-08-public-search/README.md) · [六题首次对照](../results/first-attempts.md)

`public_search_trial.py --suite n03-erratum-suite.json --desktop-trial "$DATA" --node "$NODE"` 使用另一条没有给出后续编号的题面。事实正确、实际先后与主动声明来源分别核对。已有真实样本；`replay_search_origins.py` 离线对照三份记录和冻结语料，无需模型或搜索服务。[真实记录与离线核对](../results/2026-11-08-public-search/README.md)

## N09 可调参数

空白学习室的 `n05_app.py --suite n09-suite.json` 和原件修正的 `n06_app.py --case N09-repair` 均使用已记录的正常 App 参数。两份发布作品可直接用 `N09/speed-distance-v3` 和现有桌面浏览器离线复评；原始评分、来源、预览及首轮失败均保留。[速度与路程](../results/2026-11-08-speed-distance/README.md)

## P01 公开任务

冻结的 Terminal-Bench 任务、文件校验值、镜像摘要和路由见 [p01-suite.json](p01-suite.json)。安装 Harbor 0.25.0 到单独的 Python 3.12 环境，校验发行 wheel；将已有项目 venv 的 site-packages 通过该隔离环境的 .pth 加在末尾以加载 Nautilus 依赖，不变更正式 App 依赖。在上游仓库检出冻结提交的任务目录并拉取对应镜像。Docker 和 Compose 负责独立任务环境，原版评分脚本还需要联网取得其声明的依赖。

以仓库根为工作目录。下列参数使用本机的实际路径。作业目录只放公开任务的临时记录；每个新测量使用独立作业名，保留首次失败。脚本会核对发行版本、任务树及镜像摘要。

```sh
export NAUTILUS_BENCH_TRIAL="$PWD/tmp/nautilus-trial-20260919"
export NAUTILUS_BENCH_NODE="/home/kingdom/.nvm/versions/node/v24.21.0/bin/node"
export NAUTILUS_BENCH_MCP_PYTHON="$PWD/tmp/harness-product-pilot/pyenv/bin/python"
export NAUTILUS_BENCH_OPENCODE="$PWD/tmp/harness-product-pilot/tooling/node_modules/.bin/opencode"
HARBOR_PY="$PWD/tmp/harness-harbor/venv/bin/python"
P01="$PWD/tmp/harness-harbor/terminal-bench/log-summary-date-ranges"
JOBS="$(mktemp -d)"
"$HARBOR_PY" experiments/harness-headless/evaluation/public_terminal_job.py oracle --task "$P01" --jobs "$JOBS"
# 产品名可选 nautilus、deepseek-harness、codex、opencode-deepseek、claude-code-deepseek。
"$HARBOR_PY" experiments/harness-headless/evaluation/public_terminal_job.py nautilus --task "$P01" --jobs "$JOBS"
python3 experiments/harness-headless/evaluation/public_terminal_results.py "$JOBS"
```

首次 5 个产品和一次 Oracle 均已有结果，普通阅读和复核无需重新调用模型。[成绩及范围](../results/2026-11-08-public-terminal/README.md)

原生工具组单独登记在 [p01-native-suite.json](p01-native-suite.json)，保留同一任务、镜像和官方评分，采用产品自己的容器内文件与终端工具。Codex、OpenCode、Claude Code 复用 Harbor 安装适配器；DeepSeek Harness 仅补原生 headless 启动适配。版本、模型、顺序、一次尝试和停止条件在首次调用前由 `9e49ff3` 冻结。原 Oracle 与 Nautilus 结果复用，不把新配置作为旧成绩的重试。

```sh
PYTHONPATH=backend:experiments/harness-headless/evaluation "$HARBOR_PY" \
  experiments/harness-headless/evaluation/public_terminal_native_job.py codex \
  --task "$P01" --jobs "$JOBS" --desktop-trial "$NAUTILUS_BENCH_TRIAL"
python3 experiments/harness-headless/evaluation/public_terminal_native_results.py "$JOBS"
```

其他入口为 `opencode-deepseek`、`claude-code-deepseek`、`deepseek-harness`，每个入口拒绝覆盖同名作业。`--prepare-only` 仅验证冻结任务／镜像与配置。原始作业留在本机 `tmp`，包含客户端会话，不直接提交；导出器只保留评分、计数、时间和用量，真实账单未知。首次结果用于记录可用性，不做单题排名；已有成绩不需重跑。[H5 汇总](../results/h5-comparison.md)

安装环境有问题时可显式加 `--local-assets <目录>`：目录内的 `manifest.json` 按文件名列出 `sha256` 和 `bytes`，对应 `codex`／`codex-code-mode-host`／`rg`、`opencode`、`claude` 或 `node`／`dsh.tar.gz`。只上传发行程序，检查摘要和实际 `--version` 后才运行模型；Codex 还检查执行宿主启动。该方式不导入桌面目录或个人配置。Codex 仅携带本机所选 Responses 服务地址与对应凭据，不带入 hooks／rules；非官方地址的后端模型快照仍未知。安装变化、拒绝的版本和适配错误须保留为独立记录，不能覆盖失败成绩。[本次原生工具记录](../results/2026-11-11-native-terminal/README.md)

### H5 学习室修改旧作品的配对

预登记在 `artifact-pairs.json`，题目、顺序、评分及停止条件固定在本地提交 `5c7b8f4`。查看结果无需付费调用。用以下命令可从保留的十二行原始记录重新计算配对差和按题重采样的区间。[结果及适用范围](../results/2026-11-08-artifact-pairs/README.md)

```bash
python3 experiments/harness-headless/evaluation/analyze_artifact_pairs.py experiments/harness-headless/results/2026-11-08-artifact-pairs/trials.jsonl
```

[用编号选取的六次比较](../results/2026-11-08-receipt-choice/README.md)沿用上轮六次新入口的基线。两个采集时段不是交错随机分配。可在仓库根目录离线重算。

```bash
python3 experiments/harness-headless/evaluation/analyze_receipt_choice.py experiments/harness-headless/results/2026-11-08-receipt-choice/trials.jsonl
```

[原版异常定位的三次实测](../results/2026-11-08-source-location/README.md)分别对齐上两批同题控制，仅有一道开发题。桌面和 Android 模拟器检查、模型实际收到的位置以及作品独立成绩分开记录。在仓库根目录可离线重算。

```bash
python3 experiments/harness-headless/evaluation/analyze_source_location.py experiments/harness-headless/results/2026-11-08-source-location
```

### 学习教练恢复

[实测与工程证据](../results/2026-11-08-coach-recovery/README.md)包含正常 API、已完成与未完成的真实进程中断、清除/备份和来源失效、Android 独立检查。原始真实尝试含一次结构化空正文。运行真实提供方夹具时，使用 `PYTHONPATH=backend:backend/tests .venv/bin/python experiments/harness-headless/evaluation/coach_runtime.py --desktop-trial <试用目录> --node <Node路径>`；`--structured` 选择结构化合同。日常查看结果无需再请求模型。

[单题讨论结果](../results/2026-11-08-discussion-recovery/README.md)包含脚本与真实提供方的旧／新样本，以及恢复、清除、同步和模拟器检查。夹具 `discussion_runtime.py` 从正常验证、提交、评分和讨论入口运行；加 `--structured --node <Node路径>` 运行结构化对照。真实调用另需 `--live --desktop-trial <试用目录>`，阅读已有成绩不需要模型请求。

[首批独立保留题](../results/2026-11-08-holdout/README.md)已完成 20 次正式运行。H01 使用正常学习室或四个原生 CLI 提交词卡作品，由独立浏览器评分；H02 使用本轮真正送达的资料行段核对可导入的排课答案。查看配对差、等待、失败和工具次数可运行 `python3 "$EVAL/analyze_holdout.py" experiments/harness-headless/results/2026-11-08-holdout`。运行入口 `holdout_study.py` 使用登记清单，只向新的结果目录写入；已有首次样本不需要重测。

[作品状态与工具范围实验](../results/2026-11-08-artifact-policy/README.md)使用开发题和真实 App 两种合同。每个任务、重复编号、版本的组合只运行一次。配对统计和事后复评分开记录；运行 `python3 "$EVAL/analyze_artifact_policy.py" --combined experiments/harness-headless/results/2026-11-08-artifact-policy` 可以直接查看全部观察，无需调用模型。重现单个研究批次应检出该批登记时的版本。电脑强制终止夹具 `artifact_policy_recovery.py --node <Node路径>` 使用脚本提供方。

### 合同16／17指导修正的新任务登记

[G01登记](artifact-guidance-study.json)固定学习清单回收站题面、原件、独立评分、执行依赖及最多四个名额，顺序为16→17、17→16。实验版零分在当前组末停，评测异常立即停，连续两次基础设施失败停；每个已启动名额保留，不重试或换目录补跑。模型只获得原作品、用户题面和正常工具，独立评分与控制实现不会送入模型。除最终产物，还保存已派发的检查参数／错误、实际浏览器检查计划／回执及受检候选；实际费用未知。

11-11已完成一正三反评分校准、脚本停测／轨迹保存／配置冻结和无模型准入，[现有证据](../results/2026-11-11-guidance-registration.json)可复用。以下命令仅检查文件、产品、提供方和浏览器可用性，不请求模型：

```bash
PYTHONPATH=backend:experiments/harness-headless/evaluation .venv/bin/python \
  experiments/harness-headless/evaluation/artifact_guidance_study.py \
  --desktop-trial tmp/nautilus-trial-20260919 \
  --node /home/kingdom/.nvm/versions/node/v24.21.0/bin/node --preflight
```

实际执行时将`--preflight`替换为`--output tmp/harness-guidance-study`，该操作会请求真实模型。结果目录必须尚不存在，`starts.jsonl`先登记名额，`trials.jsonl`保存完成结果；中断后的已启动名额不得重新抽样。按登记报告每次结果、每组差值、每版平均等待／失败调用和每份合格产物耗时；不为两组单任务编造总体区间或价格。[G01真实首组](../results/2026-11-11-guidance-study/README.md)现已完成：两版交付各0/1，实验版未检查／提交，已按规则停止，第二组不得继续启动。16的标签页入口还揭示评分器role／名称限制，原分保留，后续使用前须修正；不要把行为评分失败误写为空页缺陷。本次不修改App或发布Android包。
