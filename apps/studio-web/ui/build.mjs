import { build } from 'vite';
import { fileURLToPath } from 'node:url';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { createRequire } from 'node:module';

// Commit the self-contained browser runtime: the local engine needs no Node,
// package server or CDN at launch. Rebuild after changing entry.js/dependencies.
await build({
  root: fileURLToPath(new URL('..', import.meta.url)),
  configFile: false,
  plugins: [{
    name: 'runtime-licenses',
    async generateBundle(_, bundle) {
      for(const chunk of Object.values(bundle))if(chunk.type==='chunk')chunk.code=chunk.code.replace(/^[ \t]+$/gm,'');
      const packages=new Map();
      const supplements=JSON.parse(await readFile(new URL('./license-supplements.json',import.meta.url),'utf8'));
      for(const chunk of Object.values(bundle)) for(const [id, info] of Object.entries(chunk.modules||{})) {
        if(!id.includes('/node_modules/')||!info.renderedLength)continue;
        let directory=path.dirname(id);
        while(directory.includes('/node_modules/')) {
          try {
            const manifest=JSON.parse(await readFile(path.join(directory,'package.json'),'utf8'));
            if(!manifest.name||!manifest.version){directory=path.dirname(directory);continue;}
            const key=`${manifest.name}@${manifest.version}`;
            if(!packages.has(key)) {
              const files=(await readdir(directory)).filter(name=>/^licen[cs]e(?:\.|$)/i.test(name));
              const supplement=supplements.find(p=>`${p.name}@${p.version}`===key);
              if(!files.length&&!supplement)throw new Error(`Missing license for ${key}`);
              const license=(files.length?(await Promise.all(files.map(name=>readFile(path.join(directory,name),'utf8')))).join('\n'):supplement.text).replace(/\r\n/g,'\n');
              packages.set(key,{name:manifest.name,version:manifest.version,license:manifest.license,text:license});
            }
            break;
          } catch(error) { if(error.code!=='ENOENT')throw error; }
          directory=path.dirname(directory);
        }
      }
      const sorted=[...packages.values()].sort((a,b)=>a.name.localeCompare(b.name));
      this.emitFile({type:'asset',fileName:'prescription-ui.LICENSES.txt',source:sorted.map(p=>`${p.name}@${p.version} (${p.license})\n${p.text}`).join('\n\n---\n\n')});
      await writeFile(new URL('./runtime-packages.json',import.meta.url),JSON.stringify(sorted.map(({text,...p})=>p),null,2)+'\n');
    },
  }],
  build: {
    outDir: 'src/vendor', emptyOutDir: false, minify: true,
    lib: { entry: fileURLToPath(new URL('./entry.js', import.meta.url)), formats: ['es'], fileName: () => 'prescription-ui.js', cssFileName: 'prescription-ui' },
    rolldownOptions: {
      onwarn(warning, warn) { if(warning.code!=='MODULE_LEVEL_DIRECTIVE')warn(warning); },
      output: { comments: { legal: true } },
    },
  },
  define: { 'process.env.NODE_ENV': '"production"' },
});

// Keep original, compiled Radix rules only for the components this product runs.
// Vite already owns PostCSS; no second CSS toolchain or hand-drawn substitutes.
const postcss = createRequire(import.meta.resolve('vite'))('postcss');
const cssFile = new URL('../src/vendor/prescription-ui.css', import.meta.url);
const css = postcss.parse(await readFile(cssFile, 'utf8'));
const used = /\.(?:radix-themes|dark(?:-theme)?|light(?:-theme)?|rt-(?:reset|BaseCard|BaseMenu\w*|Card|SegmentedControl\w*|Select\w*|DropdownMenu\w*|Popover\w*|ScrollArea\w*|PopperContent|Portal))\b/;
css.walkRules(rule => {
  if (rule.parent.type === 'atrule' && /keyframes$/.test(rule.parent.name)) return;
  if (!used.test(rule.selector)) rule.remove();
});
css.walkAtRules(rule => { if (rule.nodes && !rule.nodes.length) rule.remove(); });
await writeFile(cssFile, css.toString());
console.log(`Radix component CSS: ${(Buffer.byteLength(css.toString()) / 1000).toFixed(2)} kB`);
