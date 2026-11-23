/* Casa 3D — decoração, luz e itens gerais: tapete, cortina, quadro, espelho, relógio, luminárias, ventiladores, planta, vaso,
 * escada, pilar, mureta, cantinho do pet, o próprio Bip e o objeto genérico. O contrato dos construtores está no topo de estar.js.
 *
 * Três formas que o kit não tem moram aqui (sempre com os materiais e a sombra do kit):
 *   sculptor()  malha livre de sombreado liso — as pregas da cortina e as folhas das plantas;
 *   softBox()   a caixa arredondada do kit com mais gomos nos cantos — a cabeça do Bip, que se vê de perto;
 *   bundle()    funde miudezas por material (franjas, lâminas, balaústres) para não virarem centenas de malhas.
 */
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
import { THREE, ball, box, cyl, extrude, grp, lathe, lightness, mat, mix, rbox, shade, shadow, slab, tag, torus, tube } from '../kit.js';

const TAU = Math.PI * 2, HALF = Math.PI / 2, GOLDEN = 2.39996;            // GOLDEN: o ângulo que espalha folhas sem repetir direção
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const lerp = (a, b, t) => a + (b - a) * t;
const pick = (rnd, list) => list[Math.min(list.length - 1, Math.floor(rnd() * list.length))];
const GRAPHITE = '#2b2c2f', BRASS = '#b8935a', STEEL = '#b9bcc0', LINEN = '#f1ede4', OAK = '#c9a473', WALNUT = '#8b6844', PAPER = '#f3eee2';

// ---------------------------------------------------------------------------------------------- auxiliares
/** As pistas de variante de um item (material, rótulo e detalhes juntos), em minúsculas e sem acento. */
function hintOf(it) {
  return `${it.material || ''} ${it.label || ''} ${it.details || ''}`.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');
}

/** A cor é de madeira (mel, caramelo, marrom)? Branco, cinza, preto e cor viva são laca ou metal. */
function woody(color) {
  const n = parseInt(color.slice(1), 16), r = n >> 16, g = (n >> 8) & 255, b = n & 255;
  const max = Math.max(r, g, b), min = Math.min(r, g, b);
  if (max !== r || g < b || max === min) return false;
  const l = (max + min) / 510, s = (max - min) / (255 - Math.abs(max + min - 255)), hue = (60 * (g - b)) / (max - min);
  return hue >= 15 && hue <= 48 && s >= 0.15 && s <= 0.6 && l >= 0.1 && l <= 0.72;
}
/** Luminosidade de uma cor como o olho a vê (0 = preto, 1 = branco). A `lightness` do kit mede a luz linear, onde o cinza médio vale 0,2. */
const lum = (color) => lightness(color) ** (1 / 2.2);
/** Escurece (k < 1) ou clareia (k > 1) pelo que o olho vê: `shade` do kit conta em luz linear, e metade da luz ainda parece 73% do tom. */
const dim = (color, k) => shade(color, k ** 2.2);
/** Madeira com veios ou laca lisa, conforme a cor pedida. */
const finish = (color, rough = 0.45) => (woody(color) ? mat.wood(color) : mat.paint(color, rough));
/** Ferragem (varão, haste, estrutura) na cor pedida: madeira se a cor é de madeira, metal no resto. */
const hardware = (color, rough = 0.42) => (woody(color) ? mat.wood(color) : mat.metal(color, rough));

/** Cilindro deitado, centrado em (x, y, z): ao longo de X ('x') ou de Z ('z', a ponta `rTop` para +Z). */
function rod(r, len, material, x, y, z, axis = 'x', o = {}) {
  const m = cyl(r, len, material, 0, 0, 0, o);
  if (axis === 'x') m.rotation.z = -HALF;
  else m.rotation.x = HALF;
  m.position.set(x, y, z);
  return m;
}

/** Disco (ou elipse rx × ry) em pé, de frente para +Z, centrado em (x, y, z): mostradores, espelhos, sóis de quadro. */
function disc(rx, ry, t, material, x, y, z, seg = 40) {
  const m = cyl(1, t, material, 0, 0, 0, { seg });
  m.rotation.x = HALF;
  m.scale.set(rx, 1, ry);                                                   // depois do giro, o Z da malha é o Y do mundo
  m.position.set(x, y, z);
  return m;
}

/** Aponta o eixo Y de uma malha de `a` para `b` e a centra entre os dois (o X da malha continua horizontal). */
function aim(m, a, b) {
  const dx = b[0] - a[0], dy = b[1] - a[1], dz = b[2] - a[2], len = Math.hypot(dx, dy, dz) || 1e-3;
  m.position.set((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2);
  m.rotation.set(Math.acos(clamp(dy / len, -1, 1)), Math.atan2(dx, dz), 0, 'YXZ');
  return m;
}
const span = (a, b) => Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]);
/** Barra redonda entre dois pontos; `o.rTop` afina a ponta de `b`. */
function stick(a, b, r, material, o = {}) {
  return aim(cyl(r, span(a, b), material, 0, 0, 0, { seg: 10, ...o }), a, b);
}
/** Sarrafo de cantos arredondados entre dois pontos: `wide` na horizontal, `thick` no plano em que ele inclina. */
function beam(a, b, wide, thick, material, r = 0.006) {
  return aim(rbox(wide, span(a, b), thick, material, 0, 0, 0, r), a, b);
}

/** Losango deitado, com as meias diagonais hx (em X) e hz (em Z) e a base em y. */
function diamond(hx, hz, t, material, x, y, z) {
  const m = box(Math.SQRT2, t, Math.SQRT2, material);
  m.rotation.y = Math.PI / 4;
  const g = grp(m);
  g.scale.set(hx, 1, hz);
  g.position.set(x, y, z);
  return g;
}

/** A caixa arredondada do kit com `seg` gomos por canto (o kit usa 3): para peças grandes e bem redondas vistas de perto. */
function softBox(w, h, d, material, x = 0, y = 0, z = 0, r = 0.02, seg = 6) {
  w = Math.max(2e-3, w); h = Math.max(2e-3, h); d = Math.max(2e-3, d);
  const radius = Math.max(5e-4, Math.min(r, w / 2 - 5e-4, h / 2 - 5e-4, d / 2 - 5e-4));
  const m = shadow(new THREE.Mesh(new RoundedBoxGeometry(w, h, d, seg, radius), material));
  m.position.set(x, y + h / 2, z);
  return m;
}

/** Caixa de quinas boleadas com um gomo só por canto: seis vezes mais leve que `rbox`, para as peças miúdas que se repetem
 *  (degraus, ripas, molduras) — o raio é pequeno e o sombreado liso faz o resto. */
const chamfer = (w, h, d, material, x = 0, y = 0, z = 0, r = 0.004) => softBox(w, h, d, material, x, y, z, r, 1);

/** Argola fina em pé no plano YZ (o furo olha para X), centrada em (x, y, z): um toro de poucos lados, para as que vêm às dúzias. */
function hoop(R, r, material, x, y, z, seg = 12) {
  const profile = [];
  for (let i = 0; i <= 6; i++) { const a = (i / 6) * TAU; profile.push([R - r * Math.cos(a), r * Math.sin(a)]); }
  const m = lathe(profile, material, x, y, z, seg);
  m.rotation.z = HALF;
  return m;
}

/** Perfil de torno alisado: uma curva suave pelos pontos [raio, altura] dados, com `sub` trechos entre cada dois, para o contorno
 *  não sair facetado. O ponto que traz um terceiro valor é um vinco: a curva quebra ali e a aresta fica viva (dois pontos seguidos
 *  ligados por vincos dão uma reta). A curva nunca passa do maior raio nem das alturas dos pontos de cada trecho. */
function turned(profile, sub = 4) {
  const out = [];
  let run = [];
  const flush = () => {
    if (run.length > 2) {
      const rMax = Math.max(...run.map((p) => p[0])), yMin = Math.min(...run.map((p) => p[1])), yMax = Math.max(...run.map((p) => p[1]));
      const curve = new THREE.SplineCurve(run.map((p) => new THREE.Vector2(p[0], p[1])));
      for (const p of curve.getPoints((run.length - 1) * sub)) out.push([clamp(p.x, 0, rMax), clamp(p.y, yMin, yMax)]);
    } else if (run.length === 2 || !out.length) for (const p of run) out.push([p[0], p[1]]);
    run = [];
  };
  profile.forEach((p, i) => {
    run.push(p);
    if (p[2] && i > 0 && i < profile.length - 1) { flush(); run.push(p); }                          // o vinco fecha um trecho e abre o seguinte no mesmo ponto
  });
  flush();
  return out;
}

/** Funde várias peças do kit que usam o mesmo material numa malha só. Como nas formas do kit, a malha fica no centro do conjunto. */
function fuse(parts, material) {
  const geos = [];
  let first = null;
  for (const part of parts) {
    part.updateMatrixWorld(true);
    part.traverse((o) => {
      if (!o.isMesh) return;
      first = first || o;
      geos.push((o.geometry.index ? o.geometry.toNonIndexed() : o.geometry.clone()).applyMatrix4(o.matrixWorld));   // caixas vêm indexadas; rbox não
    });
  }
  if (!first) return grp();
  const geo = mergeGeometries(geos), center = new THREE.Vector3();
  geo.computeBoundingBox();
  geo.boundingBox.getCenter(center);
  geo.translate(-center.x, -center.y, -center.z);
  const mesh = shadow(new THREE.Mesh(geo, material || first.material));
  mesh.position.copy(center);
  return mesh;
}

/** Junta peças soltas e, no fim, devolve uma malha fundida por material. */
function bundle() {
  const byMaterial = new Map();
  const api = {
    add(...parts) {
      for (const part of parts.flat()) {
        if (!part) continue;
        part.updateMatrixWorld(true);
        part.traverse((o) => {
          if (!o.isMesh) return;
          if (!byMaterial.has(o.material)) byMaterial.set(o.material, []);
          byMaterial.get(o.material).push(o);
        });
      }
      return api;
    },
    build: () => [...byMaterial.entries()].map(([material, list]) => fuse(list, material)),
    /** Põe as malhas fundidas em `target` (não faz nada se não juntou nenhuma peça). */
    into(target) {
      for (const mesh of api.build()) target.add(mesh);
      return target;
    },
  };
  return api;
}

/** Malha livre: costura fileiras de pontos de várias peças (folhas, panos) numa geometria só, de sombreado liso. */
function sculptor() {
  const pos = [], uv = [], idx = [];
  const api = {
    /** `rows` = fileiras de pontos [x, y, z], todas do mesmo tamanho. A face olha para (ao longo da fileira) × (para a fileira seguinte). */
    rows(rows, flip = false, uvOf = null) {
      const base = pos.length / 3, k = rows[0].length;
      rows.forEach((row, j) => row.forEach((p, i) => {
        pos.push(p[0], p[1], p[2]);
        if (uvOf) uv.push(...uvOf(p));
        else uv.push(i / Math.max(1, k - 1), j / Math.max(1, rows.length - 1));
      }));
      for (let j = 0; j < rows.length - 1; j++) for (let i = 0; i < k - 1; i++) {
        const a = base + j * k + i, b = a + 1, c = a + k, e = c + 1;
        if (flip) idx.push(a, c, b, b, c, e);
        else idx.push(a, b, c, b, e, c);
      }
      return api;
    },
    get empty() { return idx.length === 0; },
    mesh(material) {
      const geo = new THREE.BufferGeometry();
      geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
      geo.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
      geo.setIndex(idx);
      geo.computeVertexNormals();
      return shadow(new THREE.Mesh(geo, material));
    },
  };
  return api;
}

/** Cúpula de luminária (tronco de cone oco) centrada em (x, y, z): a parede dobra para dentro e o tecido aparece dos dois lados. */
function lampshade(rb, rt, hh, material, x, y, z) {
  const t = Math.min(0.004, rb * 0.06);
  return lathe([[rb, -hh / 2], [rt, hh / 2], [rt - t, hh / 2], [rb - t, -hh / 2], [rb, -hh / 2]], material, x, y, z, 40);
}

/** Meia esfera oca virada para baixo (pendente, luminária de arco): casca por fora e o lado de dentro noutra cor. O topo fica em y. */
function dome(r, hh, outer, inner, x, y, z) {
  const curve = [[1, 0], [0.97, 0.3], [0.86, 0.58], [0.66, 0.82], [0.36, 0.96], [0.12, 1]];
  const shell = lathe(turned(curve.map(([pr, py]) => [pr * r, py * hh]).concat([[0, hh]]), 3), outer, x, y - hh, z, 36);
  const lining = lathe(turned(curve.slice().reverse().map(([pr, py]) => [pr * r * 0.97, py * hh * 0.97]), 3), inner, x, y - hh, z, 36);   // de dentro para a borda: é a face côncava que aparece
  return grp(shell, lining);
}

// ---------------------------------------------------------------------------------------------- tapete
const RUGS = [['#d8cdb8', '#a8937a'], ['#cdbb9f', '#7d6a55'], ['#aab7b8', '#5f6f76'], ['#cfa98f', '#8a5743'], ['#e3ddd0', '#b3a58d'], ['#98a593', '#55645a']];

/** Tapete redondo (ou oval): borda, campo e um desenho de anéis ou de pétalas. */
function roundRug(it, m) {
  const { w, d, h, rnd } = it, round = grp(), bits = bundle();
  const t1 = h * 0.82, y1 = t1 * 0.9, tp = h - y1, style = rnd();
  const band = (r1, r0, material) => lathe([[r1, 0], [r1, tp], [r0, tp], [r0, 0]], material, 0, y1, 0, 56);
  round.add(cyl(1, h * 0.6, m.edge, 0, 0, 0, { seg: 56 }));                                        // base: é a borda que aparece em volta
  round.add(cyl(0.9, t1, m.field, 0, 0, 0, { seg: 56 }));                                          // campo
  if (style < 0.4) {                                                                               // anéis
    round.add(band(0.76, 0.69, m.pale), band(0.52, 0.48, m.tone), cyl(0.22, tp, m.tone, 0, y1, 0, { seg: 32 }));
  } else if (style < 0.75) {                                                                       // pétalas em volta de um miolo
    const n = 10 + Math.floor(rnd() * 3) * 2;
    for (let i = 0; i < n; i++) {
      const a = (i / n) * TAU;
      bits.add(cyl(0.105, tp * 0.6, i % 2 ? m.tone : m.pale, Math.cos(a) * 0.62, y1, Math.sin(a) * 0.62, { seg: 20 }));
    }
    bits.add(cyl(0.3, tp * 0.6, m.pale, 0, y1, 0, { seg: 32 }), cyl(0.15, tp, m.edge, 0, y1, 0, { seg: 24 }));
    bits.into(round);
  } else round.add(cyl(0.66, tp * 0.5, m.pale, 0, y1, 0, { seg: 48 }), band(0.8, 0.76, m.tone));  // liso, com um miolo mais claro
  round.scale.set(w / 2, 1, d / 2);
  return grp(round);
}

/** Tapete retangular. As franjas ficam nas pontas do comprimento (o lado maior), seja ele X ou Z. */
function flatRug(it, m, hint, doormat) {
  const { w, d, h, rnd } = it;
  const long = w >= d, W = long ? w : d, D = long ? d : w;                                         // W = comprimento, D = largura
  const rug = grp(), bits = bundle();
  const runner = /passadeira|corredor/.test(hint) || W > D * 2.6;
  const style = doormat ? 'capacho' : /felpud|shaggy|peludo|pelo alto|liso\b/.test(hint) ? 'liso' : /listr/.test(hint) ? 'listras' : runner ? 'passadeira'
    : /marroquin|losang|geometric|trelic/.test(hint) ? 'trelica' : /persa|oriental|classic|medalh|arabesc/.test(hint) ? 'moldura'
      : pick(rnd, ['moldura', 'moldura', 'listras', 'trelica', 'liso']);
  const fringe = style === 'liso' || style === 'capacho' ? 0 : clamp(W * 0.025, 0.008, 0.05);
  const L = W - 2 * fringe, t0 = h * 0.6, t1 = h * 0.82, y1 = t1 * 0.9, tp = h - y1;               // tp = espessura do desenho, pousado no campo
  const b = style === 'listras' ? Math.min(0.004, D * 0.02) : clamp(D * 0.075, 0.01, 0.14);        // largura da borda
  const a = L / 2 - b, c = D / 2 - b;                                                              // metade do campo
  if (style === 'liso') {                                                                          // felpudo: só duas alturas de pelo, tom sobre tom
    rug.add(slab(L, D, h * 0.72, m.field, 0, 0, 0, h * 0.3), slab(2 * a, 2 * c, h, m.pale, 0, 0, 0, h * 0.4));
  } else if (style === 'capacho') {                                                                // capacho: fibra de coco na moldura de borracha
    rug.add(slab(L, D, t0, m.edge, 0, 0, 0, t0 * 0.4), slab(2 * a, 2 * c, h * 0.9, m.field, 0, 0, 0, 0.002));
    rug.add(box(a * 1.1, h * 0.1, c * 0.34, m.pale, 0, h * 0.9, 0));                               // a faixa clara do "bem-vindo"
    for (const s of [-1, 1]) rug.add(box(a * 1.5, h * 0.1, c * 0.07, m.tone, 0, h * 0.9, s * c * 0.62));
  } else {
    rug.add(slab(L, D, t0, m.edge, 0, 0, 0, t0 * 0.4), slab(2 * a, 2 * c, t1, m.field, 0, 0, 0, 0.002));
    if (style === 'moldura') {                                                                     // filete em volta e um medalhão de losangos no meio
      const o = b * 0.7, lw = clamp(b * 0.22, 0.005, 0.03);
      for (const s of [-1, 1]) {
        bits.add(box(2 * (a - o), tp, lw, m.pale, 0, y1, s * (c - o - lw / 2)));
        bits.add(box(lw, tp, 2 * (c - o - lw), m.pale, s * (a - o - lw / 2), y1, 0));
      }
      const hz = (c - o) * 0.62, hx = Math.min((a - o) * 0.62, hz * 1.7);
      bits.add(diamond(hx, hz, tp * 0.34, m.tone, 0, y1, 0), diamond(hx * 0.64, hz * 0.64, tp * 0.67, m.pale, 0, y1, 0), diamond(hx * 0.3, hz * 0.3, tp, m.edge, 0, y1, 0));
      const cx = (a - o + hx) / 2, cs = Math.min((a - o - hx) * 0.36, hz * 0.3);                   // dois losangos pequenos, um em cada ponta
      if (cs > 0.02) for (const s of [-1, 1]) bits.add(diamond(cs, cs, tp, m.tone, s * cx, y1, 0));
    } else if (style === 'listras') {                                                              // faixas atravessadas, cada uma com dois filetes
      const n = clamp(Math.round(L / 0.34), 3, 14), unit = (2 * a) / n;
      for (let i = 0; i < n; i++) {
        const x = -a + unit * (i + 0.5), wide = unit * (0.32 + rnd() * 0.16);
        bits.add(box(wide, tp, 2 * c, i % 2 ? m.tone : m.edge, x, y1, 0));
        for (const s of [-1, 1]) bits.add(box(unit * 0.05, tp, 2 * c, m.pale, x + s * (wide / 2 + unit * 0.09), y1, 0));
      }
    } else if (style === 'trelica') {                                                              // treliça de losangos, à marroquina
      const step = clamp(D / 3.2, 0.1, 0.42), lw = clamp(step * 0.07, 0.006, 0.022), reach = Math.ceil((a + c) / step);
      for (const dir of [-1, 1]) for (let k = -reach; k <= reach; k++) {
        const q = (k + 0.5) * step, x0 = Math.max(-a, q - c), x1 = Math.min(a, q + c);             // a reta z = ±(x − q), cortada no campo
        if (x1 - x0 < lw * 3) continue;
        const line = box((x1 - x0) * Math.SQRT2, tp, lw, m.edge, (x0 + x1) / 2, y1, dir * ((x0 + x1) / 2 - q));
        line.rotation.y = (-dir * Math.PI) / 4;
        bits.add(line);
      }
    } else {                                                                                       // passadeira: filetes ao comprido e uma fila de losangos
      const lw = clamp(c * 0.07, 0.004, 0.02);
      for (const s of [-1, 1]) for (const k of [0.86, 0.68]) bits.add(box(2 * a, tp, lw, k > 0.8 ? m.edge : m.pale, 0, y1, s * c * k));
      const hz = c * 0.44, n = Math.max(1, Math.round((2 * a) / (hz * 3.4))), step = (2 * a) / n;
      for (let i = 0; i < n; i++) bits.add(diamond(Math.min(hz * 1.25, step * 0.42), hz, tp, i % 2 ? m.pale : m.tone, -a + step * (i + 0.5), y1, 0));
    }
  }
  if (fringe) {                                                                                    // franjas: um fio a cada dois dedos
    const n = Math.max(4, Math.round(D / 0.024)), step = (D - 0.008) / n;
    for (const s of [-1, 1]) for (let i = 0; i < n; i++) {
      bits.add(box(fringe * 1.1, h * 0.3, step * 0.55, m.yarn, s * (L / 2 + fringe * 0.45), 0, -D / 2 + 0.004 + step * (i + 0.5)));
    }
  }
  bits.into(rug);
  if (!long) rug.rotation.y = HALF;
  return grp(rug);
}

// ---------------------------------------------------------------------------------------------- cortina
/** Persiana: de lâminas horizontais ou, com `roller`, de rolo (uma tela só, com a barra embaixo). Fica presa na parede (z = −d/2). */
function blind(it, hint, roller) {
  const { w, d, h } = it, g = grp(), bits = bundle();
  const c = it.color || (roller ? '#dcd6c8' : '#eceae4');
  const rail = it.color2 ? hardware(it.color2) : woody(c) ? mat.wood(dim(c, 0.9)) : mat.paint(lum(c) > 0.5 ? '#f4f2ec' : dim(c, 0.8), 0.4);
  const hd = Math.max(d * 0.8, Math.min(0.02, d)), hh = clamp(h * 0.022, 0.012, 0.05), zc = -d / 2 + hd / 2;   // trilho de cima: fundo e altura
  g.add(chamfer(w, hh, hd, rail, 0, h - hh, zc, 0.005));
  const yb = clamp(h * 0.03, 0.008, 0.08), bar = clamp(h * 0.01, 0.006, 0.024);                                    // a barra de baixo fica a yb do pé
  if (roller) {
    const cloth = mat.fabric(c), zf = zc + hd * 0.2;
    g.add(box(w - 0.02, h - hh - yb, 0.003, cloth, 0, yb, zf));
    if (/romana/.test(hint)) {                                                                                     // romana: varetas que marcam as dobras
      const n = clamp(Math.round((h - hh - yb) / 0.28), 2, 12), cloth2 = mat.fabric(dim(c, 0.9));
      for (let i = 1; i < n; i++) bits.add(chamfer(w - 0.02, 0.012, 0.012, cloth2, 0, yb + ((h - hh - yb) * i) / n, zf + 0.004, 0.004));
    }
    g.add(chamfer(w - 0.012, bar * 1.3, Math.min(0.016, hd * 0.4), rail, 0, yb - bar * 0.3, zf, 0.004));
    const xc = w / 2 - Math.min(0.02, w * 0.03), len = (h - hh) * 0.55, bead = mat.metal(STEEL, 0.3);              // a correntinha de subir e descer
    for (const s of [-1, 1]) bits.add(cyl(0.0022, len, bead, xc + s * 0.006, h - hh - len, zc + hd * 0.42, { seg: 6 }));
    bits.add(ball(0.007, bead, xc, h - hh - len, zc + hd * 0.42, { seg: 8 }));
  } else {
    const slat = woody(c) ? mat.wood(c) : mat.paint(c, 0.38);
    const sd = hd * 0.86, top = h - hh - 0.004, room = top - yb - bar;                                             // lâminas: do trilho à barra
    const n = clamp(Math.floor(room / (sd * 0.82)), 2, 90), pitch = room / n;
    for (let i = 0; i < n; i++) {
      const blade = box(w - 0.012, 0.0025, sd, slat, 0, 0, 0);
      blade.position.set(0, top - pitch * (i + 0.5), zc);
      blade.rotation.x = 0.52;                                                                                     // entreabertas: de cima se vê a fileira
      bits.add(blade);
    }
    g.add(chamfer(w - 0.006, bar, sd * 0.8, rail, 0, yb, zc, 0.003));
    const cord = mat.fabric(dim(c, 0.86)), xs = w > 1.3 ? [-1, 0, 1] : [-1, 1], xo = w / 2 - Math.max(0.05, w * 0.12);
    for (const k of xs) for (const s of [-1, 1]) bits.add(box(0.012, room + 0.004, 0.0015, cord, k * xo, yb + bar, zc + s * sd * 0.42));   // as fitas que seguram as lâminas
    const wand = Math.min(0.9, room * 0.45), grey = mat.plastic('#d9d6cf', 0.4);
    bits.add(cyl(0.004, wand, grey, -w / 2 + Math.min(0.06, w * 0.1), top - wand, zc + hd * 0.46, { seg: 8 }));    // o bastão que gira as lâminas
  }
  bits.into(g);
  return g;
}

// ---------------------------------------------------------------------------------------------- quadro
const ART = [['#d98a4e', '#27415f'], ['#c0785a', '#e5c04b'], ['#5f8f5b', '#e9c46a'], ['#7fa7b8', '#e0863a'], ['#b5523b', '#2f3e55'], ['#8798a8', '#d3a45c']];
const FRAMES = ['#1f1f22', '#f1ede4', '#b08a5e', '#6b4a34', '#1f1f22'];
const PHOTOS = [['#bcd3de', '#7f9a6b'], ['#f0d9b0', '#c98a5a'], ['#cfd8c4', '#5f7f8c'], ['#e9c9b8', '#8a6d5a'], ['#c8d6e6', '#d9b98a'], ['#e6dcc6', '#6f8f6a']];

/** A "tela" de um quadro: um retângulo aw × ah centrado em (cx, cy) no plano z0, onde as formas se empilham em camadas finas
 *  (cada camada um pouco à frente da anterior, para duas formas nunca disputarem o mesmo plano). */
function canvasOf(cx, cy, aw, ah, z0, e) {
  const parts = [];
  const zOf = (layer) => z0 + layer * e + e / 2;
  return {
    aw, ah, parts,
    plate: (wd, ht, x, y, layer, material) => parts.push(box(wd, ht, e, material, cx + x, cy + y - ht / 2, zOf(layer))),
    dot: (r, x, y, layer, material) => parts.push(disc(r, r, e, material, cx + x, cy + y, zOf(layer), 32)),
    poly: (points, layer, material) => parts.push(extrude(points.map((p) => [cx + p[0], cy + p[1]]), e, material, 0, 0, zOf(layer))),
  };
}
const ink = (color) => mat.paint(color, 0.85);                                                     // tinta fosca

/** Campos de cor empilhados, à moda de Rothko. */
function artBlocks(cv, t, rnd) {
  cv.plate(cv.aw, cv.ah, 0, 0, 0, ink(t.bg));
  const parts = rnd() < 0.5 ? [[0.5, t.c1], [0.3, t.c2]] : [[0.36, t.c1], [0.2, t.mid], [0.24, t.c2]];
  const gap = cv.ah * 0.05;
  let y = cv.ah / 2 - gap * 1.4;
  for (const [f, color] of parts) {
    const bh = cv.ah * f;
    cv.plate(cv.aw * (0.76 + rnd() * 0.1), bh, 0, y - bh / 2, 1, ink(color));
    y -= bh + gap;
  }
}

/** Arcos concêntricos (o "arco-íris" de quarto e de sala) e um sol pequeno. */
function artArches(cv, t) {
  cv.plate(cv.aw, cv.ah, 0, 0, 0, ink(t.bg));
  const R = Math.min(cv.aw * 0.4, cv.ah * 0.5), y0 = -cv.ah * 0.4, yc = y0 + Math.max(cv.ah * 0.14, cv.ah * 0.74 - R);
  [t.c1, t.mid, t.c2, t.dark].forEach((color, i) => {
    const ro = R * (1 - i * 0.24), ri = ro - R * 0.16, pts = [[-ro, y0]];
    for (let k = 0; k <= 14; k++) { const a = Math.PI * (1 - k / 14); pts.push([Math.cos(a) * ro, yc + Math.sin(a) * ro]); }
    pts.push([ro, y0], [ri, y0]);
    for (let k = 0; k <= 14; k++) { const a = (Math.PI * k) / 14; pts.push([Math.cos(a) * ri, yc + Math.sin(a) * ri]); }
    pts.push([-ri, y0]);
    cv.poly(pts, 1, ink(color));
  });
  if (cv.aw > R * 2.5) cv.dot(Math.min(cv.aw, cv.ah) * 0.07, cv.aw * 0.36, cv.ah * 0.3, 1, ink(t.c2));
}

/** Paisagem mínima: céu, sol e três serras, da mais longe (clara) à mais perto (escura). */
function artHorizon(cv, t, rnd) {
  cv.plate(cv.aw, cv.ah, 0, 0, 0, ink(mix(t.c1, '#f6efe0', 0.78)));
  cv.dot(Math.min(cv.aw, cv.ah) * 0.13, cv.aw * (rnd() < 0.5 ? -0.2 : 0.22), cv.ah * 0.2, 1, ink(t.c2));
  const tones = [mix(t.c1, '#f6efe0', 0.45), t.c1, dim(t.c1, 0.66)];
  tones.forEach((color, i) => {
    const base = cv.ah * (0.02 - i * 0.17), amp = cv.ah * (0.13 - i * 0.025), f = 1.2 + i * 0.9 + rnd(), ph = rnd() * TAU, pts = [[-cv.aw / 2, -cv.ah / 2]];
    for (let k = 0; k <= 22; k++) { const u = k / 22; pts.push([(u - 0.5) * cv.aw, base + amp * (Math.sin(u * f * Math.PI + ph) * 0.7 + Math.sin(u * f * 2.3 * Math.PI + ph * 1.7) * 0.3)]); }
    pts.push([cv.aw / 2, -cv.ah / 2]);
    cv.poly(pts, 2 + i, ink(color));
  });
}

/** Composição de formas soltas: um círculo grande, um meio círculo, uma faixa e um ponto. */
function artShapes(cv, t, rnd) {
  cv.plate(cv.aw, cv.ah, 0, 0, 0, ink(t.bg));
  const u = Math.min(cv.aw, cv.ah), s = rnd() < 0.5 ? -1 : 1;
  cv.plate(cv.aw * 0.12, cv.ah * 0.7, s * cv.aw * 0.3, -cv.ah * 0.04, 1, ink(t.dark));
  cv.dot(u * 0.27, -s * cv.aw * 0.12, cv.ah * 0.12, 2, ink(t.c1));
  const r = u * 0.24, cx = s * cv.aw * 0.08, cy = -cv.ah * 0.3, half = [];
  for (let k = 0; k <= 16; k++) { const a = (Math.PI * k) / 16; half.push([cx + Math.cos(a) * r, cy + Math.sin(a) * r]); }
  cv.poly(half, 3, ink(t.c2));
  cv.dot(u * 0.055, -s * cv.aw * 0.3, -cv.ah * 0.28, 1, ink(t.mid));
}

/** Pôster de foguete: céu, estrelas, um planeta e o foguete subindo de lado. */
function artRocket(cv, t, rnd) {
  cv.plate(cv.aw, cv.ah, 0, 0, 0, ink(t.c1));
  const u = Math.min(cv.aw, cv.ah), pale = ink('#f3eee2');
  for (let i = 0; i < 9; i++) { const s = u * (0.012 + rnd() * 0.012); cv.plate(s, s, (rnd() - 0.5) * cv.aw * 0.86, (rnd() - 0.5) * cv.ah * 0.86, 1, pale); }
  cv.dot(u * 0.12, -cv.aw * 0.26, cv.ah * 0.27, 1, ink(mix(t.c1, '#f3eee2', 0.4)));
  const tilt = -0.42, cs = Math.cos(tilt), sn = Math.sin(tilt), L = u * 0.52, B = L * 0.3;          // comprimento e largura do corpo
  const T = (p) => [cv.aw * 0.06 + p[0] * cs - p[1] * sn, -cv.ah * 0.02 + p[0] * sn + p[1] * cs];
  const body = [];
  for (let k = 0; k <= 10; k++) { const a = (k / 10) * HALF; body.push([B / 2 * Math.cos(a), L * 0.1 + L * 0.4 * Math.sin(a)]); }
  for (let k = 10; k >= 0; k--) { const a = (k / 10) * HALF; body.push([-B / 2 * Math.cos(a), L * 0.1 + L * 0.4 * Math.sin(a)]); }
  body.push([-B / 2, -L * 0.36], [B / 2, -L * 0.36]);
  cv.poly([[0, -L * 0.3], [B * 0.36, -L * 0.52], [0, -L * 0.82], [-B * 0.36, -L * 0.52]].map(T), 2, ink('#f2c14e'));   // chama
  for (const s of [-1, 1]) cv.poly([[s * B * 0.42, -L * 0.08], [s * B * 1.05, -L * 0.46], [s * B * 0.42, -L * 0.36]].map(T), 2, ink(t.c2));   // aletas
  cv.poly(body.map(T), 3, pale);
  const nose = [];
  for (let k = 0; k <= 6; k++) { const a = 0.9 + (k / 6) * (HALF - 0.9); nose.push([B / 2 * Math.cos(a), L * 0.1 + L * 0.4 * Math.sin(a)]); }
  for (let k = 6; k >= 0; k--) { const a = 0.9 + (k / 6) * (HALF - 0.9); nose.push([-B / 2 * Math.cos(a), L * 0.1 + L * 0.4 * Math.sin(a)]); }
  cv.poly(nose.map(T), 4, ink(t.c2));                                                              // bico
  const win = T([0, L * 0.08]);
  cv.dot(B * 0.3, win[0], win[1], 4, ink(t.c2));
  cv.dot(B * 0.2, win[0], win[1], 5, ink('#bfe0ee'));                                              // janelinha
}

/** Uma fotografia: fundo, chão e uma ou duas pessoas (cabeça e ombros), ou só a paisagem. */
function photo(cv, rnd) {
  const [sky, ground] = pick(rnd, PHOTOS), u = Math.min(cv.aw, cv.ah);
  cv.plate(cv.aw, cv.ah, 0, 0, 0, ink(sky));
  cv.plate(cv.aw, cv.ah * 0.34, 0, -cv.ah * 0.33, 1, ink(ground));
  const people = rnd() < 0.25 ? 0 : cv.aw > cv.ah * 1.15 ? 2 : 1;
  if (!people) { cv.dot(u * 0.12, cv.aw * 0.2, cv.ah * 0.2, 1, ink('#f6e3a8')); return; }
  for (let i = 0; i < people; i++) {
    const x = people === 1 ? 0 : (i - 0.5) * u * 0.52, r = u * (0.15 - i * 0.02), yh = -cv.ah * 0.02 - i * u * 0.05;
    const tone = ink(pick(rnd, ['#3d4a5c', '#8a4b3c', '#4f6b55', '#6a5a7a', '#c9a24a'])), skin = ink(pick(rnd, ['#e8c4a0', '#c99a72', '#8f6248', '#f0d2b4']));
    const sh = [];
    for (let k = 0; k <= 12; k++) { const a = (Math.PI * k) / 12; sh.push([x + Math.cos(a) * r * 1.5, -cv.ah / 2 + Math.sin(a) * (yh - r * 0.75 + cv.ah / 2)]); }
    cv.poly(sh, 2 + i * 2, tone);                                                                  // ombros
    cv.dot(r, x, yh, 3 + i * 2, skin);                                                             // cabeça
  }
}

/** Um quadro emoldurado de w × h com o pé em (x, y): moldura, fundo, passe-partout (se `mount`) e a arte que `paint` desenhar. */
function framed(w, h, d, x, y, o, paint) {
  const g = grp(), fw = o.fw, r = Math.min(0.004, fw * 0.3, d * 0.3), e = Math.min(0.0011, d * 0.035);
  g.add(chamfer(w, fw, d, o.frame, x, y, 0, r), chamfer(w, fw, d, o.frame, x, y + h - fw, 0, r));
  for (const s of [-1, 1]) g.add(chamfer(fw, h - 2 * fw + 2 * r, d, o.frame, x + s * (w / 2 - fw / 2), y + fw - r, 0, r));
  const iw = w - 2 * fw, ih = h - 2 * fw, z0 = -d * 0.05;                                          // a tela fica um pouco recuada da moldura
  g.add(box(iw + 0.004, ih + 0.004, z0 + d / 2 - 0.001, o.paper, x, y + fw - 0.002, (z0 - d / 2 + 0.001) / 2));
  const mw = o.mount ? clamp(Math.min(iw, ih) * 0.13, 0.006, 0.09) : 0;
  const cv = canvasOf(x, y + h / 2, iw - 2 * mw, ih - 2 * mw, z0, e);
  paint(cv);
  g.add(...cv.parts);
  return g;
}

// ---------------------------------------------------------------------------------------------- plantas
/** Meia largura de uma folha ao longo dela (u de 0 a 1), com o máximo valendo 1: a/b empurram o ponto mais largo para a base ou a ponta. */
const blade = (a, b) => { const m = a / (a + b), k = m ** a * (1 - m) ** b; return (u) => (u <= 0 || u >= 1 ? 0 : (u ** a * (1 - u) ** b) / k); };
const EVEN = (n) => Array.from({ length: n + 1 }, (_, i) => i / n);
const LANCE = blade(0.6, 1), OVATE = blade(0.5, 0.62), SPIKE = blade(0.4, 0.85), SWORD = (u) => Math.min(1, 0.55 + u * 4, (1 - u) * 5), U6 = EVEN(6), U8 = EVEN(8);
/** Folha recortada: estações alternadas entre a largura cheia e o corte — de longe, a fronde da samambaia e da palmeira. */
const comb = (n, cut, env) => ({ us: EVEN(n), ws: EVEN(n).map((u, i) => env(u) * (i % 2 ? 1 : cut)) });
const FERN = comb(26, 0.22, blade(0.3, 0.9)), FROND = comb(32, 0.1, blade(0.25, 0.55));
/** A costela-de-adão: base larga, quatro lobos de cada lado separados por rasgos fundos, ponta fina. */
const MONSTERA = (() => {
  const env = (u) => (u < 0.2 ? 1 : (1 - ((u - 0.2) / 0.8) ** 1.6) ** 0.7);
  const us = [0, 0.04, 0.1, 0.2], ws = [0.06, 0.62, 0.9, 1];
  for (let k = 0; k < 4; k++) { const u = 0.22 + k * 0.16; us.push(u, u + 0.02, u + 0.14); ws.push(0.42 * env(u), env(u + 0.02), env(u + 0.14)); }
  us.push(0.86, 0.88, 1); ws.push(0.42 * env(0.86), env(0.88), 0);
  return { us, ws };
})();

/** Uma folha na malha `sc`: nasce em `base`, aponta para o azimute `yaw` com a inclinação `pitch` (π/2 = a prumo), tem `len` de
 *  comprimento e curva `droop` radianos para baixo até a ponta. A meia largura vem de `half(u)` ou da lista `ws` (uma por estação
 *  de `us`), vezes `wide`. `fold` levanta as bordas (folha em calha), `roll` gira a lâmina em torno da nervura e `cols` escolhe a
 *  faixa da largura (−1 = borda esquerda … 1 = direita) — é como a espada-de-são-jorge ganha a margem amarela. Devolve a ponta. */
function leaf(sc, o) {
  const { base, yaw, pitch, len, wide, droop = 0, fold = 0.2, roll = 0, us = U6, cols = [-1, 0, 1] } = o;
  const cy = Math.cos(yaw), sy = Math.sin(yaw), cr = Math.cos(roll), sr = Math.sin(roll), cf = Math.cos(fold), sf = Math.sin(fold);
  const rows = [];
  let r = 0, y = 0, prev = 0;                                                                      // no plano a prumo da folha: r = para fora, y = para cima
  us.forEach((u, i) => {
    const mid = pitch - (droop * (u + prev)) / 2;
    r += Math.cos(mid) * len * (u - prev); y += Math.sin(mid) * len * (u - prev); prev = u;
    const a = pitch - droop * u, nr = -Math.sin(a), ny = Math.cos(a);                              // normal da lâmina (para cima, numa folha deitada)
    const hw = wide * (o.ws ? o.ws[i] : (o.half || LANCE)(u));
    const S = [-sy * cr + nr * cy * sr, ny * sr, cy * cr + nr * sy * sr];                          // o lado e a normal, já com o giro em torno da nervura
    const N = [nr * cy * cr + sy * sr, ny * cr, nr * sy * cr - cy * sr];
    const P = [base[0] + cy * r, base[1] + y, base[2] + sy * r];
    rows.push(cols.map((s) => {
      const side = s * hw * cf, lift = Math.abs(s) * hw * sf;
      return [P[0] + S[0] * side + N[0] * lift, P[1] + S[1] * side + N[1] * lift, P[2] + S[2] * side + N[2] * lift];
    }));
  });
  sc.rows(rows);
  return [base[0] + cy * r, base[1] + y, base[2] + sy * r];
}

/** A folhagem de uma planta: uma malha livre por tom (folhas, pétalas) e as peças do kit (caules, miolos) que entram fundidas. */
function foliage(tones) {
  const scs = tones.map(() => sculptor()), extras = bundle();
  return {
    sc: (i) => scs[((i % scs.length) + scs.length) % scs.length],
    extras,
    /** Fecha a folhagem esticando tudo para caber e encher a caixa: ±ax, ±az e a altura `top` acima do pé (y = 0); o que pende
     *  abaixo do pé não passa de `drop`. É o que deixa qualquer espécie do tamanho que o dono pedir. */
    build(ax, az, top, drop) {
      const meshes = scs.map((sc, i) => (sc.empty ? null : sc.mesh(mat.leaf(tones[i])))).filter(Boolean).concat(extras.build().filter((m) => m.isMesh));
      const b = new THREE.Box3();
      for (const m of meshes) {                                                                    // as peças fundidas vêm centradas: o centro volta para a geometria
        m.geometry.translate(m.position.x, m.position.y, m.position.z);
        m.position.set(0, 0, 0);
        m.geometry.computeBoundingBox();
        b.union(m.geometry.boundingBox);
      }
      if (b.isEmpty()) return grp();
      const sx = ax / Math.max(1e-3, -b.min.x, b.max.x), sz = az / Math.max(1e-3, -b.min.z, b.max.z);
      const sy = top / Math.max(1e-3, b.max.y), sd = b.min.y < 0 ? Math.min(sy, Math.max(0, drop) / -b.min.y) : sy;
      for (const m of meshes) {
        const p = m.geometry.getAttribute('position');
        for (let i = 0; i < p.count; i++) { const y = p.getY(i); p.setXYZ(i, p.getX(i) * sx, y * (y < 0 ? sd : sy), p.getZ(i) * sz); }
        if (m.geometry.index) m.geometry.computeVertexNormals();                                   // as folhas refazem as normais; caules e miolos ficam como estão
        m.geometry.computeBoundingBox();
        m.geometry.computeBoundingSphere();
      }
      return grp(meshes);
    },
  };
}

/** Touceira: folhas em leque, as de dentro a prumo e as de fora caindo. Com outros números vira a roseta de uma suculenta. */
function growClump(F, e, o) {
  for (let i = 0; i < o.n; i++) {
    const t = (i + 0.5) / o.n, yaw = i * GOLDEN + (e.rnd() - 0.5) * 0.5, pitch = lerp(o.up, o.out, t ** 0.8) + (e.rnd() - 0.5) * 0.16;
    const len = lerp(e.H * (o.tall ?? 1), Math.min(e.H, e.reach(yaw) * o.far), t) * (0.86 + e.rnd() * 0.14);
    leaf(F.sc(i % 3), { base: [Math.cos(yaw) * o.r0 * t, 0, Math.sin(yaw) * o.r0 * t], yaw, pitch, len, wide: len * o.wide, half: o.half,
      droop: lerp(o.d0, o.d1, t) * (0.8 + e.rnd() * 0.4), fold: o.fold, roll: (e.rnd() - 0.5) * o.roll });
  }
}

/** Costela-de-adão: folhas grandes e rasgadas na ponta de pecíolos que sobem do meio do vaso; as de cima olham para o alto,
 *  as de baixo caem para fora. Cada lâmina é do tamanho que cabe entre a ponta do pecíolo e a borda da caixa. */
function growMonstera(F, e, stem) {
  const n = 8 + Math.floor(e.rnd() * 4), pr = clamp(e.H * 0.005, 0.0015, 0.008);
  for (let i = 0; i < n; i++) {
    const t = i / (n - 1), yaw = i * GOLDEN + (e.rnd() - 0.5) * 0.6, reach = e.reach(yaw);
    const rt = reach * lerp(0.1, 0.4, t) * (0.8 + e.rnd() * 0.4), yt = e.H * lerp(0.9, 0.3, t ** 0.9) * (0.92 + e.rnd() * 0.16);       // a ponta do pecíolo
    const tip = [Math.cos(yaw) * rt, yt, Math.sin(yaw) * rt], lean = lerp(-0.25, -1.0, t) + (e.rnd() - 0.5) * 0.3;                     // a lâmina pende: mostra a face para quem olha de lado
    F.extras.add(tube([[Math.cos(yaw) * e.R * 0.12, -e.sink, Math.sin(yaw) * e.R * 0.12], [tip[0] * 0.62, yt * 0.5, tip[2] * 0.62], tip], pr, stem, { seg: 6 }));
    const bl = Math.min((reach - rt) / Math.max(0.3, Math.cos(lean - 0.25)), e.H * 0.4) * (0.92 + e.rnd() * 0.14);
    leaf(F.sc(i), { base: tip, yaw: yaw + (e.rnd() - 0.5) * 0.5, pitch: lean, len: bl, wide: bl * 0.43, us: MONSTERA.us, ws: MONSTERA.ws, droop: 0.5, fold: 0.16,
      roll: (e.rnd() - 0.5) * 0.6 });
  }
}

/** Planta de caule (fícus-lira, dracena): um tronco fino, um pouco torto, e folhas largas da metade para cima. */
function growTree(F, e, bark) {
  const H = e.H, lean = (e.rnd() - 0.5) * e.R * 0.5;
  const path = [[0, -e.sink, 0], [lean, H * 0.3, lean * 0.6], [lean * 0.5, H * 0.6, -lean * 0.4], [lean * 0.1, H * 0.84, 0]];
  F.extras.add(tube(path, clamp(H * 0.014, 0.004, 0.03), bark, { seg: 14 }));
  const on = (f) => { const s = Math.min(2.999, f * 3), i = Math.floor(s); return path[i].map((v, k) => lerp(v, path[i + 1][k], s - i)); };
  const n = 18 + Math.floor(e.rnd() * 7);
  for (let i = 0; i < n; i++) {
    const t = i / (n - 1), yaw = i * GOLDEN + (e.rnd() - 0.5) * 0.4;
    const len = Math.min(e.reach(yaw) * 1.05, H * 0.34) * (0.8 + e.rnd() * 0.24) * lerp(1, 0.78, t);
    leaf(F.sc(i), { base: on(lerp(0.36, 1, t)), yaw, pitch: lerp(0.1, 1.2, t ** 1.5) + (e.rnd() - 0.5) * 0.25, len, wide: len * 0.36, half: OVATE,
      droop: 0.5, fold: 0.22, roll: (e.rnd() - 0.5) * 0.5 });
  }
}

/** Samambaia: frondes recortadas que sobem pouco e despencam em volta do vaso. */
function growFern(F, e) {
  const n = 24 + Math.floor(e.rnd() * 8);
  for (let i = 0; i < n; i++) {
    const t = (i + 0.5) / n, yaw = i * GOLDEN + (e.rnd() - 0.5) * 0.5, len = e.reach(yaw) * lerp(0.75, 1.3, t) * (0.85 + e.rnd() * 0.3);
    leaf(F.sc(i), { base: [0, 0, 0], yaw, pitch: lerp(1.3, 0.45, t) + (e.rnd() - 0.5) * 0.2, len, wide: len * 0.19, us: FERN.us, ws: FERN.ws,
      droop: lerp(1.1, 2.3, t) * (0.85 + e.rnd() * 0.3), fold: 0.1, roll: (e.rnd() - 0.5) * 0.5 });
  }
}

/** Espada-de-são-jorge: lanças a prumo, verde-escuras, com a margem amarelada (o terceiro tom da folhagem). */
function growSwords(F, e) {
  const n = 9 + Math.floor(e.rnd() * 6);
  for (let i = 0; i < n; i++) {
    const t = i / (n - 1), yaw = i * GOLDEN + e.rnd(), len = e.H * lerp(1, 0.5, t ** 1.3) * (0.9 + e.rnd() * 0.1);
    const o = { base: [Math.cos(yaw) * e.R * 0.22 * t, 0, Math.sin(yaw) * e.R * 0.22 * t], yaw, pitch: HALF - lerp(0.03, 0.3, t), len,
      wide: clamp(len * 0.06, e.R * 0.1, e.R * 0.24), half: SWORD, droop: 0.06 + e.rnd() * 0.1, fold: 0.3, roll: (e.rnd() - 0.5) * 1.2, us: U8 };
    leaf(F.sc(i % 2), { ...o, cols: [-0.66, 0, 0.66] });
    leaf(F.sc(2), { ...o, cols: [-1, -0.66] });
    leaf(F.sc(2), { ...o, cols: [0.66, 1] });
  }
}

/** Palmeira de vaso (areca): algumas canas finas, cada uma com um tufo de frondes arqueadas. */
function growPalm(F, e, cane) {
  const canes = 3 + Math.floor(e.rnd() * 3);
  for (let c = 0; c < canes; c++) {
    const a = c * GOLDEN + e.rnd(), top = e.H * lerp(0.5, 0.26, c / canes), out = e.R * (c ? 0.14 + 0.3 * e.rnd() : 0.05);
    const foot = [Math.cos(a) * e.R * 0.1, -e.sink, Math.sin(a) * e.R * 0.1], tip = [Math.cos(a) * out, top, Math.sin(a) * out];
    F.extras.add(tube([foot, [(foot[0] + tip[0]) * 0.42, top * 0.5, (foot[2] + tip[2]) * 0.42], tip], clamp(e.H * 0.009, 0.003, 0.018), cane, { seg: 8 }));
    const nf = 4 + Math.floor(e.rnd() * 3);
    for (let i = 0; i < nf; i++) {
      const yaw = a + (i / nf) * TAU + (e.rnd() - 0.5) * 0.6, len = Math.min(e.reach(yaw) * 2.2, e.H * 0.52) * (0.8 + e.rnd() * 0.3);
      leaf(F.sc(c + i), { base: tip, yaw, pitch: lerp(1.35, 0.85, i / nf) + (e.rnd() - 0.5) * 0.25, len, wide: len * 0.17, us: FROND.us, ws: FROND.ws,
        droop: 0.9 + e.rnd() * 0.6, fold: 0.12, roll: (e.rnd() - 0.5) * 0.4 });
    }
  }
}

/** Flores acima da folhagem: hastes com uma coroa de pétalas (o tom `petal` da folhagem) e o miolo. */
function growBlooms(F, e, stem, petal, heart) {
  const n = 4 + Math.floor(e.rnd() * 4);
  for (let i = 0; i < n; i++) {
    const a = i * GOLDEN + e.rnd(), out = e.R * (0.15 + 0.5 * e.rnd()), top = e.H * (0.74 + 0.24 * e.rnd()), s = Math.min(e.R * 0.36, e.H * 0.14);
    const tip = [Math.cos(a) * out, top, Math.sin(a) * out];
    F.extras.add(tube([[Math.cos(a) * out * 0.2, -e.sink, Math.sin(a) * out * 0.2], [tip[0] * 0.7, top * 0.55, tip[2] * 0.7], tip], clamp(e.H * 0.005, 0.002, 0.008), stem, { seg: 6 }));
    for (let k = 0; k < 7; k++) leaf(F.sc(petal), { base: tip, yaw: (k / 7) * TAU + a, pitch: 0.5, len: s, wide: s * 0.34, half: OVATE, droop: 0.5, fold: 0.25, us: U6 });
    F.extras.add(ball(s * 0.26, heart, tip[0], tip[1] + s * 0.08, tip[2], { sy: 0.7, seg: 10 }));
  }
}

/** Cacto de coluna, com dois braços: não passa pela folhagem (é maciço), já nasce do tamanho da caixa. */
function cactus(ax, az, top, rnd) {
  const g = grp(), skin = mat.leaf('#4d7f55'), rc = Math.min(ax, az) * 0.36, arm = rc * 0.52, bits = bundle();
  const cap = (r, hh) => [[0, 0], [r * 0.92, 0], [r, hh * 0.04], [r, hh - r * 1.1], [r * 0.9, hh - r * 0.55], [r * 0.62, hh - r * 0.18], [r * 0.3, hh - r * 0.03], [0, hh]];
  bits.add(lathe(turned(cap(rc, top), 3), skin, 0, 0, 0, 14));
  const s = rnd() < 0.5 ? -1 : 1, x1 = s * (ax - arm), x2 = -s * (ax - arm * 0.9);
  for (const [x, y0, y1, r] of [[x1, top * 0.34, top * 0.74, arm], [x2, top * 0.5, top * 0.9, arm * 0.9]]) {
    bits.add(tube([[Math.sign(x) * rc * 0.5, y0 + r, 0], [x * 0.7, y0 + r * 0.9, 0], [x, y0 + r * 2.2, 0], [x, y1 - r, 0]], r, skin, { seg: 18, tension: 0.5 }));
    bits.add(ball(r, skin, x, y1 - r, 0, { seg: 14 }));
  }
  g.add(...bits.build(), ball(rc * 0.3, mat.leaf('#e58aa0'), rc * 0.5, top - rc * 0.22, rc * 0.4, { sy: 0.7, seg: 10 }));   // a florzinha do topo
  return g;
}

/** Vaso de planta de raio R e altura H, torneado com a parede dobrada para dentro, mais a terra. `top` = altura da boca. */
function planter(R, H, it, hint) {
  const { rnd } = it, g = grp();
  const asked = /cesto|palha|vime|rattan|fibra/.test(hint) ? 'cesto' : /suporte|pezinho|pes palito|pedestal/.test(hint) ? 'pes' : /barro|terracota/.test(hint) ? 'barro'
    : /cimento|concreto|cachepo/.test(hint) ? 'cilindro' : pick(rnd, ['barro', 'barro', 'cilindro', 'bojudo', 'cesto', 'pes']);
  const style = H > R * 2.6 && asked !== 'pes' ? pick(rnd, ['pes', 'coluna']) : asked;              // alto demais para um vaso comum: vira coluna ou suporte
  const c = it.color || (style === 'barro' ? '#b9603f' : style === 'cesto' ? '#c9ad7c' : pick(rnd, ['#ece8df', '#d8d2c6', '#4a4c50', '#9aa593', '#c8b9a6']));
  const body = style === 'barro' ? mat.terracotta(c) : style === 'cesto' ? mat.fabric(c) : rnd() < 0.5 ? mat.ceramic(c) : mat.paint(c, 0.8);
  let top = H, soil = H * 0.9, mouth = R * 0.86;
  if (style === 'barro') {                                                                         // vaso de barro com colarinho, no pratinho
    const sh = Math.min(0.02, H * 0.07), y0 = sh * 0.5, P = H - y0;
    g.add(lathe(turned([[0, 0], [R * 0.74, 0], [R * 0.82, sh, 1], [R * 0.78, sh, 1], [R * 0.72, sh * 0.5], [0, sh * 0.5]]), body, 0, 0, 0, 32));
    g.add(lathe(turned([[0, 0], [R * 0.6, 0, 1], [R * 0.88, P * 0.8, 1], [R, P * 0.8, 1], [R, P, 1], [R * 0.9, P, 1], [R * 0.86, P * 0.86]]), body, 0, y0, 0, 36));
    soil = y0 + P * 0.9;
  } else if (style === 'cilindro') {                                                               // cachepô moderno, quase reto
    g.add(lathe(turned([[0, 0], [R * 0.8, 0], [R * 0.86, H * 0.03], [R, H, 1], [R * 0.93, H, 1], [R * 0.9, H * 0.86]]), body, 0, 0, 0, 36));
    mouth = R * 0.9;
  } else if (style === 'bojudo') {                                                                 // barrigudo, de boca mais estreita
    g.add(lathe(turned([[0, 0], [R * 0.55, 0], [R * 0.8, H * 0.12], [R * 0.98, H * 0.38], [R, H * 0.5], [R * 0.93, H * 0.72], [R * 0.76, H * 0.92], [R * 0.78, H, 1],
      [R * 0.7, H, 1], [R * 0.68, H * 0.86]]), body, 0, 0, 0, 36));
    mouth = R * 0.69;
  } else if (style === 'cesto') {                                                                  // cesto de palha: cintas e duas alças
    const band = mat.fabric(dim(c, 0.74)), tr = Math.min(0.012, R * 0.05);
    g.add(lathe(turned([[0, 0], [R * 0.78, 0], [R * 0.9, H * 0.06], [R - tr, H * 0.5], [R * 0.95 - tr, H, 1], [R * 0.88 - tr, H, 1], [R * 0.86 - tr, H * 0.86]]), body, 0, 0, 0, 32));
    for (const [k, y] of [[0.93, 0.2], [1, 0.5], [0.97, 0.8]]) g.add(torus(R * k - tr, tr, band, 0, H * y, 0, { seg: 28 }));
    for (const s of [-1, 1]) {
      const handle = torus(R * 0.16, tr, band, s * (R * 0.95 - tr * 1.6), H - tr * 0.5, 0, { upright: true, seg: 16 });
      handle.rotation.y = HALF;
      g.add(handle);
    }
    top = H - R * 0.1; mouth = R * 0.84;
  } else if (style === 'coluna') {                                                                 // vaso-coluna: estreito no pé, largo na boca
    const lip = Math.min(0.06, H * 0.08);
    g.add(lathe(turned([[0, 0], [R * 0.56, 0], [R * 0.62, H * 0.015], [R, H, 1], [R * 0.92, H, 1], [R * 0.9, H - lip * 1.4]]), body, 0, 0, 0, 36));
    soil = H - lip; mouth = R * 0.9;
  } else {                                                                                         // cachepô num suporte de madeira, de pés palito
    const Rp = R * 0.84, Hp = Math.min(H * 0.62, R * 1.7), y0 = H - Hp, wood = mat.wood(OAK), lr = clamp(R * 0.07, 0.005, 0.016);
    g.add(lathe(turned([[0, 0], [Rp * 0.8, 0], [Rp * 0.86, Hp * 0.03], [Rp, Hp, 1], [Rp * 0.93, Hp, 1], [Rp * 0.9, Hp * 0.86]]), body, 0, y0, 0, 36));
    for (let i = 0; i < 4; i++) {
      const a = Math.PI / 4 + i * HALF, cs = Math.cos(a), sn = Math.sin(a);
      g.add(stick([cs * (R - lr), 0, sn * (R - lr)], [cs * (Rp + lr), y0 + Hp * 0.5, sn * (Rp + lr)], lr, wood, { seg: 10 }));
    }
    for (const a of [Math.PI / 4, -Math.PI / 4]) {                                                  // a cruzeta onde o vaso apoia
      const bar = rbox(2 * (Rp + lr), lr * 1.6, lr * 2.2, wood, 0, y0 - lr * 1.6, 0, 0.003);
      bar.rotation.y = a;
      g.add(bar);
    }
    soil = y0 + Hp * 0.9; mouth = Rp * 0.9;
  }
  g.add(cyl(mouth, 0.006, mat.basic('#3b2a20', 1), 0, soil - 0.006, 0, { seg: 28 }));               // terra
  return { g, top, soil, mouth };
}

// ---------------------------------------------------------------------------------------------- vaso decorativo
/** Perfis de vaso em frações [raio, altura]; o terceiro valor marca um vinco. O último trecho já desce por dentro da boca. */
const VASES = [
  [[0, 0], [0.5, 0], [0.62, 0.03], [0.9, 0.22], [1, 0.38], [0.92, 0.52], [0.5, 0.7], [0.32, 0.82], [0.3, 0.94], [0.4, 1, 1], [0.3, 1, 1], [0.24, 0.88]],                 // garrafa
  [[0, 0], [0.42, 0], [0.5, 0.03], [0.86, 0.25], [1, 0.48], [0.94, 0.66], [0.66, 0.84], [0.52, 0.92], [0.62, 1, 1], [0.52, 1, 1], [0.44, 0.88]],                       // ânfora
  [[0, 0], [0.62, 0], [0.7, 0.03], [0.66, 0.5], [0.8, 0.9], [1, 1, 1], [0.9, 1, 1], [0.7, 0.86]],                                                                       // copo aberto
  [[0, 0], [0.4, 0], [0.46, 0.02], [0.8, 0.16], [0.98, 0.36], [1, 0.5], [0.94, 0.68], [0.7, 0.86], [0.46, 0.93], [0.5, 1, 1], [0.4, 1, 1], [0.36, 0.9]],                // bojudo
  [[0, 0], [0.7, 0], [0.78, 0.04], [1, 0.3], [0.96, 0.44], [0.6, 0.62], [0.5, 0.8], [0.66, 1, 1], [0.56, 1, 1], [0.42, 0.84]],                                          // pera
];
const PETALS = ['#e58aa0', '#c8433b', '#e9c04a', '#f4efe4', '#a98bc4', '#e28a3c'];

/** Enfeite no lugar do vaso: uma argola de cerâmica no pedestal ou pedras empilhadas. */
function sculpture(it) {
  const { w, d, h, rnd } = it, g = grp(), u = Math.min(w, d);
  const c = it.color || pick(rnd, ['#e9e4d8', '#c0785a', '#5f6f66', '#2f3e55', '#d7b24a']), body = rnd() < 0.5 ? mat.ceramic(c) : mat.paint(c, 0.75);
  if (rnd() < 0.55) {                                                                              // argola
    const ph = clamp(h * 0.14, 0.008, 0.08), R = Math.min(w / 2, (h - ph) / 2), tr = Math.min(R * 0.3, d * 0.4);
    g.add(rbox(w * 0.8, ph, d, mat.stone(it.color2 || '#3c3f44'), 0, 0, 0, Math.min(0.006, ph * 0.3)));
    const ring = torus(R - tr, tr, body, 0, 0, 0, { upright: true, seg: 40 });
    ring.scale.set((w / 2) / R, (h - ph) / 2 / R, 1);
    ring.position.set(0, ph + (h - ph) / 2, 0);
    g.add(ring);
  } else {                                                                                         // pedras em equilíbrio
    let y = 0;
    [[1, 0.3], [0.78, 0.25], [0.56, 0.2], [0.4, 0.15], [0.26, 0.1]].forEach(([k, f], i) => {
      const hh = h * f, tone = i % 2 ? mat.stone(dim(c, 0.8)) : body;
      g.add(ball(1, tone, (rnd() - 0.5) * u * 0.06 * i, y + hh / 2, (rnd() - 0.5) * u * 0.06 * i, { sx: (w / 2) * k * 0.94, sy: hh / 2, sz: (d / 2) * k * 0.94, seg: 20 }));
      y += hh * 0.97;
    });
  }
  return g;
}

// ---------------------------------------------------------------------------------------------- escada
/* A escada sai em duas etapas. stairLayout() desenha a escada no chão, sem malha nenhuma: cada degrau (o polígono que ele cobre
 * e a altura do piso dele), os lances, o patamar ou o leque da curva, os corrimãos dos lados abertos e a borda por onde se chega
 * ao piso de cima. O construtor `escada` dá corpo a esse desenho, e a casa (house.js) abre com ele o vão no piso de cima.
 * Na caixa, a subida começa em +Z e vai para −Z; +X é a direita de quem começa a subir. As formas com curva são desenhadas
 * virando à esquerda e espelhadas quando viram à direita. */
const NOSE = 0.025, RAIL_H = 0.86, GOING_MAX = 0.3;          // bocel; altura do corrimão sobre o bocel; piso mais comprido que se usa

/** Quantos espelhos de 16,5 a 18,5 cm vencem a altura h (se nenhum, o número mais perto de 17,5 cm). */
function riserCounts(h) {
  const out = [];
  for (let n = Math.max(1, Math.ceil(h / 0.185 - 1e-6)); n <= Math.min(60, Math.floor(h / 0.165 + 1e-6)); n++) out.push(n);
  return out.length ? out : [clamp(Math.round(h / 0.175), 1, 60)];
}
/** O desconforto de um degrau de espelho R e piso G: a regra de Blondel (2R + G ≈ 63,5 cm), com o piso curto pesando mais. */
const stepCost = (R, G) => Math.abs(2 * R + G - 0.635) + Math.max(0, 0.26 - G) * 2.5;
/** As larguras de lance a experimentar, de `least` a 1,25 m sem passar de `most` (e a que o texto diz, se couber). */
function widthsFor(said, most, least = 0.6) {
  const out = said && said <= most + 1e-6 ? [said] : [];
  for (let fw = least; fw <= Math.min(1.25, most) + 1e-6; fw += 0.05) out.push(Math.round(fw * 100) / 100);
  return out;
}
/** Quanto uma largura de lance foge da que o texto diz, ou dos ~95 cm de uma escada de casa. */
const widthCost = (fw, said) => (said ? Math.abs(fw - said) * 0.8 : Math.abs(fw - 0.95) * 0.35);

/** A forma que o texto pede: 'caracol', 'u' (meia-volta), 'l' (curva de 90°) ou 'reta'. */
function stairShape(hint) {
  if (/caracol|helicoidal|espiral/.test(hint)) return 'caracol';
  if (/\b(em|formato de|forma de)\s*["'“”]?u\b|meia[\s-]?volta|(^|[^\d.,])180\s*(°|º|o\b|graus)/.test(hint)) return 'u';
  if (/\b(em|formato de|forma de)\s*["'“”]?l\b|\bcurvas?\b|\b(vira|gira|dobra)\b|\bmuda\w* de direcao|leque|(^|[^\d.,])90\s*(°|º|o\b|graus)/.test(hint)) return 'l';
  return 'reta';
}
/** Para que lado a escada vira, para quem sobe: −1 esquerda, 1 direita, 0 quando o texto não diz. */
function turnOf(hint) {
  const m = /\b(curvas?|vira|virando|gira|girando|dobra|dobrando|leque|em\s*["'“”]?[lu]|meia[\s-]?volta|sentido|muda\w* de direcao)\b[^.;]{0,40}?(esquerd|anti-?horari|direit|horari)/.exec(hint);
  return !m ? 0 : /esquerd|anti/.test(m[2]) ? -1 : 1;
}
/** De que lado do primeiro lance o texto põe parede: −1 esquerda, 1 direita, 2 dos dois lados, 0 quando não diz. */
function wallOf(hint) {
  if (/entre (as |duas )?paredes|paredes dos dois lados/.test(hint)) return 2;
  const m = /\b(parede|muro|encostad[ao])[^.;,]{0,30}?(esquerd|direit)/.exec(hint);
  return !m ? 0 : m[2] === 'esquerd' ? -1 : 1;
}
/** A largura de passagem que o texto diz ("1 m de largura útil", "largura de 90 cm"), em metros; 0 quando não diz. */
function saidWidth(hint) {
  const m = /(\d+(?:[.,]\d+)?)\s*(cm|m)\b[^.;\d]{0,14}?\blargura/.exec(hint) || /\blargura\b[^.;\d]{0,20}?(\d+(?:[.,]\d+)?)\s*(cm|m)\b/.exec(hint);
  const v = m ? parseFloat(m[1].replace(',', '.')) * (m[2] === 'cm' ? 0.01 : 1) : 0;
  return v >= 0.5 && v <= 2.5 ? v : 0;
}

/** Que lados da caixa (esquerdo, direito, fundo) ficam a menos de 30 cm da parede norte ou oeste do cômodo: a planta dá a
 *  posição a partir do canto noroeste, então só essas duas paredes se conhecem aqui. */
function nearWalls(it) {
  const rot = ((Math.round(Number(it.rot) || 0) % 360) + 360) % 360, x = Number(it.x), z = Number(it.z);
  if (it.x == null || it.z == null || !Number.isFinite(x) || !Number.isFinite(z) || rot % 90) return { left: false, right: false, back: false };
  const q = rot / 90, near = { o: x - (q % 2 ? it.d : it.w) / 2 < 0.3, n: z - (q % 2 ? it.w : it.d) / 2 < 0.3 };
  // para onde olha cada lado do móvel (rot gira como rotation.y): +X → leste, norte, oeste, sul; o fundo (−Z) → norte, oeste, sul, leste
  const right = 'lnos'[q], left = { l: 'o', o: 'l', n: 's', s: 'n' }[right], back = 'nosl'[q];
  return { left: !!near[left], right: !!near[right], back: !!near[back] };
}

/** De que lado (±X, para quem sobe: +X é a direita) vai o guarda-corpo da escada reta: o que NÃO tem parede. Vale o que o texto
 *  diz do corrimão ou da parede; senão a posição no cômodo (a partir do canto noroeste) e o giro: se um lado encosta na parede
 *  norte ou oeste, o guarda-corpo vai no outro. */
function openSide(it, hint) {
  if (/(corrimao|guarda.?corpo|grade)[^.;,]{0,30}esquerd/.test(hint)) return -1;
  if (/(corrimao|guarda.?corpo|grade)[^.;,]{0,30}direit/.test(hint)) return 1;
  const wall = wallOf(hint);
  if (wall === 1 || wall === -1) return -wall;
  const rot = (((Math.round(Number(it.rot) || 0)) % 360) + 360) % 360, x = Number(it.x), z = Number(it.z);
  if (it.x == null || it.z == null || !Number.isFinite(x) || !Number.isFinite(z) || rot % 90) return 1;
  const near = (v) => v - it.w / 2 < 0.3;
  // o lado +X do móvel olha para: rot 0 → leste, 90 → norte, 180 → oeste, 270 → sul (rot gira como rotation.y)
  return [near(x) ? 1 : -1, near(z) ? -1 : 1, near(x) ? -1 : 1, near(z) ? 1 : -1][rot / 90];
}

/** Um lance reto no referencial dele: sobe para −Z, centrado em (cx, cz) da caixa e girado `ang` em Y. São `m` degraus de piso
 *  G e espelho R a partir do primeiro espelho, em zf, saindo da altura yb; no lance de cima (`top`), o último degrau vai até o
 *  fim da faixa: é o patamar de chegada. */
const flight = (cx, cz, ang, fw, len, zf, G, m, yb, k0, R, top) => ({ cx, cz, ang, fw, len, zf, G, m, yb, k0, R, top });
/** Do referencial do lance (u atravessa, v corre ao longo) para o da caixa. */
function onFlight(f, u, v) {
  const c = Math.cos(f.ang), s = Math.sin(f.ang);
  return [f.cx + u * c + v * s, f.cz - u * s + v * c];
}
/** O trecho [v0, v1] de cada piso do lance; o bocel avança sobre o degrau de baixo. */
function treadsOf(f) {
  const out = [];
  for (let j = 0; j < f.m; j++) out.push([j === f.m - 1 && f.top ? -f.len / 2 : f.zf - (j + 1) * f.G, f.zf - j * f.G + NOSE]);
  return out;
}
/** As bordas do degrau de chegada por onde se pisa no andar de cima: o fim da faixa e os dois lados (o espelho, não). */
function arrivalOf(f) {
  const [v0, v1] = treadsOf(f)[f.m - 1], a = f.fw / 2, P = (u, v) => onFlight(f, u, v);
  return [[...P(-a, v0), ...P(a, v0)], [...P(-a, v0), ...P(-a, v1)], [...P(a, v0), ...P(a, v1)]];
}

/** A escada reta: um lance só, com o corrimão em `sides` (−1, 1: à esquerda e à direita de quem sobe). Caixa funda demais deixa o
 *  piso em 30 cm e alonga a chegada. `ang`: 0 sobe de +Z para −Z, como as outras formas; ±90° corre ao longo da largura da caixa
 *  (+90°: o pé em +X, subindo para −X; −90°: o pé em −X) — a escada encostada na parede, com a largura dita ao longo dela. */
function straightShape(w, d, h, sides, ang = 0) {
  const along = ang !== 0, run = along ? w : d, wide = along ? d : w;
  let best = null;
  for (const n of riserCounts(h)) {
    const G = Math.min(GOING_MAX, (run - NOSE) / n), c = stepCost(h / n, G);
    if (!best || c < best.c) best = { c, n, G };
  }
  const { n, G } = best, R = h / n, W2 = wide / 2, L2 = run / 2, f = flight(0, 0, ang, wide, run, L2 - NOSE, G, n, 0, 0, R, true);
  const P = (u, y, v) => { const [x, z] = onFlight(f, u, v); return [x, y, z]; };   // do referencial do lance para o da caixa
  return {
    shape: 'reta', n, rise: R, w, d, h, fw: wide, flights: [f], corner: null, spiral: null, cost: best.c,
    // por onde se chega ao primeiro degrau, quando não é pela frente (+Z): a beira da caixa na ponta dele e a direção para fora
    approach: along ? { x: Math.sign(ang) * L2, z: 0, dx: Math.sign(ang), dz: 0 } : null,
    rails(c) {
      c = Math.min(c, wide * 0.2);
      const zs = f.zf - Math.min(0.08, G * 0.3), zt = f.zf - (n - 1) * G, ze = -L2 + Math.min(0.04, G * 0.2), y = (z) => R * (1 + (f.zf - z) / G) + RAIL_H;
      return { rails: sides.map((s) => ({ pts: (n > 1 ? [P(s * (W2 - c), y(zs), zs)] : []).concat([P(s * (W2 - c), h + RAIL_H, zt), P(s * (W2 - c), h + RAIL_H, ze)]) })), newels: [] };
    },
  };
}

/** Os degraus em leque de uma curva de 90° à esquerda: k cunhas que saem do canto de dentro (xP, zP) do quadrado fw × fw. */
function fanPolys(xP, zP, fw, k = 3) {
  const ray = (b) => (b <= Math.PI / 4 + 1e-9 ? [xP + fw, zP - fw * Math.tan(b)] : [xP + fw / Math.tan(b), zP - fw]);
  const out = [];
  for (let j = 0; j < k; j++) {
    const b0 = (j / k) * HALF, b1 = ((j + 1) / k) * HALF, poly = [[xP, zP], ray(b0)];
    if (b0 < Math.PI / 4 - 1e-9 && b1 > Math.PI / 4 + 1e-9) poly.push([xP + fw, zP - fw]);        // a cunha do meio leva o canto de fora
    poly.push(ray(b1));
    out.push(poly);
  }
  return out;
}

/** Escada em L virando à esquerda: o primeiro lance sobe junto ao lado direito da caixa, a curva fica no canto do fundo (patamar
 *  quadrado ou três degraus em leque) e o segundo lance corre ao longo do fundo até o lado esquerdo. Largura do lance, número de
 *  degraus e quantos vão em cada lance saem da busca pelo degrau mais confortável que a caixa deixa. O corrimão vai do lado de
 *  dentro do L (`walled`: o primeiro lance sobe entre paredes, sem ele; `outer`: o L solto, também por fora). null = não cabe. */
function lShape(w, d, h, said, fan, walled, outer) {
  const W2 = w / 2, D2 = d / 2, kc = fan ? 3 : 1;
  let best = null;
  for (const n of riserCounts(h)) {
    const R = h / n, m = n - kc;
    if (m < 2) continue;
    for (const fw of widthsFor(said, Math.min(w, d) - 0.2)) {
      const L1 = d - fw - NOSE, L2 = w - fw;
      if (L1 < 0.2 || L2 < 0.2) continue;
      for (let m1 = 1; m1 < m; m1++) {
        const G1 = Math.min(GOING_MAX, L1 / m1), G2 = Math.min(GOING_MAX, L2 / (m - m1)), spare = fan ? L1 - m1 * G1 : 0;
        const c = Math.max(stepCost(R, G1), stepCost(R, G2)) + Math.abs(G1 - G2) * 0.6 + widthCost(fw, said) + spare * 0.05;
        if (!best || c < best.c) best = { c, n, R, fw, m1, m2: m - m1, G1, G2, L1 };
      }
    }
  }
  if (!best) return null;
  const { n, R, fw, m1, m2, G1, G2, L1 } = best, xP = W2 - fw, zP = -D2 + fw;
  // a caixa sobrando no primeiro lance: alonga o patamar; no leque, que não se alonga, é chão livre na frente da escada (o piso
  // fica no máximo de GOING_MAX, o mesmo com que a busca escolheu os degraus)
  const extra = L1 - m1 * G1;
  const z0 = fan ? D2 - extra : D2, z1 = fan ? zP : zP + extra;
  const len1 = z0 - z1, len2 = xP + W2, yb2 = (m1 + kc) * R;
  const f1 = flight((xP + W2) / 2, (z0 + z1) / 2, 0, fw, len1, len1 / 2 - NOSE, G1, m1, 0, 0, R, false);
  const f2 = flight((xP - W2) / 2, (zP - D2) / 2, HALF, fw, len2, len2 / 2, G2, m2, yb2, m1 + kc, R, true);
  const corner = fan ? { kind: 'leque', P: [xP, zP], polys: fanPolys(xP, zP, fw), ys: [1, 2, 3].map((j) => (m1 + j) * R), k0: m1 }
    : { kind: 'patamar', rect: [xP, -D2, W2, z1], y: (m1 + 1) * R, k: m1 };
  return {
    shape: 'l', n, rise: R, w, d, h, fw, flights: [f1, f2], corner, spiral: null,
    rails(c) {
      // o corrimão de dentro do L: sobe o primeiro lance, dobra no pilar do canto e segue o segundo lance até a chegada
      c = Math.min(c, fw * 0.2);
      const H = RAIL_H, x1 = xP + c, z2 = zP - c, zf1 = z0 - NOSE, zs = zf1 - Math.min(0.08, G1 * 0.3);
      const p1 = (z) => R * (1 + (zf1 - z) / G1), p2 = (x) => yb2 + R * (1 + (xP - x) / G2);
      const xt = xP - (m2 - 1) * G2, xe = -W2 + Math.min(0.04, G2 * 0.2), y2 = p2(x1) + H;
      const r1 = [[x1, p1(zs) + H, zs], ...(fan ? [[x1, p1(z2) + H, z2]] : [[x1, corner.y + H, z1], [x1, corner.y + H, z2]])];
      const rails = [...(walled ? [] : [{ pts: r1 }]), { pts: [[x1, y2, z2], [xt, h + H, z2], [xe, h + H, z2]] }];
      if (outer) {                                                            // o L solto no meio do cômodo: o lado de fora também
        const xo = W2 - c, zo = -D2 + c;
        rails.push({ pts: [[xo, p1(zs) + H, zs], [xo, (fan ? p1(zP) : corner.y) + H, fan ? zP : z1], [xo, (fan ? corner.ys[1] : corner.y) + H, zo],
          [xP, yb2 + H, zo], [xt, h + H, zo], [xe, h + H, zo]] });
      }
      return { rails, newels: [{ x: x1, z: z2, y1: Math.max(walled ? 0 : r1[r1.length - 1][1], y2) + 0.04, ground: true }] };
    },
  };
}

/** Escada em U virando à esquerda: o primeiro lance sobe pelo lado direito, o patamar ocupa o fundo inteiro e o segundo lance
 *  volta pelo lado esquerdo até a frente. Entre os dois fica um vão estreito, com o corrimão de dentro. null = não cabe. */
function uShape(w, d, h, said) {
  const W2 = w / 2, D2 = d / 2;
  let best = null;
  for (const n of riserCounts(h)) {
    const R = h / n, m1 = Math.ceil((n - 1) / 2), m2 = n - 1 - m1;
    if (m2 < 1) continue;
    for (const fw of widthsFor(said, (w - 0.1) / 2, 0.55)) {
      const L1 = d - fw - NOSE;                                               // o patamar é pelo menos tão fundo quanto o lance é largo
      if (L1 < 0.2) continue;
      const G = Math.min(GOING_MAX, L1 / m1), c = stepCost(R, G) + widthCost(fw, said);
      if (!best || c < best.c) best = { c, n, R, fw, m1, m2, G, L1 };
    }
  }
  if (!best) return null;
  const { n, R, fw, m1, m2, G, L1 } = best, zL = -D2 + fw + (L1 - m1 * G), xA = W2 - fw, xB = -W2 + fw, yL = (m1 + 1) * R, len = D2 - zL;
  const f1 = flight((xA + W2) / 2, (D2 + zL) / 2, 0, fw, len, len / 2 - NOSE, G, m1, 0, 0, R, false);
  const f2 = flight((xB - W2) / 2, (D2 + zL) / 2, Math.PI, fw, len, len / 2, G, m2, yL, m1 + 1, R, true);   // o segundo lance tem um degrau a menos: chega mais folgado
  return {
    shape: 'u', n, rise: R, w, d, h, fw, flights: [f1, f2], corner: { kind: 'patamar', rect: [-W2, -D2, W2, zL], y: yL, k: m1 }, spiral: null,
    rails(c) {
      c = Math.min(c, fw * 0.2);
      const H = RAIL_H, x1 = xA + c, x2 = xB - c, zl = zL - c, zf1 = D2 - NOSE, zs = zf1 - Math.min(0.08, G * 0.3);
      const p1 = (z) => R * (1 + (zf1 - z) / G), p2 = (z) => yL + R * (1 + (z - zL) / G);
      const zt = zL + (m2 - 1) * G, ze = D2 - Math.min(0.04, G * 0.2), y2 = p2(zl) + H;
      return {
        rails: [{ pts: [[x1, p1(zs) + H, zs], [x1, yL + H, zL], [x1, yL + H, zl], [x2, yL + H, zl]] }, { pts: [[x2, y2, zl], [x2, h + H, zt], [x2, h + H, ze]] }],
        newels: [{ x: x1, z: zl, y1: yL + H + 0.04, ground: true }, { x: x2, z: zl, y1: Math.max(yL + H, y2) + 0.04, ground: true }],
      };
    },
  };
}

/** Escada caracol girando à esquerda (o pilar fica à esquerda de quem sobe): cunhas em volta do pilar central num círculo
 *  inscrito na caixa. O primeiro espelho fica no raio que aponta para +X, de frente para quem chega por +Z; o giro por degrau
 *  fecha um múltiplo de 90° até o patamar, um quarto da caixa no nível de cima, e uma volta inteira tem de dar altura de cabeça. */
function spiralShape(w, d, h) {
  const R = Math.min(w, d) / 2, W2 = w / 2, D2 = d / 2;
  if (R < 0.4) return null;                                               // menos de 80 cm de diâmetro não é escada de gente
  const rp = clamp(R * 0.08, 0.04, 0.08), rw = rp + (R - rp) * 0.6;       // o pilar e a linha por onde se pisa
  let best = null;
  for (const n of riserCounts(h)) {
    if (n < 4) continue;
    const rise = h / n;
    for (let q = 1; q <= 24; q++) {                                       // quantos quartos de volta até o patamar
      const th = (q * HALF) / (n - 1);
      if (th > 0.75) break;
      const wraps = (n - 1) * th + HALF > TAU, turn = (TAU / th) * rise;
      const c = stepCost(rise, th * rw) + (wraps ? Math.max(0, 2.05 - turn) * 4 : 0) + Math.max(0, 0.33 - th) * 3;
      if (!best || c < best.c) best = { c, n, rise, th };
    }
  }
  if (!best) return null;
  const { n, rise, th } = best, a0 = HALF, aTop = a0 + (n - 1) * th, dir = (a) => [Math.round(Math.sin(a)), Math.round(Math.cos(a))];
  const u1 = dir(aTop), u2 = dir(aTop + HALF), E1 = Math.abs(u1[0]) * W2 + Math.abs(u1[1]) * D2, E2 = Math.abs(u2[0]) * W2 + Math.abs(u2[1]) * D2;
  const at = (a, b) => [a * u1[0] + b * u2[0], a * u1[1] + b * u2[1]];      // a ao longo do último espelho, b para dentro do patamar
  return {
    shape: 'caracol', n, rise, w, d, h, fw: R - rp, flights: [], corner: null,
    spiral: { R, rp, rw, th, a0, spin: 1, quad: [at(0, -NOSE), at(E1, -NOSE), at(E1, E2), at(0, E2)] },
    arrival: [[...at(E1, 0), ...at(E1, E2)], [...at(0, E2), ...at(E1, E2)]],
    rails(c) {
      // a hélice por fora dos degraus e, no patamar, a borda que dá para o vão dos degraus de baixo
      const rr = R - c, pts = [], as = a0 + th * 0.3, k = Math.max(2, Math.ceil((aTop - as) / 0.16)), e0 = at(c, rp + 0.05), e1 = at(c, E2 - 0.04);
      for (let i = 0; i <= k; i++) { const a = as + ((aTop - as) * i) / k; pts.push([rr * Math.sin(a), rise * (1 + (a - a0) / th) + RAIL_H, rr * Math.cos(a)]); }
      return { rails: [{ pts, smooth: true }, { pts: [[e0[0], h + RAIL_H, e0[1]], [e1[0], h + RAIL_H, e1[1]]] }], newels: [] };
    },
  };
}

/** A cunha de um degrau do caracol: do pilar até o círculo de fora, com o bocel avançando sobre o degrau de baixo. */
function sectorOf(S, k) {
  const a0 = S.a0 + k * S.th - Math.min(NOSE / S.rw, S.th * 0.15), a1 = S.a0 + (k + 1) * S.th, seg = Math.max(3, Math.ceil((a1 - a0) / 0.12)), pts = [];
  for (let i = 0; i <= seg; i++) { const a = a0 + ((a1 - a0) * i) / seg; pts.push([S.spin * S.R * Math.sin(a), S.R * Math.cos(a)]); }
  pts.push([S.spin * S.rp * Math.sin(a1), S.rp * Math.cos(a1)], [S.spin * S.rp * Math.sin(a0), S.rp * Math.cos(a0)]);
  return pts;
}

/** Cada degrau no chão da caixa: { pts (polígono [x, z]), y (altura do piso), k (0 = o primeiro) }. */
function stepsOf(lay) {
  const out = [];
  for (const f of lay.flights) treadsOf(f).forEach(([v0, v1], j) => {
    const a = f.fw / 2;
    out.push({ pts: [[-a, v0], [a, v0], [a, v1], [-a, v1]].map(([u, v]) => onFlight(f, u, v)), y: f.yb + (j + 1) * f.R, k: f.k0 + j });
  });
  const C = lay.corner, S = lay.spiral;
  if (C && C.rect) { const [x0, z0, x1, z1] = C.rect; out.push({ pts: [[x0, z0], [x1, z0], [x1, z1], [x0, z1]], y: C.y, k: C.k }); }
  if (C && C.polys) C.polys.forEach((pts, j) => out.push({ pts, y: C.ys[j], k: C.k0 + j }));
  if (S) {
    for (let k = 0; k < lay.n - 1; k++) out.push({ pts: sectorOf(S, k), y: (k + 1) * lay.rise, k });
    out.push({ pts: S.quad, y: lay.h, k: lay.n - 1 });
  }
  return out.sort((p, q) => p.k - q.k);
}

/** Espelha em X o desenho de uma escada que vira à esquerda: a mesma escada, virando à direita. */
function mirrorLayout(lay) {
  const flip = (p) => [-p[0], p[1]], C = lay.corner, S = lay.spiral, rails = lay.rails;
  for (const f of lay.flights) { f.cx = -f.cx; f.ang = -f.ang; }                // o lance é simétrico: basta levar o centro e o giro
  if (C && C.rect) C.rect = [-C.rect[2], C.rect[1], -C.rect[0], C.rect[3]];
  if (C && C.polys) { C.polys = C.polys.map((p) => p.map(flip)); C.P = flip(C.P); }
  if (S) { S.spin = -S.spin; S.quad = S.quad.map(flip); }
  if (lay.arrival) lay.arrival = lay.arrival.map(([x0, z0, x1, z1]) => [-x0, z0, -x1, z1]);   // a dos lances sai deles, depois
  lay.rails = (c) => {
    const r = rails(c);
    return { rails: r.rails.map((q) => ({ ...q, pts: q.pts.map(([x, y, z]) => [-x, y, z]) })), newels: r.newels.map((nw) => ({ ...nw, x: -nw.x })) };
  };
}

/** O desenho da escada de um item da planta (as medidas e o texto dele; a posição no cômodo só ajuda a achar as paredes):
 *  { shape, n, rise, fw, flights, corner, spiral, steps, arrival, rails(inset), glass }. Uma forma que não cabe na caixa vira
 *  a escada reta. Não monta malha nenhuma: a casa usa isto para abrir o vão no piso de cima. */
export function stairLayout(it) {
  const w = clamp(Number(it.w) || 1, 0.3, 40), d = clamp(Number(it.d) || 2.8, 0.3, 40), h = clamp(Number(it.h) || 2.7, 0.05, 20);
  const hint = hintOf(it), wall = wallOf(hint), said = saidWidth(hint);
  let shape = stairShape(hint), lay = null;
  if (shape === 'l') lay = lShape(w, d, h, said, /leque|balancead/.test(hint), wall === 2, /dois lados|ambos os lados|\bsolta\b|no meio d/.test(hint));
  else if (shape === 'u') lay = uShape(w, d, h, said);
  else if (shape === 'caracol') lay = spiralShape(w, d, h);
  if (lay) {
    // vira para o lado dito; sem dizer, o primeiro lance encosta na parede e a curva vai para o lado livre
    let turn = turnOf(hint);
    if (!turn) {
      const near = nearWalls({ ...it, w, d });
      turn = wall === 1 || wall === -1 ? -wall : near.left !== near.right ? (near.left ? 1 : -1) : shape === 'caracol' ? -1 : 1;
    }
    if (turn > 0) mirrorLayout(lay);
  } else {
    shape = 'reta';
    const both = /(corrimao|guarda.?corpo)[^.;]{0,30}(dos dois lados|nos dois lados|de ambos)|\bsolta\b/.test(hint);
    lay = straightShape(w, d, h, wall === 2 ? [] : both ? [-1, 1] : [openSide({ ...it, w, d }, hint)]);
    // a caixa mais larga que funda é a escada encostada na parede com o comprimento ao longo dela (a planta põe a largura do
    // móvel de parede ao longo da parede): subindo pela profundidade, contra a parede, ela viraria uma parede de degraus — o
    // lance corre ao longo da largura quando ali o degrau fica mais confortável. Uma ponta no canto (parede do lado): o pé fica
    // nela e a chegada lá em cima, longe do canto, com chão livre em volta (no pé, sobe-se pela frente do primeiro degrau)
    if (w > d && d >= 0.55) {
      // sem parede na ponta que dá para o norte ou o oeste (dessas o desenho sabe a distância), a chegada fica nela e o pé na
      // outra, que pode estar no canto sul ou leste, que ele não enxerga
      const near = nearWalls({ ...it, w, d }), q = (((Math.round(Number(it.rot) || 0) % 360) + 360) % 360) / 90, backed = !!it.wall || near.back;
      const ang = near.left !== near.right ? (near.left ? -HALF : HALF) : q === 1 || q === 2 ? -HALF : HALF;
      const front = ang > 0 ? -1 : 1;                                         // o lado de quem sobe que dá para a frente (+Z) da caixa
      const side = straightShape(w, d, h, wall === 2 ? [] : both || !backed ? [-1, 1] : [front], ang);
      if (side.cost + 0.02 < lay.cost) lay = side;
    }
  }
  lay.steps = stepsOf(lay);
  if (!lay.spiral) lay.arrival = arrivalOf(lay.flights.find((f) => f.top));
  lay.glass = /vidro/.test(hint);
  return lay;
}

/** A altura do piso de degrau sob (x, z) — o mais alto que não passa de `below` (no caracol, a volta de cima fica por cima). */
function surfaceAt(lay, x, z, below = Infinity) {
  let y = 0;
  for (const s of lay.steps) {
    if (s.y <= y || s.y > below + 1e-6) continue;
    let inside = false;
    for (let i = 0, j = s.pts.length - 1; i < s.pts.length; j = i++) {
      const [xi, zi] = s.pts[i], [xj, zj] = s.pts[j];
      if ((zi > z) !== (zj > z) && x < ((xj - xi) * (z - zi)) / (zj - zi) + xi) inside = !inside;
    }
    if (inside) y = s.y;
  }
  return y;
}

/** Perfil desenhado em (z, y), estendido `thick` em X e centrado em x: as laterais dos lances. */
function cheek(pts, thick, material, x) {
  const m = extrude(pts, thick, material, x, 0, 0);
  m.rotation.y = -HALF;
  return m;
}
/** Placa deitada com o contorno `pts` ([x, z]), de y0 a y1: os degraus em cunha do leque e do caracol. */
function plate(pts, y0, y1, material) {
  const m = extrude(pts.map(([x, z]) => [x, -z]), Math.max(1e-3, y1 - y0), material);
  m.rotation.x = -HALF;
  m.position.y = (y0 + y1) / 2;
  return m;
}

/** O perfil (v, y) do corpo de alvenaria de um lance: os degraus em dente de serra sobre uma laje inclinada (por baixo fica livre,
 *  cabe um armário); o lance que sai de um patamar tem a laje morrendo na face dele. */
function sawProfile(f, tt, tv) {
  const pts = [], slope = f.R / f.G, top = f.yb + f.m * f.R, vEnd = -f.len / 2, vb = f.zf - f.m * f.G, low = top - tt - tv;
  for (let j = 0; j < f.m; j++) pts.push([f.zf - j * f.G, j ? f.yb + j * f.R - tt : f.yb], [f.zf - j * f.G, f.yb + (j + 1) * f.R - tt]);
  pts.push([vEnd, top - tt]);
  if (f.yb > 0 || low > 0.02) {
    pts.push([vEnd, low]);
    if (vb > vEnd + 1e-3) pts.push([vb, low]);                              // degrau de chegada comprido: a laje segue reta por baixo dele
    pts.push(f.yb > 0 ? [f.zf, f.yb - tt - tv] : [f.zf - (tt + tv) / slope, 0]);
  } else pts.push([vEnd, 0]);
  return pts;
}
/** O perfil (v, y) da viga lateral de um lance vazado: acompanha os bocéis por cima e corre paralela a eles por baixo. */
function stringerProfile(f, tt) {
  const up = f.m > 1 ? 0.03 : 0, below = tt + 0.06;                       // o lance de um degrau só não sobe a viga acima do piso dele
  const slope = f.R / f.G, top = f.yb + f.m * f.R, vEnd = -f.len / 2, vt = f.zf - (f.m - 1) * f.G, vb = f.zf - f.m * f.G;
  const pts = f.yb > 0 ? [[f.zf, f.yb - below], [f.zf, f.yb + f.R + up]] : [[f.zf + NOSE, 0], [f.zf + NOSE, f.R - NOSE * slope + up]];
  pts.push([vt, top], [vEnd, top], [vEnd, Math.max(0, top - below)]);
  if (f.yb > 0 || top - below > 0) {
    if (vb > vEnd + 1e-3) pts.push([vb, top - below]);
    if (!f.yb) pts.push([f.zf - below / slope, 0]);
  }
  return pts;
}
/** Placa de vidro sob um trecho do corrimão (de `a` a `b`, na altura do corrimão), acompanhando a inclinação dele. */
function pane(a, b, material) {
  const dx = b[0] - a[0], dz = b[2] - a[2], len = Math.hypot(dx, dz), lift = 0.06, drop = 0.05;
  if (len < 0.05) return null;
  const m = extrude([[0, a[1] - RAIL_H + lift], [len, b[1] - RAIL_H + lift], [len, b[1] - drop], [0, a[1] - drop]], 0.012, material);
  m.rotation.y = Math.atan2(-dz, dx);
  m.position.set(a[0], 0, a[2]);
  return m;
}

/** O guarda-corpo dos lados abertos: corrimão, pilaretes nas pontas e nas quinas, os pilares do canto e balaústres finos (ou uma
 *  placa de vidro por trecho). */
function railing(lay, set, o) {
  const { bits, railMat, iron, rr, post } = o, posts = [];
  for (const nw of set.newels) {
    const y0 = o.open && nw.ground ? 0 : surfaceAt(lay, nw.x, nw.z, nw.y1 - RAIL_H * 0.5);   // na vazada o pilar do canto vem do chão e segura a curva
    bits.add(cyl(post * 1.6, nw.y1 - y0, iron, nw.x, y0, nw.z, { seg: 12 }), ball(post * 1.9, railMat, nw.x, nw.y1, nw.z, { seg: 12 }));
    posts.push([nw.x, nw.z]);
  }
  for (const rail of set.rails) {
    const P = rail.pts;
    if (P.length < 2) continue;
    if (rail.smooth) bits.add(tube(P, rr, railMat, { seg: P.length * 2 }));
    else for (let i = 1; i < P.length; i++) bits.add(stick(P[i - 1], P[i], rr, railMat, { seg: 12 }));
    const joints = rail.smooth ? [P[0], P[P.length - 1]] : P;
    for (const p of joints) {
      bits.add(ball(rr, railMat, p[0], p[1], p[2], { seg: 12 }));
      if (posts.some(([x, z]) => Math.hypot(x - p[0], z - p[2]) < 0.06)) continue;
      const y0 = surfaceAt(lay, p[0], p[2], p[1] - RAIL_H * 0.5);
      if (p[1] - y0 > 0.05) bits.add(cyl(post, p[1] - y0, iron, p[0], y0, p[2], { seg: 10 }));
      posts.push([p[0], p[2]]);
    }
    if (o.glass) { for (let i = 1; i < P.length; i++) bits.add(pane(P[i - 1], P[i], o.glass)); continue; }
    // balaústres a cada ~12 cm ao longo do corrimão, do piso do degrau embaixo até ele
    let carry = 0.06;
    for (let i = 1; i < P.length; i++) {
      const a = P[i - 1], b = P[i], len = Math.hypot(b[0] - a[0], b[2] - a[2]);
      for (let s = carry; s < len; s += 0.12) {
        const t = s / len, x = lerp(a[0], b[0], t), y = lerp(a[1], b[1], t), z = lerp(a[2], b[2], t);
        if (posts.some(([px, pz]) => Math.hypot(px - x, pz - z) < 0.05)) continue;
        const y0 = surfaceAt(lay, x, z, y - RAIL_H * 0.5);
        if (y - y0 > 0.12) bits.add(cyl(Math.min(0.007, post * 0.4), y - y0, iron, x, y0, z, { seg: 6 }));
      }
      carry = (((carry - len) % 0.12) + 0.12) % 0.12;
    }
  }
}

// ---------------------------------------------------------------------------------------------- os construtores
export const BUILDERS = {
  tapete(it) {
    const { rnd } = it, hint = hintOf(it), doormat = /capacho/.test(hint), pair = pick(rnd, RUGS);
    const c = it.color || (doormat ? '#9a7448' : pair[0]);
    const c2 = it.color2 || (doormat ? '#2a2b2e' : it.color ? (lum(c) > 0.45 ? dim(c, 0.68) : dim(c, 1.5)) : pair[1]);
    const m = { field: mat.fabric(c), edge: doormat ? mat.rubber(c2) : mat.fabric(c2), tone: mat.fabric(mix(c, c2, 0.5)),
      pale: mat.fabric(lum(c) > 0.72 ? mix(c, c2, 0.22) : dim(c, 1.2)), yarn: mat.fabric(mix(c, '#f2ead8', 0.6)) };
    const g = /redond|circular|oval/.test(hint) ? roundRug(it, m) : flatRug(it, m, hint, doormat);
    g.traverse((o) => { if (o.isMesh) o.castShadow = false; });                                     // rente ao chão: recebe sombra, não projeta
    return g;
  },

  cortina(it) {
    const { w, d, h, rnd } = it, hint = hintOf(it);
    if (/persiana|veneziana|\brolo\b|romana|\bpainel\b/.test(hint)) return blind(it, hint, /\brolo\b|romana|\bpainel\b|blackout|tela/.test(hint) && !/horizontal|lamina/.test(hint));
    const c = it.color || '#e8e2d4', cloth = mat.fabric(c);
    const metal = it.color2 ? hardware(it.color2) : mat.metal(lum(c) > 0.42 ? GRAPHITE : STEEL, 0.42);
    const g = grp(), bits = bundle();
    const rr = clamp(d * 0.11, 0.004, 0.016), fr = rr * 1.9, ringR = rr * 2, tr = rr * 0.3;          // varão, ponteira e argola
    const yr = h - fr, zr = -d / 2 + Math.max(rr * 2.6, d * 0.26);                                  // o varão fica afastado da parede: as argolas passam atrás
    g.add(rod(rr, w - 2 * fr, metal, 0, yr, zr, 'x', { seg: 16 }));
    for (const s of [-1, 1]) g.add(ball(fr, metal, s * (w / 2 - fr), yr, zr, { seg: 16 }));         // ponteiras
    const bx = w / 2 - fr * 2.7;
    for (const x of w > 2.6 ? [-bx, 0, bx] : [-bx, bx]) {                                           // suportes: a sapata na parede e o braço até o varão
      bits.add(rod(rr * 1.7, Math.min(0.006, d * 0.08), metal, x, yr, -d / 2 + Math.min(0.003, d * 0.04), 'z', { seg: 14 }));
      bits.add(rod(rr * 0.55, zr + d / 2, metal, x, yr, (zr - d / 2) / 2, 'z', { seg: 8 }));
    }

    // dois panos abertos para os lados (o meio fica livre: a janela aparece), cada um uma superfície só, em pregas
    const xo = w / 2 - fr * 3.5, pw = Math.max(xo - w * 0.125, w * 0.06), n = Math.max(2, Math.round(pw / clamp(d * 1.15, 0.05, 0.15)));
    const yTop = yr - rr * 2.9, yBot = Math.min(0.03, h * 0.012), th = Math.min(0.004, d * 0.05);
    const A = Math.max(0.001, (d / 2 - zr - th - 0.002) / 2.3);                                     // meia onda da prega: o pano fica todo na frente do varão
    const vs = [0, 0.02, 0.06, 0.3, 0.55, 0.8, 1], nu = n * 10, sc = sculptor(), uvOf = (p) => [p[0] * 2, p[1] * 2];
    for (const s of [-1, 1]) {
      const k1 = rnd() * TAU, k2 = rnd() * TAU, k3 = 0.5 + rnd() * 0.5;
      const point = (u, v, back) => {                                                               // u: de fora (0) para o meio (1); v: de cima (0) até a barra (1)
        const open = 0.5 + 0.5 * Math.min(1, v / 0.06);                                             // junto das argolas a prega é mais fechada
        const ph = TAU * n * u + 0.8 * v * Math.sin(TAU * u * k3 + k1);                             // e, descendo, ela "anda" um pouco
        const z = zr + A * open * (1 - Math.cos(ph)) + 0.25 * A * v * Math.sin(ph * 0.5 + k2) - (back ? th : 0);
        return [s * (xo - pw * u * (1 + 0.04 * v)), lerp(yTop, yBot, v), z];
      };
      const sheet = (back) => vs.map((v) => Array.from({ length: nu + 1 }, (_, i) => point(i / nu, v, back)));
      const front = sheet(false), rear = sheet(true), last = vs.length - 1;
      sc.rows(front, s < 0, uvOf).rows(rear, s > 0, uvOf);                                          // frente e avesso
      sc.rows([front[0], rear[0]], s > 0, uvOf).rows([front[last], rear[last]], s < 0, uvOf);       // as bordas de cima e de baixo
      sc.rows(front.map((row, j) => [row[0], rear[j][0]]), s > 0, uvOf);                            // e as duas laterais: o pano tem espessura
      sc.rows(front.map((row, j) => [row[nu], rear[j][nu]]), s < 0, uvOf);
      for (let k = 0; k <= n; k++) {                                                                // uma argola em cada fundo de prega
        bits.add(hoop(ringR, tr, metal, s * (xo - (pw * k) / n), yr + rr - (ringR - tr), zr));
      }
    }
    g.add(sc.mesh(cloth), ...bits.build());
    return g;
  },

  quadro(it) {
    const { w, d, h, rnd } = it, hint = hintOf(it), g = grp();
    const pair = pick(rnd, ART), c1 = it.color || pair[0], c2 = it.color2 || (it.color ? pick(rnd, ART)[1] : pair[1]);
    const paper = ink(PAPER);
    if (/fotos|porta.?retratos|galeria|retratos|familia/.test(hint)) {                              // parede de fotos: várias molduras pequenas
      const cols = clamp(Math.round(w / 0.3), 1, 5), rows = clamp(Math.round(h / 0.3), 1, 4), gap = clamp(Math.min(w, h) * 0.05, 0.004, 0.05);
      const cw = (w - gap * (cols - 1)) / cols, ch = (h - gap * (rows - 1)) / rows;
      const frame = finish(it.color2 || pick(rnd, FRAMES), 0.5), mount = ink(it.color || PAPER), bits = bundle();
      for (let j = 0; j < rows; j++) for (let i = 0; i < cols; i++) {
        bits.add(framed(cw, ch, d, -w / 2 + cw / 2 + i * (cw + gap), j * (ch + gap), { frame, paper: mount, mount: true, fw: clamp(Math.min(cw, ch) * 0.07, 0.004, 0.03) }, (cv) => photo(cv, rnd)));
      }
      bits.into(g);
      return g;
    }
    const poster = /poster|cartaz|foguete|mapa|filme/.test(hint), single = /foto|retrato/.test(hint);
    const frameC = /moldura (preta|escura)/.test(hint) ? '#1f1f22' : /moldura branca/.test(hint) ? LINEN : /moldura (de madeira|dourada)|madeira/.test(hint) ? '#b08a5e'
      : poster ? '#1f1f22' : pick(rnd, FRAMES);
    const t = { c1, c2, mid: mix(c1, c2, 0.5), dark: dim(mix(c1, '#2a2b30', 0.6), 0.9), bg: lum(c1) > 0.8 ? dim(c1, 0.94) : PAPER };
    const style = /foguete|espac/.test(hint) ? artRocket : single ? photo : /paisagem|montanha|serra|praia|mar\b|por do sol|natureza/.test(hint) ? artHorizon
      : /arco|boho|iris/.test(hint) ? artArches : pick(rnd, [artBlocks, artArches, artShapes, artHorizon, artShapes]);
    const o = { frame: finish(frameC, 0.5), paper, mount: !poster && style !== artRocket && rnd() < 0.6, fw: clamp(Math.min(w, h) * (poster ? 0.03 : 0.055), 0.004, 0.05) };
    g.add(framed(w, h, d, 0, 0, o, (cv) => style(cv, style === photo ? rnd : t, rnd)));
    return g;
  },

  espelho(it) {
    const { w, d, h, rnd } = it, hint = hintOf(it), g = grp(), glass = mat.mirror();
    const led = /led|iluminad|camarim/.test(hint);
    const fc = it.color || pick(rnd, [GRAPHITE, BRASS, OAK, LINEN, GRAPHITE]);
    const frame = led ? mat.glow('#fff4dc', 1.1) : woody(fc) ? mat.wood(fc) : lum(fc) > 0.75 ? mat.paint(fc, 0.4) : mat.metal(fc, 0.4);
    const backing = mat.basic('#4a443d', 0.9), pt = Math.min(0.003, d * 0.2);                        // o fundo de MDF e a espessura do vidro
    if (/armario|gabinete/.test(hint)) {                                                            // armarinho de banheiro: portas de espelho
      const body = mat.paint(it.color || LINEN, 0.4), n = clamp(Math.round(w / 0.32), 1, 4), e = Math.min(0.008, w * 0.02), cw = (w - 2 * e) / n;
      g.add(rbox(w, h, d - pt, body, 0, 0, -pt / 2, Math.min(0.004, d * 0.2)));
      for (let i = 0; i < n; i++) {
        const x = -w / 2 + e + cw * (i + 0.5);
        g.add(box(cw - 0.004, h - 2 * e, pt, glass, x, e, d / 2 - pt / 2));
        g.add(box(Math.min(0.03, cw * 0.2), Math.min(0.006, h * 0.02), pt, mat.chrome(), x + (i < n / 2 ? 1 : -1) * (cw / 2 - Math.min(0.03, cw * 0.2)), e + 0.004, d / 2 - pt / 2 + 0.0004));
      }
      return g;
    }
    if (/redond|circular|oval/.test(hint)) {                                                        // redondo (ou oval): aro em toda a volta
      const R = Math.min(w, h) / 2, tr = Math.min(d / 2, R * 0.07), round = grp();
      round.add(torus(R - tr, tr, frame, 0, 0, d / 2 - tr, { upright: true, seg: 56 }));
      round.add(disc(R - tr, R - tr, d - tr, backing, 0, 0, -tr / 2, 48));
      round.add(disc(R - tr * 1.2, R - tr * 1.2, pt, glass, 0, 0, d / 2 - tr - pt / 2 + pt, 48));
      round.scale.set(w / (2 * R), h / (2 * R), 1);
      round.position.y = h / 2;
      g.add(led ? tag(round, 'lamp') : round);
      return g;
    }
    const fw = clamp(Math.min(w, h) * (led ? 0.03 : 0.035), 0.004, 0.03), r = Math.min(0.004, fw * 0.3, d * 0.3), bars = [];
    bars.push(chamfer(w, fw, d, frame, 0, 0, 0, r), chamfer(w, fw, d, frame, 0, h - fw, 0, r));
    for (const s of [-1, 1]) bars.push(chamfer(fw, h - 2 * fw + 2 * r, d, frame, s * (w / 2 - fw / 2), fw - r, 0, r));
    const rim = fuse(bars, frame);
    g.add(led ? tag(rim, 'lamp') : rim);                                                            // a moldura de luz ilumina o banheiro à noite
    g.add(box(w - fw, h - fw, d * 0.6, backing, 0, fw / 2, -d * 0.2));
    g.add(box(w - 2 * fw + 0.002, h - 2 * fw + 0.002, pt, glass, 0, fw - 0.001, d * 0.1 + pt / 2));
    return g;
  },

  relogio(it) {
    const { w, d, h, rnd } = it, g = grp(), bits = bundle();
    const a = w / 2, b = h / 2, R = Math.min(a, b);                                                 // oval quando w ≠ h; os ponteiros seguem o raio menor
    const cc = it.color || pick(rnd, [GRAPHITE, GRAPHITE, BRASS, '#a57c52', '#5f7f78', '#b5523b']);
    const fc = it.color2 || '#f7f4ec', dark = lum(fc) < 0.45;
    const body = woody(cc) ? mat.wood(cc) : lum(cc) < 0.25 ? mat.plastic(cc, 0.35) : mat.metal(cc, 0.35);
    const face = mat.paint(fc, 0.6), markMat = mat.paint(dark ? '#f1ede4' : '#1d1d20', 0.5);
    const tr = Math.min(d * 0.3, R * 0.09), zf = d / 2 - tr * 1.7, e = Math.min(0.0012, d * 0.04);   // aro, plano do mostrador e passo das camadas
    g.add(disc(a - tr * 0.4, b - tr * 0.4, zf + d / 2, body, 0, b, (zf - d / 2) / 2, 48));           // caixa
    const rim = torus(R - tr, tr, body, 0, 0, 0, { upright: true, seg: 56 });
    rim.scale.set((a - tr) / (R - tr), (b - tr) / (R - tr), 1);
    rim.position.set(0, b, d / 2 - tr);
    g.add(rim);
    g.add(disc(a - tr * 1.6, b - tr * 1.6, e, face, 0, b, zf + e / 2, 48));                          // mostrador
    const ra = a - tr * 1.6, rb = b - tr * 1.6, rh = Math.min(ra, rb);
    for (let k = 0; k < 12; k++) {                                                                  // as doze marcas (as dos quartos, maiores)
      const th = (k / 12) * TAU, big = k % 3 === 0, len = rh * (big ? 0.2 : 0.11), wd = rh * (big ? 0.06 : 0.03);
      const mark = box(wd, len, e, markMat, 0, -len / 2, 0);
      const holder = grp(mark);
      holder.position.set(Math.sin(th) * (ra - len * 0.5 - rh * 0.07), b + Math.cos(th) * (rb - len * 0.5 - rh * 0.07), zf + e * 1.5);
      holder.rotation.z = -th;
      bits.add(holder);
    }
    const hour = Math.floor(rnd() * 12), minute = Math.floor(rnd() * 12) * 5 + 2;
    const hand = (len, wd, angle, layer, material) => {                                             // ponteiro: nasce um pouco atrás do eixo e gira em Z
      const holder = grp(chamfer(wd, len * 1.16, e * 1.5, material, 0, -len * 0.16, 0, wd * 0.3));
      holder.position.set(0, b, zf + e * (2 + layer * 1.6));
      holder.rotation.z = -angle;
      return holder;
    };
    g.add(hand(rh * 0.5, rh * 0.075, ((hour + minute / 60) / 12) * TAU, 1, markMat), hand(rh * 0.78, rh * 0.05, (minute / 60) * TAU, 2, markMat));
    g.add(hand(rh * 0.84, rh * 0.018, rnd() * TAU, 3, mat.paint('#c8433b', 0.5)));                   // o dos segundos, vermelho
    g.add(disc(rh * 0.07, rh * 0.07, e * 3, body, 0, b, zf + e * 8.5, 16));
    bits.into(g);
    return g;
  },

  luminaria_piso(it) {
    const { w, d, h, rnd } = it, hint = hintOf(it), g = grp();
    const short = Math.min(w, d), long = Math.max(w, d), R = short / 2;
    const metal = it.color ? hardware(it.color, 0.4) : pick(rnd, [mat.metal(GRAPHITE, 0.45), mat.metal(BRASS, 0.3), mat.metal('#d9d9d6', 0.35), mat.metal(GRAPHITE, 0.45)]);
    const cloth = mat.glow(it.color2 || '#fff0d6', 1), bulb = mat.glow('#fff6e0', 1.6);
    const pr = clamp(R * 0.06, 0.004, 0.014);                                                       // raio da haste

    if (/arco/.test(hint) || long > short * 1.7) {                                                  // de arco: o pé pesado numa ponta, a cúpula caindo na outra
      const lamp = grp(), bs = Math.min(short, long * 0.32), bh = clamp(h * 0.05, 0.02, 0.09), rd = Math.min(short / 2, long * 0.26, h * 0.16);
      const xb = -long / 2 + bs / 2, xe = long / 2 - rd, te = 0.5, rx = (xe - xb) / (1 + Math.cos(te)), xc = xb + rx;
      const ry = Math.min(h * 0.58 - pr, rx * 1.7), y1 = h - pr - ry;                                // vão curto: a haste sobe reta e só dobra no alto
      lamp.add(rbox(bs, bh, bs, mat.stone(lum(it.color || '#000000') > 0.5 ? '#3c3f44' : '#e6e3dc'), xb, 0, 0, Math.min(0.012, bh * 0.3)));
      const path = [[xb, bh * 0.6, 0], [xb, y1 * 0.6, 0]];
      for (let k = 0; k <= 12; k++) { const t = Math.PI - (k / 12) * (Math.PI - te); path.push([xc + rx * Math.cos(t), y1 + ry * Math.sin(t), 0]); }
      lamp.add(tube(path, pr, metal, { seg: 48 }));
      const ye = y1 + ry * Math.sin(te), dh = rd * 0.72, cord = Math.min(0.04, h * 0.03);
      lamp.add(cyl(pr * 0.5, cord + pr, metal, xe, ye - cord - pr, 0, { seg: 8 }));
      lamp.add(dome(rd, dh, metal, mat.glow('#fff0d6', 0.5), xe, ye - cord, 0));
      lamp.add(tag(ball(Math.min(rd * 0.34, dh * 0.4), bulb, xe, ye - cord - dh * 0.62, 0, { seg: 16 }), 'lamp'));
      if (d > w) lamp.rotation.y = -HALF;                                                           // caixa funda: o pé fica atrás, a cúpula vem para a frente
      g.add(lamp);
      return g;
    }

    const tripod = /tripe/.test(hint) || (!/haste|coluna|reta/.test(hint) && rnd() < 0.4);
    const sh = clamp(h * (tripod ? 0.24 : 0.2), Math.min(R * 0.9, h * 0.3), Math.min(R * 2, h * 0.4));   // altura da cúpula
    const fin = clamp(h * 0.012, 0.004, 0.02), yS = h - fin * 2 - sh / 2, taper = tripod ? 0.9 : pick(rnd, [0.9, 0.72, 0.56]);
    if (tripod) {                                                                                   // tripé de madeira
      const wood = it.color ? hardware(it.color) : mat.wood(pick(rnd, [OAK, WALNUT, '#3b2c22'])), lr = clamp(R * 0.07, 0.005, 0.018);
      const yh = yS - sh / 2 - Math.min(0.06, h * 0.04);                                            // o nó onde as três pernas se juntam
      for (let i = 0; i < 3; i++) {
        const a = HALF + (i * TAU) / 3;
        g.add(stick([Math.cos(a) * (R - lr) * 0.94, 0, Math.sin(a) * (R - lr) * 0.94], [Math.cos(a) * lr * 1.4, yh, Math.sin(a) * lr * 1.4], lr, wood, { rTop: lr * 0.8, seg: 12 }));
      }
      g.add(cyl(lr * 2.6, lr * 2.4, mat.metal(GRAPHITE, 0.45), 0, yh - lr * 1.2, 0, { seg: 18 }));
      g.add(cyl(pr, yS - yh, mat.metal(GRAPHITE, 0.45), 0, yh, 0, { seg: 10 }));
    } else {                                                                                        // haste reta num pé pesado
      const rb = Math.min(R * 0.78, 0.2), bh = clamp(h * 0.018, 0.008, 0.035);
      g.add(lathe(turned([[0, 0], [rb, 0, 1], [rb, bh * 0.55], [rb * 0.9, bh, 1], [pr * 2.4, bh * 1.05], [pr * 1.5, bh * 2], [0, bh * 2]]), metal, 0, 0, 0, 36));
      g.add(cyl(pr, yS - bh, metal, 0, bh, 0, { seg: 14 }));
    }
    g.add(cyl(pr * 1.9, sh * 0.16, mat.metal(GRAPHITE, 0.5), 0, yS - sh * 0.3, 0, { seg: 14 }));    // soquete
    g.add(ball(Math.min(R * 0.3, sh * 0.24), bulb, 0, yS + sh * 0.02, 0, { seg: 16 }));             // lâmpada
    g.add(tag(lampshade(R, R * taper, sh, cloth, 0, yS, 0), 'lamp'));
    const spokes = bundle();                                                                        // a aranha que segura a cúpula e o pináculo
    for (let i = 0; i < 3; i++) { const a = (i * TAU) / 3; spokes.add(stick([0, yS + sh / 2 - 0.002, 0], [Math.cos(a) * R * taper * 0.98, yS + sh / 2 - 0.002, Math.sin(a) * R * taper * 0.98], Math.min(0.002, pr * 0.4), metal, { seg: 6 })); }
    spokes.add(cyl(pr * 0.6, sh * 0.5 + fin, metal, 0, yS, 0, { seg: 8 }), ball(fin, metal, 0, h - fin, 0, { seg: 12 }));
    spokes.into(g);
    return g;
  },

  abajur(it) {
    const { w, d, h, rnd } = it, g = grp(), lamp = grp(), R = Math.min(w, d) / 2;
    const sh = h * 0.42, fin = Math.min(h * 0.03, R * 0.14), yS = h - fin * 2 - sh / 2, yb = yS - sh * 0.36;   // cúpula, pináculo e o topo da base
    const style = pick(rnd, ['bojudo', 'bojudo', 'coluna', 'cilindro', 'esfera']);
    const c = it.color || pick(rnd, ['#ece8df', '#7fa7b8', '#c0785a', '#5f6f66', '#d7b24a', '#2f3e55']);
    const body = style === 'coluna' ? finish(it.color || pick(rnd, [OAK, WALNUT, '#ece8df'])) : mat.ceramic(c);
    const brass = mat.metal(BRASS, 0.3), P = (list) => turned(list.map(([pr, py, k]) => [pr * R, py * yb, k]));
    const profile = { bojudo: [[0, 0], [0.42, 0], [0.44, 0.03], [0.36, 0.08], [0.6, 0.3], [0.66, 0.46], [0.52, 0.72], [0.22, 0.93], [0.16, 1], [0, 1]],
      coluna: [[0, 0], [0.5, 0, 1], [0.5, 0.05, 1], [0.22, 0.1], [0.13, 0.3], [0.21, 0.5], [0.11, 0.7], [0.17, 0.9], [0.11, 1], [0, 1]],
      cilindro: [[0, 0], [0.42, 0], [0.46, 0.03], [0.46, 0.9], [0.4, 0.97], [0.14, 1], [0, 1]],
      esfera: [[0, 0], [0.34, 0, 1], [0.34, 0.06, 1], [0.2, 0.1], [0.4, 0.22], [0.56, 0.4], [0.6, 0.56], [0.52, 0.76], [0.34, 0.92], [0.14, 1], [0, 1]] }[style];
    lamp.add(lathe(P(profile), body, 0, 0, 0, 36));
    lamp.add(cyl(R * 0.07, yS - yb + sh * 0.1, brass, 0, yb, 0, { seg: 10 }));                      // pescoço de latão
    lamp.add(cyl(R * 0.15, sh * 0.14, brass, 0, yb, 0, { seg: 14 }));
    lamp.add(ball(Math.min(R * 0.26, sh * 0.2), mat.glow('#fff6e0', 1.6), 0, yS - sh * 0.02, 0, { seg: 16 }));
    lamp.add(tag(lampshade(R, R * pick(rnd, [0.66, 0.78, 0.9]), sh, mat.glow(it.color2 || '#fff1d8', 1), 0, yS, 0), 'lamp'));
    lamp.add(cyl(R * 0.03, sh * 0.42 + fin, brass, 0, yS + sh * 0.08, 0, { seg: 8 }), ball(fin, brass, 0, h - fin, 0, { seg: 12 }));
    lamp.scale.set(w / (2 * R), 1, d / (2 * R));                                                    // caixa não quadrada: o abajur acompanha
    g.add(lamp);
    return g;
  },

  lustre(it) {
    const { w, d, h, rnd } = it, hint = hintOf(it), g = grp(), R = Math.min(w, d) / 2, long = Math.max(w, d);
    const mc = it.color || pick(rnd, [BRASS, GRAPHITE, BRASS, '#e9e6de']);
    const metal = lum(mc) > 0.8 ? mat.paint(mc, 0.4) : hardware(mc, 0.32), dark = mat.metal(GRAPHITE, 0.45);
    const glowC = it.color2 || '#fff1d6', bulb = mat.glow('#fff6e0', 1.6);
    const ch = clamp(h * 0.05, 0.006, 0.03), cr = clamp(R * 0.24, 0.02, 0.07), wire = clamp(R * 0.012, 0.0015, 0.004);   // canopla (presa no teto, em y = h) e fio
    const style = /plafon|sobrepor|embutid|painel/.test(hint) || h < R * 0.5 ? 'plafon' : /anel|aro\b|argola|led/.test(hint) ? 'anel'
      : /pendentes|trio|tres\b|trilho/.test(hint) || long > R * 3.2 ? 'trio' : /pendente|globo|industrial/.test(hint) ? 'pendente'
        : /lustre|candelabro|cristal|classic/.test(hint) ? 'bracos' : pick(rnd, ['pendente', 'bracos', 'anel']);

    if (style === 'plafon') {                                                                       // plafon: um prato de luz rente ao teto
      const round = grp(), fh = Math.min(h, R * 0.55), bh = fh * 0.4, gh = fh - bh;                 // altura da peça, do aro e do vidro
      round.add(lathe(turned([[0.9, 0], [1, 0, 1], [1, bh, 1], [0, bh]]), metal, 0, gh, 0, 48));
      round.add(tag(lathe(turned([[0, -gh / 2], [0.5, -gh * 0.42], [0.82, -gh * 0.1], [0.92, gh / 2]]), mat.glow(glowC, 1.1), 0, gh / 2, 0, 48), 'lamp'));
      round.scale.set(w / 2, 1, d / 2);
      g.add(round);
      if (h - fh > 0.02) {                                                                          // caixa mais alta que um plafon: ele desce numa haste
        g.add(cyl(wire * 2.5, h - ch - fh + 0.002, metal, 0, fh - 0.001, 0, { seg: 10 }));
        g.add(lathe(turned([[wire * 2.5, 0], [cr, ch * 0.5], [cr, ch, 1], [0, ch]]), metal, 0, h - ch, 0, 28));
      }
      return g;
    }
    if (style === 'trio') {                                                                         // três pendentes: em fila na caixa comprida, em cacho na quadrada
      const row = grp(), bulbs = [], inLine = long > R * 3.2;
      const rd = inLine ? Math.min(R, long / 6.6) : R * 0.44, dh = Math.min(rd * 0.9, h * 0.5), step = inLine ? long / 2 - rd : R - rd;
      if (inLine) row.add(rbox(long * 0.8, ch, Math.min(2 * R, 0.07), metal, 0, h - ch, 0, 0.004));
      else row.add(lathe(turned([[wire * 2, 0], [cr * 1.3, ch * 0.5], [cr * 1.3, ch, 1], [0, ch]]), metal, 0, h - ch, 0, 28));
      for (let i = 0; i < 3; i++) {
        const a = HALF + (i * TAU) / 3, x = inLine ? (i - 1) * step : Math.cos(a) * step, z = inLine ? 0 : Math.sin(a) * step;
        const yt = dh + (h - ch - dh) * [0.12, 0.3, 0][(Math.floor(rnd() * 3) + i) % 3];           // cada um numa altura
        if (inLine) row.add(cyl(wire, h - ch - yt, dark, x, yt, 0, { seg: 6 }));
        else row.add(stick([x, yt, z], [x * 0.25, h - ch, z * 0.25], wire, dark, { seg: 6 }));     // os fios abrem a partir da canopla
        row.add(dome(rd, dh, metal, mat.glow(glowC, 0.5), x, yt, z));
        bulbs.push(ball(Math.min(rd * 0.36, dh * 0.4), bulb, x, yt - dh * 0.62, z, { seg: 14 }));
      }
      row.add(tag(fuse(bulbs, bulb), 'lamp'));                                                      // as três lâmpadas contam como uma luz, no meio
      if (inLine && d > w) row.rotation.y = HALF;
      g.add(row);
      return g;
    }
    g.add(lathe(turned([[wire * 2, 0], [cr, ch * 0.5], [cr, ch, 1], [0, ch]]), metal, 0, h - ch, 0, 28));   // canopla
    if (style === 'anel') {                                                                         // anel de LED pendurado por três cabos
      const tr = clamp(R * 0.05, 0.004, 0.02), yR = Math.min(h * 0.3, tr * 4);
      g.add(torus(R - tr, tr, metal, 0, yR, 0, { seg: 56 }));
      g.add(tag(torus(R - tr, tr * 0.62, mat.glow(glowC, 1.3), 0, yR - tr * 0.62, 0, { seg: 56 }), 'lamp'));
      for (let i = 0; i < 3; i++) { const a = HALF + (i * TAU) / 3; g.add(stick([Math.cos(a) * (R - tr), yR, Math.sin(a) * (R - tr)], [Math.cos(a) * cr * 0.6, h - ch, Math.sin(a) * cr * 0.6], wire, dark, { seg: 6 })); }
      return g;
    }
    if (style === 'pendente') {                                                                     // um pendente só: cúpula de metal, globo de vidro ou tambor de tecido
      const kind = /globo|vidro|bola/.test(hint) ? 'globo' : /tecido|tambor|cupula/.test(hint) ? 'tambor' : it.color ? 'cupula' : pick(rnd, ['cupula', 'cupula', 'globo', 'tambor']);
      const dh = Math.min(kind === 'cupula' ? R * 0.9 : kind === 'globo' ? R * 2 : R * 1.1, h - ch - Math.min(0.05, h * 0.1));
      g.add(cyl(wire, h - ch - dh, dark, 0, dh, 0, { seg: 6 }));
      g.add(cyl(cr * 0.5, Math.min(0.04, dh * 0.25), metal, 0, dh - Math.min(0.01, dh * 0.08), 0, { seg: 16 }));   // o bocal onde o fio entra
      if (kind === 'cupula') {
        g.add(dome(R, dh, metal, mat.glow(glowC, 0.5), 0, dh, 0));
        g.add(tag(ball(Math.min(R * 0.34, dh * 0.4), bulb, 0, dh * 0.4, 0, { seg: 16 }), 'lamp'));
      } else if (kind === 'globo') g.add(tag(ball(dh / 2, mat.glow(glowC, 1.1), 0, dh / 2, 0, { sx: R / (dh / 2), sz: R / (dh / 2), seg: 32 }), 'lamp'));
      else {
        g.add(tag(lampshade(R, R, dh * 0.86, mat.glow(glowC, 1), 0, dh * 0.43, 0), 'lamp'));
        g.add(ball(Math.min(R * 0.3, dh * 0.3), bulb, 0, dh * 0.45, 0, { seg: 14 }));
      }
      return g;
    }
    // lustre de braços: coluna torneada no meio, braços em S, arandelas com velas e um pingente embaixo
    const n = /cristal/.test(hint) ? 8 : R > 0.42 ? 8 : pick(rnd, [5, 6, 6]), H = Math.min(h - ch - 0.01, R * 1.7), y0 = 0, yb = y0 + H * 0.34;
    const rc = clamp(R * 0.11, 0.008, 0.06), cup = Math.min(R * 0.13, 0.05), Ra = R - cup, parts = bundle(), bulbs = [], white = mat.paint('#f4f0e6', 0.5);
    g.add(cyl(wire * 1.6, h - ch - (y0 + H * 0.8), metal, 0, y0 + H * 0.8, 0, { seg: 8 }));          // haste até a canopla
    g.add(lathe(turned([[0, 0], [rc * 0.5, H * 0.02], [rc * 0.9, H * 0.1], [rc * 0.4, H * 0.2], [rc * 1.5, H * 0.3], [rc * 1.7, H * 0.38], [rc * 0.7, H * 0.5], [rc * 0.5, H * 0.66], [rc, H * 0.74],
      [rc * 0.3, H * 0.82], [0, H * 0.82]], 3), metal, 0, y0, 0, 28));
    for (let i = 0; i < n; i++) {
      const a = (i / n) * TAU + 0.3, cs = Math.cos(a), sn = Math.sin(a), P = (r, y) => [cs * r, y, sn * r];
      parts.add(tube([P(rc, yb), P(Ra * 0.4, yb - H * 0.12), P(Ra * 0.78, yb - H * 0.08), P(Ra, yb + H * 0.06)], clamp(R * 0.022, 0.002, 0.012), metal, { seg: 12, tension: 0.5 }));
      parts.add(lathe([[0, 0], [cup * 0.5, 0], [cup, cup * 0.34], [cup * 0.9, cup * 0.34], [0, cup * 0.2]], metal, cs * Ra, yb + H * 0.06, sn * Ra, 14));   // arandela
      parts.add(cyl(cup * 0.3, H * 0.16, white, cs * Ra, yb + H * 0.06 + cup * 0.2, sn * Ra, { seg: 10 }));                                              // vela
      bulbs.push(ball(cup * 0.42, bulb, cs * Ra, yb + H * 0.22 + cup * 0.2 + cup * 0.5, sn * Ra, { sy: 1.5, seg: 10 }));                                 // chama
      if (/cristal/.test(hint)) parts.add(ball(cup * 0.3, mat.glass('#eaf4f8', 0.5), cs * Ra, yb + H * 0.06 - cup * 0.5, sn * Ra, { sy: 1.6, seg: 8 }));
    }
    g.add(...parts.build(), tag(fuse(bulbs, bulb), 'lamp'));                                        // as chamas são uma malha só: a luz nasce no meio delas
    return g;
  },

  ventilador_teto(it) {
    const { w, d, h, rnd } = it, hint = hintOf(it), g = grp(), R = Math.min(w, d) / 2;
    const bc = it.color || pick(rnd, [LINEN, WALNUT, OAK, GRAPHITE, LINEN]);
    const bladeMat = woody(bc) ? mat.wood(bc) : mat.paint(bc, 0.4);
    const hc = it.color2 || (woody(bc) ? pick(rnd, [GRAPHITE, '#e9e6de', BRASS]) : bc);
    const housing = lum(hc) > 0.7 ? mat.paint(hc, 0.35) : mat.metal(hc, 0.42);
    const n = /(3|tres) pas/.test(hint) ? 3 : /(4|quatro) pas/.test(hint) ? 4 : /(5|cinco) pas/.test(hint) ? 5 : pick(rnd, [3, 4, 4, 5]);
    const rm = clamp(R * 0.2, 0.01, 0.13), lh = h * 0.26, mh = h * 0.27, capH = h * 0.2, ym = lh, yc = h - capH;   // de baixo para cima: luz, motor, haste, canopla
    const rc = clamp(R * 0.13, 0.008, 0.075), rl = rm * 0.82;
    g.add(lathe(turned([[rc * 0.3, 0], [rc, capH * 0.7], [rc, capH, 1], [0, capH]]), housing, 0, yc, 0, 28));       // canopla, presa no teto
    g.add(cyl(rc * 0.2, yc - (ym + mh) + capH * 0.2, housing, 0, ym + mh - 0.001, 0, { seg: 12 }));                  // haste
    g.add(lathe(turned([[0, 0], [rm * 0.72, 0], [rm, mh * 0.22], [rm, mh * 0.66], [rm * 0.62, mh, 1], [0, mh]]), housing, 0, ym, 0, 36));   // motor
    if (/sem (luz|lampada)/.test(hint)) g.add(lathe([[0, lh * 0.5], [rl * 0.5, lh * 0.56], [rl * 0.6, lh]], housing, 0, 0, 0, 24));
    else {                                                                                                           // o globo de luz, embaixo
      g.add(cyl(rl * 1.04, lh * 0.14, housing, 0, lh * 0.9, 0, { seg: 28 }));
      g.add(tag(lathe(turned([[0, -lh * 0.46], [rl * 0.5, -lh * 0.38], [rl * 0.87, -lh * 0.08], [rl, lh * 0.46]]), mat.glow('#fff3dc', 1), 0, lh * 0.46, 0, 32), 'lamp'));
    }
    const yb = ym + mh * 0.3, bw = clamp(R * 0.22, 0.01, 0.15), bt = clamp(R * 0.014, 0.003, 0.012), r0 = rm * 1.3, turn = rnd() * TAU;
    const outline = [[r0, -bw * 0.3], [R - bw * 0.5, -bw / 2]];                                                      // a pá: mais larga na ponta, que é redonda
    for (let k = 0; k <= 8; k++) { const a = -HALF + (k / 8) * Math.PI; outline.push([R - bw * 0.5 + Math.cos(a) * bw * 0.5, Math.sin(a) * bw * 0.5]); }
    outline.push([r0, bw * 0.3]);
    for (let i = 0; i < n; i++) {
      const arm = grp(), paddle = extrude(outline, bt, bladeMat, 0, 0, 0);
      paddle.rotation.x = -HALF + 0.2;                                                                               // deitada, com o passo que empurra o ar
      arm.add(paddle, rbox(r0 * 1.5 - rm * 0.7, bt * 1.4, bw * 0.3, housing, (r0 * 1.5 + rm * 0.7) / 2, -bt * 1.6, 0, 0.002));   // e o suporte que a prende ao motor
      arm.position.y = yb;
      arm.rotation.y = turn + (i / n) * TAU;
      g.add(arm);
    }
    const chain = mat.metal(BRASS, 0.3), len = lh * 0.55;                                                            // as duas correntinhas
    for (const s of [-1, 1]) g.add(cyl(0.0015, len, chain, s * rl * 0.5, lh - len, rl * 1.12, { seg: 5 }), ball(Math.min(0.006, rl * 0.1), chain, s * rl * 0.5, lh - len, rl * 1.12, { seg: 8 }));
    return g;
  },

  ventilador(it) {
    const { w, d, h, rnd } = it, g = grp(), bits = bundle();
    const Rg = Math.min(w / 2, h * 0.3), tr = Rg * 0.03;                                            // raio da grade e do aro dela
    const white = !it.color && rnd() < 0.5, bc = it.color || (white ? '#eceae4' : '#232427');
    const body = mat.plastic(bc, 0.42), chrome = mat.chrome(), wireMat = mat.metal(lum(bc) > 0.6 ? '#c9ccd0' : '#3a3b3e', 0.4);
    const bladeMat = mat.plastic(it.color2 || (lum(bc) > 0.6 ? '#7f9fb5' : '#4a5560'), 0.3);
    const tg = Math.min(Rg * 0.55, d * 0.34), ml = Math.min(Rg * 0.7, d * 0.4), rm = Rg * 0.3;       // fundura da grade; comprimento e raio do motor
    const yc = h - Rg, zc = ml * 0.35 + tg / 2;                                                     // centro da grade (a frente dela chega perto de +d/2)
    const rbx = Math.min(w / 2, Rg) * 0.86, rbz = (d / 2) * 0.92, bh = clamp(h * 0.035, 0.008, 0.05);
    const base = lathe(turned([[0, 0], [0.96, 0], [1, bh * 0.3], [0.9, bh * 0.75], [0.3, bh, 1], [0.24, bh * 1.5], [0, bh * 1.5]]), body, 0, 0, 0, 40);
    base.scale.set(rbx, 1, rbz);
    g.add(base);
    const r1 = clamp(Rg * 0.09, 0.004, 0.022), yp = yc - rm - Math.min(0.05, h * 0.04), ymid = lerp(bh, yp, 0.52);   // haste em dois estágios
    if (yp > bh * 1.6) {
      g.add(cyl(r1, Math.max(0.001, ymid - bh), body, 0, bh, 0, { seg: 16 }), cyl(r1 * 0.68, yp - ymid, chrome, 0, ymid, 0, { seg: 14 }));
      g.add(cyl(r1 * 1.45, r1 * 2.2, body, 0, ymid - r1 * 1.1, 0, { seg: 16 }), rod(r1 * 0.5, r1 * 2.4, body, r1 * 1.9, ymid, 0, 'x', { seg: 10 }));   // trava da altura
    }
    g.add(rbox(r1 * 4.4, yc - rm - yp + rm * 0.5, r1 * 4, body, 0, yp, 0, r1));                      // o pescoço, com os botões
    for (let i = 0; i < 3; i++) bits.add(chamfer(r1 * 0.9, r1 * 0.55, r1 * 0.5, mat.plastic(['#d9463e', '#f1ede4', '#f1ede4'][i], 0.4), (i - 1) * r1 * 1.25, yp + r1 * 1.3, r1 * 2.05, r1 * 0.2));
    const motor = lathe(turned([[0, 0], [rm * 0.6, 0], [rm * 0.92, ml * 0.18], [rm, ml * 0.45], [rm, ml * 0.88], [rm * 0.84, ml], [0, ml]], 3), body, 0, yc, -ml * 0.65, 28);
    motor.rotation.x = HALF;                                                                        // o motor é um casulo deitado, atrás da grade
    g.add(motor, cyl(rm * 0.2, rm * 0.3, body, 0, yc + rm * 0.96, -ml * 0.2, { seg: 10 }));          // com o pino da oscilação em cima
    // a grade: aro, raios abaulados na frente e atrás, um anel de reforço e o miolo com a marca
    g.add(torus(Rg - tr, tr, wireMat, 0, yc, zc, { upright: true, seg: 48 }));
    const wr = Math.max(0.0008, Rg * 0.006), P = (a, r, z) => [Math.cos(a) * r, yc + Math.sin(a) * r, zc + z];
    for (let i = 0; i < 30; i++) {
      const a = (i / 30) * TAU;
      bits.add(tube([P(a, Rg * 0.2, tg * 0.48), P(a, Rg * 0.6, tg * 0.4), P(a, Rg * 0.88, tg * 0.22), P(a, Rg - tr, 0.002)], wr, wireMat, { seg: 4 }));
      if (i % 3 === 0) bits.add(tube([P(a, Rg - tr, -0.002), P(a, Rg * 0.84, -tg * 0.3), P(a, Rg * 0.5, -tg * 0.47), P(a, rm * 1.02, -tg * 0.5)], wr, wireMat, { seg: 4 }));
      else bits.add(tube([P(a, Rg - tr, -0.002), P(a, Rg * 0.84, -tg * 0.3), P(a, Rg * 0.5, -tg * 0.47)], wr, wireMat, { seg: 3 }));
    }
    g.add(torus(Rg * 0.6, wr * 1.4, wireMat, 0, yc, zc + tg * 0.4, { upright: true, seg: 40 }), torus(Rg * 0.5, wr * 1.4, wireMat, 0, yc, zc - tg * 0.47, { upright: true, seg: 36 }));
    g.add(rod(Rg * 0.21, tg * 0.08, body, 0, yc, zc + tg * 0.46, 'z', { seg: 28 }), rod(Rg * 0.1, tg * 0.1, chrome, 0, yc, zc + tg * 0.47, 'z', { seg: 20 }));
    const nb = pick(rnd, [3, 4, 5]), turn = rnd() * TAU;                                            // as pás, dentro da grade
    g.add(rod(Rg * 0.15, tg * 0.5, bladeMat, 0, yc, zc - tg * 0.05, 'z', { rTop: Rg * 0.1, seg: 20 }));
    for (let i = 0; i < nb; i++) {
      const paddle = ball(1, bladeMat, Rg * 0.5, 0, 0, { sx: Rg * 0.36, sy: Rg * 0.2, sz: Math.max(0.0015, Rg * 0.012), seg: 16 });
      paddle.rotation.x = 0.42;
      const arm = grp(paddle);
      arm.position.set(0, yc, zc - tg * 0.04);
      arm.rotation.z = turn + (i / nb) * TAU;
      g.add(arm);
    }
    bits.into(g);
    return g;
  },

  planta(it) {
    const { w, d, h, rnd } = it, hint = hintOf(it), g = grp(), ax = w / 2, az = d / 2, R = Math.min(ax, az);
    const kind = /costela|monstera|adao/.test(hint) ? 'monstera' : /samambaia|\bfeto\b|renda portuguesa/.test(hint) ? 'fern' : /espada|sansev|lanca de/.test(hint) ? 'sword'
      : /palmeira|areca|rafis|coqueiro|bambu/.test(hint) ? 'palm' : /ficus|figueira|arvore|arbust|caule|tronco|dracena|pau.d.agua|limoeiro|jabutic/.test(hint) ? 'tree'
        : /cacto/.test(hint) ? 'cactus' : /suculent|echeveria|babosa|aloe|agave/.test(hint) ? 'rosette' : /flor|lirio|orquidea|anturio|violeta|rosa|margarida|girassol/.test(hint) ? 'flower'
          : pick(rnd, h > R * 6 ? ['tree', 'sword', 'palm', 'tree'] : ['clump', 'clump', 'monstera', 'monstera', 'tree', 'tree', 'palm', 'sword']);
    const pr = clamp(R * (kind === 'tree' || kind === 'palm' ? 0.56 : 0.62), 0.01, 0.45);           // raio do vaso
    const crown = { fern: Math.min(h * 0.6, R * 0.95), rosette: Math.min(h * 0.7, R * 1.3), cactus: h * 0.74 }[kind];   // altura natural da copa, quando ela manda
    const ph = clamp(crown ? h - crown : h * 0.25, Math.min(pr * 0.9, h * 0.3), crown ? h : Math.min(pr * 2.3, h * 0.6));
    const pot = planter(pr, ph, it, hint);
    g.add(pot.g);
    const sink = pot.top - pot.soil, e = { rnd, R, H: h - pot.top, sink, reach: (yaw) => 1 / Math.hypot(Math.cos(yaw) / ax, Math.sin(yaw) / az) };
    if (kind === 'cactus') {
      const c = cactus(Math.min(ax, pot.mouth * 1.5), Math.min(az, pot.mouth * 1.5), h - pot.soil, rnd);
      c.position.y = pot.soil;
      g.add(c);
      return g;
    }
    const green = it.color2 || { monstera: '#3d7d45', fern: '#4f9443', sword: '#356b45', palm: '#4a8a44', tree: '#3b7440', rosette: '#7fa58c', flower: '#4b8a4a', clump: '#48884a' }[kind];
    const tones = [dim(green, 0.84), green, dim(green, 1.16)], stem = mat.leaf(dim(green, 0.9));
    if (kind === 'sword') tones[2] = it.color2 ? dim(green, 1.5) : '#b9b455';                      // a margem amarelada
    if (kind === 'flower') tones.push(pick(rnd, PETALS));
    const F = foliage(tones);
    if (kind === 'monstera') growMonstera(F, e, stem);
    else if (kind === 'fern') growFern(F, e);
    else if (kind === 'sword') growSwords(F, e);
    else if (kind === 'palm') growPalm(F, e, mat.leaf('#8a9455'));
    else if (kind === 'tree') growTree(F, e, mat.wood('#6b4a34', 0.85));
    else if (kind === 'rosette') growClump(F, e, { n: 26, up: 1.45, out: 0.2, far: 1.1, tall: 0.55, wide: 0.2, half: SPIKE, d0: -0.1, d1: -0.3, fold: 0.34, roll: 0.2, r0: pot.mouth * 0.3 });
    else {
      growClump(F, e, { n: kind === 'flower' ? 22 : 30, up: 1.5, out: 0.6, far: 1.4, tall: kind === 'flower' ? 0.72 : 1, wide: kind === 'flower' ? 0.16 : 0.1, half: LANCE, d0: 0.25, d1: 1.5,
        fold: 0.25, roll: 0.6, r0: pot.mouth * 0.5 });
      if (kind === 'flower') growBlooms(F, e, stem, 3, mat.leaf('#e9c04a'));
    }
    const leaves = F.build(ax, az, h - pot.top, pot.top - 0.004);
    leaves.position.y = pot.top;
    g.add(leaves);
    return g;
  },

  vaso(it) {
    const { w, d, h, rnd } = it, hint = hintOf(it), g = grp();
    if (/escultura|estatua|estatueta|enfeite|busto|trofeu|pedra/.test(hint)) return sculpture(it);
    const c = it.color || pick(rnd, ['#d9d2c3', '#7fa7b8', '#c0785a', '#e9e4d8', '#5f6f66', '#d7b24a', '#2f3e55']);
    const fill = /flor|rosa|tulipa|girassol|buque|arranjo/.test(hint) ? 'flores' : /pampa|capim/.test(hint) ? 'pampas' : /eucalipto|folhagem|ramos/.test(hint) ? 'eucalipto'
      : /galho|seco/.test(hint) ? 'galhos' : /vazio/.test(hint) ? 'vazio' : pick(rnd, ['vazio', 'vazio', 'galhos', 'pampas', 'eucalipto', 'flores']);
    const bh = fill === 'vazio' ? h : h * (fill === 'flores' ? 0.58 : 0.5), R = Math.min(w, d) / 2;   // com ramos, o vaso fica com a metade de baixo da caixa
    const shape = pick(rnd, VASES), body = /vidro|cristal/.test(hint) ? mat.glass('#cfe3ea', 0.35) : rnd() < 0.55 ? mat.ceramic(c) : mat.paint(c, 0.8);
    const jar = lathe(turned(shape.map(([pr, py, k]) => [pr * R, py * bh, k])), body, 0, 0, 0, 40);
    jar.scale.set(w / (2 * R), 1, d / (2 * R));
    g.add(jar);
    if (it.color2 && fill === 'vazio') {                                                            // uma cinta na cor secundária
      const band = torus(R * 0.99, Math.min(0.004, R * 0.05), mat.paint(it.color2, 0.6), 0, bh * shape.find((p) => p[0] === 1)[1], 0, { seg: 40 });
      band.scale.set(w / (2 * R), d / (2 * R), 1);                                                  // (o anel deitado tem o Y da malha em Z)
      g.add(band);
    }
    if (fill === 'vazio') return g;
    const mouth = shape[shape.length - 1][0] * R, e = { rnd, R, H: h - bh, sink: bh * 0.3, reach: () => R };
    const F = foliage(fill === 'flores' ? ['#4b8a4a', '#5a9a55', it.color2 || pick(rnd, PETALS)] : fill === 'eucalipto' ? ['#7f9c8a', '#93ad9b', '#6f8c7a'] : ['#8a6a4a']);
    const twig = mat.leaf(fill === 'flores' || fill === 'eucalipto' ? '#5d7f52' : fill === 'pampas' ? '#b8a27a' : '#6b4f3a');
    const n = fill === 'galhos' ? 4 + Math.floor(rnd() * 3) : 5 + Math.floor(rnd() * 3), tr = clamp(e.H * 0.008, 0.0012, 0.004);
    for (let i = 0; i < n; i++) {
      const a = i * GOLDEN + rnd(), lean = 0.12 + 0.3 * rnd(), top = e.H * (0.72 + 0.28 * rnd()), out = top * Math.tan(lean);
      const foot = [Math.cos(a) * mouth * 0.3, -e.sink, Math.sin(a) * mouth * 0.3], tip = [Math.cos(a) * (mouth * 0.4 + out), top, Math.sin(a) * (mouth * 0.4 + out)];
      const mid = [Math.cos(a) * mouth * 0.5, top * 0.25, Math.sin(a) * mouth * 0.5];
      F.extras.add(tube([foot, mid, tip], tr, twig, { seg: 8 }));
      if (fill === 'galhos') {                                                                      // galho seco: dois ou três raminhos saindo do principal
        for (let k = 0; k < 3; k++) {
          const f = 0.45 + k * 0.18, from = mid.map((v, j) => lerp(v, tip[j], f)), b = a + (k % 2 ? 1 : -1) * (0.7 + rnd() * 0.5), len = top * (0.2 + rnd() * 0.14);
          F.extras.add(stick(from, [from[0] + Math.cos(b) * len * 0.5, from[1] + len * 0.86, from[2] + Math.sin(b) * len * 0.5], tr * 0.7, twig, { seg: 5 }));
        }
      } else if (fill === 'pampas') {                                                               // pluma de capim-dos-pampas
        const plume = ball(1, mat.fabric('#dccaa6'), 0, 0, 0, { sx: e.H * 0.05, sy: e.H * 0.2, sz: e.H * 0.05, seg: 12 });
        plume.position.set(tip[0], tip[1] - e.H * 0.12, tip[2]);
        plume.rotation.set(Math.sin(a) * lean * 0.9, 0, -Math.cos(a) * lean * 0.9);
        F.extras.add(plume);
      } else if (fill === 'eucalipto') {                                                            // folhas redondas aos pares ao longo do ramo
        for (let k = 0; k < 6; k++) {
          const from = mid.map((v, j) => lerp(v, tip[j], 0.1 + k * 0.17)), s = e.H * 0.15;
          for (const side of [-1, 1]) leaf(F.sc(i + k), { base: from, yaw: a + side * HALF + (rnd() - 0.5) * 0.6, pitch: 0.5, len: s, wide: s * 0.42, half: OVATE, droop: 0.3, fold: 0.1 });
        }
      } else {                                                                                      // flores: coroa de pétalas, miolo e uma folha no talo
        const s = Math.min(R * 0.62, e.H * 0.3);
        for (let k = 0; k < 7; k++) leaf(F.sc(2), { base: tip, yaw: (k / 7) * TAU + a, pitch: 0.55, len: s, wide: s * 0.34, half: OVATE, droop: 0.5, fold: 0.25 });
        F.extras.add(ball(s * 0.26, mat.leaf('#e9c04a'), tip[0], tip[1] + s * 0.08, tip[2], { sy: 0.7, seg: 10 }));
        leaf(F.sc(i % 2), { base: mid.map((v, j) => lerp(v, tip[j], 0.35)), yaw: a + 1.3, pitch: 0.7, len: e.H * 0.26, wide: e.H * 0.05, droop: 0.6 });
      }
    }
    const stems = F.build(w / 2, d / 2, h - bh, bh * 0.3);
    stems.position.y = bh;
    g.add(stems);
    return g;
  },

  escada(it) {
    // a forma (reta, em L, em U, caracol) e os degraus vêm de stairLayout(); aqui eles ganham corpo, piso e guarda-corpo
    const { h, rnd } = it, hint = hintOf(it), g = grp(), bits = bundle(), lay = stairLayout(it), R = lay.rise;
    const stone = /granito|marmore|pedra|porcelanato|ceramica/.test(hint), tc = it.color || (stone ? '#d8d2c4' : '#a9794e');
    const metal = /ferro|metalic|\baco\b|inox/.test(hint), spiral = !!lay.spiral;
    // vazada (vigas laterais, sem espelho) ou de alvenaria; piso de pedra pede alvenaria, e o caracol é sempre de pilar central
    const open = spiral || /vazad|flutuant|viga|metalic|ferro|\baco\b|industrial/.test(hint) || (!stone && !/alvenaria|concreto|fechad/.test(hint) && rnd() < 0.3);
    const tread = spiral && metal ? mat.metal(GRAPHITE, 0.55) : stone ? mat.stone(tc) : woody(tc) ? mat.wood(tc) : mat.paint(tc, 0.5);
    const tt = clamp(R * 0.2, 0.004, 0.045), tv = clamp(h * 0.07, 0.1, 0.18), round = Math.min(0.006, tt * 0.4);   // espessura do piso; da laje inclinada
    const bodyMat = mat.wall(it.color2 || LINEN), beamMat = it.color2 ? hardware(it.color2, 0.5) : mat.metal(GRAPHITE, 0.5), iron = mat.metal(GRAPHITE, 0.45);
    const st = clamp(lay.fw * 0.04, 0.008, 0.05);                                                     // espessura da viga lateral

    for (const f of lay.flights) {                                                                  // cada lance no referencial dele
      const fg = grp(), tw = open ? f.fw - 2 * st + 0.004 : f.fw;
      fg.rotation.y = f.ang;
      fg.position.set(f.cx, 0, f.cz);
      if (!open) fg.add(cheek(sawProfile(f, tt, tv), f.fw - 0.012, bodyMat, 0));
      else if (f.yb > 0 || f.m * f.R > f.R + 0.05) for (const s of [-1, 1]) fg.add(cheek(stringerProfile(f, tt), st, beamMat, s * (f.fw / 2 - st / 2)));
      treadsOf(f).forEach(([v0, v1], j) => fg.add(chamfer(tw, tt, v1 - v0, tread, 0, f.yb + (j + 1) * f.R - tt, (v0 + v1) / 2, round)));
      bits.add(fg);
    }

    const C = lay.corner;
    if (C && C.rect) {                                                                              // patamar
      const [x0, z0, x1, z1] = C.rect, cx = (x0 + x1) / 2, cz = (z0 + z1) / 2, lw = x1 - x0, ld = z1 - z0;
      if (open) bits.add(chamfer(lw, 0.05, ld, tread, cx, C.y - 0.05, cz, 0.006), box(lw - 0.05, 0.08, ld - 0.05, beamMat, cx, C.y - 0.13, cz));
      else {
        const low = C.y > 1.1 ? C.y - tt - tv - 0.03 : 0;                                         // alto, é uma laje presa nas paredes; baixo, maciço
        bits.add(box(lw - 0.012, C.y - tt - low, ld - 0.012, bodyMat, cx, low, cz), chamfer(lw, tt, ld, tread, cx, C.y - tt, cz, round));
      }
    } else if (C) C.polys.forEach((pts, j) => {                                                     // leque: cunhas que saem do pilar do canto
      const y = C.ys[j], far = pts.reduce((a, p) => (Math.hypot(p[0] - C.P[0], p[1] - C.P[1]) > Math.hypot(a[0] - C.P[0], a[1] - C.P[1]) ? p : a));
      bits.add(plate(pts, y - tt, y, tread));
      if (!open) bits.add(plate(pts, 0, y - tt, bodyMat));
      else bits.add(beam([C.P[0], y - tt - 0.02, C.P[1]], [lerp(C.P[0], far[0], 0.92), y - tt - 0.02, lerp(C.P[1], far[1], 0.92)], 0.05, 0.04, beamMat));
    });

    if (spiral) {                                                                                   // caracol: pilar, cunhas com o cubo em volta dele e o patamar
      const S = lay.spiral, ts = clamp(R * 0.22, 0.02, 0.05), hub = Math.min(R * 0.8, 0.14), pole = metal || !woody(tc) ? mat.metal(GRAPHITE, 0.4) : mat.wood(dim(tc, 0.8));
      bits.add(cyl(S.rp, h + RAIL_H, pole, 0, 0, 0, { seg: 20 }), ball(S.rp * 1.2, pole, 0, h + RAIL_H, 0, { seg: 14 }));
      for (const s of lay.steps) {
        if (s.k === lay.n - 1) { bits.add(plate(s.pts, h - ts, h, tread)); continue; }
        bits.add(plate(s.pts, s.y - ts, s.y, tread), cyl(S.rp * 1.7, hub, pole, 0, s.y - hub, 0, { seg: 16 }));
      }
    }

    // guarda-corpo só nos lados abertos
    const set = lay.rails(spiral ? 0.045 : open ? st + 0.035 : 0.05);
    const railMat = spiral && metal ? iron : /corrimao (de )?(metal|inox|ferro)/.test(hint) ? mat.metal(STEEL, 0.3) : woody(tc) ? mat.wood(dim(tc, 0.8)) : mat.wood('#7a5638');
    railing(lay, set, { bits, railMat, iron, open, glass: lay.glass ? mat.glass() : null, rr: Math.min(0.022, lay.fw * 0.04), post: Math.min(0.02, lay.fw * 0.04) });
    bits.into(g);
    return g;
  },

  pilar(it) {
    const { w, d, h } = it, hint = hintOf(it), g = grp(), u = Math.min(w, d);
    const c = it.color || (/madeira/.test(hint) ? '#9a7350' : /tijol/.test(hint) ? '#a5583c' : /concreto|cimento/.test(hint) ? '#b3b1ab' : LINEN);
    const body = /tijol/.test(hint) ? mat.brick(c) : woody(c) ? mat.wood(c) : mat.wall(c);
    const trim = it.color2 ? finish(it.color2) : woody(c) ? mat.wood(dim(c, 0.82)) : /tijol/.test(hint) ? mat.wall('#d9d2c4') : mat.paint(dim(c, 1.04), 0.6);
    if (h < Math.max(w, d) * 0.8) {                                                                 // deitado: é uma viga
      g.add(rbox(w, h, d, body, 0, 0, 0, Math.min(0.012, u * 0.06, h * 0.1)));
      return g;
    }
    const e = clamp(u * 0.07, 0.003, 0.03), hb = clamp(h * 0.035, 0.01, 0.1), hc = clamp(h * 0.028, 0.008, 0.08);   // recuo do fuste, base e capitel
    if (/redond|cilindr|circular|grega|romana|dorica|classica/.test(hint)) {                         // coluna redonda: plinto, toros, fuste afinando e ábaco
      const col = grp(), r = 1 - (2 * e) / u;
      col.add(rbox(2, hb * 0.5, 2, trim, 0, 0, 0, 0.004), rbox(2, hc * 0.5, 2, trim, 0, h - hc * 0.5, 0, 0.004));
      col.add(lathe([[r, 0], [1, hb * 0.2], [r * 0.99, hb * 0.5]], trim, 0, hb * 0.5, 0, 36));
      col.add(lathe([[r * 0.9, 0], [r * 0.92, hc * 0.2], [1, hc * 0.5]], trim, 0, h - hc, 0, 36));
      col.add(cyl(r, h - hb - hc + 0.002, body, 0, hb - 0.001, 0, { rTop: r * 0.9, seg: 36 }));
      col.scale.set(w / 2, 1, d / 2);
      g.add(col);
      return g;
    }
    g.add(rbox(w, hb, d, trim, 0, 0, 0, Math.min(0.006, hb * 0.3)));                                 // base (o rodapé dá a volta)
    g.add(rbox(w - 2 * e, h - hb - hc + 0.004, d - 2 * e, body, 0, hb - 0.002, 0, Math.min(u * 0.08, 0.025)));   // fuste de quinas boleadas
    g.add(rbox(w - e, hc * 0.5, d - e, trim, 0, h - hc * 1.5, 0, Math.min(0.004, hc * 0.2)));        // colarinho
    g.add(rbox(w, hc, d, trim, 0, h - hc, 0, Math.min(0.006, hc * 0.3)));                            // capitel
    return g;
  },

  mureta(it) {
    const { w, d, h, rnd } = it, hint = hintOf(it), g = grp(), bits = bundle();
    const iron = it.color ? hardware(it.color, 0.45) : mat.metal(GRAPHITE, 0.45);
    if (/guarda.?corpo|grade|gradil|corrimao|vidro/.test(hint)) {                                   // guarda-corpo: montantes, corrimão e o fecho (vidro, barras ou cabos)
      const glassy = /vidro/.test(hint), steel = it.color ? iron : glassy ? mat.metal(STEEL, 0.3) : iron;
      const pr = clamp(d * 0.2, 0.004, 0.022), rail = clamp(d * 0.36, 0.006, 0.03), np = Math.max(2, Math.round(w / 1.1) + 1), step = (w - 2 * pr) / (np - 1);
      for (let i = 0; i < np; i++) {
        const x = -w / 2 + pr + i * step;
        g.add(cyl(pr, h - rail, steel, x, 0, 0, { seg: 12 }));
        g.add(chamfer(Math.min(d, 0.1), Math.min(0.008, h * 0.02), d, steel, x, 0, 0, 0.002));         // sapata
      }
      g.add(rbox(w, rail, Math.max(d * 0.72, rail), it.color2 ? finish(it.color2) : steel, 0, h - rail, 0, rail * 0.45));   // corrimão
      const y0 = clamp(h * 0.09, 0.02, 0.12), y1 = h - rail - clamp(h * 0.06, 0.01, 0.08);
      if (glassy) for (let i = 0; i < np - 1; i++) g.add(box(step - 2 * pr - 0.016, y1 - y0, Math.min(0.012, d * 0.2), mat.glass(), -w / 2 + pr + (i + 0.5) * step, y0, 0));
      else if (/cabo|horizontal/.test(hint) || rnd() < 0.35) {
        const n = clamp(Math.round((y1 - y0) / 0.11), 2, 12);
        for (let i = 0; i <= n; i++) bits.add(rod(pr * 0.3, w - 2 * pr, steel, 0, lerp(y0, y1, i / n), 0, 'x', { seg: 6 }));
      } else {
        const n = Math.max(2, Math.round(w / 0.11));
        for (const y of [y0, y1]) bits.add(rod(pr * 0.5, w - 2 * pr, steel, 0, y, 0, 'x', { seg: 8 }));
        for (let i = 1; i < n; i++) bits.add(cyl(pr * 0.34, y1 - y0, steel, -w / 2 + pr + ((w - 2 * pr) * i) / n, y0, 0, { seg: 6 }));
      }
      bits.into(g);
      return g;
    }
    if (/ripad|ripas|sarraf|biombo/.test(hint)) {                                                   // divisória ripada: sarrafos a prumo entre duas travessas
      const wc = it.color || OAK, wood = woody(wc) ? mat.wood(wc) : mat.paint(wc, 0.5), sw = clamp(d * 0.42, 0.006, 0.045), rail = clamp(h * 0.03, 0.006, 0.045);
      const n = Math.max(2, Math.round(w / (sw * 2.2))), step = (w - sw) / (n - 1);
      g.add(rbox(w, rail, d, wood, 0, 0, 0, 0.003), rbox(w, rail, d, wood, 0, h - rail, 0, 0.003));
      for (let i = 0; i < n; i++) bits.add(chamfer(sw, h - 2 * rail + 0.004, d * 0.86, wood, -w / 2 + sw / 2 + i * step, rail - 0.002, 0, Math.min(0.004, sw * 0.2)));
      bits.into(g);
      return g;
    }
    if (/cobogo|elemento vazado/.test(hint)) {                                                      // cobogó: blocos vazados, cada um com o seu losango
      const cc = it.color || '#e9e4d8', clay = /barro|terracota/.test(hint) ? mat.terracotta(it.color || '#b9603f') : mat.paint(cc, 0.75);
      const cols = Math.max(1, Math.round(w / 0.2)), rows = Math.max(1, Math.round(h / 0.2)), cw = w / cols, chh = h / rows, t = Math.min(cw, chh) * 0.11;
      for (let j = 0; j < rows; j++) for (let i = 0; i < cols; i++) {
        const x = -w / 2 + cw * (i + 0.5), y = chh * j;
        bits.add(box(cw, t, d, clay, x, y, 0), box(cw, t, d, clay, x, y + chh - t, 0), box(t, chh - 2 * t, d, clay, x - cw / 2 + t / 2, y + t, 0), box(t, chh - 2 * t, d, clay, x + cw / 2 - t / 2, y + t, 0));
        for (const s of [-1, 1]) {                                                                  // o X de dentro: duas travessas cruzadas
          const bar = box(Math.hypot(cw, chh) - 3 * t, t * 0.9, d * 0.8, clay, 0, 0, 0);
          bar.position.set(x, y + chh / 2, 0);
          bar.rotation.z = s * Math.atan2(chh, cw);
          bits.add(bar);
        }
      }
      bits.into(g);
      return g;
    }
    const brick = /tijol/.test(hint), c = it.color || (brick ? '#a5583c' : LINEN), body = brick ? mat.brick(c) : mat.wall(c);
    const cc = it.color2 || (rnd() < 0.5 ? '#ddd8cc' : '#a9794e'), cap = woody(cc) ? mat.wood(cc) : mat.stone(cc);
    const e = Math.min(0.012, d * 0.1), ct = clamp(h * 0.04, 0.008, 0.05), bh = clamp(h * 0.07, 0.01, 0.08);
    g.add(rbox(w - 2 * e, h - ct + 0.002, d - 2 * e, body, 0, 0, 0, 0.004));                         // a meia parede
    g.add(slab(w, d, ct, cap, 0, h - ct, 0, Math.min(0.008, ct * 0.4)));                             // tampo de pedra ou madeira, um pouco saliente
    if (!brick) for (const s of [-1, 1]) g.add(box(w - 2 * e, bh, e * 0.8, mat.paint('#f6f4ee', 0.5), 0, 0, s * (d / 2 - e * 0.6)));   // rodapé dos dois lados
    return g;
  },

  pet(it) {
    const { w, d, h, rnd } = it, hint = hintOf(it), g = grp(), nook = grp();
    const long = w >= d, W = long ? w : d, D = long ? d : w;                                        // a caminha numa ponta do lado maior, os potes na outra
    const c = it.color || pick(rnd, ['#8d9299', '#c9a58c', '#7f8f84', '#b08968', '#5f7285']);
    const cover = mat.fabric(c), soft = mat.fabric(it.color2 || mix(c, '#f3eee2', 0.62)), bone = mat.plastic('#f3eee2', 0.5);

    if (/arranhador/.test(hint) && h > 0.3) {                                                       // arranhador de gato: base, poste de sisal e o poleiro
      const rp = Math.min(W, D) * 0.1, base = Math.min(0.04, h * 0.08), perch = Math.min(0.08, h * 0.14);
      nook.add(rbox(W, base, D, cover, 0, 0, 0, base * 0.4));
      nook.add(cyl(rp, h - base - perch, mat.fabric('#c9ad7c'), -W * 0.12, base, 0, { seg: 18 }));
      nook.add(rbox(W * 0.62, perch, D * 0.8, cover, -W * 0.12, h - perch, 0, perch * 0.45));
      nook.add(cyl(0.002, h * 0.3, mat.fabric('#c9ad7c'), W * 0.16, h * 0.6, D * 0.3, { seg: 5 }), ball(Math.min(0.03, rp * 0.6), mat.plastic('#d9463e', 0.5), W * 0.16, h * 0.6, D * 0.3, { seg: 12 }));
    } else {
      const a = W * 0.32, b = D / 2, xb = -W / 2 + a, tr = Math.min(h * 0.42, a * 0.25, b * 0.25), yc = h - tr, dip = Math.max(0, Math.min(tr * 0.8, yc - tr * 1.05));
      const ph = Math.max(h * 0.34, yc - tr * 0.7);                                                 // o estrado estofado sobe até a borda apoiar nele
      const pad = lathe(turned([[0, 0], [0.9, 0], [0.99, ph * 0.3], [0.99, ph * 0.76], [0.9, ph], [0, ph]], 3), cover, xb, 0, 0, 40);
      pad.scale.set(a, 1, b);
      nook.add(pad);
      const rim = [];
      for (let i = 0; i < 28; i++) {                                                                // a borda acolchoada, mais baixa na frente para o bicho entrar
        const t = (i / 28) * TAU, front = Math.max(0, Math.sin(t)) ** 4;
        rim.push([xb + Math.cos(t) * (a - tr), yc - dip * front, Math.sin(t) * (b - tr)]);
      }
      nook.add(tube(rim, tr, cover, { closed: true, seg: 72, tension: 0.5 }));
      nook.add(ball(1, soft, xb, ph, 0, { sx: a - tr * 1.4, sy: h * 0.16, sz: b - tr * 1.4, seg: 28 }));        // a almofada de dentro
      const br = Math.min(0.012, h * 0.07), toy = grp(rod(br * 0.6, br * 5, bone, 0, 0, 0, 'x', { seg: 8 }));   // um ossinho esquecido em cima
      for (const sx of [-1, 1]) for (const sz of [-1, 1]) toy.add(ball(br, bone, sx * br * 2.6, 0, sz * br * 0.7, { seg: 8 }));
      const holder = grp(fuse([toy], bone));
      holder.position.set(xb + a * 0.1, ph + h * 0.155 + br, b * 0.12);
      holder.rotation.y = 0.5;
      nook.add(holder);

      const zone = W - 2 * a, xz = W / 2 - zone / 2, r = Math.min(zone * 0.4, D * 0.2), bh = Math.min(h * 0.38, r * 0.7);   // os potes, lado a lado sobre o jogo americano
      const steel = it.color2 ? mat.ceramic(it.color2) : mat.metal('#c6c9cd', 0.3);
      nook.add(rbox(zone * 0.96, Math.min(0.004, h * 0.03), D * 0.94, mat.rubber('#55585c'), xz + zone * 0.02, 0, 0, 0.002));
      for (const s of [-1, 1]) {
        const z = s * (D / 4);
        nook.add(lathe(turned([[0, 0], [r * 0.98, 0, 1], [r, bh * 0.1], [r * 0.84, bh, 1], [r * 0.76, bh, 1], [r * 0.66, bh * 0.3], [0, bh * 0.3]]), steel, xz, 0.003, z, 28));
        if (s > 0) nook.add(cyl(r * 0.72, 0.003, mat.water(), xz, bh * 0.72, z, { seg: 24 }));      // água
        else {                                                                                      // ração
          const kibble = mat.basic('#8a5a3a', 0.9), grains = [ball(1, kibble, xz, bh * 0.36, z, { sx: r * 0.66, sy: bh * 0.34, sz: r * 0.66, seg: 14 })];
          for (let i = 0; i < 9; i++) { const t = i * GOLDEN, q = r * 0.42 * Math.sqrt((i + 0.5) / 9); grains.push(ball(r * 0.09, kibble, xz + Math.cos(t) * q, bh * 0.66, z + Math.sin(t) * q, { seg: 6 })); }
          nook.add(fuse(grains, kibble));
        }
      }
    }
    if (!long) nook.rotation.y = HALF;
    g.add(nook);
    return g;
  },

  bip(it) {
    const { w, d, h } = it, g = tag(grp(), 'bip'), u = Math.min(w, d), kx = w / u, kz = d / u;
    const AMBER = '#f2c14e', sc = it.color || '#ece6da';
    const shell = mat.plastic(sc, 0.42), trim = mat.plastic(it.color2 || dim(sc, 0.9), 0.45), dark = mat.plastic('#221e1c', 0.3), amber = mat.glow(AMBER, 0.5);   // brilho contido: à noite os olhos acendem sem estourar para o branco
    const y0 = h * 0.012, bh = h * 0.42;

    // corpo: um sino baixinho (oval, se a caixa não for quadrada), com os dois pés aparecendo na frente
    const body = lathe(turned([[0, 0], [u * 0.33, 0], [u * 0.39, bh * 0.07], [u * 0.4, bh * 0.2], [u * 0.36, bh * 0.5], [u * 0.27, bh * 0.8], [u * 0.17, bh * 0.96], [u * 0.1, bh], [0, bh]]), shell, 0, y0, 0, 44);
    body.scale.set(kx, 1, kz);
    g.add(body);
    for (const s of [-1, 1]) g.add(softBox(w * 0.14, h * 0.05, d * 0.2, dark, s * w * 0.16, 0, d * 0.37, h * 0.022, 4));
    const lean = Math.atan2(u * 0.04, bh * 0.3), pw = w * 0.2, ph = h * 0.085, pt = Math.min(0.012, d * 0.04);   // o peito inclina como o corpo
    const chest = grp(softBox(pw, ph, pt, dark, 0, -ph / 2, 0, ph * 0.4, 4));
    for (let i = -1; i <= 1; i++) chest.add(chamfer(pw * 0.15, ph * 0.2, pt * 0.4, amber, i * pw * 0.26, -ph * 0.1, pt * 0.42, pt * 0.15));   // os três tracinhos da voz
    chest.position.set(0, y0 + bh * 0.42, u * 0.372 * kz - pt * 0.25);
    chest.rotation.x = -lean;
    g.add(chest);

    // pescoço com a gola âmbar, e a cabeça: o quadrado arredondado escuro do logotipo, um pouco erguida — o Bip olha para
    // quem chega (e, na maquete vista do alto, o rosto aparece)
    g.add(cyl(u * 0.09, h * 0.04, dark, 0, y0 + bh - h * 0.012, 0, { seg: 24 }));
    g.add(torus(u * 0.105, Math.min(0.004, u * 0.014), amber, 0, y0 + bh - h * 0.002, 0, { seg: 32 }));
    const yh = y0 + bh + h * 0.02, room = h - yh, hw = w * 0.7, hd = d * 0.6;
    const br = Math.min(h * 0.036, u * 0.05), ant = h * 0.045 + 2 * br;                              // a bolinha da antena e o quanto ela sobe da cabeça
    const fits = (t) => Math.min(room / Math.cos(t) - ant, (room - (hd / 2) * Math.sin(t)) / Math.cos(t));   // a altura de cabeça que cabe, inclinada de t
    const tilt = Math.min(0.24, Math.asin(Math.min(1, (0.18 * d) / fits(0.24)))), hh = fits(tilt);   // inclina menos se a nuca fosse passar das costas
    const head = grp(), S = Math.min(hw, hh), yc = hh / 2, zf = hd / 2;
    head.add(softBox(hw, hh, hd, dark, 0, 0, 0, S * 0.25, 7));
    // o rosto, nas medidas do logotipo (quadrado de 64): olhos de raio 8 em (±10, +4), sorriso de (−10, −12) a (+10, −12) descendo 4
    const er = S * 0.125, ex = S * 0.156 * (1 + 0.5 * (hw / hh - 1)), ey = yc + S * 0.0625;
    for (const s of [-1, 1]) {
      head.add(ball(er, amber, s * ex, ey, zf - er * 0.12, { sz: 0.32, seg: 28 }));
      head.add(ball(er * 0.2, mat.glow('#fff6dc', 0.6), s * ex - er * 0.34, ey + er * 0.38, zf + er * 0.13, { sz: 0.5, seg: 10 }));   // o brilhinho do olho
    }
    const sr = S * 0.03125, sy = yc - S * 0.1875, smile = [];
    for (let k = 0; k <= 10; k++) { const t = k / 10; smile.push([ex * (2 * t - 1), sy - S * 0.25 * t * (1 - t), zf + sr * 0.3]); }
    head.add(tube(smile, sr, amber, { seg: 24 }));
    for (const p of [smile[0], smile[10]]) head.add(ball(sr, amber, p[0], p[1], p[2], { seg: 10 }));   // as pontas redondas do traço
    const et = w * 0.035, earR = S * 0.17;                                                           // orelhas: dois discos com o miolo âmbar
    for (const s of [-1, 1]) {
      head.add(rod(earR, et, trim, s * (hw / 2 + et / 2 - 0.002), yc, 0, 'x', { seg: 28 }));
      head.add(rod(earR * 0.5, et * 0.3, amber, s * (hw / 2 + et - 0.002), yc, 0, 'x', { seg: 20 }));
    }
    head.add(cyl(u * 0.03, h * 0.014, dark, 0, hh - 0.001, 0, { rTop: u * 0.014, seg: 14 }));        // antena
    head.add(cyl(u * 0.011, ant - br, dark, 0, hh, 0, { seg: 8 }));
    head.add(ball(br, amber, 0, hh + ant - br, 0, { seg: 18 }));
    head.position.y = yh;
    head.rotation.x = -tilt;
    g.add(head);

    // os bracinhos: o direito (de quem olha) dá tchau
    const ar = u * 0.04, hr = u * 0.058, sx = u * 0.3 * kx;
    const arm = (s, hand) => {
      const shoulder = [s * sx, y0 + bh * 0.67, u * 0.02 * kz];
      g.add(ball(ar * 1.3, trim, ...shoulder, { seg: 14 }), stick(shoulder, hand, ar, dark, { seg: 12 }), ball(hr, shell, ...hand, { seg: 16 }));
    };
    arm(-1, [-(w / 2 - hr), y0 + bh * 0.22, u * 0.07 * kz]);
    arm(1, [w / 2 - hr, y0 + bh * 1.1, u * 0.06 * kz]);
    return g;
  },

  objeto(it) {
    const { w, d, h } = it, g = grp(), u = Math.min(w, d, h);
    const c = it.color || '#cdbfa6', body = mat.paint(c, 0.7), dark = mat.paint(it.color2 || dim(c, 0.62), 0.7), lidMat = mat.paint(dim(c, 0.9), 0.7);
    const paper = mat.paint(PAPER, 0.8), inkMat = mat.paint('#4a4640', 0.8);
    const flat = h < Math.min(w, d) * 0.3, e = Math.min(0.012, u * 0.05), r = u * 0.12;              // baixinho: sem tampa, e a etiqueta vai em cima
    const base = clamp(h * 0.1, Math.min(0.004, h * 0.3), 0.05), lid = flat ? 0 : clamp(h * 0.16, 0.004, 0.09), lt = Math.min(0.003, e, h * 0.1);
    const top = flat ? h - lt : h - lid * 0.6;
    g.add(rbox(w, base, d, dark, 0, 0, 0, Math.min(r, base * 0.45)));                                // a faixa escura do pé
    g.add(rbox(w - 2 * e, top - base * 0.6, d - 2 * e, body, 0, base * 0.6, 0, r));                  // o corpo
    if (lid) g.add(rbox(w, lid, d, lidMat, 0, h - lid, 0, Math.min(r, lid * 0.45)));                 // a tampa, um pouco maior que o corpo
    if (flat) {
      const lw = Math.min(w * 0.5, 0.3), ld = Math.min(d * 0.4, 0.16);
      g.add(box(lw, lt, ld, paper, 0, h - lt, 0));
      for (const k of [-1, 1]) g.add(box(lw * (k < 0 ? 0.7 : 0.5), lt * 0.3, ld * 0.12, inkMat, -lw * (k < 0 ? 0.08 : 0.18), h - lt * 0.29, k * ld * 0.18));
    } else {
      const bodyH = h - lid - base, lw = Math.min(w * 0.46, 0.3), lh = Math.min(bodyH * 0.42, lw * 0.6), yl = base + (bodyH - lh) / 2, zl = d / 2 - e;
      g.add(box(lw, lh, lt, paper, 0, yl, zl + lt / 2));                                             // etiqueta clara na frente, com duas linhas escritas
      for (const k of [1, -1]) g.add(box(lw * (k > 0 ? 0.7 : 0.5), lh * 0.12, lt * 0.3, inkMat, -lw * (k > 0 ? 0.08 : 0.18), yl + lh / 2 + k * lh * 0.16 - lh * 0.06, zl + lt * 1.14));
      const hw = Math.min(e, 0.008);
      for (const s of [-1, 1]) g.add(chamfer(hw, Math.min(h * 0.07, 0.03), d * 0.3, dark, s * (w / 2 - e + hw / 2 - 0.0005), base + bodyH * 0.72, 0, hw * 0.3));   // alças nas laterais
    }
    return g;
  },
};
