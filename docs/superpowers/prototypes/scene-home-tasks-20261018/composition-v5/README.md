# 场景化首页 v5：静态人物、背景与信息主次

2026-10-18。作者要求取消所有骨骼式动画，否定v4背景与卡片排布，要求仔细阅读引用对话并补充实际案例。本轮由主Agent独立完成，保留全部旧版，另做可审阅副本。

## 来源完整性

引用对话“优化插画提示词”的早期提示词可读：概览常驻、详情展开，保留四类内容和五入口，探索场景化学习中枢。末尾两条调研正文只返回 `chatgpt-content-reference`，没有实际内容。尝试直接网页访问得到登录页；Windows界面读取在初始化时因WSL路径与本地运行环境不兼容失败。未取得正文，不能声称逐项继承或补全了原调研；本页以下是独立补查。

仅使用官方介绍、商店图和帮助文档；没有安装或亲测这些产品，没有把宣传图当成实时运行截图，也没有测量其动画时长或学习效果。查询时间2026-10-18，不代表每张图拍摄于该日。

## 四个有用的参照

| 参照 | 本轮看见的组织方式 | 对此稿的启发 | 不直接照搬 |
| --- | --- | --- | --- |
| [Spirit City](https://store.steampowered.com/app/2113850/Spirit_City_Lofi_Sessions/) | 完整房间与角色占主画面，工具入口沿边缘，右侧可展示任务面板；官方说明含清单、计时、习惯与日记 | 保持画面整体，详细信息按需进入阅读面板 | 横屏多工具密度、3D角色、养成系统 |
| [Virtual Cottage](https://store.steampowered.com/app/1369320/Virtual_Cottage/) | 当前事项与计时轻量常驻，活动设置通过居中纸页面板呈现 | 留白与层级比增加卡片装饰更有效；维持居中详情 | 小屋等距视角、单计时器功能范围 |
| [Finch](https://apps.apple.com/us/app/finch-self-care-pet/id1528595748) | 商店Goal Buddies画面将角色伙伴与可读目标清单连接；[官方首页说明](https://help.finchcare.com/hc/en-us/articles/37780000231309-Exploring-the-Finch-Home-Page)列出每日目标与冒险操作 | 陪伴要能联系到真实行动，清单仍需清晰易读 | 幼态配色、货币与奖励机制；不据此新增Nautilus业务 |
| [Kinder World](https://www.playkinderworld.com/game) | 情绪命名活动中，瓶罐居中，底部保留清楚的Fill Jar操作；背景与物件材质一致 | 一个明确动作和统一光色能连接场景与界面 | 每个学习概念都变成拟物装饰、全套家居建造 |

上述“启发”为设计判断，不是产品官方宣称，也不表示作者认可新稿。

## 这次改动

- 新稿只引用完整 `character-original.webp`，移除人物画布及局部变形脚本。人物没有转头、手臂、肩身或骨骼式动作；详情展开时可随整体镜头移动/缩放。
- 删除旧线框窗、桌子和书本的拼接图形，使用雾蓝大色面、浅色前景与轻微光线。这里是留白构图探索，不宣称已完成完整室内插画。
- 人物移至右侧，左上记录改为裸露数字与周期标记；左侧今日安排是一张窄纸页；老师收为前景一行提醒；底部续学使用标题和明确按钮。
- 今日学习从左侧纸页连续展开到画面中心，保留三项任务、已完成1项、日/周/月/年统计入口、老师对话入口与五入口导航。
- 固定示例内容与原型业务边界沿用，未实施真实学习动作或新的任务调度规则。

## 查看与验证

- [案例与新旧对照](compare.html)：官方原图、对应借鉴、新稿交互、旧概览静态图；不自动播放旧人物动作。
- [单独体验](prototype.html)、[默认概览](home.png)、[今日详情](today.png)、[展开与返回录像](today-motion.webm)。
- 源文件为 `prototype.html`、`composition.css`、`composition.js`；无需人物动画运行库。

必要检查已通过：412×915展开中心206/457.5、收起回原位及焦点；393×750缩放视口下记录/老师入口、减少动态效果时居中与导航间距；对照页与离线包图片、展开/返回，无脚本错误。离线包为Windows Downloads/Nautilus/学海无涯_首页构图与案例_v5.html，含案例原图与交互；沿用0.0.0.0:8187独立静态服务，当前实际地址http://172.17.253.105:8187/composition-v5/compare.html。本轮只做新稿的针对性浏览器核对，不重复旧版业务、构建或全站检查。仍为412×915舞台的缩放预览，不是小米13真机或正式响应式验收。无业务/schema/Penpot/trial/安装包改动；本地提交，不推送。

## 参考图片出处

参考图仅用于本地研究与对照，不进入Nautilus产品素材；版权归各自权利人。

- `references/spirit-overview.jpg` / `spirit-tasks.jpg`：上方Spirit City官方Steam图库，截图标有Version 1.9.0。分别来自 `ss_7d288079dbc0eb12cb613ff81680f811f2d7fc42` / `ss_8c136b81582993d79904d2c5dcf2cedce20700a8`。
- `references/cottage-overview.jpg` / `cottage-detail.jpg`：上方Virtual Cottage官方Steam图库，分别为 `ss_bc76c7137b6c45195ba48586544ea5661118fc25` / `ss_183725edf20bfd348b187b4513700a543a6a8ea4`。
- `references/finch-goals.jpg`：[Finch官方商店宣传图](https://is1-ssl.mzstatic.com/image/thumb/PurpleSource221/v4/e8/ca/ee/e8caee25-4118-702c-c751-02a9ce6b8c66/iPhone_social_large_02.jpg/600x1200bb.jpg)，包含Goal Buddies功能画面和宣传文字，不称为首页原始截图。
- `references/kinder-activity.png`：[Kinder World官方网站活动画面](https://www.playkinderworld.com/media/pages/game/screens/yourself/e3d0cbe02b-1693478268/phone.png)，素材路径日期2023年。

下一项：作者审阅静态背景、构图与入口关系；原对话末尾调研正文仍缺失。四个补查案例和当前试稿不能代替对那两条正文的核对，也不自动批准正式首页换版或其他状态重做。
