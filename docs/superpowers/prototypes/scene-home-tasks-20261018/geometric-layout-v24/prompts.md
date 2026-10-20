# 内置生图提示词 · v24

第一次尝试整体微调，仍有按钮几何误差；随后使用第二次调用提取透明人物。最终模块、文字、按钮、轨道与节点由原生SVG静态排版生成，未把第一次生图当成校准结果。

## 整体微调尝试

Use case: precise-object-edit. Refine the supplied Chinese learning homepage. Output one finished portrait screen, same dimensions and aspect ratio.
The user likes the angular geometric illustration and module style but explicitly asks to fix unequal button widths, local alignment and nodes missing their arcs; also reduce the woman's visual prominence VERY SLIGHTLY so the four modules read first.

PRIORITY 1 — CONSISTENT UI GEOMETRY:
Treat the four module action buttons as four instances of ONE identical component. All four must have EXACTLY the same exterior width, height, slant angle, stroke thickness, left and right edges, inner padding and arrow placement, independent of label length. At this 841px-wide reference, use a shared bounding box approximately x=90 to x=365, height=66px. Keep each button at its existing vertical section position. Labels 查看记录 / 看安排 / 继续学习 / 查看建议 all use one identical font size and weight and sit at the same inset from the left; arrows are right aligned to a fixed common inset. Keep the bright vermilion outline, ivory interior, single sharp oblique end, no solid button fills.
All four title glyphs begin at one common vertical guide, approximately x=110. All four body text groups begin at one common guide x=105. Headline tabs retain their chosen sharp red corner and black bottom edge but use the same slant and stroke weight. '老师' stays two characters at the SAME font size, not stretched; a shorter title tab is fine. Preserve the four current section heights and clear spacing. Keep titles and content out of the illustration. Body text perfectly horizontal.
PRIORITY 2 — FIX NODES:
There are four pale continuous long C-shaped background curves and four round red nodes. Each node MUST be CENTERED ON THE CENTERLINE of a different long curve, so that the pale arc visibly enters and exits exactly underneath the node's center. No floating node in blank ivory, no detached short arc, no extra circle or extra curve. Shift the existing dot a short distance onto its nearest appropriate distinct arc if necessary. Keep the distribution: record upper-right, today upper-left, continue mid-left, teacher lower-middle/right. Red leaders connect these nodes to their own headings, with all segments outside glyphs. Do not stack all four dots in a straight left column. Check all FOUR node/curve joins carefully.

PRIORITY 3 — VERY SUBTLE FIGURE RECESSION:
Keep the same recognizable woman, face, pose, bun/flower, angular hair, broad geometric robe planes, teal/blue/navy palette and red ribbons. Make the figure only about 3% smaller anchored near the right/lower side, leaving a little more breathing room by the modules. Gently lower ONLY the figure's overall saturation and contrast by roughly 5–8%. Keep her vivid and fully present: navy remains navy, hair remains deep charcoal, red ribbons remain red. NO opacity fade, no grey wash, no pastel wash, no blur, no soft edges, no loss of geometric facets. Do not move the head dramatically. Keep the modules' charcoal text and vermilion accents at full contrast. The figure should be only a touch quieter than the reference, with crisp angular detail intact.

Preserve clean warm ivory background, very pale long curves and the bottom navigation. Do not add cards, borders around body text, new decorations, starbursts, background paint marks, or new data.
Keep exact content and order:
学习记录
本周学习 5 天
查看记录 →
今日学习
待学3项 · 完成1项
阅读函数笔记
看安排 →
继续学习
列表与切片
Python基础 · 负数索引
继续学习 →
老师
正则表达式该回顾了
查看建议 →
Bottom five navigation captions: 首页  计划  学习室  学习库  我的
No device mockup or explanatory labels. Output the full corrected screen only.

## 透明人物提取

Use case: background-extraction, transparent image cutout for a UI design.
The input is a portrait app screenshot. Extract ONLY the angular geometric woman and ALL her own flowing black hair, bun, white flower ornament, ivory blouse, teal/navy skirt, and red/teal clothing/hair ribbons. Remove EVERYTHING ELSE: every Chinese/English text character, all four title graphics, all red UI button outlines and arrows, all round red node dots/halos, all red leader lines, all pale orbital curves, the ivory paper background, and the entire bottom navigation including icons.
Output a genuinely TRANSPARENT-background PNG, maintaining the same full tall canvas framing/aspect ratio as the input. Keep the woman's position, scale and cropping on that canvas as closely as possible. The empty left side/top/bottom outside the figure must be transparent; do NOT fill it with ivory, white, checkerboard pixels or new art.
CRITICAL: preserve the source woman's geometry and appearance: recognizable face and lowered gaze, black faceted angular hair, crisp broad teal/navy polygons, angular red ribbons, all existing geometric facet edges. Do not restyle, redraw the pose, simplify to an icon, add limbs or enlarge her. Do not add a shadow, glow, border or extra details. Keep the white blouse opaque (not transparent), and keep tiny transparent gaps between separated hair/ribbon tips where the background was. This is ONLY an isolated asset extraction, not a new composition.
