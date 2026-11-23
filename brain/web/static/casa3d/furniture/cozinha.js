/* Casa 3D — móveis da cozinha: eletrodomésticos e utilidades (fogão, cooktop, torre quente, micro-ondas, geladeira, freezer,
 * coifa, lava-louças, bebedouro, lixeira e os pequenos de bancada). O contrato dos construtores está no topo de estar.js.
 *
 * Linha branca é quase toda "caixa": o que faz cada aparelho ser reconhecido são as portas com fresta, os puxadores, os vidros
 * pretos, os botões e as bocas. Por isso tudo o que sai da frente (porta, puxador, botão) é descontado da profundidade do
 * corpo: o aparelho inteiro, puxador incluído, cabe na caixa w × d × h.
 *
 * O cooktop e a torre quente são marcenaria: usam as mesmas medidas, frestas e puxadores dos gabinetes de jantar.js (bancada,
 * armário), para emendarem com os vizinhos como um jogo só.
 */
import { THREE, at, ball, box, cyl, extrude, grp, lathe, legs, mat, mix, rbox, shade, shadow, tag, torus, tube } from '../kit.js';

const INOX = '#b9bcc0';
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

/** O que o item diz de si (rótulo, detalhes e material), em minúsculas e sem acento: é onde ficam as pistas de variante. */
function hint(it) {
  return `${it.label || ''} ${it.details || ''} ${it.material || ''}`.toLowerCase().normalize('NFD').replace(/\p{M}/gu, '');
}

/** Matiz, saturação e luminosidade como o olho vê (sRGB). */
function hsl(color) {
  const out = { h: 0, s: 0, l: 0 };
  new THREE.Color(color).getHSL(out, THREE.SRGBColorSpace);
  return out;
}
/** Cinza médio, sem cor: é inox (ou alumínio), não esmalte. */
function isSteel(color) {
  const { s, l } = hsl(color);
  return s < 0.14 && l > 0.42 && l < 0.86;
}
/** Marrons e caramelos: a peça ganha veios de madeira; o resto é laca lisa. */
function woody(color) {
  const { h, s, l } = hsl(color);
  return h > 0.035 && h < 0.125 && s > 0.14 && s < 0.66 && l > 0.16 && l < 0.74;
}
/** Acabamento de linha branca: os cinzas viram inox escovado; branco, preto e cores, esmalte liso. */
const finish = (color, rough = 0.32) => (isSteel(color) ? mat.metal(color, 0.34) : mat.paint(color, rough));
/** Acabamento dos pequenos de bancada: inox quando a cor é cinza, plástico brilhante nas outras. */
const gloss = (color) => (isSteel(color) ? mat.metal(color, 0.3) : mat.plastic(color, 0.32));
/** Corpo de armário: { color, wood, m, dark, pull }. `dark` é o rodapé e o fundo das frestas; `pull`, o puxador (preto sobre
 *  frente clara, aço sobre frente escura). Sem cor vale o padrão do tipo — ou madeira, se o texto pedir. */
function cabinet(color, t, fallback) {
  const c = color || (/\b(?:madeira|amadeirad)/.test(t) && !woody(fallback) ? '#b08a5e' : fallback);
  const wood = woody(c);
  const dark = mat.basic(mix(c, '#0b0c0d', 0.955), 0.85);        // a mistura do kit é linear: por isso tão perto de 1
  return { color: c, wood, m: wood ? mat.wood(c) : mat.paint(c, 0.42), dark, pull: hsl(c).l > 0.5 ? mat.metal('#27282b', 0.42) : mat.metal(INOX, 0.3) };
}
const blackGlass = () => mat.basic('#0b0c0f', 0.16, 0.35);   // vidro preto de forno e cooktop: o mesmo brilho contido das telas do kit
const trim = () => mat.plastic('#1c1d20', 0.55);         // plástico preto fosco: pés, rodapés, grades
const steel = () => mat.metal('#c6c9cd', 0.3);           // inox claro: botões, mesas, filetes

// ---------------------------------------------------------------------------------------------- formas locais
/** Cilindro deitado ao longo de Z (botões, apoios de puxador). Aqui x, y, z são o CENTRO; a ponta `rTop` fica para +Z. */
function cylZ(r, len, material, x, y, z, o = {}) {
  const m = cyl(r, len, material, 0, 0, 0, o);
  m.rotation.x = Math.PI / 2;
  m.position.set(x, y, z);
  return m;
}
/** Cilindro deitado ao longo de X (barras de puxador, rodízios). x, y, z são o CENTRO; a ponta `rTop` fica para +X. */
function cylX(r, len, material, x, y, z, o = {}) {
  const m = cyl(r, len, material, 0, 0, 0, o);
  m.rotation.z = -Math.PI / 2;
  m.position.set(x, y, z);
  return m;
}

/** Quatro pés sob um corpo w × d centrado em z: o recuo e o raio acompanham o tamanho, para caberem até no aparelho mais fino. */
function feet(w, d, h, material, z) {
  const s = Math.min(w, d);
  return at(legs(w, d, h, material, { inset: Math.min(0.03, s * 0.06), r: clamp(s * 0.03, 0.003, 0.02) }), 0, 0, z);
}

/** Peça em pé feita deitada e girada: assim os veios da madeira correm na vertical (laterais e portas altas). */
function upright(w, h, d, material, x, y, z, r = 0) {
  const m = r > 0 ? rbox(h, w, d, material, 0, 0, 0, r) : box(h, w, d, material);
  m.rotation.z = Math.PI / 2;
  m.position.set(x, y + h / 2, z);
  return m;
}
/** Frente de porta ou gaveta; com `grain`, os veios ficam em pé. */
const panel = (w, h, t, material, x, y, z, grain) => (grain ? upright(w, h, t, material, x, y, z, 0.004) : rbox(w, h, t, material, x, y, z, 0.004));

/** Puxador alça de marcenaria (um tubo em U) que sai `p` da face z: em pé nas portas, deitado nas gavetas. */
function uPull(x, y, z, len, vertical, material, p) {
  const r = clamp(p * 0.2, 0.0035, 0.006), out = p - r, c = Math.min(out * 0.4, len * 0.2), half = len / 2;
  const path = [[-half, -0.004], [-half, out - c], [-half + c, out], [half - c, out], [half, out - c], [half, -0.004]];   // [ao longo, para fora]
  return tube(path.map(([a, o]) => (vertical ? [x, y + a, z + o] : [x + a, y, z + o])), r, material, { seg: 16 });
}

/** Puxador de barra de inox com dois apoios, saindo `out` para +Z a partir da face z. (x, y) = centro; `o.vertical` = em pé. */
function barHandle(len, material, x, y, z, o = {}) {
  const r = o.r ?? 0.009, out = o.out ?? 0.03;
  const g = grp(o.vertical ? cyl(r, len, material, x, y - len / 2, z + out, { seg: 14 }) : cylX(r, len, material, x, y, z + out, { seg: 14 }));
  const off = len / 2 - Math.min(len * 0.14, 0.06);
  for (const s of [-1, 1]) g.add(cylZ(r * 0.85, out, material, x + (o.vertical ? 0 : s * off), y + (o.vertical ? s * off : 0), z + out / 2, { seg: 12 }));
  return g;
}

/** Botão giratório de frente para +Z: saia cromada + pega. z = a face onde ele se apoia; `len` = quanto ele sai. */
function knob(g, r, len, x, y, z, material) {
  g.add(cylZ(r * 1.18, len * 0.24, mat.chrome(), x, y, z + len * 0.12, { seg: 20 }));
  g.add(cylZ(r, len, material, x, y, z + len / 2, { rTop: r * 0.84, seg: 20 }));
}

/** Mostrador aceso: `n` dígitos numa faixa w × h centrada em (x, y), colados na face z (relógio, temperatura). */
function digits(g, n, w, h, x, y, z, color) {
  const lit = mat.glow(color, 0.6), step = w / n;
  for (let i = 0; i < n; i++) {
    const colon = n === 4 ? (i < 2 ? -1 : 1) * w * 0.04 : 0;                                      // relógio: um respiro no meio, onde ficam os dois-pontos
    g.add(box(step * 0.62, h, 0.002, lit, x + (i - (n - 1) / 2) * step + colon, y - h / 2, z));
  }
}

/** Tronco de pirâmide de base retangular, que o kit não tem: base wb × db centrada em (x, z), em y; topo wt × dt em y + h,
 *  deslocado `dz` em Z (a coifa tem as costas retas, encostadas na parede). */
function frustum(wb, db, wt, dt, h, material, x = 0, y = 0, z = 0, dz = 0) {
  const b = [[-wb / 2, 0, -db / 2], [wb / 2, 0, -db / 2], [wb / 2, 0, db / 2], [-wb / 2, 0, db / 2]];
  const t = [[-wt / 2, h, dz - dt / 2], [wt / 2, h, dz - dt / 2], [wt / 2, h, dz + dt / 2], [-wt / 2, h, dz + dt / 2]];
  const faces = [[b[3], b[2], t[2], t[3]], [b[1], b[0], t[0], t[1]], [b[2], b[1], t[1], t[2]], [b[0], b[3], t[3], t[0]], [t[3], t[2], t[1], t[0]], [b[0], b[1], b[2], b[3]]];
  const pos = [], uv = [];
  for (const [p, q, r, s] of faces) {                    // dois triângulos por face, sem dividir vértices: as arestas ficam vivas
    pos.push(...p, ...q, ...r, ...p, ...r, ...s);
    uv.push(0, 0, 1, 0, 1, 1, 0, 0, 1, 1, 0, 1);
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  geo.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
  geo.computeVertexNormals();
  const m = new THREE.Mesh(geo, material);
  m.position.set(x, y, z);
  return shadow(m);
}

/** Tampo de pedra w × d (espessura t, base em y) com um rebaixo retangular hw × hd no meio, em duas metades em "C".
 *  O UV sai em metros, como nas bancadas de jantar.js: as pintinhas da pedra ficam do mesmo tamanho nas peças vizinhas. */
function stoneFrame(g, w, d, t, material, y, hw, hd) {
  for (const s of [-1, 1]) {
    const pts = [[0, -d / 2], [(s * w) / 2, -d / 2], [(s * w) / 2, d / 2], [0, d / 2], [0, hd / 2], [(s * hw) / 2, hd / 2], [(s * hw) / 2, -hd / 2], [0, -hd / 2]];
    const m = extrude(pts.map(([x, z]) => [x, -z]), t, material, 0, y + t / 2, 0);
    m.rotation.x = -Math.PI / 2;
    g.add(m);
  }
}

// ---------------------------------------------------------------------------------------------- peças que se repetem
/** Quantas bocas: o que o texto disser ("5 bocas", "seis bocas"); sem isso, pela largura. */
function burnerCount(t, five, six) {
  const m = /(\d)\s*(?:bocas|queimadores)/.exec(t);
  const said = m ? +m[1] : /seis (?:bocas|queimadores)/.test(t) ? 6 : /cinco (?:bocas|queimadores)/.test(t) ? 5 : /quatro (?:bocas|queimadores)/.test(t) ? 4 : 0;
  return said >= 4 && said <= 6 ? said : six ? 6 : five ? 5 : 4;
}

/** Bocas a gás com trempes de ferro num retângulo aw × ad centrado em (cx, cz), apoiadas em y. `gh` = altura das trempes;
 *  `plate` = material do espalhador sob cada boca. 4 bocas em duas colunas; 5 = mais uma grande no meio; 6 = três colunas. */
function hob(g, cx, cz, aw, ad, y, n, gh, plate) {
  const iron = mat.metal('#232427', 0.72), alu = mat.metal('#a9acb0', 0.45), enamel = mat.paint('#131416', 0.28);
  const cols = n <= 4 ? 2 : 3, colW = aw / cols;
  const bar = clamp(Math.min(colW, ad) * 0.04, 0.004, 0.01), ft = gh * 0.32, yt = y + gh - ft;
  for (let c = 0; c < cols; c++) {
    const x = cx - aw / 2 + colW * (c + 0.5), gw = colW - bar * 0.8, rows = n === 5 && c === 1 ? 1 : 2;
    for (const s of [-1, 1]) {
      g.add(box(bar, ft, ad, iron, x + s * (gw / 2 - bar / 2), yt, cz));                                   // moldura da trempe…
      g.add(box(gw - bar * 2, ft, bar, iron, x, yt, cz + s * (ad / 2 - bar / 2)));
      for (const sz of [-1, 1]) g.add(box(bar * 1.3, gh - ft, bar * 1.3, iron, x + s * (gw / 2 - bar * 0.65), y, cz + sz * (ad / 2 - bar * 0.65)));   // …e os quatro pés
    }
    if (rows === 2) g.add(box(gw - bar * 2, ft, bar, iron, x, yt, cz));                                    // travessa entre as duas bocas
    for (let r = 0; r < rows; r++) {
      const lo = r === 0 ? cz - ad / 2 + bar : cz + bar / 2, hi = r === rows - 1 ? cz + ad / 2 - bar : cz - bar / 2;
      const z = (lo + hi) / 2, cell = Math.min(gw - bar * 2, hi - lo);
      const R = cell * (rows === 1 || (c === 0 && r === 1) ? 0.27 : 0.21);                                  // a boca grande: a do meio, ou a da frente à esquerda
      g.add(cyl(R * 1.42, 0.002, plate, x, y, z, { seg: 24 }));                                             // espalhador, queimador e tampa esmaltada
      g.add(cyl(R, gh * 0.36, alu, x, y + 0.001, z, { rTop: R * 0.9, seg: 24 }));
      g.add(cyl(R * 0.72, gh * 0.2, enamel, x, y + 0.001 + gh * 0.36, z, { seg: 24 }));
      const k = R * 0.45, fx = gw / 2 - bar - k;                                                            // dedos da trempe: param antes do centro
      for (const s of [-1, 1]) g.add(box(fx, ft, bar * 0.8, iron, x + s * (k + fx / 2), yt, z));
      g.add(box(bar * 0.8, ft, z - k - lo, iron, x, yt, (lo + z - k) / 2));
      g.add(box(bar * 0.8, ft, hi - z - k, iron, x, yt, (z + k + hi) / 2));
    }
  }
}

/** Forno de bancada: micro-ondas (porta que abre de lado, teclado e botão) ou forninho elétrico (porta que desce, três botões). */
function counterOven(it, oven) {
  const { w, d, h } = it;
  const body = finish(it.color || (oven ? '#2a2b2e' : '#c3c6ca')), frame = it.color2 ? finish(it.color2) : body, glass = blackGlass();
  const g = grp();
  const foot = clamp(h * 0.045, 0.004, 0.015);
  const hr = clamp(h * 0.022, 0.004, 0.007), out = clamp(d * 0.045, 0.008, 0.018), ft = clamp(d * 0.035, 0.008, 0.014);
  const zf = d / 2 - out - hr - ft, bd = zf + d / 2, zc = zf - bd / 2, zs = zf + ft;             // zf = frente da caixa; zs = face da porta
  g.add(rbox(w, h - foot - 0.002, bd, body, 0, foot, zc, clamp(h * 0.04, 0.005, 0.014)));        // caixa
  g.add(feet(w, bd, foot, mat.rubber(), zc));
  for (let i = 0; i < 5; i++) g.add(box(w * 0.2, 0.003, clamp(bd * 0.012, 0.002, 0.004), trim(), -w * 0.24, h - 0.003, zc - bd * 0.3 + i * bd * 0.035));   // respiros em cima
  const m = clamp(h * 0.03, 0.004, 0.01), fw = w - m * 2, ih = h - foot - 0.002 - m * 2, y0 = foot + m;
  const pw = clamp(fw * 0.27, Math.min(0.04, fw * 0.4), 0.16), dw = fw - pw - 0.004, xd = -fw / 2 + dw / 2, xp = fw / 2 - pw / 2;
  g.add(rbox(dw, ih, ft, frame, xd, y0, zf + ft / 2, 0.005));                                    // porta
  g.add(box(dw * (oven ? 0.84 : 0.76), ih * (oven ? 0.6 : 0.7), 0.004, glass, xd - (oven ? 0 : dw * 0.03), y0 + ih * 0.14, zs));   // visor
  g.add(rbox(pw, ih, ft, mat.plastic('#17181b', 0.3), xp, y0, zf + ft / 2, 0.005));              // painel
  const kl = Math.min(out + hr - 0.003, 0.016);
  if (oven) {
    g.add(barHandle(dw * 0.8, mat.chrome(), xd, y0 + ih * 0.87, zs, { r: hr, out }));
    for (const k of [0.36, 0.6]) g.add(box(dw * 0.72, 0.0025, 0.001, mat.metal('#4a4d52', 0.5), xd, y0 + ih * (0.14 + 0.6 * k), zs + 0.0022));   // grades, vistas pelo vidro
    for (let i = 0; i < 3; i++) knob(g, clamp(Math.min(pw * 0.26, ih * 0.1), 0.005, 0.02), kl, xp, y0 + ih * (0.8 - i * 0.3), zs, steel());   // temperatura, função e tempo
  } else {
    g.add(barHandle(ih * 0.72, mat.chrome(), xd + dw / 2 - clamp(dw * 0.06, 0.01, 0.03), y0 + ih / 2, zs, { vertical: true, r: hr, out }));
    digits(g, 4, pw * 0.6, ih * 0.085, xp, y0 + ih * 0.84, zs, '#8ff0c0');                       // relógio
    for (let i = 0; i < 6; i++) {                                                                // teclado: três fileiras de duas teclas
      g.add(rbox(pw * 0.3, ih * 0.075, 0.004, mat.plastic('#3d4045', 0.45), xp + (i % 2 ? 1 : -1) * pw * 0.19, y0 + ih * (0.62 - Math.floor(i / 2) * 0.115), zs, 0.002));
    }
    knob(g, clamp(Math.min(pw * 0.22, ih * 0.11), 0.005, 0.02), kl, xp, y0 + ih * 0.17, zs, steel());
  }
  return g;
}

/** Geladeira ou freezer em pé. `kind`: 'duplex' (freezer em cima), 'inverse' (freezer embaixo), 'side' (duas portas lado a lado)
 *  ou 'single' (uma porta só: frigobar, freezer vertical). */
function fridge(it, kind, fallback) {
  const { w, d, h, rnd } = it;
  const skin = finish(it.color || fallback), pull = it.color2 ? finish(it.color2) : mat.chrome(), glass = blackGlass();
  const g = grp();
  const hr = clamp(w * 0.016, 0.005, 0.012), out = clamp(d * 0.05, 0.014, 0.038), dt = clamp(d * 0.085, 0.025, 0.065), gk = 0.006;
  const zs = d / 2 - out - hr, zb = zs - dt - gk, bd = zb + d / 2, zc = zb - bd / 2;             // zs = face das portas; zb = frente do corpo
  const fh = clamp(h * 0.012, 0.008, 0.025), kick = clamp(h * 0.04, 0.025, 0.08), cap = clamp(h * 0.006, 0.005, 0.012);
  g.add(rbox(w, h - fh, bd, skin, 0, fh, zc, 0.012));                                            // corpo
  g.add(feet(w, bd, fh, trim(), zc));
  const y0 = fh + kick, y1 = h - cap, H = y1 - y0;
  g.add(box(w - 0.014, H - 0.014, gk + 0.006, mat.rubber('#34363a'), 0, y0 + 0.007, zb + gk / 2));   // borracha de vedação: a fresta escura atrás das portas
  const kd = zs - 0.012 - zb;
  g.add(box(w - 0.02, kick, kd, mat.plastic('#202124', 0.6), 0, fh, zb + kd / 2));               // grade do rodapé
  for (let i = 0; i < 3; i++) g.add(box(w - 0.06, kick * 0.1, 0.004, mat.plastic('#44474c', 0.5), 0, fh + kick * (0.2 + i * 0.26), zb + kd));
  const cw = clamp(w * 0.14, 0.03, 0.1), cd = zs - zb - 0.01;
  g.add(rbox(cw, cap, cd, trim(), w / 2 - cw / 2 - 0.008, y1, zb + 0.002 + cd / 2, 0.003));      // capa da dobradiça de cima

  const gap = clamp(h * 0.004, 0.004, 0.008), rr = Math.min(0.016, dt * 0.3), zd = zs - dt / 2;
  const hx = clamp(w * 0.09, 0.025, 0.07), e = clamp(h * 0.025, 0.015, 0.05);
  const door = (x, y, dw, dh) => g.add(rbox(dw - 0.004, dh, dt, skin, x, y, zd, rr));
  const vbar = (x, yc, len) => g.add(barHandle(len, pull, x, yc, zs, { vertical: true, r: hr, out }));
  const display = (x, yc, pw) => {                                                                // painel digital: a temperatura acesa num vidro preto
    const ph = clamp(pw * 0.34, 0.014, 0.05);
    g.add(rbox(pw, ph, 0.005, glass, x, yc - ph / 2, zs, 0.002));
    digits(g, 2, pw * 0.3, ph * 0.42, x, yc, zs + 0.0025, '#a6ecff');
  };
  let note = null, badgeX = 0;                                                                    // note = [base, altura] da porta onde cabe um recado
  if (kind === 'side') {
    const lw = (w - gap) * 0.44, rw = w - gap - lw;
    door(-w / 2 + lw / 2, y0, lw, H);
    door(w / 2 - rw / 2, y0, rw, H);
    const len = clamp(H * 0.5, 0.08, 0.9), yc = y0 + H * 0.56;
    vbar(-w / 2 + lw - hx, yc, len);
    vbar(w / 2 - rw + hx, yc, len);
    const pw = lw * 0.5, ph = clamp(H * 0.2, 0.08, 0.34), px = -w / 2 + lw * 0.4, py = y0 + H * 0.52;   // dispenser de água e gelo na porta do freezer
    g.add(rbox(pw, ph, 0.006, glass, px, py, zs, 0.003));
    digits(g, 2, pw * 0.3, ph * 0.07, px, py + ph * 0.84, zs + 0.003, '#a6ecff');
    g.add(rbox(pw * 0.72, clamp(ph * 0.05, 0.005, 0.012), 0.012, mat.plastic('#55585d', 0.4), px, py + ph * 0.06, zs + 0.006, 0.002));
    badgeX = w / 2 - rw / 2;
  } else if (kind === 'single') {
    door(0, y0, w, H);
    vbar(-w / 2 + hx, y0 + H * 0.62, clamp(H * 0.36, 0.06, 0.6));
    display(0, y1 - clamp(H * 0.14, 0.04, 0.2), clamp(w * 0.2, 0.04, 0.16));
    note = [y0, H * 0.8];
  } else {
    const fz = (H - gap) * 0.3, rf = H - gap - fz, inv = kind === 'inverse';
    const yF = inv ? y0 : y1 - fz, yR = inv ? y0 + fz + gap : y0;
    door(0, yF, w, fz);
    door(0, yR, w, rf);
    const lf = clamp(fz * 0.6, 0.05, 0.36), lr = clamp(rf * 0.42, 0.06, 0.55);
    if (inv) {                                                                                    // os puxadores ficam junto da fresta entre as portas, na altura da mão
      g.add(barHandle(w * 0.7, pull, 0, yF + fz - e, zs, { r: hr, out }));
      vbar(-w / 2 + hx, yR + e + lr / 2, lr);
    } else {
      vbar(-w / 2 + hx, yF + e + lf / 2, lf);
      vbar(-w / 2 + hx, yR + rf - e - lr / 2, lr);
    }
    display(0, inv ? yR + rf * 0.78 : yF + fz * 0.5, clamp(w * 0.2, 0.04, 0.16));
    note = [yR, inv ? rf * 0.7 : rf];
  }
  const bw = clamp(w * 0.09, 0.02, 0.07);
  g.add(rbox(bw, bw * 0.2, 0.003, mat.chrome(), badgeX, y1 - clamp(H * 0.03, 0.012, 0.045), zs, 0.001));   // plaquinha da marca
  if (note && rnd() < 0.7) {                                                                      // um recado preso com ímã, como em toda casa
    const nw = clamp(Math.min(w * 0.13, note[1] * 0.14), 0.01, 0.1), nh = nw * 1.25;
    const nx = w * (0.06 + rnd() * 0.2), ny = note[0] + note[1] * (0.52 + rnd() * 0.14);
    const tones = hsl(it.color || fallback).l > 0.8 ? ['#fff3b0', '#cfe6f2', '#f8cfc4'] : ['#fbf7ea', '#fff3b0', '#dff0f7'];   // em porta branca, papel colorido
    const paper = box(nw, nh, 0.0015, mat.paint(tones[Math.floor(rnd() * 3)], 0.9), nx, ny, zs + 0.0008);
    paper.rotation.z = (rnd() - 0.5) * 0.22;
    g.add(paper);
    const magnets = ['#c0392b', '#2f6db5', '#e2b33c', '#3f8f5a'];
    g.add(cylZ(nw * 0.11, 0.004, mat.plastic(magnets[Math.floor(rnd() * 4)], 0.4), nx, ny + nh * 0.86, zs + 0.0025, { seg: 14 }));
    g.add(cylZ(nw * 0.11, 0.004, mat.plastic(magnets[Math.floor(rnd() * 4)], 0.4), nx - nw * (0.9 + rnd()), ny + nh * (0.2 + rnd()), zs + 0.002, { seg: 14 }));
  }
  return g;
}

// ------------------------------------------------------------------------------- os pequenos de bancada (eletro)

/** Cafeteira de filtro: torre com o reservatório atrás, cabeça do filtro em cima e a jarra de vidro na chapa quente. */
function coffeeMaker(it) {
  const { w, d, h } = it;
  const color = it.color || '#1f2022', skin = gloss(color), accent = it.color2 ? gloss(it.color2) : steel(), dark = mat.plastic('#141517', 0.4);
  const g = grp();
  const baseH = clamp(h * 0.09, 0.008, 0.035), headH = h * 0.27, towerD = d * 0.4, r = clamp(Math.min(w, d) * 0.08, 0.004, 0.025);
  const zHead = -d / 2 + d * 0.9;                                                                // frente da cabeça
  g.add(rbox(w, baseH, d, skin, 0, 0, 0, Math.min(r, baseH * 0.45)));                             // base
  g.add(rbox(w * 0.9, h - baseH * 0.5 - 0.004, towerD, skin, 0, baseH * 0.5, -d / 2 + towerD / 2, r));   // torre, com o reservatório de água
  g.add(rbox(w * 0.9, headH, d * 0.9, skin, 0, h - headH - 0.004, -d / 2 + d * 0.45, r));         // cabeça, onde vai o filtro
  g.add(rbox(w * 0.76, 0.008, d * 0.74, dark, 0, h - 0.008, -d / 2 + d * 0.45, 0.003));           // tampa
  g.add(rbox(w * 0.9 - 0.016, headH * 0.44, 0.004, accent, 0, h - headH * 0.82, zHead, 0.0015));  // frente de inox
  g.add(rbox(w * 0.07, headH * 0.16, 0.004, mat.glow('#ff5a3c', 0.5), w * 0.3, h - headH * 0.68, zHead + 0.002, 0.001));   // tecla acesa
  g.add(box(0.003, h * 0.4, towerD * 0.32, mat.glass('#7fc0ea', 0.55), w * 0.45, h * 0.22, -d / 2 + towerD * 0.5));        // nível da água
  // jarra: vidro com café, cinta e tampa pretas, alça virada para a frente
  const zt = -d / 2 + towerD, hd = clamp(d * 0.1, 0.008, 0.03);
  const rc = Math.max(0.004, Math.min(w * 0.36, (d / 2 - zt - hd - 0.004) / 2)), cz = zt + 0.002 + rc;
  const drip = clamp(h * 0.03, 0.004, 0.012), y = baseH + 0.003, hc = h - headH - 0.004 - y - drip;
  g.add(cyl(rc * 1.04, 0.003, mat.metal('#2b2c2f', 0.5), 0, baseH, cz, { seg: 28 }));             // chapa quente
  g.add(cyl(rc * 0.76, hc * 0.42, mat.basic('#1d0f08', 0.25), 0, y + 0.004, cz, { rTop: rc * 0.9, seg: 24 }));   // café
  const jar = [[rc * 0.8, 0], [rc * 0.97, hc * 0.1], [rc, hc * 0.3], [rc * 0.93, hc * 0.6], [rc * 0.76, hc * 0.84], [rc * 0.76, hc * 0.9]];
  g.add(lathe(jar, mat.glass('#dfeef2', 0.2), 0, y, cz, 28));
  g.add(cyl(rc * 0.79, hc * 0.12, dark, 0, y + hc * 0.84, cz, { seg: 28 }));
  g.add(cyl(rc * 0.7, hc * 0.045, dark, 0, y + hc * 0.955, cz, { seg: 28 }));
  const tr = clamp(rc * 0.08, 0.002, 0.006), zo = cz + rc + hd - tr - 0.001, ya = y + hc * 0.9, yb = y + hc * 0.3;
  g.add(tube([[0, ya, cz + rc * 0.72], [0, ya, zo - hd * 0.3], [0, ya - hc * 0.12, zo], [0, yb + hc * 0.1, zo], [0, yb, cz + rc * 0.9]], tr, dark));
  g.add(cyl(rc * 0.22, drip, dark, 0, h - headH - 0.004 - drip + 0.001, cz, { seg: 16 }));        // bico por onde o café pinga
  return g;
}

/** Liquidificador: base com botão, copo de vidro com suco, tampa e alça. */
function blender(it) {
  const { w, d, h, rnd } = it;
  const skin = gloss(it.color || '#22242a'), dark = mat.plastic('#141517', 0.45);
  const g = grp();
  const hx = clamp(w * 0.14, 0.008, 0.04), ko = clamp(d * 0.05, 0.004, 0.014);                    // alça do copo de um lado; botão na frente
  const R = Math.max(0.004, (w - hx) / 2), rz = Math.max(0.004, d / 2 - ko);
  const core = grp();                                                                             // tudo que é redondo acompanha a caixa
  core.position.x = -hx / 2;
  core.scale.z = rz / R;
  g.add(core);
  core.add(lathe([[R * 0.96, 0], [R, h * 0.02], [R, h * 0.05], [R * 0.9, h * 0.2], [R * 0.66, h * 0.31], [R * 0.6, h * 0.33]], skin, 0, 0, 0, 36));   // base
  core.add(cyl(R * 0.62, h * 0.035, steel(), 0, h * 0.32, 0, { seg: 32 }));                       // encaixe do copo
  const juice = ['#e2733c', '#c94a62', '#8fb65a', '#e8c04e'][Math.floor(rnd() * 4)];
  core.add(cyl(R * 0.5, h * 0.3, mat.basic(juice, 0.4), 0, h * 0.362, 0, { rTop: R * 0.69, seg: 24 }));   // suco
  core.add(lathe([[R * 0.5, 0], [R * 0.56, h * 0.02], [R * 0.86, h * 0.55]], mat.glass('#dfeef2', 0.22), 0, h * 0.35, 0, 32));   // copo
  core.add(cyl(R * 0.88, h * 0.045, dark, 0, h * 0.895, 0, { seg: 32 }));                         // tampa e sobretampa
  core.add(cyl(R * 0.32, h * 0.06, dark, 0, h * 0.94, 0, { rTop: R * 0.28, seg: 20 }));
  const tr = clamp(R * 0.06, 0.002, 0.007), xo = R * 0.86 + hx - tr - 0.001;
  core.add(tube([[R * 0.8, h * 0.87, 0], [xo, h * 0.85, 0], [xo, h * 0.62, 0], [R * 0.6, h * 0.5, 0]], tr, dark));   // alça
  knob(g, clamp(h * 0.045, 0.004, 0.02), ko + rz * 0.05, -hx / 2, h * 0.1, rz * 0.95, steel());   // seletor de velocidade
  return g;
}

/** Torradeira: corpo arredondado, duas fendas com as fatias saindo, alavanca e botão na ponta. */
function toaster(it) {
  const { w, d, h, rnd } = it;
  const skin = gloss(it.color || '#c9ccd0'), dark = mat.plastic('#17181b', 0.45), bread = mat.basic('#d9a860', 0.9);
  const g = grp();
  const lever = clamp(w * 0.05, 0.004, 0.02), bw = w - lever, x0 = -lever / 2;                    // a alavanca sai na ponta direita
  const baseH = clamp(h * 0.07, 0.005, 0.02), top = h * 0.8, bh = top - baseH * 0.6;
  g.add(rbox(bw * 0.985, baseH, d * 0.94, dark, x0, 0, 0, 0.004));                                // base
  g.add(rbox(bw, bh, d, skin, x0, baseH * 0.6, 0, clamp(Math.min(bw, d, bh) * 0.2, 0.004, 0.05)));   // corpo
  g.add(rbox(bw * 0.8, 0.006, d * 0.72, dark, x0, top - 0.004, 0, 0.002));                        // moldura das fendas
  for (const s of [-1, 1]) {
    g.add(box(bw * 0.66, 0.004, d * 0.13, mat.paint('#0a0a0b', 0.8), x0, top - 0.0015, s * d * 0.17));   // fenda
    const sh = h * 0.4, up = s < 0 ? h * 0.2 - 0.002 : h * (0.09 + rnd() * 0.08);                 // a fatia de trás sobe até o alto da caixa
    g.add(rbox(bw * 0.5, sh, d * 0.075, bread, x0 + (rnd() - 0.5) * bw * 0.06, top + up - sh, s * d * 0.17, 0.008));
  }
  const xr = x0 + bw / 2;                                                                         // ponta direita do corpo
  g.add(box(0.003, bh * 0.5, d * 0.05, mat.paint('#0a0a0b', 0.8), xr, baseH * 0.6 + bh * 0.34, 0));   // trilho da alavanca
  g.add(rbox(lever + 0.004, clamp(h * 0.06, 0.004, 0.02), d * 0.2, dark, xr + lever / 2 - 0.002, baseH * 0.6 + bh * 0.62, 0, 0.003));
  g.add(cylX(clamp(h * 0.05, 0.004, 0.018), lever * 0.8, steel(), xr + lever * 0.4, baseH * 0.6 + bh * 0.17, 0, { seg: 18 }));   // botão do tostado
  return g;
}

/** Air fryer: corpo preto arredondado sobre um pé reto, painel em cima, cesta com o puxador grande na frente. */
function airFryer(it) {
  const { w, d, h } = it;
  const skin = gloss(it.color || '#1c1d20');
  const g = grp();
  const ho = clamp(d * 0.14, 0.01, 0.05), bd = d - ho, zc = -ho / 2, zs = d / 2 - ho;             // o puxador da cesta sai na frente
  const r = clamp(Math.min(w, bd) * 0.15, 0.005, 0.05), baseH = clamp(h * 0.05, 0.004, 0.02), bh = h - baseH - 0.002;
  g.add(rbox(w * 0.9, baseH + r, bd * 0.9, mat.plastic('#101113', 0.6), 0, 0, zc, Math.min(0.006, baseH * 0.4)));   // pé
  g.add(rbox(w, bh, bd, skin, 0, baseH, zc, r));                                                  // corpo
  const cw = Math.max(w * 0.5, w - r * 2 - 0.004), cy = baseH + bh * 0.1, ch = bh * 0.44;         // frentes: cabem na parte reta, entre os cantos
  g.add(rbox(cw, ch, 0.012, mat.plastic('#2b2d31', 0.25), 0, cy, zs - 0.004, 0.005));             // frente da cesta
  const hw = clamp(w * 0.26, 0.02, 0.09), hh = ch * 0.46, hy = cy + ch * 0.36;
  g.add(rbox(hw, hh, ho + 0.004, skin, 0, hy, zs + ho / 2 - 0.002, Math.min(0.01, ho * 0.3)));    // puxador e a trava em cima dele
  g.add(rbox(hw * 0.6, 0.004, ho * 0.5, mat.plastic('#b8433a', 0.4), 0, hy + hh - 0.002, zs + ho * 0.5, 0.001));
  const py = baseH + bh * 0.62, ph = bh * 0.22;
  g.add(rbox(cw, ph, 0.006, blackGlass(), 0, py, zs - 0.001, 0.002));                             // painel: temperatura e teclas
  digits(g, 3, cw * 0.24, ph * 0.34, 0, py + ph / 2, zs + 0.002, '#ffb86b');
  for (const s of [-1, 1]) {
    for (const k of [0.26, 0.39]) g.add(rbox(cw * 0.07, cw * 0.07, 0.003, mat.plastic('#7d8187', 0.4), s * cw * k, py + ph / 2 - cw * 0.035, zs + 0.002, 0.001));
  }
  const flat = Math.max(0.004, bd / 2 - r), vw = Math.min(w * 0.4, w - r * 2), vd = clamp(bd * 0.02, 0.002, 0.006);   // respiros em cima, atrás
  for (let i = 0; i < 4; i++) g.add(box(vw, 0.003, vd, mat.plastic('#3d4045', 0.5), 0, h - 0.003, zc - flat * 0.9 + i * flat * 0.22));
  return g;
}

/** Batedeira planetária, de perfil: base, coluna, cabeça comprida, tigela de inox e o batedor. */
function standMixer(it) {
  const { w, d, h } = it;
  const skin = mat.paint(it.color || '#b3392f', 0.25), inox = it.color2 ? gloss(it.color2) : mat.metal('#d0d3d6', 0.22);
  const g = grp();
  const baseH = clamp(h * 0.07, 0.006, 0.03), r = clamp(Math.min(w, d) * 0.1, 0.004, 0.04);
  g.add(rbox(w, baseH, d * 0.82, skin, 0, 0, 0, Math.min(r, baseH * 0.45)));                      // base
  const colW = w * 0.24, colD = d * 0.5;
  g.add(rbox(colW, h * 0.6, colD, skin, -w / 2 + colW / 2 + w * 0.02, baseH * 0.5, 0, Math.min(r, colW * 0.4)));   // coluna
  const headH = h * 0.3, headD = d * 0.56, m = Math.min(headH, headD);
  g.add(rbox(w * 0.96, headH, headD, skin, 0, h - headH, 0, m * 0.46));                           // cabeça
  g.add(cylX(m * 0.3, w * 0.035, inox, w * 0.4825, h - headH / 2, 0, { seg: 24 }));               // tampa cromada do nariz
  g.add(cylZ(m * 0.16, 0.004, inox, w * 0.05, h - headH / 2, headD / 2, { seg: 20 }));            // emblema
  knob(g, clamp(h * 0.03, 0.003, 0.012), clamp(d * 0.04, 0.003, 0.012), -w / 2 + colW / 2 + w * 0.02, h * 0.38, colD / 2, inox);   // alavanca de velocidade
  // tigela (parede dupla: vê-se o lado de dentro) com o batedor descendo da cabeça
  const br = Math.max(0.004, Math.min(w * 0.29, d * 0.46)), bx = w * 0.48 - br, by = baseH + clamp(h * 0.025, 0.003, 0.01), bh = h * 0.36;
  g.add(cyl(br * 0.36, by - baseH + 0.004, inox, bx, baseH - 0.002, 0, { seg: 24 }));
  const bowl = [[br * 0.3, 0], [br * 0.44, bh * 0.02], [br * 0.8, bh * 0.35], [br * 0.97, bh * 0.75], [br, bh],                // por fora, subindo…
    [br * 0.95, bh], [br * 0.92, bh * 0.75], [br * 0.75, bh * 0.38], [br * 0.4, bh * 0.1], [0.001, bh * 0.08]];                 // …e por dentro, descendo
  g.add(lathe(bowl, inox, bx, by, 0, 36));
  const hub = h * 0.05, yTop = h - headH - hub, yBot = by + bh * 0.3, wr = br * 0.38;
  g.add(cyl(m * 0.2, hub + 0.004, inox, bx, yTop, 0, { seg: 20 }));
  g.add(ball(wr, mat.chrome(), bx, (yTop + yBot) / 2, 0, { sy: (yTop - yBot) / 2 / wr }));
  return g;
}

/** Panela elétrica (de arroz ou de pressão): corpo redondo, tampa abaulada com pegador, alças e o painel na frente. */
function riceCooker(it, t) {
  const { w, d, h } = it;
  const pressure = /pressao/.test(t);
  const skin = gloss(it.color || (pressure ? INOX : '#f1efe9')), dark = mat.plastic('#1c1d20', 0.45);
  const g = grp();
  const ho = clamp(w * 0.07, 0.005, 0.025), po = clamp(d * 0.05, 0.004, 0.014);                   // alças dos lados; painel na frente
  const rx = Math.max(0.004, w / 2 - ho), rz = Math.max(0.004, d / 2 - po), top = h * 0.64, lidY = top + h * 0.02, lidH = h * 0.26;
  const core = grp();                                                                             // tudo que é redondo acompanha a caixa
  core.scale.z = rz / rx;
  g.add(core);
  core.add(cyl(rx * 0.8, h * 0.03, dark, 0, 0, 0, { seg: 32 }));                                  // pé
  core.add(lathe([[rx * 0.78, h * 0.02], [rx * 0.95, h * 0.06], [rx * 0.995, h * 0.2], [rx * 0.995, top]], skin, 0, 0, 0, 40));   // corpo
  core.add(cyl(rx, h * 0.03, steel(), 0, top - h * 0.005, 0, { seg: 40 }));                       // aro
  const lid = [[rx * 0.99, 0], [rx * 0.97, lidH * 0.25], [rx * 0.82, lidH * 0.62], [rx * 0.5, lidH * 0.88], [rx * 0.2, lidH * 0.98], [0.001, lidH]];
  core.add(lathe(lid, pressure ? dark : skin, 0, lidY, 0, 40));                                   // tampa
  core.add(cyl(rx * 0.2, h - lidY - lidH * 0.94 - 0.001, dark, 0, lidY + lidH * 0.94, 0, { rTop: rx * 0.25, seg: 20 }));   // pegador
  core.add(cyl(rx * 0.07, lidH * 0.14, dark, rx * 0.5, lidY + lidH * 0.82, 0, { seg: 12 }));      // válvula de vapor
  const hw = ho + rx * 0.08;
  for (const s of [-1, 1]) g.add(rbox(hw, h * 0.07, d * 0.3, dark, s * (w / 2 - hw / 2), h * 0.46, 0, 0.004));   // alças
  const pd = d / 2 - 0.002 - rz * 0.88;                                                           // painel: do corpo até quase a frente da caixa
  g.add(rbox(w * 0.34, h * 0.3, pd, dark, 0, h * 0.12, rz * 0.88 + pd / 2, 0.004));
  const lr = clamp(w * 0.016, 0.002, 0.006);
  g.add(cylZ(lr, 0.003, mat.glow('#ff5a3c', 0.6), -w * 0.07, h * 0.35, d / 2 - 0.002, { seg: 12 }));   // "cozinhando" e "aquecendo"
  g.add(cylZ(lr, 0.003, mat.glow('#ffb347', 0.5), w * 0.07, h * 0.35, d / 2 - 0.002, { seg: 12 }));
  g.add(rbox(w * 0.12, h * 0.06, 0.004, mat.plastic('#e9e6de', 0.4), 0, h * 0.17, d / 2 - 0.002, 0.0015));   // tecla
  return g;
}

/** Chaleira elétrica: corpo afunilado sobre a base, tampa com pegador, bico e alça. */
function kettle(it) {
  const { w, d, h } = it;
  const skin = gloss(it.color || INOX), dark = mat.plastic('#1c1d20', 0.45);
  const g = grp();
  const hx = clamp(w * 0.2, 0.008, 0.06), rx = Math.max(0.004, (w - hx) / 2);                     // a alça ocupa um dos lados
  const core = grp();
  core.position.x = -hx / 2;
  core.scale.z = d / 2 / rx;
  g.add(core);
  core.add(cyl(rx * 0.92, h * 0.055, dark, 0, 0, 0, { seg: 32 }));                                // base elétrica
  core.add(lathe([[rx * 0.9, h * 0.05], [rx, h * 0.1], [rx * 0.98, h * 0.3], [rx * 0.84, h * 0.72], [rx * 0.78, h * 0.86]], skin, 0, 0, 0, 40));
  core.add(lathe([[rx * 0.79, 0], [rx * 0.74, h * 0.03], [rx * 0.4, h * 0.065], [0.001, h * 0.075]], dark, 0, h * 0.855, 0, 32));   // tampa
  core.add(cyl(rx * 0.16, h * 0.07, dark, 0, h * 0.925, 0, { rTop: rx * 0.2, seg: 18 }));
  core.add(rbox(rx * 0.48, h * 0.07, rx * 0.5, skin, -rx * 0.74, h * 0.775, 0, Math.min(0.01, h * 0.03)));   // bico
  const tr = clamp(rx * 0.09, 0.002, 0.009), xo = rx + hx - tr - 0.002;
  core.add(tube([[rx * 0.74, h * 0.82, 0], [xo - hx * 0.25, h * 0.84, 0], [xo, h * 0.68, 0], [xo, h * 0.36, 0], [rx * 0.9, h * 0.2, 0]], tr, dark));   // alça
  core.add(cylX(clamp(h * 0.02, 0.002, 0.006), 0.004, mat.glow('#5ab8ff', 0.6), rx * 0.985, h * 0.09, 0, { seg: 12 }));   // luz de ligada, sob a alça
  return g;
}

/** Purificador de água de bancada: corpo branco, testa avançada com a bica e a pingadeira na frente. */
function purifier(it) {
  const { w, d, h } = it;
  const skin = gloss(it.color || '#f1f0ec');
  const g = grp();
  const tray = clamp(d * 0.3, 0.012, 0.1), bd = d - tray, zc = -tray / 2, zs = d / 2 - tray;      // a pingadeira avança na frente do corpo
  const r = clamp(Math.min(w, bd) * 0.12, 0.004, 0.03), headH = h * 0.38, hd = tray * 0.75, th = clamp(h * 0.05, 0.005, 0.02);
  g.add(rbox(w, h, bd, skin, 0, 0, zc, r));                                                       // corpo
  g.add(rbox(w * 0.94, headH, hd + r, skin, 0, h - headH, zs + (hd - r) / 2, Math.min(r, headH * 0.3)));   // testa
  g.add(rbox(w * 0.9, th, tray + r, mat.plastic('#cfd3d7', 0.4), 0, 0, zs + (tray - r) / 2, 0.003));       // pingadeira e a grade
  g.add(box(w * 0.7, 0.002, tray * 0.7, trim(), 0, th, zs + tray * 0.5));
  g.add(cyl(clamp(w * 0.05, 0.003, 0.012), h * 0.05, steel(), 0, h - headH - h * 0.05 + 0.002, zs + hd * 0.6, { seg: 16 }));   // bica
  const zh = zs + hd, lens = Math.min(0.006, tray * 0.2);
  g.add(rbox(w * 0.78, headH * 0.5, 0.004, blackGlass(), 0, h - headH * 0.8, zh, 0.0015));        // faixa dos comandos
  g.add(cylZ(clamp(w * 0.07, 0.004, 0.02), lens, mat.glow('#5ab8ff', 0.7), 0, h - headH * 0.55, zh + lens / 2, { seg: 20 }));   // botão azul
  for (const s of [-1, 1]) g.add(cylZ(clamp(w * 0.014, 0.002, 0.005), lens * 0.6, mat.glow('#9ff5c8', 0.5), s * w * 0.24, h - headH * 0.55, zh + lens * 0.3, { seg: 10 }));
  return g;
}

/** Sanduicheira / grill: duas metades arredondadas, pega na frente, dobradiças atrás e as luzes na tampa. */
function sandwichMaker(it) {
  const { w, d, h } = it;
  const skin = gloss(it.color || '#1c1d20');
  const g = grp();
  const ho = clamp(d * 0.16, 0.008, 0.06), hg = clamp(d * 0.04, 0.003, 0.012);                    // pega na frente; dobradiça atrás
  const bd = d - ho - hg, zc = (hg - ho) / 2, zs = zc + bd / 2;
  const foot = clamp(h * 0.06, 0.003, 0.012), half = (h - foot) / 2, r = clamp(Math.min(w, bd) * 0.14, 0.004, 0.04);
  g.add(feet(w, bd, foot, mat.rubber(), zc));
  g.add(rbox(w, half - 0.002, bd, skin, 0, foot, zc, Math.min(r, half * 0.45)));                  // metade de baixo
  g.add(rbox(w, half - 0.004, bd, skin, 0, foot + half + 0.002, zc, Math.min(r, half * 0.45)));   // tampa
  g.add(box(w * 0.94, 0.008, bd * 0.94, mat.metal('#55585d', 0.5), 0, foot + half - 0.004, zc));  // as chapas, entre as duas metades
  g.add(rbox(w * 0.62, 0.004, bd * 0.56, steel(), 0, h - 0.004, zc, 0.0015));                     // placa de inox na tampa
  g.add(rbox(clamp(w * 0.3, 0.02, 0.12), half * 0.5, ho + 0.006, trim(), 0, foot + half * 0.9, zs + ho / 2 - 0.003, Math.min(0.006, ho * 0.3)));   // pega
  for (const s of [-1, 1]) g.add(box(clamp(w * 0.1, 0.008, 0.04), half * 0.5, hg + 0.006, trim(), s * w * 0.3, foot + half * 0.75, -d / 2 + (hg + 0.006) / 2));
  const lr = clamp(w * 0.02, 0.002, 0.006);
  g.add(cyl(lr, 0.003, mat.glow('#ff5a3c', 0.6), w * 0.36, h - 0.0045, zc + bd * 0.2, { seg: 12 }));
  g.add(cyl(lr, 0.003, mat.glow('#58e07a', 0.6), w * 0.36, h - 0.0045, zc + bd * 0.08, { seg: 12 }));
  return g;
}

export const BUILDERS = {
  /** Fogão de piso: mesa de inox com as bocas e trempes, painel de botões, porta do forno com visor e a gaveta de baixo.
   *  4 bocas; 5 ou 6 quando é largo (≥ 70 cm, ≥ 88 cm) ou quando o texto diz ("5 bocas"). A cor secundária é a da mesa. */
  fogao(it) {
    const { w, d, h } = it;
    const body = finish(it.color || INOX), table = it.color2 ? finish(it.color2) : steel(), glass = blackGlass();
    const g = grp();
    const foot = clamp(h * 0.035, 0.012, 0.04);
    const gh = clamp(h * 0.033, 0.016, 0.03);                                                     // altura das trempes
    const top = h - gh - clamp(h * 0.018, 0.008, 0.016);                                          // tampo da mesa: sobra a trempe e o ressalto de trás
    const hr = clamp(w * 0.014, 0.005, 0.009), out = clamp(d * 0.05, 0.014, 0.032), ft = clamp(d * 0.03, 0.01, 0.02);
    const zf = d / 2 - out - hr - ft, bd = zf + d / 2, zc = zf - bd / 2, zs = zf + ft;            // zf = frente do corpo; zs = face da porta
    g.add(rbox(w, top - 0.008 - foot, bd, body, 0, foot, zc, 0.012));                             // corpo
    g.add(feet(w, bd, foot, trim(), zc));
    g.add(rbox(w, 0.008, bd + ft, table, 0, top - 0.008, zc + ft / 2, 0.004));                    // mesa
    const bt = clamp(d * 0.045, 0.014, 0.03);
    g.add(rbox(w, h - top + 0.004, bt, body, 0, top - 0.004, -d / 2 + bt / 2, 0.005));            // ressalto traseiro, onde a tampa de vidro apoia
    const n = burnerCount(hint(it), w >= 0.7, w >= 0.88);
    const mx = clamp(w * 0.05, 0.015, 0.04), z0 = -d / 2 + bt + clamp(d * 0.02, 0.006, 0.014), z1 = zs - clamp(d * 0.035, 0.01, 0.024);
    hob(g, 0, (z0 + z1) / 2, w - mx * 2, z1 - z0, top, n, gh, mat.paint('#1e1f22', 0.6));
    // frente: painel dos botões, porta do forno com visor e a gaveta de baixo
    const fh = top - 0.008 - foot, ph = clamp(fh * 0.13, 0.05, 0.11), dh = clamp(fh * 0.16, 0.06, 0.14), gap = 0.004, fw = w - 0.006;
    const yp = top - 0.008 - ph, y0 = foot + dh, doorH = yp - y0 - gap;
    g.add(rbox(fw, ph - gap, ft, glass, 0, yp + gap / 2, zf + ft / 2, 0.005));
    const kr = clamp(ph * 0.2, 0.008, 0.02), kl = Math.min(out + hr - 0.004, 0.026), span = w * 0.76;
    for (let i = 0; i <= n; i++) knob(g, kr, kl, -span / 2 + (span * i) / n, yp + ph / 2, zs, steel());   // um por boca, mais o do forno
    g.add(rbox(fw, doorH, ft, body, 0, y0 + gap / 2, zf + ft / 2, 0.006));
    g.add(box(fw * 0.76, doorH * 0.6, 0.004, glass, 0, y0 + doorH * 0.15, zs));
    for (const k of [0.36, 0.62]) g.add(box(fw * 0.66, 0.0025, 0.001, mat.metal('#4a4d52', 0.5), 0, y0 + doorH * (0.15 + 0.6 * k), zs + 0.0022));   // grades, vistas pelo vidro
    g.add(barHandle(fw * 0.82, mat.chrome(), 0, y0 + doorH - clamp(doorH * 0.07, 0.02, 0.045), zs, { r: hr, out }));
    g.add(rbox(fw, dh - gap, ft, body, 0, foot + gap / 2, zf + ft / 2, 0.006));
    g.add(box(fw * 0.3, clamp(dh * 0.1, 0.006, 0.014), 0.004, trim(), 0, foot + dh * 0.62, zs));
    return g;
  },

  /** Cooktop: gabinete de gavetões (cor principal), tampo de pedra (cor secundária) e o vidro preto com as bocas, num rebaixo
   *  da pedra — as trempes acabam rentes ao tampo, que fica em y = h como o das bancadas vizinhas.
   *  "Indução" ou "elétrico" no texto troca as bocas por zonas lisas desenhadas no vidro; "inox" troca o vidro por uma mesa de inox. */
  cooktop(it) {
    const { w, d, h } = it;
    const t = hint(it), g = grp();
    const body = cabinet(it.color, t, '#efece5');
    const stoneC = it.color2 || (hsl(body.color).l < 0.42 ? '#e4e0d6' : '#3c3f44'), stone = woody(stoneC) ? mat.wood(stoneC) : mat.stone(stoneC);
    const induction = /inducao|vitroceram/.test(t) || (/eletric/.test(t) && !/gas|acendimento|bocas/.test(t));   // "acendimento elétrico" ainda é a gás
    const inox = !induction && /inox/.test(t);
    // gabinete com as medidas da bancada: tampo, beiral da frente, rodapé recuado, fundo escuro das frestas; as laterais ficam
    // rentes ao tampo, para emendar com a bancada e a pia vizinhas sem vão entre as caixas
    const tt = clamp(h * 0.04, 0.02, 0.04), fo = clamp(d * 0.05, 0.012, 0.03);
    const base = clamp(h * 0.11, 0.04, 0.12), yTop = h - tt, W = w, zBack = -d / 2, zs = d / 2 - fo, D = zs - zBack;
    const ft = clamp(D * 0.032, 0.012, 0.02), sheet = 0.003, z0 = zs - ft - sheet, toe = clamp(D * 0.1, 0.025, 0.06);
    g.add(box(W - 0.006, base, zs - toe - zBack, body.dark, 0, 0, (zs - toe + zBack) / 2));       // rodapé recuado
    g.add(upright(W, yTop - base, z0 - zBack, body.m, 0, base, (z0 + zBack) / 2));                // caixa (veios em pé nas laterais)
    g.add(box(W - 0.006, yTop - base - 0.004, sheet, body.dark, 0, base + 0.002, z0 + sheet / 2));
    const yA = base + 0.002, H = yTop - 0.008 - yA, cols = Math.max(1, Math.round(W / 0.85)), cw = W / cols, gap = 0.004;
    for (let c = 0; c < cols; c++) {                                                              // por coluna: uma gaveta rasa e dois gavetões de panelas
      const x = -W / 2 + cw * (c + 0.5);
      let y = yA + H;
      for (const f of [0.24, 0.38, 0.38]) {
        const fh = H * f - gap;
        y -= H * f;
        g.add(panel(cw - gap, fh, ft, body.m, x, y + gap / 2, zs - ft / 2, false));
        g.add(uPull(x, y + gap / 2 + fh * (fh > 0.2 ? 0.66 : 0.5), zs, clamp((cw - gap) * 0.42, 0.05, 0.36), false, body.pull, fo - 0.001));
      }
    }
    // tampo com o rebaixo, a bandeja de inox no fundo e o vidro
    const gh = clamp(h * 0.016, 0.01, 0.015), gt = 0.004, e = 0.003;                              // altura das trempes; espessura do vidro; folga em volta
    const gw = Math.min(W - clamp(w * 0.1, 0.03, 0.14), 0.92), gd = Math.min(d - clamp(d * 0.2, 0.05, 0.16), 0.52);
    const y = h - (induction ? 0.002 : gh + 0.001);                                               // face do vidro: o que fica em cima dele acaba em y = h
    stoneFrame(g, w, d, tt, stone, yTop, gw + e * 2, gd + e * 2);
    g.add(box(gw + e * 2, y - gt - yTop, gd + e * 2, steel(), 0, yTop, 0));
    g.add(rbox(gw, gt, gd, inox ? steel() : blackGlass(), 0, y - gt, 0, 0.0015));
    const strip = clamp(gd * 0.17, 0.035, 0.085), m = clamp(gd * 0.035, 0.006, 0.018);
    const aw = gw - m * 2, ad = gd - strip - m * 2, az = -gd / 2 + m + ad / 2, zk = gd / 2 - strip / 2 - m * 0.3;   // área das bocas; linha dos botões
    if (induction) {
      const ring = mat.basic('#6b6f76', 0.45), cell = Math.min(aw, ad) / 2;
      for (const [sx, sz, k] of [[-1, -1, 0.4], [1, -1, 0.3], [-1, 1, 0.3], [1, 1, 0.4]]) {       // quatro zonas desenhadas no vidro
        g.add(torus(cell * k, 0.0012, ring, (sx * aw) / 4, y, az + (sz * ad) / 4));
        g.add(torus(cell * k * 0.55, 0.001, ring, (sx * aw) / 4, y, az + (sz * ad) / 4));
      }
      for (let i = -2; i <= 2; i++) g.add(box(strip * 0.2, 0.0012, strip * 0.2, mat.glow('#ff6a4a', 0.5), i * strip * 0.5, y - 0.0004, zk));   // comandos de toque
    } else {
      const n = burnerCount(t, gw >= 0.66, false);
      hob(g, 0, az, aw, ad, y, n, gh, inox ? mat.paint('#1e1f22', 0.6) : mat.metal('#8d9095', 0.4));
      const kr = clamp(strip * 0.25, 0.007, 0.02), step = Math.min(kr * 3.3, aw / n), cap = inox ? mat.plastic('#17181b', 0.4) : steel();
      for (let i = 0; i < n; i++) g.add(cyl(kr, gh * 0.9, cap, (i - (n - 1) / 2) * step, y, zk, { rTop: kr * 0.84, seg: 20 }));   // botões em pé, na mesa
    }
    return g;
  },

  /** Torre quente: armário alto (cor principal; madeira por padrão) com gavetão, forno e micro-ondas de embutir (cor secundária;
   *  inox) e duas portas em cima. */
  forno(it) {
    const { w, d, h } = it;
    const t = hint(it), g = grp();
    const body = cabinet(it.color, t, '#b08a5e'), face = finish(it.color2 || INOX), glass = blackGlass(), chrome = mat.chrome();
    // caixa com as medidas do armário alto: rodapé recuado, frentes com fresta de 4 mm sobre fundo escuro, puxadores dentro da caixa
    const p = clamp(d * 0.05, 0.012, 0.03), ft = clamp(d * 0.036, 0.012, 0.02), sheet = 0.003;
    const zBack = -d / 2, zs = d / 2 - p, z0 = zs - ft - sheet, zd = zs - ft / 2, zm = (z0 + zBack) / 2;   // zs = face das frentes
    const base = clamp(h * 0.04, 0.04, 0.1), toe = clamp(d * 0.08, 0.02, 0.05);
    g.add(box(w - 0.006, base, zs - toe - zBack, body.dark, 0, 0, (zs - toe + zBack) / 2));       // rodapé recuado
    g.add(upright(w, h - base, z0 - zBack, body.m, 0, base, zm));                                 // caixa do armário (veios em pé nas laterais)
    g.add(box(w - 0.006, h - base - 0.004, sheet, body.dark, 0, base + 0.002, z0 + sheet / 2));
    const yA = base + 0.002, U = h - 0.002 - yA, gap = 0.004, fw = w - gap, m = clamp(w * 0.02, 0.006, 0.014);
    const hr = clamp(w * 0.013, 0.004, 0.008), out = p - hr - 0.001;                              // barra dos puxadores de inox
    const drawerH = U * 0.19, ovenH = U * 0.3, microH = U * 0.2, upperH = U - drawerH - ovenH - microH;
    let y = yA;
    g.add(panel(fw, drawerH - gap, ft, body.m, 0, y + gap / 2, zd, false));                       // gavetão
    g.add(uPull(0, y + gap / 2 + (drawerH - gap) * 0.66, zs, clamp(fw * 0.42, 0.05, 0.36), false, body.pull, p - 0.001));
    y += drawerH;
    {                                                                                             // forno de embutir: faixa de comandos em cima, porta de vidro com puxador
      const yb = y + gap / 2, yt = y + ovenH - gap / 2, cs = clamp(ovenH * 0.18, 0.03, 0.1), ch = cs - m, yk = yt - cs + ch / 2;
      g.add(rbox(fw, ovenH - gap, ft, face, 0, yb, zd, 0.004));
      g.add(box(fw - m * 2, ch, 0.004, glass, 0, yt - cs, zs));
      const kr = clamp(ch * 0.3, 0.006, 0.018), kl = Math.min(out + hr - 0.004, 0.02);
      for (const s of [-1, 1]) knob(g, kr, kl, s * (fw / 2 - m - kr * 2.4), yk, zs + 0.002, steel());
      digits(g, 4, clamp(fw * 0.16, 0.024, 0.09), ch * 0.3, 0, yk, zs + 0.002, '#ffcf8a');        // relógio
      const dh = yt - cs - m - (yb + m);
      g.add(box(fw - m * 2, dh, 0.006, glass, 0, yb + m, zs));
      for (const k of [0.4, 0.66]) g.add(box((fw - m * 2) * 0.8, 0.0025, 0.001, mat.metal('#4a4d52', 0.5), 0, yb + m + dh * k, zs + 0.0032));   // grades, vistas pelo vidro
      g.add(barHandle(fw * 0.8, chrome, 0, yb + m + dh - clamp(dh * 0.08, 0.016, 0.04), zs + 0.003, { r: hr, out: out - 0.003 }));
    }
    y += ovenH;
    {                                                                                             // micro-ondas de embutir: porta de vidro, puxador em pé e a coluna de comandos
      const yb = y + gap / 2 + m, ih = microH - gap - m * 2, iw = fw - m * 2;
      g.add(rbox(fw, microH - gap, ft, face, 0, y + gap / 2, zd, 0.004));
      const pw = clamp(iw * 0.26, Math.min(0.04, iw * 0.4), 0.16), dw = iw - pw - m, xd = -iw / 2 + dw / 2, xp = iw / 2 - pw / 2;
      g.add(box(dw, ih, 0.006, glass, xd, yb, zs));
      g.add(box(pw, ih, 0.004, glass, xp, yb, zs));
      g.add(barHandle(ih * 0.7, chrome, xd + dw / 2 - clamp(dw * 0.07, 0.012, 0.03), yb + ih / 2, zs + 0.003, { vertical: true, r: hr * 0.9, out: out - 0.003 }));
      digits(g, 4, pw * 0.6, ih * 0.085, xp, yb + ih * 0.84, zs + 0.002, '#8ff0c0');
      for (let i = 0; i < 3; i++) g.add(rbox(pw * 0.62, ih * 0.08, 0.004, mat.plastic('#3d4045', 0.45), xp, yb + ih * (0.58 - i * 0.12), zs + 0.002, 0.002));
      knob(g, clamp(Math.min(pw * 0.2, ih * 0.1), 0.005, 0.018), Math.min(out + hr - 0.004, 0.016), xp, yb + ih * 0.16, zs + 0.002, steel());
    }
    y += microH;
    const doors = w >= 0.5 ? 2 : 1, dw = fw / doors, ph = upperH - gap, len = clamp(ph * 0.24, 0.05, 0.32), off = clamp(ph * 0.08, 0.02, 0.07);
    for (let i = 0; i < doors; i++) {                                                             // portas de cima, com o puxador embaixo (é alto) e do lado que abre
      const x = -fw / 2 + dw * (i + 0.5), pw = dw - (doors > 1 ? gap : 0), s = doors === 2 && i === 1 ? -1 : 1;
      g.add(panel(pw, ph, ft, body.m, x, y + gap / 2, zd, body.wood && ph > pw));
      g.add(uPull(x + s * (pw / 2 - clamp(pw * 0.13, 0.02, 0.05)), y + gap / 2 + off + len / 2, zs, len, true, body.pull, p - 0.001));
    }
    return g;
  },

  /** Micro-ondas de bancada: porta com visor e puxador em pé, relógio, teclado e botão. A cor secundária é a da porta. */
  microondas(it) {
    return counterOven(it, false);
  },

  /** Geladeira: duplex por padrão (freezer em cima, ~30% da altura). Larga (≥ 86 cm) ou "side by side" vira duas portas lado
   *  a lado; "inverse" põe o freezer embaixo; baixa (frigobar) fica com uma porta só. A cor secundária é a dos puxadores. */
  geladeira(it) {
    const t = hint(it);
    const kind = it.h < 1.15 || /frigobar/.test(t) ? 'single' : it.w >= 0.86 || /\bside\b/.test(t) ? 'side' : /invers/.test(t) ? 'inverse' : 'duplex';
    return fridge(it, kind, INOX);
  },

  /** Freezer horizontal: baú branco sobre rodízios, tampa com puxador e fechadura (duas tampas quando é comprido), grade do motor
   *  e termostato na frente. Alto e estreito (ou "vertical" no texto) vira um freezer em pé. A cor secundária é a da tampa. */
  freezer(it) {
    const { w, d, h } = it;
    if (/vertical/.test(hint(it)) || (h >= 1.3 && h > w * 1.2)) return fridge(it, 'single', '#f2f1ed');
    const skin = finish(it.color || '#f2f1ed', 0.3), lidSkin = it.color2 ? finish(it.color2, 0.3) : skin, gray = mat.plastic('#3a3c40', 0.5);
    const g = grp();
    const wr = clamp(h * 0.03, 0.01, 0.03), base = wr * 1.7;                                      // rodízios e o vão embaixo do corpo
    const lidH = clamp(h * 0.075, 0.025, 0.07), grip = clamp(d * 0.035, 0.01, 0.025), hinge = clamp(d * 0.02, 0.006, 0.014);
    const z0 = -d / 2 + hinge, z1 = d / 2 - grip, bd = z1 - z0, zc = (z0 + z1) / 2, zb = z1 - 0.006;   // zb = face da frente do corpo
    const bodyH = h - lidH - base, r = clamp(Math.min(w, bd) * 0.05, 0.008, 0.035);
    g.add(rbox(w - 0.012, bodyH, bd - 0.012, skin, 0, base, zc, r));                              // corpo
    g.add(box(w - 0.03, 0.008, bd - 0.03, mat.rubber('#6d7074'), 0, h - lidH - 0.004, zc));       // borracha da tampa
    const wx = w / 2 - clamp(w * 0.08, 0.02, 0.08), wz = bd / 2 - clamp(bd * 0.12, 0.02, 0.07);
    for (const sx of [-1, 1]) for (const sz of [-1, 1]) g.add(cylX(wr, clamp(w * 0.03, 0.01, 0.03), mat.rubber(), sx * wx, wr, zc + sz * wz, { seg: 18 }));
    const lids = w >= 1.25 ? 2 : 1, lw = w / lids;
    for (let i = 0; i < lids; i++) {
      const x = -w / 2 + lw * (i + 0.5), gw = clamp(lw * 0.26, 0.04, 0.22), hw = clamp(lw * 0.07, 0.02, 0.06);
      g.add(rbox(lw - (lids > 1 ? 0.006 : 0), lidH, bd, lidSkin, x, h - lidH, zc, Math.min(r, lidH * 0.45)));   // tampa
      g.add(rbox(gw, lidH * 0.55, grip + 0.012, gray, x, h - lidH * 0.8, z1 + grip / 2 - 0.006, Math.min(0.006, lidH * 0.2)));   // puxador
      g.add(cylZ(clamp(lidH * 0.14, 0.004, 0.009), 0.005, mat.chrome(), x, h - lidH - clamp(bodyH * 0.06, 0.012, 0.04), zb + 0.0015, { seg: 14 }));   // fechadura
      for (const s of [-1, 1]) g.add(box(hw, lidH * 0.9, hinge + 0.006, gray, x + s * lw * 0.3, h - lidH * 1.2, -d / 2 + (hinge + 0.006) / 2));   // dobradiças
    }
    // na frente, embaixo à direita: a grade do motor, o termostato e as duas luzes
    const gw = clamp(w * 0.22, 0.06, 0.26), gh = clamp(bodyH * 0.16, 0.03, 0.12);
    const gx = w / 2 - 0.006 - r - gw / 2 - clamp(w * 0.02, 0.005, 0.02), gy = base + clamp(bodyH * 0.06, 0.012, 0.04);
    g.add(box(gw, gh, 0.004, mat.plastic('#222326', 0.6), gx, gy, zb));
    for (let i = 0; i < 4; i++) g.add(box(gw * 0.9, gh * 0.08, 0.003, mat.plastic('#55585d', 0.5), gx, gy + gh * (0.14 + i * 0.22), zb + 0.003));
    const kx = gx - gw / 2 - clamp(w * 0.05, 0.02, 0.05), lr = clamp(gh * 0.05, 0.002, 0.005);
    knob(g, clamp(gh * 0.2, 0.005, 0.016), Math.min(0.01, grip * 0.6), kx, gy + gh * 0.32, zb, gray);
    g.add(cylZ(lr, 0.003, mat.glow('#58e07a', 0.6), kx - lr * 3, gy + gh * 0.82, zb + 0.0015, { seg: 10 }));
    g.add(cylZ(lr, 0.003, mat.glow('#ff5a3c', 0.5), kx + lr * 3, gy + gh * 0.82, zb + 0.0015, { seg: 10 }));
    const bw = clamp(w * 0.1, 0.02, 0.09);
    g.add(rbox(bw, bw * 0.2, 0.003, mat.chrome(), -w / 2 + 0.006 + r + bw / 2 + clamp(w * 0.03, 0.006, 0.03), base + bodyH * 0.84, zb, 0.001));   // plaquinha da marca
    return g;
  },

  /** Coifa de parede: aba embaixo (y = 0), pirâmide e a chaminé subindo até y = h, encostada atrás; por baixo, os filtros e a luz.
   *  "Vidro" no texto troca a pirâmide por um dossel de vidro plano com a caixa do motor. A cor secundária é a da chaminé. */
  coifa(it) {
    const { w, d, h } = it;
    const skin = finish(it.color || INOX), ductSkin = it.color2 ? finish(it.color2) : skin, filter = mat.metal('#9c9fa3', 0.55), slat = mat.metal('#6b6e72', 0.6);
    const g = grp();
    const dw = clamp(w * 0.42, Math.min(w, 0.08), 0.34), dd = clamp(d * 0.52, Math.min(d, 0.06), 0.3);   // chaminé
    const rim = clamp(h * 0.08, 0.012, 0.06);
    let neck, uw, ud, zFace, yFace, hFace;                    // onde começa a chaminé; área dos filtros; frente onde ficam os comandos
    if (/vidro/.test(hint(it))) {
      const bh = clamp(h * 0.13, 0.025, 0.09), bw = Math.min(w * 0.64, dw + 0.18), bdp = Math.min(d * 0.72, dd + 0.12);
      g.add(rbox(w, 0.008, d - 0.004, mat.glass('#a3b8bd', 0.5), 0, bh * 0.4, -0.002, 0.003));     // dossel de vidro
      g.add(rbox(bw, bh - 0.004, bdp, skin, 0, 0.004, -d / 2 + bdp / 2, 0.005));                   // caixa do motor
      neck = bh; uw = bw - 0.03; ud = bdp - 0.03; zFace = -d / 2 + bdp; yFace = 0.004; hFace = bh - 0.004;
    } else {
      const pyr = Math.max(0.01, Math.min(clamp(h * 0.3, 0.04, 0.24), h * 0.8 - rim));
      g.add(rbox(w, rim - 0.004, d - 0.004, skin, 0, 0.004, -0.002, 0.004));                       // aba
      g.add(frustum(w - 0.012, d - 0.008, dw + 0.03, dd + 0.015, pyr, skin, 0, rim, -0.004, -d / 2 + (dd + 0.015) / 2 + 0.004));   // pirâmide de costas retas
      neck = rim + pyr; uw = w - 0.06; ud = d * 0.56; zFace = d / 2 - 0.004; yFace = 0.004; hFace = rim - 0.004;
    }
    const lower = (h - neck) * 0.55, up = neck + lower, uh = h - up;                               // chaminé em duas peças: a de cima encaixa na de baixo
    g.add(box(dw, lower, dd, ductSkin, 0, neck, -d / 2 + dd / 2));
    g.add(box(dw - 0.012, uh, dd - 0.006, ductSkin, 0, up, -d / 2 + (dd - 0.006) / 2));
    for (const s of [-1, 1]) {                                                                     // respiros dos dois lados
      for (let i = 0; i < 3; i++) g.add(box(0.002, clamp(uh * 0.035, 0.003, 0.008), dd * 0.5, trim(), s * (dw / 2 - 0.006), up + uh * (0.56 + i * 0.1), -d / 2 + dd * 0.5));
    }
    // por baixo: dois filtros de alumínio (com as aletas) e a luz, na frente
    const fw = uw / 2 - 0.004, zl = clamp(ud * 0.16, 0.012, 0.05), fd = ud - zl - 0.012, fz = -d / 2 + 0.014 + fd / 2;
    for (const s of [-1, 1]) {
      g.add(box(fw, 0.006, fd, filter, s * (fw / 2 + 0.004), 0.0015, fz));
      for (let i = 0; i < 4; i++) g.add(box(fw * 0.86, 0.003, fd * 0.07, slat, s * (fw / 2 + 0.004), 0, fz + fd * (i - 1.5) * 0.22));
    }
    const lamp = box(uw * 0.5, 0.006, zl * 0.6, mat.glow('#fff1cf', 0.8), 0, 0, -d / 2 + 0.014 + fd + 0.008 + zl * 0.3);
    g.add(tag(lamp, 'lamp'));
    const cw = clamp(w * 0.2, 0.03, 0.14), br = clamp(hFace * 0.13, 0.002, 0.006);                 // comandos na frente
    g.add(box(cw, hFace * 0.56, 0.003, blackGlass(), 0, yFace + hFace * 0.22, zFace + 0.0005));
    for (let i = -1; i <= 1; i++) g.add(cylZ(br, 0.002, mat.chrome(), i * cw * 0.28, yFace + hFace * 0.5, zFace + 0.003, { seg: 12 }));
    return g;
  },

  /** Lava-louças de piso: porta lisa com puxador de barra, painel de comandos no alto, tampo e rodapé recuado.
   *  A cor secundária é a do painel. */
  lava_loucas(it) {
    const { w, d, h } = it;
    const color = it.color || INOX, skin = finish(color), panelSkin = it.color2 ? finish(it.color2) : blackGlass();
    const g = grp();
    const kick = clamp(h * 0.1, 0.03, 0.1), tt = clamp(h * 0.03, 0.01, 0.028);
    const hr = clamp(w * 0.014, 0.005, 0.009), out = clamp(d * 0.045, 0.012, 0.028), ft = clamp(d * 0.035, 0.01, 0.022);
    const zf = d / 2 - out - hr - ft, bd = zf + d / 2, zc = zf - bd / 2, zs = zf + ft;
    g.add(box(w - 0.02, kick, bd - 0.04, trim(), 0, 0, zc - 0.01));                               // rodapé recuado, com dois respiros
    for (let i = 0; i < 2; i++) g.add(box(w * 0.5, kick * 0.1, 0.003, mat.plastic('#44474c', 0.5), 0, kick * (0.35 + i * 0.25), zf - 0.03));
    g.add(rbox(w, h - kick - tt, bd, skin, 0, kick, zc, 0.008));                                  // corpo
    g.add(rbox(w, tt, bd + ft, isSteel(color) ? mat.paint('#3a3c40', 0.5) : finish(shade(color, 0.92)), 0, h - tt, zc + ft / 2, Math.min(0.005, tt * 0.4)));   // tampo
    const fh = h - kick - tt, ph = clamp(fh * 0.14, 0.04, 0.12), gap = 0.004, fw = w - 0.006, yp = h - tt - ph, dh = yp - kick - gap;
    g.add(rbox(fw, ph - gap, ft, panelSkin, 0, yp + gap / 2, zf + ft / 2, 0.005));                // painel de comandos
    g.add(rbox(fw, dh, ft, skin, 0, kick + gap / 2, zf + ft / 2, 0.006));                         // porta
    g.add(barHandle(fw * 0.72, mat.chrome(), 0, yp - clamp(fh * 0.05, 0.016, 0.045), zs, { r: hr, out }));
    g.add(box(fw - 0.03, 0.003, 0.002, mat.plastic('#55585d', 0.5), 0, kick + dh * 0.12, zs));    // friso da porta
    const yc = yp + ph / 2, bh = clamp(ph * 0.2, 0.006, 0.02);
    g.add(cylZ(clamp(ph * 0.17, 0.005, 0.016), 0.004, mat.chrome(), -fw * 0.38, yc, zs + 0.001, { seg: 18 }));   // liga/desliga
    digits(g, 3, clamp(w * 0.1, 0.016, 0.08), bh * 1.2, -fw * 0.1, yc, zs, '#a6ecff');            // visor
    for (let i = 0; i < 4; i++) g.add(rbox(w * 0.05, bh, 0.004, mat.plastic('#4a4d52', 0.4), fw * (0.1 + i * 0.085), yc - bh / 2, zs, 0.002));   // programas
    return g;
  },

  /** Bebedouro de coluna: gabinete branco com o nicho das duas torneiras e a pingadeira, e o garrafão azul de boca para baixo.
   *  A cor secundária é a do garrafão. */
  bebedouro(it) {
    const { w, d, h } = it;
    const color = it.color || '#f1f0ec', skin = finish(color, 0.35), g = grp();
    const s = Math.min(w, d), colH = h * 0.64, fh = clamp(h * 0.02, 0.005, 0.025);
    const r = clamp(s * 0.045, 0.004, 0.016), ct = clamp(w * 0.09, r * 2.3, Math.max(r * 2.3, 0.035));   // canto do gabinete; laterais do nicho
    const fd = d - 0.004, zc = -0.002, zs = d / 2 - 0.004;                                        // o gabinete recua 4 mm: porta e luzes ficam em relevo
    const yn0 = fh + (colH - fh) * 0.52, yn1 = fh + (colH - fh) * 0.86, nd = clamp(d * 0.34, 0.02, 0.14);   // nicho: de onde até onde, e a fundura
    g.add(box(w * 0.9, fh, fd * 0.9, trim(), 0, 0, zc));                                          // base
    g.add(rbox(w, yn0 - fh, fd, skin, 0, fh, zc, r));                                             // gabinete de baixo
    g.add(rbox(w, colH - yn1, fd, skin, 0, yn1, zc, r));                                          // testa, acima do nicho
    g.add(rbox(w - ct, yn1 - yn0 + r * 2, fd - nd, skin, 0, yn0 - r, zc - nd / 2, r));            // fundo e laterais do nicho
    for (const sx of [-1, 1]) g.add(rbox(ct, yn1 - yn0 + r * 2, fd, skin, sx * (w / 2 - ct / 2), yn0 - r, zc, r));
    const nw = w - ct * 2, zn = zs - nd, nh = yn1 - yn0;
    g.add(box(nw, nh, 0.004, mat.plastic('#d5dade', 0.4), 0, yn0, zn + 0.001));                   // fundo cinza-claro
    const th = clamp(nh * 0.07, 0.004, 0.014);
    g.add(rbox(nw - 0.004, th, nd - 0.004, mat.plastic('#c9cdd1', 0.4), 0, yn0, zn + nd / 2, 0.003));   // pingadeira e a grade
    g.add(box(nw * 0.8, 0.002, nd * 0.7, mat.plastic('#3a3c40', 0.5), 0, yn0 + th, zn + nd / 2));
    const tr = clamp(nw * 0.045, 0.003, 0.012), tl = nd * 0.55, ty = yn1 - clamp(nh * 0.2, 0.01, 0.04), white = mat.plastic('#f4f4f2', 0.4);
    for (const [sx, key] of [[-1, '#2f7fd6'], [1, '#d6453c']]) {                                  // torneiras: a azul gela, a vermelha é natural
      const x = sx * nw * 0.24;
      g.add(cylZ(tr, tl, white, x, ty, zn + tl / 2, { seg: 16 }));
      g.add(cyl(tr * 0.7, tr * 2.2, white, x, ty - tr * 2.6, zn + tl - tr, { seg: 12 }));
      g.add(rbox(tr * 2.6, tr * 0.9, tr * 2.6, mat.plastic(key, 0.4), x, ty + tr * 0.8, zn + tl - tr * 1.3, tr * 0.3));
    }
    const dh = yn0 - fh, lr = clamp(w * 0.012, 0.002, 0.006), uy = (yn1 + colH) / 2;
    g.add(rbox(w * 0.78, dh * 0.8, 0.006, finish(shade(color, 0.96), 0.35), 0, fh + dh * 0.08, zs, 0.002));   // porta do gabinete e o puxador embutido
    g.add(box(w * 0.2, clamp(dh * 0.03, 0.004, 0.012), 0.003, trim(), 0, fh + dh * 0.8, zs + 0.002));
    g.add(cylZ(lr, 0.003, mat.glow('#ff5a3c', 0.5), -w * 0.1, uy, zs + 0.0015, { seg: 10 }));     // luzes: ligado e gelando
    g.add(cylZ(lr, 0.003, mat.glow('#58e07a', 0.6), w * 0.1, uy, zs + 0.0015, { seg: 10 }));
    // garrafão de 20 litros de boca para baixo, encaixado no funil do alto
    const R = s * 0.42, ch = clamp(h * 0.03, 0.006, 0.03), gy = colH + ch * 0.5, gl = h - gy;
    g.add(cyl(R * 0.62, ch, mat.plastic('#dfe3e6', 0.4), 0, colH - 0.002, 0, { rTop: R * 0.5, seg: 28 }));
    const jug = [[R * 0.2, 0], [R * 0.2, gl * 0.08], [R * 0.5, gl * 0.16], [R * 0.84, gl * 0.25], [R * 0.97, gl * 0.31], [R, gl * 0.37],   // gargalo e ombro
      [R, gl * 0.5], [R * 0.94, gl * 0.52], [R, gl * 0.54], [R, gl * 0.7], [R * 0.94, gl * 0.72], [R, gl * 0.74],                        // corpo com dois frisos
      [R, gl * 0.93], [R * 0.95, gl * 0.975], [R * 0.75, gl], [0.001, gl]];                                                              // fundo, virado para cima
    g.add(lathe(jug, mat.glass(it.color2 || '#3f95e6', 0.55), 0, gy, 0, 32));
    return g;
  },

  /** Lixeira de pedal: redonda quando a caixa é quase quadrada, retangular quando não (ou se o texto pedir); a cor principal
   *  cinza dá inox, as outras dão plástico. A cor secundária é a da tampa. */
  lixeira(it) {
    const { w, d, h } = it;
    const color = it.color || INOX, metal = isSteel(color);
    const skin = metal ? mat.metal(color, 0.3) : mat.plastic(color, 0.45), dark = mat.plastic('#1d1e21', 0.55);
    const lidSkin = it.color2 ? (isSteel(it.color2) ? mat.metal(it.color2, 0.3) : mat.plastic(it.color2, 0.45)) : metal ? skin : mat.plastic(shade(color, 0.8), 0.45);
    const g = grp();
    const po = clamp(d * 0.1, 0.008, 0.04), hg = clamp(d * 0.03, 0.003, 0.012);                   // o pedal sai na frente; a dobradiça, atrás
    const fd = d - po - hg, zc = (hg - po) / 2;
    const baseH = clamp(h * 0.06, 0.008, 0.035), lidH = clamp(h * 0.1, 0.012, 0.06), bodyH = h - baseH - lidH, ring = clamp(h * 0.025, 0.004, 0.014);
    const round = !/retang|quadrad/.test(hint(it)) && Math.max(w, fd) / Math.min(w, fd) <= 1.22;
    let front, pw;                                                                                 // frente do corpo e largura do pedal
    if (round) {
      const R = Math.min(w, fd) / 2;
      g.add(cyl(R, baseH, dark, 0, 0, zc, { seg: 40 }));                                           // base de plástico
      g.add(cyl(R * 0.97, bodyH, skin, 0, baseH, zc, { seg: 44 }));                                // corpo
      g.add(cyl(R * 0.985, ring, dark, 0, h - lidH - ring * 0.7, zc, { seg: 44 }));                // aro do balde interno
      g.add(lathe([[R * 0.97, 0], [R * 0.97, lidH * 0.3], [R * 0.9, lidH * 0.68], [R * 0.6, lidH * 0.94], [0.001, lidH]], lidSkin, 0, h - lidH, zc, 44));   // tampa abaulada
      g.add(box(clamp(w * 0.2, 0.015, 0.07), lidH * 0.9, hg + R * 0.07, dark, 0, h - lidH * 1.3, zc - R + (R * 0.07 - hg) / 2));   // dobradiça
      front = zc + R; pw = clamp(w * 0.3, 0.02, 0.11);
    } else {
      const r = clamp(Math.min(w, fd) * 0.16, 0.006, 0.05);
      g.add(rbox(w - 0.004, baseH + r, fd - 0.004, dark, 0, 0, zc, r));                            // base de plástico
      g.add(rbox(w, bodyH, fd, skin, 0, baseH, zc, r));                                            // corpo
      g.add(box(w - r, ring, fd - r, dark, 0, h - lidH - ring * 0.5, zc));                         // fresta da tampa
      g.add(rbox(w, lidH, fd, lidSkin, 0, h - lidH, zc, Math.min(r, lidH * 0.45)));                // tampa
      g.add(box(w * 0.5, lidH * 0.9, hg + 0.006, dark, 0, h - lidH * 1.3, -d / 2 + (hg + 0.006) / 2));   // dobradiça
      front = zc + fd / 2; pw = clamp(w * 0.42, 0.03, 0.22);
    }
    const k = clamp(fd * 0.12, 0.008, 0.04), pl = po + k - 0.001, pt = clamp(h * 0.022, 0.004, 0.012);   // pedal: entra na base e sai até a frente da caixa
    const pedal = grp(rbox(pw, pt, pl, metal ? skin : dark, 0, -pt / 2, 0, 0.003));
    if (metal) for (const z of [0.12, 0.3]) pedal.add(box(pw * 0.8, 0.002, pl * 0.07, mat.rubber(), 0, pt / 2 - 0.001, pl * z));   // borrachas antiderrapantes
    pedal.position.set(0, baseH * 0.3 + pt / 2 + pl * 0.06, front + (po - k) / 2 - 0.0005);
    pedal.rotation.x = -0.1;
    g.add(pedal);
    return g;
  },

  /** Pequeno eletrodoméstico de bancada. A forma sai do rótulo e dos detalhes: liquidificador, torradeira, air fryer, batedeira,
   *  panela elétrica, chaleira, forninho, purificador de água, sanduicheira — sem pista nenhuma, uma cafeteira. */
  eletro(it) {
    const t = hint(it);
    if (/cafe|expresso|espresso/.test(t)) return coffeeMaker(it);
    if (/liquidificador|blender|processador|espremedor|centrifuga|mixer/.test(t)) return blender(it);
    if (/torradeira|tostadeira/.test(t)) return toaster(it);
    if (/air ?fryer|fritadeira/.test(t)) return airFryer(it);
    if (/batedeira/.test(t)) return standMixer(it);
    if (/panela|arroz|pressao/.test(t)) return riceCooker(it, t);
    if (/chaleira/.test(t)) return kettle(it);
    if (/micro-?ondas/.test(t)) return counterOven(it, false);
    if (/forn/.test(t)) return counterOven(it, true);
    if (/purificador|filtro/.test(t)) return purifier(it);
    if (/sanduicheira|misteira|grill|tostex|waffle/.test(t)) return sandwichMaker(it);
    return coffeeMaker(it);
  },
};
