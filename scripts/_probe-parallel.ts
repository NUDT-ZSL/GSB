import { chromium } from 'playwright';
import { startStaticServer } from '../src/server.js';
process.env.LD_LIBRARY_PATH='/home/liang/feedback/uid42a8691e-default-1237/runtime/chromium-libs/usr/lib/x86_64-linux-gnu';
const dist=process.argv[2]!;
const server=await startStaticServer(dist,0);
const b=await chromium.launch({headless:true,executablePath:'/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',chromiumSandbox:false,args:['--no-sandbox']});
const ctx=await b.newContext({viewport:{width:1280,height:900}});
const files=process.argv[3]!.split(',');
for(const conc of [4,8,16]){
 const pages=await Promise.all(Array.from({length:conc},()=>ctx.newPage()));
 const t=Date.now(); let cur=0;
 await Promise.all(pages.map(async p=>{while(true){const i=cur++;if(i>=files.length)return; await p.goto(`${server.baseUrl}/${files[i]}`,{waitUntil:'load'});}}));
 console.log('conc',conc,'ms',Date.now()-t,'pages',files.length);
 await Promise.all(pages.map(p=>p.close()));
}
await b.close(); await server.close();
