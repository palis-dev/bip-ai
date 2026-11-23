/* Casa 3D — móveis de sala e estar.
 *
 * O CONTRATO de todo construtor de móvel (vale para todos os arquivos desta pasta):
 *
 *   tipo(it) → THREE.Group
 *
 *   `it` = { type, id, label, details, w, d, h, color, color2, material, seats, rnd }
 *     w, d, h   largura (eixo X), profundidade (eixo Z) e altura (eixo Y) em metros — o móvel DEVE caber nessa caixa e
 *               ocupá-la quase toda (o dono muda as medidas no editor e espera ver o móvel mudar junto);
 *     color     cor principal ('#rrggbb') ou null → use um padrão bonito para o tipo; color2 = cor secundária ou null;
 *     rnd()     acaso estável (0..1) semeado pelo id: use para variar detalhes (livros, folhas) sem piscar a cada redesenho.
 *
 *   O grupo devolvido tem a origem no CENTRO da base, no chão: x ∈ [−w/2, +w/2], z ∈ [−d/2, +d/2], y ∈ [0, h].
 *   A FRENTE do móvel (o lado que se usa: assento do sofá, tela da TV, portas do armário) aponta para +Z;
 *   as costas (−Z) são o lado que encosta na parede.
 *
 * Só use as formas e os materiais do kit (../kit.js): é o que dá o mesmo acabamento à casa inteira.
 * O verificador `node tests/js/casa3d_check.mjs` monta cada tipo em vários tamanhos e confere a caixa.
 */
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
import { THREE, at, ball, box, cone, cyl, extrude, grp, lathe, legs, lightness, mat, mix, rbox, shade, shadow, slab, tag, torus, tube } from '../kit.js';

/** Almofada solta, levemente inclinada. */
function pillow(size, material, x, y, z, tilt = -0.25) {
  const p = rbox(size, size, size * 0.34, material, 0, 0, 0, size * 0.15);
  p.position.set(x, y + size / 2, z);
  p.rotation.x = tilt;
  return p;
}

/** Corpo de sofá (base, encosto, braços, almofadas) num retângulo w × d. Reaproveitado pelo sofá de canto e pela poltrona. */
export function sofaBody(w, d, h, color, color2, seats, rnd) {
  const base = color || '#8d9299';
  const fab = mat.fabric(base), soft = mat.fabric(shade(base, 1.1)), accent = mat.fabric(color2 || shade(base, 0.72));
  const foot = Math.min(0.07, h * 0.1);
  const arm = Math.min(0.2, w * 0.13), back = Math.min(0.24, d * 0.27);
  const seatTop = Math.min(0.44, h * 0.52), baseTop = seatTop * 0.62, armTop = Math.min(h * 0.74, seatTop + 0.2);
  const g = grp();
  g.add(rbox(w, baseTop - foot, d, fab, 0, foot, 0, 0.035));                                   // base
  g.add(rbox(w, h - foot, back, fab, 0, foot, -d / 2 + back / 2, 0.06));                        // encosto
  for (const s of [-1, 1]) g.add(rbox(arm, armTop - foot, d, fab, s * (w / 2 - arm / 2), foot, 0, 0.06));  // braços
  const inner = w - 2 * arm, n = Math.max(1, seats || Math.round(inner / 0.68));
  const cw = inner / n, cd = d - back - 0.01;
  for (let i = 0; i < n; i++) {
    const x = -inner / 2 + cw * (i + 0.5);
    g.add(rbox(cw - 0.015, seatTop - baseTop + 0.03, cd, soft, x, baseTop - 0.03, d / 2 - cd / 2, 0.045));       // assento
    const bh = (h - seatTop) * 0.78;
    const cushion = rbox(cw - 0.03, bh, 0.15, soft, x, seatTop, -d / 2 + back + 0.06, 0.055);                    // almofada do encosto
    cushion.rotation.x = -0.1;
    g.add(cushion);
  }
  if (inner > 1.1) {                                                                           // almofadas soltas (cor secundária)
    const ps = Math.min(0.36, (h - seatTop) * 0.8);
    g.add(pillow(ps, accent, -inner / 2 + ps * 0.55, seatTop, -d / 2 + back + 0.2));
    if (inner > 1.7) g.add(pillow(ps * 0.92, mat.fabric(shade(color2 || base, 1.25)), inner / 2 - ps * 0.55, seatTop, -d / 2 + back + 0.2));
  }
  g.add(legs(w, d, foot, mat.wood('#3b2c22'), { inset: 0.03, r: 0.022, rTop: 0.028 }));
  void rnd;
  return g;
}

// ---------------------------------------------------------------------------------------------- auxiliares
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

/** As pistas de variante de um item (material, rótulo e detalhes juntos), em minúsculas e sem acento. */
function hintOf(it) {
  return `${it.material || ''} ${it.label || ''} ${it.details || ''}`.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');
}

/** A cor é de madeira (mel, caramelo, marrom)? Branco, cinza, preto e cor viva são laca. */
function woody(color) {
  const n = parseInt(color.slice(1), 16), r = n >> 16, g = (n >> 8) & 255, b = n & 255;
  const max = Math.max(r, g, b), min = Math.min(r, g, b);
  if (max !== r || g < b || max === min) return false;
  const l = (max + min) / 510, s = (max - min) / (255 - Math.abs(max + min - 255)), hue = (60 * (g - b)) / (max - min);
  return hue >= 15 && hue <= 48 && s >= 0.15 && s <= 0.6 && l >= 0.1 && l <= 0.72;
}

/** Madeira com veios ou laca lisa, conforme a cor pedida. */
const finish = (color, rough = 0.42) => (woody(color) ? mat.wood(color) : mat.paint(color, rough));

/** Cilindro deitado, centrado em (x, y, z): ao longo de X ('x', a ponta `rTop` para +X) ou de Z ('z', a ponta para +Z). */
function rod(r, len, material, x, y, z, axis = 'x', o = {}) {
  const m = cyl(r, len, material, 0, 0, 0, o);
  if (axis === 'x') m.rotation.z = -Math.PI / 2;
  else m.rotation.x = Math.PI / 2;
  m.position.set(x, y, z);
  return m;
}

/** Funde várias peças do kit que usam o mesmo material numa malha só: miudezas repetidas (teclas, tijolos, folhas) não
 *  viram dezenas de chamadas de desenho. Como nas formas do kit, a malha fica posicionada no centro do conjunto. */
function fuse(parts, material) {
  const geos = [];
  let first = null;
  for (const part of parts) {
    part.updateMatrixWorld(true);
    part.traverse((o) => {
      if (!o.isMesh) return;
      first = first || o;
      geos.push((o.geometry.index ? o.geometry.toNonIndexed() : o.geometry.clone()).applyMatrix4(o.matrixWorld));  // caixas vêm indexadas; rbox não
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

/** Perfil (para `lathe`) de um tambor de raio R e altura H com as quinas arredondadas em `e`: pufes e almofadas redondas. */
function drum(R, H, e) {
  e = Math.max(1e-3, Math.min(e, R * 0.9, H / 2 - 1e-3));
  const p = [[0, 0]];
  for (let i = 0; i <= 4; i++) { const a = (i / 4) * (Math.PI / 2); p.push([R - e + Math.sin(a) * e, e - Math.cos(a) * e]); }
  for (let i = 0; i <= 4; i++) { const a = (i / 4) * (Math.PI / 2); p.push([R - e + Math.cos(a) * e, H - e + Math.sin(a) * e]); }
  p.push([0, H]);
  return p;
}

/** Aparador fechado (buffet): portas nas pontas, gavetas no meio, pés palito e o tampo um pouco saliente. `m` = materiais. */
function buffet(it, m) {
  const { w, d, h } = it, g = grp();
  const topT = clamp(h * 0.035, 0.016, 0.035), legH = clamp(h * 0.2, 0.03, 0.2), bodyH = h - topT - legH;
  const fr = 0.016, hp = Math.min(0.012, d * 0.04), ov = Math.min(0.012, w * 0.02);                 // espessura das frentes, puxador, saliência do tampo
  const bw = w - 2 * ov, zd = d / 2 - hp - fr, bd = zd + d / 2, zc = (zd - d / 2) / 2;              // zd = frente do corpo; as portas ficam por cima dela
  g.add(slab(w, d, topT, m.top, 0, h - topT, 0, 0.006));                                            // tampo
  g.add(rbox(bw, bodyH, bd, m.body, 0, legH, zc, 0.008));                                           // corpo
  g.add(box(bw - 0.006, bodyH - 0.006, 0.006, m.gap, 0, legH + 0.003, zd));                         // o escuro das frestas entre as frentes
  const e = 0.004, gap = 0.004, fw = bw - 2 * e, fh = bodyH - 2 * e, y0 = legH + e, zh = zd + fr + hp / 2;
  const n = clamp(Math.round(bw / 0.47), 1, 6), cell = fw / n;
  const front = (x, y, ww, hh) => g.add(rbox(ww - gap, hh - gap, fr, m.front, x, y + gap / 2, zd + fr / 2, 0.004));
  const door = (x, ww, y, hh, s) => {                                                               // s = lado do puxador (o lado que abre)
    front(x, y, ww, hh);
    if (m.knobs) g.add(rod(0.011, hp, m.pull, x + s * (ww / 2 - 0.04), y + hh * 0.62, zh, 'z', { seg: 16 }));
    else { const len = Math.min(0.16, hh * 0.3); g.add(rbox(0.009, len, hp, m.pull, x + s * (ww / 2 - 0.03), y + hh * 0.62 - len / 2, zh, 0.003)); }
  };
  const drawer = (x, ww, y, hh) => {
    front(x, y, ww, hh);
    if (m.knobs) g.add(rod(0.011, hp, m.pull, x, y + hh / 2, zh, 'z', { seg: 16 }));
    else g.add(rbox(Math.min(0.16, ww * 0.34), 0.009, hp, m.pull, x, y + hh / 2 - 0.0045, zh, 0.003));
  };
  if (n <= 2) {                                                                                     // estreito: gavetas em cima, portas embaixo
    const dh = Math.min(0.17, fh * 0.27);
    for (let i = 0; i < n; i++) {
      const x = -fw / 2 + cell * (i + 0.5);
      drawer(x, cell, y0 + fh - dh, dh);
      door(x, cell, y0, fh - dh, i ? -1 : 1);
    }
  } else {                                                                                          // largo: gaveteiro no meio, portas nas pontas
    const mid = n % 2 ? 1 : 2, k = (n - mid) / 2;
    for (let i = 0; i < k; i++) for (const s of [-1, 1]) door(s * (fw / 2 - cell * (i + 0.5)), cell, y0, fh, (i % 2 ? 1 : -1) * s);  // em pares, abrindo pelo meio
    let y = y0;
    for (const part of [0.38, 0.36, 0.26]) { drawer(0, mid * cell, y, fh * part); y += fh * part; }
  }
  if (legH >= 0.07) {                                                                               // base de madeira: quadro sob o corpo e pés palito
    const lr = clamp(Math.min(bw, bd) * 0.06, 0.008, 0.022), leg = { inset: 0.03, r: lr * 0.55, rTop: lr, seg: 14 };
    const lx = bw / 2 - leg.inset - leg.r, lz = bd / 2 - leg.inset - leg.r, rail = Math.min(0.03, legH * 0.22);
    g.add(at(legs(bw, bd, legH, m.leg, leg), 0, 0, zc));
    for (const s of [-1, 1]) {
      g.add(box(2 * lx, rail, lr * 1.1, m.leg, 0, legH - rail, zc + s * lz), box(lr * 1.1, rail, 2 * lz, m.leg, s * lx, legH - rail, zc));
      if (n >= 4) g.add(cyl(leg.r, legH, m.leg, 0, 0, zc + s * lz, leg));                           // vão grande: mais dois pés no meio
    }
  } else g.add(box(bw - 0.05, legH, bd - 0.04, m.gap, 0, 0, zc - 0.01));                             // baixo demais para pés: rodapé recuado
  return g;
}

/** Aparador estreito de corredor (console): tampo, gavetas na saia, pés retos e uma prateleira com cestos. */
function hallConsole(it, m) {
  const { w, d, h } = it, g = grp();
  const topT = clamp(h * 0.035, 0.016, 0.035), H = h - topT, ah = clamp(h * 0.16, 0.04, 0.14), ya = H - ah;
  const hp = Math.min(0.012, d * 0.04), lr = clamp(Math.min(w, d) * 0.055, 0.008, 0.02), aw = w - 2 * Math.min(0.02, w * 0.03);
  const zf = d / 2 - 0.016 - hp, zb = -d / 2 + Math.min(0.012, d * 0.04), zc = (zf + zb) / 2, ad = zf - zb;   // a saia vai de zb (fundo) a zf (frente)
  g.add(slab(w, d, topT, m.top, 0, H, 0, 0.006));                                                   // tampo
  g.add(box(aw - 0.004, ah, ad - 0.004, m.body, 0, ya, zc));                                        // saia
  g.add(at(legs(aw, ad, H, m.body, { inset: 0, r: lr, square: true }), 0, 0, zc));                  // pés retos, rentes à saia
  const span = aw - 4 * lr, n = clamp(Math.round(aw / 0.48), 1, 4), cell = span / n;
  const ys = clamp(h * 0.2, 0.05, 0.26), st = Math.min(0.018, h * 0.03), sd = ad - 2 * lr;
  g.add(slab(aw - 2 * lr, sd, st, m.top, 0, ys, zc, 0.004));                                         // prateleira de baixo
  const bh = Math.min(0.22, (ya - ys - st) * 0.55), bw = Math.min(0.4, cell * 0.74);
  for (let i = 0; i < n; i++) {
    const x = -span / 2 + cell * (i + 0.5);
    g.add(rbox(cell - 0.008, ah - 0.016, 0.014, m.front, x, ya + 0.008, zf + 0.005, 0.004));        // gaveta
    g.add(rod(0.011, hp, m.pull, x, ya + ah / 2, zf + 0.012 + hp / 2, 'z', { seg: 16 }));           // puxador
    if (bh < 0.05) continue;
    const hollow = mat.basic('#3a2d20', 1), br = Math.min(0.03, bh * 0.2);
    g.add(rbox(bw, bh, sd * 0.8, mat.fabric(i % 2 ? '#b89b6c' : '#c9ad7c'), x, ys + st, zc, br));   // cesto de palha…
    g.add(box(bw - 2 * br, 0.004, sd * 0.8 - 2 * br, hollow, x, ys + st + bh - 0.002, zc));         // …com a boca aberta…
    g.add(rbox(bw * 0.3, bh * 0.13, 0.006, hollow, x, ys + st + bh * 0.66, zc + sd * 0.4 - 0.001, 0.003));  // …e o recorte da alça
  }
  return g;
}

/** As 88 teclas de um piano numa faixa de largura `keysW`: as brancas têm `keyL` de comprimento, a base em `yk` e o fundo em `zk0`. */
function pianoKeys(keysW, keyL, keyT, yk, zk0) {
  const white = mat.plastic('#f3efe6', 0.3), black = mat.plastic('#151517', 0.25), gap = mat.paint('#0f0f11', 0.5);
  const kw = keysW / 52, zm = zk0 + keyL / 2, whites = [], blacks = [];
  for (let i = 0; i < 52; i++) {
    const x = -keysW / 2 + kw * (i + 0.5), note = (i + 5) % 7;                                       // a primeira tecla é um lá
    whites.push(box(kw * 0.93, keyT, keyL, white, x, yk, zm));
    if (i === 51 || note === 2 || note === 6) continue;                                             // não há preta entre mi-fá nem si-dó
    blacks.push(box(kw * 0.56, keyT * 0.6, keyL * 0.64, black, x + kw / 2, yk + keyT, zk0 + keyL * 0.32));
  }
  return grp(box(keysW, 0.004, keyL, gap, 0, yk - 0.002, zm), fuse(whites, white), fuse(blacks, black));   // por baixo, o escuro que aparece entre as teclas
}

/** Piano digital (móvel fino, com laterais e pedaleira) ou, com `portable`, teclado num pé em X. w × d × h são as medidas do conjunto. */
function digitalPiano(it, portable) {
  const { w, d, h } = it, g = grp();
  const c = it.color || '#1d1d20', body = woody(c) ? mat.wood(c, 0.35) : mat.paint(c, 0.32);
  const dark = mat.plastic('#101012', 0.6), metal = mat.metal('#2b2c2f', 0.45), paper = mat.paint('#f5f2ea', 0.8);
  const k = clamp(h / 1.1, 0.4, 1.6), side = portable ? 0 : clamp(w * 0.022, 0.012, 0.04), bw = w - 2 * side;
  const keyY = h * 0.68, keyT = 0.016 * k, yk = keyY - keyT, yb = yk - clamp(h * 0.07, 0.03, 0.1);     // tampo das teclas, a mesa delas e o fundo do corpo
  const D = Math.min(d * (portable ? 1 : 0.9), Math.max(d * 0.6, w * 0.26));                           // o corpo é mais raso que o conjunto
  const zb = portable ? -D / 2 : -d / 2 + d * 0.04, zf = zb + D, zm = (zb + zf) / 2;
  const keyL = Math.min(0.14 * k, D * 0.5), zk1 = zf - 0.012 * k, zk0 = zk1 - keyL, cheek = clamp(w * 0.02, 0.008, 0.035);
  const pd = zk0 - zb, zc = zb + pd / 2, yp = keyY + 0.018 * k;                                        // painel de botões: fundo, centro e tampo
  g.add(rbox(bw, yk - yb, D, body, 0, yb, zm, 0.01));                                                // corpo
  g.add(box(bw, keyT * 0.8, zf - zk1, body, 0, yk, (zk1 + zf) / 2));                                 // régua da frente
  for (const s of [-1, 1]) g.add(box(cheek, keyT + 0.01 * k, zf - zk0, body, s * (bw / 2 - cheek / 2), yk, (zk0 + zf) / 2));
  g.add(pianoKeys(bw - 2 * cheek - 0.004, keyL, keyT, yk, zk0));
  g.add(rbox(bw, yp - yk, pd, body, 0, yk, zc, 0.006));                                              // painel de botões, atrás das teclas
  g.add(tag(box(0.1 * k, 0.003, Math.min(0.045 * k, pd * 0.4), mat.screen(), 0, yp - 0.001, zc), 'screen'));   // visor
  for (const s of [-1, 1]) g.add(rbox(bw * 0.17, 0.004, pd * 0.62, dark, s * bw * 0.36, yp - 0.002, zc, 0.002));  // alto-falantes
  const knobs = [];
  for (let i = 0; i < 2; i++) knobs.push(cyl(0.011 * k, 0.012 * k, metal, -bw * 0.2 + i * 0.04 * k, yp, zc, { seg: 14 }));   // dois botões de girar…
  for (let i = 0; i < 4; i++) knobs.push(box(0.016 * k, 0.004, 0.01 * k, metal, bw * 0.08 + i * 0.026 * k, yp, zc));          // …e uma fila de teclas de função
  g.add(fuse(knobs, metal));
  const lean = Math.min(0.22, (d * 0.7) / (h - yp)), rl = (h - yp) / Math.cos(lean);                  // estante de partitura, inclinada para trás
  const rw = Math.min(bw * 0.5, 0.7 * k), sh = Math.min(rl * 0.78, 0.24 * k), sw = Math.min(sh * 0.72, rw * 0.46);
  const rest = grp(box(rw, rl, 0.006, dark, 0, 0, -0.003));
  for (const s of [-1, 1]) rest.add(box(sw, sh, 0.003, paper, s * (sw / 2 + 0.001), rl * 0.06, 0.002));   // as duas páginas da partitura
  rest.position.set(0, yp, Math.max(zb, -d / 2 + rl * Math.sin(lean)) + 0.008);
  rest.rotation.x = -lean;
  g.add(rest);
  if (portable) {                                                                                    // pé em X: dois quadros de tubo cruzados e as travessas
    const r = 0.013 * k, xs = bw * 0.34, zs = D * 0.3, pipes = [];
    for (const sx of [-1, 1]) {
      for (const sz of [-1, 1]) pipes.push(tube([[sx * xs, r, sz * zs], [-sx * xs * 0.82, yb - r, sz * zs]], r, metal, { seg: 2 }));
      pipes.push(rod(r, d, metal, sx * xs, r, 0, 'z', { seg: 12 }));                                 // travessa no chão…
      pipes.push(rod(r, D * 0.86, metal, sx * xs * 0.82, yb - r, 0, 'z', { seg: 12 }));              // …e a que apoia o teclado
    }
    g.add(fuse(pipes, metal));
  } else {                                                                                           // móvel: laterais com sapata, painel de fundo e pedaleira
    for (const s of [-1, 1]) {
      g.add(box(side, keyY, D * 0.94, body, s * (w / 2 - side / 2), 0, zm));
      g.add(rbox(side * 1.5, 0.035 * k, d, body, s * (w / 2 - side * 0.75), 0, 0, 0.008));
    }
    g.add(box(bw, yb * 0.42, 0.016, body, 0, yb * 0.56, zb + 0.03));
    g.add(box(bw, 0.035 * k, 0.07 * k, body, 0, 0.05 * k, zm - D * 0.1));
    const pl = Math.min(0.075 * k, d * 0.3), brass = mat.metal('#c2a15c', 0.28);                     // pedais
    for (const i of [-1, 0, 1]) g.add(rbox(0.022 * k, 0.008 * k, pl, brass, i * 0.08 * k, 0.062 * k, zm - D * 0.1 + pl * 0.8, 0.003));
  }
  return g;
}

/** Alto-falante de frente para +Z, apoiado no plano z = 0: aro, borda de borracha, cone e calota. Salta R × 0,18 do painel. */
function woofer(R, coneMat) {
  const p = R * 0.18, g = grp();
  g.add(torus(R - p / 2, p / 2, mat.metal('#3d3e42', 0.38), 0, 0, p / 2, { upright: true }));        // aro
  g.add(torus(R * 0.76, R * 0.075, mat.rubber(), 0, 0, p * 0.5, { upright: true }));                // borda de borracha
  const bowl = lathe([[R * 0.72, p * 0.62], [R * 0.48, p * 0.34], [R * 0.2, p * 0.1]], coneMat, 0, 0, 0, 28);  // de fora para dentro: é a face côncava que aparece
  bowl.rotation.x = Math.PI / 2;
  g.add(bowl);
  g.add(ball(R * 0.25, mat.plastic('#2a2b2e', 0.4), 0, 0, p * 0.1, { sz: 0.5 }));                   // calota
  return g;
}

/** Tweeter (o falante pequeno dos agudos): plaquinha de metal e domo. */
function tweeter(r) {
  const t = r * 0.12, g = grp();
  g.add(rod(r, t, mat.metal('#3d3e42', 0.38), 0, 0, t / 2, 'z', { seg: 28 }));
  g.add(torus(r * 0.6, r * 0.09, mat.rubber(), 0, 0, t, { upright: true }));
  g.add(ball(r * 0.46, mat.metal('#c7cbd0', 0.3), 0, 0, t, { sz: 0.55 }));
  return g;
}

/** Duto do grave: um aro brilhante em volta de um buraco escuro. */
function bassPort(r) {
  const ring = torus(r, r * 0.16, mat.plastic('#0f0f11', 0.25), 0, 0, r * 0.16, { upright: true });
  return grp(ring, rod(r, 0.002, mat.basic('#050506', 1), 0, 0, 0.001, 'z', { seg: 24 }));
}

export const BUILDERS = {
  sofa(it) {
    return sofaBody(it.w, it.d, it.h, it.color, it.color2, it.seats, it.rnd);
  },

  poltrona(it) {
    return sofaBody(it.w, it.d, it.h, it.color || '#5c7a63', it.color2, 1, it.rnd);
  },

  mesa_centro(it) {
    const { w, d, h } = it;
    const wood = mat.wood(it.color || '#a57c52');
    const g = grp();
    const top = Math.min(0.045, h * 0.14);
    g.add(slab(w, d, top, wood, 0, h - top, 0, 0.012));                                        // tampo
    const shelfY = h * 0.3;
    g.add(slab(w * 0.9, d * 0.86, top * 0.7, mat.wood(shade(it.color || '#a57c52', 0.86)), 0, shelfY, 0));  // prateleira de baixo
    g.add(legs(w, d, h - top, wood, { inset: 0.02, r: Math.min(0.025, w * 0.03), square: true }));
    return g;
  },

  rack(it) {
    const { w, d, h } = it;
    const body = mat.wood(it.color || '#8b6844'), front = mat.paint(it.color2 || shade(it.color || '#8b6844', 1.22), 0.4);
    const foot = Math.min(0.1, h * 0.2), t = 0.022;
    const g = grp();
    g.add(rbox(w, h - foot, d, body, 0, foot, 0, 0.012));                                      // corpo
    const n = Math.max(2, Math.round(w / 0.6));
    const cw = (w - t * 2) / n, fh = h - foot - t * 2;
    for (let i = 0; i < n; i++) {
      const x = -w / 2 + t + cw * (i + 0.5);
      if (n > 2 && i === Math.floor(n / 2)) {                                                  // nicho aberto no meio (aparelhos)
        g.add(box(cw - 0.012, fh, 0.012, mat.basic('#221d1a', 0.9), x, foot + t, d / 2 - 0.03));
        g.add(rbox(cw * 0.6, 0.05, d * 0.5, mat.plastic('#17181b', 0.35), x, foot + t + 0.004, d / 2 - 0.05 - d * 0.25, 0.008));
      } else {
        g.add(rbox(cw - 0.012, fh, 0.02, front, x, foot + t, d / 2 - 0.006, 0.006));           // porta
        g.add(box(0.012, fh * 0.4, 0.014, mat.metal('#2b2c2f', 0.4), x + (i < n / 2 ? 1 : -1) * (cw / 2 - 0.045), foot + t + fh * 0.3, d / 2 + 0.008));  // puxador
      }
    }
    g.add(legs(w, d, foot, mat.metal('#2b2c2f', 0.45), { inset: 0.05, r: 0.014 }));
    return g;
  },

  tv(it) {
    const { w, d, h } = it;
    const frame = mat.plastic('#141517', 0.35);
    const g = grp();
    const panelD = Math.min(d, 0.045), standH = Math.min(0.06, h * 0.09);
    const body = rbox(w, h - standH, panelD, frame, 0, standH, -d / 2 + panelD / 2, 0.012);     // corpo da tela, encostado atrás
    g.add(body);
    const screen = box(w - 0.024, h - standH - 0.03, 0.004, mat.screen(), 0, standH + 0.018, -d / 2 + panelD + 0.001);
    g.add(tag(screen, 'screen'));
    g.add(box(w * 0.34, standH * 0.5, d, frame, 0, 0, 0));                                     // pé (some quando a TV é de parede: fica rente)
    g.add(box(0.05, standH, panelD * 0.8, frame, 0, 0, -d / 2 + panelD / 2));
    return g;
  },

  estante(it) {
    const { w, d, h, rnd } = it;
    const wood = mat.wood(it.color || '#b99363'), back = mat.wood(shade(it.color || '#b99363', 0.78));
    const t = Math.min(0.025, w * 0.04);
    const g = grp();
    g.add(box(w, h, 0.012, back, 0, 0, -d / 2 + 0.006));                                       // fundo
    for (const s of [-1, 1]) g.add(box(t, h, d, wood, s * (w / 2 - t / 2), 0, 0));             // laterais
    const shelves = Math.max(2, Math.round(h / 0.36));
    const palette = ['#b5392f', '#27415f', '#e5c04b', '#5f8f5b', '#ece0c8', '#6e2231', '#3c3f44', '#d98a4e', '#7fa7b8'];
    for (let i = 0; i <= shelves; i++) {
      const y = i === shelves ? h - t : (h - t) * (i / shelves);
      g.add(box(w - t * 2, t, d - 0.012, wood, 0, y, 0.006));                                  // prateleira
      if (i === shelves) break;
      const clear = (h - t) / shelves - t - 0.03;
      let x = -w / 2 + t + 0.02;
      const style = rnd();
      while (x < w / 2 - t - 0.06) {                                                           // livros e objetos
        if (style > 0.72 && x > -0.1 && x < 0.1) {
          g.add(at(cyl(0.05, Math.min(0.16, clear), mat.ceramic(palette[Math.floor(rnd() * 9)]), 0, 0, 0, { rTop: 0.035 }), x + 0.06, y + t, d * 0.1));
          x += 0.16; continue;
        }
        const bw = 0.022 + rnd() * 0.03, bh = clear * (0.62 + rnd() * 0.36), bd = d * (0.55 + rnd() * 0.2);
        if (x + bw > w / 2 - t - 0.01 || rnd() < 0.1) { x += 0.05; continue; }
        g.add(box(bw, bh, bd, mat.basic(palette[Math.floor(rnd() * 9)], 0.75), x + bw / 2, y + t, -d / 2 + 0.014 + bd / 2));
        x += bw + 0.002;
      }
    }
    void ball;
    return g;
  },

  sofa_canto(it) {
    const { w, d, h } = it;
    const side = /chaise[^.;,]{0,24}esquerd|(lado|canto) esquerdo/.test(hintOf(it)) ? -1 : 1;       // lado da chaise para quem olha o sofá de frente (padrão: +X)
    const base = it.color || '#8d9299';
    const fab = mat.fabric(base), soft = mat.fabric(shade(base, 1.1)), accent = mat.fabric(it.color2 || shade(base, 0.72));
    const md = Math.min(0.95, d * 0.56), zm = -d / 2 + md / 2;                                       // corpo principal: a largura toda, junto das costas
    // as mesmas proporções de sofaBody, para os dois sofás serem da mesma família
    const foot = Math.min(0.07, h * 0.1), arm = Math.min(0.2, w * 0.13), back = Math.min(0.24, md * 0.27);
    const seatTop = Math.min(0.44, h * 0.52), baseTop = seatTop * 0.62, armTop = Math.min(h * 0.74, seatTop + 0.2);
    const inner = w - 2 * arm, n = Math.max(2, it.seats || Math.round(inner / 0.72)), cw = inner / n;
    const g = grp();
    g.add(rbox(w, baseTop - foot, md, fab, 0, foot, zm, 0.035));                                    // base
    g.add(rbox(w, h - foot, back, fab, 0, foot, -d / 2 + back / 2, 0.06));                          // encosto
    for (const s of [-1, 1]) g.add(rbox(arm, armTop - foot, md, fab, s * (w / 2 - arm / 2), foot, zm, 0.06));  // braços
    const xc = side * (inner / 2 - cw / 2), ext = d - md;                                            // a chaise: o lugar da ponta, que avança até a frente
    g.add(rbox(cw, baseTop - foot, ext + 0.1, fab, xc, foot, d / 2 - (ext + 0.1) / 2, 0.035));      // base da chaise (entra um palmo na base principal)
    const bh = (h - seatTop) * 0.78;
    for (let i = 0; i < n; i++) {                                                                   // i = 0 é a chaise
      const x = side * (inner / 2 - cw * (i + 0.5)), cd = (i ? md : d) - back - 0.01;
      const seat = rbox(cw - 0.015, seatTop - baseTop + 0.03, cd, soft, x, baseTop - 0.03, -d / 2 + back + 0.01 + cd / 2, 0.045);
      g.add(seat);                                                                                  // assento (o da chaise é um só, comprido)
      const cushion = rbox(cw - 0.03, bh, 0.15, soft, x, seatTop, -d / 2 + back + 0.06, 0.055);     // almofada do encosto
      cushion.rotation.x = -0.1;
      g.add(cushion);
    }
    const ps = Math.min(0.36, (h - seatTop) * 0.8), pz = -d / 2 + back + 0.2;
    if (cw > ps * 1.15) {                                                                           // almofadas soltas (cor secundária), uma em cada ponta
      g.add(pillow(ps, accent, -side * (inner / 2 - ps * 0.55), seatTop, pz));
      g.add(pillow(ps * 0.92, mat.fabric(shade(it.color2 || base, 1.25)), side * (inner / 2 - ps * 0.55), seatTop, pz));
    }
    if (ext > 0.45 && cw > 0.4) {                                                                   // manta jogada no pé da chaise, caindo dos dois lados
      const wool = mat.fabric(mix(it.color2 || base, '#e0cda8', 0.75)), td = Math.min(0.42, ext * 0.5), zt = d / 2 - td / 2 - 0.1;
      const drop = Math.min(0.28, seatTop - foot - 0.03);
      g.add(rbox(cw + 0.012, 0.03, td, wool, xc, seatTop - 0.006, zt, 0.013));
      const drape = (s, len, depth) => rbox(0.028, len, depth, wool, xc + s * (cw / 2 + 0.004), seatTop + 0.016 - len, zt, 0.013);
      g.add(drape(-side, drop, td * 0.97), drape(side, drop * 0.4, td * 0.94));                     // a ponta comprida cai por dentro do L; a curta, por fora
    }
    const wood = mat.wood('#3b2c22'), leg = { inset: 0.03, r: 0.022, rTop: 0.028, seg: 14 };
    g.add(at(legs(w, md, foot, wood, leg), 0, 0, zm));
    for (const s of [-1, 1]) g.add(cyl(leg.r, foot, wood, xc + s * (cw / 2 - 0.052), 0, d / 2 - 0.052, leg));  // pés da ponta da chaise
    return g;
  },

  puff(it) {
    const { w, d, h } = it, hint = hintOf(it);
    const leather = /couro|corino|courino/.test(hint);
    const base = it.color || (leather ? '#a8683d' : '#4f7a80');
    const cover = (color) => (leather ? mat.leather(color) : mat.fabric(color));
    const fab = cover(base), soft = cover(shade(base, 1.1)), seam = cover(shade(base, 0.6));
    const button = it.color2 ? cover(it.color2) : seam, wood = mat.wood('#3b2c22');
    const foot = Math.min(0.045, h * 0.12), btn = clamp(Math.min(w, d) * 0.04, 0.006, 0.028);
    const top = h - btn * 0.5, bodyH = (top - foot) * 0.64, padH = top - foot - bodyH;               // o botão do centro fecha a altura
    const g = grp();
    if (/redond|circular|cilindr/.test(hint)) {                                                     // redondo: um tambor em gomos, com as costuras à vista
      const sr = clamp(Math.min(w, d) * 0.007, 0.002, 0.004), R = Math.min(w, d) / 2 - sr;          // sr = raio da costura
      const H = top - foot, e = Math.min(R * 0.24, H * 0.3), round = grp(), seams = [];
      round.add(lathe(drum(R, H, e), fab, 0, foot, 0, 48));
      const path = [[0, foot + e, R], [0, top - e, R]];                                             // cada costura sobe pelo lado, dobra a quina e vai até o botão
      for (const deg of [22.5, 45, 67.5]) path.push([0, top - e + Math.sin((deg * Math.PI) / 180) * e, R - e + Math.cos((deg * Math.PI) / 180) * e]);
      path.push([0, top, R - e], [0, top, btn * 0.8]);
      for (let i = 0; i < 10; i++) {
        const seamLine = grp(tube(path, sr, seam, { seg: 18 }));
        seamLine.rotation.y = (i / 10) * Math.PI * 2;
        seams.push(seamLine);
      }
      round.add(fuse(seams, seam));
      round.add(ball(btn, button, 0, h - btn * 0.45, 0, { sy: 0.45 }));                              // botão
      for (let i = 0; i < 4; i++) {
        const a = Math.PI / 4 + (i * Math.PI) / 2;
        round.add(cyl(0.016, foot, wood, Math.cos(a) * R * 0.62, 0, Math.sin(a) * R * 0.62, { rTop: 0.022, seg: 14 }));
      }
      round.scale.set(w / (2 * (R + sr)), 1, d / (2 * (R + sr)));                                    // planta oval quando w ≠ d
      g.add(round);
    } else {
      const r = Math.min(w, d, h) * 0.13, pr = Math.min(padH * 0.46, r * 1.4);
      g.add(rbox(w * 0.96, bodyH + padH * 0.3, d * 0.96, fab, 0, foot, 0, r));                       // corpo
      g.add(rbox(w, padH, d, soft, 0, foot + bodyH, 0, pr));                                         // almofada do assento, um pouco saliente
      g.add(box(w - 2 * pr, 0.004, 0.006, seam, 0, top - 0.002, 0));                                 // costura em cruz
      g.add(box(0.006, 0.004, d - 2 * pr, seam, 0, top - 0.002, 0));
      g.add(ball(btn, button, 0, h - btn * 0.45, 0, { sy: 0.45 }));                                  // botão
      g.add(legs(w * 0.96, d * 0.96, foot, wood, { inset: 0.025, r: 0.016, rTop: 0.022 }));
    }
    return g;
  },

  mesa_lateral(it) {
    const { w, d, h } = it, hint = hintOf(it);
    const c = it.color || '#a57c52', tone = woody(c) ? c : '#a57c52';                               // tone = a madeira que acompanha a peça
    const glass = /vidro/.test(hint), stone = /marmore|granito|pedra/.test(hint);
    const top = glass ? mat.glass('#b5d2d6', 0.42) : stone ? mat.stone(it.color || '#e6e3dc') : finish(c);
    const leg = it.color2 ? finish(it.color2) : glass || /metal|ferro|aco|industrial/.test(hint) ? mat.metal('#2b2c2f', 0.45) : mat.wood(tone);
    const shelf = mat.wood(shade(tone, 0.86));
    const t = clamp(h * 0.05, 0.016, 0.034), H = h - t;                                              // espessura do tampo; altura até ele
    const g = grp();
    if (/redond|circular|oval/.test(hint) || (!/quadrad|retang/.test(hint) && Math.abs(w - d) <= Math.max(w, d) * 0.2)) {
      const R = Math.min(w, d) / 2, round = grp();
      const bevel = glass ? 0 : t * 0.5;                                                             // tampo redondo, chanfrado por baixo (o de vidro é uma peça só)
      round.add(cyl(R, t - bevel, top, 0, H + bevel, 0, { seg: 48 }));
      if (bevel) round.add(cyl(R - bevel * 1.2, bevel, top, 0, H, 0, { rTop: R, seg: 48 }));
      const r2 = R * 0.84, r1 = Math.max(R * 0.4, r2 - H * 0.36), lr = clamp(R * 0.065, 0.006, 0.022);  // os pés saem de r1 (em cima) e chegam ao chão em r2
      if (glass) round.add(torus(r1 + lr, lr * 0.6, leg, 0, H - lr * 0.6, 0));                       // o vidro apoia num aro de metal;
      else round.add(cyl(r1 + lr * 2, t * 0.7, leg, 0, H - t * 0.7, 0, { seg: 32 }));                // o de madeira, num disco que prende os pés
      const tilt = Math.atan((r2 - r1) / H), len = Math.hypot(H, r2 - r1);
      for (let i = 0; i < 3; i++) {                                                                  // três pés palito, abertos para fora
        const a = Math.PI / 2 + (i * Math.PI * 2) / 3;
        const p = grp(cyl(lr * 0.7, len, leg, 0, 0, 0, { rTop: lr * 1.25, seg: 14 }));
        p.position.set(Math.cos(a) * r2, 0, Math.sin(a) * r2);
        p.rotation.set(0, -a, tilt);
        round.add(p);
      }
      const ys = H * 0.32, rs = r2 - (r2 - r1) * (ys / H);
      round.add(cyl(rs - lr * 0.15, t * 0.7, shelf, 0, ys, 0, { seg: 40 }));                         // prateleira de baixo, presa nos pés por dentro
      round.scale.set(w / (2 * R), 1, d / (2 * R));                                                  // planta oval quando w ≠ d
      g.add(round);
    } else {
      const frame = glass || stone ? mat.wood(tone) : finish(c), inset = Math.min(0.03, w * 0.07, d * 0.07);
      const ah = clamp(h * 0.16, 0.04, 0.11), ya = H - ah, zf = d / 2 - inset, lr = clamp(Math.min(w, d) * 0.035, 0.006, 0.02);
      const kl = Math.min(0.02, inset * 0.6);
      g.add(slab(w, d, t, top, 0, H, 0, 0.01));                                                      // tampo
      g.add(box(w - 2 * inset, ah, d - 2 * inset, frame, 0, ya, 0));                                 // saia
      const drawer = woody(c) && !glass && !stone ? mat.wood(shade(c, 1.1)) : frame;
      g.add(rbox(w - 2 * inset - 4 * lr, ah - 0.016, 0.014, drawer, 0, ya + 0.008, zf + 0.004, 0.004));   // gaveta
      g.add(rod(0.01, kl, mat.metal('#2b2c2f', 0.4), 0, ya + ah / 2, zf + 0.011 + kl / 2, 'z', { seg: 16 }));   // puxador
      g.add(legs(w, d, H, leg, { inset: 0.4 * lr + 0.004, r: lr * 0.6, rTop: lr }));
      g.add(slab(w - 2 * inset - 0.02, d - 2 * inset - 0.02, t * 0.7, shelf, 0, h * 0.2, 0));        // prateleira de baixo
    }
    return g;
  },

  aparador(it) {
    const hint = hintOf(it), c = it.color || '#ece8df', oak = '#b08a5e';
    const m = {
      body: finish(c), front: finish(it.color2 || c, 0.38),
      top: woody(c) ? mat.wood(shade(c, 0.9)) : lightness(c) > 0.5 ? mat.wood(oak) : mat.paint(c, 0.36),   // laca clara leva tampo de carvalho
      leg: mat.wood(woody(c) ? shade(c, 0.78) : oak),
      gap: mat.basic(shade(c, 0.28), 0.9),
      pull: mat.metal(lightness(c) > 0.5 ? '#b3925a' : '#2b2c2f', 0.35),                             // latão no móvel claro, preto no escuro
      knobs: it.rnd() < 0.45,                                                                        // puxador redondo ou em barra
    };
    const slim = /console/.test(hint) || (it.d <= 0.33 && !/buffet|bufe|balcao|porta/.test(hint));   // estreito: vira console de corredor
    return slim ? hallConsole(it, m) : buffet(it, m);
  },

  lareira(it) {
    const { w, d, h, rnd } = it, hint = hintOf(it);
    const stone = /pedra|rustic/.test(hint);                                                        // blocos grandes de pedra em vez de tijolinho
    const c = it.color || (stone ? '#b9af9d' : '#a65f45');
    const tones = [c, shade(c, 0.86), shade(c, 1.13)].map((tone) => mat.brick(tone));               // alvenaria nunca é de uma cor só
    const mortar = mat.basic(lightness(c) > 0.55 ? shade(c, 0.84) : mix(c, '#ddd5c6', 0.68), 0.95);
    const soot = mat.brick('#3a302b'), iron = mat.metal('#232326', 0.6);
    const hearth = clamp(h * 0.05, 0.02, 0.07), shelfT = clamp(h * 0.065, 0.03, 0.09);
    const ov = Math.min(0.04, d * 0.1, w * 0.04);                                                   // quanto a soleira e a prateleira passam da alvenaria
    const bw = w - 2 * ov, zb = -d / 2, zf = d / 2 - ov, y0 = hearth, y1 = h - shelfT, H = y1 - y0;
    const g = grp();
    g.add(rbox(w, hearth, d, mat.stone('#56524c'), 0, 0, 0, 0.008));                                 // soleira de pedra
    g.add(rbox(w, shelfT, d, mat.wood(it.color2 || '#7a5638'), 0, y1, 0, 0.012));                    // prateleira (console) de madeira maciça

    // alvenaria em fiadas: ombreiras dos dois lados da boca, lintel por cima e as fiadas inteiras até a prateleira
    const nC = clamp(Math.round(H / (stone ? 0.14 : 0.072)), 4, 22), ph = H / nC, joint = Math.min(0.012, ph * 0.14);
    const len = Math.max(ph * (stone ? 2.3 : 2.9), bw / 14), nL = stone ? 1 : 2;
    const jamb = bw * 0.21, ow = bw - 2 * jamb;                                                      // ombreiras e largura da boca
    const nO = Math.max(1, Math.min(Math.round(nC * 0.6), nC - nL - 1, Math.ceil((ow * 1.1) / ph))), oh = nO * ph;   // fiadas da boca: não mais alta que larga
    const rows = [[], [], []];
    const block = (xa, xb, y, hh, z1, ea, eb) => rows[Math.floor(rnd() * 3)].push(                  // ea/eb = meia junta em cada ponta
      box(xb - xa - ea - eb, hh - joint, z1 - zb, tones[0], (xa + ea + xb - eb) / 2, y + joint / 2, (z1 + zb) / 2));
    const course = (xa, xb, y, half, z1, mirror) => {                                               // nas fiadas `half` começa com meio bloco (amarração)
      let x = xa;
      while (x < xb - 1e-4) {
        let L = x === xa && half ? len / 2 : len;
        if (xb - x - L < len * 0.3) L = xb - x;                                                     // sobra pequena: emenda no último
        const ea = x > xa ? joint / 2 : 0, eb = x + L < xb - 1e-4 ? joint / 2 : 0;
        block(x, x + L, y, ph, z1, ea, eb);
        if (mirror) block(-x - L, -x, y, ph, z1, eb, ea);
        x += L;
      }
    };
    for (let i = 0; i < nC; i++) {
      const y = y0 + i * ph;
      if (i < nO) course(-bw / 2, -ow / 2, y, i % 2, zf, true);                                      // ombreiras
      else if (i === nO && stone) {                                                                  // lintel de pedra, com a chave no meio
        const ks = bw * 0.09;
        block(-bw / 2, -ks, y, ph, zf, 0, joint / 2);
        block(-ks, ks, y, ph, zf + ov * 0.3, joint / 2, joint / 2);
        block(ks, bw / 2, y, ph, zf, joint / 2, 0);
      } else if (i === nO) {                                                                         // lintel de tijolos em pé
        const ns = Math.max(3, Math.round(bw / (ph * 0.95)));
        for (let k = 0; k < ns; k++) block(-bw / 2 + (k * bw) / ns, -bw / 2 + ((k + 1) * bw) / ns, y, ph * nL, zf, k ? joint / 2 : 0, k < ns - 1 ? joint / 2 : 0);
      } else if (i >= nO + nL && i < nC - 1) course(-bw / 2, bw / 2, y, i % 2, zf, false);
      else if (i === nC - 1) course(-bw / 2 - ov * 0.45, bw / 2 + ov * 0.45, y, i % 2, zf + ov * 0.45, false);   // a última fiada salta, sob a prateleira
    }
    rows.forEach((list, i) => { if (list.length) g.add(fuse(list, tones[i])); });
    const mz = zf - 0.005 - zb;                                                                      // argamassa: o miolo, um pouco recuado dos blocos
    for (const s of [-1, 1]) g.add(box(jamb - 0.008, oh, mz, mortar, s * (ow / 2 + jamb / 2), y0, zb + mz / 2));
    g.add(box(bw - 0.008, H - oh - joint / 2 - 0.002, mz, mortar, 0, y0 + oh + joint / 2 + 0.002, zb + mz / 2));

    // fornalha: fundo e paredes pretos de fuligem, cinzas no chão
    const backT = Math.min(0.05, d * 0.12), fz0 = zb + backT, fz1 = zf - Math.min(0.1, (zf - zb) * 0.3), fd = zf - fz0;
    g.add(box(ow + 0.02, oh + 0.02, backT, soot, 0, y0, zb + backT / 2));
    for (const s of [-1, 1]) g.add(box(0.012, oh, fz1 - fz0, soot, s * (ow / 2 - 0.004), y0, (fz0 + fz1) / 2));
    g.add(box(ow, 0.012, fz1 - fz0, soot, 0, y0 + oh - 0.01, (fz0 + fz1) / 2));
    g.add(box(ow - 0.02, 0.006, fd - 0.01, mat.basic('#2b2624', 0.95), 0, y0, fz0 + (fd - 0.01) / 2));

    // o fogo: grelha de ferro, três toras, brasas e as chamas
    const fzm = fz0 + fd * 0.46, ll = ow * 0.64, lr = clamp(Math.min(ow * 0.075, oh * 0.1, fd * 0.14), 0.006, 0.06);
    const gh = lr * 0.9, yg = y0 + 0.006, grate = [];
    for (const s of [-1, 1]) {
      grate.push(box(lr * 0.3, gh, fd * 0.56, iron, s * ll * 0.36, yg, fzm));                        // dois trilhos…
      grate.push(cyl(lr * 0.2, lr * 3.4, iron, s * ll * 0.36, yg, fzm + fd * 0.28, { seg: 10 }));    // …com os cães de lareira na frente…
      grate.push(ball(lr * 0.36, iron, s * ll * 0.36, yg + lr * 3.6, fzm + fd * 0.28, { seg: 12 }));
    }
    for (let i = 0; i < 4; i++) grate.push(rod(lr * 0.16, ll * 0.86, iron, 0, yg + gh, fzm + fd * 0.56 * (i / 3 - 0.5), 'x', { seg: 8 }));  // …e as barras
    g.add(fuse(grate, iron));
    const bark = mat.wood('#4a382b', 0.9), core = mat.wood('#c9a877', 0.8), barks = [], cores = [];
    const log = (r, length, x, y, z, ry) => {                                                       // o miolo claro aparece nas pontas cortadas
      for (const [list, rr, ln, material] of [[barks, r, length, bark], [cores, r * 0.84, length + 0.005, core]]) {
        const m = rod(rr, ln, material, x, y, z, 'x', { seg: 14 });
        m.rotation.y = ry;
        list.push(m);
      }
    };
    const yl = yg + gh + lr * 1.16;                                                                  // eixo das toras de baixo, deitadas nas barras
    log(lr, ll, -ll * 0.03, yl, fzm - lr * 1.05, 0.06);
    log(lr * 0.92, ll * 0.94, ll * 0.04, yl - lr * 0.08, fzm + lr, -0.08);
    log(lr * 0.86, ll * 0.82, 0, yl + lr * 1.62, fzm - lr * 0.05, Math.min(0.42, (fd * 0.26) / (ll * 0.41)));  // a de cima, atravessada (sem sair da fornalha)
    g.add(fuse(barks, bark), fuse(cores, core));
    const embers = ball(ll * 0.34, mat.glow('#ff5a24', 0.8), 0, yg + gh * 0.4, fzm, { sy: (gh * 0.45) / (ll * 0.34), sz: Math.min(0.75, (fd * 0.3) / (ll * 0.34)) });
    embers.castShadow = false;
    g.add(embers);                                                                                   // brasas sob a grelha
    const fy = yl + lr * 0.6, fh = Math.max(lr, Math.min(lr * 6.5, y0 + oh - 0.03 - fy));
    const flame = (r, hh, color, power, x, z, lean) => {                                            // gota de fogo; a malha fica no meio da chama (é onde a luz nasce)
      const drop = [[0, 0], [0.62, 0.06], [1, 0.22], [0.84, 0.45], [0.42, 0.74], [0.13, 0.92], [0, 1]].map(([pr, py]) => [pr * r, (py - 0.5) * hh]);
      const m = lathe(drop, mat.glow(color, power), x, fy + hh / 2, z, 14);
      m.scale.z = 0.62;
      m.rotation.z = lean;
      m.castShadow = false;                                                                          // fogo não faz sombra
      return m;
    };
    g.add(tag(flame(lr * 1.5, fh, '#ff8a2b', 1.6, 0, fzm - lr * 0.2, 0.04), 'lamp'));                // a chama do meio é a que ilumina a sala à noite
    g.add(flame(lr * 1.1, fh * 0.72, '#ff6a1c', 1.3, -ll * 0.24, fzm, 0.2));
    g.add(flame(lr * 1.15, fh * 0.8, '#ff741f', 1.3, ll * 0.22, fzm - lr * 0.1, -0.16));
    g.add(flame(lr * 0.75, fh * 0.55, '#ffd166', 1.9, ll * 0.05, fzm + lr * 0.8, -0.05));
    return g;
  },

  piano(it) {
    const { w, d, h } = it, hint = hintOf(it);
    if (/teclado|digital|eletr|sintetizador/.test(hint)) return digitalPiano(it, /teclado|sintetizador/.test(hint));   // o resto é o piano de armário
    const c = it.color || '#1c1c1f';
    const body = woody(c) ? mat.wood(c, 0.3) : mat.paint(c, 0.14);                                   // verniz, ou laca brilhante
    const panel = it.color2 ? finish(it.color2, 0.2) : body, brass = mat.metal('#c2a15c', 0.28);
    const k = clamp(h / 1.1, 0.4, 1.6);                                                              // escala das miudezas
    const side = clamp(w * 0.028, 0.012, 0.05), lidT = clamp(h * 0.028, 0.012, 0.035), ovh = Math.min(0.01, side * 0.3);
    const prot = d * 0.36, zb = -d / 2, zf = d / 2, zc = zf - prot;                                  // prot = quanto o teclado avança da caixa (que acaba em zc)
    const zp = zc - Math.min(0.016, prot * 0.08);                                                    // plano dos painéis, um pouco recuado das laterais
    const hs = h - lidT, keyY = h * 0.62, toeH = clamp(h * 0.085, Math.min(0.03, h * 0.1), 0.11), armH = clamp(h * 0.085, Math.min(0.04, h * 0.12), 0.11);
    const ya0 = keyY - armH * 0.72, ya1 = keyY + armH * 0.28, xs = w / 2 - ovh - side / 2, innerW = w - 2 * ovh - 2 * side;
    const g = grp();

    // laterais: a caixa alta atrás, o braço na altura do teclado e a sapata no chão, num perfil só (desenhado em z, y)
    const f = Math.min(armH * 0.4, prot * 0.3), tc = Math.min(toeH * 0.45, prot * 0.3);
    const profile = [[zb, 0], [zf, 0], [zf, toeH * 0.55], [zf - tc, toeH], [zc, toeH], [zc, ya0 - f], [zc + f, ya0], [zf, ya0],
      [zf, ya1 - f * 0.7], [zf - f * 0.7, ya1], [zc, ya1], [zc, hs], [zb, hs]];
    const lr = clamp(side * 0.6, 0.006, 0.034), legH = ya0 - toeH, zl = zf - tc - lr * 1.3;
    const turned = [[1.2, 0], [1.2, 0.04], [0.74, 0.08], [0.82, 0.3], [1, 0.84], [0.76, 0.9], [1.2, 0.94], [1.2, 1]].map(([pr, py]) => [pr * lr, py * legH]);
    for (const s of [-1, 1]) {
      const cheek = extrude(profile, side, body, s * xs, 0, 0);
      cheek.rotation.y = -Math.PI / 2;
      g.add(cheek, lathe(turned, body, s * xs, toeH, zl, 18));                                       // …e a perna torneada sob o braço
    }
    g.add(box(innerW + 0.004, hs, zp - zb, body, 0, 0, (zb + zp) / 2));                              // a caixa (cordas e martelos lá dentro)
    g.add(slab(w, zc + 0.012 - zb, lidT, body, 0, hs, (zb + zc + 0.012) / 2, 0.006));               // tampa de cima
    g.add(box(innerW, toeH, zc - zp, body, 0, 0, (zp + zc) / 2));                                    // rodapé, de onde saem os pedais

    // teclado: mesa, régua da frente, blocos das pontas e as 88 teclas
    const keyT = 0.018 * k, bedT = clamp(h * 0.04, 0.015, 0.05), slip = prot * 0.1, keyL = prot * 0.62, yk = keyY - keyT;
    const zk1 = zf - 0.006 - slip, zk0 = zk1 - keyL, blockW = clamp(w * 0.022, 0.008, 0.04);
    g.add(box(innerW, bedT, zf - 0.006 - zp, body, 0, yk - bedT, (zp + zf - 0.006) / 2));
    g.add(box(innerW, keyT * 0.8, slip, body, 0, yk, zk1 + slip / 2));
    for (const s of [-1, 1]) g.add(box(blockW, keyT + 0.012 * k, zk1 + slip - zk0, body, s * (innerW / 2 - blockW / 2), yk, (zk0 + zk1 + slip) / 2));
    const keysW = innerW - 2 * blockW - 0.004;
    g.add(pianoKeys(keysW, keyL, keyT, yk, zk0));
    g.add(box(keysW, keyT + 0.004 * k, 0.008 * k, mat.fabric('#8f1d26'), 0, yk, zk0 - 0.004 * k));   // feltro vermelho atrás das teclas

    // tampa do teclado aberta (inclinada para trás, com a plaquinha da marca) e a régua que a fecha por cima
    const fbV = clamp(h * 0.105, 0.04, 0.14), zfb = zk0 - 0.008 * k, run = Math.max(0.002, zfb - zp - 0.022 * k);
    const slant = Math.hypot(fbV, run), fbT = 0.014 * k;
    const fall = grp(box(innerW - 0.004, slant + keyT, fbT, body, 0, -keyT, -fbT / 2), box(0.11 * k, 0.011 * k, 0.003, brass, 0, slant * 0.52, 0));
    fall.position.set(0, keyY, zfb);
    fall.rotation.x = -Math.atan2(run, fbV);
    const yr = keyY + fbV, yu = yr + 0.01 * k, upH = hs - yu;
    g.add(fall, box(innerW, 0.014 * k, 0.036 * k, body, 0, yr - 0.004 * k, zp + 0.018 * k));

    // painéis almofadados (em cima e embaixo do teclado) e a partitura aberta
    if (upH > 0.03) g.add(rbox(innerW * 0.94, upH * 0.8, 0.012, panel, 0, yu + upH * 0.1, zp + 0.003, 0.004));
    const lowH = yk - bedT - toeH, sh = Math.min(upH * 0.82, 0.2 * k), sw = Math.min(sh * 0.72, innerW * 0.3), paper = mat.paint('#f5f2ea', 0.8);
    if (lowH > 0.05) g.add(rbox(innerW * 0.94, lowH * 0.8, 0.012, panel, 0, toeH + lowH * 0.1, zp + 0.003, 0.004));
    if (sh > 0.04) {
      const score = grp(box(sw, sh, 0.003, paper, -sw / 2 - 0.001, 0, 0), box(sw, sh, 0.003, paper, sw / 2 + 0.001, 0, 0));
      score.position.set(-innerW * 0.04, yu, zp + 0.03 * k);
      score.rotation.x = -Math.asin(clamp((0.03 * k - 0.014) / sh, 0, 0.4));                         // encostada no painel
      g.add(score);
    }
    const pl = Math.min(0.085 * k, prot * 0.45);
    for (const i of [-1, 0, 1]) {                                                                    // pedais de latão
      const pedal = rbox(0.022 * k, 0.009 * k, pl, brass, i * 0.085 * k, toeH * 0.4, zc + pl / 2 - 0.012 * k, 0.004);
      pedal.rotation.x = 0.1;
      g.add(pedal);
    }
    return g;
  },

  aquario(it) {
    const { w, d, h, rnd } = it;
    const c = it.color || '#8b6844';
    const trim = mat.plastic('#1b1c1f', 0.45), g = grp();
    const hood = clamp(h * 0.05, 0.015, 0.07);
    let tank = Math.min(h * 0.38, 0.62), stand = h - hood - tank;
    if (stand < 0.3) { stand = Math.min(0.05, h * 0.1); tank = h - hood - stand; }                  // baixo demais para armário: o tanque fica numa base

    if (stand >= 0.3) {                                                                              // armário de base, com portas
      const plinth = Math.min(0.06, stand * 0.1), fr = 0.016, hp = Math.min(0.012, d * 0.04), zd = d / 2 - hp - fr;
      const door = finish(it.color2 || (woody(c) ? shade(c, 1.08) : c), 0.4), pull = mat.metal('#2b2c2f', 0.4);
      g.add(box(w - 0.05, plinth, zd + d / 2 - 0.05, mat.basic(shade(c, 0.35), 0.9), 0, 0, (zd - d / 2) / 2));   // rodapé recuado
      g.add(rbox(w, stand - plinth, zd + d / 2, finish(c), 0, plinth, (zd - d / 2) / 2, 0.008));
      const n = clamp(Math.round(w / 0.45), 1, 5), cell = (w - 0.012) / n, fh = stand - plinth - 0.03;
      g.add(box(w - 0.016, fh + 0.008, 0.006, mat.basic(shade(c, 0.38), 0.9), 0, plinth + 0.011, zd));           // o escuro das frestas
      for (let i = 0; i < n; i++) {
        const x = -(w - 0.012) / 2 + cell * (i + 0.5), len = Math.min(0.16, fh * 0.3);
        g.add(rbox(cell - 0.005, fh, fr, door, x, plinth + 0.015, zd + fr / 2, 0.004));
        g.add(rbox(0.009, len, hp, pull, x + (i % 2 ? -1 : 1) * (cell / 2 - 0.03), plinth + 0.015 + fh * 0.62 - len / 2, zd + fr + hp / 2, 0.003));
      }
    } else g.add(rbox(w, stand, d, trim, 0, 0, 0, 0.006));

    // o tanque: molduras pretas embaixo e em cima, quinas coladas e o vidro
    const m = Math.min(0.015, w * 0.03, d * 0.05), tw = w - 2 * m, td = d - 2 * m;
    const rim = clamp(tank * 0.05, 0.008, 0.03), y0 = stand + rim, y1 = stand + tank - rim, gh = y1 - y0, bar = Math.min(rim * 1.1, td * 0.12);
    const frame = [rbox(tw, rim, td, trim, 0, stand, 0, 0.004)];
    for (const s of [-1, 1]) {
      frame.push(box(tw, rim, bar, trim, 0, y1, s * (td / 2 - bar / 2)), box(bar, rim, td - 2 * bar, trim, s * (tw / 2 - bar / 2), y1, 0));
      for (const sz of [-1, 1]) frame.push(box(0.006, gh, 0.006, trim, s * (tw / 2 - 0.003), y0, sz * (td / 2 - 0.003)));
    }
    g.add(fuse(frame, trim));
    g.add(box(tw - 0.004, gh + 0.004, td - 0.004, mat.glass('#9fd8ec', 0.2), 0, y0 - 0.002, 0));    // vidro (já com o tom da água)

    // lá dentro: areia, água, pedras, plantas, peixes e bolhas
    const gl = Math.min(0.008, tw * 0.02), iw = tw - 0.004 - 2 * gl, id = td - 0.004 - 2 * gl;
    const sand = gh * 0.13, ys = y0 + sand, yw = y1 - gh * 0.06, wh = yw - ys;                       // wh = altura de água livre
    g.add(rbox(iw, sand, id, mat.brick('#cdb98f'), 0, y0, 0, Math.min(0.012, sand * 0.4)));
    g.add(box(iw, 0.004, id, mat.water(), 0, yw, 0));                                                // a superfície…
    g.add(box(iw, yw - y0 - sand * 0.5, 0.004, mat.water('#2f86c0'), 0, y0 + sand * 0.5, -id / 2 + 0.002));   // …e o fundo azul, que dá a profundidade
    const rock = mat.stone('#7b756c'), rr = Math.min(wh * 0.2, id * 0.3, iw * 0.12);
    g.add(ball(rr, rock, -iw * 0.1, ys + rr * 0.2, -id * 0.12, { sx: 1.35, sy: 0.62, sz: 0.9 }));
    g.add(ball(rr * 0.65, rock, iw * 0.2, ys + rr * 0.12, id * 0.1, { sx: 1.2, sy: 0.7 }));
    const greens = ['#3f8f4f', '#5aa85a', '#a8473c'].map((tone) => mat.leaf(tone)), blades = [[], [], []];
    const br = clamp(wh * 0.028, 0.002, 0.014), gapX = Math.min(br * 2.2, iw * 0.025);
    const clump = (x, z, count, tall, tone) => {                                                    // tufo de folhas compridas, cada uma com a sua curva
      for (let i = 0; i < count; i++) {
        const hh = tall * (0.6 + rnd() * 0.4), bx = (i - (count - 1) / 2) * gapX, sway = (rnd() - 0.5) * Math.min(hh * 0.35, iw * 0.1);
        const leaf = grp(tube([[bx, 0, 0], [bx + sway * 0.7, hh * 0.5, 0], [bx + sway * 0.2, hh, 0]], br, greens[tone]));
        leaf.position.set(x, ys - 0.004, z + (rnd() - 0.5) * br * 3);
        leaf.scale.z = 0.4;                                                                          // folha chata, não um canudo
        blades[tone].push(leaf);
      }
    };
    clump(-iw * 0.33, -id * 0.22, 6, wh * 0.88, 0);
    clump(iw * 0.3, -id * 0.18, 5, wh * 0.62, 1);
    clump(iw * 0.03, -id * 0.25, 4, wh * 0.42, 2);
    clump(-iw * 0.16, id * 0.2, 3, wh * 0.24, 1);
    blades.forEach((list, i) => g.add(fuse(list, greens[i])));
    const colors = ['#ff6a00', '#ffc400', '#e3301f', '#1f6fe0', '#f6f6f2'], pick = Math.floor(rnd() * 5);
    const nf = clamp(Math.round(iw / 0.2), 2, 4), fr = clamp(Math.min(wh * 0.075, id * 0.14, iw * 0.05), 0.003, 0.035);
    for (let i = 0; i < nf; i++) {
      const skin = mat.plastic(colors[(pick + i * 2) % 5], 0.3);
      const tail = cone(fr * 0.85, fr * 1.5, skin, 0, 0, 0, 10), fin = cone(fr * 0.4, fr * 0.8, skin, fr * 0.1, fr * 0.55, 0, 8);
      tail.rotation.z = -Math.PI / 2;                                                                // a ponta do cone entra no corpo
      tail.position.set(-fr * 2.05, 0, 0);
      tail.scale.z = fin.scale.z = 0.22;
      const fish = grp(fuse([ball(fr, skin, 0, 0, 0, { sx: 1.7, sy: 0.82, sz: 0.5, seg: 16 }), tail, fin], skin));   // o peixe nada para +X…
      const x = iw * (-0.3 + (0.6 * (i + 0.5 + (rnd() - 0.5) * 0.5)) / nf), y = ys + wh * (0.25 + rnd() * 0.5), z = id * (-0.05 + rnd() * 0.3);
      g.add(at(fish, x, y, z, (i % 2 ? Math.PI : 0) + (rnd() - 0.5) * 0.5));                         // …e um sim, um não, dá meia-volta
    }
    const air = mat.glass('#ffffff', 0.55), bubbles = [];
    for (let i = 0; i < 5; i++) {                                                                    // bolhas subindo num canto, cada vez maiores
      bubbles.push(ball(fr * (0.16 + i * 0.035), air, iw * 0.4 + Math.sin(i * 2.1) * fr * 0.3, ys + wh * (0.12 + i * 0.19), -id * 0.2, { seg: 8 }));
    }
    g.add(fuse(bubbles, air));

    // a tampa cobre a metade de trás (a da frente fica aberta: de cima se vê a água) e leva a luz
    const hd = td * 0.6, zh = -td / 2 + hd / 2;
    g.add(rbox(tw, hood - 0.002, hd, trim, 0, stand + tank, zh, Math.min(0.012, hood * 0.3)));
    g.add(box(tw * 0.26, 0.004, hd * 0.5, mat.plastic('#2c2d31', 0.5), tw * 0.22, h - 0.005, zh));   // portinhola de dar comida
    g.add(tag(box(tw * 0.8, 0.008, hd * 0.36, mat.glow('#e6f5ff', 1.2), 0, y1 - 0.004, zh), 'lamp'));
    return g;
  },

  caixa_som(it) {
    const { w, d, h } = it;
    const c = it.color || '#6f5038';
    const cabinet = woody(c) ? mat.wood(c, 0.4) : mat.paint(c, 0.3), baffle = mat.plastic('#17181b', 0.55);
    const coneMat = mat.plastic(it.color2 || '#d8d3c8', 0.75), g = grp();
    if (w > h * 1.5) {                                                                               // deitada (soundbar, caixa central): os falantes em fila
      const R = Math.min(h * 0.36, w * 0.14), zD = d / 2 - R * 0.18;
      g.add(rbox(w, h, zD - 0.004 + d / 2, cabinet, 0, 0, (zD - 0.004 - d / 2) / 2, Math.min(0.012, h * 0.15)));
      g.add(rbox(w - 0.014, h - 0.014, 0.008, baffle, 0, 0.007, zD - 0.004, 0.0035));
      const n = clamp(Math.floor((w - R) / (R * 2.3)), 2, 7), step = (w - R * 0.8) / n;
      for (let i = 0; i < n; i++) g.add(at(n % 2 && i === (n - 1) / 2 ? tweeter(R * 0.48) : woofer(R, coneMat), (i - (n - 1) / 2) * step, h / 2, zD));
      return g;
    }
    const tower = h > w * 1.8, plinth = tower ? clamp(h * 0.022, 0.01, 0.03) : 0, inset = tower ? Math.min(0.014, w * 0.05) : 0;
    const cw = w - 2 * inset, ch = h - plinth, R = Math.min(cw * 0.34, ch * 0.2), rt = R * 0.42;     // raio do woofer e do tweeter
    const zD = d / 2 - R * 0.18, zB = -d / 2 + inset;                                                // plano do painel da frente (os aros saltam dele) e costas
    if (plinth) g.add(rbox(w, plinth, d, mat.paint('#151517', 0.25), 0, 0, 0, 0.005));               // base da torre
    g.add(rbox(cw, ch, zD - 0.004 - zB, cabinet, 0, plinth, (zD - 0.004 + zB) / 2, 0.012));          // caixa
    g.add(rbox(cw - 0.014, ch - 0.014, 0.008, baffle, 0, plinth + 0.007, zD - 0.004, 0.0035));       // painel frontal preto
    const yT = h - cw * 0.14 - rt, step = R * 2.25, yMin = plinth + ch * 0.04;
    g.add(at(tweeter(rt), 0, yT, zD));
    const n = clamp(Math.floor((yT - rt - R * 0.3 - yMin) / step), 1, 3);                            // quantos woofers cabem abaixo do tweeter
    for (let i = 0; i < n; i++) g.add(at(woofer(R, coneMat), 0, yT - rt - R * 1.3 - i * step, zD));
    const free = yT - rt - R * 2.3 - (n - 1) * step - yMin, pr = R * 0.42;                           // o que sobrou embaixo: lugar do duto do grave
    if (free > pr * 2.8) g.add(at(bassPort(pr), 0, yMin + free * 0.45, zD));
    return g;
  },
};
