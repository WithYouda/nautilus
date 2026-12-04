# Nautilus Agent Instructions

## Baseline Reading

Lead completes the baseline reading below; delegated agents read this file plus handoff-supplied sections only (do not repeat the full baseline unless scope requires it):

1. `docs/superpowers/specs/2026-09-02-nautilus-prd-v2.md` — current product requirements baseline (authoritative together with the confirmed decision record).
2. `docs/superpowers/specs/2026-07-23-nautilus-design.md` — original baseline (superseded parts are historical context only).
3. `docs/progress/nautilus-development-status.md` — current implementation status.
4. `docs/progress/nautilus-prd-v2-review-2026-09-05.md` — read before proposing PRD V2 or first-vertical-slice changes.
5. `docs/superpowers/plans/2026-09-27-nautilus-product-roadmap.md` — confirmed sequence and stage boundaries (older first-slice plan retains detailed contracts only).

## Collaboration & Engineering Judgment

- **作者纠正同轮记录**：每次作者指出问题，同轮记入[开发纠正与经验](docs/progress/nautilus-development-lessons.md)（具体误区、禁用做法、替代做法、可观察验收点），并将可复用短规则同步到本文件对应段落；已有同类条目直接补充，保留单次决定的适用范围。
- Treat the user as product owner and collaborator, not an unquestionable source of implementation decisions. Evaluate material requests against formal specs, architecture, data safety, usability, maintenance cost, and MVP priority.
- Push back directly before implementing if a proposal is unsafe, inconsistent, premature, overly complex, or worse; explain the concrete trade-off and recommend a better alternative.
- Distinguish user preference, product requirement, and technical recommendation. Present meaningful options with a recommendation when multiple approaches are valid. Verify facts from the repo/primary sources; make uncertainty and assumptions explicit.
- **Unclear details**: Check confirmed specs/decisions first; if still unresolved, ask before implementing dependent behavior. Never assume a preference or treat a recommendation as approval; continue only independent work while waiting. (Overrides routine-choice guidance.)
- Execute informed user decisions within safe scope faithfully unless they conflict with higher-priority or safety rules.
- Optimize for the smallest coherent slice: correctness, UX, maintainability, and verification advance together. Avoid both backend-only unusable features and premature polish on unvalidated flows.

## Agent Delegation

- **设计与编码主从分工及 Codex Worker 模型硬约束**：**所有设计类工作（UI/UX 视觉设计、字体排版选型、交互 HTML 原型制作与审美观把关）一律由 Lead 亲自完成，严禁派发给 Codex/GPT。** 设计定稿后，**主要正式代码编码实现与构建/验证任务必须下发 Codex worker**（不要由 Lead 包揽全部正式编码）；派发的 Codex worker **只能**使用 `codex/gpt-6.2-astra` + `xhigh` 思考强度，**严禁使用 `gpt-6.2-sol`**，且**默认关闭 `fast`（不开启 `fast_mode` / `service_tier: priority`）**（除非作者当轮明确指明）。给 worker 的提示词须消除语义模糊，写死允许/禁止边界（明确禁止擅改未经授权的视觉效果或动画形态）。
- **Lead vs. Worker**：Lead owns requirements, product semantics, architecture, cross-module contracts, acceptance criteria, final review, integration, status/decision updates, local commits, and user reporting. Workers implement bounded components, investigate scoped issues, and run focused checks without competing status snapshots or commits unless assigned.
- **When & how much**: Delegate only with clear boundaries when benefit exceeds handoff/review overhead; keep small fixes, short docs, and tightly coupled or ambiguous work with the lead. Start with 1 worker, max 2 concurrent by default (a 3rd requires a concrete independent workstream). Parallelize independent work only with disjoint file ownership; settle shared interfaces first, serialize overlapping edits, and forbid recursive delegation unless assigned.
- **Handoff & history**: State goal, relevant files/spec sections, allowed edit scope, interfaces, invariants, acceptance checks, and expected result (minimum sufficient context). Pass `fork_turns="none"` for bounded workers; carry brief history only when dependent and explain why. Specify model and effort explicitly. Workers report missing context or contract conflicts instead of guessing or expanding scope.
- **Runtime check**: After a Codex version/env change or suspected mismatch, sample child `turn_context` model/effort and delegation depth; stop scaling concurrency if mismatched. Never commit raw rollouts, credentials, account IDs, or private conversations. Don't re-inspect every child once verified.
- **Execution & review**: Confirm dependent routes/contracts in isolated runtimes before integration/browser checks; batch known fixes before rebuilding; keep large command output out of lead context; maintain compact phase checkpoints in status docs. Workers return concise change summaries, file refs, actual check results, and open concerns. Lead verifies diff and evidence (a claim alone is not acceptance) and reuses valid checks. If a worker repeatedly fails after a focused correction, take over or re-decompose instead of retrying indefinitely.
- **Cost discipline**: Judge delegation by total cost, elapsed time, and rework (including lead review). Optional start/end usage sampling on representative tasks may guide adjustments (note actual model/effort, worker count, history mode, result, rework; account-wide % and raw rollout tokens are not billing totals; cap optional comparisons at 20–30 min or 3–5% weekly usage; no artificial benchmarks).

## Chat Continuity & Handoffs

- **Model/effort carryover**: When the owner asks to open a new chat, read the latest runtime metadata and explicitly pass the source chat's actual current model and reasoning effort (report if unavailable; never fall back silently to defaults).
- **Chat naming**: Use `学海无涯{工作类别}开发{序号}`（如 `学海无涯功能开发N`、`学海无涯UI/UX开发N`）. Check existing titles, honor explicit owner names/numbers, and never rename historical chats unless asked.
- **Handoff scope**: Create new chats only when the owner asks. Include current commit, confirmed decisions, validation/trial state, open questions, and exact next task. Local compaction counts are observational only, not an automatic handoff rule.

## UI/UX, Visual & Performance Rules

- **UI/UX 改动必先交 HTML 预览再动正式代码**：今后凡涉及 UI/UX 视觉或交互改动，动正式代码前**一律必须先由 Lead 用 HTML 画出修改后预览页给作者审阅确认**（除非作者当轮明确豁免）。预览页除改动区域外，其余所有元素与样式须与当前正式样式严格保持一致；页面范围仅画**直接改动页及整体上与改动密切相关的牵涉页**，不要为一个小改动重建全站无关页面。
- **同页控件与参照图复刻**：主次入口沿用同页控件的图标、位置、字号和点击范围；显式处理 WebView 默认标记并在目标宽度核对收起/展开态；用留白与分组表达层级，加粗和强调色留给重点，余额页红色用于金额。按参照图复刻几何结构时，先裁剪局部原生像素核对轮廓开合、斜切角、内嵌结构与破框层次，精确向量还原（禁简化为普通矩形）并做 1:1 局部比对。视觉改版核对正式代码控件清单防遗漏（如模型编辑三页签及输入/输出模态）；对已确认 UX 模块（如「AI 提供方」「联网搜索」）升级视觉时仅改 UI，严禁擅改原始布局与页面组织。
- **3D 全息卡片与动效性能（60/120fps）**：
  - 3D 倾斜/光影仅在展开态启用，指针监听绑在静止外层平面感应区，禁父槽 `preserve-3d` 配负 `translateZ`；禁展开态常驻无限 `rAF` + `getScreenCTM()` 抖动、多节点 `filter: blur()` 或多层动态 `drop-shadow`；折叠态禁后台无限动效与 `filter: brightness()` 关键帧。
  - 局部特效（如仅最右侧投影）禁蔓延整卡；光投影须单层发光体配真实动态光束（禁静态多层叠卡冒充），射线端点实时锁死目标 DOM 顶点（禁写死坐标），开机投影与卡片展开因果同步，扫描线掩膜/扫光/故障切片同作用于底场与文字（光字一体）。
  - 跨页复用 3D 全息卡片（如设置顶卡复用首页三卡）须全量同步既定交互与性能优化（固定槽高 + `grid-template-rows` 悬浮零重排展开、模糊退景、静止感应垫、全套开机/悬浮/故障/扫描帘动效与昼夜色号、零折叠后台动画、零逐字 `box-shadow`/`width` 重排过渡），并用 Playwright 断言下方区块位移 `0px` 与动效运行。
- **删除退场**：后续删除列表项、卡片或消息统一复用原元素纹理从左向右碎解、粒子向右上消散的效果。1× 基准时长约 2.1 秒，所有删除入口共用主题里的速度设置，按倍率等比缩放完整动效。沿用现有删除及确认语义，取消/失败不播；成功后保留占位直到动画结束，减少动态效果时直接补位。排队消息用均匀边框，左缘不加彩色描边。
- **主题切换防闪屏**：严禁双份克隆 `document.body`、首帧 `rAF` 未绘前改活 DOM、切完再挂遮罩、克隆保留 `overflow: auto` 滚动瓦片层或在 `attach()` 预分配多枚全高 `will-change` 图层。须单份克隆最顶层可见面并给宿主设不透明旧底色，冻结动效并扁平化 `position: fixed`/`backdrop-filter`/`overflow: hidden` 保留 `scrollTop`，切活 DOM 前后各双 `rAF` 屏障落稳瓦片后再播原动画，连点排队收敛，原生 `WebView` 背景同步延至动画结束。修前导闪屏时**严禁擅改已确认转场造型、刃宽、配色或运动形式**；防闪须连续全帧录屏与像素亮度突变核验（禁仅凭 DOM 属性或单图宣称无闪）。
- **样式隔离、安全区与实点验收**：容器状态 `data-*` 与子控件交互属性隔离命名（如 `-cur` 与 `-btn`）；点击阻断仅限实际按钮/抽屉、不覆盖静默展示区；缩放预览槽用 `overflow: clip` 防横滚；行内 `<svg>` 须显式兜底宽高防 flex 撑爆；页内下拉须展开态截图并断言行高与图标尺寸。重写跨页样式表（如 `scene-home.css`）前核清非目标页选择器，`:has()` 判首页显隐须带 `:not([hidden])`；改顶层布局或 Android `WindowInsets` 后须回归学习室 E2E 并核对长列表滚动及全部全屏二/三级页顶部 `--safe-top` 安全区避让，顶部安全区须单一来源防 `--safe-top` 与 `env(safe-area-inset-top)` 在真机叠加；全屏二级房间须接入系统返回栈/返回拦截防左滑越级跳转；贴底输入框须避让全面屏物理大圆角曲率。每张可展开卡片（含「学习记录」）须真人实点本体与隔离控件（禁工具栏预设替代），覆盖按住 150ms 释放、展开态多点连续帧无闪烁、超长文本省略号防溢斜边。
- **学习室过程与工具反馈**：连续思考和工具按发生顺序共用过程时间线，各有独立节点、摘要和结果。借鉴第三方步骤结构时沿用学习室主题、阅读字体和模型品牌动效。过程顶行保留本次模型动画，顶行秒数记录从对话发出起的整体耗时（覆盖等待、思考与工具调用全过程，输出最终正文或结束时定格），工具及生图时显示「调用工具」；单段思考内容使用固定高度视窗展示（自动滚底不抢手势、触摸/滚轮上滑立即暂停并显示「回到最新」），该段思考结束即自动丝滑折叠；当思考与工具阶段结束、开始输出最终回答时，最外层总思考过程卡自动丝滑折叠关上（失败/中断除外）；总过程卡折叠/展开须用实测 `max-width` + 锁宽防折行 + `grid-template-rows` + GPU 图标缩放与箭头旋转实现双轴丝滑过渡，禁 `width: auto ↔ fit-content` 瞬跳；模型联网检索的来源留在思考步骤与回复更多菜单（三点菜单浮层使用纯白背景），正文末尾严禁附带「本轮搜索来源」；搜索步骤把搜索词放在「搜索网页」同行并单行省略，通过安全防 SSRF 元信息补全真实站标与预览图；工具/生图抽屉按工具调用格式展示命令、提示词与参数；清洗上游 Responses `cite turn...`/PUA 内部引用标记；`harness` 工具与模型内置搜索须共存（禁因开启内置搜索而剥离 DeepSeek 等模型的 `generate_image` 与学习室工具）；下方收纳早期步骤，思考节点用模型图标，搜索词下显示对应网页缩略图；每条来源按「序号、站标、标题与站名」纵向排列，结果数仅放在搜索行展开箭头左侧。来源序号的左边缘与上方思考步骤的模型图标、搜索步骤图标的左边缘共线，优先给网页预览留出宽度。缩略图加载期间或失败时，右侧原位显示站标和标题，成功解码才换图。左侧索引与右侧堆叠网页双向联动。选中标题突出，其余轻微模糊，长标题单行省略。结果抽屉逐条显示真实缩略图、站点图标和原文链接。对话检索默认含当前身份全部普通对话（含归档，排除垃圾桶），工作区只读本人所选目录。跨应用点按、滑动或输入须在设备上逐次确认目标和动作。连接线仅用于节点之间，提问出现时普通输入框向下退场并保留草稿。问题交代上文、条件和作答用途，纵向选项下直接显示同款作答框，仅含输入与发送。提交后整张提问卡上滑退场，原输入框从下方弹回，尊重减动效。原话随本次提问保留。回答信息完整显示模型、思考强度、输入（缓存）、输出、速度、生成时长。正文图片直接点开，高斯模糊背景，缩略图不叠放大镜。长按下载或保存。查看器右上下载、编辑，标注副本可回填输入框或导出。所有保存入口同一选择器，目的地为当前对话资料或个人资料库。应用生图工具在未配置时仍可被模型选择，失败通过对应工具回执回给模型继续回答。工具记录以真实调用事件或回执为据，区分可用、授权和本轮已调用；诊断摘要卡顿须区分上游到达、应用发布与界面绘制。作者要求先审网页时，先交可操作预览与原因证据，再改正式实现。
- **学习室分支图**：一段独立对话一个节点。使用主题钢蓝分支线、朱红合并线；手机纵向、桌面横向。点击节点在旁边弹详情，双击打开，拖动只改位置；位置、缩放改变时连线端点与节点同步，避让无关节点，合并保留两个独立入口。同名来源由 A/B 区分。单来源分支将来源入口居中放在最后一条继承回答下方，随这条回答滚动，新消息追加在入口之后。分支图自动占用可用空间，保留缩放与适应画布。对话与原文跳转用黑色描边的空心右三角。合并流程全程提供“取消合并”。左滑、返回与来源入口逐层到父对话的原回答。合并按同一事项比较：一致和单方新增自动整理，冲突由本人选 A/B 或手动合写，保存前解决全部冲突，保留原文与草稿。
- **学习室对话列表**：长按行或桌面右键就地改名、删除、置顶、排序和调整分类。学习室列表与历史的删除直接移入垃圾桶，可还原。“学习室”标题固定。右上新对话用红底白色加号并保留读屏名称；列表工具栏的分类与筛选菜单向下展开，右缘对齐搜索框。分类栏中，增加分类右侧依次使用纯图标的归档盒和垃圾桶，提供读屏名称，增加分类与归档之间去掉分隔线。左侧分类支持触摸横滑、鼠标拖动与滚轮；新建后将该标签滚入视野。归档单独收纳并保留正文；从归档移入垃圾桶，还原时回到已归档。仅垃圾桶内的永久删除使用居中确认弹窗，“取消”和红底“永久删除”同排。左滑时整行跟手左移，右侧露出红底垃圾桶；长滑删除支持撤销。置顶图标的左缘对齐普通对话标题的左缘，图标位于内容区内，标题字号和可用宽度保持一致。进入排序全列表轻抖一次，拖动时邻行弹性让位并在松手后落稳，尊重系统减动效。手动分类菜单与长按菜单同宽，单选替换并立即保存，无“完成”按钮。搜索旁不设“管理对话”，正常点击、竖向滚动与长按互不误触。
- **入口、刷新与冷启动验收**：精简菜单保留触发位置与弹出形式；学习室三点用右上角锚定浮层，对话详情省去输入栏已有的对话配置入口，详情内省去顶栏已有的对话标题，“重新生成标题”省去行尾箭头；隐藏默认对话类型与重复配置摘要，普通对话详情不设“提示与回答记录”，已展示的相关帮助归入对应题目和该次提交的结果；记录入口按实际内容命名；对话菜单仅示当前对话操作；合并重复入口前核对旧入口独有的操作（如历史列表的改名与删除）及其新位置；设置逐项进入并逐层返回；首页刷新保留有效内容，显式清除才作废缓存。冷启动按同条件到真实可用内容耗时验收，覆盖动效、减少动态效果与失败恢复，逐帧核对全程无纯白帧、加载圈闪现、占位/缺图跳变或中途切刷新率，显示模式与系统栏样式首帧前一次固定，真实数据与画布上屏后再揭示。“一秒冷开”须确认旧 PID 消失，从点击图标计到首页出现、实点学习记录显示正确数据（后台恢复/启动图标/单首帧分报），并分别验收冷开全程不触屏自动更新与首次主动点击双路径。
- **配色、文案与普通用户边界**：主色为红蓝，辅色取两者间调和；色号与比例走设计稿审阅（试稿不作规范）；首页背景自然白（不改回暖黄纸色）；联网搜索先交网页预览再定实施。界面面向普通用户，简洁克制：默认只示有用内容与必要操作，细节置显式入口；**严禁出现内部版本号或工程术语**（如 `Sync V3`、`Pyodide`、`ROUTER`、`HTTP 200`、分桶、探测、`T1–T5`）及未经要求的防御性标语/提示（如“离线首页预览”“示例数据”“不保存学习记录”），工程限制只在对话与开发记录中说明。自明控件不写说明，确需时一句话极简描述；失败反馈简短具体；回复来源放回复操作后的省略号菜单并精简视图；需先审文案时先交具体文案/布局。功能名用自然口语（忌“正式收尾”）；目标管理统一用「调整目标状态」及「已达成」「暂停目标」「停止追踪」。已确认 HTML 遮罩/轨道/转场须实质移植（禁泛化淡入冒充）；手机性能须实测，不以桌面通过代真机。
- **手机端交互与输入栏**：手机端勿频繁出现关闭叉号、勿照搬桌面；手机视图及全部内嵌滚动容器（页面、抽屉、弹窗、列表、文本域）严禁显示桌面滚动条，必须全局隐藏（`scrollbar-width: none` + `::-webkit-scrollbar { display: none; width: 0; height: 0; }`）并保留顺滑滚动。轻浮层和下拉优先点外部收起，回答信息下拉不撑开布局；保留明确可达退出路径，勿因图标相似误删取消生成/移除等实质操作。软键盘升降时，消息列表须通过内层 `.ai-message-track` 与输入框在同帧按实际遮挡量 1:1 GPU `translate3d` 联动（动画帧零 DOM 读、仅动画期启用 `will-change: transform`），并在 `onEnd` 同帧同步切换 `padding-bottom`/`scrollTop`/清零 `transform` 实现 0px 无缝交接（禁动画期冻结、结束瞬跳，短对话与上滑阅读态零误推），测试须逐中间帧断言连续性；原生 Compose 聊天 `LazyColumn` 严禁挂载 `Modifier.imeNestedScroll()`（避免滑动/触底自动弹起软键盘），仅保留 `WindowInsets.ime` + `Modifier.imePadding()`。学习室滚动采用 Gemini 手机版模型：新发消息通过动态尾部 `.ai-turn-spacer` 平滑置顶至视口顶部（形同首条消息），长回答流式生成及完毕后一律停留原地、严禁自动跳底（内容超出视口下方时仅提供轻浮「回到底部」入口）。手机输入栏不显桌面下拉箭头，发送键用纯圆形，弹窗/长按菜单与输入框顶缘不堆砌生硬红顶饰；学习室同排「附件/模型/思考/搜索/资料/发送」（工具入口暂移），模型只显品牌图标；模型选单显示用户配置的提供方名（禁写死厂商名）、去冗余计数、复用模型设置页纯图标能力标签，右上用纯齿轮跳转独立全屏「模型提供方」页（红 `/` 与返回箭头留足间距防遮挡，提供方大图标自然铺满）；思考步骤折叠仅显紧凑「思考了 xx 秒」并支持丝滑展开全宽；思考动画按手机对话中的可辨度分配独立空间，展开与收起均应看清动作、耗时和箭头。动画列仅占标题行，思考步骤从卡片左侧紧凑起排并跟随正文阅读字体，回复结束后保留紧凑摘要。思考过程标识动画**严禁用静态图标整体旋转/缩放敷衍**，自设计动效须做独立构件形变；作者指定现成动效时，核对具体入口、完整动作清单、原始帧序与时长，低分辨率素材需放大时追溯上游矢量源；同时核对放大态边缘、实际尺寸的裁剪与合体轮廓，以及品牌标识的可辨识度；动效方向被反复否决时，先找可播放原作逐帧对照，再提供带来源的候选；用户消息长按菜单时间去前置点、用 24 小时制秒级格式（今日 `今天 HH:MM:SS`，往日 `YYYY年M月D日 HH:MM:SS`）；思考强度旁不显联网状态（在联网面板切模式）；外部搜索检索词由模型拟定不设手填入口；选项用朴素页内下拉、不唤系统弹窗。
- **原生 Compose 1:1 视觉对齐与作品 WebView 防闪**：Android 原生 Compose 重构必须严格以 `frontend/src/` 为唯一视觉真源，严禁擅自用 Material 3 默认实心图标、文字按钮或简陋表单替代已确认的 Lucide 线框图标与精工组件（含学习室思考卡紧凑胶囊/时间轴/双栏叠卡、交互式作品右上角 `CodeXml`/`PanelsTopLeft` + `Maximize2` 图标栏、回答底排 `Copy`/`RefreshCw`/`GitBranch`/`CircleAlert`/`Ellipsis` 五键、输入框 `G3`/`G1` 思考光效、圆形浅底 `+`/`Mic`/`Send`、`225°` 仪表盘 `<ReasoningDial>`、航线滑杆 `<ReasoningRoute>`、去顶标题精简模型选单、去顶/底冗余文案且调档不自动关闭的思考设置弹窗与双页滚轮计时器）。工具行内须显耗时、失败态用红字配右侧红圈感叹号，点开用半屏底部四段式抽屉（名称→命令参数→生图提示词→红/绿分色执行结果）；实时思考须即时合入 `Delta(REASONING)` 不得只等节流快照。软键盘开合时 `LazyColumn` 须保持恒高不缩放（仅底部输入栏与 `contentPadding.bottom` 联动 IME inset），`ArtifactSandboxView` 的隔离 `WebView` 须设匹配主题背景并按作品摘要房间级保活，严禁在列表视口变化时销毁重建导致白闪。
- **设计迭代与 Penpot**：常规排版/文案/间距/配色迭代直接在可编辑设计稿（Penpot）修改并导预览，勿每次重生成 AI 图（仅作者要求或视觉探索显著受益时生图）。Penpot MCP 可用时直接在共享工作区操作，编辑前读取现态并保留作者改动。

## Progress, Decisions & Local Delivery

- **Decision & status docs**: Check `docs/progress/nautilus-product-design-decisions.md` before advancing product discussions (never re-raise confirmed conclusions). Update it in the same turn when a material decision is confirmed (append history; separate confirmed decisions, recommendations, open questions, and unimplemented work). Update PRD/decision docs only on substantive changes.
- **End-of-turn checklist**: Update `docs/progress/nautilus-development-status.md` in place (keep short, no competing "latest" snapshots) with actual status, changed files, migrations, tests, known issues, exact next task, and an update-history entry. Never overstate a vertical slice as a completed phase.
- **Proportionate dev & validation**: Prioritize a visible, usable increment enabled in the existing trial after focused checks on the changed journey and material data boundaries. Avoid mirror tests, speculative defensive layers, and unneeded generic frameworks. Reuse passing checks when tested code is unchanged; broaden tests only for shared behavior, data lifecycle changes, or failures.
- **APK 交付**：**凡需验证手机端功能或完成真机反馈修复，直接构建并交付 Android ARM64 Release APK（经模拟器升级校验后交付），不要停在电脑验证环境再询问是否打包**（模拟器检查≠真机验收）。仅在明确纯桌面/设计稿预审阶段才不打 APK。包放 Windows `Downloads/Nautilus`，新包验过后清理同平台旧包（含 `Downloads` 根目录历史副本），每平台保留最新包；禁删应用数据、签名密钥、备份或无关文件；无法删除的锁定包如实上报。
- **Commits & backups**: Create a local Git commit for reviewed task files once checks pass unless asked to keep uncommitted (use explicit file paths; exclude unrelated work and private runtime data). Ordinary UI/code edits and restarts need no DB backup; DB version numbers denote schema migrations, not extra environments.

## Trial Migration Authorization

- `tmp/nautilus-trial-20260919/` is development test data with standing authorization for ordinary dev schema migrations and enabling validated changes (do not ask per migration).
- Keep standard safeguards: use the migration tool, retain automatic pre/post backups, stop active writes, verify data integrity, and check the restarted service. Does not authorize DB wipes, restoring older backups, deleting unrelated files, or migrating production.

## Repository Safety Rules

- Never write access tokens, cookies, API keys, or user content into progress docs.
- Never modify migrations `001_initial` through `010_ai_conversation_scope`; add new schema changes from `011_*.sql`.
- Never use default `data/` for destructive or automated browser tests.
- Never modify, delete, or stage `diagnostic-backups/`.
- Never use broad staging commands like `git add .`.
- Bind services to `0.0.0.0` and report the WSL2 actual IP in run instructions.
