# P01 · 公开日志任务的首次对照

采用 Harbor 0.25.0 和 Terminal-Bench 的 `log-summary-date-ranges`。题目要求把固定日期范围内的日志按严重程度汇总为 CSV。原仓库提交、任务树、题面、两份评分文件和容器镜像均已固定。六条 Harbor 运行记录的任务校验值相同。官方 Oracle 在独立容器中通过两项检查，用于确认环境可评分，不计入产品成绩。[冻结配置](../../evaluation/p01-suite.json) · [上游任务](https://github.com/laude-institute/terminal-bench-2/tree/2fd12b88aafdd04a52c298e3940bcb189f9766d6/log-summary-date-ranges) · [Harbor 安装](https://docs.harborframework.com/getting-started/installation)

每个产品一次。Nautilus 使用实际 Python Provider、持久回执、原版 DeepSeek 循环和本次专用的容器终端工具。DeepSeek Harness 使用原生 headless/Cordis，Codex CLI、OpenCode、Claude Code 使用原生 CLI/MCP。终端命令交给 Harbor 的任务容器，工具只返回退出码与有限的标准输出、错误输出。模型凭据由主机一侧持有。这个入口仅在评测目录，正式 App 没有终端权限。公共题的提交依据是官方评分器在容器里读到的最终文件。此次按上游任务的 shared 模式评分，没有另外设置对抗性独立评分容器。

| 入口 | 官方分 | 通过检查 | 到达容器的命令 | Agent 秒数 | 端到端秒数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Oracle 环境核对 | 1 | 2/2 | — | 17.514 | 52.098 |
| Nautilus | 1 | 2/2 | 4 | 10.700 | 51.152 |
| DeepSeek Harness | 0 | 0/2 | 0 | 56.278 | 97.299 |
| Codex CLI | 0 | 0/2 | 2 | 35.318 | 71.376 |
| OpenCode | 1 | 2/2 | 3 | 11.971 | 47.617 |
| Claude Code | 1 | 2/2 | 5 | 18.415 | 56.531 |

Nautilus 的 5 次模型请求报告 35,840 输入、27,392 缓存、1,393 输出 tokens。OpenCode 的 Agent 阶段比 Nautilus 多 1.271 秒，包含环境和评分的全程反而少 3.535 秒。一次任务不足以区分稳定的速度差异。Codex 请求 GPT-6.1 Sol（medium）；Nautilus 和另外三款配置 DeepSeek Flash，OpenCode、Claude 和 DeepSeek Harness 的协议、默认提示、缓存与推理设置各异。只有 Claude 返回客户端费用估算，真实账单全部未知。各产品原始计量单位按各自字段保留。[逐次分数、时间及用量](trials.json)

Codex 的两个容器命令均退出成功，但评分时要求的报告不存在。DeepSeek Harness 首次完成了 CLI 会话，没有命令到达任务容器；首次轨迹没有保留模型拒绝或没选工具的充分原因。随后只用本地脚本响应核对同一原生配置：终端工具确实出现在请求中，指定的一条命令经过连接，返回值进入下一步，原生结果事件报告成功。这不补记首轮成绩，也不证明付费样本未调用的原因。[无付费模型的接入记录](dsh-admission.json)

本表比较共享终端工具下的原生客户端。本机 Harbor 发行包含 Codex、OpenCode 和 Claude Code 的安装型 adapter；本次为使工具范围一致并将模型凭据保留在主机，使用既有 Cordis/MCP 入口。各产品使用全部自带工具时的结果、重复成功率、跨题区间与效率排名仍未知。学习室六题的原有观测单独保留。[学习室首次对照](../first-attempts.md)
