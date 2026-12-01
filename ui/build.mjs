// Bundles src/app.ts with esbuild and inlines it into a single self-contained HTML file.
import {build} from 'esbuild';
import {mkdirSync, readFileSync, writeFileSync} from 'node:fs';

const result = await build({
  entryPoints: ['src/app.ts'],
  bundle: true,
  format: 'esm',
  platform: 'browser',
  target: 'es2022',
  minify: true,
  write: false,
  legalComments: 'none',
});
const js = result.outputFiles[0].text.replace(/<\/script/gi, '<\\/script');
const html = readFileSync('src/index.html', 'utf8').replace('/*__APP_JS__*/', () => js);
mkdirSync('dist', {recursive: true});
writeFileSync('dist/app.html', html);
console.log(`dist/app.html written (${(html.length / 1024).toFixed(1)} KiB)`);
