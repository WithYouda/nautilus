# RikkaHub 哪些工具值得学习室借鉴

**12 月 1 日更新。** 作者已确定纳入下文讨论的十五类学习室工具。本页保留当时的源码比较和优先级建议。最新授权范围、实现和验证见[本轮记录](../progress/2026-12-01-study-room-tools.md)。

对照 RikkaHub 的 Android 提交 `87ab713d9ed7` 和学海无涯提交 `32dfb6f`。比较对象是一次对话里**模型能选择调用的工具**。在 RikkaHub，聊天工具工厂会读取助手选项、模型能力、工作区和 MCP 连接，组装当次工具。工具出现在这个列表中后，还要等模型实际发起调用，界面才有这一步可展示。[上游注册入口][factory] · [学习室普通对话](../../backend/app/harness_conversation.py) · [题目讨论](../../backend/app/harness_discussion.py)

## 最值得借鉴的三项

| 优先级 | 工具 | 学习室里能解决什么 |
| --- | --- | --- |
| 1 | 获取本地时间 | 问「现在几点」「我这里已经到周一了吗」时，返回设备日期、星期、时间和时区。上游的工具无参数，直接读取设备时钟，可以离线使用。学海现有的搜索提示会带 UTC 时间，设备的本地时间和时区仍值得单独提供。普通讲题可跳过。 [上游时间工具][time] · [学海搜索上下文](../../backend/app/search_runtime.py#L159) |
| 2 | 标准图表 | 对于「把五次测量画成散点图」，模型只交数据、图型、轴名和单位，学海负责绘制。上游支持折线、柱状和散点，并检查轴与数据的搭配。这个办法能把普通图表的可读性从模型临场写样式中独立出来。需要拖摆长、观察动画的实验继续使用学海现有的交互作品。 [上游图表][chart] · [学海交互内容](../../frontend/src/InteractiveLearning.tsx) · [作品工具规则](../../backend/app/artifact_tool_policy.py) |
| 3 | 向用户提问 | 例如学习者说「帮我验证这个结论」，缺少实验条件时，可以就地给出「固定摆长」「固定角度」或自行补充，把选择交还同一轮。上游支持文字、单选和多选，也接受自填。学海现有的输入框可以正常追问，单独的工具主要省掉来回打字。 [上游问题结构][ask] |

## 工具范围对照

RikkaHub 的本地工具注册处有 **9 个选项、10 个可调用函数**，其中「日历」同时注册读和建。下表前六行合计这十个函数。搜索、记忆、历史对话、工作区、技能、MCP 和提供方托管工具均另计。[本地工具注册][local] · [完整组装条件][factory]

| 功能 | RikkaHub 给模型的入口 | 学海无涯现状与取舍 |
| --- | --- | --- |
| 时间、向用户提问 | `get_time_info`、`ask_user` | 两者均可作为小而独立的工具补充。现在的学习计时器记录学习时长，解决的是另一个问题。 |
| 图表、计算 | `chart_display`、`eval_javascript` | 学海能生成与修改交互作品，也有学习内容里的代码运行。优先补标准图表，简单图表无需模型制作整页。 [上游执行器][js] · [学海作品制作](../../backend/app/artifact_creation.py) |
| 剪贴板、朗读 | `clipboard_tool`、`text_to_speech` | 上游支持读写剪贴板及请求朗读。学海已有用户主动复制回答的交互，这次未查到学习室把系统剪贴板或朗读注册为通用模型工具。 [剪贴板][clip] · [朗读][tts] |
| 屏幕使用时间 | `get_screen_time` | 上游查询设备应用使用统计；学海的学习记录来自学习活动。暂缓，避免将设备使用时长解释成学习投入。 [上游用量统计][screen] · [学海学习时钟](../../backend/app/study_clock.py) |
| 设备日历 | `calendar_query`、`calendar_create` | 上游能查系统日程并新建事件。学海有自己的计划与日历。如果以后要回答「我今晚还有哪些复习任务」，优先读取用户选择的学习计划，写入系统日历另作决定。 [上游日历][calendar] · [学海日历界面](../../frontend/src/CalendarView.tsx) |
| 手机操作 | `phone_use` | 上游受系统能力、渠道和授权约束。学习室普通讲题、实验和画图均可用专用工具完成，暂缓接入通用手机控制。 [上游手机工具][phone] |
| 查网页、读网页 | `search_web`、`scrape_web` | 学海已有同类工具，可读能力取决于配置的服务。上游外部搜索受助手开关和原生搜索能力约束。保留实际查询词和本次结果，开关本身不会产生搜索记录。 [上游检索][search] · [上游选择条件][factory] · [学海搜索](../../backend/app/search_runtime.py#L46) |
| 引用旧对话 | `recent_chats`、`conversation_search`、`conversation_read` | 上游由助手开启，可列出、搜索、读取该助手的历史对话。学海已有 `harness_recall` 回读本轮保存的工具输出，`search_knowledge_base` / `read_knowledge_note` 读取选定资料。以后若支持「找上次讲过这题的对话」，值得增加按当前身份和所选对话范围的只读入口。 [上游历史][chats] · [学海本轮回读](../../backend/app/harness_window.py) · [资料工具](../../backend/app/knowledge.py#L38) |
| 记忆 | `memory_list`、`memory_read`、`memory_write`、`memory_str_replace`、`memory_append`、`memory_delete` | 上游按助手配置管理记忆。学海已有自己的资料、学习记录和证据来源，通用记忆写删暂不建议作为学习室默认工具。 [上游记忆][memory] |
| 文件与工作区 | `workspace_read_file`、`workspace_write_file`、`workspace_edit_file`、`workspace_shell`、`workspace_shell_output`、`workspace_shell_kill` | 上游需绑定可用工作区。学海已有针对作品的读取、创建、修复、提议、编辑、检查、验证和提交。学习室可直接沿用作品权限范围。 [上游工作区][workspace] · [学海作品工具](../../backend/app/artifact_tool_policy.py) |
| 技能与扩展 | `use_skill` 及已接入服务器提供的 `mcp__…` 工具 | 上游根据启用的技能和实际连接的服务生成清单，数量随配置变化。对本轮三个具体场景无须先引入通用扩展平台。 [上游技能][skills] · [MCP 注册][factory] |
| 提供方托管能力、生图 | 上游模型另有 Search、UrlContext、ImageGeneration 三种托管选项 | 学海源码已有提供方托管生图和应用独立的 `generate_image`。后者由用户选图像模型，未配置的调用也会把失败原因返回给对话模型继续回答；该独立能力是上一轮源码的进展，已交付的 v82 APK 早于该提交。 [上游模型声明][native] · [学海托管配置](../../backend/app/model_extras.py) · [学海独立生图](../../backend/app/harness_image.py#L118) |

## 网页怎么演示

「多步搜索」用本地回放展示查时间和两次检索。时间读自打开预览的设备；查询、结果与回答来自预设场景。缩略图取自网页实际画面，可离线展示，也可点击访问原页。「直接作答」展示已允许联网、此次调用次数为零的情形。以上三项工具建议均待选择。[交互预览](../superpowers/prototypes/study-room-response-review-20261130/index.html) · [单摆讲解](https://www.acs.psu.edu/drussell/Demos/Pendulum/Pendula.html) · [PhET 单摆实验室](https://phet.colorado.edu/sims/html/pendulum-lab/latest/pendulum-lab_all.html) · [myPhysicsLab 单摆实验](https://www.myphysicslab.com/pendulum/pendulum-en.html)

[factory]: https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/data/ai/tools/ChatToolFactory.kt#L52
[local]: https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/data/ai/tools/local/LocalTools.kt#L55
[time]: https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/data/ai/tools/local/TimeInfoTool.kt#L12
[chart]: https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/data/ai/tools/local/ChartDisplayTool.kt#L24
[ask]: https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/data/ai/tools/local/AskUserTool.kt#L10
[js]: https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/data/ai/tools/local/JavascriptTool.kt
[clip]: https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/data/ai/tools/local/ClipboardTool.kt
[tts]: https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/data/ai/tools/local/TextToSpeechTool.kt
[screen]: https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/data/ai/tools/local/ScreenTimeTool.kt
[calendar]: https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/data/ai/tools/local/CalendarTool.kt
[phone]: https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/data/ai/tools/local/PhoneUseTool.kt
[search]: https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/data/ai/tools/SearchTools.kt
[memory]: https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/data/ai/tools/MemoryTools.kt
[chats]: https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/data/ai/tools/ConversationTools.kt
[workspace]: https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/data/ai/tools/WorkspaceTools.kt
[skills]: https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/app/src/main/java/me/rerere/rikkahub/data/ai/tools/SkillsTools.kt
[native]: https://github.com/rikkahub/rikkahub/blob/87ab713d9ed74907b905167a00e1df6c40ed3817/ai/src/main/java/me/rerere/ai/provider/Model.kt#L60
