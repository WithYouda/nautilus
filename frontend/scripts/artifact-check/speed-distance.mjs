// Grade the published pixels against the visible ruler. CSS, SVG and canvas bars are all eligible.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { expect } from '@playwright/test';
import { digest, withBrowser } from './browser.mjs';

const { PNG } = createRequire(import.meta.url)('playwright-core/lib/utilsBundle');

async function readRulers(body, contract) {
  return body.evaluate((root,contract) => {
    const bounds = root.getBoundingClientRect();
    const ticks = [];
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const text = walker.currentNode;
      const match = /^\s*([08])\s*(?:米|m)?\s*$/i.exec(text.textContent);
      if (!match || !text.parentElement?.checkVisibility()) continue;
      const range = document.createRange();
      const i = text.textContent.indexOf(match[1]);
      range.setStart(text,i);
      range.setEnd(text,i+1);
      const rect = range.getBoundingClientRect();
      if (rect.width && rect.height) ticks.push({n:Number(match[1]),x:rect.x+rect.width/2-bounds.x,
        y:rect.y+rect.height/2-bounds.y});
    }
    return ticks.filter(t=>t.n===0).flatMap(zero => ticks.filter(t => t.n===8 &&
      Math.abs(t.y-zero.y)<8 && t.x-zero.x>=(contract.endsWith("-v1") ? bounds.width*.30 : 32)).map(end => ({left:zero.x,right:end.x})));
  },contract);
}

function changedInk(image, base, x, y, color) {
  const i = (image.width*y+x)*4;
  const [r,g,b] = image.data.subarray(i,i+3);
  const different = Math.abs(r-base.data[i])+Math.abs(g-base.data[i+1])+Math.abs(b-base.data[i+2])>42;
  return different && (color==='blue' ? b-r>22 && b-g>4 : r-b>22 && r-g>12);
}

export function measureBars(shots, rulers) {
  const base = shots[0];
  assert.ok(rulers.length,'未观察到同一行的 0 米和 8 米刻度');
  for (const image of Object.values(shots)) assert.equal(image.width,base.width,'标尺所在画面宽度发生变化');
  for (const axis of rulers) {
    const fullWidth = axis.right-axis.left;
    const tolerance = Math.max(5,fullWidth*.035);
    const measured = {};
    for (const [color,seconds] of [['blue',1],['red',2]]) {
      const limit = Math.min(...Object.values(shots).map(image => image.height));
      for (let y=0;y<limit;y++) {
        const lengths = [];
        for (const speed of [1,2,4]) {
          let first = -1, last = -1, count = 0;
          for (let x=Math.max(0,Math.floor(axis.left-tolerance));x<Math.min(base.width,axis.right+tolerance+1);x++) {
            if (!changedInk(shots[speed],base,x,y,color)) continue;
            if (first<0) first=x;
            last=x; count++;
          }
          const expected = fullWidth*speed*seconds/8;
          if (first<0 || Math.abs(first-axis.left)>tolerance || Math.abs(last-(axis.left+expected))>tolerance ||
              count<expected*.68) break;
          lengths.push(last-first+1);
        }
        if (lengths.length===3) { measured[color]={y,width_px:lengths}; break; }
      }
    }
    if (measured.blue && measured.red && Math.abs(measured.blue.y-measured.red.y)>2)
      return {ruler_px:Math.round(fullWidth),speeds:[1,2,4],...measured};
  }
  throw Error('实际蓝条与红条未按同一把 0–8 米标尺显示 v 和 2v');
}

export async function gradeSpeedDistance(request) {
  const version = digest(request.candidate);
  const result = {contract:request.contract,candidate_digest:version,parent_digest:request.parent ? digest(request.parent) : null,steps:[]};
  let stage = 'render';
  try {
    return await withBrowser(async (page,errors) => {
      await page.evaluate(data => window.mountArtifact(data), {
        answer:'speed-distance',spec:JSON.parse(request.candidate),digest:version});
      const frame = page.frameLocator('iframe'), body = frame.locator('body');
      const slider = frame.getByRole('slider');
      await expect(slider).toBeVisible();
      const shots = {};
      let rulers;
      const settled = request.contract === 'N09/speed-distance-v3';
      async function observe(v) {
        stage = 'read_speed_'+v;
        await expect.poll(async () => slider.evaluate(el => String(el.value ?? el.getAttribute('aria-valuenow')))).toBe(String(v));
        for (const t of [1,2]) {
          const reading = new RegExp(t+'\\s*秒\\s*[:：]\\s*'+(v*t)+'(?:\\.0+)?\\s*(?:米|m)');
          await expect.poll(() => body.innerText()).toMatch(reading);
        }
        if (settled) {
          await body.evaluate(async root => {
            await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            const running = root.getAnimations({subtree:true}).filter(a =>
              Number.isFinite(a.effect?.getTiming().iterations) && a.playState === 'running');
            if (running.length) await Promise.race([Promise.allSettled(running.map(a => a.finished)),
              new Promise(resolve => setTimeout(resolve,1200))]);
            await new Promise(requestAnimationFrame);
          });
        }
        const pixels = await body.screenshot({animations:settled ? 'allow' : 'disabled'});
        shots[v] = PNG.sync.read(pixels);
        if (v===2) {
          result.preview_png = pixels.toString('base64');
          rulers = await readRulers(body,request.contract);
          result.rulers = rulers;
        } else if (settled) {
          const current = await readRulers(body,request.contract);
          rulers = rulers.filter(initial => current.some(r =>
            Math.abs(r.left-initial.left)<=2 && Math.abs(r.right-initial.right)<=2));
        }
        assert.equal(errors.length,0,errors[0]);
        result.steps.push(stage);
      }
      await observe(2);
      await slider.scrollIntoViewIfNeeded();
      const b = await slider.boundingBox();
      assert.ok(b && b.width>b.height,'滑块未提供水平操作区域');
      const y = b.y+b.height/2, left=b.x+2, right=b.x+b.width-2;
      await page.mouse.click(left,y);
      await observe(0);
      await page.mouse.move(left,y);
      await page.mouse.down();
      await page.mouse.move(right,y,{steps:8});
      await page.mouse.up();
      await observe(4);
      await page.mouse.click(b.x+b.width*.25,y);
      await observe(1);
      stage = 'ruler_and_rendered_distances';
      result.measurement = measureBars(shots,rulers);
      result.steps.push(stage);
      return {...result,passed:true};
    });
  } catch(error) {
    return {...result,passed:false,failed_step:stage,detail:String(error.message).slice(0,600)};
  }
}
