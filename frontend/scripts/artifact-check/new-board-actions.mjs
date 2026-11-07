// N05. Compare the visible board at each step. CSS-only pieces, filled/outline
// glyphs, nested spans and SVGs all go through the same rendered-pixel test.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { expect } from '@playwright/test';

const { PNG } = createRequire(import.meta.url)('playwright-core/lib/utilsBundle');
const cellsSelector = 'button,[role=button],[role=gridcell]';
const side = 24;

async function geometry(frame) {
  const rows = await frame.locator('body').evaluate((_, selector) => {
    const elements = [...document.querySelectorAll(selector)];
    const units = elements.map((el,i) => {
      const r = el.getBoundingClientRect(), css = getComputedStyle(el);
      if (!r.width || !r.height || css.visibility === 'hidden') return null;
      // A gridcell wrapping a real button describes one square, not two.
      if (elements.some(other => other !== el && el.contains(other))) return null;
      return {i,x:r.x,y:r.y,w:r.width,h:r.height};
    }).filter(Boolean).sort((a,b) => a.y+a.h/2-b.y-b.h/2 || a.x-b.x);
    const groups = [];
    for (const el of units) {
      const row = groups.at(-1);
      if (row && Math.abs(el.y+el.h/2-row[0].y-row[0].h/2) < 3) row.push(el);
      else groups.push([el]);
    }
    return groups.filter(row => row.length === 8).map(row=>row.sort((a,b)=>a.x-b.x));
  }, cellsSelector);
  assert.equal(rows.length,8,'未找到八行各八个独立可操作单元');
  for (const row of rows) for (let c=0;c<8;c++) {
    assert.ok(Math.abs(row[c].x+row[c].w/2-rows[0][c].x-rows[0][c].w/2)<3,'棋盘列未对齐');
  }
  return rows.flat();
}

function median(values) {
  values.sort((a,b)=>a-b);
  return values[Math.floor(values.length/2)];
}
function observedMoves(empty,current) {
  // Removing the parity group's common color shift tolerates a theme/turn
  // change across all empty squares; hashing raw DOM or CSS would not.
  const delta=current.map((cell,i)=>cell.map((v,j)=>v-empty[i][j]));
  const moves=[];
  for(let parity=0;parity<2;parity++) {
    const ids=delta.map((_,i)=>i).filter(i=>(Math.floor(i/8)+i%8)%2===parity);
    const common=Array.from(delta[0],(_,j)=>median(ids.map(i=>delta[i][j])));
    for(const i of ids) {
      let visible=0;
      for(let j=0;j<common.length;j+=3) {
        const diff=Math.max(...[0,1,2].map(k=>Math.abs(delta[i][j+k]-common[j+k])));
        if(diff>24) visible++;
      }
      if(visible/(side*side) >= .015) moves.push(i);
    }
  }
  return moves.sort((a,b)=>a-b);
}

export async function exerciseNewBoard({page, frame, iframe, mount, reload, healthy, touch}) {
  const steps=[];
  let stage='empty_grid_and_controls';
  try {
    await mount();
    const units = () => frame.locator(cellsSelector);
    const undo=frame.getByRole('button',{name:'撤销',exact:true});
    const reset=frame.getByRole('button',{name:'重新开始',exact:true});
    async function capture() {
      await healthy();
      const rects=await geometry(frame);
      await frame.locator('body').evaluate(body=>body.ownerDocument.activeElement?.blur?.());
      await page.mouse.move(0,0);
      const image=PNG.sync.read(await iframe.screenshot({animations:'disabled',caret:'hide',scale:'css'}));
      const viewport=await frame.locator('body').evaluate(()=>[innerWidth,innerHeight]);
      const scaleX=image.width/viewport[0], scaleY=image.height/viewport[1];
      return rects.map(rect=>{
        const colors=[];
        for(let y=0;y<side;y++) for(let x=0;x<side;x++) {
          const px=Math.floor((rect.x+(.12+.76*(x+.5)/side)*rect.w)*scaleX);
          const py=Math.floor((rect.y+(.12+.76*(y+.5)/side)*rect.h)*scaleY);
          assert.ok(px>=0 && px<image.width && py>=0 && py<image.height,'棋盘格超出可见作品');
          const j=(py*image.width+px)*4;
          colors.push(image.data[j],image.data[j+1],image.data[j+2]);
        }
        return colors;
      });
    }
    const empty=await capture();
    async function requireMoves(ids) {
      let after;
      await expect.poll(async()=>{
        after=await capture();
        return observedMoves(empty,after);
      },{timeout:4000}).toEqual(ids.toSorted((a,b)=>a-b));
      return after;
    }
    async function play(index,keyboard=false) {
      const rect=(await geometry(frame))[index], control=units().nth(rect.i);
      if (keyboard) { await control.focus(); await control.press('Enter'); }
      else {
        await control.scrollIntoViewIfNeeded();
        const box=await control.boundingBox();
        assert.ok(box?.width);
        const x=box.x+box.width/2, y=box.y+box.height/2;
        if (touch) await touch(x,y); else await page.mouse.click(x,y);
      }
    }
    await expect(undo).toBeVisible(); await expect(reset).toBeVisible();
    await expect(frame.locator('input:not([type=hidden]):not([type=button]):not([type=submit]),textarea,[contenteditable=true]')).toHaveCount(0);
    steps.push(stage);
    const a=10,b=29,c=51,d=19;
    stage='first_move_and_occupied_square';
    await play(a,true); const black=(await requireMoves([a]))[a];
    await play(a); await requireMoves([a]); steps.push(stage);
    stage='alternate_colors';
    await play(b); const pair=await requireMoves([a,b]); steps.push(stage);
    stage='reload_and_next_turn';
    await reload(); await mount(); await requireMoves([a,b]);
    await play(c); const trio=await requireMoves([a,b,c]); steps.push(stage);
    stage='undo_and_replay';
    await undo.click(); await requireMoves([a,b]);
    await play(d); const replay=await requireMoves([a,b,d]); steps.push(stage);
    stage='reset_all_and_black_first';
    await reset.click(); await requireMoves([]);
    await play(b); const swappedBlack=(await requireMoves([b]))[b]; steps.push(stage);
    stage='same_square_opposite_color';
    await play(a); const white=(await requireMoves([a,b]))[a];
    const luma = rgb => {
      let sum=0;
      for(let j=0;j<rgb.length;j+=3)sum+=(rgb[j]*.2126+rgb[j+1]*.7152+rgb[j+2]*.0722)/(side*side);
      return sum;
    };
    // Both positions are played once by each side, with the same background.
    assert.ok(luma(white)-luma(black)>1.5 && luma(pair[b])-luma(swappedBlack)>1.5,
      '同一格两种棋子没有可判定的先黑后白亮度差');
    // C and D have the same even parity as A: compare ink relative to their
    // own empty backgrounds to check the restored and undone next player.
    const ink=(sample,index)=>luma(sample)-luma(empty[index]);
    for(const [sample,index] of [[trio[c],c],[replay[d],d]]) {
      assert.ok(Math.abs(ink(sample,index)-ink(black,a))<Math.abs(ink(sample,index)-ink(white,a)),
        '刷新或撤销后的下一枚棋子不是黑色');
    }
    steps.push(stage);
    stage='empty_reload';
    await reset.click(); await requireMoves([]);
    await reload(); await mount(); await requireMoves([]); steps.push(stage);
    return {passed:true,steps};
  } catch(error) {
    return {passed:false,steps,failed_step:stage,detail:String(error.message).slice(0,550)};
  }
}
