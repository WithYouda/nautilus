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
