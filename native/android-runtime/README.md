# Android 本机运行构建入口

此模块复用现行 `backend/app`、共享 React 界面及已经验证的安卓 host；不是另一套业务实现。当前处于 S5 开发中，尚未交付覆盖安装。

- `debug` 使用独立包名 `com.nautilus.homepreview.independentcheck`，供合成数据检查。
- `release` 沿用 `com.nautilus.homepreview`、原签名和 `MainActivity` 启动入口，当前版本号 10；关闭 WebView 调试。原 v9 尚未更新。
- 构建仅复制明确列出的 host 类及 `local_runtime.py`、`android_vault.py`，不包含 `ProbeActivity`、隔离探针、合成模型或预设学习数据。业务依赖与检查包共同读取 `native/python-probe/python-requirements.txt`。
- 本机 HTTP 服务仅监听设备回环地址，授权会话由原生 host 交给 HttpOnly cookie。模型凭据由该应用自身的 AndroidKeyStore 保护；不导入旧服务的 cookie 或模型密钥。

## 当前证据

独立 x86_64 包的全新安装已打开空白业务首页，未配置模型；API 健康、设置保存及结束进程后重开保持通过。系统返回可从展开的学习记录回到首页。在独立模拟器关闭 Wi-Fi/移动数据、确认没有外部默认路由后，结束进程再启动仍返回健康的本机 API，恢复设置并加载完整首页；检查后已恢复网络状态。主 Agent 已查看安卓系统截图，人物、轨道、标题和导航保持；网页调试截图会漏掉独立合成的 canvas 层，不能据此删改画布。

本机退出后保留原生“继续学习”入口：用户点击后，非导出的Service重新签发本机会话，原生容器写HttpOnly Cookie；网页只收到请求标识和成功标记，不取得授权码或Cookie。停留在退出页期间不自动重新授权，不显示电脑授权码/更换服务地址；重新启动应用仍沿用原生启动授权流程。本机host停止或被替换时拒绝签发。2项定向检查、共享界面类型/构建及x86_64检查APK通过；安卓退出后API401，点击重新进入恢复同一身份、4条原合成消息与草稿摘要，脚本读不到Cookie。主Agent已查看入口画面。作者已选择后台继续并显示可停止通知，现已接入下文原生前台服务；这项会话接线本身不代表全部后台生命周期验收。

此前 ARM64 release 构建（包括 Android 发布检查）通过；后续 host/配对接线尚未形成新的正式发布包。签名与 v9 一致、关闭调试、包名/启动入口保持、仅包含 ARM64、检查类和合成 Python 模块排除、同步合同与源文件逐字一致、APK 对齐均已检查。该产物仍未覆盖安装，也未复制到正式下载交付目录。

V3 传输可执行文件已经完成 x86_64/ARM64 交叉编译、ELF 架构和 16KB LOAD 对齐检查。`build-sync.py` 生成可供 APK 安装器提取的 `libnautilus_sync_v3.so`。当前检查产物使用剥离符号后的开发构建，不能据此报告最终包体或手机性能。同步合同随 Python 包打入；检查包实际加载所得哈希与仓库合同相同，桌面仍读取原合同位置。

安卓私有 IPC 已通过独立 x86_64 检查包实跑：原生 host 从系统安装信息定位程序，并与已安装 APK 内原件的 SHA256 核对；程序及所在目录对应用不可写，Python 再次核对哈希。桌面默认所有者规则保持。应用私有短路径为56字节，双向 PID/UID 校验、配置交换、退出码0及临时目录清理通过；默认所有者规则拒绝系统文件、错误哈希拒绝启动亦已实测。未配置对端，未打开业务库，不代表手机双端同步或ARM真机验收。

实际启动清单已接到本机 host：原生容器读取当前本机网页的 local/session storage 名称与字段路径，并读取实际凭据及 Android `device-drafts` 设置。草稿、附件选择、未确认发送、编辑和会话嵌套字段均明确分类为设备本地；网页只上交名称/字段路径，不上交正文。未知键/字段或缺失清单会清除先前的通过状态。独立检查包读到实际2项凭据和2项原生草稿；两组定向安卓检查确认已知状态通过、未知嵌套字段拒绝、临时项移除后恢复通过。12项Python定向检查及Rust合同声明检查通过。

新增受保护的workspace/owner/actor绑定与恢复：先核对历史及设置预览、确认时重查，再把准确绑定写入本机加密凭据库，随后初始化现有V3捕获。中断恢复沿用原actor，缺少身份密钥或绑定拒绝启动；活动标记写入失败后保持数据库访问屏障。原生host仅恢复已明确绑定的数据，新安装不自动纳入历史。独立安卓检查包已把自身4条合成消息纳入，并在结束进程重开后读回相同消息摘要和actor；没有真实历史、附件或手机双端验收。

配对元数据通道已经接入Rust和私有IPC，双ABI编译通过，新ARM产物架构及16KB LOAD对齐通过（未运行）；x86_64安卓两进程实跑确认窗口关闭时拒绝、窗口打开时交换元数据、业务访问仍拒绝、正常退出及清理。通道本身不生成授权。已新增host端双向配对协调器：一次性临时码、同一workspace/owner确认、受保护的双向授权、撤销及离线通知队列；新配对ID隔离旧回执，过期/迟到确认和关闭期间的授权被拒绝。8项配对边界检查与凭据来源/旧回执2项检查通过。安卓固定检查在同一模拟器中新建两份独立合成库，使用实际KeyStore/草稿清单及两个Rust进程，完成单方拒绝、双方确认、自动落地一条回答、双方撤销且保留已收到内容。临时目录/子进程已清理，原检查库内容摘要保持。这不是两台真实设备或用户界面验收。

准入时重新取清单的原生通道已实现：一次性请求标识关联当前WebView回复，重新读取凭据与原生草稿；旧回执、超时或关闭后的回复不能顶替新请求，未开放浏览器提交接口。3项定向检查通过；安卓在不刷新页面的情况下新增已登记/未知设置，分别通过/拒绝，清除临时键后恢复通过。退出时先观察到过渡状态，随后确认服务线程结束；重开后新请求通过且等待数为0，未重复前面的已通过读取检查。

**同步控制已接入本机host，在独立检查包启用。** 默认安装保持未绑定；“我的→设备同步”支持本机名称、已有内容预览/确认、生成或输入配对码、双方确认、重试及解除配对。UI只能批准host保存的review，不能传入workspace/owner映射或传输启动参数；API继续鉴权，控制器只由本机host注入。确认时重查内容digest和实际设置清单；未确认不能交换内容，旧配对不导入。已绑定且已授权的设备在重新打开应用后读取新鲜设置清单，再恢复传输。

## 设备同步与后台生成（2026-10-31）

作者于10-30确认：手机暂存采用动态额度，最多使用一半当前可用空间；生成回答切后台后继续，并显示可停止通知。动态总额度由Android实际磁盘余量计算，现有元数据/分块两池各取一半，新增预留/写入重新核对；额度下降只暂停并保留原件/已接收块，重开不把超出新额度的旧暂存误判损坏。

共享“设备同步”入口沿用双确认、内容版本选择和原清除规则。首次绑定预览只显示本机对话/资料版本/学习设置数量，确认后使用受保护owner/workspace/actor绑定。状态显示“已连接”，不把received当成已同步；已有applied回执继续来自实际投影。`runtimeCheckSuffix`只改变debug应用后缀，可使用 `.syncpeercheck` 与默认 `.independentcheck` 并存；正式包名和签名保持。

普通/老师回答和题目讨论继续使用原后台任务，原生Service按实际活动任务提升为`dataSync`前台服务；通知含停止入口，多项时明确显示“停止全部回答”。停止只作用于通知中的任务标识，保留已经保存的部分回答，不自动重发。通知权限在生成时按系统机制请求；任务结束撤下前台通知，空闲不常驻。Android系统超时时停止当前任务；系统强制终止仍按已有中断恢复，不承诺无限后台运行。规则依据[前台服务类型](https://developer.android.com/develop/background-work/services/fgs/service-types)、[通知权限](https://developer.android.com/develop/ui/compose/notifications/notification-permission)和[前台服务时限](https://developer.android.com/develop/background-work/services/fgs/timeout)。

定向证据：动态额度/原分块36项、真实HTTP控制器双确认/鉴权2项、普通及题目讨论通知取消2项通过；共享类型/构建和两份正式host的x86_64独立包构建通过。同一Android15模拟器的不同UID中，从原“我的”界面预览/配对：单方确认传入0个对话，双方确认后另一端实际落地2对话/6消息，含部分取消回答；接收端没有模型配置。重开保留配对并同步新改名，实际系统确认框解除配对后双方授权撤销而6消息仍在。主Agent查看预览/已连接画面，无横向溢出。退到桌面后合成回答继续完成；点击系统通知的“停止生成”取消另一轮，1673字符部分内容保留，主Agent查看了通知。合成回执/图像在`tmp/nautilus-s5-device-controls/`。

旧检查模块打包曾停在签名线程等待打包锁，已保存线程证据并停止该构建；随后用正式host的第二个debug包名完成双端检查，不继续扩展旧原生探针。已通过的Pyodide/SAF/草稿流程没有重跑。尚未完成同步落地后当前页面的即时刷新、真实Wi-Fi/网络切换/锁屏与系统终止全流程、小米13验收，以及正式覆盖和原数据迁移。两份检查包已解除配对并停止，原v9与真实内容保持。

## 本机 Python 代码运行（2026-10-30）

已按作者确认接入现有手动运行入口：沿用 PythonExecution 的启用/授权、来源、幂等、取消/超时、历史、审计及清除，不再走 Android 原生系统调用监督探针。Pyodide314.0.7及Python3.14.2、NumPy2.4.6、pandas3.0.2、Matplotlib3.10.8随APK离线打包；18个发行文件共29.54MiB，检查APK内文件与已验证manifest匹配。构建前运行 `python3 native/pyodide-probe/download-runtime.py` 准备固定发行文件。

独立静态服务器仅提供明确列出的运行库/脚本，无业务路由。每任务创建无JavaScript原生桥的专用WebView，opaque-origin iframe内的Worker执行用户代码；宿主通过evaluateJavascript投递代码和读取受校验结果，不把业务Cookie/密钥或原生能力交给执行脚本。Worker CSP只允许读取本地静态运行库，结果按主机当前可用内存检查完整UTF8输出、PNG及解码尺寸，超出则拒绝整个结果、不截断。取消直接销毁执行WebView；新任务重新创建解释器及临时目录。JavaScript仍是可访问的语言能力，隔离由外部容器/CSP承担，不依赖Python层过滤。Android关于脚本桥覆盖所有frame的边界见[官方WebView文档](https://developer.android.com/reference/android/webkit/WebView#addJavascriptInterface(java.lang.Object,%20java.lang.String))。

作者接受不再承诺整进程硬内存与64MiB工作区硬配额；新运行快照memory_mb为null，界面隐藏无效内存选项，等待时间保持可调。旧Docker适配与历史保留，当前电脑trial默认仍用Docker；新增BrowserPyodideExecutor用Playwright和宿主Chromium执行同一份资源，需宿主提供Playwright依赖与浏览器，本轮已实跑HTTP任务到历史回写。

本轮工程证据：后端适配/原Docker路径共19项通过，Sync快照同时接收旧整数/新null且继续排除设备额度；共享前端类型/构建通过。独立x86_64 Android host实际断网、无外部默认路由，从原代码窗口完成NumPy/pandas CSV、中文stdin、PNG并目视；检查包重开读回相同输出/图表/启用设置。业务API/外网CSP拒绝、私有数据库不可见、原生桥/IndexedDB拒绝，运行中的循环取消后无结果回写，新任务42且旧临时CSV不存在。专用WebView销毁修改后只增量构建并复验取消/新建，未重跑原科学流程。结果在 `tmp/nautilus-pyodide-integration/`。这不是小米13真机、恶意资源耗尽保证或最终跨平台发布验收；后台继续通知已获确认并接线，真实手机生命周期仍待验收。

## 手机本地 Obsidian 目录

系统目录选择器取得持久读取授权，支持系统本地共享存储目录，保留原来只读 `.md`、显式快照/对话选用及AI知识库检索规则。连接URI仍放在已分类为设备本地的owner-scoped凭据配置；没有新增索引、整库复制或同步设置字段。云端文档提供方不属于这条手机本地Vault路径；Remotely Save仍自行同步其文件。

`SafVaultAccess`只用系统提供方返回的只读句柄访问目录/文件；Python复用原检索和快照服务，并核对实际句柄路径、根目录及子文件身份、读取代次和系统授权。Android提供方句柄与应用路径可能属于不同FUSE挂载视图；当前模拟器实测路径与inode相同、st_dev不同，因此固定并核对两侧设备编号，而不是忽略设备身份。链接、根替换及特殊文件拒绝；路径核对失败不退回直接文件读取。平台实现参考[Android SAF](https://developer.android.com/training/data-storage/shared/documents-files)。

9项不同Python定向检查通过，覆盖共享业务、AI检索、撤权竞争、双挂载、链接与特殊文件；修复后只复验受影响部分。x86_64检查包实跑选择目录、嵌套/大写扩展名/BOM、跳过插件目录、快照/来源核对、取消保留配置、进程重开保留读取授权及快照、撤销系统授权后拒绝读取、界面断开保留快照通过。正式host的x86_64独立检查变体已构建，包内SAF模块/原生桥存在且固定探针仍排除；未覆盖安装原App。测试源文件哈希保持，主Agent已查看手机设置画面；这仍不是小米13实际Vault与厂商系统的验收。未更改真实Vault或原App，也未交付新覆盖包。

## 构建

沿用检查环境的 JDK21、Android SDK37/NDK27.3 和 `NAUTILUS_BUILD_PYTHON`，以及已经构建的 Android 原生 wheels。`runtimeWeb` 指向已经核对的共享前端构建目录。

```sh
# 开发检查：仅安装 independentcheck 包
python3 native/android-runtime/build-sync.py --abi x86_64 --debug
gradle -p native/python-probe -PruntimeAbi=x86_64 -PruntimeWeb=/absolute/shared-web :runtime:assembleDebug

# 正式构建入口；生成文件本身不表示可以覆盖真实安装
python3 native/android-runtime/build-sync.py --abi arm64-v8a
gradle -p native/python-probe -PruntimeAbi=arm64-v8a -PruntimeWeb=/absolute/shared-web :runtime:assembleRelease
```

产物位于本模块 `build/outputs/apk/`。所有构建缓存、临时检查数据及签名私钥均不提交。构建时需可取得 Android lint 工具；网络故障不能通过关闭发布检查来掩盖。

同步落地后的当前页面刷新、自定义搜索脚本、完整手机生命周期，以及真实历史导入范围确认、旧来源草稿保全和小米13验收仍未完成。最终覆盖继续遵守安卓方案 A—E 的结束条件。
