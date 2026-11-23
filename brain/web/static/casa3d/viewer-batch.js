/* Casa 3D — os móveis em lotes (BatchedMesh).
 *
 * Um móvel sai do construtor com dezenas de malhas e a casa tem centenas de materiais — quase todos diferentes só na cor
 * (cada sofá, cada madeira, cada livro). Aqui as peças de todos os móveis de um pavimento que têm o mesmo "jeito" de
 * material (mesmo tipo, textura, rugosidade, metal, transparência…) vão para um BatchedMesh só, com a cor de cada peça
 * gravada nos vértices. A casa inteira desenha em poucas dezenas de chamadas, e mover um móvel é só trocar a matriz das
 * instâncias dele: nada de remontar geometria durante um arrasto.
 *
 * Fica de fora, no objeto do próprio móvel (fundido por material, como antes): o que brilha (lâmpadas e telas — o setGlow do
 * kit mexe nesses materiais), o que não é malha simples (luzes, linhas, pontos) e os materiais que não são do kit.
 */
import * as THREE from 'three';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
import { buildItem } from './furniture/index.js';
import { collectLamps, fuseItem, shown } from './viewer-parts.js';

const CLASS = new Map();          // classe → material da classe (cor branca, cor nos vértices), o mesmo para todos os lotes
const START_VERTS = 24000, START_INSTANCES = 48;

const tex = (t) => (t ? t.uuid : '-');
const baseCompile = THREE.Material.prototype.onBeforeCompile;

/** A "classe" de um material: tudo o que muda o desenho, menos a cor. null = não vai para lote. */
export function classOf(m) {
  if (!m || Array.isArray(m) || !m.isMeshStandardMaterial || m.isMeshPhysicalMaterial || m.vertexColors) return null;
  if (m.userData.glow !== undefined || m.onBeforeCompile !== baseCompile) return null;
  if (m.emissiveMap || m.lightMap || m.aoMap || m.alphaMap || m.normalMap || m.displacementMap || m.envMap || m.roughnessMap || m.metalnessMap) return null;
  return [tex(m.map), tex(m.bumpMap), m.bumpScale, m.roughness, m.metalness, m.emissive.getHexString(), m.emissiveIntensity, m.transparent ? 1 : 0, m.opacity,
    m.side, m.depthWrite ? 1 : 0, m.depthTest ? 1 : 0, m.alphaTest, m.envMapIntensity, m.flatShading ? 1 : 0, m.blending, m.toneMapped ? 1 : 0].join('|');
}

function classMaterial(m, key) {
  let cm = CLASS.get(key);
  if (!cm) {
    cm = m.clone();                                                            // as texturas são as mesmas (o clone não copia imagem)
    cm.color.set(0xffffff);
    cm.vertexColors = true;
    cm.userData = { classKey: key };
    cm.name = `classe:${CLASS.size}`;
    CLASS.set(key, cm);
  }
  return cm;
}

const plain = (o) => o.isMesh && !o.isInstancedMesh && !o.isSkinnedMesh && !o.isBatchedMesh && o.geometry && o.geometry.isBufferGeometry
  && Object.keys(o.geometry.attributes).sort().join() === 'normal,position,uv' && !Object.keys(o.geometry.morphAttributes || {}).length
  && Object.values(o.geometry.attributes).every((a) => a.isBufferAttribute && !a.isInterleavedBufferAttribute && a.array instanceof Float32Array);

function flipWinding(geometry) {
  for (const attr of Object.values(geometry.attributes)) {
    const a = attr.array, n = attr.itemSize;
    for (let t = 0; t + 3 * n <= a.length; t += 3 * n) for (let k = 0; k < n; k++) { const tmp = a[t + n + k]; a[t + n + k] = a[t + 2 * n + k]; a[t + 2 * n + k] = tmp; }
  }
}

/** Tira de um móvel recém-montado as peças que vão para os lotes, já no referencial dele e com a cor nos vértices:
 *  [{ key, material, geometry, cast, receive, order }]. As malhas tiradas saem do objeto. */
function takeParts(root) {
  root.updateMatrixWorld(true);
  const inverse = new THREE.Matrix4().copy(root.matrixWorld).invert(), local = new THREE.Matrix4();
  const groups = new Map(), taken = [];
  root.traverse((o) => {
    if (o === root || !plain(o) || !shown(o, root)) return;
    const cls = classOf(o.material);
    if (!cls) return;
    const key = `${cls}|${o.castShadow ? 1 : 0}${o.receiveShadow ? 1 : 0}|${o.renderOrder}`;
    let g = groups.get(key);
    if (!g) groups.set(key, (g = { key, material: classMaterial(o.material, cls), cast: o.castShadow, receive: o.receiveShadow, order: o.renderOrder, geos: [] }));
    const copy = o.geometry.index ? o.geometry.toNonIndexed() : o.geometry.clone();
    copy.clearGroups();
    local.multiplyMatrices(inverse, o.matrixWorld);
    copy.applyMatrix4(local);
    if (local.determinant() < 0) flipWinding(copy);                           // peça espelhada: as faces viraram do avesso
    const n = copy.attributes.position.count, c = o.material.color, col = new Float32Array(n * 3);
    for (let i = 0; i < n * 3; i += 3) { col[i] = c.r; col[i + 1] = c.g; col[i + 2] = c.b; }
    copy.setAttribute('color', new THREE.BufferAttribute(col, 3));
    g.geos.push(copy);
    taken.push(o);
  });
  for (const o of taken) { o.removeFromParent(); o.geometry.dispose(); }
  const parts = [];
  for (const g of groups.values()) {
    const merged = g.geos.length > 1 ? mergeGeometries(g.geos, false) : g.geos[0];
    const geos = merged ? [merged] : g.geos;                                   // não combinou: uma instância por peça
    if (merged && g.geos.length > 1) for (const x of g.geos) x.dispose();
    for (const geometry of geos) {
      geometry.computeBoundingBox();
      parts.push({ key: g.key, material: g.material, cast: g.cast, receive: g.receive, order: g.order, geometry });
    }
  }
  return parts;
}

/** Monta o móvel de um item já repartido: `parts` vão para os lotes; `object` fica com o resto (o que brilha, o que não é
 *  malha simples) e é quem carrega a posição do móvel; `bounds` é a caixa dele inteiro, no referencial dele. */
export function makeBatchedItem(item) {
  const object = buildItem(item);
  const lamps = collectLamps(object);
  const parts = takeParts(object);
  fuseItem(object);
  object.updateMatrixWorld(true);
  const bounds = new THREE.Box3().setFromObject(object);
  for (const p of parts) bounds.union(p.geometry.boundingBox);
  if (bounds.isEmpty()) bounds.set(new THREE.Vector3(-0.25, 0, -0.25), new THREE.Vector3(0.25, 0.5, 0.25));
  return { object, lamps, bounds, parts };
}

// ---------------------------------------------------------------------------------------------- os lotes de um pavimento
export class FurnitureBatches {
  constructor(parent) {
    this.parent = parent;
    this.lots = new Map();                     // classe → { mesh, owners, verts, count, cap }
  }

  /** Guarda espaço de uma vez (montar a casa inteira sem ir crescendo os lotes aos pedaços). */
  reserve(partLists) {
    const need = new Map();
    for (const parts of partLists) for (const p of parts) {
      const n = need.get(p.key) || { verts: 0, count: 0, part: p };
      n.verts += p.geometry.attributes.position.count;
      n.count += 1;
      need.set(p.key, n);
    }
    for (const n of need.values()) this._room(n.part, n.verts, n.count);
  }

  /** Põe as peças de um móvel nos lotes; devolve as alças dele (para mover, esconder e tirar). */
  add(itemId, parts, matrix, visible = true) {
    const handles = [];
    for (const p of parts) {
      const verts = p.geometry.attributes.position.count, lot = this._room(p, verts, 1);
      const gid = lot.mesh.addGeometry(p.geometry), iid = lot.mesh.addInstance(gid);
      lot.mesh.setMatrixAt(iid, matrix);
      if (!visible) lot.mesh.setVisibleAt(iid, false);
      lot.owners[iid] = itemId;
      lot.verts += verts;
      lot.count += 1;
      handles.push({ lot, gid, iid, verts });
      p.geometry.dispose();                                                    // os dados já foram copiados para o lote
    }
    return handles;
  }

  setMatrix(handles, matrix) { for (const h of handles) h.lot.mesh.setMatrixAt(h.iid, matrix); }
  setVisible(handles, on) { for (const h of handles) h.lot.mesh.setVisibleAt(h.iid, !!on); }

  remove(handles) {
    for (const h of handles) {
      h.lot.mesh.deleteGeometry(h.gid);                                        // leva a instância junto
      h.lot.owners[h.iid] = undefined;
      h.lot.verts -= h.verts;
      h.lot.count -= 1;
    }
  }

  /** O lote da classe da peça, com espaço para mais `verts` vértices e `count` instâncias. */
  _room(p, verts, count) {
    let lot = this.lots.get(p.key);
    if (!lot) {
      const cap = Math.max(START_VERTS, Math.ceil(verts * 1.25)), max = Math.max(START_INSTANCES, Math.ceil(count * 1.25));
      const mesh = new THREE.BatchedMesh(max, cap, 0, p.material);
      mesh.castShadow = p.cast;
      mesh.receiveShadow = p.receive;
      mesh.renderOrder = p.order;
      mesh.frustumCulled = false;              // o lote ocupa a casa toda: quem é cortado fora da vista é cada instância
      mesh.name = `lote:${p.material.name}`;
      lot = { mesh, owners: [], verts: 0, count: 0, cap };
      mesh.userData.owners = lot.owners;
      this.lots.set(p.key, lot);
      this.parent.add(mesh);
    }
    const m = lot.mesh;
    if (m.unusedVertexCount < verts) {
      if (lot.verts + verts <= lot.cap * 0.75) m.optimize();                 // os buracos de quem saiu bastam
      if (m.unusedVertexCount < verts) {
        lot.cap = Math.ceil((lot.verts + verts) * 1.5) + 4096;
        m.optimize();
        m.setGeometrySize(lot.cap, 0);
      }
    }
    if (lot.count + count > m.maxInstanceCount) m.setInstanceCount(Math.ceil((lot.count + count) * 1.5) + 16);
    return lot;
  }

  dispose() {
    for (const lot of this.lots.values()) {
      lot.mesh.removeFromParent();
      lot.mesh.dispose();
    }
    this.lots.clear();
  }
}
