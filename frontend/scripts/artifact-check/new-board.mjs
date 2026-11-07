import assert from 'node:assert/strict';
import { expect } from '@playwright/test';
import { digest, withBrowser } from './browser.mjs';
import { exerciseNewBoard } from './new-board-actions.mjs';

export async function gradeNewBoard(request) {
  const code=request.candidate, version=digest(code);
  const meta={contract:request.contract,parent_digest:request.parent_digest,candidate_digest:version};
  try {
    const spec=JSON.parse(code);
    return await withBrowser(async(page,errors)=>{
      const iframe=page.locator('#root iframe');
      const result=await exerciseNewBoard({page,iframe,frame:page.frameLocator('#root iframe'),
        mount:async()=>{
          await page.evaluate(data=>window.mountArtifact(data),{answer:'new-board',spec,digest:version});
          await expect(iframe).toHaveAttribute('data-executed','true');
        },reload:()=>page.reload(),healthy:async()=>{
          assert.equal(errors.length,0,errors[0]); await expect(page.locator('#root [role=alert]')).toHaveCount(0);
        }});
      return {...meta,...result};
    });
  } catch(error) {
    return {...meta,passed:false,steps:[],failed_step:'render',detail:String(error.message).slice(0,500)};
  }
}
