/* Casa 3D — móveis da área externa e da garagem: carro, moto, bicicleta, churrasqueira, mesa de jardim, espreguiçadeira,
 * piscina, árvore, canteiro, rede, casinha do cachorro e banco. O contrato dos construtores está no topo de estar.js.
 *
 * Três formas que o kit não tem moram aqui (sempre com os materiais e a sombra do kit):
 *   shell()  perfil extrudado com as arestas arredondadas e sombreado liso — a lataria do carro;
 *   sheet()  superfície livre a partir de uma função — pano da rede, lona do guarda-sol, folha de palmeira;
 *   taper()  afunila para cima uma caixa do kit — cabine do carro, rabeta da moto, selim.
 *
 * O rótulo e os detalhes do item escolhem a variante: carro (SUV, sedã, picape), moto (scooter), mesa (guarda-sol, retangular),
 * piscina (redonda/spa), árvore (palmeira, coqueiro, pinheiro, ipê e outras em flor, pé de fruta), canteiro (horta, cerca viva;
 * mureta de tijolo, madeira, pedra ou concreto).
 */
import { toCreasedNormals } from 'three/addons/utils/BufferGeometryUtils.js';
import { THREE, at, ball, box, cone, cyl, extrude, grp, lathe, mat, mix, rbox, shade, shadow, slab, tag, torus, tube } from '../kit.js';

const HALF = Math.PI / 2, TAU = Math.PI * 2;
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const lerp = (a, b, t) => a + (b - a) * t;

/** Tudo o que o dono escreveu sobre o item, em minúsculas e sem acento: é onde se acham as variantes ("guarda-sol", "palmeira"…). */
function hint(it) {
  return `${it.label || ''} ${it.details || ''} ${it.material || ''}`.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');
}

/** A cor parece madeira (tons de marrom/mel)? Decide entre veio de madeira e pintura lisa quando o dono escolhe a cor. */
function woody(color) {
  const hsl = { h: 0, s: 0, l: 0 };
  new THREE.Color(color).getHSL(hsl);
  return hsl.h > 0.035 && hsl.h < 0.13 && hsl.s > 0.18 && hsl.s < 0.75 && hsl.l > 0.16 && hsl.l < 0.66;
}

// ---------------------------------------------------------------------------------------------- formas locais
/** Pontos de um arco [[x, y], …] do ângulo a0 ao a1 (radianos), para montar perfis. */
function arc(cx, cy, r, a0, a1, n = 8) {
  const pts = [];
  for (let i = 0; i <= n; i++) { const a = lerp(a0, a1, i / n); pts.push([cx + r * Math.cos(a), cy + r * Math.sin(a)]); }
  return pts;
}

/** Cilindro deitado, centrado em (x, y, z), com o eixo em X (padrão) ou em Z. */
function roll(r, len, material, x, y, z, axis = 'x', o = {}) {
  const m = cyl(r, len, material, 0, 0, 0, o);
  if (axis === 'x') m.rotation.z = HALF; else m.rotation.x = HALF;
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
/** Barra redonda (com tampas) entre dois pontos; `o.rTop` afina a ponta de `b`. */
function stick(a, b, r, material, o = {}) {
  return aim(cyl(r, span(a, b), material, 0, 0, 0, { seg: 12, ...o }), a, b);
}
/** Ripa de cantos arredondados entre dois pontos: `wide` na horizontal, `thick` na direção em que ela inclina. */
function plank(a, b, wide, thick, material, r = 0.008) {
  return aim(rbox(wide, span(a, b), thick, material, 0, 0, 0, r), a, b);
}
/** Vareta fina entre dois pontos (tubo reto, sem tampas). */
const rod = (a, b, r, material) => tube([a, b], r, material, { seg: 1 });

/** Afunila uma caixa do kit: o topo encolhe para kx × kz do tamanho da base e desliza `shift` em Z. As normais acompanham. */
function taper(mesh, kx, kz = kx, shift = 0) {
  const geo = mesh.geometry;
  geo.computeBoundingBox();
  const y0 = geo.boundingBox.min.y, hh = geo.boundingBox.max.y - y0 || 1;
  const p = geo.getAttribute('position'), n = geo.getAttribute('normal');
  for (let i = 0; i < p.count; i++) {
    const x = p.getX(i), z = p.getZ(i), f = (p.getY(i) - y0) / hh;
    const sx = lerp(1, kx, f), sz = lerp(1, kz, f);
    p.setX(i, x * sx); p.setZ(i, z * sz + shift * f);
    // normal pela transposta inversa da deformação (as faces inclinam junto)
    const nx = n.getX(i) / sx, nz = n.getZ(i) / sz;
    const ny = n.getY(i) - (x * (kx - 1) / hh) * nx - ((z * (kz - 1) + shift) / hh) * nz;
    const len = Math.hypot(nx, ny, nz) || 1;
    n.setXYZ(i, nx / len, ny / len, nz / len);
  }
  p.needsUpdate = true; n.needsUpdate = true;
  geo.computeBoundingBox(); geo.computeBoundingSphere();
  return mesh;
}

/** Perfil 2D [[x, y], …] extrudado em Z (centrado em `o.offset`) com as arestas arredondadas: `o.round` = quanto o contorno
 *  recua nas faces, `o.soft` = em quanta espessura isso acontece. `o.warp(x, y, z)` → [x, y, z] esculpe a peça depois de
 *  extrudada (com `o.steps` fatias na espessura). O sombreado sai liso, com vinco só nos cantos de verdade. */
function shell(points, depth, material, o = {}) {
  const round = o.round ?? 0.01, soft = clamp(o.soft ?? round, 1e-3, depth / 2 - 1e-3), flat = depth - 2 * soft;
  const shape = new THREE.Shape(points.map((p) => new THREE.Vector2(p[0], p[1])));
  let geo = new THREE.ExtrudeGeometry(shape, { depth: flat, steps: o.steps ?? 1, bevelEnabled: true, bevelThickness: soft, bevelSize: round, bevelOffset: -round, bevelSegments: 4 });
  geo.translate(0, 0, (o.offset ?? 0) - flat / 2);
  geo.scale(20, 20, 20);                       // toCreasedNormals junta vértices numa grade de 1 cm: ampliado, a grade vira 0,5 mm
  geo = toCreasedNormals(geo, 0.62);
  geo.scale(0.05, 0.05, 0.05);
  if (o.warp) {                                // esculpe: move cada ponto e leva a normal junto (transposta inversa do jacobiano, numérico)
    const p = geo.getAttribute('position'), n = geo.getAttribute('normal'), e = 1e-4;
    for (let i = 0; i < p.count; i++) {
      const x = p.getX(i), y = p.getY(i), z = p.getZ(i), q = o.warp(x, y, z);
      const a = o.warp(x + e, y, z), b = o.warp(x, y + e, z), c = o.warp(x, y, z + e);
      for (let k = 0; k < 3; k++) { a[k] -= q[k]; b[k] -= q[k]; c[k] -= q[k]; }
      const nx = n.getX(i), ny = n.getY(i), nz = n.getZ(i);
      const vx = (b[1] * c[2] - b[2] * c[1]) * nx + (c[1] * a[2] - c[2] * a[1]) * ny + (a[1] * b[2] - a[2] * b[1]) * nz;
      const vy = (b[2] * c[0] - b[0] * c[2]) * nx + (c[2] * a[0] - c[0] * a[2]) * ny + (a[2] * b[0] - a[0] * b[2]) * nz;
      const vz = (b[0] * c[1] - b[1] * c[0]) * nx + (c[0] * a[1] - c[1] * a[0]) * ny + (a[0] * b[1] - a[1] * b[0]) * nz;
      const len = Math.hypot(vx, vy, vz) || 1;
      p.setXYZ(i, q[0], q[1], q[2]); n.setXYZ(i, vx / len, vy / len, vz / len);
    }
  }
  return shadow(new THREE.Mesh(geo, material));
}
/** Divide os lados compridos de um perfil (para a escultura de `shell` ter onde dobrar). */
function densify(points, step) {
  const out = [];
  points.forEach((p, i) => {
    const q = points[(i + 1) % points.length], n = Math.max(1, Math.round(Math.hypot(q[0] - p[0], q[1] - p[1]) / step));
    for (let k = 0; k < n; k++) out.push([lerp(p[0], q[0], k / n), lerp(p[1], q[1], k / n)]);
  });
  return out;
}
const smooth = (a, b, v) => { const t = clamp((v - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };

/** Abaixo de um tamanho mínimo as medidas fixas (juntas, folgas, parafusos) deixam de caber: monta maior e reduz o conjunto.
 *  O grupo de fora fica sem escala, livre para o visualizador mexer. */
function atLeast(it, minW, minD, minH, build) {
  const k = Math.max(1, minW / it.w, minD / it.d, minH / it.h);
  if (k === 1) return build(it);
  const inner = build({ ...it, w: it.w * k, d: it.d * k, h: it.h * k });
  inner.scale.setScalar(1 / k);
  return grp(inner);
}

/** Superfície livre: grade nu × nv com os pontos de fn(u, v) → [x, y, z], u e v de 0 a 1. Com `thick` > 0 ganha o avesso
 *  (os tecidos do kit só têm frente); a frente é o lado de cima quando u cresce em +X e v em +Z. */
function sheet(nu, nv, fn, material, thick = 0) {
  const pos = [], uv = [], idx = [], row = nu + 1;
  for (let j = 0; j <= nv; j++) for (let i = 0; i <= nu; i++) { pos.push(...fn(i / nu, j / nv)); uv.push(i / nu, j / nv); }
  for (let j = 0; j < nv; j++) for (let i = 0; i < nu; i++) {
    const a = j * row + i, b = a + 1, c = a + row;
    idx.push(a, c, b, b, c, c + 1);
  }
  let geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  geo.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
  geo.setIndex(idx);
  geo.computeVertexNormals();
  if (thick > 0) {                              // avesso: os mesmos pontos recuados pela normal, com os triângulos invertidos
    const nor = geo.getAttribute('normal').array, count = pos.length / 3;
    const pos2 = pos.slice(), nor2 = Array.from(nor), uv2 = uv.concat(uv), idx2 = idx.slice();
    for (let i = 0; i < pos.length; i++) { pos2.push(pos[i] - nor[i] * thick); nor2.push(-nor[i]); }
    for (let i = 0; i < idx.length; i += 3) idx2.push(idx[i] + count, idx[i + 2] + count, idx[i + 1] + count);
    geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.Float32BufferAttribute(pos2, 3));
    geo.setAttribute('normal', new THREE.Float32BufferAttribute(nor2, 3));
    geo.setAttribute('uv', new THREE.Float32BufferAttribute(uv2, 2));
    geo.setIndex(idx2);
  }
  return shadow(new THREE.Mesh(geo, material));
}

// ---------------------------------------------------------------------------------------------- carro
/** Roda de carro com o eixo em X e a calota virada para +X: pneu de ombros redondos, aro escuro, estrela de cinco raios. */
function carWheel(R, tw) {
  const rim = R * 0.64, s = Math.min(tw * 0.3, R * 0.2);
  const tire = lathe([[rim, -tw / 2], ...arc(R - s, -tw / 2 + s, s, -HALF, 0, 4), ...arc(R - s, tw / 2 - s, s, 0, HALF, 4), [rim, tw / 2]], mat.rubber(), 0, 0, 0, 28);
  tire.rotation.z = HALF;
  const star = [];
  for (let k = 0; k < 5; k++) {
    const a = HALF + k * TAU / 5;
    star.push([Math.cos(a - 0.2) * rim * 0.96, Math.sin(a - 0.2) * rim * 0.96], [Math.cos(a + 0.2) * rim * 0.96, Math.sin(a + 0.2) * rim * 0.96],
      [Math.cos(a + TAU / 10) * rim * 0.3, Math.sin(a + TAU / 10) * rim * 0.3]);
  }
  const face = tw / 2 - Math.min(0.02, tw * 0.12), silver = mat.metal('#c9cdd2', 0.3);
  const spokes = extrude(star, 0.014, silver, face, 0, 0);
  spokes.rotation.y = HALF;
  const lip = torus(rim, Math.min(0.014, R * 0.05), silver, face, 0, 0, { upright: true, seg: 28 });
  lip.rotation.y = HALF;
  return grp(tire, roll(rim * 1.02, tw * 0.8, mat.metal('#2b2d31', 0.5), 0, 0, 0), spokes, lip,
    roll(rim * 0.2, 0.02, mat.metal('#8d9197', 0.3), face + 0.004, 0, 0));
}

function car(it) {
  const { w, d, h } = it, txt = hint(it);
  const style = /caminhonete|picape|pick-?up/.test(txt) ? 'pickup' : /\bsuv\b|jipe|jeep|4x4|utilitario/.test(txt) ? 'suv' : /\bsedan?\b/.test(txt) ? 'sedan' : 'hatch';
  const tall = style === 'suv' || style === 'pickup';
  // onde a cabine começa e acaba, em fração do comprimento a partir do nariz: base do para-brisa, teto (início e fim), base do vidro traseiro
  const [cowl, roof0, roof1, tail] = { hatch: [0.27, 0.43, 0.84, 0.955], sedan: [0.27, 0.43, 0.7, 0.82], suv: [0.26, 0.4, 0.9, 0.965], pickup: [0.25, 0.38, 0.58, 0.61] }[style];
  const color = it.color || '#9ea7b0';
  const paint = mat.basic(color, 0.3, 0.3), trim = mat.plastic('#1b1c1f', 0.6), dark = mat.basic('#15161a', 0.85);
  const glass = mat.glass('#16222a', 0.74), chrome = mat.chrome();

  const bw = w - 0.03, halfW = bw / 2, halfL = d / 2 - 0.014;                      // lataria: o resto é de retrovisor, maçaneta, placa
  const top = style === 'pickup' ? h : h * 0.973;                                  // teto (a antena completa a altura)
  const R = Math.min((tall ? 0.225 : 0.205) * h, 0.08 * d), ra = R * 1.1;          // roda e caixa de roda
  const tw = clamp(0.115 * w, 0.05, 0.32);
  const gc = Math.min((tall ? 0.135 : 0.105) * h, 0.62 * R);                       // vão livre
  const zf = d / 2 - 0.195 * d, zr = -d / 2 + 0.2 * d;                              // eixos
  const belt = (tall ? 0.635 : 0.615) * h;                                         // linha de cintura (base dos vidros)
  const round = Math.min(0.02 * h, 0.03 * w), soft = Math.min(0.05 * w, 0.1);
  const zc = d / 2 - cowl * d, zt = d / 2 - tail * d;

  // perfil lateral (comprimento, altura): caixas de roda por baixo, nariz, capô, cintura e traseira
  const c = Math.min(0.05 * h, 0.3 * (halfL - zf - ra)), rt = (style === 'hatch' ? 0.1 : 0.07) * h;
  const base = (tall ? 0.42 : 0.35) * h, lip = (tall ? 0.585 : 0.55) * h, pw = tall ? 3.3 : 2.7;   // fim do nariz vertical; ponta do capô; quão quadrada é a frente
  const hood = [];
  for (let i = 0; i <= 14; i++) {                                                  // superelipse: capô quase reto que rola para o nariz
    const a = HALF * (1 - i / 14), k = Math.sin(a) ** (2 / pw), f = Math.cos(a) ** (2 / pw);
    hood.push([zc + (halfL - zc) * k, base + (lerp(belt, lip, k) - base) * f]);
  }
  const phi = Math.asin(clamp((gc - R) / ra, -1, 1));
  const outline = [...arc(zr, R, ra, Math.PI - phi, phi, 16), ...arc(zf, R, ra, Math.PI - phi, phi, 16), ...arc(halfL - c, gc + c, c, -HALF, 0, 4), ...hood,
    ...arc(-halfL + rt, belt - rt, rt, HALF, Math.PI, 5), ...arc(-halfL + c, gc + c, c, Math.PI, 1.5 * Math.PI, 4)];
  const front = (y) => {                                                           // onde está a frente da lataria numa altura
    if (y <= base) return halfL;
    for (let i = 1; i < hood.length; i++) if (hood[i][1] >= y) return lerp(hood[i - 1][0], hood[i][0], (y - hood[i - 1][1]) / (hood[i][1] - hood[i - 1][1] || 1));
    return zc;
  };
  const rear = (y) => (y <= belt - rt ? -halfL : -halfL + rt - Math.sqrt(Math.max(0, rt * rt - (y - belt + rt) ** 2)));

  // escultura: (comprimento, altura, lateral) → afina nas pontas, fecha para cima, arqueia nariz e traseira, abaula capô e tampa
  const bowF = 0.036 * d, bowR = 0.022 * d, crown = 0.022 * h, x0 = zf + ra, x1 = zr - ra;
  const warp = (x, y, u) => {
    const q = (u / halfW) ** 2;
    const pinch = 1 - 0.1 * (Math.abs(x) / halfL) ** 3.4, lean = 1 - 0.05 * smooth(0.48 * h, belt, y);
    const bow = x > x0 ? -bowF * ((x - x0) / (halfL - x0)) ** 2 : x < x1 ? bowR * ((x1 - x) / (halfL + x1)) ** 2 : 0;
    return [x + bow * q, y + crown * (1 - q) * smooth(0.4 * h, 0.6 * h, y), u * pinch * lean];
  };
  /** Ponto da lataria no mundo: comprimento, altura e posição lateral (−1..1 da meia largura). */
  const P = (x, y, s) => { const q = warp(x, y, s * halfW); return [q[2], q[1], q[0]]; };
  /** Peça colada na lataria: o mesmo perfil lateral, só numa faixa da largura (em fração da meia largura), com a mesma escultura. */
  const skin = (pts, s0, s1, material, r = 0.006) => {
    const m = shell(pts, (s1 - s0) * halfW, material, { round: r, soft: r * 2.5, steps: 4, offset: -(s0 + s1) / 2 * halfW, warp });
    m.rotation.y = -HALF;
    return m;
  };
  /** Perfil de uma faixa encostada na frente (edge = front) ou na traseira (rear), entre duas alturas. */
  const band = (edge, ya, yb, out, into = 0.02) => {
    const dir = edge === front ? 1 : -1, a = [], b = [];
    for (let i = 0; i <= 6; i++) { const y = lerp(ya, yb, i / 6), x = edge(y); a.push([x + dir * out, y]); b.unshift([x - dir * into, y]); }
    return [...a, ...b];
  };

  const g = grp();
  const body = shell(densify(outline, 0.045 * d), bw, paint, { round, soft, steps: 8, warp });
  body.rotation.y = -HALF;
  g.add(body);
  const wheelX = P(zf, R, 1)[0] - 0.014 - tw / 2;
  g.add(box(2 * (wheelX - tw / 2 - 0.04), R + ra + 0.02 - gc * 1.05, zf - zr + 2 * ra + 0.04, dark, 0, gc * 1.05, (zf + zr) / 2));   // fundo escuro das caixas de roda
  for (const sx of [-1, 1]) for (const z of [zf, zr]) g.add(at(carWheel(R, tw), sx * wheelX, R, z, sx < 0 ? Math.PI : 0));

  // cabine: caixa de vidro que afunila (para-brisa e vidro traseiro deitados, laterais inclinadas), teto e colunas na cor
  const rg = clamp(0.026 * w, 0.012, 0.06), gw = bw * 0.84, gl = zc - zt;
  const y0 = belt - rg - 0.012, gh = top - 0.004 - y0;
  const kx = 0.83, kz = ((roof1 - roof0) * d) / gl, gz = (zc + zt) / 2, shift = d / 2 - (roof0 + roof1) / 2 * d - gz;
  g.add(taper(rbox(gw, gh, gl, glass, 0, y0, gz, rg), kx, kz, shift));
  /** Ponto da cabine: sx/sz = −1..1 na base (largura/comprimento), f = 0 na base, 1 no teto. */
  const cab = (sx, sz, f, inset = 0) => [sx * (gw / 2 - inset) * lerp(1, kx, f), y0 + gh * f, gz + sz * (gl / 2 - inset) * lerp(1, kz, f) + shift * f];
  const tw2 = gw * kx, tl2 = gl * kz, roofZ = gz + shift, f0 = (rg + 0.012) / gh, f1 = 0.86;
  // teto: a mesma caixa da cabine, só a fatia de cima, 4 mm maior e na cor — continua as colunas sem degrau
  const wa = gw * lerp(1, kx, f1) + 0.008, la = gl * lerp(1, kz, f1) + 0.008;
  g.add(taper(rbox(wa, top - (y0 + gh * f1), la, paint, 0, y0 + gh * f1, gz + shift * f1, rg * 1.05), (tw2 + 0.008) / wa, (tl2 + 0.008) / la, shift * (1 - f1)));
  for (const sx of [-1, 1]) {
    for (const sz of [-1, 1]) g.add(rod(cab(sx, sz, f0, rg), cab(sx, sz, f1 + 0.04, rg), rg + 0.004, paint));       // colunas dianteiras e traseiras
    if (style !== 'pickup') g.add(rod(cab(sx * 0.985, 0.02, f0), cab(sx * 0.985, 0.02, f1 + 0.02), rg * 0.62, trim));   // coluna central
  }
  // interior, visto através do vidro: piso escuro, painel, bancos com encosto de cabeça e volante (à esquerda de quem dirige)
  const seat = mat.leather('#3d3834'), fy = belt + crown + 0.012, sc = h / 1.5;       // sc = escala dos detalhes
  g.add(box(gw - 2 * rg - 0.02, fy - y0, gl * 0.9, dark, 0, y0 + 0.001, gz));
  g.add(rbox(gw * 0.86, (h - belt) * 0.1, gl * 0.09, trim, 0, fy - 0.01, zc - gl * 0.1, 0.02));
  const sw = gw * 0.27, sh = (top - belt) * 0.52;
  (style === 'pickup' ? [0.02] : [0.1, -0.32]).forEach((row, i) => {
    const z = gz + row * gl;
    for (const sx of i === 0 ? [-1, 1] : [0]) g.add(rbox(i === 0 ? sw : gw * 0.72, sh, 0.11 * sc, seat, sx * gw * 0.22, fy - 0.02, z, 0.03));
    for (const sx of [-1, 1]) g.add(rbox(sw * 0.55, sh * 0.34, 0.07 * sc, seat, sx * gw * 0.22, fy + sh - 0.03, z, 0.02));
  });
  const sr = Math.min(0.17, (top - belt) * 0.3);
  const steer = torus(sr, sr * 0.11, trim, gw * 0.22, fy + sr * 0.85, zc - gl * 0.2, { upright: true, seg: 20 });
  steer.rotation.x = -0.45;
  g.add(steer);

  // frente e traseira: faróis e lanternas nos cantos, grade, entrada de ar, emblema, placas
  for (const s of [-1, 1]) {
    g.add(skin(band(front, 0.385 * h, 0.47 * h, 0.008), Math.min(s * 0.46, s * 0.9), Math.max(s * 0.46, s * 0.9), mat.glow('#f3f6fa', 0.4)));
    g.add(skin(band(rear, 0.4 * h, 0.535 * h, 0.008), Math.min(s * 0.5, s * 0.9), Math.max(s * 0.5, s * 0.9), mat.glow('#c2261d', 0.3)));
  }
  g.add(skin(band(front, 0.33 * h, 0.435 * h, 0.006), -0.42, 0.42, mat.plastic('#101114', 0.3)));                // grade
  g.add(skin(band(front, gc + 0.03, 0.25 * h, 0.006), -0.6, 0.6, trim));                                        // entrada de ar
  g.add(skin(band(rear, gc + 0.03, 0.2 * h, 0.006), -0.64, 0.64, trim));                                        // para-choque traseiro
  const [, ey, ez] = P(front(0.385 * h), 0.385 * h, 0);
  g.add(roll(0.028 * sc, 0.016, chrome, 0, ey, ez + 0.008, 'z'));                                                 // emblema
  const plateS = Math.min(0.2 / halfW, 0.3), plateH = plateS * halfW * 0.66;
  for (const [edge, py] of [[front, 0.19 * h], [rear, 0.33 * h]]) {
    g.add(skin(band(edge, py, py + plateH, 0.011, 0.01), -plateS, plateS, mat.plastic('#f1f1ee', 0.5), 0.003));
    g.add(skin(band(edge, py + plateH * 0.76, py + plateH, 0.013, 0.01), -plateS, plateS, mat.plastic('#1f4fa0', 0.5), 0.003));
  }

  // laterais: frisos das portas, maçanetas e retrovisores
  const sill = gc + round + 0.03, hy = belt - 0.09 * h;
  const seams = style === 'pickup' ? [zf - ra - 0.035 * d, zt + 0.02] : [zf - ra - 0.035 * d, cab(1, 0.02, 0)[2], zr + ra + 0.03 * d];
  for (const sx of [-1, 1]) {
    for (const z of seams) g.add(tube([0, 0.3, 0.6, 0.85, 1].map((f) => P(z, lerp(sill, belt - round - 0.01, f), sx)), 0.0035, dark, { seg: 8 }));
    for (const z of seams.slice(1)) {
      const [px, py, pz] = P(z + 0.1 * (d / 4.3), hy, sx);
      g.add(rbox(0.02, 0.022 * sc, 0.11 * (d / 4.3), mat.basic(shade(color, 0.8), 0.3, 0.3), px, py, pz, 0.007));
    }
    const [mx, my, mz] = cab(sx, 0.84, f0), inner = Math.abs(mx) - 0.02, mw = w / 2 - inner;
    g.add(rbox(mw, 0.07 * h, 0.035 * (d / 4.3) + 0.03, paint, sx * (inner + mw / 2), my, mz, 0.022));              // retrovisor
  }
  // em cima: antena barbatana; SUV ganha barras de teto; picape, capota marítima e santo-antônio
  if (style !== 'pickup') g.add(taper(rbox(0.035, h - top + 0.004, 0.13 * (d / 4.3), trim, 0, top - 0.004, roofZ - tl2 * 0.36, 0.012), 0.5, 0.35, -0.03 * (d / 4.3)));
  if (style === 'suv') for (const sx of [-1, 1]) {
    const x = sx * tw2 * 0.43, y = top + 0.006 * sc;
    g.add(stick([x, y, roofZ - tl2 * 0.4], [x, y, roofZ + tl2 * 0.36], 0.009 * sc, mat.metal('#3a3c40', 0.4)));
  }
  if (style === 'pickup') {
    const xa = -halfL + rt * 1.2, xb = zt - 0.05 * d;
    g.add(skin([[xa, belt - 0.012], [xb, belt - 0.012], [xb, belt + 0.012], [xa, belt + 0.012]], -0.8, 0.8, mat.rubber('#1a1b1d'), 0.005));   // capota marítima
    const bar = [zt - 0.03 * d, zt - 0.02 * d], by = belt + (h - belt) * 0.62;
    g.add(tube([P(bar[0], belt, -0.82), [-gw * 0.47, by, bar[1]], [gw * 0.47, by, bar[1]], P(bar[0], belt, 0.82)], 0.022, chrome, { tension: 0.1 }));
  }
  return g;
}

// ---------------------------------------------------------------------------------------------- moto e bicicleta
/** Elipsoide de raios rx, ry, rz centrado em (x, y, z). */
const blob = (rx, ry, rz, material, x, y, z, seg = 20) => ball(1, material, x, y, z, { sx: rx, sy: ry, sz: rz, seg });

/** Anel em pé com o eixo em X (pneu, aro): raio R até o meio do tubo de raio r. */
function hoop(R, r, material, y, z, x = 0) {
  const m = torus(R, r, material, x, y, z, { upright: true, seg: 36 });
  m.rotation.y = HALF;
  return m;
}
/** Para-lama: faixa em arco (ângulos medidos a partir da frente, subindo) em volta de uma roda de eixo em X. */
function fender(r0, r1, a0, a1, width, material, y, z) {
  const m = extrude([...arc(0, 0, r1, a0, a1, 10), ...arc(0, 0, r0, a1, a0, 10)], width, material, 0, y, z);
  m.rotation.y = -HALF;
  return m;
}

/** Scooter: rodas pequenas, escudo na frente das pernas, assoalho, corpo fechado debaixo do banco. */
function scooter(it) {
  const { w, d, h } = it;
  const color = it.color || '#2f7f86';
  const paint = mat.basic(color, 0.28, 0.3), black = mat.rubber(), chrome = mat.chrome(), darkM = mat.metal('#232528', 0.5);
  const s = clamp(Math.min(d / 2, h / 1.1), 0.4, 2), u = Math.min(s, w / 0.8);     // escala dos detalhes; a mesma, no sentido da largura
  const R = Math.min(0.2 * h, 0.115 * d), tr = R * 0.26;
  const zf = d / 2 - R, zr = -d / 2 + R + 0.02 * d, rake = 0.42, headY = 0.86 * h, headZ = zf - (headY - R) * rake;
  const g = grp();
  for (const z of [zf, zr]) {
    g.add(hoop(R - tr, tr, black, R, z));
    g.add(roll(R - 1.7 * tr, 0.03 * u, mat.metal('#b9bcc0', 0.35), 0, R, z));
    g.add(roll(0.04 * s, 0.1 * u, darkM, 0, R, z));
  }
  g.add(stick([0, R, zf], [0, headY, headZ], 0.026 * u, darkM));                                          // coluna de direção
  g.add(fender(R + 0.012 * s, R + 0.03 * s, 0.6, 2.5, 2 * tr + 0.03 * u, paint, R, zf));
  // escudo e assoalho, corpo traseiro que afina, banco comprido
  const floorY = 0.17 * h, shieldZ = Math.min(headZ - 0.02 * d, zf - R - 0.035 * d), floor0 = -0.1 * d;
  g.add(plank([0, floorY, shieldZ], [0, 0.8 * h, shieldZ + 0.01 * d], 0.5 * w, 0.03 * d, paint, 0.012 * d));
  g.add(rbox(0.44 * w, 0.045 * h, shieldZ + 0.015 * d - floor0, paint, 0, floorY, (shieldZ + 0.015 * d + floor0) / 2, 0.018 * h));
  g.add(rbox(0.36 * w, 0.008 * h, (shieldZ - floor0) * 0.8, black, 0, floorY + 0.045 * h, (shieldZ + floor0) / 2, 0.003));
  g.add(taper(rbox(0.45 * w, 0.37 * h, 0.46 * d, paint, 0, floorY + 0.02 * h, -0.26 * d, 0.11 * s), 0.72, 0.8, -0.03 * d));
  g.add(rbox(0.3 * w, 0.075 * h, 0.36 * d, mat.leather('#1c1b1a'), 0, floorY + 0.375 * h, -0.285 * d, 0.03 * s));
  g.add(rbox(0.16 * w, 0.05 * h, 0.03 * d, mat.glow('#c2261d', 0.3), 0, 0.4 * h, -0.468 * d, 0.008));
  g.add(box(0.17 * u, 0.12 * s, 0.006, mat.plastic('#f1f1ee', 0.5), 0, 0.27 * h, -0.487 * d));
  // guidão carenado com farol, manoplas e retrovisores
  const barY = 0.9 * h;
  g.add(blob(0.2 * w, 0.055 * h, 0.05 * d, paint, 0, barY, headZ + 0.005 * d));
  g.add(roll(0.06 * u, 0.02 * s, mat.glow('#f6f3e6', 0.4), 0, barY - 0.005 * h, headZ + 0.05 * d, 'z'));
  g.add(rod([-w / 2 + 0.01, barY, headZ - 0.01 * d], [w / 2 - 0.01, barY, headZ - 0.01 * d], 0.012 * s, chrome));
  for (const sx of [-1, 1]) {
    g.add(roll(0.019 * s, 0.11 * u, black, sx * (w / 2 - 0.06 * u), barY, headZ - 0.01 * d));
    const top = [sx * 0.37 * w, h - 0.04 * s, headZ];
    g.add(rod([sx * 0.26 * w, barY, headZ - 0.005 * d], top, 0.005 * s, darkM));
    g.add(blob(0.05 * u, 0.036 * s, 0.014 * s, darkM, top[0], h - 0.037 * s, top[2], 14));
  }
  for (const sx of [-1, 1]) g.add(rod([sx * 0.08 * u, floorY, -0.06 * d], [sx * 0.16 * u, 0.008 * u, -0.1 * d], 0.008 * u, darkM));   // cavalete
  return g;
}

function motorbike(it) {
  if (/scooter|lambreta|vespa|motoneta|\bbiz\b|cinquentinha/.test(hint(it))) return scooter(it);
  const { w, d, h } = it;
  const color = it.color || '#a8281f';
  const paint = mat.basic(color, 0.28, 0.3), black = mat.rubber(), engine = mat.metal('#55585d', 0.45), chrome = mat.chrome();
  const darkM = mat.metal('#232528', 0.5), saddle = mat.leather('#1c1b1a');
  const s = clamp(Math.min(d / 2, h / 1.1), 0.4, 2), u = Math.min(s, w / 0.8);     // escala dos detalhes; a mesma, no sentido da largura
  const R = Math.min(0.28 * h, 0.155 * d), trF = R * 0.17, trR = R * 0.21;         // rodas; o pneu de trás é mais gordo
  const zf = d / 2 - R, zr = -d / 2 + R + 0.015 * d;
  const rake = 0.5, headY = 0.8 * h, headZ = zf - (headY - R) * rake;              // coluna de direção (o garfo deita para trás)
  const g = grp();

  for (const [z, tr] of [[zf, trF], [zr, trR]]) {
    g.add(hoop(R - tr, tr, black, R, z));                                          // pneu
    g.add(roll(R - 1.8 * tr, 0.022 * s, mat.metal('#2d2f33', 0.4), 0, R, z));      // roda de liga (disco)
    g.add(hoop(R - 2 * tr, 0.012 * s, chrome, R, z));                              // aro
    g.add(roll(0.05 * s, 0.11 * u, engine, 0, R, z));                              // cubo
  }
  g.add(roll(R * 0.45, 0.006, chrome, 0.045 * u, R, zf));                          // disco de freio
  // garfo, mesa, guidão com manoplas e retrovisores
  const fx = 0.085 * u;
  for (const sx of [-1, 1]) g.add(stick([sx * fx, R, zf], [sx * fx, headY + 0.03 * h, headZ - 0.03 * h * rake], 0.02 * s, chrome));
  g.add(rbox(2 * fx + 0.06 * u, 0.03 * s, 0.07 * s, darkM, 0, headY, headZ, 0.01));
  const barY = 0.9 * h, barZ = headZ - 0.03 * s, grip = w / 2 - 0.06 * u;
  g.add(tube([[-w / 2 + 0.01, barY, barZ - 0.07 * s], [-0.3 * w, barY + 0.012 * h, barZ - 0.03 * s], [-0.08 * w, headY + 0.045 * h, barZ],
    [0.08 * w, headY + 0.045 * h, barZ], [0.3 * w, barY + 0.012 * h, barZ - 0.03 * s], [w / 2 - 0.01, barY, barZ - 0.07 * s]], 0.012 * s, chrome));
  for (const sx of [-1, 1]) {
    g.add(roll(0.019 * s, 0.11 * u, black, sx * grip, barY + 0.002 * h, barZ - 0.062 * s));
    const top = [sx * 0.37 * w, h - 0.04 * s, barZ - 0.01 * s];
    g.add(rod([sx * 0.3 * w, barY + 0.012 * h, barZ - 0.03 * s], top, 0.005 * s, darkM));
    g.add(blob(0.05 * u, 0.036 * s, 0.014 * s, darkM, top[0], h - 0.037 * s, top[2], 14));
  }
  // farol redondo e painel
  const lampZ = headZ + 0.15 * s, lampY = 0.73 * h;
  g.add(blob(0.085 * u, 0.085 * s, 0.075 * s, chrome, 0, lampY, lampZ));
  g.add(roll(0.068 * u, 0.03 * s, mat.glow('#f6f3e6', 0.4), 0, lampY, lampZ + 0.062 * s, 'z'));
  g.add(rbox(0.13 * u, 0.05 * s, 0.07 * s, darkM, 0, headY + 0.035 * h, headZ + 0.05 * s, 0.015));
  g.add(fender(R + 0.012 * s, R + 0.028 * s, 0.8, 2.35, 2 * trF + 0.016 * s, paint, R, zf));               // para-lama dianteiro
  g.add(fender(R + 0.012 * s, R + 0.03 * s, 1.0, 2.75, 2 * trR + 0.03 * s, darkM, R, zr));               // para-lama traseiro

  // quadro, motor com tampa redonda, cilindro e escapamento (do lado direito de quem pilota)
  g.add(tube([[0, headY - 0.02 * h, headZ - 0.01 * d], [0, 0.46 * h, 0.115 * d], [0, 0.19 * h, 0.08 * d], [0, 0.17 * h, -0.1 * d]], 0.018 * s, darkM));
  g.add(rbox(0.3 * w, 0.27 * h, 0.19 * d, engine, 0, 0.2 * h, -0.012 * d, 0.03 * s));
  g.add(roll(0.085 * s, 0.3 * w + 0.03 * u, mat.metal('#9a9da2', 0.3), 0, 0.31 * h, -0.03 * d));
  g.add(stick([0, 0.42 * h, 0.045 * d], [0, 0.6 * h, 0.08 * d], 0.075 * u, mat.metal('#6b6e73', 0.4), { seg: 16 }));
  g.add(tube([[-0.05 * u, 0.45 * h, 0.1 * d], [-0.1 * u, 0.29 * h, 0.112 * d], [-0.14 * u, 0.17 * h, 0.03 * d], [-0.16 * u, 0.17 * h, -0.12 * d]], 0.02 * u, chrome));
  g.add(stick([-0.165 * u, 0.175 * h, -0.1 * d], [-0.18 * u, 0.3 * h, -0.37 * d], 0.042 * u, chrome, { rTop: 0.05 * u, seg: 16 }));
  g.add(roll(0.012 * s, 0.4 * w, darkM, 0, 0.25 * h, -0.085 * d));                                        // pedaleiras
  // tanque na cor, banco em dois níveis, rabeta com lanterna e placa
  const tank = blob(0.19 * w, 0.105 * h, 0.13 * d, paint, 0, 0.69 * h, 0.07 * d);
  tank.rotation.x = -0.1;
  g.add(tank);
  g.add(rbox(0.28 * w, 0.07 * h, 0.3 * d, saddle, 0, 0.655 * h, -0.19 * d, 0.03 * s));
  g.add(rbox(0.25 * w, 0.06 * h, 0.15 * d, saddle, 0, 0.69 * h, -0.285 * d, 0.028 * s));
  g.add(taper(rbox(0.24 * w, 0.085 * h, 0.2 * d, paint, 0, 0.6 * h, -0.335 * d, 0.03 * s), 0.8, 0.9, -0.02 * d));
  g.add(rbox(0.11 * w, 0.035 * h, 0.02 * d, mat.glow('#c2261d', 0.3), 0, 0.635 * h, -0.435 * d, 0.008));
  g.add(box(0.17 * u, 0.12 * s, 0.006, mat.plastic('#f1f1ee', 0.5), 0, 0.5 * h, -0.44 * d));
  for (const sx of [-1, 1]) {
    g.add(rod([sx * 0.07 * u, 0.3 * h, -0.1 * d], [sx * 0.1 * u, R, zr], 0.016 * u, darkM));              // balança
    g.add(rod([sx * 0.1 * u, R, zr], [sx * 0.095 * u, 0.62 * h, -0.23 * d], 0.014 * u, chrome));          // amortecedor
  }
  g.add(rod([0.07 * u, 0.2 * h, -0.04 * d], [0.2 * u, 0.008 * u, -0.1 * d], 0.008 * u, darkM));               // descanso lateral
  return g;
}

function bicycle(it) {
  const { w, d, h } = it;
  const color = it.color || '#2f6f8f';
  const paint = mat.basic(color, 0.35, 0.25), steel = mat.metal('#c5c9ce', 0.3), black = mat.rubber(), darkM = mat.metal('#2b2d31', 0.45);
  const s = clamp(Math.min(d / 1.7, h), 0.4, 2), u = Math.min(s, w / 0.6);          // escala dos detalhes; a mesma, no sentido da largura
  const R = Math.min(0.34 * h, 0.2 * d), tr = clamp(R * 0.06, 0.008, 0.03);         // roda com pneu; grossura do pneu
  const zf = d / 2 - R, zr = -d / 2 + R, wb = zf - zr;
  const g = grp();
  for (const z of [zf, zr]) {
    g.add(hoop(R - tr, tr, black, R, z));
    g.add(hoop(R - 2 * tr - 0.003, tr * 0.5, steel, R, z));
    for (let k = 0; k < 4; k++) {                                                   // quatro varetas de lado a lado = oito raios
      const spoke = cyl(0.0028 * s, 2 * (R - 2 * tr), steel, 0, 0, 0, { seg: 5 });
      spoke.position.set(0, R, z); spoke.rotation.x = k * Math.PI / 4 + 0.2;
      g.add(spoke);
    }
    g.add(roll(0.02 * s, 0.13 * u, darkM, 0, R, z));
  }
  // quadro em losango: os tubos saem do movimento central, do canote e da caixa de direção
  const bb = [0, 0.82 * R, zr + 0.42 * wb];
  const lean = clamp((bb[2] + d / 2 - 0.17 * s) / (0.9 * h - bb[1]), 0, 0.31), steerLean = Math.min(0.36, 0.5 * wb / (0.83 * h - R));   // quanto o canote e a direção deitam
  const seatY = 0.74 * h, seat = [0, seatY, bb[2] - (seatY - bb[1]) * lean];
  const head0 = [0, 0.62 * h, zf - (0.62 * h - R) * steerLean], head1 = [0, 0.83 * h, zf - (0.83 * h - R) * steerLean];
  const main = 0.017 * s, thin = 0.009 * s, rearX = 0.055 * u;
  g.add(rod(seat, [0, head1[1] - 0.035 * h, head1[2] + 0.035 * h * steerLean], main, paint));             // tubo de cima
  g.add(rod(bb, [0, head0[1] + 0.03 * h, head0[2] - 0.03 * h * steerLean], main * 1.15, paint));          // tubo de baixo
  g.add(rod(bb, [0, seatY + 0.03 * h, seat[2] - 0.03 * h * lean], main, paint));                          // tubo do selim
  g.add(stick(head0, head1, main * 1.35, paint));                                                         // caixa de direção
  for (const sx of [-1, 1]) {
    g.add(rod([sx * 0.02 * u, bb[1], bb[2]], [sx * rearX, R, zr], thin, paint));
    g.add(rod([sx * 0.012 * u, seatY - 0.02 * h, seat[2]], [sx * rearX, R, zr], thin, paint));
    g.add(rod([sx * 0.028 * u, head0[1] + 0.01 * h, head0[2]], [sx * 0.05 * u, R, zf], thin * 1.3, paint));   // garfo
  }
  g.add(roll(main * 1.3, 0.075 * u, darkM, 0, bb[1], bb[2]));
  // selim (afina para a frente), canote, mesa e guidão com manoplas
  const sadY = 0.9 * h, sadZ = seat[2] - (sadY - seatY) * lean;
  g.add(rod(seat, [0, sadY, sadZ], main * 0.7, steel));
  const saddle = taper(rbox(0.15 * u, 0.26 * s, 0.045 * s, mat.leather('#231f1d'), 0, 0, 0, 0.02 * u), 0.3);
  saddle.rotation.x = HALF; saddle.position.set(0, sadY + 0.02 * s, sadZ + 0.02 * s);   // deitado: a ponta fina fica para a frente
  g.add(saddle);
  const barY = h - 0.018 * s, barZ = head1[2] + 0.04 * s;
  g.add(rod(head1, [0, barY - 0.01 * h, barZ], main * 0.85, darkM));
  g.add(tube([[-w / 2 + 0.005, barY, barZ - 0.05 * s], [-0.28 * w, barY, barZ - 0.015 * s], [0, barY - 0.012 * h, barZ],
    [0.28 * w, barY, barZ - 0.015 * s], [w / 2 - 0.005, barY, barZ - 0.05 * s]], 0.011 * s, steel));
  for (const sx of [-1, 1]) g.add(roll(0.017 * s, Math.min(0.11 * s, w * 0.2), black, sx * (w / 2 - Math.min(0.055 * s, w * 0.1)), barY, barZ - 0.045 * s));
  // transmissão do lado direito: coroa, pedivelas com pedais, corrente e catraca; garrafa no quadro; descanso do lado esquerdo
  const cx = -0.045 * u, cr = 0.085 * s, sr = 0.035 * s, arm = 0.16 * s;
  g.add(roll(cr, 0.006, steel, cx, bb[1], bb[2]));
  g.add(roll(sr, 0.012 * u, steel, cx, R, zr));
  g.add(tube([[cx, bb[1] + cr, bb[2]], [cx, R + sr, zr], [cx, R, zr - sr], [cx, R - sr, zr], [cx, bb[1] - cr, bb[2]], [cx, bb[1], bb[2] + cr]], 0.004 * s, darkM, { closed: true, tension: 0.3 }));
  for (const sx of [-1, 1]) {
    const end = [sx * 0.07 * u, bb[1] + sx * arm * 0.55, bb[2] - sx * arm * 0.83];
    g.add(rod([sx * 0.07 * u, bb[1], bb[2]], end, 0.008 * s, darkM));
    g.add(rbox(0.09 * u, 0.02 * s, 0.06 * s, black, sx * 0.11 * u, end[1] - 0.01 * s, end[2], 0.006));
  }
  const along = (f) => [0, lerp(bb[1], head0[1], f) + 0.012 * s, lerp(bb[2], head0[2], f) - 0.03 * s];
  g.add(stick(along(0.34), along(0.62), 0.03 * s, mat.plastic('#e8eef2', 0.4), { rTop: 0.022 * s }));
  g.add(rod([0.02 * u, 0.75 * R, zr + 0.22 * wb], [0.15 * u, 0.006 * s, zr + 0.1 * wb], 0.006 * s, darkM));
  return g;
}

// ---------------------------------------------------------------------------------------------- churrasqueira
function barbecue(it) {
  const { w, d, h } = it;
  const color = it.color || '#a5583c';
  const brick = mat.brick(color), brick2 = mat.brick(shade(color, 0.86)), mortar = mat.basic('#d9d0c1', 0.95);
  const stone = mat.stone(it.color2 || '#3d4045'), concrete = mat.basic('#d6cfc2', 0.9), firebrick = mat.brick('#cdbb9c');
  const iron = mat.metal('#2a2b2e', 0.6), chrome = mat.chrome();
  const baseH = 0.4 * h, topT = Math.min(0.05, 0.023 * h);                          // base até a bancada; tampo de pedra
  const boxY = baseH + topT, boxH = 0.22 * h, lintelY = boxY + boxH, lintel = 0.03 * h;   // boca do fogo e a cinta em cima dela
  const hoodY = lintelY + lintel, hoodH = 0.17 * h, chimY = hoodY + hoodH;
  const bw = w - 0.02, bd = d - 0.02, pier = clamp(0.16 * w, 0.05, 0.22), wall = clamp(0.15 * d, 0.04, 0.14);
  const course = clamp(0.05 * h, 0.06, 0.12);                                       // de quanto em quanto vai uma junta de argamassa
  const g = grp();
  /** Parede de tijolinho: o bloco e as juntas de argamassa, um fio a cada fiada. */
  const masonry = (bx, by, bz, x, y, z, material = brick) => {
    g.add(box(bx, by, bz, material, x, y, z));
    const step = Math.max(course, by / 9);                                          // parede alta: fiadas maiores, não mais malhas
    for (let j = step; j < by - step * 0.4; j += step) g.add(box(bx + 0.004, 0.007, bz + 0.004, mortar, x, y + j, z));
  };
  // base: dois pilares, fundo e o arco do nicho da lenha
  const open = bw - 2 * pier, spring = 0.5 * baseH, crown = baseH - Math.min(0.12 * baseH, 0.14);
  for (const sx of [-1, 1]) masonry(pier, baseH, bd, sx * (bw / 2 - pier / 2), 0, 0);
  g.add(box(open + 0.01, baseH, wall, brick2, 0, 0, -bd / 2 + wall / 2));
  const arch = [[-open / 2 - 0.005, baseH], [open / 2 + 0.005, baseH]];
  for (let i = 0; i <= 12; i++) { const a = Math.PI * i / 12; arch.push([Math.cos(a) * (open / 2 + 0.005), spring + Math.sin(a) * (crown - spring)]); }
  g.add(extrude(arch, wall, brick2, 0, 0, bd / 2 - wall / 2));
  const logR = Math.min(0.05, open * 0.11), logL = bd * 0.62, bark = mat.wood('#6b4a2f', 0.8), cut = mat.wood('#c9a26f', 0.7);
  [[-1.05, 0], [1.05, 0], [0, 1.75]].forEach(([i, j], n) => {                         // lenha empilhada no nicho
    const x = i * logR, y = logR * (1 + j), z = bd / 2 - wall - logL / 2 - 0.02 * n;
    if (Math.abs(x) + logR > open / 2 - 0.01) return;
    g.add(roll(logR, logL, bark, x, y, z, 'z', { seg: 12 }));
    g.add(roll(logR * 0.86, 0.006, cut, x, y, z + logL / 2, 'z', { seg: 12 }));
  });
  g.add(slab(w, d, topT, stone, 0, baseH, 0, 0.008));                               // bancada
  // boca: paredes de tijolo, fundo e piso refratários, braseiro, grelha e dois espetos
  const side = pier * 0.8, mouth = bw - 2 * side, deep = bd - wall;
  for (const sx of [-1, 1]) masonry(side, boxH, bd, sx * (bw / 2 - side / 2), boxY, 0);
  g.add(box(mouth + 0.01, boxH, wall, firebrick, 0, boxY, -bd / 2 + wall / 2));
  g.add(box(mouth + 0.01, 0.02, deep, firebrick, 0, boxY, wall / 2));
  const trayW = mouth - 0.05, trayD = deep - 0.09, trayY = boxY + 0.02 + boxH * 0.08, trayZ = wall / 2;
  g.add(rbox(trayW, 0.035, trayD, iron, 0, trayY, trayZ, 0.01));
  g.add(tag(box(trayW - 0.04, 0.014, trayD - 0.04, mat.glow('#ff6a2a', 0.45), 0, trayY + 0.03, trayZ), 'lamp'));   // brasa
  for (let i = 0; i < 5; i++) {                                                     // carvão por cima da brasa
    const r = 0.018 + it.rnd() * 0.014;
    g.add(blob(r * 1.3, r * 0.7, r, mat.basic('#201c1a', 0.95), (it.rnd() - 0.5) * (trayW - 0.1), trayY + 0.045, trayZ + (it.rnd() - 0.5) * (trayD - 0.1), 8));
  }
  const grillY = boxY + boxH * 0.42, bars = clamp(Math.round(mouth / 0.09), 4, 8);
  for (const z of [trayZ - trayD / 2, trayZ + trayD / 2]) g.add(rod([-mouth / 2, grillY, z], [mouth / 2, grillY, z], 0.006, chrome));
  for (let i = 0; i < bars; i++) { const x = -mouth / 2 + mouth * (i + 0.5) / bars; g.add(rod([x, grillY, trayZ - trayD / 2], [x, grillY, trayZ + trayD / 2], 0.0035, chrome)); }
  const meat = [mat.basic('#7a3b22', 0.8), mat.basic('#96512c', 0.8)], skewY = boxY + boxH * 0.66;
  [-0.22, 0.2].forEach((fz, n) => {
    const z = trayZ + fz * trayD, x0 = -mouth / 2 + 0.02, x1 = mouth / 2 - 0.02, dir = n ? -1 : 1;
    g.add(rod([x0, skewY, z], [x1, skewY, z], 0.003, chrome));
    g.add(roll(0.011, Math.min(0.11, mouth * 0.16), mat.wood('#5a3d2b'), dir * (mouth / 2 - 0.02 - Math.min(0.055, mouth * 0.08)), skewY, z, 'x', { seg: 10 }));
    for (let i = 0; i < 3; i++) g.add(rbox(Math.min(0.06, mouth * 0.1), 0.04, 0.045, meat[(i + n) % 2], dir * mouth * (-0.27 + i * 0.16), skewY - 0.02, z, 0.012));
  });
  // cinta de concreto, coifa em fiadas que fecham até a chaminé (o fundo fica reto, de encostar na parede) e o chapéu
  g.add(box(w, lintel, d, concrete, 0, lintelY, 0));
  const cw = clamp(0.36 * w, 0.12, 0.6), cd = Math.min(0.6 * bd, cw * 1.1), steps = 6;
  for (let i = 0; i < steps; i++) {
    const f = (i + 0.35) / steps, sw = lerp(bw, cw, f), sd = lerp(bd, cd, f);
    g.add(box(sw, hoodH / steps, sd, i % 2 ? brick2 : brick, 0, hoodY + hoodH * i / steps, -bd / 2 + sd / 2));
  }
  const capT = 0.02 * h, gap = 0.03 * h, cz = -bd / 2 + cd / 2;
  masonry(cw, h - capT - gap - chimY, cd, 0, chimY, cz);
  for (const sx of [-1, 1]) for (const sz of [-1, 1]) g.add(box(0.03, gap, 0.03, concrete, sx * (cw / 2 - 0.03), h - capT - gap, cz + sz * (cd / 2 - 0.03)));
  g.add(slab(Math.min(w, cw + 0.1), Math.min(d, cd + 0.1), capT, concrete, 0, h - capT, Math.max(cz, -d / 2 + Math.min(d, cd + 0.1) / 2), 0.006));
  return g;
}

// ---------------------------------------------------------------------------------------------- casinha e banco
function doghouse(it) {
  const { w, d, h } = it;
  const roofC = it.color || '#b5452f', wallC = it.color2 || '#e2c79d';
  const wood = mat.wood(wallC), woodD = mat.wood(shade(wallC, 0.72)), roof = mat.wood(roofC, 0.6), roofD = mat.wood(shade(roofC, 0.78), 0.6);
  const bw = w * 0.86, bd = d * 0.88, t = clamp(0.035 * w, 0.012, 0.04);            // corpo (o telhado faz beiral em volta)
  const y1 = 0.065 * h, tv = 0.055 * h, eave = 0.57 * h, m = (h - eave) / (w / 2);  // piso; espessura e caimento do telhado
  const wallTop = h - tv - m * bw / 2 - y1, peak = h - tv - y1 - 0.004;             // alturas das paredes, a partir do piso
  const g = grp();
  for (const sx of [-1, 1]) g.add(box(0.09 * w, 0.035 * h, bd, woodD, sx * bw * 0.32, 0, 0));           // sarrafos que tiram a casinha do chão
  g.add(box(bw + 0.02, y1 - 0.035 * h, bd + 0.02, woodD, 0, 0.035 * h, 0));
  for (const sx of [-1, 1]) {
    g.add(box(t, wallTop, bd, wood, sx * (bw / 2 - t / 2), y1, 0));
    for (let i = 1; i <= 3; i++) g.add(box(0.004, 0.006, bd - 2 * t, woodD, sx * (bw / 2 + 0.001), y1 + wallTop * i / 4, 0));   // frisos das tábuas
    for (const sz of [-1, 1]) g.add(box(t * 1.25, wallTop, t * 1.25, woodD, sx * (bw / 2 - t * 0.55), y1, sz * (bd / 2 - t * 0.55)));   // cantoneiras
  }
  const gable = [[bw / 2, 0], [bw / 2, wallTop], [0, peak], [-bw / 2, wallTop], [-bw / 2, 0]];
  g.add(extrude(gable, t, wood, 0, y1, -bd / 2 + t / 2));
  // frente com a porta em arco (o recorte entra no perfil) e a moldura da porta
  const dw = 0.46 * bw, top = 0.6 * peak, rise = Math.min(dw / 2, top * 0.8), spring = top - rise;   // arco pleno; abatido se a casinha for baixa
  const door = [[-dw / 2, 0], ...arc(0, 0, 1, Math.PI, 0, 12).map(([x, y]) => [x * dw / 2, spring + y * rise]), [dw / 2, 0]];
  g.add(extrude([...door, ...gable], t, wood, 0, y1, bd / 2 - t / 2));
  g.add(tube(door.map(([x, y]) => [x, y1 + y, bd / 2 + 0.002]), Math.min(0.014, dw * 0.06), woodD, { seg: 40, tension: 0.5 }));
  g.add(rbox(0.36 * bw, 0.075 * h, 0.012, woodD, 0, y1 + top + (peak - top) * 0.22, bd / 2 + 0.004, 0.01));   // plaquinha do nome
  g.add(rbox(bw - 2 * t - 0.04, 0.05 * h, bd * 0.7, mat.fabric('#6f8fa8'), 0, y1, -bd * 0.04, 0.02));         // almofada lá dentro
  // telhado de duas águas com cumeeira e ripas
  g.add(extrude([[-w / 2, eave], [0, h], [w / 2, eave], [w / 2, eave - tv], [0, h - tv], [-w / 2, eave - tv]], d, roof, 0, 0, 0));
  g.add(stick([0, h - 0.011, -d / 2], [0, h - 0.011, d / 2], 0.011, roofD));
  const pitch = Math.atan(m);
  for (const sx of [-1, 1]) for (const f of [0.3, 0.55, 0.8]) {
    const strip = box(0.02, 0.007, d, roofD, 0, 0, 0);
    strip.position.set(sx * f * w / 2, h - m * f * w / 2 + 0.002, 0); strip.rotation.z = -sx * pitch;
    g.add(strip);
  }
  return g;
}

function bench(it) {
  const { w, d, h } = it;
  const color = it.color || '#9a6b3f';
  const wood = mat.wood(color), iron = mat.metal('#232528', 0.55);
  const sh = clamp(0.5 * h, 0.15, 0.5), ts = clamp(0.028 * h, 0.012, 0.03), fr = clamp(0.022 * h, 0.01, 0.028);   // assento; ripa; ferro das laterais
  const zb = -d / 2 + fr, zf = d / 2 - fr, zs = -d / 2 + 0.22 * d;                    // topo do encosto, frente, pé do encosto
  const backZ = (y) => lerp(zs, zb, clamp((y - sh) / (h - fr - sh), 0, 1));           // o encosto deita para trás
  const g = grp();
  const frames = w > 1.9 ? [-1, 0, 1] : [-1, 1], fx = w / 2 - fr * 1.4 - 0.002, armY = sh + 0.24 * h;
  for (const f of frames) {
    const x = f * fx;
    const midY = sh + 0.5 * (h - sh);
    // pé de trás que sobe como montante do encosto (com ponteira), travessa do assento, pé da frente que vira braço
    g.add(tube([[x, fr * 0.4, zs - 0.1 * d], [x, sh * 0.55, zs - 0.03 * d], [x, sh, zs], [x, midY, backZ(midY)], [x, h - fr, zb]], fr, iron, { tension: 0.5 }));
    g.add(ball(fr, iron, x, h - fr, zb, { seg: 12 }));
    g.add(stick([x, sh - ts - fr, zs - 0.01 * d], [x, sh - ts - fr, zf - 0.02 * d], fr * 0.9, iron));
    if (f) {
      g.add(tube([[x, fr * 0.4, zf - 0.04 * d], [x, sh * 0.6, zf - 0.01 * d], [x, armY - 0.06 * h, zf], [x, armY, zf - 0.07 * d], [x, armY + 0.012 * h, 0.05 * d],
        [x, armY, backZ(armY) + fr]], fr, iron, { tension: 0.5 }));
    } else g.add(stick([x, 0, zf - 0.04 * d], [x, sh - ts, zf - 0.03 * d], fr, iron));                // banco comprido: apoio do meio, sem braço
    for (const z of [zs - 0.1 * d, zf - 0.04 * d]) g.add(rbox(fr * 2.8, fr * 0.9, Math.min(fr * 3.6, 0.2 * d), iron, x, 0, clamp(z, -d / 2 + fr * 1.8, d / 2 - fr * 1.8), fr * 0.3));   // sapatas
  }
  // ripas: as do assento deitadas, as do encosto acompanhando a inclinação
  const len = 2 * (fx - fr) + 0.006, seatD = zf + fr - zs, n = clamp(Math.round(seatD / 0.075), 3, 9), gapS = Math.min(0.014, seatD * 0.04);
  const sw = (seatD - gapS * (n - 1)) / n;
  for (let i = 0; i < n; i++) g.add(rbox(len, ts, sw, wood, 0, sh - ts, zs + sw / 2 + i * (sw + gapS), ts * 0.3));
  const y0 = sh + 0.16 * (h - sh), y1 = h - fr * 0.4, nb = clamp(Math.round((y1 - y0) / 0.095), 2, 7), bh = (y1 - y0 - gapS * (nb - 1)) / nb;
  const recline = Math.atan2(zs - zb, h - fr - sh);
  for (let i = 0; i < nb; i++) {
    const y = y0 + bh / 2 + i * (bh + gapS);
    const slat = rbox(len, bh, ts, wood, 0, 0, 0, ts * 0.3);
    slat.position.set(0, y, backZ(y) + ts * 0.2); slat.rotation.x = -recline;
    g.add(slat);
  }
  return g;
}

// ---------------------------------------------------------------------------------------------- mesa de jardim
/** Cadeira de jardim com braços: frente em +Z, origem no centro do assento, no chão. `k` = escala (1 = 46 × 48 × 84 cm). */
function gardenChair(body, frame, cushion, k) {
  const cw = 0.46 * k, cd = 0.48 * k, sh = 0.43 * k, bh = 0.84 * k, r = 0.014 * k;
  const g = grp();
  for (const sx of [-1, 1]) {
    const x = sx * (cw / 2 - r), xi = sx * (cw / 2 - 0.03 * k);
    g.add(rod([x, 0.004 * k, cd / 2 - r], [xi, sh, cd / 2 - 0.05 * k], r, frame));                                                     // pé da frente
    g.add(tube([[x, 0.004 * k, -cd / 2 + r], [xi, sh, -cd / 2 + 0.08 * k], [xi, bh - r, -cd / 2 + r]], r, frame, { tension: 0.5 }));           // pé de trás, que sobe como encosto
    g.add(ball(r, frame, xi, bh - r, -cd / 2 + r, { seg: 10 }));
    g.add(tube([[xi, sh, cd / 2 - 0.05 * k], [x, sh + 0.2 * k, cd / 2 - 0.07 * k], [x, sh + 0.215 * k, -cd / 2 + 0.2 * k], [xi, sh + 0.2 * k, -cd / 2 + 0.065 * k]],
      r, frame, { tension: 0.4 }));                                                                                                     // braço
  }
  g.add(rbox(cw - 0.05 * k, 0.03 * k, cd - 0.09 * k, body, 0, sh - 0.03 * k, 0.005 * k, 0.012 * k));
  g.add(rbox(cw - 0.1 * k, 0.04 * k, cd - 0.14 * k, cushion, 0, sh - 0.004, 0.01 * k, 0.018 * k));
  g.add(plank([0, sh + 0.12 * k, -cd / 2 + 0.07 * k], [0, bh, -cd / 2 + 0.022 * k], cw - 0.07 * k, 0.022 * k, body, 0.01 * k));
  return g;
}

function gardenTable(it) {
  const { w, d, h } = it, txt = hint(it);
  const color = it.color || '#e9e6de', accent = it.color2 || '#c9643f';
  const wooden = /madeira|teca|rustic/.test(txt) || (it.color && woody(color));
  const body = wooden ? mat.wood(color) : mat.paint(color, 0.5), frame = wooden ? mat.wood(shade(color, 0.8)) : mat.paint(shade(color, 0.94), 0.4);
  const fabric = mat.fabric(accent);
  const rect = /quadrad|retang/.test(txt) || Math.abs(w - d) > 0.3 * Math.max(w, d);
  const umbrella = /guarda[- ]?sol|ombrelone|sombreiro|parasol/.test(txt);
  const tt = clamp(0.045 * h, 0.018, 0.05), m = Math.min(w, d);
  const g = grp();
  if (rect) {
    g.add(slab(w, d, tt, body, 0, h - tt, 0, 0.012));
    g.add(box(w - 0.14, tt * 1.4, d - 0.14, frame, 0, h - tt * 2.4, 0));
    const lr = clamp(0.022 * (h / 0.75), 0.012, 0.035);
    for (const sx of [-1, 1]) for (const sz of [-1, 1]) g.add(cyl(lr, h - tt, frame, sx * (w / 2 - 0.07 - lr), 0, sz * (d / 2 - 0.07 - lr), { rTop: lr * 1.2, seg: 14 }));
  } else {
    for (const [r, y, t, mt] of [[1, h - tt, tt, body], [0.9, h - tt * 1.9, tt * 0.9, frame]]) {       // tampo redondo (oval se w ≠ d) e a saia
      const disc = cyl(1, t, mt, 0, y, 0, { seg: 44 });
      disc.scale.set(w / 2 * r, 1, d / 2 * r);
      g.add(disc);
    }
    g.add(cyl(clamp(0.045 * m, 0.02, 0.07), h - tt, frame, 0, 0, 0, { seg: 20 }));                      // coluna central
    g.add(lathe([[0.27 * m, 0], [0.27 * m, 0.012], [0.2 * m, 0.03], [0.06 * m, 0.05], [0.05 * m, 0.09]], frame, 0, 0, 0, 36));   // pé em disco
  }
  // cadeiras em volta, viradas para a mesa (metidas um pouco debaixo do tampo)
  const n = clamp(it.seats ?? 4, 0, 12), k = clamp(Math.min(h / 0.75, m / 0.7), 0.6, 1.3), off = Math.min(0.08 * k, 0.33 - 0.24 * k);
  const spots = [];                                                                                     // [x, z, direção vista do centro]
  if (!rect) for (let i = 0; i < n; i++) {
    const a = TAU * i / n, r = 1 / Math.hypot(Math.sin(a) / (w / 2), Math.cos(a) / (d / 2)) + off;
    spots.push([Math.sin(a) * r, Math.cos(a) * r, a]);
  } else {
    const alongX = w >= d, major = alongX ? w : d, minor = alongX ? d : w;
    const ends = n >= 6 || (n >= 3 && major < minor * 1.3) ? 2 : 0, rows = [Math.ceil((n - ends) / 2), Math.floor((n - ends) / 2)];
    const put = (u, v, a) => spots.push(alongX ? [u, v, a] : [v, u, HALF - a]);                         // u ao longo do lado maior
    rows.forEach((count, side) => { for (let j = 0; j < count; j++) put(-major / 2 + major * (j + 0.5) / count, (side ? -1 : 1) * (minor / 2 + off), side ? Math.PI : 0); });
    for (let e = 0; e < ends; e++) put((e ? -1 : 1) * (major / 2 + off), 0, e ? -HALF : HALF);
  }
  for (const [x, z, a] of spots) g.add(at(gardenChair(body, frame, fabric, k), x, 0, z, a + Math.PI));
  if (umbrella) {
    // guarda-sol: mastro pelo meio da mesa, lona de oito gomos (cede entre as varetas), barrado, varetas e ponteira
    const top = h + 1.55 * k, R = Math.max(w, d) / 2 + 0.3, rise = 0.36 * k, pole = mat.metal('#d9dadb', 0.4);
    const canopy = (v, a, down = 0) => {
      const sag = Math.sin(4 * a) ** 2 * v, r = R * v * (1 - 0.035 * sag);
      return [Math.sin(a) * r, top - 0.05 - rise * v ** 1.2 - 0.03 * sag - down, Math.cos(a) * r];
    };
    g.add(cyl(0.02 * k, top - 0.03, pole, 0, 0, 0, { seg: 14 }));
    g.add(sheet(48, 6, (u, v) => canopy(v, u * TAU), fabric, 0.006));
    g.add(sheet(48, 1, (u, v) => canopy(1 + v * 0.012, u * TAU, v * 0.09 * k * (0.75 + 0.25 * Math.cos(8 * u * TAU))), mat.fabric(shade(accent, 0.86)), 0.005));
    for (let i = 0; i < 8; i++) g.add(rod([0, top - 0.16 * k, 0], canopy(0.99, i * TAU / 8, 0.008), 0.005, pole));
    g.add(cyl(0.035 * k, 0.05 * k, pole, 0, top - 0.2 * k, 0, { seg: 14 }));
    g.add(ball(0.028 * k, pole, 0, top - 0.028 * k, 0, { seg: 12 }));
  }
  return g;
}

// ---------------------------------------------------------------------------------------------- espreguiçadeira e rede
function lounger(it) {
  const { w, d, h } = it, txt = hint(it);
  const color = it.color || '#a9794d', soft = it.color2 || '#eee7d8';
  const wooden = !it.color || woody(color) || /madeira|teca|bambu/.test(txt);
  const frame = wooden ? mat.wood(color) : mat.paint(color, 0.45), fab = mat.fabric(soft);
  const seatY = clamp(0.38 * h, 0.06, 0.3), ct = clamp(0.16 * h, 0.025, 0.08), rail = clamp(0.1 * h, 0.02, 0.05);   // estrado; colchonete; longarina
  const hinge = -d / 2 + 0.36 * d, bw = w - 0.07;                                    // onde o encosto dobra; largura do estrado
  const g = grp();
  const railX = w / 2 - 0.02, wr = Math.min(0.07, (seatY - rail) * 0.62 + 0.012);
  for (const sx of [-1, 1]) {
    g.add(rbox(0.032, rail, d - 0.01, frame, sx * railX, seatY - rail, 0, 0.008));
    g.add(rbox(0.036, seatY - rail + 0.004, 0.05, frame, sx * (railX - 0.002), 0, d / 2 - 0.13 * d, 0.008));                 // pés (lado dos pés)
    g.add(rbox(0.036, seatY - rail - wr + 0.01, 0.05, frame, sx * (railX - 0.002), wr - 0.006, -d / 2 + 0.12 * d, 0.008));   // pés com rodinha (cabeceira)
    g.add(roll(wr, 0.03, mat.rubber('#2a2b2d'), sx * (w / 2 - 0.018), wr, -d / 2 + 0.12 * d, 'x', { seg: 20 }));
    g.add(roll(wr * 0.45, 0.034, mat.plastic('#d9d6cf'), sx * (w / 2 - 0.018), wr, -d / 2 + 0.12 * d, 'x', { seg: 14 }));
  }
  g.add(rod([-railX, wr, -d / 2 + 0.12 * d], [railX, wr, -d / 2 + 0.12 * d], 0.008, mat.metal('#8d9197', 0.4)));
  // estrado de ripas: parte deitada e encosto reclinado (sobe até a altura pedida)
  const flat = d / 2 - hinge - 0.01, slats = clamp(Math.round(flat / 0.085), 3, 18), sl = flat / slats;
  for (let i = 0; i < slats; i++) g.add(rbox(bw, 0.016, sl - 0.012, frame, 0, seatY - 0.004, hinge + sl * (i + 0.5), 0.005));
  const A = [0, seatY + 0.004, hinge - 0.006], B = [0, h - ct - 0.014, -d / 2 + 0.02];
  const len = span(A, B), dir = [0, (B[1] - A[1]) / len, (B[2] - A[2]) / len], nor = [0, -dir[2], dir[1]];                   // ao longo do encosto; para cima dele
  const on = (f, lift) => [0, lerp(A[1], B[1], f) + nor[1] * lift, lerp(A[2], B[2], f) + nor[2] * lift];
  g.add(plank(A, B, bw, 0.018, frame, 0.006));
  const prop = on(0.62, -0.01);                                                      // escora do encosto
  for (const sx of [-1, 1]) g.add(rod([sx * (bw / 2 - 0.03), prop[1], prop[2]], [sx * (railX - 0.02), seatY - rail / 2, prop[2] - 0.1 * d], 0.007, mat.metal('#8d9197', 0.4)));
  // colchonete em três gomos e uma toalha enrolada nos pés
  const cw = bw - 0.03, cr = ct * 0.42, half = (flat - 0.012) / 2;
  for (let i = 0; i < 2; i++) g.add(rbox(cw, ct, half - 0.008, fab, 0, seatY + 0.01, hinge + 0.01 + half * (i + 0.5), cr));
  g.add(plank(on(0.015, 0.012 + ct / 2), on(1, 0.012 + ct / 2), cw, ct, fab, cr));
  const tr = Math.min(0.045, (h - seatY - ct - 0.012) / 2 - 0.004);
  if (tr > 0.012) {
    const tz = d / 2 - 0.16 * d, ty = seatY + 0.01 + ct + tr - 0.004, towel = it.color2 ? '#f4f1ea' : '#6fa8b5';
    g.add(roll(tr, cw * 0.62, mat.fabric(towel), 0, ty, tz, 'x', { seg: 18 }));
    for (const sx of [-1, 1]) g.add(roll(tr * 1.02, cw * 0.05, mat.fabric(shade(towel, 0.75)), sx * cw * 0.2, ty, tz, 'x', { seg: 18 }));
  }
  return g;
}

function hammock(it) {
  const { w, d, h } = it;
  const fab = mat.fabric(it.color || '#e8dcc3'), fab2 = mat.fabric(it.color2 || '#b85c3c'), wood = mat.wood('#8a5f3c'), cord = mat.fabric('#d9cba9');
  const iron = mat.metal('#55585d', 0.45);
  const br = clamp(0.035 * h + 0.008, 0.015, 0.07), footH = clamp(0.05 * h, 0.02, 0.07);   // raio da viga; altura dos pés
  const g = grp();
  // cavalete: uma viga curva de ponta a ponta, apoiada em dois pés atravessados
  const low = footH + br + 0.02 * h, beamY = (t) => low + (h - br - low) * Math.abs(t) ** 2.8, tipZ = d / 2 - br;
  const pts = [];
  for (let i = 0; i <= 16; i++) { const t = i / 8 - 1; pts.push([0, beamY(t), t * tipZ]); }
  g.add(tube(pts, br, wood, { tension: 0.5, seg: 72 }));
  for (const s of [-1, 1]) {
    g.add(ball(br, wood, 0, h - br, s * tipZ, { seg: 14 }));
    const fz = s * 0.2 * d;
    g.add(rbox(w * 0.94, footH, clamp(0.035 * d, 0.05, 0.14), wood, 0, 0, fz, footH * 0.3));
    g.add(rbox(br * 2.6, beamY(fz / tipZ) - footH + 0.004, clamp(0.035 * d, 0.05, 0.14) * 0.8, wood, 0, footH - 0.004, fz, 0.01));
  }
  // pano: calha que afunda no meio e fecha nas pontas, em faixas (as listras) com avesso
  const endZ = d / 2 - 0.15 * d, hookY = h - 2.6 * br, hookZ = tipZ - 1.3 * br, endY = hookY - 0.09 * h, sagY = Math.max(0.36 * h, low + br + 0.06 * h);
  const cloth = (u, v) => {
    const s = 2 * u - 1, open = Math.sin(Math.PI * v) ** 0.55, t = 2 * v - 1;
    return [s * (w / 2 - 0.024) * (0.2 + 0.8 * open), sagY + (endY - sagY) * t * t + (0.13 * h * open + 0.015) * s * s, t * endZ];
  };
  const bands = [[0, 0.07, 1], [0.07, 0.15, 0], [0.15, 0.22, 1], [0.22, 0.78, 0], [0.78, 0.85, 1], [0.85, 0.93, 0], [0.93, 1, 1]];
  for (const [u0, u1, striped] of bands) g.add(sheet(u1 - u0 > 0.3 ? 10 : 2, 30, (u, v) => cloth(lerp(u0, u1, u), v), striped ? fab2 : fab, 0.007));
  for (const s of [-1, 1]) {
    // varanda (a franja ao longo da borda), punhos de corda, argola e gancho na ponta da viga
    g.add(sheet(1, 60, (u, v) => {
      const p = cloth(s > 0 ? 1 : 0, v), drop = 0.1 * h * (0.5 + 0.5 * Math.abs(Math.sin(15 * Math.PI * v))) * Math.sin(Math.PI * v) ** 0.4;
      return [p[0] + s * 0.012 * u, p[1] - u * drop, p[2]];
    }, fab2, 0.005));
    const ring = [0, hookY, s * hookZ], v = s > 0 ? 1 : 0;
    for (const u of [0, 0.25, 0.5, 0.75, 1]) g.add(rod(cloth(u, v), ring, 0.004, cord));
    const hoopRing = torus(br * 0.55, 0.005, iron, 0, hookY, s * hookZ, { upright: true, seg: 14 });
    hoopRing.rotation.y = HALF;
    g.add(hoopRing);
    g.add(rod(ring, [0, beamY(hookZ / tipZ), s * hookZ], 0.005, iron));
  }
  const pv = 0.24, [, py, pz] = cloth(0.5, pv), slope = (cloth(0.5, pv + 0.01)[1] - cloth(0.5, pv - 0.01)[1]) / (cloth(0.5, pv + 0.01)[2] - cloth(0.5, pv - 0.01)[2]);
  const pillow = rbox(w * 0.42, Math.min(0.09, 0.08 * h), Math.min(0.3, 0.1 * d), mat.fabric(shade(it.color2 || '#b85c3c', 1.15)), 0, 0, 0, 0.035);   // almofada
  pillow.position.set(0, py + 0.035 * h, pz); pillow.rotation.x = -Math.atan(slope);
  g.add(pillow);
  return g;
}

// ---------------------------------------------------------------------------------------------- piscina
/** Multiplica o UV de uma malha: com o UV em metros, os pisos do kit repetem no tamanho certo (aqui, pastilha de piscina). */
function tileUv(mesh, su, sv) {
  const uv = mesh.geometry.getAttribute('uv');
  for (let i = 0; i < uv.count; i++) uv.setXY(i, uv.getX(i) * su, uv.getY(i) * sv);
  return mesh;
}

function pool(it) {
  const { w, d, h } = it, txt = hint(it), rnd = it.rnd;
  const stoneC = it.color || '#d9d1c0', waterC = it.color2 || '#4fb3d9';
  const stones = [0.95, 1, 1.05].map((k) => mat.stone(shade(stoneC, k)));
  const tile = mat.floor('ceramica', mix(waterC, '#1d5f9c', 0.55)), band = mat.ceramic(mix(waterC, '#123f7a', 0.7)), spot = mat.glow('#d9f2ff', 0.6);
  const bw = clamp(0.09 * Math.min(w, d), 0.06, 0.35);                              // largura da borda
  const waterY = h - clamp(0.38 * h, 0.02, 0.12), floorY = Math.max(0.012, waterY - clamp(0.3 * h, 0.02, 0.6));   // espelho d'água; fundo logo abaixo
  const g = grp();
  if (/redond|circular|\bspa\b|ofuro|hidro|jacuzzi/.test(txt)) {
    // redonda (ou oval): borda torneada, água e fundo em disco
    const R = Math.min(w, d) / 2, c = Math.min(0.02, h * 0.3), oval = (m) => { m.scale.set(w / (2 * R), 1, d / (2 * R)); return m; };
    g.add(oval(lathe([[R - bw, 0], [R - bw, h - c], [R - bw + c, h], [R - c, h], [R, h - c], [R, 0]], stones[1], 0, 0, 0, 48)));
    g.add(oval(tileUv(cyl(R - bw + 0.01, floorY, tile, 0, 0, 0, { seg: 48 }), w * 3, d * 3)));
    g.add(oval(lathe([[R - bw - 0.012, floorY], [R - bw - 0.012, h * 0.92], [R - bw + 0.004, h * 0.92]], band, 0, 0, 0, 48)));
    g.add(oval(cyl(R - bw + 0.004, 0.012, mat.water(waterC), 0, waterY - 0.012, 0, { seg: 48 })));
    g.add(cyl(Math.min(0.07, R * 0.12), 0.004, spot, 0, floorY, 0, { seg: 16 }));
    return g;
  }
  // borda: pedras assentadas uma a uma, com junta, em três tons
  const iw = w - 2 * bw, id = d - 2 * bw, r = Math.min(0.016, h * 0.28), joint = 0.006;
  const nz = clamp(Math.round(d / 0.6), 2, 16), nx = clamp(Math.round(iw / 0.6), 1, 12);
  const pick = () => stones[Math.floor(rnd() * 3)];
  for (const s of [-1, 1]) {
    for (let i = 0; i < nz; i++) g.add(rbox(bw, h, d / nz - joint, pick(), s * (w / 2 - bw / 2), 0, -d / 2 + d * (i + 0.5) / nz, r));
    for (let i = 0; i < nx; i++) g.add(rbox(iw / nx - joint, h, bw, pick(), -iw / 2 + iw * (i + 0.5) / nx, 0, s * (d / 2 - bw / 2), r));
  }
  // fundo de pastilha, faixa de azulejo na linha d'água, degraus num canto, refletores no fundo e a água por cima de tudo
  g.add(tileUv(box(iw + 0.02, floorY, id + 0.02, tile, 0, 0, 0), iw * 3, id * 3));
  for (const s of [-1, 1]) {
    g.add(box(0.012, h * 0.92 - floorY, id, band, s * (iw / 2 - 0.006), floorY, 0));
    g.add(box(iw - 0.024, h * 0.92 - floorY, 0.012, band, 0, floorY, s * (id / 2 - 0.006)));
  }
  const stepW = Math.min(1.2, iw * 0.42), stepD = Math.min(0.32, id * 0.12), lift = waterY - floorY, pale = mat.ceramic(mix(waterC, '#e8f4f8', 0.55));
  for (let i = 0; i < 3; i++) g.add(box(stepW, lift * (0.8 - i * 0.22), stepD, pale, -iw / 2 + stepW / 2 + 0.012, floorY, id / 2 - 0.012 - stepD * (i + 0.5)));
  const spots = clamp(Math.round(id / 2.2), 1, 5);
  for (let i = 0; i < spots; i++) g.add(cyl(Math.min(0.07, iw * 0.05), 0.004, spot, iw * 0.12, floorY, -id / 2 + id * (i + 0.5) / spots, { seg: 16 }));
  g.add(box(iw + 0.02, 0.012, id + 0.02, mat.water(waterC), 0, waterY - 0.012, 0));
  return g;
}

// ---------------------------------------------------------------------------------------------- árvore e canteiro
const GREENS = ['#4f8a4b', '#3f7740', '#6aa255'];
/** Os verdes da folhagem: os do kit ou, se o dono escolheu uma cor, variações dela. */
const greens = (color) => (color ? [color, shade(color, 0.8), mix(color, '#b5d36b', 0.3)] : GREENS).map((c) => mat.leaf(c));

/** Folha de palmeira: sai do topo do tronco na direção `dir`, sobe e pende; as bordas serrilhadas fazem os folíolos. */
function frond(len, wide, up, fall, dir, material, y0) {
  const nv = 16, sin = Math.sin(dir), cos = Math.cos(dir);
  return sheet(2, nv, (u, v) => {
    const s = 2 * u - 1, half = wide * Math.sin(Math.PI * v ** 0.75) ** 0.6 * (Math.round(v * nv) % 2 ? 0.58 : 1) * (v > 0.98 ? 0 : 1);
    const run = len * v, side = s * half, y = y0 + up * v - fall * v * v - 0.4 * half * Math.abs(s);
    return [sin * run + cos * side, y, cos * run - sin * side];
  }, material);
}

function palm(it) {
  const { w, d, h } = it, rnd = it.rnd, txt = hint(it), m = Math.min(w, d);
  const leaves = greens(it.color), bark = mat.basic('#8b765b', 0.95);
  const tr = clamp(0.014 * h + 0.012 * m, 0.015, 0.16), len = m / 2 - 0.01;
  const crownY = h - 0.26 * len - 0.03, a0 = rnd() * TAU, lean = Math.min(0.1 * m, 0.12 * h);
  const path = [[1, 0], [0.62, 0.3], [0.2, 0.68], [0, 1]].map(([k, f]) => [Math.cos(a0) * lean * k, crownY * f, Math.sin(a0) * lean * k]);   // tronco fino, levemente torto
  const g = grp();
  g.add(tube(path, tr, bark, { tension: 0.5, seg: 24 }));
  g.add(cyl(tr * 1.5, Math.min(0.1 * h, 0.4), bark, path[0][0], 0, path[0][2], { rTop: tr * 0.98, seg: 16 }));
  for (let i = 1; i <= 6; i++) {                                                    // anéis das folhas que já caíram
    const f = i / 7 * 3, j = Math.min(2, Math.floor(f)), p = path[j].map((v, n) => lerp(v, path[j + 1][n], f - j));
    g.add(torus(tr * 1.03, tr * 0.12, mat.basic('#75624b', 0.95), p[0], p[1], p[2], { seg: 16 }));
  }
  g.add(blob(tr * 1.5, tr * 2, tr * 1.5, mat.basic('#6f7a45', 0.9), 0, crownY - tr * 0.6, 0, 12));
  const count = 13;
  for (let i = 0; i < count; i++) {                                                 // leque: umas folhas sobem, outras pendem
    const high = i % 3 === 0, k = 0.8 + rnd() * 0.2, up = (high ? 1 : i % 3 === 1 ? 0.55 : 0.15) * len * k, fall = up + (high ? 0.05 : 0.45 + rnd() * 0.25) * len;
    g.add(frond(len * (high ? 0.86 : 0.98) * k, len * 0.27, up, fall, a0 + (i + rnd() * 0.4) * TAU / count, leaves[i % 3], crownY));
  }
  if (/coqueiro|coco/.test(txt)) for (let i = 0; i < 4; i++) {
    const a = i * 1.7 + a0;
    g.add(ball(tr * 0.85, mat.basic(i % 2 ? '#7a8a3f' : '#8a6a3f', 0.8), Math.cos(a) * tr * 1.5, crownY - tr * 2.2, Math.sin(a) * tr * 1.5, { seg: 12 }));
  }
  return g;
}

function tree(it) {
  const { w, d, h } = it, rnd = it.rnd, txt = hint(it), m = Math.min(w, d);
  if (/palmeira|coqueiro|\bpalma|areca|fenix/.test(txt)) return palm(it);
  const bark = mat.basic('#6a4e3a', 0.95), g = grp();
  const tr = clamp(0.024 * h + 0.012 * m, 0.02, 0.32);
  if (/pinheiro|cipreste|araucaria|tuia|conifera|natal/.test(txt)) {
    // conífera: tronco curto e saias de cone, cada uma nascendo de dentro da anterior, até a ponta
    const leaves = greens(it.color || '#3e6f45'), y0 = 0.13 * h, hh = h - y0;
    g.add(cyl(tr * 0.8, y0 + 0.1 * h, bark, 0, 0, 0, { rTop: tr * 0.6, seg: 14 }));
    const skirts = [[0, 0.4, 1], [0.15, 0.38, 0.86], [0.3, 0.36, 0.72], [0.44, 0.34, 0.58], [0.57, 0.32, 0.44], [0.7, 0.3, 0.3]];      // [de onde nasce, altura, largura]
    skirts.forEach(([from, tall, wide], i) => g.add(cone(m / 2 * wide, hh * tall, leaves[i % 2], 0, y0 + hh * from, 0, 20)));
    return g;
  }
  // tronco que afina (com o pé alargado), galhos abrindo e copa de vários volumes
  const prof = [[1.7, 0], [1.25, 0.035], [1, 0.11], [0.86, 0.28], [0.72, 0.44], [0.5, 0.58], [0.3, 0.7]], rad = (y) => {
    for (let i = 1; i < prof.length; i++) if (y <= prof[i][1] * h) return tr * lerp(prof[i - 1][0], prof[i][0], (y - prof[i - 1][1] * h) / ((prof[i][1] - prof[i - 1][1]) * h));
    return tr * 0.3;
  };
  g.add(lathe(prof.map(([k, f]) => [tr * k, h * f]), bark, 0, 0, 0, 18));
  const blooms = /ipe|flamboyant|jacaranda|quaresmeira|cerejeira|florid|manaca|primavera/.test(txt);     // árvore em flor: a copa troca de cor
  const bloom = !blooms ? null : /ros[ae]|cerejeira/.test(txt) ? '#e79ab5' : /rox[oa]|jacaranda|quaresmeira|manaca|lilas/.test(txt) ? '#9a6cc0'
    : /branc/.test(txt) ? '#f1eee6' : /flamboyant|vermelh/.test(txt) ? '#d9482b' : '#e9c53a';
  const leaves = greens(it.color), flowers = bloom ? [mat.leaf(bloom), mat.leaf(shade(bloom, 0.86)), mat.leaf(shade(bloom, 1.1))] : null;
  const cy = 0.69 * h, ry = Math.min(0.29 * h, 0.75 * m), base = Math.min(0.27 * m, 0.2 * h);     // centro e meia altura da copa; tamanho dos volumes
  const clumps = [];
  const clump = (dx, dy, dz, k) => {
    const r = base * k, rv = r * 0.86;
    const x = clamp(dx * (w / 2 - r), -(w / 2 - r), w / 2 - r), z = clamp(dz * (d / 2 - r), -(d / 2 - r), d / 2 - r), y = Math.min(cy + dy * ry, h - rv);
    const set = flowers && rnd() < 0.72 ? flowers : leaves;
    g.add(blob(r, rv, r, set[clumps.length % 3], x, y, z, 14));
    clumps.push([x, y, z, r]);
  };
  clump(0, 0.62, 0, 1.25);
  clump(0.1, -0.1, -0.05, 1.3);
  const spin = rnd() * TAU;
  for (let i = 0; i < 6; i++) {
    const a = spin + i * TAU / 6 + rnd() * 0.5, out = 0.92 + rnd() * 0.08;
    clump(Math.cos(a) * out, -0.25 + rnd() * 0.5, Math.sin(a) * out, 0.85 + rnd() * 0.3);
  }
  for (let i = 0; i < 4; i++) { const a = spin + 0.5 + i * TAU / 4 + rnd() * 0.6; clump(Math.cos(a) * 0.55, 0.45 + rnd() * 0.3, Math.sin(a) * 0.55, 0.8 + rnd() * 0.25); }
  for (let i = 0; i < 3; i++) {                                                     // galhos até os volumes de baixo
    const [x, y, z] = clumps[2 + i * 2], y0 = (0.4 + i * 0.07) * h;
    g.add(stick([0, y0, 0], [x * 0.8, Math.max(y - 0.02 * h, y0 + 0.05 * h), z * 0.8], rad(y0) * 0.55, bark, { rTop: rad(y0) * 0.25, seg: 8 }));
  }
  // frutas: jabuticaba nasce no tronco; as outras, na copa
  if (/jabuticab/.test(txt)) {
    for (let i = 0; i < 22; i++) {
      const y = (0.1 + rnd() * 0.42) * h, a = rnd() * TAU, r = rad(y) + tr * 0.06;
      g.add(ball(clamp(tr * 0.17, 0.012, 0.03), mat.basic('#2b1a33', 0.35), Math.cos(a) * r, y, Math.sin(a) * r, { seg: 8 }));
    }
  } else {
    const fruit = /laranj|tangerin|mexeric|caqui|fruta/.test(txt) ? '#e8892b' : /lim[ao]/.test(txt) ? '#cfd24a' : /mang/.test(txt) ? '#e2a23c'
      : /acerola|pitanga|maca|macie|roma|cereja|amora/.test(txt) ? '#c0322b' : /goiab/.test(txt) ? '#b9c66a' : null;
    if (fruit) for (let i = 0; i < 14; i++) {
      const [x, y, z, r] = clumps[2 + (i % 6)], a = rnd() * TAU, e = -0.5 + rnd() * 0.9;
      g.add(ball(clamp(0.014 * h, 0.02, 0.06), mat.basic(fruit, 0.5), x + Math.cos(a) * Math.cos(e) * r * 0.97, y + Math.sin(e) * r * 0.82, z + Math.sin(a) * Math.cos(e) * r * 0.97, { seg: 8 }));
    }
  }
  return g;
}

function planter(it) {
  const { w, d, h } = it, rnd = it.rnd, txt = hint(it);
  const kind = /horta|tempero|legume|verdura/.test(txt) ? 'horta' : /cerca viva|arbusto|buxinho|sebe|ficus|murta/.test(txt) ? 'cerca' : 'flores';
  const walls = /madeira|caixote|palete|deck/.test(txt) ? 'madeira' : /pedra/.test(txt) ? 'pedra' : /concreto|cimento/.test(txt) ? 'concreto' : 'tijolo';
  const color = it.color || { madeira: '#9a6b3f', pedra: '#b9b1a2', concreto: '#b4b2ac', tijolo: '#a5583c' }[walls];
  const wallM = { madeira: mat.wood(color), pedra: mat.stone(color), concreto: mat.basic(color, 0.9), tijolo: mat.brick(color) }[walls];
  const capM = { madeira: mat.wood(shade(color, 0.8)), pedra: mat.stone(shade(color, 1.08)), concreto: mat.basic(shade(color, 1.08), 0.9), tijolo: mat.brick(shade(color, 0.84)) }[walls];
  const hw = clamp(0.45 * h, 0.05, 0.5), t = clamp(0.1 * Math.min(w, d), 0.02, 0.1), capT = Math.min(0.025, hw * 0.12);   // mureta e sua espessura
  const g = grp();
  const ow = w - 0.008, od = d - 0.008;
  for (const s of [-1, 1]) {
    g.add(box(ow, hw - capT, t, wallM, 0, 0, s * (od / 2 - t / 2)));
    g.add(box(t, hw - capT, od - 2 * t, wallM, s * (ow / 2 - t / 2), 0, 0));
    g.add(box(w, capT, t + 0.004, capM, 0, hw - capT, s * (d / 2 - t / 2 - 0.002)));                  // fiada de cima
    g.add(box(t + 0.004, capT, d - 2 * t - 0.004, capM, s * (w / 2 - t / 2 - 0.002), hw - capT, 0));
  }
  const soilY = hw - Math.min(0.03, hw * 0.25), plain = walls === 'madeira', course = plain ? (hw - capT) / 2 : clamp(0.26 * hw, 0.05, 0.09);
  const joint = plain ? capM : mat.basic('#d9d0c1', 0.95);                           // juntas de argamassa (na madeira, o vão entre as tábuas)
  for (let y = course; y < soilY - 0.02; y += course) g.add(box(w - 0.004, plain ? 0.005 : 0.007, d - 0.004, joint, 0, y, 0));
  g.add(box(ow - 2 * t + 0.004, 0.02, od - 2 * t + 0.004, mat.floor('terra', '#5f4634'), 0, soilY - 0.02, 0));     // terra
  const iw = w - 2 * t, id = d - 2 * t, room = h - soilY, leaves = greens(it.color2 && kind !== 'flores' ? it.color2 : null);
  if (kind === 'cerca') {
    // cerca viva: um maciço aparado, com tufos por cima que quebram a linha reta
    const tufts = clamp(Math.round(iw / 0.24), 3, 14), tr = Math.min(id * 0.45, iw / tufts * 0.6, 0.2, room * 0.3), top = h - tr * 0.5;
    g.add(rbox(iw, top - soilY + 0.02, id, leaves[0], 0, soilY - 0.02, 0, Math.min(0.09, id * 0.3, room * 0.3)));
    for (let i = 0; i < tufts; i++) {
      const rx = tr * (1.05 + rnd() * 0.25), x = clamp(-iw / 2 + iw * (i + 0.5) / tufts, -iw / 2 + rx * 0.9, iw / 2 - rx * 0.9);
      g.add(blob(rx, tr * 0.75, Math.min(tr * 1.1, id * 0.48), leaves[1 + (i % 2)], x, top - tr * 0.25, (rnd() - 0.5) * (id - 2 * tr) * 0.6, 10));
    }
    return g;
  }
  const rows = id > 0.75 ? 2 : 1, count = clamp(Math.round(iw / 0.3), 2, rows > 1 ? 8 : 12), cr = Math.min(id / rows * 0.47, iw / count * 0.6, 0.3), tall = Math.floor(count / 2);
  const petals = ['#e86a8a', '#f2c84b', '#f4f1ea', '#b565c9', '#e8563a', '#7fa7d9'];
  for (let i = 0; i < count; i++) for (let j = 0; j < rows; j++) {
    const x = clamp(-iw / 2 + iw * (i + 0.5) / count + (rnd() - 0.5) * cr * 0.3, -iw / 2 + cr, iw / 2 - cr), z = rows === 1 ? (rnd() - 0.5) * Math.max(0, id - 2.2 * cr) : (j - 0.5) * id / 2;
    const spike = i === tall && j === 0;                                              // um pé mais alto, que chega à altura pedida
    if (kind === 'horta') {
      if (spike || (i + j) % 3 === 1) {
        // tomateiro: estaca, folhagem e tomates
        const top = spike ? h - 0.006 : soilY + room * (0.7 + rnd() * 0.2);
        g.add(rod([x, soilY - 0.01, z], [x, top, z], 0.007, mat.wood('#b08a5a')));
        for (const f of [0.3, 0.62]) g.add(blob(cr * 0.62, room * 0.2, cr * 0.62, leaves[f > 0.5 ? 2 : 0], x, lerp(soilY, top, f), z, 10));
        for (let n = 0; n < 3; n++) {
          const a = rnd() * TAU, ty = lerp(soilY, top, 0.25 + n * 0.2);
          g.add(ball(Math.min(0.026, cr * 0.2), mat.basic('#cf3526', 0.4), x + Math.cos(a) * cr * 0.55, ty, z + Math.sin(a) * cr * 0.55, { seg: 8 }));
        }
      } else if ((i + j) % 3 === 0) {
        // pé de alface: roseta clara com miolo
        g.add(blob(cr * 0.9, Math.min(room * 0.2, cr * 0.5), cr * 0.9, mat.leaf('#8cc152'), x, soilY + Math.min(room * 0.12, cr * 0.3), z, 10));
        g.add(blob(cr * 0.5, Math.min(room * 0.2, cr * 0.45), cr * 0.5, mat.leaf('#b5dc78'), x, soilY + Math.min(room * 0.2, cr * 0.45), z, 10));
      } else for (let n = 0; n < 5; n++) {                                           // cebolinha
        const a = n * TAU / 5, ch = room * (0.4 + rnd() * 0.25);
        g.add(cone(0.012, ch, leaves[1], x + Math.cos(a) * cr * 0.3, soilY - 0.01, z + Math.sin(a) * cr * 0.3, 6));
      }
      continue;
    }
    if (spike) {
      // lavanda: espigas finas com a ponta florida
      for (let n = 0; n < 6; n++) {
        const a = n * TAU / 6, lean = n ? cr * 0.55 : 0, top = n ? soilY + room * (0.72 + rnd() * 0.2) : h - 0.004, tip = [x + Math.cos(a) * lean, top, z + Math.sin(a) * lean];
        g.add(stick([x + Math.cos(a) * lean * 0.3, soilY - 0.01, z + Math.sin(a) * lean * 0.3], [tip[0], top - room * 0.2, tip[2]], 0.006, leaves[1], { rTop: 0.004, seg: 6 }));
        g.add(blob(0.016, room * 0.11, 0.016, mat.leaf('#8a6cc9'), tip[0], top - room * 0.11, tip[2], 8));
      }
      g.add(blob(cr * 0.6, room * 0.16, cr * 0.6, leaves[0], x, soilY + room * 0.1, z, 10));
      continue;
    }
    // moita florida: folhagem e flores espalhadas por cima
    const ch = room * (0.3 + rnd() * 0.12), midY = soilY + ch * 0.7, tone = mat.basic(petals[Math.floor(rnd() * petals.length)], 0.6);
    g.add(blob(cr * (0.85 + rnd() * 0.15), ch, cr * (0.85 + rnd() * 0.15), leaves[(i + j) % 3], x, midY, z, 12));
    for (let n = 0; n < (count * rows > 8 ? 3 : 4); n++) {
      const a = rnd() * TAU, e = 0.35 + rnd() * 0.9, fr = Math.min(0.035, cr * 0.2);
      g.add(ball(fr, tone, x + Math.cos(a) * Math.cos(e) * cr * 0.84, midY + Math.sin(e) * ch * 0.98, z + Math.sin(a) * Math.cos(e) * cr * 0.84, { seg: 8 }));
    }
  }
  return g;
}

export const BUILDERS = {
  carro: (it) => atLeast(it, 0.9, 2, 0.75, car),
  moto: (it) => atLeast(it, 0.4, 1, 0.55, motorbike),
  bicicleta: (it) => atLeast(it, 0.3, 0.85, 0.5, bicycle),
  churrasqueira: (it) => atLeast(it, 0.5, 0.35, 1, barbecue),
  mesa_externa: (it) => atLeast(it, 0.6, 0.6, 0.45, gardenTable),
  espreguicadeira: (it) => atLeast(it, 0.3, 0.9, 0.2, lounger),
  piscina: (it) => atLeast(it, 0.8, 0.8, 0.04, pool),
  arvore: (it) => atLeast(it, 0.4, 0.4, 0.8, tree),
  canteiro: (it) => atLeast(it, 0.4, 0.2, 0.2, planter),
  rede: (it) => atLeast(it, 0.4, 1.2, 0.4, hammock),
  casinha: (it) => atLeast(it, 0.3, 0.35, 0.3, doghouse),
  banco: (it) => atLeast(it, 0.5, 0.2, 0.4, bench),
};
