# 安卓离线首页预览

用途：在手机无法直接访问电脑 WSL 试用地址时，查看本批正式首页及四模块展开。直接装入受测的 `frontend/dist`，不另写一套界面。

- 应用名“学海无涯首页预览”，包名 `com.nautilus.homepreview`；与0.4.0独立验证版并存，不覆盖原应用或数据。
- 不申请互联网、存储等权限，不连接trial或真实模型。页面上方始终标明“离线首页预览 · 示例数据 · 不保存学习记录”。
- 合成数据由新建临时后端生成，示例日期2026-10-23，统计查看时区Asia/Shanghai。点四个模块标题可看展开页；计时、聊天、保存和未收录接口均明确拒绝，不能当成离线学习客户端。
- 开发签名供本人安装查看；不是商店包。既有独立版APK并非本预览包的旧版本，保留它。

在仓库根目录运行：

```sh
PYTHONPATH=backend .venv/bin/python native/home-preview/build.py
```

复用本机JDK21、SDK平台37及构建工具37.0.0、既有开发签名；也可通过JAVA_HOME和ANDROID_HOME指定路径。不下载工具，不读取真实学习数据。输出在 `tmp/home-preview-android/`；受测APK交付至Windows的Downloads/Nautilus。

本批检查：签名v2/v3、包名/最低Android8、零权限、APK对齐、打包Web入口与正式构建一致；隔离浏览器断网情况下四个展开页、42柱周图、原文代码和写入拒绝通过，无页面脚本错误。主Agent已查看离线预览截图。未连接Android设备或模拟器，实际WebView字体、系统栏和安装表现待小米13验证。
