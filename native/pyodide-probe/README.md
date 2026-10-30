# Pyodide 跨平台最小验证

2026-10-30：作者批准先验证成熟跨平台执行环境；本目录仅包含固定检查程序，不替换正式业务执行器。主Agent实现隔离容器/安卓入口与实际验证，两名Sol/xhigh分别准备离线下载和科学夹具，无额外业务回归。

## 已完成

- 同一Pyodide 314.0.7离线发行包：18文件30,975,885字节（29.54MiB），仅科学包依赖闭包。Python3.14.2、NumPy2.4.6、pandas3.0.2、Matplotlib3.10.8。13个wheel按官方lock校验，核心文件哈希只记为本地记录，见runtime-manifest.json。
- Chromium148桌面与Android15/x86_64模拟器WebView124运行同一套HTML/Worker/Python：计算合计10、均值2.5、CSV4行/合计10，生成实际PNG16,396字节。主Agent查看了两端PNG。
- 安卓运行时Wi-Fi/移动数据关闭，路由表无外部默认路由；资源来自APK私有目录内的本地HTTP服务，无CDN依赖。检查后恢复原网络开关并停止检查包。
- opaque-origin iframe（sandbox只含allow-scripts）阻止父页面DOM/localStorage；普通blob Worker继承只允许静态资源服务的CSP。Python通过JS尝试访问合成业务API和外网均被CSP拒绝，业务计数为0，IndexedDB拒绝；独立检查WebView没有任何JavaScript native bridge。
- 持续计算可以terminate；随后新Worker计算42成功。观察到桌面取消10.2ms、安卓10.9ms；这是单次观察，不是响应上限承诺。

首次科学任务（包含装载）桌面10.59秒、安卓模拟器14.59秒；取消后新建简单计算约1.96/2.80秒。没有做性能矩阵，也不把模拟器当小米13验收。结果和PNG保存在`tmp/nautilus-pyodide-probe/{desktop,android}/`。

## 组成与复现

`download-runtime.py`下载官方固定版本核心与三个科学库的依赖闭包；二进制只放`tmp/nautilus-pyodide-probe/runtime/`，不入库。`science.py`是计算/CSV/PNG夹具。`server.py`使用标准库HTTP server提供合成业务父页面与独立静态资源来源。页面和Worker只接受science/isolation/loop/ping四种固定检查，无任意用户代码入口。

将本目录server.py/science.py/index.html/frame.html/frame.js/worker.mjs复制到一个检查目录，并把runtime子目录放在那里，然后执行：

```sh
python3 native/pyodide-probe/download-runtime.py
python3 native/pyodide-probe/server.py <检查目录>
python3 native/pyodide-probe/check-browser.py <打印出的本地URL>
```

Android入口是检查包`.ProbeActivity --ez pyodide true`，由`PyodideWebProbe`启动同一server.py和独立WebView；检查目录为该检查包的`files/pyodide-proof`。正式host的Java白名单未改变，未打入此检查类/发行包，也没有覆盖原App。

两项适配已解决：opaque-origin里的模块型blob Worker启动失败，最小检查确认普通Worker可用，改用普通Worker内部动态加载ES模块；科学包加载日志进入stdout，固定结果读取前清空装载阶段日志。失败后仅继续受影响的初始化/同一检查流程，没有重跑旧业务或原生沙箱检查。

## 未证明及下一步

这不是完整生产沙箱验收：浏览器整体内存、所有可写路径64MiB硬配额、恶意输出/嵌套Worker、页面销毁/后台执行、来源撤销和终态回写尚未接入或验证。Worker能够访问JS，CSP与无业务/native能力的执行容器是必要组成；不能拿这次固定访问检查当完整安全证明。

10-30后续作者已明确确认固定库组合及不再承诺整进程内存/工作区硬配额，现已接入Android本机host与原PythonExecution流程；生产实现及后续工程证据见[安卓构建说明](../android-runtime/README.md)。本目录仍保留为最小验证工具，不用其固定夹具替代正式运行。
