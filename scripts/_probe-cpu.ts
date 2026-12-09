import { readFile } from 'node:fs/promises';
import { compareScreenshots, decodePng, contentBBox, cropRaster, compareRasters } from '../src/image.js';
const a=await readFile('/tmp/frag.png'); const b=await readFile('/tmp/ref.png');
const ar=decodePng(a), br=decodePng(b);
let t=Date.now(); for(let i=0;i<500;i++) compareScreenshots(a,b,{x:20,y:218,width:360,height:66}); console.log('compareScreenshots500',Date.now()-t);
t=Date.now(); for(let i=0;i<500;i++){const x=cropRaster(ar,0,0,400,300); const y=cropRaster(ar,100,100,400,300); compareRasters(x,br,{x:20,y:218,width:360,height:66}); contentBBox(x);} console.log('crop+compare500',Date.now()-t);
