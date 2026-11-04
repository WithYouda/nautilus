# 学习室工具栏与底部抽屉预览

2026-11-04。作者要求拉开输入栏图标间距、同时考虑计时运行展开，并参考 RikkaHub 最新版本统一功能抽屉。此目录仅为独立交互预览，未修改正式 React/Android 或学习数据。

## 已核对参考

通过官方 GitHub releases/latest 核对：最新稳定版 **3.1.1**，2026-10-24 发布，提交 `ad2c4430d50ba52392b2941367f98ef59614cb73`。以下均读取此版本源码，未用默认开发分支替代已发布版本。

- [发布记录](https://github.com/rikkahub/rikkahub/releases/tag/3.1.1)：搜索入口移入加号菜单。
- [ChatInput.kt](https://github.com/rikkahub/rikkahub/blob/3.1.1/app/src/main/java/me/rerere/rikkahub/ui/components/ai/ChatInput.kt#L277)：工具区域按权重分配并支持横滑，模型/思考与更多/发送分组，发送保持独立。
- [ModelList.kt](https://github.com/rikkahub/rikkahub/blob/3.1.1/app/src/main/java/me/rerere/rikkahub/ui/components/ai/ModelList.kt#L325)：ModalBottomSheet 采用 Hidden/Expanded；主动关闭先执行 hide，再移除界面；内容支持 IME 安全区。
- [ReasoningPicker.kt](https://github.com/rikkahub/rikkahub/blob/3.1.1/app/src/main/java/me/rerere/rikkahub/ui/components/ai/ReasoningPicker.kt)：底部抽屉、24dp水平内边距、等级预览和分段滑杆，松手提交、跨档触觉。
- [PickerHeader.kt](https://github.com/rikkahub/rikkahub/blob/3.1.1/app/src/main/java/me/rerere/rikkahub/ui/components/ai/PickerHeader.kt)：使用 MaterialTheme.motionScheme；形状、颜色与图标各用适合的空间/效果动效，等级文字按方向进入。
- [SearchPicker.kt](https://github.com/rikkahub/rikkahub/blob/3.1.1/app/src/main/java/me/rerere/rikkahub/ui/components/ai/SearchPicker.kt)：搜索模式连接式分段选择，选中项有尺寸动效，服务单独列出。

借鉴工具分组、底部抽屉、短内容就近呈现、退出完成后移除及分段反馈。没有安装/实测 RikkaHub APK，不宣称复刻其原生弹簧参数或每一个弹窗。保留学海无涯现有红黑装饰、品牌模型图标、资料/搜索独立入口及计时直达操作；RikkaHub 把搜索收入加号的决定没有自动迁入本项目。

## 第一轮两种排布（历史预览）

- A：所有工具继续一排；计时展开时资料、暂停/继续、结束、时间和发送固定可见，左侧附件/模型/思考/搜索横滑。空间最省，但部分设置入口暂时不在屏幕内。
- B（建议）：未运行一排，运行期间设置占上排，资料—暂停/继续—结束—时间—发送在下排。所有入口可见，多占约48px；这是对旧“始终同排”的待审阅调整，尚未视为用户确认。
- 主要图标触控区44px，发送40px；字符时间独立于图标，超过一小时按 `01:02:05`展示。支持360/390/430px比较。

附件、模型、思考、联网搜索、资料、计时共六个入口统一底部抽屉。支持遮罩收起、Esc、顶部拖动收起、焦点约束和背景inert。计时保留已确认的模式选择、左滑倒计时、5/25/60分钟、页面记忆、循环滚轮与逐层模糊。嵌套滚轮仍为已确认的聚焦选择，不误作一个新的主功能入口。

Web 动效参数是本次试稿：抽屉310ms、遮罩200ms、内部切页260ms、工具位置220ms，减少动态偏好下关闭；不称为 RikkaHub 源码中的毫秒值。浏览器滚轮不模拟原生震感；正式实现仍需沿既有 Android 桥处理触觉。模型/资料为合成展示，附件入口展示系统选择意图，无真实上传或后台调用；说明留在画板旁，不加进App。

## 预览与实际验证

入口 `index.html`，相对引用现有公共字体和品牌图标。已导出到 `tmp/composer-drawers-preview/` 并用 `0.0.0.0:8091`提供；Windows地址 `http://172.17.253.105:8091/`，未使用WSL内置浏览器打开。导出时只复制HTML及所需公共资产；不对外提供整个仓库目录。

主Agent独立完成。Chromium定向检查通过：两种排布、三种宽度、四个计时状态无工具栏横向溢出；图标触控区、六个抽屉边界、倒计时关闭重开保留页、滚轮逐层退出、暂停/结束、下拉收起、手机页面边界与脚本错误检查。已目视A/B长时间状态和思考抽屉截图，Windows侧HTTP200。原型检查不代替正式WebView、键盘、原生触觉或用户视觉验收。

下一项：作者在新的 comparison.html 中选择A/B或提出调整，再按确认稿接入正式界面；当前App保持v16。

## 第二轮：两入口＋加号 / 全部保留自动间距

作者要求新增两版对比，入口为 `comparison.html`，静态四态对照见 `comparison-board.png`。保留第一轮 `index.html` 不覆盖。复用上轮已核对的 RikkaHub 3.1.1 源码证据，不重新检索或声称新增实机研究。

- 新A：模型＋思考为两个常驻入口，发送左侧放加号；上传图片/文件、搜索、资料和计时收进加号底部抽屉。未开始时没有表盘，运行时暂停/继续—结束—时间直接显示在工具行，加号仍紧邻发送。主Agent已明确说明两个入口的暂定选择，待作者确认。
- 新B：同排保留附件、模型、思考、搜索、资料、计时、发送。开始时收紧剩余间距，结束后重新均匀分散，其他按钮没有消失，也没有横滑区域。时间仍在暂停/结束右侧。主要按钮宽度随屏宽固定为32/34/36px，高44px，图形尺寸保持；计时切换主要改变可用间距。360px仍能容纳长时间，但显著紧凑，触控宽度取舍明确写在画板旁。
- 两版复用已有抽屉，A内页支持返回更多功能；不增加正式App功能，不改计时数据/记账语义。

定向检查通过：两版×360/390/430px×未开始/长时间状态，逐个验证预期可见按钮数、边界、按钮无交叠/横向滚动；真实点击加号→搜索→返回、加号→计时→开始、暂停/继续/结束、窄屏页面边界。修复搜索页切换后的异步入场与快速返回竞争，仅复验受影响路径，最终无脚本错误。主Agent查看两版长时间、加号抽屉和四态对照图。Windows HTTP200，地址 `http://172.17.253.105:8091/comparison.html`；用户操作与视觉验收待反馈。正式源码、模拟器和v16安装不变。
