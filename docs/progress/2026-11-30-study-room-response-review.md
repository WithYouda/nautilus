# 学习室回答过程、搜索与生图核查

核查对象是 v82（`d7f28da`）。[可操作的网页预览](../superpowers/prototypes/study-room-response-review-20261130/index.html)使用本地示例事件，可以回放生图、按需搜索和交互图。桌面从左侧切换情境，手机从对话左上角打开演示菜单。第一版交付为预览和核查记录；第二版新增独立生图后端，见下文。

12-01 新增[十条搜索结果与学习室工具](2026-12-01-study-room-tools.md)。后续进展以该记录为准。

## 第三版预览 · 保留学习室外观与模型动画

作者指定参考的是步骤如何组织。第三稿恢复原来的浅色学习室、红蓝主题和阅读字体，顶行复用正式品牌动画组件。顶部时钟累计各段思考，在调用工具或生图时固定为切换前的数值；恢复思考后继续计时。展开历史步骤时当前动画持续播放。默认显示最近两步，前序折叠入口位于标题下方，思考行使用本轮模型图标。

默认的单摆复习情境依次演示查时间、查原理、找互动实验。每次搜索完成后，查询词下方显示对应网页截图，缩略图直达原页，结果数打开该次来源清单。时间来自浏览器本地时钟，搜索与工具调用使用演示事件。手机可点左上角回放，桌面可直接重播。其他情境可验证未配置生图后继续回答，以及配置后的无角标图片查看器。[网页预览](../superpowers/prototypes/study-room-response-review-20261130/index.html) · [两端工具清单及取舍](../research/2026-11-30-rikkahub-study-tools.md)

## 第二版预览 · RikkaHub 时间线及应用生图工具

本次按作者提供的截图和 RikkaHub Android 源码修订。源码核对固定在 `87ab713d9ed7`，仓库许可证为 AGPL-3.0。网页用本项目的样式和事件渲染实现这套交互。没有引入上游 Kotlin 代码。[上游版本](https://github.com/rikkahub/rikkahub/tree/87ab713d9ed74907b905167a00e1df6c40ed3817)

- **分组与顺序。** 上游遍历原始消息片段，把相邻思考、客户端工具、服务端工具及通知收在同一个过程块中。正文、图片等独立片段会截断过程块，空的元数据文本除外。网页首次为对照截图展示展开的多步搜索；手动收起或重播后保留最后两步，可随时展开前面的步骤。[片段分组](https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/ui/components/message/ChatMessageCot.kt#L49) · [两步折叠和异常需展示的步骤](https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/ui/components/message/ChatMessage.kt#L349)
- **逐步交互。** 每个思考节点只显示该段时间；点击独立展开 Markdown 摘要。连接线在图标处留空，仅在时间线左侧标出步骤关系。搜索标题显示本次查询，下面的站点图标和数量对应这次回放的结果列表；点开看该次详情。未调用搜索的回答不出现搜索节点。[时间线组件](https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/ui/components/ui/ChainOfThought.kt#L65) · [思考行](https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/ui/components/message/ChatMessageReasoning.kt#L194) · [搜索摘要](https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/ui/components/message/tools/BuiltinToolUIs.kt#L198)
- **图片。** 缩略图整张可点，右下角的放大镜已移除。查看器保留缩放、拖动、还原和下载原图。[上游直接点图](https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/ui/components/richtext/ZoomableAsyncImage.kt#L50)
- **独立生图。** 新的普通对话和题目讨论 harness 可以选择 `generate_image({prompt})`。当前身份没有配置独立图像模型时，调用真实返回 `ok:false`、`image_model_not_configured` 及中文原因，进入原工具调用结果，模型可以继续生成正文。成功时返回本次图像版本、相应的模型/提供方和 Markdown 链接。配置接口为 `GET/PUT /api/ai/image-generation-model`，参数为所选提供方和模型在当前身份下的 ID。此路径使用支持返回内嵌图片数据的 Images 兼容服务，独立于已有的 Responses 托管生图配置；未知外部结果不会在恢复时盲目重发。[生图与配置](../../backend/app/harness_image.py) · [真实对话回合测试](../../backend/tests/test_harness_image.py)
- **交付与验证。** 网页演示八个有序节点、结果与行一一对应、未配置后继续回答，以及配置后点图查看和下载。后端 12 项隔离检查通过，包含未配置、生成成功、上游失败、取消和重复请求。旧执行日志及仅资料、老师等原有专用边界保留。直接使用提供方内置搜索的非 harness 路径和 Android 冷启动暂时直发的消息不会获得独立 function 工具。未用个人凭据或发起付费生图；本轮界面在预览中，正式设置界面待审。

## 在 v82 找到的原因

1. **思考与工具混框。** `processBlocks` 把正文以外的连续事件都归入一个 thinking 块，因此工具调用、编写作品代码都会进入思考折叠框，耗时也一起相加。步骤区另有一条 2px 左边框。预览将公开的思考摘要独立展示，实际工具事件按顺序单列，详情可以独立展开，去掉思考框内的竖线。[分组与组件](../../frontend/src/AssistantResponse.tsx#L316) · [样式](../../frontend/src/styles/study-room-conversation.css#L48)
2. **回答信息过宽。** 现状面板宽至 400px，重复展示模型设置层级、人格版本，并为未记录的指标留位。预览采用锚定在信息按钮旁的 166px 浮层，只展示实际回答模型、思考强度和生成用时。它读取本条回答的设置，不会因为用户切换下一条模型而改变。[信息项](../../frontend/src/AnswerInfo.tsx#L42) · [原宽度](../../frontend/src/styles/chat-controls.css#L2)
3. **思考强度切换时背景闪。** 选择强度会保存配置，期间控件暂时禁用，强度文字随档位重新出现。遮罩本身使用实时 backdrop-filter。在隔离的 v82、393×873 Chromium 中，选择“高”前后采到 13 个合成帧，抽屉遮罩是同一 DOM 节点，计算出的模糊一直是 3px，上方 393×290 背景逐像素相同。因此能确认控件状态变化；用户设备上的整层闪烁还没有定因。预览保留原路线动画和滑轨，将模糊与选中项分层。后续应在相同 Android WebView 上对齐逐帧录屏与保存状态。[控件](../../frontend/src/ReasoningControl.tsx#L83) · [遮罩](../../frontend/src/styles/composer-drawer.css#L1)
4. **Astra 摘要停住后补齐。** OpenAI 返回的是可公开的推理摘要，上游没有承诺每一刻都有新摘要。本地另有可复现的延迟：首段 A 即时发出，50ms 后收到 B，随后静默。记录器在 200ms 内合并更新，却没有尾部定时刷新；前端收到过过程快照后，单独的 delta 也不会调度一次绘制。用受控时钟推进 5 秒，已发布的摘要仍是 A，首段正文触发快照后才成了 AB。另一次直接喂给正式 Responses 普通流适配器的回放中，delta 只有 A，done 和最终 reasoning 项给出 AB；它只向界面发出 A。这是另一种“最终快照里的尾段没有展示”的兼容问题，应按摘要条目校验并去重补齐。不能据此认定作者那次也是相同的上游事件顺序。建议分开记录收到、发布、绘制三处时间，仅记录类型与长度。[记录器](../../backend/app/generation_trace.py#L101) · [前端合并](../../frontend/src/AiLearningRoom.tsx#L735) · [Responses 事件适配](../../backend/app/function_tools.py#L545) · [OpenAI 推理说明](https://developers.openai.com/api/docs/guides/reasoning)
5. **生成时无法点模型。** 模型按钮显式受 currentRun 和 streaming 等条件限制。预览允许此时打开选择器；已发请求继续使用原模型和设置，下次发送才采用新选择。已排队请求在什么时间锁定模型，应在实装时明示并覆盖中断和恢复路径。[禁用条件](../../frontend/src/AiLearningRoom.tsx#L1642)
6. **Markdown、公式与星号。** 正文用了 Markdown + KaTeX；思考摘要直接写入文本节点，两个入口走不同渲染器。用 v82 正文管线实测，`$T=2$`、`\(T=2\)`、标准加粗及 `****重点****` 能解析；`这是**重要：**后文` 会留下星号，标记为 latex 的围栏在正文保留成代码。同一输入没有 DeepSeek/Astra 渲染器分支。原回复的转义、标点和分块方式仍然影响结果；没有那条原文，无法断定具体属于哪种。预览支持正文和摘要的排版，在“试一段 Markdown”里可带入片段，支持数学定界符和明确标记的数学围栏；普通代码里的符号原样保留。[正文处理](../../frontend/src/LearningMarkdown.tsx#L14) · [摘要输出](../../frontend/src/StreamingText.tsx#L73)
7. **DeepSeek 可视化的观感。** 对交互作品，模型负责生成 HTML/CSS/JS，harness 提供工具、呈现指令、组件样式和运行条件。现有路径会检查渲染、重载或指定动作，对于字号层级、中文标签的疏密、图例和留白没有同等的视觉验收。在核查的作品路径中没有找到 DeepSeek 独有的配色模板。单凭外观无法判断是哪一方造成这一张的效果；应固定题目、视口、模型输出和宿主样式分别比较。网页里的可调单摆是布局参考，未作为模型实测作品。[呈现指令](../../backend/app/generative_ui.py#L179) · [作品验收](../../backend/app/artifact_creation.py#L210)
8. **开搜索就先显示模型搜索。** 外部搜索提示明确允许直接回答。问题在模型内置搜索适配：允许联网时先发 running，记录器会直接创建 native_search 工具步骤，随后收到 not_used 又提前返回。合成回放全程没有搜索调用，正常结束后该步骤竟显示 succeeded。预览包含“允许联网，直接作答”和“实际调用搜索”两个情境；只有后者出现搜索条目。后续应以提供方调用事件或实际检索回执为据，缺少证据时不显示已搜索。[按需搜索指令](../../backend/app/search_runtime.py#L152) · [预发状态](../../backend/app/native_providers.py#L322) · [记录器](../../backend/app/generation_trace.py#L172)
9. **正文图片、生图调用和模型名字。** 正文 Markdown 没有接图片查看器，材料详情的下载入口也不在这里。预览内可点图看原图、双指缩放、拖动、还原、下载 PNG。代码中的内置生图路线会向当前 Responses 提供方发送 `tools:[{type:"image_generation",model:…}]`；收到 `image_generation_call.result` 后，把图片存成本地资料，再将原工具输出改写成普通消息/Markdown 图片链接。因此用户能看到图片却缺少独立的工具调用记录。隔离的提供方生图测试也已通过。这条路线没有去模型列表挑选一个独立生图服务；作者那次具体经过哪个网关，无法从界面反推。[图片处理](../../backend/app/model_extras.py#L132) · [正文入口](../../frontend/src/LearningMarkdown.tsx#L64)

   **两个型号的来历。** OpenAI 的 Responses API 确实提供托管生图工具，官方列出 `gpt-image-2.5-sunburst` 和 `gpt-image-2.5-flare`。v82 把这两个字符串写死在前端选单与后端枚举中，没有查询用户配置或当前提供方可用型号；兼容网关是否支持须另核。图片输入、OCR、托管生图是不同能力。预览把“对话提供方内置生图”和“已配置的独立图像模型”放在显式选择里，两条路径在工具行可看出来源。[官方生图工具](https://developers.openai.com/api/docs/guides/tools-image-generation) · [后端枚举](../../backend/app/model_extras.py#L19) · [前端选单](../../frontend/src/ProviderExtras.tsx#L14)

   **为何“暂无工具”仍能打开生图。** 模型页通过协议和模型 ID 正则判断可用性；点“管理内置工具”却进入当前用户全局设置。生图开关在干净配置下默认关闭；打开一次会被全部匹配模型共用，并没有给每个模型分别授权。预览将可用状态和授权都放回所选模型，样例中的 Astra 已单独开启，另一条连接没有该内置能力。[模型状态与管理](../../frontend/src/ProviderExtras.tsx#L17) · [开关作用域与挂载条件](../../backend/app/model_extras.py#L19)

## 第一版核查的验证边界

使用隔离数据、合成事件及浏览器预览。没有向用户配置的提供方发请求，也未读取用户历史消息、密钥或个人生成图片。网页交互验证覆盖生成中选下一模型、切换强度、独立工具状态、窄浮层、公式、中文标点加粗、图片缩放与下载。在作者审阅预览后再确定正式实现范围，v82 安装包和试用数据库保持原样。
