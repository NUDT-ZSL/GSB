import { readFile } from 'node:fs/promises';
import { compareScreenshots, decodePng, maskAgreement } from '../src/image.js';
const a=await readFile('/tmp/frag.png'); const b=await readFile('/tmp/ref.png');
console.log(compareScreenshots(a,b,{x:20,y:218,width:360,height:66}));
const ar=decodePng(a), br=decodePng(b);
console.log(ar.width,ar.height,br.width,br.height);
console.log('legend',maskAgreement(ar,br,{x:20,y:218,width:360,height:66},7));
console.log('legend0',maskAgreement(ar,br,{x:0,y:0,width:400,height:300},7));
