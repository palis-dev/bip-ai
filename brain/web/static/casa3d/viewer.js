/* Casa 3D — o visualizador: a maquete 3D navegável e editável da casa (HouseViewer).
 *
 * Junta as peças: a arquitetura (house.js), os móveis (furniture/, montados por viewer-parts.js), o palco — céu, sol,
 * terreno, lâmpadas e pós-processamento (viewer-stage.js) —, o caminhar e os passeios (viewer-walk.js), o Bip que anda na
 * vista de personagem e a câmera que o segue (viewer-avatar.js) e as contas da edição (viewer-edit.js). A tela do painel
 * (page.js) só conversa com a API pública desta classe.
 *
 * O modo caminhar tem duas vistas: a de personagem (a padrão — o próprio Bip anda pela casa, visto de trás e de cima, com o
 * recorte das paredes e sem os tetos; sobe e desce as escadas) e a de olhos (primeira pessoa, com os tetos). As duas usam o
 * mesmo caminhante: trocar de uma para a outra (tecla V, setWalkView) não muda de lugar.
 *
 * Desenho sob demanda: com a cena parada nada é redesenhado. Quem muda algo chama invalidate(); o laço de quadros só segue
 * vivo enquanto há movimento (amortecimento da órbita, voo da câmera, caminhada, passeio, pulso de destaque).
 *
 * Coordenadas: as da planta — X leste, Z sul, Y para cima; cada pavimento em y = elevation. O móvel tem o centro em
 * (room.x + item.x, room.z + item.z) e rotation.y = rot em radianos (0 = de frente para o sul; positivo gira +Z para +X).
 */
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { CSS2DObject, CSS2DRenderer } from 'three/addons/renderers/CSS2DRenderer.js';
// o desenho dos degraus (stairLayout) vem da escada do catálogo; importado pelo nome do módulo, para a falta dele (versão
// mais antiga) não derrubar o visualizador: sem ele, quem sobe usa uma rampa na caixa da escada
import * as stairDrawing from './furniture/decor_geral.js';
import { WALL, buildHouse } from './house.js';
import { Avatar, FollowCam, HEAD } from './viewer-avatar.js';
import { FurnitureBatches, makeBatchedItem } from './viewer-batch.js';
import * as E from './viewer-edit.js';
import { Outline, collectLamps, corners, disposeObject, fitDistance, hollowHouse, shown, worldPerPixel } from './viewer-parts.js';
import { Post, Stage, TIMES } from './viewer-stage.js';
import { BODY, EYE, Guide, PACE, Stick, Tour, Walker, buildNav, findPath, isFree, landingFace, nearestFree, nearestReachable, planRoute, pushOut, roomSpot, stairBoxes, stairLinks, turnTo, yawOf } from './viewer-walk.js';

const DEG = Math.PI / 180;
const MODES = ['orbita', 'caminhar', 'planta'];
const WALK_VIEWS = ['personagem', 'olhos'];
const WALL_MODES = ['recorte', 'altas', 'meia', 'planta'];
const AMBER = '#f2c14e';
const CLICK_PX = 4;              // até aqui o ponteiro andou "sem querer": ainda é clique
const FLY_TIME = 0.8;            // s
const ORBIT_FOV = 38, WALK_FOV = 70, BIP_FOV = 58;
const FAR_RUN = 9;               // m: caminho mais longo que isto, o Bip vai correndo (focusRoom no caminhar)
const CAP_UP = 0.45, CAP_DOWN = 0.6;   // m: subindo, o pavimento de cima aparece com os pés a isto do piso dele; descendo, some (histerese)
const MAX_POLAR = 86 * DEG;      // a órbita não passa para baixo do chão
const HOME_PHI = 56 * DEG;       // vista inicial: 3/4 elevado…
const HOME_TURN = 34 * DEG;      // …girado da frente para o lado em que o sol bate bonito (ver TIMES em viewer-stage.js)
const LAMP_SLOTS = 14;           // luzes de verdade à noite
const BLOCK_H = 0.35;            // móvel de piso mais baixo que isso não barra quem anda
const PULSE_TIME = 3;            // s, destaque de resultado de busca
const REBUILD_GAP = 100;         // ms entre reconstruções da arquitetura durante um arrasto
const INPUT_SETTLE = 150;        // ms sem o ponteiro mexer na vista: aí sai o quadro refinado
const AO_FADE = 320;             // ms em que a oclusão ambiente entra depois de um movimento desenhado sem ela
const MAX_PULSE = 40;
const SHADOW_ONLY = 1;           // camada que só a câmera da sombra do sol vê (a parede cortada continua fazendo sombra lá fora)

const clamp = THREE.MathUtils.clamp;
const lerp = THREE.MathUtils.lerp;
const ease = (k) => (k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2);
const isTyping = (el) => !!el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName || ''));
const keyOf = (s) => (s ? `${s.kind}:${s.id}` : '');
const _v1 = new THREE.Vector3(), _v2 = new THREE.Vector3(), _v3 = new THREE.Vector3(), _v4 = new THREE.Vector3();
const _up = new THREE.Vector3(0, 1, 0), _n = new THREE.Vector3();
const _plane = new THREE.Plane(), _sph = new THREE.Spherical(), _ndc = new THREE.Vector2();

/** Zera o que o amortecimento da órbita ainda tinha para andar (o voo e as vistas prontas não "escorregam" no fim). */
function settle(ctl) {
  if (ctl._sphericalDelta) ctl._sphericalDelta.set(0, 0, 0);
  if (ctl._panOffset) ctl._panOffset.set(0, 0, 0);
  if (typeof ctl._scale === 'number') ctl._scale = 1;
}

function areaText(room) {
  const a = room.w * room.d;
  return a >= 10 ? `${Math.round(a)} m²` : `${a.toFixed(1).replace('.', ',').replace(/,0$/, '')} m²`;
}

// O visual dos rótulos e do direcional é da tela (casa3d.css); aqui só o mínimo para funcionar sozinho. `:where` não pesa
// nada na cascata e a folha entra antes das da página: qualquer regra dela vence.
const STYLE_ID = 'c3d-viewer-base';
const BASE_CSS = `
:where(.c3d-label){pointer-events:auto;cursor:pointer;padding:3px 9px;border-radius:999px;background:rgba(18,20,25,.74);color:#f4f2ed;
  font:500 12px/1.35 system-ui,-apple-system,"Segoe UI",sans-serif;white-space:nowrap;box-shadow:0 1px 5px rgba(0,0,0,.22);letter-spacing:.01em}
:where(.c3d-label .c3d-label-area){opacity:.72;font-weight:400}
:where(.c3d-label:hover){background:rgba(18,20,25,.9)}
:where(.c3d-label.is-sel){background:rgba(242,193,78,.95);color:#1f1a10}
:where(.c3d-label.is-compact .c3d-label-area){display:none}
:where(.c3d-label.is-crowded){opacity:0;pointer-events:none}
:where(.c3d-stick){position:absolute;left:18px;bottom:18px;width:104px;height:104px;border-radius:50%;background:rgba(18,20,25,.26);
  border:1px solid rgba(255,255,255,.4);touch-action:none;z-index:4;box-shadow:0 2px 10px rgba(0,0,0,.18)}
:where(.c3d-stick-knob){position:absolute;left:50%;top:50%;width:44px;height:44px;margin:-22px 0 0 -22px;border-radius:50%;
  background:rgba(255,255,255,.8);box-shadow:0 1px 6px rgba(0,0,0,.28);pointer-events:none}`;
function injectStyle() {
  if (typeof document === 'undefined' || document.getElementById(STYLE_ID)) return;
  const s = document.createElement('style');
  s.id = STYLE_ID;
  s.textContent = BASE_CSS;
  document.head.prepend(s);
}

const coarsePointer = () => typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;

// ==============================================================================================================================
export class HouseViewer {
  /** `opts`: { catalog, quality: 'auto' | 'alta' | 'normal', walkView: 'personagem' | 'olhos', onSelect, onHover, onChange,
   *  onTour, onMode, onWalkView, onReady }. Trocar a vista do caminhar (setWalkView ou a tecla V) avisa onWalkView(vista) e
   *  também onMode(modo), para a tela que só conhece este repintar. */
  constructor(container, opts = {}) {
    if (!container || typeof container.appendChild !== 'function') throw new Error('casa3d: o visualizador precisa de um elemento da página');
    this.container = container;
    this.opts = { ...opts };
    this.cat = E.indexCatalog(opts.catalog);
    this._alive = true;

    let renderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' });
    } catch (err) {
      throw new Error('WebGL indisponível neste navegador');
    }
    this.renderer = renderer;
    const touchy = coarsePointer();
    const small = Math.min(window.screen ? window.screen.width : innerWidth, window.screen ? window.screen.height : innerHeight) < 760;
    const quality = opts.quality === 'alta' || opts.quality === 'normal' ? opts.quality : touchy || small ? 'normal' : 'alta';
    this._pr = Math.min(window.devicePixelRatio || 1, 2);
    renderer.setPixelRatio(this._pr);
    renderer.info.autoReset = false;                                          // o quadro inteiro (sombra, cena, oclusão) numa conta só

    const canvas = (this.canvas = renderer.domElement);
    canvas.className = 'c3d-viewer-canvas';
    canvas.tabIndex = 0;                                                       // recebe o teclado ao ser clicado
    canvas.setAttribute('aria-label', 'maquete 3D da casa');
    Object.assign(canvas.style, { display: 'block', width: '100%', height: '100%', outline: 'none', touchAction: 'none', userSelect: 'none', webkitUserSelect: 'none' });
    injectStyle();
    if (getComputedStyle(container).position === 'static') container.style.position = 'relative';
    container.append(canvas);
    this._made = [canvas];

    // --- cenas: a maquete, os contornos (por cima de tudo, sem mapeamento de tons) e os rótulos
    this.scene = new THREE.Scene();
    this.overlay = new THREE.Scene();
    this.labelScene = new THREE.Scene();
    this.world = new THREE.Group();
    this.world.name = 'maquete';
    this.furniture = new THREE.Group();
    this.furniture.name = 'moveis';
    this.world.add(this.furniture);
    this.scene.add(this.world);

    this.cams = {
      orbit: new THREE.PerspectiveCamera(ORBIT_FOV, 1, 0.1, 800),
      walk: new THREE.PerspectiveCamera(WALK_FOV, 1, 0.05, 500),
      plan: new THREE.OrthographicCamera(-10, 10, 10, -10, 0.5, 300),
    };
    this.stage = new Stage(renderer, this.scene, { shadowSize: touchy || small ? 2048 : 4096, lamps: LAMP_SLOTS });
    this.stage.sun.shadow.camera.layers.enable(SHADOW_ONLY);
    this._shadowOnly = new Set();
    this.quality = quality;
    this.post = null;
    if (quality === 'alta') {
      try { this.post = new Post(renderer, this.scene, this.cams.orbit); } catch (err) {
        console.warn('casa3d: sem pós-processamento nesta placa de vídeo', err);
        this.quality = 'normal';
      }
    }

    // --- controles: a órbita (perspectiva) e a planta (ortográfica, só arrastar e aproximar)
    this.orbit = new OrbitControls(this.cams.orbit, canvas);
    Object.assign(this.orbit, { enableDamping: true, dampingFactor: 0.085, rotateSpeed: 0.72, zoomSpeed: 1.05, panSpeed: 0.9, minPolarAngle: 0.06, maxPolarAngle: MAX_POLAR,
      screenSpacePanning: false, zoomToCursor: true });
    this.planCtl = new OrbitControls(this.cams.plan, canvas);
    Object.assign(this.planCtl, { enableDamping: true, dampingFactor: 0.12, enableRotate: false, screenSpacePanning: true, zoomToCursor: true, zoomSpeed: 1.1, minZoom: 0.35, maxZoom: 14 });
    this.planCtl.mouseButtons = { LEFT: THREE.MOUSE.PAN, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.PAN };
    this.planCtl.touches = { ONE: THREE.TOUCH.PAN, TWO: THREE.TOUCH.DOLLY_PAN };
    this.planCtl.enabled = false;
    this._onCtlChange = () => this.invalidate();
    this._onCtlStart = () => { this._fly = null; this._homePending = false; this._held = true; this._settled = false; };
    this._onCtlEnd = () => { this._held = false; };                           // soltou: o que a câmera ainda andar é o amortecimento
    for (const c of [this.orbit, this.planCtl]) {
      c.addEventListener('change', this._onCtlChange); c.addEventListener('start', this._onCtlStart); c.addEventListener('end', this._onCtlEnd);
    }

    // --- rótulos dos cômodos (DOM por cima do canvas) e o direcional de toque
    this.labels = new CSS2DRenderer();
    const lab = this.labels.domElement;
    lab.className = 'c3d-labels';
    Object.assign(lab.style, { position: 'absolute', left: '0', top: '0', pointerEvents: 'none', zIndex: '2' });
    container.append(lab);
    this._made.push(lab);
    this.cams.walk.rotation.order = 'YXZ';
    this._walkPref = opts.walkView === 'olhos' ? 'olhos' : 'personagem';
    this.walker = new Walker();
    this.walker.pace = PACE[this._walkPref];
    this.walker.world = { boxes: (lv) => this._walkBoxes(lv), supported: (lv, x, z) => this._hasFloor(lv, x, z), links: () => this._stairs() };
    this.walker.onStuck = () => this._replan();
    // o Bip do passeio entra na cena desde já (escondido): os programas dele compilam junto com os da casa, no setPlan
    this.avatar = new Avatar();
    this.scene.add(this.avatar.root);
    this.follow = new FollowCam(this.cams.walk);
    this.stick = new Stick(container, () => this.invalidate());
    this._touchy = touchy;

    // --- estado
    this.plan = null;
    this.idx = null;
    this.house = null;
    this.items = new Map();             // id → { id, item, object, lamps, bounds, level, mount, handles }
    this._levelGroups = new Map();
    this._lots = new Map();             // pavimento → FurnitureBatches (as peças dos móveis, em lotes por material)
    this._labelObjs = new Map();
    this._segs = new Map();             // grupo de um trecho de parede → o trecho (o clique numa parede)
    this._ceilings = new Set();         // as malhas dos tetos (vistos de baixo, deixam o clique passar)
    this.history = new E.History(60);
    this._mode = 'orbita';
    this._walls = 'recorte';
    this._time = 'dia';
    this._labelsOn = true;
    this._editing = false;
    this._level = null;
    this.focusRoomId = null;
    this._sel = null;
    this._hover = null;
    this._hoverKey = '';
    this._walkView = null;              // no modo caminhar (ou no passeio): { walls } para devolver ao sair
    this._walkCap = null;               // vista de personagem: o pavimento mais alto que aparece (os de cima do Bip somem)
    this._links = null;                 // as escadas que ligam pavimentos (stairLinks), refeitas junto com as malhas
    this._cands = null;                 // os itens "escada" que sobem a outro pavimento, com o desenho dos degraus
    this._boxes = null;                 // pavimento → o que barra quem anda
    this._pinch = null;
    this._tour = null;
    this._fly = null;
    this._pulse = null;
    this._drag = null;
    this._gesture = null;
    this._keys = new Set();
    this._raf = 0;
    this._hoverRaf = 0;
    this._resizeRaf = 0;
    this._dirty = true;
    this._last = 0;
    this._inputAt = -Infinity;          // último passo do ponteiro que mexeu na vista (olhar, arrasto da edição)
    this._aoFrom = 0;                   // quando a oclusão começou a entrar, depois de um movimento (0 = já entrou)
    this._held = false;                 // a órbita (ou a planta) está sendo arrastada agora
    this._settled = false;              // os quadros refinados já voltaram depois do último movimento
    this._frames = 0;
    this._calls = 0;
    this._w = 0;
    this._h = 0;
    this._planToken = 0;
    this._compiling = 0;                // token do setPlan que espera os programas compilarem (o laço não desenha)
    this._ready = false;
    this._lampAt = new THREE.Vector3(Infinity, 0, 0);
    this._outSel = new Outline(AMBER, 1, 2.5);
    this._outHover = new Outline(AMBER, 0.5, 1.5);
    this.overlay.add(this._outSel.group, this._outHover.group);
    this._pulseOut = [];
    this.raycaster = new THREE.Raycaster();
    this.raycaster.params.Line.threshold = 0.02;                              // o padrão (1 m) faria um fio pegar cliques longe dele
    this.raycaster.params.Points.threshold = 0.02;

    this._tick = (now) => this._frame(now);
    this._bind();
    this.resize();
    this.invalidate();
  }

  // ============================================================================================================ estado público
  get mode() { return this._mode; }
  get walls() { return this._walls; }
  get time() { return this._time; }
  get editing() { return this._editing; }
  get touring() { return !!this._tour; }
  /** A vista do modo caminhar: 'personagem' (o Bip visto de trás) ou 'olhos' (primeira pessoa). Vale também fora dele. */
  get walkView() { return this._walkPref; }
  get selection() { return this._sel ? this._selObj(this._sel) : null; }
  /** Números para conferir o desempenho (não é API da tela). */
  get stats() {
    return { frames: this._frames, calls: this._calls, triangles: this.renderer.info.render.triangles, buildMs: Math.round(this._planMs || 0),
      houseMs: Math.round(this._buildMs || 0), quality: this.quality, items: this.items.size, fastMotion: !!this._motionFast };
  }

  // ============================================================================================================ a planta
  /** (Re)constrói tudo a partir de uma planta. Guarda uma cópia: a planta de quem chamou não é alterada. */
  async setPlan(plan, { keepCamera = false } = {}) {
    if (!this._alive) return;
    const token = ++this._planToken, t0 = performance.now();
    if (this._tour) this.stopTour();
    if (this._drag) { this._drag = null; this._cursor(''); }                  // arrasto na planta que está saindo: descartado, sem onChange
    this._abortGesture();
    this._fly = null;
    const keep = keepCamera && !!this.plan;
    const sel = keep ? this._sel : null;
    this.plan = E.ensurePlan(plan);
    this.idx = E.indexPlan(this.plan);
    this.history.clear();
    this._mergeKey = null;
    if (this._level != null && !this.idx.levels.has(this._level)) this._level = null;
    if (!keep || (this.focusRoomId && !this.idx.rooms.has(this.focusRoomId))) this.focusRoomId = null;

    this._buildHouse();
    for (const e of this.items.values()) { e.object.removeFromParent(); disposeObject(e.object); }
    this.items.clear();
    for (const lots of this._lots.values()) lots.dispose();                    // lotes novos, sem os buracos da planta anterior
    this._lots.clear();
    this._makeAll(this.plan.items);
    this._syncLabels();
    this._applyLevels();
    this._sel = null;
    this._hover = null;
    this._hoverKey = '';
    this._afterSceneChange({ fit: true });
    if (sel) this._setSelection(sel, false);
    if (!keep) {
      this._homeView();
      this._homePending = !this._w;                                          // ainda sem tamanho: enquadra de novo quando ganhar
      if (this._walkView) this._placeWalker(this._walkStart());
    } else if (this._walkView && !this._tour) {                               // fica onde estava (no chão, se estava na escada)
      const w = this.walker, level = this.idx.levels.has(w.level) ? w.level : this.plan.levels[0].id;
      this._placeWalker({ level, x: w.x, z: w.z, yaw: w.yaw, pitch: w.pitch, snap: false });
    }
    this._planMs = performance.now() - t0;
    this._refreshOutlines();
    this._paintLabelSel();
    // os programas de sombreamento compilam em paralelo (sem travar a página) antes do primeiro quadro — e o laço não desenha
    // nada nesse meio-tempo: um quadro agora esperaria a compilação parado, que é justamente o que se quer evitar
    this._compiling = token;
    try {
      await Promise.race([this._precompile(this.stage.night), new Promise((r) => setTimeout(r, 4000))]);
    } catch { /* compila no primeiro quadro, então */ } finally {
      if (this._compiling === token) this._compiling = 0;
    }
    if (!this._alive || token !== this._planToken) return;
    this._dirty = false;
    this._draw();
    this.invalidate();
    if (!this._ready) { this._ready = true; this._emit('onReady'); }
    this._warmNight(token);
  }

  /** Cópia profunda da planta atual, com as edições. */
  getPlan() { return this.plan ? E.clone(this.plan) : null; }

  // ============================================================================================================ modos de ver
  setMode(mode) {
    if (!this._alive || !MODES.includes(mode)) return;
    if (this._tour) this.stopTour();
    if (mode === this._mode) return;
    this._fly = null;
    this._abortGesture();
    if (this._mode === 'caminhar') this._leaveWalkView();
    this._mode = mode;
    if (mode === 'caminhar') {
      this._enterWalkView();
      if (this.plan) this._placeWalker(this._walkStart());                    // entra pela porta da frente; focusRoom leva a outro cômodo
      if (this._touchy) this.stick.show(true);
      try { this.canvas.focus({ preventScroll: true }); } catch { /* sem foco, as teclas valem com o ponteiro em cima */ }
    } else if (mode === 'planta') {
      if (!this._planFitted) this._fitPlan();
      if (this.house && this._walls === 'recorte') this.house.setWallMode('recorte');   // de cima não há "frente": paredes inteiras
      this._syncMounted();
    }
    this._syncControls();
    this._updateLabels();
    this._setHover(null);
    this._lampsFollow(true);
    this._shadow();
    this.invalidate();
    this._emit('onMode', mode);
  }

  setWalls(mode) {
    if (!this._alive || !WALL_MODES.includes(mode)) return;
    if (this._walkView) this._walkView.walls = mode;                           // quem sair do caminhar volta para o que foi pedido
    this._walls = mode;
    if (this.house) this.house.setWallMode(mode);
    this._syncMounted();
    this._shadow();
    this.invalidate();
  }

  setTime(t) {
    if (!this._alive || !TIMES[t]) return;
    this._time = t;
    this.stage.setTime(t, this.stage.indoors);
    this._shadowCasters();                                                     // o sol mudou de lado
    this._lampsFollow(true);
    this._shadow();
    this.invalidate();
  }

  setLabels(on) {
    this._labelsOn = !!on;
    this._updateLabels();
  }

  /** As faixas da maquete (em px) que a página cobre com as barras dela: { top, right, bottom, left }. A planta vista de cima
   *  é enquadrada no espaço que sobra livre — senão o alto dela fica embaixo das barras do topo. */
  setInsets(insets) {
    const i = E.isObj(insets) ? insets : {}, px = (v) => Math.max(0, Math.round(Number(v) || 0));
    this._insets = { top: px(i.top), right: px(i.right), bottom: px(i.bottom), left: px(i.left) };
  }

  /** null = todos os pavimentos; com um id, mostra esse e os de baixo. */
  setLevel(levelId) {
    if (!this._alive || !this.plan) return;
    this._level = levelId != null && this.idx.levels.has(String(levelId)) ? String(levelId) : null;
    this._applyLevels();
    this._lampsAll();
    this._refreshOutlines();
    this._shadow();
    this.invalidate();
  }

  setEditing(on) {
    on = !!on;
    if (!this._alive || on === this._editing) return;
    if (on && this._tour) this.stopTour();
    if (!on) this._abortGesture();
    this._editing = on;
    this._setHover(null);
    if (this._hoverAt) this._queueHover(this._hoverAt[0], this._hoverAt[1]);
    this.invalidate();
  }

  /** A vista do modo caminhar: 'personagem' (o Bip anda pela casa e a câmera vai atrás) ou 'olhos' (primeira pessoa). Fora
   *  do caminhar, só guarda a escolha para a próxima vez. Caminhando, troca no mesmo lugar (a tecla V faz o mesmo). */
  setWalkView(view) {
    if (!this._alive || !WALK_VIEWS.includes(view) || view === this._walkPref) return;
    if (this._tour) this.stopTour();
    this._walkPref = view;
    this.walker.pace = PACE[view];
    if (this._walkView) {
      const w = this.walker;
      if (view === 'olhos') { w.yaw = this.follow.heading; w.pitch = -0.06; }  // olha para onde a câmera do personagem olhava
      else this.follow.reset(_v1.set(w.x, w.y + HEAD, w.z), w.yaw);          // e a câmera do personagem nasce atrás do olhar
      this._applyWalkView();
    }
    this._emit('onWalkView', view);
    this._emit('onMode', this._mode);
  }

  // ============================================================================================================ ir até
  /** Voa até enquadrar o cômodo (null = a casa inteira) e o deixa em foco no recorte das paredes. */
  focusRoom(roomId) {
    if (!this._alive || !this.plan) return;
    const room = roomId != null ? this.idx.rooms.get(String(roomId)) : null;
    if (roomId != null && !room) return;
    if (this._tour) this.stopTour();
    this.focusRoomId = room ? room.id : null;
    this._homePending = false;
    if (this._mode === 'caminhar') {
      if (this._walkPref === 'personagem') this._bipToRoom(room);              // o Bip vai andando (correndo, se for longe)
      else if (room) this._walkToRoom(room); else this._placeWalker(this._walkStart());
      return;
    }
    const box = room ? this._roomBox(room) : this._houseBox();
    if (this._mode === 'planta') this._flyPlan(box, room ? 1.3 : 1.06);
    else this._flyOrbit(box, { phi: room ? 50 * DEG : HOME_PHI, margin: room ? 1.1 : 1.04 });
    this.invalidate();
  }

  /** Voa até o móvel, seleciona e destaca. */
  focusItem(itemId) {
    if (!this._alive || !this.plan) return;
    const e = this.items.get(String(itemId));
    if (!e) return;
    if (this._tour) this.stopTour();
    this._homePending = false;
    const it = this.idx.items.get(e.id), room = it ? this.idx.rooms.get(it.room) : null;
    this._setSelection({ kind: 'item', id: e.id });
    this.highlight([e.id]);
    if (room) this.focusRoomId = room.id;
    e.object.updateMatrixWorld(true);
    const wb = new THREE.Box3().copy(e.bounds).applyMatrix4(e.object.matrixWorld);
    if (this._mode === 'caminhar') {
      if (room && this._walkPref === 'personagem') this._bipToItem(it, room);
      else if (room) this._walkToRoom(room, wb.getCenter(new THREE.Vector3()));
      return;
    }
    const c = wb.getCenter(new THREE.Vector3()), s = wb.getSize(new THREE.Vector3());
    const hw = Math.max(s.x, 1.2) / 2, hd = Math.max(s.z, 1.2) / 2;
    const box = { minX: c.x - hw, maxX: c.x + hw, minZ: c.z - hd, maxZ: c.z + hd, minY: wb.min.y, maxY: Math.max(wb.max.y, wb.min.y + 0.8) };
    if (this._mode === 'planta') { this._flyPlan(box, 2.2); return; }
    const ph = new THREE.Spherical().setFromVector3(_v1.copy(this.cams.orbit.position).sub(this.orbit.target)).phi;
    this._flyOrbit(box, { phi: clamp(ph, 40 * DEG, 62 * DEG), margin: 1.5, minDist: 2.4 });
  }

  /** Seleciona sem voar: { kind: 'item' | 'room' | 'opening', id } ou null. */
  select(sel) {
    if (!this._alive || !this.plan) return;
    this._setSelection(sel && typeof sel === 'object' ? sel : null);
  }

  /** Destaca vários móveis (pulso âmbar por ~3 s): o resultado de uma busca. Lista vazia apaga. */
  highlight(itemIds) {
    if (!this._alive) return;
    const ids = [...new Set((Array.isArray(itemIds) ? itemIds : []).map(String))].filter((id) => this.items.has(id)).slice(0, MAX_PULSE);
    this._pulse = ids.length ? { ids, t0: performance.now() } : null;
    while (this._pulseOut.length < ids.length) {
      const o = new Outline(AMBER, 1, 2);
      this.overlay.add(o.group);
      this._pulseOut.push(o);
    }
    this._refreshOutlines();
    this.invalidate();
  }

  // ============================================================================================================ edição
  updateItem(id, patch) {
    const keys = E.isObj(patch) ? Object.keys(patch) : [];
    const reason = keys.length && keys.every((k) => k === 'rot') ? 'girar' : keys.length && keys.every((k) => ['x', 'z', 'room'].includes(k)) ? 'mover' : 'editar';
    return this._change(reason, 'item', String(id), (plan, idx) => this._patchItem(plan, idx, String(id), patch));
  }

  /** Um móvel novo do tipo, com as medidas do catálogo, no cômodo pedido (ou no em foco, ou no que está no meio da tela). */
  addItem(type, roomId = null) {
    if (!this._alive || !this.plan) return null;
    const room = roomId != null ? this.idx.rooms.get(String(roomId)) : this._targetRoom();
    if (!room) return null;
    const wall = this._facingWall();
    const id = this._change('adicionar', 'item', null, (plan, idx) => {
      const it = E.newItem(plan, idx.rooms.get(room.id), String(type || 'objeto'), this.cat, { wall });
      plan.items.push(it);
      return it.id;
    });
    if (id) this._setSelection({ kind: 'item', id });
    return id;
  }

  removeItem(id) {
    return !!this._change('remover', 'item', String(id), (plan, idx) => {
      const it = idx.items.get(String(id));
      if (!it) return false;
      for (const dep of plan.items) if (dep.on === it.id) { dep.on = null; dep.y = 0; }   // o que estava em cima vai para o chão
      plan.items = plan.items.filter((o) => o.id !== it.id);
      return it.id;
    });
  }

  duplicateItem(id) {
    if (!this._alive || !this.plan) return null;
    const nid = this._change('duplicar', 'item', null, (plan, idx) => {
      const it = idx.items.get(String(id));
      if (!it) return false;
      const room = idx.rooms.get(it.room);
      const copy = { ...E.clone(it), id: E.uniqueId(E.slug(it.type, 'objeto'), new Set(plan.items.map((o) => o.id))) };
      const mount = E.mountOf(this.cat, copy);
      if (mount === 'piso' && E.isSolid(this.cat, copy)) [copy.x, copy.z] = E.freeSpot(plan, room, copy, this.cat, it.x + 0.35, it.z + 0.35);
      else if (mount === 'parede') besideOnWall(copy, room, this.cat);
      else { copy.x += 0.2; copy.z += 0.2; }
      E.cleanItem(copy, room, this.cat, true);
      plan.items.push(copy);
      if (mount === 'sobre') restOn(plan, copy, this.cat);
      return copy.id;
    });
    if (nid) this._setSelection({ kind: 'item', id: nid });
    return nid;
  }

  updateRoom(id, patch) {
    return this._change('editar', 'room', String(id), (plan, idx) => {
      const room = idx.rooms.get(String(id));
      if (!room || !E.isObj(patch)) return false;
      const p = { ...patch }, rect = {};
      delete p.id;
      for (const k of ['x', 'z', 'w', 'd']) if (k in p) { const n = Number(p[k]); if (Number.isFinite(n)) rect[k] = n; delete p[k]; }
      const h = 'h' in p ? Number(p.h) : NaN;
      delete p.h;
      if ('level' in p && !idx.levels.has(p.level)) delete p.level;
      Object.assign(room, p);
      E.cleanRoom(room, plan, this.cat);
      if (Object.keys(rect).length) E.setRoomRect(plan, room, rect, this.cat);
      if (Number.isFinite(h)) { room.h = E.r3(clamp(h, 2, 6)); E.fitRoomHeight(plan, room, this.cat); }
      E.refreshLinks(plan);
      return room.id;
    });
  }

  /** Um cômodo novo de 3 × 3 m encostado à direita da casa (ou onde `patch` disser). */
  addRoom(patch = {}) {
    if (!this._alive || !this.plan) return null;
    const focus = this.focusRoomId && this.idx.rooms.get(this.focusRoomId);
    const level = this._level || (focus ? focus.level : null);
    const id = this._change('adicionar', 'room', null, (plan) => {
      const room = E.newRoom(plan, patch, this.cat, level);
      plan.rooms.push(room);
      E.refreshLinks(plan);
      return room.id;
    });
    if (id) this._setSelection({ kind: 'room', id });
    return id;
  }

  /** Tira o cômodo junto com os móveis e as aberturas dele. */
  removeRoom(id) {
    return !!this._change('remover', 'room', String(id), (plan, idx) => {
      if (!idx.rooms.has(String(id))) return false;
      E.dropRoom(plan, String(id));
      E.refreshLinks(plan);
      return String(id);
    });
  }

  updateOpening(id, patch) {
    return this._change('editar', 'opening', String(id), (plan, idx) => {
      const op = idx.openings.get(String(id));
      if (!op || !E.isObj(patch)) return false;
      const p = { ...patch };
      delete p.id;
      for (const k of ['offset', 'width', 'height', 'sill']) if (k in p) { const n = Number(p[k]); if (Number.isFinite(n)) p[k] = n; else delete p[k]; }
      if ('room' in p && !idx.rooms.has(p.room)) delete p.room;
      if ('wall' in p && !E.SIDES.includes(p.wall)) delete p.wall;
      if ('kind' in p && !E.OPENING_KINDS.includes(p.kind)) delete p.kind;
      if (p.kind && p.kind !== op.kind) {                                     // virou outra coisa: peitoril e altura do tipo novo
        if (!('sill' in p)) delete op.sill;
        if (!('height' in p)) delete op.height;
      }
      if (p.main === true) for (const o of plan.openings) o.main = false;     // uma entrada principal só
      Object.assign(op, p);
      E.cleanOpening(op, idx.rooms.get(op.room));
      E.refreshLinks(plan);
      return op.id;
    });
  }

  addOpening(roomId, wall = 'n', kind = 'porta') {
    if (!this._alive || !this.plan) return null;
    const side = E.SIDES.includes(wall) ? wall : this._facingWall();
    const id = this._change('adicionar', 'opening', null, (plan, idx) => {
      const room = idx.rooms.get(String(roomId));
      if (!room) return false;
      const op = E.newOpening(plan, room, side, kind);
      plan.openings.push(op);
      E.refreshLinks(plan);
      return op.id;
    });
    if (id) this._setSelection({ kind: 'opening', id });
    return id;
  }

  removeOpening(id) {
    return !!this._change('remover', 'opening', String(id), (plan, idx) => {
      if (!idx.openings.has(String(id))) return false;
      plan.openings = plan.openings.filter((o) => o.id !== String(id));
      return String(id);
    });
  }

  undo() { return this._travel('undo'); }
  redo() { return this._travel('redo'); }
  canUndo() { return this.history.canUndo; }
  canRedo() { return this.history.canRedo; }

  // ============================================================================================================ passeio
  /** Percorre os cômodos na ordem de plan.path. Na vista de personagem quem conduz é o Bip: anda de cômodo em cômodo pelo
   *  caminho de verdade (portas, escadas) e para em cada um enquanto a câmera olha em volta; na de olhos, em primeira pessoa.
   *  Qualquer clique ou tecla encerra. */
  startTour() {
    if (!this._alive || !this.plan || this._tour || !this.plan.rooms.length) return;
    this._fly = null;
    this._abortGesture();
    const stops = this._tourPlan();
    if (!stops.length) return;
    const w = this.walker;
    this._tourBack = { mode: this._mode, walking: !!this._walkView, walker: this._walkView ? { x: w.x, z: w.z, yaw: w.yaw, pitch: w.pitch, level: w.level } : null };
    this._setHover(null);
    this._enterWalkView();
    this._tourStops = stops;
    const onStop = (i) => this._tourArrive(i);
    if (this._walkPref === 'personagem') { w.stop(); this._tour = new Guide(stops, { pause: 2.6, speed: 1.7, onStop }); }
    else this._tour = new Tour(stops, { speed: 1.2, pause: 2.5, onStop });
    this.stick.show(false);
    this._keys.clear();
    this._syncControls();
    this._updateLabels();
    this._kick();
  }

  stopTour() {
    if (!this._tour) return;
    const guided = this._tour instanceof Guide;
    this._tour = null;
    this.follow.sweep = 0;
    const back = this._tourBack || { mode: this._mode, walker: null, walking: false };
    this._tourBack = null;
    if (guided) {                                                              // o Bip conduzia: fica onde o passeio parou
      this.walker.stop();
      if (back.walking) { if (this._touchy) this.stick.show(true); } else this._leaveWalkView();
    } else if (back.walker) {                                                  // estava caminhando: volta para onde estava
      const s = back.walker;
      this._placeWalker({ level: s.level, x: s.x, z: s.z, yaw: s.yaw, pitch: s.pitch });
      if (this._touchy) this.stick.show(true);
    } else this._leaveWalkView();
    this._syncControls();
    this._updateLabels();
    this._updateIndoors();
    this._lampsFollow(true);
    this.invalidate();
    this._emit('onTour', null);
  }

  // ============================================================================================================ foto, tamanho, fim
  /** PNG do que está na tela (sem os contornos de seleção), desenhado agora: não depende de preserveDrawingBuffer. */
  screenshot() {
    if (!this._alive) return Promise.reject(new Error('o visualizador já foi fechado'));
    this._draw({ clean: true });
    const out = new Promise((resolve, reject) => {
      try { this.canvas.toBlob((b) => (b ? resolve(b) : reject(new Error('o navegador não gerou a imagem'))), 'image/png'); } catch (err) { reject(err); }
    });
    this.invalidate();                                                         // o próximo quadro volta com os contornos
    return out;
  }

  resize() {
    if (!this._alive) return;
    const w = Math.round(this.container.clientWidth), h = Math.round(this.container.clientHeight);
    if (!w || !h) return;
    const pr = Math.min(window.devicePixelRatio || 1, 2);
    if (w !== this._w || h !== this._h || pr !== this._pr) {
      this._w = w; this._h = h; this._pr = pr;
      this.renderer.setPixelRatio(pr);
      this.renderer.setSize(w, h, false);
      if (this.post) this.post.setSize(w, h, pr);
      for (const c of [this.cams.orbit, this.cams.walk]) { c.aspect = w / h; c.updateProjectionMatrix(); }
      if (this._walkView && this._walkPref === 'personagem') { this.cams.walk.fov = this._bipFov(); this.cams.walk.updateProjectionMatrix(); }
      this._planFrustum();
      this.labels.setSize(w, h);
      this._motionFast = w * h * pr * pr > 2.6e6;                              // um palpite pelo tamanho; o quadro medido decide depois
      this._motion = null;
    }
    if (this._homePending && this.plan) { this._homePending = false; this._homeView(); }
    this.invalidate();
  }

  dispose() {
    if (!this._alive) return;
    this._alive = false;
    for (const id of [this._raf, this._hoverRaf, this._resizeRaf]) if (id) cancelAnimationFrame(id);
    this._raf = this._hoverRaf = this._resizeRaf = 0;
    if (this._ro) this._ro.disconnect();
    for (const [t, type, fn, o] of this._on) t.removeEventListener(type, fn, o);
    this._on = [];
    for (const c of [this.orbit, this.planCtl]) {
      c.removeEventListener('change', this._onCtlChange);
      c.removeEventListener('start', this._onCtlStart);
      c.removeEventListener('end', this._onCtlEnd);
      c.dispose();
    }
    this._tour = this._fly = this._drag = this._gesture = this._pulse = null;
    for (const e of this.items.values()) disposeObject(e.object);
    this.items.clear();
    for (const lots of this._lots.values()) lots.dispose();
    this._lots.clear();
    if (this.house) { this.house.dispose(); this.house = null; }
    for (const obj of this._labelObjs.values()) obj.removeFromParent();
    this._labelObjs.clear();
    for (const o of [this._outSel, this._outHover, ...this._pulseOut]) o.dispose();
    this.avatar.dispose();
    this.stick.dispose();
    if (this.post) this.post.dispose();
    this.stage.dispose();
    this.renderer.dispose();
    this.renderer.forceContextLoss();
    for (const el of this._made) el.remove();
    this.opts = {};                                                            // nenhum aviso sai daqui para a frente
  }

  // ============================================================================================================ laço de quadros
  invalidate() {
    this._dirty = true;
    this._kick();
  }

  _kick() { if (!this._raf && this._alive) this._raf = requestAnimationFrame(this._tick); }

  _frame(now) {
    this._raf = 0;
    if (!this._alive || this._compiling) return;                              // o setPlan desenha quando os programas ficarem prontos
    const dt = this._last ? clamp((now - this._last) / 1000, 0, 0.05) : 1 / 60;
    let busy = false, moving = false;                                          // moving: a câmera anda (busy: algo ainda anima)
    if (this._fly) moving = this._stepFly(dt) || moving;
    if (this._tour) moving = this._stepTour(dt) || moving;
    else if (this._mode === 'caminhar') moving = this._stepWalk(dt) || moving;
    else if (!this._fly && this._ctl().update()) {                             // o amortecimento ainda está levando a câmera…
      if (this._held || !this._settled) moving = true;
      else busy = true;                                                        // …o rastro dele, depois que a oclusão voltou, não é movimento
    }
    if (this._pulse) busy = this._stepPulse(now) || busy;                      // o pulso do destaque só acende contornos
    busy = busy || moving;
    // Em movimento, numa tela grande demais para a pós a 60 quadros, desenha o quadro direto (sem a oclusão); assim que
    // tudo para, os quadros refinados, com ela — que entra aos poucos (AO_FADE), senão os cantos escureceriam de uma vez no
    // fim de cada giro (e o rastro do amortecimento, que ainda mexe a câmera de leve de vez em quando, a faria piscar). O
    // olhar arrastado do caminhar e os arrastos da edição também são movimento: o refinado sai quando o ponteiro para um pouco.
    const fast = (moving || now - this._inputAt < INPUT_SETTLE) && !!this.post && this._motionFast;
    if (fast) { this._aoFrom = 0; this._settled = false; } else if (this._rough) { this._aoFrom = now; this._settled = true; }
    const ao = this._aoFrom ? Math.min(1, (now - this._aoFrom) / AO_FADE) : 1;
    if (this._dirty || busy || (this._rough && !fast) || this._aoFrom) {
      this._dirty = false;
      this._draw({ fast, ao: THREE.MathUtils.smoothstep(ao, 0, 1) });
      this._rough = fast;
      if (ao >= 1) this._aoFrom = 0;
    }
    if (moving && !fast && this.post && this._last) {                          // a pós aguenta o movimento? mede de verdade
      const m = this._motion || (this._motion = { n: 0, sum: 0 });
      m.n += 1;
      m.sum += now - this._last;
      if (m.n >= 12) { if (m.sum / m.n > 26) this._motionFast = true; m.n = 0; m.sum = 0; }
    }
    this._last = busy ? now : 0;
    if (busy || this._rough || this._aoFrom) this._kick();
  }

  /** `ao`: quanto da oclusão entra (0–1) — menos só enquanto ela chega depois de um movimento. */
  _draw({ clean = false, fast = false, ao = 1 } = {}) {
    if (!this._w || !this._h) return;
    const r = this.renderer, cam = this._camera();
    r.info.reset();
    if (this._walkView) this._bipCutaway();
    else if (this.house && this._mode === 'orbita' && this._walls === 'recorte') {
      if (this.house.updateCutaway(this.cams.orbit.position, this.focusRoomId)) { this._syncMounted(); this._shadow(); }
    }
    this._lampsFollow(false);
    const outlines = [this._outSel, this._outHover, ...this._pulseOut];
    for (const o of outlines) o.update(cam, this._h);
    this.stage.frame(cam);
    if (this.post && !fast) this.post.render(cam, ao); else r.render(this.scene, cam);
    if (!clean && outlines.some((o) => o.visible)) {
      r.autoClear = false;
      r.render(this.overlay, cam);
      r.autoClear = true;
    }
    this._declutter(cam);
    this.labels.render(this.labelScene, cam);
    this._calls = r.info.render.calls;
    this._frames++;
  }

  _camera() { return this._walkView ? this.cams.walk : this._mode === 'planta' ? this.cams.plan : this.cams.orbit; }
  _ctl() { return this._mode === 'planta' ? this.planCtl : this.orbit; }
  _shadow() { this.renderer.shadowMap.needsUpdate = true; }

  _syncControls() {
    const free = !this._walkView && !this._drag;
    this.orbit.enabled = free && this._mode === 'orbita';
    this.planCtl.enabled = free && this._mode === 'planta';
  }

  _emit(name, ...args) {
    if (!this._alive) return;
    const fn = this.opts[name];
    if (typeof fn !== 'function') return;
    try { fn(...args); } catch (err) { console.warn(`casa3d: ${name} falhou`, err); }
  }

  /** Compila em paralelo (KHR_parallel_shader_compile: a página não trava) os programas que os quadros vão pedir. O programa
   *  depende de onde se desenha: com a pós, a cena vai para o alvo dela (sem mapeamento de tons, em linear) — compilar só
   *  para a tela deixaria o primeiro quadro compilando tudo de novo, parado; a tela serve ao desenho rápido do movimento.
   *  `night`: com as lâmpadas acesas (mais luzes na cena também é outro programa). */
  _precompile(night = false) {
    const r = this.renderer;
    if (typeof r.compileAsync !== 'function') return Promise.resolve();
    const lamps = this.stage.lampGroup, was = lamps.visible, prev = r.getRenderTarget(), cam = this._camera(), jobs = [];
    lamps.visible = !!night;
    try {
      for (const target of this.post ? [this.post.target, null] : [null]) {
        r.setRenderTarget(target);
        jobs.push(r.compileAsync(this.scene, cam));
      }
    } finally {
      r.setRenderTarget(prev);
      lamps.visible = was;
    }
    return Promise.all(jobs);
  }

  /** A primeira noite não pode parar a página por segundos: as variantes com as lâmpadas acesas compilam em segundo plano,
   *  logo depois que a casa aparece (de dia; à noite elas já são as do primeiro quadro). */
  _warmNight(token) {
    if (this.stage.night) return;
    setTimeout(() => {
      if (!this._alive || token !== this._planToken || this.stage.night) return;
      this._precompile(true).catch(() => { /* compila na troca, então */ });
    }, 700);
  }

  // ============================================================================================================ montagem da cena
  _buildHouse() {
    const t0 = performance.now();
    let house;
    try {
      house = buildHouse(this.plan, { wallMode: this._walls, ceilings: this._eyes() });
    } catch (err) {
      console.warn('casa3d: a arquitetura não montou — fica só o piso dos cômodos', err);
      house = hollowHouse(this.plan);
    }
    if (this.house) this.house.dispose();
    this.house = house;
    this.world.add(house.group);
    // pelo contrato da casa (o grupo de cada trecho, o teto de cada cômodo), não pelos nomes internos das malhas
    this._segs = new Map(house.segments.map((s) => [s.group, s]));
    this._ceilings = new Set([...house.rooms.values()].map((r) => r.ceiling).filter(Boolean));
    if (this._eyes()) this._ceilShadows(true);
    for (const [id, g] of this._levelGroups) {
      if (this.idx.levels.has(id)) continue;
      const lots = this._lots.get(id);
      if (lots) { lots.dispose(); this._lots.delete(id); }
      g.removeFromParent();
      this._levelGroups.delete(id);
    }
    for (const lv of this.plan.levels) this._levelGroup(lv.id);
    house.group.updateMatrixWorld(true);
    this._archStale = false;
    this._dropNav();
    this._builtAt = performance.now();
    this._buildMs = this._builtAt - t0;
    this._applyLevels(true);
  }

  _levelGroup(id) {
    let g = this._levelGroups.get(id);
    if (!g) {
      g = new THREE.Group();
      g.name = `moveis:${id}`;
      this.furniture.add(g);
      this._levelGroups.set(id, g);
    }
    const lv = this.idx.levels.get(id);
    g.position.y = lv ? lv.elevation : 0;
    g.updateMatrixWorld(true);
    return g;
  }

  _levelOf(id) { return (this.idx && this.idx.levels.get(id)) || (this.plan && this.plan.levels[0]) || { id: 'terreo', elevation: 0 }; }

  _lotsFor(levelId) {
    let lots = this._lots.get(levelId);
    if (!lots) this._lots.set(levelId, (lots = new FurnitureBatches(this._levelGroup(levelId))));
    return lots;
  }

  /** Monta o móvel e o põe no lugar; as peças que vão para os lotes ficam em `entry.parts` até alguém entregá-las. */
  _makeEntry(it) {
    this._dropItem(it.id);
    const room = this.idx.rooms.get(it.room);
    if (!room) return null;
    let made;
    try { made = makeBatchedItem(it); } catch (err) {
      console.warn(`casa3d: o móvel “${it.id}” não montou`, err);
      return null;
    }
    const entry = { id: it.id, item: it, object: made.object, lamps: made.lamps, bounds: made.bounds, level: room.level, mount: 'piso', handles: [], parts: made.parts };
    this.items.set(it.id, entry);
    this._placeItem(entry);
    return entry;
  }

  _makeItem(it) {
    const e = this._makeEntry(it);
    if (!e) return null;
    e.handles = this._lotsFor(e.level).add(e.id, e.parts, e.object.matrix, e.object.visible);
    e.parts = null;
    return e;
  }

  /** A casa inteira de uma vez: o espaço dos lotes é reservado antes (nada de crescer aos pedaços). */
  _makeAll(list) {
    const byLevel = new Map();
    for (const it of list) {
      const e = this._makeEntry(it);
      if (!e) continue;
      if (!byLevel.has(e.level)) byLevel.set(e.level, []);
      byLevel.get(e.level).push(e);
    }
    for (const [level, entries] of byLevel) {
      const lots = this._lotsFor(level);
      lots.reserve(entries.map((e) => e.parts));
      for (const e of entries) {
        e.handles = lots.add(e.id, e.parts, e.object.matrix, e.object.visible);
        e.parts = null;
      }
    }
  }

  _dropItem(id) {
    const e = this.items.get(id);
    if (!e) return;
    const lots = this._lots.get(e.level);
    if (lots && e.handles.length) lots.remove(e.handles);
    e.object.removeFromParent();
    disposeObject(e.object);
    this.items.delete(id);
  }

  _placeItem(e) {
    if (!e) return;
    const it = this.idx.items.get(e.id) || e.item;
    e.item = it;
    const room = this.idx.rooms.get(it.room);
    if (!room) return;
    if (room.level !== e.level) { this._makeItem(it); return; }                // mudou de pavimento: as peças vão para os lotes de lá
    e.mount = E.mountOf(this.cat, it);
    const g = this._levelGroup(room.level);
    if (e.object.parent !== g) g.add(e.object);
    e.object.position.set(room.x + it.x, E.baseY(it, room, this.idx.items, this.cat), room.z + it.z);
    e.object.rotation.set(0, (Number(it.rot) || 0) * DEG, 0);
    e.object.updateMatrixWorld(true);
    if (e.handles.length) this._lots.get(e.level).setMatrix(e.handles, e.object.matrix);
  }

  /** Depois de mexer na cena: o que depende da posição das coisas (lâmpadas, colisão, sombra, terreno, contornos). */
  _afterSceneChange({ fit = false } = {}) {
    this._syncMounted();
    this._lampsAll();
    this._dropNav();
    if (this._walkView && !this._tour && this.walker.route) this._replan();   // um móvel mudou de lugar: o caminho em curso se refaz
    if (fit) this._fitStage();
    this._refreshOutlines();
    this._shadow();
    this.invalidate();
  }

  _bounds() {
    const b = this.house && this.house.bounds, box = new THREE.Box3();
    if (b && b.maxX > b.minX && b.maxZ > b.minZ) box.set(_v1.set(b.minX, 0, b.minZ), _v2.set(b.maxX, Math.max(b.maxY, 0.5), b.maxZ));
    const one = new THREE.Box3();                                              // os móveis pela caixa de cada um (os lotes não sabem de onde vêm)
    for (const e of this.items.values()) box.union(one.copy(e.bounds).applyMatrix4(e.object.matrixWorld));
    if (box.isEmpty()) box.set(_v1.set(-4, 0, -4), _v2.set(4, 2.7, 4));     // planta vazia: um terreno do tamanho de um cômodo grande
    return { minX: box.min.x, maxX: box.max.x, minY: Math.min(0, box.min.y), maxY: box.max.y, minZ: box.min.z, maxZ: box.max.z };
  }

  _fitStage() {
    const b = this._bounds();
    this.stage.fit(b, this._frontAngle());
    const size = Math.max(5, Math.hypot(b.maxX - b.minX, b.maxZ - b.minZ));
    const cx = (b.minX + b.maxX) / 2, cz = (b.minZ + b.maxZ) / 2;
    Object.assign(this.orbit, { minDistance: Math.max(1.2, size * 0.05), maxDistance: size * 3 + 12, maxTargetRadius: size * 0.8 + 4 });
    this.orbit.cursor.set(cx, 0, cz);
    this.planCtl.cursor.set(cx, 0, cz);
    this.planCtl.maxTargetRadius = size * 0.8 + 6;
    this.cams.orbit.far = Math.max(400, size * 14);
    this.cams.orbit.updateProjectionMatrix();
  }

  /** Para onde a frente da casa olha (0 = sul): a parede da entrada principal, ou o sul. */
  _frontAngle() {
    const ANGLE = { s: 0, n: Math.PI, l: Math.PI / 2, o: -Math.PI / 2 };
    const main = this.plan && this.plan.openings.find((o) => o.main && this.idx.rooms.has(o.room));
    if (!main) return 0;
    const room = this.idx.rooms.get(main.room), [lx, lz] = E.wallPoint(room, main.wall, main.offset, -0.5);
    const x = room.x + lx, z = room.z + lz;
    // a meio metro para fora da parede ainda é casa? então essa parede é interna: vale o lado da casa em que a porta fica
    if (!this.plan.rooms.some((r) => r.level === room.level && !r.outdoor && x > r.x && x < r.x + r.w && z > r.z && z < r.z + r.d)) return ANGLE[main.wall];
    const b = this.house.bounds, dx = x - (b.minX + b.maxX) / 2, dz = z - (b.minZ + b.maxZ) / 2;
    return Math.abs(dx) > Math.abs(dz) ? (dx > 0 ? ANGLE.l : ANGLE.o) : dz > 0 ? ANGLE.s : ANGLE.n;
  }

  _houseBox() {
    const b = this._bounds();
    return { minX: b.minX, maxX: b.maxX, minZ: b.minZ, maxZ: b.maxZ, minY: 0, maxY: b.maxY };
  }

  _roomBox(room) {
    const y = this._levelOf(room.level).elevation;
    return { minX: room.x, maxX: room.x + room.w, minZ: room.z, maxZ: room.z + room.d, minY: y, maxY: y + Math.min(room.h, 2.2) };
  }

  _applyLevels(quiet = false) {
    if (!this.plan) return;
    for (const lv of this.plan.levels) {
      const on = this._levelShown(lv.id);
      if (this.house) this.house.setLevelVisible(lv.id, on);
      const g = this._levelGroups.get(lv.id);
      if (g) g.visible = on;
    }
    if (!quiet) this._updateLabels();
  }

  _levelShown(id) {
    const ref = this._walkCap != null ? this._walkCap : this._level;          // o Bip andando lá embaixo: os de cima somem, como no setLevel
    if (ref == null || !this.idx) return true;
    const cur = this.idx.levels.get(ref), lv = this.idx.levels.get(id);
    return !cur || !lv || lv.elevation <= cur.elevation + 1e-3;
  }

  /** Quadros, cortinas e armários aéreos acompanham as paredes; lustres somem junto com as paredes baixas. (E as paredes
   *  cortadas acertam a sombra que fazem.) */
  _syncMounted() {
    if (!this.idx) return;
    this._shadowCasters();
    const low = this._walls === 'meia' || this._walls === 'planta', bip = !!this._walkView && this._walkPref === 'personagem';
    let changed = false;
    for (const e of this.items.values()) {
      let on = true;
      if (bip && e.item.type === 'bip') on = false;                           // o Bip está andando pela casa: o de enfeite sai de cena
      else if (e.mount === 'parede' || e.mount === 'teto') {
        if (low) on = false;
        else if (e.mount === 'parede' && this.house && (!this._walkView || bip)) {
          const it = e.item, room = this.idx.rooms.get(it.room);
          if (room) {
            const a = (Number(it.rot) || 0) * DEG, back = it.d / 2 + 0.03;
            const seg = this.house.segmentNear(room.level, room.x + it.x - Math.sin(a) * back, room.z + it.z - Math.cos(a) * back, 0.35);
            if (seg && seg.lowered) on = false;
          }
        }
      }
      if (e.object.visible !== on) {
        e.object.visible = on;
        if (e.handles.length) this._lots.get(e.level).setVisible(e.handles, on);
        changed = true;
      }
    }
    for (const e of this.items.values()) {                                      // o que está sobre um que sumiu (o vaso na prateleira da parede baixada) some junto
      let base = e.item.on ? this.items.get(e.item.on) : null;
      for (let hop = 0; base && base.object.visible && base.item.on && hop < 4; hop++) base = this.items.get(base.item.on);
      if (base && !base.object.visible && e.object.visible) {
        e.object.visible = false;
        if (e.handles.length) this._lots.get(e.level).setVisible(e.handles, false);
        changed = true;
      }
    }
    if (changed) this._shadow();
  }

  /** A parede de fora rebaixada pelo recorte (ou pelos modos meia/planta) que dá as costas para o sol faria a sombra da casa
   *  no terreno virar um pente (só as divisórias fariam sombra). Ela volta a fazer sombra inteira — só para o sol, numa
   *  camada que a câmera não vê e o clique ignora —, e por dentro os cômodos continuam claros. */
  _shadowCasters() {
    const forced = this._shadowOnly, stale = new Set(forced);
    forced.clear();
    const house = this.house, setLayer = (g, layer) => g.traverse((o) => o.layers.set(layer));
    if (house && house.segments.length) {
      const sun = this.stage.sun, dx = sun.position.x - sun.target.position.x, dz = sun.position.z - sun.target.position.z;
      const mode = this._walls, key = (seg) => (mode === 'planta' ? 'baixa' : mode === 'meia' ? 'meia' : seg.lowered ? 'baixa' : 'cheia');
      for (const seg of house.segments) {
        const full = seg.group.children.find((g) => g.name === 'cheia');
        if (!full) continue;
        const active = seg.group.children.find((g) => g.name === key(seg)) || full;
        if (active === full) continue;                                         // a parede inteira já é a que aparece
        stale.delete(full);
        const away = seg.exterior && seg.normal.x * dx + seg.normal.z * dz < 0;
        full.visible = away;
        if (away) { setLayer(full, SHADOW_ONLY); forced.add(full); }
        else setLayer(full, 0);
      }
    }
    for (const g of stale) setLayer(g, 0);                                     // voltaram a aparecer: camada normal
  }

  _ceilShadows(on) {
    // de dentro, o teto faz sombra: o sol entra pelas janelas e a casa ganha luz de interior
    if (!this.house) return;
    for (const r of this.house.rooms.values()) if (r.ceiling) r.ceiling.castShadow = !!on;
  }

  // ---------------------------------------------------------------------------------------------------------- lâmpadas da noite
  _lampsAll() {
    if (!this.idx) return;
    const lamps = [];
    for (const e of this.items.values()) {
      if (!e.lamps.length || !this._levelShown(e.level)) continue;
      e.object.updateMatrixWorld(true);
      e.lamps.forEach((l, i) => lamps.push({ key: `${e.id}#${i}`, position: l.position.clone().applyMatrix4(e.object.matrixWorld), color: l.color, power: l.power }));
    }
    if (this.house) {
      for (const [id, r] of this.house.rooms) {
        if (!r.ceiling || !this._levelShown(r.level)) continue;
        const found = collectLamps(r.ceiling);                                // o plafon dos cômodos sem lustre
        r.ceiling.updateMatrixWorld(true);
        found.forEach((l, i) => lamps.push({ key: `teto:${id}#${i}`, position: l.position.applyMatrix4(r.ceiling.matrixWorld), color: l.color, power: l.power }));
      }
    }
    const focus = this._lampFocus();
    this.stage.setLamps(lamps, focus);
    this._lampAt.copy(focus);
  }

  _lampFocus() {
    if (this._tour instanceof Tour) return _v4.set(this._tour.x, this._tour.elevation + 1.2, this._tour.z);
    if (this._walkView) return _v4.set(this.walker.x, this.walker.y + 1.2, this.walker.z);
    const room = this.focusRoomId && this.idx && this.idx.rooms.get(this.focusRoomId);
    if (room) return _v4.set(room.x + room.w / 2, this._levelOf(room.level).elevation + 1.2, room.z + room.d / 2);
    return _v4.copy(this._mode === 'planta' ? this.planCtl.target : this.orbit.target);
  }

  /** As luzes de verdade vão para as lâmpadas mais perto de onde se olha (só troca quando o foco anda um pouco). */
  _lampsFollow(force) {
    if (!this.stage.night) return;
    const f = this._lampFocus();
    if (!force && f.distanceToSquared(this._lampAt) < 1.2) return;
    this.stage.assignLamps(f);
    this._lampAt.copy(f);
  }

  // ---------------------------------------------------------------------------------------------------------- rótulos
  /** Um rótulo por cômodo, no centro do piso: atualiza os que já existem (o arrasto de um cômodo não recria o DOM). */
  _syncLabels() {
    const seen = new Set();
    for (const r of this.plan.rooms) {
      seen.add(r.id);
      let obj = this._labelObjs.get(r.id);
      if (!obj) {
        const el = document.createElement('div');
        el.className = 'c3d-label';
        el.dataset.room = r.id;
        const name = document.createElement('span'), area = document.createElement('span');
        name.className = 'c3d-label-name';
        area.className = 'c3d-label-area';
        el.append(name, area);
        const id = r.id;
        el.addEventListener('click', (ev) => { ev.stopPropagation(); this._labelClick(id); });
        el.addEventListener('pointerdown', (ev) => ev.stopPropagation());
        obj = new CSS2DObject(el);
        obj.userData.name = name;
        obj.userData.area = area;
        this.labelScene.add(obj);
        this._labelObjs.set(r.id, obj);
      }
      const text = areaText(r);
      if (obj.userData.name.textContent !== r.name) { obj.userData.name.textContent = r.name; obj.userData.size = null; }   // medido de novo (_declutter)
      if (obj.userData.area.textContent !== ` · ${text}`) { obj.userData.area.textContent = ` · ${text}`; obj.userData.size = null; }
      obj.element.title = `${r.name} · ${text}`;
      obj.userData.level = r.level;
      obj.position.set(r.x + r.w / 2, this._levelOf(r.level).elevation + 0.05, r.z + r.d / 2);
    }
    for (const [id, obj] of this._labelObjs) if (!seen.has(id)) { obj.removeFromParent(); this._labelObjs.delete(id); }
    this._updateLabels();
    this._paintLabelSel();
  }

  _updateLabels() {
    this.labelScene.visible = this._labelsOn && !this._walkView;
    for (const obj of this._labelObjs.values()) obj.visible = this._levelShown(obj.userData.level);
    this.invalidate();
  }

  /** Rótulos que se encostariam na tela (a casa de longe, a tela pequena, um sobrado visto de lado): na ordem — o cômodo
   *  selecionado, o em foco, depois os maiores —, cada um fica inteiro se couber; senão só com o nome; senão some até a câmera
   *  abrir espaço. As medidas de cada rótulo são lidas uma vez (de novo só quando o texto muda). */
  _declutter(cam) {
    if (!this.labelScene.visible || !this._labelObjs.size || !this._w || !this.idx) return;
    const W = this._w, H = this._h, sel = this._sel && this._sel.kind === 'room' ? this._sel.id : null, list = [], placed = [];
    for (const [id, obj] of this._labelObjs) {
      if (!obj.visible) continue;
      _v1.copy(obj.position).project(cam);
      if (_v1.z < -1 || _v1.z > 1) continue;
      const el = obj.element, u = obj.userData;
      if (!u.size && el.offsetWidth && !el.classList.contains('is-compact')) u.size = [el.offsetWidth, el.offsetHeight, u.area.offsetWidth + 6];
      const chars = (u.name.textContent || '').length, [w, h, aw] = u.size || [26 + 7 * (chars + (u.area.textContent || '').length), 24, 7 * (u.area.textContent || '').length];
      const room = this.idx.rooms.get(id), x = ((_v1.x + 1) / 2) * W, y = ((1 - _v1.y) / 2) * H;
      list.push({ el, x, y, w, h, aw, rank: id === sel ? 2 : id === this.focusRoomId ? 1 : 0, area: room ? room.w * room.d : 0 });
    }
    list.sort((a, b) => b.rank - a.rank || b.area - a.area);
    const free = (x0, x1, y0, y1) => !placed.some((p) => x0 < p[1] && x1 > p[0] && y0 < p[3] && y1 > p[2]);
    for (const L of list) {
      const y0 = L.y - L.h / 2 - 2, y1 = L.y + L.h / 2 + 2;
      let fit = 'full', x0 = L.x - L.w / 2 - 3, x1 = L.x + L.w / 2 + 3;
      if (L.rank < 2 && !free(x0, x1, y0, y1)) {                               // o selecionado não encolhe nem some
        const cw = Math.max(L.h, L.w - L.aw), c0 = L.x - cw / 2 - 3, c1 = L.x + cw / 2 + 3;
        if (free(c0, c1, y0, y1)) { fit = 'compact'; x0 = c0; x1 = c1; } else fit = 'none';
      }
      if (fit !== 'none') placed.push([x0, x1, y0, y1]);
      L.el.classList.toggle('is-compact', fit === 'compact');
      L.el.classList.toggle('is-crowded', fit === 'none');
    }
  }

  _paintLabelSel() {
    const id = this._sel && this._sel.kind === 'room' ? this._sel.id : null;
    for (const [rid, obj] of this._labelObjs) obj.element.classList.toggle('is-sel', rid === id);
  }

  _labelClick(id) {
    if (!this._alive) return;
    if (this._tour) { this.stopTour(); return; }
    this._setSelection({ kind: 'room', id });
    this.focusRoom(id);
  }

  // ============================================================================================================ seleção e realce
  _exists(s) {
    if (!s || !this.idx) return false;
    const map = { item: this.idx.items, room: this.idx.rooms, opening: this.idx.openings }[s.kind];
    return !!map && map.has(s.id) && (s.kind !== 'item' || this.items.has(s.id));
  }

  _selObj(s) {
    const map = { item: this.idx.items, room: this.idx.rooms, opening: this.idx.openings }[s.kind];
    return { kind: s.kind, id: s.id, data: E.clone(map.get(s.id)) };
  }

  _setSelection(sel, notify = true) {
    const next = sel && this._exists({ kind: sel.kind, id: String(sel.id) }) ? { kind: sel.kind, id: String(sel.id) } : null;
    const changed = keyOf(next) !== keyOf(this._sel);
    this._sel = next;
    if (next && this._hover && keyOf(next) === keyOf(this._hover)) this._outHover.hide();
    this._refreshOutlines();
    this._paintLabelSel();
    this.invalidate();
    if (changed && notify) this._emit('onSelect', next ? this._selObj(next) : null);
  }

  _setHover(h) {
    const next = h && this._exists(h) ? { kind: h.kind, id: h.id } : null;
    if (keyOf(next) === this._hoverKey) return;
    this._hoverKey = keyOf(next);
    this._hover = next;
    this._refreshOutlines();
    this.invalidate();
    this._emit('onHover', next ? this._selObj(next) : null);
  }

  _refreshOutlines() {
    this._boxFor(this._sel, this._outSel);
    this._boxFor(this._hover && keyOf(this._hover) !== keyOf(this._sel) ? this._hover : null, this._outHover);
    const ids = this._pulse ? this._pulse.ids : [];
    this._pulseOut.forEach((o, i) => this._boxFor(i < ids.length ? { kind: 'item', id: ids[i] } : null, o));
  }

  /** Põe o contorno em volta do que foi escolhido: a caixa do móvel (girada com ele), o piso do cômodo, o vão da abertura. */
  _boxFor(sel, outline) {
    if (!sel || !this.idx) { outline.hide(); return; }
    if (sel.kind === 'item') {
      const e = this.items.get(sel.id);
      if (!e || !this._levelShown(e.level)) { outline.hide(); return; }
      e.object.updateMatrixWorld(true);
      e.object.getWorldPosition(_v1);
      outline.set(_v1, e.object.rotation.y, _v2.copy(e.bounds.min).subScalar(0.015), _v3.copy(e.bounds.max).addScalar(0.015));
    } else if (sel.kind === 'room') {
      const r = this.idx.rooms.get(sel.id);
      if (!r || !this._levelShown(r.level)) { outline.hide(); return; }
      outline.set(_v1.set(0, this._levelOf(r.level).elevation, 0), 0, _v2.set(r.x, 0.012, r.z), _v3.set(r.x + r.w, 0.02, r.z + r.d), true);
    } else {
      const op = this.idx.openings.get(sel.id), r = op && this.idx.rooms.get(op.room);
      if (!r || !this._levelShown(r.level)) { outline.hide(); return; }
      const [lx, lz] = E.wallPoint(r, op.wall, op.offset, 0), along = op.wall === 'n' || op.wall === 's';
      const y0 = op.kind === 'janela' ? op.sill : 0, y1 = y0 + op.height, hw = op.width / 2 + 0.03, t = 0.15;
      outline.set(_v1.set(r.x + lx, this._levelOf(r.level).elevation, r.z + lz), 0,
        along ? _v2.set(-hw, y0, -t) : _v2.set(-t, y0, -hw), along ? _v3.set(hw, y1 + 0.03, t) : _v3.set(t, y1 + 0.03, hw));
    }
  }

  _stepPulse(now) {
    const p = this._pulse, t = (now - p.t0) / 1000;
    if (t >= PULSE_TIME || !p.ids.length) {
      this._pulse = null;
      for (const o of this._pulseOut) o.hide();
      return true;
    }
    const fade = 1 - THREE.MathUtils.smoothstep(t, PULSE_TIME - 0.7, PULSE_TIME);
    const a = (0.3 + 0.7 * (0.5 + 0.5 * Math.cos(t * Math.PI * 2.4))) * fade;
    for (const o of this._pulseOut) o.material.opacity = a;
    return true;
  }

  // ============================================================================================================ câmeras
  /** Enquadra os pontos numa câmera que olha de (theta, phi): o alvo e a distância que deixam o conjunto CENTRADO na tela
   *  ocupando `fill` da altura ou da largura (o que apertar antes). O pivô da órbita desce pela linha de visada até `pivotY`:
   *  a vista é a mesma, mas o giro fica em volta da casa e não de um ponto no ar. */
  _fitView(pts, theta, phi, fill, pivotY) {
    const cam = this.cams.orbit, sp = Math.sin(phi);
    const back = new THREE.Vector3(sp * Math.sin(theta), Math.cos(phi), sp * Math.cos(theta)), fwd = back.clone().negate();
    const right = new THREE.Vector3().crossVectors(fwd, _up);
    if (right.lengthSq() < 1e-8) right.set(1, 0, 0);
    right.normalize();
    const up = new THREE.Vector3().crossVectors(right, fwd);
    const tv = Math.tan((cam.fov * DEG) / 2) * fill, th = tv * cam.aspect;
    const target = new THREE.Box3().setFromPoints(pts).getCenter(new THREE.Vector3());
    let dist = Math.max(0.5, fitDistance(pts, target, theta, phi, cam.fov, cam.aspect) / fill);
    const v = new THREE.Vector3(), eye = new THREE.Vector3();
    for (let i = 0; i < 8; i++) {
      eye.copy(target).addScaledVector(back, dist);
      let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity, inFront = true;
      for (const p of pts) {
        v.copy(p).sub(eye);
        const z = v.dot(fwd);
        if (z < 0.1) { inFront = false; break; }
        const x = v.dot(right) / z, y = v.dot(up) / z;
        x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y);
      }
      if (!inFront) { dist *= 1.5; continue; }
      target.addScaledVector(right, ((x0 + x1) / 2) * dist).addScaledVector(up, ((y0 + y1) / 2) * dist);
      dist *= Math.max((x1 - x0) / 2 / th, (y1 - y0) / 2 / tv, 0.05);
    }
    eye.copy(target).addScaledVector(back, dist);
    if (fwd.y < -0.05) {
      const t = (pivotY - eye.y) / fwd.y;
      if (t > 0.5) { target.copy(eye).addScaledVector(fwd, t); dist = t; }
    }
    return { target, dist };
  }

  _homeView() {
    if (!this.plan) return;
    const b = this._bounds(), cam = this.cams.orbit, ctl = this.orbit;
    const theta = this._frontAngle() + HOME_TURN, phi = HOME_PHI;
    const pts = corners(b.minX, 0, b.minZ, b.maxX, b.maxY, b.maxZ);
    const fit = this._fitView(pts, theta, phi, 0.9, Math.min(0.9, b.maxY * 0.25));
    const target = fit.target, dist = clamp(fit.dist, ctl.minDistance, ctl.maxDistance);
    this._fly = null;
    ctl.target.copy(target);
    cam.position.setFromSpherical(_sph.set(dist, phi, theta)).add(target);
    settle(ctl);
    ctl.update();
    this.focusRoomId = null;
    this._planFitted = false;
    if (this._mode === 'planta') this._fitPlan();
    this.invalidate();
  }

  _fitPlan() {
    const b = this._bounds(), cam = this.cams.plan, ctl = this.planCtl, aspect = this._w && this._h ? this._w / this._h : 1, free = this._freeArea();
    this._planHalf = Math.max(((b.maxZ - b.minZ) / 2 + 0.8) / free.fh, ((b.maxX - b.minX) / 2 + 0.8) / aspect / free.fw, 2);
    this._planFrustum();
    cam.zoom = 1;
    cam.near = 0.5;
    cam.far = b.maxY + 120;
    cam.updateProjectionMatrix();
    const [ox, oz] = this._freeShift(this._planHalf);
    ctl.target.set((b.minX + b.maxX) / 2 - ox, 0, (b.minZ + b.maxZ) / 2 - oz);
    cam.position.set(ctl.target.x, b.maxY + 40, ctl.target.z + 0.002);        // um fio para o sul: o norte fica no alto da tela
    settle(ctl);
    ctl.update();
    this._planFitted = true;
  }

  /** O espaço da maquete que as barras da página deixam livre (setInsets): as frações livres da largura e da altura e o
   *  quanto o meio dele fica para a direita e para baixo do meio da tela (px). Nunca menos de 40% de cada lado. */
  _freeArea() {
    const W = this._w || 1, H = this._h || 1, i = this._insets || { top: 0, right: 0, bottom: 0, left: 0 };
    const fw = clamp((W - i.left - i.right) / W, 0.4, 1), fh = clamp((H - i.top - i.bottom) / H, 0.4, 1);
    const k = (side, a, b) => clamp((a - b) / 2, -side * 0.3, side * 0.3);
    return { fw, fh, dx: k(W, i.left, i.right), dy: k(H, i.top, i.bottom) };
  }

  /** Na planta (câmera de cima, norte no alto da tela), quanto o alvo sai do meio da casa para ela ficar no meio do espaço
   *  livre: [x, z] em metros, com `half` metros do meio da tela até a borda de cima. */
  _freeShift(half) {
    const f = this._freeArea(), k = (2 * half) / (this._h || 1);
    return [f.dx * k, f.dy * k];
  }

  _planFrustum() {
    const cam = this.cams.plan, a = this._w && this._h ? this._w / this._h : 1, h = this._planHalf || 10;
    cam.left = -h * a; cam.right = h * a; cam.top = h; cam.bottom = -h;
    cam.updateProjectionMatrix();
  }

  _flyOrbit(box, { phi = null, margin = 1.08, minDist = 0 } = {}) {
    const cam = this.cams.orbit, ctl = this.orbit;
    const now = new THREE.Spherical().setFromVector3(_v1.copy(cam.position).sub(ctl.target));
    const ph = clamp(phi ?? now.phi, 0.2, MAX_POLAR - 0.04), th = now.theta;
    const pts = corners(box.minX, box.minY, box.minZ, box.maxX, box.maxY, box.maxZ);
    const fit = this._fitView(pts, th, ph, 1 / margin, box.minY + Math.min(0.9, (box.maxY - box.minY) * 0.35));
    const dist = Math.max(fit.dist, minDist);                                  // um móvel pequeno não enche a tela inteira
    this._startFly(ctl, cam, fit.target, new THREE.Spherical(clamp(dist, ctl.minDistance, ctl.maxDistance), ph, th), cam.zoom);
  }

  _flyPlan(box, margin) {
    const cam = this.cams.plan, ctl = this.planCtl, aspect = this._w && this._h ? this._w / this._h : 1, free = this._freeArea();
    if (!this._planFitted) this._fitPlan();
    const need = Math.max((((box.maxZ - box.minZ) / 2) * margin + 0.3) / free.fh, ((((box.maxX - box.minX) / 2) * margin + 0.3) / aspect) / free.fw, 1.2);
    const zoom = clamp(this._planHalf / need, ctl.minZoom, ctl.maxZoom), [ox, oz] = this._freeShift(this._planHalf / zoom);
    const target = new THREE.Vector3((box.minX + box.maxX) / 2 - ox, 0, (box.minZ + box.maxZ) / 2 - oz);
    this._startFly(ctl, cam, target, new THREE.Spherical().setFromVector3(_v1.copy(cam.position).sub(ctl.target)), zoom);
  }

  /** Voo suave (~0,8 s): o alvo anda em linha reta e a câmera em arco em volta dele; a distância e o zoom, em escala log. */
  _startFly(ctl, camera, target, sph, zoom) {
    settle(ctl);
    const s0 = new THREE.Spherical().setFromVector3(_v1.copy(camera.position).sub(ctl.target));
    sph.theta = s0.theta + turnTo(s0.theta, sph.theta);
    this._fly = { ctl, camera, t: 0, t0: ctl.target.clone(), t1: target, s0, s1: sph, z0: camera.zoom, z1: zoom };
    this._kick();
  }

  _stepFly(dt) {
    const f = this._fly;
    f.t += dt;
    const k = ease(Math.min(1, f.t / FLY_TIME));
    f.ctl.target.lerpVectors(f.t0, f.t1, k);
    const radius = Math.exp(lerp(Math.log(Math.max(1e-3, f.s0.radius)), Math.log(Math.max(1e-3, f.s1.radius)), k));
    f.camera.position.setFromSpherical(_sph.set(radius, lerp(f.s0.phi, f.s1.phi, k), lerp(f.s0.theta, f.s1.theta, k))).add(f.ctl.target);
    if (f.z1 !== f.z0) {
      f.camera.zoom = Math.exp(lerp(Math.log(f.z0), Math.log(f.z1), k));
      f.camera.updateProjectionMatrix();
    }
    f.ctl.update();
    if (k >= 1) { this._fly = null; settle(f.ctl); }
    this._dirty = true;
    return true;
  }

  // ============================================================================================================ caminhar
  /** A vista de olhos está valendo (caminhando ou no passeio)? Com ela vêm os tetos e as paredes altas. */
  _eyes() { return !!this._walkView && this._walkPref === 'olhos'; }

  _enterWalkView() {
    if (this._walkView) return;
    this._walkView = { walls: this._walls };
    this._setHover(null);
    this._applyWalkView();
    this._syncControls();
    this._updateLabels();
  }

  /** Acerta a cena para a vista do caminhar: a de olhos com paredes altas e tetos; a de personagem com o recorte (o cômodo
   *  do Bip em foco), sem os tetos e com o Bip à mostra. */
  _applyWalkView() {
    const bip = this._walkPref === 'personagem', cam = this.cams.walk;
    this._walls = bip ? 'recorte' : 'altas';
    if (this.house) {
      this.house.setWallMode(this._walls);
      this.house.setCeilings(!bip);
      this._ceilShadows(!bip);
    }
    this.walker.pace = PACE[this._walkPref];
    this.avatar.setVisible(bip);
    cam.fov = bip ? this._bipFov() : WALK_FOV;
    cam.updateProjectionMatrix();
    this._walkCamera(0);
    this._updateCap(true);
    this._syncMounted();
    this._updateIndoors();
    this._lampsFollow(true);
    this._shadow();
    this.invalidate();
  }

  /** O campo de visão (vertical) da câmera do Bip: 58°, e mais na tela em pé — senão, no celular, sobram ~30° de lado. */
  _bipFov() {
    const aspect = this._w && this._h ? this._w / this._h : 1.6;
    return clamp((2 * Math.atan(Math.tan(26 * DEG) / aspect)) / DEG, BIP_FOV, 72);
  }

  _leaveWalkView() {
    const v = this._walkView;
    if (!v) return;
    this._walkView = null;
    this._walls = v.walls;
    if (this.house) {
      this.house.setWallMode(v.walls);
      this.house.setCeilings(false);
      this._ceilShadows(false);
    }
    this._keys.clear();
    this._pinch = null;
    this.walker.stop();
    this.stick.show(false);
    this.avatar.setVisible(false);
    this.follow.sweep = 0;
    this._walkCap = null;                                                      // os pavimentos voltam a seguir o setLevel
    this._applyLevels(true);
    this._lampsAll();
    this._refreshOutlines();
    this._updateIndoors();
    this._syncMounted();
    this._syncControls();
    this._updateLabels();
    this._shadow();
  }

  /** Os obstáculos de quem anda num pavimento: as paredes, os móveis de piso sólidos mais altos que um degrau e, num
   *  pavimento de cima, o vão das escadas que sobem até ele (já vem da casa, entre os colisores: lá em cima quem anda para no
   *  guarda-corpo; só existe onde a escada chega mesmo lá, a regra de _stairCands). */
  _walkBoxes(levelId) { return this._walkParts(levelId).all; }

  /** { walls, things, all }: a casa (paredes e vãos de escada) e os móveis separados — as passagens da malha desfazem o
   *  engorde das paredes, nunca o dos móveis. */
  _walkParts(levelId) {
    if (!this._boxes) this._boxes = new Map();
    let parts = this._boxes.get(levelId);
    if (parts) return parts;
    // os colisores da casa são as paredes (até ~20 cm de espessura) e os vãos de escada do piso (largos): o vão vai junto com
    // os móveis, que nenhuma passagem desfaz — uma porta ao lado dele não abre caminho por cima do buraco
    const walls = [], things = [];
    for (const c of this.house ? this.house.colliders : []) if (c.level === levelId) (Math.min(c.maxX - c.minX, c.maxZ - c.minZ) <= 0.21 ? walls : things).push(c);
    if (this.idx) {
      const stairs = this._stairCands(), byItem = new Set(stairs.map((c) => c.id));
      for (const e of this.items.values()) {
        const it = e.item, room = this.idx.rooms.get(it.room);
        if (!room || room.level !== levelId || it.on || it.h <= BLOCK_H || byItem.has(it.id) || E.mountOf(this.cat, it) !== 'piso' || !E.isSolid(this.cat, it)) continue;
        const [hx, hz] = E.footprint(it), x = room.x + it.x, z = room.z + it.z;
        things.push({ minX: x - hx, maxX: x + hx, minZ: z - hz, maxZ: z + hz });
      }
      for (const c of stairs) if (c.from === levelId) things.push(...stairBoxes(c));   // a escada barra pelos degraus: o canto vazio de um L fica livre
    }
    parts = { walls, things, all: walls.concat(things) };
    this._boxes.set(levelId, parts);
    return parts;
  }

  _navFor(levelId) {
    if (!this._nav) this._nav = new Map();
    let nav = this._nav.get(levelId);
    if (!nav) {
      // cada passagem desfaz o engorde da parede numa faixa estreita, de um lado ao outro dela (um disco do tamanho da porta
      // abriria caminho rente aos pilares de um portão largo)
      const gates = (this.house ? this.house.doorways : []).filter((d) => d.level === levelId).map((d) => {
        const op = this.idx && this.idx.openings.get(d.id);
        if (!op) return { x: d.x, z: d.z, r: 0.3 };
        const along = Math.max(0.12, d.width / 2 - BODY), across = 0.35, x = op.wall === 'n' || op.wall === 's';
        return { minX: d.x - (x ? along : across), maxX: d.x + (x ? along : across), minZ: d.z - (x ? across : along), maxZ: d.z + (x ? across : along) };
      });
      const floors = !this.plan || this._onTerrain(levelId) ? null : this.plan.rooms.filter((r) => r.level === levelId), parts = this._walkParts(levelId);
      nav = buildNav(this._bounds(), parts.walls, gates, 0.15, BODY, floors, parts.things);
      this._nav.set(levelId, nav);
    }
    return nav;
  }

  /** As malhas, os obstáculos e as escadas saem de uma vez (a casa ou os móveis mudaram): refazem quando alguém pedir. */
  _dropNav() { this._nav = null; this._boxes = null; this._links = null; this._cands = null; this._tall = null; }

  /** As caixas (mundo) dos móveis que passam de 1,2 m do piso (guarda-roupa, estante, armário aéreo) e dos degraus das
   *  escadas: a câmera do Bip não fica atrás de um deles. Mesa, sofá e cadeira ficam de fora — a linha até a câmera passa por
   *  cima deles. */
  _tallBoxes() {
    if (!this._tall) {
      this._tall = [];
      const box = new THREE.Box3();
      for (const e of this.items.values()) {
        const treads = e.item.type === 'escada' ? this._treadBoxes(e) : null;
        if (treads) { this._tall.push(...treads); continue; }
        box.copy(e.bounds).applyMatrix4(e.object.matrixWorld);
        if (box.max.y - this._levelOf(e.level).elevation >= 1.2) this._tall.push({ e, minX: box.min.x, maxX: box.max.x, minY: box.min.y, maxY: box.max.y, minZ: box.min.z, maxZ: box.max.z });
      }
    }
    return this._tall;
  }

  /** A escada barra a câmera pelos degraus (o volume sob cada um), não pela caixa inteira: a caixa de uma escada de 3 m faria
   *  a câmera grudar na cabeça do Bip sempre que ela ficasse atrás dele — ao pé da escada, logo depois de descer. null: sem
   *  o desenho dos degraus, vale a caixa. */
  _treadBoxes(e) {
    const it = e.item, room = this.idx.rooms.get(it.room);
    let lay = null;
    try { lay = room && typeof stairDrawing.stairLayout === 'function' ? stairDrawing.stairLayout(it) : null; } catch { lay = null; }
    if (!lay || !Array.isArray(lay.steps) || !lay.steps.length) return null;
    const a = (Number(it.rot) || 0) * DEG, c = Math.cos(a), s = Math.sin(a), X = room.x + it.x, Z = room.z + it.z;
    const base = this._levelOf(e.level).elevation + (Number(it.y) || 0), out = [];
    for (const st of lay.steps) {
      if (!Array.isArray(st.pts) || !Number.isFinite(st.y)) return null;
      let minX = Infinity, maxX = -Infinity, minZ = Infinity, maxZ = -Infinity;
      for (const [u, v] of st.pts) {                                         // como o rotation.y que o móvel recebe
        const x = X + u * c + v * s, z = Z - u * s + v * c;
        minX = Math.min(minX, x); maxX = Math.max(maxX, x); minZ = Math.min(minZ, z); maxZ = Math.max(maxZ, z);
      }
      out.push({ e, minX, maxX, minY: base, maxY: base + st.y, minZ, maxZ });
    }
    return out;
  }

  /** O pavimento fica no chão (tem terreno em volta)? Nos outros, fora dos cômodos é o vazio. */
  _onTerrain(levelId) { return Math.abs(this._levelOf(levelId).elevation) < 0.3; }

  _hasFloor(levelId, x, z) { return !this.plan || this._onTerrain(levelId) || !!E.roomAt(this.plan, levelId, x, z, 0.03); }

  /** Os itens "escada" num cômodo cujo pavimento tem outro acima, aos quais a altura do item leva até o piso dele (com folga
   *  de 35 cm) — a mesma regra com que a casa abre o vão lá em cima (stairWells, em house.js): sem vão, ninguém sobe pela
   *  laje. Leva o desenho dos degraus (o mesmo com que a escada é montada e o vão é aberto), quando ele existe. */
  _stairCands() {
    if (this._cands) return this._cands;
    if (!this.plan || !this.idx) return [];
    const levels = [...this.plan.levels].sort((a, b) => a.elevation - b.elevation), out = [];
    const peopled = new Set(this.plan.rooms.map((r) => r.level));
    for (const it of this.plan.items) {
      if (it.type !== 'escada' || it.on) continue;
      const room = this.idx.rooms.get(it.room), A = room && this._levelOf(room.level), foot = A ? A.elevation + (Number(it.y) || 0) : 0;
      const B = A && levels.find((lv) => lv.elevation > A.elevation + 1.5 && Math.abs(lv.elevation - foot - it.h) <= 0.35 && peopled.has(lv.id));
      if (!B) continue;
      let layout = null;
      if (typeof stairDrawing.stairLayout === 'function') {
        try { layout = stairDrawing.stairLayout(it); } catch (err) { console.warn(`casa3d: o desenho da escada “${it.id}” falhou`, err); }
      }
      out.push({ id: it.id, room: room.id, from: A.id, to: B.id, y0: A.elevation, y1: B.elevation, cx: room.x + it.x, cz: room.z + it.z,
        rot: (Number(it.rot) || 0) * DEG, w: it.w, d: it.d, layout });
    }
    return (this._cands = out);
  }

  /** As escadas por onde dá para subir e descer de verdade (refeitas quando a casa ou os móveis mudam). */
  _stairs() {
    if (!this._links) {
      // só as paredes: entre os colisores também vêm os vãos de escada do piso de cima, que são largos (parede tem até ~20 cm)
      const walls = (lv) => (this.house ? this.house.colliders.filter((c) => c.level === lv && Math.min(c.maxX - c.minX, c.maxZ - c.minZ) <= 0.21) : []);
      try { this._links = stairLinks(this._stairCands(), { nav: (lv) => this._navFor(lv), walls }); } catch (err) {
        console.warn('casa3d: as escadas ficaram sem ligação entre os pavimentos', err);
        this._links = [];
      }
      // ao terminar a subida, para onde o olhar vira (o corredor, não a parede em frente à chegada)
      for (const L of this._links) L.face = landingFace(L, this.house ? this.house.doorways : [], (lv, x, z) => E.roomAt(this.plan, lv, x, z, 0.03));
      // quem está no meio de uma escada passa para a ligação refeita da mesma escada (a casa mudou durante a subida): com a
      // velha, nenhum caminho novo sairia dela e o Bip ficaria parado nos degraus
      const r = this.walker.rail, same = r && this._links.find((L) => L.id === r.link.id);
      if (same) r.link = same;
    }
    return this._links;
  }

  /** Logo depois da entrada principal, olhando para dentro; sem ela, o centro do primeiro cômodo. */
  _walkStart() {
    const main = this.plan.openings.find((o) => o.main && this.idx.rooms.has(o.room));
    if (main) {
      const room = this.idx.rooms.get(main.room), [lx, lz] = E.wallPoint(room, main.wall, main.offset, 0.9), [ix, iz] = E.inwardVec(main.wall);
      const [x, z] = this._roomySpot(room.level, room.x + lx, room.z + lz, room, ix, iz);   // a garagem costuma ter um carro bem ali
      return { level: room.level, x, z, yaw: yawOf(ix, iz), inside: room };
    }
    const first = this.idx.rooms.get(this.plan.path[0]) || this.plan.rooms[0];
    if (!first) return { level: this.plan.levels[0].id, x: 0, z: 0, yaw: 0 };
    return { level: first.level, x: first.x + first.w / 2, z: first.z + first.d / 2, yaw: 0, inside: first };
  }

  /** Põe quem anda direto num lugar (o ponto, se estiver livre; senão o livre mais perto). `snap`: a câmera do Bip vai junto,
   *  sem amortecer. */
  _placeWalker({ level, x, z, yaw = this.walker.yaw, pitch = -0.06, lookAt = null, inside = null, snap = true }) {
    const lv = this._levelOf(level), nav = this._navFor(lv.id);
    const ok = isFree(nav, x, z) && (!inside || (x > inside.x + 0.2 && x < inside.x + inside.w - 0.2 && z > inside.z + 0.2 && z < inside.z + inside.d - 0.2));
    const [px, pz] = (ok ? [x, z] : nearestFree(nav, x, z, 2.5, inside)) || [x, z];
    if (lookAt) yaw = yawOf(lookAt.x - px, lookAt.z - pz);
    this.walker.place(px, pz, lv.id, lv.elevation, yaw, pitch);
    if (snap) this.follow.reset(_v1.set(this.walker.x, lv.elevation + HEAD, this.walker.z), yaw);
    this._walkCamera(0);
    this._updateIndoors();
    this._lampsFollow(true);
    this.invalidate();
  }

  /** Vista de olhos: na porta do cômodo (a passagem mais perto de quem anda), virado para dentro — ou para `lookAt`. */
  _walkToRoom(room, lookAt = null) {
    const doors = (this.house ? this.house.doorways : []).filter((d) => d.a === room.id || d.b === room.id);
    if (!doors.length) {
      this._placeWalker({ level: room.level, x: room.x + room.w / 2, z: room.z + room.d / 2, lookAt, inside: room });
      return;
    }
    const wx = this.walker.x, wz = this.walker.z;
    doors.sort((p, q) => Math.hypot(p.x - wx, p.z - wz) - Math.hypot(q.x - wx, q.z - wz));
    const d = doors[0];
    const sides = [[Math.abs(d.z - room.z), 0, 1], [Math.abs(d.z - room.z - room.d), 0, -1], [Math.abs(d.x - room.x), 1, 0], [Math.abs(d.x - room.x - room.w), -1, 0]];
    const [, ix, iz] = sides.reduce((a, b) => (b[0] < a[0] ? b : a));
    // passou da folha da porta (que abre para dentro) e olha para o meio do cômodo: a vista pega o cômodo em diagonal
    const step = Math.min(1.1, (ix ? room.w : room.d) * 0.45), x = d.x + ix * step, z = d.z + iz * step;
    const cx = room.x + room.w / 2, cz = room.z + room.d / 2;
    const look = lookAt || (Math.hypot(cx - x, cz - z) > 0.8 ? { x: cx, z: cz } : null);
    this._placeWalker({ level: room.level, x, z, yaw: yawOf(ix, iz), lookAt: look, inside: room });
  }

  /** Um lugar para ficar de pé perto de (x, z): o que tiver mais folga dos móveis e paredes (até ~0,7 m), sem sair do cômodo. */
  _roomySpot(levelId, x, z, room, dirX, dirZ) {
    const boxes = this._walkBoxes(levelId), free = (px, pz) => {
      let m = Infinity;
      for (const b of boxes) m = Math.min(m, Math.hypot(Math.max(b.minX - px, 0, px - b.maxX), Math.max(b.minZ - pz, 0, pz - b.maxZ)));
      return m;
    };
    let best = [x, z], score = -Infinity;
    for (const depth of [0, 0.35, 0.7, -0.25]) for (const side of [0, 0.5, -0.5, 1, -1, 1.5, -1.5]) {
      const px = x + dirX * depth - dirZ * side, pz = z + dirZ * depth + dirX * side;
      if (room && (px < room.x + 0.3 || px > room.x + room.w - 0.3 || pz < room.z + 0.3 || pz > room.z + room.d - 0.3)) continue;
      const s = Math.min(free(px, pz), 0.75) - (Math.abs(side) + Math.abs(depth)) * 0.12;
      if (s > score) { score = s; best = [px, pz]; }
    }
    return best;
  }

  // ---------------------------------------------------------------------------------------------------------- caminhos
  /** O caminho (pelas escadas, se precisar) de onde quem anda está até (x, z) no pavimento `level`, ou null. */
  _route(level, x, z) {
    const w = this.walker, links = this._stairs();                            // antes da escada em que ele está: ela pode ter sido refeita
    let start = { level: w.level, x: w.x, z: w.z };
    if (w.rail) {                                                              // no meio da escada: sai por uma das pontas
      const r = w.rail, ahead = r.total - r.s;
      start = { level: r.from, x: w.x, z: w.z, rail: { link: r.link, up: r.up ? ahead : r.s, down: r.up ? r.s : ahead } };
    }
    return planRoute(start, { level, x, z }, links, (lv, ax, az, bx, bz) => this._pathOn(lv, ax, az, bx, bz));
  }

  /** O caminho dentro de um pavimento; uma ponta que caiu rente a um móvel ou ao batente vai para a célula livre mais perto
   *  (a de partida fica na frente: quem está ali primeiro sai para o livre, em vez de cortar a quina e emperrar). */
  _pathOn(levelId, ax, az, bx, bz) {
    const nav = this._navFor(levelId);
    const a = isFree(nav, ax, az) ? [ax, az] : nearestFree(nav, ax, az, 1.2), b = isFree(nav, bx, bz) ? [bx, bz] : nearestFree(nav, bx, bz, 1.2);
    const path = a && b ? findPath(nav, a[0], a[1], b[0], b[1]) : null;
    return path && (a[0] !== ax || a[1] !== az) ? [[ax, az], ...path] : path;
  }

  /** Quem anda vai até (x, z) pelo caminho, inclusive por escadas. Sem caminho (com `cut`): até onde dá, se isso fica a menos
   *  de 1,5 m do ponto; senão, vai direto para lá — mas nunca para onde não há chão (o vazio em volta de um andar de cima, o
   *  terreno longe da casa): aí anda até onde dá, por mais longe que fique, ou não sai do lugar.
   *  `run`: true, false ou 'longe' (corre se o caminho for comprido). Devolve o tamanho do caminho (null se não houve). */
  _goTo(level, x, z, { run = false, face = null, speed = null, cut = true } = {}) {
    // o ponto rente a uma parede ou a um móvel (mais perto que o raio do corpo) não se alcança: quem anda empurraria ali até
    // desistir. O alvo é o lugar de pé mais perto dele
    [x, z] = pushOut(x, z, BODY, this._walkBoxes(level));
    const w = this.walker, route = this._route(level, x, z), fast = (len) => (run === 'longe' ? len > FAR_RUN : !!run);
    if (route) {
      w.follow(route, { run: fast(route.length), face, speed });
      this._kick();
      return route.length;
    }
    if (!cut) return null;
    const nav = this._navFor(level), spot = isFree(nav, x, z) ? [x, z] : nearestFree(nav, x, z, 2.5);
    // sem caminho até lá (uma porta tapada por um móvel, um canto ilhado): anda até onde dá, se isso ficar perto do ponto
    const near = this._reachNear(level, x, z), part = near && (near.d <= 1.5 || !spot) ? this._route(level, near.x, near.z) : null;
    if (part) { w.follow(part, { run: fast(part.length), face, speed }); this._kick(); return part.length; }
    if (!spot) return null;
    this._placeWalker({ level, x: spot[0], z: spot[1], yaw: face != null ? face : w.yaw });   // longe disso, ou ilhado em outro pavimento: vai direto
    this._kick();
    return null;
  }

  /** O ponto de `level` mais perto de (x, z) aonde quem anda chega a pé — pelo pedaço de chão em que ele está ou, subindo e
   *  descendo escadas, pelos que elas alcançam: { x, z, d } ou null. */
  _reachNear(level, x, z) {
    const w = this.walker, nav = this._navFor(level), seeds = [];
    if (level === w.level && !w.rail) seeds.push([w.x, w.z, true]);
    for (const L of this._stairs()) {
      if (L.to === level) seeds.push([L.exit[0], L.exit[1], false]);
      if (L.from === level) seeds.push([L.bottom[0], L.bottom[1], false]);
    }
    let best = null;
    for (const [sx, sz, mine] of seeds) {
      const near = nearestReachable(nav, sx, sz, x, z);
      if (near && (!best || near.d < best.d - 0.05) && (mine || this._route(level, near.x, near.z))) best = near;
    }
    return best;
  }

  /** Refaz o caminho em curso de onde quem anda está (emperrou num móvel, ou a casa mudou). */
  _replan() {
    const w = this.walker, r = w.route;
    if (!r || !r.goal) return;
    const route = this._route(r.goal.level, r.goal.x, r.goal.z);
    if (route) w.follow(route, { run: r.run, speed: r.speed, face: r.face, replans: r.replans + 1 }); else w.stop();
  }

  /** focusRoom na vista de personagem: o Bip vai até o meio do cômodo (o lugar livre mais perto dele, no chão bem ligado ao
   *  resto da casa — roomSpot), correndo se for longe; no cômodo de uma escada, ao pé dela; sem cômodo, volta para a entrada. */
  _bipToRoom(room) {
    if (!room) { const s = this._walkStart(); this._goTo(s.level, s.x, s.z, { run: 'longe', face: s.yaw }); return; }
    const stair = this._stairs().find((L) => L.room === room.id);              // o cômodo da escada: o pé dela, virado para subir
    if (stair) { this._goTo(stair.from, stair.bottom[0], stair.bottom[1], { run: 'longe', face: yawOf(-stair.fx, -stair.fz) }); return; }
    const nav = this._navFor(room.level), cx = room.x + room.w / 2, cz = room.z + room.d / 2;
    const [x, z] = roomSpot(nav, room) || nearestFree(nav, cx, cz, 3, room) || [cx, cz];
    this._goTo(room.level, x, z, { run: 'longe' });
  }

  /** focusItem na vista de personagem: o Bip para na frente do móvel, virado para ele. */
  _bipToItem(it, room) {
    const nav = this._navFor(room.level), a = (Number(it.rot) || 0) * DEG, cx = room.x + it.x, cz = room.z + it.z, reach = it.d / 2 + BODY + 0.45;
    const fx = cx + Math.sin(a) * reach, fz = cz + Math.cos(a) * reach;
    const [x, z] = nearestFree(nav, fx, fz, 1.6, room) || nearestFree(nav, cx, cz, 3, room) || [fx, fz];
    this._goTo(room.level, x, z, { run: 'longe', face: yawOf(cx - x, cz - z) });
  }

  /** O cômodo do Bip (na escada, o do pavimento que aparece por cima): o foco do recorte das paredes. */
  _bipRoom() {
    const w = this.walker, lv = this._walkCap != null ? this._walkCap : w.level;
    const r = this.plan && (E.roomAt(this.plan, lv, w.x, w.z) || E.roomAt(this.plan, w.level, w.x, w.z));
    return r ? r.id : null;
  }

  /** Vista de personagem: os pavimentos acima do Bip somem (como no setLevel) para a câmera ver; subindo a escada, o de cima
   *  aparece quando os pés chegam perto do piso dele, e descendo some um pouco depois (sem piscar). Devolve true se mudou. */
  _updateCap(force = false) {
    let cap = null;
    if (this._walkView && this._walkPref === 'personagem' && this.plan) {
      const y = this.walker.y, cur = this._walkCap != null ? this.idx.levels.get(this._walkCap) : null;
      let top = -Infinity;
      for (const lv of this.plan.levels) {
        const margin = cur && lv.elevation <= cur.elevation + 1e-3 ? CAP_DOWN : CAP_UP;
        if (lv.elevation <= y + margin && lv.elevation > top) { top = lv.elevation; cap = lv.id; }
      }
      if (cap == null) cap = this.walker.level;
    }
    if (cap === this._walkCap && !force) return false;
    this._walkCap = cap;
    this._applyLevels();
    this._lampsAll();
    this._refreshOutlines();
    this._shadow();
    return true;
  }

  // ---------------------------------------------------------------------------------------------------------- o passo
  _stepWalk(dt) {
    const k = this._keys, st = this.stick, w = this.walker, eyes = this._walkPref === 'olhos';
    const on = (...codes) => (codes.some((c) => k.has(c)) ? 1 : 0);
    let fwd = on('KeyW', 'ArrowUp') - on('KeyS', 'ArrowDown') - st.y, side = on('KeyD') - on('KeyA') + st.x, turn = 0, orbit = 0;
    if (eyes) turn = on('ArrowLeft', 'KeyQ') - on('ArrowRight', 'KeyE');
    else { side += on('ArrowRight') - on('ArrowLeft'); orbit = on('KeyQ') - on('KeyE'); }  // as setas andam; Q e E giram a câmera
    fwd = clamp(fwd, -1, 1);
    side = clamp(side, -1, 1);
    let want = null;
    if (fwd || side) {
      // relativo a para onde se olha: o olhar (olhos) ou a câmera que segue o Bip
      const yaw = eyes ? w.yaw : this.follow.heading, sin = Math.sin(yaw), cos = Math.cos(yaw), len = Math.max(1, Math.hypot(fwd, side));
      const speed = on('ShiftLeft', 'ShiftRight') ? w.pace.run : w.pace.walk;
      want = { x: ((-sin * fwd + cos * side) / len) * speed, z: ((-cos * fwd - sin * side) / len) * speed };
    }
    let busy = false;
    if (turn) { w.yaw += turn * 1.9 * dt; busy = true; }
    if (orbit) { this.follow.turn(orbit * 1.8 * dt); busy = true; }
    if (w.step(dt, want)) busy = true;
    return this._walkCamera(dt) || busy;
  }

  /** O recorte das paredes na vista de personagem: o da câmera que segue o Bip, com o cômodo dele em foco — por um ponto um
   *  pouco atrás de onde ela quer ficar (não o encurtado por uma parede): o que o recorte baixa já não precisa encurtar.
   *  Devolve true se alguma parede mudou. */
  _bipCutaway() {
    if (!this.house || this._walls !== 'recorte' || !this._walkView || this._walkPref !== 'personagem') return false;
    if (!this.house.updateCutaway(this.follow.cut, this._bipRoom())) return false;
    this._syncMounted();
    this._shadow();
    this._dirty = true;
    return true;
  }

  /** A câmera do caminhar no lugar de quem anda — e, na vista de personagem, o Bip. Devolve true enquanto algo se mexe. */
  _walkCamera(dt) {
    const w = this.walker;
    let busy = this._updateCap();                                              // antes da câmera: as paredes que ela evita são as que aparecem
    if (this._walkPref === 'olhos') {
      const cam = this.cams.walk;
      cam.position.set(w.x, w.y + EYE, w.z);
      cam.rotation.set(w.pitch, w.yaw, 0);
      cam.updateMatrixWorld();
    } else {
      // e o recorte também antes: a câmera só encosta numa parede que de fato ficou de pé
      busy = this._bipCutaway() || busy;
      busy = this.avatar.update(dt, w) || busy;
      // o piso das áreas externas fica um degrau (3 cm) abaixo do de dentro (house.js): o Bip pisa nele, não flutua
      const out = !w.rail && this.plan ? E.roomAt(this.plan, w.level, w.x, w.z) : null;
      if (out && out.outdoor) this.avatar.root.position.y -= 0.03;
      // indo por um caminho (ou numa escada, que vira) a câmera vai se acertando atrás dele
      busy = this.follow.update(dt, _v1.set(w.x, w.y + HEAD, w.z), w.yaw, !!w.route || !!w.rail, (a, b) => this._camClip(a, b)) || busy;
    }
    this._updateIndoors();
    if (busy) this._dirty = true;
    return busy;
  }

  /** Que fração da linha da cabeça do Bip (`a`) até a câmera (`b`) está livre — das paredes que o recorte não baixou e dos
   *  móveis altos (um guarda-roupa ao lado da porta taparia o Bip do mesmo jeito). */
  _camClip(a, b) {
    if (!this.house) return 1;
    const mode = this._walls, dx = b.x - a.x, dy = b.y - a.y, dz = b.z - a.z;
    let best = 1;
    for (const q of this._tallBoxes()) {                                       // entrada da linha na caixa do móvel (lajes em 3D)
      if (!q.e.object.visible || !this._levelShown(q.e.level)) continue;
      let t0 = 0, t1 = best, hit = true;
      for (const [p, d, lo, hi] of [[a.x, dx, q.minX, q.maxX], [a.y, dy, q.minY, q.maxY], [a.z, dz, q.minZ, q.maxZ]]) {
        if (Math.abs(d) < 1e-9) { if (p < lo || p > hi) { hit = false; break; } continue; }
        let u = (lo - p) / d, v = (hi - p) / d;
        if (u > v) [u, v] = [v, u];
        t0 = Math.max(t0, u); t1 = Math.min(t1, v);
        if (t0 > t1) { hit = false; break; }
      }
      if (hit && t0 > 0.02) best = t0;                                         // a cabeça dentro da caixa (embaixo da mesa) não conta
    }
    for (const seg of this.house.segments) {
      if (!this._levelShown(seg.level)) continue;
      const along = seg.axis === 'x', dp = along ? dz : dx;
      if (Math.abs(dp) < 1e-6) continue;
      const t = (seg.pos - (along ? a.z : a.x)) / dp;
      if (!(t > 0.02 && t < best)) continue;
      const u = along ? a.x + dx * t : a.z + dz * t;
      if (u < seg.a - 0.08 || u > seg.b + 0.08) continue;
      const elev = this._levelOf(seg.level).elevation, y = a.y + (b.y - a.y) * t;
      const top = elev + (mode === 'planta' || (mode === 'recorte' && seg.lowered) ? WALL.low : mode === 'meia' ? WALL.half : seg.height);
      if (y > top + 0.05 || y < elev - 0.15) continue;
      best = t;
    }
    return best;
  }

  /** Dentro de um cômodo fechado (com teto: só na vista de olhos) a exposição sobe, como o olho se acostuma; ao ar livre, volta. */
  _updateIndoors() {
    let indoors = false;
    if (this._eyes() && this.plan) {
      const t = this._tour instanceof Tour ? this._tour : null, w = this.walker;
      const r = E.roomAt(this.plan, t ? t.level : w.level, t ? t.x : w.x, t ? t.z : w.z);
      indoors = !!r && !r.outdoor;
    }
    if (indoors !== this.stage.indoors) { this.stage.setIndoors(indoors); this._shadow(); }
  }

  /** Clique no caminhar: num móvel ou abertura, seleciona; no piso (de qualquer pavimento que apareça) ou numa parede, vai até
   *  lá pelo caminho — com `run` (o duplo clique), correndo. */
  _walkClick(x, y, run = false) {
    for (const h of this._hits(x, y)) {
      const r = this._resolve(h);
      if (r === undefined) continue;
      const stair = r && r.kind === 'item' && !this._editing ? this._stairs().find((L) => L.id === r.id) : null;
      if (stair) {                                                             // a escada: vai para a outra ponta dela
        const up = this._levelOf(this.walker.level).elevation < stair.y1 - 0.05, [tx, tz] = up ? stair.exit : stair.bottom;
        this._goTo(up ? stair.to : stair.from, tx, tz, { run });
        return;
      }
      if (r && (r.kind === 'item' || r.kind === 'opening')) { if (!run) this._setSelection(r); return; }
      const room = r && r.kind === 'room' ? this.idx.rooms.get(r.id) : null, p = h.point;
      let px = p.x, pz = p.z;
      const n = h.face ? _n.copy(h.face.normal).transformDirection(h.object.matrixWorld) : null;
      if (!n || Math.abs(n.y) < 0.6) {                                         // parede: o ponto logo antes dela, do lado de quem clicou
        const c = this._camera().position, dx = c.x - px, dz = c.z - pz, d = Math.hypot(dx, dz) || 1;
        px += (dx / d) * 0.45;
        pz += (dz / d) * 0.45;
      }
      this._goTo(room ? room.level : this._levelAt(p.y), px, pz, { run });
      return;
    }
    // nada na frente: o terreno lá fora, no plano do pavimento que está no chão (de um andar de cima, o plano da altura dele
    // cairia no ar, longe de qualquer piso)
    const w = this.walker, lv = this._groundLevel() || this._levelOf(w.level), p = this.raycaster.ray.intersectPlane(_plane.set(_up, -lv.elevation), _v1);
    if (p && Math.hypot(p.x - w.x, p.z - w.z) < 40) this._goTo(lv.id, p.x, p.z, { run });
  }

  /** O pavimento que fica no chão, com o terreno em volta: o de quem anda, se for um deles; senão o mais baixo (ou null). */
  _groundLevel() {
    const w = this.walker;
    if (w.level != null && this.idx.levels.has(w.level) && this._onTerrain(w.level)) return this._levelOf(w.level);
    let best = null;
    for (const lv of this.plan.levels) if (this._onTerrain(lv.id) && (!best || lv.elevation < best.elevation)) best = lv;
    return best;
  }

  /** O pavimento (dos que aparecem) cujo piso fica logo abaixo da altura `y`. */
  _levelAt(y) {
    let best = null;
    for (const lv of this.plan.levels) if (this._levelShown(lv.id) && lv.elevation <= y + 0.3 && (!best || lv.elevation > best.elevation)) best = lv;
    return (best || this._levelOf(this.walker.level)).id;
  }

  // ============================================================================================================ passeio
  _tourPlan() {
    const ids = (this.plan.path.length ? this.plan.path : this.plan.rooms.map((r) => r.id)).filter((id) => this.idx.rooms.has(id));
    const order = ids.filter((id, i) => i === 0 || id !== ids[i - 1]);
    const stops = [];
    let prev = null;
    order.forEach((id, i) => {
      const room = this.idx.rooms.get(id), lv = this._levelOf(room.level), nav = this._navFor(lv.id);
      const cx = room.x + room.w / 2, cz = room.z + room.d / 2;
      // o cômodo de uma escada que leva a outro pavimento: a parada é ao pé dela, virado para subir (como no focusRoom) — o
      // chão que sobra nele costuma ser o vão sob os degraus, de onde não se sai a pé
      const stair = this._stairs().find((L) => L.room === id);
      const [x, z] = stair ? stair.bottom : roomSpot(nav, room) || nearestFree(nav, cx, cz, 3, room) || [cx, cz];
      const stop = { room: id, x, z, level: lv.id, elevation: lv.elevation, yaw: stair ? yawOf(-stair.fx, -stair.fz) : this._firstYaw(room, x, z, order[i + 1]), stair: !!stair };
      // o pé da escada fica fora do cômodo dela: até ele (e dele) vai-se pelo caminho direto, não pela porta do cômodo — que
      // faria os olhos chegarem de costas para a escada
      if (prev && prev.level === lv.id) stop.path = stair || prev.stair ? findPath(nav, prev.x, prev.z, x, z) || [[prev.x, prev.z], [x, z]] : this._legPath(nav, prev, stop);
      stops.push(stop);
      prev = stop;
    });
    return stops;
  }

  /** De um cômodo ao outro: até a passagem entre os dois e dali ao centro; sem passagem direta, pelo caminho que houver. */
  _legPath(nav, a, b) {
    const join = (...legs) => {
      const out = [];
      for (const leg of legs) for (const p of leg) { const last = out[out.length - 1]; if (!last || Math.hypot(last[0] - p[0], last[1] - p[1]) > 0.02) out.push(p); }
      return out;
    };
    const doors = this.house.doorways.filter((d) => d.level === a.level && ((d.a === a.room && d.b === b.room) || (d.a === b.room && d.b === a.room)));
    if (doors.length) {
      const cost = (d) => Math.hypot(d.x - a.x, d.z - a.z) + Math.hypot(d.x - b.x, d.z - b.z);
      const d = doors.reduce((p, q) => (cost(q) < cost(p) ? q : p));
      return join(findPath(nav, a.x, a.z, d.x, d.z) || [[a.x, a.z], [d.x, d.z]], findPath(nav, d.x, d.z, b.x, b.z) || [[d.x, d.z], [b.x, b.z]]);
    }
    return findPath(nav, a.x, a.z, b.x, b.z) || [[a.x, a.z], [b.x, b.z]];
  }

  _firstYaw(room, x, z, nextId) {
    const main = this.plan.openings.find((o) => o.main && o.room === room.id);
    if (main) { const [ix, iz] = E.inwardVec(main.wall); return yawOf(ix, iz); }
    const next = nextId ? this.idx.rooms.get(nextId) : null;
    if (next) return yawOf(next.x + next.w / 2 - x, next.z + next.d / 2 - z);
    return 0;
  }

  /** O Bip do passeio vai andando até a parada `s`. Parada ilhada (um canto entre móveis, o cômodo de cima aonde a escada
   *  não chega a pé): vai até o ponto mais perto dela aonde dá para ir — subindo a escada, se for o caso —, e o passeio corta
   *  só o resto. Devolve o tamanho do caminho, ou null (o passeio corta direto). */
  _guideTo(s, speed) {
    const len = this._goTo(s.level, s.x, s.z, { speed, cut: false });
    if (len != null) return len;
    const near = this._reachNear(s.level, s.x, s.z);
    return near && near.d <= 4 ? this._goTo(s.level, near.x, near.z, { speed, cut: false }) : null;
  }

  _tourArrive(i) {
    const stop = this._tourStops && this._tourStops[i], room = stop ? this.idx.rooms.get(stop.room) : null;
    this._lampsFollow(true);
    this._emit('onTour', { room: room ? E.clone(room) : null, index: i, total: this._tourStops.length });
  }

  _stepTour(dt) {
    const t = this._tour;
    if (t instanceof Guide) {                                                  // o Bip conduz: anda de parada em parada, a câmera vai atrás
      const w = this.walker;
      const going = t.update(dt, w, (s, speed) => this._guideTo(s, speed),
        (s) => this._placeWalker({ level: s.level, x: s.x, z: s.z, yaw: s.yaw != null ? s.yaw : w.yaw }));
      this.follow.sweep = t.look;
      w.step(dt, null);
      this._walkCamera(dt);
      this._dirty = true;
      if (!going) this.stopTour();
      return !!this._tour;
    }
    const going = t.update(dt), cam = this.cams.walk;
    cam.position.set(t.x, t.elevation + EYE, t.z);
    cam.rotation.set(t.pitch, t.yaw, 0);
    cam.updateMatrixWorld();
    this._updateIndoors();
    this._dirty = true;
    if (!going) this.stopTour();
    return !!this._tour;
  }

  // ============================================================================================================ ponteiro
  _bind() {
    const c = this.container, cv = this.canvas;
    this._on = [];
    const on = (t, type, fn, o) => { t.addEventListener(type, fn, o); this._on.push([t, type, fn, o]); };
    on(c, 'pointerdown', (e) => this._onDown(e), true);                       // na captura: decide antes da órbita se o gesto é dela
    on(cv, 'pointermove', (e) => this._onMove(e));
    on(cv, 'pointerup', (e) => this._onUp(e, false));
    on(cv, 'pointercancel', (e) => this._onUp(e, true));
    on(cv, 'pointerenter', () => { this._inside = true; });
    on(cv, 'pointerleave', () => { this._inside = false; this._hoverAt = null; if (!this._gesture) { this._setHover(null); this._cursor(''); } });
    on(cv, 'wheel', (e) => this._onWheel(e), { passive: false });             // a roda aproxima a maquete (ou a câmera do Bip), não rola a página
    on(cv, 'dblclick', (e) => this._onDouble(e));
    on(c, 'contextmenu', (e) => e.preventDefault());
    on(this.labels.domElement, 'wheel', (e) => { e.preventDefault(); cv.dispatchEvent(new WheelEvent('wheel', e)); }, { passive: false });
    on(window, 'keydown', (e) => this._onKey(e));
    on(window, 'keyup', (e) => this._keys.delete(e.code));
    on(window, 'blur', () => this._keys.clear());
    if (typeof ResizeObserver === 'function') {
      this._ro = new ResizeObserver(() => {
        if (!this._resizeRaf && this._alive) this._resizeRaf = requestAnimationFrame(() => { this._resizeRaf = 0; this.resize(); });
      });
      this._ro.observe(c);
    }
  }

  _cursor(c) {
    if (this._cur === c) return;
    this._cur = c;
    this.canvas.style.cursor = c;
  }

  _onDown(e) {
    if (!this._alive || e.target !== this.canvas) return;
    if (this._tour) { this.stopTour(); e.preventDefault(); e.stopPropagation(); return; }   // qualquer clique encerra o passeio
    try { this.canvas.focus({ preventScroll: true }); } catch { /* segue sem foco */ }
    if (e.pointerType === 'touch' && !this._touchy) { this._touchy = true; if (this._mode === 'caminhar') this.stick.show(true); }
    if (this._gesture) {                                                       // segundo dedo: pinça (da órbita ou da câmera do Bip), não clique
      const g0 = this._gesture;
      g0.multi = true;
      if (this._walkView && this._walkPref === 'personagem' && !this._pinch) {
        this._pinch = { id: e.pointerId, x: e.clientX, y: e.clientY, d0: Math.max(10, Math.hypot(e.clientX - g0.x, e.clientY - g0.y)), dist: this.follow.dist };
      }
      return;
    }
    this._fly = null;
    this._homePending = false;
    const g = { id: e.pointerId, x0: e.clientX, y0: e.clientY, x: e.clientX, y: e.clientY, t: performance.now(), button: e.button,
      touch: e.pointerType === 'touch', moved: false, multi: false, kind: 'camera', edit: null, captured: false };
    this._gesture = g;
    this._setHover(null);
    if (this._mode === 'caminhar') {
      g.kind = 'look';
      // nos olhos, arrastar para olhar cancela o caminho (ele viraria o olhar junto); o Bip segue andando enquanto a câmera gira
      if (this._walkPref === 'olhos') this.walker.stop();
      this._capture(e, g);
      return;
    }
    if (this._editing && e.button === 0) {
      const cand = this._dragCandidate(e.clientX, e.clientY);
      if (cand) {
        g.kind = 'edit';
        g.edit = cand;
        this._ctl().enabled = false;                                           // este gesto é nosso: a órbita nem fica sabendo
        this._capture(e, g);
      }
    }
  }

  _capture(e, g) {
    try { this.canvas.setPointerCapture(e.pointerId); g.captured = true; } catch { /* o ponteiro já se foi */ }
  }

  _onMove(e) {
    const g = this._gesture, p = this._pinch;
    if (p && g && (e.pointerId === p.id || e.pointerId === g.id)) {            // pinça na vista de personagem: aproxima e afasta a câmera
      if (e.pointerId === p.id) { p.x = e.clientX; p.y = e.clientY; } else { g.x = e.clientX; g.y = e.clientY; }
      this.follow.setDistance(p.dist * (p.d0 / Math.max(10, Math.hypot(p.x - g.x, p.y - g.y))));
      this._inputAt = performance.now();
      this._kick();
      return;
    }
    if (g && e.pointerId === g.id) {
      if (!g.moved && Math.hypot(e.clientX - g.x0, e.clientY - g.y0) > CLICK_PX) {
        g.moved = true;
        if (g.kind === 'edit') this._dragStart(g);
        else this._cursor('grabbing');
      }
      if (g.moved) {
        if (g.kind === 'look') {
          // olhos: arrastar gira o olhar; personagem: gira a câmera em volta do Bip
          if (this._walkPref === 'olhos') { this.walker.look(e.clientX - g.x, e.clientY - g.y); this._walkCamera(0); }
          else if (!g.multi) this.follow.orbit(e.clientX - g.x, e.clientY - g.y);
          this._inputAt = performance.now();
          this.invalidate();
        } else if (g.kind === 'edit' && this._drag) {
          this._inputAt = performance.now();
          this._dragMove(e.clientX, e.clientY, e.altKey);
        }
        g.x = e.clientX;
        g.y = e.clientY;
      }
      return;
    }
    if (!g && e.pointerType !== 'touch') this._queueHover(e.clientX, e.clientY);
  }

  _onUp(e, cancel) {
    const g = this._gesture, p = this._pinch;
    if (p && (e.pointerId === p.id || (g && e.pointerId === g.id))) this._pinch = null;
    if (!g || e.pointerId !== g.id) return;
    this._gesture = null;
    if (g.captured) { try { this.canvas.releasePointerCapture(e.pointerId); } catch { /* já solto */ } }
    if (g.kind === 'edit') {
      if (this._drag) this._dragEnd();
      this._syncControls();
    }
    const click = !cancel && !g.moved && !g.multi && performance.now() - g.t < 750 && (g.button === 0 || g.touch);
    if (click) this._click(e.clientX, e.clientY);
    if (e.pointerType !== 'touch') this._queueHover(e.clientX, e.clientY);
  }

  _abortGesture() {
    if (this._drag) this._dragEnd();
    const g = this._gesture;
    if (g && g.captured) { try { this.canvas.releasePointerCapture(g.id); } catch { /* já solto */ } }
    this._gesture = null;
    this._syncControls();
  }

  _click(x, y) {
    if (this._mode === 'caminhar') { this._walkClick(x, y); return; }
    const hit = this._pick(x, y);
    this._setSelection(hit ? { kind: hit.kind, id: hit.id } : null);
  }

  _onDouble(e) {
    if (!this._alive || !this.plan) return;
    if (this._walkView) {                                                      // caminhando, o duplo clique vai correndo (num móvel, até ele)
      if (this._mode !== 'caminhar' || this._tour) return;
      const hit = this._pick(e.clientX, e.clientY);
      // a escada que liga os pavimentos não é móvel de ir ver: o duplo clique sobe (ou desce) por ela correndo, como o clique
      const stair = hit && hit.kind === 'item' && !this._editing && this._stairs().some((L) => L.id === hit.id);
      if (hit && hit.kind === 'item' && !stair) this.focusItem(hit.id); else this._walkClick(e.clientX, e.clientY, true);
      return;
    }
    const hit = this._pick(e.clientX, e.clientY);
    if (!hit) return;
    if (hit.kind === 'item') this.focusItem(hit.id);
    else if (hit.kind === 'room') this.focusRoom(hit.id);
    else { const op = this.idx.openings.get(hit.id); if (op) this.focusRoom(op.room); }
  }

  /** A roda: na órbita e na planta quem cuida é o OrbitControls; na vista de personagem, aproxima e afasta a câmera do Bip. */
  _onWheel(e) {
    e.preventDefault();
    if (!this._alive || !this._walkView || this._walkPref !== 'personagem' || this._tour) return;
    const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaMode === 2 ? e.deltaY * 400 : e.deltaY;
    this.follow.zoom(Math.exp(clamp(dy, -150, 150) * 0.0016));
    this._inputAt = performance.now();
    this._kick();
  }

  _queueHover(x, y) {
    this._hoverAt = [x, y];
    if (this._hoverRaf || !this._alive) return;
    this._hoverRaf = requestAnimationFrame(() => { this._hoverRaf = 0; if (this._alive) this._hoverNow(); });
  }

  _hoverNow() {
    if (!this._hoverAt || this._gesture || this._tour || !this.plan) return;
    const [x, y] = this._hoverAt;
    const hit = this._pick(x, y);
    const sel = (h) => !!h && keyOf(h) === keyOf(this._sel);
    let cursor = this._mode === 'caminhar' ? 'crosshair' : 'grab';
    const grip = this._roomCursor(x, y);
    if (grip) cursor = grip;
    else if (hit && hit.kind !== 'room') cursor = this._editing && (hit.kind === 'item' || sel(hit)) ? 'grab' : 'pointer';
    else if (hit && this._editing && this._mode !== 'caminhar') cursor = 'pointer';
    this._cursor(cursor);
    this._setHover(hit && (hit.kind !== 'room' || (this._editing && this._mode !== 'caminhar')) ? hit : null);
  }

  /** Cursor de redimensionar/mover sobre o cômodo selecionado, na planta, editando. */
  _roomCursor(x, y) {
    if (!this._editing || this._mode !== 'planta' || !this._sel || this._sel.kind !== 'room') return null;
    const room = this.idx.rooms.get(this._sel.id), p = room && this._floorPoint(x, y, room.level);
    if (!p) return null;
    const grip = E.roomGrip(room, p.x, p.z, this._gripReach(p));
    if (!grip) return null;
    if (grip.edges.length === 2) return (grip.edges[0] === 'o') === (grip.edges[1] === 'n') ? 'nwse-resize' : 'nesw-resize';
    if (grip.edges.length === 1) return grip.edges[0] === 'o' || grip.edges[0] === 'l' ? 'ew-resize' : 'ns-resize';
    return grip.inside ? 'move' : null;
  }

  _gripReach(p) { return Math.max(E.EDGE_GRAB, worldPerPixel(this.cams.plan, p, this._h) * 9); }

  // ---------------------------------------------------------------------------------------------------------- mira
  _ray(x, y) {
    const r = this.canvas.getBoundingClientRect();
    _ndc.set(((x - r.left) / r.width) * 2 - 1, -((y - r.top) / r.height) * 2 + 1);
    this.raycaster.setFromCamera(_ndc, this._camera());
    return this.raycaster.ray;
  }

  _hits(x, y) {
    this._ray(x, y);
    const roots = this.house ? [this.house.group, this.furniture] : [this.furniture];
    return this.raycaster.intersectObjects(roots, true).filter((h) => shown(h.object));
  }

  /** O que está sob o ponteiro: { kind, id, point } ou null (vazio, ou algo sem dono na frente). */
  _pick(x, y) {
    if (!this.idx) return null;
    for (const h of this._hits(x, y)) {
      const r = this._resolve(h);
      if (r === undefined) continue;
      if ((!r || r.kind === 'room') && !this._walkView) return this._openingAt(h.point) || r;
      return r;
    }
    return null;
  }

  /** De cima a porta e a janela ficam escondidas sob a verga, e nas paredes baixas elas somem com a parede: o clique no topo da
   *  parede, no peitoril ou no chão do vão, na largura delas, também é delas (senão, na planta, nenhuma abertura se pega). */
  _openingAt(point) {
    if (!this.house) return null;
    let best = null, bestD = Infinity;
    for (const [id, o] of this.house.openings) {
      const op = this.idx.openings.get(id), room = op && this.idx.rooms.get(op.room);
      if (!room || !this._levelShown(room.level)) continue;
      const elev = this._levelOf(room.level).elevation;
      if (point.y < elev - 0.3 || point.y > elev + room.h + 0.4) continue;    // o andar de baixo não pega o clique do de cima
      const alongX = op.wall === 'n' || op.wall === 's';
      const along = Math.abs(alongX ? point.x - o.center.x : point.z - o.center.z), across = Math.abs(alongX ? point.z - o.center.z : point.x - o.center.x);
      if (along <= op.width / 2 + 0.03 && across <= 0.14 && across < bestD) { best = id; bestD = across; }
    }
    return best ? { kind: 'opening', id: best, point: point.clone() } : null;
  }

  /** Sobe na árvore até achar de quem é a malha. `undefined` = deixa passar (teto visto de baixo). */
  _resolve(h) {
    if (h.object.isBatchedMesh) {                                              // peça de um lote: de quem é a instância atingida
      const id = h.object.userData.owners ? h.object.userData.owners[h.batchId] : null;
      return id != null && this.items.has(id) ? { kind: 'item', id, point: h.point.clone() } : null;
    }
    for (let o = h.object; o; o = o.parent) {
      const u = o.userData;
      if (u.itemId != null && this.items.has(u.itemId)) return { kind: 'item', id: u.itemId, point: h.point.clone() };
      if (u.openingId != null && this.idx.openings.has(u.openingId)) return { kind: 'opening', id: u.openingId, point: h.point.clone() };
      if (u.roomId != null && this.idx.rooms.has(u.roomId)) return { kind: 'room', id: u.roomId, point: h.point.clone() };
      if (this._ceilings.has(o)) return undefined;
      const seg = this._segs.get(o);
      if (seg) return this._wallRoom(seg, h.point);
      if (o === this.world) break;
    }
    return null;
  }

  /** Clicar numa parede escolhe o cômodo do lado de onde se olha. */
  _wallRoom(seg, point) {
    const cam = this._camera().position, mid = (seg.a + seg.b) / 2;
    const d = seg.normal.x * (cam.x - (seg.axis === 'x' ? mid : seg.pos)) + seg.normal.z * (cam.z - (seg.axis === 'x' ? seg.pos : mid));
    const id = d < 0 ? seg.roomA : seg.roomB;                                  // d > 0: a câmera está do lado de fora do cômodo A
    return id && this.idx.rooms.has(id) ? { kind: 'room', id, point: point.clone() } : null;
  }

  _floorPoint(x, y, levelId) {
    this._ray(x, y);
    return this.raycaster.ray.intersectPlane(_plane.set(_up, -this._levelOf(levelId).elevation), new THREE.Vector3());
  }

  // ============================================================================================================ arrastos da edição
  _dragCandidate(x, y) {
    const sel = this._sel;
    let inside = null;
    if (this._mode === 'planta' && sel && sel.kind === 'room') {
      // a borda do cômodo selecionado vem antes dos móveis: eles costumam estar encostados nela
      const room = this.idx.rooms.get(sel.id), p = room && this._floorPoint(x, y, room.level);
      const grip = p && E.roomGrip(room, p.x, p.z, this._gripReach(p));
      if (grip && grip.edges.length) return { kind: 'room', id: room.id, edges: grip.edges, p0: p };
      if (grip && grip.inside) inside = { kind: 'room', id: room.id, edges: [], p0: p };
    }
    const hit = this._pick(x, y);
    if (hit && hit.kind === 'item') return { kind: 'item', id: hit.id };
    if (hit && hit.kind === 'opening' && sel && sel.kind === 'opening' && sel.id === hit.id) return { kind: 'opening', id: hit.id };
    return inside;
  }

  _dragStart(g) {
    const c = g.edit, d = { ...c, snap: JSON.stringify(this.plan) };
    if (c.kind === 'item') {
      const it = this.idx.items.get(c.id), room = it && this.idx.rooms.get(it.room);
      if (!room) return;
      d.level = room.level;
      d.elev = this._levelOf(room.level).elevation;
      d.base = E.baseY(it, room, this.idx.items, this.cat);
      d.mount = E.mountOf(this.cat, it);
      // a pega é no plano da base, onde o ponteiro desceu: o móvel não pula para baixo do cursor
      this._ray(g.x0, g.y0);
      const p0 = this.raycaster.ray.intersectPlane(_plane.set(_up, -(d.elev + d.base)), new THREE.Vector3());
      d.offset = p0 ? [room.x + it.x - p0.x, room.z + it.z - p0.z] : [0, 0];
      d.lit = litKey(this.plan);                                               // um lustre levado a outro cômodo muda o plafon dos dois
      d.arch = E.archKey(this.plan);                                           // …e um móvel levado para perto de uma porta, a folha dela
      d.at = [it.room, it.x, it.z, it.rot];
      if (keyOf(this._sel) !== `item:${c.id}`) this._setSelection({ kind: 'item', id: c.id });
    } else if (c.kind === 'opening') {
      const op = this.idx.openings.get(c.id), room = op && this.idx.rooms.get(op.room);
      if (!room) return;
      d.elev = this._levelOf(room.level).elevation;
      const off = this._wallOffset(op, room, g.x0, g.y0, d.elev);
      d.grab = off == null ? 0 : op.offset - off;
    } else {
      d.plan0 = JSON.parse(d.snap);
      d.rect = null;
    }
    this._drag = d;
    this._setHover(null);
    this._cursor('grabbing');
  }

  _dragMove(x, y, alt) {
    const d = this._drag;
    if (d.kind === 'item') this._dragItem(x, y, alt);
    else if (d.kind === 'opening') this._dragOpening(x, y, alt);
    else this._dragRoom(x, y, alt);
  }

  _dragItem(x, y, alt) {
    const d = this._drag, plan = this.plan, it = this.idx.items.get(d.id);
    if (!it) return;
    this._ray(x, y);
    const P = this.raycaster.ray.intersectPlane(_plane.set(_up, -(d.elev + d.base)), _v1);
    if (!P) return;
    const before = { ...it };
    // o ponteiro sobre o piso de OUTRO cômodo do mesmo pavimento: o móvel passa a ser de lá
    const over = E.roomAt(plan, d.level, P.x, P.z);
    if (over && over.id !== it.room) { it.room = over.id; it.on = null; }
    const room = this.idx.rooms.get(it.room);
    const out = E.dragItem(it, room, P.x + d.offset[0] - room.x, P.z + d.offset[1] - room.z, this.cat, { free: alt || d.mount === 'teto' });
    it.x = out.x; it.z = out.z; it.rot = out.rot; it.wall = out.wall;
    if (d.mount === 'sobre') restOn(plan, it, this.cat);
    E.carryDependents(plan, it, before, this.idx.rooms);
    E.settleItems(plan, this.cat);
    this._placeItem(this.items.get(it.id));
    for (const dep of E.dependents(plan, it.id)) this._placeItem(this.items.get(dep.id));
    this._refreshOutlines();
    this._shadow();
    this.invalidate();
  }

  /** Onde, ao longo da parede da abertura, o ponteiro está (a distância do canto oeste/norte, como `offset`). */
  _wallOffset(op, room, x, y, elev) {
    const ray = this._ray(x, y), along = op.wall === 'n' || op.wall === 's';
    const pos = op.wall === 'n' ? room.z : op.wall === 's' ? room.z + room.d : op.wall === 'o' ? room.x : room.x + room.w;
    _n.set(along ? 0 : 1, 0, along ? 1 : 0);
    let p = null;
    if (Math.abs(ray.direction.dot(_n)) > 0.2) p = ray.intersectPlane(_plane.set(_n, -pos), _v1);   // de frente: o plano da parede
    if (!p) p = ray.intersectPlane(_plane.set(_up, -(elev + 1)), _v1);                              // quase de lado: um plano deitado
    if (!p) return null;
    return along ? p.x - room.x : p.z - room.z;
  }

  _dragOpening(x, y, alt) {
    const d = this._drag, op = this.idx.openings.get(d.id), room = op && this.idx.rooms.get(op.room);
    if (!room) return;
    const off = this._wallOffset(op, room, x, y, d.elev);
    if (off == null) return;
    const v = alt ? off + d.grab : Math.round((off + d.grab) / E.GRID) * E.GRID, before = op.offset;
    op.offset = v;
    E.cleanOpening(op, room);
    if (op.offset === before) return;
    E.refreshLinks(this.plan);
    if (this._rebuildNow()) { this._buildHouse(); this._afterSceneChange(); } else this._archStale = true;
    this._refreshOutlines();
    this.invalidate();
  }

  _dragRoom(x, y, alt) {
    const d = this._drag, plan = E.clone(d.plan0), room = plan.rooms.find((r) => r.id === d.id);
    if (!room) return;
    const P = this._floorPoint(x, y, room.level);
    if (!P) return;
    let rect = { x: room.x, z: room.z, w: room.w, d: room.d };
    if (d.edges.length) {
      for (const side of d.edges) rect = E.resizeRoomEdge(plan, { ...room, ...rect }, side, side === 'l' || side === 'o' ? P.x : P.z, { free: alt });
    } else {
      const m = E.snapRoomMove(plan, room, room.x + P.x - d.p0.x, room.z + P.z - d.p0.z, { free: alt });
      rect = { ...rect, x: m.x, z: m.z };
    }
    const key = `${rect.x}|${rect.z}|${rect.w}|${rect.d}`;
    if (key === d.rect) return;
    d.rect = key;
    E.setRoomRect(plan, room, rect, this.cat);
    E.settleItems(plan, this.cat);
    const prev = this.plan;
    this.plan = plan;
    this._sync(prev, { deferArch: true });                                     // móveis e contorno já; as paredes a cada ~100 ms
  }

  _dragEnd() {
    const d = this._drag;
    this._drag = null;
    if (!d) return;
    if (d.lit !== undefined && d.lit !== litKey(this.plan)) this._archStale = true;
    if (d.arch !== undefined && d.arch !== E.archKey(this.plan)) this._archStale = true;
    // a escada arrastada: o desenho dela depende de onde ela está (o lado livre, o guarda-corpo) — monta de novo
    const it = d.kind === 'item' ? this.idx.items.get(d.id) : null;
    if (it && it.type === 'escada' && d.at && d.at.join('|') !== [it.room, it.x, it.z, it.rot].join('|')) this._makeItem(it);
    if (this._archStale) {
      this._buildHouse();
      for (const e of this.items.values()) this._placeItem(e);
      this._syncLabels();
    }
    this._afterSceneChange({ fit: d.kind !== 'item' });
    if (JSON.stringify(this.plan) !== d.snap) {
      this.history.push(d.snap);                                               // o arrasto inteiro é um passo de desfazer
      this._mergeKey = null;
      this._emitChange(d.kind === 'room' && d.edges.length ? 'redimensionar' : 'mover', d.kind, d.id);
    }
    this._cursor('');
    this._syncControls();
  }

  /** Esc no meio do arrasto: tudo volta a como estava antes dele. */
  _cancelDrag() {
    const d = this._drag, g = this._gesture;
    this._drag = null;
    if (g && g.captured) { try { this.canvas.releasePointerCapture(g.id); } catch { /* já solto */ } }
    this._gesture = null;
    if (d) {
      const prev = this.plan;
      this.plan = JSON.parse(d.snap);
      this._sync(prev);
      if (this._lostSel) { this._lostSel = false; this._emit('onSelect', null); }
    }
    this._cursor('');
    this._syncControls();
  }

  _rebuildNow() { return performance.now() - (this._builtAt || 0) >= REBUILD_GAP && (this._buildMs || 0) < 60; }

  // ============================================================================================================ mudanças na planta
  /** Toda edição passa por aqui: muda uma cópia, confere, guarda o passo de desfazer, redesenha o necessário e avisa. */
  _change(reason, kind, id, mutate, { merge = null } = {}) {
    if (!this._alive || !this.plan) return null;
    if (this._drag) this._dragEnd();
    const snap = JSON.stringify(this.plan), next = JSON.parse(snap);
    let out;
    try { out = mutate(next, E.indexPlan(next)); } catch (err) {
      console.warn('casa3d: edição recusada', err);
      return null;
    }
    if (out === false || out == null) return null;
    E.settleItems(next, this.cat);
    if (JSON.stringify(next) === snap) return out;                             // nada mudou de verdade: nem passo de desfazer
    const now = performance.now();
    if (!(merge && merge === this._mergeKey && now - this._mergeAt < 1200)) this.history.push(snap);
    this._mergeKey = merge;
    this._mergeAt = now;
    const prev = this.plan;
    this.plan = next;
    this._sync(prev);
    this._emitChange(reason, kind, typeof out === 'string' ? out : id);
    return out;
  }

  _travel(dir) {
    if (!this._alive || !this.plan) return false;
    if (this._drag) this._dragEnd();
    const snap = this.history[dir](JSON.stringify(this.plan));
    if (snap == null) return false;
    const prev = this.plan;
    this.plan = JSON.parse(snap);
    this._mergeKey = null;
    this._sync(prev);
    this._emitChange(dir === 'undo' ? 'desfazer' : 'refazer', null, null);
    return true;
  }

  /** Reconstrói só o que mudou entre `prev` e a planta atual: um móvel, os móveis de um cômodo, a arquitetura. */
  _sync(prev, { deferArch = false } = {}) {
    this.idx = E.indexPlan(this.plan);
    const arch = E.archKey(prev) !== E.archKey(this.plan) || litKey(prev) !== litKey(this.plan)
      || (!deferArch && !!this._archStale);                                    // paredes atrasadas de um arrasto contam
    let rebuilt = false;
    if (arch) {
      if (deferArch && !this._rebuildNow()) this._archStale = true;
      else { this._buildHouse(); rebuilt = true; }
    }
    const diff = E.diffItems(prev, this.plan);
    for (const it of diff.removed) this._dropItem(it.id);
    for (const it of [...diff.added, ...diff.rebuilt]) this._makeItem(it);
    if (arch) for (const e of this.items.values()) this._placeItem(e);
    else for (const it of diff.moved) this._placeItem(this.items.get(it.id));
    for (const e of this.items.values()) e.item = this.idx.items.get(e.id) || e.item;
    if (arch || E.labelKey(prev) !== E.labelKey(this.plan)) this._syncLabels();
    if (this.focusRoomId && !this.idx.rooms.has(this.focusRoomId)) this.focusRoomId = null;
    if (this._level != null && !this.idx.levels.has(this._level)) { this._level = null; this._applyLevels(); }
    if (this._pulse) this._pulse.ids = this._pulse.ids.filter((pid) => this.items.has(pid));
    // o selecionado sumiu: a seleção cai já, mas o aviso sai depois do onChange (a tela recebe a planta nova primeiro)
    if (this._sel && !this._exists(this._sel)) { this._setSelection(null, false); this._lostSel = true; }
    if (this._hover && !this._exists(this._hover)) this._setHover(null);
    this._afterSceneChange({ fit: rebuilt || diff.added.length > 0 || diff.rebuilt.length > 0 });   // móvel novo pode passar da caixa do sol
  }

  /** Avisa a mudança e, se o selecionado sumiu com ela, a seleção vazia logo depois. */
  _emitChange(reason, kind, id) {
    this._emit('onChange', this.getPlan(), { reason, kind, id });
    if (this._lostSel) { this._lostSel = false; this._emit('onSelect', null); }
  }

  _patchItem(plan, idx, id, patch) {
    const it = idx.items.get(id);
    if (!it || !E.isObj(patch)) return false;
    const before = { ...it }, p = { ...patch };
    delete p.id;
    for (const k of ['x', 'z', 'w', 'd', 'h', 'rot', 'y']) if (k in p) { const n = Number(p[k]); if (Number.isFinite(n)) p[k] = n; else delete p[k]; }
    if ('room' in p && !idx.rooms.has(p.room)) delete p.room;
    if ('on' in p && p.on != null && (!idx.items.has(String(p.on)) || String(p.on) === id)) delete p.on;
    if (p.room && p.room !== it.room && !('x' in p) && !('z' in p)) {
      // mudou de cômodo pelo formulário: fica onde está na casa, se isso cair dentro do novo; senão, vai para o meio dele
      const a = idx.rooms.get(it.room), b = idx.rooms.get(p.room), wx = a.x + it.x, wz = a.z + it.z;
      const inside = wx >= b.x && wx <= b.x + b.w && wz >= b.z && wz <= b.z + b.d;
      p.x = inside ? wx - b.x : b.w / 2;
      p.z = inside ? wz - b.z : b.d / 2;
      if (!('on' in p)) p.on = null;
    }
    Object.assign(it, p);
    const room = idx.rooms.get(it.room), moved = ['x', 'z', 'w', 'd', 'rot', 'room'].some((k) => k in p);
    E.cleanItem(it, room, this.cat, moved);
    if (moved && !('wall' in p)) it.wall = E.wallOf(it, room);                // girou ou andou: encostado só se ainda estiver
    if (it.on && 'on' in p) {                                                  // pôs em cima de algo: vai para o tampo dele
      const s = idx.items.get(it.on);
      if (s && s.room === it.room && !E.overItem(s, it.x, it.z)) { it.x = s.x; it.z = s.z; }
    } else if (moved && !('on' in patch) && E.mountOf(this.cat, it) === 'sobre') {
      restOn(plan, it, this.cat);                                              // saiu de cima do apoio: pousa no que houver embaixo, ou no chão
    }
    if (['x', 'z', 'rot', 'room'].some((k) => k in p)) E.carryDependents(plan, it, before, idx.rooms);
    return it.id;
  }

  /** Onde nasce um móvel novo: o cômodo em foco, o do selecionado ou o que está no meio da tela. */
  _targetRoom() {
    const idx = this.idx;
    if (this.focusRoomId && idx.rooms.has(this.focusRoomId)) return idx.rooms.get(this.focusRoomId);
    if (this._sel) {
      const s = this._sel;
      const id = s.kind === 'room' ? s.id : s.kind === 'item' ? (idx.items.get(s.id) || {}).room : (idx.openings.get(s.id) || {}).room;
      if (id && idx.rooms.has(id)) return idx.rooms.get(id);
    }
    if (this._w && this._h) {
      const r = this.canvas.getBoundingClientRect(), hit = this._pick(r.left + r.width / 2, r.top + r.height / 2);
      if (hit && hit.kind === 'room') return idx.rooms.get(hit.id);
      if (hit && hit.kind === 'item') return idx.rooms.get(idx.items.get(hit.id).room);
      const lv = this._level || (this.plan.levels[0] && this.plan.levels[0].id);
      const p = this._floorPoint(r.left + r.width / 2, r.top + r.height / 2, lv);
      const room = p && E.roomAt(this.plan, lv, p.x, p.z);
      if (room) return room;
    }
    const t = this._mode === 'planta' ? this.planCtl.target : this.orbit.target;
    let best = null, bestD = Infinity;
    for (const room of this.plan.rooms) {
      if (!this._levelShown(room.level)) continue;
      const dd = Math.hypot(room.x + room.w / 2 - t.x, room.z + room.d / 2 - t.z);
      if (dd < bestD) { bestD = dd; best = room; }
    }
    return best || this.plan.rooms[0] || null;
  }

  /** A parede que fica de frente para a câmera (a do fundo, a que se vê). */
  _facingWall() {
    const cam = this._camera();
    cam.getWorldDirection(_v1);
    if (Math.hypot(_v1.x, _v1.z) < 0.25) return 'n';                          // de cima: a parede norte, no alto da tela
    return Math.abs(_v1.x) > Math.abs(_v1.z) ? (_v1.x > 0 ? 'l' : 'o') : _v1.z > 0 ? 's' : 'n';
  }

  // ============================================================================================================ teclado
  _onKey(e) {
    if (!this._alive || e.defaultPrevented || isTyping(e.target)) return;
    if (this._tour) {
      if (!['Shift', 'Control', 'Alt', 'Meta', 'CapsLock'].includes(e.key)) { this.stopTour(); e.preventDefault(); }
      return;
    }
    const active = document.activeElement;
    if (!this._inside && active !== this.canvas && !(active && this.container.contains(active) && active !== document.body)) return;
    const k = e.key, mod = e.ctrlKey || e.metaKey;
    if (this._editing && mod && (k === 'z' || k === 'Z')) { e.preventDefault(); if (e.shiftKey) this.redo(); else this.undo(); return; }
    if (this._editing && mod && (k === 'y' || k === 'Y')) { e.preventDefault(); this.redo(); return; }
    if (this._mode === 'caminhar' && !mod && e.code === 'KeyV') {             // V troca a vista: personagem ↔ olhos
      e.preventDefault();
      if (!e.repeat) this.setWalkView(this._walkPref === 'olhos' ? 'personagem' : 'olhos');
      return;
    }
    if (this._mode === 'caminhar' && !mod && ['KeyW', 'KeyA', 'KeyS', 'KeyD', 'KeyQ', 'KeyE', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'ShiftLeft', 'ShiftRight'].includes(e.code)) {
      e.preventDefault();
      this._keys.add(e.code);
      // andar pelas teclas cancela o caminho do clique (quem cuida disso é o passo); nos olhos, virar também
      if (this._walkPref === 'olhos' && !e.code.startsWith('Shift')) this.walker.stop();
      this._kick();
      return;
    }
    if (k === 'Escape') {
      if (this._drag) { e.preventDefault(); this._cancelDrag(); return; }
      if (this._sel) { e.preventDefault(); this._setSelection(null); }
      return;
    }
    if (!this._editing || !this._sel || this._drag) return;
    if (this._editKey(e)) e.preventDefault();
  }

  _editKey(e) {
    const s = this._sel, k = e.key, mod = e.ctrlKey || e.metaKey;
    if (s.kind === 'item') {
      const it = this.idx.items.get(s.id);
      if (!it) return false;
      if (!mod && (k === 'r' || k === 'R')) { this.updateItem(s.id, { rot: it.rot + (e.shiftKey ? -90 : 90) }); return true; }
      if (!mod && (k === '[' || k === ']')) { this.updateItem(s.id, { rot: it.rot + (k === ']' ? 15 : -15) }); return true; }
      if (mod && (k === 'd' || k === 'D')) { this.duplicateItem(s.id); return true; }
    }
    if (k === 'Delete' || k === 'Backspace') {
      if (s.kind === 'item') this.removeItem(s.id);
      else if (s.kind === 'opening') this.removeOpening(s.id);
      else this.removeRoom(s.id);
      return true;
    }
    if (!mod && k.startsWith('Arrow')) { this._nudge(s, k, e.shiftKey ? 0.01 : E.GRID); return true; }
    return false;
  }

  /** As setas empurram o selecionado: "para cima" afasta da câmera, no eixo da planta mais alinhado com a tela. */
  _nudge(s, key, step) {
    const cam = this._camera();
    cam.getWorldDirection(_v1);
    let fx = _v1.x, fz = _v1.z;
    if (Math.hypot(fx, fz) < 0.25) { _v2.set(0, 1, 0).applyQuaternion(cam.quaternion); fx = _v2.x; fz = _v2.z; }   // de cima: o alto da tela
    const [ax, az] = Math.abs(fx) >= Math.abs(fz) ? [Math.sign(fx), 0] : [0, Math.sign(fz)];
    const dir = { ArrowUp: [ax, az], ArrowDown: [-ax, -az], ArrowRight: [-az, ax], ArrowLeft: [az, -ax] }[key];
    if (!dir) return;
    const dx = dir[0] * step, dz = dir[1] * step, merge = `seta:${s.kind}:${s.id}`;
    if (s.kind === 'item') {
      this._change('mover', 'item', s.id, (plan, idx) => {
        const it = idx.items.get(s.id), room = it && idx.rooms.get(it.room);
        if (!room) return false;
        const before = { ...it };
        it.x += dx; it.z += dz;
        E.clampToRoom(it, room);
        it.wall = E.wallOf(it, room);
        if (E.mountOf(this.cat, it) === 'sobre') restOn(plan, it, this.cat);
        E.carryDependents(plan, it, before, idx.rooms);
        return it.id;
      }, { merge });
    } else if (s.kind === 'opening') {
      this._change('mover', 'opening', s.id, (plan, idx) => {
        const op = idx.openings.get(s.id), room = op && idx.rooms.get(op.room);
        if (!room) return false;
        const d = op.wall === 'n' || op.wall === 's' ? dx : dz;
        if (!d) return false;
        op.offset += d;
        E.cleanOpening(op, room);
        E.refreshLinks(plan);
        return op.id;
      }, { merge });
    } else {
      this._change('mover', 'room', s.id, (plan, idx) => {
        const room = idx.rooms.get(s.id);
        if (!room) return false;
        E.setRoomRect(plan, room, { x: room.x + dx, z: room.z + dz }, this.cat);
        return room.id;
      }, { merge });
    }
  }
}

/** A cópia de um quadro, cortina ou espelho vai para o lado do original, na mesma parede (à direita de quem olha; à esquerda se
 *  ali não couber). Afastada 20 cm, como os outros, ela ficaria solta no ar e metade dentro do original. */
function besideOnWall(copy, room, cat) {
  const a = (Number(copy.rot) || 0) * DEG, step = copy.w + 0.1, x0 = copy.x, z0 = copy.z;
  let best = null;
  for (const s of [1, -1]) {
    // o eixo x do móvel corre ao longo da parede: no mundo ele é (cos rot, −sin rot)
    const out = E.dragItem(copy, room, x0 + Math.cos(a) * step * s, z0 - Math.sin(a) * step * s, cat);
    const moved = Math.hypot(out.x - x0, out.z - z0);
    if (!best || moved > best.moved + 0.01) best = { ...out, moved };
    if (moved >= step - 0.06) break;
  }
  copy.x = best.x; copy.z = best.z; copy.rot = best.rot; copy.wall = best.wall;
}

/** Os cômodos com lustre ou ventilador de teto: a arquitetura (house.js) põe o plafon só nos outros, então isto também é dela. */
const CEILING_FIXTURES = new Set(['lustre', 'ventilador_teto']);
const litKey = (plan) => [...new Set(plan.items.filter((it) => CEILING_FIXTURES.has(it.type)).map((it) => String(it.room)))].sort().join('|');

/** Um móvel "sobre" fora do seu apoio: pousa no tampo que estiver embaixo dele, ou no chão. */
function restOn(plan, it, cat) {
  const idx = E.indexPlan(plan), sup = it.on ? idx.items.get(it.on) : null;
  if (sup && sup.room === it.room && E.overItem(sup, it.x, it.z)) return;
  const skip = new Set([it.id, ...E.dependents(plan, it.id).map((o) => o.id)]);
  const s = E.supportAt(plan, it.room, it.x, it.z, cat, skip);
  it.on = s ? s.item.id : null;
  it.y = s ? E.r3(s.top) : 0;
}
