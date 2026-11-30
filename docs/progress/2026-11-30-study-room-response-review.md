# 学习室回答过程、搜索与生图核查

核查对象是 v82（`d7f28da`）。[可操作的网页预览](../superpowers/prototypes/study-room-response-review-20261130/index.html)使用本地示例事件，可以回放生图、按需搜索和交互图。桌面从左侧切换情境，手机从对话左上角打开演示菜单。本轮仅提交预览和核查记录。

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

## 本轮验证边界

使用隔离数据、合成事件及浏览器预览。没有向用户配置的提供方发请求，也未读取用户历史消息、密钥或个人生成图片。网页交互验证覆盖生成中选下一模型、切换强度、独立工具状态、窄浮层、公式、中文标点加粗、图片缩放与下载。在作者审阅预览后再确定正式实现范围，v82 安装包和试用数据库保持原样。
