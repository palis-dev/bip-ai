/* Casa 3D — andar pela casa: quem anda (teclas, caminho, colisão, escadas), o direcional de toque, a malha de caminhos, as
 * escadas que ligam os pavimentos e os dois passeios guiados. Nada aqui toca no three nem na página: roda no Node.
 *
 * Quem anda é um só para as duas vistas do modo caminhar — a de olhos (primeira pessoa) e a de personagem (o Bip visto de
 * trás): mudam a velocidade e quem decide para onde o corpo aponta.
 *
 * Convenção: `yaw` 0 olha para o norte (−Z) e cresce virando à esquerda (anti-horário visto de cima), como a rotação Y de
 * uma câmera do three; `pitch` positivo olha para cima. x, z em metros do mundo; `y` é a altura dos pés.
 */

export const EYE = 1.6;             // altura dos olhos
export const BODY = 0.25;           // raio do círculo de colisão (o corpo do Bip do passeio tem uns 55 cm)
const PITCH_LIMIT = 1.15;           // ~66° para cima e para baixo
const ACCEL = 0.12, BRAKE = 0.09;   // s: em quanto tempo pega e perde a velocidade (aceleração curta, sem patinar)
const REACH = BODY + 0.15;          // a que distância da beira da escada fica quem vai subir ou acabou de descer
const LANDING = BODY + 0.05;        // o topo da rampa fica isto antes da beira de trás: dali sai para trás ou para o lado
const STEEP = 0.62;                 // a subida pede pelo menos isto de caminho por metro de altura (uns 58°)

/** Velocidades (m/s) de cada vista e quem vira o corpo: o personagem vira para onde anda; os olhos, só seguindo um caminho
 *  (nas teclas quem vira é o dono). `turn`: quão depressa ele vira. */
export const PACE = {
  personagem: { walk: 2.2, run: 4, glide: 2.2, face: 'sempre', turn: 11 },
  olhos: { walk: 1.6, run: 3.4, glide: 2.2, face: 'caminho', turn: 3.2 },
};

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const gap = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
/** Diferença angular mais curta de `a` até `b`, em (−π, π]. */
export function turnTo(a, b) {
  let d = (b - a) % (Math.PI * 2);
  if (d > Math.PI) d -= Math.PI * 2;
  if (d <= -Math.PI) d += Math.PI * 2;
  return d;
}
/** O yaw de quem olha na direção (dx, dz). */
export const yawOf = (dx, dz) => Math.atan2(-dx, -dz);

/** O comprimento de uma linha [[x, z], …]. */
export function pathLength(pts) {
  let s = 0;
  for (let i = 1; i < pts.length; i++) s += gap(pts[i - 1], pts[i]);
  return s;
}

/** Empurra o círculo (x, z, r) para fora das caixas [{minX, maxX, minZ, maxZ}], deslizando ao longo delas. */
export function pushOut(x, z, r, boxes) {
  for (let pass = 0; pass < 3; pass++) {
    let touched = false;
    for (const b of boxes) {
      if (x < b.minX - r || x > b.maxX + r || z < b.minZ - r || z > b.maxZ + r) continue;
      const cx = clamp(x, b.minX, b.maxX), cz = clamp(z, b.minZ, b.maxZ), dx = x - cx, dz = z - cz, d2 = dx * dx + dz * dz;
      if (d2 >= r * r) continue;
      touched = true;
      if (d2 > 1e-10) { const d = Math.sqrt(d2); x = cx + (dx / d) * r; z = cz + (dz / d) * r; continue; }
      // o centro está dentro da caixa: sai pelo lado mais próximo
      const left = x - b.minX, right = b.maxX - x, up = z - b.minZ, down = b.maxZ - z, m = Math.min(left, right, up, down);
      if (m === left) x = b.minX - r; else if (m === right) x = b.maxX + r; else if (m === up) z = b.minZ - r; else z = b.maxZ + r;
    }
    if (!touched) break;
  }
  return [x, z];
}

/** O segmento a→b ([x, z]) passa por alguma das caixas, engordadas de `pad`? */
export function crosses(boxes, a, b, pad = 0) {
  const dx = b[0] - a[0], dz = b[1] - a[1];
  for (const q of boxes) {
    let t0 = 0, t1 = 1;
    const ok = [[a[0], dx, q.minX - pad, q.maxX + pad], [a[1], dz, q.minZ - pad, q.maxZ + pad]].every(([p, d, lo, hi]) => {
      if (Math.abs(d) < 1e-9) return p >= lo && p <= hi;
      let u = (lo - p) / d, v = (hi - p) / d;
      if (u > v) [u, v] = [v, u];
      t0 = Math.max(t0, u); t1 = Math.min(t1, v);
      return t0 <= t1;
    });
    if (ok) return true;
  }
  return false;
}

// ---------------------------------------------------------------------------------------------- escadas
/** O referencial de uma escada: o centro, a frente (+Z do item girado por rot — o pé da escada, onde se começa a subir) e
 *  a direita de quem sobe (+X do item). */
function stairFrame(c) {
  const fx = Math.sin(c.rot), fz = Math.cos(c.rot);
  return { ...c, fx, fz, rx: fz, rz: -fx, hw: c.w / 2, hd: c.d / 2, span: Math.max(0, c.w / 2 - BODY - 0.02) };
}
/** Do referencial da escada (lx para a direita de quem sobe, lz para a frente) para o mundo, e de volta. */
export const stairAt = (L, lx, lz) => [L.cx + L.rx * lx + L.fx * lz, L.cz + L.rz * lx + L.fz * lz];
export function stairLocal(L, x, z) {
  const dx = x - L.cx, dz = z - L.cz;
  return [dx * L.rx + dz * L.rz, dx * L.fx + dz * L.fz];
}

/** As caixas alinhadas aos eixos que cobrem a pegada (girada) da escada: uma só com giro reto; senão, ladrilhos de ~20 cm. */
export function footprintBoxes(c) {
  const L = c.fx === undefined ? stairFrame(c) : c, q = ((L.rot % (Math.PI / 2)) + Math.PI / 2) % (Math.PI / 2);
  const cos = Math.abs(Math.cos(L.rot)), sin = Math.abs(Math.sin(L.rot));
  if (q < 0.02 || Math.PI / 2 - q < 0.02) {
    const hx = L.hw * cos + L.hd * sin, hz = L.hw * sin + L.hd * cos;
    return [{ minX: L.cx - hx, maxX: L.cx + hx, minZ: L.cz - hz, maxZ: L.cz + hz }];
  }
  const nx = Math.max(1, Math.ceil(L.w / 0.2)), nz = Math.max(1, Math.ceil(L.d / 0.2)), cw = L.w / nx, cd = L.d / nz;
  const hx = (cw * cos + cd * sin) / 2, hz = (cw * sin + cd * cos) / 2, out = [];
  for (let i = 0; i < nx; i++) for (let j = 0; j < nz; j++) {
    const [x, z] = stairAt(L, -L.hw + (i + 0.5) * cw, -L.hd + (j + 0.5) * cd);
    out.push({ minX: x - hx, maxX: x + hx, minZ: z - hz, maxZ: z + hz });
  }
  return out;
}

function spread(span) {                                                       // 0, ±35 cm, ±70 cm… até a beira
  const out = [0];
  for (let v = 0.35; v < span - 0.05; v += 0.35) out.push(v, -v);
  if (span > 0.05) out.push(span, -span);
  return out;
}

/** O meio (pela área) de um polígono [[x, z], …]. */
function centroid(pts) {
  let a = 0, cx = 0, cz = 0;
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
    const [xi, zi] = pts[i], [xj, zj] = pts[j], f = xj * zi - xi * zj;
    a += f; cx += (xi + xj) * f; cz += (zi + zj) * f;
  }
  if (Math.abs(a) < 1e-9) return [pts.reduce((v, p) => v + p[0], 0) / pts.length, pts.reduce((v, p) => v + p[1], 0) / pts.length];
  return [cx / (3 * a), cz / (3 * a)];
}

/** Os degraus de um desenho de escada (stairLayout, de furniture/decor_geral.js) que dá para usar, na ordem em que se sobe:
 *  [{ pts (polígono no chão da caixa), y (altura do piso) }], ou null. */
function treads(lay) {
  if (!lay || !Array.isArray(lay.steps)) return null;
  const ok = (s) => s && Array.isArray(s.pts) && s.pts.length >= 3 && Number.isFinite(s.y) && s.pts.every((p) => Array.isArray(p) && Number.isFinite(p[0]) && Number.isFinite(p[1]));
  const st = lay.steps.filter(ok);
  return st.length >= 2 && st.length === lay.steps.length ? st.slice().sort((a, b) => (a.k ?? 0) - (b.k ?? 0) || a.y - b.y) : null;
}

/** As paredes reduzidas à linha do meio: para "atravessa parede?" valer só quem passa por ela de verdade (a escada que
 *  encosta ou entra uns centímetros na parede, como sai das plantas, não conta). */
function cores(walls) {
  return walls.map((b) => {
    const thinX = b.maxX - b.minX < b.maxZ - b.minZ, mx = (b.minX + b.maxX) / 2, mz = (b.minZ + b.maxZ) / 2, e = 0.04;
    return thinX ? { minX: mx, maxX: mx, minZ: b.minZ + e, maxZ: b.maxZ - e } : { minX: b.minX + e, maxX: b.maxX - e, minZ: mz, maxZ: mz };
  });
}

const HEADROOM = 2.4;                 // degrau a esta altura do chão (o piso dele; a laje por baixo tem uns 30 cm) deixa passar por baixo

/** O que a escada ocupa no chão (caixas do mundo, alinhadas aos eixos): com o desenho, os degraus (o canto vazio de um L fica
 *  livre) — menos os do alto, por baixo dos quais se passa (o lance que cruza por cima do caminho para a cozinha); sem ele, a
 *  pegada inteira. */
export function stairBoxes(c) {
  const L = c.fx === undefined ? stairFrame(c) : c, st = treads(c.layout);
  if (!st) return footprintBoxes(L);
  const h = c.layout.h > 0 ? c.layout.h : st[st.length - 1].y, rise = Number.isFinite(c.y1 - c.y0) && c.y1 > c.y0 ? c.y1 - c.y0 : h;
  const out = [];
  for (const s of st) {
    if ((s.y / h) * rise >= HEADROOM) continue;
    let minX = Infinity, maxX = -Infinity, minZ = Infinity, maxZ = -Infinity;
    for (const p of s.pts) {
      const [x, z] = stairAt(L, p[0], p[1]);
      minX = Math.min(minX, x); maxX = Math.max(maxX, x); minZ = Math.min(minZ, z); maxZ = Math.max(maxZ, z);
    }
    out.push({ minX, maxX, minZ, maxZ });
  }
  return out;
}

/** As escadas que de fato ligam dois pavimentos. `cands`: [{ id, room, from, to, y0, y1, cx, cz, rot (rad), w, d, layout? }] —
 *  um item "escada" num cômodo cujo pavimento tem outro acima (`y1` é o piso de cima: quem sobe termina exatamente nele, e a
 *  altura de cada degrau é esticada na proporção); `layout`, o desenho dos degraus (stairLayout), quando houver. `ctx`:
 *  { nav(level), walls(level) } — a malha de caminhos e as paredes (caixas) de cada pavimento.
 *
 *  Com o desenho, quem sobe passa pelo meio de cada degrau, na altura dele — a escada em L vira no leque ou no patamar, a de
 *  caracol dá a volta —, e sai pela beira de chegada que o desenho diz. Sem ele, uma rampa de mentira na caixa, da frente
 *  (+Z do item) para o fundo, saindo para trás ou, se ali houver parede, pelo lado perto do topo. Sem entrada livre embaixo,
 *  sem saída livre em cima, atravessando parede ou íngreme demais (um pedaço da escada, o começo dela), não é ligação.
 *  Cada ligação leva `line` ({ pts, ys }: do pé, em frente ao primeiro degrau, até a saída lá em cima), `bottom` (onde fica
 *  quem vai subir), `edge` e `exit` (a beira de chegada e o ponto livre logo depois dela) e `entry` (a faixa da frente por
 *  onde as teclas entram nela). */
export function stairLinks(cands, ctx) {
  const out = [];
  for (const c of cands) {
    const L = stairFrame(c), rise = c.y1 - c.y0;
    if (!(rise > 0.3) || L.hw < BODY * 0.8 || L.hd < 0.3) continue;
    const env = { rise, navA: ctx.nav(c.from), navB: ctx.nav(c.to), wallsA: cores(ctx.walls(c.from)), wallsB: cores(ctx.walls(c.to)) };
    // a dos degraus desenhados vale mais; a rampa na caixa só fica se a chegada dela der num pedaço de chão bem maior (a do
    // desenho caiu num canto ilhado por muretas ou móveis, de onde não se vai a lugar nenhum)
    const drawn = treads(c.layout) ? drawnLink(L, env) : null, box = !drawn || drawn.island < islands(env.navB).sizes.reduce((a, b) => Math.max(a, b), 0) ? boxLink(L, env) : null;
    const link = drawn && (!box || box.island <= drawn.island * 2) ? drawn : box || drawn;
    if (link) out.push(link);
  }
  return out;
}

/** Para onde olhar ao terminar a subida (`L`, de stairLinks): quem chega pela escada que desemboca no lado de um corredor fica
 *  de frente para a parede do outro lado, a um passo — o natural é virar para o corredor. Vira para o lado (ao longo da borda de
 *  chegada) da porta mais perto do cômodo onde se sai, sem contar a da própria chegada; a porta que fica mais à frente que ao lado
 *  é olhada de frente; sem porta, o meio do cômodo, se ele não estiver ali mesmo. `doors`: as passagens da casa (house.doorways);
 *  `roomAt(level, x, z)`: o cômodo da planta naquele ponto. → o yaw, ou null (fica o rumo da subida). */
export function landingFace(L, doors, roomAt) {
  if (!L || !Array.isArray(L.exit) || !Array.isArray(L.edge)) return null;
  const [ex, ez] = L.exit, fx = ex - L.edge[0], fz = ez - L.edge[1], f = Math.hypot(fx, fz);
  const room = f > 1e-6 ? roomAt(L.to, ex, ez) : null;
  if (!room) return null;
  const ux = fx / f, uz = fz / f;                                             // para a frente de quem chega; (−uz, ux): para o lado
  let aim = null, best = Infinity;
  for (const d of Array.isArray(doors) ? doors : []) {
    if (!d || d.level !== L.to || (d.a !== room.id && d.b !== room.id)) continue;
    if (Math.hypot(d.x - L.edge[0], d.z - L.edge[1]) < 0.6) continue;       // o vão por onde se chegou
    const dist = Math.hypot(d.x - ex, d.z - ez);
    if (dist < best) { best = dist; aim = [d.x - ex, d.z - ez]; }
  }
  if (!aim) {
    const cx = room.x + room.w / 2 - ex, cz = room.z + room.d / 2 - ez;
    if (Math.hypot(cx, cz) < 0.6) return null;
    aim = [cx, cz];
  }
  const fwd = aim[0] * ux + aim[1] * uz, side = -aim[0] * uz + aim[1] * ux;
  if (Math.abs(side) <= Math.abs(fwd)) return yawOf(aim[0], aim[1]);
  const s = Math.sign(side);
  return yawOf(-uz * s, ux * s);
}

/** A saída lá em cima. `outs`: [{ edge (o ponto da beira de chegada), n (para fora dela) }], na ordem de preferência; de cada
 *  um, o primeiro lugar livre logo depois da beira (de 28 a 70 cm dela: numa faixa estreita entre a escada e um móvel, um ponto
 *  fixo cairia no engorde). Fica a primeira, a não ser que outra dê num pedaço de chão bem maior. */
function pickExit(outs, from, { navB, wallsB }) {
  let best = null;
  for (const { edge, n } of outs) {
    if (crosses(wallsB, from, edge)) continue;
    for (let d = BODY + 0.03; d <= REACH + 0.31; d += 0.05) {
      const p = [edge[0] + n[0] * d, edge[1] + n[1] * d];
      if (!isFree(navB, p[0], p[1])) continue;
      if (crosses(wallsB, edge, p)) break;
      const size = islandSize(navB, p[0], p[1]);
      if (!best || size > best.size * 1.5) best = { edge, p, size };
      break;
    }
  }
  return best;
}

/** A direção (mundo) de um vetor do referencial da escada. */
const stairDir = (L, lx, lz) => [L.rx * lx + L.fx * lz, L.rz * lx + L.fz * lz];

/** Fecha a ligação: a parte alta da subida (a cabeça já passou do piso de cima) não pode cortar parede lá de cima. */
function finish(L, { rise, wallsB }, link) {
  const { pts, ys } = link.line, climb = pathLength(pts.slice(0, -1));
  if (climb < rise * STEEP) return null;
  for (let i = 1; i < pts.length - 1; i++) if (ys[i] > L.y1 - 1 && crosses(wallsB, pts[i - 1], pts[i])) return null;
  return { ...L, ...link, foot: pts[0], climb, length: REACH + pathLength(pts), island: link.island || 0 };
}

/** A ligação pelos degraus desenhados. */
function drawnLink(L, env) {
  const { rise, navA, wallsA } = env, st = treads(L.layout), h = L.layout.h > 0 ? L.layout.h : st[st.length - 1].y;
  const cs = [], ys = [];
  for (const s of st) {                                                      // o meio de cada degrau, na altura do piso dele
    const p = stairAt(L, ...centroid(s.pts)), y = L.y0 + (s.y / h) * rise;
    if (cs.length && gap(cs[cs.length - 1], p) < 0.03) { ys[ys.length - 1] = Math.max(ys[ys.length - 1], y); continue; }
    cs.push(p);
    ys.push(y);
  }
  // por onde se chega ao primeiro degrau: pela ponta que o desenho disser (`approach`: a escada reta que corre ao longo da
  // largura começa numa das pontas) e, se ali for parede, pela frente da caixa (+Z), como nas outras. Em cada beira, `across`
  // corre ao longo dela e `out` sai da caixa por ela
  const ap = L.layout.approach, endwise = !!ap && Number.isFinite(ap.dx) && Number.isFinite(ap.dz), first = st[0].pts;
  let entry = null;
  for (const [ax, az] of endwise ? [[ap.dx, ap.dz], [0, 1]] : [[0, 1]]) {
    const across = (p) => p[0] * az - p[1] * ax, edge = ax ? L.hw : L.hd, at = (t, o) => stairAt(L, t * az + o * ax, -t * ax + o * az);
    const c0 = across(centroid(first)), lo = Math.min(...first.map(across)), hi = Math.max(...first.map(across)), ts = [c0, clamp(c0 - 0.25, lo, hi), clamp(c0 + 0.25, lo, hi)];
    // a reta ao longo da parede com o pé no canto: rente à parede do lado não se fica de pé — chega-se pela frente um pouco adiante
    if (endwise && !ax) { const up = Math.sign(across(centroid(st[1].pts)) - c0) || 1; ts.push(c0 + up * 0.35, c0 + up * 0.6); }
    for (const t of ts) {                                                      // o pé: na beira da caixa, em frente ao primeiro degrau
      const foot = at(t, edge), bottom = at(t, edge + REACH);
      if (!isFree(navA, bottom[0], bottom[1]) || crosses(wallsA, foot, bottom) || crosses(wallsA, foot, cs[0])) continue;
      const aside = t < lo || t > hi;                                          // o pé fora da frente do degrau (o canto): a faixa das teclas vai até ele
      entry = { foot, bottom, keys: { lo: (aside ? Math.min(lo, t - 0.15) : lo) - 0.1, hi: (aside ? Math.max(hi, t + 0.15) : hi) + 0.1, z: Math.max(...first.map((p) => p[0] * ax + p[1] * az)), ax, az, edge } };
      break;
    }
    if (entry) break;
  }
  if (!entry) return null;
  for (let i = 1; i < cs.length; i++) if (crosses(wallsA, cs[i - 1], cs[i])) return null;   // a escada corta uma parede de baixo
  const last = cs[cs.length - 1], [lx, lz] = centroid(st[st.length - 1].pts), outs = [];
  for (const e of Array.isArray(L.layout.arrival) ? L.layout.arrival : []) {  // as beiras de chegada: a de fora e os lados livres do último degrau
    if (!Array.isArray(e) || e.length < 4 || !e.every(Number.isFinite)) continue;
    const [x0, z0, x1, z1] = e, alongX = Math.abs(z0 - z1) < 1e-6, alongZ = Math.abs(x0 - x1) < 1e-6;
    if (alongX === alongZ) continue;
    const n = alongX ? [0, Math.sign(z0 - lz)] : [Math.sign(x0 - lx), 0];     // para fora do degrau de chegada
    if (!n[0] && !n[1]) continue;
    for (const t of [0.5, 0.75, 0.25, 0.9, 0.1]) outs.push({ edge: stairAt(L, x0 + (x1 - x0) * t, z0 + (z1 - z0) * t), n: stairDir(L, n[0], n[1]) });
  }
  const exit = pickExit(outs, last, env);
  if (!exit) return null;
  return finish(L, env, { bottom: entry.bottom, edge: exit.edge, exit: exit.p, island: exit.size, entry: entry.keys,
    line: { pts: [entry.foot, ...cs, exit.edge, exit.p], ys: [L.y0, ...ys, L.y1, L.y1] } });
}

/** A ligação sem desenho: a rampa na caixa. */
function boxLink(L, env) {
  const { rise, navA, wallsA } = env;
  let entry = null;
  for (const lx of spread(L.span)) {                                          // o pé: de preferência no meio
    const foot = stairAt(L, lx, L.hd), bottom = stairAt(L, lx, L.hd + REACH);
    if (!isFree(navA, bottom[0], bottom[1]) || crosses(wallsA, foot, bottom)) continue;
    entry = { lx, foot, bottom };
    break;
  }
  if (!entry) return null;
  const land = -L.hd + Math.min(LANDING, L.hd), top = stairAt(L, entry.lx, land);
  if (crosses(wallsA, entry.foot, top)) return null;                          // a caixa da escada corta uma parede de baixo
  const away = entry.lx > 0.05 ? -1 : 1, back = stairDir(L, 0, -1);            // de lado, sai de preferência longe de onde entrou (a volta do L)
  const outs = [{ edge: stairAt(L, entry.lx, -L.hd), n: back }, { edge: stairAt(L, 0, -L.hd), n: back }];
  for (const s of [away, -away]) outs.push({ edge: stairAt(L, s * L.hw, land), n: stairDir(L, s, 0) }, { edge: stairAt(L, s * L.span, -L.hd), n: back });
  const exit = pickExit(outs, top, env);
  if (!exit) return null;
  const l1 = gap(entry.foot, top), l2 = gap(top, exit.edge), yTop = L.y0 + rise * (l1 / Math.max(1e-6, l1 + l2));   // a volta de cima também sobe
  return finish(L, env, { bottom: entry.bottom, edge: exit.edge, exit: exit.p, island: exit.size, entry: { lo: -L.hw + 0.05, hi: L.hw - 0.05, z: L.hd },
    line: { pts: [entry.foot, top, exit.edge, exit.p], ys: [L.y0, yTop, L.y1, L.y1] } });
}

// ---------------------------------------------------------------------------------------------- quem anda
/** Quem anda pela casa: a câmera da vista de olhos ou o Bip da vista de personagem. `world` é a casa como ele a enxerga:
 *  { boxes(level) — o que barra; supported(level, x, z) — tem piso ali?; links() — as escadas (stairLinks) }. */
export class Walker {
  constructor() {
    this.x = 0; this.z = 0; this.y = 0;                                       // y: os pés (na escada, a altura da rampa)
    this.level = null; this.elevation = 0;                                    // o pavimento em que pisa (na escada: o mais perto)
    this.yaw = 0; this.pitch = 0;
    this.vx = 0; this.vz = 0;
    this.pace = PACE.personagem;
    this.world = null;
    this.route = null;                                                        // o caminho em curso
    this.rail = null;                                                         // subindo ou descendo uma escada
    this.goal = null;                                                         // { level, x, z } do caminho em curso, ou null
    this.onStuck = null;                                                      // (walker) → quem sabe refazer o caminho refaz
    this._face = null;                                                        // para onde virar ao chegar
  }

  get speed() { return this.rail ? Math.abs(this.rail.v) : Math.hypot(this.vx, this.vz); }
  get climbing() { return !!this.rail; }

  place(x, z, level, elevation, yaw = this.yaw, pitch = this.pitch) {
    this.rail = null;
    this.stop();
    this.level = level; this.elevation = elevation; this.y = elevation;
    [this.x, this.z] = pushOut(x, z, BODY, this._boxes());
    this.yaw = yaw; this.pitch = pitch; this.vx = 0; this.vz = 0; this._face = null;
  }

  /** Arrastar gira o olhar (dx, dy em pixels): a cena acompanha o dedo, como numa foto 360°. */
  look(dx, dy, speed = 0.0042) {
    this.yaw += dx * speed;
    this.pitch = clamp(this.pitch + dy * speed, -PITCH_LIMIT, PITCH_LIMIT);
  }

  /** Segue um caminho de planRoute. `run`: correndo; `speed`: outra velocidade (o passeio); `face`: o yaw ao chegar. */
  follow(route, { run = false, speed = null, face = null, replans = 0 } = {}) {
    this.route = { legs: route.legs, goal: route.goal, length: route.length, i: 0, j: 1, run, speed, face, stuck: 0, replans };
    this.goal = route.goal;
    this._face = null;
    const leg = route.legs[0];                                                // já está na escada e o caminho segue por ela
    if (this.rail && leg && leg.kind === 'stair' && leg.link === this.rail.link) this.rail.travel = (leg.dir > 0) === this.rail.up ? 1 : -1;
  }

  stop() { this.route = null; this.goal = null; }

  /** Um passo de `dt` segundos. `want`: a velocidade que as teclas pedem ({ x, z } em m/s, no mundo) ou null. Devolve true
   *  enquanto algo muda (anda, vira, segue um caminho, sobe a escada). */
  step(dt, want = null) {
    if (!(dt > 0)) return !!(this.route || this.rail);
    const user = !!want && (want.x !== 0 || want.z !== 0);
    if (user && this.route) this.stop();                                      // quem pega no controle cancela o caminho
    if (this.rail) return this._stepRail(dt, user ? want : null) || user;
    let aim = user ? want : null;
    if (!aim && this.route) {
      aim = this._steer();
      if (this.rail) return true;                                             // o caminho chegou a uma escada
    }
    const tx = aim ? aim.x : 0, tz = aim ? aim.z : 0, k = 1 - Math.exp(-dt / (aim ? ACCEL : BRAKE));
    this.vx += (tx - this.vx) * k;
    this.vz += (tz - this.vz) * k;
    if (!aim && Math.hypot(this.vx, this.vz) < 0.03) { this.vx = 0; this.vz = 0; }
    let moved = false;
    if (this.vx || this.vz) {
      const x0 = this.x, z0 = this.z;
      this._move(this.vx * dt, this.vz * dt);
      this.vx = (this.x - x0) / dt;                                           // o que as paredes deixaram passar
      this.vz = (this.z - z0) / dt;
      moved = Math.abs(this.x - x0) + Math.abs(this.z - z0) > 1e-7;
      if (this.route) this._stuck(dt, Math.hypot(tx, tz), Math.hypot(this.vx, this.vz));
      else if (user) this._stairs(want);
    }
    const turned = this._turn(dt, !!this.route);
    return moved || turned || user || !!this.route || !!this.rail || this.vx !== 0 || this.vz !== 0;
  }

  _boxes() { return (this.world && this.world.boxes && this.world.boxes(this.level)) || []; }
  _floor(x, z) { return !this.world || !this.world.supported || this.world.supported(this.level, x, z); }

  /** Anda (dx, dz) em passos curtos (sem atravessar parede fina num quadro lento) e sem sair do piso de um pavimento de
   *  cima: na beirada, desliza ao longo dela. */
  _move(dx, dz) {
    const boxes = this._boxes(), n = Math.max(1, Math.ceil(Math.hypot(dx, dz) / 0.08)), sx = dx / n, sz = dz / n;
    for (let i = 0; i < n; i++) {
      let [x, z] = pushOut(this.x + sx, this.z + sz, BODY, boxes);
      if (!this._floor(x, z)) {
        [x, z] = pushOut(this.x + sx, this.z, BODY, boxes);
        if (!this._floor(x, z)) [x, z] = pushOut(this.x, this.z + sz, BODY, boxes);
        if (!this._floor(x, z)) break;
      }
      this.x = x; this.z = z;
    }
  }

  /** Para onde virar: o personagem vira para onde anda; os olhos, só seguindo um caminho; parado, para onde o caminho pediu. */
  _turn(dt, routed) {
    const p = this.pace, sp = Math.hypot(this.vx, this.vz);
    let target = null;
    if (sp > 0.15 && (p.face === 'sempre' || routed)) target = yawOf(this.vx, this.vz);
    else if (!this.route && this._face != null) target = this._face;
    if (target == null) return false;
    const d = turnTo(this.yaw, target);
    if (Math.abs(d) < 0.002) {
      this.yaw += d;
      if (target === this._face) this._face = null;
      return d !== 0;
    }
    this.yaw += d * (1 - Math.exp(-dt * p.turn));
    return true;
  }

  /** A velocidade que leva pelo caminho em curso (null: acabou, ou começou a escada). */
  _steer() {
    const r = this.route, speed = r.speed || (r.run ? this.pace.run : this.pace.glide);
    for (let guard = 0; guard < 8; guard++) {
      const leg = r.legs[r.i];
      if (!leg) { this._arrive(); return null; }
      if (leg.kind === 'stair') {
        const at = leg.dir > 0 ? leg.link.bottom : leg.link.exit, d = Math.hypot(at[0] - this.x, at[1] - this.z);
        if (d < 0.6) { this._startRail(leg.link, leg.dir); return null; }
        return { x: ((at[0] - this.x) / d) * speed, z: ((at[1] - this.z) / d) * speed };
      }
      if (leg.level !== this.level) { this.stop(); return null; }             // o caminho é de outro pavimento: não serve mais
      const pts = leg.pts, last = r.i === r.legs.length - 1;
      while (r.j < pts.length - 1 && Math.hypot(pts[r.j][0] - this.x, pts[r.j][1] - this.z) < 0.18) r.j++;   // perto o bastante da quina: a próxima
      if (r.j >= pts.length) { r.i++; r.j = 1; continue; }
      const [px, pz] = pts[r.j], dx = px - this.x, dz = pz - this.z, d = Math.hypot(dx, dz), end = r.j === pts.length - 1;
      if (end && d < (last ? 0.06 : 0.25)) {
        if (last) { this._arrive(); return null; }
        r.i++; r.j = 1;
        continue;
      }
      const v = end && last ? Math.min(speed, d * 2.4 + 0.2) : speed;         // chega freando
      return { x: (dx / d) * v, z: (dz / d) * v };
    }
    return null;
  }

  _arrive() {
    const r = this.route;
    this.stop();
    this._face = r && r.face != null ? r.face : null;
  }

  /** Preso num móvel ou numa quina: pede um caminho novo (duas vezes) e depois desiste, em vez de ficar empurrando. */
  _stuck(dt, want, got) {
    const r = this.route;
    r.stuck = got < want * 0.3 ? r.stuck + dt : Math.max(0, r.stuck - dt * 0.5);
    if (r.stuck < 0.6) return;
    r.stuck = 0;
    if (this.onStuck && r.replans < 2) this.onStuck(this); else this.stop();
  }

  /** As teclas levando para a escada: na frente dela, empurrando para o fundo, sobe; lá em cima, indo para a beirada, desce. */
  _stairs(want) {
    const links = this.world && this.world.links ? this.world.links() : null, m = Math.hypot(want.x, want.z);
    if (!links || !links.length || m < 0.2) return;
    for (const L of links) {
      if (L.from === this.level) {                                            // na faixa em frente ao primeiro degrau
        // a faixa fica na beira por onde se chega a ele (`entry.ax/az`, para fora; sem eles, a frente +Z da caixa)
        const [lx, lz] = stairLocal(L, this.x, this.z), e = L.entry, ax = e.ax || 0, az = e.az ?? 1, edge = e.edge ?? L.hd;
        const across = lx * az - lz * ax, out = lx * ax + lz * az, [dx, dz] = stairDir(L, ax, az);
        if (across >= e.lo && across <= e.hi && out >= e.z - 0.12 && out <= edge + REACH + 0.1 && -(want.x * dx + want.z * dz) > 0.55 * m) { this._startRail(L, 1); return; }
      }
      if (L.to === this.level) {
        const [ex, ez] = L.exit, dx = L.edge[0] - ex, dz = L.edge[1] - ez, len = Math.hypot(dx, dz) || 1;
        const u = ((this.x - ex) * dx + (this.z - ez) * dz) / (len * len), off = Math.abs((this.x - ex) * dz - (this.z - ez) * dx) / len;
        if (u >= -0.35 && u <= 1.3 && off <= BODY + 0.15 && (want.x * dx + want.z * dz) / len > 0.55 * m) { this._startRail(L, -1); return; }
      }
    }
  }

  /** Entra na escada pela linha dela (com as alturas): subindo, daqui ao pé, pelos degraus, à beira de chegada e à saída lá
   *  em cima; descendo, daqui à beira, pelos degraus ao contrário, ao pé e a um passo dele. */
  _startRail(L, dir) {
    const here = [this.x, this.z], line = L.line;
    let pts, ys;
    if (dir > 0) {
      pts = [here, ...line.pts];
      ys = [L.y0, ...line.ys];
    } else {
      pts = [here, ...line.pts.slice(0, -1).reverse(), L.bottom];
      ys = [L.y1, ...line.ys.slice(0, -1).reverse(), L.y0];
    }
    for (let i = pts.length - 2; i >= 0; i--) if (gap(pts[i], pts[i + 1]) < 0.02) { pts.splice(i, 1); ys.splice(i, 1); }   // já estava em cima do ponto
    const lens = [0];
    for (let i = 1; i < pts.length; i++) lens.push(lens[i - 1] + gap(pts[i - 1], pts[i]));
    const t0 = pts.length > 1 ? [(pts[1][0] - pts[0][0]) / (lens[1] || 1), (pts[1][1] - pts[0][1]) / (lens[1] || 1)] : [0, 0];
    this.rail = { link: L, up: dir > 0, pts, ys, lens, total: lens[lens.length - 1], s: 0, travel: 1,
      v: Math.max(0, this.vx * t0[0] + this.vz * t0[1]), from: dir > 0 ? L.from : L.to, to: dir > 0 ? L.to : L.from };
    if (this.rail.total < 0.05) { this._land(true); return; }
    this._railPos();
  }

  /** Na escada, só se anda ao longo da linha: na rampa, qualquer tecla segue no sentido em que ia (só a do sentido contrário
   *  volta) e, sem tecla, fica parado no degrau; no plano (o pé e o patamar), o passo termina sozinho. */
  _stepRail(dt, want) {
    const r = this.rail, n = r.pts.length;
    let i = 0;
    while (i < n - 2 && (r.lens[i + 1] < r.s || (r.lens[i + 1] === r.s && r.travel > 0))) i++;
    const len = r.lens[i + 1] - r.lens[i] || 1e-6, tx = (r.pts[i + 1][0] - r.pts[i][0]) / len, tz = (r.pts[i + 1][1] - r.pts[i][1]) / len;
    const slope = (r.ys[i + 1] - r.ys[i]) / len, flat = Math.abs(slope) < 1e-3, climb = flat ? 1 : 0.85 / Math.sqrt(1 + slope * slope);
    const routed = !!this.route;
    let target = 0;
    if (want) {
      const m = Math.hypot(want.x, want.z), ux = want.x / m, uz = want.z / m;
      // a tecla que continua apertada segue no sentido em que ia, mesmo onde a escada vira (a meia-volta do U, o caracol): lá
      // o degrau aponta para trás da tecla, e comparar com ele faria o Bip ir e voltar no patamar. Volta a tecla trocada para
      // o lado contrário — ou a tecla nova (depois de solta) que aponta para trás do degrau em que ele está
      const back = r.held ? ux * r.held[0] + uz * r.held[1] < -0.3 : (ux * tx + uz * tz) * r.travel < -0.3;
      if (back) r.travel = -r.travel;
      r.held = [ux, uz];
      target = r.travel * m * climb;
    } else {
      r.held = null;
      if (routed) target = r.travel * (this.route.speed || (this.route.run ? this.pace.run : this.pace.glide)) * climb;
      else if (flat) target = r.travel * this.pace.walk * 0.7;
    }
    r.v += (target - r.v) * (1 - Math.exp(-dt / (target ? ACCEL : BRAKE)));
    if (!target && Math.abs(r.v) < 0.02) r.v = 0;
    r.s += r.v * dt;
    if (r.s >= r.total) { this._land(true); return true; }
    if (r.s <= 0) { this._land(false); return true; }
    this._railPos();
    this.vx = tx * r.v; this.vz = tz * r.v;
    // os olhos acompanham a escada quando as teclas a sobem (ou descem) para a frente: na volta do L, do U ou do caracol o
    // olhar vira junto e, lá no fim, a mesma tecla segue para longe da escada; de ré (a tecla contrária), não viram
    const turned = this._turn(dt, routed || (!!want && r.travel > 0));
    return r.v !== 0 || target !== 0 || turned;
  }

  _railPos() {
    const r = this.rail, L = r.link, n = r.pts.length;
    let i = 0;
    while (i < n - 2 && r.lens[i + 1] < r.s) i++;
    const len = r.lens[i + 1] - r.lens[i] || 1e-6, k = clamp((r.s - r.lens[i]) / len, 0, 1);
    this.x = r.pts[i][0] + (r.pts[i + 1][0] - r.pts[i][0]) * k;
    this.z = r.pts[i][1] + (r.pts[i + 1][1] - r.pts[i][1]) * k;
    this.y = r.ys[i] + (r.ys[i + 1] - r.ys[i]) * k;
    const low = Math.abs(this.y - L.y0) <= Math.abs(this.y - L.y1);
    this.level = low ? L.from : L.to;
    this.elevation = low ? L.y0 : L.y1;
  }

  /** Sai da escada numa das pontas e passa a andar naquele pavimento, no rumo em que vinha. */
  _land(atEnd) {
    const r = this.rail, L = r.link, n = r.pts.length, p = atEnd ? r.pts[n - 1] : r.pts[0], prev = atEnd ? r.pts[Math.max(0, n - 2)] : r.pts[Math.min(1, n - 1)];
    const level = atEnd ? r.to : r.from, d = gap(prev, p) || 1;
    this.rail = null;
    this.level = level;
    this.elevation = level === L.from ? L.y0 : L.y1;
    this.y = this.elevation;
    [this.x, this.z] = pushOut(p[0], p[1], BODY, this._boxes());
    this.vx = ((p[0] - prev[0]) / d) * Math.abs(r.v);
    this.vz = ((p[1] - prev[1]) / d) * Math.abs(r.v);
    const route = this.route;
    // terminou a subida sem caminho (pelas teclas): o olhar vira para o corredor (landingFace), não fica na parede da frente
    if (!route && atEnd && r.up && L.face != null) this._face = L.face;
    if (!route) return;
    const leg = route.legs[route.i];
    if (leg && leg.kind === 'stair' && leg.link === L && (leg.dir > 0) === (atEnd === r.up)) { route.i++; route.j = 1; } else this.stop();
  }
}

// ---------------------------------------------------------------------------------------------- caminhos entre pavimentos
/** O caminho de `start` até `goal` ({ level, x, z }), passando pelas escadas se for preciso: { legs, length, goal }, em que
 *  cada perna é { kind: 'walk', level, pts } ou { kind: 'stair', link, dir } (dir 1 sobe, −1 desce). `pathOn(level, ax, az,
 *  bx, bz)` dá o caminho dentro de um pavimento (ou null). Quem está no meio de uma escada passa `start.rail` = { link, up,
 *  down } (quanto falta até cada ponta). null se não houver caminho. */
export function planRoute(start, goal, links, pathOn) {
  const nodes = [start, goal];
  for (const L of links) nodes.push({ level: L.from, x: L.bottom[0], z: L.bottom[1], link: L, end: -1 }, { level: L.to, x: L.exit[0], z: L.exit[1], link: L, end: 1 });
  const n = nodes.length, best = new Array(n).fill(Infinity), prev = new Array(n).fill(-1), via = new Array(n).fill(null), done = new Uint8Array(n);
  best[0] = 0;
  for (;;) {
    let u = -1;
    for (let i = 0; i < n; i++) if (!done[i] && best[i] < Infinity && (u < 0 || best[i] < best[u])) u = i;
    if (u < 0 || u === 1) break;
    done[u] = 1;
    const a = nodes[u];
    for (let v = 1; v < n; v++) {
      if (done[v]) continue;
      const b = nodes[v];
      let cost = Infinity, leg = null;
      if (u === 0 && start.rail) {                                             // do meio da escada só se sai por uma das pontas
        if (b.link === start.rail.link) { cost = b.end > 0 ? start.rail.up : start.rail.down; leg = { kind: 'stair', link: b.link, dir: b.end }; }
      } else if (a.link && b.link === a.link && a.end !== b.end) {
        cost = a.link.length * 1.2;                                            // a escada custa um pouco mais que o plano
        leg = { kind: 'stair', link: a.link, dir: b.end };
      } else if (a.level === b.level) {
        const pts = pathOn(a.level, a.x, a.z, b.x, b.z);
        if (pts) { cost = pathLength(pts); leg = { kind: 'walk', level: a.level, pts }; }
      }
      if (best[u] + cost < best[v]) { best[v] = best[u] + cost; prev[v] = u; via[v] = leg; }
    }
  }
  if (!Number.isFinite(best[1])) return null;
  const legs = [];
  for (let v = 1; v > 0; v = prev[v]) legs.unshift(via[v]);
  return { legs, length: best[1], goal: { level: goal.level, x: goal.x, z: goal.z } };
}

// ---------------------------------------------------------------------------------------------- direcional de toque
/** Um disco no canto inferior esquerdo: arrastar o miolo anda (para cima = frente). `onChange` avisa quando o valor muda. */
export class Stick {
  constructor(parent, onChange) {
    this.x = 0; this.y = 0;
    this.onChange = onChange;
    this.el = document.createElement('div');
    this.el.className = 'c3d-stick';
    this.el.setAttribute('aria-hidden', 'true');
    this.knob = document.createElement('div');
    this.knob.className = 'c3d-stick-knob';
    this.el.append(this.knob);
    this.el.style.display = 'none';
    this._pointer = null;
    this._down = (e) => {
      if (this._pointer !== null) return;
      this._pointer = e.pointerId;
      this.el.setPointerCapture(e.pointerId);
      this._track(e);
      e.preventDefault(); e.stopPropagation();
    };
    this._move = (e) => { if (e.pointerId === this._pointer) { this._track(e); e.preventDefault(); e.stopPropagation(); } };
    this._up = (e) => {
      if (e.pointerId !== this._pointer) return;
      this._pointer = null;
      this._set(0, 0);
      e.stopPropagation();
    };
    this.el.addEventListener('pointerdown', this._down);
    this.el.addEventListener('pointermove', this._move);
    this.el.addEventListener('pointerup', this._up);
    this.el.addEventListener('pointercancel', this._up);
    parent.append(this.el);
  }

  _track(e) {
    const r = this.el.getBoundingClientRect(), half = r.width / 2 || 1;
    let x = (e.clientX - r.left - half) / half, y = (e.clientY - r.top - half) / half;
    const len = Math.hypot(x, y);
    if (len > 1) { x /= len; y /= len; }
    this._set(x, y);
  }

  _set(x, y) {
    this.x = Math.abs(x) < 0.12 ? 0 : x;                                       // zona morta no centro
    this.y = Math.abs(y) < 0.12 ? 0 : y;
    this.knob.style.transform = `translate(${(x * 30).toFixed(1)}px, ${(y * 30).toFixed(1)}px)`;
    if (this.onChange) this.onChange();
  }

  get active() { return this.x !== 0 || this.y !== 0; }

  show(on) {
    this.el.style.display = on ? '' : 'none';
    if (!on) { this._pointer = null; this._set(0, 0); }
  }

  dispose() {
    this.el.removeEventListener('pointerdown', this._down);
    this.el.removeEventListener('pointermove', this._move);
    this.el.removeEventListener('pointerup', this._up);
    this.el.removeEventListener('pointercancel', this._up);
    this.el.remove();
    this.onChange = null;
  }
}

// ---------------------------------------------------------------------------------------------- malha de caminhos
/** Uma grade do pavimento com o que bloqueia a passagem, engordado pelo raio de quem anda: `walls` (as paredes) e `things`
 *  (os móveis). `gates`: as passagens — { x, z, r } (um disco) ou { minX, maxX, minZ, maxZ } — onde a parede engordada é
 *  desfeita (uma porta estreita some no engorde); elas não abrem nada por cima de um móvel. `floors`: [{x, z, w, d}] — num
 *  pavimento de cima, só se anda onde há piso (fora dele é o vazio, com folga de `inflate` da beirada). */
export function buildNav(bounds, walls, gates = [], cell = 0.15, inflate = 0.2, floors = null, things = []) {
  const pad = 1.2, x0 = bounds.minX - pad, z0 = bounds.minZ - pad;
  const cols = Math.max(1, Math.ceil((bounds.maxX - bounds.minX + pad * 2) / cell)), rows = Math.max(1, Math.ceil((bounds.maxZ - bounds.minZ + pad * 2) / cell));
  const blocked = new Uint8Array(cols * rows);
  const col = (x) => Math.floor((x - x0) / cell), row = (z) => Math.floor((z - z0) / cell);
  const mark = (list) => {
    for (const b of list) {
      const c0 = Math.max(0, col(b.minX - inflate + cell / 2)), c1 = Math.min(cols - 1, col(b.maxX + inflate - cell / 2));
      const r0 = Math.max(0, row(b.minZ - inflate + cell / 2)), r1 = Math.min(rows - 1, row(b.maxZ + inflate - cell / 2));
      for (let r = r0; r <= r1; r++) blocked.fill(1, r * cols + c0, r * cols + c1 + 1);
    }
  };
  mark(walls);
  for (const g of gates) {
    const disc = g.r != null, minX = disc ? g.x - g.r : g.minX, maxX = disc ? g.x + g.r : g.maxX, minZ = disc ? g.z - g.r : g.minZ, maxZ = disc ? g.z + g.r : g.maxZ;
    for (let r = Math.max(0, row(minZ)); r <= Math.min(rows - 1, row(maxZ)); r++) for (let c = Math.max(0, col(minX)); c <= Math.min(cols - 1, col(maxX)); c++) {
      const x = x0 + (c + 0.5) * cell, z = z0 + (r + 0.5) * cell;
      if (disc ? Math.hypot(x - g.x, z - g.z) <= g.r : x >= minX && x <= maxX && z >= minZ && z <= maxZ) blocked[r * cols + c] = 0;
    }
  }
  mark(things);                                                                // depois das passagens: porta não abre caminho por cima de móvel
  if (floors) {                                                                // nem para o vazio
    const on = (x, z) => floors.some((f) => x >= f.x - 0.02 && x <= f.x + f.w + 0.02 && z >= f.z - 0.02 && z <= f.z + f.d + 0.02);
    for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
      const i = r * cols + c, x = x0 + (c + 0.5) * cell, z = z0 + (r + 0.5) * cell;
      if (!blocked[i] && !(on(x, z) && on(x - inflate, z) && on(x + inflate, z) && on(x, z - inflate) && on(x, z + inflate))) blocked[i] = 1;
    }
  }
  return { x0, z0, cols, rows, cell, blocked };
}

/** As ilhas da malha (pedaços de chão livre que não se alcançam um ao outro): o rótulo de cada célula e o tamanho de cada
 *  ilha. Calculadas uma vez e guardadas na própria malha. */
export function islands(nav) {
  if (nav.islands) return nav.islands;
  const { cols, rows, blocked } = nav, label = new Int32Array(cols * rows).fill(-1), sizes = [], stack = [];
  for (let i = 0; i < cols * rows; i++) {
    if (blocked[i] || label[i] >= 0) continue;
    const id = sizes.length;
    let n = 0;
    label[i] = id;
    stack.push(i);
    while (stack.length) {                                                     // vizinhos de lado: o A* não corta quina, então é a mesma ilha dele
      const k = stack.pop(), c = k % cols, r = (k - c) / cols;
      n++;
      if (c > 0 && !blocked[k - 1] && label[k - 1] < 0) { label[k - 1] = id; stack.push(k - 1); }
      if (c < cols - 1 && !blocked[k + 1] && label[k + 1] < 0) { label[k + 1] = id; stack.push(k + 1); }
      if (r > 0 && !blocked[k - cols] && label[k - cols] < 0) { label[k - cols] = id; stack.push(k - cols); }
      if (r < rows - 1 && !blocked[k + cols] && label[k + cols] < 0) { label[k + cols] = id; stack.push(k + cols); }
    }
    sizes.push(n);
  }
  return (nav.islands = { label, sizes });
}

/** O tamanho (em células) da ilha em que (x, z) está; 0 se a célula estiver bloqueada. */
export function islandSize(nav, x, z) {
  if (!isFree(nav, x, z)) return 0;
  const I = islands(nav), c = Math.floor((x - nav.x0) / nav.cell), r = Math.floor((z - nav.z0) / nav.cell);
  return I.sizes[I.label[r * nav.cols + c]] || 0;
}

/** O lugar de ficar num cômodo ({x, z, w, d}): a célula livre mais perto do meio dele, no pedaço de chão mais bem ligado ao
 *  resto do pavimento (um canto ilhado por móveis ou muretas não serve de destino). null se ele não tiver chão livre. */
export function roomSpot(nav, room, margin = 0.3) {
  const I = islands(nav), cx = room.x + room.w / 2, cz = room.z + room.d / 2, col = (x) => Math.floor((x - nav.x0) / nav.cell), row = (z) => Math.floor((z - nav.z0) / nav.cell);
  let best = null;
  for (let r = Math.max(0, row(room.z + margin)); r <= Math.min(nav.rows - 1, row(room.z + room.d - margin)); r++) {
    for (let c = Math.max(0, col(room.x + margin)); c <= Math.min(nav.cols - 1, col(room.x + room.w - margin)); c++) {
      const i = r * nav.cols + c;
      if (nav.blocked[i]) continue;
      const size = I.sizes[I.label[i]], [x, z] = centerOf(nav, c, r), d = Math.hypot(x - cx, z - cz);
      if (!best || size > best.size || (size === best.size && d < best.d)) best = { x, z, d, size };
    }
  }
  return best ? [best.x, best.z] : null;
}

/** Dos pontos que se alcançam a partir de (ax, az), o mais perto de (bx, bz): { x, z, d } — para ir "até onde dá". */
export function nearestReachable(nav, ax, az, bx, bz) {
  const start = isFree(nav, ax, az) ? [ax, az] : nearestFree(nav, ax, az, 1.2);
  if (!start) return null;
  const I = islands(nav), c0 = Math.floor((start[0] - nav.x0) / nav.cell), r0 = Math.floor((start[1] - nav.z0) / nav.cell), id = I.label[r0 * nav.cols + c0];
  let best = null, bestD = Infinity;
  for (let i = 0; i < I.label.length; i++) {
    if (I.label[i] !== id) continue;
    const c = i % nav.cols, [x, z] = centerOf(nav, c, (i - c) / nav.cols), d = Math.hypot(x - bx, z - bz);
    if (d < bestD) { bestD = d; best = { x, z, d }; }
  }
  return best;
}

const cellOf = (nav, x, z) => [clamp(Math.floor((x - nav.x0) / nav.cell), 0, nav.cols - 1), clamp(Math.floor((z - nav.z0) / nav.cell), 0, nav.rows - 1)];
const centerOf = (nav, c, r) => [nav.x0 + (c + 0.5) * nav.cell, nav.z0 + (r + 0.5) * nav.cell];

/** A célula de (x, z) está livre (e dentro da grade)? */
export function isFree(nav, x, z) {
  const c = Math.floor((x - nav.x0) / nav.cell), r = Math.floor((z - nav.z0) / nav.cell);
  return c >= 0 && r >= 0 && c < nav.cols && r < nav.rows && !nav.blocked[r * nav.cols + c];
}

/** A célula livre mais perto de (x, z), até `reach` metros — de preferência dentro do retângulo `inside` {x, z, w, d}. */
export function nearestFree(nav, x, z, reach = 3, inside = null) {
  const [c0, r0] = cellOf(nav, x, z), span = Math.ceil(reach / nav.cell);
  let best = null, bestD = Infinity;
  for (let r = Math.max(0, r0 - span); r <= Math.min(nav.rows - 1, r0 + span); r++) for (let c = Math.max(0, c0 - span); c <= Math.min(nav.cols - 1, c0 + span); c++) {
    if (nav.blocked[r * nav.cols + c]) continue;
    const [px, pz] = centerOf(nav, c, r);
    if (inside && (px < inside.x + 0.3 || px > inside.x + inside.w - 0.3 || pz < inside.z + 0.3 || pz > inside.z + inside.d - 0.3)) continue;
    const d = Math.hypot(px - x, pz - z);
    if (d < bestD) { bestD = d; best = [px, pz]; }
  }
  return best || (inside ? nearestFree(nav, x, z, reach, null) : null);
}

export function clearLine(nav, ax, az, bx, bz) {
  const n = Math.max(1, Math.ceil(Math.hypot(bx - ax, bz - az) / (nav.cell * 0.5)));
  for (let i = 0; i <= n; i++) {
    const [c, r] = cellOf(nav, ax + ((bx - ax) * i) / n, az + ((bz - az) * i) / n);
    if (nav.blocked[r * nav.cols + c]) return false;
  }
  return true;
}

/** Caminho livre de (ax, az) até (bx, bz): A* na grade e depois "esticado" (só os pontos de virada). null se não houver. */
export function findPath(nav, ax, az, bx, bz) {
  const { cols, rows, blocked } = nav;
  const [sc, sr] = cellOf(nav, ax, az), [gc, gr] = cellOf(nav, bx, bz), start = sr * cols + sc, goal = gr * cols + gc;
  if (blocked[start] || blocked[goal]) return null;
  if (clearLine(nav, ax, az, bx, bz)) return [[ax, az], [bx, bz]];
  const cost = new Float32Array(cols * rows).fill(Infinity), from = new Int32Array(cols * rows).fill(-1), closed = new Uint8Array(cols * rows);
  const heap = [], prio = [];                                                  // monte binário de (prioridade, célula)
  const push = (p, v) => {
    let i = heap.length; heap.push(v); prio.push(p);
    while (i > 0) { const up = (i - 1) >> 1; if (prio[up] <= p) break; heap[i] = heap[up]; prio[i] = prio[up]; i = up; }
    heap[i] = v; prio[i] = p;
  };
  const pop = () => {
    const top = heap[0], v = heap.pop(), p = prio.pop(), n = heap.length;
    if (n) {
      let i = 0;
      for (;;) { let k = i * 2 + 1; if (k >= n) break; if (k + 1 < n && prio[k + 1] < prio[k]) k++; if (prio[k] >= p) break; heap[i] = heap[k]; prio[i] = prio[k]; i = k; }
      heap[i] = v; prio[i] = p;
    }
    return top;
  };
  const h = (c, r) => { const dc = Math.abs(c - gc), dr = Math.abs(r - gr); return Math.max(dc, dr) + 0.4142 * Math.min(dc, dr); };
  cost[start] = 0; push(h(sc, sr), start);
  while (heap.length) {
    const cur = pop();
    if (cur === goal) break;
    if (closed[cur]) continue;
    closed[cur] = 1;
    const c = cur % cols, r = (cur - c) / cols;
    for (let dr = -1; dr <= 1; dr++) for (let dc = -1; dc <= 1; dc++) {
      if (!dr && !dc) continue;
      const nc = c + dc, nr = r + dr;
      if (nc < 0 || nr < 0 || nc >= cols || nr >= rows) continue;
      const next = nr * cols + nc;
      if (blocked[next] || closed[next]) continue;
      if (dr && dc && (blocked[r * cols + nc] || blocked[nr * cols + c])) continue;      // não corta quina
      const g = cost[cur] + (dr && dc ? 1.4142 : 1);
      if (g < cost[next]) { cost[next] = g; from[next] = cur; push(g + h(nc, nr), next); }
    }
  }
  if (from[goal] < 0) return null;
  const cells = [];
  for (let k = goal; k !== -1; k = from[k]) cells.push(k);
  cells.reverse();
  const pts = cells.map((k) => centerOf(nav, k % cols, (k - (k % cols)) / cols));
  pts[0] = [ax, az]; pts[pts.length - 1] = [bx, bz];
  const out = [pts[0]];
  for (let i = 0; i < pts.length - 1;) {                                       // estica: de cada ponto, direto ao mais distante que se vê
    let j = pts.length - 1;
    while (j > i + 1 && !clearLine(nav, pts[i][0], pts[i][1], pts[j][0], pts[j][1])) j--;
    out.push(pts[j]);
    i = j;
  }
  return out;
}

// ---------------------------------------------------------------------------------------------- passeio de olhos
/** Percorre as paradas (uma por cômodo): anda até cada uma olhando para onde vai e, ao chegar, para e olha em volta.
 *  `stops`: [{ x, z, level, elevation, yaw?, path? ([[x, z], …] desde a parada anterior; sem ele, pula direto) }]. */
export class Tour {
  constructor(stops, { speed = 1.2, pause = 2.5, onStop = null } = {}) {
    this.stops = stops;
    this.speed = speed; this.pauseFor = pause; this.onStop = onStop;
    this.index = 0; this.phase = 'chegar'; this.t = 0; this.done = stops.length === 0;
    this.x = 0; this.z = 0; this.elevation = 0; this.level = null; this.yaw = 0; this.pitch = -0.06; this.base = 0;
    this.leg = null;
  }

  _arrive() {
    const s = this.stops[this.index];
    this.x = s.x; this.z = s.z; this.elevation = s.elevation; this.level = s.level;
    if (this.leg === null && s.yaw !== undefined) this.yaw = s.yaw;            // chegou "do nada": olha para onde quem entra olharia
    this.base = this.yaw; this.phase = 'olhar'; this.t = 0; this.leg = null;
    if (this.onStop) this.onStop(this.index);
  }

  _depart() {
    this.index += 1;
    if (this.index >= this.stops.length) { this.done = true; return; }
    const s = this.stops[this.index], path = s.path && s.path.length > 1 && s.level === this.level ? s.path : null;
    if (!path) { this._arrive(); return; }                                     // outro pavimento ou sem caminho: corta para lá
    const lens = [0];
    for (let i = 1; i < path.length; i++) lens.push(lens[i - 1] + Math.hypot(path[i][0] - path[i - 1][0], path[i][1] - path[i - 1][1]));
    this.leg = { path, lens, total: lens[lens.length - 1], s: 0 };
    this.phase = 'virar';                                                      // primeiro vira para a saída, depois anda: ninguém anda de costas
  }

  _at(s) {
    const { path, lens } = this.leg;
    let i = 1;
    while (i < lens.length - 1 && lens[i] < s) i++;
    const span = lens[i] - lens[i - 1] || 1, k = clamp((s - lens[i - 1]) / span, 0, 1);
    return [path[i - 1][0] + (path[i][0] - path[i - 1][0]) * k, path[i - 1][1] + (path[i][1] - path[i - 1][1]) * k];
  }

  /** Avança `dt` segundos. Devolve false quando o passeio terminou. */
  update(dt) {
    if (this.done) return false;
    if (this.phase === 'chegar') this._arrive();
    else if (this.phase === 'olhar') {
      this.t += dt;
      const k = clamp(this.t / this.pauseFor, 0, 1), ease = k * k * (3 - 2 * k);
      this.yaw = this.base + Math.sin(ease * Math.PI * 2) * 0.62;              // um olhar para a esquerda, outro para a direita, e volta
      if (this.t >= this.pauseFor) { this.yaw = this.base; this._depart(); }
    } else if (this.phase === 'virar') {
      const [ax, az] = this._at(Math.min(this.leg.total, 0.7)), left = turnTo(this.yaw, yawOf(ax - this.x, az - this.z));
      this.yaw += Math.sign(left) * Math.min(Math.abs(left), (0.5 + Math.abs(left) * 1.6) * dt);
      if (Math.abs(left) < 0.3) this.phase = 'andar';
    } else {
      const leg = this.leg;
      // sai e chega devagar, anda no meio
      const ramp = Math.min(1, (leg.s + 0.15) / 0.6, (leg.total - leg.s + 0.1) / 0.5);
      leg.s = Math.min(leg.total, leg.s + this.speed * Math.max(0.25, ramp) * dt);
      [this.x, this.z] = this._at(leg.s);
      const [ax, az] = this._at(Math.min(leg.total, leg.s + 0.7));             // olha um pouco à frente: a curva começa antes da quina
      if (Math.hypot(ax - this.x, az - this.z) > 0.05) this.yaw += turnTo(this.yaw, yawOf(ax - this.x, az - this.z)) * (1 - Math.exp(-dt * 3.2));
      if (leg.s >= leg.total - 1e-4) this._arrive();
    }
    return !this.done;
  }
}

// ---------------------------------------------------------------------------------------------- passeio do Bip
/** O passeio que o Bip conduz (vista de personagem): ele anda de parada em parada pelo caminho de verdade — portas, escadas —
 *  e em cada uma para enquanto a câmera olha o cômodo em volta dele (`look`, o giro extra da câmera). `go(stop)` manda o Bip
 *  andar e devolve o tamanho do caminho (null: não há caminho); `cut(stop)` o põe direto lá. */
export class Guide {
  constructor(stops, { pause = 2.6, speed = 1.7, onStop = null } = {}) {
    this.stops = stops;
    this.pauseFor = pause; this.speed = speed; this.onStop = onStop;
    this.index = 0; this.phase = 'chegar'; this.t = 0; this.limit = 0; this.look = 0; this.done = stops.length === 0;
  }

  /** Avança `dt` segundos com quem anda (`walker`). Devolve false quando o passeio terminou. */
  update(dt, walker, go, cut) {
    if (this.done) return false;
    if (this.phase === 'chegar') { cut(this.stops[0]); this._arrive(); }
    else if (this.phase === 'ir') {
      this.t += dt;
      const s = this.stops[this.index];
      if (!walker.route && !walker.rail) {
        // o caminho emperrou no meio, ou só ia até onde dava (a parada ficou ilhada): o resto é corte — quem chega de verdade
        // para a centímetros dela
        if (walker.level !== s.level || Math.hypot(walker.x - s.x, walker.z - s.z) > 0.3) cut(s);
        this._arrive();
      } else if (this.t > this.limit) { cut(s); this._arrive(); }
    } else {
      this.t += dt;
      const k = clamp(this.t / this.pauseFor, 0, 1), ease = k * k * (3 - 2 * k);
      this.look = Math.sin(ease * Math.PI * 2) * 0.55;                         // a câmera olha para um lado, para o outro, e volta
      if (this.t >= this.pauseFor) { this.look = 0; this._depart(go, cut); }
    }
    return !this.done;
  }

  _arrive() {
    this.phase = 'olhar';
    this.t = 0;
    if (this.onStop) this.onStop(this.index);
  }

  _depart(go, cut) {
    this.index += 1;
    if (this.index >= this.stops.length) { this.done = true; return; }
    const s = this.stops[this.index], len = go(s, this.speed);
    if (len == null) { cut(s); this._arrive(); return; }                       // outro pavimento sem escada que leve lá: corta
    this.phase = 'ir';
    this.t = 0;
    this.limit = len / (this.speed * 0.5) + 6;
  }
}
