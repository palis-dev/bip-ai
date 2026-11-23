#!/usr/bin/env node
/* Anda pela casa como o modo caminhar do painel (viewer-walk.js, com a casa de house.js e as escadas de stairLayout): parte da
 * porta da rua e vai a cada cômodo, subindo e descendo escadas, quadro a quadro. Para o teste da escada que chega no pavimento
 * de cima (tests/test_map3d_stairs.py).
 *
 *   node tests/js/walk_check.mjs <planta.json> <catálogo.json>
 *
 * Saída (JSON): { links: [{ id, drawn (pelos degraus desenhados), exit (cômodo onde se sai lá em cima), keys: { fixed, follow } }],
 *                 rooms: { <id>: { reached, stairs (quantas escadas no caminho) } } }. `keys`: segurando a tecla de andar na vista
 * de olhos, do pé da escada, chega lá em cima? — com o olhar parado (a tecla sempre no mesmo rumo do mundo) e com o olhar que
 * acompanha quem anda. */
import fs from 'node:fs';
import { register } from 'node:module';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

register('./casa3d_hooks.mjs', import.meta.url);
const S = path.resolve(import.meta.dirname, '../../brain/web/static/casa3d');
const W = await import(pathToFileURL(path.join(S, 'viewer-walk.js')).href);
const { buildHouse } = await import(pathToFileURL(path.join(S, 'house.js')).href);
const E = await import(pathToFileURL(path.join(S, 'viewer-edit.js')).href);
const { stairLayout } = await import(pathToFileURL(path.join(S, 'furniture/decor_geral.js')).href);

const plan = E.ensurePlan(JSON.parse(fs.readFileSync(process.argv[2], 'utf8')));
const cat = E.indexCatalog(JSON.parse(fs.readFileSync(process.argv[3], 'utf8')));
const idx = E.indexPlan(plan), house = buildHouse(plan, {}), lvOf = (id) => idx.levels.get(id);
const levels = [...plan.levels].sort((a, b) => a.elevation - b.elevation), peopled = new Set(plan.rooms.map((r) => r.level));
const cands = [];  // as escadas que ligam pavimentos, como viewer.js (_stairCands) as escolhe
for (const it of plan.items) {
  if (it.type !== 'escada' || it.on) continue;
  const room = idx.rooms.get(it.room), A = lvOf(room.level), foot = A.elevation + (Number(it.y) || 0);
  const B = levels.find((lv) => lv.elevation > A.elevation + 1.5 && Math.abs(lv.elevation - foot - it.h) <= 0.35 && peopled.has(lv.id));
  if (B) cands.push({ id: it.id, room: room.id, from: A.id, to: B.id, y0: A.elevation, y1: B.elevation, cx: room.x + it.x, cz: room.z + it.z,
    rot: (it.rot * Math.PI) / 180, w: it.w, d: it.d, layout: stairLayout(it) });
}
const byItem = new Set(cands.map((c) => c.id)), parts = new Map(), navs = new Map();
const partsOf = (lv) => {                                                     // como viewer.js (_walkParts)
  if (parts.has(lv)) return parts.get(lv);
  const walls = [], things = [];
  for (const c of house.colliders) if (c.level === lv) (Math.min(c.maxX - c.minX, c.maxZ - c.minZ) <= 0.21 ? walls : things).push(c);
  for (const it of plan.items) {
    const room = idx.rooms.get(it.room);
    if (room.level !== lv || it.on || it.h <= 0.35 || byItem.has(it.id) || E.mountOf(cat, it) !== 'piso' || !E.isSolid(cat, it)) continue;
    const [hx, hz] = E.footprint(it), x = room.x + it.x, z = room.z + it.z;
    things.push({ minX: x - hx, maxX: x + hx, minZ: z - hz, maxZ: z + hz });
  }
  for (const c of cands) if (c.from === lv) things.push(...W.stairBoxes(c));
  const p = { walls, things, all: walls.concat(things) };
  parts.set(lv, p);
  return p;
};
const terrain = (lv) => Math.abs(lvOf(lv).elevation) < 0.3;
const nav = (lv) => {                                                         // como viewer.js (_navFor)
  if (!navs.has(lv)) {
    const gates = house.doorways.filter((d) => d.level === lv).map((d) => {
      const op = idx.openings.get(d.id);
      if (!op) return { x: d.x, z: d.z, r: 0.3 };
      const along = Math.max(0.12, d.width / 2 - W.BODY), across = 0.35, x = op.wall === 'n' || op.wall === 's';
      return { minX: d.x - (x ? along : across), maxX: d.x + (x ? along : across), minZ: d.z - (x ? across : along), maxZ: d.z + (x ? across : along) };
    });
    const P = partsOf(lv);
    navs.set(lv, W.buildNav(house.bounds, P.walls, gates, 0.15, W.BODY, terrain(lv) ? null : plan.rooms.filter((r) => r.level === lv), P.things));
  }
  return navs.get(lv);
};
const links = W.stairLinks(cands, { nav, walls: (lv) => partsOf(lv).walls });
for (const L of links) L.face = W.landingFace(L, house.doorways, (lv, x, z) => E.roomAt(plan, lv, x, z, 0.03));   // como viewer.js (_stairs)
const w = new W.Walker();
w.world = { boxes: (lv) => partsOf(lv).all, supported: (lv, x, z) => terrain(lv) || !!E.roomAt(plan, lv, x, z, 0.03), links: () => links };
const pathOn = (lv, ax, az, bx, bz) => {
  const n = nav(lv), a = W.isFree(n, ax, az) ? [ax, az] : W.nearestFree(n, ax, az, 1.2), b = W.isFree(n, bx, bz) ? [bx, bz] : W.nearestFree(n, bx, bz, 1.2);
  return a && b ? W.findPath(n, a[0], a[1], b[0], b[1]) : null;
};
const route = (lv, x, z) => W.planRoute({ level: w.level, x: w.x, z: w.z }, { level: lv, x, z }, links, pathOn);
w.onStuck = () => { const r = w.route, n = route(r.goal.level, r.goal.x, r.goal.z); if (n) w.follow(n, { replans: r.replans + 1 }); else w.stop(); };
const main = plan.openings.find((o) => o.main), room0 = main ? idx.rooms.get(main.room) : plan.rooms[0];
let [sx, sz] = main ? E.wallPoint(room0, main.wall, main.offset, 0.9) : [room0.w / 2, room0.d / 2];
sx += room0.x; sz += room0.z;
const start = W.nearestFree(nav(room0.level), sx, sz, 2.5, room0) || [sx, sz];
const climbs = (L, follow) => {                                               // segurando a tecla, do pé até lá em cima
  const k = new W.Walker();
  k.pace = W.PACE.olhos;
  k.world = w.world;
  k.place(L.bottom[0], L.bottom[1], L.from, L.y0, W.yawOf(L.foot[0] - L.bottom[0], L.foot[1] - L.bottom[1]));
  const yaw0 = k.yaw;
  let boarded = false;
  for (let t = 0; t < 40; t += 1 / 30) {
    const yaw = follow ? k.yaw : yaw0;
    k.step(1 / 30, { x: -Math.sin(yaw) * k.pace.walk, z: -Math.cos(yaw) * k.pace.walk });
    boarded = boarded || !!k.rail;
    if (boarded && !k.rail) break;
  }
  return boarded && !k.rail && k.level === L.to;
};
const deg = (y) => Math.round((((y * 180) / Math.PI) % 360 + 360) % 360);
const settle = (L) => {                                                       // sobe pelas teclas, solta e espera: para onde ficou olhando
  const k = new W.Walker();
  k.pace = W.PACE.olhos;
  k.world = w.world;
  k.place(L.bottom[0], L.bottom[1], L.from, L.y0, W.yawOf(L.foot[0] - L.bottom[0], L.foot[1] - L.bottom[1]));
  let boarded = false;
  for (let t = 0; t < 40; t += 1 / 30) {
    k.step(1 / 30, { x: -Math.sin(k.yaw) * k.pace.walk, z: -Math.cos(k.yaw) * k.pace.walk });
    boarded = boarded || !!k.rail;
    if (boarded && !k.rail) break;
  }
  for (let t = 0; t < 4; t += 1 / 30) k.step(1 / 30, null);
  return deg(k.yaw);
};
// `climb`: o rumo da subida no fim (da borda de chegada para a saída); `face`: para onde o olhar vira ao terminar a subida
// (landingFace) e `settled`: para onde ficou olhando, parado lá em cima
const out = { links: links.map((L) => ({ id: L.id, drawn: L.line.pts.length > 4, exit: (E.roomAt(plan, L.to, L.exit[0], L.exit[1]) || {}).id || null,
  keys: { fixed: climbs(L, false), follow: climbs(L, true) }, climb: deg(W.yawOf(L.exit[0] - L.edge[0], L.exit[1] - L.edge[1])),
  face: L.face == null ? null : deg(L.face), settled: settle(L) })), rooms: {} };
for (const room of plan.rooms) {
  w.place(start[0], start[1], room0.level, lvOf(room0.level).elevation, 0);
  const st = links.find((L) => L.room === room.id), cx = room.x + room.w / 2, cz = room.z + room.d / 2;
  const [x, z] = st ? st.bottom : W.roomSpot(nav(room.level), room) || W.nearestFree(nav(room.level), cx, cz, 3, room) || [cx, cz];
  const r = route(room.level, x, z);
  if (!r) { out.rooms[room.id] = { reached: false, stairs: 0 }; continue; }
  w.follow(r);
  for (let t = 0; (w.route || w.rail) && t < 90; t += 1 / 60) w.step(1 / 60, null);
  out.rooms[room.id] = { reached: w.level === room.level && Math.hypot(w.x - x, w.z - z) < 0.3, stairs: r.legs.filter((l) => l.kind === 'stair').length };
}
process.stdout.write(JSON.stringify(out));
