import { chromium } from 'playwright';
import { ensurePreviewServer } from '../src/browser.js';
import { compareScreenshots, contentBBox, decodePng, rectMaxDelta } from '../src/image.js';
const exe='/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome';
process.env.LD_LIBRARY_PATH='/home/liang/feedback/uid42a8691e-default-1237/runtime/chromium-libs/usr/lib/x86_64-linux-gnu';
const server=await ensurePreviewServer();
const browser=await chromium.launch({headless:true, executablePath:exe, chromiumSandbox:false, args:['--no-sandbox']});
const ctx=await browser.newContext({viewport:{width:1280,height:900},deviceScaleFactor:1});
for(const id of ['f-001','f-008','f-012','f-016','f-028','f-032','f-036','f-044']){
  const page=await ctx.newPage();
  await page.goto(`${server.baseUrl}/preview/${id}.html`, {waitUntil:'load'});
  await page.evaluate(async()=>{await document.fonts.ready; await Promise.all(Array.from(document.images).map(i=>i.complete?Promise.resolve():i.decode().catch(()=>{})));});
  await page.waitForTimeout(50);
  const ref=await page.locator('#stage-reference').screenshot();
  const refBox=contentBBox(decodePng(ref));
  console.log('===',id,'refBox',refBox);
  for(const mode of ['external','fragment','inline']){
    const buf=await page.locator(`#stage-${mode}`).screenshot();
    const m=compareScreenshots(buf,ref,{x:20,y:218,width:360,height:66});
    console.log(mode, 'outline',m.outlineConsistency,'legend',m.legendConsistency,'box',m.contentBBox,'delta', rectMaxDelta(m.contentBBox,refBox));
  }
  await page.close();
}
await browser.close();
await server.close();
