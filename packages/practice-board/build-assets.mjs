import {copyFileSync, writeFileSync} from 'node:fs';

const source = new URL('../../app/static/', import.meta.url);
const dist = new URL('./dist/', import.meta.url);
for (const [from, to] of [['practice-board.mjs', 'practice-board.mjs'], ['practice-board.css', 'style.css']]) {
  copyFileSync(new URL(from, source), new URL(to, dist));
}
writeFileSync(new URL('style.d.css.ts', dist), 'export {};\n');
