// Both checker hosts compare the same two rendered border boxes in viewport CSS pixels.
export function horizontalSpan(node, reference, start, end) {
  if (!node || !reference || reference.width <= 0 || reference.height <= 0 || node.height <= 0)
    return {passed:false,detail:'目标或参照元素缺失、不唯一或没有可见布局'};
  const left = (node.x-reference.x)/reference.width;
  const right = left+node.width/reference.width;
  const tolerance = Math.max(2/reference.width,.02);
  return {passed:Math.abs(left-start)<=tolerance && Math.abs(right-end)<=tolerance,
    detail:`横向起止比例为 ${left.toFixed(3)}、${right.toFixed(3)}，期望 ${start}、${end}`};
}
