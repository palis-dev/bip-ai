/* Casa 3D — móveis de jantar e os gabinetes da cozinha: mesas com as cadeiras em volta, cadeira e banqueta avulsas,
 * bancada, ilha, pia e os armários (aéreo, baixo e alto). O contrato dos construtores está no topo de estar.js.
 *
 * Três regras valem para o arquivo todo:
 *  - nas mesas, w × d × h é a MESA: as cadeiras (it.seats) ficam em volta, meio encaixadas sob o tampo;
 *  - o tampo de mesa, bancada, ilha e pia termina exatamente em y = h e fica livre: é ali que o visualizador apoia o que
 *    a planta põe "sobre" o móvel (micro-ondas, cafeteira, vaso);
 *  - puxador não sai da caixa: as portas ficam um pouco para dentro (sob o beiral do tampo) para ele caber.
 */
import { THREE, ball, box, cyl, extrude, grp, lathe, mat, mix, rbox, shade, slab, tube } from '../kit.js';

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const lerp = (a, b, t) => a + (b - a) * t;
const UP = new THREE.Vector3(0, 1, 0);
const BLACK = '#27282b', STEEL = '#b9bcc0', GRAPHITE = '#565a5e';   // ferragens escuras e claras; o cinza padrão dos estofados

// ---------------------------------------------------------------------------------------------- pistas e acabamentos
/** Pistas de variante — material + rótulo + detalhes, em minúsculas e sem acento ("Tampo de MÁRMORE" → "tampo de marmore"). */
function hints(it) {
  return `${it.material || ''} ${it.label || ''} ${it.details || ''}`.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, ' ');
}
/** Alguma das palavras aparece? Casa pelo começo da palavra: 'estofad' pega "estofada" e "estofado". */
const has = (text, ...words) => new RegExp(`\\b(?:${words.join('|')})`).test(text);

/** Matiz, saturação e luminosidade como o olho vê (sRGB): o `lightness` do kit mede no espaço linear, onde um carvalho médio já conta como escuro. */
function hsl(color) {
  const out = { h: 0, s: 0, l: 0 };
  new THREE.Color(color).getHSL(out, THREE.SRGBColorSpace);
  return out;
}
const lightness = (color) => hsl(color).l;

/** A cor parece madeira (marrons e caramelos)? Então a peça ganha veios; senão é laca lisa. */
function woody(color) {
  if (!color) return false;
  const { h, s, l } = hsl(color);
  return h > 0.035 && h < 0.125 && s > 0.14 && s < 0.66 && l > 0.16 && l < 0.74;
}

/** Acabamento do corpo de um armário: { color, wood, m }. Sem cor, vale o padrão do tipo (ou madeira, se o rótulo pedir). */
function finish(color, text, fallback) {
  const c = color || (has(text, 'madeira', 'amadeirad') && !woody(fallback) ? '#b08a5e' : fallback);
  const wood = woody(c);
  return { color: c, wood, m: wood ? mat.wood(c) : mat.paint(c, 0.42) };
}

/** O escuro de rodapés e frestas: quase preto, puxado para a cor do móvel (a mistura do kit é linear, por isso tão perto de 1). */
const shadowTone = (color) => mat.basic(mix(color, '#0b0c0d', 0.955), 0.85);

/** Puxadores e ferragens: pretos sobre frente clara, aço escovado sobre frente escura (é o que faz a porta "ler" de longe). */
const hardware = (color) => (lightness(color) > 0.5 ? mat.metal(BLACK, 0.42) : mat.metal(STEEL, 0.3));

/** Tampo de bancada: { color, m } — pedra por padrão; inox ou madeira quando o rótulo ou a cor pedem.
 * "Pia de inox" e "tampo em aço inox" são tampo de inox; "pia de granito com cuba de inox" continua de pedra. */
function counter(color, text, fallback) {
  if (/\b(?:pia|bancada|ilha|balcao|tampo)\s+(?:de\s+|em\s+)?(?:aco\s+)?inox/.test(text)) return { color: color || '#c6cacd', m: mat.metal(color || '#c6cacd', 0.3) };
  if (woody(color)) return { color, m: mat.wood(color) };
  const c = color || (has(text, 'marmore', 'quartzo') ? '#e9e6df' : fallback);
  return { color: c, m: mat.stone(c) };
}

// ---------------------------------------------------------------------------------------------- formas locais
/** Peça em pé (perna, porta, ripa) feita deitada e girada: assim os veios da madeira correm ao comprido, na vertical. */
function upright(w, h, d, material, x, y, z, r = 0) {
  const m = r > 0 ? rbox(h, w, d, material, 0, 0, 0, r) : box(h, w, d, material);
  m.rotation.z = Math.PI / 2;
  m.position.set(x, y + h / 2, z);
  return m;
}

/** Painel de porta ou gaveta; com `grain`, os veios ficam na vertical (porta de madeira). */
function panel(w, h, t, material, x, y, z, grain = false) {
  return grain ? upright(w, h, t, material, x, y, z, 0.004) : rbox(w, h, t, material, x, y, z, 0.004);
}

/** Peça recortada de perfil: `pts` = [[z, y], …] é a silhueta vista de lado e `t` a espessura em X (veios ao comprido). */
function sideCut(pts, t, material, x) {
  const m = extrude(pts.map(([z, y]) => [y, z]), t, material, x, 0, 0);
  m.rotation.set(Math.PI / 2, Math.PI / 2, 0);   // X do perfil → altura, Y do perfil → Z, espessura → X
  return m;
}

/** Haste reta de `a` até `b` ([x, y, z]): pés inclinados, travessas, trilhos. `o.rTop` afina ou engrossa a ponta `b`. */
function rod(a, b, r, material, o = {}) {
  const A = new THREE.Vector3(a[0], a[1], a[2]), B = new THREE.Vector3(b[0], b[1], b[2]);
  const m = cyl(r, A.distanceTo(B), material, 0, 0, 0, { rTop: o.rTop ?? r, seg: o.seg ?? 12 });
  m.position.copy(A).lerp(B, 0.5);
  m.quaternion.setFromUnitVectors(UP, B.sub(A).normalize());
  return m;
}

/** Puxador alça (um tubo dobrado em U) que sai `p` da face `z`: em pé nas portas, deitado nas gavetas. */
function pull(x, y, z, len, vertical, material, p = 0.028) {
  const r = clamp(p * 0.2, 0.0035, 0.006), out = p - r, c = Math.min(out * 0.4, len * 0.2), half = len / 2;
  const path = [[-half, -0.004], [-half, out - c], [-half + c, out], [half - c, out], [half, out - c], [half, -0.004]];   // [ao longo, para fora]
  return tube(path.map(([a, o]) => (vertical ? [x, y + a, z + o] : [x + a, y, z + o])), r, material, { seg: 16 });
}

/**
 * Contorno de um retângulo de cantos arredondados no chão ([[x, z], …]), partido em duas metades na linha x = `xs`:
 * `right` vai do meio da borda z0 ao meio da borda z1 pelo lado x1, `left` volta pelo lado x0 e `all` é a volta inteira.
 * A metade de fora + a metade (invertida) de um furo formam um "C": é como o tampo da pia abre o lugar da cuba.
 */
function outline(x0, z0, x1, z1, r, xs = (x0 + x1) / 2) {
  r = Math.max(0, Math.min(r, (x1 - x0) / 2 - 1e-3, (z1 - z0) / 2 - 1e-3));
  const arc = (cx, cz, a0) => (r < 1e-4 ? [[cx, cz]] : [0, 1, 2, 3].map((i) => [cx + Math.cos(a0 + (i * Math.PI) / 6) * r, cz + Math.sin(a0 + (i * Math.PI) / 6) * r]));
  const right = [[xs, z0], ...arc(x1 - r, z0 + r, -Math.PI / 2), ...arc(x1 - r, z1 - r, 0), [xs, z1]];
  const left = [[xs, z1], ...arc(x0 + r, z1 - r, Math.PI / 2), ...arc(x0 + r, z0 + r, Math.PI), [xs, z0]];
  return { right, left, all: right.concat(left.slice(1, -1)) };
}
const ringHalf = (outer, hole, side) => outer[side].concat(hole[side].slice().reverse());

/** Placa deitada com o contorno `pts` e espessura `t`, apoiada em `y`. O UV sai em metros: o grão da pedra fica do mesmo
 * tamanho em qualquer bancada (uma caixa esticaria as pintinhas ao comprido). */
function plate(pts, t, material, y) {
  const m = extrude(pts.map(([x, z]) => [x, -z]), t, material, 0, y + t / 2, 0);
  m.rotation.x = -Math.PI / 2;
  return m;
}

// ---------------------------------------------------------------------------------------------- cadeiras e mesas
/** "Pés de ferro", "estrutura de metal", "base cromada": só a estrutura é de metal — o assento segue o resto do rótulo. */
const METAL_LEGS = /\b(?:pes?|pernas?|estrutura|armacao|base)\s+(?:de\s+|em\s+)?(?:metal|ferro|aco\b|inox|aluminio|cromad)\w*/;

/** O que o texto diz da cadeira: { style, frame } (frame = cor da estrutura quando ele pede pés de metal). */
function chairLook(text) {
  const rest = text.replace(METAL_LEGS, ' '), frame = METAL_LEGS.test(text) ? BLACK : null;
  if (has(rest, 'plastic', 'acrilic', 'polipropileno')) return { style: 'plastico', frame };
  if (has(rest, 'couro', 'corino')) return { style: 'couro', frame };
  if (has(rest, 'estofad', 'acolchoad', 'tecido', 'veludo', 'linho')) return { style: 'estofada', frame };
  if (has(rest, 'ferro', 'metal', 'aluminio', 'inox', 'aco\\b')) return { style: 'metal', frame };
  if (has(rest, 'madeira')) return { style: 'madeira', frame };
  return { style: 'estofada', frame };
}

/**
 * Cadeira de jantar, de frente para +Z: pernas de trás e montantes do encosto numa peça só (recortada de perfil), assento,
 * faixa curva no encosto e travessas em H. `color` é o assento/encosto; `o.frame` a estrutura; `o.seat` a altura do assento.
 * `o.style`: estofada (padrão) | couro | madeira | plastico | metal.
 */
function chair(w, d, h, color, o = {}) {
  const style = o.style || 'estofada', padded = style === 'estofada' || style === 'couro';
  const metalFrame = o.frame && !woody(o.frame) ? mat.metal(o.frame, 0.45) : null;   // estrutura numa cor que não é de madeira: metal pintado
  let soft, frame;
  if (style === 'madeira') {
    const c = color || '#a67c52';
    soft = mat.wood(c); frame = metalFrame || mat.wood(o.frame || shade(c, 0.88));
  } else if (style === 'plastico') {
    soft = mat.plastic(color || '#f1efe9', 0.4); frame = metalFrame || (o.frame ? mat.wood(o.frame) : soft);
  } else if (style === 'metal') {
    soft = mat.metal(color || BLACK, 0.5); frame = metalFrame || soft;
  } else {
    soft = style === 'couro' ? mat.leather(color || '#7a4a2c') : mat.fabric(color || GRAPHITE);
    frame = metalFrame || mat.wood(o.frame || '#7d5c3e');
  }
  const edge = 0.004;                                                  // as pernas ficam um fio para dentro do assento
  const lt = clamp(Math.min(w, d) * 0.075, 0.018, 0.036);              // espessura das pernas
  const seatTop = clamp(o.seat ?? Math.min(0.47, h * 0.5), h * 0.25, h * 0.72);
  const sp = padded ? clamp(h * 0.062, 0.028, 0.06) : clamp(h * 0.03, 0.014, 0.028);   // espessura do assento
  const yLeg = seatTop - sp, backH = h - seatTop;
  const bandH = clamp(backH * (padded ? 0.44 : 0.34), 0.04, 0.26), bandR = clamp(lt * 0.4, 0.006, 0.014);
  const bow = clamp(w * 0.07, 0.008, 0.035), lean = clamp(backH * 0.09, 0.006, 0.045);   // curva e inclinação do encosto
  const kneeT = lt * 1.2, footT = lt * 0.8, topT = Math.max(lt * 0.85, bandR * 2 + 0.004);
  const fc = 1 - bandH / (2 * backH), midT = lerp(kneeT, topT, fc);
  // o "joelho" (onde a perna de trás encontra o assento) avança o bastante para a curva do encosto caber dentro da caixa
  const rake = Math.max(lt * 0.4, bow + bandR + lean + ((kneeT - topT) / 2) * (1 - fc) - midT / 2 + 0.003);
  const zr = -d / 2, knee = zr + rake, footZ = zr + rake * 0.3, xl = w / 2 - edge - lt / 2;
  const inset = clamp(d * 0.03, 0.008, 0.02), zf = d / 2 - inset, fr = inset - edge;   // pernas da frente: quase a prumo
  const g = grp();
  for (const s of [-1, 1]) {
    g.add(sideCut([[footZ, 0], [footZ + footT, 0], [knee + kneeT, seatTop], [knee - lean + topT, h], [knee - lean, h], [knee, seatTop]], lt, frame, s * xl));
    g.add(sideCut([[zf + fr - footT, 0], [zf + fr, 0], [zf, yLeg], [zf - kneeT, yLeg]], lt, frame, s * xl));
  }
  const ah = clamp(h * 0.05, 0.02, 0.05), za = knee + kneeT / 2, zb = zf - kneeT / 2;
  g.add(box(xl * 2, ah, zb - za, frame, 0, yLeg - ah, (za + zb) / 2));                                  // saia do assento
  const seatD = d / 2 - (knee - edge);
  g.add(rbox(w, sp, seatD, soft, 0, yLeg, d / 2 - seatD / 2, Math.min(padded ? 0.022 : 0.01, sp * 0.45)));   // assento (abraça os montantes)
  // encosto: um tubo curvo "amassado" na vertical vira uma faixa de seção oval, com as pontas dentro dos montantes
  const yc = h - 0.003 - bandH / 2, f = (yc - seatTop) / backH, ze = knee - lean * f + lerp(kneeT, topT, f) / 2;
  const arc = [];
  for (let i = 0; i <= 6; i++) { const u = i / 3 - 1; arc.push([u * xl, 0, -bow * (1 - u * u)]); }
  const band = tube(arc, bandR, soft, { seg: 18, tension: 0.5 });
  band.scale.y = bandH / (2 * bandR);
  band.rotation.x = -Math.atan2(lean + (kneeT - topT) / 2, backH);
  band.position.set(0, yc, ze);
  g.add(band);
  if (style !== 'plastico') {                                                                          // travessas em H
    const ys = seatTop * 0.36;
    const z0 = lerp(footZ + footT / 2, knee + kneeT / 2, ys / seatTop), z1 = lerp(zf + fr - footT / 2, zf - kneeT / 2, ys / yLeg);
    for (const s of [-1, 1]) g.add(box(lt * 0.5, lt * 0.72, z1 - z0, frame, s * xl, ys, (z0 + z1) / 2));
    g.add(box(xl * 2, lt * 0.6, lt * 0.5, frame, 0, ys + lt * 0.06, (z0 + z1) / 2));
  }
  return g;
}

/** Espalha cópias da cadeira-modelo nas vagas [{ x, z, ry }], com um tantinho de desalinho para parecer casa de verdade. */
function seatChairs(g, model, spots, rnd) {
  spots.forEach((s, i) => {
    const c = i < spots.length - 1 ? model.clone() : model, out = rnd() * 0.02;   // "puxada": um pouco para trás, longe da mesa
    c.position.set(s.x - Math.sin(s.ry) * out, 0, s.z - Math.cos(s.ry) * out);
    c.rotation.set(0, s.ry + (rnd() - 0.5) * 0.07, 0);                 // os três ângulos: a cópia de uma peça já girada traz x e z = π
    g.add(c);
  });
}

/** `n` pontos igualmente espaçados ao longo de uma elipse de semieixos `a` (X) e `b` (Z), com a normal para fora (nx, nz) em cada um. */
function aroundEllipse(a, b, n) {
  const N = 360, acc = [0];
  const at = (t) => [Math.sin(t) * a, Math.cos(t) * b];
  for (let i = 1; i <= N; i++) { const p = at(((i - 1) / N) * Math.PI * 2), q = at((i / N) * Math.PI * 2); acc.push(acc[i - 1] + Math.hypot(q[0] - p[0], q[1] - p[1])); }
  const out = [];
  for (let k = 0, j = 0; k < n; k++) {
    const target = ((k + 0.5) / n) * acc[N];                           // meio passo de folga: o desenho fica simétrico nos dois eixos
    while (j < N - 1 && acc[j + 1] < target) j += 1;
    const t = ((j + (target - acc[j]) / (acc[j + 1] - acc[j])) / N) * Math.PI * 2, [x, z] = at(t), len = Math.hypot(Math.sin(t) / a, Math.cos(t) / b);
    out.push({ x, z, nx: Math.sin(t) / a / len, nz: Math.cos(t) / b / len });
  }
  return out;
}

/** Do que é a mesa: { top, base, glass, tone (cor do tampo), frame (madeira que as cadeiras acompanham, ou null) }. */
function tableFinish(color, text) {
  const dark = mat.metal(BLACK, 0.45);
  if (has(text, 'vidro')) {
    return { top: mat.glass('#cfe3ea', 0.3), base: !color ? dark : woody(color) ? mat.wood(color) : mat.metal(color, 0.4), glass: true, tone: '#cfe3ea',
      frame: woody(color) ? color : null };
  }
  if (has(text, 'marmore', 'granito', 'pedra', 'quartzo', 'porcelanato')) {
    const c = color || '#e8e4db';
    return { top: mat.stone(c), base: dark, glass: false, tone: c, frame: null };
  }
  const c = color || '#a67c52', wood = !color || woody(color) || has(text, 'madeira');
  const top = wood ? mat.wood(c) : mat.paint(c, 0.4), metal = has(text, 'ferro', 'metal', 'inox', 'industrial', 'aco\\b');
  return { top, base: metal ? dark : top, glass: false, tone: c, frame: wood && !metal ? c : null };
}

/** O rótulo fala da mesa e das cadeiras ("mesa de vidro com cadeiras de madeira"): separa o que é de cada uma. */
function tableTexts(it) {
  const text = hints(it), part = text.match(/cadeira.*?(?=\bmesa\b|$)/);
  return part ? { table: text.replace(part[0], ' '), chairs: part[0] } : { table: text, chairs: '' };
}

/** A cadeira-modelo de um jogo de mesa: acompanha a altura da mesa e, se a mesa é de madeira, a madeira dela. */
function tableChair(it, fin, text, cw, cd) {
  const { style, frame } = chairLook(text);
  const color = it.color2 || (style === 'madeira' ? fin.frame : style === 'estofada' ? (lightness(fin.tone) < 0.3 ? '#cfc7b8' : GRAPHITE) : null);
  return chair(cw, cd, it.h + Math.min(0.28, it.h * 0.18), color, { style, frame: frame || fin.frame, seat: it.h * 0.6 });
}

// ---------------------------------------------------------------------------------------------- gabinetes
/** Uma frente de gabinete (porta ou gaveta) com o puxador. `x`, `y` = canto de baixo do vão; `zb` = costas da frente. */
function front(g, x, y, w, h, zb, s, kind, side = 1, where = 'top') {
  const gap = 0.004, pw = w - gap, ph = h - gap, cx = x + w / 2, by = y + gap / 2, zf = zb + s.t;
  if (s.pull === 'edge') {                                             // perfil de alumínio ao longo da borda: puxador discreto
    const eh = Math.min(0.014, ph * 0.2);
    const py = where === 'bottom' ? by + eh : by;
    g.add(panel(pw, ph - eh, s.t, s.mat, cx, py, zb + s.t / 2, s.grain && ph > pw));
    g.add(box(pw, eh, s.t + s.p, s.pullMat, cx, where === 'bottom' ? by : by + ph - eh, zb + (s.t + s.p) / 2));
    if (s.framed) {                                                    // porta de vidro: moldura fina de alumínio (um tubo fechado no contorno)
      const r = clamp(Math.min(pw, ph) * 0.016, 0.004, Math.max(0.004, s.t / 2 - 0.002)), c = r * 2.5, zm = zb + s.t / 2;
      const x0 = cx - pw / 2 + r, x1 = cx + pw / 2 - r, y0 = py + r, y1 = py + ph - eh - r;
      g.add(tube([[x0 + c, y0, zm], [x1 - c, y0, zm], [x1, y0 + c, zm], [x1, y1 - c, zm], [x1 - c, y1, zm], [x0 + c, y1, zm], [x0, y1 - c, zm], [x0, y0 + c, zm]],
        r, s.pullMat, { closed: true, tension: 0.05, seg: 48 }));
    }
    return;
  }
  g.add(panel(pw, ph, s.t, s.mat, cx, by, zb + s.t / 2, s.grain && kind === 'door' && ph > pw));
  if (kind === 'drawer') {
    g.add(pull(cx, by + ph * (ph > 0.2 ? 0.66 : 0.5), zf, clamp(pw * 0.42, 0.05, 0.24), false, s.pullMat, s.p));
    return;
  }
  const len = clamp(ph * 0.24, 0.06, 0.32), off = clamp(ph * 0.08, 0.03, 0.07);
  const px = cx + side * (pw / 2 - clamp(pw * 0.13, 0.025, 0.05));
  g.add(pull(px, where === 'bottom' ? by + off + len / 2 : by + ph - off - len / 2, zf, len, true, s.pullMat, s.p));
}

/** Gaveteiro: a gaveta de cima é mais rasa, como nos de verdade. */
function drawerStack(g, x, y, w, h, zb, s) {
  let top = y + h;
  for (const f of h < 0.42 ? [0.42, 0.58] : [0.24, 0.38, 0.38]) {
    top -= h * f;
    front(g, x, top, w, h * f, zb, s, 'drawer');
  }
}

/**
 * Gabinete de piso de frente para +Z: rodapé recuado (ou pezinhos), caixa, o fundo escuro que aparece nas frestas e as frentes.
 *   o.x0, o.x1, o.zBack   onde a caixa fica;   o.zFace = face das portas;   o.yTop = onde o tampo apoia;   o.h = altura do móvel
 *   o.p        quanto o puxador sai da porta (tem de caber sob o beiral do tampo)
 *   o.bank     coluna do gaveteiro (−1 = só portas; sem valor = sorteia uma das pontas);   o.drawerRow = gaveta em cima de cada porta
 *   o.hollow   vão no alto da caixa (a cuba da pia mora ali);   o.island = rodapé recuado dos quatro lados;   o.feet = pezinhos
 * Devolve { base, z0 } (altura do rodapé e frente da caixa) para quem monta o resto em volta.
 */
function lowerCabinet(g, o) {
  const { x0, x1, zBack, zFace, yTop, body } = o;
  const W = x1 - x0, cx = (x0 + x1) / 2, D = zFace - zBack;
  const base = clamp(o.h * 0.11, 0.04, 0.12);
  const t = clamp(D * 0.032, 0.012, 0.02), sheet = 0.003, z0 = zFace - t - sheet, zc = (z0 + zBack) / 2;
  const dark = shadowTone(body.color), metal = hardware(body.color);
  if (o.feet) {
    const fr = clamp(Math.min(W, D) * 0.035, 0.01, 0.02), inset = clamp(Math.min(W, D) * 0.08, 0.015, 0.045) + fr;
    for (const sx of W > 1.5 ? [-1, 0, 1] : [-1, 1]) {
      for (const sz of [-1, 1]) g.add(cyl(fr, base, metal, cx + sx * (W / 2 - inset), 0, zc + sz * ((z0 - zBack) / 2 - inset), { rTop: fr * 1.25, seg: 14 }));
    }
  } else {
    const kr = clamp(D * 0.1, 0.025, 0.06), kb = o.island ? kr : 0, ks = o.island ? kr : 0.003;
    g.add(box(W - 2 * ks, base, zFace - kr - zBack - kb, dark, cx, 0, (zFace - kr + zBack + kb) / 2));     // rodapé recuado
  }
  const hollow = o.hollow ? Math.min(o.hollow, yTop - base - 0.05) : 0, yBox = yTop - hollow;
  g.add(upright(W, yBox - base, z0 - zBack, body.m, cx, base, zc));                                        // caixa
  if (hollow > 0) {                                                                                        // gola em volta do vão da cuba
    const bt = 0.018;
    for (const s of [-1, 1]) g.add(upright(bt, hollow, z0 - zBack, body.m, cx + s * (W / 2 - bt / 2), yBox, zc));
    g.add(box(W - 2 * bt, hollow, bt, body.m, cx, yBox, zBack + bt / 2));
  }
  g.add(box(W - 0.006, yTop - base - 0.004, sheet, dark, cx, base + 0.002, z0 + sheet / 2));                // fundo das frestas
  const s = { mat: body.m, grain: body.wood, t, pull: 'bar', pullMat: metal, p: o.p };
  const yA = base + 0.002, H = yTop - 0.008 - yA, zb = z0 + sheet;
  const n = clamp(Math.round(W / 0.45), 1, 14), cw = W / n;
  const bank = o.drawerRow ? -1 : o.bank ?? (n >= 2 ? (o.rnd() < 0.5 ? 0 : n - 1) : -1);
  const dh = o.drawerRow ? clamp(H * 0.2, 0.07, 0.16) : 0;
  let run = 0;                                                         // portas seguidas abrem aos pares: puxadores lado a lado
  for (let i = 0; i < n; i++) {
    const x = x0 + cw * i;
    if (i === bank) { drawerStack(g, x, yA, cw, H, zb, s); run = 0; continue; }
    const alone = run % 2 === 0 && (i === n - 1 || i + 1 === bank);
    const side = run % 2 ? -1 : alone && i === n - 1 && i > 0 ? -1 : 1;
    if (dh) front(g, x, yA + H - dh, cw, dh, zb, s, 'drawer');
    front(g, x, yA, cw, H - dh, zb, s, 'door', side, 'top');
    run += 1;
  }
  return { base, z0 };
}

/** O que mora num vão de nicho (largura `iw`, fundo `id`, altura livre `ih`), apoiado em `y`: louça, copos ou uma plantinha. */
function nicheStuff(g, cx, y, cz, iw, id, ih, rnd, kind) {
  const tones = ['#f3f0e8', '#d9c9a8', '#7d8c79', '#b5694a', '#3d4046', '#c8d3d6'];
  const tone = () => tones[Math.floor(rnd() * tones.length)];
  if (kind === 'louca') {
    const pr = Math.min(iw * 0.27, id * 0.36, 0.11), ps = Math.min(ih * 0.07, 0.018), china = mat.ceramic('#f3f0e8');
    for (let i = 0; i < 3; i++) g.add(cyl(pr * 0.6, ps, china, cx - iw * 0.2, y + i * ps * 0.8, cz, { rTop: pr * (1 - i * 0.03), seg: 24 }));   // pilha de pratos
    const br = Math.min(iw * 0.19, id * 0.3, 0.075), bh = Math.min(ih * 0.26, br * 0.8), glaze = mat.ceramic(tone());
    for (let i = 0; i < 2; i++) g.add(cyl(br * 0.5, bh, glaze, cx + iw * 0.24, y + i * bh * 0.42, cz, { rTop: br, seg: 20 }));   // tigelas
  } else if (kind === 'copos') {
    const cr = Math.min(iw * 0.1, id * 0.18, 0.036), ch = Math.min(ih * 0.42, 0.095), count = iw > 0.3 ? 3 : 2;
    for (let i = 0; i < count; i++) {
      g.add(cyl(cr * 0.8, ch * (0.8 + rnd() * 0.3), mat.ceramic(tone()), cx + (i - (count - 1) / 2) * iw * 0.28, y, cz + (rnd() - 0.5) * id * 0.2, { rTop: cr, seg: 16 }));
    }
  } else {
    const pr = Math.min(iw * 0.14, id * 0.22, ih * 0.24, 0.05), ph = Math.min(ih * 0.3, pr * 1.5);
    g.add(cyl(pr * 0.72, ph, mat.terracotta(), cx - iw * 0.2, y, cz, { rTop: pr, seg: 18 }));                // vasinho
    g.add(ball(pr * 1.45, mat.leaf(['#4f8a4b', '#5d9457', '#3f7a4a'][Math.floor(rnd() * 3)]), cx - iw * 0.2, y + ph + pr * 0.85, cz, { sy: 0.9 }));
    const jr = Math.min(iw * 0.11, id * 0.18, 0.042), jh = Math.min(ih * 0.5, 0.13);
    g.add(cyl(jr, jh, mat.ceramic(tone()), cx + iw * 0.2, y, cz, { seg: 18 }));                              // pote com tampa de madeira
    g.add(cyl(jr * 1.06, jh * 0.12, mat.wood('#a67c52'), cx + iw * 0.2, y + jh, cz, { seg: 18 }));
  }
}

/** Nicho aberto de um armário aéreo, entre x0 e x1: casca na cor do armário, fundo e prateleira no acabamento `liner`. */
function niche(g, x0, x1, h, zBack, zFront, body, liner, rnd) {
  const w = x1 - x0, cx = (x0 + x1) / 2, D = zFront - zBack, zc = (zFront + zBack) / 2;
  const bt = clamp(Math.min(w, h) * 0.045, 0.01, 0.018), iw = w - 2 * bt, id = D - 0.006;
  for (const y of [0, h - bt]) g.add(box(w, bt, D, body.m, cx, y, zc));
  for (const s of [-1, 1]) g.add(upright(bt, h - 2 * bt, D, body.m, cx + s * (w / 2 - bt / 2), bt, zc));
  g.add(upright(iw, h - 2 * bt, 0.006, liner, cx, bt, zBack + 0.003));
  const shelf = h >= 0.45 ? h / 2 - bt / 2 : 0;
  if (shelf) g.add(box(iw, bt * 0.9, id - 0.02, liner, cx, shelf, zBack + 0.006 + (id - 0.02) / 2));
  const zi = zBack + 0.006 + id * 0.48;
  if (shelf) {
    nicheStuff(g, cx, bt, zi, iw, id, shelf - bt, rnd, 'louca');
    nicheStuff(g, cx, shelf + bt * 0.9, zi, iw, id, h - bt - shelf - bt * 0.9, rnd, rnd() < 0.55 ? 'planta' : 'copos');
  } else {
    nicheStuff(g, cx, bt, zi, iw, id, h - 2 * bt, rnd, rnd() < 0.5 ? 'louca' : 'copos');
  }
}

// ---------------------------------------------------------------------------------------------- os móveis
export const BUILDERS = {
  mesa_jantar(it) {
    const { w, d, h, rnd } = it;
    const text = tableTexts(it), fin = tableFinish(it.color, text.table);
    const g = grp();
    const tt = fin.glass ? clamp(h * 0.018, 0.01, 0.015) : clamp(h * 0.05, 0.024, 0.045);
    const lt = clamp(Math.min(w, d) * 0.065, 0.04, 0.07), inset = clamp(Math.min(w, d) * 0.05, 0.02, 0.06);
    const lx = w / 2 - inset - lt / 2, lz = d / 2 - inset - lt / 2;
    g.add(slab(w, d, tt, fin.top, 0, h - tt, 0, fin.glass ? 0.004 : 0.012));                               // tampo
    for (const sx of [-1, 1]) for (const sz of [-1, 1]) g.add(upright(lt, h - tt, lt, fin.base, sx * lx, 0, sz * lz, Math.min(0.008, lt * 0.16)));
    const ah = clamp(h * 0.09, 0.035, 0.075), yA = h - tt - ah;
    if (fin.glass) {                                                                                      // sob o vidro a saia aparece: quatro travessas
      const rail = clamp(lt * 0.4, 0.016, 0.026);
      for (const s of [-1, 1]) g.add(box(lx * 2, ah, rail, fin.base, 0, yA, s * lz), box(rail, ah, lz * 2, fin.base, s * lx, yA, 0));
    } else {
      g.add(box(lx * 2 + lt - 0.016, ah, lz * 2 + lt - 0.016, fin.base, 0, yA, 0));                        // saia (por fora, um bloco só)
    }
    // caminho de mesa: fino, para o que a planta puser "sobre" a mesa assentar em cima dele
    g.add(slab(w * 0.72, clamp(d * 0.3, 0.12, 0.36), 0.006, mat.fabric(lightness(fin.tone) > 0.62 ? '#8c8a80' : '#d9cdb8'), 0, h - 0.002, 0, 0.002));

    // cadeiras: nos lados compridos e, se o número for ímpar ou passar de quatro, também nas cabeceiras.
    // Sem `seats`, o padrão acompanha o comprimento: 6 na mesa comum (1,6 m), 4 nas pequenas, 8 ou 10 nas grandes.
    const n = clamp(it.seats ?? (w < 1.3 ? 4 : w < 2.1 ? 6 : w < 2.7 ? 8 : 10), 1, 14), k = clamp(h / 0.76, 0.65, 1.2);
    const cd = 0.47 * k, minW = 0.34 * k;
    const sideRoom = Math.max(0.1, lx * 2 - lt - 0.03), headRoom = lz * 2 - lt - 0.03;                    // vão livre entre as pernas da mesa
    const capSide = Math.max(1, Math.floor(sideRoom / minW)), capHead = headRoom >= minW ? 1 : 0;
    let heads = Math.min(n % 2 ? 1 : n > 4 ? 2 : 0, capHead * 2);
    let a = Math.ceil((n - heads) / 2), b = n - heads - a;                                                // lado da frente (+Z) e lado de trás
    let extra = Math.max(0, a - capSide) + Math.max(0, b - capSide);
    a = Math.min(a, capSide); b = Math.min(b, capSide);
    while (extra > 0 && heads < capHead * 2) { heads += 1; extra -= 1; }                                  // quem não coube no lado vai para a cabeceira
    const cw = Math.max(minW * 0.9, Math.min(0.44 * k, sideRoom / Math.max(a, b, 1) - 0.03, heads ? headRoom - 0.02 : 9));
    const tuck = Math.max(cd * 0.45, cd - 0.31);                                                          // quanto a cadeira entra sob o tampo
    const tuckSide = heads ? Math.max(cd - 0.31, Math.min(tuck, d / 2 - cw / 2 - 0.02)) : tuck;           // …sem trombar com a da cabeceira
    const spots = [];
    const row = (count, sign) => {
      for (let i = 0; i < count; i++) spots.push({ x: sideRoom * ((i + 0.5) / count - 0.5), z: sign * (d / 2 + cd / 2 - tuckSide), ry: sign > 0 ? Math.PI : 0 });
    };
    row(a, 1); row(b, -1);
    if (heads > 0) spots.push({ x: w / 2 + cd / 2 - tuck, z: 0, ry: -Math.PI / 2 });
    if (heads > 1) spots.push({ x: -(w / 2 + cd / 2 - tuck), z: 0, ry: Math.PI / 2 });
    seatChairs(g, tableChair(it, fin, text.chairs, cw, cd), spots, rnd);
    return g;
  },

  mesa_redonda(it) {
    const { w, d, h, rnd } = it;
    const text = tableTexts(it), fin = tableFinish(it.color, text.table);
    const g = grp();
    const R = Math.min(w, d) / 2, sx = w / (2 * R), sz = d / (2 * R);                                     // w ≠ d → mesa oval
    const tt = fin.glass ? clamp(h * 0.018, 0.01, 0.015) : clamp(h * 0.045, 0.022, 0.04);
    const top = cyl(R - (fin.glass ? 0 : Math.min(tt * 0.8, R * 0.08)), tt, fin.top, 0, h - tt, 0, { rTop: R, seg: 56 });   // borda chanfrada por baixo
    top.scale.set(sx, 1, sz);
    g.add(top);
    // pé central torneado: base larga, coluna fina e um flange sob o tampo — deixa as cadeiras entrarem por todos os lados
    const H = h - tt, rb = clamp(R * 0.5, 0.14, 0.36), rc = clamp(R * 0.085, 0.03, 0.055), rf = clamp(R * 0.28, 0.08, 0.2);
    const foot = lathe([[rb, 0], [rb, H * 0.018], [rb * 0.9, H * 0.04], [rb * 0.5, H * 0.075], [rc * 1.5, H * 0.14], [rc, H * 0.28], [rc, H * 0.74],
      [rc * 1.4, H * 0.88], [rf * 0.75, H * 0.96], [rf, H * 0.985], [rf, H], [0, H]], fin.frame ? mat.wood(shade(fin.frame, 0.86)) : fin.base, 0, 0, 0, 40);
    foot.scale.set(sx, 1, sz);
    g.add(foot);

    // cadeiras em volta, igualmente espaçadas ao longo da borda
    const k = clamp(h / 0.76, 0.65, 1.2), cd = 0.47 * k;
    let n = clamp(it.seats ?? (w + d < 2.6 ? 4 : w + d < 3.4 ? 6 : 8), 1, 12), cw = 0.44 * k;            // sem `seats`: 4 na mesa comum, mais nas grandes
    const Rm = (3 * (w + d) - Math.sqrt((3 * w + d) * (w + 3 * d))) / 4;                                 // raio "médio" da borda: perímetro (Ramanujan) ÷ 2π
    const reach = (count, width) => (count < 3 ? 0 : (width + 0.02) / (2 * Math.tan(Math.PI / count)));   // raio mínimo da frente das cadeiras para não se tocarem
    const tuckMin = cd - 0.31, tuckMax = Math.max(tuckMin, Math.min(cd * 0.45, R - rb - 0.02));           // sem bater no pé da mesa
    const tuck = clamp(Rm - reach(n, cw), tuckMin, tuckMax);
    if (Rm - tuck < reach(n, cw)) cw = Math.max(0.34 * k, 2 * (Rm - tuck) * Math.tan(Math.PI / n) - 0.02);   // muitas cadeiras: mais estreitas…
    while (n > 3 && Rm - tuck < reach(n, cw) - 1e-6) n -= 1;                                              // …e, se nem assim couber, menos cadeiras
    // cada cadeira fica de frente para a borda (na mesa redonda isso é olhar para o centro; quatro cadeiras caem nas diagonais)
    const spots = aroundEllipse(w / 2, d / 2, n).map((p) => ({ x: p.x + p.nx * (cd / 2 - tuck), z: p.z + p.nz * (cd / 2 - tuck), ry: Math.atan2(-p.nx, -p.nz) }));
    seatChairs(g, tableChair(it, fin, text.chairs, cw, cd), spots, rnd);
    return g;
  },

  cadeira(it) {
    const { style, frame } = chairLook(hints(it));
    return chair(it.w, it.d, it.h, it.color, { style, frame: it.color2 || frame });
  },

  banqueta(it) {
    const { w, d, h } = it;
    const text = hints(it), woodSeat = has(text.replace(METAL_LEGS, ' '), 'madeira'), wooden = woodSeat && !METAL_LEGS.test(text);   // wooden = pés de madeira
    const seatC = it.color || (woodSeat ? '#b08a5e' : '#9a6238');
    const frame = wooden ? mat.wood(it.color2 || shade(seatC, 0.82)) : mat.metal(it.color2 || '#232427', 0.45);
    const seatM = woodSeat ? mat.wood(seatC) : has(text, 'tecido', 'estofad', 'veludo') ? mat.fabric(seatC) : mat.leather(seatC);
    const R = Math.min(w, d) / 2, sx = w / (2 * R), sz = d / (2 * R), Rs = R * 0.94;
    const ct = woodSeat ? clamp(h * 0.04, 0.02, 0.035) : clamp(h * 0.075, 0.03, 0.065), pt = clamp(h * 0.028, 0.012, 0.022);
    const g = grp();
    const yc = h - ct;                                                                                    // assento: almofada redonda de borda boleada
    const cushion = lathe([[Rs * 0.86, 0], [Rs, ct * 0.28], [Rs, ct * 0.6], [Rs * 0.95, ct * 0.86], [Rs * 0.8, ct * 0.97], [0, ct]], seatM, 0, yc, 0, 40);
    cushion.scale.set(sx, 1, sz);
    const disc = cyl(Rs * 0.9, pt, frame, 0, yc - pt, 0, { seg: 32 });
    disc.scale.set(sx, 1, sz);
    g.add(cushion, disc);
    // quatro pés abertos, do miolo do assento até os cantos da caixa
    const rl = clamp(R * 0.06, 0.008, 0.014), yTop = yc - pt * 0.5;
    const tx = Rs * 0.52 * sx, tz = Rs * 0.52 * sz, fx = w / 2 - rl * 1.4, fz = d / 2 - rl * 1.4;
    const splay = Math.hypot(fx - tx, fz - tz), yFoot = 0.001 + (rl * splay) / Math.hypot(splay, yTop);   // a ponta inclinada do pé não fura o chão
    const legAt = (y) => { const t = (yTop - y) / (yTop - yFoot); return [lerp(tx, fx, t), lerp(tz, fz, t)]; };
    for (const ax of [-1, 1]) {
      for (const az of [-1, 1]) {
        g.add(rod([ax * fx, yFoot, az * fz], [ax * tx, yTop, az * tz], rl, frame, wooden ? { rTop: rl * 1.45 } : {}));
        g.add(cyl(rl * 1.25, 0.012, mat.rubber(), ax * fx, 0, az * fz, { seg: 12 }));                      // sapata
      }
    }
    // apoio de pés: quatro travessas de pé a pé (nas de madeira, as dos lados ficam um pouco mais altas, como nas de marcenaria)
    const yf = clamp(h * 0.3, 0.1, 0.32), y2 = wooden ? yf + clamp(h * 0.09, 0.03, 0.08) : yf;
    const [x1, z1] = legAt(yf), [x2, z2] = legAt(y2);
    for (const s of [-1, 1]) {
      g.add(rod([-x1, yf, s * z1], [x1, yf, s * z1], rl * 0.8, frame));
      g.add(rod([s * x2, y2, -z2], [s * x2, y2, z2], rl * 0.8, frame));
    }
    return g;
  },

  bancada(it) {
    const { w, d, h } = it;
    const text = hints(it), body = finish(it.color, text, '#efece5');
    const top = counter(it.color2, text, lightness(body.color) < 0.42 ? '#e4e0d6' : '#3c3f44');
    const g = grp();
    const tt = clamp(h * 0.04, 0.02, 0.04), fo = clamp(d * 0.05, 0.012, 0.03);                            // tampo: espessura e beiral da frente
    // as laterais ficam rentes ao tampo: bancada, pia e cooktop vizinhos emendam como um móvel só, sem vão entre as caixas
    lowerCabinet(g, { x0: -w / 2, x1: w / 2, zBack: -d / 2, zFace: d / 2 - fo, yTop: h - tt, h, body, rnd: it.rnd, p: fo });
    g.add(plate(outline(-w / 2, -d / 2, w / 2, d / 2, 0.006).all, tt, top.m, h - tt));
    return g;
  },

  ilha(it) {
    const { w, d, h } = it;
    const text = hints(it), body = finish(it.color, text, '#b08a5e');
    const top = counter(it.color2, text, lightness(body.color) > 0.75 ? '#3c3f44' : '#e9e6df');
    const g = grp();
    const tt = clamp(h * 0.05, 0.025, 0.05), yTop = h - tt;
    const fo = clamp(d * 0.035, 0.012, 0.03), so = clamp(w * 0.025, 0.01, 0.04);
    const over = clamp(d * 0.3, 0.08, 0.32), st = clamp(d * 0.014, 0.008, 0.014);                         // balanço do tampo no lado das banquetas (−Z) e ripas
    const x0 = -w / 2 + so, x1 = w / 2 - so, W = x1 - x0, zBack = -d / 2 + over + st;
    const { base } = lowerCabinet(g, { x0, x1, zBack, zFace: d / 2 - fo, yTop, h, body, rnd: it.rnd, p: fo, island: true });
    // costas acabadas: painel ripado sobre fundo mais escuro (é o lado que fica de frente para a sala)
    const count = clamp(Math.round(W / 0.062), 4, 30), pitch = W / count, hs = yTop - base - 0.004;
    g.add(box(W - 0.004, hs, 0.003, mat.paint(shade(body.color, 0.5), 0.6), 0, base, zBack - 0.0015));
    for (let i = 0; i < count; i++) g.add(upright(pitch * 0.62, hs, st, body.m, x0 + pitch * (i + 0.5), base, zBack - st / 2));
    // apoio de pés para quem senta nas banquetas
    const metal = hardware(body.color), rr = clamp(h * 0.014, 0.007, 0.014);
    const yr = clamp(h * 0.2, 0.08, 0.24), zr = zBack - st - clamp(over * 0.3, 0.03, 0.09), L = W * 0.84;
    g.add(rod([-L / 2, yr, zr], [L / 2, yr, zr], rr, metal, { seg: 14 }));
    for (const bx of L > 1.4 ? [-0.42, 0, 0.42] : [-0.4, 0.4]) g.add(rod([bx * L, yr, zr], [bx * L, yr, zBack - st * 0.5], rr * 0.8, metal));
    g.add(plate(outline(-w / 2, -d / 2, w / 2, d / 2, clamp(Math.min(w, d) * 0.03, 0.006, 0.03)).all, tt, top.m, yTop));
    return g;
  },

  pia_cozinha(it) {
    const { w, d, h, rnd } = it;
    const text = hints(it), body = finish(it.color, text, '#efece5');
    const top = counter(it.color2, text, lightness(body.color) < 0.42 ? '#e4e0d6' : '#3c3f44');
    const inox = mat.metal('#c6cacd', 0.3), chrome = mat.chrome();
    const g = grp();
    const tt = clamp(h * 0.04, 0.02, 0.04), yTop = h - tt, fo = clamp(d * 0.05, 0.012, 0.03);            // as mesmas medidas da bancada
    // a cuba: de um lado nas pias largas (o outro vira escorredor), no meio nas estreitas
    const lipT = clamp(d * 0.035, 0.012, 0.022), lipH = clamp(h * 0.075, 0.03, 0.08);                     // rodabanca (o frontão baixo junto à parede)
    const fs = clamp(d * 0.13, 0.04, 0.09), bs = clamp(d * 0.21, 0.07, 0.15);                             // faixa de pedra na frente e atrás da cuba
    const margin = clamp(w * 0.09, 0.03, 0.16), bw = Math.min(clamp(w * 0.36, 0.26, 0.6), w - 2 * margin), bh = clamp(h * 0.18, 0.08, 0.2);
    const side = w >= 1 ? (rnd() < 0.5 ? -1 : 1) : 0, bx = side * (w / 2 - margin - bw / 2);
    const bz0 = -d / 2 + bs, bz1 = d / 2 - fs, bzc = (bz0 + bz1) / 2, br = clamp(Math.min(bw, bz1 - bz0) * 0.09, 0.006, 0.035);
    const x0 = -w / 2, x1 = w / 2, n = clamp(Math.round(w / 0.45), 1, 14);
    const bank = side && n >= 3 ? (side < 0 ? n - 1 : 0) : -1;                                            // gaveteiro na ponta oposta à cuba
    lowerCabinet(g, { x0, x1, zBack: -d / 2, zFace: d / 2 - fo, yTop, h, body, rnd, p: fo, hollow: bh + 0.02, bank });
    const edge = outline(-w / 2, -d / 2, w / 2, d / 2, 0.006, bx), hole = outline(bx - bw / 2, bz0, bx + bw / 2, bz1, br, bx);
    const wall = 0.012, shell = outline(bx - bw / 2 - wall, bz0 - wall, bx + bw / 2 + wall, bz1 + wall, br + wall, bx);
    for (const half of ['right', 'left']) {
      g.add(plate(ringHalf(edge, hole, half), tt, top.m, yTop));                                          // tampo, em duas metades em volta do furo
      g.add(plate(ringHalf(shell, hole, half), bh, inox, yTop - bh));                                     // paredes da cuba
    }
    g.add(plate(shell.all, 0.006, inox, yTop - bh - 0.006));                                              // fundo da cuba
    g.add(cyl(clamp(bw * 0.05, 0.014, 0.028), 0.004, mat.metal('#4a4d51', 0.35), bx, yTop - bh, bzc, { seg: 20 }));   // válvula
    g.add(extrude([[-w / 2, 0], [w / 2, 0], [w / 2, lipH], [-w / 2, lipH]], lipT, top.m, 0, h, -d / 2 + lipT / 2));   // rodabanca
    const free = w - margin - bw;                                                                         // bancada livre do outro lado da cuba
    if (side && free > 0.45) {                                                                            // escorredor: frisos na pedra ao lado da cuba
      const groove = top.m.metalness > 0.5 ? mat.metal(shade(top.color, 0.72), 0.4) : mat.stone(shade(top.color, lightness(top.color) > 0.5 ? 0.72 : 0.55));
      const xe = bx - side * bw / 2, step = clamp(free / 16, 0.022, 0.04);
      for (let i = 0; i < 5; i++) g.add(box(0.005, 0.0034, (bz1 - bz0) * 0.82, groove, xe - side * (0.06 + i * step), h - 0.002, bzc));
    }
    // torneira de bica alta: base, tubo em arco, arejador e alavanca
    const fz = -d / 2 + lipT + (bs - lipT) * 0.5, fh = clamp(h * 0.33, 0.14, 0.3), fr = clamp(h * 0.012, 0.007, 0.011);
    const ra = Math.min(clamp((bz1 - bz0) * 0.23, 0.03, 0.1), fh * 0.4), y1 = h + fh - ra, yEnd = y1 - fh * 0.14;
    const neck = [[bx, h + fh * 0.1, fz], [bx, lerp(h + fh * 0.1, y1, 0.55), fz]];
    for (let i = 0; i <= 4; i++) { const a = Math.PI * (1 - i / 4); neck.push([bx, y1 + Math.sin(a) * ra, fz + ra + Math.cos(a) * ra]); }
    neck.push([bx, yEnd, fz + ra * 2]);
    g.add(cyl(fr * 2.1, fh * 0.16, chrome, bx, h, fz, { rTop: fr * 1.7, seg: 20 }));
    g.add(tube(neck, fr, chrome, { tension: 0.5, seg: 30 }));
    g.add(cyl(fr * 1.25, fr * 2, chrome, bx, yEnd - fr * 2, fz + ra * 2, { seg: 14 }));
    g.add(rod([bx + fr * 1.6, h + fh * 0.1, fz], [bx + fr * 1.6 + fh * 0.2, h + fh * 0.2, fz + fh * 0.03], fr * 0.55, chrome));
    // sabonete líquido ao lado da torneira
    const sr = clamp(d * 0.045, 0.016, 0.028), sh = clamp(h * 0.12, 0.05, 0.11), sxp = bx - (side || 1) * clamp(bw * 0.32, 0.06, 0.16);
    g.add(cyl(sr, sh, mat.ceramic(['#e9e4d8', '#7d8c79', '#b5694a', '#3d4046'][Math.floor(rnd() * 4)]), sxp, h, fz, { rTop: sr * 0.82, seg: 18 }));
    g.add(cyl(sr * 0.3, sh * 0.4, chrome, sxp, h + sh, fz, { seg: 10 }));
    g.add(box(sr * 1.3, sr * 0.3, sr * 0.45, chrome, sxp, h + sh * 1.4, fz + sr * 0.4));
    return g;
  },

  armario_alto(it) {
    const { w, d, h, rnd } = it;
    const text = hints(it), body = finish(it.color, text, '#efece5');
    const g = grp();
    const t = clamp(d * 0.05, 0.012, 0.02), sheet = 0.003, p = clamp(d * 0.03, 0.006, 0.012);
    const zBack = -d / 2, zFace = d / 2 - p, z0 = zFace - t - sheet;
    const dark = shadowTone(body.color), liner = body.wood ? mat.paint('#efece5', 0.5) : mat.wood('#b98f5f');
    const s = { mat: body.m, grain: body.wood, t, pull: 'edge', pullMat: mat.metal(lightness(body.color) > 0.5 ? '#c2c5c9' : BLACK, 0.3), p };
    const glass = has(text, 'vidro') ? { ...s, mat: mat.glass('#cfe3ea', 0.28), grain: false, framed: true } : null;
    const n = clamp(Math.round(w / 0.45), 1, 14), cw = w / n;
    const open = n >= 3 || has(text, 'nicho') ? Math.floor(rnd() * n) : -1;                               // um nicho aberto quebra o paredão de portas
    let run = null;                                                                                       // colunas fechadas vizinhas dividem a mesma caixa
    const flush = () => {
      if (!run) return;
      const rw = run[1] - run[0], cx = (run[0] + run[1]) / 2;
      g.add(upright(rw, h, z0 - zBack, body.m, cx, 0, (z0 + zBack) / 2));
      g.add(box(rw - 0.006, h - 0.006, sheet, dark, cx, 0.003, z0 + sheet / 2));
      run = null;
    };
    for (let i = 0; i < n; i++) {
      const xa = -w / 2 + cw * i, xb = xa + cw;
      if (i === open) { flush(); niche(g, xa, xb, h, zBack, zFace, body, liner, rnd); continue; }
      if (glass) {                                                                                        // porta de vidro: a louça aparece
        flush(); niche(g, xa, xb, h, zBack, zFace - t - 0.002, body, liner, rnd);
        front(g, xa, 0, cw, h, zFace - t, glass, 'door', 1, 'bottom');
        continue;
      }
      run = run ? [run[0], xb] : [xa, xb];
      front(g, xa, 0, cw, h, zFace - t, s, 'door', 1, 'bottom');
    }
    flush();
    return g;
  },

  armario_baixo(it) {
    const { w, d, h } = it;
    const text = hints(it), body = finish(it.color, text, '#eeebe4');
    const stone = has(text, 'granito', 'marmore', 'pedra', 'quartzo');
    const topC = it.color2 || (stone ? '#3c3f44' : body.wood ? '#ece8df' : '#c4a074');
    const g = grp();
    const tt = clamp(h * 0.03, 0.016, 0.03), fo = clamp(d * 0.045, 0.01, 0.028), so = 0.003;
    lowerCabinet(g, { x0: -w / 2 + so, x1: w / 2 - so, zBack: -d / 2, zFace: d / 2 - fo, yTop: h - tt, h, body, rnd: it.rnd, p: fo, feet: true, drawerRow: true });
    g.add(slab(w, d, tt, stone ? mat.stone(topC) : woody(topC) ? mat.wood(topC) : mat.paint(topC, 0.4), 0, h - tt, 0, 0.006));   // tampo simples
    return g;
  },

  armario(it) {
    const { w, d, h, rnd } = it;
    const text = hints(it), body = finish(it.color, text, '#ece8df');
    const g = grp();
    const p = clamp(d * 0.05, 0.012, 0.028), t = clamp(d * 0.036, 0.012, 0.02), sheet = 0.003;
    const zBack = -d / 2, zFace = d / 2 - p, z0 = zFace - t - sheet, zb = z0 + sheet;
    const base = clamp(h * 0.04, 0.04, 0.1), kr = clamp(d * 0.08, 0.02, 0.05);
    const dark = shadowTone(body.color);
    g.add(box(w - 0.006, base, zFace - kr - zBack, dark, 0, 0, (zFace - kr + zBack) / 2));                 // rodapé recuado
    g.add(upright(w, h - base, z0 - zBack, body.m, 0, base, (z0 + zBack) / 2));                            // caixa
    g.add(box(w - 0.006, h - base - 0.004, sheet, dark, 0, base + 0.002, z0 + sheet / 2));                 // fundo das frestas
    const s = { mat: body.m, grain: body.wood, t, pull: 'bar', pullMat: hardware(body.color), p };
    const n = clamp(Math.round(w / 0.45), 1, 12), cw = w / n, yA = base + 0.002, H = h - 0.002 - yA;
    const low = H >= 1.25 ? clamp(H * 0.36, 0.35, 0.85) : 0;                                              // armário alto: portas de baixo e portas de cima
    const drawers = low > 0 && (has(text, 'gaveta') || rnd() < 0.3);                                      // …ou duas gavetas fundas embaixo
    for (let i = 0; i < n; i++) {
      const x = -w / 2 + cw * i, side = i % 2 ? -1 : i === n - 1 && i > 0 ? -1 : 1;
      front(g, x, yA + low, cw, H - low, zb, s, 'door', side, low ? 'bottom' : 'top');
      if (!low) continue;
      if (drawers) for (const j of [0, 1]) front(g, x, yA + (j * low) / 2, cw, low / 2, zb, s, 'drawer');
      else front(g, x, yA, cw, low, zb, s, 'door', side, 'top');
    }
    return g;
  },
};
