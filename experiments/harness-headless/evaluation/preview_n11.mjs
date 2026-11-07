// Build a local review copy of one saved, synthetic board in the actual renderer.
import {readFile, writeFile} from 'node:fs/promises';
import {bundle,digest} from '../../../frontend/scripts/artifact-check/browser.mjs';
const [input,output]=process.argv.slice(2);
if (!input || !output) throw Error('Expected a saved N11 candidate JSON and output HTML path');
const code=await readFile(input,'utf8'), version=digest(code);
const assets=await bundle();
const definition=JSON.stringify({answer:'n11-'+version,spec:JSON.parse(code),digest:version}).replaceAll('<','\\u003c');
const script=assets['/host.js'][1].replaceAll(/<\/script/gi,'<\\/script');
const html='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'+
  '<title>恢复后的棋盘</title><style>body{margin:0;background:white}main{max-width:640px;margin:0 auto}'+assets['/style.css'][1]+
  '</style><main id="root"></main><script type="application/json" id="work">'+definition+'</script><script type="module">'+script+
  '\nwindow.mountArtifact(JSON.parse(document.getElementById("work").textContent));</script></html>';
await writeFile(output,html);
