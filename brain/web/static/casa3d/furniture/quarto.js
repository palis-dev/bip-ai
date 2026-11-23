/* Casa 3D — móveis de quarto e escritório.
 *
 * O contrato dos construtores está no topo de estar.js: origem no centro da base, frente em +Z, tudo dentro de w × d × h.
 * Três tipos passam da caixa de propósito (o verificador conta com isso): nas camas, h é o topo do colchão arrumado e a
 * cabeceira sobe acima dele; na penteadeira, h é o tampo e o espelho fica em cima; na prateleira, h é a tábua e os livros
 * ficam sobre ela.
 *
 * Além das cores, alguns móveis leem pistas do rótulo, dos detalhes e do material (sem acento, em minúsculas):
 *   cama            "estofada" · "de madeira" · "sem cabeceira"
 *   guarda-roupa    "seis portas" / "4 portas" · "de correr" · "com espelho"
 *   criado-mudo     "com nicho"                      penteadeira   "espelho redondo" · "em arco"
 *   escrivaninha    "à esquerda" (o gaveteiro) · "tampo de vidro"
 *   cadeira         "gamer" · "couro" · "sem braços"   arara         "de madeira"
 */
import { THREE, at, ball, box, cyl, extrude, grp, lathe, legs, lightness, mat, mix, rbox, rng, shade, shadow, slab, tag, torus, tube } from '../kit.js';

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const pick = (rnd, list) => list[Math.min(list.length - 1, Math.floor(rnd() * list.length))];

// a paleta do quarto: brancos quentes, madeiras claras e médias, grafite e latão nas ferragens
const WHITE = '#ebe7de', OAK = '#c9a473', WALNUT = '#8b6844', LINEN = '#f4f1ea', GRAPHITE = '#2b2c2f', BRASS = '#b8935a';
const BOOKS = ['#b5392f', '#27415f', '#e5c04b', '#5f8f5b', '#ece0c8', '#6e2231', '#3c3f44', '#d98a4e', '#7fa7b8'];
const TOYS = ['#d9463e', '#f2c94c', '#3f7fc4', '#5aa469', '#ef8a3c', '#8e6bbf'];
const CLOTHES = ['#e9e4d8', '#2f3e55', '#b5523b', '#d7b24a', '#6f8f6a', '#8a5a6e', '#c9c2b6', '#3a3b3e', '#7fa3c4', '#d98f9a'];
/** Roupa de cama para quando o dono não escolheu a cor: [edredom, manta e almofadas]. */
const BEDDING = [['#8798a8', '#d3a45c'], ['#a3ad97', '#c0785a'], ['#c8b9a6', '#6c7c8c'], ['#b8826f', '#e7dac5'], ['#7f8f9f', '#e3d6c2']];

// ---------------------------------------------------------------------------------------------- pistas e acabamentos
/** Pistas do item (rótulo, detalhes, material) em minúsculas e sem acento: "Guarda-roupa de Três Portas" → "… de tres portas". */
function clues(it) {
  return `${it.label || ''} ${it.details || ''} ${it.material || ''}`.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');
}
const has = (text, ...words) => words.some((word) => text.includes(word));
const NUMBERS = { uma: 1, um: 1, duas: 2, dois: 2, tres: 3, quatro: 4, cinco: 5, seis: 6, sete: 7, oito: 8 };
/** "seis portas", "4 portas" → 6, 4 (ou null se o texto não diz). */
function countOf(text, noun) {
  const m = text.match(new RegExp(`\\b(\\d+|${Object.keys(NUMBERS).join('|')})\\s+${noun}`));
  return m ? NUMBERS[m[1]] || parseInt(m[1], 10) || null : null;
}

/** A cor parece madeira (mel, caramelo, marrom)? Então a peça ganha veios; senão é laca lisa — um armário branco não tem veios. */
function woody(color) {
  const hsl = { h: 0, s: 0, l: 0 };
  new THREE.Color(color).getHSL(hsl, THREE.SRGBColorSpace);
  return hsl.h > 0.02 && hsl.h < 0.14 && hsl.s > 0.16 && hsl.s < 0.68 && hsl.l > 0.1 && hsl.l < 0.76;
}
const finish = (color) => (woody(color) ? mat.wood(color) : mat.paint(color, 0.42));
/** Ferragens: latão nos móveis claros, grafite nos escuros e nas madeiras. */
const hardware = (color) => (lightness(color) > 0.6 ? mat.metal(BRASS, 0.3) : mat.metal(GRAPHITE, 0.4));
/** A sombra que aparece nas frestas entre portas e gavetas: o tom do móvel, bem escurecido (preto puro serrilha de longe). */
const gapMat = (color) => mat.basic(mix(color, '#14110f', 0.62), 0.9);

// ---------------------------------------------------------------------------------------------- formas e peças de apoio
/** Peça rente a uma superfície (visor, tecla, fresta, espelho colado na porta): não precisa projetar sombra. */
const decal = (mesh) => shadow(mesh, false);

/** Cilindro deitado ao longo de X ('x') ou de Z ('z'); aqui (x, y, z) é o CENTRO. */
function rod(axis, r, len, material, x, y, z, o = {}) {
  const m = cyl(r, len, material, 0, 0, 0, { seg: 14, ...o });
  if (axis === 'x') m.rotation.z = Math.PI / 2; else m.rotation.x = Math.PI / 2;
  m.position.set(x, y, z);
  return m;
}

/** Cilindro deitado ao longo de X com seção em elipse (semi-eixos rz × ry); (x, y, z) é o CENTRO. Tampa de baú, frente curva. */
function barrel(rz, ry, len, material, x, y, z, seg = 44) {
  const m = rod('x', rz, len, material, x, y, z, { seg });
  m.scale.x = ry / rz;                                   // deitado, o X local do cilindro é o Y do mundo
  return m;
}

/** Como `rbox`, mas com os veios da madeira na vertical (portas, montantes): a peça nasce deitada e é posta em pé. */
function rboxV(w, h, d, material, x = 0, y = 0, z = 0, r = 0.02) {
  const m = rbox(h, w, d, material, 0, 0, 0, r);
  m.rotation.z = Math.PI / 2;
  m.position.set(x, y + h / 2, z);
  return m;
}

/** Puxador em alça (um tubo em U) que sai `out` de uma frente em z = zf; `vertical` nas portas. */
function barPull(len, out, material, x, y, zf, vertical = false) {
  const r = Math.min(0.005, out * 0.28), top = out - r, c = Math.min(len * 0.18, top);
  const path = [[-len / 2, -r], [-len / 2, top * 0.5], [-len / 2 + c, top], [len / 2 - c, top], [len / 2, top * 0.5], [len / 2, -r]];
  return tube(path.map(([a, b]) => (vertical ? [x, y + a, zf + b] : [x + a, y, zf + b])), r, material, { seg: 24 });
}

/** Puxador de botão, virado para +Z, encostado numa frente em z = zf. */
function knob(r, out, material, x, y, zf) {
  const k = lathe([[r * 0.42, 0], [r * 0.42, out * 0.35], [r, out * 0.6], [r, out * 0.85], [r * 0.7, out], [0, out]], material, x, y, zf, 16);
  k.rotation.x = Math.PI / 2;                            // o eixo do torneado passa a apontar para a frente
  return k;
}

/** Reparte a altura entre y0 e y1 em frentes de gaveta (uma por peso, de baixo para cima), já com as frestas: [{ y, h }, …]. */
function fronts(y0, y1, weights) {
  const gap = 0.004, usable = y1 - y0 - 0.005 - gap * (weights.length - 1), total = weights.reduce((sum, k) => sum + k, 0);
  let y = y0 + 0.003;
  return weights.map((k) => {
    const front = { y, h: (usable * k) / total };
    y += front.h + gap;
    return front;
  });
}

/** Contorno de uma estrela de cinco pontas de raio r, no plano X‑Y (para `extrude`). */
function starPoints(r) {
  return Array.from({ length: 10 }, (_, k) => {
    const rr = k % 2 ? r * 0.46 : r, a = Math.PI / 2 + (k * Math.PI) / 5;
    return [rr * Math.cos(a), rr * Math.sin(a)];
  });
}

/** Quatro pés palito — mais finos embaixo e levemente abertos para fora — sob um corpo w × d. */
function stickLegs(w, d, h, material, o = {}) {
  const r = o.r ?? 0.018, inset = o.inset ?? 0.03, g = grp();
  const a = h > 0.07 ? Math.min(o.splay ?? 0.12, Math.atan2(Math.min(w, d) * 0.2, h)) : 0;   // abertura (menor nos móveis estreitos e altos)
  const run = h * Math.tan(a);                           // quanto o pé "anda" para fora até chegar ao chão
  for (const sx of [-1, 1]) for (const sz of [-1, 1]) {
    const leg = cyl(r * 0.6, h / (Math.cos(a) * Math.cos(a)), material, 0, 0, 0, { rTop: r, seg: 12 });
    leg.position.set(sx * (w / 2 - inset - r - run / 2), h / 2, sz * (d / 2 - inset - r - run / 2));
    leg.rotation.set(-sz * a, 0, sx * a);
    g.add(leg);
  }
  return g;
}

/** Ursinho sentado, de frente para +Z; `s` é a altura total e a origem fica na base. */
function teddy(s, color = '#b98a5e') {
  const fur = mat.fabric(color), pale = mat.fabric(mix(color, '#fff4e0', 0.55)), dark = mat.plastic('#2a1f1a', 0.4), o = { seg: 14 };
  const g = grp(
    ball(s * 0.27, fur, 0, s * 0.28, 0, { ...o, sy: 1.04, sz: 0.9 }),                          // corpo
    ball(s * 0.14, pale, 0, s * 0.3, s * 0.185, { ...o, sz: 0.55 }),                             // barriga
    ball(s * 0.22, fur, 0, s * 0.72, 0, o),                                                    // cabeça
    ball(s * 0.1, pale, 0, s * 0.68, s * 0.17, { ...o, sz: 0.8 }),                             // focinho
    ball(s * 0.03, dark, 0, s * 0.71, s * 0.25, o),                                            // nariz
  );
  for (const sx of [-1, 1]) {
    g.add(ball(s * 0.08, fur, sx * s * 0.17, s * 0.9, 0, { ...o, sz: 0.6 }));                  // orelhas
    g.add(ball(s * 0.085, fur, sx * s * 0.28, s * 0.4, s * 0.06, { ...o, sy: 1.6 }));          // braços
    g.add(ball(s * 0.1, fur, sx * s * 0.17, s * 0.1, s * 0.24, { ...o, sz: 1.5 }));            // pernas esticadas
    g.add(ball(s * 0.024, dark, sx * s * 0.085, s * 0.77, s * 0.195, o));                      // olhos
  }
  return g;
}

/** Carrinho de brinquedo apontando para +X; `s` é o comprimento. */
function toyCar(s, color) {
  const g = grp(
    rbox(s, s * 0.22, s * 0.46, mat.plastic(color, 0.35), 0, s * 0.1, 0, s * 0.06),                                   // carroceria
    rbox(s * 0.5, s * 0.2, s * 0.4, mat.plastic(mix(color, '#ffffff', 0.78), 0.3), -s * 0.05, s * 0.3, 0, s * 0.07),  // cabine
  );
  for (const sx of [-1, 1]) for (const sz of [-1, 1]) g.add(rod('z', s * 0.11, s * 0.1, mat.rubber(), sx * s * 0.3, s * 0.11, sz * s * 0.23, { seg: 12 }));
  return g;
}

/** Teclas num retângulo kw × kd centrado em (x, z), apoiadas em y: fileiras em tiras, cortadas por sulcos na cor do corpo;
 *  a fileira da frente é a da barra de espaço. */
function keyRows(g, kw, kd, rows, keys, body, x, y, z, th) {
  const rd = kd / rows, cols = clamp(Math.round(kw / 0.028), 5, 14), upper = rd * (rows - 1);
  for (let i = 0; i < rows; i++) {
    const zr = z - kd / 2 + rd * (i + 0.5);
    if (i < rows - 1) g.add(decal(box(kw, th, rd - 0.0025, keys, x, y, zr)));
    else for (const [fx, fw] of [[-0.36, 0.26], [0, 0.42], [0.36, 0.26]]) g.add(decal(box(kw * fw, th, rd - 0.0025, keys, x + kw * fx, y, zr)));
  }
  for (let j = 1; j < cols; j++) g.add(decal(box(0.0022, th + 0.0006, upper, body, x - kw / 2 + (kw * j) / cols, y, z - kd / 2 + upper / 2)));
}

// ---------------------------------------------------------------------------------------------- camas
/** Cama arrumada: base com pés, colchão, lençol dobrado sobre o edredom, manta nos pés, travesseiros e a cabeceira (−Z). */
function bed(it, pillows, headDefault) {
  const { w, d, h, rnd } = it;
  const text = clues(it);
  const padded = has(text, 'estofad', 'capitone', 'tecido'), bare = has(text, 'sem cabeceira');
  const head = it.color || (has(text, 'madeira') && !padded ? WALNUT : headDefault);
  const wooden = !padded && (woody(head) || has(text, 'madeira'));   // madeira pela cor ou porque o rótulo diz
  const [duvetDefault, accentDefault] = pick(rnd, BEDDING);
  const duvetColor = it.color2 || duvetDefault, accentColor = it.color2 ? shade(it.color2, 0.62) : accentDefault;
  const frame = wooden ? finish(head) : mat.fabric(head);
  const sheet = mat.fabric(LINEN), accent = mat.fabric(accentColor);
  const g = grp();

  const hb = bare ? 0 : Math.min(d * 0.2, clamp(d * 0.04, 0.045, 0.09));   // espessura da cabeceira
  const top = h + clamp(h * 0.95, 0.3, 0.58);                    // topo da cabeceira
  const foot = Math.min(h * 0.3, clamp(h * 0.2, 0.04, 0.14));
  const baseTop = h * 0.5;                                       // onde o colchão apoia
  const mTop = h - Math.min(0.035, h * 0.07);                    // topo do colchão (o edredom fica por cima)
  const len = d - hb, z0 = -d / 2 + hb;                          // comprimento útil; z0 = onde o colchão encosta na cabeceira

  const bw = w - 0.03, bl = len - 0.012;
  g.add(rbox(bw, baseTop - foot, bl, frame, 0, foot, z0 + bl / 2, 0.025));                                         // base
  g.add(at(wooden ? legs(bw, bl, foot, frame, { square: true, r: clamp(w * 0.02, 0.02, 0.035), inset: 0.005 })
    : legs(bw, bl, foot, mat.wood('#3b2c22'), { r: 0.02, rTop: 0.03, inset: 0.04 }), 0, 0, z0 + bl / 2));
  const mw = w - 0.06, ml = len - 0.02, mh = mTop - baseTop;
  g.add(rbox(mw, mh, ml, sheet, 0, baseTop, z0 + ml / 2, Math.min(0.06, mh * 0.4)));                               // colchão

  const hang = baseTop - Math.min(0.05, h * 0.09);               // até onde a roupa de cama cai dos lados
  const zFold = z0 + len * 0.34, dl = d / 2 - zFold;             // a dobra do lençol; o edredom vai dali até os pés
  g.add(rbox(w - 0.014, h - 0.012 - hang, dl, mat.fabric(duvetColor), 0, hang, zFold + dl / 2, 0.05));             // edredom
  const fold = Math.min(len * 0.2, clamp(len * 0.1, 0.1, 0.22));
  g.add(rbox(w - 0.006, h - 0.01 - hang, fold, sheet, 0, hang + 0.006, zFold + fold / 2 - 0.01, 0.05));            // lençol dobrado por cima
  const tl = Math.min(len * 0.3, clamp(len * 0.2, 0.18, 0.45));
  g.add(rbox(w, h - hang - 0.04, tl, accent, 0, hang + 0.04, d / 2 - len * 0.07 - tl / 2, 0.045));                 // manta nos pés

  const pt = clamp(h * 0.24, 0.07, 0.14), pd = Math.min(len * 0.36, clamp(len * 0.22, 0.24, 0.46)), tilt = 0.2;
  const pw = Math.min(0.72, (mw - 0.03 * (pillows + 1)) / pillows);
  for (let i = 0; i < pillows; i++) {                            // travesseiros recostados na cabeceira
    const p = rbox(pw, pt, pd, mat.fabric('#f8f6f1'), 0, 0, 0, pt * 0.46);
    p.position.set((i - (pillows - 1) / 2) * (pw + 0.03), mTop + pt * 0.5 + pd * 0.3 * Math.sin(tilt), z0 + pd * 0.5 + 0.015);
    p.rotation.set(tilt, (rnd() - 0.5) * 0.08, 0);
    g.add(p);
  }
  const cs = Math.min(len * 0.2, clamp(pw * 0.58, 0.2, 0.42));   // almofadas em pé na frente dos travesseiros
  const cushions = pillows > 1 ? [[-(pw / 2) * 0.9, accent], [(pw / 2) * 0.9, mat.fabric(mix(duvetColor, '#ffffff', 0.5))]] : [[pw * 0.14, accent]];
  for (const [x, material] of cushions) {
    const c = rbox(cs, cs, cs * 0.3, material, 0, 0, 0, cs * 0.13);
    c.position.set(x, mTop + cs * 0.47, z0 + 0.015 + pd + cs * 0.02);
    c.rotation.set(-0.5, Math.sign(x) * 0.1 + (rnd() - 0.5) * 0.12, 0);
    g.add(c);
  }

  const zh = -d / 2 + hb / 2;
  if (bare) return g;                                            // cama box, sem cabeceira
  if (wooden) {                                                  // cabeceira de madeira: montantes, travessa e tábuas
    const post = Math.min(w * 0.2, clamp(w * 0.04, 0.035, 0.07)), cap = Math.min(0.04, (top - h) * 0.12);
    for (const s of [-1, 1]) g.add(rboxV(post, top - cap, hb, frame, s * (w / 2 - post / 2), 0, zh, 0.006));
    g.add(rbox(w, cap, hb, frame, 0, top - cap, zh, Math.min(0.01, cap * 0.3)));
    const y0 = baseTop * 0.8, n = 3, gap = 0.008, ph = (top - cap - y0 - gap * n) / n;
    for (let i = 0; i < n; i++) g.add(rbox(w - 2 * post, ph, hb * 0.55, frame, 0, y0 + i * (ph + gap), zh, 0.005));
  } else {                                                       // cabeceira estofada em gomos
    g.add(rbox(w, top, hb * 0.6, mat.fabric(shade(head, 0.84)), 0, 0, -d / 2 + hb * 0.3, 0.02));
    const y0 = baseTop * 0.7, zc = -d / 2 + hb * 0.69, r = Math.min(0.03, hb * 0.28);
    if (rnd() < 0.5) {
      const n = Math.max(3, Math.round(w / 0.23)), cw = w / n;
      for (let i = 0; i < n; i++) g.add(rbox(cw - 0.006, top - y0 - 0.006, hb * 0.62, frame, -w / 2 + cw * (i + 0.5), y0, zc, r));
    } else {
      const n = 3, rh = (top - y0) / n;
      for (let i = 0; i < n; i++) g.add(rbox(w - 0.006, rh - 0.006, hb * 0.62, frame, 0, y0 + i * rh, zc, r));
    }
  }
  return g;
}

export const BUILDERS = {
  cama_casal(it) {
    return bed(it, 2, '#b9ada0');
  },

  cama_solteiro(it) {
    return bed(it, 1, OAK);
  },

  beliche(it) {
    const { w, d, h, rnd } = it;
    const base = it.color || OAK;
    const frame = finish(base), sheet = mat.fabric(LINEN);
    const pair = pick(rnd, [['#4f7fb0', '#e0a43a'], ['#5f9a8a', '#e07a5f'], ['#7a6fb0', '#e9c46a'], ['#c8604f', '#4f86a8']]);
    const duvets = it.color2 ? [it.color2, shade(it.color2, 1.4)] : pair;
    const g = grp();
    const post = Math.min(w * 0.2, d * 0.2, clamp(w * 0.06, 0.035, 0.07));   // montantes dos cantos
    const railH = Math.min(h * 0.12, clamp(h * 0.085, 0.07, 0.16)), railT = Math.min(0.03, post * 0.5);
    const mt = Math.min(h * 0.1, clamp(h * 0.085, 0.06, 0.15));  // colchões
    const xr = w / 2 - post / 2, zr = d / 2 - post / 2;          // eixo das longarinas e das travessas
    const innerW = w - post - railT, innerL = d - post - railT;
    const levels = [Math.min(h * 0.2, clamp(h * 0.14, 0.08, 0.3)), h * 0.66];   // a base de cada cama
    const guardTop = h - Math.min(0.015, h * 0.02), slat = railH * 0.6;
    const thin = railT * 0.8;

    for (const sx of [-1, 1]) for (const sz of [-1, 1]) g.add(rboxV(post, h, post, frame, sx * xr, 0, sz * zr, 0.008));
    /** `n` ripas horizontais entre `from` e `to`, ao longo de X (numa ponta) ou de Z (num lado). */
    const slats = (along, x, z, length, from, to, n) => {
      for (let i = 0; i < n; i++) {
        const y = from + ((to - from) * (i + 1)) / n - slat;
        g.add(along === 'x' ? box(length, slat, thin, frame, x, y, z) : box(thin, slat, length, frame, x, y, z));
      }
    };

    levels.forEach((yb, k) => {
      for (const s of [-1, 1]) {
        g.add(box(railT, railH, d - 2 * post, frame, s * xr, yb, 0));                                              // longarinas
        g.add(box(w - 2 * post, railH, railT, frame, 0, yb, s * zr));                                              // travessas
      }
      const bedY = yb + railH * 0.35, mw = innerW - 0.012, ml = innerL - 0.012, mTop = bedY + mt;
      g.add(box(innerW, 0.018, innerL, finish(shade(base, 0.8)), 0, bedY - 0.018, 0));                             // estrado
      g.add(rbox(mw, mt, ml, sheet, 0, bedY, 0, Math.min(0.04, mt * 0.4)));                                        // colchão
      const zFold = -ml / 2 + ml * 0.3, dl = ml / 2 - zFold, tuck = Math.max(bedY + mt * 0.3, yb + railH - 0.01);
      g.add(rbox(mw + 0.006, mTop + 0.016 - tuck, dl, mat.fabric(duvets[k]), 0, tuck, zFold + dl / 2, 0.03));      // edredom
      const fold = Math.min(ml * 0.2, clamp(ml * 0.08, 0.05, 0.16));
      g.add(rbox(mw + 0.009, mTop + 0.02 - tuck, fold, sheet, 0, tuck + 0.003, zFold + fold / 2 - 0.008, 0.03));   // lençol dobrado
      const pt = Math.min(mt, clamp(mt * 0.7, 0.04, 0.1)), pd = Math.min(ml * 0.4, clamp(ml * 0.19, 0.16, 0.38));
      const pillow = rbox(Math.max(mw * 0.5, Math.min(0.62, mw - 0.1)), pt, pd, mat.fabric('#f8f6f1'), 0, 0, 0, pt * 0.46);
      pillow.position.set(0, mTop + pt * 0.55, -ml / 2 + pd / 2 + 0.02);
      pillow.rotation.set(0.1, (rnd() - 0.5) * 0.1, 0);
      g.add(pillow);
    });

    const [low, up] = levels.map((yb) => yb + railH);            // topo das longarinas de cada cama
    const st = post * 0.7, room = w - 2 * post;                  // montante da escada; vão entre os montantes da ponta
    const split = room > clamp(w * 0.4, 0.2, 0.42) + st + 0.05;  // cabe escada + grade lado a lado? (senão a escada toma a ponta toda)
    const lw = split ? clamp(w * 0.4, 0.2, 0.42) : room;         // vão da escada (numa ponta, nos pés)
    const xs = w / 2 - post - lw - st / 2;
    const leftW = xs - st / 2 + w / 2 - post, leftX = (xs - st / 2 - w / 2 + post) / 2;   // o trecho ao lado da escada
    slats('x', 0, -zr, w - 2 * post, low, low + Math.min(0.34, (levels[1] - low) * 0.5), 2);                       // cabeceira de baixo
    slats('x', 0, -zr, w - 2 * post, up, guardTop, 2);                                                             // cabeceira de cima
    if (split) {
      slats('x', leftX, zr, leftW, low, low + Math.min(0.2, (levels[1] - low) * 0.3), 1);                          // pés da cama de baixo
      slats('x', leftX, zr, leftW, up, guardTop, 2);                                                               // pés da de cima (a escada fica livre)
      g.add(rboxV(st, guardTop, st, frame, xs, 0, zr, 0.006));
    }
    for (const s of [-1, 1]) {                                   // grade de proteção dos dois lados da cama de cima
      slats('z', s * xr, 0, d - 2 * post, up, guardTop, 2);
      g.add(box(thin * 0.8, guardTop - up, Math.min(0.04, d * 0.03), frame, s * xr, up, 0));
    }
    const topStep = levels[1] + railH * 0.5, steps = Math.max(2, Math.round(topStep / 0.27)), rr = clamp(post * 0.3, 0.009, 0.018);
    for (let i = 1; i < steps; i++) {                            // degraus (as travessas das camas também servem de degrau)
      const y = (topStep * i) / steps;
      if (levels.some((yb) => y > yb - rr && y < yb + railH + rr)) continue;
      g.add(rod('x', rr, lw + Math.min(0.01, post * 0.3), frame, w / 2 - post - lw / 2, y, zr));
    }
    return g;
  },

  berco(it) {
    const { w, d, h, rnd } = it;
    const base = it.color || '#f2eee6';
    const frame = finish(base);
    const blanket = it.color2 || pick(rnd, ['#f0c9c4', '#bcd8ea', '#f3e0a0', '#cfe6c9', '#d9cdee']);
    const g = grp();
    const t = Math.min(d * 0.15, clamp(w * 0.045, 0.02, 0.035)); // espessura das cabeceiras
    const rail = Math.min(w * 0.2, clamp(w * 0.05, 0.02, 0.04)); // seção das travessas da grade
    const bedY = Math.min(h * 0.45, clamp(h * 0.3, 0.1, 0.42)), mt = Math.min(h * 0.15, clamp(h * 0.1, 0.04, 0.12));
    const railTop = h * 0.87, shoulder = h * 0.8;

    // cabeceiras: uma chapa recortada, com os pés embaixo e o topo arredondado
    const legW = Math.min(w * 0.3, clamp(w * 0.12, 0.03, 0.08)), cw = w / 2 - legW, cut = Math.max(h * 0.02, Math.min(bedY - 0.04, h * 0.2));
    const profile = [[-w / 2, 0], [-w / 2 + legW, 0]];
    for (let i = 0; i <= 10; i++) {
      const a = Math.PI * (1 - i / 10);
      profile.push([cw * Math.cos(a), cut * (0.45 + 0.55 * Math.sin(a))]);
    }
    profile.push([w / 2 - legW, 0], [w / 2, 0]);
    for (let i = 0; i <= 24; i++) {                              // topo: um arco achatado, de cantos bem redondos
      const a = (Math.PI * i) / 24, c = Math.cos(a), s = Math.max(0, Math.sin(a));
      profile.push([Math.sign(c) * (w / 2) * Math.abs(c) ** 0.5, shoulder + (h - shoulder) * s ** 0.5]);
    }
    const star = starPoints(Math.min(w * 0.09, (h - bedY) * 0.14)), starY = bedY + (shoulder - bedY) * 0.62;
    for (const s of [-1, 1]) {
      g.add(extrude(profile, t, frame, 0, 0, s * (d / 2 - t / 2 - 0.002)));
      g.add(decal(extrude(star, 0.002, mat.paint(blanket, 0.5), 0, starY, s * (d / 2 - 0.001))));                   // estrelinha na cor da manta
    }

    // grades dos lados: travessa em cima, travessa embaixo e as ripas torneadas entre elas
    const sl = d - 2 * t - 0.004, xr = w / 2 - rail / 2, topH = rail * 1.2, botH = rail * 1.3;
    const y0 = bedY - botH * 0.4, n = Math.max(3, Math.round(sl / 0.085)), slatR = clamp(rail * 0.26, 0.005, 0.01);
    for (const s of [-1, 1]) {
      g.add(rbox(rail, topH, sl + 0.004, frame, s * xr, railTop - topH, 0, rail * 0.4));
      g.add(box(rail * 0.8, botH, sl, frame, s * xr, y0, 0));
      for (let i = 0; i < n; i++) g.add(cyl(slatR, railTop - topH - y0 - botH + 0.004, frame, s * xr, y0 + botH - 0.002, -sl / 2 + (sl * (i + 0.5)) / n, { seg: 8 }));
    }

    const iw = w - 2 * rail, mw = iw - 0.012, ml = sl - 0.012, mTop = bedY + mt;
    g.add(box(iw + 0.004, 0.02, sl, finish(shade(base, 0.85)), 0, bedY - 0.02, 0));                                // estrado
    g.add(rbox(mw, mt, ml, mat.fabric(LINEN), 0, bedY, 0, Math.min(0.03, mt * 0.4)));                              // colchão baixo
    const bl = ml * 0.52, fold = clamp(ml * 0.07, 0.03, 0.1);
    g.add(rbox(mw + 0.004, mt * 0.5 + 0.012, bl, mat.fabric(blanket), 0, bedY + mt * 0.5, ml / 2 - bl / 2, 0.02));   // mantinha
    g.add(rbox(mw + 0.006, mt * 0.5 + 0.016, fold, mat.fabric(mix(blanket, '#ffffff', 0.6)), 0, bedY + mt * 0.5 + 0.002, ml / 2 - bl + fold / 2 - 0.006, 0.02));
    const pt = clamp(mt * 0.45, 0.02, 0.05);
    g.add(rbox(mw * 0.62, pt, ml * 0.2, mat.fabric('#f8f6f1'), 0, mTop - pt * 0.15, -ml / 2 + ml * 0.14, pt * 0.46));   // travesseirinho
    const ts = Math.min(mw * 0.45, ml * 0.4, (railTop - mTop) * 0.75, 0.24);
    g.add(at(teddy(ts), mw * 0.16, mTop + 0.008, ml * 0.14, rnd() - 0.5));                                         // um ursinho esperando
    return g;
  },

  criado_mudo(it) {
    const { w, d, h, rnd } = it;
    const text = clues(it);
    const base = it.color || (has(text, 'madeira') ? WALNUT : WHITE);
    const body = finish(base), top = it.color ? body : mat.wood(OAK), front = it.color2 ? finish(it.color2) : body;
    const legMat = woody(base) ? mat.wood(shade(base, 0.55)) : mat.wood(OAK);
    const hw = hardware(it.color2 || base);
    const g = grp();
    const foot = Math.min(h * 0.4, clamp(h * 0.26, 0.04, 0.16)), topT = Math.min(h * 0.2, clamp(h * 0.04, 0.014, 0.025));
    const out = Math.min(0.02, d * 0.05), ft = Math.min(0.018, d * 0.05);   // quanto o puxador sai; espessura das frentes
    const zf = d / 2 - out, bd = d - out, zb = -out / 2;                    // face das frentes; profundidade e centro do corpo
    const y0 = foot, y1 = h - topT, ih = y1 - y0, side = Math.min(0.018, w * 0.05);
    const kr = clamp(w * 0.03, 0.008, 0.014), gaps = gapMat(it.color2 || base);
    const family = rng(`criado:${w}:${d}:${h}:${it.color}:${it.color2}`);   // o modelo sai das medidas e da cor: o par da cama fica igual
    g.add(slab(w, bd, topT, top, 0, y1, zb, 0.006));                                                               // tampo
    g.add(at(stickLegs(w, bd, foot, legMat, { r: clamp(w * 0.04, 0.01, 0.02), inset: 0.02 }), 0, 0, zb));

    if (has(text, 'nicho') || (ih > 0.26 && family() < 0.45)) {  // uma gaveta em cima e um nicho aberto embaixo
      const iw = w - 0.008 - 2 * side, fh = Math.min(ih * 0.6, clamp(ih * 0.4, 0.07, 0.17)), shelfY = y1 - fh - side;
      for (const s of [-1, 1]) g.add(box(side, ih, bd, body, s * (w / 2 - 0.004 - side / 2), y0, zb));              // laterais
      g.add(box(iw, side, bd, body, 0, y0, zb));                                                                   // fundo
      g.add(box(iw, side, bd - 0.01, body, 0, shelfY, zb - 0.005));                                                // prateleira sob a gaveta
      g.add(box(iw, ih, 0.01, finish(shade(base, 0.86)), 0, y0, -d / 2 + 0.005));                                  // costas
      g.add(rbox(iw - 0.004, fh - 0.004, ft, front, 0, shelfY + side + 0.002, zf - ft / 2, 0.004));                // frente da gaveta
      g.add(knob(kr, out, hw, 0, shelfY + side + fh / 2, zf));
      const room = shelfY - y0 - side;                           // dois livros deitados no nicho
      if (room > 0.07) {
        const bw = Math.min(0.2, iw * 0.66), bdp = Math.min(0.26, bd * 0.66), bt = Math.min(0.03, room * 0.3);
        const first = box(bw, bt, bdp, mat.basic(pick(rnd, BOOKS), 0.75), -iw * 0.06, y0 + side, zb + bd * 0.06);
        first.rotation.y = 0.12;
        const second = box(bw * 0.86, bt * 0.8, bdp * 0.9, mat.basic(pick(rnd, BOOKS), 0.75), -iw * 0.03, y0 + side + bt, zb + bd * 0.05);
        second.rotation.y = -0.1;
        g.add(first, second);
      }
    } else {                                                     // caixa fechada com uma ou duas gavetas
      g.add(rbox(w - 0.008, ih, bd - ft, body, 0, y0, zb - ft / 2, 0.01));
      g.add(decal(box(w - 0.02, ih - 0.002, 0.002, gaps, 0, y0 + 0.001, zf - ft + 0.001)));
      for (const f of fronts(y0, y1, ih > 0.24 ? [1, 1] : [1])) {
        g.add(rbox(w - 0.016, f.h, ft, front, 0, f.y, zf - ft / 2, 0.005));
        g.add(knob(kr, out, hw, 0, f.y + f.h / 2, zf));
      }
    }
    return g;
  },

  guarda_roupa(it) {
    const { w, d, h, rnd } = it;
    const text = clues(it);
    const base = it.color || WHITE;
    const body = finish(base), door = it.color2 ? finish(it.color2) : body;
    const hw = hardware(it.color2 || base), gaps = gapMat(it.color2 || base);
    const g = grp();
    const foot = Math.min(h * 0.2, clamp(h * 0.035, 0.03, 0.09));   // rodapé
    const out = Math.min(0.024, d * 0.05), dt = Math.min(0.02, d * 0.05);   // quanto o puxador sai; espessura das portas
    const zf = d / 2 - out;                                      // face das portas
    const bd = d - out - dt, zb = -d / 2 + bd / 2, H = h - foot; // a caixa
    const t = Math.min(0.012, w * 0.02), gap = 0.004;
    const y0 = foot + t, y1 = h - t;                             // onde as frentes começam e acabam
    g.add(box(w - 0.03, foot, bd - 0.04, finish(shade(base, 0.7)), 0, 0, zb - 0.01));                              // rodapé recuado
    g.add(rboxV(w, H, bd, body, 0, foot, zb, 0.006));                                                              // caixa
    g.add(decal(box(w - 2 * t - 0.006, y1 - y0 - 0.006, 0.002, gaps, 0, y0 + 0.003, zf - dt + 0.001)));           // sombra das frestas

    if (has(text, 'correr', 'desliza')) {                        // portas de correr: folhas largas em dois trilhos
      const n = Math.max(2, Math.round(w / 0.85)), slot = (w - 2 * t) / n, pw = slot + 0.03, ph = y1 - y0 - 0.034;
      const alu = mat.metal('#b9bcc0', 0.35), pt = dt / 2 - 0.001, grip = clamp(H * 0.3, 0.15, 0.8);
      g.add(box(w - 2 * t, 0.018, dt, alu, 0, y1 - 0.018, zf - dt / 2), box(w - 2 * t, 0.014, dt, alu, 0, y0, zf - dt / 2));   // trilhos
      const mirrorAt = w >= 1.5 || has(text, 'espelh') ? Math.floor(n / 2) : -1;
      for (let i = 0; i < n; i++) {
        const z = zf - dt * (i % 2 ? 0.75 : 0.25), side = i < n / 2 ? -1 : 1;
        const x = clamp(-w / 2 + t + slot * (i + 0.5), -w / 2 + t + pw / 2, w / 2 - t - pw / 2);
        g.add(rboxV(pw, ph, pt, door, x, y0 + 0.015, z, 0.003));
        if (i === mirrorAt) g.add(decal(box(pw - 0.14, ph - 0.06, 0.002, mat.mirror(), x - side * 0.025, y0 + 0.045, z + pt / 2 + 0.001)));
        g.add(decal(box(0.016, grip, 0.002, gaps, x + side * (pw / 2 - (i % 2 ? 0.055 : 0.03)), y0 + 0.015 + (ph - grip) / 2, z + pt / 2 + 0.001)));   // puxador embutido
      }
      return g;
    }

    const asked = countOf(text, 'portas');
    let n = w < 0.55 ? 1 : Math.max(2, Math.round(w / 0.45));    // portas de uns 45 cm
    if (asked && w / asked >= 0.25 && w / asked <= 0.8) n = asked;
    const dw = (w - 2 * t) / n;
    const maleiro = H >= 2 ? clamp(H * 0.19, 0.32, 0.46) : 0;    // portinhas de cima, nos armários altos
    const rows = n >= 3 && H >= 1.4 ? 2 : 0;                     // gavetões sob as portas do meio
    const dh = rows ? clamp(H * 0.095, 0.14, 0.22) : 0;
    const mid = n % 2 ? [(n - 1) / 2] : [n / 2 - 1, n / 2];
    const yDoor = y1 - maleiro;                                  // topo das portas grandes
    const plain = [...Array(n).keys()].filter((i) => !rows || !mid.includes(i));
    const near = Math.min(...plain.map((i) => Math.abs(i - (n - 1) / 2)));
    const mirrorAt = w >= 1.5 || has(text, 'espelh') ? pick(rnd, plain.filter((i) => Math.abs(i - (n - 1) / 2) === near)) : -1;
    const pl = Math.min(H * 0.3, clamp(H * 0.11, 0.08, 0.26));   // comprimento dos puxadores
    for (let i = 0; i < n; i++) {
      const x = -w / 2 + t + dw * (i + 0.5), side = i % 2 === 0 ? 1 : -1;   // os puxadores ficam onde as portas se encontram
      const yb = y0 + (rows && mid.includes(i) ? rows * dh : 0);
      const hx = x + side * (dw / 2 - Math.min(0.04, dw * 0.12));
      g.add(rboxV(dw - gap, yDoor - yb - gap, dt, door, x, yb + gap / 2, zf - dt / 2, 0.004));                     // porta
      g.add(barPull(pl, out, hw, hx, clamp(Math.min(1.05, h * 0.5), yb + pl, yDoor - pl), zf, true));
      if (i === mirrorAt) {                                      // espelho de corpo inteiro numa das portas
        const edge = Math.min(0.075, dw * 0.22);
        g.add(decal(box(dw - gap - edge - 0.03, yDoor - yb - 0.1, 0.004, mat.mirror(), x - (side * (edge - 0.03)) / 2, yb + 0.05, zf + 0.002)));
      }
      if (maleiro) {
        g.add(rboxV(dw - gap, maleiro - gap, dt, door, x, yDoor + gap / 2, zf - dt / 2, 0.004));
        g.add(barPull(Math.min(0.08, maleiro * 0.3), out, hw, hx, yDoor + Math.min(0.09, maleiro * 0.3), zf, true));
      }
    }
    if (rows) {
      const fw = dw * mid.length, xc = -w / 2 + t + dw * mid[0] + fw / 2;
      for (let r = 0; r < rows; r++) {
        g.add(rbox(fw - gap, dh - gap, dt, door, xc, y0 + r * dh + gap / 2, zf - dt / 2, 0.004));
        g.add(barPull(clamp(fw * 0.3, 0.08, 0.3), out, hw, xc, y0 + (r + 0.5) * dh, zf));
      }
    }
    return g;
  },

  comoda(it) {
    const { w, d, h, rnd } = it;
    const text = clues(it);
    const base = it.color || (has(text, 'madeira') ? WALNUT : WHITE);
    const body = finish(base), front = it.color2 ? finish(it.color2) : body, top = it.color ? body : mat.wood(OAK);
    const legMat = woody(base) ? mat.wood(shade(base, 0.55)) : mat.wood(OAK);
    const hw = hardware(it.color2 || base);
    const g = grp();
    const foot = Math.min(h * 0.3, clamp(h * 0.14, 0.03, 0.14)), topT = Math.min(h * 0.2, clamp(h * 0.03, 0.016, 0.03));
    const out = Math.min(0.022, d * 0.05), ft = Math.min(0.018, d * 0.05);
    const zf = d / 2 - out, bd = d - out - ft, zb = -d / 2 + bd / 2;
    const y0 = foot, y1 = h - topT, ih = y1 - y0;
    g.add(rbox(w - 0.012, ih, bd, body, 0, y0, zb, 0.008));                                                        // caixa
    g.add(slab(w, d - out * 0.5, topT, top, 0, y1, -out * 0.25, 0.008));                                           // tampo
    g.add(at(stickLegs(w - 0.012, bd, foot, legMat, { r: clamp(w * 0.02, 0.012, 0.022), inset: 0.025 }), 0, 0, zb));
    g.add(decal(box(w - 0.03, ih - 0.002, 0.002, gapMat(it.color2 || base), 0, y0 + 0.001, zf - ft + 0.001)));
    const rows = clamp(Math.round(ih / 0.19), 2, 5), fw = w - 0.022;
    const bars = rnd() < 0.5, kr = clamp(h * 0.016, 0.008, 0.014);
    fronts(y0, y1, Array(rows).fill(1)).forEach((f, r) => {
      const cols = r === rows - 1 && w >= 0.85 ? 2 : 1;          // em cima, duas gavetas menores
      for (let c = 0; c < cols; c++) {
        const cw = fw / cols, x = -fw / 2 + cw * (c + 0.5), yc = f.y + f.h / 2;
        g.add(rbox(cw - 0.005, f.h, ft, front, x, f.y, zf - ft / 2, 0.005));
        if (bars) g.add(barPull(clamp(cw * 0.26, 0.07, 0.2), out, hw, x, yc, zf));
        else for (const s of cw > 0.6 ? [-1, 1] : [0]) g.add(knob(kr, out, hw, x + s * cw * 0.27, yc, zf));
      }
    });
    return g;
  },

  penteadeira(it) {
    const { w, d, h, rnd } = it;
    const text = clues(it);
    const base = it.color || WHITE;
    const body = finish(base), front = it.color2 ? finish(it.color2) : body;
    const legMat = woody(base) ? body : mat.wood(OAK), brass = mat.metal(BRASS, 0.3);
    const g = grp();
    const topT = Math.min(h * 0.2, clamp(h * 0.035, 0.016, 0.03)), apron = Math.min(h * 0.4, clamp(h * 0.17, 0.06, 0.15));
    const out = Math.min(0.018, d * 0.045), ft = Math.min(0.016, d * 0.04);
    const zf = d / 2 - out - 0.006, bw = w - 0.03, bd = zf - ft + d / 2, zb = -d / 2 + bd / 2;
    const yA = h - topT - apron;                                 // base da saia das gavetas
    g.add(slab(w, d, topT, body, 0, h - topT, 0, 0.008));                                                          // tampo
    g.add(rbox(bw, apron, bd, body, 0, yA, zb, 0.008));                                                            // saia
    g.add(at(stickLegs(bw, bd, yA + 0.004, legMat, { r: clamp(w * 0.02, 0.01, 0.02), inset: 0.006, splay: 0.045 }), 0, 0, zb));
    const n = w >= 0.75 ? 3 : 2, fw = (bw - 0.012) / n, [f] = fronts(yA, yA + apron, [1]);
    g.add(decal(box(bw - 0.02, apron - 0.002, 0.002, gapMat(it.color2 || base), 0, yA + 0.001, zf - ft + 0.001)));
    for (let i = 0; i < n; i++) {
      const x = -(bw - 0.012) / 2 + fw * (i + 0.5);
      g.add(rbox(fw - 0.005, f.h, ft, front, x, f.y, zf - ft / 2, 0.004));
      g.add(knob(clamp(apron * 0.11, 0.007, 0.013), out, brass, x, f.y + f.h / 2, zf));
    }

    const zm = -d / 2 + Math.min(0.04, d * 0.12);                // o espelho fica no fundo, junto da parede
    if (has(text, 'redond', 'oval', 'circular') || (!has(text, 'retang', 'quadrad', 'arco') && rnd() < 0.55)) {
      const R = Math.min(w * 0.3, 0.32), stem = Math.min(0.06, R * 0.2), yc = h + stem + R, rim = Math.min(0.012, R * 0.05);
      const stand = cyl(Math.min(0.036, d * 0.1), 0.012, brass, 0, h, zm);
      stand.scale.x = 2.2;                                       // base oval, que não bate na parede
      const glass = rod('z', R, 0.008, mat.mirror(), 0, yc, zm + 0.002, { seg: 48 });
      const backing = rod('z', R + 0.003, 0.008, brass, 0, yc, zm - 0.006, { seg: 48 });
      g.add(stand, cyl(0.01, stem + rim, brass, 0, h + 0.01, zm, { seg: 12 }), glass, backing);
      g.add(torus(R, rim, brass, 0, yc, zm + 0.002, { upright: true, seg: 56 }));                                  // moldura
    } else {                                                     // espelho em arco, apoiado no tampo
      const mw = Math.min(w * 0.56, 0.62), mh = Math.min(0.72, mw * 1.25), fr = Math.min(0.022, mw * 0.05);
      const arch = (ww, hh) => {
        const pts = [[-ww / 2, 0], [ww / 2, 0]];
        for (let i = 0; i <= 20; i++) pts.push([(ww / 2) * Math.cos((Math.PI * i) / 20), hh - ww / 2 + (ww / 2) * Math.sin((Math.PI * i) / 20)]);
        return pts;
      };
      g.add(extrude(arch(mw, mh), 0.022, woody(base) ? body : brass, 0, h, zm));
      g.add(decal(extrude(arch(mw - 2 * fr, mh - 2 * fr), 0.004, mat.mirror(), 0, h + fr, zm + 0.013)));
    }

    // o que mora em cima: bandeja com perfumes de um lado, porta-joias do outro
    const tw = Math.min(0.22, w * 0.24), tx = -w * 0.3, tz = d * 0.06, ty = h + 0.01;
    g.add(rbox(tw, 0.01, Math.min(0.13, d * 0.3), brass, tx, h, tz, 0.005));
    g.add(cyl(0.016, 0.06, mat.glass('#e8b7ad', 0.6), tx - tw * 0.26, ty, tz, { seg: 16 }), cyl(0.008, 0.018, brass, tx - tw * 0.26, ty + 0.06, tz, { seg: 12 }));
    g.add(rbox(0.034, 0.05, 0.022, mat.glass('#d9b46a', 0.6), tx + tw * 0.04, ty, tz + 0.012, 0.006));
    g.add(ball(0.009, brass, tx + tw * 0.04, ty + 0.058, tz + 0.012, { seg: 12 }));
    g.add(cyl(0.02, 0.03, mat.ceramic('#f3efe8'), tx + tw * 0.3, ty, tz - 0.012, { seg: 16 }), cyl(0.021, 0.006, brass, tx + tw * 0.3, ty + 0.03, tz - 0.012, { seg: 16 }));
    if (w >= 0.7) {
      const jw = Math.min(0.14, w * 0.15), jd = Math.min(0.09, d * 0.2);
      g.add(rbox(jw, 0.05, jd, mat.leather('#c59088'), w * 0.31, h, tz, 0.008), box(0.016, 0.012, 0.003, brass, w * 0.31, h + 0.026, tz + jd / 2 + 0.001));
    }
    return g;
  },

  escrivaninha(it) {
    const { w, d, h } = it;
    const text = clues(it);
    const base = it.color || OAK;
    const top = has(text, 'vidro') ? mat.glass('#cfe3ea', 0.34) : finish(base);
    const pedColor = it.color2 || (woody(base) ? WHITE : shade(base, 0.94)), ped = finish(pedColor);   // tampo de madeira pede gaveteiro branco
    const metal = mat.metal(GRAPHITE, 0.45);
    const g = grp();
    const topT = Math.min(h * 0.2, clamp(h * 0.045, 0.02, 0.04)), y1 = h - topT;
    const side = has(text, 'esquerd') ? -1 : 1;                  // gaveteiro à direita de quem senta (ou "à esquerda", se o rótulo disser)
    const pw = Math.min(w * 0.6, clamp(w * 0.32, 0.2, 0.46)), inset = Math.min(0.03, w * 0.03);
    const out = Math.min(0.02, d * 0.04), ft = Math.min(0.018, d * 0.04);
    const zf = d / 2 - Math.min(0.04, d * 0.07) - out;           // face das gavetas, um pouco recuada do tampo
    const zBack = -d / 2 + Math.min(0.03, d * 0.05);
    const pd = zf - ft - zBack, px = side * (w / 2 - inset - pw / 2), pz = zBack + pd / 2, footP = Math.min(0.03, h * 0.05);
    g.add(slab(w, d, topT, top, 0, y1, 0, 0.01));                                                                  // tampo
    g.add(box(pw - 0.03, footP, pd - 0.04, mat.plastic('#1d1e21', 0.6), px, 0, pz));                               // rodapé do gaveteiro
    g.add(rbox(pw, y1 - footP, pd, ped, px, footP, pz, 0.006));                                                    // gaveteiro
    g.add(decal(box(pw - 0.016, y1 - footP - 0.002, 0.002, gapMat(pedColor), px, footP + 0.001, zf - ft + 0.001)));
    for (const f of fronts(footP, y1, y1 - footP > 0.5 ? [1.5, 1, 1] : [1, 1])) {   // o gavetão de pastas fica embaixo
      g.add(rbox(pw - 0.012, f.h, ft, ped, px, f.y, zf - ft / 2, 0.004));
      g.add(barPull(clamp(pw * 0.36, 0.06, 0.16), out, metal, px, f.y + f.h - Math.min(0.045, f.h * 0.3), zf));
    }
    const s = Math.min(w * 0.1, d * 0.2, clamp(w * 0.028, 0.018, 0.04)), lx = -side * (w / 2 - inset - s / 2);    // do outro lado, um pé em quadro de metal
    const zA = d / 2 - Math.min(0.05, d * 0.09) - s / 2, zB = zBack + s / 2;
    for (const z of [zA, zB]) g.add(rbox(s, y1, s, metal, lx, 0, z, 0.004));
    g.add(box(s * 0.9, s, zA - zB - s, metal, lx, y1 - s, (zA + zB) / 2), box(s * 0.9, s, zA - zB - s, metal, lx, 0, (zA + zB) / 2));
    const x1 = px - (side * pw) / 2, x2 = lx + (side * s) / 2, ph = Math.min(h * 0.6, clamp(h * 0.4, 0.12, 0.36));
    g.add(box(Math.abs(x1 - x2), ph, 0.016, finish(base), (x1 + x2) / 2, y1 - ph, zBack + 0.03));                  // painel traseiro
    const hole = cyl(Math.min(0.028, d * 0.05), 0.004, mat.plastic('#1d1e21', 0.5), -side * w * 0.2, h - 0.003, -d / 2 + Math.min(0.09, d * 0.16), { seg: 20 });
    g.add(decal(hole));                                                                                            // passa-fios
    return g;
  },

  cadeira_escritorio(it) {
    const { w, d, h, rnd } = it;
    const text = clues(it);
    const base = it.color || '#34373c';
    const gamer = has(text, 'gamer');
    const skin = (color) => (gamer || has(text, 'couro') ? mat.leather(color) : mat.fabric(color));
    const cover = skin(base), accent = skin(it.color2 || shade(base, lightness(base) < 0.12 ? 2.2 : 0.7));
    const plastic = mat.plastic('#1c1d20', 0.5), structure = gamer ? plastic : mat.metal('#b9bcc0', 0.3);
    const g = grp();

    // base estrela de cinco pontas, com rodízios duplos
    const R = Math.min(w, d) / 2, wheel = Math.min(R * 0.3, clamp(h * 0.027, 0.012, 0.032));
    const L = R - wheel * 1.25;                                  // do eixo ao pino do rodízio
    const tipY = wheel * 2 + 0.006, rise = clamp(h * 0.035, 0.01, 0.045);
    const armW = clamp(R * 0.16, 0.02, 0.05), armT = clamp(h * 0.022, 0.012, 0.026), tilt = Math.atan2(rise, L);
    for (let k = 0; k < 5; k++) {
      const bar = rbox(armW, armT, L / Math.cos(tilt), structure, 0, 0, 0, armT * 0.4);
      bar.position.set(0, tipY + armT / 2 + rise / 2, L / 2);
      bar.rotation.x = tilt;                                     // a ponta desce do eixo até o rodízio
      const caster = grp(rbox(wheel * 1.5, wheel * 0.9, wheel * 1.7, plastic, 0, wheel * 1.15, 0, wheel * 0.4));
      for (const s of [-1, 1]) caster.add(rod('x', wheel, wheel * 0.5, mat.rubber(), s * wheel * 0.45, wheel, 0, { seg: 16 }));
      g.add(at(grp(bar, at(caster, 0, 0, L, rnd() * Math.PI)), 0, 0, 0, Math.PI + (k * Math.PI * 2) / 5));
    }
    const hubTop = tipY + rise + armT + 0.012;
    const seatTop = Math.min(h * 0.46, 0.56), seatT = clamp(h * 0.075, 0.03, 0.095), seatBase = seatTop - seatT;
    const mechY = Math.max(hubTop + 0.01, seatBase - clamp(h * 0.03, 0.015, 0.035));
    g.add(cyl(clamp(R * 0.14, 0.018, 0.04), hubTop - tipY, structure, 0, tipY, 0, { seg: 20 }));                    // cubo
    g.add(cyl(clamp(R * 0.1, 0.014, 0.028), (mechY - hubTop) * 0.55, plastic, 0, hubTop, 0, { seg: 18 }));          // capa do pistão
    g.add(cyl(clamp(R * 0.06, 0.008, 0.017), mechY - hubTop, mat.chrome(), 0, hubTop, 0, { seg: 14 }));             // pistão

    // encosto alto, levemente reclinado para trás
    const padW = Math.min(w * 0.2, clamp(w * 0.09, 0.025, 0.06)), sw = w - 2 * padW - Math.min(0.012, w * 0.03);
    const backT = Math.min(d * 0.2, clamp(d * 0.11, 0.03, 0.075));
    const rec = clamp((d * 0.22) / Math.max(0.1, h * 0.5), 0.02, 0.13), sin = Math.sin(rec), cos = Math.cos(rec);   // reclinação: a que couber na profundidade
    const yB = seatTop + clamp(h * 0.04, 0.02, 0.06);            // onde o encosto começa
    const backH = (h - yB - 1.025 * backT * sin) / cos, bw = sw * 0.92;
    const yc = h - (backH / 2) * cos - 0.5 * backT * sin, zc = -d / 2 + (backH / 2) * sin + 0.525 * backT * cos + 0.003;
    const back = grp(rbox(bw, backH, backT, cover, 0, -backH / 2, 0, backT * 0.45));
    if (gamer) {                                                 // abas laterais e almofadas de cabeça e lombar na cor de destaque
      for (const s of [-1, 1]) back.add(rbox(bw * 0.17, backH * 0.9, backT * 1.25, accent, s * (bw / 2 - bw * 0.085 + 0.002), -backH * 0.45, backT * 0.1, backT * 0.4));
      back.add(rbox(bw * 0.5, backH * 0.17, backT * 0.55, accent, 0, backH * 0.24, backT * 0.5, backT * 0.22));
      back.add(rbox(bw * 0.52, backH * 0.2, backT * 0.6, accent, 0, -backH * 0.42, backT * 0.5, backT * 0.25));
    } else {
      back.add(rbox(bw * 0.7, backH * 0.72, backT * 0.4, accent, 0, -backH * 0.36, backT * 0.36, backT * 0.18));   // painel central
    }
    back.position.set(0, yc, zc);
    back.rotation.x = -rec;
    g.add(back);

    // assento
    const zSeatBack = zc + (backH / 2) * sin - backT * 0.2;
    const sd = Math.max(0.02, Math.min(clamp(d * 0.78, 0.12, 0.52), d / 2 - 0.012 - zSeatBack)), zs = zSeatBack + sd / 2;
    g.add(rbox(Math.min(0.22, sw * 0.5), seatBase - 0.008 - mechY, Math.min(0.24, sd * 0.55), plastic, 0, mechY, zs * 0.5, 0.008));   // mecanismo
    g.add(rbox(sw * 0.92, 0.02, sd * 0.92, plastic, 0, seatBase - 0.008, zs, 0.01));                               // casco
    g.add(rbox(sw, seatT, sd, cover, 0, seatBase, zs, seatT * 0.42));                                              // almofada
    if (gamer) for (const s of [-1, 1]) g.add(rbox(sw * 0.15, seatT * 1.12, sd * 0.96, accent, s * (sw / 2 - sw * 0.075 + 0.002), seatBase + 0.002, zs, seatT * 0.4));

    // a haste que liga o assento ao encosto, por trás
    const rear = (ly, gapZ) => [0, yc + ly * cos - (backT / 2 + gapZ) * sin, zc - ly * sin - (backT / 2 + gapZ) * cos];
    const p2 = rear(-backH * 0.38, 0.012), bend = Math.min(0.04, sd * 0.12), yM = mechY + 0.01;
    g.add(tube([[0, yM, zs * 0.3], [0, yM, p2[2] + bend], [0, yM + bend * 0.6, p2[2] + bend * 0.15], p2, rear(-backH * 0.05, 0.004)],
      clamp(R * 0.045, 0.006, 0.014), plastic, { seg: 28 }));

    if (has(text, 'sem braco')) return g;                        // "cadeira sem braços"
    const armY = seatTop + clamp(h * 0.19, 0.08, 0.22), padT = clamp(h * 0.026, 0.012, 0.03);
    const padL = sd * 0.58, ax = w / 2 - padW / 2, az = zs - sd * 0.06, barY = seatBase - 0.024;
    g.add(box(2 * ax, 0.016, Math.min(0.05, padL * 0.3), plastic, 0, barY, az));                                   // travessa sob o assento
    for (const s of [-1, 1]) {                                   // braços: haste e apoio
      g.add(rbox(padW * 0.5, armY - barY, Math.min(0.05, padL * 0.3), plastic, s * ax, barY, az, 0.006));
      g.add(rbox(padW, padT, padL, mat.rubber('#232427'), s * ax, armY, az + padL * 0.08, padT * 0.45));
    }
    return g;
  },

  computador(it) {
    const { w, d, h } = it;
    const frame = mat.plastic('#17181b', 0.4), silver = mat.metal(it.color || '#c2c5ca', 0.3), keys = mat.plastic(it.color2 || '#2b2d31', 0.55);
    const g = grp();
    const pt = Math.min(d * 0.3, clamp(d * 0.11, 0.01, 0.03));   // espessura do monitor
    const gapY = Math.min(h * 0.4, clamp(h * 0.22, 0.03, 0.13)), ph = h - gapY;   // vão sob a tela; altura do painel
    const zp = -d / 2 + Math.min(d * 0.4, clamp(d * 0.22, 0.02, 0.07));   // o painel fica atrás; teclado e mouse na frente
    const bezel = clamp(w * 0.012, 0.004, 0.012);
    g.add(rbox(w, ph, pt, frame, 0, gapY, zp, 0.008));                                                             // monitor
    g.add(decal(tag(box(w - 2 * bezel, ph - 3.5 * bezel, 0.003, mat.screen(), 0, gapY + 2.5 * bezel, zp + pt / 2 + 0.0005), 'screen')));
    const bd = Math.min(d * 0.8, clamp(d * 0.5, 0.05, 0.2)), neck = Math.min(0.014, pt * 0.7);
    g.add(rbox(clamp(w * 0.36, 0.1, 0.26), 0.01, bd, silver, 0, 0, -d / 2 + bd / 2, 0.005));                        // pé
    g.add(box(clamp(w * 0.09, 0.025, 0.06), gapY + ph * 0.4, neck, silver, 0, 0.008, zp - pt / 2 - neck / 2 + 0.002));   // haste

    const kd = Math.min(0.14, d * 0.42), kw = Math.min(0.44, w * 0.62), kt = Math.min(h * 0.1, clamp(h * 0.03, 0.008, 0.016));
    const kx = -w * 0.06, kz = d / 2 - kd / 2 - 0.004;
    g.add(rbox(kw, kt, kd, silver, kx, 0, kz, 0.004));                                                             // teclado
    keyRows(g, kw - 0.012, kd - 0.01, kd > 0.085 ? 5 : 4, keys, silver, kx, kt, kz, 0.003);
    const mr = clamp(w * 0.05, 0.016, 0.032), padW = w / 2 - (kx + kw / 2) - 0.014, padD = Math.min(d * 0.62, 0.2);
    if (padW > mr * 2.2) {
      const mx = kx + kw / 2 + 0.008 + padW / 2, mz = d / 2 - padD / 2 - 0.003;
      g.add(decal(slab(padW, padD, 0.003, mat.rubber('#26282c'), mx, 0, mz, 0.004)));                              // mouse pad
      g.add(ball(mr, mat.plastic('#f1f0ec', 0.35), mx, 0.003 + mr * 0.5, mz + padD * 0.08, { seg: 18, sy: 0.5, sz: Math.min(1.6, (padD * 0.42) / mr) }));   // mouse
    }
    return g;
  },

  notebook(it) {
    const { w, d, h, rnd } = it;
    const shell = it.color || pick(rnd, ['#c5c8cc', '#b1b5ba', '#d9cbbb', '#8b8f95']);
    const alu = mat.metal(shell, 0.32), dark = mat.plastic(it.color2 || '#1b1c1f', 0.6);
    const g = grp();
    const bt = clamp(h * 0.07, 0.006, 0.018), lt = clamp(h * 0.03, 0.003, 0.008);   // espessura da base e da tampa
    /** Inclinação em que tampa e base do mesmo tamanho ocupam `share` da altura da caixa. */
    const fit = (share) => 2 * Math.atan2(d - lt, share * h - bt) - Math.PI / 2;
    const a = clamp(fit(1), Math.min(0.26, Math.max(0.05, fit(0.8))), 0.5);         // tela uns 15° além do prumo, se a caixa deixar
    const L = Math.min((h - bt) / Math.cos(a), Math.max((d - lt * Math.cos(a)) / (1 + Math.sin(a)), (0.8 * h - bt) / Math.cos(a)));   // altura da tampa
    const bd = Math.max(d * 0.4, d - L * Math.sin(a) - lt * Math.cos(a));           // profundidade da base
    const zh = d / 2 - bd;                                                          // dobradiça = fundo da base
    g.add(rbox(w, bt, bd, alu, 0, 0, d / 2 - bd / 2, Math.min(0.006, bt * 0.4)));                                  // base
    keyRows(g, w * 0.86, bd * 0.46, 4, dark, alu, 0, bt, zh + bd * 0.3, 0.0015);                                    // teclado
    g.add(decal(box(w * 0.3, 0.0008, bd * 0.26, mat.metal(shade(shell, 0.88), 0.25), 0, bt, d / 2 - bd * 0.2)));   // trackpad
    g.add(rod('x', Math.min(0.006, bt * 0.5), w * 0.8, dark, 0, bt, zh + 0.002, { seg: 10 }));                     // dobradiça

    const bezel = clamp(w * 0.025, 0.004, 0.01);
    const lid = grp(rbox(w, L, lt, alu, 0, 0, -lt / 2, lt * 0.45));                                                // tampa, com a tela por dentro
    lid.add(decal(tag(box(w - 2 * bezel, L - 2.6 * bezel, 0.0012, mat.screen(), 0, bezel * 1.4, 0.0006), 'screen')));
    lid.add(decal(rod('z', Math.min(0.02, L * 0.08), 0.0008, mat.metal(shade(shell, 1.25), 0.15), 0, L * 0.52, -lt - 0.0003, { seg: 20 })));   // marca na tampa
    lid.position.set(0, bt, zh);
    lid.rotation.x = -a;
    g.add(lid);
    return g;
  },

  impressora(it) {
    const { w, d, h } = it;
    const base = it.color || '#eceae4';
    const body = mat.plastic(base, 0.45), lidMat = mat.plastic(it.color2 || '#3a3d43', 0.4), dark = mat.plastic('#16171a', 0.55);
    const g = grp();
    const trayOut = clamp(d * 0.2, 0.02, 0.09);                  // quanto a bandeja de saída passa do corpo
    const bd = d - trayOut, zb = -d / 2 + bd / 2, zf = -d / 2 + bd;   // o corpo e a face da frente dele
    const lidH = clamp(h * 0.2, 0.01, 0.05), bh = h - lidH;
    g.add(rbox(w, bh, bd, body, 0, 0, zb, Math.min(0.02, bh * 0.18)));                                             // corpo
    g.add(rbox(w - 0.014, lidH + 0.008, bd - 0.014, lidMat, 0, bh - 0.008, zb, Math.min(0.012, lidH * 0.45)));     // tampa do scanner
    g.add(decal(box(w * 0.2, lidH * 0.3, 0.003, dark, 0, bh + lidH * 0.12, zf - 0.007)));                          // pega da tampa

    const sw = w * 0.7, sy = bh * 0.16, sh = bh * 0.3, tt = Math.min(0.008, sh * 0.2);   // boca de saída do papel
    const tl = trayOut + bd * 0.15, pw = Math.min(0.21, sw * 0.8);
    g.add(decal(box(sw, sh, 0.004, dark, 0, sy, zf - 0.0012)));
    g.add(slab(sw * 0.94, tl, tt, mat.plastic(shade(base, 0.8), 0.5), 0, sy + 0.003, zf + trayOut - tl / 2, 0.003));   // bandeja
    g.add(box(pw, 0.002, tl * 0.9, mat.paint('#ffffff', 0.6), 0, sy + 0.003 + tt, zf + trayOut - tl * 0.45 - 0.006));  // folha impressa

    const px = -w * 0.25, py = bh * 0.56, ph = bh * 0.26, pw2 = w * 0.36, br = Math.min(0.006, ph * 0.16);   // painel
    g.add(decal(rbox(pw2, ph, 0.004, dark, px, py, zf - 0.0005, 0.002)));
    g.add(decal(tag(box(pw2 * 0.4, ph * 0.62, 0.001, mat.screen(), px - pw2 * 0.24, py + ph * 0.19, zf + 0.002), 'screen')));
    const button = mat.plastic('#d8d8d4', 0.4);
    for (let i = 0; i < 3; i++) g.add(decal(rod('z', br, 0.003, button, px + pw2 * (0.08 + i * 0.13), py + ph * 0.5, zf + 0.0025, { seg: 10 })));
    g.add(decal(rod('z', br * 0.6, 0.003, mat.glow('#7dffb0', 0.5), px + pw2 * 0.43, py + ph * 0.5, zf + 0.0025, { seg: 8 })));   // luz de ligada
    return g;
  },

  ar_condicionado(it) {
    const { w, d, h } = it;
    const white = mat.plastic(it.color || '#f4f3ef', 0.4), dark = mat.plastic('#23252a', 0.6);
    const g = grp();
    // perfil de split: costas retas na parede, topo reto, frente que desce e vira um "nariz" curvo embaixo
    const a = d / 2, b = Math.min(h * 0.42, a * 2.2), rt = Math.min(d * 0.2, h * 0.14);   // semi-eixos do nariz; raio do canto de cima
    g.add(box(w, h, a, white, 0, 0, -a / 2));                                                                      // metade de trás
    g.add(barrel(a, b, w, white, 0, b, 0));                                                                        // nariz
    g.add(box(w, h - rt - b, a, white, 0, b, a / 2));                                                              // frente
    g.add(box(w, rt, a - rt, white, 0, h - rt, (a - rt) / 2));                                                     // topo
    g.add(rod('x', rt, w, white, 0, h - rt, a - rt, { seg: 24 }));                                                 // canto de cima arredondado

    /** Uma lâmina deitada sobre o nariz, tangente à curva no ângulo `deg` (0 = frente, 90 = embaixo). */
    const strip = (deg, len, thick, off, material, extra = 0) => {
      const t = (deg * Math.PI) / 180, nz = b * Math.cos(t), ny = -a * Math.sin(t), nn = Math.hypot(nz, ny);
      const m = box(w * 0.86, thick, len, material, 0, 0, 0);
      m.position.set(0, b - b * Math.sin(t) + (ny / nn) * off, a * Math.cos(t) + (nz / nn) * off);
      m.rotation.x = extra - Math.atan2(b * Math.cos(t), a * Math.sin(t));
      return m;
    };
    const arc = (Math.PI / 2) * Math.sqrt((a * a + b * b) / 2), lift = Math.min(0.007, b * 0.06);
    for (const deg of [38, 52, 66]) g.add(decal(strip(deg, arc * 0.17, 0.004, -0.0008, dark)));                    // saída de ar
    g.add(strip(52, arc * 0.2, 0.005, 0.0037 + lift, white, 0.18));                                                // aleta entreaberta

    const gz = -d * 0.14, gd = d * 0.4;                          // entrada de ar em cima (é o que se vê na maquete, do alto)
    g.add(decal(box(w * 0.86, 0.002, gd, dark, 0, h - 0.0012, gz)));
    for (let i = 0; i < 4; i++) g.add(decal(box(w * 0.86, 0.003, gd * 0.09, white, 0, h - 0.0012, gz - gd / 2 + (gd * (i + 1)) / 5)));
    const fy = b + (h - rt - b) * 0.5, dw = clamp(w * 0.06, 0.02, 0.055), dx = w * 0.36;   // meio da parte reta da frente; visor à direita
    g.add(decal(box(w * 0.97, 0.0016, 0.001, mat.plastic('#c9c8c2', 0.5), 0, b - 0.0008, a + 0.0002)));            // junta do painel
    g.add(decal(rbox(dw, dw * 0.42, 0.002, mat.plastic('#111215', 0.25), dx, fy - dw * 0.21, a + 0.0004, 0.002)));  // visor
    g.add(decal(box(dw * 0.45, dw * 0.16, 0.0006, mat.glow('#dff3ff', 0.5), dx - dw * 0.1, fy - dw * 0.08, a + 0.0017)));   // temperatura
    g.add(decal(box(dw * 0.08, dw * 0.08, 0.0006, mat.glow('#7dffb0', 0.5), dx + dw * 0.32, fy - dw * 0.04, a + 0.0017)));  // luz de ligado
    g.add(decal(rbox(w * 0.07, w * 0.014, 0.0016, mat.chrome(), 0, fy - w * 0.007, a + 0.0006, 0.001)));           // marca
    return g;
  },

  cabideiro(it) {
    const { w, d, h, rnd } = it;
    const base = it.color || (has(clues(it), 'madeira') ? OAK : GRAPHITE);
    const frame = woody(base) ? mat.wood(base) : mat.metal(base, 0.4), shelfMat = woody(base) ? frame : mat.wood(OAK);
    const hook = mat.metal('#c9ccd1', 0.3);
    const g = grp();
    const r = Math.min(w * 0.05, d * 0.1, h * 0.03, clamp(w * 0.013, 0.008, 0.016));   // raio do tubo
    const wheel = Math.min(h * 0.1, d * 0.2, clamp(h * 0.016, 0.012, 0.028));
    const footY = wheel * 2 + r, railY = h - r - clamp(h * 0.014, 0.012, 0.024);   // eixo dos pés e da barra de cima
    const x0 = w / 2 - Math.max(r, wheel), c = Math.min(0.07, w * 0.09);
    g.add(tube([[-x0, footY, 0], [-x0, railY - c, 0], [-x0 + c * 0.3, railY - c * 0.3, 0], [-x0 + c, railY, 0],
      [x0 - c, railY, 0], [x0 - c * 0.3, railY - c * 0.3, 0], [x0, railY - c, 0], [x0, footY, 0]], r, frame, { seg: 96 }));   // pórtico
    for (const s of [-1, 1]) {
      g.add(rod('z', r, d - 0.004, frame, s * x0, footY, 0));                                                      // pés
      for (const sz of [-1, 1]) g.add(rod('z', wheel, wheel * 0.8, mat.rubber(), s * x0, wheel, sz * (d / 2 - wheel * 0.4 - 0.004), { seg: 16 }));   // rodízios
    }
    const shelfY = footY + r - 0.003, shelfT = clamp(h * 0.011, 0.01, 0.02), sy = shelfY + shelfT;
    g.add(slab(2 * x0, d * 0.78, shelfT, shelfMat, 0, shelfY, 0, 0.006));                                          // prateleira de baixo

    const bw = clamp(w * 0.3, 0.12, 0.36), bh = clamp(h * 0.09, 0.06, 0.17), bdp = d * 0.56;   // caixa organizadora
    g.add(rbox(bw, bh, bdp, mat.fabric('#b9a88f'), -w * 0.24, sy, 0, 0.012));
    g.add(rbox(bw + 0.008, bh * 0.22, bdp + 0.008, mat.fabric('#8c7d68'), -w * 0.24, sy + bh * 0.8, 0, 0.008));       // tampa
    const sl = Math.min(0.26, d * 0.6), sw = sl * 0.36;          // sapatos (comprimento e largura)
    for (const fx of w >= 0.95 ? [0.1, 0.31] : w >= 0.6 ? [0.22] : []) {
      const color = pick(rnd, ['#3a3b3e', '#b5523b', '#2f3e55', '#c9a473']);
      for (const s of [-1, 1]) {
        const x = w * fx + s * sw * 0.58, ur = sw * 0.47;
        g.add(box(sw, sl * 0.07, sl, mat.rubber('#f1efe9'), x, sy, 0));                                            // sola
        g.add(ball(ur, mat.fabric(color), x, sy + sl * 0.2, -sl * 0.02, { seg: 14, sy: (sl * 0.17) / ur, sz: (sl * 0.47) / ur }));   // cabedal
        const mouth = cyl(sw * 0.3, 0.004, mat.basic('#1c1a19', 0.9), x, sy + sl * 0.352, -sl * 0.2, { seg: 14 });  // boca do tênis
        mouth.rotation.x = -0.15;
        g.add(mouth);
      }
    }

    // as roupas penduradas, cada uma no seu cabide: um torneado achatado dá o corpo macio da peça; as mangas são gomos soltos
    const count = clamp(Math.round(w / 0.19), 2, 6), span = 2 * (x0 - c - 0.05), step = span / count;
    const W = Math.min(0.42, d * 0.8);                           // largura de ombros
    const hookR = r + 0.007, neckY = railY - 0.004 - hookR - Math.max(0.02, h * 0.018);
    const maxL = neckY - (sy + bh * 1.02 + 0.05), scale = clamp(h / 1.6, 0.5, 1.2);
    // perfis [raio × W, altura × comprimento], de baixo para cima; `sleeve` = comprimento da manga (fração do comprimento)
    const cuts = {
      camisa: { len: 0.66, thick: 0.05, sleeve: 0.3, body: [[0, -1], [0.36, -1], [0.37, -0.55], [0.39, -0.3], [0.47, -0.13], [0.44, -0.07], [0.17, -0.015], [0.12, 0], [0, 0]] },
      vestido: { len: 1.02, thick: 0.045, sleeve: 0, body: [[0, -1], [0.5, -1], [0.41, -0.62], [0.26, -0.34], [0.33, -0.2], [0.36, -0.08], [0.13, -0.012], [0.1, 0], [0, 0]] },
      casaco: { len: 0.86, thick: 0.075, sleeve: 0.62, body: [[0, -1], [0.4, -1], [0.41, -0.5], [0.42, -0.28], [0.5, -0.12], [0.46, -0.06], [0.18, -0.012], [0.13, 0], [0, 0]] },
    };
    const first = Math.floor(rnd() * CLOTHES.length);
    for (let i = 0; i < count && maxL > 0.08 && step > 0.03; i++) {   // (numa arara minúscula não cabe roupa)
      const cut = cuts[pick(rnd, ['camisa', 'camisa', 'vestido', 'casaco'])];
      const cloth = mat.fabric(it.color2 && i % 3 === 1 ? it.color2 : CLOTHES[(first + i * 3) % CLOTHES.length]);
      const len = Math.min(maxL, cut.len * scale * (0.92 + rnd() * 0.16)), thick = Math.min(cut.thick, step * 0.55);
      const wide = Math.max(...cut.body.map((p) => p[0]));       // o raio dos ombros
      const body = lathe(cut.body.map(([pr, py]) => [pr * W, py * len]), cloth, 0, neckY, 0, 18);
      body.scale.x = thick / (2 * wide * W);                     // achatada: larga nos ombros (Z), fina de frente (X)
      const piece = grp(body);
      if (cut.sleeve) {
        const rs = W * 0.085, half = (len * cut.sleeve) / 2;
        for (const s of [-1, 1]) {
          const arm = ball(rs, cloth, 0, neckY - len * 0.1 - half, s * W * (wide - 0.03), { seg: 12, sx: (thick * 0.42) / rs, sy: half / rs });
          arm.rotation.x = -s * 0.07;                            // caem um pouco abertas
          piece.add(arm);
        }
      }
      const ring = torus(hookR, 0.003, hook, 0, railY - 0.004, 0, { upright: true, seg: 20 });
      ring.rotation.y = Math.PI / 2;                             // o gancho abraça a barra
      piece.add(ring, cyl(0.003, railY - 0.004 - hookR - neckY + 0.012, hook, 0, neckY - 0.01, 0, { seg: 8 }));
      g.add(at(piece, -span / 2 + step * (i + 0.5) + (rnd() - 0.5) * step * 0.25, 0, 0, (rnd() - 0.5) * 0.3));
    }
    return g;
  },

  bau(it) {
    const { w, d, h } = it;
    const base = it.color || WALNUT;
    const wood = finish(base), strap = mat.leather(it.color2 || shade(base, woody(base) ? 0.42 : 0.55)), brass = mat.metal(BRASS, 0.32);
    const g = grp();
    const m = Math.min(0.01, d * 0.02);                          // folga para cintas, fecho e alças caberem na caixa
    const bw = w - 2 * m, bdp = d - 2 * m, proud = m * 0.3;
    const foot = Math.min(h * 0.1, clamp(h * 0.05, 0.01, 0.03));
    const rise = Math.min(h * 0.3, bdp * 0.5), rim = Math.min(h * 0.2, clamp(h * 0.1, 0.015, 0.06));   // flecha da tampa abaulada; aro reto dela
    const lidY = h - rise, bodyTop = lidY - rim - 0.003;         // onde a tampa começa a curvar; onde ela fecha sobre o corpo
    const footR = Math.min(bw * 0.2, bdp * 0.2, clamp(w * 0.03, 0.015, 0.03));
    g.add(legs(bw, bdp, foot, finish(shade(base, 0.6)), { square: true, r: footR, inset: Math.min(0.008, bdp * 0.03) }));
    g.add(rbox(bw, bodyTop - foot, bdp, wood, 0, foot, 0, 0.012));                                                 // corpo
    g.add(decal(box(bw - 0.006, 0.006, bdp - 0.006, gapMat(base), 0, bodyTop - 0.002, 0)));                        // fresta da tampa
    g.add(rbox(bw, rim, bdp, wood, 0, bodyTop + 0.003, 0, 0.012));                                                 // aro da tampa
    g.add(barrel(bdp / 2 - 0.002, rise - proud, bw - 0.006, wood, 0, lidY, 0));                                    // tampa abaulada
    for (const sz of [-1, 1]) for (const k of [1, 2]) {          // juntas das tábuas, na frente e atrás
      g.add(decal(box(bw - 0.03, 0.003, 0.001, finish(shade(base, 0.5)), 0, foot + ((bodyTop - foot) * k) / 3, sz * (bdp / 2 + 0.0003))));
    }

    const sw = Math.min(w * 0.12, clamp(w * 0.05, 0.02, 0.055)), bandY = foot + Math.min(0.004, h * 0.01);
    const band = (x, width) => {                                 // cinta: dá a volta na tampa e desce pela frente e por trás
      g.add(barrel(bdp / 2 + proud, rise, width, strap, x, lidY, 0));
      for (const sz of [-1, 1]) g.add(box(width, lidY - bandY, proud, strap, x, bandY, sz * (bdp / 2 + proud / 2)));
    };
    for (const s of [-1, 1]) {
      band(s * bw * 0.27, sw);
      band(s * (bw / 2 - sw * 0.3 - 0.002), sw * 0.6);
      g.add(rbox(sw + 0.014, sw * 0.6, m * 0.5, brass, s * bw * 0.27, bodyTop - sw * 1.1, bdp / 2 + proud + m * 0.25, 0.003));   // fivela
      const hy = foot + (bodyTop - foot) * 0.68, hz = Math.min(0.06, bdp * 0.16), bx = bw / 2 + m * 0.5;           // alça de couro na lateral
      g.add(tube([[s * (bw / 2 - 0.004), hy, -hz], [s * bx, hy - 0.012, -hz * 0.6], [s * bx, hy - 0.02, 0], [s * bx, hy - 0.012, hz * 0.6], [s * (bw / 2 - 0.004), hy, hz]],
        Math.min(0.004, m * 0.4), strap, { seg: 20 }));
    }
    const lw = Math.min((bodyTop - foot) * 0.45, clamp(w * 0.06, 0.025, 0.06));   // fecho de latão no meio
    g.add(rbox(lw, lw, m * 0.4, brass, 0, bodyTop - lw * 1.15, bdp / 2 + m * 0.2, 0.004));
    g.add(rbox(lw * 0.6, lw * 1.3, m * 0.4, brass, 0, bodyTop - lw * 0.55, bdp / 2 + m * 0.6, 0.004));
    return g;
  },

  brinquedos(it) {
    const { w, d, h, rnd } = it;
    const base = it.color || '#d9bc8e';
    const wall = finish(base);
    const g = grp();
    const u = Math.min(w / 0.7, d / 0.45, h / 0.45, 1.6);        // os brinquedos crescem (e encolhem) com a caixa
    const t = Math.min(w * 0.15, d * 0.15, clamp(w * 0.03, 0.01, 0.022));   // espessura das paredes
    const bh = Math.max(h * 0.62, h - 0.2 * u);                  // altura da caixa (os brinquedos passam da borda)
    const zFront = d / 2 - 0.004, zMid = -0.002;                 // a frente recua um nada: sobra lugar para a estrela
    g.add(rbox(w, bh, t, wall, 0, 0, zFront - t / 2, 0.006), rbox(w, bh, t, wall, 0, 0, -d / 2 + t / 2, 0.006));
    for (const s of [-1, 1]) {
      g.add(rbox(t, bh, d - 2 * t, wall, s * (w / 2 - t / 2), 0, zMid, 0.006));
      g.add(decal(box(t + 0.002, bh * 0.1, Math.min(0.12, d * 0.3), gapMat(base), s * (w / 2 - t / 2), bh * 0.74, zMid)));   // pega recortada
    }
    g.add(box(w - 2 * t, 0.012, d - 2 * t, finish(shade(base, 0.72)), 0, 0.004, zMid));                            // fundo
    const yF = bh * 0.82;                                        // uma mantinha enche a caixa; os brinquedos ficam por cima
    g.add(rbox(w - 2 * t - 0.004, yF - bh * 0.3, d - 2 * t - 0.008, mat.fabric('#e3d9c8'), 0, bh * 0.3, zMid, 0.03));
    const starColor = it.color2 || (woody(base) ? pick(rnd, ['#d9463e', '#3f7fc4', '#5aa469']) : '#fff7e6');
    g.add(decal(extrude(starPoints(Math.min(bh * 0.26, w * 0.13)), 0.004, mat.paint(starColor, 0.5), 0, bh * 0.5, zFront + 0.002)));

    const ix = w / 2 - t, iz = d / 2 - t;
    const toy = (color) => mat.plastic(color, 0.38);
    const ts = Math.min(0.3 * u, h * 0.6);                       // ursinho sentado num canto, a cabeça acima da borda
    g.add(at(teddy(ts), -ix * 0.5, Math.min(yF, h - ts - 0.004), -iz * 0.25, 0.3));
    g.add(ball(0.085 * u, toy(TOYS[0]), ix * 0.5, yF + 0.076 * u, -iz * 0.25));                                    // bolas
    g.add(ball(0.06 * u, toy(TOYS[1]), ix * 0.1, yF + 0.055 * u, iz * 0.54, { seg: 20 }));
    g.add(ball(0.045 * u, toy(TOYS[2]), ix * 0.76, yF + 0.04 * u, iz * 0.6, { seg: 18 }));
    const rx = 0, rz = -iz * 0.56, ry = yF;                      // torre de argolas
    g.add(cyl(0.012 * u, 0.115 * u, toy('#f4efe2'), rx, ry, rz, { seg: 12 }), ball(0.018 * u, toy(TOYS[0]), rx, ry + 0.122 * u, rz, { seg: 12 }));
    [[0.05, TOYS[2]], [0.042, TOYS[3]], [0.034, TOYS[1]]].forEach(([R, color], i) => {
      g.add(torus(R * u, 0.014 * u, toy(color), rx, ry + (0.016 + i * 0.027) * u, rz, { seg: 24 }));
    });
    const car = toyCar(0.13 * u, TOYS[4]);                       // carrinho escalando a pilha
    car.position.set(-ix * 0.58, yF + 0.035 * u, iz * 0.55);
    car.rotation.set(0, 0.45, 0.28);
    g.add(car);
    const blocks = [[0.42, 0.42, 0.03, 3], [-0.18, 0.1, 0.03, 5], [0.84, -0.7, 0.03, 1], [-0.84, -0.72, 0.03, 0], [-0.86, 0.08, 0.03, 2], [0.42, 0.42, 0.098, 4]];
    const extra = clamp(Math.round((w * d) / (0.315 * u * u) - 1) * 3, 0, 9);   // caixa maior que os brinquedos: mais blocos
    for (let i = 0; i < extra; i++) blocks.push([(rnd() - 0.5) * 1.6, (rnd() - 0.5) * 1.3, 0.03, Math.floor(rnd() * TOYS.length)]);
    for (const [fx, fz, up, color] of blocks) {                  // blocos de montar
      const cube = rbox(0.07 * u, 0.07 * u, 0.07 * u, toy(TOYS[color]), 0, 0, 0, 0.008 * u);
      cube.position.set(ix * fx * 0.86, yF + up * u, iz * fz * 0.8);
      cube.rotation.set((rnd() - 0.5) * 0.5, rnd() * Math.PI, (rnd() - 0.5) * 0.5);
      g.add(cube);
    }
    return g;
  },

  prateleira(it) {
    const { w, d, h, rnd } = it;
    const base = it.color || OAK;
    const board = finish(base), metal = mat.metal(it.color2 || GRAPHITE, 0.45);
    const g = grp();
    const bt = h * 0.6, by = h - bt;                             // a tábua em cima; os suportes cabem embaixo dela, dentro da caixa
    g.add(slab(w, d, bt, board, 0, by, 0, Math.min(0.006, bt * 0.3)));
    const n = w > 1.5 ? 3 : 2, sw = clamp(w * 0.025, 0.01, 0.024);
    for (let i = 0; i < n; i++) {
      const x = -w * 0.36 + (w * 0.72 * i) / (n - 1);
      g.add(box(sw, by + 0.002, d * 0.84, metal, x, 0, -d * 0.08));                                                // braço do suporte
      g.add(box(sw * 1.6, by + 0.002, 0.004, metal, x, 0, -d / 2 + 0.002));                                        // chapa na parede
    }

    // o que mora em cima: livros em pé, um vasinho, livros deitados, um porta-retrato
    const y0 = h, zBack = -d / 2 + 0.012, cap = 0.235, end = w / 2 - Math.min(0.04, w * 0.06);
    let x = -w / 2 + Math.min(0.04, w * 0.06);
    const bookRow = (count) => {
      for (let i = 0; i < count; i++) {
        const bw = 0.02 + rnd() * 0.022, bh = cap * (0.66 + rnd() * 0.34), bd = Math.min(d * 0.8, 0.13 + rnd() * 0.045);
        const book = box(bw, bh, bd, mat.basic(pick(rnd, BOOKS), 0.75), x + bw / 2, y0, zBack + bd / 2);
        if (i === count - 1 && count > 2) {                      // o último encosta nos outros
          const lean = 0.2, half = (bw / 2) * Math.cos(lean) + (bh / 2) * Math.sin(lean);
          if (x + half * 2 > end) break;
          book.rotation.z = lean;
          book.position.set(x + half, y0 + (bw / 2) * Math.sin(lean) + (bh / 2) * Math.cos(lean), zBack + bd / 2);
          x += half * 2;
        } else {
          if (x + bw > end) break;
          x += bw + 0.0015;
        }
        g.add(book);
      }
      x += 0.025;
    };
    const plant = () => {
      const r = Math.min(0.045, d * 0.24);
      if (x + r * 2.4 > end) return;
      const cx = x + r * 1.2, cz = -d * 0.06, py = y0 + r * 1.5;
      g.add(cyl(r * 0.78, r * 1.5, mat.ceramic(pick(rnd, ['#f3efe8', '#d9a48a', '#8fa3a8'])), cx, y0, cz, { rTop: r, seg: 20 }));   // vaso
      g.add(cyl(r * 0.9, 0.004, mat.basic('#3a2c22', 0.95), cx, py - 0.003, cz, { seg: 16 }));                     // terra
      for (let i = 0; i < 6; i++) {
        const a = (i / 6) * Math.PI * 2 + rnd(), far = i < 5 ? r * 0.55 : 0;
        const leaf = mat.leaf(shade('#4f8a4b', 0.85 + rnd() * 0.4)), ly = py + r * (0.45 + rnd() * 0.5 + (i < 5 ? 0 : 0.5));
        g.add(ball(r * 0.42, leaf, cx + Math.cos(a) * far, ly, cz + Math.sin(a) * far, { seg: 10, sy: 1.6, sx: 0.85, sz: 0.85 }));
      }
      x += r * 2.4 + 0.025;
    };
    const stack = () => {
      const bw = 0.19 + rnd() * 0.03;
      if (x + bw > end) return;
      let y = y0;
      const count = 2 + Math.floor(rnd() * 2);
      for (let i = 0; i < count; i++) {
        const bt2 = 0.022 + rnd() * 0.016;
        const book = box(bw * (1 - i * 0.06), bt2, Math.min(d * 0.74, 0.14 * (1 - i * 0.05)), mat.basic(pick(rnd, BOOKS), 0.75), x + bw / 2, y, 0);
        book.rotation.y = (rnd() - 0.5) * 0.22;
        g.add(book);
        y += bt2;
      }
      g.add(ball(0.03, mat.ceramic(pick(rnd, ['#7fa7b8', '#e5c04b', '#f3efe8'])), x + bw / 2, y + 0.03, 0, { seg: 16 }));   // um enfeite em cima
      x += bw + 0.025;
    };
    const picture = () => {
      const fw = 0.1 + rnd() * 0.03, fh = fw * 1.3;
      if (x + fw > end || d < 0.1) return;
      const frame = grp(rbox(fw, fh, 0.012, mat.wood('#3b2c22'), 0, 0, 0, 0.004),
        box(fw - 0.024, fh - 0.024, 0.002, mat.paint(pick(rnd, ['#dfe8ee', '#f0e6d2', '#d9c9b8']), 0.5), 0, 0.012, 0.0065));
      frame.position.set(x + fw / 2, y0, zBack + 0.034);
      frame.rotation.x = -0.16;                                  // recostado na parede
      g.add(frame);
      x += fw + 0.025;
    };
    const books = () => bookRow(clamp(Math.round(w * 6.5), 3, 9));
    for (const step of rnd() < 0.5 ? [books, plant, stack, picture] : [plant, books, picture, stack]) step();
    if (end - x > 0.2) bookRow(3 + Math.floor(rnd() * 3));       // prateleira comprida: mais uns livros no fim
    return g;
  },
};
