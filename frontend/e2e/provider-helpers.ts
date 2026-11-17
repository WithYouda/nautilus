import type { Page, Locator } from '@playwright/test';

export async function openProviderDirectory(page: Page) {
  await page.getByRole('navigation',{name:'主导航'}).getByRole('button',{name:'我的',exact:true}).click();
  await page.getByRole('button',{name:/模型与工具/}).click();
  await page.getByRole('button',{name:'打开提供方设置'}).click();
  return page.getByRole('dialog',{name:'AI 提供方设置',exact:true});
}
export async function selectManualModel(page: Page, panel: Locator, model: string) {
  await panel.getByRole('tab',{name:'模型',exact:true}).click();
  await panel.getByRole('button',{name:'手动添加'}).click();
  const sheet=page.getByRole('dialog',{name:'添加模型'});
  await sheet.getByRole('textbox',{name:'模型 ID'}).fill(model);
  await sheet.getByRole('button',{name:'添加',exact:true}).click();
  await panel.getByRole('button',{name:`设为默认模型 ${model}`,exact:true}).click();
}
