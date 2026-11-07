// Supplemental N08 grader. Follow a visibly moving marker and its mathematical
// trajectory; static reference dots, renamed DOM nodes and chart margins are allowed.
import assert from 'node:assert/strict';
import { expect } from '@playwright/test';

const near = (a, b, tolerance=.014) => a.style === b.style &&
  Math.abs(a.x-b.x) <= tolerance && Math.abs(a.y-b.y) <= tolerance;
function parabola(start,end,i) {
  return {style:start.style,x:start.x+(end.x-start.x)*i/4,y:start.y+(end.y-start.y)*i*i/16};
}
export function squareLabel(x) {
  return new RegExp(String.raw`\b(?<axis>[a-z])\s*=\s*${x}(?![.\d]).{0,30}?(?:y|平方(?:值)?|\k<axis>\s*(?:²|\^2|的平方|平方))\s*=\s*${x*x}(?![.\d])`, 'i');
}

export function curveObservation(frame, equivalentLabels = false) {
  const samples = [];
  let endpoints;
  return async x => {
    const expr = equivalentLabels ? squareLabel(x) : new RegExp('x\\s*=\\s*'+x+'(?![.\\d]).{0,30}?(?:y|x\\s*(?:²|\\^2|的平方|平方))\\s*=\\s*'+x*x+'(?![.\\d])','i');
    await expect.poll(async () => (await frame.locator('output,[role=status],[aria-live],p,span')
      .allInnerTexts()).some(text => text.length < 180 && expr.test(text))).toBeTruthy();
    const svg = frame.locator('svg').filter({has:frame.locator('path,polyline')}).first();
    await expect(svg).toBeVisible();
    await svg.evaluate(async chart => {
      // SVG geometry transitions may trail the textual coordinate. Observe the
      // settled point, while a permanently moving unrelated decoration stays bounded.
      await new Promise(requestAnimationFrame);
      const animations = [...chart.querySelectorAll('circle,ellipse')].flatMap(el => el.getAnimations())
        .filter(a => Number.isFinite(a.effect?.getTiming().iterations));
      if (animations.length) await Promise.race([Promise.allSettled(animations.map(a => a.finished)),
        new Promise(done => setTimeout(done, 1000))]);
    });
    const marks = await svg.evaluate(chart => {
      const box = chart.getBoundingClientRect();
      return [...chart.querySelectorAll('circle,ellipse')].map(el => {
        const r=el.getBoundingClientRect(),css=getComputedStyle(el);
        return {x:(r.x+r.width/2-box.x)/box.width,y:(r.y+r.height/2-box.y)/box.height,
          style:[css.fill,css.stroke,Math.round(r.width),Math.round(r.height)].join('|'),
          visible: r.width > 0 && r.height > 0 && css.visibility === 'visible' && Number(css.opacity) > 0};
      }).filter(p => p.visible);
    });
    assert.ok(marks.length, '没有可观测的曲线标记');
    if (!endpoints) {
      samples[x] = marks;
      if (x !== 4) return;
      for (const start of samples[0]) {
        for (const end of samples[4]) {
          if (start.style !== end.style || end.x-start.x < .2 || start.y-end.y < .15) continue;
          // An unchanging chart of five static dots cannot satisfy this check.
          const traveled = samples.every((current,i) => {
            const expected=parabola(start,end,i);
            return current.some(p=>near(p,expected,.03)) &&
              !samples[(i+1)%5].some(p=>near(p,expected,.03));
          });
          if (traveled) { endpoints = [start,end]; break; }
        }
        if (endpoints) break;
      }
      assert.ok(endpoints, '未观察到随横坐标移动且纵坐标为平方值的标记');
    }
    const expected = parabola(endpoints[0],endpoints[1],x);
    assert.ok(marks.some(p=>near(p,expected,.03)), '图上没有对应的当前点');
    // Leave room for multiple gray reference dots but reject a stale active marker.
    assert.ok(!marks.some(p => [0,1,2,3,4].some(i => i !== x && near(p,parabola(endpoints[0],endpoints[1],i),.03))),
      '旧点仍以当前点样式显示');
  };
}
