# Android Python feasibility check

This is an independent debug-only check application (`com.nautilus.pythonprobe`). It does not update `com.nautilus.homepreview`, import real databases, connect old pairings, or contain real model credentials. Its synthetic model runs inside Android. The product screens are the existing React build, and the business sources are copied unchanged from `backend/app` during the build.

## Verified scope — 2026-10-29

The separate Android x86_64 emulator was exercised with both x86_64 and ARM64-only APKs. ARM64 runs through the emulator native bridge, not on a physical ARM phone. This is not Xiaomi 13 acceptance, a production package, or completed S5.

- Chaquopy 17.2.0 / CPython 3.13.16 starts; SQLite JSON1/FTS5 and asyncio work.
- Current main/learning databases initialize through 010/056 (10 and 46 migration records), foreign-key checks pass, and local identity survives reopening.
- Actual Android calls pass Pydantic validation/rejection, Fernet roundtrip and damaged-ciphertext rejection, PNG/JPEG/WebP processing, PDF rendering through existing material functions, QuickJS evaluation, Asia/Shanghai timezone and synchronization canonical encoding.
- The real FastAPI application and bundled React UI run on device loopback. The existing HTTP/SSE model client talks to a synthetic model also inside Android. UI submission produces an answer, generated title and persisted conversation.
- After stopping/restarting only this check package, the same message IDs/content and teacher preference remain; the home screen resumes the saved conversation. The page has no horizontal overflow in the emulator. The lead viewed the rendered conversation.
- A second ARM64-only APK passes the same native dependency calls, SQLite JSON1/FTS5/foreign-key and identity checks, and isolated calculation/permission checks under the emulator native bridge. The ARM64 app also reads the previous conversation and device draft through the shared UI. New results record the actual `aarch64-linux-android` Python ABI and check time; APK and wheel ELF architecture checks pass.
- Device-local input text now persists for ordinary/teacher conversations and unnamed entries, separated by identity and conversation. Three focused browser journeys cover reopening/switching, unnamed-to-created transition, accepted-but-lost replies, reuse of an unaccepted request key, and preserving user input during an automatic opening prompt; an Android process restart also restores the draft. No draft is converted to a message or synced.
- The isolated service uses a separate UID. Direct Chaquopy startup fails because its AndroidPlatform requires unavailable SharedPreferences/UserManager. The alternative JNI path freezes packaged pure-Python stdlib into a library: Python computes 42 while parent-private file access, network socket creation and parent keystore access remain denied. The parent marker and synthetic key were confirmed present. This only proves startup and the tested isolation boundaries.

### Additional host and draft checks — 2026-10-29

- The bound `LocalRuntimeService` owns the local host. The normal `local_runtime.py` has no synthetic provider/data setup; only this check package supplies `device_app.py` as its fixture. The credential factory keeps desktop behavior unchanged and supplies AndroidKeyStore wrapping on Android. An actual synthetic chat and process restart preserve the encrypted credential files and conversation IDs; the old plaintext wrapping key is removed only after the protected copy is verified and synced.
- Question-discussion input, unresolved request snapshots, public query text, message-edit drafts and uploaded pending attachment selection now persist on the device. Three additional focused browser checks passed; accepted messages keep their original history. On Android, the narrow `NautilusDrafts` bridge acknowledges synchronous storage before returning. The actual input-then-immediate-force-stop check restores the text, fixing the earlier WebView localStorage flush loss.
- Zero-offset device names `+00:00` and `-00:00` normalize to equivalent `UTC` at the shared device-timezone entry points. One real home/statistics API regression, type checking and isolated web build passed. Named zones retain their existing behavior.
- The host has the existing system file chooser and browser dialog handling. This does not yet implement persistent SAF Vault access or approve background notification behavior.

Scientific build preparation now includes NumPy 2.2.6, pandas 2.2.3 and Matplotlib 3.10.1 for both x86_64 and ARM64, preserving the current scientific-package versions. All native objects in the six wheels were checked for their actual ELF architecture (20 NumPy, 45 pandas and 9 Matplotlib objects per ABI). This is compilation evidence only: the full transitive package set, imports, writable workspace and figure output in the isolated worker are not yet validated.

`build-science-wheels.py --abi arm64-v8a` (or `x86_64`) records the cross-build options and reuses existing matching wheels. Run it with the local cibuildwheel tools interpreter and the same `ANDROID_HOME` / `NAUTILUS_BUILD_PYTHON` environment as the business wheel builds. It expects verified source archives in `tmp/nautilus-s5-python-probe/sources/`; optional FreeType 2.6.1 and Qhull 8.0.2 source caches go in `science-package-cache/` and are checked against Matplotlib's upstream wrap hashes by Meson. The local NumPy pin also governs build-host headers, preventing pandas from requesting a mismatched Android wheel.

The standalone execution files (`python_worker.c`, `execution_bridge.c`, `PythonProcessHost`, `PythonWorkerService`, `execution_runner.py`, and `build-execution-worker.py`) are **unfinished fixed-input experiments**, not the product Python backend. `.ProbeActivity --es execution basic` currently fails during startup: the Android native process reserves about 10 GiB of virtual address space before Python, so a 128 MiB `RLIMIT_AS` is incompatible. An isolated allocator preload experiment did not remove the reservation and is not included as a dependency. Timeout/cancel/resource/output checks are not passing evidence. Do not enable arbitrary product execution from these files.

The owner has been asked whether to validate actual-memory monitoring with termination (which may briefly overshoot) or retain a hard memory ceiling and investigate another design. No relaxation is adopted while that choice is pending. The independent UID/file/network/keystore check remains valid but is insufficient for the full execution contract.

No existing trial service, real database, original app, signing key or pairing was changed. The unchanged S1–S4 and earlier baseline checks were not rerun.

## Build inputs and local reproduction

The build is currently a local feasibility harness, not a clean-machine distribution pipeline. Generated wheels, CPython headers, native libraries and React assets live outside Git. Existing local inputs are under `tmp/nautilus-s5-python-probe/`; build results and device evidence are there as well. Do not substitute desktop wheels for Android wheels.

Toolchain used: JDK 21, Gradle 9.6.1, Android Gradle Plugin 9.3.1, compile SDK 37, target SDK 35, NDK 27.3.13750724, Chaquopy 17.2.0. Set `JAVA_HOME`, `ANDROID_HOME`, and `NAUTILUS_BUILD_PYTHON` for the local toolchain. The default ABI is deliberately x86_64; the ARM64 check build uses `-PprobeAbi=arm64-v8a`.

Custom Android wheels used:

| Package | Version | Build constraint established by this check |
| --- | --- | --- |
| pydantic-core | 2.46.4 | Android CPython 3.13 / Rust build |
| cryptography | 50.0.0 | Android headers and explicit `libpython3.13` linkage; omission fails at runtime |
| cffi | 2.1.0 | Android libffi |
| Pillow | 12.3.0 | Android JPEG/WebP libraries; actual image decode/render checked |
| quickjs | 1.19.4 | Android native extension |
| pypdfium2 | 5.13.0 | Android PDFium library; actual PDF rendering checked |

The complete Python dependency versions are pinned in `app/build.gradle.kts`. Local wheel rebuilding used cibuildwheel's Android handler and downloaded CPython 3.13 host/target bundles; the temporary launcher reuses the downloaded host interpreter. The committed `build-dependencies.py --abi arm64-v8a` preserves the JPEG/WebP/libffi build commands. `build-wheel.py` reuses a host interpreter through `NAUTILUS_BUILD_PYTHON` and adds target include/library directories from `NAUTILUS_ANDROID_DEPENDENCIES` after cibuildwheel Android setup, which otherwise overwrites the linker flags. ARM64 wheels are built; a clean-machine distribution pipeline still needs production packaging work.

From the repository root, with the above local wheels available:

```sh
(cd frontend && npx vite build --outDir ../native/python-probe/app/build/shared-assets/web)
gradle -p native/python-probe -PprobeAbi=x86_64 -PfullDependencies=true :app:assembleDebug
python3 native/python-probe/build-native-probe.py
gradle -p native/python-probe -PprobeAbi=x86_64 -PfullDependencies=true :app:assembleDebug
```

The first APK supplies the packaged stdlib and libpython to `build-native-probe.py`; the second embeds the isolated interpreter library. For ARM64 use `-PprobeAbi=arm64-v8a` for Gradle and `--abi arm64-v8a` for `build-native-probe.py`. The script uses the matching local cibuildwheel CPython header archive documented in its source. Both Gradle invocations may reuse existing artifacts. Build/cache output must not be committed.

Install only on the designated independent check emulator, using its explicit serial. Run `.ProbeActivity` first for the baseline; `--ez native_python true` runs the isolated interpreter check, and `--ez dependencies true` exercises dependencies. `.LocalAppActivity` opens the on-device business/UI harness. When switching check modes, use `am start -S` with this check package so Android invokes `onCreate` with the new flags. Never use this command against the original app. The check results are in the check package's private `files/probe-result.json`. Reusing this file across checks preserves earlier results; each section has its own verification time and must not be described as a fresh full-suite run.

## Remaining boundaries

- ARM64 compilation and emulator-native-bridge execution pass; physical ARM64/Xiaomi 13 performance and real provider/network behavior remain unverified. The debug x86_64 APK is about 72 MiB, not a release size estimate.
- Ordinary/teacher/discussion input, edit drafts and uploaded pending attachment state now have focused recovery checks. The original app's pending draft was left untouched; transferring its Web origin drafts into a future installed local runtime still requires explicit preservation.
- The known `+00:00` device-timezone mismatch is fixed as described above. Arbitrary nonzero fixed-offset names have not been generalized into new persisted timezone semantics.
- The JNI proof executes a fixed calculation only. The original Bionic worker startup fails as described above; the later fixed musl probe starts under the hard limit, but is not a complete executor. Scientific-package runtime behavior, IPC/output bounds, resource limits, timeout/cancellation and process cleanup remain unfinished. Do not expose the experiments as the product's Run Python action.
- Business credentials use the verified AndroidKeyStore wrapper in this local host. Release packaging, install/upgrade and physical-device lifecycle validation remain incomplete.
- The localhost host/session handoff is a debug harness, with exported check activities and WebView debugging. Background lifecycle, secure production host, file chooser/SAF, custom search scripts, V3 host wiring and original-app upgrade remain S5 work.
- The log reports unavailable OpenSSL legacy algorithms; the current Fernet path passes, broader legacy compatibility is unverified.

On 2026-10-29, after reviewing the feasibility evidence and limitations, the owner approved reusing the Python business implementation while retaining Rust V3 transport and the shared React UI. The Android plan records this decision; S5 remains in progress.

## musl 固定探针：硬上限可行性（2026-10-29）

旧Bionic独立解释器在约10GB虚拟预留下无法使用128MB RLIMIT_AS启动。新增独立musl探针在exec前设置128MB地址空间硬上限，保持Android isolatedProcess独立UID与原管道监督。x86_64安卓实跑退出码0、计算42、256MB分配抛MemoryError、主应用实际存在的私有标记对执行进程不可见（ENOENT）、网络创建被拒绝（EACCES）；父/子UID不同。实际回执在 `tmp/nautilus-s5-python-probe/musl-hard-limit-android.json`。这是固定代码的可行性证据，不能据此启用用户代码执行或宣布完整沙箱验收。

输入：

- [Python Standalone 20261026](https://github.com/astral-sh/python-build-standalone/releases/tag/20261026) 的 `cpython-3.13.18+20261026-x86_64-unknown-linux-musl-install_only_stripped.tar.gz`，SHA256 `d997b3bd2d0651cfba6dd43c18c31b35d3a142819015fd5c35338c2ea27d4ceb`；普通GIL版本。
- musl 1.2.6源码，SHA256 `d585fd3b613c66151fc3249e8ed44f77020cb5e6c1e635a616d3f9f82460512a`，来源站不可达时使用Buildroot缓存并与其[已验签哈希](https://github.com/buildroot/buildroot/blob/master/package/musl/musl.hash)核对。构建时prefix/syslibdir均设为独立工作目录，`CFLAGS='-O2 -fPIC'`、`LDFLAGS='-Wl,-z,max-page-size=16384'`，不安装到系统目录。

`build-musl-probe.py --abi x86_64 --python <Python目录> --musl <musl安装目录>`检查ELF架构、复制加载器/解释器并生成只读标准库ZIP及JNI桥。`.ProbeActivity --es execution musl`只运行桥中固定探针；输入payload不被解释。正式android-runtime不复制PythonWorkerService或该探针。

尚未完成：完整seccomp/进程/CPU与输出边界接线、科学库/临时文件/图像、取消回收、ARM实际运行及真机。musl加载器以16KB LOAD对齐构建，但当前上游Python x86_64预编译文件是4KB LOAD对齐，不宣称支持16KB页面设备。保留原科学库Android wheels及旧探针用于对照，不复跑未改变的业务或S1—S4检查。


## 科学库固定探针（2026-10-29）

`build-musl-science-probe.py`与`musl_science_probe.py`只用于固定检查，不接入正式运行按钮。为符合既有Python执行合同，科学库检查使用Python 3.12.16、NumPy 2.2.6、pandas 2.2.3、Matplotlib 3.10.1；业务解释器保持不变。打包助手校验ELF架构、重定位共享库依赖、打包纯Python资源与字体。Python Standalone 20261026的x86_64 musl 3.12.16预编译包输入SHA256为`ee15bf696af4bd210efad7e5558c0eca20383a5e625ccf9c03e3695657e18ede`；15项wheel的实际哈希保存在隔离工作目录的`musl-science-wheel-hashes.json`。此处使用的是上游预编译解释器，并非本地源码构建。

桌面同一musl解释器及打包布局已完成固定CSV求和6和PNG输出。Android早期固定探针先因旧stat调用、再因OpenBLAS的mbind调用触发系统SIGSYS；下文环境恢复后两项修正已在安卓续验。两个musl补丁分别改用等价fstatat以及让可选NUMA提示返回ENOSYS，不放宽系统过滤或内存硬上限。修正后的安卓CSV及二维/三维PNG检查均已通过。固定科学探针使用512MiB地址空间硬上限；此前128MiB固定计算证据不能代替科学库128MiB通过证据。

Java/JNI检查源码已编译，SDK增量检查包曾完成签名与安装并产生上述诊断；它不代表正式Gradle发布构建。最后一次替换musl加载器的打包在连续三次执行中被环境中断，进程/句柄消失，未生成有效新包。原因未明，不能将中断或旧结果记为成功。实际诊断在`musl-science-sigsys-diagnostic.json`、`musl-science-numa-diagnostic.json`；临时构建目录为`tmp/nautilus-s5-python-probe/science-sdk-build/`。

PyFakeFS仅验证纯Python文件接口与绘图资源读取，不是安全边界或64MiB内核配额。桌面已明确观察到NumPy memmap及SQLite文件接口不兼容；禁止以此冒充完整文件工作区。ARM、16KB页面、完整seccomp/CPU/输出/取消与产品接线仍未完成。环境与加载器续验见下节；下一项解决原生文件接口与配额，不能直接开放任意用户代码。原App、真实数据、现行服务及旧配对保持。


### 执行环境恢复与科学库续验（2026-10-29）

本轮中断的直接触发因素已收敛为Windows提交内存不足，而非Linux构建进程的普通退出：宿主机记录16条Resource-Exhaustion-Detector事件2004；长期运行的`Nautilus_S5_Check`模拟器私有提交约22.2GB，宿主机提交使用率97%，实际生效分页文件仅8GB。相邻时刻WSL内核报`Bank 0: b200000080060001`并panic，Windows WSL进程报栈耗尽；同一时间段未查到WHEA事件，不据此诊断物理CPU损坏。Windows有空闲物理内存并不表示仍有足够提交额度，参见[Microsoft提交内存说明](https://learn.microsoft.com/en-us/troubleshoot/windows-client/performance/introduction-to-the-page-file)。

只对独立检查设备执行`adb -s emulator-5556 shell sync`和`adb -s emulator-5556 emu kill`，未清除AVD数据。模拟器关闭后宿主机提交下降到44%，原先失败的打包与签名完成；按原配置重新启动同一AVD后为约54%，约4.2GB模拟器私有提交。WSL启动ID保持，未改系统配置或重启电脑。该变化解除当前资源压力，不代表已查清模拟器内部增长原因；后续长构建时关闭闲置检查模拟器，在构建/安卓验证阶段边界检查宿主机提交余量，禁止以不断重启构建处理同类中断。不要对原App所在设备使用这条关闭命令。

修正NUMA可选调用后的安卓固定探针退出0、CSV求和6、PNG 20538字节，父/子UID不同，512MiB硬上限保持。主Agent已查看实际图像。既有业务/SAF/草稿/同步阶段证据未重跑；仍不宣称完整文件工作区或生产执行可用。此次结果暴露Matplotlib三维模块缺少ZIP命名空间目录，现已补齐该目录，安卓续验实际三维Axes3D和PNG 65370字节通过，未再出现导入警告；主Agent已查看该图，只检查了受影响科学库路径。精简环境证据保存在`tmp/nautilus-s5-python-probe/environment-diagnosis/`；没有将原始Windows崩溃转储或用户内容纳入仓库。


### 原生临时文件接点（2026-10-29，固定探针）

新增`proxy_file`、`proxy_open`固定检查模式，不接受调用方路径或代码，也不接产品入口。主进程通过Android `StorageManager.openProxyFileDescriptor`提供仅4KiB合成内存文件，隔离UID通过Binder收到文件描述符。实际`fstat`、`pwrite`/`pread`、`mmap(MAP_SHARED)`/`msync`通过，越界写返回ENOSPC；平台直接`ftruncate`返回ENOSYS。该结果验证描述符接点，不把4KiB固定样例宣布为完整64MiB工作区。

另一个固定原生子进程通过seccomp通知请求`/work/check.bin`，监督进程读取该请求的固定路径并通过`SECCOMP_IOCTL_NOTIF_ADDFD`注入上述描述符；没有按请求路径打开主应用文件。安卓实跑两次通知、路径读取及FD注入均成功，已授权文件读写与越界拒绝保持，另一未授权合成文件返回ENOENT，子进程退出0。固定子进程设5秒自终止，监听/通信失败关闭描述符并回收子进程。证据为`proxy-file-android.json`及`proxy-open-android.json`，只适用于当前x86_64检查设备。

这给后续工作目录提供了可行接点，但尚未实现任意目录/文件的受限代理、总额度/元数据核算、截断/改名/文件句柄复制、并发请求/取消回收或ARM验证。新增JNI方法与Java检查模式均在独立检查包中，正式host不包含这些检查类。构建复用了原业务资源；本轮只编译改动Java/JNI并做SDK增量打包/签名，未重跑原业务或科学库已通过流程。


### 临时工作目录数据层（2026-10-29，未接用户代码）

新增`ExecutionWorkspace`，路径只在内存目录树内解析，不能转成主应用磁盘路径。默认64MiB数据页池支持文件/目录、稀疏内容、截断/零填充、改名、删除及打开句柄保留；实际数据页和所有文件逻辑长度分别共享64MiB上限，空洞文件也预占长度额度，避免靠大逻辑长度扩大内核文件缓存。删除仍被打开的文件不立即归还页和长度额度，最后释放后才回收。节点最多16384个，保留的代理文件最多64个（与执行器描述符上限一致），避免Android为大量空文件分配FUSE缓冲区而耗尽宿主内存。保留代理的数量限制目前会覆盖已关闭客户端句柄但仍有目录条目的文件，不能描述成已实现无条件代理缓存回收。

每个文件保留一个FUSE inode，后续独立打开通过监督器维护各自偏移；复制句柄应共享相应打开状态。访问标记、每次打开偏移及全部系统调用接线仍待监督器实现，当前不能把这些原始读写描述符直接交给任意用户代码。目录数据层关闭后，等待内核释放剩余描述符再结束回调线程；完整取消必须先终止执行子进程，再关闭目录并等待回收。

实际安卓检查：

- `proxy_resize`：4KiB代理文件的既有描述符/共享映射在截短后尾部清零，扩展不恢复旧内容，映射写入经同步到达回调后端。
- `workspace`：以两页8KiB缩小夹具验证同一分配逻辑的多文件共享额度及越界拒绝、截断零填充、改名保留inode、删除后已有描述符继续读取并占额度、最后关闭回收、路径越界拒绝、目录循环/非空删除拒绝与关闭后拒绝。此为真实安卓代理文件流程，不是对64MiB填满的实测，也尚未接到完整Python子进程。
- `workspace_resources`：64个空文件达到代理上限后，新代理返回EMFILE；数据页未被消耗，关闭目录后全部FUSE回调和线程退出。单独运行这项新增资源检查。
- `workspace_sparse`：两页8KiB夹具中，未写入数据的扩展也预占全部长度额度，其他文件扩展/写入被拒绝；缩小后可复用，删除但未关闭的空洞文件继续占额，最后关闭归还。增加逻辑长度额度改变了写入/截断核算，因此仅复验受影响的目录核心流程；未重跑代理数量、已通过映射或业务流程。

目录核心流程首次发现实际内存长度已扩至4096、内核仍缓存长度3，导致读新增区返回EOF。改用`statx(AT_EMPTY_PATH | AT_STATX_FORCE_SYNC)`显式刷新后，该流程通过。此前简单描述符/映射通过不能替代这个较完整流程的证据。Java公开API没有O_DIRECTORY常量，改用已核对的64位Linux UAPI值；编译失败只修正该处，后续复用未变JNI结果。最终Java/DEX、JNI和SDK增量包签名通过，正式host的六类Java文件白名单保持，不包含新检查类。证据在`proxy-resize-android.json`、`workspace-core-android.json`、`workspace-resources-android.json`及`workspace-sparse-android.json`；旧科学库/业务/草稿/SAF/同步检查未重跑。

下一项：连接原生系统调用监督器与此目录数据层，处理每次打开偏移、访问标记、描述符复制、路径/目录操作、取消/超时及回收，再实际验证Python原生文件接口。当前仍未启用产品Python执行入口，ARM与真机验收未完成。


### 独立进程文件监督接线（2026-10-29，固定程序）

`ExecutionWorkspaceBridge`将主进程内存目录作为私有Binder能力交给隔离服务；真正的执行子进程只通过系统调用通知请求文件操作，不持有Binder接口。新增`execution_workspace_probe.c`（由现有JNI桥包含），监督器用复制后的路径请求目录层，再注入代理描述符；每次打开独立记录偏移与权限，dup共享打开状态，普通读写通过定位读写访问同一FUSE inode，保持已有缓存与映射数据层的一致来源。截断按inode处理，因此删除后仍打开的文件可继续操作。工作区不把请求路径转成主应用磁盘路径。

同一代理FD在主进程通过`/proc/self/fd`重新打开实测EACCES；[AOSP FuseAppLoop](https://raw.githubusercontent.com/aosp-mirror/platform_frameworks_base/master/core/java/com/android/internal/os/FuseAppLoop.java)也明确拒绝重复打开已打开的代理inode，因此保留监督器的每次打开状态，不依赖重新打开获得独立偏移。

新检查只运行于独立检查包：

- `workspace_child`：隔离UID固定子进程完成32次受监督调用，独立打开偏移、dup共享偏移/清除FD_CLOEXEC、只读拒绝写入与截断、只写拒绝读取、追加、截断、改名、删除后读取/扩展、共享额度拒绝和外部路径拒绝均通过；正常退出0，监督器错误0，FUSE回调线程释放。
- `workspace_cancel`：在已创建、写入、删除但仍打开文件后，主进程通过隔离服务的取消消息终止执行子进程；退出137，监督器无错误，工作区释放。
- `workspace_timeout`：相同持有文件的等待状态达到2秒固定检查期限后终止；超时错误110、退出137，工作区释放。这里的2秒是检查夹具，不改变产品默认限额。

首次异步处理误读已回收的Message对象，修正为派发前保存字段；后续文件断言全部完成但监督器仅等待通知FD挂断而误报超时，改为读取子进程退出状态后通过。最终复查补齐dup不继承FD_CLOEXEC，只重跑受影响文件调用流程；取消/超时与此前科学库、业务及草稿检查不重复。Java/DEX、x86_64 JNI和SDK增量包签名通过；新增桥在ARM64编译通过，未在ARM运行。结果保存于`workspace-child-android.json`、`workspace-cancel-android.json`与`workspace-timeout-android.json`。

这仍是固定程序的集成检查：过滤器尚非完整安全白名单，暂只支持绝对工作区路径及已列出的文件调用，完整stat/目录遍历/相对路径、映射权限、线程与描述符边界、输出和实际Python科学库文件接口尚未接齐。禁止把它用于调用方代码。正式host白名单保持，未包含此检查服务或新桥；无真实学习库、原App、旧配对或服务变更。下一项补齐实际Python文件流程及完整执行合同，之后才接产品入口。


### 实际 Python 原生文件接口（2026-10-30，固定程序）

`workspace_python`现在由隔离服务启动实际musl Python 3.12.16，沿已有seccomp通知/Binder工作区处理文件调用。只读运行库仅从当前安装包的受信任native目录取得，不接受调用方指定宿主路径。新增旧open映射、stat/fstat、当前目录与相对文件、fcntl复制句柄和文件状态读取；NumPy使用的复制句柄进入相同生命周期/偏移管理。该固定流程不使用PyFakeFS。

Android实际结果：NumPy memmap创建、写入、flush、关闭后重新读取合计28；SQLite创建表、写入、提交、关闭后重新打开读回42；pandas从工作区CSV读出合计6。512MiB RLIMIT_AS在exec之前设置并由Python读回536870912；8936次监督调用后子进程退出0，工作区回调线程释放。结果在`workspace-python-android.json`。这验证文件接口兼容，不把它描述成完整沙箱或物理手机验收。

本轮失败按具体原因处理：

- musl使用旧open，原先只接openat会使标准库句柄不在监督表中；补等价入口。
- 检查入口未保留标准输入，SQLite拿到编号0后尝试防护性重开而失败；先在受信任启动阶段建立标准输入，不因此放开任意设备路径。
- 直接对代理文件、空的密封memfd及主进程工作区调用文件锁均返回EACCES；该设备内核配置有FILE_LOCKING，未取得更深的系统拒绝原因，不能归因为内核缺少锁支持。没有保留无效的额外锁文件/主进程锁通道。
- 受限目录每任务独占，执行进程不能fork/vfork或clone成独立进程；传统POSIX记录锁归进程所有，其自身锁不会和同进程另一句柄冲突。因此监督器按[POSIX进程记录锁规则](https://man7.org/linux/man-pages/man2/F_SETLK.2const.html)校验权限、类型、范围与溢出，查询返回不存在其他持有者。OFD锁以及未实现的其他fcntl功能明确拒绝，不伪造成功；多进程共享目录不在此实现的适用范围内。线程通知的完整接线仍未完成。派生限制通过实际clone创建路径检查；Python旧fork入口会被Android更早的过滤终止，不把该行为误当可捕获异常。
- SQLite提交后删除日志使用旧unlink（x86_64编号87），由已有SIGSYS诊断确认。新增`musl-android-unlink.patch`改用等价unlinkat，重建已验证的musl 1.2.6加载器；未放松系统过滤。

新增固定权限流程的44次监督调用退出0，覆盖同进程记录锁查询、只读句柄写锁拒绝、负范围拒绝、OFD锁拒绝和fcntl复制句柄的关闭标记/共享偏移，工作区释放；结果为`workspace-permissions-android.json`。Java/DEX、x86_64 JNI与SDK增量签名通过，ARM64 JNI编译通过但未运行；未重复原业务、草稿、SAF、同步或未受影响的取消/超时流程。保留`workspace_locks`仅作小范围平台诊断。

仍待完成：getdents/目录遍历与dirfd、完整路径和权限语义、向量I/O、mmap权限及线程通知、Matplotlib只读资源与真实文件绘图、完整系统调用白名单、输出/取消的生产接线、ARM及16KB页面和真机验收。当前过滤器仍只供固定检查程序，绝不能接任意用户代码；正式host未纳入这些检查类。后续构建必须同时应用已有stat/NUMA补丁与新增unlink补丁，不能用旧加载器替换已修正版本。
