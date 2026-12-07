# 学海无涯开发纠正与经验

每条记录说明作者看到的问题、应避免的做法、下次怎样做，以及怎样看出已经改好。同类纠正更新原条目，可复用规则同步到仓库根目录的 [AGENTS.md](../../AGENTS.md)。

## 2026-12-06 · v104 真机冷启动偏慢且首页可见后立即点击仍卡「学习服务正在启动」

- **作者反馈**　①（v104）打开软件加载时间太长，且即使启动动画播完看到主页后立刻点击，仍需反应/等待一段时间才能进去；②（v105）压缩启动动画时长至 `250ms` 过短，启动动画未播完就被切走，要求保持原本约 `1000ms` 的完整启动动画播放时长。
- **根因与避免**　① 迁往原生 Jetpack Compose 后，[ComposeHostBridge.kt](../../native/android-runtime/src/main/kotlin/com/nautilus/pythonprobe/ComposeHostBridge.kt) 将 Cookie 仅保存在内存且 [LocalAppActivity.java](../../native/python-probe/app/src/main/java/com/nautilus/pythonprobe/LocalAppActivity.java) 直到整个 Python/FastAPI 启动完成（`1,175ms`）+ 串行 `GET /api/auth/status` 后才把 `ready` 翻为 `true`，完全绕开了已有的 Route B `NativeGatewayServer` + `NativeFastApi`（`1–3ms` 即就绪）；同时 [NautilusRootApp.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/NautilusRootApp.kt) 在 `ready == false` 时仅弹「学习服务正在启动」并丢弃点击；② [warm_projection.py](../../backend/app/warm_projection.py) 与 [NativeFastApi.java](../../native/python-probe/app/src/main/java/com/nautilus/pythonprobe/NativeFastApi.java) 仍停留在旧前端路径 `/api/learning/home/conversations`，漏掉了 Compose 学习室实际请求的 `/api/learning/home/conversation-hub`、`/api/learning/verifications` 与 `/api/profiles`；③ [LocalRuntimeService.java](../../native/python-probe/app/src/main/java/com/nautilus/pythonprobe/LocalRuntimeService.java) 沿用旧 WebView 时代的 `THREAD_PRIORITY_BACKGROUND` 把 `Python.start()` 压到小核、又在 `t=0ms` 启动 Node.js 争抢冷启 CPU；④ v105 过度压缩 `windowSplashScreenAnimationDuration` 至 `250ms` 且在 `164ms` 立刻撤下 `launchCover`，导致 `nautilus_splash_c4` 三环收敛（`755ms`）与锁定涟漪（`1020ms`）被中途截断。
- **应做**　① 用 AndroidKeyStore AES-GCM 封装 `sessionSealed`（登出/切档/导入强制清除、冷启实时核验 SQLite `sessions.revoked_at IS NULL`）让 Compose 在 `onCreate` 入口即接入 `NativeGatewayServer` + `NativeFastApi`，`ui-ready-fast` 在后台 ~`135ms` 即就绪，Python 附着后原地静默升级 Cookie 不递增 `generation`、不中断页面，并在 `NautilusRootApp` 保留 `pendingAction` 兜底不吞点击；② 新增 Compose 页面首屏 GET 接口时同步覆盖 `warm_projection.py` 与 `NativeFastApi.java`；③ 保持 `windowSplashScreenAnimationDuration = 1000` 并保留 `launchCover` 最短展示时长（约 `960ms` 随系统动画缩放，减少动态效果时为 `0ms`）+ `140ms` 淡出，让 C4 动画完整播完的同时正好掩盖完整后台初始化，揭示主页瞬间即全量就绪零等待。
- **验收**　小米 13 真机 `am force-stop` 确认旧 PID 消失后冷启：`fast-boot-ready 79ms`、`ui-ready-fast 134ms`、`home-revealed 1,112ms`（C4 完整播完平滑淡出）、`ui-ready-live 1,137ms`，首页显露瞬间「继续 →」即亮且全部读写操作零等待、零「学习服务正在启动」提示。

## 2026-12-04 · v96 真机 6 项体验反馈：重新生成置顶、内置生图提示词时机、生成中切模调档、选图上传提速、原版联网搜索还原与红色手掌停止提示

- **作者反馈**　① 重新生成回答时应像新问题一样把对应用户气泡重新置顶到视口顶部；② Astra 6.2 调用生图工具时点开抽屉在生成期间不显示提示词、要等图片生成后才显示，而 DeepSeek 无此问题；③ 回答尚未停止时不能切换模型和思考强度（老毛病须彻底修掉）；④ 点击拍照/图片/文件加载偏慢且输入框顶部弹出进度条，排查原因并提速；⑤ 联网搜索弹窗被过度简陋化，须恢复原版精工界面；⑥ 「生成已停止。」太丑，改为红色字体居中显示并在文字左侧配红色手掌图标。
- **根因与避免**　① [StudyRoomViewModel.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/StudyRoomViewModel.kt#L238) 写了 `pinTurnNonce = now.pinTurnNonce + if (answer == null) 1 else 0`，刻意跳过了重新生成时的置顶触发；② DeepSeek 走本地 harness `generate_image` 函数调用（模型先输出完整 `prompt` 参数再执行），而 Astra 6.2 走 OpenAI Responses 服务端内置 `image_generation_call`，上游在 `response.output_item.added` 阶段本身不返回 `prompt`，且 [model_extras.py](../../backend/app/model_extras.py#L239) 未监听中途 `response.image_generation_call.*` 事件，抽屉也缺运行态占位提示；③ [RoomComposer.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/RoomComposer.kt#L103-L110) 把模型与思考入口绑在 `enabled = !state.busy` 且 `work()` 在 `state.busy` 时直接返回，无故锁死了为下一轮预切模型/思考强度；④ [RoomComposer.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/RoomComposer.kt#L134-L166) 把系统选图/拍照 `files.select()` 包进 `work { ... }`，导致系统相机/相册尚未返回就提前亮起 `LinearProgressIndicator` 并锁死输入栏；同时上传 `RequestBody` 未报 `contentLength()` 走 `chunked` 拆包，附件条请求 `/preview/1` 又触发 [material_files.py](../../backend/app/material_files.py#L84) 用 Pillow 将手机 12MP 原图无损重编码为巨型 PNG；⑤ [StudyPickers.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/StudyPickers.kt#L113-L145) 用 3 行裸 `PickerRow` 替代了原版 [SearchControls.tsx](../../frontend/src/SearchControls.tsx) + [SearchModeArt.tsx](../../frontend/src/SearchModeArt.tsx) 的顶栏（返回/恢复默认/设置齿轮）、三段胶囊、插画 Hero 横幅、3 列服务卡片与高级参数；⑥ [StudyRoomScreen.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/StudyRoomScreen.kt#L210) 仅渲染左对齐灰字 `Text("生成已停止。", color = c.muted)`。
- **应做**　① 重新生成同样递增 `pinTurnNonce` 将对应用户气泡平滑置顶；② **生图工具改为「优先调用本地 `generate_image`（用户完全控制模型/参数且第 0 秒立显提示词），仅当本地工具调用失败时才在该轮后续步骤激活提供方服务端内置 `image_generation` 回退」**，`model_extras.py` 同步补齐监听 `response.image_generation_call.*` 中途事件与抽屉等待占位；③ 模型选单与思考强度入口与 `state.busy` 解耦（生成期间随时可为下一条回答切换模型与思考档位，不影响在途运行）；④ 系统选图/拍照移出 `work()` 零延迟直接拉起，选中后先用本地 `Uri` 瞬时显示附件缩略芯片并在后台上传（取消顶部突兀整行进度条），上传携带已知 `contentLength()`，且 `/preview/1` 支持缩略图尺寸参数避免 12MP 巨型 PNG 重编码；⑤ 1:1 还原原版联网搜索抽屉（常规中性色顶部把手、顶栏四键、三段胶囊、纯净无小字的三态矢量/品牌 Hero 卡、3 列服务网格与高级参数折叠）；⑥ 停止态改为居中红色 `Hand` 手掌图标 + 红色「生成已停止」。
- **验收**　先交可交互网页预览（覆盖全部 6 项，昼夜双态 Playwright 零错与逐张截图目视验收），待作者确认后再派发 `codex/gpt-6.2-astra xhigh` 落入 v97 并无线安装到小米 13。

## 2026-12-04 · v95 真机反馈：DeepSeek 思考首显延迟诊断、全套工具行内耗时/红圈失败态与半屏抽屉、RikkaHub 思考样式及弹窗精简

- **作者反馈**　① 使用 DeepSeek 时思考内容要过好几秒才能看到，倾向于是代码 bug 而非纯上游延迟；② 调用生图及全套学习室工具时，行内须显示已过时间，失败时文字变红并在行右加上红圈红感叹号，点击后须弹出**半屏底部抽屉**（不盖满全屏），结构依次为：工具名称 → 调用命令与参数 →（生图）提示词 → 执行结果（用颜色鲜明区分成功与失败），先画涵盖全部工具的网页预览；③ 思考过程仍未还原原版/RikkaHub 风格，须对照原源码与 RikkaHub 重做预览；④ 模型选单顶部删去啰嗦的「选择模型」，思考设置弹窗删去顶部「思考设置」与底部「用于下一条回答。」，保留「设为此模型默认值」，且**调节思考强度绝不能自动关闭弹窗**，须允许用户自由反复调节。
- **根因与避免**　① [StudyRoomViewModel.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/StudyRoomViewModel.kt#L329-L338) 将 `RunEvent.Delta(REASONING)` 仅写入 `message.reasoningContent`，而 [StudyProcessCard.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/StudyProcessCard.kt#L46-L61) 一旦 `generation_trace` 存在 `reasoning` 节点就只读 `part["text"]` 忽略实时增量；同时 [ai_runtime.py](../../backend/app/ai_runtime.py#L525-L536) 在事件循环主线程每 200ms 对增长中的 `generation_trace` 执行同步 SQLite 事务提交，[function_tools.py](../../backend/app/function_tools.py#L429) 漏掉兼容中转的 `delta.reasoning` 兜底字段，且发送前存在串行预请求；② [StudyProcessCard.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/StudyProcessCard.kt#L175-L254) 的 `Thought` 标题漏加 `Modifier.weight(1f)` 致箭头紧贴文字、竖轴线硬编码偏移未对齐图标中心、思考正文纯文本未渲染 Markdown、工具行漏显耗时与红色失败态/红圈感叹号、且 `StudySheet` 铺满高屏未按四段结构分色呈现；③ [RoomComposer.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/RoomComposer.kt#L243) 调 `ReasoningSheet` 回调时走了 `work { ... }`（默认 `close = true`），导致每次拖动滑杆或点刻度即刻关窗。
- **应做**　① 实时把 `RunEvent.Delta(REASONING)` 增量合并到当前运行中的 `reasoning` 节点（并在 `function_tools.py` 补 `delta.reasoning` 兜底、避免流式思考每 200ms 阻塞事件循环刷盘），同时保留分段耗时诊断数据；② 思考过程严格 1:1 还原原版 `StudyProcess.tsx` + RikkaHub 风格（右侧齐缘箭头、图标上下留气口的精准纵轴线、Markdown 渲染的 144px 柔雾流式视窗与「↓ 回到最新」、工具行内实时/定格耗时 + 失败红字与右侧红圈感叹号、半屏底部四段式分色工具详情抽屉覆盖全部工具）；③ 精简模型选单去「选择模型」标题、思考设置去「思考设置」与「用于下一条回答。」且改 `work(close = false)` 支持连续自由调节。
- **验收**　先交付可操作网页预览（覆盖昼/夜、RikkaHub 思考过程完整流式回放、全套 20+ 工具行内与成功/失败半屏四段抽屉、精简版模型选单与不自动关闭的思考设置弹窗）并通过 Playwright 零错与逐张截图目视验收，经作者确认后再派发 `codex/gpt-6.2-astra xhigh` 落入 Compose v96。

## 2026-12-03 · v94 真机反馈：思考步骤过滤、模型选单弹层卡顿/去白框、思考动效原速与资料/附件图片直显

- **作者反馈**　① 思考过程仍显示无用的「模型调用」步骤，应严格照抄原版前端过滤逻辑；② 点开模型选择抽屉动效奇怪（开头慢/卡住一截再突然顺滑全弹），且模型图标外圈不要套白框/边框，须透明背景直接放对应位置；③ 思考过程图标动画播放太快，须按原速播放；④ 回答三点→「回答资料范围」与输入框 `+`→「已上传附件」/「对话资料」里图片只显示文件名，必须直接显示图片缩略图（并可点开看大图）。
- **根因与避免**　① [StudyProcessCard.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/StudyProcessCard.kt) 的 `processRows` 漏掉了 [AssistantResponse.tsx](../../frontend/src/AssistantResponse.tsx#L385) 的 `if (part.type === 'activity') return Boolean(part.message || part.label !== '模型调用')` 过滤，导致空白「模型调用」步骤泄露进时间线；② [RoomModelPicker.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/RoomModelPicker.kt) 在弹窗打开后才串行请求 `providers` + `model-ability-specs` + 逐个 `connection`，导致 `ModalBottomSheet` 先以极矮空高度弹出停顿、数据返回后再猛地蹿高，且给图标外包了 `.background(c.surface, slot).border(1.dp, c.line, slot)` 形成外框；③ [StudyBrand.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/StudyBrand.kt) 首帧 `motion == null` 时把回退时长 `960ms` 写进 `rememberInfiniteTransition().animateFloat`，导致 DeepSeek（原周期 `14433ms`）、OpenAI（`2800ms`）、Gemini（`2200ms`）、Nautilus（`1900ms`）以高达 2–15 倍速狂转；④ [ReplyActions.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/ReplyActions.kt) 与 [StudyPickers.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/StudyPickers.kt) 仅渲染纯文字文件名，未挂载 `RoomImage`/`ZoomableImage` 缩略图预览。
- **应做**　① `processRows` 严格 1:1 复刻 `AssistantResponse.tsx` 的 `activity` 过滤与工具图标映射；② 模型选单抽屉首帧固定高度（`fillMaxHeight(0.75f)` + 内部滚动区）、在房间级并行预取并缓存列表消除弹层跳变，移除模型图标外的背景底板与边框让透明矢量标直出；③ `StudyBrand` 改用单调时钟 `withFrameNanos` 等 `motion` 加载完毕后按 `motion.duration` 原速精确驱动帧序号；④ 「回答资料范围」与「已上传附件 / 对话资料」对图片/PDF 资料直接展示真实缩略图并支持点击进入 `StudyPictureViewer` 看大图。
- **验收**　单测覆盖 `activity("模型调用")` 过滤、`StudyBrand` 各品牌原速帧推进与资料预览 URL 解析；打 v95 ARM64 Release APK 并无线安装到小米 13 真机核验。

## 2026-12-03 · 小米 13 真机打开含公式对话闪退（Android ICU 正则禁未转义 `}`）

- **作者反馈**　真机打开「大模型开山论文辨析」对话立即闪退。
- **根因与避免**　通过无线 ADB 抓取真机崩溃日志定位至 [StudyFormula.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/StudyFormula.kt#L66)：`Regex("""\\begin\{([bpv]?matrix)}([\s\S]*?)\\end\{\1}""")` 中的两个右大括号 `}` 未转义。桌面 JVM 的 `java.util.regex` 容忍未转义 `}`（因此 `:compose-ui:testDebugUnitTest` 全部通过），但 Android 真机底层采用 **ICU 正则引擎**（`com.android.icu.util.regex.PatternNative`），遇到量词外的未转义 `}` 会直接抛出致命 `PatternSyntaxException`，导致任意包含数学公式的对话打开即闪退。
- **应做**　Android Kotlin/Java 代码中所有字面量 `{`、`}`、`[`、`]` 均必须显式转义（`\\begin\{([bpv]?matrix)\}([\s\S]*?)\\end\{\1\}`），高频正则提取为文件级常量避免逐次编译，并补充覆盖正则 ICU 语法（拒绝未转义字面量 `}`）与公式解析的单元测试。
- **验收**　单元测试通过且扫描全库 Compose/Runtime 正则无未转义字面量 `}`；打 v94 Release APK 无线覆盖安装到小米 13 后打开「大模型开山论文辨析」零崩溃，公式正常显示。

## 2026-12-03 · v92 原生 Compose 学习室严重偏离原版 UI/UX 与键盘开合作品闪屏

- **作者反馈**　v92 纯原生 Compose 版学习室 UI/UX 与原版差距过大，要求先按源码构建 1:1 一模一样的网页预览审阅，再逐项还原：① 思考过程布局与原版完全不同，须按原布局还原；② 交互式作品右上角「查看代码」不要用文字按钮，须沿用原版代码/作品切换图标，但保留最右侧「最大化」图标；③ 回答底部一排操作图标与原版不一致，必须一模一样、不得乱改；④ 输入框图标与原版不一致，思考光效（G3/G1）完全丢失，模型选择菜单、思考强度与计时抽屉均与原版面目全非；⑤ 点击输入框弹出和折叠软键盘时，交互式作品会闪一下。
- **根因与避免**　v92 在将 `frontend/src/` 迁往 Jetpack Compose 时，未经视觉 1:1 对照便直接用 Material 3 默认实心图标与简陋控件（`Icons.Default.Psychology`/`Timer`/`Info`/`MoreHoriz`、`TextButton("查看代码")`、普通 `ModalBottomSheet`、`OutlinedTextField`、`FilterChip`）替换了原版精工设计与 Lucide 线框图标体系，且直接删丢了以下核心 UI/UX：① [StudyProcess.tsx](../../frontend/src/StudyProcess.tsx) + [study-process.css](../../frontend/src/styles/study-process.css) 的白底/黑夜描边卡片、紧凑胶囊 `max-width` 展开收起、红蓝扫光标题、纵向时间轴竖线、前 N 步收纳、144px 柔雾遮罩固定思考视窗与 `0.62fr : 1.28fr` 双栏模糊聚焦叠卡；② [GenerativeWidget.tsx](../../frontend/src/GenerativeWidget.tsx) 的 `34×34px` 细框 `CodeXml`/`PanelsTopLeft` 图标按钮；③ [LearningRoomLayout.tsx](../../frontend/src/LearningRoomLayout.tsx) + [AnswerInfo.tsx](../../frontend/src/AnswerInfo.tsx) 的底排 `Copy` / `RefreshCw` / `GitBranch`（擅自藏进三点菜单） / `CircleAlert`（带 218px 六项收据浮层） / `Ellipsis`（资料范围/搜索来源）；④ [study-room-motion.css](../../frontend/src/styles/study-room-motion.css) 的 `G3` 棱镜底光流彩与 `G1` 红蓝流光刃思考光效、圆形浅底 `+`/`Mic`/`Send`、定制 `225°` 仪表盘 `<ReasoningDial>`、航线曲线 `<ReasoningRoute>` + 连续滑杆、[ConversationModelPicker.tsx](../../frontend/src/ConversationModelPicker.tsx) 的红斜杠标题/常用模型双列收藏/DN2 切角品牌徽章/纯图标输入输出模态标签/选中红蓝渐变与红竖条、[StudyClockControls.tsx](../../frontend/src/StudyClockControls.tsx) + [ClockWheel.tsx](../../frontend/src/ClockWheel.tsx) 的双页横滑计时与磨砂滚轮、栏内就地暂停/结束/读秒；⑤ [StudyRoomScreen.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/StudyRoomScreen.kt) 把 `Modifier.imePadding()` 挂在包住 `LazyColumn.hazeSource(haze)` 的外层 `BoxWithConstraints` 上，软键盘开合逐帧缩放 `LazyColumn` 与 Haze 离屏 `GraphicsLayer`，既触发 `AndroidView(WebView)` 硬件层重建重绘，又在列表视口缩小时触发 `LazyColumn` 回收并调用 [ArtifactSandboxView.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/media/ArtifactSandboxView.kt) 的 `DisposableEffect -> browser.destroy()` 与默认白底重新 `loadDataWithBaseURL`，引发明显白闪。
- **应做**　① 严禁在原生重构中用 Material 默认实心图标、文字按钮或简陋表单替代已定稿的 `frontend/src/` 精工 UI/UX；所有图标路径、尺寸、间距、圆角、色值、动效与弹窗层级必须严格以 `frontend/src/` 为唯一视觉真源，重构前由 Lead 先产出 1:1 源码还原的可操作预览供作者确认，再逐项像素级对照落地；② 交互式作品顶栏右对齐仅保留 `CodeXml`/`PanelsTopLeft`（`34×34` 细框图标）+ 同规格 `Maximize2`/`Minimize2`（全屏态切换）及代码态 `Copy` 图标；③ 软键盘开合时保持 `LazyColumn` 恒高不缩放（仅底部输入栏与 `contentPadding.bottom` 跟随 IME inset 同步位移，避免 `hazeSource` 离屏层与 `LazyColumn` 视口逐帧重排回收），同时将 `ArtifactSandboxView` 的 `WebView` 背景设为匹配主题色、由房间级 `ArtifactWebViewPool` 保活，并在挂载期启用 `offscreenPreRaster = true` + `View.LAYER_TYPE_HARDWARE`（避免 Haze 小裁切区二次采样导致 Chromium 裁白可见区上半瓦片）。
- **验收**　① 先审 1:1 源码还原网页预览（昼夜双态覆盖思考过程展开/收起/双栏搜索源、交互作品图标顶栏与全屏、回答底排 5 图标+收据浮层、输入框 G3/G1 思考光效+4+2 图标+244px 浮层+模型选单+航线思考强度+双页滚轮计时）；② 原生 Compose v93 落地后通过 84/84 单测、0 Material 默认图标、Android 15 模拟器保数据覆盖升级及逐帧录屏实测（棋盘作品在键盘开合期间由 70/114 帧局部留白降至 0/51 帧留白）。

## 2026-12-03 · v90 小米 13 原生 Compose 学习室真机验证：120Hz 丝滑通过，禁用 `imeNestedScroll()` 误拉键盘

- **作者反馈**　v90 原生 Jetpack Compose + Haze 真实背景毛玻璃在小米 13 真机上整体很丝滑，但向下/滑动浏览消息列表时会自动展开软键盘，要求禁止此行为并直接进入 Phase 1B。
- **根因与避免**　[StudyRoomScreen.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/StudyRoomScreen.kt) 在 `LazyColumn` 上挂了 `Modifier.imeNestedScroll()`。Android Compose 的 `imeNestedScroll()` 是双向嵌套滚动控制器，在列表触底或拖动过滚时会主动唤起系统输入法。严禁在聊天消息列表上无条件挂载会主动拉起键盘的 `Modifier.imeNestedScroll()`。
- **应做**　移除 `LazyColumn` 上的 `Modifier.imeNestedScroll()`，仅保留 `WindowInsets.ime` + `Modifier.imePadding()`，确保软键盘只在用户显式点击输入框时以原生 120Hz 展开，滚动消息列表绝不误弹键盘。
- **验收**　原生学习室列表上下滑动、触底回弹均不拉起软键盘；点击输入框正常 120Hz 唤起键盘，返回/收起正常归位。

## 2026-12-02 · v88 真机反馈：生成中隐藏回复操作栏、透明毛玻璃键盘掉帧与 WebView/三运行时架构瓶颈

- **作者反馈**　① 学习室 AI 回答生成过程中不应显示底部的复制/重试/分支/信息等一排操作按钮；② v88 在文字滑到底部时键盘升降仍达不到 120Hz，文字未滑到底部时弹出与折叠键盘更卡，怀疑与输入框透明毛玻璃有关；③ 后台放置一段时间切回前台会报「启动失败」、体验像网页，且安装包 135 MB 过大，要求讲清真实架构并制定性能与体积优化方向。
- **根因核实**　① [AiLearningRoom.tsx](../../frontend/src/AiLearningRoom.tsx) 第 1953 行无条件渲染 `<LearningReplyActions>`，未在 `message.status === 'streaming'` 时隐藏；② [study-room-motion.css](../../frontend/src/styles/study-room-motion.css) 第 22 行给 `.composer-shell` 加了 `backdrop-filter: blur(var(--glass-blur, 8px)) saturate(140%)`，当未滚到底部、正文位于输入框正下方时，键盘升降每一帧毛玻璃滑过文字都要触发 Chromium 整块回读帧缓冲与高斯模糊重算，严重掉帧；且 `WindowInsetsAnimation` → `evaluateJavascript` 跨进程异步本身存在 1–3 帧延迟，存在 WebView 架构天花板；③ 后台切回「本机服务启动失败」源于 `LocalRuntimeService`（本机 Python/FastAPI 服务）被系统后台冻结/回收后，WebView 仍请求已失效的本机端口；④ 实测拆包 135.6 MB APK 体积构成：`libnode.so` 35.9 MB（解压 111.9 MB）+ 三套离线字体 24 MB + 内置 Chaquopy Python 3.13 约 30 MB + Pyodide Wasm Python 23.1 MB + Rust Sync 6.1 MB，而 Android 原生代码仅 1.04 MB。
- **已实施与后续规划**　① 已在 v89 落地：生成期间隐藏普通学习室与题目讨论的回复底部操作栏（回答完成/失败/取消后再出现）、严格保留输入框毛玻璃不动、补齐 Android 后台切回自愈链路（网关失败复位、后台 300ms 端口探活、旧停/新启串行队列、网关换端口同步修正 Python 公开地址、`onResume`/`onServiceDisconnected`/`onReceivedError`/`onRenderProcessGone` 自动静默恢复 + 兜底「重新启动」按钮）；② 作者确认下一步转向 **Android 原生 Jetpack Compose 重构**（保留原 `frontend/` 供后续桌面/跨平台移植，复用现有 Python 后端与 SQLite/Sync 内核）。

## 2026-12-02 · v87 小米 13 真机软键盘升降消息列表瞬跳卡顿与 Gemini 手机版发送置顶/长回答原地停留

- **作者反馈**　① 学习室点击输入框弹起与收回软键盘时，输入框本身滑动丝滑，但上方回答正文文字没有跟手平滑移动，而是在键盘停下瞬间直接瞬跳上去/掉下来，观感极卡；② 借鉴 Gemini 手机版滚动体验：用户每发出去一条新消息，自动把刚发出的消息放到最上面（像第一条消息一样），且 AI 生成与回答完毕后若回答很长，严禁自动跳转到最末尾，必须停留在原地。
- **根因与避免**　① v86 虽给输入框做了 120Hz `--nautilus-ime-inset` GPU `translate3d`，但 `.ai-message-list` 只绑定了 `onEnd` 才突变的 `--nautilus-ime-settled` 并在 `nautilus-ime-settled` 事件里一次性写 `list.scrollTop = list.scrollHeight`——导致动画 250ms 期间消息纹丝不动，动画结束瞬间整块消息瞬移 300px（收起时反向瞬掉 300px），且旧 Playwright 测试只直接跳变 `0→300` 未测中间帧；② `LearningRoomLayout.tsx` 把 `followSignal={lastAnswer}` 与 `composerSlot`/`notices` 的 `ResizeObserver` 都绑成 `ref.current.scrollTop = ref.current.scrollHeight`，导致流式生成和回答完毕时强制把用户拉到最底端，也没有动态尾部占位把新发消息顶到首屏顶部。
- **应做**　① `LocalAppActivity.java` 在每次 `onProgress`/`onEnd` 更新 `--nautilus-ime-inset` 的同一条 `evaluateJavascript` 内直接同步调用 `window.__nautilusImeFrame(value, settled)`（去掉 `>= 0.25f` 粗阈值），前端在 `.ai-message-list` 内层包 `.ai-message-track`（仅动画期间设 `will-change: transform`、结束即清，避免长对话常驻巨型纹理，且严禁平移滚动容器本身造成收起顶部漏空），帧内零 DOM 读、按真实内容遮挡量与输入栏 1:1 同帧 GPU 滑行，`onEnd` 同帧同步切换 `--nautilus-ime-settled`、`scrollTop` 并清零 `transform` 实现 `< 0.5px` 无缝交接（短对话/未贴底阅读时不误推内容）；② 实现 Gemini 手机版滚动模型：首次打开旧对话落地底部一次；每次用户发出新消息/重试/语音发送/打断发送时，计算尾部 `.ai-turn-spacer` 动态高度并平滑将刚发出的 `.ai-message--user` 滚至视口顶部（保持顶栏可见）；流式思考、长回答展开及生成完毕全程**严禁自动拉底**，仅随内容增长动态收窄 `.ai-turn-spacer` 至 `0px` 并让视口停留在原地，真实内容超出视口下方时显示轻浮「↓ 回到底部」圆钮。
- **验收**　Playwright 393×873 逐帧模拟 `0→60→120→180→240→300→settled` 及反向收起，断言每帧消息底部与输入框顶部 1:1 联动且 `onEnd` 交接跳变 `< 1px`、短对话与上滑阅读态消息零误移；多轮对话发新消息后新气泡平滑置顶至视口顶部（`y ≈ topInset`），长回答流式输出及完成后 `scrollTop` 保持原地不自动滚底，点击「↓ 回到底部」平滑达底；Android 15 模拟器保数据升 v88 实测键盘升降全帧平滑并交付 APK。

## 2026-12-02 · v85 小米 13 真机图片查看器越界卡顿、收键盘黄底空挡与学习室性能排查

- **作者反馈**　① 查看图片点开后未正确居中完整显示、右边大块不可见，缩小时无法自由向右拖动，缩放/拖动不跟手发卡；② 图片标题很长时会把右上角下载和编辑按钮挤出屏幕；③ 手机版底部不要显示「最大化」标志，且缩放按钮必须居中；④ 点击输入弹键盘再收起时输入框下滑极卡顿且露出黄底空挡；⑤ 整体性能偏慢需系统优化。
- **根因与避免**　① `.study-picture-viewer[open]` 用了 `display: grid; grid-template-rows: auto minmax(0,1fr) auto` 却漏写 `grid-template-columns: minmax(0, 1fr)`，导致长标题 `white-space: nowrap` 把整张网格列撑宽至 700–1200px，同时炸掉右上角按钮位置、底部缩放条居中基准、图片适应宽度与拖拽边界；② `StudyPictureViewer.tsx` 在 120Hz `pointermove` 上同步读写 `clientWidth`/`getBoundingClientRect()`/`style.width`/`output.value`，触发布局抖动并迫使全屏 `backdrop-filter: blur(18px)` 逐帧重算；③ `base.css` 全局 `:root`/`html` 仍残余旧版暖黄底 `#eee9df` 与 6px 点阵图，叠加 `.formal-workspace.has-room { height: 100dvh }` 与 `LocalAppActivity.java` 仅在 `applyInsets` 一次性突改 `root.setPadding`（无 `WindowInsetsAnimation.Callback` 帧同步），导致收键盘瞬间 WebView 重排滞后露出大块黄底空挡；④ 学习室存在多项叠加性能瓶颈：`.ai-message-list` 上挂了 `transition: clip-path 320ms` 破坏 GPU 合成滚动；`.composer-shell` 对 `backdrop-filter` 和多重阴影做过渡并叠加三段滤镜；`AiLearningRoom.tsx` 把 `draft` 放在顶层导致每打一个字重渲染全部历史消息且在 `.map()` 内 `O(N²)` 重算 `shareItems`/`attempts`；`LearningComposer` 把 `value` 放进创建 `ResizeObserver` 的 `useLayoutEffect` 依赖数组导致每打一个字销毁重建 `ResizeObserver`。
- **应做**　① 图片查看器显式设 `grid-template-columns: minmax(0, 1fr)` 与 `header strong { flex: 1 1 0; min-width: 0 }`，手机端隐藏「最大化/适应屏幕」按钮并居中底部缩放条；② 图片缩放/拖动仅在 `onLoad`/`ResizeObserver` 测尺寸，交互期零 DOM 读、零宽高写，全量走 `rAF` + GPU `translate3d`/`scale`，并用 `contain: strict` 隔离舞台避免重算背景高斯模糊；③ 全局 `html`/`body` 改纯白 `#ffffff`（黑夜 `#0f1722`）去点阵，`.formal-workspace.has-room` 改 `height: 100%`；④ Android API 30+ 在 `LocalAppActivity.java` 接入 `WindowInsetsAnimation.Callback` 与 `NautilusIme.setOverlay`，学习室内保持 WebView 恒高并由 120Hz `--nautilus-ime-inset` 驱动输入框纯 GPU `translate3d` 紧贴键盘滑行，结束时同步 `--nautilus-ime-settled`；⑤ 去掉 `.ai-message-list` 的 `clip-path` 动画与 `.composer-shell` 的 `backdrop-filter` 过渡，用 `React.memo`/`useMemo` 彻底隔离 `draft` 输入与消息列表重渲染，拆分 `ResizeObserver`，对历史已完成消息加 `content-visibility: auto`。
- **验收**　Playwright 393×873 实测：超长 200 字图片标题下右上角下载/编辑按钮仍在屏内、手机端无最大化按钮、底部缩放条水平中心偏差 `< 1px`、图片首开完整居中不裁切、放大与缩小拖拽自由且无 `style.width` 变更、模拟键盘 `--nautilus-ime-inset` 升降零黄底露出、连续输入 20 字消息列表重渲染次数为 `0`；Android 15 模拟器保数据升 v86 复核零崩溃并直接交付 APK。

## 2026-12-01 · 手机端功能验证须直接打包 APK，不要只给电脑验证环境

- **作者纠正**　完成 8 项手机端真机反馈修复后，只更新了电脑试用环境并反问“是否现在打包 v85 APK”。作者明确指示：「假设是验证手机端的功能，那么就直接打包，不要给我电脑验证环境」。
- **避免**　不要在手机端功能改动或真机缺陷修复完成后，停在电脑试用环境让作者先看网页或反问是否需要打 APK。
- **应做**　凡验证手机端功能或真机反馈修复，前后端定向回归通过后直接递增 `versionCode`/`versionName`、下发 Codex 构建 Android ARM64 Release APK 并完成模拟器保留数据升级与核心截图验证，再直接交付到 Windows `Downloads/Nautilus` 并清理同平台旧包（同步停掉多余电脑试跑/不把电脑预览当作交付终点）。
- **验收**　手机端修复类交付回合直接给出已放至 `Downloads/Nautilus` 的最新 APK 路径、字节数、SHA-256 及模拟器升级核验结果。

## 2026-12-01 · v84 小米 13 真机 8 项架构与交互缺陷复盘

- **作者反馈**　① 搜索网页行应把搜索词放同一行（过长单行省略）；② 生图/Responses 正文冒出 `cite turnXXXXXview()` 内部标记；③ 调用内置生图时顶行计时停在 `0.0 秒`，且顶行秒数应为对话发出起的整体耗时而非纯思考时长；④ 内置生图工具抽屉看不到命令/提示词等工具调用细节；⑤ 带搜索回答的三点菜单弹窗背景非纯白；⑥ 搜索结果连站标和预览图都加载不出来；⑦ 思考过程手机手动上滑停止滚动与「回到最新」按钮失效；⑧ 切换 DeepSeek 模型后不知道 harness 暴露了生图工具（ChatGPT 可以）。
- **根因与避免**　① `ai_runtime.py:372` 写了 `if self.harness is not None and not search_enabled:`，开启「模型内置搜索」时整条 `harness` 被绕过，ChatGPT 靠提供方内置生图存活而 DeepSeek 丢光所有 harness 工具；② `native_providers.py:_source` 只返回 `title/url`、不填 `favicon_url`/`thumbnail_url`，前端因此根本没发图标/预览请求；③ `native_providers.py` 与 `function_tools.py` 未清洗上游 Responses PUA `\ue200...\ue201` 与 `cite turn...` 标记；④ `StudyProcess.tsx` 的 `StudyThought` 漏写手机 `onTouchStart/onTouchMove` 且每次增量调用 `scrollTo({ behavior: 'smooth' })` 抢夺手指滚动；⑤ `AnswerSources.tsx` 通过 `<DialogPortal>` 挂在 `body` 下继承了历史暖黄 `--paper: #f8f4eb`；⑥ `model_extras.py` 与 `harness_stream.py` 未把生图 `call_args` / `prompt` / `revised_prompt` 写入事件，抽屉也未按工具调用格式渲染；⑦ 顶行只累加 `reasoning` 时长并在工具期冻结导致无推理直调生图恒为 `0.0 秒`。
- **应做**　① 在 `function_tools.py` 合并原生搜索工具与 harness 函数工具并透传搜索事件，去掉 `not search_enabled` 互斥门控；② 顶行秒数从对话发出/运行开始连续计时为整体耗时；③ 搜索行同行显示搜索词并单行省略，新增安全限流/防 SSRF 的后端网页元信息接口补齐真实 `favicon_url` 与 `thumbnail_url`（前端异步淡入不阻塞回答）；④ 流式清洗 Responses 内部引用标记；⑤ 生图/工具事件写入完整 `call_args` 并在抽屉按工具调用格式展示；⑥ 三点弹窗显式设纯白 `#ffffff`；⑦ 思考视窗补齐触摸手势门控、同步 `followingRef` 与直接滚底，恢复上滑暂停与「回到最新」。
- **验收**　后端 pytest 覆盖 DeepSeek 开启原生搜索仍暴露 `generate_image`、`cite turn0view0`/PUA 清洗、生图 `call_args` 透传、网页元信息解析与 SSRF 拒绝；前端 393×873 Playwright 覆盖手机触摸上滑思考窗暂停+显示「回到最新」、调用内置生图时整体耗时递增、生图抽屉显示命令/提示词/参数、搜索行同行单行省略、三点弹窗纯白背景、站标与预览图加载。

## 2026-12-01 · 功能模型缺图像生成模型、多余重复副标题与模型内置工具页签排版/逻辑错乱

- **作者反馈**　① 「设置 → 功能模型」里只有建议生成模型和标题生成模型，缺少图像生成模型；② 该页顶栏大标题已是「功能模型」，页面里又重复加了丑陋的 `01 // 功能模型` 副标题，且表单 UI 过于简陋；③ 「编辑模型 → 内置工具」页签排版错乱，并且当模型类型已经选为「图像模型」时，内置工具居然还显示「提供方内置生图」开关。
- **避免**　不要在二级设置页顶栏大标题与单区块内容同名时再重复堆叠 `01 // 同名` 副标题；不要把 `.pm-scroll label { display: grid }` 与 `.pm-scroll input { width: 100% }` 无过滤地作用在开关行和 `input[type=checkbox]` 上导致开关错位撑爆；不要只按提供方协议判断内置工具而忽略模型自身类型（图像/嵌入模型绝不显示“提供方内置生图”等对话工具）。
- **应做**　① 「功能模型」页去掉重复副标题，以精工三卡并列展示「建议生成模型 / 标题生成模型 / 图像生成模型」（其中图像生成模型与 `/api/ai/image-generation-model` 及学习室工具双向共用同一数据源，下拉选单优先置顶图像模型并标注提供方）；每个已选/可选模型左侧必须优先展示真实品牌 SVG 图标（`modelBrand` 解析，黑夜对单色图标反白），仅当无对应品牌图标或为“跟随当前对话/未配置”时才回退到占位图标模式；② 「编辑模型 → 内置工具」隔离开关行样式并复用统一 DN2 `.sp-switch` 与同行切角保存键；③ 当模型类型为「图像」或「嵌入」时，前端隐藏「内置工具」页签（或仅展示简洁不可用说明），后端 `hosted_target` 同步校验模型类型返回空列表并拒绝开启。
- **验收**　白天与黑夜 393px 视图下核对：① 「功能模型」页零 `01 // 功能模型` 重复副标题、包含图像生成模型且下拉行高 ≤46px、对勾图标 ≤16px；② 对话模型「内置工具」开关左右齐平、使用 DN2 斜切开关、工具型号输入与保存键同行对齐；③ 切换模型类型为「图像」或「嵌入」后不再显示「提供方内置生图」开关且后端同步拒绝。

## 2026-12-01 · 学习室思考自动折叠、固定视窗、正文去尾附来源与展开丝滑动效

- **作者反馈**　① 思考与工具步骤结束后开始输出最终回答时，最外层思考卡片没有自动折叠关上；② 单段思考内容没有固定窗口大小，一直在页面里无限扩张，且单段思考结束后未自动折叠；③ 模型在思考过程中进行网络检索后，正文末尾多余带上了「本轮搜索来源」；④ 折叠/展开最大思考卡片时没有丝滑动效，而是直接瞬变过去；⑤ 正文输出需引入兼顾速度与美观的打字机动效（参考 ChatGPT 桌面端并与业界方案对比）。
- **避免**　不要把 `StudyProcessHead` 的展开态写死为 `useState(true)` 而不随进入正文/完成自动收起；不要用无法过渡的 `width: auto ↔ fit-content` 切换思考卡片宽度（会触发瞬间跳变和内部文字剧烈折行重排）；不要把单段思考直接渲染成无上限高度的长块；不要在正文末尾追加 `<details><summary>本轮搜索来源</summary>`；不要把 `display: inline-flex` 直接覆盖 `[hidden]` 属性。
- **应做**　① 单段思考采用固定限高窗口（流式活跃期锁定约 144px 固定视窗、上下边缘柔雾渐隐、自动平滑滚底、上滑暂停并显示「回到最新」），该段思考一结束即丝滑自动折叠；② 当思考与工具阶段结束、开始输出最终正文时，最外层大思考卡片自动丝滑折叠为紧凑胶囊（仅失败/中断保留展开）；③ 大思考折叠/展开改用实测 `max-width` + 锁定内部宽 `--open-w` + `grid-template-rows` + `opacity` + GPU `transform: scale()` 图标缩放与箭头旋转，确保宽/高同步缓动且内部零折行抖动；④ 彻底移除正文末尾「本轮搜索来源」，检索来源只留在思考过程步骤及回复更多入口；⑤ 打字机动效先交付多方案可操作网页原型（含仿 ChatGPT 桌面端柔雾渐显流、Streamdown 微焦淡入、零拆节点遮罩与帧节流直出）供作者实测选定后再落入正式代码。
- **验收**　① 完整流式回放核对第 1 段思考在 144px 固定窗内滚动且结束即折叠、进入正文瞬间大思考自动收起、正文末尾零「本轮搜索来源」；② 慢放采样大思考展开/收起多帧，断言宽度与高度连续插值且 `.study-steps` 内部宽度恒定零折行；③ 真机/手机宽度实测四款打字机方案在突发 SSE 包下的跟手速度与 60/120fps 观感。

## 2026-11-30 · 学习室回答过程、能力授权与实际调用

- **作者反馈**　思考与工具混框，设置面板可能闪动，摘要滞后，Markdown 和生成图片在不同入口表现不一致。“已开放搜索”和“确实检索”混用，当前模型页又能操作全局生图开关。
- **修订方向（待审）**　按真实事件显示工具，思考和正文共用安全的排版规则；来源和能力按当前模型呈现，生成时选下一模型须保留当前运行身份。压缩回答信息，思考区去掉左侧装饰线。
- **作者再次纠正**　上版把思考与工具拆成互不相连的卡片，并在生成图右下角常驻放大镜。应按 RikkaHub 把连续步骤留在同一条时间线上、保留每段自身耗时，点摘要、工具结果、图片本体分别操作。回放同时核对多段交错、未调用、失败后模型继续作答和配置后出图。
- **参考图的边界**　第二稿照搬了暗色面板和灯泡，工具步骤还替换了原有品牌动画。作者只取多步收纳、查询词与来源展示和按需工具。保留学海浅色、字体，顶行稳定复用本次回答模型的动画。用一次「思考→查时间→再思考」观察同一鲸尾连续播放、秒数暂停及恢复，再用 Astra 生图核对图标归属。
- **多来源检索**　上版仅绘制前两张来源图，抽屉只列文字。按作者反馈改为可访问全部来源的卡片，允许顺序滑动及直接定位。用十个不同网页从第一条翻至末条，核对抽屉每项的图标、缩略图和链接，关抽屉后保留阅读位置。
- **作者修订选页和操作位置**　上版滑轨只有序号，提问藏在步骤中，回答信息也压缩过度。改为左侧站标与标题上下选页、右侧网页双向联动，首尾保留相邻来源，长标题不越界。作答卡紧贴输入框，回答信息完整显示六项。图片原件与标注副本分开，用同一目的地选择器保存。验收采用窄屏真实滑动、双指缩放，并核对标注图的下载、附件与个人资料库三份内容一致。
- **序号和自由作答**　前稿需要从底部读位置和总数，提问又只给出两个横排预设答案。作者要求把序号放在每个站标前，结果数贴搜索行箭头，小屏标题仍可省略。提问先交代条件和作答目的，纵向选项结尾固定为自由输入。实际提交一条含换行或标点的回答，核对原文回执和后续理论对照。
- **慢载与输入区换位**　上一稿左侧序号列自身右对齐，网页只渲染截图元素，回答时普通输入框和第二套表单并存。上次将左对齐误解为贴列表边框。作者指定以上方模型图标和搜索图标的左边缘为参照。序号复用步骤图标列的尺寸，核对 1 至 10 的左缘和两个图标的左缘共线。截图真正解码前用站标和标题占住卡片。待答期间用同款简化输入框接替普通输入框，提交时作答区上滑、原草稿回位。分别查看延迟、缺图和损坏素材，并观察两层连续位移、减动效与草稿恢复。
- **可观察验收**　以“允许联网但零次调用”和“真实工具返回图片”对照；模拟最后一段摘要后上游静默，分别测收到、发布、上屏的时间。检查相同输入在两种模型及思考/正文的表现，区分真实设备闪动与桌面控件状态变化。详见[核查和预览](2026-11-30-study-room-response-review.md)。

## 2026-11-19 · 余额配置的「请求头」折叠入口

- **发生了什么**　网页稿用细线箭头，实装保留了 WebView 的默认实心三角。请求头的文字因此向右错位，又比相邻字段小。上一轮模拟器截图已显示这个差异，验收只核对了余额主行和自动更新控件。
- **避免**　只移植折叠功能、遗漏标记样式，或把次要入口缩成一行小字。
- **应做**　沿用「账户余额」的细线箭头，紧跟文字。请求头与相邻字段左对齐、使用常规字号，整行可点，保留原生键盘操作。
- **验收**　在手机宽度收起时看到一枚向右的细线箭头；点行尾空白可展开，同时箭头向下、编辑框出现；再次收起时编辑值保留。

## 2026-11-19 · 余额页的颜色与文字层级

- **发生了什么**　红色大标题、多个加粗小标题抢走了金额的注意力。
- **避免**　给每个分组分配一种强调色，或反复靠放大、加粗建立层级。
- **应做**　先确定用户在这里要读的数值和执行的动作。余额页用红色突出金额，标题选黑或蓝，分组靠间距，次级标题和字段使用常规字重。
- **验收**　把金额、标题、时间和刷新键放回同一屏看；读余额时，金额容易找到，右侧的更新时间清楚可辨。

## 2026-11-19 · 显式指定子代理模型和推理强度

- **纠正**　启动 `runtime_performance` 时只要求继承主代理配置，创建参数缺少模型与推理强度。
- **下次做法**　在创建调用中显式指定 `model="gpt-6.2-astra"` 和 `reasoning_effort="high"`，用独立交接传递任务。配置不符时停止该实例，以正确配置重建或由主代理接手。此前把对单个子代理的纠正当成了暂停整项目标；今后纠正影响哪一步，就修正哪一步，继续已授权的其余工作。
- **核对**　检查创建调用的两个实参；首次在本次配置纠正后启动时，按 AGENTS.md 核对实际运行元数据。

## 2026-11-19 · 菜单和设置的入口范围

- **发生了什么**　学习室的更多菜单同时展示标题、上下文和全局配置。「我的」上每个设置入口都打开同一张长表单，再滚到对应位置。
- **避免**　把同一个界面滚到不同位置就当成分成了不同的设置页，或将已经可从输入栏、设置目录触达的全局操作再堆到对话菜单。
- **应做**　按当前对象筛选操作；选项有自己的目的页。保留返回位置、编辑中的草稿和确实需要的任务入口。精简三点菜单时，保留原来紧贴右上角按钮的弹窗位置。历史列表省略普通对话类型，直接展示有意义的计划或任务关联；对话配置的首屏只放常用可调项，记录用能说清内容的名称，详细数据按需展开。
- **验收**　从列表逐项打开，检查可见内容、点击后的状态、逐层返回以及动效；覆盖有数据、空对话、任务对话和一次未保存的返回。
- **对话历史的独有操作（11-29）**　已有对话的三点菜单原有五项，新建和查找在学习室列表已有入口，但原历史页还可改名、删除。精简时先逐项核对，再为独有操作提供可达的位置。此次试稿把管理放在列表搜索旁，核对能改名、能取消删除并回到原对话。
- **分支图审阅**　学习室预览的分支入口只显示单个标题，无法看出分叉、当前路径和合并来源。呈现完整关系画布并用一条起点、两条分支及一个合并结论检视。点击节点核对原回答位置；主体节点、来源关系、两节点比较和改名在同一图内贯通。
- **同名合并与审阅页**　只看并列分支的示例漏掉了同列父子来源叠在同一箭头的情况。审阅页又把每段文字放进常驻文本框，通过浏览器默认三角展开重复原文。改用两个独立端口，并以 A/B 串联节点、连线和来源；默认阅读结论，点铅笔就地编辑，点来源读原文。检查同名父子图、取消一项、修改另一项后创建及回到对应原回答。
- **来源返回与合并取舍**　上版沿用旧图的紫色并让详情常驻，审阅时直接把两段回答作为可采纳项。作者要求复用主题红蓝、节点旁就地查看并允许拖动，分支对话能一路回到父对话。合并须给出确有分歧的同一事项、两方取值和可核对的原文，同时覆盖无冲突的互补信息与单方修改；不能让用户逐段重做聊天摘录。上版把“分支自”绑在输入栏，继续聊也一直占位。应把入口插在本次继承的最后一条回答之后，核对追加消息和滚动时的位置，以及再次分支后是否只指向直接父对话。选择来源和审阅期间保留明确的“取消合并”。
- **对话删除与画布控件**　上版将每次删除都送入确认弹窗，混淆了可撤销的移入垃圾桶与永久删除。列表左滑、菜单及历史删除均直接移入垃圾桶，归档另作独立选项。上稿藏在学习室标题菜单里的收纳入口难以发现，改为在增加分类右侧直接显示“已归档”“垃圾桶”。上轮用了两个常显文字标签，挤占横滑分类的位置。这里沿用已有的归档盒和垃圾桶线形图标，保留读屏名称与选中下划线。作者进一步指出右上“新对话”也应图标化，分类菜单应靠右，列表过素。写字按钮仍被认为复杂，作者明确改为红底白色加号，分类与归档之间去掉竖线。曾用脚本写入滚动位置验收分类栏，漏掉了鼠标拖动和普通滚轮无反应的问题。应从界面新建多个分类，然后用实际拖动、滚轮与触摸手势往返首尾。分类小色标与右对齐菜单保留；核对窄屏展开态、分类改名保色和新建对话入口。窄屏横滑分类时两个入口保持可见。验收覆盖归档阅读、还原至原列表、刷新后保留正文，以及仅在垃圾桶出现的“永久删除”确认。画布已占满页面时移除重复的全屏键，跳转对话和原文统一使用黑色空心右三角。
- **恢复学习室列表组织（11-29）**　上版只铺了静态题材标签，把改名、删除另塞到搜索右侧，漏掉此前确定的自定义多分类、置顶和就地操作。列表重做前对照对话组织稿；用行本体实测点开、长按改名、持续按住拖动、左滑删与撤销。对话卡所在页以外的隐藏页面应退出触摸命中，避免拖动落到背后的预览控件。
- **列表手势与分类修订**　上稿从左边铺红色、图钉嵌在标题内，换位也会瞬间跳动。作者现指定手指左拖、右侧显露删除区，图钉占左侧边距，标题可用宽度一致。进入排序仅提示一次，检查邻行越过目标再回稳。手动选择新分类直接替换旧归属，窄菜单选后收起；用已有多分类样例检查主动选择前保留原关联。
- **动效节奏与图钉对齐**　固定播放 2.1 秒让删除后的补位显得慢，图钉负向伸入页边也过于贴边。速度改为本机可调，试播与实际删除使用同一个倍率。图钉在列表内容区内与普通标题对齐，核对置顶前后标题宽度和字号。
- **详情与输入栏的重复入口（11-29）**　对照稿将原版“对话配置”也带进了改进版，实际都打开输入栏同一个选模器。改进版只从输入栏选模，原版保留原入口用于对照。检查两版二级菜单和输入栏实际选模结果。 同一浮层曾重复显示顶栏的对话标题，并给“重新生成标题”加了行尾箭头。详情只显示必要内容，核对省去这两项后仍能生成和采用新标题。
- **帮助的归属与排队条的装饰（11-29）**　普通回答汇总在对话详情会重复聊天内容。作者确认将有用帮助放到相应练习或验证结果，按题目和提交版本展开，避免把后来查看过的解法归给先前作答。排队条原有单独蓝色左描边，改为四边同色，队号与操作按钮承担识别。

## 2026-11-19 · 首页切换和冷启动

- **发生了什么**　导航会销毁首页，后台读取又清空现有文字。原生启动只有角落提示；第一版减小 JS 后，持续旋转仍让模拟器端到端启动变慢。
- **避免**　用强制重挂载驱动刷新，或用资源大小、加载动画的出现代替首页可用时间。
- **应做**　会话内保留首页和成功数据，明确清除内容时作废相关缓存；动画跟随实际启动阶段，先加载首屏所需资源。
- **验收**　观察往返的首页节点与文案，分别记录 Activity 首显、Web 导航和含实际数据的首页。固定设备、包型和测量口径，并保留异常样本。作者所说的一秒从杀进程后的启动器点击起算，一直到真实首页的学习记录可打开；之前用后台恢复和首次亮屏回答，没有覆盖这一终点。实际点控件，比较正常授权接口的真实数值，独立核对屏幕画面。

- **静置首页的漏验**　v67 的计时验证主动点击了学习记录，无法说明用户停在首页时延后读取的摘要是否自己出现。静置路径也要观察本地首读、完整服务就绪和可见字段更新；用有待解析摘要的数据验证回填，并单列触屏后的行为。

- **冷启动逐帧闪烁（2026-11-21，v68→v69）**　v68 只看终态截图与耗时数字，未逐帧回放冷启动过程；小米 13 真机暴露明显闪屏。60fps 逐帧与代码排查定位到 5 处叠加原因：① 系统启动页图标消失后露出空白色 `root`；② React 首帧短暂闪出 `<LoadingScreen />`；③ 首页在 Canvas 轨道/立绘（原 `desynchronized: true` 与异步解码）及数据就绪前先绘出“正在读取…”占位帧，随后画面整块跳变；④ `onPageFinished` 后才修改 `preferredDisplayModeId` 触发 120Hz OLED 刷新率中途切换，且单 Activity 仍残余 `overrideActivityTransition(0, 0)`；⑤ `LocalWorkspace` 缺少 v27 `windowLightNavigationBar`、v31 启动页属性与浅色 `theme-color`。**避免**只核对最终静止截图或把 `preferredDisplayModeId` 推迟到页面加载后再改。**应做**启动期即固定显示模式与系统栏主题，由 `SplashScreenView` + 不透明遮罩无断档承接至 WebView 完成内联启动数据、字体、同步 Canvas 轨道/立绘绘制与 `postVisualStateCallback` 后一次性揭示。**验收**录屏逐帧核对从桌面点击到真实首页全程无空纯白帧、无加载圈闪现、无占位文案/缺立绘帧与底栏跳色。


## 2026-11-21 · 参照图几何细节不得擅自简化

- **发生了什么**　作者明确要求卡片形状忠实参考其上传的概念图；初版精修仅凭整图目测近似，把静息态白卡做成了封闭矩形框加全高浅灰梯形，把展开态黑卡做成了直边矩形、斜线飘在黑卡外侧且按钮缩在框内，导致右侧几何图形过于简约、缺少参照图的建筑美感。
- **避免**　凭整张缩略图印象估算几何轮廓，或用普通封闭矩形、低对比装饰线条替代参照图里真正的斜切、阶梯与破框层次。
- **应做**　遇到参照图复刻需求时，先按原生像素裁剪局部区域放大逐项测量轮廓、倾斜角、边线开合、内嵌斜线/光带与破框重叠关系，再用精确向量/SVG 逐层还原；本例静息态须为无顶边开放框 + 左侧 45° 斜切青蓝粗标 + 右侧下沉 25% 的下阶梯 45° 浅灰梯形与右下微三角，展开态须为顶部阶梯切口 + 整面 14° 内倾斜切右壁 + 顶右内嵌 9 条细白斜线 + 双层平顶平行斜切暗光肋带 + 破框探出的平行四边形按钮 + 右下青蓝斜翼与独立蓝块。
- **验收**　将生成界面的 1:1 截图与参照图局部裁剪逐项比对静息态与展开态，确认无顶边错加框线、斜切角/破框位置一致且 412×915 与 360×800 均无文字遮挡或裁切。

## 2026-11-22 · 3D 卡片交互命中失灵、光标闪烁与薄片失真

- **发生了什么**　初版实体光影原型把 `transform-style: preserve-3d` 放在外层槽位，并在静态未展开卡片上就绑定了 `pointerdown` → `translateZ(-10px)` + `rotateX/Y`。真人按住 100–160ms 点击时，卡片凹陷到 `z < 0` 穿到父槽平面背后，`mouseup` 落在父槽上导致 `click` 被取消、四版静息卡全部点不开（Playwright 0ms 瞬时 `.click()` 在下一帧动画前完成从而漏检）；同时把指针事件直接绑在旋转中的卡片本体上，倾斜边角移出/回落引发 `pointerenter`/`pointerleave` 震荡，导致鼠标在手势与箭头之间高频闪烁；展开后的 L3 卡片只有单层薄片与远距单影，缺乏物理侧厚显得像薄铁片。
- **避免**　不要在未展开的静态卡片上做 3D 倾斜/摇晃，不要对 3D 倾斜卡父容器使用 `preserve-3d` 加负 `translateZ`，不要把 `pointermove`/`pointerleave` 绑定在自身旋转变形的节点上，也不要仅靠 Playwright 0ms 瞬时 `.click()` 验收带按压动效的点击链路。
- **应做**　① 静息态卡片保持纯平零 3D 变换，仅在展开后开启实体卡片 3D 光影与触控反馈；② 指针追踪绑定在静止不旋转的外层平面感应区（配与展开尺寸一致的静止背衬）并用平面 `perspective() rotateX/Y scale()` 替代负 `translateZ`；③ 按 3D 刚体几何叠加实心多片侧壁厚度与近距本影 + 远距半影（按压时阴影收紧）；④ 展开卡面默认 `cursor: default`，仅按钮使用 `cursor: pointer`。
- **验收**　① Playwright 模拟真人悬停 150ms（断言静息 `transform === 'none'`）再按住 160ms 松手，验证四列均正常展开；② 在展开倾斜卡片四角与中部各连续 15 帧采样 `elementFromPoint` 光标，断言零闪烁（卡面恒为 `default`、按钮恒为 `pointer`）；③ 1:1 截图目视确认侧壁厚度与双层阴影立体扎实。

## 2026-11-22 · 局部特效不得蔓延全卡，光投影须用动态光束、精准锁角与光字一体合成

- **发生了什么**　① 上一轮将局部最右侧投影蔓延至全卡（全卡线框底、全卡扫描线、按钮多层静态叠卡）被作者纠正；② 首版局部 P1–P4 虽收束到右侧，但射线坐标写死在固定 SVG `viewBox` 中导致最左红线与按钮左下角明显错位，按钮仍沿用横向抽屉滑出而与光束向上开机脱节，且按钮为不透明红底上平贴不透明白字、扫描线埋在文字之下，导致“字体是字体、背景是背景，不像被投影出来的”。
- **避免**　不要把局部特效扩展到整卡或未提及模块；不要用静态多层叠卡冒充光投影；不要手写猜测的 SVG 射线端点去凑 DOM 按钮坐标；不要让按钮横向滑出与光锥向上射出互相打架；不要把扫描线和光效压在文字底层让文字像贴纸一样飘在上面。
- **应做**　① 严格守住作者划定的局部边界（主卡保持 L3 + C1 `2.1px` 纯净实体）；② 通过节点相对卡片的未变形布局坐标 + 精确斜切值 + 实时视差动态计算按钮四角 `(TL/TR/BR/BL)`，使光锥与左右边界射线在 `412px`/`360px` 及 3D 倾斜中全程 `0.00px` 咬死顶点；③ 把卡片展开密刃扫过右缘与微座点火、光锥上射、全息体沿光束扫描成型及红青聚拢对焦编为同一因果时序；④ 用统一 `mask-image` 扫描线掩膜、置于文字之上的前景扫频光带、发光磷光字晕及包含框/底/字的全单元同步红青切片故障，把背景与文字融为同一束投影光。
- **验收**　① 断言全卡无线框底、按钮无多层叠卡；② 实测渲染态 `[data-role="ray-left"]` 末端与 `.exp-cta` 左下角偏差 `< 1px`（412px 与 360px 均测）；③ 通过 Web Animations API 确认发射源与全息按钮持续动画均为 `running`；④ 导出 `2×` 局部放大图与 `0.3×` 开机中帧目视核对射线锁角、开机同步与光字融合度。

## 2026-11-26 · 卡片点击展开被祖先状态属性同名拦截与工具栏预设漏验

- **发生了什么**　在热力图初版（`HM1–HM4`）重构中，给整机容器 `.app-screen` 新增了状态属性 `data-year-half="h2"`，同时给年视图半年切换按钮也命名为 `data-year-half`，并在「学习记录」点击展开拦截里写了 `e.target.closest("[data-viz-stop], [data-viz-hit], [data-year-half]")`；结果祖先节点 `.app-screen` 命中该选择器，导致整张「学习记录」卡片 100% 区域点击均无法展开。此外，右侧明细摘要与底部读数条等纯展示区也被加上 `data-viz-stop` 吞掉点击，而 Playwright 验收仅点击了顶部工具栏「展开学习记录」预设按钮、未模拟真实用户直接点击卡片本体，因此完全漏检。同轮目视复核还发现 4 栏缩放预览槽 `.phone-slot` 使用 `overflow: hidden` 时，点击右侧按钮触发浏览器焦点 `scrollIntoView` 会把整台缩放手机向左横滚偏移。
- **避免**　不要让祖先容器的状态 `data-*` 属性与子控件的交互命中 `data-*` 属性重名；不要把 `data-viz-stop` 加在无交互按钮的纯展示文字/读数区域；不要用工具栏预设按钮代替真人直接点击每张可展开卡片本体；缩放预览槽不要用可程序滚动的 `overflow: hidden`。
- **应做**　① 容器状态属性统一加 `-cur` 后缀（如 `data-year-half-cur`），交互控件使用独立 `-btn` 属性（如 `data-year-half-btn`），`data-viz-stop` 严格只挂在实际按钮/分段控件与展开抽屉上；② 每张可展开卡片（含「学习记录」及下方各卡）均须在热力图等主视图下用真人 160ms 按住松手分别实点标题区与静默信息区验证展开，再点击背景收起，并单独实点格内按钮验证点击隔离；③ 缩放预览容器改用 `overflow: clip` 并断言点击后 `scrollLeft === 0`。
- **验收**　Playwright 在 4 栏缩放视图与 1:1 昼夜并排视图中，以 160ms 真人点击实点「学习记录」标题与非按钮信息区均可靠展开（抽屉显影 + L3 光影生效）、点空白模糊背景收起、点热力图方格仅切换明细且卡片零展开/零高度跳动、全部 `.phone-slot` 点击后 `scrollLeft === 0`。

## 2026-11-26 · 下拉展开态图标失控与擅改已确认模块 UX 边界

- **发生了什么**　在设置页全套重设计首版中出现两类问题：① 页内下拉选项使用 `ic("check", "")` 覆盖掉了 `.ic` 类，而尺寸规则仅写在 `.sp-select-opt .ic` 上，导致无类 `<svg>` 在 flex 行内被撑大成 300px 巨型对勾并把选项文字挤成竖排，且首轮截图未截取「下拉菜单展开态」而漏检；② 优化设置页 UI 时把已获作者多轮确认的「AI 提供方」（列表顶栏 4 图标 + 搜索框 + 详情页 `配置 / 模型 / 高级设置` 三标签 + 底部浮条）与「联网搜索」（默认模式抽屉 + 搜索服务管理 + 独立四级服务配置）改成了单页竖排合并，越界修改了原始 UX 与页面组织。
- **避免**　不要让行内 `<svg>` 依赖可选 class 才获得宽高，避免无尺寸 SVG 在 flex 容器内失控撑爆；不要只截收起态就认定下拉菜单通过验收；在已有明确确认 UX 的模块（如 AI 提供方、联网搜索）做视觉升级时，严禁擅自重组页面层级、合并标签页或改动既定交互路径。
- **应做**　① 为子页/弹窗容器内全部 `<svg>` 设置兜底宽高与 `flex: none`，并对下拉选项 `.sp-select-opt svg` 与文字 `white-space: nowrap` 做显式约束；② Playwright 必须显式点开多处页内下拉菜单、断言每项行高与对勾 SVG 尺寸并保存展开态截图目视复核；③ 对已有确认 UX 的页面先核对正式代码结构再动手，仅升级视觉样式（配色、边框、字阶、昼夜适配），100% 保持原布局与页面组织；而对明确允许推倒重做的旧页（如「交互演示」）则直接按当前主视觉体系重设计，不为兼容旧风格沿用违和配色。
- **验收**　Playwright 打开 4 处不同页面的页内下拉菜单，断言全部选项高度 `≤ 46px`、对勾 SVG 宽高 `≤ 16px` 并目视核对展开态截图；核对 AI 提供方顶栏 4 图标/搜索框/三标签/底部浮条及联网搜索模式抽屉/三级服务列表/四级配置页与正式代码逐项一致。

## 2026-11-26 · 重设计须逐项对齐原版控件且界面文案严禁面向开发者或堆砌说明

- **发生了什么**　设置页 V3 预览遗漏了正式代码中 `ProviderModelForm.tsx` 的「模型类型 / 输入模态（文本·图片·视频·音频） / 输出模态（文本·图片） / 自定义上下文 / 高级设置（提供商重写·自定义 Headers/Body） / 内置工具」三页签，以及余额请求方法/字段/请求体、连接测试三行实测与收藏选模抽屉、提供方扫码/图片导入、搜索清密钥/抓取测试、人格新建/停用、自适应编辑/删除/已忽略和提醒星期选择等原版控件；同时界面中塞入了大量面向开发者的内部代号与冗长说明（如 `Sync V3`、`Pyodide 3.14`、`LOCAL MODEL / JEV ROUTER / 执行管线`、`HTTP 200`、`分桶`、`脱敏错误类别`、`探测`、昼夜动画内部编号与长描述、表单底部防御性说明等）。
- **避免**　不要凭印象裁剪正式页面控件；不要把产品界面当成开发者控制台，往 UI 里写内部协议版本号、运行引擎名、路由/管线术语或长段防御性说明；控件本身已经自明时不要画蛇添足加副文案。
- **应做**　① 视觉重设计前逐一通读对应 `.tsx` 正式组件，列出控件清单确保零遗漏（如模型编辑完整三页签、11-18 锁定的纯图标类型/输入输出模态/能力与 `128K/200K/1M/自定义`）；② 面向所有普通用户做文案减法：多数控件不加说明文字，必要提示缩至一句话以内；彻底清除内部代号（`Sync V3`、`Pyodide`、`T1–T5` 编号等）、开发术语（`ROUTER`、`HTTP 200`、`分桶`、`探测`）与重复废话。
- **验收**　① Playwright 逐项校验模型编辑三页签（类型 3 / 输入模态 4 / 输出模态 2 / 能力 2 / 4 档上下文 + 教学状态支持 / 提供商重写·Headers·Body / 内置工具）、余额字段、连接测试 3 行 + 选模抽屉、星期选择与 360px 窄屏零溢出；② 自动化扫描全部设置页与弹窗，断言禁用开发术语清单命中为 0，并目视核对白天/黑夜 1:1 截图。

## 2026-11-27 · 手机视图严禁出现桌面原生滑动条

- **发生了什么**　设置页 V4 仅给 `.home-body` 与 `.ak-set-body` 隐藏了滚动条，`.ak-set-subscroll` 仍保留 3px 滑块，而 `.ak-set-dialog-body`（如「编辑模型」弹窗）、`.user-list` 与 `.subtab-page` 未隐藏滚动条；作者在 Windows 浏览器打开手机预览时，弹窗右侧出现 17px 宽、带上下箭头的灰色桌面滑动条，视觉非常突兀且挤占内容宽度（Linux 无头 Playwright 默认采用覆盖式细条而漏检）。
- **避免**　不要逐个容器零散手写滚动条隐藏而漏掉弹窗/抽屉/列表；不要因为 Linux 无头浏览器默认叠加滚动条看不明显就忽略 Windows/Android 滚动条样式。
- **应做**　在手机根容器及全部后代统一声明 `scrollbar-width: none !important; -ms-overflow-style: none !important;` 与 `::-webkit-scrollbar { display: none !important; width: 0 !important; height: 0 !important; }`，彻底消除任意子页、弹窗、列表与文本域的原生滚动条，同时保留正常触控/滚轮滚动。
- **验收**　Playwright 遍历可滚动容器（含已滚动到底部的「编辑模型」弹窗 `.ak-set-dialog-body`、`.ak-set-subscroll`、`.ak-set-body`），断言滚动条占位宽 `offsetWidth - clientWidth - border === 0` 且 `getComputedStyle(el).scrollbarWidth === 'none'`，并实测滚动后导出截图目视确认右侧边缘零滑动条。

## 2026-11-27 · 真机性能卡顿、闪烁、挖孔起点、卡片溢出、安全区与子代理偷懒漏检

- **发生了什么**　v71 小米 13 真机实测集中暴露出 9 项子代理偷懒与主代理未逐行深审的问题：① `holo-card-physics.ts` 用无限 `requestAnimationFrame` 循环每帧调 `getScreenCTM()` + `querySelector`，且 CSS 同时给多个兄弟层动画 `filter: blur()` 与 4 层动态变量 `drop-shadow`，导致点击任意卡片严重卡顿；② `theme-engine.ts` 同步深克隆整个 `document.body` 两次（含隐藏的首页与设置层）、未禁掉快照内入场动画，并在挂载遮罩前先 `flushSync` 改主题，导致设置页切昼夜极度卡顿且剧烈闪烁；③ `HomeStatistics` 把日历放进 flex 顶栏并用 `position: absolute` 覆写为悬浮下拉，破坏了原型“日历嵌入卡片内使卡片平滑拉长”的既定设计；④ `T5` 液体起点取 `cutout.bottom`（挖孔外框底边），实机落在前置摄像头下方留空；⑤ 展开卡片 `.ref-expand-clip` 缺 `min-width: 0` 且未清 Markdown 标记与右侧安全区，长文案溢出斜边并把按钮顶出视口；⑥ 设置顶卡 `profile-dossier-trigger` 被下方长英文 `NAUTILUS PROFILE` 撑宽，编辑铅笔飘到空白中间；⑦ 设置一级目录仍违规保留了单独的「教学记录」（此前已锁定仅收进模型能力页）；⑧ 开启 Android `SHORT_EDGES` 全沉浸后，仅给设置首页补了 `--nautilus-safe-top`，漏掉「AI 提供方」各级页、模型编辑、搜索与选模页顶栏，导致顶栏与系统状态栏重叠；⑨ 模型选择抽屉仍沿用旧 `76dvh / 45dvh / 80dvh` 偏小高度，未铺满手机屏幕。
- **避免**　不要在卡片展开态保留无限 `rAF` + `getScreenCTM()` 布局抖动循环或对整页动画 `filter: blur()`；不要在主题切换时双份克隆完整 `document.body` 或先改活 DOM 再挂遮罩；不要把已确认的嵌入式展开日历私自改成 `position: absolute` 悬浮窗；不要只给首页或设置首页加 `--safe-top` 而漏掉提供方/搜索/二级全屏浮层；派发子代理（尤其是 `gpt-6.2-astra`）必须提供逐项硬约束，且主代理验收不得只看静态终态截图，须核对源码性能路径、真实长文本与全屏安全区。
- **应做**　① 卡片投影仅在展开、`ResizeObserver` 及短暂弹簧动画内更新并缓存 SVG 节点，移除兄弟层 `filter: blur()` 动画与动态多模糊 `drop-shadow`；② 主题切换仅克隆最顶层可见容器一份，禁用快照内全部动效，先挂载不透明 `oldClone` 经一帧后再切换底层活 DOM，用单层 `evenodd` 镂空直接露出活的新主题；③ 日历嵌入 `.rec-drawer-content` 文档流按 `grid-template-rows: 0fr -> 1fr` 撑开卡片；④ `T5` 挖孔起点取物理镜头中心（`cutout.top + (cutout.bottom - cutout.top) * 0.52`）；⑤ 展开卡强制 `min-width: 0`、清理 Markdown 符号、预留右侧斜边与按钮安全区并省略号截断；⑥ 设置顶卡将用户名与编辑铅笔放同一 inline 行；⑦ 彻底从设置一级目录移除「教学记录」；⑧ 全站全屏移动页顶栏统一消费 `--safe-top`，模型目录与选模抽屉在手机端铺满 `100dvh`。
- **验收**　Playwright 实测：① 展开卡片后 500ms 静止状态零持续 `rAF` 布局抖动；② 学习记录点日期后卡片真实高度增加（`heightAfter > heightBefore + 180`）且日历在卡片内部非 `position: absolute`；③ 超长含 `**` Markdown 预览文案严格省略号截断在红键左侧且零溢出斜边；④ 编辑铅笔紧邻用户名右侧（间距 `≤ 14px`）；⑤ 设置一级目录不含「教学记录」；⑥ 在模拟 `--nautilus-safe-top: 40px` 下核对提供方列表/详情/模型编辑/模型选择/搜索顶栏均下移 `≥ 40px` 且模型选择抽屉高度 `=== 视口高度`；⑦ 桌面与 Android 15 模拟器截图逐项目视复核。

- **补充（2026-11-27 · v72 实测复盘：设置页瞬闪纯白/纯黑与下方三卡扫描过短显顿）**
  - **发生了什么**　v72 在小米 13 实测时仍出现两处体验问题：① 设置页点击「显示外观」切换昼夜的瞬间整屏先闪一下纯白或纯黑再开始液体动画，而首页切换毫无闪烁——排查发现四重叠加原因：(a) `attach()` 后仅等 1 个 `requestAnimationFrame` 即调用 `applyTheme()`，按浏览器渲染流水线，首帧 `rAF` 在首帧绘制之前执行，导致活 DOM 切换与 `oldClone` 挂载同帧竞态；(b) `oldClone` 最初未挂 `<mask>`，在活 DOM 已切完后的下一帧才挂载 `mask-image: url(#...)`，且设置层 `.composer-drawer-layer` 带有 `position: fixed` 与 `backdrop-filter: blur(3px)`，触发 Android Skia 重建离屏 FBO 时掉帧露出已切换的底层画布；(c) `[data-nautilus-theme=night] .sp-surface` 整层切换 `color-scheme: dark` 与 `NautilusTheme.setTheme()` 在动画开始瞬间即同步刷新原生 `WebView.setBackgroundColor()`；② 首页下方三张卡片展开虽已无性能卡顿，但扫描刃 `--dur` 仅 `165ms`、单刃仅 `52ms`（60Hz 仅 3 帧）且采用首帧直冲 98% 的 `--razor` 曲线，观感像跳帧卡顿；同时 4 张收起态卡片在 `opacity: 0` 下仍挂着 40 个无限循环全息关键帧动画与双层 SVG 高斯模糊。
  - **避免**　不要在 `attach()` 后仅隔 1 个 `rAF` 就修改活 DOM 主题或在主题切换后再动态追加 `mask-image`；不要在快照 Shadow DOM 中保留 `position: fixed` 与 `backdrop-filter` 或在动画开始瞬间同步重设原生 `WebView` 背景色；不要对全屏容器整层切换 `color-scheme`；不要用 <200ms 的极短急停扫描曲线或让折叠态卡片后台常驻无限动画与 `filter: brightness()` 关键帧。
  - **应做**　① 主题切换在 `attach()` 时即预先挂载全白不透明 `<mask>` 并用冻结样式扁平化 `.composer-drawer-layer` 为 `position: absolute` + `backdrop-filter: none`，经**两轮 `rAF`** 确认带遮罩的 `oldClone` 真实上屏合成后再切换底层活 DOM，将 `NautilusTheme.setTheme()` 延迟到动画 `finish()` 时执行，且手机端全屏设置层去掉无用 `backdrop-filter`、`color-scheme: dark` 仅作用于表单输入控件；② 扫描总时长调整为 `--dur: 310ms`（`anim-run` 620ms），采用 12 道柔和渐变光刃配合 `cubic-bezier(0.22, 0.78, 0.32, 1)` 平滑扫过，移除关键帧内 `filter: brightness()` 与触发布局重排的 `font-size`/`width` 过渡，折叠态 `.thick-stack`/`.holo-proj-stage`/`.mat-layer` 与非激活 `.vfx-layer` 置 `display: none` 且仅展开卡运行全息循环动效。
  - **验收**　Playwright 逐帧校验设置页点击后 `sync` 与 `raf-1` 阶段 `liveTheme` 均保持旧主题、直到 `raf-2`（`oldClone` 已带全白 `<mask>` 上屏）才切换活 DOM，且设置页无 `backdrop-filter`；首页折叠态运行中的无限动画数为 `0`，展开扫描持续约 `310ms` 平滑无突跳，Android 15 模拟器覆盖安装 v73 实屏通过。
- **补充（2026-11-27 · v73 实测复盘：`T2 16 密刃斜切翻幕` 仍闪与展开卡片按住拖动触碰反馈中断）**
  - **发生了什么**　v73 已消除 `T5 液体倾泻` 在设置页的瞬闪，但作者切换至 `T2 16 密刃斜切翻幕` 时仍会闪屏，且在手机上按住展开态卡片移动手指时只在刚按下第一下有倾斜反馈、随后立刻失灵：① `T2` 仍沿用旧的 CSS `animation: t2-diag-wipe-rl`（`clip-path: polygon(...)`）叠加 `is-staged`（`animation-play-state: paused`），未统一接入已验证零闪的预挂全白 SVG `<mask>` + `rAF` 引擎（`T4` 也仍依赖 `is-staged` 与 `filter: drop-shadow/brightness`）；② 展开态卡片 `.ref-card-slot.is-active` / `.rec-slot.is-active .rec-panel` / `.profile-slot.is-active` 缺少 `touch-action: none` 且 `holo-card-physics.ts` 未对按住的 `pointerId` 调用 `setPointerCapture`，导致 Android 触摸移动超过 4–8px 即被滚动手势识别器抢断触发 `pointercancel` 并归零 `isPressed`，且 `pointerleave` 也会中断 `isPressed`。
  - **避免**　不要在 `T2/T4` 等其余昼夜转场中保留 `clip-path` CSS 动画 + `animation-play-state: paused` 或 `filter: drop-shadow/brightness`；不要让可交互 3D 倾斜展开卡片依赖默认 `touch-action: auto` 且不做 `pointerId` 捕获。
  - **应做**　① `T2` 统一接入预挂全白 SVG `<mask>` + `rAF` 斜切多边形引擎，并改为 `startReveal()` 时再挂 `.is-playing` 启动 16 道光刃（`T1/T4/T5` 全部移除 `is-staged` 暂停态及 `T4` 滤镜）；② 展开态卡片面加 `touch-action: none`（学习记录抽屉保留 `pan-y`），`holo-card-physics.ts` 按 `activePointerId` 捕获指针并在 `window.pointermove` 持续跟踪拖动倾斜、光斑与每两帧同步一次全息射线，忽略按住期间的 `pointerleave`。
  - **验收**　Playwright 逐帧核验设置页 `T2` 切换在 `sync-click`/`raf-1` 预挂 `t2-mask` 且保持旧主题、无暂停闪烁，中帧 16 刃与斜切面严格同步；模拟触控按下卡片并连续多点移动，验证 `--rx`/`--ry`/`--px`/`--py` 随每次移动持续变化且不中断，松手后平稳回正。
- **补充（2026-11-27 · v74 实测复盘：Android WebView 瓦片漏底导致设置页 `T2` 仍闪与虚假单点验收误区）**
  - **发生了什么**　v74 仅在桌面 Playwright 检查了 `raf1/raf2/raf3` DOM 状态和 2 张单点截图即宣称 `T2` 零闪，但作者在小米 13 设置页实测 `16 密刃斜切翻幕` 依然闪屏。经 Wave 1 双端实录（桌面 CDP 全帧 + Android 15 模拟器真 WebView `screenrecord` 拆帧），实拍抓到 5 处真因：① Android WebView 实录 `F006→F007` 出现 `oldClone` 下半屏瓦片（`y=635..1200`）未光栅化导致底层白天设置页整块漏出（`Y 128.85`）再回暗（`Y 103.48`，下半区 `-109.59`），以及原分辨率 `1080×2400` 活设置页中部瓦片（`y=530..1173`）出现浅灰空白断层——根因是同时挂载 `16` 个全高 `will-change + box-shadow` 的 `.t2-blade` GPU 图层 + 全屏 SVG `<mask>` 离屏 FBO，且克隆体保留了 `.settings-directory` 的 `overflow-y: auto` 异步滚动瓦片层与未设宿主不透明底色，抢爆 Android WebView 光栅化预算；② `theme-engine.ts:294` 缓动公式 `2.1*p*p` 在 `p=0.5` 左极限 `0.525`、右极限 `0.500`，切边几何倒退 `12.1px`；③ 16 道独立 CSS 刃片与 rAF 切边脱节产生 `214→64→255` 局部回闪；④ 快速连点调 `cancelTransition()` 中途撕毁图层产生 `186.19→38.88`（MAD `152.21`）全屏突跳；⑤ 设置按钮行移动端默认 tap highlight 引起行内首帧闪动（MAD `35.02`）。
  - **避免**　不要仅凭 DOM 属性断言或 1–2 张手动延时截图宣称动画无闪屏；不要在 `T2` 等直线斜切中叠加 SVG `<mask>` FBO 与 16 个独立 `will-change + box-shadow` DOM 图层；不要在克隆 Shadow DOM 中保留 `overflow: auto` 异步滚动瓦片层或让宿主透明；不要用不连续的分段缓动公式或中途撕毁转场层处理连点。
  - **应做**　① `T2` 改为 `oldClone` 单层 4 顶点凸多边形 `clip-path: polygon(...)` + 唯一 1 张 `<svg>` 16 密刃由同一 `rAF` 严格单调 `C¹` 对称二次缓动（`2*p*p` / `1-2*(1-p)^2`）与同一对取整端点同频驱动，统一由 `rAF` 收尾无 `setTimeout` 竞态；② `snapshot()` 给 `oldClone` 宿主显式设不透明旧底色、去掉多余 `will-change`、Shadow DOM 内把滚动容器扁平化为 `overflow: hidden !important`（保留 `scrollTop`），并采用「2 `rAF` 上屏 `oldClone` → 切底层活 DOM → 2 `rAF` 落稳新主题瓦片 → 启动扫掠」；③ 连点改为合并目标排队接续，设置按钮行去 `-webkit-tap-highlight-color` 并限定 `:hover` 至细指针；④ 修复前后必须分别做桌面 CDP 全帧 + Android 真 WebView `screenrecord` 拆帧像素亮度与区域断层核验，并由主代理逐帧目视审图。
  - **验收**　桌面 CDP 158 帧 4 组强逆跳像素由 `138 → 0`，101.3ms 连点最大相邻帧 MAD 由 `152.21 → 17.56`，`100px` 滚动 25 组元素全对齐，按钮行首帧 MAD 由 `35.02 → 0.63`；Android 15 模拟器真 WebView 同条件 6 组实录（`1080×2400` 与 `540×1200` 昼↔夜）原 v74 下半屏漏底回暗（`39,902` 反向像素）与中部浅灰空白断层（边缘保留 `3.571%`）全部归零（`0` 反向像素、`100%` 边缘保留），主代理逐张目视确认对比条带图。
- **补充（2026-11-27 · v75 实测纠正：严禁借修闪屏擅自更换原动画视觉 + Codex Worker 锁定 `gpt-6.2-astra xhigh`）**
  - **发生了什么**　① v75 在修复设置页 `T2` 动画前闪屏时，主代理给 worker 的提示词中写了“将 16 道斜刃限制在切边窄带内，改用单张 SVG”的模糊改写指令，导致 worker 将原已锁定的 `9ab9121` 全屏 16 道宽幅依次翻幕斜刃（`.t2-blades-stage` + 16 枚 `7.75%` 宽、`-14deg` 倾斜、`0.98` 不透明度红蓝/冰白渐变刃片）擅自替换成 80px 窄带 16 条半透明细线，违背“只修动画前闪屏、不换原动画”的要求；② 派发 Worker 2 时使用了 `codex/gpt-6.2-sol`，作者明确要求今后所有 Codex worker 只能用 `codex/gpt-6.2-astra (xhigh)`，严禁使用 `sol`。
  - **避免**　不要在修闪屏/性能问题时擅自改写已确认动画的视觉造型、刃片宽度、不透明度、配色或翻幕运动方式；不要给 worker 留语义模糊空间，也不要未经作者指明私自降级/选用 `gpt-6.2-sol`。
  - **应做**　① 完整还原 `9ab9121` 原版 `T2`（`16 密刃斜切翻幕`）的 `.t2-old-wipe`（`t2-diag-wipe-rl`）与 `.t2-blades-stage` 16 道全屏依次翻幕斜刃的精确 CSS 造型、色值、渐变、边框、阴影与动画曲线；② 仅在**动画启动前**保留已验证有效的零闪机制：`oldClone` 不透明旧底色 + Shadow DOM 扁平化滚动容器（`overflow: hidden` 保 `scrollTop`）+ 切活 DOM 前后各双 `rAF` 瓦片屏障 + **延迟到 `startReveal()` 才挂载 `.t2-blades-stage`（不在 `attach()` 阶段抢占瓦片光栅预算、也不加多余 `will-change`）** + 连点排队 + 设置按钮去 tap highlight；③ 所有 Codex worker 一律显式指定 `codex/gpt-6.2-astra` + `thinkingOptionId: "xhigh"`。
  - **验收**　目视对比 `v76` 中段截图与 `9ab9121` 原版 `16 密刃斜切翻幕`（16 道宽幅全屏依次翻幕红蓝/冰白斜刃 100% 还原），同时经桌面 CDP 全帧与 Android 15 模拟器真 WebView 录屏拆帧验证**动画开始前**零下半屏漏底回暗（`0` 强反向像素）与零列表中部空白断层（`100%` 边缘保留）。
- **补充（2026-11-28 · v77 实测纠正：跨页复用同体系 3D 全息卡片必须逐项同步全部既定优化）**
  - **发生了什么**　在正式版设置页顶卡「学习档案」落地「方案 D」时，仅移植了外框、12 道扫光与四棱台射线，遗漏了此前已给首页三卡落地的核心交互与性能优化：① 未固定 `.profile-slot` 收起槽高并用 `grid-template-rows: 0fr -> 1fr` 悬浮展开，展开时直接把下方整页设置列表硬顶下去重排跳动，且 `.profile-scrim` 缺少平滑模糊退景与下方列表景深缩放；② 漏渲染 `holo-card-physics.ts` 已预留的静止平面感应垫 `.set-expanded-hit-pad`；③ TSX 虽挂了全息开机光束、红青残影、上升扫描帘节点，但 `settings.css` 漏接了对应关键帧，且黑夜 `.holo-laser-rim` 配色与首页写反、打字机仍留 60 节点 `box-shadow` 重绘与红斜杠 `width` 布局过渡。
  - **避免**　不要凭记忆重写同体系 3D 全息卡片样式，避免遗漏首页卡片已经验证过的悬浮零重排展开、静止感应垫、全息开机/悬浮/故障/扫描帘动效与移动端性能优化。
  - **应做**　跨页复用同体系 3D 全息卡片（首页三卡 ↔ 设置顶卡）时，必须对照 `scene-home.css`、`SceneHome.tsx` 与 `holo-card-physics.ts` 逐项同步：固定槽高 + `grid-template-rows: 0fr -> 1fr` 悬浮展开（零列表重排）、模糊遮罩与兄弟区块纯 GPU `transform/opacity` 退景、静止感应垫（`.expanded-hit-pad` / `.set-expanded-hit-pad` + `touch-action: none`）、全套全息开机与常驻微动效（光束上射/电压呼吸/悬浮微动/红青故障/上升扫描帘及昼夜色号一致）、零折叠后台动画、零逐字 `box-shadow` 与 `width` 布局重排过渡。
  - **验收**　Playwright 断言展开前后下方首个 `<section>` 纵向偏移 `=== 0px`、收起态运行动画 `=== 0`、展开态 `.set-expanded-hit-pad` 生效且 `prof-float-hum` / `prof-glitch-cyan` / `prof-glitch-red` / `prof-veil-up` / `prof-cone-voltage-hum` 均处于 `running`、点击遮罩平滑收起且运行动画归零，并目视复核昼夜收起/展开截图。
- **补充（2026-11-28 · 主从分工纠正：主要编码任务必须派发给 `codex/gpt-6.2-astra xhigh`）**
  - **发生了什么**　在方案 D 落地与设置顶卡优化同步中，Lead 自行直接完成了全部前端代码修改与校验脚本，仅在最后的 APK 构建才派发 Codex worker，违背了“Lead 负责设计与把关、主要编码任务下发给 Codex worker”的既定分工。
  - **避免**　不要在方案已经明确、边界清晰的功能编码中由 Lead 自己包揽全部代码编写，把 worker 仅当作最后的打包工具。
  - **应做**　凡需求与设计方案已定稿的编码实现、构建与专项验证任务，Lead 写清精确规格、允许/禁止编辑边界与验收指标后，统一下发给 `codex/gpt-6.2-astra`（`thinkingOptionId: "xhigh"`）worker 执行；Lead 专注方案设计、diff 审查、截图/实录目视把关、集成交付与进度记录。
  - **验收**　后续每项明确方案的编码实施均由 `codex/gpt-6.2-astra`（`xhigh`）worker 产出实现与验证证据，Lead 审核 diff 与视觉截图后再推进打包交付。
- **补充（2026-11-28 · v79/v80 真机与 Android 15 视频实测复盘：`clip-path` 主线程脱节形成几何阴影 + 卡片/遮罩漏去 tap-highlight + 退景模糊常驻合成层）**
  - **发生了什么**　作者真机实测 v79 发现设置顶卡扫动偏快显顿、偶现奇怪几何阴影、且怀疑背景模糊拖慢帧率。通过图层隔离与 4 轮 Android 15 真 WebView `.mp4` 直接读片，坐实四类问题：① v79 将 `86px` `.prof-rest-svg` 拉伸至 `248px` 形成变形斜板；② 更隐蔽的是桌面浏览器未复现、仅在 Android WebView 暴露的时钟脱节——`<svg>`/含 `filter` 层/标题块上的 `clip-path: polygon(...)` 动画（`wipe-in-lr` / `wipe-out-lr`）会回退主线程，一旦点击帧主线程略忙，GPU 合成线程的 `.mat-layer`/全息键已跑完而底图与展开翼卡在半路，露出 `y=86px` 横缝、几何光斑与标题消失；③ 卡片槽、卡体及收起用 `<button class="profile-scrim">` 漏加 `-webkit-tap-highlight-color: transparent`，点击与收起时覆盖大块青色高亮；④ `.profile-scrim` 在收起态仍常驻 `backdrop-filter: blur(3.5px)` 合成层，且退景时 3 个 `<section>` 在全屏磨砂后逐帧缩放引发连续重模糊。
  - **避免**　不要在 Android WebView 卡片展开动效中把会回退主线程的 `<svg>`/`filter` 节点 `clip-path: polygon(...)` 动画与合成线程 `opacity`/`transform` 动画混跑；不要给可点击卡片/收起遮罩遗漏 `-webkit-tap-highlight-color: transparent`；不要在收起态残留 `backdrop-filter` 合成层。
  - **应做**　① 卡片底图退场、展开翼显现、厚边与标题唤醒统一采用纯 GPU 合成线程 `opacity` + `transform` 同钟驱动，并与 12 光刃、发射器底光斑（`card-spill`）精准同步；② 所有交互卡槽、感应垫与退景遮罩均设 `-webkit-tap-highlight-color: transparent`；③ 退景模糊改为单组视口限高固定半径 + `240ms var(--float-ease)`，收起时显式卸除滤镜确保 `BackdropFilter` 图层严格 `0 → 1 → 0`；④ 交付前必须通过模拟主线程阻塞测试及直接读取 Android 15 宿主 GPU `.mp4` 视频逐帧核验。
  - **验收**　250ms 主线程卡死压测下合成器独立推进 12–22 帧零错位；CDP 实测设置页 `BackdropFilter` 图层 `0 → 1 → 0`、4× 首展夜间 `58.2→25.1ms`、昼夜拖动 `16.7ms`；直接审看 Android 15 昼（262 帧）/ 夜（262 帧）视频及 6 次收起逐帧图确认零青色高亮、零几何阴影、零横缝与零黑块。

## 2026-11-28 · 重写共享样式文件误删非首页工作区布局导致学习室失效与长列表滚动侵入状态栏

- **发生了什么**　v71（`9ab9121`）重写 `frontend/src/styles/scene-home.css` 时，顺带删除了原本寄生在该文件中的全部非首页共享工作区样式（`.formal-workspace.has-room` 视口弹性锁高、`.conversation-hub` / `.workspace-page` / `.hub-filters` / `.hub-list` / `.scene-link`、`.formal-room-header`、`.study-clock`、`.library-tabs` 等），且 v71–v80 仅验收首页与设置页、未回归 `formal-room.spec.ts`，导致正式 App 学习室输入栏悬空/溢出、列表完全无样式、进入学习室前仍显示多余顶部计时；另在 Android `SHORT_EDGES` 全沉浸下，`:has(.scene-home)` 命中了隐藏挂载的首页节点抹去非首页底栏留白，且对话列表滚动后文字直接穿入透明状态栏、全屏编辑收起箭头 `top: -6px` 侵入安全区。
- **避免**　不要在重写某个页面（如首页）的 CSS 时忽略同文件承载的跨页面容器/布局规则；不要对可能 `hidden` 挂载在 DOM 中的容器写不带 `:not([hidden])` 的 `:has(...)` 规则；不要只验单页改版而跳过学习室等未改动核心主路径的回归检查与长列表滚动安全区核对。
- **应做**　① 重写样式前先 `rg` 核对文件内所有跨页选择器（`.formal-workspace`、`.has-room`、`.workspace-page` 等）并原样保留；② 首页可见态限定为 `:has(.home-surface:not([hidden]))`，Android 非首页顶部安全区覆盖未挂载首页的直达/恢复路径，并为非 `.has-room` 的文档滚动页补充顶部 `--safe-top` 不透明遮罩防滚动穿入状态栏，同时核对全屏浮层（全屏输入及收起箭头、分支图、已上传选择器、到时提示）的 `--safe-top` 避让；③ 涉及 `Workspace` / 顶层样式 / Android `WindowInsets` 改动后，必须回归 `formal-room.spec.ts` / `composer-expansion.spec.ts` 并在模拟器实拍长列表滚动与学习室交互。
- **验收**　`formal-room.spec.ts` 与 `composer-expansion.spec.ts` 全过；`393×873` 与 Android 15 实录确认对话列表无顶部多余计时、学习室输入栏贴底、多轮对话可独立滚动、全屏收起箭头 `y >= --safe-top`，且 Android 长列表滚动后 `1080×136` 状态栏安全区非白侵入像素为 `0`。

## 2026-11-28 · 真机双重顶部安全区、学习室左滑越级返回与贴底直角框被物理圆角裁切

- **发生了什么**　作者在小米 13 真机实测 v81 学习室后指出 3 处明显缺陷：① 标题上方空白过大——`LocalAppActivity.applyInsets()` 在 Android 11+ 仅清除了 `ime() | navigationBars()`，把 `statusBars()` / `displayCutout()` 原样透传给 WebView，导致真机 `env(safe-area-inset-top)` 与 `--nautilus-safe-top` 同时非零，`.formal-workspace.is-android` 与 `.scene-study-room .ai-room-header` 叠加了双倍状态栏高度（~80px+），而模拟器 WebView 恰好未叠加而漏检；② 在学习室左滑直接退回「计划」——`Workspace.tsx` 的 `openRoom()` 未压入浏览器历史栈且 `LocalAppActivity.onBackPressed()` 未先拦截已打开的学习室，直接 `web.goBack()` 弹掉了 `?view=room` 退回上一页；③ 输入框左下/右下角为直角，贴近小米 13 `~44px` 物理屏幕大圆角时尖角顶出显示边界。
- **避免**　不要在原生侧既通过 `--nautilus-safe-top` 注入顶距又把未消费的 `statusBars()` / `displayCutout()` `WindowInsets` 透传给叠加 `env(safe-area-inset-top)` 的页面；不要让全屏进入的二级房间只改 React 状态而不接入返回栈/原生返回拦截；不要把贴近全面屏底部的输入框做成紧贴屏边的直角外框而忽略真机大圆角曲率。
- **应做**　① 统一单源管理顶部安全区（原生 `applyInsets` 统一消费或页面层明确只取单一顶距源），避免 `--safe-top` 与 `env(safe-area-inset-top)` 在真机叠加；② 学习室进入时接入历史栈或原生 `onBackPressed` 优先触发学习室退出，确保系统左滑与顶部返回一致先回到「学习室入口（对话列表）」；③ 贴底输入框底部两角采用与物理屏幕曲率协调的同心圆角、宽幅 45° 斜切避角或一体贴底托盘，并在带真实物理圆角参考线的原型中先行确认形态。
- **验收**　① 真实带 `env(safe-area-inset-top) > 0` 与 `--nautilus-safe-top > 0` 双注入模拟下，学习室标题距状态栏下沿仅保持单倍安全区 + `6–12px` 呼吸距；② 从「计划 → 学习室入口 → 对话」后触发系统返回，稳定回到「学习室入口」而非「计划」；③ 在 `393×873` + `44px` 物理圆角边界下核对输入框底角零越界。

## 2026-11-28 · 设计类与交互原型严禁派发给 Codex/GPT（必须由 Lead 亲自完成）

- **发生了什么**　在制作「学习室 6 项真机改进与字体设置交互原型」首版时，Lead 误将交互 HTML 原型当作编码任务派发给了 `codex/gpt-6.2-astra`（Agent `31f056a2`）。虽然功能链路跑通，但作者审阅后明确指出首版视觉设计与所选字体“都很一般、GPT 审美太灾难”，并重申：**设计类工作（包括交互原型制作）一律由 Lead 亲自完成，绝不能交给 Codex/GPT**；同时希望参考 Claude 的阅读字体水准。
- **避免**　不要把 UI/UX 视觉设计、字体排版选型或交互 HTML 原型外包给 Codex/GPT worker，不要把“正式编码下发 worker”误套用到“设计原型”阶段，也不要用通用系统字体凑合排版设计。
- **应做**　① 所有设计方案、视觉语言、动效体感、字体选型及交互 HTML 原型均由 Lead 亲自设计与手写交付；② 仅在作者审阅拍板原型/设计稿后，才将**正式 App 代码实现、构建与验证**下发给 `codex/gpt-6.2-astra`（`xhigh`）；③ 字体排版选型围绕 Claude 的阅读体系（`Anthropic Serif` / `Tiempos Text` / `Copernicus` 过渡人文衬线风格）精选高审美开源可离线内嵌字体组合（如 `Source Serif 4 + Noto Serif SC`、`LXGW WenKai` 霞鹜文楷、`Plus Jakarta Sans + Noto Sans SC`、`Newsreader + 仿宋`、`JetBrains Mono`）。
- **验收**　本轮交互原型由 Lead 完全推倒重做并经 Playwright 全交互校验与全部 2× 截图逐张目视把关；后续凡设计/原型任务 0 次委派 Codex/GPT。

## 2026-11-29 · 学习室弹窗/思考条/模型选单/提供方页与字体卡精简规范

- **发生了什么**　作者审阅 v2 原型并逐图圈注多处不合理设计：① 输入框形态 A 顶部红色斜块装饰生硬，发送按钮应直接做纯圆形；② 回答顶部不应放「老师 时间」横线头，且思考过程折叠态过去占满整屏过长；③ 顶部旧版粗红黑斜框标题需重设计；④ 长按悬浮菜单和模型选择弹窗顶部的红色装饰线过于违和，菜单时间左侧蓝点多余且跨天时需精确到 24 小时秒级格式；⑤ 模型选单副标题误写死为背后公司名而非用户配置的提供方名、右侧「1 个可用」冗余、能力标签用了文字而非正式模型设置页的纯图标、右上角用了「提供方设置」文字且点开留在弹窗内；⑥ 原「模型提供方」设置页左上红色 `/` 被返回左箭头覆盖一部分，且提供方图标过小（`32px`/`22px`）未铺满页面；⑦ 字体选择卡右下角带有「类 Claude 书卷感」等无用副文案，且误加了 `lim` 等宽字形项。
- **避免**　不要在输入框顶缘、长按菜单或模型选单顶部生硬堆砌红色装饰线；不要把模型所属提供方写死为厂商名或用文字标签代替正式 `ModelAttributeTags` 纯图标；不要把「模型提供方」设置嵌套在模型弹窗内或让标题红色 `/` 与返回箭头重叠；不要给字形选择卡塞冗余宣传副文案。
- **应做**　① 输入框形态 A 去掉生硬红顶饰、保持纯净上肩与 `28px` 同心圆底并配纯圆形发送键；② 回答顶部用紧凑 `思考了 xx 秒` 胶囊替代全宽条与「老师」横线，点击后丝滑展开至全宽显示完整步骤；③ 顶部标题框改用轻盈克制的建筑几何装饰框；④ 长按菜单去红顶线与蓝点，24 小时制显示（今日 `今天 HH:MM:SS`，往日 `YYYY年M月D日 HH:MM:SS`）；⑤ 模型选单去红顶线与分组计数、显示用户配置的提供方名称（`provider_display_name`）、复用 `ModelAttributeTags` 纯图标、右上角改为纯设置齿轮图标并跳转独立全屏「模型提供方」页（保留原布局、给左上红色 `/` 留足间距防遮挡、放大提供方行高与 `48px`/`32px` 图标自然铺满整屏）；⑥ 字体选卡只留字样与字形名（4 款纯阅读字形，去掉等宽项与无用副文案）。
- **验收**　Playwright 与 2× 截图逐张核验上述全部 7 项细节（发送键 `50%` 纯圆、思考胶囊折叠宽 `<160px` → 点击展开全宽、选单无红顶线/无计数/纯图标能力/纯齿轮跳转全屏提供方页、提供方页红 `/` 与左箭头零重叠且图标 `≥48px`、长按菜单往日/今日 24 小时秒级格式正确、字体卡 4 项零副文案）。

### 36. 禁止用「静态图标整体旋转/微缩放」冒充定制思考动画，须做真实结构形变动画（2026-11-29，范围：所有思考态/加载态标识动效与原型展示）

- **误区**　v7 原型中在 18px 槽位直接放置静态品牌 SVG 并套用整图 `rotate`/`scale` 或微幅晃动，作者一眼识破并直接批评“只放一个图标放在那里干嘛，算不上动画”，要求查清 Claude 官方星芒动画的真实形态并先用独立 HTML 页展示。
- **禁用**　严禁用静态品牌图标加整体旋转/缩放/外挂小圆环充当“专属思考动画”；严禁不查证原产品真实动效机制便凭印象糊弄。
- **替代**　先核实参照产品真实逐帧/形态机制（如 Claude 经典 9 帧 90ms 星芒从圆籽吐出 12 道不规则射线再收束成花苞、Shimmer 拆解化点环、Writing 逐束波浪伸展、Orbiting 折成 3D 线球翻转），以 **100% 原创矢量路径与独立构件形变**实现真正有生命力的结构动效（拒绝盗用第三方版权原素材），并先交独立大尺寸 + 19px 实景对照展示页供作者把关后再并入主原型与正式代码。
- **验收**　Playwright 跨帧采样确认 SVG 路径 `d` / 构件几何真实形变（非静态节点）、零控制台报错/零 `NaN` 属性、同时目视核对 78px 放大台与 19px 胶囊双尺寸昼/夜表现。

- **指定来源与合体收尾（11-29 补充）**　作者选定 DSH 内置鲸尾与 Kimi CLI 月相，指出 Gemini 合体后有灰色小星。指定来源先从对应版本核对帧序和时长，保留许可后使用可复用的原帧。合体时让四色子星完全退场。若用帧图集，外层尺寸规则只命中外层 SVG，在放大图和 19px 槽位逐一比对可见单帧，防止相邻帧漏出。
- **来源分辨率与品牌识别（第三稿）**　上一版把供 14px 控件使用的 28px 鲸尾放大到 78px，只验证了像素符合压缩后的发布资源；OpenAI 的五条声纹也丢失了六环特征。指定动画要沿上游文件历史寻找矢量母稿，放大台与手机尺寸都要看清边缘。品牌动画应先与模型选择器中的标识核对静止轮廓，再检查运动中是否保留主要穿插与负形。
- **动效参考（第四稿）**　OpenAI 上一稿虽保住花结轮廓，收紧六个孔的动作仍被作者否决。连续否决时应从可播放的设计师原作观察分合、停顿和循环，把原作链接与实际尺寸的本地候选放在一起，供作者独立比较。此次 Al Amin 的六片聚合与 SM Ringku 的整标旋放逐帧可区分；前者用于本地研究。
- **同一图标的动作范围**　上一版沿 DSH 单个摆尾组件核对了分辨率与关键帧，却漏了作者见过的旋转、转身和划水。复刻多动作标识时先核对具体入口与动作清单，记录哪些有源矢量、哪些来自录屏，再在实际尺寸确认每个动作能独立播放并走完轮播。
- **对话里的动画尺寸**　专项页的 19px 小样直接放进学习室后，作者反馈动作太小。应按实际对话的观看距离安排图标与文字，为活动画面单独留宽，耗时与箭头靠右。此次用 38px 试稿，核对手机视口中鲸尾、花结的可辨度，以及折叠、停止后的摘要宽度。
- **思考步骤的左边距**　作者圈出思考条左侧过大的空白。正文对齐标题文字会把 38px 图标列的空间白白留到每一行。标题和步骤应分别排版，步骤竖线靠近卡片左缘。手机原型中竖线起点由 30px 收到 12px，正文起点由 58px 收到 22px，同卡每行多出 36px。
- **思考过程的阅读字体**　思考步骤继承了界面无衬线字体，正文却使用阅读预设，两段中文在同一屏上字形不同。思考文字与正文应共用阅读字体设置，紧凑程度由思考条自身的字号与间距控制。切换衬线和无衬线预设时，要看两处实际渲染的中文字形是否一起变化。

## 2026-12-04 · Compose 学习室四大退步复盘（发消息结束回落、假衬线字体未打包、用户气泡走样、滚屏顶栏动效遗漏）

- **发生了什么**　作者在小米 13 真机实测 v97 Compose 学习室后指出 4 处与原版不符的回归：① 发新消息置顶后，一旦生成结束，刚才的问题气泡又从顶部掉回下方——根因是 `StudyRoomScreen.kt` 用 `onSizeChanged` 在布局后滞后一帧回填 `spacer`，当生成结束 `StudyProcessCard` 自动折叠收缩（及 `load(id)` 刷新）时，当帧列表总高瞬间小于滚动偏移 + 视口高，`LazyColumn` 永久向上夹紧滚动位置，把上文拉下来并把用户气泡顶回屏幕中下部；② 选了「书卷衬线」却显示无衬线——一方面 `StudyMarkdown.kt:217` 正文写死了 `fontFamily = null`、用户气泡也未接入阅读字形/字号/字距/行距，另一方面 v92 移除 `assets/web/` 时把 3 套离线中文字体（`serif`/`wenkai`/`fangsong`）一并移除了，且 Android `FontFamily.Serif`/`FontFamily.Cursive` 缺少中文字形会直接回退系统无衬线；③ Compose 用户消息气泡用高不透明度蓝红横条 + 粗边框替代了原版 `study-room-conversation.css` 的柔和 `3px` 圆角、`5px` 右下 `130deg` 柔彩浅底托板（日间 16%/18%/22% 红→薰衣草→钢蓝）、纯净白/夜蓝卡面配微弱发丝描边与柔和环境阴影，视觉变丑；④ 原版学习室「下滑阅读标题淡出上滑、上滑回看标题淡入下拉」（`LearningRoomLayout.tsx:215-231`）的滚动顶栏动效在 Compose 迁移时整段遗漏。
- **避免**　不要用滞后一帧的 `onSizeChanged` 外部占位 `Spacer` 实现 Gemini 置顶（思考卡自动折叠或键盘收起必然触发 `LazyColumn` 夹紧回落）；不要依赖 Android 泛型 `FontFamily.Serif`/`Cursive` 假装中文衬线/文楷/仿宋，也不要只在设置页预览切字体而遗漏学习室正文、思考过程与用户气泡；不要在迁移原生 Compose 时随手重画原版已定稿的用户气泡或漏掉顶栏滚动淡入淡出动效。
- **应做**　① 发消息/重新生成置顶时，将置顶回合（用户消息与其对应的回答）在布局同帧内约束最小高度 `heightIn(min = visibleBand)`，彻底消除 `onSizeChanged` 滞后一帧竞态，确保思考卡折叠、回答结束刷新或软键盘收起时用户气泡始终稳稳留在视口顶部，且长回答超屏后自然向下延伸不强拉到底；② 从仓库 `frontend/public/reading-fonts/` 离线还原真中文字体（`serif.otf`、`wenkai.ttf`、`fangsong.ttf` 及三份许可证）随 APK 打包至 `assets/reading-fonts/`，经 `HostSessionSnapshot` 与统一 `LocalStudyTypography` 将 `fontId`、`size`、`track`、`leading` 同步到用户气泡、Markdown 正文、思考内容与外观实时预览；③ 1:1 还原 `study-room-conversation.css` 原版用户气泡（`3.dp` 圆角、`5.dp` 右下 `130deg` 柔彩托板、日白 `#FFFFFF` / 夜蓝 `#1C2A3C` 主卡、发丝描边与柔和环境阴影、`16.dp × 12.dp` 内边距及阅读字体）；④ 将学习室顶栏悬浮叠于 `LazyColumn` 上方，监听 `NestedScrollSource.UserInput` 并带 `18.dp` 反向迟滞与到顶必显规则，1:1 实现上滑淡入 / 下滑淡出（`translationY 0 ↔ -118%` `320ms`、`alpha 1 ↔ 0` `220ms`、标题缩放 `1 ↔ 0.92` `220ms`）。
- **验收**　Android 15 模拟器实机截图逐项核验：① 发新消息且思考卡折叠完结后用户气泡仍紧贴顶栏下方（不掉回中下部）；② 切换「书卷衬线」「清雅文楷」「典籍仿宋」「现代无衬」时，学习室用户气泡、回答正文与思考文字均真实呈现对应中文笔画；③ 日间/夜间用户气泡与原版 `avd-v82-room.png`/`theme-fonts.png` 一致；④ 向下滚动列表顶栏淡出隐藏、向上回滚顶栏淡入显现，且程序化置顶滚动不误隐藏顶栏。

## 2026-12-05 · 所有 UI/UX 改动必先交 HTML 预览再动代码 + Codex 代理默认关闭 fast

- **发生了什么**　① v98 处理用户气泡还原、中文字体与滚屏顶栏动效时，因作者当轮未显式提“先画预览”，Lead 直接下发 Codex 改正式代码并打包，未先给作者看 HTML 改后效果；② 派发 Codex worker 时默认携带了 `service_tier: priority`（fast 模式）。作者明确纠正：今后凡涉及 UI/UX 改动必须先出 HTML 预览确认后再动正式代码，且派发的 Codex 代理默认关闭 fast，除非作者当轮特意指明。
- **避免**　不要因为作者当轮未口头重申“先画预览”或改动属于“还原旧样式/小改动”就跳过 HTML 预览直接改正式 UI 代码；不要为了一个局部小改动去构建全站所有无关页面；不要在未获作者明示时默认给 Codex worker 开启 `fast_mode` / `service_tier: priority`。
- **应做**　① 凡 UI/UX 视觉或交互改动，先由 Lead 用 HTML 制作可交互预览页给作者审阅；除改动区域外，页面其余样式必须与当前正式效果保持一致；只画直接改动页及整体上与改动密切相关的牵涉页，不画无关页面；② 派发 `codex/gpt-6.2-astra`（`xhigh`）worker 时不传 `fast_mode: true` 与 `service_tier: "priority"`，保持关闭 fast 状态，除非作者当轮特意指明开启。
- **验收**　后续每轮 UI/UX 变更在改正式代码前均先产出贴合当前样式的局部范围 HTML 预览并获作者确认；所有后续 `create_agent` 派发 Codex 时参数中均不开启 `fast_mode` / `priority` 档位（除非作者明确要求）。

## 2026-12-05 · 沉浸简洁模式退场闪烁根因（双层同时 `alpha = 0`）与生成态顶部固定思考动画

- **发生了什么**　作者真机体验 v99「沉浸简洁模式」后指出两点：① 沉浸简洁模式下生成过程中不应再弹出思考过程框，而应直接使用学习室原本的模型思考动画（`StudyBrand`），水平居中固定在回答最上方（原思考标签高度），正文在下方流式输出；直到正文完全生成结束时动画才丝滑收起消失，下方正文随之平稳上移补位；② 双击回答浮起后再退出时，屏幕中上方的回答会短暂消失一段时间且体感卡顿不丝滑。排查 [StudyRoomScreen.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/StudyRoomScreen.kt#L289) 与 [ImmersiveAnswerOverlay.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/ImmersiveAnswerOverlay.kt#L140) 定位两处真因：一是关闭动画期间（340ms）底层的原列表回答一直保持 `Modifier.alpha(0f)` 直到动画结束才 `lifted = null`，而浮层卡片同时把整卡连同正文从 `alpha = 1f` 淡到 `0f`，导致后半程两层文字同时透明、回答凭空消失约 200ms 后再突兀闪回；二是关闭时每帧动态改动整页 `Modifier.blur(2.5.dp -> 0.dp)` 导致 Android 逐帧重建 `RenderEffect` 掉帧，且浮层内边距与列表正文横纵坐标未精确对齐引发落位跳动。
- **避免**　不要在浮起/落回过渡中让底层原内容保持 `alpha = 0f` 的同时把浮层正文也淡出到 `alpha = 0f`；不要每帧动态修改大面积容器的 `Modifier.blur(radius)` 半径触发 `RenderEffect` 抖动；不要在沉浸简洁模式生成中展示思考过程框，也不要让动画随流式正文不断跳动下移或悬浮在屏幕中央遮挡正文。
- **应做**　① 浮起与落回采用同坐标零断层共享过渡：正文始终保持 `alpha = 1f`、横向文字宽度与原列表严格 1:1 对齐，开合只平滑过渡卡片底面/边框/阴影、底部居中操作栏与垂直位移，退场回到原 `(x, y)` 同帧无缝交接底层正文（0ms 消失）；背景改用纯 GPU `scale(1f ↔ 0.986f)` + 柔暗遮罩过渡，消除逐帧模糊重建卡顿；② 沉浸简洁模式生成中隐藏 `StudyProcessCard`，在正文最上方水平居中固定展示学习室原版 `StudyBrand` 思考动画，正文在下方流式放出；待正文完全生成完毕（`status == "complete"`）后以 `420ms` 缓动丝滑向上收起并微缩淡出，带动正文平稳上移归位。
- **验收**　先交 HTML 可交互预览（加载真实 `study-motion/*.json` 原版帧数据，可实测多步骤长文分段生成顶部固定动画→完成丝滑上移，以及 0.3× 慢动作退场零消失），作者确认后再落地正式代码并用模拟器核对全程无空白帧与丝滑收尾上移。

## 2026-12-05 · v100 真机四项交互复盘（退场灰框、中文字体失粗与 CJK Markdown、底部编辑被键盘遮挡、模型选单去冗余去卡片）

- **发生了什么**　作者在小米 13 真机体验 v100 后指出 4 处明显问题：① 双击回答正文浮起后再点击外部取消选中时，正文四周会短暂出现一圈灰色方框再消失——排查 [ImmersiveAnswerOverlay.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/ImmersiveAnswerOverlay.kt#L74-L85) 确认：卡片在同一 `Column` 上既设 `graphicsLayer { clip = true; shadowElevation = 14.dp * lift.value }` 又用 `drawOutline(outline, liftColor, alpha = lift.value)` 逐帧降低白底不透明度；Android HWUI 在白底半透明后会直接透出底层环境阴影，叠加半透明描边后在正文周围形成一圈明显的灰色矩形残影直到 `lift == 0`；② 学习室所有正文完全没有加粗字体（甚至要求 AI 输出 Markdown 也无加粗）——排查 [StudyReadingTypography.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/theme/StudyReadingTypography.kt#L33) 与 [StudyMarkdown.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/StudyMarkdown.kt#L40-L55) 发现双重根因：(a) `FontFamily(Typeface.createFromAsset(...))` 会创建 `AndroidTypefaceWrapper`，Compose 在该包装下直接无视 `FontWeight.Bold` / `FontStyle.Italic` 且不做字重合成，导致三套单字重离线中文字体（`serif.otf`/`wenkai.ttf`/`fangsong.ttf`）全部退化为纯 Regular；(b) `StudyMarkdown.kt` 未移植 Web 端 `LearningMarkdown.tsx` 的 CommonMark CJK 标点紧贴 `**...**` 边界修正（如 `**重点：**说明`、`例如**（关键）**如下` 会被 CommonMark 判为非 flanking 而原样输出星号）；③ 编辑位于屏幕下方的用户消息时，点击编辑弹出软键盘后直接盖住了正在编辑的用户气泡与下方取消/发送按钮——排查 [StudyRoomScreen.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/StudyRoomScreen.kt#L148-L169) 发现 `editingMessageId` 激活且 `imeBottom` 升高时未将对话列表同步向上滚动避让，且底部原输入栏仍占在键盘上方挤压视口；④ 模型选择抽屉底部仍保留多余的「沿用上级设置」「对话配置」两个按钮，且分组外框卡片样式沉重平庸、供应商名与模型名层级需要重新设计。
- **避免**　不要在 `drawOutline(fill, alpha = t)` 同步设 HWUI `shadowElevation`（白底变半透明时必露底层灰色阴影框）；不要用 `FontFamily(Typeface.createFromAsset(...))` 加载 Compose 字体（会彻底吞掉 Bold/Italic 合成），也不要在 `org.commonmark` 中漏掉 CJK 标点紧贴 `**...**` 的边界处理；不要在原位编辑底部消息弹出软键盘时不把对话列表同步上移避让键盘；不要在模型选单底部堆砌与顶栏齿轮重复的按钮或套用笨重边框卡片包裹模型列表。
- **应做**　① 浮起回答卡片的底板、描边与柔和阴影拆入独立的背景层（或同层 `Offscreen` 整体随快速退场曲线 `chromeAlpha` 统一淡出、严禁半透明填充下继续透出 HWUI `shadowElevation`），退场瞬间背景/阴影/边框一体干净消融、零灰框残影；② `StudyReadingTypography.kt` 改用 Compose `Font(path, context.assets, FontWeight.Normal)`（走 `FontListFontFamily` 触发 Android Skia 正常加粗与斜体合成，若个别字体合成偏细可叠加实测验证确保与 Regular 区分鲜明），同时在 `StudyMarkdown.kt` 预处理纯正文（跳过代码块/行内代码/公式）修补 CommonMark CJK 左右标点紧贴 `**...**` 解析；③ 进入用户消息原位编辑时，普通底部输入栏平滑暂隐（完整保留草稿与附件），并在软键盘升起及多行输入增高时实时联动滚动对话背景上移，保证正在编辑的气泡及其下方「取消 / 发送」按钮稳稳露在键盘上方；④ 模型选单彻底删去底部「沿用上级设置」「对话配置」两键，去掉所有卡片外框，重构供应商标题与模型行视觉排版，先交 HTML 预览多风格对比确认后再落地。
- **验收**　先交可交互 HTML 预览（覆盖 4 项修复与 3 套非卡片模型选单样式对比），作者确认后再由 Codex 落地并用 Android 15 模拟器实拍核验：退场逐帧无灰框、三套中文字体 `**加粗**` 与 `**重点：**说明` / `# 标题` 肉眼清晰加粗、底部用户消息点编辑后随键盘上移完整可见、模型选单去底部两键且严格匹配选定非卡片样式。

## 2026-12-05 · 交互式作品截断、按钮过大、暴力最大化与沉浸模式双击全屏规范

- **发生了什么**　作者实测学习室交互式作品后指出四点体验缺陷：① 较长的交互式作品会被截断——排查 [ArtifactSandboxView.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/media/ArtifactSandboxView.kt#L175) 发现内联容器直接写死了 `.height((artifact.height.coerceIn(150, 560) + 39).dp)`，既硬夹在 `560dp` 又从未监听 WebView 内真实文档高度（`ResizeObserver`/`scrollHeight`）；② 正常模式下作品右上角的「代码」「全屏」按钮（`34dp`）偏大显笨重；③ 沉浸简洁模式下作品右上角仍露着按钮，破坏静谧感；④ 点击全屏直接暴力切出一个无动效、无顶栏标题与控制层次的裸 `Dialog`。
- **避免**　不要把交互式作品内联高度写死为 `initialHeight.coerceIn(150, 560)` 导致长作品或动态展开内容被截断；不要用过大的 `34dp` 方块按钮压在作品右上角；不要在沉浸简洁模式下继续在作品右上角展示按钮；不要用无过渡、无标题栏、无横屏/代码收纳的暴力 `Dialog` 充当全屏最大化。
- **应做**　① 在交互作品隔离文档内注入只读高度上报（`ResizeObserver` + `MutationObserver` + 合法数值区间校验），内联容器随真实渲染高度自动撑开，杜绝长作品截断；② 标准模式下作品右上角保留「代码」与「全屏」两个小巧克制的微图标按钮（`26dp`，`13dp` 线框图标）；③ 沉浸简洁模式下隐藏作品右上角全部按钮，改为**双击作品非控件区**平滑进入全屏（且不误触发外层回答正文的双击浮起）；④ 全屏最大化采用同源坐标平滑放大/缩回动效 + 轻盈 Studio 顶栏（左作品标题，右「代码/渲染切换」「横竖屏切换」「收起」小键）+ 独立流畅交互与滚动舞台。
- **验收**　先交可交互 HTML 预览验证长作品零截断、标准态小按钮、沉浸态零按钮双击展开、同源平滑全屏与横竖屏切换，作者确认后再落地正式代码并用模拟器实测。

## 2026-12-05 · v101 真机七项全面体验复盘（三点菜单缺项、首页冷启闪烁跳日期、分支图与合并回退原版、Markdown/LaTeX 缺陷、设置返回栈、打开对话未置底、用户操作栏右对齐）

- **发生了什么**　作者在小米 13 真机体验 v101 后指出 7 处核心问题：① 学习室右上角 `…` 菜单留着无用的「刷新对话」，却漏掉了原版 `AiLearningRoom.tsx` 已有的「学习方式」与「对话详情（含重新生成标题）」；② 冷启动打开首页会整屏跳闪一下，且学习记录先显示 `11-30` 再跳回当前日期——排查 `NautilusRootApp.kt:93,152` 与 `HomeScreen.kt:36` 发现 `ready: false -> true` / `generation: 0 -> 1` 触发 `key(...)` 销毁重建整棵首页树及 `HomeViewModel`（瞬间清空 `stats`/`overview` 闪回占位），同时 `HomeReadModel.java:524` 截断整数秒且与实时统计在时区/峰值并列日取舍上存在偏差；③ 分支图点击节点弹出的弹窗重复展示了节点已有标题、普通根节点还塞入冗余的首条用户消息，且 `BranchMergeScreen.kt` 用原生默认 `OutlinedTextField`/`OutlinedCard`/`FilterChip` 替代了原版 `BranchComparison.tsx` + `branch-map.css` 的手稿式合并 UI；④ DeepSeek 输出的很多 Markdown 与数学公式渲染异常——根因是 Compose 仅用了 `org.commonmark` 基础解析（缺 Autolink/TaskList、漏了半角标点紧贴加粗、直接把 `<br>`/`<sup>`/`<sub>` 原样打印、未把 ` ```math`/`latex` 围栏当公式、表格固定死 `140dp` 宽），且 `StudyFormula.kt` 是 150 行手搓迷你解析器（不支持 `\begin{aligned}`/`cases`/`\left`/`\right`/`\vec`/`\hat`/`\mathbb` 等常见 LaTeX，直接吐乱码）；⑤ 从学习室直达「模型提供方」或「搜索设置」时，左滑或点返回总是先退到「全部设置」首页——根因是 `SettingsScreen.kt:160` 的 `initialSettingsStack()` 硬塞了 `"index"` 作为栈底；⑥ 打开学习室对话没有直接停在最底部——根因是 `StudyRoomScreen.kt:159` 在 `StudyMarkdown` 异步解析完成（高度仍为 `0px`）时就执行了 `list.scrollToItem(count)` 并锁死 `opened = true`，随后正文撑高把底部推到屏外；⑦ 双击用户气泡弹出的悬浮操作栏在 `UserMessageBubble.kt:119` 全局水平居中，应改为右对齐用户气泡。
- **避免**　不要在冷启首次认证就绪（`ownerId: null -> id`）时用 `key(ready)`/`key(generation)` 销毁重建首页树；不要在 `initialSettingsStack(subpage)` 里强行垫入 `"index"` 导致从房间直达的子设置退回全部设置；不要在 Markdown 尚未完成首次排版时就把 `opened = true` 锁死导致未滚到真实底部；不要用简陋默认 Material 表单替代原版已定稿的分支图与合并手稿 UI；不要用 150 行手搓公式解析器硬扛 DeepSeek 真实 LaTeX 输出。
- **应做**　① 学习室 `…` 菜单移除「刷新对话」，保留「沉浸简洁模式」「分支图」，补全「学习方式」与「对话详情（含无箭头的重新生成标题）」；② 仅在真正切换账号/档案时重置根状态，冷启首次就绪原地静默刷新 `HomeViewModel`（不清空已有数据），并统一 `HomeReadModel` 浮点秒精度与峰值/日期口径彻底消除首页闪烁与跳日期；③ 分支图恢复原版点阵画布、切角节点、顶栏合并入口，点击节点弹窗去掉重复标题与冗余首条用户消息（仅在合并/分出节点保留精简来源跳转 + 打开/重命名/合并），1:1 还原原版手稿式合并界面；④ 全面升级 Markdown 与公式渲染（补全扩展、全/半角标点加粗、`<br>`/`sup`/`sub`、`math`/`latex` 围栏、自适应表格与嵌套列表，并引入/升级完整离线 LaTeX 数学排版能力替代 150 行手搓解析）；⑤ 从外部直达子设置页时栈底为 `[initialSection]`，单次返回直回学习室；⑥ 历史已完成消息首帧同步构建文档并稳稳滚至最底部（含长尾消息底缘）；⑦ 双击用户气泡的胶囊操作栏严格右对齐气泡右缘。
- **验收**　先交涵盖菜单、分支图与合并、Markdown/公式与用户操作栏右对齐的 HTML 预览确认；落地后在 Android 15 模拟器实测全 7 项（冷启录屏零闪烁零跳日期、长对话直达最底、设置单次返回直回房间、DeepSeek 复杂 Markdown/LaTeX 真实渲染截图、原版分支图与合并截图）。

## 2026-12-05 · 严禁用无状态左右 lookaround 正则修补 CommonMark `**...**` 标点边界（会批量拆坏正常中文加粗）

- **发生了什么**　v102 为扩展半角标点边界在 [StudyTextBlocks.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/StudyTextBlocks.kt#L59-L63) 写了无状态正则 `(?<=$wordOrFormula)(?=\*{2,3}$punctuation)|(?<=$punctuation\*\*)(?=$wordOrFormula)` 并插入 `\u200A`。因无状态正则无法区分开标记 `**` 与闭标记 `**`，且 `punctuation` 包含所有标点（`，。：；！？、（）“”` 等），结果把最常见的“标点在 `**` 外侧”的中文加粗全部误伤拆坏：如 `我觉得**没出息**。` / `1. **没出息**：...` 在闭合 `**` 前面塞入 `\u200A` 变成 `**没出息\u200A**。`（闭合前有空白 → CommonMark 判非右邻接 → 露出原始 `**`），`，**没出息**` / `（**没出息**）` 在开头 `**` 后面塞入 `\u200A` 变成 `，**\u200A没出息**`（开头后有空白 → 非左邻接 → 同样露出原始 `**`）。单测当时只测了“标点在 `**` 内侧”的例子，漏测了最日常的标点外侧用例。
- **避免**　严禁用无法区分开合状态的局部 lookaround 正则在 `**` 两侧盲目插空白；严禁只测“标点在 `**` 内侧”而漏测“标点在 `**` 外侧”（如 `**词**。`、`1. **词**：`、`，**词**`、`（**词**）`、`“**词**”`、`**A**、**B**`）。
- **应做**　对保护区（代码块/行内代码/HTML/链接地址/公式）整体占位后，使用**配对感知的星号栈扫描器**（按 CommonMark 配对规则并直接复用 `org.commonmark.text.Characters.isUnicodeWhitespace` / `isPunctuationCodePoint`）先精确配对开合 `*`/`**`/`***`，仅在**已确认配对且会触发 CommonMark 边界缺陷的开标记之前、闭标记之后**插入清理型空白占位；凡原本合法的 `**词**。`、`1. **词**：`、`，**词**`、`（**词**）` 零改动原样保留。
- **验收**　单测全量覆盖标点在外侧（`**没出息**。`、`1. **没出息**：解释`、`，**没出息**，`、`（**没出息**）`、`“**没出息**”`、`**A**、**B**`）、标点在内侧（`所谓**“势垒穿透”**现象`、`**核心原理：**说明`、`边界**(条件):**成立`、`前***(重点!)***后`）、混排内嵌代码/公式/单星斜体及不闭合星号，确保 0 残留 `*` 且 0 残留 `\u200A`。

## 2026-12-06 · 「对话资料」角标误把“已选上下文数”标成总份数（0 份却内含 2 张图）+ 输入栏放弃凌厉尖角转向全圆角胶囊

- **发生了什么**　① 作者指出在「没出息」对话中，「+」菜单里「对话资料」右侧显示 `0 份`，但点进去却有 2 张图片——排查 [RoomComposer.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/RoomComposer.kt#L113) 与第 309 行确认：角标读的是 `selected = source_scope.version_ids`（当前勾选给下一条回复做上下文的份数），而点开的 `ConversationMaterialsSheet` 展示的是本对话全部 `versions`（总份数）；当对话内已有 2 张图片但当前未勾选时，角标直接打印 `0 份` 极易误导为对话内没有任何资料；② 作者明确决定正式放弃此前上 `5dp` 尖肩的凌厉折角视觉风格，第一步先把学习室输入框改为完全圆角的输入胶囊，先出多案 HTML 预览对比。
- **避免**　不要在存在对话资料（`versions.size > 0`）仅未勾选上下文（`selected.isEmpty()`）时把「对话资料」右侧角标直接显示为 `0 份`；不要在未交 HTML 多案预览确认前直接改造输入栏视觉风格。
- **应做**　① 「对话资料」角标优先准确区分总份数与已选份数（如未勾选但对话有资料时显示 `共 N 份`，有勾选时显示 `已选 X/N 份` 或 `已选 X 份`，仅总数为 0 时显示 `0 份`）；② 正式改造前由 Lead 先交包含 5 种差异化全圆角胶囊（及旧版对照、昼夜切换、多行/附件/流光/计时/工具盘实操）的 HTML 交互预览供作者拍板。
- **验收**　HTML 预览零报错并逐张目视复核 5 案；作者选定方案与角标文案后再交 Codex 正式实现并复验。

## 2026-12-06 · 液态玻璃思考光效（G3 / G1）严禁外溢泛滥与静止不动（须克制内敛 + 物理微散射）

- **发生了什么**　首版 Apple 液态玻璃胶囊预览中，作者直接指出两处光效毛病：① 思考态 `G3` 光晕范围过大、太刺眼且胶囊内部色团静止不动；② 思考态 `G1` 额外叠加了一圈突兀且显眼的外圈大光环，偏离了原版 [ComposerGlow.kt](../../native/android-compose/src/main/kotlin/com/nautilus/compose/room/ComposerGlow.kt#L16-L31) 严格贴合输入框外边缘的流光刃设计。同时确认用户气泡定稿 `U1`（柔圆主卡 + 柔雾红蓝托影），静态光效锁定 `S1 / S3 / S5`，并提出为学习室新增可更换背景色/材质（如偏暖书页配 `S3` 暖光）。
- **避免**　严禁让 `G3` 光效大面积溢出输入框外成为刺眼霓虹大雾团，也严禁让 `G3` 内部光效静止不动；严禁在 `G1` 贴边流光刃外再叠一圈显眼的多余大光环。
- **应做**　① `G3` 以**输入框内部**持续柔和流动的多团异步微光（全周轻盈游走）为主体，外围仅留极克制的物理边缘微散射（约 `4–7dp` 低不透明度羽化）；② `G1` 严格按原版 `ComposerGlow.kt` 精确贴合圆角胶囊边缘（双彗星弧间留透明间隙、沿边缘顺滑巡航），外围仅保留若有若无的紧贴散射微光；③ 为学习室提供多套昼夜阅读背景色与微肌理材质（含温润书页、宣纸微格、青瓷天光、暖炭黑纸等）并验证其与液态玻璃折射及 `S1 / S3 / S5` 的搭配效果。
- **验收**　预览中实测 `G3` 内部光团真实流动且外散射克制、`G1` 严格紧贴胶囊边界零多余外环、多套背景材质在玻璃折射下文字始终清晰可读，作者审阅拍板后再落地正式代码。
- **补充（2026-12-06 · G3 流动感对齐 Apple Music 流体网格）**　作者指出仅靠简单直线往返位移动画的 `G3` 光团缺乏真实流体感，要求参考 **Apple Music** 歌词页的有机流体网格感。禁用简单 `alternate` 直线往返色块；改用**连续无折返的多谐波域扭曲流体着色器**（HTML 预览用 WebGL GLSL、Android 正式版用原生 AGSL `RuntimeShader` 1:1 映射），使红/蓝/紫/珍珠白在胶囊内部像液态水彩般持续卷曲、拉伸、融合，并驱动边缘极克制物理微散射。

## 2026-12-08 · 模型选单彻底去横线（供应商行与模型间均用留白分组）+ `chat-latest` 品牌图标误落 CPU 根因

- **发生了什么**　作者实测 v107 模型选择抽屉后指出两点：① 每个供应商名称行右侧仍有一条渐隐横线（`RoomModelPicker.kt:167`），且同供应商内各模型行之间也用了 `HorizontalDivider` 横线隔开（`RoomModelPicker.kt:203`），线条过多显杂乱；② `chat-latest` 明明是 OpenAI 的模型，图标却显示错了——排查 `StudyBrand.kt:61-68, 118-136` 与 `RoomModelPicker.kt:152, 185` 确认双重根因：(a) 品牌匹配只检查 `openai`/`gpt`/`^o[134]`，漏掉了 `chat-latest`、`chatgpt`、`codex` 与带前缀的 `openai/o3` 等 OpenAI 模型 ID；(b) 调用方只传了 `model_id` 字符串、未透传当前模型的提供方上下文（提供方名称 / 官方域名 / 协议类型），导致不含显式厂商词的模型（如 `chat-latest`）直接落回通用 `Cpu` 芯片图标（思考动画落回 `nautilus`）。
- **避免**　不要在模型选择抽屉的供应商名称行加右侧横线，也不要在同供应商内的模型之间加 `HorizontalDivider`；不要只按少量硬编码模型前缀识别品牌而漏掉 `chat-latest`/`chatgpt`/`codex`，也不要在模型 ID 未命中明确品牌时忽略所属提供方线索（但严禁让第三方 `openai_compatible` 中转站把旗下 Claude/Gemini/DeepSeek 模型误判成 OpenAI）。
- **应做**　① 供应商名称行删去渐变横线改为纯弹性留白，同供应商模型间删去 `HorizontalDivider`，依靠适度组间距与行距表达层级；② 统一 `resolveModelBrand` 识别优先级：先按模型 ID / 显示名精确匹配显式品牌（补全 `chat-latest`、`chatgpt`、`codex` 及带前缀 `o1`/`o3`/`o4` 归属 OpenAI），仅当模型名无显式品牌时再按提供方线索兜底（提供方显示名、`api.openai.com` 等官方主机名、`openai_responses`/`anthropic`/`google` 专用协议）；所有调用点（模型选单、常用行、输入栏模型键、思考动画与提供方详情）共用同一解析函数。
- **验收**　先交可交互 HTML 预览（含改动前后对比与昼夜切换，确认供应商行和模型间 0 条横线、`chat-latest` 正确渲染 OpenAI 图标、且中转站下 Claude/DeepSeek 仍保留各自原图标），作者确认后再落地正式代码并补单测与实屏验收。

## 2026-12-08 · 「设为此模型默认」开关下次打开未回显与对话覆盖未清除

- **发生了什么**　作者实测指出模型选单右下角「设为此模型默认」打开后，下次点开选单并未保持选中，且不确定后续是否真正默认该思考强度。排查 `ModelReasoningDock.kt:137`、`RoomComposer.kt:329-335`、`StudyRoomTools.kt:32-37` 与 `backend/app/model_control.py:188,236` 确认多重根因：① `asDefault` 硬编码为局部瞬态 `remember { mutableStateOf(false) }`，从未读取服务端已保存的模型默认思考强度，每次关闭重开抽屉或切换模型必定归零为未选中；② `GET /api/model-config/...` 的 `effective` 未返回 `reasoning_default_configured`（`model_default()` 已有但未透出），前端无从判断当前档位是否已设为模型默认；③ 用户先在对话里切到某档位（写入 `sources.reasoning.kind = "conversation"` 覆盖）再打开「设为此模型默认」时，`RoomComposer.kt:333` 未清除该对话覆盖，导致该对话后续不会跟随模型默认变化；④ 对「自动（`mode=default`）」或无 `high` 档的模型触发保存时可能发送 `default_choice=null` 触发 400 且未回滚开关视觉态。
- **避免**　不要把持久化设置的开关状态仅保存在 `remember { mutableStateOf(false) }` 中不与后端真相同步；不要在用户将当前档位设为模型默认后仍残留同值的对话级覆盖；不要在后端保存失败后让开关停留在虚假的选中态。
- **应做**　① `backend/app/model_control.py` 在 `effective` 中透出 `reasoning_default` 与 `reasoning_default_configured`；② `ModelReasoningDock` 根据 `configuredDefault != null && choice == configuredDefault` 初始化并同步「设为此模型默认」开关状态（切走本地关闭用于单对话临时覆盖时不擦除模型默认，保存失败时回滚到服务端真实状态）；③ `RoomComposer` 在 `asDefault = true` 且保存具体档位成功后清除冗余对话覆盖（恢复 `sources.reasoning.kind = "model"`），并跳过对 `mode=default` 发送非法 `default_choice=null`。
- **验收**　后端与 Compose 单测覆盖「设为此模型默认 → 重开选单保持选中 → 切走再切回/新建对话自动继承该思考强度 → 取消开关仅改当前对话不破坏模型默认 → 原对话覆盖被清除」。
