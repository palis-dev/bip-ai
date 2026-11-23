/* Casa 3D — a vista de personagem do modo caminhar: o próprio Bip andando pela casa (o construtor "bip" do catálogo, em
 * tamanho de passeio) e a câmera que vai atrás dele.
 *
 * O Bip do passeio não é um móvel da planta: fica fora dos lotes e do clique, e não faz sombra de verdade — mexer nela a
 * cada passo refaria o mapa de sombra da casa inteira; no lugar, uma sombra redonda desenhada no chão. As animações são
 * poucas e baratas (o grupo inteiro balança, inclina e vira): o passo, a inclinação para onde vai, o giro suave e, parado,
 * uns segundos de respiração — depois ele fica quieto e o visualizador para de desenhar.
 *
 * Roda também no Node: nada aqui toca em document ou window.
 */
import * as THREE from 'three';
import { disposeObject, makeItem } from './viewer-parts.js';
import { turnTo } from './viewer-walk.js';

export const BIP_H = 0.9;           // o Bip do passeio tem uns 90 cm (o de verdade, 36): aparece bem de longe
const BIP_W = 0.7;
export const HEAD = 0.62;           // o meio da cabeça, para onde a câmera olha
const BREATH = 6;                   // s de respiração depois de parar; aí fica quieto
const MIN_PITCH = 6 * (Math.PI / 180), MAX_PITCH = 78 * (Math.PI / 180);
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const now = () => (typeof performance !== 'undefined' ? performance.now() : Date.now());

/** A sombra redonda e macia que vai com ele (uma textura de 64², sem nada da página). */
function blobShadow() {
  const n = 64, data = new Uint8Array(n * n * 4);
  for (let j = 0; j < n; j++) for (let i = 0; i < n; i++) {
    const x = ((i + 0.5) / n) * 2 - 1, z = ((j + 0.5) / n) * 2 - 1, r2 = x * x + z * z;
    data[(j * n + i) * 4 + 3] = r2 >= 1 ? 0 : Math.round(Math.pow(1 - r2, 1.8) * 255);
  }
  const map = new THREE.DataTexture(data, n, n);
  map.magFilter = THREE.LinearFilter;
  map.minFilter = THREE.LinearFilter;
  map.needsUpdate = true;
  const material = new THREE.MeshBasicMaterial({ color: 0x000000, map, transparent: true, opacity: 0.4, depthWrite: false, toneMapped: false, fog: false,
    polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2 });
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(1, 1).rotateX(-Math.PI / 2), material);
  mesh.name = 'sombra:bip';
  mesh.position.y = 0.008;
  mesh.renderOrder = 1;
  mesh.raycast = () => {};
  return mesh;
}

export class Avatar {
  constructor() {
    this.root = new THREE.Group();
    this.root.name = 'bip:passeio';
    this.turn = new THREE.Group();                                             // para onde ele aponta
    this.tilt = new THREE.Group();                                             // a inclinação e a ginga, em volta dos pés
    this.body = new THREE.Group();                                             // o balanço do passo e a respiração
    this.root.add(this.turn);
    this.turn.add(this.tilt);
    this.tilt.add(this.body);
    const { object } = makeItem({ id: 'bip-passeio', type: 'bip', w: BIP_W, d: BIP_W, h: BIP_H, rot: 0 });
    object.userData.itemId = null;                                             // não é móvel da planta: o clique passa por ele
    object.traverse((o) => {
      if (!o.isMesh) return;
      o.castShadow = false;
      o.receiveShadow = true;
      o.raycast = () => {};
    });
    this.model = object;
    this.body.add(object);
    this.shadow = blobShadow();
    this.root.add(this.shadow);
    this.root.visible = false;
    this.phase = 0; this.amp = 0; this.lean = 0; this.roll = 0; this.fade = 1; this.idle = BREATH; this.lastYaw = null;
  }

  get visible() { return this.root.visible; }

  setVisible(on) {
    this.root.visible = !!on;
    this.idle = BREATH;                                                        // aparece quieto (sem respirar do nada)
    this.lastYaw = null;
  }

  /** Põe o Bip onde quem anda (`w`, o Walker) está e anima. Devolve true enquanto ainda se mexe. */
  update(dt, w) {
    this.root.position.set(w.x, w.y, w.z);
    this.turn.rotation.y = w.yaw + Math.PI;                                    // a frente do construtor é +Z; yaw 0 olha para −Z
    const rate = this.lastYaw == null || !(dt > 0) ? 0 : turnTo(this.lastYaw, w.yaw) / dt;
    this.lastYaw = w.yaw;
    if (!(dt > 0)) { this._pose(); return false; }
    const k = (r) => 1 - Math.exp(-dt * r), sp = w.speed, moving = sp > 0.05;
    this.amp += (clamp(sp / 2.2, 0, 1.3) - this.amp) * k(moving ? 6 : 9);
    if (moving) { this.phase = (this.phase + dt * (1.6 + sp * 0.9) * Math.PI * 2) % (Math.PI * 4); this.idle = 0; } else this.idle += dt;
    // inclina para a frente com a velocidade (na escada um pouco mais: sobe "de corpo") e para dentro da curva
    const lean = clamp(sp / 2.2, 0, 1.3) * (w.climbing ? 0.15 : 0.1), roll = clamp(-rate * sp * 0.035, -0.12, 0.12);
    this.lean += (lean - this.lean) * k(7);
    this.roll += (roll - this.roll) * k(7);
    this.fade += ((w.climbing ? 0 : 1) - this.fade) * k(8);                    // na escada a sombra redonda some (os degraus não são planos)
    const busy = moving || this.amp > 0.003 || Math.abs(this.lean) > 0.002 || Math.abs(this.roll) > 0.002 || this.idle < BREATH || Math.abs(this.fade - (w.climbing ? 0 : 1)) > 0.01;
    if (!busy) { this.amp = 0; this.lean = 0; this.roll = 0; this.fade = w.climbing ? 0 : 1; }
    this._pose();
    return busy;
  }

  _pose() {
    const a = Math.min(1, this.amp), bob = (1 - Math.cos(this.phase)) * 0.5 * 0.035 * a, sway = Math.sin(this.phase / 2) * 0.06 * a;
    this.tilt.rotation.set(this.lean, 0, this.roll + sway);
    this.body.position.y = bob;
    // parado, respira: sobe e desce um tico, e o fôlego vai acabando até ele ficar quieto
    const t = this.idle, env = t >= BREATH ? 0 : Math.min(1, t / 0.6) * Math.min(1, (BREATH - t) / 1.6);
    const b = env * Math.sin((t / 2.6) * Math.PI * 2) * 0.014;
    this.body.scale.set(1 - b * 0.4, 1 + b, 1 - b * 0.4);
    const s = 0.8 * (1 - bob * 2.5);
    this.shadow.scale.set(s, 1, s);
    this.shadow.material.opacity = 0.4 * this.fade;
    this.shadow.visible = this.fade > 0.02;
  }

  dispose() {
    this.root.removeFromParent();
    disposeObject(this.root);                                                  // os materiais do Bip são do kit (compartilhados): ficam
    this.shadow.material.map.dispose();
    this.shadow.material.dispose();
  }
}

// ---------------------------------------------------------------------------------------------- a câmera que segue
/** Onde fica a câmera: `dist` metros do alvo, girada `yaw` (0 = ao sul do alvo, olhando para o norte) e erguida `pitch`. */
function orbitPoint(out, target, yaw, pitch, dist) {
  const c = Math.cos(pitch) * dist;
  return out.set(target.x + Math.sin(yaw) * c, target.y + Math.sin(pitch) * dist, target.z + Math.cos(yaw) * c);
}

/** A câmera da vista de personagem: atrás e acima do Bip (uns 3 m atrás e 2,2 m acima da cabeça, para onde ela olha — fica
 *  a ~2,8 m do chão, por cima da maioria das paredes e dos móveis), com amortecimento. Arrastar gira em volta dele, a roda
 *  aproxima e afasta (2 a 7 m). Seguindo um caminho ela vai se acertando atrás dele; nas teclas fica onde o dono deixou (as
 *  teclas andam relativas a ela: girar sozinha mudaria o "para a frente" no meio do passo). Uma parede ou um móvel alto entre
 *  os dois, que o recorte não baixou, puxa a câmera para a frente dele (`clip`). */
export class FollowCam {
  constructor(camera) {
    this.camera = camera;
    this.yaw = 0;
    this.pitch = Math.atan2(2.2, 3);
    this.dist = Math.hypot(3, 2.2);
    this.min = 2; this.max = 7;
    this.sweep = 0;                                                            // o olhar em volta das paradas do passeio
    this.want = new THREE.Vector3();                                           // onde estaria sem parede no meio
    this.cut = new THREE.Vector3();                                            // e 80 cm mais para trás: é por ele que o recorte decide — a parede
                                                                               // rente à câmera também baixa (senão tapa meia tela)
    this._t = new THREE.Vector3();
    this._yaw = 0; this._pitch = this.pitch; this._dist = this.dist; this._arm = this.dist; this._sweep = 0;
    this._userAt = -Infinity;
    this._ready = false;
  }

  /** Para onde a câmera olha agora, no chão (o yaw de "para a frente" das teclas). */
  get heading() { return this._yaw + this._sweep; }

  /** Atrás de quem está em `focus` (a cabeça), virada para `yaw`, sem amortecer. */
  reset(focus, yaw) {
    this.yaw = this._yaw = yaw;
    this._pitch = this.pitch;
    this._dist = this._arm = this.dist;
    this.sweep = this._sweep = 0;
    this._t.copy(focus);
    this._ready = true;
    orbitPoint(this.want, this._t, this._yaw, this._pitch, this._dist);
    orbitPoint(this.cut, this._t, this._yaw, this._pitch, this._dist + 0.8);
    this._apply();
  }

  /** Arrastar (pixels): a cena acompanha o dedo, como a órbita. */
  orbit(dx, dy) {
    this.yaw -= dx * 0.0062;
    this.pitch = clamp(this.pitch + dy * 0.005, MIN_PITCH, MAX_PITCH);
    this._userAt = now();
  }

  turn(angle) { this.yaw += angle; this._userAt = now(); }
  zoom(k) { this.dist = clamp(this.dist * k, this.min, this.max); }
  setDistance(d) { this.dist = clamp(d, this.min, this.max); }

  /** Um quadro: `focus` é a cabeça do Bip, `heading` para onde ele aponta, `follow` se vai por um caminho (aí a câmera vai
   *  para trás dele) e `clip(de, até)` a fração livre da linha da cabeça até a câmera. Devolve true enquanto se mexe. */
  update(dt, focus, heading, follow, clip) {
    if (!this._ready) this.reset(focus, heading);
    const k = (r) => 1 - Math.exp(-dt * r), behind = follow && now() - this._userAt > 1500;
    if (behind) this.yaw += turnTo(this.yaw, heading) * k(1.4);               // sem brigar com quem acabou de girá-la
    this._t.x += (focus.x - this._t.x) * k(10);
    this._t.z += (focus.z - this._t.z) * k(10);
    this._t.y += (focus.y - this._t.y) * k(7);
    this._yaw += turnTo(this._yaw, this.yaw) * k(14);
    this._pitch += (this.pitch - this._pitch) * k(14);
    this._dist += (this.dist - this._dist) * k(10);
    this._sweep += (this.sweep - this._sweep) * k(4);
    orbitPoint(this.want, this._t, this._yaw + this._sweep, this._pitch, this._dist);
    const free = clip ? clamp(clip(this._t, this.want), 0, 1) : 1, arm = free < 1 ? Math.max(0.9, free * this._dist - 0.3) : this._dist;
    if (arm < this._arm) this._arm = arm;                                      // parede no meio: encosta já (nem um quadro tapado)
    else this._arm += (arm - this._arm) * k(4);                                // e volta devagar quando ela sai
    const busy = this._t.distanceToSquared(focus) > 1e-6 || Math.abs(turnTo(this._yaw, this.yaw)) > 1e-4 || Math.abs(this.pitch - this._pitch) > 1e-4
      || Math.abs(this.dist - this._dist) > 1e-3 || Math.abs(arm - this._arm) > 1e-3 || Math.abs(this.sweep - this._sweep) > 1e-4
      || (behind && Math.abs(turnTo(this.yaw, heading)) > 2e-3);
    if (!busy) {                                                               // chegou: sem resto de amortecimento
      this._t.copy(focus);
      this._yaw = this.yaw; this._pitch = this.pitch; this._dist = this.dist; this._arm = arm; this._sweep = this.sweep;
      orbitPoint(this.want, this._t, this._yaw + this._sweep, this._pitch, this._dist);
    }
    orbitPoint(this.cut, this._t, this._yaw + this._sweep, this._pitch, this._dist + 0.8);
    this._apply();
    return busy;
  }

  _apply() {
    const cam = this.camera;
    orbitPoint(cam.position, this._t, this._yaw + this._sweep, this._pitch, this._arm);
    cam.lookAt(this._t);
    cam.updateMatrixWorld();
  }
}
