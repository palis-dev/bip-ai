/* Casa 3D — peças do visualizador que só dependem do three.js (rodam também no Node, nos testes): a montagem enxuta de um
 * móvel, as lâmpadas que ele traz, os contornos de seleção, o enquadramento da câmera e a casa "de reserva". */
import * as THREE from 'three';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
import { buildItem } from './furniture/index.js';
import { mat } from './kit.js';

const UP = new THREE.Vector3(0, 1, 0);
const WARM = new THREE.Color('#ffd9a8');

export const levelIdOf = (v) => (v && typeof v === 'object' ? v.id : v);

/** O objeto aparece de verdade? (visible dele e de todos os pais) */
export function shown(object, stopAt = null) {
  for (let o = object; o && o !== stopAt; o = o.parent) if (!o.visible) return false;
  return true;
}

// ---------------------------------------------------------------------------------------------- móveis
function flipWinding(geometry) {
  for (const attr of Object.values(geometry.attributes)) {
    const a = attr.array, n = attr.itemSize;
    for (let t = 0; t + 3 * n <= a.length; t += 3 * n) for (let k = 0; k < n; k++) { const tmp = a[t + n + k]; a[t + n + k] = a[t + 2 * n + k]; a[t + 2 * n + k] = tmp; }
  }
}

/** Funde as malhas de um móvel que usam o mesmo material numa só: uma churrasqueira deixa de ser 76 chamadas de desenho e
 *  vira 15 — a casa inteira gira leve. O que não é malha simples (ou tem atributos fora do padrão do kit) fica como veio. */
export function fuseItem(root) {
  root.updateMatrixWorld(true);
  const inverse = new THREE.Matrix4().copy(root.matrixWorld).invert();
  const buckets = new Map(), loose = [];
  root.traverse((o) => {
    if (o === root || !(o.isMesh || o.isLine || o.isPoints || o.isSprite || o.isLight) || !shown(o, root)) return;
    const local = new THREE.Matrix4().multiplyMatrices(inverse, o.matrixWorld), g = o.geometry;
    const plain = o.isMesh && !o.isInstancedMesh && !o.isSkinnedMesh && !o.isBatchedMesh && o.material && !Array.isArray(o.material)
      && g && g.isBufferGeometry && Object.keys(g.attributes).sort().join() === 'normal,position,uv' && !Object.keys(g.morphAttributes || {}).length
      && Object.values(g.attributes).every((a) => a.isBufferAttribute && !a.isInterleavedBufferAttribute && a.array instanceof Float32Array);
    if (!plain) { loose.push([o, local]); return; }
    const key = `${o.material.uuid}|${o.castShadow ? 1 : 0}${o.receiveShadow ? 1 : 0}|${o.renderOrder}`;
    let bucket = buckets.get(key);
    if (!bucket) buckets.set(key, bucket = { material: o.material, cast: o.castShadow, receive: o.receiveShadow, order: o.renderOrder, parts: [] });
    const copy = g.index ? g.toNonIndexed() : g.clone();
    copy.clearGroups();
    copy.applyMatrix4(local);
    if (local.determinant() < 0) flipWinding(copy);                             // peça espelhada: as faces viraram do avesso
    bucket.parts.push(copy);
  });
  const meshes = [];
  for (const b of buckets.values()) {
    const geometry = b.parts.length === 1 ? b.parts[0] : mergeGeometries(b.parts, false);
    if (!geometry) return root;                                                 // algo não combinou: fica como o construtor fez
    const mesh = new THREE.Mesh(geometry, b.material);
    mesh.castShadow = b.cast; mesh.receiveShadow = b.receive; mesh.renderOrder = b.order;
    meshes.push(mesh);
  }
  root.clear();
  for (const [o, local] of loose) {
    o.removeFromParent(); o.clear();                                            // os filhos dele já foram tratados um a um
    o.matrixAutoUpdate = false; o.matrix.copy(local);
    root.add(o);
  }
  for (const mesh of meshes) root.add(mesh);
  return root;
}

/** As coisas que acendem num móvel (marcadas com userData.lamp): posição no referencial do móvel, cor e força da luz. */
export function collectLamps(root) {
  const lamps = [], box = new THREE.Box3();
  root.updateMatrixWorld(true);
  root.traverse((o) => {
    const mark = o.userData && o.userData.lamp;
    if (!mark) return;
    const position = new THREE.Vector3();
    box.setFromObject(o);
    if (box.isEmpty()) o.getWorldPosition(position); else box.getCenter(position);
    root.worldToLocal(position);
    let glow = null;                                                            // a cor vem do material que brilha (chama laranja, coifa branca…)
    o.traverse((m) => { if (!glow && m.isMesh && m.material && !Array.isArray(m.material) && m.material.userData && m.material.userData.glow !== undefined) glow = m.material; });
    const lamp = { position, color: glow ? glow.emissive.clone().lerp(WARM, 0.45) : WARM.clone(), power: glow ? THREE.MathUtils.clamp(glow.userData.glow, 0.3, 1.6) : 1 };
    if (typeof mark === 'number') lamp.power = mark;
    else if (typeof mark === 'object') { if (Number.isFinite(+mark.power)) lamp.power = +mark.power; if (mark.color) lamp.color.set(mark.color); }
    lamps.push(lamp);
  });
  return lamps;
}

/** Monta o móvel de um item da planta já pronto para a cena: lâmpadas anotadas, malhas fundidas e a caixa que ele ocupa de
 *  fato (as cadeiras em volta da mesa, a cabeceira acima do colchão) para o clique e o contorno. */
export function makeItem(item) {
  const object = buildItem(item);
  const lamps = collectLamps(object);
  fuseItem(object);
  object.updateMatrixWorld(true);
  const bounds = new THREE.Box3().setFromObject(object);
  if (bounds.isEmpty()) bounds.set(new THREE.Vector3(-0.25, 0, -0.25), new THREE.Vector3(0.25, 0.5, 0.25));
  return { object, lamps, bounds };
}

/** Descarta as geometrias de um objeto (os materiais são do kit, compartilhados: ficam). */
export function disposeObject(object) {
  object.traverse((o) => { if (o.geometry && o.geometry.dispose) o.geometry.dispose(); });
}

// ---------------------------------------------------------------------------------------------- contornos
const UNIT = new THREE.BoxGeometry(1, 1, 1);

/** Metros do mundo que cabem em um pixel da tela, na distância de `point`. */
export function worldPerPixel(camera, point, viewportHeight) {
  if (camera.isOrthographicCamera) return (camera.top - camera.bottom) / camera.zoom / viewportHeight;
  return (2 * Math.max(0.05, camera.position.distanceTo(point)) * Math.tan((camera.fov * Math.PI) / 360)) / viewportHeight;
}

/** Contorno de uma caixa feito de barras finas, sempre por cima de tudo (não some atrás das paredes) e com a mesma largura
 *  na tela de perto ou de longe. `flat`: só o retângulo do chão (o contorno de um cômodo). */
export class Outline {
  constructor(color, opacity = 1, px = 2) {
    this.px = px;
    this.material = new THREE.MeshBasicMaterial({ color, transparent: true, opacity, depthTest: false, depthWrite: false, toneMapped: false, fog: false });
    this.group = new THREE.Group();
    this.group.visible = false;
    this.bars = [];
    for (let i = 0; i < 12; i++) {
      const bar = new THREE.Mesh(UNIT, this.material);
      bar.frustumCulled = false; bar.renderOrder = 20;
      this.bars.push(bar); this.group.add(bar);
    }
    this.min = new THREE.Vector3(); this.max = new THREE.Vector3(1, 1, 1); this.flat = false;
    this._center = new THREE.Vector3();
  }

  /** Caixa de `min` a `max` no referencial do grupo, que fica em `position` girado `rotY`. */
  set(position, rotY, min, max, flat = false) {
    this.group.position.copy(position);
    this.group.rotation.set(0, rotY, 0);
    this.min.copy(min); this.max.copy(max); this.flat = flat;
    this.group.visible = true;
    this.group.updateMatrixWorld(true);
  }

  hide() { this.group.visible = false; }
  get visible() { return this.group.visible; }

  /** Antes de desenhar: acerta a espessura das barras para `px` pixels na tela. */
  update(camera, viewportHeight) {
    if (!this.group.visible) return;
    const { min, max } = this, c = this._center.addVectors(min, max).multiplyScalar(0.5);
    const t = worldPerPixel(camera, this.group.localToWorld(c.clone()), viewportHeight) * this.px;
    const sx = max.x - min.x, sy = max.y - min.y, sz = max.z - min.z;
    let i = 0;
    for (const y of [min.y, max.y]) for (const z of [min.z, max.z]) this._bar(i++, c.x, y, z, sx + t, t, t, !this.flat || y === min.y);
    for (const y of [min.y, max.y]) for (const x of [min.x, max.x]) this._bar(i++, x, y, c.z, t, t, sz + t, !this.flat || y === min.y);
    for (const x of [min.x, max.x]) for (const z of [min.z, max.z]) this._bar(i++, x, c.y, z, t, sy + t, t, !this.flat);
  }

  _bar(i, x, y, z, sx, sy, sz, on) {
    const bar = this.bars[i];
    bar.visible = on;
    bar.position.set(x, y, z);
    bar.scale.set(sx, sy, sz);
  }

  dispose() { this.material.dispose(); this.group.removeFromParent(); }
}

// ---------------------------------------------------------------------------------------------- câmera
/** A que distância do alvo a câmera (olhando de `theta`/`phi`, como no OrbitControls) enquadra todos os pontos. */
export function fitDistance(points, target, theta, phi, fovDeg, aspect) {
  const sp = Math.sin(phi), back = new THREE.Vector3(sp * Math.sin(theta), Math.cos(phi), sp * Math.cos(theta));   // do alvo para a câmera
  const fwd = back.clone().negate(), right = new THREE.Vector3().crossVectors(fwd, UP);
  if (right.lengthSq() < 1e-8) right.set(1, 0, 0);
  right.normalize();
  const up = new THREE.Vector3().crossVectors(right, fwd), tv = Math.tan((fovDeg * Math.PI) / 360), th = tv * aspect, v = new THREE.Vector3();
  let dist = 0;
  for (const p of points) {
    v.copy(p).sub(target);
    const depth = v.dot(fwd);
    dist = Math.max(dist, Math.abs(v.dot(right)) / th - depth, Math.abs(v.dot(up)) / tv - depth);
  }
  return dist;
}

/** Os oito cantos de uma caixa do mundo. */
export function corners(minX, minY, minZ, maxX, maxY, maxZ) {
  const out = [];
  for (const x of [minX, maxX]) for (const y of [minY, maxY]) for (const z of [minZ, maxZ]) out.push(new THREE.Vector3(x, y, z));
  return out;
}

// ---------------------------------------------------------------------------------------------- casa de reserva
/** Se a arquitetura não puder ser montada (planta estranha no meio de uma edição), o visualizador não pode parar: uma casa
 *  só com os pisos, no mesmo formato de buildHouse. */
export function hollowHouse(plan) {
  const group = new THREE.Group(), levels = new Map(), rooms = new Map();
  for (const lv of plan.levels) {
    const g = new THREE.Group();
    g.position.y = lv.elevation;
    group.add(g);
    levels.set(lv.id, { id: lv.id, group: g, elevation: lv.elevation, roomIds: [] });
  }
  const bounds = { minX: Infinity, maxX: -Infinity, minZ: Infinity, maxZ: -Infinity, maxY: 0 };
  for (const r of plan.rooms) {
    const lv = levels.get(r.level);
    if (!lv) continue;
    const floor = new THREE.Mesh(new THREE.BoxGeometry(r.w, 0.02, r.d), mat.floor(r.floor && r.floor.material, r.floor && r.floor.color));
    floor.position.set(r.x + r.w / 2, -0.01, r.z + r.d / 2);
    floor.receiveShadow = true;
    floor.userData.roomId = r.id;
    lv.group.add(floor);
    lv.roomIds.push(r.id);
    rooms.set(r.id, { room: r, level: r.level, elevation: lv.elevation, box: { x: r.x, z: r.z, w: r.w, d: r.d, h: r.h },
      center: new THREE.Vector3(r.x + r.w / 2, lv.elevation, r.z + r.d / 2), floor, ceiling: null, segments: [] });
    bounds.minX = Math.min(bounds.minX, r.x); bounds.maxX = Math.max(bounds.maxX, r.x + r.w);
    bounds.minZ = Math.min(bounds.minZ, r.z); bounds.maxZ = Math.max(bounds.maxZ, r.z + r.d);
    bounds.maxY = Math.max(bounds.maxY, lv.elevation + r.h);
  }
  return { group, levels, rooms, segments: [], openings: new Map(), colliders: [], doorways: [], bounds,
    setWallMode() {}, updateCutaway() { return false; }, setCeilings() {}, setLevelVisible(id, on) { const lv = levels.get(id); if (lv) lv.group.visible = !!on; },
    segmentNear() { return null; }, dispose() { group.traverse((o) => { if (o.geometry) o.geometry.dispose(); }); } };
}
