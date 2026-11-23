/* Casa 3D — as contas da edição da planta, sem three.js nem DOM (roda também no Node).
 *
 * O visualizador (viewer.js) nunca mexe na planta "na mão": toda mudança passa por aqui e sai conferida e presa ao possível,
 * com as mesmas regras de brain/map3d/schema.py (normalize_plan) — o que o painel grava não volta diferente do servidor.
 *
 * Coordenadas da planta: X leste, Z sul; o cômodo é {x, z, w, d} a partir do canto noroeste; o móvel tem o centro {x, z}
 * dentro do cômodo e `rot` em graus (0 = de frente para o sul, 90 = leste); a abertura mora numa parede (n/s/l/o) e
 * `offset` é a distância do canto oeste (n/s) ou norte (l/o) até o centro dela.
 */

export const GRID = 0.05;        // grade do arrasto
export const CLEAR = 0.06;       // folga entre o móvel e a linha do cômodo (meia parede interna: WALL_T do schema.py)
export const SNAP_WALL = 0.18;   // costas do móvel a menos disso da parede → encosta
export const SNAP_ROOM = 0.15;   // borda do cômodo a menos disso da borda de um vizinho → encaixa
export const EDGE_GRAB = 0.25;   // perto assim de uma borda, o arrasto redimensiona em vez de mover
export const MIN_ROOM = 0.8;
export const SIDES = ['n', 'l', 's', 'o'];
export const OPENING_KINDS = ['porta', 'janela', 'vao', 'portao'];

const OPPOSITE = { n: 's', s: 'n', l: 'o', o: 'l' };
const FACING = { s: 0, l: 90, n: 180, o: 270 };                              // rot de um móvel de FRENTE para a parede
const OPENING_W = { porta: 0.82, janela: 1.4, vao: 1.2, portao: 2.6 };
const OPENING_STYLE = { porta: 'madeira', janela: 'correr', vao: '', portao: 'grade' };
// sem catálogo: o que não atrapalha a passagem, e onde dá para pôr coisas em cima
const FLAT = new Set(['tapete', 'pet', 'piscina']);
const SURFACES = new Set(['rack', 'aparador', 'mesa_centro', 'mesa_lateral', 'mesa_jantar', 'mesa_redonda', 'mesa_externa', 'bancada', 'ilha', 'comoda',
  'criado_mudo', 'escrivaninha', 'penteadeira', 'armario_baixo', 'freezer', 'bau', 'pia_banheiro', 'estante', 'prateleira']);
/** O que muda a FORMA do móvel (pede montar de novo); o resto só muda o lugar. */
export const SHAPE_KEYS = ['type', 'w', 'd', 'h', 'color', 'color2', 'material', 'seats', 'label', 'details'];
/** Na escada, o lugar também muda a forma: sem o texto dizer, ela vira para o lado livre e põe o guarda-corpo longe da parede
 *  (stairLayout, em furniture/decor_geral.js, olha as paredes a partir da posição no cômodo). */
export const STAIR_KEYS = ['x', 'z', 'rot', 'room'];

// ---------------------------------------------------------------------------------------------- pequenos utilitários
export const clone = (v) => (v === undefined ? v : JSON.parse(JSON.stringify(v)));
export const r3 = (v) => Math.round(v * 1000) / 1000 + 0;                    // + 0: nunca "-0"
export const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v);
const arr = (v) => (Array.isArray(v) ? v : []);
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const snap = (v, step = GRID) => Math.round(v / step) * step;

export function num(value, fallback, lo = -Infinity, hi = Infinity) {
  const n = typeof value === 'number' ? value : typeof value === 'string' ? parseFloat(value) : NaN;
  return clamp(Number.isFinite(n) ? n : fallback, lo, hi);
}
/** Prende `v` em [lo, hi]; se o intervalo não existe (o móvel é maior que o cômodo), fica no meio. */
const span = (v, lo, hi, mid) => (lo > hi ? mid : clamp(v, lo, hi));
const text = (v, limit) => String(v ?? '').replace(/\s+/g, ' ').trim().slice(0, limit);

export function color(value) {
  if (typeof value !== 'string') return null;
  const s = value.trim().toLowerCase();
  if (/^#[0-9a-f]{6}$/.test(s)) return s;
  if (/^#[0-9a-f]{3}$/.test(s)) return `#${s[1]}${s[1]}${s[2]}${s[2]}${s[3]}${s[3]}`;
  return null;
}
export function slug(value, fallback = 'item') {
  const s = String(value ?? '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 40);
  return s || fallback;
}
export function uniqueId(base, used) {
  let cand = base, n = 2;
  while (used.has(cand)) cand = `${base}_${n++}`;
  return cand;
}
export const rotNorm = (deg) => r3((((num(deg, 0) % 360) + 360) % 360));

// ---------------------------------------------------------------------------------------------- catálogo
/** O catálogo (JSON de /api/casa3d/catalog) indexado por tipo. Sem catálogo, tudo continua funcionando por dedução. */
export function indexCatalog(catalog) {
  const kinds = new Map(), rooms = new Map();
  for (const k of arr(catalog && catalog.kinds)) if (isObj(k) && k.key) kinds.set(k.key, k);
  for (const r of arr(catalog && catalog.rooms)) if (isObj(r) && r.key) rooms.set(r.key, r);
  return { kinds, rooms };
}
/** Como o móvel se apoia: piso | parede | teto | sobre. Sem catálogo: quem tem altura do chão é de parede. */
export function mountOf(cat, item) {
  const kind = cat.kinds.get(item.type);
  // o que costuma ficar no chão ou sobre um móvel mas foi posto alto, numa parede e sem nada embaixo (a TV presa na parede, a
  // prateleira do gato) está preso na parede: some com ela quando a parede baixa, em vez de ficar no ar
  if (kind && (kind.mount === 'piso' || kind.mount === 'sobre') && !item.on && item.wall && (+item.y || 0) > 0.3) return 'parede';
  if (kind && kind.mount) return kind.mount;
  return (+item.y || 0) > 0 ? 'parede' : 'piso';
}
export function isSolid(cat, item) {
  const kind = cat.kinds.get(item.type);
  return kind ? kind.solid !== false : !FLAT.has(item.type);
}

// ---------------------------------------------------------------------------------------------- geometria
export const wallLen = (room, side) => (side === 'n' || side === 's' ? room.w : room.d);
export const inwardRot = (side) => FACING[OPPOSITE[side]];                   // encostado na parede `side`, olhando para dentro
/** Vetor que aponta da parede `side` para dentro do cômodo. */
export const inwardVec = (side) => ({ n: [0, 1], s: [0, -1], o: [1, 0], l: [-1, 0] }[side]);

/** Ponto do cômodo a `offset` ao longo da parede e `depth` para dentro dela (negativo = para fora). */
export function wallPoint(room, side, offset, depth = 0) {
  if (side === 'n') return [offset, depth];
  if (side === 's') return [offset, room.d - depth];
  if (side === 'o') return [depth, offset];
  return [room.w - depth, offset];
}
/** Meia largura e meia profundidade do retângulo que o móvel ocupa no chão, já girado (alinhado aos eixos). */
export function footprint(item) {
  const a = (num(item.rot, 0) * Math.PI) / 180, c = Math.abs(Math.cos(a)), s = Math.abs(Math.sin(a));
  return [(item.w * c + item.d * s) / 2, (item.w * s + item.d * c) / 2];
}
/** O ponto (x, z) do cômodo está dentro da pegada (girada de verdade) do móvel? */
export function overItem(item, x, z, margin = 0) {
  const a = (num(item.rot, 0) * Math.PI) / 180, c = Math.cos(a), s = Math.sin(a), dx = x - item.x, dz = z - item.z;
  const lx = dx * c - dz * s, lz = dx * s + dz * c;                          // para o referencial do móvel (rot gira +Z para +X)
  return Math.abs(lx) <= item.w / 2 + margin && Math.abs(lz) <= item.d / 2 + margin;
}
export function clampToRoom(item, room) {
  const [hx, hz] = footprint(item);
  item.x = r3(span(num(item.x, room.w / 2), hx + CLEAR, room.w - hx - CLEAR, room.w / 2));
  item.z = r3(span(num(item.z, room.d / 2), hz + CLEAR, room.d - hz - CLEAR, room.d / 2));
  return item;
}
/** O cômodo do pavimento que contém o ponto do mundo (o menor, se houver mais de um). */
export function roomAt(plan, levelId, x, z, margin = 0) {
  let best = null;
  for (const r of plan.rooms) {
    if (levelId != null && r.level !== levelId) continue;
    if (x < r.x - margin || x > r.x + r.w + margin || z < r.z - margin || z > r.z + r.d + margin) continue;
    if (!best || r.w * r.d < best.w * best.d) best = r;
  }
  return best;
}

// ---------------------------------------------------------------------------------------------- índices e limpeza da planta
export function indexPlan(plan) {
  const byId = (list) => new Map(list.map((o) => [o.id, o]));
  return { levels: byId(plan.levels), rooms: byId(plan.rooms), openings: byId(plan.openings), items: byId(plan.items) };
}

/** Uma cópia da planta com tudo o que o visualizador precisa no lugar (listas, números, referências). Não inventa nem
 *  reposiciona nada do que está válido: o que entra certo sai igual. */
export function ensurePlan(raw) {
  const p = isObj(raw) ? clone(raw) : {};
  p.version = p.version || 1;
  p.name = text(p.name, 80) || 'Minha casa';
  const seenLevels = new Set();
  p.levels = arr(p.levels).filter((lv) => isObj(lv) && lv.id != null && !seenLevels.has(String(lv.id)) && seenLevels.add(String(lv.id)))
    .map((lv, i) => ({ ...lv, id: String(lv.id), name: text(lv.name, 40) || (i === 0 ? 'Térreo' : `${i}º andar`), elevation: num(lv.elevation, i * 3, -20, 60) }));
  if (!p.levels.length) p.levels = [{ id: 'terreo', name: 'Térreo', elevation: 0 }];
  const levels = new Set(p.levels.map((lv) => lv.id)), rooms = new Map();
  p.rooms = arr(p.rooms).filter((r) => isObj(r) && r.id != null && !rooms.has(String(r.id)) && rooms.set(String(r.id), r)).map((r) => {
    r.id = String(r.id);
    r.name = text(r.name, 60) || 'Cômodo';
    r.level = levels.has(r.level) ? r.level : p.levels[0].id;
    r.x = num(r.x, 0, -500, 500); r.z = num(r.z, 0, -500, 500);
    r.w = num(r.w, 3, 0.6, 40); r.d = num(r.d, 3, 0.6, 40); r.h = num(r.h, 2.7, 2, 6);
    r.outdoor = !!r.outdoor;
    r.floor = isObj(r.floor) ? r.floor : {}; r.wall = isObj(r.wall) ? r.wall : {}; r.ceiling = isObj(r.ceiling) ? r.ceiling : {};
    return r;
  });
  const seenOps = new Set();
  p.openings = arr(p.openings).filter((o) => isObj(o) && o.id != null && rooms.has(o.room) && SIDES.includes(o.wall) && !seenOps.has(String(o.id)) && seenOps.add(String(o.id)))
    .map((o) => {
      const room = rooms.get(o.room), len = wallLen(room, o.wall);
      o.id = String(o.id);
      o.kind = OPENING_KINDS.includes(o.kind) ? o.kind : 'porta';
      o.width = num(o.width, OPENING_W[o.kind], 0.2, 40); o.height = num(o.height, 2.1, 0.2, 8); o.sill = num(o.sill, 0, 0, 8);
      o.offset = num(o.offset, len / 2, 0, len);
      o.to = rooms.has(o.to) && o.to !== o.room ? o.to : null;
      return o;
    });
  const seenItems = new Set();
  p.items = arr(p.items).filter((it) => isObj(it) && it.id != null && rooms.has(it.room) && !seenItems.has(String(it.id)) && seenItems.add(String(it.id)))
    .map((it) => {
      const room = rooms.get(it.room);
      it.id = String(it.id); it.type = String(it.type || 'objeto');
      it.w = num(it.w, 0.5, 0.01, 14); it.d = num(it.d, 0.5, 0.01, 14); it.h = num(it.h, 0.5, 0.005, 8);
      it.x = num(it.x, room.w / 2); it.z = num(it.z, room.d / 2); it.rot = num(it.rot, 0); it.y = num(it.y, 0, 0, 8);
      it.on = it.on != null && it.on !== '' ? String(it.on) : null;
      return it;
    });
  for (const it of p.items) if (it.on && (!seenItems.has(it.on) || it.on === it.id)) it.on = null;
  p.path = arr(p.path).filter((id) => rooms.has(id));
  p.exterior = isObj(p.exterior) ? p.exterior : {};
  p.meta = isObj(p.meta) ? p.meta : {};
  return p;
}

// ---------------------------------------------------------------------------------------------- móveis
const SEATS = new Set(['sofa', 'sofa_canto', 'poltrona']);
/** Onde se pousa algo em cima do móvel, contado da base dele: o tampo — no sofá e na poltrona, o assento (o desenho põe o assento
 *  a uns 52% da altura, até 44 cm: o notebook "sobre o assento" ia para o alto do encosto). Igual a `_rest_top` do servidor. */
export const topOf = (item) => (SEATS.has(item.type) ? Math.min(0.47, item.h * 0.55) : item.h);
/** Altura da BASE do móvel acima do piso do pavimento, pela montagem do tipo: no chão, na parede (y), no teto ou em cima de
 *  outro móvel (`on`). */
export function baseY(item, room, items, cat, guard = 0) {
  const mount = mountOf(cat, item);
  if (mount === 'teto') return Math.max(0, room.h - item.h);
  const support = item.on && guard < 6 ? items.get(item.on) : null;
  if (support && support !== item && support.room === item.room) return baseY(support, room, items, cat, guard + 1) + topOf(support);
  return mount === 'piso' ? 0 : Math.max(0, +item.y || 0);
}

/** O lado da parede em que o móvel está encostado (costas a menos de 10 cm, alinhado), ou null. */
export function wallOf(item, room) {
  const q = Math.round(item.rot / 90);
  if (Math.abs(item.rot - q * 90) > 1.5) return null;
  const side = ['n', 'o', 's', 'l'][((q % 4) + 4) % 4];                       // para onde as costas apontam
  const dist = { n: item.z, s: room.d - item.z, o: item.x, l: room.w - item.x }[side];
  return dist - item.d / 2 < 0.1 ? side : null;
}

/** Confere um móvel dentro do seu cômodo: medidas possíveis, giro em 0..360, altura conforme a montagem. Com `fit`, a pegada
 *  inteira fica dentro das paredes (é o que vale quando o móvel foi movido, girado ou mudou de tamanho); sem ele só o centro
 *  é preso, como faz o servidor — mudar a cor de um móvel não pode tirá-lo do lugar em que a planta o pôs. */
export function cleanItem(item, room, cat, fit = true) {
  const kind = cat.kinds.get(item.type);
  item.type = String(item.type || 'objeto');
  item.w = r3(num(item.w, kind ? kind.w : 0.5, 0.03, 14));
  item.d = r3(num(item.d, kind ? kind.d : 0.5, 0.01, 14));
  item.h = r3(num(item.h, kind ? kind.h : 0.5, 0.01, 8));
  item.rot = rotNorm(item.rot);
  const mount = mountOf(cat, item);
  item.y = mount === 'teto' ? r3(Math.max(0, room.h - item.h)) : r3(num(item.y, kind && (mount === 'parede' || mount === 'sobre') ? num(kind.y, 0) : 0, 0, Math.max(0, room.h)));
  if (fit) clampToRoom(item, room);
  else { item.x = r3(num(item.x, room.w / 2, 0, room.w)); item.z = r3(num(item.z, room.d / 2, 0, room.d)); }
  item.color = color(item.color); item.color2 = color(item.color2);
  item.material = item.material ? slug(item.material, '') : '';
  item.wall = SIDES.includes(item.wall) ? item.wall : null;
  item.on = item.on != null && item.on !== '' ? String(item.on) : null;
  item.seats = item.seats == null || item.seats === '' ? null : Math.round(num(item.seats, 0, 0, 16));
  item.label = text(item.label, 160) || (kind ? kind.label : item.type);
  item.details = text(item.details, 300);
  return item;
}

/** Os móveis apoiados (direta ou indiretamente) em `id`. */
export function dependents(plan, id) {
  const out = [], seen = new Set([id]);
  for (let grew = true; grew;) {
    grew = false;
    for (const it of plan.items) if (it.on && seen.has(it.on) && !seen.has(it.id)) { seen.add(it.id); out.push(it); grew = true; }
  }
  return out;
}

/** Leva junto o que está em cima de um móvel que mudou de lugar/giro (de `before` para o estado atual de `item`). */
export function carryDependents(plan, item, before, rooms) {
  const turn = ((item.rot - before.rot) * Math.PI) / 180, c = Math.cos(turn), s = Math.sin(turn);
  const room = rooms.get(item.room);
  for (const dep of dependents(plan, item.id)) {
    const dx = dep.x - before.x, dz = dep.z - before.z;
    dep.x = item.x + dx * c + dz * s;                                        // gira em volta do apoio (rot gira +Z para +X)
    dep.z = item.z - dx * s + dz * c;
    dep.rot = rotNorm(dep.rot + (item.rot - before.rot));
    dep.room = item.room;
    if (room) clampToRoom(dep, room);
  }
}

/** Depois de qualquer mudança: quem está "sobre" algo que sumiu (ou foi para outro cômodo) se solta, e a altura gravada de
 *  quem está apoiado passa a ser o topo do apoio. */
export function settleItems(plan, cat) {
  const idx = indexPlan(plan);
  for (const it of plan.items) {
    if (!it.on) continue;
    const support = idx.items.get(it.on);
    if (!support || support === it || support.room !== it.room) { it.on = null; continue; }
    let hop = support, loop = false;
    for (let i = 0; hop && hop.on && i < 8; i++) { hop = idx.items.get(hop.on); if (hop === it) loop = true; }
    if (loop) it.on = null;
  }
  for (const it of plan.items) {
    const room = idx.rooms.get(it.room);
    if (room && it.on) it.y = r3(Math.min(baseY(it, room, idx.items, cat), 8));
  }
}

/** Encaixe na parede. As costas do móvel (o lado −Z dele) a menos de SNAP_WALL da parede para onde apontam → encosta com a
 *  folga, alinha o giro e ganha `wall`. `nearest`: móvel de parede (quadro, cortina) vai sempre para a parede mais próxima. */
export function snapToWall(item, room, x, z, rot, { nearest = false } = {}) {
  const dist = { n: z, s: room.d - z, o: x, l: room.w - x };
  let side;
  if (nearest) side = SIDES.reduce((a, b) => (dist[b] < dist[a] ? b : a));
  else {
    const q = Math.round(rot / 90);
    side = ['n', 'o', 's', 'l'][((q % 4) + 4) % 4];
    if (dist[side] - item.d / 2 > SNAP_WALL) return { x, z, rot, wall: null };
  }
  const depth = CLEAR + item.d / 2;
  if (side === 'n') z = depth; else if (side === 's') z = room.d - depth; else if (side === 'o') x = depth; else x = room.w - depth;
  return { x, z, rot: inwardRot(side), wall: side };
}

/** Onde o arrasto deixa o móvel: grade de 5 cm, encaixe na parede (a não ser com `free`) e sempre dentro do cômodo. */
export function dragItem(item, room, x, z, cat, { free = false } = {}) {
  let out = { x: snap(x), z: snap(z), rot: item.rot, wall: null };
  const wallMounted = mountOf(cat, item) === 'parede';
  if (!free || wallMounted) out = snapToWall(item, room, out.x, out.z, out.rot, { nearest: wallMounted });
  const probe = { ...item, ...out };
  clampToRoom(probe, room);
  return { x: probe.x, z: probe.z, rot: rotNorm(out.rot), wall: out.wall };
}

/** Um lugar livre para um móvel novo de chão: o mais perto possível de (x, z) sem ficar em cima de outro. */
export function freeSpot(plan, room, item, cat, x = room.w / 2, z = room.d / 2) {
  const others = plan.items.filter((o) => o.room === room.id && o.id !== item.id && mountOf(cat, o) === 'piso' && isSolid(cat, o) && !o.on)
    .map((o) => { const [hx, hz] = footprint(o); return [o.x - hx, o.x + hx, o.z - hz, o.z + hz]; });
  const [hx, hz] = footprint(item), step = 0.25, tries = [];
  for (let gx = hx + CLEAR; gx <= room.w - hx - CLEAR + 1e-6; gx += step) for (let gz = hz + CLEAR; gz <= room.d - hz - CLEAR + 1e-6; gz += step) tries.push([gx, gz]);
  tries.push([x, z]);
  tries.sort((a, b) => Math.hypot(a[0] - x, a[1] - z) - Math.hypot(b[0] - x, b[1] - z));
  for (const [gx, gz] of tries) {
    if (!others.some(([x0, x1, z0, z1]) => gx + hx > x0 + 0.02 && gx - hx < x1 - 0.02 && gz + hz > z0 + 0.02 && gz - hz < z1 - 0.02)) return [r3(gx), r3(gz)];
  }
  return [x, z];
}

/** Em que móvel dá para pousar algo no ponto (x, z) do cômodo: o tampo mais alto (até 1,6 m) cuja pegada contém o ponto. */
export function supportAt(plan, roomId, x, z, cat, skip = new Set()) {
  const idx = indexPlan(plan), room = idx.rooms.get(roomId);
  let best = null, top = -1;
  for (const o of plan.items) {
    if (o.room !== roomId || skip.has(o.id) || !isSolid(cat, o) || mountOf(cat, o) === 'teto' || !overItem(o, x, z)) continue;
    const y = baseY(o, room, idx.items, cat) + topOf(o);
    if (y >= 0.2 && y <= 1.6 && y > top) { best = o; top = y; }
  }
  return best ? { item: best, top } : null;
}

/** Um móvel novo do tipo pedido, com as medidas do catálogo. `wall`: a parede preferida para o que é de parede. */
export function newItem(plan, room, type, cat, { wall = 'n' } = {}) {
  const kind = cat.kinds.get(type), used = new Set(plan.items.map((i) => i.id));
  const item = { id: uniqueId(slug(type, 'objeto'), used), type, label: kind ? kind.label : type, room: room.id, x: room.w / 2, z: room.d / 2, rot: 0,
    w: kind ? kind.w : 0.5, d: kind ? kind.d : 0.5, h: kind ? kind.h : 0.5, y: 0, color: null, color2: null, material: '', on: null, wall: null, seats: null, details: '' };
  const mount = mountOf(cat, { ...item, y: kind ? kind.y : 0 });
  if (mount === 'parede') {
    item.y = num(kind && kind.y, 1.2);
    Object.assign(item, snapToWall(item, room, ...wallPoint(room, wall, wallLen(room, wall) / 2, 0.3), inwardRot(wall), { nearest: true }));
  } else if (mount === 'sobre') {
    item.y = num(kind && kind.y, 0.8);
    const idx = indexPlan(plan);
    const tops = plan.items.filter((o) => o.room === room.id && SURFACES.has(o.type) && o.w * o.d >= item.w * item.d * 0.8 && !plan.items.some((p) => p.on === o.id))
      .sort((a, b) => Math.hypot(a.x - room.w / 2, a.z - room.d / 2) - Math.hypot(b.x - room.w / 2, b.z - room.d / 2));
    if (tops.length) {                                                       // há uma mesa/rack livre: já nasce em cima dela, virado como ela
      const s = tops[0];
      Object.assign(item, { on: s.id, x: s.x, z: s.z, rot: s.rot, y: r3(baseY(s, room, idx.items, cat) + topOf(s)) });
    }
  } else if (mount === 'piso' && isSolid(cat, item)) [item.x, item.z] = freeSpot(plan, room, item, cat);
  return cleanItem(item, room, cat);
}

// ---------------------------------------------------------------------------------------------- aberturas
/** Confere uma abertura na parede do seu cômodo (as mesmas contas de schema.py). */
export function cleanOpening(op, room) {
  op.kind = OPENING_KINDS.includes(op.kind) ? op.kind : 'porta';
  op.wall = SIDES.includes(op.wall) ? op.wall : 'n';
  const len = wallLen(room, op.wall), top = room.h - 0.08;
  op.width = r3(num(op.width, OPENING_W[op.kind], 0.4, Math.max(0.4, len - 0.1)));
  if (op.kind === 'janela') {
    op.sill = r3(num(op.sill, 1, 0, top - 0.3));
    op.height = r3(num(op.height, 1.2, 0.3, top - op.sill));
  } else {
    op.sill = 0;
    op.height = r3(num(op.height, op.kind === 'porta' ? 2.1 : 2.3, 1.6, top));
  }
  const lo = op.width / 2 + 0.02;
  op.offset = r3(num(op.offset, len / 2, lo, Math.max(lo, len - lo)));
  op.style = op.style ? slug(op.style, '') : '';
  op.hinge = op.hinge === 'd' ? 'd' : 'e';
  op.main = !!op.main;
  op.label = text(op.label, 80);
  if (op.to === undefined) op.to = null;
  return op;
}

/** O cômodo do outro lado da parede, na altura da abertura (ou null: dá para fora). */
export function neighborAcross(plan, room, side, offset) {
  for (const depth of [-0.2, -0.45]) {
    const [lx, lz] = wallPoint(room, side, offset, depth);
    const hit = plan.rooms.filter((r) => r.level === room.level && r.id !== room.id)
      .find((r) => room.x + lx >= r.x - 0.02 && room.x + lx <= r.x + r.w + 0.02 && room.z + lz >= r.z - 0.02 && room.z + lz <= r.z + r.d + 0.02);
    if (hit) return hit.id;
  }
  return null;
}
/** Depois de mexer em cômodos ou aberturas: para onde cada passagem dá (janela não liga cômodos: fica como está). */
export function refreshLinks(plan) {
  const rooms = new Map(plan.rooms.map((r) => [r.id, r]));
  for (const op of plan.openings) {
    const room = rooms.get(op.room);
    if (room && op.kind !== 'janela') op.to = neighborAcross(plan, room, op.wall, op.offset);
    else if (!rooms.has(op.to)) op.to = null;
  }
}

/** Uma abertura nova no meio da parede — ou no primeiro trecho livre dela, se o meio já estiver ocupado. */
export function newOpening(plan, room, wall, kind) {
  const used = new Set(plan.openings.map((o) => o.id));
  kind = OPENING_KINDS.includes(kind) ? kind : 'porta';
  const op = cleanOpening({ id: uniqueId(slug(`${kind}_${room.id}`, kind), used), kind, room: room.id, wall, width: OPENING_W[kind], style: OPENING_STYLE[kind], to: null, hinge: 'e', main: false, label: '' }, room);
  const len = wallLen(room, wall), busy = plan.openings.filter((o) => o.room === room.id && o.wall === wall).map((o) => [o.offset - o.width / 2 - 0.1, o.offset + o.width / 2 + 0.1]);
  const fits = (c) => !busy.some(([a, b]) => c + op.width / 2 > a && c - op.width / 2 < b);
  if (fits(op.offset)) return op;
  const lo = op.width / 2 + 0.02, hi = Math.max(lo, len - lo);
  let best = null;
  for (let c = lo; c <= hi + 1e-6; c += 0.05) if (fits(c) && (best === null || Math.abs(c - len / 2) < Math.abs(best - len / 2))) best = c;
  if (best !== null) op.offset = r3(best);
  return op;
}

// ---------------------------------------------------------------------------------------------- cômodos
/** Confere os campos de um cômodo (medidas, cores, piso); os valores que faltam vêm do tipo no catálogo. */
export function cleanRoom(room, plan, cat) {
  const def = cat.rooms.get(room.type) || { label: 'Cômodo', floor: 'ceramica', color: '#cfcac0', outdoor: false };
  room.name = text(room.name, 60) || def.label;
  room.type = String(room.type || 'outro');
  room.level = plan.levels.some((lv) => lv.id === room.level) ? room.level : plan.levels[0].id;
  room.x = r3(num(room.x, 0, -500, 500)); room.z = r3(num(room.z, 0, -500, 500));
  room.w = r3(num(room.w, 3, MIN_ROOM, 40)); room.d = r3(num(room.d, 3, MIN_ROOM, 40)); room.h = r3(num(room.h, 2.7, 2, 6));
  room.outdoor = typeof room.outdoor === 'boolean' ? room.outdoor : !!def.outdoor;
  room.heading = SIDES.includes(room.heading) ? room.heading : 'n';
  const floor = isObj(room.floor) ? room.floor : {};
  room.floor = { ...floor, material: floor.material ? String(floor.material) : def.floor, color: color(floor.color) || (floor.material && floor.material !== def.floor ? null : color(def.color)) };
  const wall = isObj(room.wall) ? room.wall : {}, accent = isObj(wall.accent) && SIDES.includes(wall.accent.side) && color(wall.accent.color) ? { side: wall.accent.side, color: color(wall.accent.color) } : null;
  room.wall = { ...wall, color: color(wall.color) || '#f1ede4', accent };
  const ceiling = isObj(room.ceiling) ? room.ceiling : {};
  room.ceiling = { ...ceiling, color: color(ceiling.color) || '#fbfaf7' };
  room.fence = ['muro', 'grade', 'nenhum'].includes(room.fence) ? room.fence : (room.outdoor ? 'muro' : 'nenhum');
  room.frames = arr(room.frames); room.times = arr(room.times);
  room.notes = text(room.notes, 600);
  room.confidence = r3(num(room.confidence, 1, 0, 1));
  return room;
}

/** Um cômodo novo de 3 × 3 m encostado à direita da casa (ou onde `patch` disser). */
export function newRoom(plan, patch, cat, levelId = null) {
  patch = isObj(patch) ? patch : {};
  const level = plan.levels.some((lv) => lv.id === patch.level) ? patch.level : (plan.levels.some((lv) => lv.id === levelId) ? levelId : plan.levels[0].id);
  const type = cat.rooms.has(patch.type) ? patch.type : (patch.type ? String(patch.type) : 'outro');
  const def = cat.rooms.get(type) || { label: 'Cômodo' };
  const same = plan.rooms.filter((r) => r.level === level);
  let x = 0, z = 0;
  if (same.length) {
    const right = Math.max(...same.map((r) => r.x + r.w));
    const edge = same.filter((r) => Math.abs(r.x + r.w - right) < 0.05).sort((a, b) => (a.outdoor ? 1 : 0) - (b.outdoor ? 1 : 0) || a.z - b.z)[0];
    x = right; z = edge.z;                                                   // de preferência colado num cômodo de dentro
  }
  const used = new Set(plan.rooms.map((r) => r.id)), names = new Set(plan.rooms.map((r) => r.name));
  let name = text(patch.name, 60) || def.label || 'Cômodo';
  if (!patch.name) for (let n = 2; names.has(name); n++) name = `${def.label || 'Cômodo'} ${n}`;
  const room = { w: 3, d: 3, h: 2.7, x, z, frames: [], times: [], notes: '', confidence: 1, ...patch, id: uniqueId(slug(patch.id || name, 'comodo'), used), name, type, level };
  return cleanRoom(room, plan, cat);
}

/** Muda o retângulo de um cômodo. Mover leva tudo junto (móveis e aberturas são relativos a ele). Ao redimensionar, os móveis
 *  ficam onde estavam na casa — menos os encostados na parede que andou, que vão com ela — e tudo é reencaixado para dentro. */
export function setRoomRect(plan, room, rect, cat) {
  const old = { x: room.x, z: room.z, w: room.w, d: room.d };
  room.x = r3(num(rect.x, old.x, -500, 500)); room.z = r3(num(rect.z, old.z, -500, 500));
  room.w = r3(num(rect.w, old.w, MIN_ROOM, 40)); room.d = r3(num(rect.d, old.d, MIN_ROOM, 40));
  const dW = room.x - old.x, dN = room.z - old.z, dw = room.w - old.w, dd = room.d - old.d;
  if (Math.abs(dw) > 1e-9 || Math.abs(dd) > 1e-9) {
    const mine = plan.items.filter((it) => it.room === room.id), moved = new Map();
    for (const it of mine.filter((i) => !i.on)) {
      const before = { x: it.x, z: it.z };
      it.x += it.wall === 'o' ? 0 : it.wall === 'l' ? dw : -dW;
      it.z += it.wall === 'n' ? 0 : it.wall === 's' ? dd : -dN;
      clampToRoom(it, room);
      moved.set(it.id, [it.x - before.x, it.z - before.z]);
    }
    for (const it of mine.filter((i) => i.on)) {                             // o que está em cima acompanha o apoio
      let root = it;
      for (let i = 0; root.on && i < 8; i++) root = mine.find((o) => o.id === root.on) || { on: null, id: null };
      const [mx, mz] = moved.get(root.id) || [-dW, -dN];
      it.x += mx; it.z += mz;
      clampToRoom(it, room);
    }
    for (const op of plan.openings.filter((o) => o.room === room.id)) {
      op.offset -= op.wall === 'n' || op.wall === 's' ? dW : dN;
      cleanOpening(op, room);
    }
  }
  refreshLinks(plan);
  return room;
}

/** Mudou o pé-direito: lustres sobem ou descem com o teto, nada fica acima dele. */
export function fitRoomHeight(plan, room, cat) {
  for (const it of plan.items) if (it.room === room.id) cleanItem(it, room, cat, false);
  for (const op of plan.openings) if (op.room === room.id) cleanOpening(op, room);
}

function lines(plan, room, axis) {
  const out = [];
  for (const r of plan.rooms) {
    if (r.id === room.id || r.level !== room.level) continue;
    out.push(axis === 'x' ? r.x : r.z, axis === 'x' ? r.x + r.w : r.z + r.d);
  }
  return out;
}
const nearest = (v, list) => list.reduce((best, l) => (Math.abs(l - v) < Math.abs(best - v) ? l : best), Infinity);

/** Para onde o arrasto leva o cômodo: uma borda a menos de 15 cm da borda de um vizinho encaixa nela; senão, grade. */
export function snapRoomMove(plan, room, x, z, { free = false } = {}) {
  if (free) return { x: r3(x), z: r3(z) };
  const one = (v, size, list) => {
    const a = nearest(v, list), b = nearest(v + size, list);
    const da = Math.abs(a - v), db = Math.abs(b - (v + size));
    if (Math.min(da, db) <= SNAP_ROOM) return da <= db ? a : b - size;
    return snap(v);
  };
  return { x: r3(one(x, room.w, lines(plan, room, 'x'))), z: r3(one(z, room.d, lines(plan, room, 'z'))) };
}

/** O retângulo do cômodo com a borda `side` levada até `value` (encaixe nos vizinhos, grade, mínimo de 0,8 m). */
export function resizeRoomEdge(plan, room, side, value, { free = false } = {}) {
  const axis = side === 'l' || side === 'o' ? 'x' : 'z';
  let v = value;
  if (!free) { const l = nearest(v, lines(plan, room, axis)); v = Math.abs(l - v) <= SNAP_ROOM ? l : snap(v); }
  const rect = { x: room.x, z: room.z, w: room.w, d: room.d };
  if (side === 'l') rect.w = Math.max(MIN_ROOM, v - room.x);
  else if (side === 's') rect.d = Math.max(MIN_ROOM, v - room.z);
  else if (side === 'o') { const x = Math.min(v, room.x + room.w - MIN_ROOM); rect.w = room.x + room.w - x; rect.x = x; }
  else { const z = Math.min(v, room.z + room.d - MIN_ROOM); rect.d = room.z + room.d - z; rect.z = z; }
  return { x: r3(rect.x), z: r3(rect.z), w: r3(rect.w), d: r3(rect.d) };
}

/** Em que parte do cômodo o ponteiro pegou: uma borda (ou duas, no canto) a até 25 cm, o meio, ou fora. */
export function roomGrip(room, x, z, reach = EDGE_GRAB) {
  if (x < room.x - reach || x > room.x + room.w + reach || z < room.z - reach || z > room.z + room.d + reach) return null;
  const edges = [];
  const dx0 = Math.abs(x - room.x), dx1 = Math.abs(x - room.x - room.w), dz0 = Math.abs(z - room.z), dz1 = Math.abs(z - room.z - room.d);
  if (Math.min(dx0, dx1) <= reach) edges.push(dx0 <= dx1 ? 'o' : 'l');
  if (Math.min(dz0, dz1) <= reach) edges.push(dz0 <= dz1 ? 'n' : 's');
  return { edges, inside: x >= room.x && x <= room.x + room.w && z >= room.z && z <= room.z + room.d };
}

/** Tira um cômodo com os móveis e as aberturas dele. */
export function dropRoom(plan, id) {
  plan.rooms = plan.rooms.filter((r) => r.id !== id);
  plan.items = plan.items.filter((it) => it.room !== id);
  plan.openings = plan.openings.filter((o) => o.room !== id);
  for (const o of plan.openings) if (o.to === id) o.to = null;
  plan.path = arr(plan.path).filter((r) => r !== id);
}

// ---------------------------------------------------------------------------------------------- comparar e desfazer
/** O que, na planta, muda a arquitetura (nome e anotações dos cômodos ficam de fora: não pedem reconstruir paredes). Também
 *  as escadas — o vão no piso de cima segue o desenho delas (house.js) — e os móveis ao alcance da folha de uma porta: ela
 *  abre só até onde não bate num deles (leafSwing, em house.js). */
export function archKey(plan) {
  const rooms = plan.rooms.map(({ name, notes, frames, times, confidence, ...geo }) => geo);
  const stairs = plan.items.filter((it) => it.type === 'escada').map((it) => [it.id, it.room, it.x, it.z, it.rot, it.w, it.d, it.h, it.y, it.on, it.label, it.details, it.material]);
  return JSON.stringify([plan.levels, rooms, plan.openings, plan.exterior, stairs, leafReach(plan)]);
}

/** Os móveis de piso ao alcance da folha de alguma porta de abrir (o raio da folha mais meia diagonal do móvel, e uma folga),
 *  com o lugar e as medidas: mover um deles para perto da porta (ou para longe) refaz a folha. */
function leafReach(plan) {
  const rooms = new Map(plan.rooms.map((r) => [r.id, r])), doors = [];
  for (const o of plan.openings) {
    const r = rooms.get(o.room);
    if (!r || o.kind !== 'porta' || o.style === 'correr') continue;
    const [lx, lz] = wallPoint(r, o.wall, num(o.offset, 0));
    doors.push({ level: r.level, x: r.x + lx, z: r.z + lz, reach: num(o.width, 0.82) + 0.15 });
  }
  if (!doors.length) return [];
  const out = [];
  for (const it of plan.items) {
    const r = !it.on && rooms.get(it.room);
    if (!r) continue;
    const x = r.x + num(it.x, 0), z = r.z + num(it.z, 0), half = Math.hypot(num(it.w, 0), num(it.d, 0)) / 2;
    if (doors.some((d) => d.level === r.level && Math.hypot(x - d.x, z - d.z) <= d.reach + half)) out.push([it.id, it.room, it.x, it.z, it.rot, it.w, it.d, it.h, it.y]);
  }
  return out;
}
export const labelKey = (plan) => JSON.stringify(plan.rooms.map((r) => [r.id, r.name, r.w, r.d, r.x, r.z, r.level]));

/** O que mudou nos móveis entre duas plantas: novos, removidos, remontar (forma) e só reposicionar. */
export function diffItems(prev, next) {
  const before = new Map(prev.items.map((it) => [it.id, it])), out = { added: [], removed: [], rebuilt: [], moved: [] };
  for (const it of next.items) {
    const old = before.get(it.id);
    if (!old) { out.added.push(it); continue; }
    before.delete(it.id);
    if (SHAPE_KEYS.some((k) => old[k] !== it[k]) || (it.type === 'escada' && STAIR_KEYS.some((k) => old[k] !== it[k]))) out.rebuilt.push(it);
    else if (JSON.stringify(old) !== JSON.stringify(it)) out.moved.push(it);
  }
  out.removed = [...before.values()];
  return out;
}

/** Pilha de desfazer/refazer: cada passo é a planta inteira (em JSON), que é pequena. */
export class History {
  constructor(limit = 60) { this.limit = limit; this.past = []; this.future = []; }
  push(snapshot) {
    this.past.push(snapshot);
    if (this.past.length > this.limit) this.past.shift();
    this.future.length = 0;
  }
  undo(current) {
    if (!this.past.length) return null;
    this.future.push(current);
    return this.past.pop();
  }
  redo(current) {
    if (!this.future.length) return null;
    this.past.push(current);
    return this.future.pop();
  }
  clear() { this.past.length = 0; this.future.length = 0; }
  get canUndo() { return this.past.length > 0; }
  get canRedo() { return this.future.length > 0; }
}
