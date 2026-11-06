# DeepSeek headless core 可行性试验

H1 的隔离试验，直接运行固定的官方 npm core 包；不接生产聊天、真实账户或学习数据库。模型是脚本夹具，循环、工具校验/执行、Session 和投影来自原包。

```sh
npm ci --ignore-scripts --no-audit --no-fund --registry=https://registry.npmjs.org
node smoke.mjs --output /absolute/path/to/report.json
```

测试工具往返、坏参数反馈后修正、正在执行的工具取消。命令失败应返回非零；输出记录事件类型、模型调用次数、终态与实际运行环境。`elapsed_ms` 仅是本机脚本模型试验耗时，不代表真实模型速度或产品效率。

需要支持这些上游包的 Node 宿主。具体已验版本和结果见 [复用记录](REUSE.md)。无 CLI、shell、文件工具或 JSONL 存储插件；模型密钥和现有 App 设置不参与。依赖安装禁用生命周期脚本，lockfile 保留完整性摘要。

当前桌面与x86_64安卓独立宿主三项通过，检查宿主重启通过。下一阶段：现有 Provider 桥、Android运行库选型与成本。当前内存存储不能证明跨进程恢复、幂等写入、真实模型表现或生产可用。

## Android 独立检查

`android/` 是独立包 `com.nautilus.harnesscheck`，不与正式应用共享身份、文件或凭据，没有网络权限。下载固定预发布Node Mobile运行库并校验摘要，编译一个JNI入口，保留原npm目录结构；不是把Node包放进WebView。版本、来源与实际通过范围见 [REUSE.md](REUSE.md)。

```sh
python3 experiments/harness-headless/android/prepare.py --abi x86_64
# 使用项目现有JDK 21、Android SDK及Gradle 9.6.1环境
gradle -p experiments/harness-headless/android assembleDebug
```

APK路径从 `android/build/outputs/apk/debug/output-metadata.json` 的 `outputFile` 读取。只安装到明确的检查模拟器；启动 `com.nautilus.harnesscheck/.MainActivity`。应用私有 `no_backup/report.json` 保存三个案例结果，`host.json` 保存当前PID、加载/执行/展开时间及PSS，失败写入 `host-error.txt` 或 `native.log`。每次进程启动清除旧报告，检查者仍须验证报告PID等于当前进程，避免把旧结果当本次成功。

只支持每个进程调用一次 `node::Start()`；重做宿主启动检查需停止此独立包进程再打开。原学习App不参与测试。`--abi arm64-v8a` 可准备对应库，但目前实际运行证据仅覆盖x86_64模拟器。
