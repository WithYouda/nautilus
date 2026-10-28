# Android 本机运行构建入口

此模块复用现行 `backend/app`、共享 React 界面及已经验证的安卓 host；不是另一套业务实现。当前处于 S5 开发中，尚未交付覆盖安装。

- `debug` 使用独立包名 `com.nautilus.homepreview.independentcheck`，供合成数据检查。
- `release` 沿用 `com.nautilus.homepreview`、原签名和 `MainActivity` 启动入口，当前版本号 10；关闭 WebView 调试。原 v9 尚未更新。
- 构建仅复制五个 host 类及 `local_runtime.py`，不包含 `ProbeActivity`、隔离探针、合成模型或预设学习数据。业务依赖与检查包共同读取 `native/python-probe/python-requirements.txt`。
- 本机 HTTP 服务仅监听设备回环地址，授权会话由原生 host 交给 HttpOnly cookie。模型凭据由该应用自身的 AndroidKeyStore 保护；不导入旧服务的 cookie 或模型密钥。

## 当前证据

独立 x86_64 包的全新安装已打开空白业务首页，未配置模型；API 健康、设置保存及结束进程后重开保持通过。系统返回可从展开的学习记录回到首页。在独立模拟器关闭 Wi-Fi/移动数据、确认没有外部默认路由后，结束进程再启动仍返回健康的本机 API，恢复设置并加载完整首页；检查后已恢复网络状态。主 Agent 已查看安卓系统截图，人物、轨道、标题和导航保持；网页调试截图会漏掉独立合成的 canvas 层，不能据此删改画布。

此前 ARM64 release 构建（包括 Android 发布检查）通过；后续 host/配对接线尚未形成新的正式发布包。签名与 v9 一致、关闭调试、包名/启动入口保持、仅包含 ARM64、检查类和合成 Python 模块排除、同步合同与源文件逐字一致、APK 对齐均已检查。该产物仍未覆盖安装，也未复制到正式下载交付目录。

V3 传输可执行文件已经完成 x86_64/ARM64 交叉编译、ELF 架构和 16KB LOAD 对齐检查。`build-sync.py` 生成可供 APK 安装器提取的 `libnautilus_sync_v3.so`。当前检查产物使用剥离符号后的开发构建，不能据此报告最终包体或手机性能。同步合同随 Python 包打入；检查包实际加载所得哈希与仓库合同相同，桌面仍读取原合同位置。

安卓私有 IPC 已通过独立 x86_64 检查包实跑：原生 host 从系统安装信息定位程序，并与已安装 APK 内原件的 SHA256 核对；程序及所在目录对应用不可写，Python 再次核对哈希。桌面默认所有者规则保持。应用私有短路径为56字节，双向 PID/UID 校验、配置交换、退出码0及临时目录清理通过；默认所有者规则拒绝系统文件、错误哈希拒绝启动亦已实测。未配置对端，未打开业务库，不代表手机双端同步或ARM真机验收。

实际启动清单已接到本机 host：原生容器读取当前本机网页的 local/session storage 名称与字段路径，并读取实际凭据及 Android `device-drafts` 设置。草稿、附件选择、未确认发送、编辑和会话嵌套字段均明确分类为设备本地；网页只上交名称/字段路径，不上交正文。未知键/字段或缺失清单会清除先前的通过状态。独立检查包读到实际2项凭据和2项原生草稿；两组定向安卓检查确认已知状态通过、未知嵌套字段拒绝、临时项移除后恢复通过。12项Python定向检查及Rust合同声明检查通过。

新增受保护的workspace/owner/actor绑定与恢复：先核对历史及设置预览、确认时重查，再把准确绑定写入本机加密凭据库，随后初始化现有V3捕获。中断恢复沿用原actor，缺少身份密钥或绑定拒绝启动；活动标记写入失败后保持数据库访问屏障。原生host仅恢复已明确绑定的数据，新安装不自动纳入历史。独立安卓检查包已把自身4条合成消息纳入，并在结束进程重开后读回相同消息摘要和actor；没有真实历史、附件或手机双端验收。

配对元数据通道已经接入Rust和私有IPC，双ABI编译通过，新ARM产物架构及16KB LOAD对齐通过（未运行）；x86_64安卓两进程实跑确认窗口关闭时拒绝、窗口打开时交换元数据、业务访问仍拒绝、正常退出及清理。通道本身不生成授权。已新增host端双向配对协调器：一次性临时码、同一workspace/owner确认、受保护的双向授权、撤销及离线通知队列；新配对ID隔离旧回执，过期/迟到确认和关闭期间的授权被拒绝。8项配对边界检查与凭据来源/旧回执2项检查通过。安卓固定检查在同一模拟器中新建两份独立合成库，使用实际KeyStore/草稿清单及两个Rust进程，完成单方拒绝、双方确认、自动落地一条回答、双方撤销且保留已收到内容。临时目录/子进程已清理，原检查库内容摘要保持。这不是两台真实设备或用户界面验收。

**同步尚未在正式本机 host 启用。** 当前清单是启动时快照，实际启用/配对前仍须重新读取；不能据此授权工作区或自动声明完整支持。下一步将已验证的协调器接到原生控制入口与现有设备同步界面，并在每次准入时请求新鲜清单；失败恢复的用户操作入口亦待接线。未完成的配对确认不跨进程自动批准，旧配对不导入。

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

完整隔离 Python、SAF Vault、自定义搜索脚本、同步接线、后台生命周期，以及真实历史导入范围确认、旧来源草稿保全和小米13验收仍未完成。最终覆盖继续遵守安卓方案 A—E 的结束条件。
