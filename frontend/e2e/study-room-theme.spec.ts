import {expect,test} from '@playwright/test';
import {authorize} from './fact-helpers';

test('study theme keeps the full-size animated glyph and persists reading preferences', async ({page}) => {
  await page.setViewportSize({width:393,height:873});
  await authorize(page);
  const openTheme=async()=>{
    await page.getByRole('button',{name:'打开设置',exact:true}).click();
    await page.getByRole('button',{name:'主题',exact:true}).click();
  };
  await openTheme();
  const theme=page.locator('.room-theme-screen');
  await theme.getByRole('button',{name:'字体排版',exact:true}).click();
  await theme.getByRole('button',{name:'大号',exact:true}).click();
  await theme.getByRole('button',{name:'动效',exact:true}).click();
  await theme.getByRole('button',{name:/DeepSeek/}).click();
  const glyph=theme.locator('.prev-think-pill thinking-glyph[data-model="deepseek"]');
  await expect(glyph.locator('svg')).toHaveCSS('width','38px');
  await expect(glyph.locator('svg path').first()).toBeAttached();
  await page.reload();
  await openTheme();
  await theme.getByRole('button',{name:'字体排版',exact:true}).click();
  await expect(theme.getByRole('slider',{name:'字体大小'})).toHaveValue('20');
  await theme.getByRole('button',{name:'恢复默认',exact:true}).click();
  await expect(theme.getByRole('slider',{name:'字体大小'})).toHaveValue('16');
});
