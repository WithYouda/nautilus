import type { Page, Locator } from '@playwright/test';

export async function openProviderDirectory(page: Page) {
  await page.getByRole('navigation',{name:'主导航'}).getByRole('button',{name:'我的',exact:true}).click();
  await page.getByRole('button',{name:'设置',exact:true}).click();
  await page.getByRole('button',{name:'AI 提供方',exact:true}).click();
  return page.getByRole('dialog',{name:'AI 提供方设置',exact:true});
}
export async function selectManualModel(page: Page, panel: Locator, model: string) {
  await panel.getByRole('tab',{name:'模型',exact:true}).click();
  await panel.getByRole('button',{name:'添加新模型'}).click();
  const sheet=page.getByRole('dialog',{name:'添加模型'});
  await sheet.getByRole('textbox',{name:'模型 ID'}).fill(model);
  await sheet.getByRole('button',{name:'添加',exact:true}).click();
  await panel.getByRole('tab',{name:'配置',exact:true}).click();
  await panel.getByRole('combobox',{name:'默认模型',exact:true}).click();
  await page.getByRole('option',{name:model,exact:true}).click();
}
