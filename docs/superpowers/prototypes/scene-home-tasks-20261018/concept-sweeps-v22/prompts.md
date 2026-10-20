# 生图提示词 · v22

使用内置 image_gen；共三次调用。A为第一张，B采用第三次定向清理后的结果。第二次B原始输出只留默认生成目录。

## A：模块秩序与切角

Use case: ui-mockup, visual design exploration of an existing Chinese learning app.
Input image 1 is the EDIT TARGET: current portrait homepage. Input image 2 is a STYLE REFERENCE only: Arknights homepage screenshot; never copy its characters, logos, game text, HUD, blue palette or rectangular card layout.
Create ONE refined full-screen portrait homepage, same tall proportions and composition as image 1. Direction A: disciplined, sharp editorial modules inspired by Arknights graphic organization, adapted to the existing warm ivory + charcoal + vermilion illustration. Make a visibly designed and cohesive improvement to ALL FOUR information modules.
LOCK: preserve the original large black-haired girl, teal/blue flowing robe, red ribbons, face, pose, brushwork and placement as closely as possible; she remains a clear detailed painted illustration. Preserve warm ivory background and the four faint sweeping long C-shaped orbital arcs, each with its own round red node. Keep all four modules in their existing approximate positions around the figure: record top, today upper left, continue middle left, teacher lower left. Keep the five bottom navigation entries in the same order. Preserve all content, hierarchy and spaciousness.
CHANGE MODULE DESIGN: sharp and confident Chinese headings, precise left alignment and tightly integrated heading/summary/action composition; restrained short charcoal rules and small vermilion corner accents can establish the structure. Sharp straight-edged outline buttons with a single clipped corner and open breathing room, thin vivid vermilion outlines, no pill rounding, no solid filled CTA. Use consistent angular arrow treatment. Each module should have a deliberate silhouette made from typography and a few edges, not be enclosed in a large card. Lead lines are crisp, spare, consistent diagonal-to-horizontal geometry and stop clearly outside the title glyphs. Keep generous separation between title and connector. All four dots must still visibly belong to four distinct long curves. Background curves remain very pale. Foreground text crisp and readable.
Exact Chinese text, top to bottom:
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
Bottom navigation: 首页  计划  学习室  学习库  我的
No extra English labels, decorative codes, new stats, badges, module numbering, branding, stars, ornaments or extra buttons. No heavy boxed cards, no all-black background, no glass blur, no change to the character, no extra people. This is a warm elegant learning app with sharper functional typography and button geometry, not a replica game HUD. Output only the finished screen, no mockup device, presentation border, comparative layout or explanation.

## B：标题与图形张力

Use case: ui-mockup. Create a second distinct graphic-design exploration of a Chinese learning app homepage.
Input image 1 = EDIT TARGET, the current portrait app homepage. Input image 2 = SUPPORTING STYLE REFERENCE, Persona 5 equipment menu; use its intentional cut-paper geometry, typography/shape relationships, directional composition and selected-state clarity only, never its characters, black/red full-screen palette, game text or logos.
Output ONE refined tall portrait app screen with the same proportions as input 1.
Direction B: expressive, sharply cut, compact editorial modules with Persona 5 inspired directional graphic energy, gracefully integrated into the existing warm ivory painted scene. Stronger and more graphic than a conventional dashboard but calm enough for learning. The artwork's red ribbons and diagonal brush strokes should visually agree with the module typography.
Preserve the original large black-haired girl with teal-blue flowing robe, red ribbons, exact pose and placement, recognizable face and original painted brushwork as closely as possible. Preserve warm ivory paper, all four very pale long sweeping C arcs, four round red nodes each on its own separate arc, the four content groups' approximate positions and their entire exact copy. Preserve the bottom five navigation entries. Do not distort the character. Do not replace the illustration with Persona or Arknights art.
Module treatment: make each heading a very intentional compact graphic unit. Bold angular Chinese type on a small asymmetric pale-paper tab with a sharp charcoal lower edge and a restrained vermilion cut corner. Subtle 2–4 degree direction in the heading silhouette is fine, but Chinese glyphs must remain readable and all BODY TEXT horizontal. Use offset geometry very sparingly, not stripes/noise everywhere. Tight clean heading-to-content alignment. Keep the module body open and unboxed, so typography, button and connector form one composition in negative space. There must be no enclosing card. Bright vermilion OUTLINE action buttons, straight-sided with one crisp oblique end, no capsule buttons and no solid black/red button fills. Avoid heavy large black strips and avoid giant font expansion. Lead lines should use coherent angular bends, have precise length and remain fully clear of title glyphs. Keep leading dots round and visibly on their separate arcs.
Keep all four modules equally considered; no excessive ornament, no new icons near headings, no starbursts, halftones, scratches, English microtext, module numbers or decorative codes. Preserve the generous separation from the figure.
Exact Chinese copy:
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
Bottom navigation: 首页  计划  学习室  学习库  我的
This is an exploration of cohesive SHARP MODULE DESIGN within the current app, not a whole-screen theme replacement. Preserve background arcs/lightness/figure/content. No photographic device frame, no comparison layout, no explanation labels. Output only the finished screen.

## B定向修正：移除多余背景红笔刷

Use case: precise-object-edit of an existing UI exploration.
Input image 1 is the EDIT TARGET: the sharp cut-paper header concept just generated. Input image 2 is the ORIGINAL HOMEPAGE for background/artwork reference only.
Make ONLY this correction: remove ALL of the extra decorative RED PAINT SLASHES placed on the empty background at the upper-right outer edge, far-left middle edge, left-lower edge around the teacher section, and across the bottom corners/behind the navigation. Restore those areas to the quiet warm ivory background and pale continuous curved orbital lines from input 2. Keep the original red ribbons attached to the girl's hair and clothes, and all red UI connectors/nodes/title corners/button outlines exactly.
Preserve ALL four bold angular Chinese title tabs, charcoal lower edges, slanted outline buttons, exact text, content positions, module sizes, entire figure and brushwork, four round nodes and independent pale long curves, and bottom navigation from input 1. Do not redesign, simplify or round the module titles/buttons; the purpose is to retain the expressive Persona 5 influenced MODULE language while removing the newly added decorative background paint.
No added artwork, no text edits, no new UI. Output only the same tall screen with the corrected clean background.
