# Android 冷启动加载流程分析与 1 秒目标对齐文档

日期：2026-11-21  
代码基线：`38b0b63`（Android v67，2026-11-19）  
文档性质：**现状代码剖析、用户视角流程梳理、瓶颈证据、目标加载架构与待确认边界**（当前阶段仅做分析与方案对齐，未修改产品代码或数据库结构）。

关联记录：[v67 冷启动实测](../../progress/2026-11-19-android-cold-home.md) · [v65/v66 启动与界面实测](../../progress/2026-11-19-room-settings-startup.md) · [安卓独立运行实施方案](../plans/2026-10-25-nautilus-android-independent-runtime.md) · [开发纠正与经验](../../progress/nautilus-development-lessons.md)

---

## 1. 已确认的产品目标与验收口径（2026-11-19 作者明确）

以下范围由作者在 `学海无涯UI/UX开发9`（2026-11-19）明确确认，取代 v67 仅验收“首页 + 学习记录”的窄口径：

| 维度 | 作者已确认要求 | 明确不作为达标替代 |
| --- | --- | --- |
| **启动场景** | 应用完全退出（系统杀进程或强停，确认旧 PID 已消失）后，从桌面点击图标的**真实进程冷启动** | 后台切回（热/温启动）、系统启动图标出现、单独 Activity 首帧、空壳骨架屏 |
| **时间上限** | **≤ 1 秒**（用户点开应用后，最多过 1 秒点击其他模块时即已加载完成，无需再次等待启动） | “先画首页、等用户点其他模块时再现启动服务”的分段延迟策略 |
| **1 秒时必须就绪的主模块** | 全部 5 个一级模块首屏：**首页、计划、学习室、学习库、我的** | 仅首页可用、其他模块点击后白屏转圈 |
| **1 秒时必须就绪的常用二级操作** | **打开已有对话、进入计划详情、打开库条目、打开设置**（首次点击无启动等待） | 首屏可见但点进二级页才触发长耗时服务启动 |
| **依赖外部服务的操作** | **发消息、查提供方余额**：1 秒时**本地服务已可执行，点击即可发出真实请求**；远端网络返回耗时单列 | 把远端接口超时算作本地启动失败，或本地尚未就绪导致点击被阻塞 |
| **首页静置更新** | 冷开后全程不触屏时，后台校验完成的首页字段（如待确认老师建议、长对话摘要）须**自动更新到当前可见页面** | 等用户点击屏幕或切换界面后数据才出现 |
| **适用设备与系统** | 面向项目支持的全部 Android 用户（当前构建配置 `minSdk = 26` / Android 8.0，`targetSdk = 35` / Android 15），覆盖不同系统版本及未配对/已配对同步状态；**以小米 13 作为真机参考** | 只针对作者单台手机硬编码或只报模拟器成绩 |

---

## 2. 现状全链路：v67 实际在做什么（用户视角 vs 代码执行）

当前 v67 在 Android 上存在**三条截然不同的冷启动路径**，也是用户感觉“首页有时快、静置时部分数据不出来、一点其他地方就突然重新加载”的直接原因。

### 2.1 路径 A：已授权、未配对本机工作区 —— 冷开后用户停在首页不触屏

```mermaid
flowchart TD
    U0["用户视角：点击桌面图标<br/>（约 0.44s 内仍停在桌面，因主题设了 windowIsTranslucent=true）"]
    S0["LocalAppActivity.onCreate<br/>hardwareAccelerated=false，用 OnPreDrawListener 卡住绘制<br/>并行启动 HomeReadModel.read（Java 直读 SQLite）+ 解码 standing.webp"]
    U1["用户视角（约 0.44s–0.55s）：直接看到原生首页<br/>本周学习天数、今日安排可见；<br/>若有待校验老师建议或长对话超预算，对应摘要位留空"]
    S1["NativeLearningHome.presented('home')<br/>1) reportFullyDrawn()<br/>2) prepareWeek() 预建原生学习记录周视图<br/>3) postDelayed(startWhenIdle, ~300ms) 故意延迟启动后台服务"]
    S2["约 +300ms 后：startLocalRuntime()<br/>检查 LegacyBrowserState -> 绑定 LocalRuntimeService"]
    S3["LocalRuntimeService 单线程串行启动（模拟器单次实测 18.56 秒）<br/>assets(3ms) -> python-start(4018ms) -> host-module(639ms)<br/>-> imports(1121ms) -> business-imports(8901ms) -> workspace(28ms)<br/>-> database(921ms) -> app/listen(181ms) -> lifespan(2472ms)<br/>-> platform-services(152ms) -> authorize(22ms)"]
    S4["【关键断点】直到 Python 返回 launch Cookie 之后<br/>才通过 whenRendererReady() 首次触发 WebViewCompat.startUpWebView<br/>（此前 LocalAppActivity.java:245 主动拦截了 WebView 预热）"]
    S5["Chromium 就绪后：在同一非硬件加速 Activity 里创建隐藏 WebView（alpha=0）<br/>加载 /?ui_build=... -> /api/auth/status -> 挂载 SceneHome 拉取完整首页数据"]
    U2["用户视角：隐藏 WebView 虽已拿到完整数据，<br/>但没有任何回调去更新前景的 NativeLearningHome，<br/>静置在首页时留空摘要永远不会自己补出来"]

    U0 --> S0 --> U1 --> S1 --> S2 --> S3 --> S4 --> S5 --> U2
```

**逐步骤代码核对：**
1. **启动与首帧阻断**（`AndroidManifest.xml:9`、`local_home_theme.xml:11–16`、`LocalAppActivity.java:111–174`）：
   - 主 Activity 默认关闭硬件加速（`hardwareAccelerated="false"`），使用透明窗口主题 `LocalHomeLaunch` 让桌面保持可见，并用 `OnPreDrawListener` 阻塞首帧直到 `homeChecked == true`。
   - `readLaunchData()` 在后台线程并行执行 `HomeReadModel.read(this)`（Java 直接只读 `nautilus.sqlite3` 与 `learning.sqlite3`）和解码 `local-home/standing.webp`。
2. **原生首页的数据截断**（`HomeReadModel.java:60–77, 306–353`）：
   - `week`（本周统计）和 `today`（今日待学/完成数与首项标题）直接算出并显示；
   - **继续学习**：最多扫 12 个候选对话、累计最多 256 条消息，超出预算或旧系统 SQLite 缺 JSON1 时直接返回空字符串 `""`；
   - **老师建议**：只要 `learning_coach_candidate` 存在 `status='pending'` 记录，直接返回空字符串 `""`（把权限和有效性校验留给完整 Python 宿主）。
3. **人为 300ms 延迟启动后端**（`NativeLearningHome.java:482–495`）：
   - 原生首帧提交后，先做 `prepareWeek()`，再调用 `postDelayed(startWhenIdle, ViewConfiguration.getDoubleTapTimeout())`（Android 默认 300ms），才开始绑定 `LocalRuntimeService`。
4. **WebView 被挡在 Python 之后，完全串行**（`LocalAppActivity.java:243–246`）：
   - `if (localHome != null && waitingForRenderer == null && homeDestination == null) return;`
   - 只要用户没点其他入口，Chromium 根本不会在后台和 Python 并行初始化；必须等 Python 全部跑完、通过 Messenger 回调 `whenRendererReady()` 后，才开始启动 Chromium。
5. **隐藏 WebView 与原生首页断联**（`LocalAppActivity.java:283–286`）：
   - 即使最后隐藏 WebView 加载了 `SceneHome` 并读回了完整老师建议与恢复摘要，该 WebView 是 `alpha = 0f` 不可见的，且没有任何桥接通知去调用 `localHome.refresh(...)` 或局部更新文案。

---

### 2.2 路径 B：用户点击除「学习记录」外的任意入口（计划 / 学习室 / 学习库 / 我的 / 今日学习 / 继续学习 / 老师）

这是用户体感上**“为什么一点屏幕就突然开始加载各种东西”**的最直接代码根因：

```mermaid
flowchart TD
    T0["用户视角：在首页点击「计划」「学习室」「学习库」「我的」<br/>或点击「今日学习 / 继续学习 / 老师」"]
    T1["NativeLearningHome 回调 openHomeDestination(route)<br/>LocalAppActivity.java:441 判定 !workspaceWindow<br/>调用 startWorkspaceWindow(route) 启动【第二个】硬件加速 LocalAppActivity"]
    T2["用户视角：画面瞬间切到全屏白底加载页<br/>「学海无涯 / 打开本机服务」（showLaunch）"]
    T3["新 Activity 绑定 LocalRuntimeService：<br/>· 若 Python 仍在初始化，必须排队干等十几秒；<br/>· onServiceConnected 时调用 old.finish()，<br/>  【直接销毁】旧 Activity 里已预热/已加载好的隐藏 WebView！"]
    T4["新 Activity 拿到 origin/cookie 后：<br/>重新 new WebView(this) -> 重新 loadUrl('/?ui_build=...')<br/>-> 重新拉 index.js(337KB) + index.css(198KB)"]
    T5["React 启动（App.tsx -> Workspace.tsx）：<br/>1) GET /api/auth/status（完成前一直显示 LoadingScreen）<br/>2) 默认先挂载 SceneHome，发首页 overview/statistics/preferences 请求<br/>3) Java 侧每 120ms 轮询 checkHomeDestination()，发事件切到目标 Tab"]
    T6["切换到目标 Tab 后才发生的两重懒加载：<br/>1) 前端 React.lazy() 此时才下载并解析模块 JS（如 LearningPlans 113KB / AiLearningRoom 97KB + LearningMarkdown 575KB）<br/>2) 组件挂载后 useEffect 才第一次发业务 API 请求<br/>3) FastAPI 的 _EmbeddedRouter 收到非首页路径后，<br/>   按顺序同步 import 前面所有未加载的路由模块（最多连带导入 20–33 组）！"]
    T7["用户视角：经过加载页 -> 空白/正在读取状态 -> 最终出现目标模块数据"]

    T0 --> T1 --> T2 --> T3 --> T4 --> T5 --> T6 --> T7
```

**关键事实**：
- **就算用户在首页静静等了 30 秒，Python 和隐藏 WebView 都早已就绪**，点击「计划 / 学习室 / 学习库 / 我的」依然会因为 `startWorkspaceWindow` 启动新 Activity、销毁旧 WebView、重新建新 WebView 并走完整套 React 初始化和懒加载链路，表现出“点击之后才突然开始加载”。
- **如果在冷开后第 1 秒内就点击**：还会叠加等待 `LocalRuntimeService` 中尚未跑完的十几秒 Python 启动。
- **只有点击原生「学习记录」**（`NativeLearningHome.java:211–230`）不走新 Activity，直接切换本地预建好的 `week` 视图（且切日/月/年/范围时仍靠 Java 直读 SQLite）。

---

### 2.3 路径 C：无法命中原生快路径时的完整回退启动（及首次安装/升级首开）

在以下任一条件成立时，`HomeReadModel.read()`（`HomeReadModel.java:96–131`）直接返回 `null`，`LocalAppActivity` 跳过原生首页，立即展示白底启动页并进入 `startWorkspaceWindow(null)` 全量冷启：

1. **已配对 Sync V3 设备**：`HomeReadModel.java:110–111` 检测到任一库存在 `sync_identity` 表，直接放弃原生快路径（因为同步分区需要 `HostBinding.resume` 与写门控）。
2. **首次安装或覆盖升级后首次打开**：尚无 `sessionHash` 或 `runtime/home-preferences.json`，或 `secrets.enc` 摘要与投影不一致。
3. **存在未完成的首次导入、同步恢复意图或清除回执未结束**：`initial-import-pending.json`、`sync-v3-restore/intent.json` 或非 `complete` 清除回执。
4. **会话已撤销或双库身份不一致**。

**首次安装 / 版本升级首开的额外同步开销**（与日常进程冷开明显不同）：
- `LocalRuntimeService.prepareBundledAssets()`（`LocalRuntimeService.java:206–248`）按 `packageInfo.lastUpdateTime` 判定版本目录不存在时，会在启动 Python **之前**同步复制全部随包资产到 `noBackupFilesDir/bundled-runtime/<timestamp>/`：
  - `pyodide/`：**30 MB**（仅用户手动运行科学计算代码时才用到）
  - `web/`：**12 MB**
  - `harness-core.zip`：**2.1 MB**（逐条解压出全部文件）
  - `search-runtime/`：**864 KB**
- 随后 Chaquopy 在同一次首开中还会解压 `extractPackages("app", "pypdfium2_raw")`（`build.gradle.kts:48`）。
- 日常同版本冷开命中版本目录，此步缩为 **3 ms**。

---

## 3. 五大模块、常用二级操作与外部请求的实际加载依赖全景

下表按作者确认的 1 秒验收范围，逐项列出当前 v67 代码中进入该界面或执行该操作时**实际触发的资源、接口、后端路由导入连锁反应及底层进程依赖**：

| 验收项 | 对应组件 / 代码入口 | 前端分包（v67 实测大小） | 首次进入/执行必发本地接口 | 后端 `http_routes.py` 连锁导入（未热身时） | 额外底层依赖 | 当前有无独立计时 |
| --- | --- | --- | --- | --- | --- | --- |
| **1. 首页首屏** | 原生 `NativeLearningHome`；网页 `SceneHome.tsx` | 原生免 JS；网页需 `index.js`（337 KB）+ `index.css`（198 KB） | 原生直读双 SQLite；网页发 `auth/status`、`preferences`、`home/overview`、`home/statistics`、`coach`、`balance-tick` | 均在 `HOME_REQUESTS` 白名单内，按精确归属仅加载对应 6 组路由 | 网页路径需完整 Python + WebView | 原生首帧有（0.436s 模拟器）；网页首页在 v66 有（14.379s 模拟器）；**静置回填无** |
| **1b. 首页 → 学习记录** | 原生 `NativeLearningHome` / 网页 `HomeStatistics` | 原生免 JS（首帧后预建周视图） | 原生直读 `study_clock_*` | 无需 Python | 无 | 有（v67 模拟器 1.143s 含点击） |
| **2. 计划首屏 + 计划详情** | `LearningPlans.tsx` + `LearningPlanOrganization.tsx` + `ModelControl.tsx` + `BackgroundCoach` | `LearningPlans`（113 KB）+ `BackgroundCoach`（35 KB），懒加载 | `GET /api/learning/state`；详情内同时挂载 `ScopedModelControl`（`/api/model-config/...`）、`BackgroundCoach`（`/api/learning/coach`）、`LearningPlanOrganization`（`/api/learning/plans/{id}/organization`） | `/api/learning/state` 不在白名单 → 顺次导入第 1–8 组；`plan_organization` 导入至第 13 组；`model_control` 导入至 **第 22 组** | 需完整 Python + 新建硬件加速 WebView | **无** |
| **3. 学习室首屏** | `ConversationHub.tsx` | 懒加载 chunk | `GET /api/learning/home/conversations` | 不在 `HOME_REQUESTS` 白名单 → 顺次导入第 1–9 组 | 需完整 Python + 新建 WebView | **无** |
| **3b. 打开已有对话** | `Workspace.resume()` → `AiLearningRoom.tsx` | `AiLearningRoom`（97 KB）+ `LearningMarkdown`（**575 KB** + KaTeX 字体） | 串行先调 `GET /api/learning/home/resume/{id}`（任务对话再加 3 次返回/房间请求），挂载后再并发调 `context-preview`、`listAiConversations`、`listCoachConversations`、`listAiProviders`、`getAiConversation`、`model-config`、`conversation-state` | `/api/ai/...` 触发第 1–20 组；`conversation_state` 至 21 组；`model_control` 至 **第 22 组** | 需完整 Python + 新建 WebView | **无** |
| **3c. 发消息（至发出真实请求）** | `AiLearningRoom.tsx:1077` → `ai_runtime.py` → `harness_stream.py` → `harness_process.py` | 已在学习室加载 | `POST /api/ai/conversations/{id}/messages` + `GET /api/ai/runs/{id}/stream`（SSE） | 路由已加载；运行期导入 `harness_conversation` 等 | 1) `ProtectedCredentials` 调 AndroidKeyStore 解密 API Key；2) **`harness_process.py:28` 首次发消息时按需拉起 `libharness_runner.so`（Node.js + `bridge.mjs`）子进程** | **无** |
| **4. 学习库首屏 + 打开库条目** | `LearningLibrary.tsx` + `LearningRecords.tsx` | `LearningRecords`（**258 KB** + 30 KB CSS）+ 资料正文用 `LearningMarkdown`（**575 KB**） | 默认「成果与记录」发 `GET /api/learning/records`，点条目发 `GET /api/learning/records/{id}`；切「资料」发 `GET /api/materials/library` | `/api/learning/records` 导入第 1–8 组；`/api/materials/library` 触发顺次导入 **第 1–25 组** | 需完整 Python + 新建 WebView | **无** |
| **5. 我的首屏 + 打开设置** | `Workspace.tsx` + `Settings.tsx`（18 项分组目录） | `Settings`（84 KB，懒加载，但顶层静态引入全部子设置组件） | 「我的」依赖已取得的 `identity`；进设置子页按页发 `GET /api/preferences`、`listAiProviders`、`getGenerativeSettings`、`getDeviceSync` 等 | 视所点子页不同，可连带导入至 **第 29–33 组**（如 `preferences` 29、`personas` 32、`python_execution` 33） | 需完整 Python + 新建 WebView | **无** |
| **5b. 查提供方余额（至发出真实请求）** | `Settings` → `AiProviderDialog` → `ProviderEditor` → `ProviderBalance.tsx` | `AiProviderDialog`（79 KB）+ `jsQR`（128 KB） | `GET /api/ai/providers`、`GET .../balance-settings`、`GET .../balance-last`；点击刷新发 `POST /api/ai/providers/{id}/balance` | `provider_status` 触发导入 **第 1–19 组** | `ProtectedCredentials` 调 AndroidKeyStore 解密 API Key；经 Python `httpx` 发起真实 HTTPS 请求 | **无** |

> **注意**：上表清晰暴露了一个事实——即便只看“用户点击模块后的动作”，当前代码在 **Activity 窗口、WebView 实例、前端 JS 分包、组件数据拉取、后端路由导入、Node.js Harness 子进程** 六个层级全部存在“点到才开始加载”的串行断点。

---

## 4. 耗时证据与代码级瓶颈定位

### 4.1 已有实测数据（明确标出环境与统计边界）

> **环境边界说明**：下列全部数值均取自 **Windows x86_64 宿主机上的小米 13 模拟器转译运行 ARM64 release 包**。ARM64 二进制转译会放大 CPU 密集型耗时（尤其 CPython 解释器启动和字节码导入），**不能等同于小米 13 真机或中低端 Android 真机的实际秒数**，但能真实反映各阶段的串行关系与耗时占比。

#### （1）v67 保留的无触摸冷启动单次分段日志（模拟器 PID 1556，2026-11-19，已安装非首次启动）

| 序号 | 阶段标签（`NautilusHome` / `NautilusRuntime`） | 日志时间戳（UTC） | 分段耗时 | 说明与代码位置 |
| --- | --- | --- | ---: | --- |
| 1 | `home committed`（原生首页首帧提交） | `15:15:48.762` | —（同包 5 次中位 **436 ms**） | `NativeLearningHome.java:484`，软件 2D 绘制 |
| 2 | 原生首帧后等待启动后端 | `48.762` → `49.080` | **~318 ms** | `NativeLearningHome.java:493` 人为 `postDelayed(DoubleTapTimeout)` |
| 3 | `startup assets` | `15:15:49.083` | **3 ms** | `LocalRuntimeService.java:56`（同版本命中缓存目录） |
| 4 | `startup python-start` | `15:15:53.100` | **4,018 ms** | `LocalRuntimeService.java:60`：`Python.start(new AndroidPlatform(this))` |
| 5 | `startup host-module` | `15:15:53.740` | **639 ms** | `LocalRuntimeService.java:64`：加载 `local_runtime.py` |
| 6 | `startup imports` | `15:15:54.956` | **1,121 ms** | `local_runtime.py:246`：`import uvicorn` |
| 7 | `startup business-imports` | `15:16:03.860` | **8,901 ms** | `local_runtime.py:248–254`：`from app.main import create_app` |
| 8 | `startup workspace` | `15:16:03.884` | **28 ms** | `local_runtime.py:256–264`：导入状态检查与工作区定位 |
| 9 | `startup database` | `15:16:04.806` | **921 ms** | `local_runtime.py:266–269`：双库打开/关闭 + 全库完整性/外键检查 |
| 10 | `startup application` | `15:16:04.956` | **151 ms** | `local_runtime.py:274–296`：组装执行器与 Harness 句柄 |
| 11 | `startup create-app` | `15:16:04.977` | **20 ms** | `local_runtime.py:297–311`：创建 FastAPI 实例（延迟 34 组路由） |
| 12 | `startup listen` | `15:16:04.986` | **10 ms** | `local_runtime.py:313–324`：绑定回环端口并初始化 Uvicorn |
| 13 | `startup lifespan` | `15:16:07.458` | **2,472 ms** | `backend/app/main.py:87–330`：重开双库、实例化 ~40 个服务、跑 12 项恢复 |
| 14 | `startup platform-services` | `15:16:07.609` | **152 ms** | `local_runtime.py:332–363`：同步/导入控制器、倒计时、写入首页偏好投影 |
| 15 | `startup authorize` | `15:16:07.638` | **22 ms** | `local_runtime.py:80–82`：签发本机 Cookie |
| — | **`LocalRuntimeService` 内部合计** | `49.080` → `07.638` | **18,559 ms** | 注：日志中的 `host-start-total 13899ms` 仅计 `host.callAttr("start")`（第 6–15 项），**不含**前面的 `python-start`（4,018ms）与 `host-module`（639ms） |
| 16 | WebView 启动 + 页面加载 + API + 懒加载模块 | `15:16:07.638` 之后 | **未计入上表** | v67 静置时直到 `15:16:07.638` 之后才首次启动 Chromium WebView |

#### （2）横向对照（同模拟器历史样本）
- **v66 完整启动（3 次强停中位数）**：Activity 首帧 **0.886 s** → 开始 Web 导航 **12.491 s** → 网页首页四个模块及统计可见 **14.379 s**（其中 `python-start` 2.02–3.16 s，`business-imports` 4.23–5.47 s）。
- **v67 原生快路径（5 次后台杀进程 / 3 次强停中位数）**：原生首页真实数据帧 **0.436 s / 0.455 s** → 窗口可接收输入 **0.552 s / 0.565 s** → 实际点击并看到正确学习记录 **1.143 s / 1.141 s**（此时完整 Python 服务仍在后台跑，尚未就绪）。

#### （3）`business-imports` 内部结构参考（WSL 桌面 Python `-X importtime` 静态/比例参考，非 Android 耗时）
在 WSL x86_64 桌面环境执行 `import uvicorn; import app.main`，**共同步导入 693 个 Python 模块（含 112 个 `app.*` 模块）**，按顶层包累计耗时占比排序靠前的组件为：`fastapi`（20.9%）、`app.*` 业务代码（10.7%）、`pydantic` + `pydantic_core`（8.3%）、`cryptography` + `_cffi_backend`（6.0%）、`anyio` + `asyncio`（6.1%）、`httpx`（2.4%）、`starlette`（2.0%）、`uvicorn`（1.9%）。这一结构直接对应 Android 上 `imports` + `business-imports` 合计超过 **10 秒**的根源。

---

### 4.2 七大代码瓶颈逐一剖析

#### 瓶颈 1：Chaquopy CPython 解释器冷启动本身极重（模拟器 2.0–4.0 秒）
- **位置**：`LocalRuntimeService.java:60`（`Python.start(new AndroidPlatform(this))`）与 `native/android-runtime/build.gradle.kts:45–55`。
- **原因**：冷启动必须加载 `libpython3.13.so`、初始化 CPython VM、挂载 Chaquopy 压缩包导入器并校验 `extractPackages("app", "pypdfium2_raw")`。在还没有执行任何一行学海无涯代码之前，它就占掉了整个预算的数倍。

#### 瓶颈 2：`backend/app/main.py` 顶层全量导入 49 个业务模块（模拟器 4.2–8.9 秒，最大单点）
- **位置**：`backend/app/main.py:9–61`。
- **原因**：尽管 v65 加入了 `defer_http_routes=True` 延迟注册 34 组 FastAPI router，但 `main.py` 顶部依然同步 `import` 了几乎全部后台能力（`PythonExecution`、`AiRunManager`、`OutcomeGraph`、`LearningPaths`、`Commitments`、`BackgroundCoach`、`MaterialOCR`、`ObsidianService`、`BranchComparisons`、`PersonaService`、`GenerativeUIService` 等），传递拉起 **112 个 `app.*` 模块、总计 693 个模块**。延迟路由只省掉了 router 壳，核心业务树仍在冷启动时一次性全部编译/加载。

#### 瓶颈 3：每次冷启动执行全库 `PRAGMA integrity_check` 与 `foreign_key_check` 且重复开关双库（模拟器 921 ms，且随数据增长恶化）
- **位置**：`local_runtime.py:266–269`、`backend/app/learning_production.py:71–107, 638–658`、`backend/app/main.py:122–128`。
- **原因**：
  1. `local_runtime.py` 先打开 `nautilus.sqlite3` 校验迁移后立刻 `.close()`，紧接着在 `service_lifespan` 里再打开校验一遍；
  2. `upgrade_learning_database()` 每次冷启动都调用 `inspect_learning_database()`，对 117 张表、1,052 列的 `learning.sqlite3` 执行**全库 B 树扫描（`PRAGMA integrity_check`）和全表外键扫描（`PRAGMA foreign_key_check`）**，即使版本完全未变、上次正常退出也每次全扫，随后关闭再由 `service_lifespan` 重新打开。用户长期使用后数据量增长，这一项耗时会线性上升。

#### 瓶颈 4：`service_lifespan` 同步实例化约 40 个服务并串行跑 12 项异常恢复扫描（模拟器 2,472 ms）
- **位置**：`backend/app/main.py:121–330`。
- **原因**：在 FastAPI `lifespan` 执行到 `yield` 之前，Uvicorn 不会将 `server.started` 置为 `True`，整个本地 HTTP 服务完全不可访问。当前把以下 12 项异常恢复/清理扫描全部塞在 `yield` 之前同步执行：
  - `ocr_service.recover()`、`discussion_service.recover()`、`CompletionService.recover()`、`PracticeService.recover()`、`recover_interrupted_title_runs()`、`coach_purge.recover()`、`graph_service.recover()`、`commitments_service.recover()`、`coach_service.recover()`、`await python_execution.recover()`、`recover_device_runs()`、`reconcile_discussion_outputs()`；
  - 外加 `assert_restore_ready()`、实例化约 40 个服务对象、写 `runtime/access-token` 文件与 `chmod`、启动监控协程。绝大多数冷启动前并没有中断任务或未完成清除，却每次都为全部 12 项支付同步启动等待。

#### 瓶颈 5：Android 宿主层存在四重人为延迟与“毁掉重来”（直接造成用户体感“点了才加载”）
- **位置**：`NativeLearningHome.java:493`、`LocalAppActivity.java:243–246, 431–463`。
- **原因**：
  1. 原生首帧后故意 `postDelayed(..., 300ms)` 才启动后台服务；
  2. `maybeStartRenderer()` 阻止 Chromium 与 Python 并行启动，强制等 Python 完成后才开始初始化 WebView；
  3. 点击任何非「学习记录」入口都通过 `startWorkspaceWindow` 启动新 Activity、盖白底加载屏、销毁前一个 Activity 已建好的隐藏 WebView，再重新创建 WebView 和重跑整页 React；
  4. 目的地交接靠每 120ms 轮询 `evaluateJavascript`，且新页面先加载并渲染默认 `SceneHome` 再跳转目标 Tab。

#### 瓶颈 6：后端路由“连坐式”同步导入 + 前端无预取且切页销毁重建
- **位置**：`backend/app/http_routes.py:59–65`、`frontend/src/Workspace.tsx:33–53, 159–168`。
- **原因**：
  1. `http_routes.py` 的 `_EmbeddedRouter.matches()` 只为 13 条首页精确路径建立了路由归属表；任何其他模块的首次请求都会从第 1 组到目标组把沿途所有未加载路由文件全部同步导入（如进「资料」连坐导入前 25 组，开「对话」连坐导入前 20 组）；
  2. 前端全部功能模块挂在 `React.lazy()` 下，没有启动后空闲预取，且每次切页递增 `pageKey`（`key={pageKey}`），导致离开再返回时反复销毁并重新发请求。

#### 瓶颈 7：两套首页UI脱节 + 已配对同步设备被排除在快路径之外
- **位置**：`HomeReadModel.java:71–75, 110–111`、`LocalAppActivity.java:283–286`。
- **原因**：
  1. 原生首页与隐藏 WebView 是两套独立渲染树，后台拿到的待确认老师建议和长对话摘要没有回填到原生首页；
  2. 一旦用户启用 Sync V3 多设备同步（`sync_identity` 表存在），原生快路径直接返回 `null` 退回全量启动。

---

### 4.3 当前尚未测量、必须补齐的关键数据

在敲定最终改造深度前，以下真实数据**目前为空白，不能用模拟器数字推算或替代**：

1. **小米 13 真机**上的完整分段耗时（进程冷拉起、`WebViewCompat.startUpWebView` 独立耗时、`Python.start`、`business-imports`、`database`、`lifespan`、React 首屏渲染）。
2. **至少一台非旗舰 / 较旧 Android 版本环境**的代表性耗时（回应“面向全体 Android 用户”的目标）。
3. **首次安装 / 覆盖升级首开** vs **日常进程冷开** 的独立耗时拆解。
4. **已配对 Sync V3 设备**开启 `HostBinding.resume` + `CaptureRuntime` 时的额外启动耗时。
5. **五个模块各自首屏 + 四类常用二级操作 + 查提供方余额** 的首次点击耗时。
6. **发消息时首次拉起 `libharness_runner.so`（Node.js 子进程）** 的真实耗时。

---

## 5. 诚实的工程判断与优化路线对比（参考成熟 App 思路）

### 5.1 为什么“全量 Python 服务 1 秒冷开”很难靠小修小补做到？

对照行业里能做到 1 秒以内冷开并随时切换任意模块的成熟 Android App（如原生效率应用、RikkaHub、聊天类客户端、或头部混合应用），它们普遍遵守四条原则：
1. **冷启动主链只运行编译型代码（ART AOT / Kotlin / Rust）+ 直接访问本地 SQLite（WAL）**，不在主冷启动路径上等脚本解释器（CPython）和完整 Web 服务器框架（Uvicorn + FastAPI + Pydantic）启动；
2. **启动分层（核心交互层 vs 后台重型能力层）**：首屏和常用读写 1 秒内全部立即可用；重型/低频能力（PDF/OCR、科学计算沙箱、后台复盘、跨设备同步传输、全库巡检）异步就绪，绝不挡住主入口；
3. **单窗口、单容器常驻，零销毁切换**：即便采用 WebView 复用 React 界面，也是单硬件加速 Activity 复用同一个预热 WebView（配合本地资源拦截与内存快照），不在点击 Tab 时另起 Activity 销毁重建；
4. **干净退出标记替代每次全库巡检**：正常退出写标记，下次冷开直接跳过全库 `PRAGMA integrity_check` / `foreign_key_check` 和无异常时的 12 项 `recover()` 全表扫描；仅在检测到崩溃、升级或导入恢复时运行。

而在本仓库当前架构里，Android 端把 **约 7.95 万行 Python（274 个文件）+ Chaquopy CPython 3.13 + FastAPI/Uvicorn + Chromium WebView + Node.js Harness** 全部放在本地冷启动路径上。如果五个模块和常用二级操作**必须等 CPython + FastAPI 启动完成**才能响应，那么仅解释器冷启动 + 框架导入 + WebView 初始化叠加起来，就极难在不同档次的 Android 手机上稳定做到 ≤ 1 秒。

### 5.2 目标加载流程（用户视角与系统视角）

理想状态下，无论最终采用哪条底层实现路线，**用户视角的 1 秒冷启动流程应当统一如下**：

1. **0 ms（点击图标）**：单窗口直接进入应用主容器（不再拆成“软渲染假首页 Activity + 硬渲染工作区 Activity”两套窗口）。
2. **≤ 400–600 ms（首屏数据就绪）**：首页四个区块（学习记录、今日学习、继续学习、老师）全部呈现真实本地数据；若某项需后台复核（如同步后增量变化），先展示上次有效数据并在复核完成后**原地自动更新**，用户无需触屏。
3. **≤ 1,000 ms（全部主模块 + 常用二级 + 发消息/查余额本地可执行）**：
   - 点击底部「计划」「学习室」「学习库」「我的」均**无白屏、无启动加载页、无 Activity 重建**，直接切到目标页面并展示真实数据；
   - 点击「计划详情」「打开已有对话」「打开库条目」「打开设置」立即响应，无后端路由连坐卡顿；
   - 点击「发送消息」或「刷新提供方余额」时，本地凭据读取与请求组装已就绪，立即向远端发出真实 HTTPS 请求（界面立即进入发送中/刷新中状态，远端网络耗时单列）。
4. **1 秒之后（后台低优先级静默完成，不打断前台）**：按需或异步完成重型能力就绪（Pyodide 科学计算、OCR、Obsidian 扫描、交互作品检查器、后台教练定时复盘、Sync V3 跨设备网络同步握手，以及非紧急的历史维护任务）。

### 5.3 三条可行技术路线对比

| 路线 | 核心思路 | 能解决哪些问题 | 1 秒目标达成判断（诚实评估） | 代价与风险 | 与既有产品决定关系 |
| --- | --- | --- | --- | --- | --- |
| **路线 A：保留全 Python 架构，彻底清除串行与冗余** | 1) 合并为单 Activity，取消毁 WebView 重建；<br/>2) `Application`/`onCreate` 并行启动 Python、Chromium WebView 与本地预读；<br/>3) 拆掉 `main.py` 顶层 49 个同步导入，冷启仅载入核心子集；<br/>4) 干净退出标记跳过每次全库 `integrity_check` 与 12 项空跑 `recover()`；<br/>5) 改 `http_routes.py` 为按前缀精确派发，消灭连坐导入；<br/>6) 前端预取五模块 chunk 并取消切页销毁；<br/>7) Pyodide 30MB 改为首次运行 Python 代码时按需释放。 | 彻底消灭双窗口重建、连坐导入、每次全库扫描和静置不回填；显著压缩全链路冷开时间，且**完全复用现有 7.95 万行 Python 业务与所有安全/同步契约**。 | **有明显硬天花板**：在小米 13 等旗舰真机上可能从十余秒压到约 **1.5–3 秒量级**（需真机实测确认），但因仍须跨过 `Python.start()` + `uvicorn/fastapi` + `WebView` 三道同步门槛，**难以承诺在全部 Android 机型稳定 ≤ 1 秒**。 | 改动可控、无双套业务逻辑维护负担；风险是做完后可能仍达不到严格的“全机型 ≤ 1 秒”。 | 完全符合 2026-10-29“复用 Python + 共用 React”路线 |
| **路线 B（推荐评估）：单 WebView 共用 React + 原生/Rust 轻量同契约冷启层，Python 退居后台** | 1) 单硬件加速 Activity 立刻加载唯一常驻 WebView（复用现有 React 界面，**消灭两套首页 UI**）；<br/>2) 在 Android 原生层（Kotlin/Java 或复用现有 Rust 库）提供毫秒级就绪的**轻量同契约本地层**（拦截 `/api/...` 或本机轻端口），直接只读/受控访问双 SQLite 与 AndroidKeyStore，覆盖：**五模块首屏、常用二级浏览、发消息直连流式与查余额直连**；<br/>3) 同步对 Python 执行路线 A 的瘦身与并行，在后台异步启动完毕后，无缝接管复杂工具链（教学状态机复杂分支、作品检查、Pyodide、OCR、Obsidian、后台教练等）。 | **彻底把 1 秒闭环与 CPython 冷启动解耦**；同时保留同一套 React UI（不再出现原生首页与网页首页视觉/数据脱节），也不必重写 8 万行 Python 里的长尾复杂能力。 | **最有希望在旗舰及主流 Android 机逼近或达到 ≤ 1 秒**；但仍受 **Chromium WebView 自身冷初始化耗时**（及 React 首包解析）约束，低端/旧 Android 机型需实测验证。 | 需维护“核心高频接口（五模块读 + 二级读 + 发送/余额）”与 Python 的契约一致性，以及已配对 Sync V3 设备下的统一写门控/锁协作（不能绕过同步捕获与清除屏障）。 | 保持“共用 React UI”，将 10-29 路线微调为“原生/Rust 承接冷启高频内核 + Python 承接完整业务” |
| **路线 C：Android 高频界面与核心业务全面原生化（Kotlin/Compose + Rust）** | 参考 RikkaHub 等原生应用，用 Kotlin/Compose 重做五模块及常用二级界面，核心存储/网络/同步全部落在原生 + Rust，彻底把 Chaquopy 和 WebView 移出主冷启动路径。 | 彻底消除 CPython 与 WebView 两座大山，可充分使用 Android Baseline Profiles / AOT，跨机型（含中低端机）冷开最稳、功耗内存最优。 | **最稳妥达成全机型 ≤ 1 秒（典型 0.3–0.6 秒）**。 | **研发与维护成本极高**：需要重写大量前端界面与核心业务，且后续每个功能都要在 Web/桌面与 Android 原生维护两套实现。 | **直接改变** 2026-10-29 已确认的“复用 Python + 共用 React”技术主线，需作者正式重新拍板 |

### 5.4 技术建议（推荐推进顺序）

**建议先不盲目进入大改，而是分两步走：**
1. **第一步（轻量真机摸底，1 次短循环）**：在不改变业务架构的前提下，给现有关键节点补齐独立打点（含 `WebViewCompat.startUpWebView` 独立耗时、`Python.start`、`business-imports`、`database`、`lifespan`、五模块首屏、二级操作、`libharness_runner.so` 首次拉起），在**小米 13 真机**上跑一次真实分段测量。
2. **第二步（按真机真实数字选路线）**：
   - 如果小米 13 真机上 `Python.start` + 最小内核导入能压进几百毫秒，优先走 **路线 A**（维护成本最低，风险最小）；
   - 如果真机上仅 `Python.start` + WebView 就已超过或接近 1 秒（工程上概率很高），则路线 A 作为基础清理的同时，**必须进入路线 B（甚至评估路线 C）**，不能继续在 Python 启动里原地内卷。

---

## 6. 新版 1 秒冷启动验收矩阵（拟定，待边界确认后冻结）

后续每次冷启动改动均按以下矩阵实测并如实报告，**不得用其中某一行达标代替整体达标**：

| 编号 | 验收场景 | 计时起点 | 计时终点 | 1 秒达标要求 | 单列项（不混算、但须报告） |
| --- | --- | --- | --- | --- | --- |
| **M0** | 进程冷开 → 首页静置不触屏 | 确认旧 PID 消失，真实点击桌面图标 | 首页四模块真实数据全部显示；且待校验摘要/建议自动补齐到当前画面 | 首屏真实数据 ≤ 1.0s；静置回填自动完成（零触摸） | 首次安装/升级首开单列 |
| **M1** | 冷开后切换「计划」及进入计划详情 | 同上（或冷开满 1.0s 后点击「计划」→ 选计划） | 计划列表、目标状态、任务与计划详情真实可见 | 冷开 ≤ 1.0s 时已就绪，点击无启动等待 | — |
| **M2** | 冷开后切换「学习室」并打开已有对话 | 同上（点击「学习室」→ 点开最近一条非空对话） | 对话列表可见，点开后历史消息与输入框可操作 | 冷开 ≤ 1.0s 时已就绪，点击无启动等待 | — |
| **M3** | 冷开后在学习室发消息 | 同上（点发送真实文本） | 本地完成消息落盘与凭据读取，真正向提供方发出 HTTPS 请求 | 冷开 ≤ 1.0s 时本地可执行，点击立即可发 | **远端首字/完整回复耗时单列** |
| **M4** | 冷开后切换「学习库」并打开库条目 | 同上（切「学习库」→ 打开学习记录与资料条目） | 记录列表、条目详情及资料正文真实可见 | 冷开 ≤ 1.0s 时已就绪，点击无启动等待 | — |
| **M5** | 冷开后切换「我的」并打开设置 | 同上（切「我的」→ 打开设置目录及代表性子页） | 身份、设置目录及子页真实配置可见且逐层返回正常 | 冷开 ≤ 1.0s 时已就绪，点击无启动等待 | — |
| **M6** | 冷开后查提供方余额 | 同上（进提供方配置 → 点刷新余额） | 展示上次缓存金额，点击刷新立即向提供方发出真实请求 | 冷开 ≤ 1.0s 时本地可执行，点击立即可发 | **远端余额返回耗时单列** |
| **M7** | 已配对 Sync V3 设备冷开 | 启用同步绑定的工作区，杀进程重开 | M0–M6 同样成立，不破坏同步捕获与清除屏障 | 按作者确认的同步冷启口径验收 | 后台同步握手与增量拉取耗时单列 |
| **M8** | 失败恢复与安全边界 | 撤销会话 / 待导入 / 损坏或未完成清除场景 | 正确阻止未授权读取并给出简短可操作提示，不静默丢数据 | 正确降级，不崩溃 | — |

---

## 7. 待作者确认的 5 个关键边界（请拍板后再动代码）

为确保双方完全对齐、不再由 Agent 自行猜测，以下 5 个问题需要你明确决定：

1. **架构路线与下一步动作**
   - **选项 1（推荐）**：先做一次**小米 13 真机全链路分段打点**拿到真实数字，再在路线 A（纯 Python 彻底去阻塞）和路线 B（单 WebView 共用 React + 原生/Rust 轻量同契约冷启层）之间拍板；
   - **选项 2**：直接按**路线 B** 设计“单 WebView + 原生/Rust 轻量冷启层”方案（彻底让 1 秒核心链路脱离 Python 冷启动，保留 React 与后台 Python）；
   - **选项 3**：直接按**路线 A** 在现有 Python + WebView 架构里先清理全部串行与冗余（接受可能因 CPython 底板而无法全机型压进 1 秒）；
   - **选项 4**：转向**路线 C**，重新规划 Android 核心界面与业务原生化（Kotlin/Compose + Rust）。

2. **首次安装 / 覆盖升级首开 vs 日常冷开**
   - **选项 1（推荐）**：**日常使用中的进程冷开**严格执行 ≤ 1 秒；**首次安装或覆盖升级后的第一次打开**单列（同时把 30MB Pyodide 等非首屏大资产改为首次用时解压，尽量压短首开）；
   - **选项 2**：首次安装/升级首开也纳入 1 秒目标。

3. **重型/低频能力在 1 秒时的就绪边界**
   - 五大模块首屏、常用二级操作、发消息、查余额均已确定在 1 秒内就绪；对于 **Pyodide 科学计算沙箱、图片 OCR、Obsidian 知识库扫描、交互作品检查器、后台教练自动复盘** 这类重型/低频能力：
   - **选项 1（推荐）**：允许在 1 秒之后于后台异步就绪，绝不阻塞主流程；用户在前几秒恰好点到且尚未就绪时给出简短明确的等待状态；
   - **选项 2**：要求这些重型能力也必须在冷开 1 秒内全部初始化完毕。

4. **“发消息”在 1 秒时的能力边界**
   - **选项 1（推荐）**：1 秒时**普通对话流式请求**立即可发；若本轮需要拉起 **Node.js `libharness_runner.so`（联网工具/交互作品循环）**，允许后台并行预热或在首次触发工具/作品时拉起；
   - **选项 2**：要求 `libharness_runner.so` 也必须在冷开 1 秒内启动就绪。

5. **已配对多设备同步（Sync V3）时的冷启动口径**
   - **选项 1（推荐）**：1 秒内本地数据可读、界面与本地操作完全可用（与未配对设备一致），跨设备同步连接在后台异步建立，收到远端增量后自动刷新当前页面；
   - **选项 2**：必须等与对端设备的同步握手/拉取完成后才算冷启动就绪。
