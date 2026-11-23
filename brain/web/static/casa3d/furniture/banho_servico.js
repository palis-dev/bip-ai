/* Casa 3D — móveis de banheiro, lavanderia e serviço: vaso, pia, box, banheira, toalheiro, cesto, máquina de lavar, secadora,
 * tanque, varal, tábua de passar, aquecedor, botijão, estante de aço, caixas e aspirador. O contrato dos construtores está no
 * topo de estar.js.
 *
 * Louça não é caixa: vaso, cuba, banheira e tanque têm contorno oval (ou de cantos bem redondos) e são ocos por dentro. Para
 * isso este arquivo tem uma forma própria, `loft`, que o kit não tem: costura anéis de baixo para cima, como o torno, mas cada
 * anel pode ser oval, retângulo de cantos redondos ou um "D" (frente oval, fundo reto) e pode estar deslocado do eixo.
 *
 * O catálogo guarda coisas parecidas no mesmo tipo; o rótulo e os detalhes escolhem a variante: lavatório de coluna ou cuba de
 * apoio (pia), ofurô e hidromassagem (banheira), lava e seca frontal (máquina de lavar), tanque de concreto ou com gabinete,
 * quadro de luz e boiler (aquecedor), robô, vassoura, rodo e balde (aspirador), caixas organizadoras (caixas).
 */
import { THREE, at, ball, box, cyl, grp, lathe, legs, mat, rbox, shade, shadow, slab, tag, torus, tube } from '../kit.js';

const LOUCA = '#f6f5f1', INOX = '#c6c9cd', GRAFITE = '#2b2c2f';
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
/** 0 → 1 suave enquanto x vai de a até b. */
const sstep = (a, b, x) => { const t = clamp((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };
const pick = (rnd, list) => list[Math.min(list.length - 1, Math.floor(rnd() * list.length))];
/** O que o item diz de si (rótulo, detalhes, material), em minúsculas e sem acento: as pistas de variante ("frontal", "robô"). */
const hint = (it) => `${it.label || ''} ${it.details || ''} ${it.material || ''}`.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');

function hsl(color) {
  const out = { h: 0, s: 0, l: 0 };
  new THREE.Color(color).getHSL(out);
  return out;
}
/** Marcenaria: madeira quando a cor (ou o texto) é de madeira; laca nas outras. */
function joinery(color, t = '') {
  const { h, s, l } = hsl(color);
  const woody = /madeir|freijo|carvalho|nogueira|imbuia|cumaru|pinus/.test(t) || (h > 0.03 && h < 0.14 && s > 0.15 && l > 0.14 && l < 0.76);
  return woody && !/laca|laquead/.test(t) ? mat.wood(color) : mat.paint(color, 0.42);
}
/** Linha branca: cinza médio vira inox escovado; branco, preto e cores, esmalte liso. */
function enamel(color, t = '') {
  const { s, l } = hsl(color);
  return /inox|escovad/.test(t) || (s < 0.14 && l > 0.42 && l < 0.84) ? mat.metal(color, 0.36) : mat.paint(color, 0.32);
}

// ---------------------------------------------------------------------------------------------- formas locais
/** Cilindro deitado ao longo de X ou de Z. Aqui (x, y, z) é o CENTRO; com `o.rTop`, essa ponta fica para +Z (ou para −X). */
function rod(r, len, material, x, y, z, axis = 'x', o = {}) {
  const m = cyl(r, len, material, 0, 0, 0, { seg: 16, ...o });
  if (axis === 'x') m.rotation.z = Math.PI / 2; else m.rotation.x = Math.PI / 2;
  m.position.set(x, y, z);
  return m;
}
/** Tubo reto entre dois pontos [x, y, z] (pernas em X, cabos inclinados). */
function strut(a, b, r, material, seg = 12) {
  const va = new THREE.Vector3(a[0], a[1], a[2]), vb = new THREE.Vector3(b[0], b[1], b[2]);
  const m = cyl(r, va.distanceTo(vb), material, 0, 0, 0, { seg });
  m.position.copy(va).add(vb).multiplyScalar(0.5);
  m.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), vb.sub(va).normalize());
  return m;
}

/** Peça em pé feita deitada e girada: assim os veios da madeira correm na vertical (laterais e portas), como nos outros armários. */
function upright(w, h, d, material, x, y, z, r = 0) {
  const m = r > 0 ? rbox(h, w, d, material, 0, 0, 0, r) : box(h, w, d, material);
  m.rotation.z = Math.PI / 2;
  m.position.set(x, y + h / 2, z);
  return m;
}

/** Os vértices de `list` (o mesmo ponto repetido numa emenda ou num polo) passam a dividir a mesma normal. */
function weld(nor, list) {
  let sx = 0, sy = 0, sz = 0;
  for (const v of list) { sx += nor.getX(v); sy += nor.getY(v); sz += nor.getZ(v); }
  const l = Math.hypot(sx, sy, sz) || 1;
  for (const v of list) nor.setXYZ(v, sx / l, sy / l, sz / l);
}

/** Um anel do `loft`: meia largura `a` (eixo X), meia profundidade `b` (eixo Z) e altura `y`. Opções: `r` = raio dos cantos
 *  (sem ele o anel é oval); `bf`/`bb` e `rf`/`rb` = frente (+Z) e fundo diferentes; `x`, `z` = centro; `hard` = quina viva. */
const ring = (a, b, y, o = {}) => ({ a, y, bf: o.bf ?? b, bb: o.bb ?? b, rf: o.rf ?? o.r ?? Infinity, rb: o.rb ?? o.r ?? Infinity, x: o.x ?? 0, z: o.z ?? 0, hard: !!o.hard });
/** O mesmo anel `e` metros para dentro (ou para fora, com `e` negativo), na altura `y`. */
const inset = (rg, e, y = rg.y, o = {}) => ({ ...rg, a: rg.a - e, bf: rg.bf - e, bb: rg.bb - e, rf: Math.max(0, rg.rf - e), rb: Math.max(0, rg.rb - e), y, hard: false, ...o });
/** O mesmo anel encolhido em torno do centro. */
const scaled = (rg, k, y = rg.y) => ({ ...rg, a: rg.a * k, bf: rg.bf * k, bb: rg.bb * k, rf: rg.rf * k, rb: rg.rb * k, y, hard: false });
/** O anel fechado num ponto (tampa ou fundo). */
const pole = (rg, y = rg.y) => ({ ...rg, a: 0, bf: 0, bb: 0, y, hard: false });

/** Casca costurada anel a anel. Como no `lathe` do kit, a ordem dá o lado visível: de baixo para cima é a face de fora; da
 *  borda para baixo, a de dentro (o rebaixo de uma cuba). Anel `hard` vira quina viva; os outros saem alisados.
 *  `planar` = textura projetada de cima (placas); sem ele a textura dá a volta na peça (cestos, cascos). */
function loft(rings, material, x = 0, y = 0, z = 0, seg = 10, planar = false) {
  const rows = [];
  for (const rg of rings) { rows.push(rg); if (rg.hard) rows.push(rg); }
  const n = seg * 4 + 1;                                           // `seg` pontos por canto + a volta fechando (para o UV emendar)
  const pos = new Float32Array(rows.length * n * 3), uv = new Float32Array(rows.length * n * 2), index = [];
  const total = [];
  let girth = 1e-6, run = 0;
  rows.forEach((rg, k) => {
    const a = Math.max(1e-4, rg.a), o = k * n;
    if (k) { const p = rows[k - 1]; run += Math.hypot(rg.y - p.y, Math.max(Math.abs(rg.a - p.a), Math.abs(rg.bf - p.bf), Math.abs(rg.bb - p.bb))); }
    let len = 0, px = 0, pz = 0;
    for (let i = 0; i < n; i++) {
      const ii = i % (n - 1), q = Math.floor(ii / seg), front = q < 2;                                     // quadrante: +X+Z, −X+Z, −X−Z, +X−Z
      const b = Math.max(1e-4, front ? rg.bf : rg.bb), r = Math.max(0, front ? rg.rf : rg.rb), rx = Math.min(r, a), rz = Math.min(r, b);
      const ang = (q + (ii - q * seg) / (seg - 1)) * Math.PI / 2;
      const vx = rg.x + (q === 0 || q === 3 ? 1 : -1) * (a - rx) + rx * Math.cos(ang), vz = rg.z + (front ? 1 : -1) * (b - rz) + rz * Math.sin(ang);
      if (i) len += Math.hypot(vx - px, vz - pz);
      pos[(o + i) * 3] = vx; pos[(o + i) * 3 + 1] = rg.y; pos[(o + i) * 3 + 2] = vz;
      uv[(o + i) * 2] = len; uv[(o + i) * 2 + 1] = run;
      px = vx; pz = vz;
    }
    total.push(len);
    girth = Math.max(girth, len);
  });
  const turns = Math.max(1, Math.round(girth / 0.7));             // uma volta de textura a cada ~70 cm, como nas peças do kit
  rows.forEach((rg, k) => {
    for (let i = 0; i < n; i++) {
      const j = k * n + i;
      if (planar) { uv[j * 2] = pos[j * 3] / 0.7; uv[j * 2 + 1] = pos[j * 3 + 2] / 0.7; continue; }
      uv[j * 2] = (total[k] > 1e-5 ? uv[j * 2] / total[k] : i / (n - 1)) * turns;
      uv[j * 2 + 1] = (uv[j * 2 + 1] / girth) * turns;            // mesma escala nos dois sentidos: a trama não estica
    }
  });
  for (let k = 0; k < rows.length - 1; k++) for (let i = 0; i < n - 1; i++) {
    const v = k * n + i;
    index.push(v, v + n, v + 1, v + n, v + n + 1, v + 1);
  }
  const geo = new THREE.BufferGeometry();
  geo.setIndex(index);
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  geo.setAttribute('uv', new THREE.BufferAttribute(uv, 2));
  geo.computeVertexNormals();
  // pontos repetidos (a emenda da volta, os lados de comprimento zero de um oval, o polo) dividem a mesma normal: sem vinco
  const nor = geo.getAttribute('normal');
  rows.forEach((rg, k) => {
    const o = k * n;
    if (rg.a < 1e-3 && rg.bf < 1e-3 && rg.bb < 1e-3) { weld(nor, Array.from({ length: n }, (_, i) => o + i)); return; }
    const same = (i, j) => Math.abs(pos[(o + i) * 3] - pos[(o + j) * 3]) + Math.abs(pos[(o + i) * 3 + 2] - pos[(o + j) * 3 + 2]) < 1e-6;
    for (let q = 0; q < 4; q++) {
      const i = q * seg + seg - 1, list = same(i, i + 1) ? [o + i, o + i + 1] : [];
      if (q === 3) { if (!list.length) list.push(o + n - 1); list.push(o); }
      if (list.length > 1) weld(nor, list);
    }
  });
  const m = new THREE.Mesh(geo, material);
  m.position.set(x, y, z);
  return shadow(m);
}

/** Placa de contorno livre e borda arredondada (assento, tampa, tábua): `outline` é um `ring` na altura da base.
 *  `o.crown` = abaulado no meio; `o.bottom` = fecha também por baixo (quando a placa fica em balanço). */
function plate(outline, t, material, o = {}) {
  const e = Math.min(t * 0.4, 0.008), y = outline.y, crown = o.crown ?? 0;
  const rings = [inset(outline, e, y), inset(outline, 0, y + e), inset(outline, 0, y + t - e), inset(outline, e, y + t)];
  if (o.bottom) rings.unshift(pole(outline, y));
  if (crown) rings.push(scaled(outline, 0.6, y + t + crown * 0.75));
  rings.push(pole(outline, y + t + crown));
  return loft(rings, material, 0, 0, 0, o.seg ?? 10, true);
}

/** Trouxa de pano: uma bola amassada (cada ponto sai ou entra um pouco), para roupa amontoada não parecer travesseiro.
 *  Como no `ball` do kit, y é o centro e `o.sx/sy/sz` esticam; `o.amp` = quanto amassa. */
function lump(r, material, x, y, z, rnd, o = {}) {
  const m = ball(r, material, x, y, z, { seg: 20, ...o }), geo = m.geometry, pos = geo.getAttribute('position'), v = new THREE.Vector3(), amp = o.amp ?? 0.07;
  const waves = Array.from({ length: 5 }, () => [(rnd() - 0.5) * 9, (rnd() - 0.5) * 9, (rnd() - 0.5) * 9, rnd() * 6.3]);
  for (let i = 0; i < pos.count; i++) {
    v.fromBufferAttribute(pos, i).normalize();
    let k = 1;
    for (const [a, b, c, ph] of waves) k += amp * Math.sin(a * v.x + b * v.y + c * v.z + ph);
    pos.setXYZ(i, v.x * r * k, v.y * r * k, v.z * r * k);
  }
  geo.computeVertexNormals();
  const nor = geo.getAttribute('normal'), ws = geo.parameters.widthSegments, hs = geo.parameters.heightSegments;
  for (let iy = 0; iy <= hs; iy++) {                               // a emenda da esfera e os dois polos
    const o0 = iy * (ws + 1);
    weld(nor, iy === 0 || iy === hs ? Array.from({ length: ws + 1 }, (_, i) => o0 + i) : [o0, o0 + ws]);
  }
  return m;
}

/** Trecho de torno (só parte da volta): as abas da alça do botijão. */
function arc(profile, material, y, phi0, phiLen, seg = 10) {
  const m = new THREE.Mesh(new THREE.LatheGeometry(profile.map((p) => new THREE.Vector2(Math.max(1e-4, p[0]), p[1])), seg, phi0, phiLen), material);
  m.position.y = y;
  return shadow(m);
}

// ---------------------------------------------------------------------------------------------- peças reaproveitadas
/** Gabinete de portas lisas sobre pés (pia, tanque). Sem tampo — a cuba desce por dentro. Portas em `zFront`, de y0 a y1. */
function cabinet(w, zBack, zFront, y0, y1, body, front, metal) {
  const g = grp(), t = Math.min(0.018, w * 0.05), bh = Math.max(0.01, y1 - y0);
  const doorT = Math.min(0.019, (zFront - zBack) * 0.12), zDoor = zFront - doorT, depth = Math.max(0.01, zDoor - zBack), zc = zBack + depth / 2;
  for (const s of [-1, 1]) g.add(upright(t, bh, depth, body, s * (w / 2 - t / 2), y0, zc));                     // laterais
  g.add(box(w - 2 * t, bh, Math.min(0.012, depth * 0.2), body, 0, y0, zBack + Math.min(0.006, depth * 0.1)));   // fundo
  g.add(box(w - 2 * t, t, depth, body, 0, y0, zc));                                                              // base
  const n = Math.max(1, Math.round(w / 0.45)), dw = w / n, gap = Math.min(0.004, dw * 0.03);
  for (let i = 0; i < n; i++) {
    const x = -w / 2 + dw * (i + 0.5), side = i % 2 === 0 ? 1 : -1, hl = Math.min(0.16, bh * 0.3);              // as portas abrem aos pares
    g.add(upright(dw - gap, bh - gap, doorT, front, x, y0 + gap / 2, zDoor + doorT / 2, 0.004));
    g.add(rbox(Math.min(0.012, dw * 0.06), hl, 0.02, metal, x + side * (dw / 2 - Math.min(0.045, dw * 0.16)), y1 - bh * 0.1 - hl, zFront + 0.006, 0.004));   // puxador
  }
  const fr = Math.min(0.018, w * 0.04);
  g.add(at(legs(w, zFront - zBack, y0, metal, { inset: Math.min(0.02, w * 0.04), r: fr * 0.7, rTop: fr }), 0, 0, (zFront + zBack) / 2));
  return g;
}

/** Misturador de mesa (monocomando) do lavatório: origem na base, bica para +Z; `s` = escala (1 ≈ 15 cm de altura). */
function mixerTap(metal, s = 1) {
  const g = grp(cyl(0.024 * s, 0.008 * s, metal, 0, 0, 0, { seg: 20 }));                                        // canopla
  g.add(cyl(0.017 * s, 0.1 * s, metal, 0, 0.008 * s, 0, { rTop: 0.015 * s, seg: 20 }));                          // corpo
  g.add(tube([[0, 0.078 * s, 0.006 * s], [0, 0.094 * s, 0.05 * s], [0, 0.09 * s, 0.1 * s], [0, 0.072 * s, 0.118 * s]], 0.0095 * s, metal, { tension: 0.5 }));   // bica
  g.add(cyl(0.0175 * s, 0.018 * s, metal, 0, 0.108 * s, 0, { rTop: 0.013 * s, seg: 20 }));
  const lever = rbox(0.011 * s, 0.007 * s, 0.062 * s, metal, 0, 0, 0, 0.003 * s);                                // alavanca, levantada para a frente
  lever.position.set(0, 0.134 * s, 0.022 * s);
  lever.rotation.x = -0.32;
  g.add(lever);
  return g;
}

/** Torneira de bica alta (cuba de apoio): origem na base, bica para +Z; `s` = escala (1 ≈ 30 cm de altura). */
function tallTap(metal, s = 1) {
  const g = grp(cyl(0.024 * s, 0.008 * s, metal, 0, 0, 0, { seg: 20 }));
  g.add(cyl(0.016 * s, 0.05 * s, metal, 0, 0.008 * s, 0, { seg: 20 }));
  g.add(tube([[0, 0.05 * s, 0], [0, 0.2 * s, 0], [0, 0.262 * s, 0.03 * s], [0, 0.27 * s, 0.085 * s], [0, 0.235 * s, 0.128 * s], [0, 0.2 * s, 0.132 * s]], 0.011 * s, metal, { tension: 0.5 }));
  g.add(rod(0.006 * s, 0.05 * s, metal, 0.03 * s, 0.04 * s, 0, 'x', { seg: 10 }));                               // alavanca de lado
  return g;
}

/** Torneira de tanque: haste, bica virada para baixo e volante em cruz. Origem na base, bica para +Z; `s` = escala. */
function crossTap(metal, s = 1) {
  const g = grp(cyl(0.02 * s, 0.01 * s, metal, 0, 0, 0, { seg: 16 }));
  g.add(cyl(0.012 * s, 0.11 * s, metal, 0, 0.01 * s, 0, { seg: 14 }));
  g.add(tube([[0, 0.1 * s, 0], [0, 0.118 * s, 0.03 * s], [0, 0.116 * s, 0.1 * s], [0, 0.098 * s, 0.126 * s], [0, 0.07 * s, 0.129 * s]], 0.01 * s, metal, { tension: 0.5 }));
  g.add(cyl(0.013 * s, 0.032 * s, metal, 0, 0.118 * s, 0, { seg: 14 }));
  g.add(rod(0.006 * s, 0.07 * s, metal, 0, 0.156 * s, 0, 'x', { seg: 10 }));
  g.add(rod(0.006 * s, 0.07 * s, metal, 0, 0.156 * s, 0, 'z', { seg: 10 }));
  return g;
}

/** Pano dobrado sobre uma barra que corre ao longo de X (toalha no toalheiro, roupa no varal). Origem no eixo da barra;
 *  `front` e `back` = quanto cai de cada lado. */
function draped(width, front, back, rodR, th, material, stripe = null) {
  const g = grp(rod(rodR + th, width, material, 0, 0, 0, 'x', { seg: 14 }));
  g.add(rbox(width, front, th, material, 0, -front, rodR + th / 2, th * 0.4));
  g.add(rbox(width, back, th, material, 0, -back, -(rodR + th / 2), th * 0.4));
  if (stripe) g.add(box(width + 0.002, Math.min(0.022, front * 0.1), th + 0.002, stripe, 0, -front * 0.88, rodR + th / 2));
  return g;
}

/** Frasco (xampu, produto de limpeza) com tampa. Origem na base. */
function bottle(r, hh, color, cap = '#f1efe9') {
  return grp(lathe([[r * 0.94, 0], [r, hh * 0.04], [r, hh * 0.58], [r * 0.86, hh * 0.7], [r * 0.38, hh * 0.82], [r * 0.36, hh * 0.86], [0, hh * 0.86]], mat.plastic(color, 0.4), 0, 0, 0, 16),
    cyl(r * 0.4, hh * 0.14, mat.plastic(cap, 0.5), 0, hh * 0.86, 0, { seg: 12 }));
}

/** Caixa de papelão fechada com fita (origem no centro da base). A fita corre ao longo de X e desce pelas pontas. */
function carton(bw, bh, bd, rnd, color = null, tapeColor = null) {
  const tone = color || pick(rnd, ['#c49a6c', '#b98f5f', '#cda677', '#bf9565']);
  const tape = mat.plastic(tapeColor || shade(tone, 1.24), 0.3);
  const g = grp(rbox(bw, bh, bd, mat.basic(tone, 0.92), 0, 0, 0, Math.min(0.004, bh * 0.05)));
  const tw = Math.min(0.05, bd * 0.3), drop = Math.min(0.06, bh * 0.4);
  g.add(box(bw + 0.004, 0.004, tw, tape, 0, bh - 0.002, 0));                                                        // 2 mm de relevo: de longe não "pisca" contra o papelão
  for (const s of [-1, 1]) g.add(box(0.004, drop, tw, tape, s * bw / 2, bh - drop, 0));
  if (rnd() < 0.65) g.add(box(Math.min(0.1, bw * 0.35), Math.min(0.06, bh * 0.3), 0.004, mat.paint('#f4f1e8', 0.7), (rnd() - 0.5) * bw * 0.4, bh * (0.3 + rnd() * 0.25), bd / 2));   // etiqueta
  return g;
}

/** Caixa organizadora de plástico, com tampa e etiqueta. Origem no centro da base. */
function bin(bw, bh, bd, color) {
  return grp(rbox(bw * 0.94, bh * 0.9, bd * 0.94, mat.plastic(color, 0.4), 0, 0, 0, Math.min(0.015, bh * 0.15)),
    rbox(bw, bh * 0.1, bd, mat.plastic(shade(color, 0.8), 0.45), 0, bh * 0.9, 0, Math.min(0.008, bh * 0.04)),
    box(bw * 0.3, bh * 0.16, 0.004, mat.paint('#f4f1e8', 0.7), 0, bh * 0.42, bd * 0.47));
}

/** Lata de tinta: metal com o rótulo colorido. */
function paintCan(r, hh, color) {
  const steel = mat.metal(INOX, 0.3);
  return grp(cyl(r, hh, steel, 0, 0, 0, { seg: 20 }), cyl(r + 0.0012, hh * 0.62, mat.paint(color, 0.5), 0, hh * 0.16, 0, { seg: 20 }),
    torus(r * 0.9, Math.min(0.004, r * 0.06), steel, 0, hh, 0, { seg: 20 }));
}

/** Caixa de ferramentas: corpo colorido, tampa preta com alça e dois fechos. */
function toolbox(bw, bh, bd, color) {
  const dark = mat.plastic('#1f2023', 0.5), r = Math.min(0.012, bh * 0.08);
  const g = grp(rbox(bw, bh * 0.6, bd, mat.plastic(color, 0.45), 0, 0, 0, r), rbox(bw, bh * 0.26, bd, dark, 0, bh * 0.61, 0, r));
  g.add(rbox(bw * 0.42, bh * 0.13, Math.min(0.03, bd * 0.2), dark, 0, bh * 0.87, 0, r * 0.6));
  for (const s of [-1, 1]) g.add(box(Math.min(0.03, bw * 0.1), bh * 0.2, 0.004, mat.metal(INOX, 0.35), s * bw * 0.28, bh * 0.5, bd / 2 + 0.001));
  return g;
}

/** Balde de plástico (oco). */
function bucket(r, hh, color) {
  const m = mat.plastic(color, 0.45);
  return grp(lathe([[r * 0.72, 0], [r * 0.97, hh * 0.97], [r, hh], [r * 0.93, hh], [r * 0.68, hh * 0.06], [0, hh * 0.06]], m, 0, 0, 0, 22),
    torus(r * 0.97, Math.min(0.006, r * 0.06), m, 0, hh - Math.min(0.006, r * 0.06), 0, { seg: 22 }));
}

/** Em que lado (±X) vai o vidro lateral do box: o lado que NÃO tem parede. A planta dá a posição no cômodo (x, z a partir do
 *  canto noroeste) e o giro; se um lado está colado na parede norte ou oeste, o vidro vai no outro. Sem essas pistas: +X. */
function openSide(it) {
  const rot = (((Number(it.rot) || 0) % 360) + 360) % 360, x = Number(it.x), z = Number(it.z);
  if (!Number.isFinite(x) || !Number.isFinite(z) || it.x == null || it.z == null || rot % 90 !== 0) return 1;
  const near = (v) => v - it.w / 2 < 0.25;                         // esse lado encosta na parede de onde a planta mede
  // o lado +X do móvel olha para: rot 0 → leste, 90 → norte, 180 → oeste, 270 → sul (rot gira como rotation.y)
  return [near(x) ? 1 : -1, near(z) ? -1 : 1, near(x) ? -1 : 1, near(z) ? 1 : -1][Math.round(rot / 90) % 4];
}

// ---------------------------------------------------------------------------------------------- variantes
/** Lavatório de coluna: bacia de louça sobre um pedestal, sem gabinete. */
function pedestalSink(it) {
  const { w, d, h } = it;
  const cer = mat.ceramic(it.color || LOUCA), chrome = mat.chrome(), g = grp();
  const A = Math.min(w / 2, 0.36), B = d / 2, bh = Math.min(0.2, h * 0.24), y0 = h - bh;
  const deck = clamp(d * 0.22, 0.02, 0.11), rimS = Math.min(0.035, A * 0.14), rimF = Math.min(0.03, d * 0.07);
  const ib = Math.max(0.01, (d - deck - rimF) / 2), iz = -B + deck + ib, ia = Math.max(0.01, A - rimS), ir = Math.min(ia, ib) * 0.9, e = Math.min(0.006, bh * 0.05);
  const R = Math.min(A, B) * 0.75, depth = bh * 0.62;
  g.add(loft([ring(0, 0, y0, { z: -B * 0.3 }), ring(A * 0.45, B * 0.5, y0, { r: R * 0.5, z: -B * 0.35 }), ring(A * 0.8, B * 0.84, y0 + bh * 0.4, { r: R * 0.8, z: -B * 0.14 }),
    ring(A, B, y0 + bh * 0.8, { r: R }), ring(A, B, h - e, { r: R }), ring(A - e, B - e, h, { r: R, hard: true }),
    ring(ia + e, ib + e, h, { r: ir + e, z: iz, hard: true }), ring(ia, ib, h - e, { r: ir, z: iz }), ring(ia * 0.94, ib * 0.92, h - depth * 0.45, { r: ir * 0.9, z: iz }),
    ring(ia * 0.7, ib * 0.66, h - depth * 0.9, { r: ir * 0.66, z: iz }), ring(ia * 0.2, ib * 0.2, h - depth, { z: iz }), ring(0, 0, h - depth, { z: iz })], cer, 0, 0, 0, 12));
  const ca = Math.min(A * 0.34, 0.11), cb = Math.min(B * 0.5, 0.1), cz = -B * 0.38;                               // coluna: afina no meio
  const col = [];
  for (let i = 0; i <= 6; i++) { const t = i / 6, k = 1 - 0.22 * Math.sin(t * Math.PI) + 0.12 * (1 - sstep(0, 0.12, t)); col.push(ring(ca * k, cb * k, (y0 + 0.01) * t, { r: Math.min(ca, cb) * 0.7 * k, z: cz })); }
  g.add(loft(col, cer, 0, 0, 0, 8));
  g.add(cyl(Math.min(0.022, ia * 0.12), 0.004, chrome, 0, h - depth, iz, { seg: 16 }));                           // válvula
  g.add(at(mixerTap(chrome, Math.min(clamp(deck / 0.1, 0.5, 1.1), d / 0.3)), 0, h, -B + deck * 0.48));
  return g;
}

/** Máquina de abertura superior: tampa de vidro fumê em cima (o cesto de inox aparece por baixo) e painel inclinado atrás. */
function topLoader(it, t) {
  const { w, d, h } = it;
  const base = it.color || (/inox|prata|titan/.test(t) ? '#b9bcc0' : '#f2f1ed');
  const body = enamel(base, t), cap = mat.plastic(it.color2 || shade(base, 0.955), 0.4), dark = mat.plastic('#1b1d21', 0.3);
  const g = grp(), back = -d / 2;
  const foot = Math.min(0.02, h * 0.025), panelH = Math.min(0.11, h * 0.115), deckY = h - panelH, capH = Math.min(0.055, h * 0.06);
  const cr = Math.min(0.03, w * 0.06, d * 0.06), e = Math.min(0.006, cr * 0.4);
  // rodapé recuado, gabinete sem tampo (o cesto desce por dentro) e, por cima, o tampo de plástico com a boca
  const plinth = Math.min(0.05, h * 0.05), by = foot + plinth, rec = Math.min(0.008, w * 0.015);
  g.add(rbox(w - 2 * rec, plinth + e, d - 2 * rec, mat.plastic('#5a5d62', 0.5), 0, foot, 0, Math.min(0.008, plinth * 0.3)));
  g.add(loft([ring(w / 2 - e, d / 2 - e, by, { r: cr }), ring(w / 2, d / 2, by + e, { r: cr }), ring(w / 2, d / 2, deckY - capH, { r: cr })], body, 0, 0, 0, 6));
  const panelD = Math.min(0.17, d * 0.26), zo = panelD / 2, ro = Math.max(0.01, Math.min(w * 0.37, (d - panelD) * 0.41));
  g.add(loft([ring(w / 2, d / 2, deckY - capH, { r: cr }), ring(w / 2, d / 2, deckY - e, { r: cr }), ring(w / 2 - e, d / 2 - e, deckY, { r: cr, hard: true }),
    ring(ro + e, ro + e, deckY, { z: zo, hard: true }), ring(ro, ro, deckY - e, { z: zo }), ring(ro * 0.985, ro * 0.985, deckY - capH * 1.2, { z: zo })], cap, 0, 0, 0, 8));
  const dh = Math.min(0.3, (deckY - by) * 0.42), dy = deckY - capH * 1.2;
  g.add(lathe([[ro * 0.985, 0], [ro * 0.97, -dh * 0.85], [ro * 0.82, -dh], [0, -dh]], mat.metal(INOX, 0.28), 0, dy, zo, 28));   // cesto
  g.add(lathe([[ro * 0.5, 0], [ro * 0.42, dh * 0.06], [ro * 0.17, dh * 0.2], [ro * 0.13, dh * 0.6], [ro * 0.1, dh * 0.64], [0, dh * 0.65]], mat.plastic('#eceae4', 0.4), 0, dy - dh, zo, 20));   // agitador
  // tampa fechada: moldura + vidro fumê, com a pega na frente
  const lz0 = back + panelD + Math.min(0.006, d * 0.01), lz1 = d / 2 - Math.min(0.022, d * 0.035), lb = Math.max(0.01, (lz1 - lz0) / 2), lz = (lz0 + lz1) / 2;
  const la = Math.max(0.01, w / 2 - Math.min(0.028, w * 0.05)), lidT = Math.min(0.018, panelH * 0.2), fw = Math.min(0.05, la * 0.2, lb * 0.25), ly = deckY + 0.001, lr = Math.max(0.004, cr - 0.01);
  g.add(loft([ring(la, lb, ly, { r: lr, z: lz }), ring(la, lb, ly + lidT - e * 0.5, { r: lr, z: lz }), ring(la - e * 0.5, lb - e * 0.5, ly + lidT, { r: lr, z: lz, hard: true }),
    ring(la - fw, lb - fw, ly + lidT, { r: lr * 0.6, z: lz, hard: true }), ring(la - fw, lb - fw, ly + lidT * 0.3, { r: lr * 0.6, z: lz })], cap, 0, 0, 0, 6));
  g.add(box(2 * (la - fw) + 0.004, lidT * 0.45, 2 * (lb - fw) + 0.004, mat.glass('#2c3036', 0.52), 0, ly + lidT * 0.35, lz));
  g.add(rbox(Math.min(0.14, w * 0.24), 0.006, Math.min(0.014, fw * 0.4), dark, 0, ly + lidT - 0.002, lz1 - fw * 0.5, 0.003));
  // painel de comandos atrás, inclinado para quem usa
  const topD = panelD * 0.42, pa = w / 2 - Math.min(0.004, w * 0.01), pr = cr * 0.8;
  g.add(loft([ring(pa, panelD / 2, deckY - e, { r: pr, z: back + panelD / 2 }), ring(pa - e, topD / 2, h - e, { r: pr * 0.7, z: back + topD / 2 }),
    ring(pa - 2 * e, topD / 2 - e, h, { r: pr * 0.6, z: back + topD / 2 }), ring(0, 0, h, { z: back + topD / 2 })], cap, 0, 0, 0, 6));
  const L = Math.hypot(panelH, panelD - topD), face = grp();       // os comandos são montados deitados e o grupo inclina junto com a face
  face.add(box(w * 0.26, 0.004, L * 0.46, mat.plastic('#0e1014', 0.15), -w * 0.03, 0, 0));                           // visor
  const kr = Math.min(0.032, L * 0.3, w * 0.07);
  face.add(cyl(kr * 1.15, 0.004, mat.chrome(), w * 0.3, 0, 0, { seg: 22 }));
  face.add(cyl(kr, Math.min(0.016, kr * 0.6), mat.metal(INOX, 0.3), w * 0.3, 0, 0, { rTop: kr * 0.86, seg: 22 }));   // seletor de programas
  for (let i = 0; i < 3; i++) face.add(cyl(Math.min(0.01, L * 0.09), 0.005, mat.plastic(i ? '#d9d7d1' : '#4fb3d9', 0.4), -w * (0.25 + i * 0.07), 0, 0, { seg: 12 }));
  face.position.set(0, deckY - e + panelH / 2, back + (panelD + topD) / 2);
  face.rotation.x = Math.atan2(panelH, panelD - topD);
  g.add(face);
  g.add(legs(w, d, foot, mat.rubber(), { inset: Math.min(0.03, w * 0.06), r: Math.min(0.022, w * 0.05) }));
  g.add(rbox(Math.min(0.09, w * 0.16), 0.014, 0.004, mat.chrome(), -w / 2 + Math.min(0.1, w * 0.2), deckY - capH - Math.min(0.06, h * 0.07), d / 2 - 0.0015, 0.002));   // emblema
  return g;
}

/** Máquina de porta redonda na frente: lava e seca (gaveta de sabão, filtro no rodapé) ou secadora (`dryer`: grade de ar). */
function frontLoader(it, t, dryer) {
  const { w, d, h } = it;
  const base = it.color || (/inox|prata|titan/.test(t) ? '#b9bcc0' : '#f2f1ed');
  const body = enamel(base, t), fascia = mat.plastic(it.color2 || shade(base, 0.95), 0.4), dark = mat.plastic('#1b1d21', 0.3), chrome = mat.chrome();
  const g = grp(), back = -d / 2;
  const foot = Math.min(0.02, h * 0.025), bulge = Math.min(0.036, d * 0.06), zf = d / 2 - bulge, bd = zf - back, zc = (zf + back) / 2;   // a porta salta da face
  const cr = Math.min(0.01, w * 0.03), topT = Math.min(0.016, h * 0.02);
  g.add(rbox(w, h - foot - topT, bd, body, 0, foot, zc, cr));
  g.add(rbox(w, topT, bd, mat.plastic(shade(base, 0.97), 0.45), 0, h - topT, zc, topT * 0.35));                    // tampo
  // faixa de comandos
  const fh = Math.min(0.13, h * 0.15), fy = h - topT - fh, ft = Math.min(0.012, bulge * 0.35), zp = zf + ft;
  g.add(rbox(w - 2 * cr, fh - 0.006, ft * 2, fascia, 0, fy + 0.003, zf, 0.004));
  const kr = Math.min(0.034, fh * 0.3, w * 0.07), kl = Math.min(0.022, bulge * 0.6), kx = dryer ? w * 0.27 : w * 0.07;
  g.add(rod(kr * 1.16, kl * 0.25, chrome, kx, fy + fh / 2, zp + kl * 0.125, 'z', { seg: 22 }));
  g.add(rod(kr, kl, mat.metal(INOX, 0.3), kx, fy + fh / 2, zp + kl / 2, 'z', { rTop: kr * 0.86, seg: 22 }));       // seletor
  g.add(box(w * (dryer ? 0.3 : 0.2), fh * 0.38, 0.004, mat.plastic('#0e1014', 0.15), dryer ? -w * 0.12 : w * 0.3, fy + fh * 0.31, zp));   // visor
  if (dryer) {
    for (let i = 0; i < 3; i++) g.add(rod(Math.min(0.01, fh * 0.09), 0.006, mat.plastic(i ? '#d9d7d1' : '#e3a23c', 0.4), -w * (0.4 - i * 0.065), fy + fh * 0.5, zp + 0.002, 'z', { seg: 12 }));
  } else {
    g.add(rbox(w * 0.27, fh * 0.62, 0.006, mat.plastic(base, 0.35), -w * 0.3, fy + fh * 0.19, zp, 0.004));   // gaveta do sabão
    g.add(box(w * 0.14, Math.min(0.007, fh * 0.07), 0.004, dark, -w * 0.3, fy + fh * 0.27, zp + 0.002));
  }
  // porta: aro, vidro abaulado e o tambor aparecendo por trás
  const avail = fy - foot, dr = Math.max(0.01, Math.min(w * 0.37, avail * 0.42)), dy = foot + avail * 0.55;
  const hoop = dryer ? mat.plastic(shade(base, 0.99), 0.35) : mat.metal(INOX, 0.26);
  g.add(rod(dr, bulge * 0.62, hoop, 0, dy, zf + bulge * 0.31, 'z', { rTop: dr * 0.9, seg: 36 }));
  g.add(rod(dr * 0.7, 0.002, mat.plastic('#0d0f12', 0.3), 0, dy, zf + bulge * 0.62 + 0.001, 'z', { seg: 32 }));
  g.add(torus(dr * 0.48, dr * 0.045, mat.metal(INOX, 0.3), 0, dy, zf + bulge * 0.64, { upright: true, seg: 32 }));  // boca do tambor
  g.add(ball(dr * 0.7, mat.glass(dryer ? '#14171b' : '#222830', dryer ? 0.72 : 0.58), 0, dy, zf + bulge * 0.6, { sz: (bulge * 0.38) / (dr * 0.7), seg: 28 }));
  g.add(torus(dr * 0.71, Math.min(0.007, dr * 0.04), chrome, 0, dy, zf + bulge * 0.64, { upright: true, seg: 36 }));
  g.add(rbox(Math.min(0.022, dr * 0.12), dr * 0.5, bulge * 0.3, dryer ? chrome : dark, dr * 0.84, dy - dr * 0.25, zf + bulge * 0.75, 0.004));   // pega
  // rodapé: friso + filtro (lavadora) ou grade de ar (secadora)
  const ky = foot + Math.min(0.13, avail * 0.17);
  g.add(box(w - 2 * cr, 0.003, 0.003, mat.paint(shade(base, 0.72), 0.5), 0, ky, zf));
  if (dryer) for (let i = 0; i < 4; i++) g.add(box(w * 0.36, Math.min(0.006, ky * 0.06), 0.004, dark, 0, foot + (ky - foot) * (0.2 + i * 0.18), zf));
  else g.add(rod(Math.min(0.03, w * 0.06, (ky - foot) * 0.36), 0.005, fascia, w * 0.33, foot + (ky - foot) * 0.5, zf + 0.0015, 'z', { seg: 20 }));
  g.add(at(legs(w, bd, foot, mat.rubber(), { inset: Math.min(0.03, w * 0.06), r: Math.min(0.022, w * 0.05) }), 0, 0, zc));
  return g;
}

/** Quadro de luz (cai no tipo "aquecedor"): caixa na parede com porta fumê e as fileiras de disjuntores. */
function breakerPanel(it) {
  const { w, d, h } = it;
  const g = grp(), dp = Math.min(d, 0.1), zf = -d / 2 + dp, cr = Math.min(0.02, w * 0.06, h * 0.06);
  g.add(rbox(w, h, dp * 0.86, mat.plastic(it.color || '#eceae4', 0.5), 0, 0, -d / 2 + dp * 0.43, cr));
  const rows = Math.max(1, Math.round(h / 0.24)), rh = (h * 0.8) / rows;
  for (let i = 0; i < rows; i++) {
    const y = h * 0.1 + rh * i + rh * 0.2;
    g.add(box(w * 0.72, rh * 0.5, dp * 0.1, mat.plastic('#dedcd6', 0.5), 0, y, zf - dp * 0.12));                   // disjuntores
    g.add(box(w * 0.66, rh * 0.14, dp * 0.06, mat.plastic('#232528', 0.5), 0, y + rh * 0.18, zf - dp * 0.07));     // alavancas
    g.add(box(w * 0.05, rh * 0.14, dp * 0.07, mat.plastic('#3f9b5a', 0.5), -w * 0.3, y + rh * 0.18, zf - dp * 0.07));
  }
  g.add(rbox(w * 0.84, h * 0.84, dp * 0.06, mat.glass('#6d757c', 0.45), 0, h * 0.08, zf - dp * 0.03, 0.006));      // porta
  g.add(box(Math.min(0.012, w * 0.04), Math.min(0.05, h * 0.12), dp * 0.05, mat.plastic('#2b2d31', 0.5), w * 0.38, h * 0.5 - Math.min(0.025, h * 0.06), zf - dp * 0.02));
  return g;
}

/** Boiler (reservatório de água quente; também cai no tipo "aquecedor"): cilindro em pé com os canos embaixo. */
function boiler(it) {
  const { w, d, h } = it;
  const g = grp(), R = 1, pipe = Math.min(0.1, h * 0.14), body = h - pipe, shell = grp();
  shell.add(lathe([[0, 0], [R * 0.6, body * 0.02], [R * 0.94, body * 0.08], [R, body * 0.14], [R, body * 0.86], [R * 0.94, body * 0.92], [R * 0.6, body * 0.98], [0, body]], mat.paint(it.color || '#f1f0ec', 0.3), 0, 0, 0, 32));
  for (const k of [0.3, 0.7]) shell.add(lathe([[R * 1.0, 0], [R * 1.012, 0.006], [R * 1.012, body * 0.03], [R, body * 0.034]], mat.metal(INOX, 0.35), 0, body * k, 0, 32));
  shell.scale.set(w / 2 * 0.98, 1, d / 2 * 0.98);
  shell.position.y = pipe;
  g.add(shell);
  const pr = Math.min(0.012, w * 0.03);
  for (const [s, c] of [[-1, '#c9482f'], [1, '#2f6f8f']]) {
    g.add(cyl(pr, pipe + body * 0.03, mat.metal('#b9774a', 0.35), s * w * 0.2, 0, 0, { seg: 10 }));
    g.add(cyl(pr * 1.5, Math.min(0.012, pipe * 0.2), mat.plastic(c, 0.4), s * w * 0.2, pipe * 0.45, 0, { seg: 12 }));
  }
  g.add(rbox(w * 0.3, Math.min(0.1, body * 0.14), d * 0.06, mat.plastic('#d9d7d1', 0.45), 0, pipe + body * 0.2, d / 2 * 0.98 - d * 0.03, 0.006));   // termostato
  return g;
}

/** Aspirador vertical: bocal no chão, motor, copo de pó transparente com o ciclone colorido e cabo com alça. */
function uprightVac(it) {
  const { w, d, h, rnd } = it;
  const accent = mat.plastic(it.color || pick(rnd, ['#c8492f', '#2f6f8f', '#6a5aa8', '#d9a425']), 0.35);
  const dark = mat.plastic(it.color2 || GRAFITE, 0.5), alu = mat.metal(INOX, 0.3), rubber = mat.rubber();
  const g = grp(), back = -d / 2;
  const headD = d * 0.56, headH = Math.min(0.075, h * 0.08), hz = d / 2 - headD / 2, lift = Math.min(0.012, headH * 0.2);
  g.add(rbox(w, headH, headD, dark, 0, lift, hz, Math.min(0.03, headH * 0.4)));                                    // bocal
  g.add(box(w * 0.86, lift + 0.004, headD * 0.3, rubber, 0, 0, hz + headD * 0.15));                                // escova
  g.add(rbox(w * 0.92, headH * 0.38, Math.min(0.014, headD * 0.1), accent, 0, lift + headH * 0.3, d / 2 - Math.min(0.007, headD * 0.05), 0.004));   // para-choque
  const wr = Math.min(0.05, h * 0.05, d * 0.15), ww = Math.min(0.028, w * 0.1);
  for (const s of [-1, 1]) {
    g.add(rod(wr, ww, rubber, s * (w / 2 - ww / 2 - 0.003), wr, back + wr, 'x', { seg: 20 }));                     // rodas de trás
    g.add(rod(wr * 0.55, ww + 0.004, mat.plastic('#8f9499', 0.4), s * (w / 2 - ww / 2 - 0.003), wr, back + wr, 'x', { seg: 16 }));
  }
  const bz = back + d * 0.3, bw = Math.min(w * 0.62, 0.2), mh = h * 0.2, my = wr * 0.5;
  g.add(rbox(bw, mh, d * 0.4, dark, 0, my, bz, Math.min(0.045, bw * 0.22)));                                       // motor
  g.add(rbox(bw * 0.55, headH * 0.9, d * 0.3, dark, 0, lift + headH * 0.2, bz + d * 0.2, Math.min(0.02, headH * 0.3)));   // pescoço até o bocal
  const rb = Math.min(bw * 0.42, d * 0.19), by = my + mh, bh = h * 0.26, cz = bz + rb * 0.1;
  g.add(cyl(rb * 1.05, h * 0.02, dark, 0, by, cz, { seg: 24 }));
  g.add(cyl(rb * 0.5, bh * 0.9, accent, 0, by + h * 0.02, cz, { rTop: rb * 0.3, seg: 18 }));                       // ciclone
  g.add(cyl(rb, bh, mat.glass('#b8c4cc', 0.34), 0, by + h * 0.02, cz, { seg: 24 }));                               // copo de pó
  g.add(cyl(rb * 1.06, h * 0.035, accent, 0, by + h * 0.02 + bh, cz, { rTop: rb * 0.9, seg: 24 }));
  const top = by + h * 0.055 + bh, sz = bz - rb * 0.75, sd = Math.min(0.05, d * 0.14);
  g.add(rbox(bw * 0.34, top - by, sd, dark, 0, by, sz, Math.min(0.015, sd * 0.3)));                                // espinha atrás do copo
  // cabo e alça em argola
  const tr = Math.min(0.016, w * 0.05), R = Math.min(0.055, h * 0.055, d * 0.18), pr = Math.min(0.013, R * 0.25), lz = sz + R * 0.6;
  const wandTop = h - R - pr - R * 0.8;
  g.add(cyl(tr, Math.max(0.01, wandTop - top + 0.012), alu, 0, top - 0.004, sz, { seg: 14 }));
  const loop = torus(R, pr, dark, 0, h - R - pr, lz, { upright: true, seg: 24 });
  loop.rotation.y = Math.PI / 2;
  g.add(loop);
  // mangueira: sai do motor, faz a volta de lado e entra no cabo
  const hr = Math.min(0.014, w * 0.045), hxm = Math.min(bw * 0.62, w / 2 - hr * 1.3);
  g.add(tube([[bw * 0.3, my + mh * 0.75, sz], [hxm, by + bh * 0.3, sz], [hxm * 0.92, top + (wandTop - top) * 0.3, sz], [tr * 0.8, wandTop - (wandTop - top) * 0.22, sz]], hr, mat.plastic('#9a9ea4', 0.55), { tension: 0.5 }));
  g.add(cyl(tr * 1.5, Math.min(0.03, h * 0.03), dark, 0, wandTop - (wandTop - top) * 0.22 - Math.min(0.015, h * 0.015), sz, { seg: 14 }));   // luva onde ela entra
  return g;
}

/** Robô aspirador: um disco baixo. Se a caixa pedida é alta, vem junto a base de recarga, encostada atrás. */
function robotVac(it) {
  const { w, d, h } = it;
  const dock = h > 0.22, R = Math.min(w, dock ? d * 0.8 : d) / 2, rh = Math.min(R * 0.56, dock ? 0.1 : h / 1.3), zc = d / 2 - R;
  const body = mat.plastic(it.color || GRAFITE, 0.35), top = mat.plastic(it.color2 || '#17181b', 0.18), g = grp();
  g.add(lathe([[R * 0.9, 0.006], [R, rh * 0.25], [R, rh * 0.8], [R * 0.96, rh * 0.97], [R * 0.9, rh], [0, rh]], body, 0, 0, zc, 36));
  g.add(cyl(R * 0.86, 0.003, top, 0, rh, zc, { seg: 36 }));
  g.add(cyl(R * 0.3, rh * 0.28, body, 0, rh + 0.002, zc - R * 0.35, { seg: 24 }));                                 // torre do sensor
  g.add(cyl(R * 0.09, 0.003, mat.glow('#9fe0ff', 0.5), 0, rh + 0.003, zc + R * 0.45, { seg: 14 }));                // botão aceso
  for (const s of [-1, 1]) g.add(rod(Math.min(0.03, rh * 0.4), R * 0.14, mat.rubber(), s * R * 0.62, Math.min(0.03, rh * 0.4), zc, 'x', { seg: 14 }));
  if (dock) {
    const dw = Math.min(w, R * 1.5), dh = Math.min(h, 0.42), dd = Math.min(0.13, d * 0.36), white = mat.plastic('#ecebe6', 0.4);
    g.add(rbox(dw, dh, dd, white, 0, 0, -d / 2 + dd / 2, Math.min(0.025, dd * 0.2)));
    g.add(box(dw * 0.6, dh * 0.5, 0.004, mat.plastic('#17181b', 0.2), 0, dh * 0.4, -d / 2 + dd));
    g.add(rbox(dw, 0.01, Math.max(0.02, R), mat.plastic('#3a3c40', 0.5), 0, 0, -d / 2 + dd + R / 2, 0.004));        // rampa
  }
  return g;
}

/** Vassoura, rodo, esfregão e balde (o catálogo guarda tudo no tipo "aspirador"): cabo encostado na parede, balde na frente. */
function cleaningKit(it, t) {
  const { w, d, h, rnd } = it;
  const g = grp(), back = -d / 2, accent = it.color || pick(rnd, ['#2f6f8f', '#c8492f', '#5f8f5b', '#d9a425']);
  const hasBucket = /balde/.test(t), tool = /rodo/.test(t) ? 'rodo' : /esfreg|mop/.test(t) || (hasBucket && !/vassoura/.test(t)) ? 'mop' : 'vassoura';
  const sr = Math.min(0.012, w * 0.04), hw = w * 0.9, br = Math.min(w / 2, d * 0.3, 0.16), bh = Math.min(br * 1.7, h * 0.3);   // br, bh = o balde
  const inBucket = hasBucket && tool === 'mop', z1 = inBucket ? d / 2 - br : hasBucket ? back + d * 0.3 : Math.min(d * 0.18, d / 2 - 0.03);
  const stickM = mat.wood(it.color2 || '#c9a473', 0.5);
  let y1 = 0;
  if (tool === 'vassoura') {
    y1 = Math.min(0.15, h * 0.16);
    g.add(rbox(hw, y1 * 0.82, Math.min(0.05, d * 0.14), mat.fabric('#c7a45c'), 0, 0, z1, 0.008));                  // cerdas
    g.add(rbox(hw, y1 * 0.24, Math.min(0.06, d * 0.17), mat.plastic(accent, 0.45), 0, y1 * 0.78, z1, 0.008));
  } else if (tool === 'rodo') {
    y1 = Math.min(0.06, h * 0.06);
    g.add(box(hw, y1 * 0.6, Math.min(0.008, d * 0.03), mat.rubber(), 0, 0, z1));                                   // lâmina de borracha
    g.add(rbox(hw, y1 * 0.5, Math.min(0.035, d * 0.1), mat.plastic(accent, 0.45), 0, y1 * 0.5, z1, 0.006));
  } else {
    const mr = inBucket ? br * 0.62 : Math.min(hw / 2, d * 0.2, 0.1), base = inBucket ? bh * 0.55 : 0;              // no balde, só a ponta das franjas aparece
    y1 = base + Math.min(0.2, h * 0.2);
    g.add(lump(mr, mat.fabric('#e9e4da'), 0, base + (y1 - base) * 0.45, z1, rnd, { sy: ((y1 - base) * 0.4) / mr, amp: 0.05 }));   // franjas do esfregão
    g.add(cyl(sr * 2, (y1 - base) * 0.2, mat.plastic(accent, 0.45), 0, base + (y1 - base) * 0.8, z1, { seg: 14 }));
  }
  g.add(strut([0, y1 * 0.9, z1], [0, h - sr, back + sr], sr, stickM));                                             // cabo, encostado atrás
  g.add(ball(sr * 1.3, mat.plastic(accent, 0.45), 0, h - sr * 1.3, back + sr * 1.3, { seg: 10 }));
  if (hasBucket) g.add(at(bucket(br, bh, accent), 0, 0, d / 2 - br));
  return g;
}

// ---------------------------------------------------------------------------------------------- os construtores
export const BUILDERS = {
  vaso_sanitario(it) {
    const { w, d, h } = it;
    const white = it.color || LOUCA;
    const cer = mat.ceramic(white), seatM = mat.plastic(it.color2 || shade(white, 1.02), 0.3), chrome = mat.chrome();
    const g = grp(), back = -d / 2;
    const tankD = Math.min(d * 0.29, 0.24), rimY = h * 0.53;        // rimY = topo da louça da bacia

    // caixa acoplada: corpo mais estreito embaixo, tampa e botão de descarga (duplo)
    const btn = Math.min(0.006, h * 0.01), lidT = Math.min(0.034, h * 0.045), tankTop = h - btn - lidT, zT = back + tankD / 2;
    const ta = w / 2 - Math.min(0.008, w * 0.02), tb = tankD / 2 - Math.min(0.006, tankD * 0.04), tr = Math.min(0.035, tb * 0.6, ta * 0.4);
    g.add(loft([ring(ta * 0.88, tb * 0.82, rimY - 0.004, { r: tr, z: zT }), ring(ta * 0.92, tb * 0.9, rimY + (tankTop - rimY) * 0.12, { r: tr, z: zT }),
      ring(ta, tb, tankTop, { r: tr, z: zT })], cer));
    g.add(plate(ring(w / 2, tankD / 2, tankTop, { r: tr + 0.006, z: zT }), lidT, cer, { bottom: true }));
    const br = Math.min(0.026, w * 0.075, tankD * 0.22);
    g.add(cyl(br, btn * 0.8, chrome, 0, h - btn, zT, { seg: 22 }));
    g.add(box(br * 1.7, btn, Math.min(0.0025, br * 0.12), mat.rubber('#4a4d52'), 0, h - btn, zT));

    // bacia: contorno de ovo (o ponto mais largo fica um pouco para trás), cintura fina e pé recuado
    const A = w * 0.47, zF = d / 2 - Math.min(0.004, d * 0.01), zR = back + tankD * 0.45, B = (zF - zR) / 2;
    const Bf = B * 1.06, Bb = B * 0.94, zw = zF - Bf, lean = B * 0.09;
    const bowl = [];
    for (let i = 0; i <= 12; i++) {
      const t = i / 12, k = 0.57 + 0.43 * sstep(0.28, 1, t) + 0.1 * (1 - sstep(0, 0.16, t)), kb = k + 0.05 * (1 - t);
      bowl.push(ring(A * k, 0, rimY * 0.93 * t, { bf: Bf * kb, bb: Bb * kb, z: zw - lean * (1 - sstep(0.2, 0.9, t)) }));
    }
    bowl.push(ring(A, 0, rimY * 0.985, { bf: Bf, bb: Bb, z: zw }), ring(A * 0.985, 0, rimY, { bf: Bf * 0.99, bb: Bb * 0.99, z: zw }), ring(0, 0, rimY, { z: zw }));
    g.add(loft(bowl, cer, 0, 0, 0, 12));
    // mesa de trás: onde a caixa apoia e o assento articula
    const seatBack = back + tankD + Math.min(0.035, d * 0.055);
    const deckH = Math.min(0.085, rimY * 0.22), deckD = seatBack + Math.min(0.03, d * 0.045) - back - Math.min(0.012, d * 0.02);
    g.add(rbox(w * 0.84, deckH, deckD, cer, 0, rimY - deckH, seatBack + Math.min(0.03, d * 0.045) - deckD / 2, Math.min(0.03, deckH * 0.4)));

    // assento e tampa fechada, em "D"
    const seatT = Math.min(0.02, h * 0.028), gap = Math.min(0.003, seatT * 0.2), sb = Math.max(0.004, zw - seatBack);
    const seat = ring(A + 0.001, 0, rimY, { bf: Bf + 0.002, bb: sb, rb: Math.min(0.04, sb * 0.5), z: zw });
    g.add(plate(seat, seatT, seatM, { seg: 12, bottom: true }));
    g.add(plate(inset(seat, Math.min(0.004, A * 0.03), rimY + seatT + gap), seatT, seatM, { seg: 12, crown: Math.min(0.006, seatT * 0.3) }));
    for (const s of [-1, 1]) g.add(rod(Math.min(0.011, seatT * 0.55), A * 0.28, chrome, s * A * 0.5, rimY + seatT + gap, seatBack + 0.001, 'x', { seg: 14 }));   // dobradiças

    // parafusos do pé, flexível e registro na parede
    for (const s of [-1, 1]) g.add(ball(Math.min(0.012, w * 0.03), cer, s * A * 0.63, rimY * 0.07, zw - lean, { seg: 12 }));
    const hx = -w * 0.3, vx = -w * 0.38, vy = Math.min(0.22, h * 0.28), yd = rimY - deckH;
    g.add(tube([[hx, yd + 0.004, back + tankD * 0.55], [hx - w * 0.03, (yd + vy) / 2 + 0.01, back + tankD * 0.62], [vx, vy + Math.min(0.045, h * 0.06), back + tankD * 0.34], [vx, vy + 0.006, back + Math.min(0.028, tankD * 0.2)]],
      Math.min(0.006, w * 0.018), mat.metal(INOX, 0.4), { tension: 0.5 }));
    g.add(rod(Math.min(0.009, w * 0.025), Math.min(0.036, tankD * 0.25), chrome, vx, vy, back + Math.min(0.018, tankD * 0.125), 'z', { seg: 12 }));
    g.add(rod(Math.min(0.021, w * 0.06), 0.005, chrome, vx, vy, back + 0.0025, 'z', { seg: 18 }));
    return g;
  },

  pia_banheiro(it) {
    const { w, d, h, rnd } = it;
    const t = hint(it);
    if (/coluna|pedestal/.test(t)) return pedestalSink(it);
    const vessel = /apoio|sobrepor/.test(t);                        // cuba de apoio: uma tigela sobre o tampo
    const color = it.color || '#a8825a';
    const body = joinery(color, t), front = it.color2 ? joinery(it.color2, t) : body;
    const cer = mat.ceramic(LOUCA), chrome = mat.chrome();
    const g = grp(), back = -d / 2;
    const footH = Math.min(0.12, h * 0.14), bowlH = vessel ? Math.min(0.13, h * 0.16) : 0, hTop = h - bowlH;       // hTop = face de cima do tampo
    const topT = clamp(h * 0.045, 0.008, 0.042), y1 = hTop - topT, over = Math.min(0.012, w * 0.02);
    g.add(cabinet(w - 2 * over, back + Math.min(0.004, d * 0.01), d / 2 - Math.min(0.026, d * 0.07), footH, y1, body, front, mat.metal(GRAFITE, 0.45)));

    const deck = clamp(d * 0.21, 0.02, 0.12), rimF = clamp(d * 0.085, 0.01, 0.05);
    const bb = Math.max(0.01, (d - deck - rimF) / 2), zb = back + deck + bb;                                        // cuba: meia profundidade e centro
    const ba = Math.max(0.01, Math.min((w - Math.min(0.16, w * 0.24)) / 2, bb * 1.65, 0.3)), br = Math.min(ba, bb) * 0.8;
    const e = Math.min(0.006, topT * 0.25), cr = Math.min(0.012, w * 0.03, d * 0.05);
    const tapZ = back + deck * 0.48, ts = Math.min(clamp(deck / 0.1, 0.5, 1.1), d / 0.3);
    if (vessel) {
      g.add(rbox(w, topT, d, mat.stone('#d9d5cc'), 0, y1, 0, Math.min(0.008, topT * 0.3)));                         // tampo de pedra clara
      const va = Math.min(ba, 0.24), vb = Math.min(bb, 0.19), wall = Math.min(0.012, va * 0.1);
      g.add(loft([ring(0, 0, hTop, { z: zb }), ring(va * 0.5, vb * 0.5, hTop, { z: zb }), ring(va * 0.82, vb * 0.82, hTop + bowlH * 0.35, { z: zb }), ring(va, vb, hTop + bowlH * 0.85, { z: zb }),
        ring(va, vb, h - wall * 0.4, { z: zb }), ring(va - wall * 0.5, vb - wall * 0.5, h, { z: zb }), ring(va - wall, vb - wall, h - wall * 0.4, { z: zb }),
        ring((va - wall) * 0.86, (vb - wall) * 0.86, hTop + bowlH * 0.42, { z: zb }), ring((va - wall) * 0.5, (vb - wall) * 0.5, hTop + bowlH * 0.12, { z: zb }), ring(0, 0, hTop + bowlH * 0.08, { z: zb })], cer, 0, 0, 0, 12));
      g.add(cyl(Math.min(0.02, va * 0.12), 0.004, chrome, 0, hTop + bowlH * 0.08, zb, { seg: 16 }));
      g.add(at(tallTap(chrome, Math.min(clamp((bowlH + 0.16) / 0.3, 0.6, 1.1), d / 0.34)), 0, hTop, tapZ));
    } else {
      // tampo de louça com a cuba esculpida: beiral, borda arredondada e o rebaixo descendo por dentro do gabinete
      const depth = Math.min(0.12, (y1 - footH) * 0.5, bb * 0.9);
      g.add(loft([ring(w / 2 - 0.05, d / 2 - 0.05, y1, { r: cr }), ring(w / 2 - e, d / 2 - e, y1, { r: cr, hard: true }), ring(w / 2, d / 2, y1 + e, { r: cr }),
        ring(w / 2, d / 2, h - e, { r: cr }), ring(w / 2 - e, d / 2 - e, h, { r: cr, hard: true }),
        ring(ba + e, bb + e, h, { r: br + e, z: zb, hard: true }), ring(ba, bb, h - e, { r: br, z: zb }), ring(ba - 0.004, bb - 0.004, h - depth * 0.3, { r: br - 0.004, z: zb }),
        ring(ba * 0.86, bb * 0.84, h - depth * 0.72, { r: br * 0.8, z: zb }), ring(ba * 0.6, bb * 0.56, h - depth * 0.95, { r: br * 0.6, z: zb }),
        ring(ba * 0.2, bb * 0.2, h - depth, { r: br * 0.2, z: zb }), ring(0, 0, h - depth, { z: zb })], cer, 0, 0, 0, 10));
      g.add(cyl(Math.min(0.022, ba * 0.12), 0.004, chrome, 0, h - depth, zb, { seg: 16 }));                         // válvula
      g.add(at(mixerTap(chrome, ts), 0, h, tapZ));
    }
    // em cima do tampo: saboneteira de vidro âmbar e copo com escovas
    if (w >= 0.5 && deck >= 0.06) {
      const sgn = rnd() < 0.5 ? 1 : -1, ax = Math.min(w / 2 - 0.07, Math.max(0.11, ba * 0.78)), az = back + deck * 0.5, k = clamp(deck / 0.1, 0.6, 1);
      g.add(cyl(0.027 * k, 0.1 * k, mat.glass('#8f5e2c', 0.82), sgn * ax, hTop, az, { rTop: 0.024 * k, seg: 16 }));
      g.add(cyl(0.011 * k, 0.022 * k, mat.plastic('#1f2023', 0.4), sgn * ax, hTop + 0.1 * k, az, { seg: 10 }));
      g.add(rod(0.005 * k, 0.034 * k, mat.plastic('#1f2023', 0.4), sgn * ax, hTop + 0.126 * k, az + 0.012 * k, 'z', { seg: 8 }));
      const cx = -sgn * ax, cup = 0.03 * k;
      g.add(lathe([[cup * 0.8, 0], [cup, 0.085 * k], [cup * 0.9, 0.085 * k], [cup * 0.72, 0.008], [0, 0.008]], mat.ceramic(pick(rnd, ['#e8dfd0', '#c9d6d2', '#e3c9c0'])), cx, hTop, az, 16));
      for (const [dx, c] of [[-1, '#4a90a4'], [1, '#d9736a']]) {
        g.add(strut([cx + dx * cup * 0.2, hTop + 0.012, az], [cx + dx * cup * 0.95, hTop + 0.16 * k, az - dx * cup * 0.3], 0.0035 * k, mat.plastic(c, 0.4), 8));
      }
    }
    return g;
  },

  box(it) {
    const { w, d, h } = it;
    const t = hint(it);
    const metal = mat.chrome(), frame = it.color ? mat.metal(it.color, 0.3) : mat.metal(INOX, 0.28);              // metais do chuveiro; perfis de alumínio
    const glass = it.color2 ? mat.glass(it.color2, 0.3) : /fume|escur/.test(t) ? mat.glass('#5d6468', 0.42) : mat.glass();
    const cer = mat.ceramic('#f4f3ef');
    const g = grp(), back = -d / 2, side = openSide(it);            // side = lado do vidro lateral; a parede fica do outro
    // base do chuveiro: mureta em volta e piso rebaixado, caindo para o ralo
    const curbH = Math.min(0.07, h * 0.04), curbW = Math.min(0.07, w * 0.12, d * 0.12), sink = curbH * 0.5, cr = Math.min(0.02, curbW * 0.4), e = Math.min(0.004, curbH * 0.1);
    const ia = w / 2 - curbW, ib = d / 2 - curbW;
    g.add(loft([ring(w / 2 - e, d / 2 - e, 0, { r: cr }), ring(w / 2, d / 2, e, { r: cr }), ring(w / 2, d / 2, curbH - e, { r: cr }),
      ring(w / 2 - e, d / 2 - e, curbH, { r: cr, hard: true }), ring(ia + e, ib + e, curbH, { r: cr * 0.6, hard: true }), ring(ia, ib, curbH - e, { r: cr * 0.6 }),
      ring(ia - e, ib - e, curbH - sink, { r: cr * 0.5, hard: true }), ring(0, 0, curbH - sink - e)], cer, 0, 0, 0, 6));
    const drain = Math.min(0.055, ia * 0.25, ib * 0.25), fy = curbH - sink - e;
    g.add(box(drain * 2, 0.004, drain * 2, mat.metal(INOX, 0.3), 0, fy, 0));                                       // ralo
    g.add(box(drain * 1.5, 0.005, drain * 1.5, mat.basic('#2a2c30', 0.6), 0, fy, 0));

    // frente: folha fixa do lado do canto de vidro e, por dentro, a porta de correr do lado da parede
    const gt = Math.min(0.008, curbW * 0.2), railH = Math.min(0.04, h * 0.022), prof = Math.min(0.03, curbW * 0.5);
    const y0 = curbH, gh = h - curbH - railH, zG = d / 2 - curbW / 2, zR = zG - gt * 1.1;                            // zR = meio do trilho (as duas folhas)
    const xWall = -side * (w / 2 - prof * 0.4), xCorner = side * (w / 2 - curbW / 2);
    const span = Math.abs(xCorner - xWall), mid = (xCorner + xWall) / 2, leaf = span / 2 + Math.min(0.03, span * 0.05);
    g.add(box(leaf, gh, gt, glass, xCorner - side * leaf / 2, y0, zG));
    const zDoor = zG - gt * 2.2, xD0 = xWall + side * prof * 0.3, pe = Math.min(0.012, prof * 0.4);                  // xD0 = borda livre da porta
    g.add(box(leaf, gh - 0.012, gt, glass, xD0 + side * leaf / 2, y0 + 0.006, zDoor));
    for (const k of [pe / 2, leaf - pe / 2]) g.add(box(pe, gh - 0.012, gt + 0.006, frame, xD0 + side * k, y0 + 0.006, zDoor));   // montantes da porta
    g.add(box(pe, gh, gt + 0.006, frame, xCorner - side * (leaf - pe / 2), y0, zG));                               // e o da folha fixa
    g.add(rbox(span + prof * 0.9, railH, prof * 1.5, frame, mid + side * prof * 0.1, h - railH, zR, 0.004));       // trilho de cima (cobre o perfil e a coluna)
    g.add(box(span, Math.min(0.014, curbH * 0.3), prof * 1.3, frame, mid, y0, zR));                                // guia de baixo
    g.add(box(prof * 0.7, gh, prof * 1.3, frame, xWall, y0, zR));                                                  // perfil da parede
    g.add(box(prof * 0.85, gh, prof * 0.85, frame, xCorner, y0, zG));                                              // coluna do canto
    const hl = Math.min(0.3, gh * 0.18), hx = xWall + side * Math.min(0.09, leaf * 0.2), hy = Math.min(1.05, y0 + gh * 0.52), hr = Math.min(0.007, prof * 0.25);
    g.add(cyl(hr, hl, metal, hx, hy - hl / 2, zDoor + gt / 2 + hr * 3.2, { seg: 12 }));                             // puxador da porta
    for (const s of [-1, 1]) g.add(rod(hr * 0.75, gt + hr * 6.4, metal, hx, hy + s * hl * 0.36, zDoor, 'z', { seg: 10 }));
    // lado: folha fixa da parede do fundo até a coluna do canto
    const zB = back + prof * 0.35, zE = zR - prof * 0.75, sLen = Math.max(0.01, zG - prof * 0.42 - zB);
    g.add(box(gt, gh, sLen, glass, xCorner, y0, zB + sLen / 2));
    g.add(rbox(prof * 1.1, railH, zE - back - 0.002, frame, xCorner, h - railH, (zE + back + 0.002) / 2, 0.004));
    g.add(box(prof * 1.1, Math.min(0.014, curbH * 0.3), sLen, frame, xCorner, y0, zB + sLen / 2));
    g.add(box(prof * 1.1, gh, prof * 0.7, frame, xCorner, y0, zB));

    // chuveiro na parede do fundo: canopla, haste, ducha inclinada e registro
    const sr = Math.min(0.1, w * 0.11, d * 0.12), ya = h - Math.max(0.09, sr + 0.02), reach = Math.min(0.32, d * 0.36), ey = ya - 0.006, ez = back + reach;
    g.add(rod(Math.min(0.032, sr * 0.4), 0.008, metal, 0, ya, back + 0.004, 'z', { seg: 18 }));
    g.add(tube([[0, ya, back + 0.004], [0, ya + 0.012, back + reach * 0.5], [0, ey, ez]], Math.min(0.011, sr * 0.13), metal));
    const tilt = -0.28, jy = sr * 0.26;                                                                             // a articulação da ducha fica na ponta da haste
    const head = grp(cyl(sr, sr * 0.16, metal, 0, 0, 0, { rTop: sr * 0.45, seg: 28 }), cyl(sr * 0.9, 0.004, mat.rubber('#55585d'), 0, -0.004, 0, { seg: 28 }), ball(sr * 0.2, metal, 0, jy, 0, { seg: 12 }));
    head.position.set(0, ey - jy * Math.cos(tilt), ez - jy * Math.sin(tilt));
    head.rotation.x = tilt;
    g.add(head);
    const vy = Math.min(1.1, h * 0.58), vr = Math.min(0.038, w * 0.05);
    g.add(rod(vr, 0.008, metal, 0, vy, back + 0.004, 'z', { seg: 20 }));
    g.add(rod(vr * 0.55, vr * 0.9, metal, 0, vy, back + 0.008 + vr * 0.45, 'z', { rTop: vr * 0.48, seg: 16 }));
    g.add(rbox(vr * 0.22, vr, vr * 0.22, metal, 0, vy, back + 0.008 + vr * 0.9, vr * 0.08));
    // prateleira de vidro com os frascos, no canto da parede
    if (w > 0.55 && d > 0.5) {
      const sw = Math.min(0.26, w * 0.28), sd = Math.min(0.11, d * 0.13), sx = -side * (w / 2 - prof * 0.4 - sw / 2 - 0.02), sy = Math.min(1.0, h * 0.52), sz = back + sd / 2 + 0.002;
      g.add(slab(sw, sd, 0.008, mat.glass('#cfe3ea', 0.4), sx, sy, sz, 0.003));
      for (const s of [-1, 1]) g.add(rod(0.005, sd * 0.9, metal, sx + s * sw * 0.38, sy - 0.004, sz, 'z', { seg: 8 }));
      g.add(at(bottle(0.028, 0.19, '#f1eee6', '#3b3d42'), sx - sw * 0.3, sy + 0.008, sz));
      g.add(at(bottle(0.024, 0.15, '#5f9c97'), sx, sy + 0.008, sz + sd * 0.1));
      g.add(at(bottle(0.03, 0.12, '#e0a05a', '#7a4a22'), sx + sw * 0.3, sy + 0.008, sz));
    }
    return g;
  },

  banheira(it) {
    const { w, d, h, rnd } = it;
    const t = hint(it);
    const ofuro = /ofuro/.test(t), water = ofuro || /agua|cheia|hidro/.test(t);
    const shell = ofuro ? mat.wood(it.color || '#b07a4a') : mat.ceramic(it.color || LOUCA), chrome = mat.chrome();
    const g = grp(), A = w / 2, B = d / 2, R = Math.min(A * 0.62, B * 1.35);                                       // pontas em quarto de oval
    const dir = rnd() < 0.5 ? 1 : -1;                                                                               // em que ponta fica a torneira
    const rim = Math.min(0.05, B * 0.14, A * 0.14), ext = ofuro ? 0 : Math.min(0.04, A * 0.06), e = Math.min(0.008, rim * 0.2);   // na ponta da torneira a borda alarga
    const floorY = clamp(h * 0.2, 0.02, 0.12), deep = h - floorY, f = clamp(Math.min(w / 1.6, d / 0.75), 0.2, 1.5), lean = ofuro ? 0 : Math.min(0.07, A * 0.09);
    const O = (k, y) => ring(A * k, B * (1 - (1 - k) * 1.35), y, { r: R * k });
    // por dentro: `s` = quanto já desceu (0 a 1); ia/ib = recuo das paredes; o encosto (ponta sem torneira) é mais deitado
    const I = (ia, ib, s, o = {}) => ring(A - rim - ext - ia * f, B - rim - ib * f, h - deep * s, { r: Math.max(0.02, R - rim - Math.max(ia, ib) * f), x: dir * (lean * s * s - ext), ...o });
    const rings = ofuro
      ? [O(0.94, 0), O(1, h * 0.5), O(1, h - e), ring(A - e, B - e, h, { r: R - e, hard: true })]
      : [O(0.8, 0), O(0.865, h * 0.07), O(0.925, h * 0.25), O(0.968, h * 0.55), O(0.992, h * 0.82), O(1, h - Math.min(0.03, h * 0.1)), O(1, h - e), ring(A - e, B - e, h, { r: R - e, hard: true })];
    rings.push(I(-e / f, -e / f, 0, { hard: true }), I(0, 0, e / deep));
    for (let i = 1; i <= 9; i++) { const a = (i / 9) * Math.PI / 2, s = Math.sin(a), c = 1 - Math.cos(a); rings.push(I(0.22 * c + 0.008 * s, 0.15 * c + 0.006 * s, s)); }   // parede quase reta que arredonda até o fundo
    rings.push(pole(I(0.228, 0.156, 1)));
    g.add(loft(rings, shell, 0, 0, 0, 14));
    const stave = (k) => O(0.94 + 0.06 * Math.min(1, k / 0.5), h * k);                                              // o perfil de fora do ofurô
    if (ofuro) for (const k of [0.2, 0.74]) g.add(loft([inset(stave(k), -0.003), inset(stave(k + 0.05), -0.003)], mat.metal('#8d9196', 0.4), 0, 0, 0, 14));   // cintas
    if (water) { const wr = I(0.008, 0.006, 0.24); g.add(loft([wr, pole(wr)], mat.water('#a8d8e6'), 0, 0, 0, 14)); }
    if (/hidro/.test(t)) {                                                                                          // jatos nas paredes de dentro
      const jr = Math.min(0.02, B * 0.06), jz = B - rim - 0.028 * f + 0.002;
      for (const sx of [-1, 1]) for (const sz of [-1, 1]) g.add(rod(jr, 0.008, chrome, sx * A * 0.28 - dir * ext, h - deep * 0.55, sz * jz, 'z', { seg: 14 }));
    }

    // válvula no fundo, ladrão na parede e, na mesa da ponta, a bica com os dois registros
    const fx = dir * (lean - ext), fa = A - rim - ext - 0.228 * f;
    g.add(cyl(Math.min(0.026, fa * 0.08), 0.004, chrome, fx + dir * fa * 0.55, floorY + 0.001, 0, { seg: 16 }));
    if (!ofuro) {
      const s = clamp(d / 0.75, 0.55, 1.15), tx = dir * (A - (rim + 2 * ext) * 0.5 - e);
      g.add(rod(0.028 * s, 0.006, chrome, dir * (A - rim - 2 * ext - 0.009 * f + lean * 0.06 - 0.001), h - deep * 0.25, 0, 'x', { seg: 16 }));   // ladrão
      g.add(cyl(0.022 * s, 0.01 * s, chrome, tx, h, 0, { seg: 18 }));
      g.add(tube([[tx, h, 0], [tx, h + 0.1 * s, 0], [tx - dir * 0.03 * s, h + 0.14 * s, 0], [tx - dir * 0.1 * s, h + 0.132 * s, 0], [tx - dir * 0.145 * s, h + 0.1 * s, 0]], 0.013 * s, chrome, { tension: 0.5 }));
      for (const sz of [-1, 1]) {
        const hz = sz * Math.min(0.11, B * 0.3);
        g.add(cyl(0.016 * s, 0.034 * s, chrome, tx, h, hz, { rTop: 0.013 * s, seg: 14 }));
        g.add(rod(0.005 * s, 0.056 * s, chrome, tx, h + 0.04 * s, hz, 'x', { seg: 8 }));
        g.add(rod(0.005 * s, 0.056 * s, chrome, tx, h + 0.04 * s, hz, 'z', { seg: 8 }));
      }
      // bandeja de madeira atravessada, com sabonete e toalha dobrada
      const bw = Math.min(0.2, w * 0.13), bx = -dir * A * 0.14, tray = mat.wood('#b08a5e');
      g.add(at(slab(d * 0.98, bw, 0.018, tray, 0, 0, 0, 0.006), bx, h + 0.01, 0, Math.PI / 2));                       // feita ao longo de X e girada: veios ao comprido
      g.add(rbox(bw * 0.7, 0.045 * s, Math.min(0.14, d * 0.2), mat.fabric(it.color2 || pick(rnd, ['#e6dccb', '#b9cfc8', '#d8b9a8'])), bx, h + 0.019, -B * 0.4, 0.012));
      g.add(rbox(bw * 0.36, 0.02, 0.045, mat.plastic('#f1e6d6', 0.35), bx, h + 0.019, B * 0.35, 0.007));
    }
    return g;
  },

  toalheiro(it) {
    const { w, d, h, rnd } = it;
    const chrome = mat.chrome(), g = grp(), back = -d / 2;
    const r = Math.min(0.009, h * 0.09, d * 0.1), pr = Math.min(0.024, h * 0.2, w * 0.06);                          // barra e canoplas
    const th = Math.min(0.012, d * 0.1, pr - r), yb = h - pr, zb = d / 2 - r - th - 0.002;
    g.add(rod(r, w - Math.min(0.004, w * 0.01), chrome, 0, yb, zb, 'x'));
    for (const s of [-1, 1]) {
      const x = s * (w / 2 - pr);
      g.add(rod(pr, Math.min(0.008, d * 0.1), chrome, x, yb, back + Math.min(0.004, d * 0.05), 'z', { seg: 20 }));   // canopla
      g.add(rod(r * 1.1, zb - back, chrome, x, yb, (zb + back) / 2, 'z', { seg: 12 }));                            // braço até a barra
    }
    // toalha dobrada sobre a barra: cai mais na frente do que atrás, com uma barrinha
    const base = it.color || pick(rnd, ['#e8e2d6', '#9fc3b8', '#d9a79a', '#8aa1b8']);
    const tw = Math.max(0.02, Math.min(w * 0.56, w - 4 * pr - 0.02)), tx = (rnd() - 0.5) * Math.max(0, w - 4 * pr - tw);
    g.add(at(draped(tw, yb, yb * 0.72, r, th, mat.fabric(base), mat.fabric(it.color2 || shade(base, 0.78))), tx, yb, zb));
    return g;
  },

  cesto(it) {
    const { w, d, h, rnd } = it;
    const t = hint(it);
    const base = it.color || '#c9a473', lidded = /tampa/.test(t);
    const weave = /plast/.test(t) ? mat.plastic(base, 0.6) : mat.fabric(base), liner = mat.fabric('#f1ede4');
    const g = grp(), top = h * (lidded ? 0.9 : 0.87), m = Math.min(w, d);                                           // top = borda do cesto
    const A = w / 2 - Math.min(0.008, w * 0.03), B = d / 2 - Math.min(0.008, d * 0.03), R = Math.min(A, B) * 0.5, band = Math.min(0.07, top * 0.16), th = Math.min(0.014, m * 0.04);
    const S = (k, y, o) => ring(A * k, B * k, y, { r: R * k, ...o });
    g.add(loft([S(0.8, 0), S(0.83, top * 0.04), S(0.965, top - band * 0.5)], weave, 0, 0, 0, 10));                  // trançado: afina para baixo
    // forro de pano dobrado por cima da borda
    g.add(loft([S(0.955, top - band), S(0.985, top - band * 0.9), S(1, top - th), inset(S(1, top - th * 0.3), th * 0.15), inset(S(1, top), th * 0.5), inset(S(1, top - th * 0.3), th * 0.85),
      inset(S(1, top - th), th), inset(S(0.97, top - Math.min(0.12, top * 0.3)), th), pole(S(1, top - Math.min(0.12, top * 0.3)))], liner, 0, 0, 0, 10));
    for (const s of [-1, 1]) {                                                                                      // alças de couro, em argola
      const hr = Math.min(0.035, top * 0.08), loop = torus(hr, Math.min(0.006, hr * 0.2), mat.leather('#7a5236'), s * (A * 0.93 + 0.002), top - band - hr * 1.2, 0, { upright: true, seg: 20 });
      loop.rotation.y = Math.PI / 2;
      g.add(loop);
    }
    if (lidded) {
      const lid = S(1, top);
      g.add(plate(lid, (h - top) * 0.5, weave, { crown: (h - top) * 0.22, bottom: true }));
      g.add(ball(Math.min(0.022, m * 0.06), mat.wood('#8b6844'), 0, h - Math.min(0.022, m * 0.06) * 0.8, 0, { seg: 14, sy: 0.8 }));
      return g;
    }
    // roupa aparecendo: um monte no meio e uma peça caída para fora
    const heap = h - top, IA = A - th, IB = B - th, colors = ['#f1eee8', it.color2 || '#7fa7b8', '#d98a6e', '#e3c15a', '#8fb39a'], c0 = Math.floor(rnd() * 4);
    for (const [i, [fx, fz, ax, az, tf]] of [[-0.2, -0.1, 0.66, 0.74, 0.72], [0.3, 0.2, 0.56, 0.6, 0.9], [-0.05, 0.38, 0.5, 0.48, 0.82], [0.1, -0.35, 0.52, 0.5, 1]].entries()) {
      const vy = heap * 0.55;                                                                                       // trouxas de cores diferentes, a mais alta na altura pedida
      g.add(lump(1, mat.fabric(colors[i ? 1 + ((c0 + i) % 4) : 0]), IA * fx, top + heap * tf - vy * 1.15, IB * fz, rnd, { sx: IA * ax, sy: vy, sz: IB * az }));
    }
    const pw = Math.min(0.17, w * 0.38), px = (rnd() - 0.5) * (A - pw) * 0.8, hang = Math.min(0.18, top * 0.36);
    g.add(at(draped(pw, hang, hang * 0.3, th * 0.5, th * 0.7, mat.fabric(pick(rnd, ['#e9e4da', '#9fb7c9', '#e3c9a8']))), px, top - th * 0.2, B - th * 0.5));   // e uma caída para fora
    return g;
  },

  maquina_lavar(it) {
    const t = hint(it);
    return /frontal|front load|lava e seca|lava seca/.test(t) ? frontLoader(it, t, false) : topLoader(it, t);
  },

  secadora(it) {
    return frontLoader(it, hint(it), true);
  },

  tanque(it) {
    const { w, d, h, rnd } = it;
    const t = hint(it);
    const concrete = /concreto|cimento/.test(t), withCabinet = !concrete && /gabinete|armario|movel/.test(t);
    const cer = concrete ? mat.basic(it.color || '#a9a8a3', 0.9) : mat.ceramic(withCabinet || !it.color ? LOUCA : it.color), chrome = mat.chrome();
    const g = grp(), A = w / 2, B = d / 2, tankH = Math.min(0.34, h * 0.4), y0 = h - tankH;
    const cr = concrete ? Math.min(0.012, A * 0.1) : Math.min(0.045, A * 0.2, B * 0.2), e = Math.min(0.008, cr * 0.5);
    const rimS = Math.min(0.035, A * 0.12), rimB = Math.max(rimS, Math.min(0.085, d * 0.17)), rimF = Math.min(0.03, d * 0.07);   // a borda de trás é larga: torneira e sabão
    const ia = Math.max(0.01, A - rimS), ib = Math.max(0.01, (d - rimB - rimF) / 2), iz = -B + rimB + ib, ir = Math.min(cr, ia * 0.4, ib * 0.4), depth = Math.min(tankH - 0.04, 0.26);
    // bojo: as costas são retas (parede) e a frente recua para baixo
    const B0 = B * 0.8, k = concrete ? 0.96 : 0.84;
    g.add(loft([ring(0, 0, y0, { z: -(B - B0) }), ring(A * k, B0, y0, { r: cr * 0.8, z: -(B - B0), hard: true }), ring(A * (k + 0.03), B0 + 0.006, y0 + 0.014, { r: cr * 0.8, z: -(B - B0 - 0.006) }),
      ring(A, B, h - Math.min(0.05, tankH * 0.2), { r: cr }), ring(A, B, h - e, { r: cr }), ring(A - e, B - e, h, { r: cr, hard: true }),
      ring(ia + e, ib + e, h, { r: ir + e, z: iz, hard: true }), ring(ia, ib, h - e, { r: ir, z: iz }), ring(ia - 0.008, ib - 0.01, h - depth * 0.5, { r: ir, z: iz - 0.004 }),
      ring(ia - 0.025, ib - 0.03, h - depth * 0.92, { r: ir, z: iz - 0.01 }), ring(Math.max(0.005, ia - 0.06), Math.max(0.005, ib - 0.07), h - depth, { r: ir * 0.6, z: iz - 0.015 }), ring(0, 0, h - depth, { z: iz - 0.015 })], cer, 0, 0, 0, 8));
    g.add(cyl(Math.min(0.024, ia * 0.14), 0.004, chrome, 0, h - depth, iz - ib * 0.45, { seg: 16 }));                // válvula
    // esfregadeira: rampa ondulada que nasce na borda da frente e desce para o fundo
    const alpha = 0.5, L = Math.min(ib * 1.3, depth * 1.9), wb = grp(), ww = 2 * ia - Math.min(0.012, ia * 0.1), nr = Math.max(3, Math.round(L / 0.028));
    wb.add(rbox(ww, 0.014, L, cer, 0, -0.014, -L / 2, 0.004));
    for (let i = 0; i < nr; i++) wb.add(rod(Math.min(0.006, L / nr * 0.3), ww * 0.94, cer, 0, 0.001, -L * (i + 0.7) / (nr + 0.4), 'x', { seg: 10 }));
    wb.position.set(0, h - e - 0.004, iz + ib - 0.004);
    wb.rotation.x = -alpha;
    g.add(wb);
    // torneira e sabão em barra na borda de trás
    const ts = clamp(rimB / 0.085, 0.45, 1) * clamp(w / 0.5, 0.5, 1);
    g.add(at(crossTap(chrome, ts), 0, h, -B + rimB * 0.5));
    if (rimB > 0.05 && w > 0.4) {
      const soap = rbox(0.075, 0.024, 0.045, mat.plastic(pick(rnd, ['#e6d58a', '#9fc7d8', '#f1ead8']), 0.5), 0, h, 0, 0.008);
      soap.position.set((rnd() < 0.5 ? -1 : 1) * A * 0.58, h + 0.012, -B + rimB * 0.52);
      soap.rotation.y = (rnd() - 0.5) * 0.6;
      g.add(soap);
    }
    // o que segura o tanque: coluna de louça (padrão), gabinete com portas ou dois pilares (tanque de concreto)
    if (withCabinet) {
      const color = it.color || '#ebe7de';
      g.add(cabinet(w - Math.min(0.03, w * 0.05), -B + Math.min(0.004, d * 0.01), B * 0.62, Math.min(0.1, h * 0.12), y0 + 0.004, joinery(color, t), joinery(it.color2 || color, t), mat.metal(GRAFITE, 0.45)));
    } else if (concrete) {
      for (const s of [-1, 1]) g.add(box(Math.min(0.1, w * 0.16), y0 + 0.004, d * 0.62, mat.basic(shade(it.color || '#a9a8a3', 0.94), 0.92), s * (A * 0.96 - Math.min(0.05, w * 0.08)), 0, -B * 0.3));
    } else {
      const ca = Math.min(A * 0.4, 0.13), cb = Math.min(B * 0.42, 0.11), cz = -B * 0.28, col = [];
      for (let i = 0; i <= 6; i++) { const u = i / 6, s = 1 - 0.2 * Math.sin(u * Math.PI) + 0.14 * (1 - sstep(0, 0.1, u)); col.push(ring(ca * s, cb * s, (y0 + 0.012) * u, { r: Math.min(ca, cb) * 0.6 * s, z: cz })); }
      g.add(loft(col, cer, 0, 0, 0, 8));
    }
    return g;
  },

  varal(it) {
    const { w, d, h, rnd } = it;
    const frame = it.color ? mat.metal(it.color, 0.4) : mat.paint('#f1f1ee', 0.35), wire = mat.metal(INOX, 0.3), capM = mat.plastic('#8f9499', 0.5);
    const g = grp(), rt = Math.min(0.011, d * 0.03, h * 0.02), rr = Math.max(0.0025, rt * 0.4);                    // tubo da estrutura e vareta
    const cx = w * 0.27, wing = Math.max(0.02, w / 2 - cx - rt - 0.016), tilt = 0.22, rise = wing * Math.sin(tilt);   // miolo + duas abas levantadas
    const yc = h - rise - rt - Math.min(0.012, h * 0.02), zf = d / 2 - rt;
    for (const s of [-1, 1]) {
      g.add(rod(rt, 2 * cx, frame, 0, yc, s * zf, 'x', { seg: 10 }));
      g.add(rod(rt, 2 * zf, frame, s * cx, yc, 0, 'z', { seg: 10 }));
    }
    const nr = Math.max(3, Math.round((2 * zf) / 0.075)), zs = [];
    for (let i = 1; i < nr; i++) { zs.push(-zf + (2 * zf * i) / nr); g.add(rod(rr, 2 * cx, wire, 0, yc, zs[i - 1], 'x', { seg: 8 })); }
    for (const s of [-1, 1]) {                                                                                      // abas: montadas deitadas, o grupo levanta
      const wg = grp(rod(rt * 0.9, 2 * zf * 0.94, frame, s * wing, 0, 0, 'z', { seg: 10 }));
      for (const sz of [-1, 1]) wg.add(rod(rt * 0.9, wing, frame, s * wing / 2, 0, sz * zf * 0.94, 'x', { seg: 10 }));
      for (let i = 1; i < nr; i += 2) wg.add(rod(rr, wing, wire, s * wing / 2, 0, zs[i - 1] * 0.94, 'x', { seg: 8 }));
      wg.position.set(s * cx, yc, 0);
      wg.rotation.z = s * tilt;
      g.add(wg);
    }
    // pernas em X (vistas de frente): dois quadros que se cruzam, cada um com a travessa no chão
    const xt = cx * 0.84, xb = Math.min(w * 0.36, cx * 1.3), yt = yc - rt;
    for (const [s, zl] of [[1, zf], [-1, zf - rt * 2.4]]) {
      for (const sz of [-1, 1]) g.add(strut([-s * xt, yt, sz * zl], [s * xb, rt, sz * zl], rt, frame, 10));
      g.add(rod(rt, 2 * zl, frame, s * xb, rt, 0, 'z', { seg: 10 }));
      for (const sz of [-1, 1]) g.add(rod(rt * 1.3, Math.min(0.03, d * 0.06), capM, s * xb, rt * 1.3, sz * (zl - Math.min(0.015, d * 0.03) + rt), 'z', { seg: 10 }));
    }
    const py = yt - (yt - rt) * (xt / (xt + xb));                                                                   // altura onde os quadros se cruzam
    g.add(rod(rt * 0.6, 2 * zf + rt, wire, 0, py, 0, 'z', { seg: 8 }));
    // roupa estendida: toalha e pano no miolo, meias, e uma toalha na ponta de uma aba
    const cloth = ['#7fa7b8', '#e9e4da', '#d98a6e', '#e3c15a', '#6f8f6a', '#c9c2d6'], th = Math.min(0.01, rr * 3), drop = yc * 0.42;
    const c1 = it.color2 || pick(rnd, cloth), c2 = pick(rnd, cloth), c3 = pick(rnd, cloth);
    const z1 = zs[Math.min(zs.length - 1, 1 + Math.floor(rnd() * 2))], z2 = zs[Math.max(0, zs.length - 2)], z3 = zs[0];
    g.add(at(draped(cx * 0.8, drop, drop * 0.8, rr, th, mat.fabric(c1), mat.fabric(shade(c1, 0.75))), -cx * 0.42, yc, z1));
    g.add(at(draped(cx * 0.46, drop * 0.55, drop * 0.5, rr, th, mat.fabric('#f1eee8'), mat.fabric('#c9482f')), cx * 0.5, yc, z2));
    for (const k of [0, 1]) g.add(at(draped(Math.min(0.075, cx * 0.14), drop * 0.42, drop * 0.3, rr, th, mat.fabric('#5a5f66')), cx * (0.1 + k * 0.24), yc, z3));
    const ws = rnd() < 0.5 ? 1 : -1, wx = ws * (cx + wing * Math.cos(tilt)), wy = yc + rise;
    g.add(at(draped(zf * 1.1, drop * 0.7, drop * 0.5, rt * 0.9, th, mat.fabric(c2 === c1 ? c3 : c2)), wx, wy, (rnd() - 0.5) * zf * 0.4, ws * Math.PI / 2));
    return g;
  },

  tabua_passar(it) {
    const { w, d, h, rnd } = it;
    const cover = mat.fabric(it.color || '#a9bfcb'), metal = mat.metal('#d9dadb', 0.3), white = mat.paint('#f1f1ee', 0.4), rubber = mat.rubber();
    const g = grp();
    const ih = Math.min(0.135, h * 0.15), restT = Math.min(0.006, ih * 0.05), boardT = Math.min(0.03, h * 0.035), trayT = Math.min(0.012, boardT * 0.4);
    const boardY = h - ih - restT - 0.002, yb = boardY - boardT, L = w - Math.min(0.004, w * 0.01);                  // boardY = face de cima da tábua
    // tábua: bico oval para +X, fundo quadrado; montada ao longo de Z e girada
    const outline = ring(d / 2 - Math.min(0.004, d * 0.02), 0, yb, { bf: L * 0.44, bb: L * 0.56, rb: Math.min(0.05, d * 0.14), z: L * 0.06 });
    for (const part of [plate(outline, boardT, cover, { seg: 12, bottom: true }), plate(inset(outline, Math.min(0.012, d * 0.04), yb - trayT), trayT, white, { seg: 12, bottom: true })]) {
      part.rotation.y = Math.PI / 2;
      g.add(part);
    }
    // pés em X: um quadro largo e um tubo central em T, com travessas no chão
    const lr = Math.min(0.011, d * 0.04, h * 0.02), yt = yb - trayT, zt = d * 0.2, zl = d / 2 - lr;
    const t1 = -w * 0.26, b1 = w * 0.32, t2 = w * 0.22, b2 = -w * 0.38;
    for (const sz of [-1, 1]) g.add(strut([t1, yt, sz * zt], [b1, lr, sz * zl], lr, metal, 10));
    g.add(rod(lr, 2 * zt, metal, t1, yt - lr * 0.2, 0, 'z', { seg: 10 }));
    g.add(rod(lr, 2 * zl, metal, b1, lr, 0, 'z', { seg: 10 }));
    g.add(strut([t2, yt, 0], [b2, lr, 0], lr * 1.25, metal, 10));
    g.add(box(Math.min(0.05, w * 0.05), lr * 1.2, Math.min(0.06, d * 0.2), metal, t2, yt - lr * 1.2, 0));
    g.add(rod(lr, d * 0.84, metal, b2, lr, 0, 'z', { seg: 10 }));
    for (const [x, half] of [[b1, zl], [b2, d * 0.42]]) for (const sz of [-1, 1]) g.add(rod(lr * 1.35, Math.min(0.03, d * 0.08), rubber, x, lr * 1.35, sz * (half - Math.min(0.012, d * 0.03) + lr * 0.8), 'z', { seg: 10 }));
    const s = (t2 - t1) / ((b1 - t1) - (b2 - t2));                                                                 // onde os dois pés se cruzam
    g.add(rod(lr * 0.6, 2 * (zt + s * (zl - zt)) + lr, metal, t1 + s * (b1 - t1), yt - s * (yt - lr), 0, 'z', { seg: 8 }));
    // descanso de metal no fundo da tábua e o ferro em cima
    const il = Math.min(0.27, w * 0.225), iw = Math.min(0.12, d * 0.32), ix = -L / 2 + il * 0.72;
    g.add(rbox(il * 1.15, restT, Math.min(d * 0.66, iw * 1.7), mat.metal(INOX, 0.3), ix, boardY, 0, restT * 0.4));
    g.add(at(iron(il, iw, ih, it.color2 || pick(rnd, ['#d4573b', '#2f8f9d', '#6a5aa8'])), ix, boardY + restT, 0, Math.PI / 2 + (rnd() - 0.5) * 0.3));
    return g;
  },

  aquecedor(it) {
    const { w, d, h } = it;
    const t = hint(it);
    if (/quadro|disjuntor/.test(t)) return breakerPanel(it);
    if (/boiler|acumula|reservat/.test(t)) return boiler(it);
    const body = mat.paint(it.color || '#f3f2ee', 0.3), chrome = mat.chrome(), alu = mat.metal(INOX, 0.35), dark = mat.plastic('#2b2d31', 0.5);
    const g = grp(), back = -d / 2;
    const pipeH = Math.min(0.12, h * 0.17), flueH = Math.min(0.1, h * 0.14), y0 = pipeH, y1 = h - flueH, bh = y1 - y0;   // canos embaixo, chaminé em cima
    const knob = Math.min(0.022, d * 0.1), zf = d / 2 - knob, bd = zf - back, zc = (zf + back) / 2, cr = Math.min(0.025, w * 0.07, bd * 0.2);
    g.add(rbox(w, bh, bd, body, 0, y0, zc, cr));
    g.add(rbox(w * 0.84, bh * 0.2, 0.006, mat.plastic('#dcdad4', 0.45), 0, y0 + bh * 0.09, zf, 0.003));             // faixa dos comandos
    g.add(tag(box(w * 0.26, bh * 0.085, 0.004, mat.screen(), 0, y0 + bh * 0.175, zf + 0.003), 'screen'));   // visor da temperatura
    for (const s of [-1, 1]) {
      const kr = Math.min(0.024, w * 0.07, bh * 0.07);
      g.add(rod(kr * 1.18, knob * 0.22, chrome, s * w * 0.28, y0 + bh * 0.19, zf + 0.003 + knob * 0.11, 'z', { seg: 18 }));
      g.add(rod(kr, knob * 0.9, mat.plastic('#3a3c40', 0.45), s * w * 0.28, y0 + bh * 0.19, zf + 0.003 + knob * 0.45, 'z', { rTop: kr * 0.84, seg: 18 }));
    }
    for (let i = 0; i < 5; i++) g.add(box(w * 0.5, Math.min(0.005, bh * 0.012), 0.003, dark, 0, y1 - bh * (0.09 + i * 0.035), zf));   // aletas de ventilação
    g.add(box(w * 0.2, Math.min(0.014, bh * 0.03), 0.003, chrome, 0, y0 + bh * 0.52, zf));                  // emblema
    g.add(box(w * 0.12, bh * 0.035, 0.004, mat.glass('#1d2228', 0.7), 0, y0 + bh * 0.36, zf));              // visor da chama
    // chaminé curta de alumínio
    const fr = Math.min(0.06, w * 0.16, bd * 0.32);
    g.add(cyl(fr * 1.18, flueH * 0.24, alu, 0, y1 - 0.002, zc, { seg: 24 }));
    g.add(cyl(fr, flueH * 0.8, alu, 0, y1 + flueH * 0.2, zc, { seg: 24 }));
    for (const k of [0.45, 0.72]) g.add(torus(fr, Math.min(0.004, fr * 0.08), alu, 0, y1 + flueH * k, zc, { seg: 24 }));
    // canos: água quente, gás (com a alavanca amarela) e água fria, descendo e entrando na parede
    const pr = Math.min(0.011, w * 0.03, pipeH * 0.1), copper = mat.metal('#b9774a', 0.35);
    for (const [fx, m, c] of [[-0.27, chrome, '#c9482f'], [0, copper, null], [0.27, chrome, '#2f6f8f']]) {
      const x = w * fx;
      g.add(tube([[x, y0 + 0.004, zc], [x, pipeH * 0.3, zc], [x, pr + 0.001, zc - pipeH * 0.2], [x, pr + 0.001, back + 0.002]], pr, m));
      g.add(cyl(pr * 1.7, pipeH * 0.14, m, x, y0 - pipeH * 0.14, zc, { seg: 6 }));                                  // porca
      if (c) g.add(cyl(pr * 1.35, pipeH * 0.08, mat.plastic(c, 0.4), x, y0 - pipeH * 0.4, zc, { seg: 12 }));
      else g.add(rbox(pr * 1.1, pr * 0.9, pipeH * 0.42, mat.plastic('#e2b93b', 0.4), x, y0 - pipeH * 0.45, zc + pipeH * 0.16, pr * 0.3));
    }
    return g;
  },

  botijao(it) {
    const { w, d, h, rnd } = it;
    const paint = mat.metal(it.color || '#8f9ca7', 0.5), brass = mat.metal('#b8963e', 0.35);
    const R = (w + d) / 4, H = Math.min(h, Math.max(h * 0.76, R * 2.62));                                           // o P13 é atarracado: não estica com a caixa
    const g = grp(), b = grp(), r = R * 0.985;                       // tudo é montado redondo e achatado no fim, se a caixa pedir
    b.add(lathe([[0, H * 0.045], [r * 0.45, H * 0.05], [r * 0.8, H * 0.085], [r * 0.95, H * 0.13], [r, H * 0.2], [r, H * 0.56], [r * 0.97, H * 0.63], [r * 0.86, H * 0.7],
      [r * 0.66, H * 0.765], [r * 0.4, H * 0.8], [r * 0.14, H * 0.815], [r * 0.12, H * 0.83], [0, H * 0.83]], paint, 0, 0, 0, 36));   // corpo
    b.add(lathe([[r, 0], [R, H * 0.004], [R, H * 0.022], [r, H * 0.026]], paint, 0, H * 0.37, 0, 36));              // cordão de solda
    b.add(lathe([[r * 0.8, 0], [r * 0.82, H * 0.008], [r * 0.82, H * 0.11], [r * 0.78, H * 0.11], [r * 0.78, 0]], paint, 0, 0, 0, 32));   // base
    // alça (colar): cinta embaixo, duas abas com as janelas das mãos na frente e atrás, e o aro de cima
    const cR = r * 0.56, cT = Math.min(0.008, r * 0.045), wall = [[cR - cT, 0], [cR, 0], [cR, 1], [cR - cT, 1], [cR - cT, 0]];
    b.add(lathe(wall.map((p) => [p[0], p[1] * H * 0.05]), paint, 0, H * 0.765, 0, 32));
    for (const phi of [0.57, Math.PI + 0.57]) b.add(arc(wall.map((p) => [p[0], p[1] * H * 0.2]), paint, H * 0.79, phi, 2.0, 14));
    b.add(torus(cR - cT / 2, cT * 0.9, paint, 0, H - cT * 0.9, 0, { seg: 32 }));
    // válvula; em uso (encostado numa parede) leva o regulador e a mangueira, senão o lacre de plástico
    b.add(cyl(r * 0.11, H * 0.05, brass, 0, H * 0.825, 0, { seg: 14 }));
    b.add(cyl(r * 0.15, H * 0.014, brass, 0, H * 0.85, 0, { seg: 6 }));
    if (it.wall) {
      b.add(cyl(r * 0.26, H * 0.045, mat.metal('#9aa3ab', 0.4), 0, H * 0.875, 0, { rTop: r * 0.2, seg: 20 }));     // regulador
      b.add(cyl(r * 0.1, H * 0.022, mat.plastic('#2b2d31', 0.5), 0, H * 0.92, 0, { seg: 12 }));
      b.add(tube([[r * 0.2, H * 0.895, 0], [r * 0.34, H * 0.9, -r * 0.2], [r * 0.2, H * 0.91, -r * 0.5], [r * 0.1, H * 0.9, -r * 0.985]], Math.min(0.008, r * 0.045), mat.plastic('#e09a2f', 0.5), { tension: 0.5 }));   // mangueira até a parede
    } else {
      b.add(cyl(r * 0.16, H * 0.04, mat.plastic(pick(rnd, ['#2f6f8f', '#c8492f', '#e0b23c']), 0.4), 0, H * 0.862, 0, { rTop: r * 0.13, seg: 14 }));   // lacre
    }
    b.scale.set(w / (2 * R), 1, d / (2 * R));
    g.add(b);
    return g;
  },

  prateleiras_aco(it) {
    const { w, d, h, rnd } = it;
    const base = it.color || '#8d949b', steel = mat.metal(base, 0.5), shelfM = mat.metal(shade(base, 1.1), 0.55);
    const g = grp(), pw = Math.min(0.035, w * 0.06, d * 0.12), pt = Math.min(0.004, pw * 0.2);                      // cantoneiras em L
    for (const sx of [-1, 1]) for (const sz of [-1, 1]) {
      g.add(box(pw, h, pt, steel, sx * (w / 2 - pw / 2), 0, sz * (d / 2 - pt / 2)));
      g.add(box(pt, h, pw, steel, sx * (w / 2 - pt / 2), 0, sz * (d / 2 - pw / 2)));
    }
    const n = clamp(Math.round(h / 0.4), 2, 7), st = Math.min(0.03, h * 0.03), yFirst = Math.min(0.09, h * 0.06), ys = [];
    const yLast = h - st - Math.min(0.24, h * 0.13);                // as cantoneiras passam da última prateleira: cabe coisa em cima dela
    for (let i = 0; i < n; i++) {
      ys.push(yFirst + ((yLast - yFirst) * i) / (n - 1));
      g.add(box(w - pt * 2.5, st, d - pt * 2.5, shelfM, 0, ys[i], 0));
    }
    // contraventamento em X no fundo, entre as duas prateleiras de baixo
    const bx = w - 2 * pw, by = ys[Math.min(2, n - 1)] - ys[0] - st, ba = Math.atan2(by, bx);
    for (const s of [-1, 1]) {
      const brace = box(Math.hypot(bx, by), Math.min(0.02, pw * 0.6), 0.003, steel, 0, 0, 0);
      brace.position.set(0, ys[0] + st + by / 2, -d / 2 + pt + 0.002 + (s > 0 ? 0.003 : 0));
      brace.rotation.z = s * ba;
      g.add(brace);
    }
    // o que está guardado, prateleira por prateleira (na de cima, só o que cabe até a altura pedida)
    const depth = d - 2 * pw - 0.02, paints = ['#c9482f', '#2f6f8f', '#e0b23c', '#5f8f5b', '#ece4d2'], cleaners = ['#3f8fb5', '#e8e4da', '#5f9c66', '#e0a03a', '#c95a7a'];
    const perShelf = clamp(Math.round((3 * w) / 0.9), 2, 6);        // umas 3 coisas por prateleira no tamanho padrão; mais nas largas
    let bag = [], all = 0;
    for (let i = 0; i < n && depth > 0.08; i++) {
      const clear = (i < n - 1 ? ys[i + 1] - 0.012 : h - 0.004) - ys[i] - st, y = ys[i] + st, right = w / 2 - pw - 0.015;
      const kinds = [
        () => { const bw = 0.2 + rnd() * 0.12, bh = Math.min(clear, 0.13 + rnd() * 0.13); return [carton(bw, bh, depth * (0.62 + rnd() * 0.24), rnd), bw]; },
        () => { const r = Math.min(0.08, depth * 0.3); return [paintCan(r, Math.min(clear, r * 2.3), pick(rnd, paints)), r * 2]; },
        () => {
          const r = Math.min(0.042, depth * 0.16), hh = Math.min(clear, 0.2 + rnd() * 0.07), row = grp();
          for (let k = 0; k < 3; k++) row.add(at(bottle(r * (0.85 + rnd() * 0.15), hh * (0.8 + rnd() * 0.2), pick(rnd, cleaners), pick(rnd, ['#f1efe9', '#c9482f', '#2b2d31'])), (k - 1) * r * 2.15, 0, (rnd() - 0.5) * depth * 0.2));
          return [row, r * 6.5];
        },
        () => { const bw = 0.3 + rnd() * 0.08; return [toolbox(bw, Math.min(clear, 0.17), Math.min(0.2, depth * 0.6), pick(rnd, ['#c33b2e', '#d9a425', '#2f5f9f'])), bw]; },
        () => { const bw = 0.26 + rnd() * 0.08; return [bin(bw, Math.min(clear, 0.2), depth * 0.8, pick(rnd, ['#7fa7b8', '#d6d2c8', '#9fb98a', '#d9a79a'])), bw]; },
        () => { const r = Math.min(0.12, depth * 0.38); return [bucket(r, Math.min(clear, r * 1.7), pick(rnd, ['#2f6f8f', '#c9482f', '#5a5d62'])), r * 2]; },
      ];
      let x = -w / 2 + pw + 0.015 + rnd() * 0.03, made = 0;
      for (let tries = 0; tries < perShelf + 4 && clear > 0.07 && made < perShelf && all < 26; tries++) {
        if (!bag.length) bag = kinds.map((_, k) => k);                                                             // sorteia sem repetir até esgotar os tipos
        const [obj, width] = kinds[bag.splice(Math.floor(rnd() * bag.length), 1)[0]]();
        if (x + width > right) continue;
        g.add(at(obj, x + width / 2, y, (rnd() - 0.5) * 0.03, (rnd() - 0.5) * 0.16));
        x += width + 0.02 + rnd() * 0.035;
        made += 1;
        all += 1;
      }
    }
    return g;
  },

  caixas(it) {
    const { w, d, h, rnd } = it;
    const t = hint(it);
    const g = grp(), m = Math.min(0.03, 0.04 * Math.min(w, d)), flip = rnd() < 0.5 ? -1 : 1;
    const plasticBins = /organizador|plastic/.test(t), binColors = ['#7fa7b8', '#d6d2c8', '#9fb98a', '#d9a79a', '#e3c15a'];
    const put = (bw, bh, bd, x, y, z, open = false) => {
      const yaw = (rnd() - 0.5) * 0.12;
      const obj = plasticBins ? bin(bw, bh, bd, it.color || pick(rnd, binColors)) : open ? openCarton(bw, bh, bd, rnd, it.color) : carton(bw, bh, bd, rnd, it.color, it.color2);
      g.add(at(obj, flip * x, y, z, yaw));
    };
    // pilha: duas grandes no chão ao fundo, médias por cima, uma pequena no topo e outra solta na frente
    const ax = -w / 2 + m + 0.26 * w, az = -d / 2 + m + 0.4 * d, bx = w / 2 - m - 0.18 * w, bz = -d / 2 + m + 0.31 * d;
    put(0.52 * w, 0.42 * h, 0.8 * d, ax, 0, az);
    put(0.36 * w, 0.34 * h, 0.62 * d, bx, 0, bz);
    put(0.42 * w, 0.33 * h, 0.6 * d, ax + (rnd() - 0.5) * 0.04 * w, 0.42 * h, az - 0.04 * d);
    put(0.26 * w, 0.25 * h, 0.36 * d, ax + (rnd() - 0.5) * 0.08 * w, 0.75 * h, az - 0.04 * d + (rnd() - 0.5) * 0.08 * d);
    put(0.28 * w, 0.24 * h, 0.42 * d, bx - 0.03 * w, 0.34 * h, bz, true);
    put(0.3 * w, 0.2 * h, 0.22 * d, w / 2 - m - 0.16 * w, 0, d / 2 - m - 0.11 * d);
    return g;
  },

  aspirador(it) {
    const t = hint(it);
    if (/robo/.test(t)) return robotVac(it);
    if (/vassoura|rodo|esfreg|mop|balde/.test(t)) return cleaningKit(it, t);
    return uprightVac(it);
  },
};

/** Caixa de papelão aberta: abas levantadas, o fundo escuro e papel de embrulho aparecendo. */
function openCarton(bw, bh, bd, rnd, color = null) {
  const tone = color || pick(rnd, ['#c49a6c', '#b98f5f', '#cda677']), kraft = mat.basic(tone, 0.92), g = grp(rbox(bw, bh, bd, kraft, 0, 0, 0, Math.min(0.004, bh * 0.05)));
  g.add(box(bw - 0.012, 0.004, bd - 0.012, mat.basic(shade(tone, 0.5), 0.95), 0, bh - 0.002, 0));
  g.add(lump(Math.min(bw, bd) * 0.3, mat.fabric('#efeae0'), bw * 0.06, bh, -bd * 0.05, rnd, { sy: 0.32, seg: 14 }));
  const len = Math.min(bw, bd) * 0.42, up = 1.15;
  for (const s of [-1, 1]) {
    const fx = grp(box(len, 0.003, bd - 0.006, kraft, s * len / 2, 0, 0));                                         // abas dos lados…
    fx.position.set(s * bw / 2, bh, 0);
    fx.rotation.z = s * up;
    const fz = grp(box(bw - 0.006, 0.003, len, kraft, 0, 0, s * len / 2));                                         // …e da frente e do fundo
    fz.position.set(0, bh, s * bd / 2);
    fz.rotation.x = -s * up;
    g.add(fx, fz);
  }
  return g;
}

/** Ferro de passar: base de metal em bico (para +Z), corpo de plástico e alça em arco. Origem no centro da base. */
function iron(L, W, H, color) {
  const body = mat.plastic(color, 0.35), g = grp();
  const sole = ring(W / 2, 0, 0, { bf: L * 0.62, bb: L * 0.38, rb: W * 0.22, z: -L * 0.12 }), y1 = H * 0.07;
  g.add(plate(sole, y1, mat.metal('#d9dcdf', 0.2), { bottom: true }));
  const up = (ka, kf, kb, y) => ({ ...sole, a: (W / 2) * ka, bf: L * 0.62 * kf, bb: L * 0.38 * kb, rb: W * 0.22 * ka, y });
  g.add(loft([inset(sole, W * 0.03, y1), up(0.96, 0.97, 0.99, y1 + H * 0.12), up(0.84, 0.8, 0.97, y1 + H * 0.27), up(0.6, 0.55, 0.93, y1 + H * 0.37), up(0.3, 0.38, 0.84, y1 + H * 0.41), pole(sole, y1 + H * 0.42)], body, 0, 0, 0, 8));
  g.add(tube([[0, H * 0.42, L * 0.2], [0, H * 0.68, L * 0.14], [0, H * 0.88, 0], [0, H * 0.9, -L * 0.2], [0, H * 0.78, -L * 0.36], [0, H * 0.42, -L * 0.4]], Math.min(W * 0.15, H * 0.09), body, { tension: 0.5 }));   // alça
  g.add(cyl(W * 0.17, H * 0.06, mat.plastic('#ecebe6', 0.4), 0, H * 0.47, L * 0.03, { seg: 16 }));                // seletor de temperatura
  g.add(strut([0, H * 0.5, -L * 0.4], [0, H * 0.6, -L * 0.49], Math.min(0.007, W * 0.07), mat.rubber(), 8));       // saída do fio
  return g;
}
