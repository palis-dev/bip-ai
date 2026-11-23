/* Casa 3D — o palco da maquete: céu, chão do entorno, sol, luz ambiente, as lâmpadas da noite e o pós-processamento.
 *
 * Três horários (TIMES): cada um define o degradê do céu, a cor do terreno, o sol (ou a lua), a luz do céu, a exposição e o
 * quanto as coisas que acendem brilham. As cores do céu são dadas como devem aparecer NA TELA: o céu passa pelo mesmo
 * mapeamento de tons da cena (nos dois caminhos de desenho), então guardamos o valor que o mapeamento leva até a cor pedida.
 */
import * as THREE from 'three';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
import { GTAOPass } from 'three/addons/postprocessing/GTAOPass.js';
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js';
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
import { setGlow } from './kit.js';

const DEG = Math.PI / 180;
const UP = new THREE.Vector3(0, 1, 0);

/* `sky`: paradas [altura, cor] do nadir (0) ao zênite (1), com o horizonte em 0,5. `sun.azimuth` é medido a partir da frente
 * da casa (positivo = para o lado em que a câmera começa), para a vista inicial pegar sempre a luz bonita. `indoors`
 * multiplica a exposição no modo caminhar, quando os tetos tapam o sol; `fill` reforça a luz do céu lá dentro e `bounce` é a
 * cor que vem de baixo (a luz rebatida no piso e nas paredes, que é o que deixa o teto claro).
 *
 * O terreno é a "mesa" da maquete: um tom claro e neutro (não um gramado), para a casa e os jardins dela se destacarem; o
 * nadir do céu é a cor em que ele chega, já iluminado, lá na borda em que some. À tarde a luz é dourada e a sombra fica com
 * o azul do céu; à noite o luar deixa ver o terreno e a sombra da casa, e quem brilha são as janelas. */
export const TIMES = {
  dia: {
    sky: [[0, '#e6e1d6'], [0.4, '#ebe8e1'], [0.5, '#f6f7f6'], [0.55, '#e4eff8'], [0.66, '#c2dcf3'], [1, '#86b8e8']],
    ground: '#cdcbc4',
    sun: { color: '#fff2de', intensity: 2.5, azimuth: -44 * DEG, elevation: 54 * DEG, radius: 3 },
    hemi: { sky: '#dce8f7', ground: '#c9bca6', intensity: 0.7 },
    env: 0.38, exposure: 1, indoors: 1.42, fill: 1.6, bounce: '#eadccb', glow: 0, lamps: 0,
  },
  tarde: {
    sky: [[0, '#d9c8b2'], [0.4, '#e4d6c4'], [0.5, '#f8e9d2'], [0.54, '#f6d9b4'], [0.62, '#e9c3a4'], [0.76, '#bfb3c6'], [1, '#7f93bf']],
    ground: '#d3ccbe',
    sun: { color: '#ffca90', intensity: 2.7, azimuth: 66 * DEG, elevation: 21 * DEG, radius: 4 },
    hemi: { sky: '#ccd2e0', ground: '#b9a58e', intensity: 0.6 },
    env: 0.3, exposure: 1, indoors: 1.35, fill: 1.5, bounce: '#e4cdb2', glow: 0.3, lamps: 0,
  },
  noite: {
    sky: [[0, '#161f30'], [0.4, '#1a2438'], [0.5, '#24334f'], [0.6, '#1a2842'], [1, '#0a1020']],
    ground: '#3b4658',
    sun: { color: '#a9c2f2', intensity: 0.55, azimuth: -60 * DEG, elevation: 50 * DEG, radius: 4 },
    hemi: { sky: '#43557a', ground: '#1e2330', intensity: 0.62 },
    env: 0.07, exposure: 1, indoors: 1, fill: 1, glow: 1, lamps: 1,
  },
};
export const TIME_NAMES = Object.keys(TIMES);

const LAMP_CD = 5.2;       // candelas de uma luminária "normal" (lamp.power = 1)
const LAMP_REACH = 7.5;    // alcance, em metros
const AO_BLEND = 0.85;     // força da oclusão ambiente no quadro refinado

// ---------------------------------------------------------------------------------------------- céu
const SKY_ROWS = 256;

/** O valor de cena que o NeutralToneMapping (com exposição 1) leva até a cor de tela `c` (linear). */
function beforeNeutral(c) {
  const S = 0.76, D = 0.24, K = 0.15;
  let [r, g, b] = c;
  const peak = Math.min(0.995, Math.max(r, g, b));
  if (peak >= S) {                                                             // desfaz a compressão dos claros
    const scene = (D * D) / (1 - peak) - D + S, mix = 1 - 1 / (K * (scene - peak) + 1);
    const undo = (v) => Math.max(0, ((v - peak * mix) / (1 - mix)) * (scene / peak));
    r = undo(r); g = undo(g); b = undo(b);
  }
  const low = Math.min(r, g, b), offset = low >= 0.04 ? 0.04 : Math.max(0, 0.4 * Math.sqrt(Math.max(0, low)) - low);
  return [r + offset, g + offset, b + offset];
}

class Sky {
  constructor() {
    this.data = new Uint16Array(SKY_ROWS * 2 * 4);
    this.texture = new THREE.DataTexture(this.data, 2, SKY_ROWS, THREE.RGBAFormat, THREE.HalfFloatType);
    this.texture.colorSpace = THREE.LinearSRGBColorSpace;      // linear: o fundo entra no mapeamento de tons como o resto da cena
    this.texture.magFilter = this.texture.minFilter = THREE.LinearFilter;
    this.texture.wrapS = this.texture.wrapT = THREE.ClampToEdgeWrapping;
    this.texture.generateMipmaps = false;
    this._dir = new THREE.Vector3();
  }

  paint(stops) {
    const color = new THREE.Color(), a = { r: 0, g: 0, b: 0 }, b = { r: 0, g: 0, b: 0 }, one = THREE.DataUtils.toHalfFloat(1);
    const { lerp, smoothstep } = THREE.MathUtils;
    for (let row = 0; row < SKY_ROWS; row++) {
      const v = row / (SKY_ROWS - 1);
      let i = 0;
      while (i < stops.length - 2 && v > stops[i + 1][0]) i++;
      const [v0, c0] = stops[i], [v1, c1] = stops[i + 1], t = smoothstep(v, v0, v1);
      color.set(c0).getRGB(a, THREE.SRGBColorSpace);                           // mistura no espaço da tela, que é o que o olho vê
      color.set(c1).getRGB(b, THREE.SRGBColorSpace);
      color.setRGB(lerp(a.r, b.r, t), lerp(a.g, b.g, t), lerp(a.b, b.b, t), THREE.SRGBColorSpace);
      const rgb = beforeNeutral([color.r, color.g, color.b]);
      for (let col = 0; col < 2; col++) {
        const o = (row * 2 + col) * 4;
        this.data[o] = THREE.DataUtils.toHalfFloat(rgb[0]); this.data[o + 1] = THREE.DataUtils.toHalfFloat(rgb[1]);
        this.data[o + 2] = THREE.DataUtils.toHalfFloat(rgb[2]); this.data[o + 3] = one;
      }
    }
    this.texture.needsUpdate = true;
  }

  /** Encaixa o degradê na câmera: o horizonte do céu fica onde o horizonte de verdade aparece na tela. */
  aim(camera) {
    camera.getWorldDirection(this._dir);
    const pitch = Math.asin(THREE.MathUtils.clamp(this._dir.y, -1, 1));
    const fov = camera.isPerspectiveCamera ? camera.fov * DEG : 0;
    this.texture.repeat.set(1, fov / Math.PI);
    this.texture.offset.set(0, 0.5 + (pitch - fov / 2) / Math.PI);
  }

  dispose() { this.texture.dispose(); }
}

// ---------------------------------------------------------------------------------------------- o palco
export class Stage {
  /** `opts`: { shadowSize, lamps (quantas luzes de verdade à noite) } */
  constructor(renderer, scene, opts = {}) {
    this.renderer = renderer;
    this.scene = scene;
    this.time = 'dia';
    this.indoors = false;
    this.frontAngle = 0;                                                       // para onde a frente da casa olha (0 = sul, +Z)
    this.box = { minX: -4, maxX: 4, minZ: -4, maxZ: 4, maxY: 2.7 };

    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFShadowMap;                              // na r187 o PCF já é suave (o PCFSoft saiu)
    renderer.shadowMap.autoUpdate = false;                                     // quem muda a cena avisa (needsUpdate): girar a câmera não refaz a sombra
    renderer.toneMapping = THREE.NeutralToneMapping;                           // o que mantém as cores dos móveis mais fiéis
    renderer.outputColorSpace = THREE.SRGBColorSpace;

    const pmrem = new THREE.PMREMGenerator(renderer), room = new RoomEnvironment();
    this.envTarget = pmrem.fromScene(room, 0.04);                              // reflexos suaves em metal, vidro e louça
    room.dispose(); pmrem.dispose();
    scene.environment = this.envTarget.texture;

    this.sky = new Sky();
    scene.background = this.sky.texture;

    this.hemi = new THREE.HemisphereLight(0xffffff, 0x888888, 0.7);
    this.sun = new THREE.DirectionalLight(0xffffff, 2.5);
    this.sun.castShadow = true;
    const size = Math.min(opts.shadowSize || 4096, renderer.capabilities.maxTextureSize);
    this.sun.shadow.mapSize.set(size, size);
    this.sun.shadow.normalBias = 0.02;
    scene.add(this.hemi, this.sun, this.sun.target);

    // o terreno: um disco grande que recebe sombra e some nas bordas — a casa pousada numa mesa, sem linha de horizonte
    const geo = new THREE.CircleGeometry(1, 96);
    geo.rotateX(-Math.PI / 2);
    this.groundFade = fadeTexture();
    this.ground = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ color: TIMES.dia.ground, roughness: 1, metalness: 0, transparent: true, alphaMap: this.groundFade }));
    this.ground.receiveShadow = true;
    this.ground.renderOrder = -1;                                              // antes de vidros e água, que ficam sempre por cima dele
    this.ground.userData.aoKeep = true;                                        // é transparente só na borda: continua valendo para a oclusão
    this.ground.name = 'terreno';
    scene.add(this.ground);

    // as luzes de verdade da noite: um conjunto fixo que troca de lâmpada (mudar a QUANTIDADE de luzes recompila os materiais)
    this.lampGroup = new THREE.Group();
    this.lampGroup.visible = false;
    this.slots = [];
    for (let i = 0; i < (opts.lamps || 14); i++) {
      const light = new THREE.PointLight(0xffdcae, 0, LAMP_REACH, 2);
      this.lampGroup.add(light);
      this.slots.push({ light, key: null });
    }
    scene.add(this.lampGroup);
    this.lamps = new Map();

    this.fit(this.box, 0);
    this.setTime('dia');
  }

  /** Ajusta o palco ao tamanho da casa: terreno, alvo do sol e a câmera da sombra. */
  fit(box, frontAngle = this.frontAngle) {
    this.box = { ...box };
    this.frontAngle = frontAngle;
    const cx = (box.minX + box.maxX) / 2, cz = (box.minZ + box.maxZ) / 2, diag = Math.hypot(box.maxX - box.minX, box.maxZ - box.minZ);
    const radius = Math.max(45, diag * 3);
    this.ground.position.set(cx, -0.05, cz);                                   // logo abaixo dos pisos externos (−0,03)
    this.ground.scale.set(radius, 1, radius);
    this._aimSun();
  }

  _aimSun() {
    const { sun, box } = this, p = TIMES[this.time].sun;
    const a = this.frontAngle + p.azimuth, ce = Math.cos(p.elevation);
    const dir = new THREE.Vector3(Math.sin(a) * ce, Math.sin(p.elevation), Math.cos(a) * ce);    // do centro da casa para o sol
    const center = new THREE.Vector3((box.minX + box.maxX) / 2, 0, (box.minZ + box.maxZ) / 2);
    const reach = Math.hypot(box.maxX - box.minX, box.maxZ - box.minZ) / 2 + box.maxY + 10;
    sun.position.copy(center).addScaledVector(dir, reach * 1.5);
    sun.target.position.copy(center);
    sun.target.updateMatrixWorld();
    // A câmera da sombra é a caixa da casa vista do sol. O que recebe sombra fica "atrás" de quem a faz na direção da luz,
    // então em largura e altura a caixa já basta; só a profundidade precisa ir até onde a sombra do ponto mais alto cai no chão.
    const xAxis = new THREE.Vector3().crossVectors(UP, dir).normalize(), yAxis = new THREE.Vector3().crossVectors(dir, xAxis), v = new THREE.Vector3();
    let left = Infinity, right = -Infinity, bottom = Infinity, top = -Infinity, near = Infinity, far = -Infinity;
    const pad = 1.5;
    for (const x of [box.minX - pad, box.maxX + pad]) for (const z of [box.minZ - pad, box.maxZ + pad]) for (const y of [-0.1, box.maxY + 0.4]) {
      v.set(x, y, z).sub(sun.position);
      const px = v.dot(xAxis), py = v.dot(yAxis), depth = -v.dot(dir);
      left = Math.min(left, px); right = Math.max(right, px); bottom = Math.min(bottom, py); top = Math.max(top, py);
      near = Math.min(near, depth); far = Math.max(far, depth + Math.max(0, y) / dir.y);
    }
    const cam = sun.shadow.camera;
    cam.left = left; cam.right = right; cam.bottom = bottom; cam.top = top;
    cam.near = Math.max(0.5, near - 2); cam.far = far + 2;
    cam.updateProjectionMatrix();
    sun.shadow.bias = -0.012 / (cam.far - cam.near);                           // ~1 cm de folga: sem "acne" e sem descolar a sombra de paredes finas
    sun.shadow.radius = p.radius;
    this.renderer.shadowMap.needsUpdate = true;
  }

  setTime(name, indoors = this.indoors) {
    const p = TIMES[name] || TIMES.dia;
    this.time = TIMES[name] ? name : 'dia';
    this.indoors = !!indoors;
    this.renderer.toneMappingExposure = p.exposure * (this.indoors ? p.indoors : 1);
    this.scene.backgroundIntensity = 1 / this.renderer.toneMappingExposure;   // o céu não clareia nem escurece com a exposição
    this.scene.environmentIntensity = p.env;
    this.sun.color.set(p.sun.color); this.sun.intensity = p.sun.intensity;
    this.hemi.color.set(p.hemi.sky); this.hemi.groundColor.set(this.indoors && p.bounce ? p.bounce : p.hemi.ground);
    this.hemi.intensity = p.hemi.intensity * (this.indoors ? p.fill || 1 : 1);
    this.ground.material.color.set(p.ground);
    this.sky.paint(p.sky);
    setGlow(p.glow);
    this.lampGroup.visible = p.lamps > 0;
    this._aimSun();
    this._applyLamps();
  }

  /** Dentro de casa (modo caminhar, tetos ligados) o sol não entra: a exposição sobe como o olho faria. */
  setIndoors(on) { if (!!on !== this.indoors) this.setTime(this.time, on); }

  get night() { return TIMES[this.time].lamps > 0; }

  /** As lâmpadas da cena: [{ key, position: Vector3 (mundo), color, power }]. `focus`: perto de onde acender as que couberem. */
  setLamps(lamps, focus) {
    this.lamps = new Map(lamps.map((l) => [l.key, l]));
    this.assignLamps(focus);
  }

  assignLamps(focus) {
    const want = [...this.lamps.values()];
    if (focus) want.sort((a, b) => a.position.distanceToSquared(focus) / (a.power || 1) - b.position.distanceToSquared(focus) / (b.power || 1));
    want.length = Math.min(want.length, this.slots.length);
    const keys = new Set(want.map((l) => l.key));
    for (const s of this.slots) if (s.key !== null && !keys.has(s.key)) s.key = null;       // quem continua aceso não troca de luz: nada pisca
    const lit = new Set(this.slots.map((s) => s.key)), free = this.slots.filter((s) => s.key === null);
    for (const l of want) if (!lit.has(l.key)) free.shift().key = l.key;
    this._applyLamps();
  }

  _applyLamps() {
    const level = TIMES[this.time].lamps;
    for (const s of this.slots) {
      const lamp = s.key !== null ? this.lamps.get(s.key) : null;
      if (!lamp || !level) { s.light.intensity = 0; continue; }
      s.light.position.copy(lamp.position);
      s.light.color.copy(lamp.color);
      s.light.intensity = LAMP_CD * (lamp.power || 1) * level;
    }
  }

  /** Antes de cada quadro. */
  frame(camera) { this.sky.aim(camera); }

  dispose() {
    this.scene.remove(this.hemi, this.sun, this.sun.target, this.ground, this.lampGroup);
    this.scene.environment = null; this.scene.background = null;
    this.envTarget.dispose(); this.sky.dispose();
    this.ground.geometry.dispose(); this.ground.material.dispose(); this.groundFade.dispose();
    if (this.sun.shadow.map) this.sun.shadow.map.dispose();
    this.sun.dispose();
    setGlow(0);
  }
}

function fadeTexture() {
  const size = 256, canvas = document.createElement('canvas');
  canvas.width = canvas.height = size;
  const ctx = canvas.getContext('2d'), g = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
  for (let i = 0; i <= 16; i++) {                                              // cheio até 30% do raio, depois some devagar
    const t = i / 16, a = 1 - THREE.MathUtils.smootherstep(t, 0.3, 0.97), v = Math.round(a * 255);
    g.addColorStop(t, `rgb(${v},${v},${v})`);
  }
  ctx.fillStyle = '#000'; ctx.fillRect(0, 0, size, size);
  ctx.fillStyle = g; ctx.fillRect(0, 0, size, size);
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.NoColorSpace;
  return tex;
}

// ---------------------------------------------------------------------------------------------- pós-processamento
/** A oclusão ambiente redesenha a cena com um material opaco para ler normais e profundidade; vidro e água virariam
 *  paredes e sujariam o resultado (o canto escuro "atrás" do vidro). Ficam de fora desse passe. */
class MaquetteAO extends GTAOPass {
  /** Em tela densa (2×) a oclusão sai na resolução da página: é sombra difusa, não precisa de cada pixel físico. */
  setSize(width, height) {
    const k = this.resScale || 1;
    super.setSize(Math.max(1, Math.round(width * k)), Math.max(1, Math.round(height * k)));
  }

  _overrideVisibility() {
    const cache = this._visibilityCache;
    this.scene.traverse((o) => {
      if (!o.visible) return;
      const hide = o.isPoints || o.isLine || o.isSprite || (o.isMesh && !o.userData.aoKeep && seeThrough(o.material));
      if (hide) { o.visible = false; cache.push(o); }
    });
  }
}
const seeThrough = (m) => (Array.isArray(m) ? m.some((x) => x && x.transparent) : !!m && m.transparent === true);

/** O desenho de qualidade alta: cena (com MSAA) → oclusão ambiente → mapeamento de tons. Lança se a placa não der conta. */
export class Post {
  static supported(renderer) {
    return renderer.capabilities.isWebGL2 !== false && (renderer.extensions.has('EXT_color_buffer_float') || renderer.extensions.has('EXT_color_buffer_half_float'));
  }

  constructor(renderer, scene, camera) {
    if (!Post.supported(renderer)) throw new Error('sem suporte a alvos de desenho em ponto flutuante');
    this.renderer = renderer;
    // Dois alvos: a cena é sempre desenhada no que tem MSAA (render() põe os dois no lugar a cada quadro); o outro, simples,
    // recebe a oclusão. Sem isso o compositor alternaria os dois e ambos precisariam de MSAA — o dobro de memória de vídeo.
    this.composer = new EffectComposer(renderer, new THREE.WebGLRenderTarget(1, 1, { type: THREE.HalfFloatType, depthBuffer: false }));
    this.composer.renderTarget2.dispose();
    this.composer.renderTarget2 = new THREE.WebGLRenderTarget(1, 1, { type: THREE.HalfFloatType, samples: Math.min(4, renderer.capabilities.maxSamples) });
    this.pass = new RenderPass(scene, camera);
    this.ao = new MaquetteAO(scene, camera, 1, 1);
    // casa de 10–20 m vista de 15–30 m: raio de ~40 cm pega os cantos das paredes e o pé dos móveis sem fazer halo (mais
    // forte que isso, a oclusão vira mancha granulada nas superfícies brancas)
    this.ao.updateGtaoMaterial({ radius: 0.42, distanceExponent: 1.2, thickness: 0.9, distanceFallOff: 1, scale: 1.15, samples: 16, screenSpaceRadius: false });
    this.ao.updatePdMaterial({ lumaPhi: 10, depthPhi: 2, normalPhi: 3, radius: 6, radiusExponent: 1.4, rings: 2, samples: 16 });
    this.ao.blendIntensity = AO_BLEND;
    this.output = new OutputPass();
    this.composer.addPass(this.pass);
    this.composer.addPass(this.ao);
    this.composer.addPass(this.output);
  }

  /** O alvo em que a cena é desenhada (com MSAA): os programas da cena valem para ele, não para a tela. */
  get target() { return this.composer.renderTarget2; }

  setSize(width, height, pixelRatio) {
    this.ao.resScale = pixelRatio >= 1.5 ? 1 / pixelRatio : 1;
    this.composer.setPixelRatio(pixelRatio);
    this.composer.setSize(width, height);
  }

  setCamera(camera) {
    this.pass.camera = camera;
    this.ao.camera = camera;
    const perspective = camera.isPerspectiveCamera ? 1 : 0;
    if (this.ao.gtaoMaterial.defines.PERSPECTIVE_CAMERA !== perspective) {
      this.ao.gtaoMaterial.defines.PERSPECTIVE_CAMERA = perspective;
      this.ao.gtaoMaterial.needsUpdate = true;
    }
  }

  /** `ao`: quanto da oclusão entra (0–1; o visualizador a faz entrar aos poucos depois de um movimento). Em 0 ela nem é
   *  calculada. */
  render(camera, ao = 1) {
    const c = this.composer;
    c.writeBuffer = c.renderTarget1; c.readBuffer = c.renderTarget2;
    if (this.pass.camera !== camera) this.setCamera(camera);
    this.ao.enabled = ao > 0.001;
    this.ao.blendIntensity = AO_BLEND * Math.min(1, ao);
    c.render();
  }

  dispose() {
    this.ao.dispose(); this.output.dispose();
    this.composer.dispose();
  }
}
