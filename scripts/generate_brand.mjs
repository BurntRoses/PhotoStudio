/** Generate every application mark from brand-mark.svg. Requires Playwright. */
import fs from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {execFileSync} from 'node:child_process';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const {chromium}=await import(process.env.PHOTOSTUDIO_PLAYWRIGHT_MODULE?pathToFileURL(process.env.PHOTOSTUDIO_PLAYWRIGHT_MODULE).href:'playwright');
const asset=path.join(root,'apps/studio-web/assets');
const source=await fs.readFile(path.join(asset,'brand-mark.svg'),'utf8');
const body=source.slice(source.indexOf('>')+1,source.lastIndexOf('</svg>'));
const icon=`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" fill="none"><rect width="64" height="64" rx="14" fill="#202329"/>${body}</svg>\n`;
await fs.writeFile(path.join(asset,'app-icon.svg'),icon);
const index=path.join(root,'apps/studio-web/index.html');
const html=await fs.readFile(index,'utf8');
await fs.writeFile(index,html.replace(/<symbol id="aperture"[\s\S]*?<\/symbol>/,`<symbol id="aperture" viewBox="0 0 64 64" fill="none">${body}</symbol>`));
const browser=await chromium.launch({headless:true});
try{
 const page=await browser.newPage({viewport:{width:1024,height:1024},deviceScaleFactor:1});
 await page.setContent(`<style>*{margin:0}body{background:transparent}svg{width:100vw;height:100vh}</style>${icon}`);
 for(const size of [16,20,32,48,64,128,192,256,512,1024]){
  await page.setViewportSize({width:size,height:size});
  await page.screenshot({path:path.join(asset,`icon-${size}.png`),omitBackground:true});
 }
}finally{await browser.close()}
execFileSync(process.env.PHOTOSTUDIO_PYTHON||path.join(root,'.venv/bin/python'),['-c',`from PIL import Image; from pathlib import Path; p=Path(${JSON.stringify(root)}); im=Image.open(p/'apps/studio-web/assets/icon-1024.png'); im.save(p/'apps/desktop/PhotoStudio.icns'); im.save(p/'apps/desktop/PhotoStudio.ico',sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])`]);
console.log('Generated web and desktop icons from brand-mark.svg');
