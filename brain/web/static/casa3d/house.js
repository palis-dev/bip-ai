/* Casa 3D — a arquitetura da maquete: da planta (o formato de brain/map3d/schema.py) saem os pisos, as paredes com portas e
 * janelas, os rodapés, os tetos e os muros e gradis das áreas externas. Os móveis não são daqui: quem os monta é o
 * visualizador, com furniture/index.js.
 *
 * Como as paredes nascem: as quatro bordas de cada cômodo são quebradas nos pontos em que começa ou termina a borda oposta
 * de um vizinho. Cada pedaço é um TRECHO, com um vizinho só (parede interna, que aparece uma vez) ou nenhum (externa). Cada
 * trecho já sai com três versões prontas — cheia, cortada a meia altura e baixa — e os modos de parede só trocam qual delas
 * aparece: girar a câmera no modo recorte não refaz geometria nenhuma.
 *
 * No referencial de um trecho, `u` corre ao longo da parede e `v` a atravessa, positivo para FORA do cômodo A. A linha da
 * planta fica em v = 0: o cômodo A fica com a meia-parede de v = −WALL.inner a 0; do outro lado vem a meia-parede do vizinho
 * ou a camada externa. As aberturas são montadas num grupo próprio, com +Z apontando para dentro do cômodo e +X à direita
 * de quem olha a parede de lá.
 *
 * As portas ficam abertas como numa casa de verdade: a folha abre para dentro do cômodo em que se entra por ela (quarto,
 * banheiro e lavanderia abrem para dentro de si; a porta que dá para fora abre para dentro da casa), com a dobradiça no lado
 * que a planta diz; se lá ela não abre direito (closet raso, corredor estreito), abre para o outro lado. Num sobrado, as
 * paredes de baixo sobem até a laje do andar de cima.
 *
 * Onde uma escada sobe até o piso de um pavimento de cima, o piso e a laje de lá abrem um vão sobre ela, com guarda-corpo em
 * volta (menos por onde se chega), e o teto de baixo some no mesmo lugar. O desenho da escada vem de stairLayout(), do
 * construtor dela (furniture/decor_geral.js): o vão acompanha a escada que o visualizador monta.
 *
 * Roda também no Node (tests/js/casa3d_check.mjs): nada aqui toca em document ou window.
 */
import * as THREE from 'three';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
import { stairLayout } from './furniture/decor_geral.js';
import { box, cyl, grp, hex, lathe, mat, rbox, shade, tag } from './kit.js';

export const WALL = { inner: 0.06, outer: 0.12, half: 1.1, low: 0.12, baseboard: 0.07, fence: 1.8 };

const MODES = ['recorte', 'altas', 'meia', 'planta'];
const SIDES = ['n', 'l', 's', 'o'];
const OPPOSITE = { n: 's', s: 'n', l: 'o', o: 'l' };
const NORMAL = { n: [0, -1], s: [0, 1], l: [1, 0], o: [-1, 0] };
// giro em Y que põe o +Z de uma abertura apontando para dentro do cômodo que tem a parede desse lado
const FACING = { n: 0, s: Math.PI, l: -Math.PI / 2, o: Math.PI / 2 };
const OPENINGS = { porta: [0.82, 2.1], janela: [1.4, 1.2], vao: [1.2, 2.3], portao: [2.6, 2.3] };   // largura e altura quando a planta não diz
const PASSAGE = new Set(['porta', 'vao', 'portao']);
const FENCE_RANK = { nenhum: 0, grade: 1, muro: 2 };

const TOL = 0.03;           // bordas a menos disto uma da outra estão na mesma linha
const PROBE = 0.045;        // a que distância da ponta de um trecho se olha o que há em volta
const SLAB = 0.12;          // espessura da laje sob os cômodos fechados
const OUT_Y = -0.03;        // piso das áreas externas: um degrau abaixo do de dentro
const MURO_T = 0.14;        // espessura do muro
const GRADE_H = 1.2;        // altura do gradil
const CURB_T = 0.1;         // espessura da mureta em que o gradil se apoia
const PILLAR = 0.2;         // pilar de cada lado de um portão ou vão no muro
const BASE_T = 0.012;       // espessura do rodapé
const EDGE = 0.08;          // folga entre uma abertura e a ponta do trecho (ali chega a meia-parede da parede ao lado)
const HYST = 0.2;           // histerese do recorte, em metros
const HEADROOM = 2.0;       // altura livre sobre os degraus: onde a escada passa disso, o piso de cima se abre sobre ela
const WELL_RAIL = 0.95;     // altura do guarda-corpo em volta do vão da escada
const RAIL_OUT = 0.03;      // o guarda-corpo fica no piso, um pouco para fora da borda do vão
const SWINGS = [80, 70, 60, 50, 40].map((d) => (d * Math.PI) / 180);   // quanto a folha fica aberta: ~80°, menos se um móvel não deixa
const JAMB = 0.02, CASING = 0.05, PROUD = 0.015, LEAF = 0.04;   // marco, face da guarnição, saliência dela e espessura da folha

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const fin = (v, fallback) => ((typeof v === 'number' || (typeof v === 'string' && v.trim() !== '')) && Number.isFinite(+v) ? +v : fallback);
const list = (v) => (Array.isArray(v) ? v : []);

// ---------------------------------------------------------------------------------------------- geometria em lote
const XP = 1, XN = 2, YP = 4, YN = 8, ZP = 16, ZN = 32, ALL = 63;

/** Malhas escondidas (a versão cheia de uma parede rebaixada, o teto apagado) não podem segurar o clique de quem mira o piso. */
function raycastIfVisible(raycaster, intersects) {
  for (let o = this; o; o = o.parent) if (!o.visible) return false;      // `false` também poupa os filhos
  return THREE.Mesh.prototype.raycast.call(this, raycaster, intersects);
}

function quad(p, turned, ax, ay, az, bx, by, bz, cx, cy, cz, dx, dy, dz, nx, ny, nz) {
  const v = [ax, ay, az, bx, by, bz, cx, cy, cz, ax, ay, az, cx, cy, cz, dx, dy, dz];
  for (let i = 0; i < 18; i += 3) {
    const x = v[i], y = v[i + 1], z = v[i + 2];
    p.pos.push(x, y, z);
    p.nor.push(nx, ny, nz);
    const s = nx ? z : x, t = ny ? z : y;                                 // UV em metros, no plano da face
    if (turned) p.uv.push(t, s); else p.uv.push(s, t);
  }
}

/** Junta caixas e peças do kit por material; `flush` devolve uma malha por material (poucas chamadas de desenho). */
class Batch {
  constructor(sink) {
    this.sink = sink;                                                     // onde anotar as geometrias criadas (para o dispose)
    this.parts = new Map();
  }

  part(material) {
    let p = this.parts.get(material);
    if (!p) this.parts.set(material, (p = { pos: [], nor: [], uv: [], extra: [] }));
    return p;
  }

  /** Caixa alinhada aos eixos, só com as faces pedidas e o UV em metros (`turned` deita os veios da madeira na vertical). */
  box(material, x0, x1, y0, y1, z0, z1, faces = ALL, turned = false) {
    if (!(x1 - x0 > 1e-5 && y1 - y0 > 1e-5 && z1 - z0 > 1e-5)) return this;
    const p = this.part(material);
    if (faces & XP) quad(p, turned, x1, y0, z1, x1, y0, z0, x1, y1, z0, x1, y1, z1, 1, 0, 0);
    if (faces & XN) quad(p, turned, x0, y0, z0, x0, y0, z1, x0, y1, z1, x0, y1, z0, -1, 0, 0);
    if (faces & YP) quad(p, turned, x0, y1, z1, x1, y1, z1, x1, y1, z0, x0, y1, z0, 0, 1, 0);
    if (faces & YN) quad(p, turned, x0, y0, z0, x1, y0, z0, x1, y0, z1, x0, y0, z1, 0, -1, 0);
    if (faces & ZP) quad(p, turned, x0, y0, z1, x1, y0, z1, x1, y1, z1, x0, y1, z1, 0, 0, 1);
    if (faces & ZN) quad(p, turned, x1, y0, z0, x0, y0, z0, x0, y1, z0, x1, y1, z0, 0, 0, -1);
    return this;
  }

  /** Uma peça do kit (malha ou grupo, ainda solta): entra já na posição em que estiver. */
  add(object) {
    object.updateMatrixWorld(true);
    object.traverse((o) => {
      if (!o.isMesh) return;
      const g = o.geometry.index ? o.geometry.toNonIndexed() : o.geometry.clone();   // caixas vêm indexadas; rbox e torneados não
      for (const name of Object.keys(g.attributes)) if (name !== 'position' && name !== 'normal' && name !== 'uv') g.deleteAttribute(name);
      this.part(o.material).extra.push(g.applyMatrix4(o.matrixWorld));
    });
    return this;
  }

  flush(parent, o = {}) {
    const out = [];
    for (const [material, p] of this.parts) {
      const geos = p.extra.slice();
      if (p.pos.length) {
        const g = new THREE.BufferGeometry();
        g.setAttribute('position', new THREE.Float32BufferAttribute(p.pos, 3));
        g.setAttribute('normal', new THREE.Float32BufferAttribute(p.nor, 3));
        g.setAttribute('uv', new THREE.Float32BufferAttribute(p.uv, 2));
        geos.unshift(g);
      }
      if (!geos.length) continue;
      const geometry = (geos.length > 1 && mergeGeometries(geos)) || geos[0];
      const mesh = new THREE.Mesh(geometry, material);
      mesh.castShadow = o.cast !== false && !material.transparent;        // vidro não faz sombra
      mesh.receiveShadow = true;
      mesh.raycast = raycastIfVisible;
      if (o.name) mesh.name = o.name;
      if (o.data) Object.assign(mesh.userData, o.data);
      this.sink.push(geometry);
      parent.add(mesh);
      out.push(mesh);
    }
    this.parts.clear();
    return out;
  }
}

// ---------------------------------------------------------------------------------------------- a planta
function edgeOf(r, side) {
  if (side === 'n') return { axis: 'x', pos: r.z0, lo: r.x0, hi: r.x1 };
  if (side === 's') return { axis: 'x', pos: r.z1, lo: r.x0, hi: r.x1 };
  if (side === 'l') return { axis: 'z', pos: r.x1, lo: r.z0, hi: r.z1 };
  return { axis: 'z', pos: r.x0, lo: r.z0, hi: r.z1 };
}

function wallColor(r, side) {
  const w = r.room.wall && typeof r.room.wall === 'object' ? r.room.wall : {};
  const base = hex(w.color, '#f1ede4');
  return w.accent && w.accent.side === side ? hex(w.accent.color, base) : base;
}

/** Níveis e cômodos com as medidas conferidas: daqui para a frente ninguém mais precisa desconfiar da planta. */
function readPlan(src) {
  const levels = [], taken = new Set();
  for (const lv of list(src.levels)) {
    if (!lv || typeof lv !== 'object') continue;
    const id = String(lv.id ?? `nivel_${levels.length}`);
    if (taken.has(id)) continue;
    taken.add(id);
    levels.push({ id, elevation: fin(lv.elevation, levels.length * 3), rooms: [], walls: [], open: [], wells: [], vents: [] });
  }
  if (!levels.length) levels.push({ id: 'terreo', elevation: 0, rooms: [], walls: [], open: [], wells: [], vents: [] });
  const rooms = [], byId = new Map();
  list(src.rooms).forEach((room, i) => {
    if (!room || typeof room !== 'object') return;
    let id = String(room.id ?? `comodo_${i}`);
    while (byId.has(id)) id += '_';                                       // id repetido: o cômodo não some, só ganha outro nome
    const level = levels.find((lv) => lv.id === room.level) || levels[0];
    const x0 = fin(room.x, 0), z0 = fin(room.z, 0), outdoor = !!room.outdoor;
    const r = { id, room, level, index: rooms.length, x0, z0, x1: x0 + clamp(fin(room.w, 3), 0.3, 200), z1: z0 + clamp(fin(room.d, 3), 0.3, 200),
      h: clamp(fin(room.h, 2.7), 1.5, 12), closed: !outdoor, fence: Object.hasOwn(FENCE_RANK, room.fence) ? room.fence : outdoor ? 'muro' : 'nenhum',
      floor: null, ceiling: null };
    rooms.push(r);
    byId.set(id, r);
    level.rooms.push(r);
  });
  return { levels, rooms, byId };
}

function palette(ext) {
  const e = ext && typeof ext === 'object' ? ext : {};
  const color = hex(e.color, '#ebe5d9'), trim = hex(e.trim, '#fbfaf6');
  return {
    exterior: mat.wall(color),
    muro: mat.wall(shade(color, 0.9)),                                    // o muro, um tom abaixo da casa
    cap: mat.cap(hex(e.cap, '#3b3d42')),
    trim: mat.paint(trim, 0.42),
    concrete: mat.basic('#a3a19b', 0.92),
    threshold: mat.stone('#b8b3a9'),
    sill: mat.stone('#d3cec4'),
    iron: mat.metal('#2f3338', 0.55),
    sheet: mat.metal('#737980', 0.5),
    alu: mat.metal('#b9bcc0', 0.35),
    chrome: mat.chrome(),
    glass: mat.glass(),
    frosted: mat.glass('#e4ecee', 0.55),
    mark: mat.basic('#a9d3e6', 0.4),
  };
}

// ---------------------------------------------------------------------------------------------- trechos de parede
/** Quebra as bordas dos cômodos de um pavimento em trechos e decide o que cada um é: interna, externa, muro, gradil ou nada. */
function traceWalls(ctx, level) {
  for (const A of level.rooms) for (const side of SIDES) {
    const e = edgeOf(A, side), near = [];
    for (const o of level.rooms) {
      if (o === A) continue;
      const f = edgeOf(o, OPPOSITE[side]);
      if (Math.abs(f.pos - e.pos) > TOL) continue;
      const lo = Math.max(e.lo, f.lo), hi = Math.min(e.hi, f.hi);
      if (hi - lo > TOL) near.push({ room: o, lo, hi });
    }
    const stops = [e.lo, e.hi];
    for (const n of near) for (const c of [n.lo, n.hi]) if (stops.every((s) => Math.abs(s - c) > TOL)) stops.push(c);
    stops.sort((p, q) => p - q);
    for (let i = 0; i + 1 < stops.length; i++) {
      const a = stops[i], b = stops[i + 1], mid = (a + b) / 2;
      let B = null;                                                       // quem está do outro lado (se a planta sobrepuser dois, o fechado ganha)
      for (const n of near) if (n.lo < mid && mid < n.hi && (!B || (n.room.closed && !B.closed))) B = n.room;
      let kind;
      if (A.closed) {
        if (B && B.closed) {
          if (B.index < A.index) continue;                                // parede interna: já saiu pelo lado do outro cômodo
          kind = 'interna';
        } else kind = 'externa';
      } else {
        if (B && B.closed) continue;                                      // a parede é do cômodo fechado: sai na vez dele
        if (B && B.index < A.index) continue;                             // entre duas áreas externas, uma vez só
        kind = B && FENCE_RANK[B.fence] < FENCE_RANK[A.fence] ? B.fence : A.fence;   // …e vale o cercado mais leve dos dois
      }
      const wall = newWall(ctx, level, A, B, side, e, a, b, kind, i);
      if (kind !== 'nenhum') level.walls.push(wall);
      else if (!B) level.open.push(wall);                                 // borda livre e sem cerca: só o acabamento do piso
    }
  }
}

function newWall(ctx, level, A, B, side, e, a, b, kind, n) {
  const [nx, nz] = NORMAL[side], { M } = ctx, fence = kind === 'muro' || kind === 'grade';
  // `between`: muro ou gradil entre duas áreas externas (garagem e jardim) — no recorte ele baixa olhado de qualquer lado
  const seg = { id: `${A.id}:${side}:${n}`, level: level.id, roomA: A.id, roomB: B ? B.id : null, axis: e.axis, pos: e.pos, a, b,
    exterior: kind === 'externa' || (fence && !B), between: fence && !!B, normal: { x: nx, z: nz }, lowered: false, group: new THREE.Group(), kind, side, height: 0 };
  const S = { seg, level, A, B, kind, side, sgn: nx + nz, base: fence ? -SLAB : 0, adj: [0, 0], ua: a, ub: b, ends: [EDGE, EDGE], cuts: [], layers: [],
    H: 0, tA: 0, tB: 0, variants: {}, groups: [], doors: null };
  if (kind === 'interna') {
    S.H = Math.max(A.h, B.h); S.tA = S.tB = WALL.inner;
    S.layers = [{ v0: -WALL.inner, v1: 0, mat: mat.wall(wallColor(A, side)), adj: [0, 0] },
      { v0: 0, v1: WALL.inner, mat: mat.wall(wallColor(B, OPPOSITE[side])), adj: [0, 0] }];
  } else if (kind === 'externa') {
    S.H = A.h; S.tA = WALL.inner; S.tB = WALL.outer;
    S.layers = [{ v0: -WALL.inner, v1: 0, mat: mat.wall(wallColor(A, side)), adj: [0, 0] }, { v0: 0, v1: WALL.outer, mat: M.exterior, adj: S.adj }];
  } else if (fence) {
    const t = kind === 'muro' ? MURO_T : CURB_T;
    S.H = kind === 'muro' ? WALL.fence : GRADE_H; S.tA = S.tB = t / 2;
    S.layers = [{ v0: -t / 2, v1: t / 2, mat: M.muro, adj: S.adj }];
  }
  seg.height = S.H;
  seg.group.name = `parede:${seg.id}`;
  return S;
}

/** Acerta as pontas: a camada de fora dá a volta nos cantos livres da casa, e os muros encostam uns nos outros e na casa. */
function fitEnds(level) {
  const closedAt = (x, z) => level.rooms.some((r) => r.closed && x > r.x0 && x < r.x1 && z > r.z0 && z < r.z1);
  const probe = (S, u, v) => (S.seg.axis === 'x' ? closedAt(u, S.seg.pos + S.sgn * v) : closedAt(S.seg.pos + S.sgn * v, u));
  const tips = (T) => (T.seg.axis === 'x' ? [[T.seg.a, T.seg.pos], [T.seg.b, T.seg.pos]] : [[T.seg.pos, T.seg.a], [T.seg.pos, T.seg.b]]);
  const fences = level.walls.filter((S) => S.kind === 'muro' || S.kind === 'grade');
  for (const S of level.walls) {
    if (S.kind === 'interna') continue;
    for (const end of [0, 1]) {
      const u = end ? S.seg.b : S.seg.a, past = u + (end ? PROBE : -PROBE);
      const house = probe(S, past, -PROBE) || probe(S, past, PROBE);      // há cômodo fechado logo depois da ponta?
      if (S.kind === 'externa') {
        // canto livre: a parede que corre em X leva a camada de fora até fechar o canto; a que corre em Z só encosta nela
        if (S.seg.axis === 'x' && !house) S.adj[end] = WALL.outer;
        // canto de dentro (a casa continua do lado de fora, depois da ponta): a camada de fora da parede do vizinho ocupa os
        // primeiros 12 cm do trecho, e nenhuma abertura pode começar ali
        if (probe(S, past, PROBE)) S.ends[end] = WALL.outer + 0.03;
        continue;
      }
      if (house) { S.adj[end] = -WALL.outer; continue; }                  // o muro morre na face de fora da parede da casa
      const [px, pz] = S.seg.axis === 'x' ? [u, S.seg.pos] : [S.seg.pos, u];
      const meet = fences.filter((T) => T !== S && tips(T).some(([x, z]) => Math.abs(x - px) <= TOL && Math.abs(z - pz) <= TOL));
      if (meet.some((T) => T.seg.axis === S.seg.axis)) continue;          // o muro segue em linha reta: só encosta
      const cross = meet.filter((T) => T.seg.axis !== S.seg.axis);
      if (!cross.length) continue;
      const half = Math.max(...cross.map((T) => T.tA));
      S.adj[end] = cross.length === 1 && S.seg.axis === 'x' ? half : -half;   // num canto, o que corre em X cobre a quina
    }
    S.ua = S.seg.a + Math.max(0, -S.adj[0]);
    S.ub = S.seg.b - Math.max(0, -S.adj[1]);
  }
}

/** Num sobrado, as paredes de baixo sobem até a laje do pavimento de cima onde há cômodo em cima (a montagem deixa uns 25 cm
 *  entre o pé-direito e o piso de cima): sem fresta entre os andares. O teto do cômodo continua na altura dele. */
function stackLevels(ctx) {
  const order = ctx.levels.slice().sort((p, q) => p.elevation - q.elevation);
  order.forEach((L, i) => {
    const N = order.slice(i + 1).find((M) => M.elevation > L.elevation + 1.5 && M.rooms.length);
    if (!N) return;
    const roof = N.elevation - SLAB - L.elevation;
    const above = (x, z) => N.rooms.some((r) => x > r.x0 - TOL && x < r.x1 + TOL && z > r.z0 - TOL && z < r.z1 + TOL);
    for (const S of L.walls) {
      if (S.kind !== 'interna' && S.kind !== 'externa') continue;          // muro e gradil ficam como são
      if (roof <= S.H + 0.005 || roof > S.H + 1.2) continue;                // já encosta, ou é pé-direito duplo
      const mid = (S.seg.a + S.seg.b) / 2;
      if (S.seg.axis === 'x' ? above(mid, S.seg.pos) : above(S.seg.pos, mid)) S.H = S.seg.height = roof;
    }
  });
}

// máscara de faces no referencial do trecho
const F = { U0: 1, U1: 2, V0: 4, V1: 8, TOP: 16, BOT: 32 };
const F_SIDES = 15, F_ALL = 63;

/** O retângulo (mundo, XZ) de um intervalo u × v do trecho. */
function rectOf(S, u0, u1, v0, v1) {
  const p = S.seg.pos, c0 = S.sgn > 0 ? p + v0 : p - v1, c1 = S.sgn > 0 ? p + v1 : p - v0;
  return S.seg.axis === 'x' ? { minX: u0, maxX: u1, minZ: c0, maxZ: c1 } : { minX: c0, maxX: c1, minZ: u0, maxZ: u1 };
}

/** Uma caixa dada no referencial do trecho (u ao longo, v atravessando), só com as faces de `faces`. */
function put(S, B, material, u0, u1, y0, y1, v0, v1, faces = F_ALL) {
  const r = rectOf(S, u0, u1, v0, v1), alongX = S.seg.axis === 'x', out = S.sgn > 0;
  let w = (faces & F.TOP ? YP : 0) | (faces & F.BOT ? YN : 0);
  if (faces & F.U0) w |= alongX ? XN : ZN;
  if (faces & F.U1) w |= alongX ? XP : ZP;
  if (faces & F.V0) w |= alongX ? (out ? ZN : ZP) : out ? XN : XP;
  if (faces & F.V1) w |= alongX ? (out ? ZP : ZN) : out ? XP : XN;
  B.box(material, r.minX, r.maxX, y0, y1, r.minZ, r.maxZ, w);
}

/** Os panos do trecho entre as passagens (porta, vão, portão); `grow` alarga cada passagem. Com `low`, a janela com peitoril
 *  abaixo disso também interrompe (o rodapé não atravessa a janela que desce até o chão). */
function spans(S, grow = 0, from = S.seg.a, to = S.seg.b, low = 0) {
  const out = [];
  let u = from;
  for (const O of S.cuts) {
    if (!O.passage && !(O.s < low)) continue;
    if (O.u0 - grow > u) out.push([u, O.u0 - grow]);
    u = Math.max(u, O.u1 + grow);
  }
  if (to > u) out.push([u, to]);
  return out;
}

/** As peças de alvenaria do trecho cortado na altura T: panos inteiros entre aberturas, peitoris e vergas. */
function pieces(S, T) {
  const out = [];
  const pane = (u0, u1, left, right) => {
    if (u1 - u0 < 1e-4) return;
    if (S.kind !== 'muro' || !(left || right)) { out.push({ u0, u1, y0: S.base, y1: T, cap: true }); return; }
    const p0 = left ? Math.min(u1, u0 + PILLAR) : u0, p1 = right ? Math.max(p0, u1 - PILLAR) : u1;   // no muro, um pilar de cada lado da passagem
    if (left) out.push({ u0, u1: p0, y0: S.base, y1: T, cap: true, pillar: true });
    if (p1 - p0 > 1e-4) out.push({ u0: p0, u1: p1, y0: S.base, y1: T, cap: true });
    if (right && u1 - p1 > 1e-4) out.push({ u0: p1, u1, y0: S.base, y1: T, cap: true, pillar: true });
  };
  let u = S.seg.a, gate = false;
  for (const O of S.cuts) {
    if (O.s >= T - 0.02) continue;                                        // abertura toda acima do corte: aqui a parede é inteira
    pane(u, O.u0, gate, O.passage);
    if (O.s > 0.02) out.push({ u0: O.u0, u1: O.u1, y0: S.base, y1: O.s, cap: false });
    if (O.t < T - 0.02) out.push({ u0: O.u0, u1: O.u1, y0: O.t, y1: T, cap: true });
    u = O.u1;
    gate = O.passage;
  }
  pane(u, S.seg.b, gate, false);
  return out;
}

/** Assenta uma peça: as camadas da parede e a tampa escura. `coping` (muro inteiro) troca a tampa por uma capa saliente. */
function lay(ctx, S, B, c, coping) {
  const { M } = ctx, { a, b } = S.seg, first = c.u0 <= a + 1e-6, last = c.u1 >= b - 1e-6;
  const under = c.y0 > S.base + 1e-6 ? F.BOT : 0;                          // verga: a face de baixo aparece
  S.layers.forEach((L, i) => {
    const u0 = first ? a - L.adj[0] : c.u0, u1 = last ? b + L.adj[1] : c.u1;
    if (c.pillar) {
      const half = PILLAR / 2, top = coping ? c.y1 + 0.07 : c.y1;
      put(S, B, L.mat, u0, u1, c.y0, top, -half, half, F_SIDES);
      if (coping) put(S, B, M.cap, u0 - 0.015, u1 + 0.015, top, top + 0.03, -half - 0.015, half + 0.015);
      else put(S, B, M.cap, u0, u1, top - 0.01, top, -half, half, F.TOP);
      return;
    }
    if (coping && c.cap) {
      const o0 = first && L.adj[0] > 0 ? 0.015 : 0, o1 = last && L.adj[1] > 0 ? 0.015 : 0;
      put(S, B, L.mat, u0, u1, c.y0, c.y1 - 0.03, L.v0, L.v1, F_SIDES | under);
      put(S, B, M.cap, u0 - o0, u1 + o1, c.y1 - 0.03, c.y1, L.v0 - 0.015, L.v1 + 0.015);
      return;
    }
    let faces = F_SIDES | under | (c.cap ? 0 : F.TOP);                     // sem tampa (peitoril): o topo sai na cor da parede
    if (S.layers.length > 1) faces &= ~(i ? F.V0 : F.V1);                  // as costas das duas camadas nunca aparecem
    put(S, B, L.mat, u0, u1, c.y0, c.y1, L.v0, L.v1, faces);
    if (c.cap) put(S, B, M.cap, u0, u1, c.y1 - 0.01, c.y1, L.v0, L.v1, F.TOP);
    // canto livre: o pedaço da camada de fora que passa da ponta mostra as costas quando a parede ao lado é rebaixada
    if (i && first && L.adj[0] > 0) put(S, B, L.mat, u0, a, c.y0, c.y1, L.v0, L.v1, F.V0);
    if (i && last && L.adj[1] > 0) put(S, B, L.mat, b, u1, c.y0, c.y1, L.v0, L.v1, F.V0);
  });
}

/** O gradil em cima da mureta: postes, duas travessas e as barras. */
function railing(ctx, S, B) {
  const iron = ctx.M.iron, y0 = WALL.low, y1 = S.H, post = 0.045, bar = 0.012;
  for (const [u0, u1] of spans(S, 0, S.ua, S.ub)) {
    const len = u1 - u0;
    if (len < 0.12) continue;
    const n = Math.max(1, Math.ceil(len / 2.2)), step = (len - post) / n;
    for (let i = 0; i <= n; i++) {
      const u = u0 + post / 2 + i * step;
      put(S, B, iron, u - post / 2, u + post / 2, y0, y1, -post / 2, post / 2, F_SIDES | F.TOP);
    }
    put(S, B, iron, u0, u1, y1 - 0.07, y1 - 0.04, -0.012, 0.012, F.V0 | F.V1 | F.TOP | F.BOT);
    put(S, B, iron, u0, u1, y0 + 0.06, y0 + 0.09, -0.012, 0.012, F.V0 | F.V1 | F.TOP | F.BOT);
    const k = Math.max(1, Math.round(len / 0.11));
    for (let i = 1; i < k; i++) {
      const u = u0 + (len * i) / k;
      put(S, B, iron, u - bar / 2, u + bar / 2, y0 + 0.09, y1 - 0.07, -bar / 2, bar / 2, F_SIDES);
    }
  }
}

/** Os trechos [u0, u1] de `runs` em que há chão junto da parede, na faixa `v` dela: sobre o vão de uma escada não há rodapé. */
function onFloor(S, runs, v) {
  const p = S.seg.pos, c = S.sgn > 0 ? p + v : p - v, alongX = S.seg.axis === 'x';
  let out = runs, cut = false;
  for (const q of S.level.wells.flatMap((W) => W.holes)) {
    const [lo, hi, a, b] = alongX ? [q[1], q[3], q[0], q[2]] : [q[0], q[2], q[1], q[3]];
    if (!(c > lo && c < hi)) continue;
    out = out.flatMap(([u0, u1]) => [[u0, Math.min(u1, a)], [Math.max(u0, b), u1]]).filter(([u0, u1]) => u1 - u0 > 1e-3);
    cut = true;
  }
  if (!cut) return out;
  // a sobra do corte que fica dentro da parede do lado (o vão encosta na quina) sai: a ponta dela cairia na face daquela parede
  const walls = wallRects(S.level);
  return out.filter(([u0, u1]) => { const m = (u0 + u1) / 2; return !walls.some((r) => (alongX ? inRect(r, m, c) : inRect(r, c, m))); });
}

/** Uma das versões do trecho ('cheia', 'meia' ou 'baixa'), pronta num grupo. */
function raise(ctx, S, variant) {
  const { M } = ctx, g = new THREE.Group(), B = new Batch(ctx.geometries), full = variant === 'cheia';
  const cut = variant === 'meia' ? WALL.half : WALL.low;
  const T = S.kind === 'grade' ? WALL.low : full ? S.H : Math.min(S.H, cut);     // o gradil é sempre a mureta, com ou sem as barras
  g.name = variant;
  for (const c of pieces(S, T)) lay(ctx, S, B, c, full && S.kind === 'muro');
  if (S.kind === 'grade' && full) railing(ctx, S, B);
  if (variant !== 'baixa' && S.A.closed) {
    // rodapé nas faces de dentro; para na guarnição das portas e dos vãos e no peitoril da janela que desce até o chão
    const faces = [[-S.tA - BASE_T, -S.tA, F.V0]];
    if (S.kind === 'interna') faces.push([S.tB, S.tB + BASE_T, F.V1]);
    const runs = spans(S, CASING - JAMB, S.seg.a, S.seg.b, WALL.baseboard + 0.01);
    for (const [v0, v1, face] of faces) for (const [u0, u1] of onFloor(S, runs, (v0 + v1) / 2)) put(S, B, M.trim, u0, u1, 0, WALL.baseboard, v0, v1, face | F.TOP | F.U0 | F.U1);
  }
  if (!full) {
    // janela que ficou acima do corte: um risco de vidro no topo da parede diz onde ela está
    const vc = (S.tB - S.tA) / 2;
    for (const O of S.cuts) if (O.kind === 'janela' && O.s >= T - 0.02) put(S, B, M.mark, O.u0, O.u1, T, T + 0.004, vc - 0.025, vc + 0.025, F_ALL & ~F.BOT);
  }
  B.flush(g);
  return g;
}

function sameFloor(A, B) {
  const fa = (A && A.room.floor) || {}, fb = (B && B.room.floor) || {};
  return !!A && !!B && fa.material === fb.material && fa.color === fb.color;
}

/** As três versões de cada trecho, as soleiras (que valem para todas) e o grupo onde entram as portas e janelas. */
function raiseWalls(ctx, level) {
  const { M } = ctx;
  for (const S of level.walls) {
    const cheia = raise(ctx, S, 'cheia');
    const meia = S.kind === 'grade' || S.H <= WALL.half + 0.02 ? cheia : raise(ctx, S, 'meia');
    const baixa = S.H <= WALL.low + 0.02 ? cheia : raise(ctx, S, 'baixa');
    S.variants = { cheia, meia, baixa };
    S.groups = [...new Set([cheia, meia, baixa])];
    S.doors = new THREE.Group();
    S.doors.name = 'aberturas';
    const B = new Batch(ctx.geometries), fixed = new THREE.Group();
    fixed.name = 'soleiras';
    for (const O of S.cuts) {
      if (!O.passage) continue;
      // no muro, a base segue por baixo da passagem; na casa, soleira de pedra onde o piso muda ou a porta dá para fora
      if (S.base < 0) put(S, B, M.concrete, O.u0, O.u1, S.base, OUT_Y + 0.004, -S.tA, S.tB, F.TOP | F.V0 | F.V1);
      else if (S.kind === 'externa' || !sameFloor(S.A, S.B)) put(S, B, M.threshold, O.u0, O.u1, 0, 0.004, -S.tA, S.tB, F_ALL & ~F.BOT);
    }
    B.flush(fixed);
    S.seg.group.add(...S.groups, S.doors);
    if (fixed.children.length) S.seg.group.add(fixed);
    level.group.add(S.seg.group);
  }
}

// ---------------------------------------------------------------------------------------------- aberturas
/** Prende cada abertura da planta a um trecho de parede e ao intervalo dele (planta torta não derruba a casa). */
function placeOpenings(ctx, plan) {
  const ops = [], taken = new Set();
  list(plan.openings).forEach((op, i) => {
    if (!op || typeof op !== 'object') return;
    let id = String(op.id ?? `abertura_${i}`);
    while (taken.has(id)) id += '_';
    taken.add(id);
    const room = ctx.byId.get(String(op.room)) || null, kind = Object.hasOwn(OPENINGS, op.kind) ? op.kind : 'porta';
    const O = { id, op, kind, room, level: room ? room.level : ctx.levels[0], S: null, passage: PASSAGE.has(kind), group: new THREE.Group(),
      edge: null, blocked: false, x: 0, z: 0, width: 0, uc: 0, u0: 0, u1: 0, s: 0, t: 0, lintel: false };
    O.group.name = `abertura:${id}`;
    O.group.userData.openingId = id;
    ops.push(O);
    if (!room || !SIDES.includes(op.wall)) return;
    const e = edgeOf(room, op.wall), len = e.hi - e.lo;
    O.width = clamp(fin(op.width, OPENINGS[kind][0]), 0.3, Math.max(0.3, len));
    O.uc = e.lo + clamp(fin(op.offset, len / 2), 0, len);
    O.edge = e;
    // o trecho dessa borda que mais cobre a abertura (se ela cai em dois, ganha o que leva ao cômodo de `to`)
    let best = null, score = -Infinity;
    for (const S of room.level.walls) {
      if (S.seg.axis !== e.axis || Math.abs(S.seg.pos - e.pos) > TOL) continue;
      if (!(S.A === room && S.side === op.wall) && !(S.B === room && S.side === OPPOSITE[op.wall])) continue;
      if (S.kind === 'grade' && !O.passage) continue;                     // gradil não tem janela
      const cover = Math.min(S.seg.b, O.uc + O.width / 2) - Math.max(S.seg.a, O.uc - O.width / 2), other = S.A === room ? S.B : S.A;
      const sc = cover + (cover > 0 && op.to && other && other.id === op.to ? 0.25 : 0);
      if (sc > score) { best = S; score = sc; }
    }
    if (best) { O.S = best; best.cuts.push(O); }
  });
  for (const level of ctx.levels) for (const S of level.walls) {
    S.cuts.sort((p, q) => p.uc - q.uc);
    const end = S.ub - S.ends[1];
    let cursor = S.ua + S.ends[0];
    for (const O of S.cuts) {
      const w = Math.min(O.width, end - cursor), top = S.H;
      const s = O.kind === 'janela' ? clamp(fin(O.op.sill, 1), 0, top) : 0;
      let t = s + Math.max(0.2, fin(O.op.height, OPENINGS[O.kind][1]));
      if (t >= top - (O.kind === 'vao' || S.base < 0 ? 0.15 : 0.05)) t = top;   // quase no topo: vai até o topo, sem verga
      if (w < 0.28 || t - s < 0.25) { O.S = null; O.blocked = true; continue; }   // não coube: a parede fica inteira ali
      O.u0 = clamp(O.uc - w / 2, cursor, end - w);
      O.u1 = O.u0 + w;
      O.s = s; O.t = t; O.lintel = t < top;
      cursor = O.u1 + 0.06;
    }
    S.cuts = S.cuts.filter((O) => O.S === S);
  }
  for (const O of ops) {
    // o centro no mundo: no trecho, se coube num; senão, onde a planta manda
    const S = O.S, e = S ? S.seg : O.edge;
    if (!e) continue;
    const uc = S ? (O.u0 + O.u1) / 2 : O.uc;
    if (!S) { O.s = O.kind === 'janela' ? clamp(fin(O.op.sill, 1), 0, 6) : 0; O.t = O.s + Math.max(0.2, fin(O.op.height, OPENINGS[O.kind][1])); }
    O.x = e.axis === 'x' ? uc : e.pos;
    O.z = e.axis === 'x' ? e.pos : uc;
  }
  return ops;
}

function styleOf(O, S) {
  const s = String(O.op.style || '').toLowerCase();
  if (O.kind === 'janela') return s.includes('bascul') ? 'basculante' : 'correr';
  if (O.kind === 'portao') return s === '' || s.includes('grade') ? 'grade' : 'chapa';
  if (s.includes('correr')) return 'correr';
  if (s.includes('vidro')) return 'vidro';
  return s.includes('grade') || (S.kind === 'grade' && !s) ? 'grade' : 'madeira';
}

/** Maçaneta de alavanca dos dois lados da folha: espelho, haste, alavanca e a entrada da chave. */
function handles(ctx, B, x, y, dir) {
  const ch = ctx.M.chrome;
  for (const s of [1, -1]) {
    const face = s > 0 ? 0 : -LEAF;
    const along = (r, len, z, yy) => {
      const c = cyl(r, len, ch, 0, 0, 0, { seg: 16 });
      c.rotation.x = Math.PI / 2;
      c.position.set(x, yy, face + s * z);
      return c;
    };
    B.add(along(0.026, 0.008, 0.004, y)).add(along(0.009, 0.05, 0.029, y)).add(along(0.012, 0.004, 0.002, y - 0.09));
    B.add(rbox(0.12, 0.018, 0.018, ch, x - dir * 0.047, y - 0.009, face + s * 0.052, 0.007));
  }
}

function hinges(ctx, B, y0, y1) {
  for (const y of [y0 + 0.18, (y0 + y1) / 2, y1 - 0.18]) B.add(cyl(0.008, 0.1, ctx.M.chrome, 0, y - 0.05, 0.005, { seg: 10 }));
}

// As folhas são montadas no referencial da dobradiça: saem dela para +x (`dir` = 1) ou −x, com a face que abre em z = 0.
const reach = (dir, p, q) => (dir > 0 ? [p, q] : [-q, -p]);

/** Os móveis da planta como retângulos girados no chão (mundo XZ), com a faixa de altura, por cômodo: a folha de uma porta só
 *  abre até onde não atravessa nenhum. Tapete e o que vai em cima de outro móvel não contam (quem segura já conta). */
function footprints(src, ctx) {
  const out = new Map();
  for (const it of list(src.items)) {
    if (!it || typeof it !== 'object' || it.on) continue;
    const r = ctx.byId.get(String(it.room)), w = fin(it.w, 0), d = fin(it.d, 0), h = fin(it.h, 0);
    if (!r || !(w > 0) || !(d > 0) || h < 0.05) continue;
    const a = (fin(it.rot, 0) * Math.PI) / 180, c = Math.cos(a), s = Math.sin(a), x = r.x0 + fin(it.x, 0), z = r.z0 + fin(it.z, 0);
    // o x do móvel vira (c, −s) no mundo e o z vira (s, c), como no rotation.y do visualizador
    const poly = [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([u, v]) => [x + (u * w * c + v * d * s) / 2, z + (-u * w * s + v * d * c) / 2]);
    const y0 = fin(it.y, 0);
    if (!out.has(r.id)) out.set(r.id, []);
    out.get(r.id).push({ poly, y0, y1: y0 + h });
  }
  return out;
}

/** Dois polígonos convexos (XZ) se cruzam? Eixos separadores. */
function overlaps(P, Q) {
  for (const poly of [P, Q]) for (let i = 0; i < poly.length; i++) {
    const [x0, z0] = poly[i], [x1, z1] = poly[(i + 1) % poly.length], nx = z1 - z0, nz = x0 - x1;
    let p0 = Infinity, p1 = -Infinity, q0 = Infinity, q1 = -Infinity;
    for (const [x, z] of P) { const k = x * nx + z * nz; p0 = Math.min(p0, k); p1 = Math.max(p1, k); }
    for (const [x, z] of Q) { const k = x * nx + z * nz; q0 = Math.min(q0, k); q1 = Math.max(q1, k); }
    if (p1 <= q0 || q1 <= p0) return false;
  }
  return true;
}

/** Quanto a folha fica aberta: ~80°, ou o maior ângulo menor que isso em que ela não atravessa um móvel do cômodo para onde abre
 *  (o toalheiro atrás da porta do banheiro, o armário ao lado dela) nem a parede do outro lado dele (closet raso, corredor
 *  estreito). Se nenhum passa livre dos móveis, fica no maior que cabe no cômodo. */
function leafSwing(ctx, g, o, px, pz, w, y0, y1) {
  const near = (ctx.items.get(o.into) || []).filter((it) => it.y1 > y0 + 0.02 && it.y0 < y1 - 0.02);
  const R = o.into != null ? ctx.byId.get(o.into) : null, m = R && R.closed ? WALL.inner + 0.01 : WALL.outer + 0.01;
  const dir = -o.hinge, gc = Math.cos(g.rotation.y), gs = Math.sin(g.rotation.y);
  let roomy = null;
  for (const swing of SWINGS) {
    const a = o.hinge * swing, c = Math.cos(a), s = Math.sin(a);
    const leaf = [[0.01, -LEAF + 0.004], [w - 0.01, -LEAF + 0.004], [w - 0.01, -0.004], [0.01, -0.004]].map(([u, v]) => {
      const lx = dir * u, x = px + lx * c + v * s, z = pz - lx * s + v * c;           // da folha para o grupo da porta…
      return [g.position.x + x * gc + z * gs, g.position.z - x * gs + z * gc];       // …e do grupo para o mundo
    });
    // a ponta solta (os dois cantos de fora) fica aquém da parede do outro lado do cômodo
    if (R && ![leaf[1], leaf[2]].every(([x, z]) => x > R.x0 + m && x < R.x1 - m && z > R.z0 + m && z < R.z1 - m)) continue;
    if (roomy === null) roomy = swing;
    if (!near.some((it) => overlaps(leaf, it.poly))) return swing;
  }
  return roomy ?? SWINGS[SWINGS.length - 1];
}

/** A folha (`leaf` de largura, aberta `swing`) cabe no cômodo do lado A (ou B) do trecho sem passar da parede da frente? */
function roomFor(S, sideA, leaf, swing) {
  const r = sideA ? S.A : S.B;
  if (!r) return true;                                                     // dá para fora da casa: nada na frente
  const depth = S.seg.axis === 'x' ? r.z1 - r.z0 : r.x1 - r.x0;
  return (sideA ? S.tA : S.tB) + leaf * Math.sin(swing) + (r.closed ? WALL.inner : WALL.outer) + 0.02 <= depth;
}

/** Folha de madeira com duas almofadas em relevo. */
function woodLeaf(ctx, B, w, y0, y1, dir, color) {
  const wood = mat.wood(color, 0.5), groove = mat.wood(shade(color, 0.62), 0.6);
  const [a, b] = reach(dir, 0.003, w), h = y1 - y0, m = clamp(w * 0.16, 0.05, 0.12), mid = y0 + clamp(h * 0.45, 0.6, 0.98);
  B.box(wood, a, b, y0, y1, -LEAF, 0, ALL, true);
  const panels = h > 1.4 ? [[y0 + 0.2, mid - 0.07], [mid + 0.07, y1 - 0.13]] : [[y0 + 0.14, y1 - 0.12]];
  for (const [p0, p1] of panels) {
    if (p1 - p0 < 0.15 || w - 2 * m < 0.15) continue;
    const [g0, g1] = reach(dir, m, w - m), [r0, r1] = reach(dir, m + 0.018, w - m - 0.018);
    B.box(groove, g0, g1, p0, p1, 0, 0.003, ALL & ~ZN);                                  // friso escuro em volta…
    B.box(groove, g0, g1, p0, p1, -LEAF - 0.003, -LEAF, ALL & ~ZP);
    B.box(wood, r0, r1, p0 + 0.018, p1 - 0.018, 0, 0.008, ALL & ~ZN, true);              // …e a almofada em relevo
    B.box(wood, r0, r1, p0 + 0.018, p1 - 0.018, -LEAF - 0.008, -LEAF, ALL & ~ZP, true);
  }
  handles(ctx, B, dir * (w - 0.065), y0 + Math.min(1.0, h * 0.5), dir);
  hinges(ctx, B, y0, y1);
}

/** Folha de vidro: quadro pintado, uma travessa e o vidro. */
function glassLeaf(ctx, B, w, y0, y1, dir) {
  const { M } = ctx, st = clamp(w * 0.14, 0.05, 0.09), h = y1 - y0, zg = -LEAF / 2;
  const [a, a1] = reach(dir, 0.003, st), [b0, b] = reach(dir, w - st, w), [i0, i1] = reach(dir, st, w - st);
  B.box(M.trim, a, a1, y0, y1, -LEAF, 0).box(M.trim, b0, b, y0, y1, -LEAF, 0);
  B.box(M.trim, i0, i1, y1 - st, y1, -LEAF, 0).box(M.trim, i0, i1, y0, y0 + 2 * st, -LEAF, 0);
  if (h > 1.4) B.box(M.trim, i0, i1, y0 + h * 0.46, y0 + h * 0.46 + 0.055, -LEAF, 0);
  B.box(M.glass, i0, i1, y0 + 2 * st, y1 - st, zg - 0.004, zg + 0.004);
  handles(ctx, B, dir * (w - st / 2), y0 + Math.min(1.0, h * 0.5), dir);
  hinges(ctx, B, y0, y1);
}

/** Folha de grade: quadro de tubo, barras verticais e a caixa da fechadura. */
function barLeaf(ctx, B, w, y0, y1, dir) {
  const { M } = ctx, t = 0.035, z0 = -0.035, z1 = -0.005, zc = (z0 + z1) / 2, h = y1 - y0;
  const [a, a1] = reach(dir, 0.003, t), [b0, b] = reach(dir, w - t, w), [i0, i1] = reach(dir, t, w - t);
  B.box(M.iron, a, a1, y0, y1, z0, z1).box(M.iron, b0, b, y0, y1, z0, z1);
  B.box(M.iron, i0, i1, y1 - t, y1, z0, z1).box(M.iron, i0, i1, y0, y0 + t, z0, z1);
  B.box(M.iron, i0, i1, y0 + h * 0.5, y0 + h * 0.5 + 0.025, zc - 0.01, zc + 0.01);
  const n = Math.max(1, Math.round((w - 2 * t) / 0.1));
  for (let i = 1; i < n; i++) {
    const x = dir * (t + ((w - 2 * t) * i) / n);
    B.box(M.iron, x - 0.007, x + 0.007, y0 + t, y1 - t, zc - 0.007, zc + 0.007);
  }
  const [k0, k1] = reach(dir, w - t - 0.075, w - t);
  B.box(M.iron, k0, k1, y0 + h * 0.5 - 0.06, y0 + h * 0.5 + 0.085, -LEAF, 0);
  handles(ctx, B, dir * (w - t - 0.035), y0 + h * 0.5 + 0.03, dir);
  hinges(ctx, B, y0, y1);
}

/** Porta de correr: duas folhas de vidro em trilhos, uma parada e a outra quase toda aberta por cima dela. */
function slidingDoor(ctx, B, o, clear, head) {
  const { M } = ctx, zc = (o.tIn - o.tOut) / 2, lw = clear / 2 + 0.025, st = Math.min(0.045, lw * 0.2), y0 = 0.012, y1 = head - 0.003;
  B.box(M.alu, -clear / 2, clear / 2, 0, y0, zc - 0.04, zc + 0.04);                       // trilho no chão
  const leaf = (x0, z) => {
    const x1 = x0 + lw;
    B.box(M.trim, x0, x0 + st, y0, y1, z - 0.015, z + 0.015).box(M.trim, x1 - st, x1, y0, y1, z - 0.015, z + 0.015);
    B.box(M.trim, x0 + st, x1 - st, y1 - st, y1, z - 0.015, z + 0.015).box(M.trim, x0 + st, x1 - st, y0, y0 + 0.07, z - 0.015, z + 0.015);
    B.box(M.glass, x0 + st, x1 - st, y0 + 0.07, y1 - st, z - 0.004, z + 0.004);
  };
  const home = o.hinge < 0 ? -clear / 2 : clear / 2 - lw, shut = o.hinge < 0 ? clear / 2 - lw : -clear / 2;
  const moved = shut + (home - shut) * 0.7, pull = o.hinge < 0 ? moved + lw - st / 2 : moved + st / 2;
  leaf(home, zc - 0.017);
  leaf(moved, zc + 0.017);
  if (y1 > 1.3) B.box(M.chrome, pull - 0.007, pull + 0.007, 0.88, 1.18, zc + 0.032, zc + 0.058);   // puxador da folha que corre
}

/** Forro fino em volta de um vão (e do portão, quando ele fica numa parede da casa). */
function lining(ctx, B, o) {
  const { M } = ctx, { W, t } = o, th = 0.012, lip = CASING - JAMB, z0 = -o.tOut - 0.013, z1 = o.tIn + 0.013;
  const top = o.lintel ? t + lip : t - 0.004;
  B.box(M.trim, -W / 2 - lip, -W / 2 + th, 0, top, z0, z1).box(M.trim, W / 2 - th, W / 2 + lip, 0, top, z0, z1);
  if (o.lintel) B.box(M.trim, -W / 2 + th, W / 2 - th, t - th, top, z0, z1);
}

function hangDoor(ctx, g, o, data) {
  const { M } = ctx, { W, t } = o, B = new Batch(ctx.geometries), lip = CASING - JAMB;
  const z0 = -o.tOut - PROUD, z1 = o.tIn + PROUD, head = o.lintel ? t - JAMB : t - 0.004, clear = W - 2 * JAMB;
  if (!o.fence) {
    // guarnição: dois montantes e a verga, atravessando a parede (no muro, quem segura a porta são os pilares)
    const top = o.lintel ? t + lip : head;
    B.box(M.trim, -W / 2 - lip, -W / 2 + JAMB, 0, top, z0, z1).box(M.trim, W / 2 - JAMB, W / 2 + lip, 0, top, z0, z1);
    if (o.lintel) B.box(M.trim, -W / 2 + JAMB, W / 2 - JAMB, head, top, z0, z1);
  }
  if (o.style === 'correr') slidingDoor(ctx, B, o, clear, head);
  else {
    // a folha gira na dobradiça e fica aberta do lado em que abre (leafSwing): o vão fica livre para quem caminha
    const pivot = new THREE.Group(), L = new Batch(ctx.geometries), dir = -o.hinge;
    const w = clear - 0.006, y0 = o.fence ? OUT_Y + 0.012 : 0.008, y1 = head - 0.004;
    pivot.name = 'folha';
    pivot.position.set((o.hinge * clear) / 2, 0, o.tIn);
    pivot.rotation.y = o.hinge * leafSwing(ctx, g, o, pivot.position.x, pivot.position.z, w, y0, y1);
    if (o.style === 'vidro') glassLeaf(ctx, L, w, y0, y1, dir);
    else if (o.style === 'grade') barLeaf(ctx, L, w, y0, y1, dir);
    else woodLeaf(ctx, L, w, y0, y1, dir, o.main ? '#7a5237' : '#a87b52');
    L.flush(pivot, { data });
    g.add(pivot);
  }
  B.flush(g, { data });
}

function hangPassage(ctx, g, o, data) {
  if (o.fence) return;                                                     // no muro, a passagem é marcada pelos pilares
  const B = new Batch(ctx.geometries);
  lining(ctx, B, o);
  B.flush(g, { data });
}

/** Portão de correr, por fora da linha da parede, uns 60% aberto para o lado da "dobradiça". */
function hangGate(ctx, g, o, data) {
  const { M } = ctx, { W } = o, B = new Batch(ctx.geometries), tube = 0.05, sheet = o.style !== 'grade', metal = sheet ? M.sheet : M.iron;
  if (!o.fence) lining(ctx, B, o);
  const z1 = -(o.kind === 'muro' ? PILLAR / 2 : o.tOut) - 0.03, z0 = z1 - 0.04, zc = (z0 + z1) / 2;   // corre livre dos pilares
  const h = Math.max(0.5, o.t - 0.05), gw = W + 0.14, cx = o.hinge * 0.6 * W, x0 = cx - gw / 2, x1 = cx + gw / 2, i0 = x0 + tube, i1 = x1 - tube;
  B.box(metal, x0, i0, 0, h, z0, z1).box(metal, i1, x1, 0, h, z0, z1);
  B.box(metal, i0, i1, h - tube, h, z0, z1).box(metal, i0, i1, 0, tube, z0, z1);
  // a chapa, os frisos e a travessa entram nos montantes (cada um até um ponto): as pontas ficam escondidas lá dentro, sem
  // disputar a mesma face com a fechadura nem umas com as outras
  if (sheet) {
    B.box(metal, i0 - 0.004, i1 + 0.004, tube, h - tube, zc - 0.004, zc + 0.004);          // chapa lisa com frisos
    for (let y = tube + 0.14; y < h - tube - 0.05; y += 0.14) B.box(M.iron, i0 - 0.002, i1 + 0.002, y, y + 0.012, zc - 0.008, zc + 0.008);
  } else {
    B.box(metal, i0 - 0.002, i1 + 0.002, h * 0.45, h * 0.45 + 0.03, zc - 0.012, zc + 0.012);
    const n = Math.max(1, Math.round((i1 - i0) / 0.115));
    for (let i = 1; i < n; i++) {
      const x = i0 + ((i1 - i0) * i) / n;
      B.box(metal, x - 0.008, x + 0.008, tube, h - tube, zc - 0.008, zc + 0.008);
    }
  }
  const lock = o.hinge < 0 ? i1 - 0.07 : i0;                                               // fechadura no montante que fecha o vão
  B.box(M.alu, lock, lock + 0.07, Math.min(0.95, h * 0.5), Math.min(1.09, h * 0.5 + 0.14), z0 - 0.008, z1 + 0.008);
  for (const x of [x0 + Math.min(0.2, gw * 0.2), x1 - Math.min(0.2, gw * 0.2)]) {          // rodinhas…
    const wheel = cyl(0.03, 0.022, M.alu, 0, 0, 0, { seg: 16 });
    wheel.rotation.x = Math.PI / 2;
    wheel.position.set(x, 0.008, zc);
    B.add(wheel);
  }
  B.box(M.alu, Math.min(x0, -W / 2 - 0.07) - 0.04, Math.max(x1, W / 2 + 0.07) + 0.04, -SLAB, -0.022, zc - 0.012, zc + 0.012);   // …e o trilho
  B.flush(g, { data });
}

/** Janela: peitoril de pedra, caixilho e as folhas de vidro. Aqui −Z é o lado de fora. */
function hangWindow(ctx, g, o, data) {
  const { M } = ctx, { W, s, t } = o, B = new Batch(ctx.geometries);
  const fw = Math.min(0.045, W * 0.12), fd = 0.07, zc = (o.tIn - o.tOut) / 2, za = zc - fd / 2, zb = zc + fd / 2;
  B.box(M.sill, -W / 2 - 0.03, W / 2 + 0.03, s, s + 0.025, -o.tOut - 0.04, o.tIn + 0.012);  // cobre a parede e sai um pouco para fora
  const y0 = s + 0.025, y1 = o.lintel ? t : t - 0.004, ix = W / 2 - fw, iy0 = y0 + fw, iy1 = y1 - fw;
  B.box(M.trim, -W / 2, -ix, y0, y1, za, zb).box(M.trim, ix, W / 2, y0, y1, za, zb);
  B.box(M.trim, -ix, ix, iy1, y1, za, zb).box(M.trim, -ix, ix, y0, iy0, za, zb);
  if (iy1 - iy0 < 0.08) { B.flush(g, { data }); return; }
  if (o.style === 'basculante') {
    // uma travessa no meio e dois vidros foscos entreabertos, presos por cima
    const mid = (iy0 + iy1) / 2, bar = 0.028;
    B.box(M.trim, -ix, ix, mid - bar / 2, mid + bar / 2, za, zb);
    for (const [p0, p1] of [[iy0, mid - bar / 2], [mid + bar / 2, iy1]]) {
      const ph = p1 - p0, pane = grp(), e = 0.018;
      pane.add(box(2 * ix, e, 0.02, M.trim, 0, -e, 0), box(2 * ix, e, 0.02, M.trim, 0, -ph, 0));
      pane.add(box(e, ph - 2 * e, 0.02, M.trim, -ix + e / 2, -ph + e, 0), box(e, ph - 2 * e, 0.02, M.trim, ix - e / 2, -ph + e, 0));
      pane.add(box(2 * ix - 2 * e, ph - 2 * e, 0.006, M.frosted, 0, -ph + e, 0));
      pane.position.set(0, p1, zc);
      pane.rotation.x = 0.2;                                                                // a parte de baixo vai para fora
      B.add(pane);
    }
  } else {
    // de correr: duas folhas (quatro nas janelas largas), as de fora num trilho e as de dentro no outro
    const sw = Math.min(0.035, ix * 0.2), sd = 0.026, zo = zc - 0.015, zi = zc + 0.015;
    const sash = (x0, x1, z) => {
      B.box(M.trim, x0, x0 + sw, iy0, iy1, z - sd / 2, z + sd / 2).box(M.trim, x1 - sw, x1, iy0, iy1, z - sd / 2, z + sd / 2);
      B.box(M.trim, x0 + sw, x1 - sw, iy1 - sw, iy1, z - sd / 2, z + sd / 2).box(M.trim, x0 + sw, x1 - sw, iy0, iy0 + sw, z - sd / 2, z + sd / 2);
      B.box(M.glass, x0 + sw, x1 - sw, iy0 + sw, iy1 - sw, z - 0.003, z + 0.003);
    };
    if (W > 1.8 + 1e-3) {                                                                   // 1,80 m ainda é de duas folhas
      const q = ix / 2;
      sash(-ix, -q + sw / 2, zo); sash(q - sw / 2, ix, zo);
      sash(-q - sw / 2, 0, zi); sash(0, q + sw / 2, zi);
    } else { sash(-ix, sw / 2, zo); sash(-sw / 2, ix, zi); }
  }
  B.flush(g, { data });
}

// cômodos "de chegada": a porta deles abre para dentro deles (o banheiro e o closet ganham até do quarto em que ficam)
const INWARD = { banheiro: 2, lavabo: 2, closet: 2, despensa: 2, deposito: 2, quarto: 1, suite: 1, escritorio: 1, lavanderia: 1 };

/** Para que lado a folha de uma porta abre: para dentro do cômodo em que se ENTRA por ela, como numa casa de verdade. A porta
 *  que liga a casa ao lado de fora abre para dentro da casa; quarto, banheiro e lavanderia abrem para dentro de si, não para o
 *  corredor ou a sala; no mais, abre para o outro lado se é por ela que se entra nele (o `heading` dele é a parede da porta),
 *  senão para o dono. */
function swingRoom(O, S) {
  const R = O.room, T = S.A === R ? S.B : S.A;
  if (!T) return R;
  if (R.closed !== T.closed) return R.closed ? R : T;
  const r = INWARD[R.room.type] || 0, t = INWARD[T.room.type] || 0;
  if (r !== t) return r > t ? R : T;
  return T.room.heading === O.op.wall ? T : R;
}

/** Monta portas, janelas, vãos e portões nos trechos em que foram presos. */
function hangOpenings(ctx) {
  for (const O of ctx.ops) {
    const S = O.S;
    if (!S) { O.level.group.add(O.group); continue; }                       // sem parede onde ficar: só o registro
    const ownerIsA = S.A === O.room;
    // o +Z do grupo aponta para o cômodo para onde a peça se vira: janela e portão sempre olham para fora da casa, a porta
    // para onde a folha abre, o vão para o dono; a dobradiça ('e'/'d', de quem olha de dentro do dono) não muda de lado
    let towardA = ownerIsA;
    if ((O.kind === 'janela' || O.kind === 'portao') && S.kind === 'externa') towardA = true;
    else if (O.kind === 'porta') {
      towardA = swingRoom(O, S) === S.A;
      // a folha não abre direito no cômodo para onde abriria (closet raso, corredor estreito), mas abre no outro: vai para lá,
      // como numa casa de verdade (senão leafSwing fecha a folha até ela caber)
      const leaf = O.u1 - O.u0 - 2 * JAMB;
      if (styleOf(O, S) !== 'correr' && !roomFor(S, towardA, leaf, SWINGS[1]) && roomFor(S, !towardA, leaf, SWINGS[0])) towardA = !towardA;
      else if (styleOf(O, S) !== 'correr' && leafOverWell(O, S, towardA) && !leafOverWell(O, S, !towardA)) towardA = !towardA;   // nem por cima do vão da escada
    }
    const o = { W: O.u1 - O.u0, s: O.s, t: O.t, lintel: O.lintel, tIn: towardA ? S.tA : S.tB, tOut: towardA ? S.tB : S.tA,
      hinge: (O.op.hinge === 'd' ? 1 : -1) * (towardA === ownerIsA ? 1 : -1), style: styleOf(O, S), main: !!O.op.main,
      fence: S.base < 0, kind: S.kind, into: towardA ? S.A.id : S.B ? S.B.id : null };
    const data = { openingId: O.id };
    O.group.position.set(O.x, 0, O.z);
    O.group.rotation.y = FACING[towardA ? S.side : OPPOSITE[S.side]];
    if (O.kind === 'janela') hangWindow(ctx, O.group, o, data);
    else if (O.kind === 'portao') hangGate(ctx, O.group, o, data);
    else if (O.kind === 'vao') hangPassage(ctx, O.group, o, data);
    else hangDoor(ctx, O.group, o, data);
    S.doors.add(O.group);
  }
}

// ---------------------------------------------------------------------------------------------- vão da escada
// Aqui os retângulos no chão são [x0, z0, x1, z1], no mundo.
const inRect = (q, x, z) => x > q[0] && x < q[2] && z > q[1] && z < q[3];

/** `box` menos os retângulos `cut` (ou, com `keep`, só o que cai dentro deles), em poucos retângulos: uma grade nas bordas de
 *  todos, com as células vizinhas iguais fundidas na linha e depois entre linhas. */
function carve(box, cut, keep = false) {
  const xs = new Set([box[0], box[2]]), zs = new Set([box[1], box[3]]);
  for (const q of cut) {
    for (const x of [q[0], q[2]]) if (x > box[0] && x < box[2]) xs.add(x);
    for (const z of [q[1], q[3]]) if (z > box[1] && z < box[3]) zs.add(z);
  }
  const X = [...xs].sort((a, b) => a - b), Z = [...zs].sort((a, b) => a - b), out = [];
  let above = [];
  for (let j = 0; j + 1 < Z.length; j++) {
    const row = [];
    for (let i = 0; i + 1 < X.length; i++) {
      if (cut.some((q) => inRect(q, (X[i] + X[i + 1]) / 2, (Z[j] + Z[j + 1]) / 2)) !== keep) continue;
      const last = row[row.length - 1];
      if (last && last[2] === X[i]) last[2] = X[i + 1]; else row.push([X[i], Z[j], X[i + 1], Z[j + 1]]);
    }
    above = row.map((r) => {
      const up = above.find((p) => p[0] === r[0] && p[2] === r[2] && p[3] === r[1]);
      if (up) { up[3] = r[3]; return up; }
      out.push(r);
      return r;
    });
  }
  return out;
}

/** O chão que as paredes de um pavimento ocupam: a espessura toda, com as pontas acertadas. */
const wallRects = (level) => level.walls.map((S) => {
  const r = rectOf(S, S.seg.a - S.adj[0], S.seg.b + S.adj[1], -S.tA, S.tB);
  return [r.minX, r.minZ, r.maxX, r.maxZ];
});

/** As quatro bordas de um retângulo: o eixo em que correm, a posição da reta, o trecho e para que lado fica o lado de fora. */
const edgesOf = (q) => [{ axis: 'z', pos: q[0], lo: q[1], hi: q[3], out: -1 }, { axis: 'z', pos: q[2], lo: q[1], hi: q[3], out: 1 },
  { axis: 'x', pos: q[1], lo: q[0], hi: q[2], out: -1 }, { axis: 'x', pos: q[3], lo: q[0], hi: q[2], out: 1 }];

/** Os trechos [lo, hi] da borda `e` do vão `q` que não encostam em outro vão (ali é vão dos dois lados). */
function freeParts(e, q, holes) {
  let parts = [[e.lo, e.hi]];
  for (const p of holes) {
    if (p === q || Math.abs((e.axis === 'z' ? (e.out > 0 ? p[0] : p[2]) : e.out > 0 ? p[1] : p[3]) - e.pos) > 1e-4) continue;
    const a = e.axis === 'z' ? p[1] : p[0], b = e.axis === 'z' ? p[3] : p[2];
    parts = parts.flatMap(([lo, hi]) => [[lo, Math.min(hi, a)], [Math.max(lo, b), hi]]).filter(([lo, hi]) => hi - lo > 1e-4);
  }
  return parts;
}

/** Uma face em pé sobre a borda `e` (de lo a hi, de y0 a y1), virada para dentro do vão. */
function rim(B, material, e, lo, hi, y0, y1) {
  const p0 = e.pos - (e.out < 0 ? 0.002 : 0), p1 = e.pos + (e.out > 0 ? 0.002 : 0);
  if (e.axis === 'z') B.box(material, p0, p1, y0, y1, lo, hi, e.out < 0 ? XP : XN);
  else B.box(material, lo, hi, y0, y1, p0, p1, e.out < 0 ? ZP : ZN);
}

/** As escadas que sobem a um pavimento de cima (o topo delas chega ao piso dele): o vão no piso e na laje dos cômodos de cima
 *  sobre a parte da escada que, sob a laje, não teria altura livre — nunca embaixo de parede, que fica de pé na laje —, a borda
 *  por onde se chega lá em cima (sem guarda-corpo) e o mesmo recorte no teto do cômodo de baixo. A escada que sobe num poço
 *  fechado tem lá em cima um cômodo de escada só dela (sem escada própria, sobre os degraus): esse não tem piso nenhum — o vão é
 *  o cômodo inteiro, de parede a parede, até a borda de chegada; em volta, só as paredes dele. */
function stairWells(ctx, src) {
  const order = ctx.levels.slice().sort((p, q) => p.elevation - q.elevation);
  const bound = (pts) => [Math.min(...pts.map((p) => p[0])), Math.min(...pts.map((p) => p[1])), Math.max(...pts.map((p) => p[0])), Math.max(...pts.map((p) => p[1]))];
  const own = new Set(list(src.items).filter((it) => it && typeof it === 'object' && it.type === 'escada' && !it.on).map((it) => String(it.room)));
  const shaft = (U) => U.closed && U.room.type === 'escada' && !own.has(U.id);
  for (const it of list(src.items)) {
    if (!it || typeof it !== 'object' || it.type !== 'escada' || it.on) continue;
    const r = ctx.byId.get(String(it.room)), h = fin(it.h, 0);
    if (!r || !(h > 0.5)) continue;
    const L = r.level, foot = L.elevation + fin(it.y, 0);
    const N = order.find((M) => M.elevation > L.elevation + 1.5 && Math.abs(M.elevation - foot - h) <= 0.35 && M.rooms.length);
    if (!N) continue;
    let lay;
    try { lay = stairLayout({ ...it, w: fin(it.w, 1), d: fin(it.d, 2.8), h }); } catch { continue; }
    const need = N.elevation - foot - SLAB - HEADROOM;
    const a = (fin(it.rot, 0) * Math.PI) / 180, c = Math.cos(a), s = Math.sin(a), X = r.x0 + fin(it.x, 0), Z = r.z0 + fin(it.z, 0);
    const world = ([u, v]) => [X + u * c + v * s, Z - u * s + v * c];       // como o rotation.y que o visualizador dá ao móvel
    let cuts = lay.steps.filter((st) => st.y > need).map((st) => bound(st.pts.map(world)));
    if (!cuts.length) continue;
    if (lay.shape !== 'l') cuts = [bound(cuts.flatMap((q) => [[q[0], q[1]], [q[2], q[3]]]))];   // reta, U e caracol: um retângulo só
    const walls = wallRects(N), holes = [], arrival = lay.arrival.map(([x0, z0, x1, z1]) => [...world([x0, z0]), ...world([x1, z1])]);
    const all = bound(lay.steps.flatMap((st) => st.pts.map(world)));
    for (const U of N.rooms) {
      const mine = carve([U.x0, U.z0, U.x1, U.z1], cuts, true);
      if (mine.length && shaft(U)) {
        // o poço: o cômodo inteiro, menos as paredes, até a linha de chegada (a borda de fora do degrau de chegada, a primeira;
        // do lado de lá dela é o patamar do vizinho)
        const q = [U.x0, U.z0, U.x1, U.z1];
        for (const [x0, z0, x1, z1] of arrival.slice(0, 1)) {
          if (Math.abs(x0 - x1) < 0.02) { if ((all[0] + all[2]) / 2 > x0) q[0] = Math.max(q[0], x0); else q[2] = Math.min(q[2], x0); }
          else if (Math.abs(z0 - z1) < 0.02) { if ((all[1] + all[3]) / 2 > z0) q[1] = Math.max(q[1], z0); else q[3] = Math.min(q[3], z0); }
        }
        for (const p of carve(q, walls)) if (p[2] - p[0] > 0.12 && p[3] - p[1] > 0.12) { p.shaft = U; holes.push(p); }
        continue;
      }
      for (const q of mine) for (const p of carve(q, walls)) if (p[2] - p[0] > 0.12 && p[3] - p[1] > 0.12) holes.push(p);
    }
    if (!holes.length) continue;
    N.wells.push({ holes, glass: lay.glass, arrival });
    L.vents.push({ holes, top: N.elevation - L.elevation - SLAB });
    // a folha de uma porta lá em cima não abre por cima do vão (leafSwing desvia dele como de um móvel)
    for (const U of N.rooms) for (const p of holes) {
      if (p[0] >= U.x1 || p[2] <= U.x0 || p[1] >= U.z1 || p[3] <= U.z0) continue;
      if (!ctx.items.has(U.id)) ctx.items.set(U.id, []);
      ctx.items.get(U.id).push({ poly: [[p[0], p[1]], [p[2], p[1]], [p[2], p[3]], [p[0], p[3]]], y0: -SLAB, y1: 3 });
    }
  }
}

/** A folha da porta O, abrindo para o lado A do trecho (ou para o B), varreria o chão de um vão de escada? Conta o quadrado que
 *  ela pode varrer: a largura da porta, do batente até o comprimento da folha para dentro do cômodo. */
function leafOverWell(O, S, towardA) {
  const room = towardA ? S.A : S.B, holes = room ? room.level.wells.flatMap((W) => W.holes) : [], reach = O.u1 - O.u0;
  if (!holes.length) return false;
  const r = towardA ? rectOf(S, O.u0, O.u1, -S.tA - reach, -S.tA) : rectOf(S, O.u0, O.u1, S.tB, S.tB + reach);
  return holes.some((q) => q[0] < r.maxX && q[2] > r.minX && q[1] < r.maxZ && q[3] > r.minZ);
}

/** Guarda-corpo simples ao longo da borda `e` do vão, de a até b, no piso de altura fy: pilaretes, corrimão, travessa e barras. */
function wellRail(B, M, e, a, b, fy, glass, posts) {
  const off = e.pos + e.out * RAIL_OUT, top = fy + WELL_RAIL, len = b - a;
  const piece = (material, u0, u1, y0, y1, half, faces = ALL) => (e.axis === 'z' ? B.box(material, off - half, off + half, y0, y1, u0, u1, faces)
    : B.box(material, u0, u1, y0, y1, off - half, off + half, faces));
  const n = Math.max(1, Math.ceil(len / 1.2));
  for (let i = 0; i <= n; i++) {
    const u = a + (len * i) / n, key = e.axis === 'z' ? `${off.toFixed(2)}:${u.toFixed(2)}` : `${u.toFixed(2)}:${off.toFixed(2)}`;
    if (posts.has(key)) continue;                                             // a quina já tem o pilarete da outra borda
    posts.add(key);
    piece(M.iron, u - 0.02, u + 0.02, fy, top - 0.04, 0.02);
  }
  piece(M.iron, a - 0.02, b + 0.02, top - 0.04, top, 0.025);
  if (glass) { piece(M.glass, a + 0.02, b - 0.02, fy + 0.1, top - 0.08, 0.005); return; }
  piece(M.iron, a, b, fy + 0.08, fy + 0.11, 0.012);
  const k = Math.max(1, Math.round(len / 0.11));
  for (let i = 1; i < k; i++) { const u = a + (len * i) / k; piece(M.iron, u - 0.006, u + 0.006, fy + 0.11, top - 0.04, 0.006, XP | XN | ZP | ZN); }
}

/** A borda dos vãos de escada de um pavimento: a espessura da laje à mostra por dentro e o guarda-corpo no piso em volta — menos
 *  na chegada da escada, junto das paredes e onde do outro lado não há piso de verdade (só uma beirada ou nada). */
function wellRims(ctx, level, slab, floors) {
  const { M } = ctx, holes = level.wells.flatMap((W) => W.holes), walls = wallRects(level), R = new Batch(ctx.geometries), posts = new Set();
  const roomAt = (x, z) => level.rooms.find((r) => x > r.x0 && x < r.x1 && z > r.z0 && z < r.z1);
  const walkable = (x, z) => !!roomAt(x, z) && !walls.some((q) => inRect(q, x, z)) && !holes.some((q) => inRect(q, x, z));
  const lines = new Map();                                                    // os trechos de guarda-corpo de cada reta
  const line = (e, fy, glass) => {
    const key = `${e.axis}|${e.out}|${e.pos.toFixed(4)}|${fy}|${glass ? 1 : 0}`;
    if (!lines.has(key)) lines.set(key, { e, fy, glass, runs: [] });
    return lines.get(key).runs;
  };
  for (const W of level.wells) for (const q of W.holes) for (const e of edgesOf(q)) {
    const at = (u, d) => (e.axis === 'z' ? [e.pos + e.out * d, u] : [u, e.pos + e.out * d]);        // o ponto u da borda, d para fora
    const arrival = W.arrival.filter(([x0, z0, x1, z1]) => (e.axis === 'z' ? Math.abs(x0 - x1) < 0.02 && Math.abs(x0 - e.pos) < 0.05 : Math.abs(z0 - z1) < 0.02 && Math.abs(z0 - e.pos) < 0.05))
      .map(([x0, z0, x1, z1]) => (e.axis === 'z' ? [Math.min(z0, z1) - 0.02, Math.max(z0, z1) + 0.02] : [Math.min(x0, x1) - 0.02, Math.max(x0, x1) + 0.02]));
    for (const [lo, hi] of freeParts(e, q, holes)) {
      const outside = roomAt(...at((lo + hi) / 2, 0.02)), fy = outside && !outside.closed ? OUT_Y : 0;
      // no poço fechado a borda é a parede dele, da cor dela: a faixa da laje não aparece entre a parede de baixo e a de cima
      const side = e.axis === 'z' ? (e.out < 0 ? 'o' : 'l') : e.out < 0 ? 'n' : 's';
      rim(slab, q.shaft ? mat.wall(wallColor(q.shaft, side)) : M.concrete, e, lo, hi, -SLAB, fy);
      let runs = [], start = null;
      const step = (hi - lo) / Math.max(1, Math.ceil((hi - lo) / 0.08));
      for (let u = lo + step / 2; u < hi; u += step) {
        const ok = [0.05, 0.1, 0.15, 0.2, 0.25, 0.3].every((dd) => walkable(...at(u, dd)));   // passo a passo: uma parede no meio corta
        if (ok && start === null) start = u - step / 2;
        else if (!ok && start !== null) { runs.push([start, u - step / 2]); start = null; }
      }
      if (start !== null) runs.push([start, hi]);
      for (const [a, b] of arrival) runs = runs.flatMap(([lo2, hi2]) => [[lo2, Math.min(hi2, a)], [Math.max(lo2, b), hi2]]);
      for (let [a, b] of runs) {
        if (b - a < 1e-3) continue;
        // na quina de fora o guarda-corpo vai até encontrar o da outra borda; na de dentro (vão em L), ou junto da parede, recua
        a += walkable(...at(a - RAIL_OUT, RAIL_OUT)) ? -RAIL_OUT : RAIL_OUT;
        b += walkable(...at(b + RAIL_OUT, RAIL_OUT)) ? RAIL_OUT : -RAIL_OUT;
        if (b > a) line(e, fy, W.glass).push([a, b]);
      }
    }
  }
  // a borda de um vão em L sai em pedaços na mesma reta (um por retângulo): ali o guarda-corpo é um só, sem pilarete dobrado
  for (const { e, fy, glass, runs } of lines.values()) {
    const merged = [];
    for (const [a, b] of runs.sort((p, q) => p[0] - q[0])) {
      const last = merged[merged.length - 1];
      if (last && a <= last[1] + 1e-3) last[1] = Math.max(last[1], b); else merged.push([a, b]);
    }
    for (const [a, b] of merged) if (b - a >= 0.15) wellRail(R, M, e, a, b, fy, glass, posts);
  }
  R.flush(floors, { name: 'guarda-corpo' });
}

// ---------------------------------------------------------------------------------------------- pisos e tetos
function layFloors(ctx, level) {
  const { M } = ctx, floors = new THREE.Group(), slab = new Batch(ctx.geometries), upper = level.elevation > 0.05;
  const holes = level.wells.flatMap((W) => W.holes);                         // vãos de escada que sobem até aqui
  floors.name = 'pisos';
  for (const r of level.rooms) {
    const y = r.closed ? 0 : OUT_Y, f = r.room.floor && typeof r.room.floor === 'object' ? r.room.floor : {}, box = [r.x0, r.z0, r.x1, r.z1];
    const B = new Batch(ctx.geometries), finish = mat.floor(f.material, f.color);
    for (const [x0, z0, x1, z1] of holes.length ? carve(box, holes) : [box]) {
      B.box(finish, x0, x1, y - 0.05, y, z0, z1, YP);
      if (upper) slab.box(M.concrete, x0, x1, -SLAB, 0, z0, z1, YN);          // num andar de cima, o fundo da laje tapa o sol do andar de baixo
    }
    [r.floor] = B.flush(floors, { cast: false, name: `piso:${r.id}`, data: { roomId: r.id } });
  }
  // a laje aparece por fora, sob a camada externa das paredes
  for (const S of level.walls) if (S.kind === 'externa') put(S, slab, M.concrete, S.seg.a - S.adj[0], S.seg.b + S.adj[1], -SLAB, 0, 0, S.tB, F.U0 | F.U1 | F.V1 | F.TOP | (upper ? F.BOT : 0));
  // borda de área externa sem cerca: fecha a lateral do piso, para ele não parecer uma folha solta
  for (const S of level.open) put(S, slab, M.concrete, S.seg.a, S.seg.b, -SLAB, OUT_Y, -0.02, 0, F.V1);
  if (holes.length) wellRims(ctx, level, slab, floors);
  if (upper) plinths(ctx, level, slab);
  slab.flush(floors, { name: 'laje' });
  level.group.add(floors);
}

/** O cômodo de um andar de cima que fica quase todo sem nada embaixo (a sala e a cozinha atrás da garagem, na casa do terreno
 *  em aclive: lá o chão sobe até o pavimento principal) não fica de palafita a 2,8 m: o que não tem cômodo embaixo vira uma base
 *  maciça até o chão, no tom do muro. O balanço pequeno (o quarto que passa um pouco da casa) fica como está. */
function plinths(ctx, level, slab) {
  const lower = ctx.levels.filter((L) => L.elevation < level.elevation - 0.5);
  const below = lower.flatMap((L) => L.rooms.map((r) => [r.x0, r.z0, r.x1, r.z1]));
  // o contorno do pavimento logo abaixo: o que fica dentro dele está entre cômodos de baixo (o corredor de cima sobre a fresta que a
  // montagem deixou ao lado da escada, um pouco além da sala) — é casa, não morro; a base maciça só vai onde o chão sobe de verdade
  const next = lower.filter((L) => L.rooms.length).sort((p, q) => q.elevation - p.elevation)[0];
  const outline = next ? [[Math.min(...next.rooms.map((q) => q.x0)), Math.min(...next.rooms.map((q) => q.z0)), Math.max(...next.rooms.map((q) => q.x1)),
    Math.max(...next.rooms.map((q) => q.z1))]] : [];
  for (const r of level.rooms) {
    const box = [r.x0, r.z0, r.x1, r.z1], area = (r.x1 - r.x0) * (r.z1 - r.z0);
    const free = below.length ? carve(box, below) : [box];
    if (free.reduce((a, q) => a + (q[2] - q[0]) * (q[3] - q[1]), 0) < 0.5 * area) continue;
    const top = (r.closed ? 0 : OUT_Y) - SLAB;
    for (const q of free) for (const [x0, z0, x1, z1] of outline.length ? carve(q, outline) : [q]) slab.box(ctx.M.muro, x0, x1, -level.elevation, top, z0, z1);
  }
}

function hangCeilings(ctx, level, lit) {
  const group = new THREE.Group(), holes = level.vents.flatMap((v) => v.holes), walls = holes.length ? wallRects(level) : [];
  group.name = 'tetos';
  for (const r of level.rooms) {
    if (!r.closed) continue;
    const c = r.room.ceiling && typeof r.room.ceiling === 'object' ? r.room.ceiling : {}, y = r.h - 0.002, finish = mat.ceiling(hex(c.color, '#fbfaf7'));
    const box = [r.x0, r.z0, r.x1, r.z1], mine = holes.filter((q) => q[0] < r.x1 && q[2] > r.x0 && q[1] < r.z1 && q[3] > r.z0);
    const pieces = mine.length ? carve(box, mine) : [box], B = new Batch(ctx.geometries);
    for (const [x0, z0, x1, z1] of pieces) B.box(finish, x0, x1, y, y + 0.05, z0, z1, YN);
    // sobre a escada não há teto: o vão sobe forrado até a laje de cima
    for (const v of level.vents) if (v.top > y + 0.01) for (const q of v.holes) for (const e of edgesOf(q)) {
      const [lo0, hi0, a0, a1] = e.axis === 'z' ? [r.z0, r.z1, r.x0, r.x1] : [r.x0, r.x1, r.z0, r.z1];
      if (e.pos <= a0 + 1e-4 || e.pos >= a1 - 1e-4) continue;                 // na linha da parede, quem fecha é a parede
      for (const [lo, hi] of freeParts(e, q, holes)) {
        const a = Math.max(lo, lo0), b = Math.min(hi, hi0), u = (a + b) / 2, out = e.pos + e.out * 0.02;
        if (b - a > 1e-3 && !walls.some((p) => (e.axis === 'z' ? inRect(p, out, u) : inRect(p, u, out)))) rim(B, finish, e, a, b, y, v.top);   // colada numa parede, a parede já fecha
      }
    }
    [r.ceiling] = B.flush(group, { cast: false, name: `teto:${r.id}`, data: { ceilingOf: r.id } });   // não faz sombra: o sol continua entrando
    if (!r.ceiling || lit.has(r.id)) continue;
    // cômodo sem lustre nem ventilador na planta: um plafon no centro (no do maior pedaço de teto, se o centro caiu no vão)
    let cx = (r.x0 + r.x1) / 2, cz = (r.z0 + r.z1) / 2;
    if (mine.some((q) => inRect(q, cx, cz))) {
      const big = pieces.reduce((p, q) => (!p || (q[2] - q[0]) * (q[3] - q[1]) > (p[2] - p[0]) * (p[3] - p[1]) ? q : p), null);
      if (!big || Math.min(big[2] - big[0], big[3] - big[1]) < 0.6) continue;
      [cx, cz] = [(big[0] + big[2]) / 2, (big[1] + big[3]) / 2];
    }
    const R = clamp(Math.min(r.x1 - r.x0, r.z1 - r.z0) * 0.055, 0.11, 0.19);
    const ring = cyl(R * 1.08, 0.014, mat.paint('#f3f1ea', 0.5), cx, y - 0.014, cz, { seg: 32 });
    const dome = tag(lathe([[0.004, -R * 0.3], [R * 0.45, -R * 0.27], [R * 0.8, -R * 0.17], [R, 0]], mat.glow('#fff1d2', 1.2), cx, y - 0.014, cz, 32), 'lamp');
    for (const m of [ring, dome]) {
      m.castShadow = false;
      m.raycast = raycastIfVisible;
      ctx.geometries.push(m.geometry);
      r.ceiling.add(m);
    }
  }
  level.group.add(group);
}

// ---------------------------------------------------------------------------------------------- a casa
export function buildHouse(plan, opts = {}) {
  const src = plan && typeof plan === 'object' ? plan : {};
  const ctx = { ...readPlan(src), M: palette(src.exterior), geometries: [], ops: [], items: new Map() };
  ctx.items = footprints(src, ctx);
  const group = new THREE.Group();
  group.name = 'casa';

  const levels = new Map(), rooms = new Map(), openings = new Map(), segments = [], colliders = [], doorways = [], walls = [];
  const bounds = { minX: Infinity, maxX: -Infinity, minZ: Infinity, maxZ: -Infinity, maxY: 0 };
  const grow = (r, y) => {
    bounds.minX = Math.min(bounds.minX, r.minX); bounds.maxX = Math.max(bounds.maxX, r.maxX);
    bounds.minZ = Math.min(bounds.minZ, r.minZ); bounds.maxZ = Math.max(bounds.maxZ, r.maxZ);
    bounds.maxY = Math.max(bounds.maxY, y);
  };

  for (const level of ctx.levels) {
    level.group = new THREE.Group();
    level.group.name = `level:${level.id}`;
    level.group.position.y = level.elevation;
    group.add(level.group);
    levels.set(level.id, { id: level.id, group: level.group, elevation: level.elevation, roomIds: level.rooms.map((r) => r.id) });
    traceWalls(ctx, level);
    fitEnds(level);
  }
  stackLevels(ctx);
  stairWells(ctx, src);
  ctx.ops = placeOpenings(ctx, src);
  const lit = new Set(list(src.items).filter((it) => it && (it.type === 'lustre' || it.type === 'ventilador_teto')).map((it) => String(it.room)));
  for (const level of ctx.levels) {
    layFloors(ctx, level);
    hangCeilings(ctx, level, lit);
    raiseWalls(ctx, level);
    for (const r of level.rooms) {
      rooms.set(r.id, { room: r.room, level: level.id, elevation: level.elevation, box: { x: r.x0, z: r.z0, w: r.x1 - r.x0, d: r.z1 - r.z0, h: r.h },
        center: new THREE.Vector3((r.x0 + r.x1) / 2, level.elevation + (r.closed ? 0 : OUT_Y), (r.z0 + r.z1) / 2), floor: r.floor, ceiling: r.ceiling, segments: [] });
      grow({ minX: r.x0, maxX: r.x1, minZ: r.z0, maxZ: r.z1 }, level.elevation + (r.closed ? r.h : 0));
    }
    for (const S of level.walls) {
      walls.push(S);
      segments.push(S.seg);
      rooms.get(S.A.id).segments.push(S.seg);
      if (S.B) rooms.get(S.B.id).segments.push(S.seg);
      // colisores: os panos entre as passagens, com a espessura toda da parede (janela não deixa passar)
      for (const [u0, u1] of spans(S, 0, S.seg.a - S.adj[0], S.seg.b + S.adj[1])) {
        const rect = rectOf(S, u0, u1, -S.tA, S.tB);
        colliders.push({ level: level.id, ...rect });
        grow(rect, level.elevation + S.H);
      }
    }
    // o vão da escada no piso também não deixa passar: quem anda lá em cima para no guarda-corpo. O visualizador separa os
    // colisores pela espessura (parede tem até ~20 cm, vão é largo): o pedaço estreito de um vão sai com 22 cm, no mínimo
    for (const q of level.wells.flatMap((W) => W.holes)) {
      const gx = Math.max(0, 0.22 - (q[2] - q[0])) / 2, gz = Math.max(0, 0.22 - (q[3] - q[1])) / 2;
      colliders.push({ level: level.id, minX: q[0] - gx, maxX: q[2] + gx, minZ: q[1] - gz, maxZ: q[3] + gz });
    }
  }
  hangOpenings(ctx);
  for (const O of ctx.ops) {
    openings.set(O.id, { opening: O.op, group: O.group, center: new THREE.Vector3(O.x, O.level.elevation + (O.s + O.t) / 2, O.z), level: O.level.id, segment: O.S ? O.S.seg : null });
    if (!O.passage || !O.room || O.blocked || !(O.S || O.edge)) continue;      // passagem: a que tem parede cortada ou borda sem cerca
    const S = O.S, across = S ? (S.A === O.room ? S.B : S.A) : null;
    const to = ctx.byId.has(String(O.op.to)) && String(O.op.to) !== O.room.id ? String(O.op.to) : across ? across.id : null;
    doorways.push({ id: O.id, a: O.room.id, b: to, x: O.x, z: O.z, level: O.level.id, width: S ? O.u1 - O.u0 : O.width, kind: O.kind });
  }
  if (!Number.isFinite(bounds.minX)) Object.assign(bounds, { minX: 0, maxX: 0, minZ: 0, maxZ: 0 });

  // --- modos de parede: tudo já está montado, aqui só se troca o que aparece
  let mode = 'recorte';
  const show = (S, key) => {
    const active = S.variants[key];
    for (const g of S.groups) g.visible = g === active;
    S.doors.visible = active === S.variants.cheia;                         // portas e janelas só existem na parede inteira
  };
  function setWallMode(next) {
    mode = MODES.includes(next) ? next : 'recorte';
    const key = mode === 'planta' ? 'baixa' : mode === 'meia' ? 'meia' : 'cheia';
    for (const S of walls) { S.seg.lowered = false; show(S, key); }
  }
  function updateCutaway(camera, focusRoomId = null) {
    if (mode !== 'recorte' || !camera) return false;
    let changed = false;
    for (const S of walls) {
      const seg = S.seg, mid = (seg.a + seg.b) / 2;
      // de que lado da parede a câmera está: positivo = do lado de fora do cômodo A
      const d = seg.normal.x * (camera.x - (seg.axis === 'x' ? mid : seg.pos)) + seg.normal.z * (camera.z - (seg.axis === 'x' ? seg.pos : mid));
      const edge = seg.lowered ? -HYST : HYST;                             // quem mudou de estado demora a voltar: não pisca
      // o muro entre duas áreas externas tapa uma delas de qualquer lado que se olhe: baixa como a parede de fora, dos dois lados
      let lower = (seg.exterior && d > edge) || (seg.between && Math.abs(d) > (seg.lowered ? HYST / 2 : HYST));
      if (!lower && focusRoomId != null) lower = seg.roomA === focusRoomId ? d > edge : seg.roomB === focusRoomId ? -d > edge : false;
      if (lower === seg.lowered) continue;
      seg.lowered = lower;
      show(S, lower ? 'baixa' : 'cheia');
      changed = true;
    }
    return changed;
  }
  function setCeilings(visible) {
    for (const r of ctx.rooms) if (r.ceiling) r.ceiling.visible = !!visible;
  }
  function setLevelVisible(levelId, visible) {
    const level = levels.get(levelId);
    if (level) level.group.visible = !!visible;
  }
  function segmentNear(levelId, x, z, maxDist = 0.35) {
    let best = null, bestD = maxDist;
    for (const seg of segments) {
      if (levelId != null && seg.level !== levelId) continue;
      const along = seg.axis === 'x' ? x : z, across = seg.axis === 'x' ? z : x;
      const d = Math.hypot(Math.max(seg.a - along, 0, along - seg.b), across - seg.pos);
      if (d < bestD || (d === bestD && !best)) { best = seg; bestD = d; }
    }
    return best;
  }
  function dispose() {
    for (const g of ctx.geometries) g.dispose();                           // os materiais são do kit: ficam
    ctx.geometries.length = 0;
    group.removeFromParent();
    group.clear();
  }

  setWallMode(MODES.includes(opts.wallMode) ? opts.wallMode : 'recorte');
  setCeilings(!!opts.ceilings);
  return { group, levels, rooms, segments, openings, colliders, doorways, bounds, setWallMode, updateCutaway, setCeilings, setLevelVisible, segmentNear, dispose };
}
