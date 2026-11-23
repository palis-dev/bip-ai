#!/usr/bin/env node
/* O vão das escadas como a casa o monta (house.js, no Node, sem navegador): para o teste do poço fechado
 * (tests/test_map3d_shaft.py).
 *
 *   node tests/js/stair_well.mjs <planta.json>
 *
 * Saída (JSON): { levels: { <id>: { holes: [[x0, z0, x1, z1]] (os vãos no piso), rails: [[x0, z0, x1, z1]] (o guarda-corpo em
 * volta deles) } }, walls: [{ id, level, roomA, roomB, kind, axis, pos, a, b, height }], doorways: [{ a, b, x, z, width, level }] } */
import fs from 'node:fs';
import { register } from 'node:module';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

register('./casa3d_hooks.mjs', import.meta.url);
const THREE = await import('three');
const ROOT = path.resolve(import.meta.dirname, '../..');
const { buildHouse } = await import(pathToFileURL(path.join(ROOT, 'brain/web/static/casa3d/house.js')).href);

const plan = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const house = buildHouse(plan);
const r3 = (v) => Math.round(v * 1000) / 1000;
const levels = {};
for (const [id, L] of house.levels) {
  const holes = house.colliders.filter((c) => c.level === id && Math.min(c.maxX - c.minX, c.maxZ - c.minZ) > 0.21).map((c) => [c.minX, c.minZ, c.maxX, c.maxZ].map(r3));
  const rails = [];
  L.group.updateMatrixWorld(true);
  L.group.traverse((o) => {
    if (!o.isMesh || !/guarda-corpo/.test(o.name)) return;
    const b = new THREE.Box3().setFromObject(o);
    rails.push([b.min.x, b.min.z, b.max.x, b.max.z].map(r3));
  });
  levels[id] = { holes, rails };
}
const walls = house.segments.map((s) => ({ id: s.id, level: s.level, roomA: s.roomA, roomB: s.roomB, kind: s.kind, axis: s.axis, pos: r3(s.pos),
  a: r3(s.a), b: r3(s.b), height: r3(s.height) }));
const doorways = house.doorways.map((d) => ({ a: d.a, b: d.b, x: r3(d.x), z: r3(d.z), width: r3(d.width), level: d.level }));
process.stdout.write(JSON.stringify({ levels, walls, doorways }));
