# 极简人物与书本修正 · 实际提示词

使用内置 image_gen，单次生成。输入1为作者提供的《深色长发汉服少女三视图.png》，作为人物、面部、服装和配色的优先依据；输入2为上一版姿态，仅参考持书与抬手的动作关系。

Use case: identity-preserve correction of a single character pose illustration.
INPUT 1 is the USER'S AUTHORITATIVE THREE-VIEW CHARACTER REFERENCE. Match its identity, simplified face, costume and muted colors.
INPUT 2 is the REJECTED pose attempt. Use ONLY the broad idea of an upper-body woman holding an open book and raising the other hand to explain. Its detailed anime face, malformed book, oversized flower/bow and saturated clothing are mistakes and must NOT be preserved.

Create ONE corrected static waist-up "holding a book and explaining" pose on a genuinely TRANSPARENT background.

Highest priority — MINIMAL CHARACTER:
The face is a simple featureless warm skin-colored shape, like the user's three-view sheet: NO drawn eyes, NO pupils, NO eyelashes, NO eyebrows, NO nose detail, NO mouth or lips, NO makeup, NO elaborate facial shading. Communicate orientation only through head silhouette, bangs, neck and body direction. Head near frontal with a gentle three-quarter turn.
Preserve dark long hair, the high partially tied bun, SMALL pale hair ornaments, and muted blue-grey/rust ribbons from input 1. Costume follows input 1: ivory crossed collar and wide sleeves, desaturated blue-grey outer fabric, dark muted teal waist band, thin rust-colored waist cords. No giant bright red waist bow and no saturated cyan. Use restrained large color planes with clean, slightly angular/geometric silhouettes, very little internal detailing; no noisy tessellation, no shiny rendered skin, no ornate jewelry. Keep the visual simplicity of the reference. Do not make a polished detailed anime face.

Highest priority — A PHYSICALLY COHERENT SINGLE BOOK:
Show ONE slim open book held horizontally at lower chest level, tilted gently upward so the viewer sees BOTH blank ivory pages. The two pages meet along ONE clear central gutter in a shallow V. There is ONE thin muted teal cover beneath them, with a small consistent page thickness. Both halves obey the SAME perspective and meet at one spine. No separate floating slab, no duplicate cover, no third page plane, no extra book. No geometric diagrams, typography, symbols or decorations on the pages.
One hand supports the book FROM UNDERNEATH near its center of mass/spine, with a simple anatomically plausible palm and fingers wrapping naturally below the lower edge. Keep hand and paper clearly separated; no fingers passing through the book, no melted wrist, no levitating pages. The opposite forearm is gently raised, with an open relaxed palm in an explanatory gesture.

Composition: centered upper-body illustration. Include the whole book, both shoulders, sleeves, both hands and every fingertip with at least 8% transparent margin at left and right. Keep the figure and hands compact enough to fit comfortably; do not extend the explanatory hand toward the edge. The waist-up lower crop is intentional. Keep the background completely transparent. No UI, captions, alternate poses, motion frames or new accessories.
This is a single restrained pose study for a learning app, with a faceless minimal character matching the user's reference and a simple correctly constructed open book.
