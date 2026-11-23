#!/usr/bin/env node
/* A chegada de cada escada como o painel a desenha (stairLayout, de furniture/decor_geral.js), para o teste cruzado com o porte
 * em Python (brain/map3d/stairs.py): node tests/js/stair_arrival.mjs <itens.json>  →  JSON na saída, uma linha por item:
 * { shape, n, fw, edge: a borda de fora do degrau de chegada [x0, z0, x1, z1] no referencial da caixa, exit: [nx, nz] (para
 * fora dela, como o caminhar decide em viewer-walk.js), world: a mesma borda na planta (com `ox`, `oz`: o canto do cômodo),
 * first: de que x a que x vai o primeiro degrau, firstMid: o meio dele }. */
import fs from 'node:fs';
import { register } from 'node:module';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

register('./casa3d_hooks.mjs', import.meta.url);
const ROOT = path.resolve(import.meta.dirname, '../..');
const { stairLayout } = await import(pathToFileURL(path.join(ROOT, 'brain/web/static/casa3d/furniture/decor_geral.js')).href);

/** O meio (pela área) de um polígono [[x, z], …] — o mesmo de viewer-walk.js. */
function centroid(pts) {
  let a = 0, cx = 0, cz = 0;
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
    const [xi, zi] = pts[i], [xj, zj] = pts[j], f = xj * zi - xi * zj;
    a += f; cx += (xi + xj) * f; cz += (zi + zj) * f;
  }
  if (Math.abs(a) < 1e-9) return [pts.reduce((v, p) => v + p[0], 0) / pts.length, pts.reduce((v, p) => v + p[1], 0) / pts.length];
  return [cx / (3 * a), cz / (3 * a)];
}

const items = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const out = [];
for (const it of items) {
  const lay = stairLayout(it), steps = lay.steps.slice().sort((p, q) => (p.k ?? 0) - (q.k ?? 0) || p.y - q.y);
  const [lx, lz] = centroid(steps[steps.length - 1].pts), [x0, z0, x1, z1] = lay.arrival[0];
  const exit = Math.abs(z0 - z1) < 1e-6 ? [0, Math.sign(z0 - lz)] : [Math.sign(x0 - lx), 0];
  const a = ((Number(it.rot) || 0) * Math.PI) / 180, c = Math.cos(a), s = Math.sin(a), X = (it.ox || 0) + Number(it.x), Z = (it.oz || 0) + Number(it.z);
  const world = ([u, v]) => [X + u * c + v * s, Z - u * s + v * c];         // como o rotation.y que o visualizador dá ao móvel
  const xs = steps[0].pts.map((p) => p[0]);                                 // o primeiro degrau: de que x a que x, e o meio dele
  out.push({ shape: lay.shape, n: lay.n, fw: lay.fw, edge: lay.arrival[0], exit, world: [...world([x0, z0]), ...world([x1, z1])],
    first: [Math.min(...xs), Math.max(...xs)], firstMid: centroid(steps[0].pts) });
}
process.stdout.write(JSON.stringify(out));
