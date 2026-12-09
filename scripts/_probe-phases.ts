import { chromium } from 'playwright';
import { startStaticServer } from '../src/server.js';
import { decodePng, cropRaster, compareRasters, contentBBox } from '../src/image.js';
process.env.LD_LIBRARY_PATH='/home/liang/feedback/uid42a8691e-default-1237/runtime/chromium-libs/usr/lib/x86_64-linux-gnu';
const dist='work/perf/scale3/dist';
const server=await startStaticServer(dist,0);
const b=await chromium.launch({headless:true,executablePath:'/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',chromiumSandbox:false,args:['--no-sandbox']});
const ctx=await b.newContext({viewport:{width:1280,height:900}});
const ids=Array.from({length:24},(_,i)=>`s-${String(i+1).padStart(3,'0')}`);
let tGoto=0,tShot=0,tMetric=0;
for(const conc of [4,8]){
 const pages=await Promise.all(Array.from({length:conc},()=>ctx.newPage()));
 const t=Date.now(); let cur=0;
 await Promise.all(pages.map(async p=>{while(true){const i=cur++; if(i>=ids.length)return; const id=ids[i]!;
   const t0=Date.now(); await p.goto(`${server.baseUrl}/preview/${id}-audit.html`,{waitUntil:'load'}); tGoto+=Date.now()-t0;
   const t1=Date.now(); const buf=await p.locator('#audit-grid').screenshot(); tShot+=Date.now()-t1;
   const t2=Date.now(); const grid=decodePng(buf); const ref=cropRaster(grid,0,0,400,300); contentBBox(ref); for(const off of [[408,0],[0,308],[408,308]]){const act=cropRaster(grid,off[0]!,off[1]!,400,300); compareRasters(act,ref,{x:20,y:218,width:360,height:66});} tMetric+=Date.now()-t2;
 }}));
 console.log('conc',conc,'total',Date.now()-t,'goto',tGoto,'shot',tShot,'metric',tMetric);
 await Promise.all(pages.map(p=>p.close()));
 tGoto=tShot=tMetric=0;
}
await b.close(); await server.close();
