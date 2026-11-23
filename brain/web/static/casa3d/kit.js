/* Casa 3D — o kit: materiais, texturas procedurais e formas básicas.
 *
 * Tudo o que aparece na maquete (paredes, pisos e os ~95 móveis de furniture/) é montado com o que está aqui, para a casa
 * inteira ter o mesmo acabamento: os mesmos materiais (PBR, em cache), as mesmas sombras, os mesmos cantos arredondados.
 *
 * Convenções das formas: medidas em metros; `y` é sempre a BASE da peça (não o centro), então `box(1, 0.4, 1, m, 0, 0.5, 0)`
 * é uma caixa de 40 cm de altura apoiada a 50 cm do chão. Toda malha já sai com sombra ligada.
 *
 * Roda também no Node (o verificador dos móveis em tests/js/): sem `document`, as texturas simplesmente não são criadas.
 */
import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';

const HAS_DOM = typeof document !== 'undefined';
const MATERIALS = new Map();
const TEXTURES = new Map();

// ---------------------------------------------------------------------------------------------- cores
export function hex(color, fallback = '#b9b3a6') {
  return typeof color === 'string' && /^#[0-9a-f]{6}$/i.test(color) ? color.toLowerCase() : fallback;
}
/** Clareia (k > 1) ou escurece (k < 1) uma cor, mexendo só na luminosidade. */
export function shade(color, k) {
  const c = new THREE.Color(hex(color));
  const hsl = { h: 0, s: 0, l: 0 };
  c.getHSL(hsl);
  c.setHSL(hsl.h, hsl.s, Math.min(0.97, Math.max(0.02, hsl.l * k)));
  return `#${c.getHexString()}`;
}
export function mix(a, b, t) {
  return `#${new THREE.Color(hex(a)).lerp(new THREE.Color(hex(b)), t).getHexString()}`;
}
export function lightness(color) {
  const hsl = { h: 0, s: 0, l: 0 };
  new THREE.Color(hex(color)).getHSL(hsl);
  return hsl.l;
}

// ---------------------------------------------------------------------------------------------- acaso estável
/** Gerador pseudoaleatório a partir de um texto: o mesmo móvel (mesmo id) sai sempre igual. */
export function rng(seed = 'bip') {
  let h = 1779033703 ^ String(seed).length;
  for (let i = 0; i < String(seed).length; i++) {
    h = Math.imul(h ^ String(seed).charCodeAt(i), 3432918353);
    h = (h << 13) | (h >>> 19);
  }
  let a = h >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// ---------------------------------------------------------------------------------------------- texturas
function canvasTexture(key, size, draw, { srgb = true } = {}) {
  if (!HAS_DOM) return null;
  if (TEXTURES.has(key)) return TEXTURES.get(key);
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = size;
  draw(canvas.getContext('2d'), size, rng(key));
  const tex = new THREE.CanvasTexture(canvas);
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  tex.anisotropy = 8;
  if (srgb) tex.colorSpace = THREE.SRGBColorSpace;
  TEXTURES.set(key, tex);
  return tex;
}
const gray = (v, a = 1) => `rgba(${v},${v},${v},${a})`;

function speckle(ctx, s, r, n, lo, hi, alpha) {
  for (let i = 0; i < n; i++) {
    ctx.fillStyle = gray(Math.round(lo + r() * (hi - lo)), alpha);
    const d = 1 + r() * 2;
    ctx.fillRect(r() * s, r() * s, d, d);
  }
}

/** Texturas de detalhe em tons claros: a cor vem do material (`color`), a textura só dá o grão. */
const DETAIL = {
  grain: () => canvasTexture('grain', 512, (ctx, s, r) => {
    ctx.fillStyle = gray(238); ctx.fillRect(0, 0, s, s);
    for (let i = 0; i < 170; i++) {
      const y = r() * s, len = s * (0.3 + r() * 0.7), x = r() * s;
      ctx.strokeStyle = gray(Math.round(150 + r() * 80), 0.1 + r() * 0.22);
      ctx.lineWidth = 0.6 + r() * 1.8;
      ctx.beginPath(); ctx.moveTo(x, y);
      ctx.bezierCurveTo(x + len * 0.3, y + (r() - 0.5) * 6, x + len * 0.7, y + (r() - 0.5) * 6, x + len, y + (r() - 0.5) * 4);
      ctx.stroke();
    }
  }),
  weave: () => canvasTexture('weave', 256, (ctx, s, r) => {
    ctx.fillStyle = gray(232); ctx.fillRect(0, 0, s, s);
    for (let y = 0; y < s; y += 4) for (let x = 0; x < s; x += 4) {
      ctx.fillStyle = gray(Math.round(205 + r() * 50), 0.9);
      ctx.fillRect(x, y, 2 + ((x / 4 + y / 4) % 2) * 2, 2);
    }
    speckle(ctx, s, r, 900, 170, 255, 0.25);
  }),
  speck: () => canvasTexture('speck', 256, (ctx, s, r) => {
    ctx.fillStyle = gray(228); ctx.fillRect(0, 0, s, s);
    speckle(ctx, s, r, 2600, 90, 255, 0.55);
  }),
  plaster: () => canvasTexture('plaster', 256, (ctx, s, r) => {
    ctx.fillStyle = gray(246); ctx.fillRect(0, 0, s, s);
    speckle(ctx, s, r, 1800, 215, 255, 0.5);
  }),
};

function clouds(ctx, s, r, n, lo, hi, alpha) {
  for (let i = 0; i < n; i++) {
    const x = r() * s, y = r() * s, rad = s * (0.05 + r() * 0.16);
    const v = Math.round(lo + r() * (hi - lo));
    for (const [dx, dy] of [[0, 0], [s, 0], [-s, 0], [0, s], [0, -s]]) {  // repete nas bordas: a textura emenda sem costura
      const g = ctx.createRadialGradient(x + dx, y + dy, 0, x + dx, y + dy, rad);
      g.addColorStop(0, gray(v, alpha)); g.addColorStop(1, gray(v, 0));
      ctx.fillStyle = g; ctx.fillRect(x + dx - rad, y + dy - rad, rad * 2, rad * 2);
    }
  }
}

/** Uma tábua do assoalho: tom próprio (pouca diferença de uma para outra — a textura entra em sRGB, e no linear a
 *  diferença dobra), veios finos e ondulados ao comprido, às vezes o arco do miolo do tronco, e a emenda da ponta. A que
 *  passa da borda continua do outro lado: a textura emenda sem costura. */
function plank(ctx, x, y, len, rh, s, r) {
  const tone = Math.round(222 + r() * 28), arch = r() < 0.35, ax = 0.25 + r() * 0.5, aw = 0.15 + r() * 0.2;
  const grain = Array.from({ length: 16 }, () => [1 + r() * (rh - 2), (r() - 0.5) * 3, (r() - 0.5) * 2, Math.round(140 + r() * 80), 0.07 + r() * 0.13, 0.5 + r() * 1.3]);
  const draw = (ox) => {
    ctx.save();
    ctx.beginPath(); ctx.rect(ox, y, len, rh); ctx.clip();
    ctx.fillStyle = gray(tone); ctx.fillRect(ox, y, len, rh);
    for (const [dy, amp, end, v, a, lw] of grain) {
      const yy = y + dy;
      ctx.strokeStyle = gray(v, a); ctx.lineWidth = lw;
      ctx.beginPath(); ctx.moveTo(ox - 2, yy);
      ctx.bezierCurveTo(ox + len * 0.33, yy + amp, ox + len * 0.66, yy - amp, ox + len + 2, yy + end); ctx.stroke();
    }
    if (arch) {
      ctx.strokeStyle = gray(150, 0.12); ctx.lineWidth = 1;
      for (let k = 0; k < 4; k++) {
        ctx.beginPath(); ctx.ellipse(ox + len * ax, y + rh / 2, len * aw * (1 - k * 0.18), rh * (0.15 + k * 0.17), 0, 0, Math.PI * 2); ctx.stroke();
      }
    }
    ctx.restore();
    ctx.fillStyle = gray(110, 0.4); ctx.fillRect(ox + len - 1, y, 1.5, rh);
  };
  draw(x);
  if (x + len > s) draw(x - s);
}

/** Pisos: cada textura cobre `meters` metros de chão (o UV do piso é dado em metros). */
const FLOORS = {
  madeira: { meters: 2.4, draw(ctx, s, r) {
    const rows = 16, rh = s / rows;                                       // tábuas de 15 cm, de 0,7 a 1,7 m
    ctx.fillStyle = gray(236); ctx.fillRect(0, 0, s, s);
    for (let i = 0; i < rows; i++) {
      const start = r() * s;
      for (let x = start; x < start + s - 1;) {
        const len = Math.min(s * (0.3 + r() * 0.42), start + s - x);
        plank(ctx, x % s, i * rh, len, rh, s, r);
        x += len;
      }
      ctx.fillStyle = gray(110, 0.42); ctx.fillRect(0, i * rh, s, 1.4);
    }
  } },
  deck: { meters: 2.0, draw(ctx, s, r) {
    const rows = 14, rh = s / rows;
    for (let i = 0; i < rows; i++) {
      ctx.fillStyle = gray(Math.round(200 + r() * 48)); ctx.fillRect(0, i * rh, s, rh);
      for (let k = 0; k < 9; k++) { ctx.strokeStyle = gray(150, 0.16); const yy = i * rh + r() * rh; ctx.beginPath(); ctx.moveTo(0, yy); ctx.lineTo(s, yy); ctx.stroke(); }
      ctx.fillStyle = gray(40, 0.8); ctx.fillRect(0, i * rh, s, 4);
    }
  } },
  ceramica: { meters: 1.8, draw(ctx, s, r) { tiles(ctx, s, r, 4, 5, 150); } },
  porcelanato: { meters: 1.6, draw(ctx, s, r) { tiles(ctx, s, r, 2, 2.5, 176); clouds(ctx, s, r, 14, 225, 255, 0.2); } },
  marmore: { meters: 1.2, draw(ctx, s, r) {
    tiles(ctx, s, r, 2, 2, 186);
    for (let i = 0; i < 16; i++) {
      ctx.strokeStyle = gray(Math.round(120 + r() * 70), 0.22 + r() * 0.2); ctx.lineWidth = 0.6 + r() * 2.2;
      let x = r() * s, y = r() * s; ctx.beginPath(); ctx.moveTo(x, y);
      for (let k = 0; k < 6; k++) { x += (r() - 0.3) * s * 0.2; y += (r() - 0.5) * s * 0.16; ctx.lineTo(x, y); }
      ctx.stroke();
    }
  } },
  cimento: { meters: 3.0, draw(ctx, s, r) {
    ctx.fillStyle = gray(226); ctx.fillRect(0, 0, s, s);
    clouds(ctx, s, r, 60, 180, 255, 0.22); speckle(ctx, s, r, 3200, 150, 255, 0.3);
  } },
  pedra: { meters: 2.0, draw(ctx, s, r) {
    ctx.fillStyle = gray(120); ctx.fillRect(0, 0, s, s);
    const n = 5, c = s / n;
    for (let j = 0; j < n; j++) for (let i = -1; i < n; i++) {
      const x = i * c + (j % 2) * c * 0.5 + 4, y = j * c + 4;
      ctx.fillStyle = gray(Math.round(196 + r() * 55)); ctx.beginPath(); ctx.roundRect(x, y, c - 8, c - 8, 10); ctx.fill();
    }
    speckle(ctx, s, r, 2400, 150, 250, 0.3);
  } },
  grama: { meters: 2.0, draw(ctx, s, r) {
    ctx.fillStyle = gray(200); ctx.fillRect(0, 0, s, s);
    clouds(ctx, s, r, 40, 150, 250, 0.3);
    for (let i = 0; i < 5200; i++) {
      const x = r() * s, y = r() * s; ctx.strokeStyle = gray(Math.round(120 + r() * 135), 0.5); ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x + (r() - 0.5) * 5, y - 3 - r() * 6); ctx.stroke();
    }
  } },
  carpete: { meters: 1.0, draw(ctx, s, r) { ctx.fillStyle = gray(222); ctx.fillRect(0, 0, s, s); speckle(ctx, s, r, 9000, 150, 255, 0.5); } },
  terra: { meters: 2.0, draw(ctx, s, r) { ctx.fillStyle = gray(214); ctx.fillRect(0, 0, s, s); clouds(ctx, s, r, 50, 150, 250, 0.3); speckle(ctx, s, r, 5000, 110, 255, 0.4); } },
};
function tiles(ctx, s, r, n, grout, groutGray) {
  const c = s / n;
  ctx.fillStyle = gray(groutGray); ctx.fillRect(0, 0, s, s);
  for (let j = 0; j < n; j++) for (let i = 0; i < n; i++) {
    ctx.fillStyle = gray(Math.round(236 + r() * 18));
    ctx.fillRect(i * c + grout / 2, j * c + grout / 2, c - grout, c - grout);
  }
  speckle(ctx, s, r, 1200, 210, 255, 0.25);
}
export const FLOOR_COLORS = { madeira: '#b98d5f', deck: '#9a7350', porcelanato: '#d8d2c4', ceramica: '#cfcac0', marmore: '#e6e3dc', cimento: '#a9a8a3',
  pedra: '#cbc3b2', grama: '#6f9a55', carpete: '#9aa3ad', terra: '#9b7a58' };

// ---------------------------------------------------------------------------------------------- materiais
function cached(key, make) {
  if (!MATERIALS.has(key)) MATERIALS.set(key, make());
  return MATERIALS.get(key);
}
function standard(key, props) {
  return cached(key, () => new THREE.MeshStandardMaterial(props));
}
function detail(name, repeat) {
  const base = DETAIL[name]();
  if (!base) return null;
  const key = `${name}@${repeat}`;
  if (!TEXTURES.has(key)) { const t = base.clone(); t.repeat.set(repeat, repeat); t.needsUpdate = true; TEXTURES.set(key, t); }
  return TEXTURES.get(key);
}

export const mat = {
  /** Madeira (móveis): cor + veios. */
  wood: (color = '#a97c50', rough = 0.55) => standard(`wood:${hex(color)}:${rough}`, { color: shade(hex(color), 1.08), map: detail('grain', 1), roughness: rough, metalness: 0 }),
  /** Laca / MDF pintado / laminado liso (armários, portas). */
  paint: (color = '#ebe7de', rough = 0.45) => standard(`paint:${hex(color)}:${rough}`, { color: hex(color), roughness: rough, metalness: 0 }),
  /** Tecido (sofás, colchas, cortinas, tapetes). */
  fabric: (color = '#8d9299') => standard(`fabric:${hex(color)}`, { color: shade(hex(color), 1.06), map: detail('weave', 3), bumpMap: detail('weave', 3), bumpScale: 0.6, roughness: 0.96, metalness: 0 }),
  leather: (color = '#5a3d2b') => standard(`leather:${hex(color)}`, { color: hex(color), roughness: 0.5, metalness: 0.02 }),
  /** Metal pintado ou escovado (eletrodomésticos, pés, estruturas). Metálico só em parte: o reflexo do ambiente da cena é
   *  fraco de dia (ele também clareia tudo), e o inox metálico de todo saía cinza-chumbo, com cara de plástico escuro. */
  metal: (color = '#b9bcc0', rough = 0.35) => standard(`metal:${hex(color)}:${rough}`, { color: shade(hex(color), 1.06), roughness: rough, metalness: 0.6 }),
  chrome: () => standard('chrome', { color: '#e3e6ea', roughness: 0.12, metalness: 1 }),
  plastic: (color = '#e9e6de', rough = 0.5) => standard(`plastic:${hex(color)}:${rough}`, { color: hex(color), roughness: rough, metalness: 0 }),
  /** Louça (vaso, pia, banheira): branca e brilhante. */
  ceramic: (color = '#f6f5f1') => standard(`ceramic:${hex(color)}`, { color: hex(color), roughness: 0.16, metalness: 0.02 }),
  /** Granito / mármore de bancada: cor + pintinhas. */
  stone: (color = '#3c3f44') => standard(`stone:${hex(color)}`, { color: shade(hex(color), 1.1), map: detail('speck', 2), roughness: 0.28, metalness: 0.05 }),
  brick: (color = '#a5583c') => standard(`brick:${hex(color)}`, { color: shade(hex(color), 1.08), map: detail('speck', 3), roughness: 0.9, metalness: 0 }),
  glass: (tint = '#cfe3ea', opacity = 0.26) => cached(`glass:${hex(tint)}:${opacity}`, () => new THREE.MeshStandardMaterial({
    color: hex(tint), roughness: 0.04, metalness: 0, transparent: true, opacity, depthWrite: false, envMapIntensity: 1.6 })),
  mirror: () => standard('mirror', { color: '#dfe7ec', roughness: 0.03, metalness: 1, envMapIntensity: 1.4 }),
  /** Tela de TV / monitor desligada (o visualizador acende à noite: userData.glow). */
  screen: () => cached('screen', () => {
    // à noite a tela acesa é um brilho azulado discreto: forte, ela vira uma placa azul chapada no meio da sala
    const m = new THREE.MeshStandardMaterial({ color: '#0c0e12', roughness: 0.18, metalness: 0.35, emissive: '#2d4466', emissiveIntensity: 0 });
    m.userData.glow = 0.2; m.userData.nightOnly = true; return m;
  }),
  /** Coisa que acende (cúpula de abajur, lâmpada, chama). `power` = brilho relativo. */
  glow: (color = '#ffe2a8', power = 1) => cached(`glow:${hex(color)}:${power}`, () => {
    const m = new THREE.MeshStandardMaterial({ color: hex(color), roughness: 0.6, metalness: 0, emissive: hex(color), emissiveIntensity: 0.12 * power });
    m.userData.glow = power; return m;
  }),
  leaf: (color = '#4f8a4b') => standard(`leaf:${hex(color)}`, { color: hex(color), roughness: 0.82, metalness: 0, side: THREE.DoubleSide }),
  terracotta: (color = '#b9603f') => standard(`terracotta:${hex(color)}`, { color: hex(color), roughness: 0.85, metalness: 0 }),
  rubber: (color = '#1d1e20') => standard(`rubber:${hex(color)}`, { color: hex(color), roughness: 0.9, metalness: 0 }),
  water: (color = '#4fb3d9') => cached(`water:${hex(color)}`, () => new THREE.MeshStandardMaterial({ color: hex(color), roughness: 0.08, metalness: 0.1, transparent: true, opacity: 0.78 })),
  /** Qualquer outro acabamento liso. */
  basic: (color = '#b9b3a6', rough = 0.7, metal = 0) => standard(`basic:${hex(color)}:${rough}:${metal}`, { color: hex(color), roughness: rough, metalness: metal }),

  // --- arquitetura (house.js)
  wall: (color = '#f1ede4') => standard(`wall:${hex(color)}`, { color: hex(color), map: detail('plaster', 4), roughness: 0.93, metalness: 0 }),
  ceiling: (color = '#fbfaf7') => standard(`ceiling:${hex(color)}`, { color: hex(color), roughness: 0.95, metalness: 0 }),
  /** Topo cortado das paredes (o "miolo" escuro de maquete). */
  cap: (color = '#3b3d42') => standard(`cap:${hex(color)}`, { color: hex(color), roughness: 0.8, metalness: 0 }),
  /** Piso de um cômodo. O UV da malha deve estar em METROS; a textura repete sozinha no tamanho certo. */
  floor(material = 'ceramica', color = null) {
    const kind = FLOORS[material] ? material : 'ceramica';
    const tint = hex(color, FLOOR_COLORS[kind]);
    return cached(`floor:${kind}:${tint}`, () => {
      const spec = FLOORS[kind];
      const tex = canvasTexture(`floor:${kind}`, 1024, spec.draw);
      let map = null;
      if (tex) { map = tex.clone(); map.repeat.set(1 / spec.meters, 1 / spec.meters); map.needsUpdate = true; }
      const glossy = { porcelanato: 0.3, marmore: 0.2, ceramica: 0.42, madeira: 0.5, deck: 0.7 }[kind] ?? 0.92;
      return new THREE.MeshStandardMaterial({ color: shade(tint, 1.1), map, bumpMap: map, bumpScale: kind === 'grama' ? 1.2 : 0.35, roughness: glossy, metalness: 0 });
    });
  },
};

/** Acende ou apaga tudo que brilha (abajures, telas…): 0 = dia, 1 = noite. */
export function setGlow(level) {
  for (const m of MATERIALS.values()) {
    if (m.userData.glow === undefined) continue;
    const base = m.userData.nightOnly ? 0 : 0.12;
    m.emissiveIntensity = m.userData.glow * (base + level * 1.9);
  }
}
export function disposeKit() {
  for (const m of MATERIALS.values()) m.dispose();
  for (const t of TEXTURES.values()) t.dispose();
  MATERIALS.clear(); TEXTURES.clear();
}

// ---------------------------------------------------------------------------------------------- formas
export function shadow(mesh, cast = true) {
  mesh.castShadow = cast && !(mesh.material && mesh.material.transparent);
  mesh.receiveShadow = true;
  return mesh;
}
/** Caixa de cantos vivos. */
export function box(w, h, d, material, x = 0, y = 0, z = 0) {
  const m = new THREE.Mesh(new THREE.BoxGeometry(Math.max(1e-3, w), Math.max(1e-3, h), Math.max(1e-3, d)), material);
  m.position.set(x, y + h / 2, z);
  return shadow(m);
}
/** Caixa de cantos arredondados (o padrão para móveis: estofados, tampos, eletrodomésticos). */
export function rbox(w, h, d, material, x = 0, y = 0, z = 0, r = 0.02) {
  w = Math.max(2e-3, w); h = Math.max(2e-3, h); d = Math.max(2e-3, d);
  const radius = Math.max(5e-4, Math.min(r, w / 2 - 5e-4, h / 2 - 5e-4, d / 2 - 5e-4));
  const m = new THREE.Mesh(new RoundedBoxGeometry(w, h, d, 3, radius), material);
  m.position.set(x, y + h / 2, z);
  return shadow(m);
}
/** Cilindro em pé (`o.rTop` para tronco de cone, `o.seg` lados, `o.open` sem tampas). */
export function cyl(r, h, material, x = 0, y = 0, z = 0, o = {}) {
  const m = new THREE.Mesh(new THREE.CylinderGeometry(o.rTop ?? r, r, Math.max(1e-3, h), o.seg ?? 28, 1, !!o.open), material);
  m.position.set(x, y + h / 2, z);
  return shadow(m);
}
/** Esfera (ou elipsoide, com `o.sx/sy/sz`); aqui `y` é o CENTRO. */
export function ball(r, material, x = 0, y = 0, z = 0, o = {}) {
  const m = new THREE.Mesh(new THREE.SphereGeometry(r, o.seg ?? 24, o.seg ? Math.max(8, o.seg / 2) : 16), material);
  m.position.set(x, y, z);
  m.scale.set(o.sx ?? 1, o.sy ?? 1, o.sz ?? 1);
  return shadow(m);
}
export function cone(r, h, material, x = 0, y = 0, z = 0, seg = 24) {
  const m = new THREE.Mesh(new THREE.ConeGeometry(r, h, seg), material);
  m.position.set(x, y + h / 2, z);
  return shadow(m);
}
/** Anel deitado (rodas, aros); `y` é o centro. `o.upright` deixa o anel em pé, de frente para +Z. */
export function torus(R, r, material, x = 0, y = 0, z = 0, o = {}) {
  const m = new THREE.Mesh(new THREE.TorusGeometry(R, r, 12, o.seg ?? 32), material);
  if (!o.upright) m.rotation.x = Math.PI / 2;
  m.position.set(x, y, z);
  return shadow(m);
}
/** Tubo ao longo de pontos [[x, y, z], …] (estruturas de metal, torneiras, hastes). */
export function tube(points, radius, material, o = {}) {
  const curve = new THREE.CatmullRomCurve3(points.map((p) => new THREE.Vector3(p[0], p[1], p[2])), !!o.closed, 'catmullrom', o.tension ?? 0.15);
  return shadow(new THREE.Mesh(new THREE.TubeGeometry(curve, o.seg ?? Math.max(8, points.length * 8), radius, 10, !!o.closed), material));
}
/** Sólido de revolução: `profile` = [[raio, altura], …] de baixo para cima (vasos, cúpulas, pés torneados). */
export function lathe(profile, material, x = 0, y = 0, z = 0, seg = 32) {
  const m = new THREE.Mesh(new THREE.LatheGeometry(profile.map((p) => new THREE.Vector2(Math.max(1e-4, p[0]), p[1])), seg), material);
  m.position.set(x, y, z);
  return shadow(m);
}
/** Perfil 2D [[x, y], …] (no plano X‑Y) estendido `depth` no eixo Z, centrado em Z (telhados, laterais com recorte). */
export function extrude(points, depth, material, x = 0, y = 0, z = 0) {
  const shape = new THREE.Shape(points.map((p) => new THREE.Vector2(p[0], p[1])));
  const geo = new THREE.ExtrudeGeometry(shape, { depth, bevelEnabled: false });
  geo.translate(0, 0, -depth / 2);
  const m = new THREE.Mesh(geo, material);
  m.position.set(x, y, z);
  return shadow(m);
}
/** Placa fina deitada (tampo, tapete): atalho de `rbox` com raio pequeno. */
export function slab(w, d, thickness, material, x = 0, y = 0, z = 0, r = 0.008) {
  return rbox(w, thickness, d, material, x, y, z, r);
}
export function grp(...children) {
  const g = new THREE.Group();
  for (const c of children.flat()) if (c) g.add(c);
  return g;
}
/** Posiciona (e gira em Y, em radianos) um objeto e o devolve. */
export function at(obj, x = 0, y = 0, z = 0, ry = 0) {
  obj.position.set(x, y, z);
  if (ry) obj.rotation.y = ry;
  return obj;
}
/** Quatro pés nos cantos de um retângulo w × d. `o.square` pés quadrados; `o.inset` recuo da borda. */
export function legs(w, d, h, material, o = {}) {
  const inset = o.inset ?? 0.04, r = o.r ?? 0.02, g = new THREE.Group();
  for (const sx of [-1, 1]) for (const sz of [-1, 1]) {
    const x = sx * (w / 2 - inset - r), z = sz * (d / 2 - inset - r);
    g.add(o.square ? box(r * 2, h, r * 2, material, x, o.y ?? 0, z) : cyl(r, h, material, x, o.y ?? 0, z, { rTop: o.rTop ?? r, seg: 14 }));
  }
  return g;
}
/** Marca um objeto para o visualizador (ex.: `tag(mesh, 'lamp')` → ganha uma luz de verdade à noite). */
export function tag(obj, key, value = true) {
  obj.userData[key] = value;
  return obj;
}
export { THREE };
