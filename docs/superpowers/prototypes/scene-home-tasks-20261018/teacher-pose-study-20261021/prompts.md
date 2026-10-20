# 持书讲解姿态稿 · 实际提示词

使用内置 image_gen。第一轮生成单张姿态；第二轮仅尝试改善右手与画布边缘的留白。没有生成中间帧、其他姿态或交互代码。

## 姿态生成

Use case: identity-preserve character pose study.
Input image is the sole CHARACTER IDENTITY AND ART-STYLE REFERENCE: the existing woman used in a Chinese learning app.
Create ONE static upper-body pose concept of this SAME woman in a "holding a book and explaining" gesture, on a genuinely transparent background. This is a single illustration for reviewing the pose, not an animation sheet or an interface.

Preserve her recognizable face, young adult appearance, black hair with the same bun and small white flower with red center, long angular hair, ivory blouse, teal/navy clothing, and restrained red ribbons. Preserve the existing sharp two-dimensional geometric illustration language: broad flat polygonal planes, crisp angled contours, pointed folds and hair tips, no painterly brushwork, no photorealism and no 3D render.

Pose and framing: centered waist-up / upper-body portrait, head gently turned into a near-frontal three-quarter view looking toward the viewer. Relaxed shoulders, attentive composed expression with a very slight friendly smile. Her left hand supports an open book at lower chest level, with a believable grip and natural page angle. Her right forearm is gently raised to the side with an open, relaxed palm facing slightly upward, as if explaining a point. Keep both hands, both shoulders and the complete book clearly inside the canvas with comfortable transparent margins. The gesture should feel calm, approachable and intelligent rather than theatrical or commanding.

The book should be a simple slim ivory book with a subdued teal cover; a few restrained abstract diagram lines on the open pages are sufficient, with no readable text or invented symbols. Ensure clear separation between the book, fingers, sleeve and raised hand. Preserve the character's existing costume; no glasses, academic hat, jewelry, staff or other new accessories. Keep the hair and ribbons from covering her face, hands or book.

Output one polished static character study only, with a transparent background. No UI, labels, comparison panels, extra poses, motion trails, decorative background, shadow plate or crop at the hands.

## 边界留白定向修正

Use case: precise-object-edit. Correct the framing of this ONE static character pose study.
Keep the exact same woman, recognizable face, expression, hairstyle, white flower, geometric ivory/teal clothes, open book, holding hand and gently raised explanatory palm.
The raised right hand currently reaches the right edge. Reframe the complete illustration slightly smaller within a transparent canvas so BOTH hands, all fingertips, shoulders, sleeves, hair and ribbons have comfortable clear margins. Show the entire raised hand naturally with no clipped finger tips. Leave approximately 7% transparent margin at each side and above the hair. Retain the intentional waist-up crop at the lower edge, with a small transparent margin below its silhouette.
Do not redesign the pose or the book, change facial features, change costume, add objects or generate extra views. Preserve sharp 2D geometric planes and the existing colors. No background, no text, no UI, no animation frames. Output only this single corrected pose on a genuinely transparent background.
