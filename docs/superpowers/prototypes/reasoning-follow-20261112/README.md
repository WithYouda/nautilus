# 思考过程滚动与收起 · 交互审阅稿

2026-11-12 开始制作，11-13 完成审阅稿。作者要求先看可视化效果，未授权将本稿直接移植到正式 App。

本稿用预设片段独立演示生成中的滚动与完成后的折叠，不发模型请求，不读写试用数据。棋盘仅展示布局，不实现对弈规则。正式前后端、试用服务、APK 均未改动。

## 查看

在仓库根目录运行：

```sh
.venv/bin/python -m http.server 5195 --bind 0.0.0.0 --directory docs/superpowers/prototypes/reasoning-follow-20261112
```

本轮 WSL 地址为 `172.17.253.105`，打开 <http://172.17.253.105:5195/>；`?state=done` 可直接查看完成态。上方可以切换手机/桌面宽度、播放生成、查看完成与重新播放。

## 交互与确认边界

- 作者明确要求：生成期间自动跟随最新思考；回答正常输出完后，所有思考与工具步骤自动收起，用户点击后才查看。正式 App 仍待审阅后实施。
- 本稿建议：生成时思考框最大高度手机 230px、桌面 250px，顶部轻微渐隐，底部完整显示；向上滚动暂停跟随，“回到最新”恢复，不抢回用户的阅读位置。
- 本稿建议：成功回答下只保留“思考与工具 · 3 个步骤 · … 秒”入口；点击展开步骤列表，再点击某一步查看原文或真实工具名、检查回执。演示自然结束时统一收起一次，之后手动展开不会被重新关闭。
- 本稿文案提案：按内容显示“制作象棋棋盘”，详情保留 `artifact_create`。标题最终规则尚未确认；不能将空参数读取说明误标成创建，也不能假定所有作品都是棋盘。
- 当前范围仅覆盖成功回答；既有失败/中断详细反馈规则未在本稿改版。“引导 / 排队”和生成中发送继续等待查证。

## RikkaHub 参考事实

从官方 Git 仓库读取 `b10c168577482abed696669a58c0eb59f1eed270`（提交时间 2026-11-12T12:20:26+08:00）。这是本轮取得的默认分支源码；GitHub `releases/latest` 因限流返回 403，不称其为最新稳定发布。

- [ChatMessageReasoning.kt](https://github.com/rikkahub/rikkahub/blob/b10c168577482abed696669a58c0eb59f1eed270/app/src/main/java/me/rerere/rikkahub/ui/components/message/ChatMessageReasoning.kt#L96)：内容更新且仍在生成时调用 `animateScrollTo(scrollState.maxValue)`；思考结束后根据 `autoCloseThinking` 决定收起。预览高度为 100dp，完整展开为另一个状态。
- [ChainOfThought.kt](https://github.com/rikkahub/rikkahub/blob/b10c168577482abed696669a58c0eb59f1eed270/app/src/main/java/me/rerere/rikkahub/ui/components/ui/ChainOfThought.kt#L63)：默认 `collapsedVisibleCount=2`，折叠组仍保留尾部两个步骤。
- [ChatMessageTools.kt](https://github.com/rikkahub/rikkahub/blob/b10c168577482abed696669a58c0eb59f1eed270/app/src/main/java/me/rerere/rikkahub/ui/components/message/ChatMessageTools.kt#L173)：工具内容初始为展开状态。

“向上回看暂停跟随”和“完成后整组收起”是本稿针对作者要求的调整，不能归为已核实的 RikkaHub 默认行为。只借鉴可观察的交互结构，未复制 Kotlin 实现或品牌资产。预览字体与 DeepSeek 图标复用本项目现有资产；图标许可证保存在 `assets/LICENSE`。

## 当前 App 的直接原因与工具作用

- `frontend/src/AssistantResponse.tsx` 的 `ReasoningStep` 没有跟随滚动逻辑；`frontend/src/styles/search.css` 只给思考内容设置最大高度、溢出滚动与渐隐。
- `ThinkingGroup` 成功后只隐藏较早步骤，仍留下最后两步；`ToolStep` 初始 `open=true`，所以最后的作品工具及检查回执会继续占据答案区。
- `backend/app/artifact_creation.py` 中，`artifact_create` 接收交互内容定义，在隔离浏览器检查页面及提交的操作，保存通过的候选回执，由宿主附到回答。普通文字回答不需要该工具；生成可操作的棋盘、图表时，该执行/交付能力有用途，名称和检查详情的呈现可以改善。
- 空参数调用仅返回运行说明，不提交候选；`backend/app/harness_stream.py` 的摘要已区分，但前端标题仍统一使用“创作新作品”。本稿不改该正式实现。
- 检查只证明实际覆盖的操作，不能把“检查通过”理解成所有棋规都正确；本稿的检查记录是预设演示内容。

## 本轮验证

一次独立 Playwright 交互旅程通过：流式增长自动到底、手动向上阅读位置保持、新内容继续追加、回到最新恢复、演示自然结束整组与子步骤全部关闭、手动展开可见工具名和三条回执。随后在同一页面切到 390px 核对无横向溢出；无浏览器脚本错误。主 Agent 查看了生成态桌面和完成态手机截图，临时截图在 `tmp/reasoning-follow-preview-20261112/`。

这只是原型交互核对，没有重新构建/测试正式 App，也不代表真机、真实模型或正式工具执行验收。
