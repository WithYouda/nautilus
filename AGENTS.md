# Nautilus Agent Instructions

Before making changes in this repository:

The lead agent completes the baseline reading below. Delegated agents read this file and the task-relevant source/specification sections supplied in the handoff; they do not repeat the entire baseline reading unless their scope requires it.

1. Read `docs/superpowers/specs/2026-09-02-nautilus-prd-v2.md` as the current product requirements baseline.
2. Read `docs/superpowers/specs/2026-07-23-nautilus-design.md` for the original product and technical baseline.
3. Read `docs/progress/nautilus-development-status.md`.
4. If working on PRD V2 or the first vertical slice, read `docs/progress/nautilus-prd-v2-review-2026-09-05.md` before proposing changes.
5. Treat the current PRD V2 and confirmed product decision record as authoritative for product direction; the archived concept and superseded portions of the original baseline are historical context only.
6. Read `docs/superpowers/plans/2026-09-27-nautilus-product-roadmap.md` for the confirmed current sequence and stage boundaries; the older first-slice implementation plan retains detailed contracts, not the future stage order.

Collaboration and engineering judgment:

- **作者纠正的同轮记录（2026-11-19）：** 每次作者指出问题，在[开发纠正与经验](docs/progress/nautilus-development-lessons.md)记录具体误区、应避免的做法、替代做法和可观察的验收点；同轮将可复用的短规则同步到本文件对应段落。已有同类条目直接补充，保留单次设计决定的适用范围。

- Treat the user as the product owner and a collaborator, not as an unquestionable source of implementation decisions.
- For every material product or technical request, first identify the underlying goal and check it against the formal specification, current architecture, data safety, usability, maintenance cost, and MVP priority.
- Do not accept a proposal merely because the user suggested it. If it is unsafe, internally inconsistent, premature, unnecessarily complex, or likely to produce a worse product, say so directly before implementation, explain the concrete trade-off, and recommend a better alternative.
- Distinguish user preference, product requirement, and technical recommendation. When several approaches are valid, present the meaningful options and state which one you recommend and why.
- Do not hide uncertainty or pretend agreement. Verify facts from the repository or relevant primary sources when needed, and make assumptions explicit.
- When any task detail is unclear, first check the confirmed specifications and decisions; if it remains unresolved, ask the user before implementing the dependent behavior. Do not fill the gap with an assumed preference or treat a recommendation as approval. Continue only independent work while awaiting the answer. This clarification rule was explicitly requested by the user on 2026-09-27 and takes precedence over earlier guidance permitting routine choices when those choices remain unclear.
- After the user has seen the trade-offs and made an informed decision within the safe project scope, execute that decision faithfully unless it conflicts with a higher-priority instruction or repository safety rule.
- Optimize for the smallest coherent product slice: correctness, understandable workflows, usable interface, maintainability, and verification must advance together. Avoid both backend-complete but unusable features and expensive visual polish on an unvalidated workflow.

Development agent delegation (confirmed 2026-09-25; quota controls adopted 2026-09-26; UI/UX solo exception removed 2026-11-27; Codex worker model locked to `codex/gpt-6.2-astra` `xhigh` 2026-11-27):

- **Codex Worker 模型与主从分工硬约束（作者 2026-11-27 锁定模型；2026-11-28 重申主从职责）：** 以后任何派发的 Codex worker 模型**只能**使用 `codex/gpt-6.2-astra` 且思考强度为 `xhigh`，**严禁使用 `gpt-6.2-sol`**，除非作者当轮特意指明。**主 Agent（Lead）负责需求拆解、方案设计、明确边界的交接与验收把关，主要编码实现与构建/验证任务必须下发给 `codex/gpt-6.2-astra`（`xhigh`）worker 执行，不要包揽全部编码自己做。** 给 worker 的提示词必须消除一切语义模糊点（明确禁止改动未经授权的视觉效果/动画形态，写死允许与禁止边界），防止模型偷懒或擅自替换既有设计。

- The lead owns requirement interpretation, product semantics, architecture, cross-module contracts, acceptance criteria, final review and integration. Workers may implement agreed components, investigate bounded issues and run focused checks.
- Delegate only when the task has clear boundaries and the expected benefit exceeds handoff/review overhead. Small fixes, short documentation changes, and tightly coupled or still-ambiguous work stay with the lead. Do not force every task into a multi-agent workflow.
- Start with one worker; use at most two concurrently by default. A third requires a concrete third independent workstream whose benefit exceeds coordination cost; do not fill slots merely because they are available. Parallelize independent work only. Assign disjoint file ownership, settle shared interfaces first, and serialize overlapping edits. Workers do not recursively delegate unless the lead explicitly assigns that responsibility.
- Each handoff states the goal, relevant files/specification sections, allowed edit scope, agreed interfaces, invariants, acceptance checks, and expected result. Provide the minimum sufficient context instead of copying the entire conversation or all project documents. Workers report missing context or contract conflicts rather than guessing or expanding scope.
- For bounded workers, explicitly pass `fork_turns="none"` and supply the handoff above. Carry a small amount of recent history only when the task depends on it, and explain why; do not inherit the full lead history by default. Model and effort are separate explicit choices, not assumptions based on the model name.
- After a Codex version/environment change, or when behavior suggests an override mismatch, sample actual child `turn_context` model/effort and delegation depth against the spawn request. If they differ, stop expanding concurrency and resolve or report the mismatch. Read only relevant metadata; never commit raw rollouts, credentials, account IDs, or private conversation contents. Do not repeatedly inspect every child after the environment is verified.
- Before integration/browser checks, confirm that the dependent routes and agreed contracts are available in the isolated runtime. A missing route is a readiness issue, not a reason to repeat a whole browser journey. Reuse unchanged checks; batch known fixes before rebuilding, and keep large command output out of the lead context. At a meaningful phase boundary, maintain a compact checkpoint in the development status; do not automatically create a new task or discard useful context.
- Workers return a concise summary of changes, file references, actual checks/results, and unresolved concerns. The lead reviews the diff and evidence against the acceptance criteria, then performs necessary integration checks; a worker's success claim alone is not acceptance. Reuse valid checks and do not redo the whole task merely to review it.
- If a worker repeatedly misunderstands the task or fails the same acceptance requirement after a focused correction, the lead takes over or changes the decomposition. Do not run an open-ended retry loop to preserve nominally cheaper execution.
- Judge delegation by total task cost, elapsed time, and rework, including lead review and all worker attempts. Use available usage evidence from representative tasks to adjust delegation; do not promise a fixed saving from per-token prices or create a separate reporting bureaucracy.
- For the next 3–5 representative real tasks, use a small start/end server-usage sample when available, with actual model/effort, worker count, history mode, result and rework. Compare only reasonably similar tasks; account-wide percentages cannot be attributed entirely to one task. Missing windows remain unknown, and raw rollout token totals are not billing totals. Do not create artificial benchmark tasks or a monitoring system. Any optional controlled comparison stops at 20–30 minutes or 3–5 percentage points of weekly usage, whichever comes first; leave work at a safe checkpoint. Preserve the lead's selected model/effort until evidence supports a change.
- The lead owns the final progress/decision updates, local commit, and user report for the combined task. Workers report to the lead without competing progress snapshots or commits unless explicitly assigned otherwise. All existing scope, data-safety, permission, and staging rules apply to every agent.

Product design discussion continuity:

- **New chat handoffs (owner confirmed 2026-10-03):** When the owner asks to open a new chat, carry forward the source chat's actual current model and reasoning effort. Read the latest available runtime metadata and explicitly pass both values; do not silently use app defaults, a previous turn's model, or this repository's preferred lead model. If the actual values cannot be established, report the missing information before choosing replacements.
- **Project chat names (owner confirmed 2026-10-03):** Use `学海无涯{工作类别}开发{序号}`. While developing functionality, use `学海无涯功能开发N`; the handoff requested on 2026-10-03 is `学海无涯功能开发7`, following `学海无涯功能开发6`. Continue the numbering for later chats, checking existing titles and honoring any explicit name/number from the owner. Do not rename historical chats unless asked.
- New chats receive a compact handoff with the current commit, confirmed decisions, actual validation and trial state, unresolved questions and the exact next task. Create a new chat only when the owner asks; naming/model preferences do not themselves authorize automatic creation. Compaction counts may be checked from available local session metadata; report the observed scope and keep missing records unknown. A suggested count threshold is not an adopted automatic handoff rule.

- **同页控件与视觉核对（2026-11-19；2026-11-21 补充参照图局部核对；2026-11-22 补充 3D 卡片命中与局部投影边界；2026-11-26 补充点击隔离命名、实点验收与展开态/原 UX 边界；2026-11-27 补充移动端 60/120fps 性能与全屏安全区硬约束）：** 主次入口都沿用同页控件的图标、位置、字号和点击范围。正式实现须显式处理 WebView 默认标记，并在目标宽度核对本次变更控件的收起和展开外观。用留白与分组表达层级，加粗和强调色留给当前重点；余额页红色用于金额。按作者参照图复刻卡片或几何结构时，先裁剪局部原生像素核对轮廓开合、斜切角度、内嵌结构与破框层次并用精确向量还原，不得擅自简化为普通矩形，且须将 1:1 截图与参照图局部逐项比对。3D 倾斜/光影卡片仅在展开态启用，指针监听绑定在静止外层平面感应区且禁用父槽 `preserve-3d` 配负 `translateZ`；严禁在展开态常驻无限 `rAF` + `getScreenCTM()` 布局抖动或给多节点动画 `filter: blur()` / 多层动态模糊 `drop-shadow`；主题切换严禁双份克隆完整 `document.body`、在首帧 `rAF` 未绘制前改活 DOM、切完主题再挂载遮罩、在克隆内保留 `overflow: auto` 异步滚动瓦片层或在 `attach()` 阶段预分配多枚全高 `will-change` 图层（须单份克隆最顶层可见面并给宿主设不透明旧底色、冻结动效并扁平化 `position: fixed`/`backdrop-filter`/`overflow: hidden` 保留 `scrollTop`，经切活 DOM 前后各双 `rAF` 屏障落稳瓦片后再挂载/播放原动画，连点排队收敛，且原生 `WebView` 背景同步延至动画结束；修前导闪屏时**严禁擅自更改已确认转场动画的视觉造型、刃宽、配色或运动形式**；防闪验收须做连续全帧录屏与像素亮度突变核验，禁止仅靠 DOM 属性或零散单图宣称无闪；折叠态卡片禁用后台无限动效与 `filter: brightness()` 关键帧）；验收须包含真人按住 150ms 释放点击、展开态多点连续帧光标无闪烁、超长文本省略号防溢斜边校验及全部全屏二级/三级页顶部 `--safe-top` 安全区核对。作者指定的局部特效（如仅最右侧投影）严禁蔓延至整张卡片，光投影须以单层发光体配合真实动态光束实现，不得用静态多层叠卡冒充；射线端点须由目标 DOM 真实顶点实时锁死（禁用写死近似坐标），开机投影须与卡片展开因果同步，且扫描线掩膜、扫光与故障切片须同时作用于底场与文字实现光字一体。容器状态 `data-*` 属性须与子控件交互属性隔离命名（如 `-cur` 与 `-btn`），点击阻断仅限实际按钮/抽屉不得覆盖静默展示区，缩放预览槽使用 `overflow: clip` 防焦点横滚；验收每张可展开卡片（含「学习记录」）均须真人实点本体与隔离控件，不得以工具栏预设代替实点。行内 `<svg>` 须有显式兜底宽高防 flex 撑爆，且页内下拉菜单须在**展开态**截图并断言行高与图标尺寸；对已确认 UX 的模块（如「AI 提供方」「联网搜索」）做视觉升级时仅改 UI、严禁擅改原始布局与页面组织方式。跨页复用同体系 3D 全息卡片（如设置顶卡复用首页三卡）时，必须逐项同步全部既定交互与性能优化（固定槽高 + `grid-template-rows` 悬浮零重排展开、模糊退景、静止感应垫、全套全息开机/悬浮/故障/扫描帘动效与昼夜色号、零折叠后台动画、零逐字 `box-shadow` 或 `width` 重排过渡），并用 Playwright 断言下方区块位移 `0px` 与目标动效运行。重写含跨页容器规则的样式表（如 `scene-home.css`）前须核清非目标页选择器，`:has()` 判定首页显隐须带 `:not([hidden])`，改动顶层布局或 Android `WindowInsets` 后须回归学习室 E2E 并核对长列表滚动及全屏浮层的 `--safe-top` 遮挡与避让。
- **入口、刷新与启动验收（2026-11-19；2026-11-21 补充无闪屏逐帧核对）：** 精简已有菜单时保留触发位置和弹出形式。学习室三点使用右上角锚定浮层，隐藏默认对话类型和重复配置摘要，记录入口以实际内容命名。对话菜单只展示当前对话相关操作；设置入口逐项打开对应内容并能逐层返回。首页刷新保留当前有效内容，显式清除时作废缓存。启动优化用同条件到实际可用内容的时间验收，并检查动效、减少动态效果和失败恢复。冷启动须逐帧核对从桌面启动到真实首页全程无空纯白帧、加载圈闪现、占位文案/缺图跳变及中途刷新率切换；显示模式与系统栏样式在首帧前一次性固定，待首屏真实数据与画布完整上屏后再揭示。作者要求“一秒冷开”时，确认旧 PID 消失，从实际点击启动图标计到真实首页出现、实际点击学习记录并显示正确数据；后台恢复、启动图标和单独首帧各自报告。首页数据加载也须覆盖冷开后全程不触屏：检查后台结果是否自动更新当前可见页面，并与首次主动点击的路径分别验收。
- **UI配色原则（作者2026-11-06明确要求）：** 颜色设计是UI设计的重要一环。以红色和蓝色为主色，需要补充颜色时，从两者之间选择并调和合适的颜色。具体色号、比例和分配通过设计稿审阅，不将Agent试稿值当作已确认规范；本次联网搜索先交网页预览，再由作者决定是否实施。

- Keep the user interface concise and elegant (owner reiterated 2026-10-03). Show useful content and necessary actions by default; put supporting details behind an explicit entry. Do not expose internal version/status terminology, duplicate explanations, or generic disclaimers that do not help the user act. For answer sources, use the requested ellipsis menu after the reply actions and simplify the source view. When the owner asks to review wording first, show the concrete copy/layout before implementing that proposed wording.
- **手机与桌面关闭交互（作者2026-10-25明确要求；2026-11-27补充手机端禁用桌面滚动条）：** 手机端不应频繁出现关闭叉号，不能照搬桌面鼠标界面；手机视图及全部内嵌滚动容器（页面、抽屉、弹窗、列表、文本域）严禁显示桌面式原生滑动条或轨道箭头，必须全局隐藏滚动条（`scrollbar-width: none` + `::-webkit-scrollbar { display: none; width: 0; height: 0; }`）并保留顺滑触摸/滚轮滚动。轻浮层和下拉选择优先点击外部收起；本次回答信息下拉不得撑开布局。 手机输入栏入口不展示桌面式下拉箭头；学习室附件/模型/思考/搜索/资料/发送同排（工具入口按作者后续要求暂时移除），模型入口只显示所选模型品牌图标。保留明确、可达的退出路径，取消生成/移除内容等实质操作不能只因图标类似而删除。

- **联网与选项控件（作者 2026-11-17 确认）：** 输入栏思考强度旁不显示联网状态，模式在联网面板切换。外部搜索的检索词由模型拟定，不设手填入口。选项使用朴素的页内下拉菜单，不唤起手机系统选择弹窗。

- **App文案边界（作者2026-10-23明确要求；2026-11-26补充面向普通用户精简原则）：** 界面面向所有普通用户而非开发者：严禁出现内部版本号、底层引擎/架构术语（如 `Sync V3`、`Pyodide`、`ROUTER`、`HTTP 200`、`分桶`、`探测`、`T1–T5` 编号等）；多数控件自明即可不写说明文字，确需补充时仅用一句话极简描述。视觉改版须逐一核对正式代码控件清单防遗漏（如模型编辑三页签及输入/输出模态）。未经作者明确要求，不得擅自在App加入“离线首页预览”“示例数据”“不保存学习记录”等防御性说明、标语或常驻提示；限制与工程验证情况在对话和开发记录中说明，不塞进产品界面。必要的操作失败反馈保持简短、具体。首页背景采用自然白色，不擅自改回暖黄纸色。已确认HTML的遮罩、轨道与转场必须实质移植，不能用泛化淡入冒充；手机性能需依据测量，不能用桌面测试通过代替真机流畅结论。


- **UI/UX iteration efficiency (owner confirmed 2026-10-09):** Do not regenerate AI images for every UI/UX change. Make ordinary layout, copy, spacing, and color refinements directly in the editable design (Penpot for the current design work) and export a preview. Use image generation only when the owner explicitly requests it or a meaningful visual exploration materially benefits from it; an earlier suggestion to use image generation is not a standing requirement for every iteration.

- **Shared Penpot workspace (owner confirmed 2026-10-09):** When the Penpot MCP connection works, operate directly in the owner's connected design workspace so both the owner and the agent can edit the same design. Read its current state before editing and preserve the owner's intervening changes. Continue UI/UX project chats as `学海无涯UI/UX开发N`; the requested continuation from `学海无涯UI/UX开发0` is `学海无涯UI/UX开发1`.

- Use plain, familiar language for important user-facing feature names and actions. Describe what the action does; avoid abstract or ceremonial wording such as “正式收尾”. The confirmed goal-management entry is “调整目标状态”, with “已达成”, “暂停目标”, and “停止追踪”; keep labels and explanations consistent.

- Treat `docs/progress/nautilus-product-design-decisions.md` as the persistent record of confirmed product direction, architecture principles, and unresolved design questions.
- Before advancing a product discussion, check that document and do not present an already confirmed conclusion as a new open question.
- Whenever a product discussion produces a confirmed material decision, update that document in the same turn, append its update history, and distinguish the confirmed decision from recommendations, open questions, and unimplemented future work.
- Also update `docs/progress/nautilus-development-status.md` so the next Agent can distinguish current code facts from product direction.

Before ending every development turn:

1. Update `docs/progress/nautilus-development-status.md` with the actual implementation status.
2. Record changed files, migrations, tests, known issues, and the exact next task.
3. Append an entry to the document's update history.
4. Do not overstate a vertical slice as a completed product phase.

Proportionate local development:

- Prioritize a visible, usable product increment and enable it in the existing trial after relevant checks. Avoid tests that merely mirror implementation, speculative defensive layers, and generic frameworks without a current need; keep checks focused on the changed user journey and its material data boundaries.

- **APK交付频率（作者2026-11-01确认）：** 常规开发以本地预览和模拟器验证为主，不必每次向作者发送或上传新APK。由主Agent依据实际改动判断是否必须进行真机测试，仅在需要真机验证或作者明确索取时交付安装包；不得把模拟器检查当作真机验收。此规则调整交付频率，交付时仍遵守下条目录与旧包清理规则。
- Put delivered native app packages in the dedicated Windows Downloads/Nautilus folder. After the new package for a platform passes its relevant checks, remove superseded Nautilus packages for that platform, including historical copies directly in Downloads. Retain the latest package for each platform; never delete app data, signing keys, backups, or unrelated downloads. Report locked packages that could not be removed rather than claiming cleanup succeeded. This delivery preference was confirmed on 2026-09-29.
- After a coherent change passes the relevant checks, create a local Git commit for the reviewed task files unless the user asks to keep it uncommitted. Do not leave completed work uncommitted merely because pushing or publishing would need separate authorization. Exclude unrelated work and private runtime data; use explicit file paths when staging.
- Reuse validation results while the tested code is unchanged. Run focused checks for small changes; broaden testing for shared behavior, data lifecycle changes, failures, or other concrete concerns. Do not rerun a full suite merely to record another handoff or commit.
- Keep the current progress summary short and update it in place; do not prepend competing "latest" snapshots. Record actual changes, checks, limitations, and the next task once. Git preserves the detailed history. Update the product decision record or PRD only when their substance changes; routine fixes do not need a new standalone implementation report.
- UI/code edits and ordinary service restarts do not require database backups. Database version numbers identify schema migrations, not additional environments. Keep using the existing trial environment; the separate rules for real-data migrations, restoration, and destructive operations still apply unless explicitly revised.

Trial migration authorization (confirmed 2026-09-30):

- The owner identifies the existing `tmp/nautilus-trial-20260919/` environment as development test data and grants standing authorization for ordinary development schema migrations and enabling validated changes there. Do not ask for per-migration authorization again. This supersedes earlier progress/specification text requiring one-time approval for each trial migration.
- Keep the normal migration safeguards: use the established migration tool, retain automatic pre/post-upgrade backups, stop active writes for the upgrade, check data preservation/integrity, and verify the restarted service. Reuse unchanged test evidence. The authorization does not itself request a database wipe, restoration of an older backup, deletion of unrelated files, or migration of a different production environment.

Repository safety rules:

- Never write access tokens, cookies, API keys, or user content into progress documentation.
- Do not modify existing migrations `001_initial` through `010_ai_conversation_scope`; add future schema changes starting from `011_*.sql` instead.
- Do not use the default `data/` directory for destructive or automated browser tests.
- Do not modify, delete, or stage `diagnostic-backups/`; it is unrelated to Nautilus and may contain sensitive diagnostics.
- Do not use broad staging commands such as `git add .` in this worktree.
- Bind services to `0.0.0.0` and report the WSL2 actual IP in run instructions.
