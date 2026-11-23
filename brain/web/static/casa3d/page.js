/* Casa 3D — a tela do painel: enviar o vídeo da casa, acompanhar a análise e passear pela maquete (e arrumá-la).
 *
 * `pageCasa3d(root, arg, P)` é chamado pelo roteador do painel (app.js), que passa a ponte `P` para os utilitários dele.
 * Aqui só tem DOM: a maquete é do `HouseViewer` (viewer.js), carregado só quando existe uma planta para mostrar — a tela
 * abre rápido, e o three.js não pesa para quem ainda vai enviar o vídeo.
 *
 * O que aparece, conforme o estado da casa aberta:
 *   nenhuma casa .............. abertura: o que é, como filmar, enviar o vídeo
 *   envio ..................... o vídeo sobe em pedaços (retoma sozinho se a rede piscar)
 *   analisando ................ as etapas, o registro e os quadros que o Bip está vendo
 *   sem planta (novo/erro) .... o que houve e como retomar
 *   pronta .................... o palco: maquete + barras por cima + painel lateral (cômodos, detalhes, edição)
 *
 * A tela pode ser aberta e fechada muitas vezes: tudo o que ela liga (ouvintes, timers, envio, WebGL) é desfeito em
 * `S.leave`, e toda resposta atrasada confere `alive()` antes de tocar na página.
 */

const API = '/api/casa3d';
const CSS_URL = '/static/casa3d/casa3d.css';
const VIEWER_URL = '/static/casa3d/viewer.js';

let GEN = 0;                 // só a visita mais recente à tela segue viva
let LIVE = null;             // o `leave` da visita viva: a próxima o chama se o roteador não chegou a chamar
let cssReady = null;
// o jeito de ver a maquete acompanha o dono entre uma visita e outra (o modo sempre volta para a órbita)
// (o painel lateral: aberto por padrão quando sobra largura; depois vale o que o dono escolheu)
const KEEP = { walls: 'recorte', time: 'dia', labels: true, side: true, sideSet: false, walkView: 'personagem' };

// ---------------------------------------------------------------------------------------------- ícones (no traço do painel)
const svg = (body) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${body}</svg>`;
const ICONS = {
  home: svg('<path d="M3.5 11 12 4l8.5 7"/><path d="M5.5 9.5V20h13V9.5"/><path d="M10 20v-5.5h4V20"/>'),
  cube: svg('<path d="M12 2.8 4 7.2v9.6l8 4.4 8-4.4V7.2l-8-4.4z"/><path d="M4 7.2l8 4.4 8-4.4M12 11.6v9.6"/>'),
  orbit: svg('<circle cx="12" cy="12" r="2.2"/><path d="M4 12a8 8 0 0 1 13.7-5.6M20 12a8 8 0 0 1-13.7 5.6"/><path d="M18 3v4h-4M6 21v-4h4"/>'),
  walk: svg('<circle cx="13" cy="4.6" r="1.7"/><path d="M12 8l-1 6M11 14l2.5 3 .5 4M11 14l-1.5 3.5L7 21M12 8l3 2.5 2.5.5M12 8l-3.5 2-.5 3"/>'),
  top: svg('<path d="M12 3v8M8.5 7.5 12 11l3.5-3.5"/><rect x="4" y="14" width="16" height="6.5" rx="1.2"/>'),
  wallCut: svg('<path d="M4 20V6h7v8h9v6z"/>'),
  wallFull: svg('<rect x="4" y="5" width="16" height="15" rx="1"/><path d="M10 20v-6h4v6"/>'),
  wallHalf: svg('<rect x="4" y="12" width="16" height="8" rx="1"/><path d="M4 8.5V6h2.5M10 6h4M17.5 6H20v2.5"/>'),
  floorplan: svg('<rect x="3.5" y="4.5" width="17" height="15" rx="1.5"/><path d="M3.5 12h7M10.5 4.5v9M14 19.5v-6h6.5"/>'),
  sun: svg('<circle cx="12" cy="12" r="3.6"/><path d="M12 3v2.2M12 18.8V21M3 12h2.2M18.8 12H21M5.6 5.6l1.6 1.6M16.8 16.8l1.6 1.6M18.4 5.6l-1.6 1.6M7.2 16.8l-1.6 1.6"/>'),
  sunset: svg('<path d="M7.5 16a4.5 4.5 0 0 1 9 0"/><path d="M3 16h18M6 20h12M12 5v3M5.2 9.2 7 11M18.8 9.2 17 11"/>'),
  moon: svg('<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>'),
  tag: svg('<path d="M3.5 12.5V5A1.5 1.5 0 0 1 5 3.5h7.5L21 12l-8.5 8.5z"/><circle cx="8" cy="8" r="1.4"/>'),
  play: svg('<circle cx="12" cy="12" r="9"/><path d="M10 8.5v7l6-3.5z"/>'),
  camera: svg('<path d="M4 8.5A1.5 1.5 0 0 1 5.5 7H8l1.5-2.5h5L16 7h2.5A1.5 1.5 0 0 1 20 8.5v9a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 17.5z"/><circle cx="12" cy="13" r="3.4"/>'),
  expand: svg('<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/>'),
  shrink: svg('<path d="M9 4v5H4M20 9h-5V4M15 20v-5h5M4 15h5v5"/>'),
  edit: svg('<path d="M4 20h4l10-10-4-4L4 16v4z"/>'),
  undo: svg('<path d="M8 5 4 9l4 4"/><path d="M4 9h10a5.5 5.5 0 0 1 0 11H9"/>'),
  redo: svg('<path d="M16 5l4 4-4 4"/><path d="M20 9H10a5.5 5.5 0 0 0 0 11h5"/>'),
  dots: '<svg viewBox="0 0 24 24" fill="currentColor"><circle cx="5.5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="18.5" cy="12" r="1.6"/></svg>',
  down: svg('<path d="M6 9.5l6 6 6-6"/>'),
  left: svg('<path d="M14.5 6l-6 6 6 6"/>'),
  right: svg('<path d="M9.5 6l6 6-6 6"/>'),
  close: svg('<path d="M6 6l12 12M18 6 6 18"/>'),
  upload: svg('<path d="M12 16V4M7.5 8.5 12 4l4.5 4.5M4.5 15v3.5A1.5 1.5 0 0 0 6 20h12a1.5 1.5 0 0 0 1.5-1.5V15"/>'),
  download: svg('<path d="M12 4v12M7.5 11.5 12 16l4.5-4.5M4.5 16.5v2A1.5 1.5 0 0 0 6 20h12a1.5 1.5 0 0 0 1.5-1.5v-2"/>'),
  video: svg('<rect x="3" y="6" width="13" height="12" rx="2"/><path d="M16 10.5l5-3v9l-5-3"/>'),
  phone: svg('<rect x="2.5" y="7" width="19" height="10" rx="2"/><path d="M18.5 11v2"/>'),
  chat: svg('<path d="M4.5 5.5h15a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H11l-4.5 3.5v-3.5h-2a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1z"/>'),
  clock: svg('<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>'),
  search: svg('<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/>'),
  panel: svg('<rect x="3.5" y="4.5" width="17" height="15" rx="2"/><path d="M14.5 4.5v15"/>'),
  layers: svg('<path d="M12 4 3.5 8.5 12 13l8.5-4.5z"/><path d="M3.5 12.5 12 17l8.5-4.5M3.5 16.5 12 21l8.5-4.5"/>'),
  door: svg('<path d="M6.5 21V4.5A1.5 1.5 0 0 1 8 3h8a1.5 1.5 0 0 1 1.5 1.5V21M4 21h16"/><path d="M14 12v1.2"/>'),
  window: svg('<rect x="4.5" y="4.5" width="15" height="15" rx="1.5"/><path d="M12 4.5v15M4.5 12h15"/>'),
  star: svg('<path d="M12 3.6l2.5 5.2 5.7.8-4.1 4 1 5.7-5.1-2.7-5.1 2.7 1-5.7-4.1-4 5.7-.8z"/>'),
  refresh: svg('<path d="M20 5v5h-5"/><path d="M18.4 14.5a7 7 0 1 1-1.6-7.3L20 10"/>'),
  copy: svg('<rect x="8.5" y="8.5" width="11" height="11" rx="2"/><path d="M15.5 8.5V6A1.5 1.5 0 0 0 14 4.5H6A1.5 1.5 0 0 0 4.5 6v8A1.5 1.5 0 0 0 6 15.5h2.5"/>'),
  rotL: svg('<path d="M4.5 5v4.5H9"/><path d="M5 9.5a7.5 7.5 0 1 1 1.7 7.8"/>'),
  rotR: svg('<path d="M19.5 5v4.5H15"/><path d="M19 9.5a7.5 7.5 0 1 0-1.7 7.8"/>'),
  eye: svg('<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>'),
  spark: svg('<path d="M12 3v4M12 17v4M3 12h4M17 12h4M5.6 5.6l2.8 2.8M15.6 15.6l2.8 2.8M18.4 5.6l-2.8 2.8M8.4 15.6l-2.8 2.8"/>'),
  trash: svg('<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>'),
  plus: svg('<path d="M12 5v14M5 12h14"/>'),
  check: svg('<path d="M5 12l5 5L20 7"/>'),
  warn: svg('<path d="M12 3 2 21h20L12 3zM12 10v5M12 18v.5"/>'),
  info: svg('<circle cx="12" cy="12" r="9"/><path d="M12 10v6M12 7v.5"/>'),
  stop: '<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>',
  bip: svg('<rect x="5" y="8" width="14" height="10.5" rx="4.2"/><path d="M9.7 12.6v1.3M14.3 12.6v1.3M12 8V5.4"/><circle cx="12" cy="4.2" r="1.2"/>'),
  stairs: svg('<path d="M3.5 20H8v-4.5h4.5V11H17V6.5h3.5"/>'),
  cloud: svg('<path d="M7.3 18.5h9.9a4 4 0 0 0 .4-7.98 5.8 5.8 0 0 0-11.15 1.55A3.25 3.25 0 0 0 7.3 18.5z"/>'),
};

// ---------------------------------------------------------------------------------------------- textos fixos
const MODES = [['orbita', 'Órbita', 'orbit', 'girar em volta da maquete'], ['caminhar', 'Caminhar', 'walk', 'andar por dentro da casa'], ['planta', 'Planta', 'top', 'ver a casa de cima']];
// como se vê a casa ao caminhar (viewer.setWalkView; a tecla V alterna as duas)
const WALK_VIEWS = [['personagem', 'Personagem', 'bip', 'o Bip anda pela casa e a câmera vai atrás dele'], ['olhos', 'Olhos', 'eye', 'ver a casa pelos olhos do Bip']];
const WALK_IDS = new Set(WALK_VIEWS.map(([id]) => id));
const WALLS = [['recorte', 'Recorte', 'wallCut', 'as paredes da frente baixam para mostrar o interior'], ['altas', 'Altas', 'wallFull', 'paredes na altura real'],
  ['meia', 'Meia', 'wallHalf', 'todas as paredes a meia altura'], ['planta', 'Planta baixa', 'floorplan', 'só o traço das paredes']];
const TIMES = [['dia', 'Dia', 'sun', 'luz do meio-dia'], ['tarde', 'Tarde', 'sunset', 'sol baixo de fim de tarde'], ['noite', 'Noite', 'moon', 'luzes da casa acesas']];
const SIDE_PT = { n: 'norte', l: 'leste', s: 'sul', o: 'oeste' };
const OPENING_PT = { porta: 'Porta', janela: 'Janela', vao: 'Vão', portao: 'Portão' };
const STYLE_PT = { '': 'padrão', madeira: 'madeira', vidro: 'vidro', correr: 'de correr', grade: 'grade', basculante: 'basculante', chapa: 'chapa' };
// os estilos que a maquete sabe desenhar em cada tipo de abertura (os mesmos de styleOf em house.js; o primeiro é o padrão)
const STYLES = { porta: ['madeira', 'vidro', 'correr', 'grade'], janela: ['correr', 'basculante'], portao: ['grade', 'chapa'], vao: [] };
// medidas de uma abertura que acabou de trocar de tipo (as de house.js e schema.py)
const OPENING_NEW = { porta: { width: 0.82, height: 2.1, sill: 0 }, janela: { width: 1.4, height: 1.2, sill: 1 }, vao: { width: 1.2, height: 2.3, sill: 0 }, portao: { width: 2.6, height: 2.3, sill: 0 } };
const LOCAL_PT = { entrada: 'a da entrada', fundo: 'a do fundo', esquerda: 'a da esquerda', direita: 'a da direita' };
const FLOOR_PT = { madeira: 'Madeira', porcelanato: 'Porcelanato', ceramica: 'Cerâmica', cimento: 'Cimento', pedra: 'Pedra', grama: 'Grama', carpete: 'Carpete', marmore: 'Mármore', deck: 'Deck', terra: 'Terra' };
const FENCE_PT = { muro: 'muro', grade: 'grade', nenhum: 'nenhum' };
const PROVIDER_PT = { anthropic: 'a Anthropic', openai: 'a OpenAI' };                              // só para quem está na nuvem
const SEATED = new Set(['sofa', 'sofa_canto', 'mesa_jantar', 'mesa_redonda', 'mesa_externa']);     // onde "lugares" muda o desenho
const VIDEO_EXT = ['.mp4', '.mov', '.m4v', '.mkv', '.webm', '.avi', '.3gp', '.mts', '.hevc'];        // os mesmos de brain/map3d/video.py
const RETRY_WAIT = [1, 2, 4, 8, 15, 30];                                                            // s de espera antes de repetir o mesmo pedaço
const STOP_WORDS = new Set(['onde', 'fica', 'ficam', 'esta', 'estao', 'tem', 'que', 'uma', 'um', 'meu', 'minha', 'dos', 'das', 'do', 'da', 'de', 'para', 'com', 'os', 'as', 'o', 'a', 'e']);
const TIPS = [
  ['home', 'Comece pela entrada', 'Do portão ou da porta de entrada, como quem chega em casa.'],
  ['phone', 'Celular deitado, luz acesa', 'Filme na horizontal e acenda as luzes de cada cômodo.'],
  ['walk', 'Ande devagar', 'Em cada cômodo, pare na porta e diga o nome: “agora a cozinha”.'],
  ['orbit', 'Mostre os quatro cantos', 'Gire devagar até aparecerem todas as paredes.'],
  ['chat', 'Fale dos móveis', 'E do que quiser ver na planta: “o guarda-roupa da Larissa”, “a geladeira ao lado do fogão”.'],
  ['door', 'Diga para onde vai', 'Ao passar por uma porta: “saindo da sala para o corredor”.'],
  // o modelo troca esquerda e direita nos corredores; a fala do dono desempata
  ['stairs', 'Corredores e escadas', 'Diga de que lado fica cada porta e para que lado a escada vira: “a primeira à esquerda é o banheiro; a escada vira à direita”.'],
  ['clock', 'De 3 a 10 minutos bastam', 'Um vídeo só, sem cortes, pela casa toda.'],
];
// de quem entra no cômodo (heading) → qual parede da planta é cada parede "de quem entra" (o mesmo de brain/map3d/schema.py)
const LOCAL = {
  n: { entrada: 's', fundo: 'n', esquerda: 'o', direita: 'l' }, l: { entrada: 'o', fundo: 'l', esquerda: 'n', direita: 's' },
  s: { entrada: 'n', fundo: 's', esquerda: 'l', direita: 'o' }, o: { entrada: 'l', fundo: 'o', esquerda: 's', direita: 'n' },
};

// ---------------------------------------------------------------------------------------------- pequenos utilitários
const nf = (v, d = 2) => (Number(v) || 0).toLocaleString('pt-BR', { minimumFractionDigits: d, maximumFractionDigits: d });
const fmtInt = (n) => Math.round(Number(n) || 0).toLocaleString('pt-BR');
const fmtM = (v) => `${nf(v)} m`;
const nfs = (v, d = 2) => (Number(v) || 0).toLocaleString('pt-BR', { minimumFractionDigits: 0, maximumFractionDigits: d });   // sem zeros sobrando: 5,4
const fmtArea = (v) => `${nf(v, v >= 100 ? 0 : 1)} m²`;
const fmtBytes = (n) => (n >= 1073741824 ? `${nf(n / 1073741824, 2)} GB` : n >= 1048576 ? `${nf(n / 1048576, n >= 104857600 ? 0 : 1)} MB` : `${nf(n / 1024, 0)} kB`);
const fmtK = (n) => (n >= 1e6 ? `${nf(n / 1e6, 2)} mi` : n >= 1000 ? `${nf(n / 1000, 1)} mil` : fmtInt(n));
const fmtClock = (t) => { const s = Math.max(0, Math.round(t)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
const fmtDur = (t) => {
  const s = Math.max(0, Math.round(t)), h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h} h ${String(m).padStart(2, '0')} min` : m ? `${m} min ${String(s % 60).padStart(2, '0')} s` : `${s} s`;
};
const plural = (n, one, many) => `${fmtInt(n)} ${n === 1 ? one : many}`;
const cap = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : '');
const sentence = (s) => { const t = cap(String(s || '').trim()); return t && !/[.!?…)]$/.test(t) ? `${t}.` : t; };   // um motivo do servidor como frase
// o motivo de uma falha, para o dono: sem resposta do servidor o navegador só diria "Failed to fetch"
const errText = (err) => (err instanceof TypeError && !err.status && /fetch|network|load failed/i.test(err.message || '')
  ? 'sem resposta do Bip (a rede caiu ou ele está reiniciando)' : (err && err.message) || 'algo deu errado');
const norm = (s) => String(s ?? '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
const slugify = (s) => norm(s).replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40);
const isHex = (c) => typeof c === 'string' && /^#[0-9a-f]{6}$/i.test(c);
const clamp01 = (v) => Math.min(1, Math.max(0, v));
// o nome do modelo como se fala ("claude-fable-5-2" → "Claude Fable 5.2", "gpt-6.2-astra" → "GPT-6.2 Astra"); o resto fica como veio
function modelName(id) {
  const s = String(id || '').trim();
  const c = s.match(/^claude-([a-z]+)-(\d+)-(\d+)$/i);
  if (c) return `Claude ${cap(c[1])} ${c[2]}.${c[3]}`;
  const g = s.match(/^gpt-([\d.]+)(?:-([a-z]+))?$/i);
  if (g) return `GPT-${g[1]}${g[2] ? ` ${cap(g[2])}` : ''}`;
  return s;
}

/** Onde o móvel está, do jeito que se diz a quem entra no cômodo (a mesma conta de `where_in_room`, que o Bip usa ao falar). */
function whereInRoom(room, it) {
  const h = LOCAL[room.heading] ? room.heading : 'n';
  const w = Math.max(1e-6, Number(room.w)), d = Math.max(1e-6, Number(room.d)), x = Number(it.x) || 0, z = Number(it.z) || 0;
  let fx, fy;
  if (h === 'n') { fx = x / w; fy = (d - z) / d; } else if (h === 'l') { fx = z / d; fy = x / w; } else if (h === 's') { fx = (w - x) / w; fy = z / d; } else { fx = (d - z) / d; fy = (w - x) / w; }
  fx = clamp01(fx); fy = clamp01(fy);
  const a = ((Number(it.rot) || 0) * Math.PI) / 180, c = Math.abs(Math.cos(a)), s = Math.abs(Math.sin(a));
  const hx = (it.w * c + it.d * s) / 2, hz = (it.w * s + it.d * c) / 2;
  const [side, gap] = Object.entries({ o: x - hx, l: w - x - hx, n: z - hz, s: d - z - hz }).sort((p, q) => p[1] - q[1])[0];
  const across = fx < 0.36 ? 'à esquerda' : fx > 0.64 ? 'à direita' : 'no centro';
  if (gap <= 0.4) {
    const wall = Object.keys(LOCAL[h]).find((k) => LOCAL[h][k] === side) || 'fundo';
    if (wall === 'esquerda' || wall === 'direita') return `na parede da ${wall} de quem entra, ${fy < 0.36 ? 'logo na entrada' : fy > 0.64 ? 'mais para o fundo' : 'no meio dela'}`;
    return `na parede ${wall === 'entrada' ? 'da entrada' : 'do fundo'}, ${across}`;
  }
  if (fx >= 0.36 && fx <= 0.64 && fy >= 0.36 && fy <= 0.64) return 'no meio do cômodo';
  return `${fy < 0.36 ? 'perto da entrada' : fy > 0.64 ? 'mais para o fundo' : 'no meio'}, ${across}`;
}

/** O estilo da tela entra no <head> uma vez só; a primeira visita espera ele chegar para não piscar sem estilo. */
function ensureCss() {
  if (cssReady) return cssReady;
  if (document.querySelector('link[href*="casa3d/casa3d.css"]')) { cssReady = Promise.resolve(); return cssReady; }
  cssReady = new Promise((resolve) => {
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = CSS_URL;
    link.onload = link.onerror = () => resolve();
    setTimeout(resolve, 3000);
    document.head.append(link);
  });
  return cssReady;
}

/** Uma casinha em perspectiva isométrica, só de enfeite, para a abertura (desenhada aqui: sem imagem para carregar). */
function heroArt() {
  const S = 26, OX = 100, OY = 44;
  const p = (x, y, z) => `${(OX + (x - z) * 0.866 * S).toFixed(1)},${(OY + (x + z) * 0.5 * S - y * S).toFixed(1)}`;
  const poly = (cls, ...pts) => `<polygon class="${cls}" points="${pts.join(' ')}"/>`;
  // caixa de (x0, z0) a (x1, z1), altura h a partir de y0: tampo + as duas faces viradas para quem olha
  const box = (cls, x0, z0, x1, z1, h, y0 = 0) => poly(`${cls} f`, p(x0, y0 + h, z1), p(x1, y0 + h, z1), p(x1, y0, z1), p(x0, y0, z1))
    + poly(`${cls} s`, p(x1, y0 + h, z0), p(x1, y0 + h, z1), p(x1, y0, z1), p(x1, y0, z0)) + poly(`${cls} t`, p(x0, y0 + h, z0), p(x1, y0 + h, z0), p(x1, y0 + h, z1), p(x0, y0 + h, z1));
  const parts = [
    poly('fl', p(0, 0, 0), p(6, 0, 0), p(6, 0, 4), p(0, 0, 4)),
    poly('fl2', p(3.4, 0, 0), p(6, 0, 0), p(6, 0, 4), p(3.4, 0, 4)),
    box('wl', -0.12, -0.12, 6, 0, 1.4), box('wl', -0.12, 0, 0, 4, 1.4),            // paredes do fundo, altas
    box('rug', 0.7, 1.5, 2.7, 3.2, 0.03),
    box('fu', 0.5, 0.2, 2.5, 0.95, 0.5), box('fu', 0.5, 0.2, 2.5, 0.4, 0.4, 0.5),  // sofá e encosto
    box('wl', 3.34, 0, 3.46, 2.5, 1.4),                                             // parede do meio, com o vão da porta
    box('fu2', 1.2, 1.9, 2.2, 2.6, 0.32),                                           // mesa de centro
    box('fu', 3.9, 0.25, 5.6, 2.3, 0.38), box('fu2', 3.9, 0.25, 5.6, 0.45, 0.5, 0.38),   // cama e cabeceira
    box('fu2', 5.2, 3.0, 5.8, 3.6, 0.9),                                            // cômoda
    box('wl', 0, 4, 6.12, 4.12, 0.28), box('wl', 6, 0, 6.12, 4, 0.28),              // paredes da frente, recortadas
  ];
  const art = document.createElement('div');
  art.className = 'c3d-art';
  art.setAttribute('aria-hidden', 'true');
  art.innerHTML = `<svg viewBox="0 0 250 182" fill="none">${parts.join('')}</svg>`;
  return art;
}

// ============================================================================================== a tela
export default async function pageCasa3d(root, arg, P) {
  const { el, api, toast, modal, confirmBox, debounce, S } = P;
  // na primeira visita o módulo pode chegar depois de o dono já ter ido para outra tela: aí esta visita nem começa (senão
  // apagaria a tela nova); e duas visitas seguidas antes de o módulo chegar não deixam a primeira ligada
  if (S.page !== 'casa3d') return;
  if (LIVE) LIVE();
  const gen = ++GEN;
  let dead = false;
  const alive = () => !dead && gen === GEN && S.page === 'casa3d';

  // ---- o que esta visita liga, para S.leave desligar
  const offs = new Set();
  const on = (target, type, fn, opts) => {
    target.addEventListener(type, fn, opts);
    const off = () => { target.removeEventListener(type, fn, opts); offs.delete(off); };
    offs.add(off);
    return off;
  };
  const timers = new Set();
  const later = (fn, ms) => { const h = setTimeout(() => { timers.delete(h); if (alive()) fn(); }, ms); timers.add(h); return h; };
  const drop = (h) => { if (h) { clearTimeout(h); timers.delete(h); } };
  // pinturas juntadas num quadro só: os eventos da análise chegam vários por segundo
  const paints = new Set();
  let raf = 0;
  const paintSoon = (fn) => {
    paints.add(fn);
    if (raf) return;
    raf = requestAnimationFrame(() => {
      raf = 0;
      const run = [...paints];
      paints.clear();
      if (!alive()) return;
      for (const f of run) { try { f(); } catch (err) { console.warn(err); } }
    });
  };

  // ---- estado
  const st = {
    status: null, maps: [], principal: null, job: null, jobAt: 0, catalog: { categories: [], kinds: [], rooms: [], floors: [] }, kinds: new Map(), roomTypes: new Map(),
    id: null, meta: null, plan: null, history: 0, serverJson: '', view: '', openTk: 0, viewTk: 0, planTk: 0, back: null, wantEdit: null, deleting: false, polling: false,
    mode: 'orbita', walls: KEEP.walls, time: KEEP.time, labels: KEEP.labels, walkView: KEEP.walkView, editing: false, touring: false, tour: null, full: false,
    sideOpen: KEEP.side, tab: 'rooms', roomId: null, sel: null, level: null, query: '', hover: null, hoverKey: '', addedAt: 0, addRoom: null, addFilter: '',
    drafts: new Map(), flashT: 0,
  };
  // a gravação automática da planta; `mapId` é a casa cuja planta está na maquete (numa troca de casa, `st.id` muda antes
  // de a maquete receber a planta nova: o que se grava vai sempre para a casa de onde a planta saiu)
  const save = { state: 'ok', msg: '', timer: 0, json: '', putAt: 0, busy: null, again: false, mapId: null };
  const up = { file: null, name: '', notes: '', active: false, state: 'idle', id: null, chunk: 0, sent: 0, size: 0, xhr: null, samples: [], error: '', attempt: 0, retryUntil: 0, wake: null, guard: null };
  const ui = {};               // os nós da tela atual que são repintados (zerado a cada troca de tela)
  const coarse = window.matchMedia ? window.matchMedia('(pointer: coarse)') : { matches: false };
  let viewer = null, ro = null, pop = null, ticks = 0;

  // ---- pedacinhos de DOM
  const ic = (name, cls = '') => el('span', { class: `c3d-ic${cls ? ` ${cls}` : ''}`, 'aria-hidden': 'true', html: ICONS[name] || '' });
  const btn = (label, fn, cls = '', extra = {}) => el('button', { class: `btn ${cls}`.trim(), type: 'button', onclick: fn, ...extra }, label);
  const notice = (cls, ...kids) => el('div', { class: `notice ${cls}` }, ic(cls === 'good' ? 'check' : cls === 'info' ? 'info' : 'warn'), el('div', { class: 'pre-wrap' }, ...kids));
  const loading = (text) => el('div', { class: 'card c3d-loading' }, el('span', { class: 'c3d-spin' }), el('span', {}, text));
  const section = (title, count, ...body) => el('div', { class: 'c3d-sec' }, el('h5', {}, el('span', {}, title), count !== null && count !== undefined ? el('span', { class: 'c3d-n' }, String(count)) : null), ...body);
  const crumb = (label, fn) => el('button', { class: 'c3d-crumb', type: 'button', onclick: fn }, ic('left'), label);
  const swatch = (c) => el('i', { class: 'c3d-dot', style: { background: c } });
  const none = (text) => el('div', { class: 'c3d-none' }, text);
  const stopKeys = (e) => e.stopPropagation();   // o que se digita no painel não vira atalho da maquete (R gira, Delete remove…)

  // ---- a planta aberta
  const rooms = () => (st.plan && st.plan.rooms) || [];
  const items = () => (st.plan && st.plan.items) || [];
  const openings = () => (st.plan && st.plan.openings) || [];
  const levels = () => (st.plan && st.plan.levels) || [];
  const roomById = (id) => rooms().find((r) => r.id === id) || null;
  const itemById = (id) => items().find((i) => i.id === id) || null;
  const openingById = (id) => openings().find((o) => o.id === id) || null;
  const itemsIn = (rid) => items().filter((i) => i.room === rid);
  const roomName = (id) => { const r = roomById(id); return r ? r.name : ''; };
  const roomArea = (r) => (Number(r.w) || 0) * (Number(r.d) || 0);
  const kindOf = (type) => st.kinds.get(type) || { key: type, label: type || 'objeto', cat: 'geral', w: 0.5, d: 0.5, h: 0.5, mount: 'piso', y: 0 };
  const floorColor = (r) => (r.floor && isHex(r.floor.color) ? r.floor.color : (st.roomTypes.get(r.type) || {}).color || '#3a4150');
  const dims = (it) => `${nf(it.w)} × ${nf(it.d)} × ${nf(it.h)} m`;
  const warnings = () => ((st.plan && st.plan.meta && st.plan.meta.warnings) || []).filter((w) => typeof w === 'string' && w.trim());
  const metaError = () => (st.meta && st.meta.status === 'erro' && st.meta.error ? st.meta.error : '');
  const visionOk = () => !!(st.status && st.status.vision && st.status.vision.available);
  const whyNotReady = () => {
    const s = st.status || {};
    return (s.vision && !s.vision.available && s.vision.reason) || (s.video && !s.video.ok && s.video.reason) || 'falta configurar um modelo de visão para o Bip analisar o vídeo';
  };
  // o servidor de visão roda nesta casa (status.vision.local)? Sem o campo, vale a nuvem: na dúvida, o aviso é o mais cauteloso
  const visionLocal = () => !!(st.status && st.status.vision && st.status.vision.local === true);
  // a narração: transcrita na nuvem, aqui, ou nenhuma (pelo texto que stt_plan, em transcribe.py, manda para o painel)
  const narration = () => {
    const t = norm(st.status && st.status.stt);
    if (!t || /^(sem narracao|narracao desligada)/.test(t)) return '';
    return /openai/.test(t) ? 'nuvem' : 'local';
  };
  const jobRunning = () => !!(st.job && st.job.status === 'rodando');
  const frameUrl = (i) => `${API}/maps/${st.id}/frames/${i}.jpg`;
  // em que ponto do vídeo está o quadro: o tempo que veio com ele, senão o da lista de quadros da casa (lida uma vez por casa)
  const frameTime = (f) => (Number.isFinite(f.t) ? f.t : st.frameTimes && st.frameTimes.id === st.id ? st.frameTimes.map.get(f.i) : undefined);

  // ---- o viewer, sempre por aqui: sem ele (não carregou, sem WebGL) a tela continua de pé
  const v = (method, ...args) => {
    if (!viewer || typeof viewer[method] !== 'function') return undefined;
    try { return viewer[method](...args); } catch (err) { console.warn(`casa3d: viewer.${method}`, err); return undefined; }
  };
  const livePlan = () => { const p = v('getPlan'); return p && Array.isArray(p.rooms) ? p : st.plan; };
  // a planta como vai para o servidor: o nome é o da casa (renomear não passa pelo viewer)
  const planToSave = () => {
    const p = livePlan(), id = save.mapId || st.id;
    const m = st.meta && st.meta.id === id ? st.meta : st.maps.find((x) => x.id === id);
    return p && m && m.name ? { ...p, name: m.name } : p;
  };

  // ---- avisos e caixas: em tela cheia só aparece o que está dentro do palco
  const fsEl = () => document.fullscreenElement || document.webkitFullscreenElement || null;
  const exitFull = () => {
    if (!fsEl()) return;
    try { const r = (document.exitFullscreen || document.webkitExitFullscreen).call(document); if (r && r.catch) r.catch(() => {}); } catch { /* já saiu */ }
  };
  function say(msg, kind = '') {
    toast(msg, kind);
    if (!ui.flash || !ui.stage || fsEl() !== ui.stage) return;
    ui.flash.textContent = msg;
    ui.flash.className = `c3d-flash show ${kind}`;
    drop(st.flashT);
    st.flashT = later(() => { if (ui.flash) ui.flash.className = 'c3d-flash'; }, 3200);
  }
  const openModal = (nodes) => {
    exitFull();
    for (const n of nodes) if (n && n.addEventListener) n.addEventListener('keydown', stopKeys);
    modal.open(nodes);
  };
  const ask = (title, text, onYes, yes) => { exitFull(); confirmBox(title, text, async () => { try { await onYes(); } catch (err) { toast(errText(err), 'err'); } }, yes); };
  // enquanto a pergunta espera, a casa aberta pode mudar por fora (apagada em outro aparelho: a principal abre no lugar) — o
  // "sim" vale só para a casa em que a pergunta foi feita, nunca para a que abriu depois
  const stillOn = (mid) => {
    if (!alive()) return false;
    if (st.id === mid) return true;
    toast('a casa aberta mudou enquanto a pergunta esperava: nada foi feito', '');
    return false;
  };
  function download(blob, name) {
    const url = URL.createObjectURL(blob);
    const a = el('a', { href: url, download: name, style: { display: 'none' } });
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
  }

  // ---- menus suspensos (a casa, as opções): fecham ao clicar fora ou com Esc
  function closePop() {
    if (!pop) return;
    for (const off of pop.offs) off();
    pop.box.remove();
    pop.anchor.setAttribute('aria-expanded', 'false');
    pop = null;
  }
  function openPop(anchor, entries) {
    const same = pop && pop.anchor === anchor;
    closePop();
    if (same) return;
    const box = el('div', { class: 'c3d-pop', role: 'menu' }, ...entries);
    (anchor.closest('.c3d-popwrap') || anchor.parentNode).append(box);
    anchor.setAttribute('aria-expanded', 'true');
    // não deixa o menu sair do palco (ou da janela): vira para a esquerda e, sem espaço embaixo, abre para cima
    const frame = (ui.sideBody && ui.sideBody.contains(box) ? ui.sideBody : ui.stage && ui.stage.contains(box) ? ui.stage : null);
    const lim = frame ? frame.getBoundingClientRect() : { left: 0, top: 0, right: window.innerWidth, bottom: window.innerHeight };
    const room = lim.right - lim.left - 12;
    if (box.offsetWidth > room) box.style.maxWidth = `${Math.max(180, room)}px`;
    const r = box.getBoundingClientRect();
    if (r.right > lim.right - 6) box.classList.add('flip');
    // no celular, virado para a esquerda o menu largo ainda passava da borda do palco (e era cortado): encosta nela
    const left = box.getBoundingClientRect().left;
    if (box.classList.contains('flip') && left < lim.left + 6) box.style.right = `${Math.round(left - lim.left - 6)}px`;
    if (r.bottom > lim.bottom - 6 && r.top - r.height - 12 > lim.top) box.classList.add('up');
    const first = box.querySelector('.c3d-mi:not(:disabled)');
    if (first) first.focus({ preventScroll: true });
    pop = { box, anchor, offs: [
      on(document, 'pointerdown', (e) => { if (!box.contains(e.target) && !anchor.contains(e.target)) closePop(); }, true),
      on(document, 'keydown', (e) => { if (e.key === 'Escape') { e.stopPropagation(); closePop(); anchor.focus(); } }, true),   // na captura: o painel lateral segura as teclas dele
    ] };
  }
  const mi = (icon, label, fn, { danger = false, disabled = false, hint = '', cls = '' } = {}) => el('button', {
    class: `c3d-mi${danger ? ' danger' : ''}${cls ? ` ${cls}` : ''}`, type: 'button', role: 'menuitem', disabled, onclick: () => { closePop(); fn(); },
  }, ic(icon), el('span', { class: 'c3d-mi-t' }, el('span', {}, label), hint ? el('small', {}, hint) : null));
  const sep = () => el('div', { class: 'c3d-pop-sep' });

  // ---- quadros do vídeo em tamanho maior (dentro do palco quando ele está em tela cheia)
  function closeLightbox() { if (ui.lightbox) ui.lightbox(); }
  function lightbox(frames, at, caption) {
    closeLightbox();
    let k = at;
    const img = el('img', { alt: caption || 'quadro do vídeo' });
    const cap2 = el('figcaption', { class: 'c3d-lb-cap' });
    const nav = (icon, label, step) => el('button', { class: 'c3d-lb-nav', type: 'button', title: label, 'aria-label': label, onclick: () => go(step) }, ic(icon));
    const prev = nav('left', 'quadro anterior', -1), next = nav('right', 'próximo quadro', 1);
    const show = () => {
      const f = frames[k], t = frameTime(f);
      img.src = frameUrl(f.i);
      cap2.textContent = [caption, `quadro ${k + 1} de ${frames.length}`, Number.isFinite(t) ? `aos ${fmtClock(t)} do vídeo` : null].filter(Boolean).join(' · ');
      prev.hidden = next.hidden = frames.length < 2;
    };
    const go = (step) => { k = (k + step + frames.length) % frames.length; show(); };
    const box = el('div', { class: 'c3d-lightbox', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'quadro do vídeo' }, prev, el('figure', {}, img, cap2), next,
      el('button', { class: 'c3d-lb-nav c3d-lb-x', type: 'button', title: 'fechar', 'aria-label': 'fechar', onclick: () => close() }, ic('close')));
    box.addEventListener('click', (e) => { if (e.target === box) close(); });
    // na captura: as setas não podem chegar à maquete (andariam com a câmera por trás da foto)
    const offKey = on(document, 'keydown', (e) => {
      if (e.key === 'Escape') { e.stopPropagation(); close(); } else if (e.key === 'ArrowLeft') { e.stopPropagation(); go(-1); } else if (e.key === 'ArrowRight') { e.stopPropagation(); go(1); }
    }, true);
    const close = () => { offKey(); box.remove(); ui.lightbox = null; };
    ui.lightbox = close;
    (ui.stage && fsEl() === ui.stage ? ui.stage : wrap).append(box);
    show();
  }
  function frameThumb(frames, k, caption, more = '') {
    const img = el('img', { src: frameUrl(frames[k].i), alt: '', loading: 'lazy', decoding: 'async' });
    const b = el('button', { class: 'c3d-frame', type: 'button', title: 'ver maior', onclick: () => lightbox(frames, k, caption) }, img, more ? el('span', { class: 'c3d-frame-more' }, more) : null);
    img.addEventListener('error', () => b.remove());      // quadro que não existe mais no disco some da tira
    return b;
  }

  // ---- trocar o que a tela mostra
  function setView(name, build) {
    if (st.view === 'palco') teardownStage();
    closePop();
    closeLightbox();
    for (const k of Object.keys(ui)) delete ui[k];
    st.view = name;
    wrap.dataset.view = name;
    wrap.replaceChildren(...[build()].flat().filter(Boolean));
  }
  const setHash = (id) => {
    const hash = id ? `#/casa3d/${id}` : '#/casa3d';
    if (location.hash === hash) return;
    try { history.replaceState(history.state, '', hash); } catch { /* sem histórico (arquivo local): a tela funciona igual */ }   // replaceState não acorda o roteador
  };

  // ---------------------------------------------------------------------------------------------- dados: casas, trabalho, eventos
  function setCatalog(cat) {
    st.catalog = { categories: [], kinds: [], rooms: [], floors: [], ...(cat || {}) };
    st.kinds = new Map(st.catalog.kinds.map((k) => [k.key, k]));
    st.roomTypes = new Map(st.catalog.rooms.map((r) => [r.key, r]));
  }
  function mergeMeta(meta) {
    if (!meta || !meta.id) return;
    const k = st.maps.findIndex((m) => m.id === meta.id);
    if (k >= 0) st.maps[k] = meta; else st.maps.unshift(meta);
    if (meta.principal) { st.principal = meta.id; for (const m of st.maps) if (m.id !== meta.id) m.principal = false; }
    if (meta.id === st.id) st.meta = meta;
  }
  function applyOverview(ov) {
    if (!ov) return;
    if (ov.status) st.status = ov.status;
    st.maps = Array.isArray(ov.maps) ? ov.maps : [];
    st.principal = ov.principal || null;
    const mine = st.id && st.maps.find((m) => m.id === st.id);
    if (mine) st.meta = mine;
    onJob(ov.job || null);
  }
  // a casa para abrir: a pedida na URL; senão a que está sendo analisada agora; senão a principal; senão a mais recente
  function pickMap(want) {
    const has = (id) => !!id && st.maps.some((m) => m.id === id);
    if (has(want)) return want;
    if (jobRunning() && st.job.kind === 'analise' && has(st.job.map_id)) return st.job.map_id;
    if (has(st.principal)) return st.principal;
    return st.maps.length ? st.maps[0].id : null;
  }
  const refreshOverview = debounce(async () => {
    if (!alive()) return;
    let ov;
    try { ov = await api(API); } catch { return; }
    if (!alive()) return;
    applyOverview(ov);
    paintHouse();
    paintReady();
    if (st.view === 'abertura' && st.maps.length && !up.active && !up.file) openMap(pickMap(null));     // a primeira casa apareceu por outro caminho
  }, 450);

  function onEvent(kind, data) {
    if (!alive()) return;
    // o perfil de privacidade mudou: o "só local" fecha (ou abre) a análise na nuvem — o status é relido e a tela acompanha
    if (kind === 'profile') { if (st.booted) refreshOverview(); return; }
    if (kind !== 'casa3d' || !data) return;
    // o SSE do painel reprisa o histórico ao conectar: antes da primeira visão geral, o trabalho que vale é o dela
    if (data.kind === 'job') { if (st.booted) onJob(data.job || null); }
    else if (data.kind === 'mapa') onMapEvent(data);
  }

  function onMapEvent(ev) {
    if (ev.what === 'apagada') {
      st.maps = st.maps.filter((m) => m.id !== ev.id);
      if (save.mapId === ev.id) forgetSave();             // nada fica por gravar numa casa que deixou de existir
      if (ev.id === st.id && !st.deleting) {
        toast('esta casa foi apagada', '');
        if (st.view === 'envio') { Object.assign(st, { id: null, meta: null, plan: null, back: null }); paintHouse(); } else goDefault();   // quem está enviando um vídeo fica onde está
      } else paintHouse();
      return;
    }
    refreshOverview();                                    // nome, estado, principal e resumo das casas
    if (ev.id !== st.id || ev.what !== 'plano' || st.view !== 'palco') return;
    if (save.busy || Date.now() - save.putAt < 3000) return;     // é o eco da minha própria gravação
    reloadPlan();
  }

  // o instante (no relógio do servidor) em que o retrato do trabalho foi tirado
  const jobAt = (j) => (Number(j.started) || 0) + (Number(j.elapsed) || 0);
  function onJob(job) {
    const prev = st.job;
    const same = !!(job && prev && prev.id === job.id);
    // um retrato mais velho do que o que já temos (evento reprisado, consulta que cruzou com um evento) não faz nada andar
    // para trás: nem o trabalho de agora, nem um que já terminou
    if (job && prev && jobAt(job) < jobAt(prev) - 0.05) return;
    if (same && job.status === 'rodando' && prev.status !== 'rodando') return;
    st.job = job;
    st.jobAt = performance.now();
    paintSoon(paintJob);
    if (!job) {
      if (prev && prev.status === 'rodando' && prev.map_id === st.id && st.view === 'andamento') openMap(st.id);   // o Bip reiniciou no meio
      return;
    }
    if (job.status === 'rodando') {
      const started = !(same && prev.status === 'rodando');
      if (started && job.kind === 'analise' && job.map_id === st.id && (st.view === 'palco' || st.view === 'pendente')) showProgress();
      return;
    }
    if (same && prev.status === 'rodando') jobEnded(job);
  }

  function jobEnded(job) {
    refreshOverview();
    const remount = job.kind === 'analise' && job.redo === 'montagem';
    if (job.map_id !== st.id) {                            // terminou a de outra casa: só o aviso
      const other = st.maps.find((m) => m.id === job.map_id);
      if (job.kind === 'analise' && job.status === 'pronto') toast(`Planta ${remount ? 'remontada' : 'pronta'}: “${other ? other.name : 'a outra casa'}” já abre no menu da casa.`, 'ok');
      return;
    }
    if (job.kind === 'analise') {
      if (job.status === 'pronto') toast(remount ? 'Planta remontada com o que o modelo já tinha descrito.' : 'Planta pronta: o Bip montou a casa.', 'ok');
      else if (job.status === 'erro') toast(job.error || (remount ? 'a remontagem parou' : 'a análise parou'), 'err');
      else toast(remount ? 'remontagem cancelada — a planta continua como estava' : 'análise cancelada — o que já foi feito está guardado', '');
      if (st.view === 'andamento') {
        // a remontagem termina em menos de um segundo: a tela de andamento fica um instante, já completa, em vez de piscar
        const id = st.id, wait = 900 - (performance.now() - (st.progressAt || 0));
        if (wait > 30) later(() => { if (st.view === 'andamento' && st.id === id) openMap(id); }, wait); else openMap(id);
      } else if (st.view === 'palco' && job.status === 'pronto') {
        // rápida demais até para a tela de andamento abrir: a planta nova chega aqui mesmo (o evento do mapa pode passar por
        // eco da gravação feita logo antes e ser ignorado — e a maquete velha voltaria a ser gravada por cima)
        openMap(st.id);
      }
      return;
    }
    // ajuste por palavras ou "olhar de novo" de um cômodo: a planta nova chega pelo evento do mapa; aqui é só o aviso
    if (job.status === 'pronto') {
      if (job.room) {                                      // o pedido foi atendido: a caixa volta vazia (mesmo se a planta não mudou)
        st.drafts.delete(job.room);
        if (ui.help && ui.help.roomId === job.room) ui.help.text.value = '';
      }
      // a explicação que o modelo deu vem no fim do registro, depois do travessão ("… — tirei a poltrona")
      const last = String(((job.log || []).slice(-1)[0] || {}).text || ''), why = last.includes(' — ') ? last.split(' — ').slice(1).join(' — ') : '';
      const name = roomName(job.room) || 'o cômodo';
      say(`${job.kind === 'comodo' ? `${name}: descrição refeita a partir do vídeo` : `${name}: ajuste pronto`}${why ? ` — ${why}` : ''}`, 'ok');
      reloadPlan();
    } else if (job.status === 'erro') say(job.error || 'não deu certo desta vez', 'err');
    else say('ajuste cancelado', '');
  }

  // uma consulta por vez; quem pede no meio de outra espera a resposta dela (routeView decide a tela por ela)
  function pollJob() {
    if (st.polling) return st.polling;
    st.polling = (async () => {
      try { const r = await api(`${API}/job`); if (alive()) onJob((r && r.job) || null); } catch { /* o próximo tique tenta de novo */ } finally { st.polling = null; }
    })();
    return st.polling;
  }
  async function cancelJob() {
    if (!jobRunning()) return;
    const g = ui.pg, h = ui.help;
    if (g && g.cancel) { g.cancel.disabled = true; g.cancel.textContent = 'cancelando…'; }
    if (h && h.cancel) h.cancel.disabled = true;
    try { await api(`${API}/job/cancel`, { method: 'POST' }); } catch (err) {
      toast(errText(err), 'err');                         // o pedido não chegou: o botão volta a valer
      if (g && g.cancel) { g.cancel.disabled = false; g.cancel.textContent = 'Cancelar análise'; }
      if (h && h.cancel) h.cancel.disabled = false;
    }
  }
  const elapsedNow = (job) => (job.elapsed || 0) + (job.status === 'rodando' ? (performance.now() - st.jobAt) / 1000 : 0);

  function paintJob() {
    paintProgress();
    paintRoomHelp();
    paintPending();
    if (ui.stage) paintTop();
  }

  function tick() {
    if (!alive()) { clearInterval(ticker); return; }
    ticks += 1;
    // uma tela anterior que respondeu atrasada (o roteador não a cancela) pode ter escrito por cima desta: ela volta ao lugar
    if (!wrap.isConnected && root.isConnected) { root.replaceChildren(wrap); paintSoon(measure); }
    if (jobRunning()) {
      paintSoon(paintClock);
      if (ticks % 4 === 0 && !document.hidden) pollJob();       // por segurança: um evento perdido não deixa a tela parada
    }
    if (up.active) { sample(); paintUpload(); }
    if (st.view === 'palco') followWalkView();           // a vista trocada por dentro do viewer, sem aviso
  }

  // ---------------------------------------------------------------------------------------------- abrir a tela e uma casa
  async function boot() {
    setView('carregando', () => loading('abrindo a Casa 3D…'));
    await ensureCss();
    if (!alive()) return;
    let ov, cat;
    try { [ov, cat] = await Promise.all([api(API), api(`${API}/catalog`)]); } catch (err) { if (alive()) showFatal(err, boot); return; }
    if (!alive()) return;
    setCatalog(cat);
    applyOverview(ov);
    st.booted = true;                                      // daqui em diante os eventos do trabalho valem
    const first = pickMap(arg);
    if (first) await openMap(first); else showWelcome();
  }

  function showFatal(err, retry) {
    const off = !!err && err.code === 'off';
    setView('falha', () => el('div', { class: 'card c3d-state' },
      el('div', { class: `c3d-state-ic${off ? '' : ' crit'}` }, ic(off ? 'cube' : 'warn')),
      el('h3', {}, off ? 'A Casa 3D está desligada' : 'Não consegui abrir a Casa 3D'),
      el('p', {}, off ? 'Para ligar, ponha ROBO_MAP3D_ENABLED=true no .env do Bip e reinicie.' : (err && err.status ? err.message : 'Sem resposta do Bip — ele está rodando?')),
      retry ? btn('Tentar de novo', retry, 'primary') : null));
  }

  async function goDefault() {
    try { const ov = await api(API); if (alive()) applyOverview(ov); } catch { /* fica com a lista que já tinha */ }
    if (!alive()) return;
    const next = pickMap(null);
    if (next) await openMap(next); else showWelcome();
  }

  async function openMap(id) {
    const tk = ++st.openTk;
    closePop();
    if (st.view === 'palco' && st.id && st.id !== id) {
      if (st.editing) setEditing(false);                  // a casa que sai não recebe mais edições enquanto a outra carrega
      await flushSave();                                   // o que faltava gravar vai para a casa que está saindo
    }
    if (!alive() || tk !== st.openTk) return;
    const known = st.maps.find((m) => m.id === id);
    const label = known ? `abrindo ${known.name}…` : 'abrindo a casa…';
    if (st.view === 'palco' && ui.stage) veil(label); else setView('carregando', () => loading(label));
    let data;
    try { data = await api(`${API}/maps/${id}`); } catch (err) {
      if (!alive() || tk !== st.openTk) return;
      if (err.status === 404) {
        toast('essa casa não existe mais', 'err');
        st.maps = st.maps.filter((m) => m.id !== id);
        if (st.id === id) st.id = null;
        await goDefault();
      } else showFatal(err, () => openMap(id));
      return;
    }
    if (!alive() || tk !== st.openTk) return;
    st.id = id;
    st.frameTimes = null;                                  // uma análise nova pode ter separado outros quadros
    st.meta = data.meta;
    st.plan = data.plan && Array.isArray(data.plan.rooms) ? data.plan : null;
    st.serverJson = st.plan ? JSON.stringify(st.plan) : '';
    st.history = data.history || 0;
    mergeMeta(data.meta);
    setHash(id);
    await routeView(tk);
  }

  // o estado da casa decide a tela: analisando → andamento; com planta → palco; sem planta → o que houve e como retomar
  async function routeView(tk) {
    const m = st.meta;
    const mine = () => (st.job && st.job.map_id === m.id ? st.job : null);
    if (m.status === 'analisando' && !(mine() && mine().status === 'rodando')) {
      await pollJob();                                     // logo depois do envio o evento do trabalho pode ainda não ter chegado
      if (!alive() || tk !== st.openTk) return;
    }
    const job = mine();
    if (job && job.kind === 'analise' && job.status === 'rodando') { showProgress(); return; }
    if (st.plan) { showStage(); return; }
    if (m.status === 'erro') showPending('erro');
    else if (m.status === 'analisando') showPending('interrompida');
    else showPending(job && job.kind === 'analise' && job.status === 'cancelado' ? 'cancelada' : 'nova');
  }

  // `mid`: a casa da pergunta (a de uma confirmação), não a que estiver aberta quando o "sim" chegar
  async function startAnalysis(redo, mid = st.id) {
    try {
      const r = await api(`${API}/maps/${mid}/analyze`, { method: 'POST', body: { redo } });
      if (!alive()) return;
      const unseen = !!(r.job && r.job.id && !(st.job && st.job.id === r.job.id));     // nenhum evento dele chegou ainda
      onJob(r.job);
      // a remontagem leva menos de um segundo: a resposta pode já trazer o trabalho terminado, antes de qualquer evento
      if (unseen && r.job.status !== 'rodando' && st.job && st.job.id === r.job.id) jobEnded(r.job);
      else if (st.view !== 'andamento' && jobRunning() && st.job.map_id === st.id) showProgress();
    } catch (err) { say(errText(err), 'err'); }
  }

  // ---- criar casas sem vídeo
  async function createDemo() {
    try { const meta = await api(`${API}/demo`, { method: 'POST' }); if (!alive()) return; mergeMeta(meta); await openMap(meta.id); } catch (err) { toast(errText(err), 'err'); }
  }
  async function createBlank() {
    try {
      const meta = await api(`${API}/blank`, { method: 'POST', body: { name: '' } });
      if (!alive()) return;
      mergeMeta(meta);
      st.wantEdit = meta.id;                               // casa vazia: já abre no editor, com o catálogo à mão
      toast('Casa criada: ajuste a sala e vá adicionando os cômodos.', 'ok');
      await openMap(meta.id);
    } catch (err) { toast(errText(err), 'err'); }
  }

  // ---------------------------------------------------------------------------------------------- abertura e envio do vídeo
  const uploadAllowed = () => !!(st.status && st.status.ready);
  const maxBytes = () => Math.round(((st.status && st.status.max_upload_gb) || 8) * 1073741824);

  function checkFile(file) {
    if (!file) return 'escolha o arquivo do vídeo';
    const dot = file.name.lastIndexOf('.'), ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : '';
    if (!VIDEO_EXT.includes(ext)) return `“${ext || file.name}” não parece um vídeo — envie um arquivo ${VIDEO_EXT.slice(0, 5).map((e) => e.slice(1)).join(', ')}…`;
    if (!file.size) return 'esse arquivo está vazio';
    if (file.size > maxBytes()) return `o vídeo tem ${fmtBytes(file.size)} e o limite é ${nf(maxBytes() / 1073741824, 0)} GB — filme em 1080p ou corte o vídeo`;
    return '';
  }
  function chooseFile(file) {
    if (up.active || !file) return;
    const why = checkFile(file);
    Object.assign(up, { file: why ? null : file, error: why, state: 'idle', id: null, sent: 0 });
    paintUpload();
  }

  function uploadPanel() {
    const u = ui.up = {};
    const limit = nf(maxBytes() / 1073741824, 0);
    u.input = el('input', { type: 'file', accept: 'video/*,.mkv,.mts,.hevc,.3gp', 'aria-label': 'arquivo do vídeo da casa' });
    u.input.addEventListener('change', () => { chooseFile(u.input.files && u.input.files[0]); u.input.value = ''; });
    // no celular não há o que soltar: o convite é escolher da galeria
    u.drop = el('label', { class: 'c3d-drop' }, u.input, el('span', { class: 'c3d-drop-ic' }, ic('upload')), el('b', {}, coarse.matches ? 'Escolha o vídeo da casa' : 'Solte o vídeo aqui'),
      el('small', {}, `${coarse.matches ? 'toque para abrir a galeria' : 'ou clique para escolher'} · mp4, mov, mkv… até ${limit} GB`));
    ui.drop = u.drop;
    u.file = el('div', { class: 'c3d-file', hidden: true });
    u.name = el('input', { class: 'input', maxlength: 80, placeholder: 'ex.: Nossa casa', value: up.name });
    u.name.addEventListener('input', () => { up.name = u.name.value; });
    u.notes = el('textarea', { class: 'input', rows: 1, maxlength: 1500, placeholder: 'ex.: casa térrea; a suíte fica nos fundos' });
    u.notes.value = up.notes;
    u.notes.addEventListener('input', () => { up.notes = u.notes.value; });
    u.msg = el('div', {});
    u.go = btn([ic('upload'), 'Enviar e analisar'], startUpload, 'primary');
    u.form = el('div', { class: 'c3d-upform' }, u.drop, u.file,
      el('div', { class: 'c3d-upfields' }, el('label', { class: 'field' }, el('span', { class: 'lab' }, 'Nome da casa'), u.name),
        el('label', { class: 'field' }, el('span', { class: 'lab' }, 'Observações para o Bip'), u.notes)),
      u.msg, el('div', { class: 'row' }, u.go, el('span', { class: 'small muted' }, 'nome e observações são opcionais')));
    u.pct = el('div', { class: 'c3d-up-pct' }, '0%');
    u.line = el('div', { class: 'c3d-up-line' });
    u.fill = el('i');
    u.bar = el('div', { class: 'c3d-bar', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-label': 'envio do vídeo' }, u.fill);
    u.bytes = el('span', {});
    u.speed = el('span', {});
    u.eta = el('span', {});
    u.err = el('div', {});
    u.retry = btn('Continuar de onde parou', resumeUpload, 'primary');
    u.cancel = btn('Cancelar', () => cancelUpload(), 'ghost');
    u.live = el('div', { class: 'c3d-uplive', hidden: true }, el('div', { class: 'c3d-up-head' }, u.pct, u.line), u.bar,
      el('div', { class: 'c3d-up-nums' }, u.bytes, u.speed, u.eta), u.err, el('div', { class: 'row' }, u.retry, u.cancel));
    return el('div', { class: 'c3d-up' }, u.form, u.live);
  }

  function paintUpload() {
    const u = ui.up;
    if (!u) return;
    const ready = uploadAllowed(), sending = up.active || up.state === 'error';
    u.form.hidden = sending;
    u.live.hidden = !sending;
    if (ui.alt) ui.alt.hidden = sending;                  // com o vídeo subindo, nada de sair para outra casa pelo meio
    if (!sending) {
      u.drop.hidden = !!up.file;
      u.drop.classList.toggle('off', !ready);
      u.input.disabled = !ready;
      u.file.hidden = !up.file;
      if (up.file) {
        u.file.replaceChildren(el('span', { class: 'c3d-drop-ic' }, ic('video')), el('div', { class: 'c3d-file-t' }, el('b', {}, up.file.name), el('small', {}, fmtBytes(up.file.size))),
          btn('Trocar', () => { up.file = null; paintUpload(); }, 'sm ghost'));
      }
      u.msg.replaceChildren(...(up.error ? [notice('crit', sentence(up.error))] : []));
      u.go.disabled = !up.file || !ready;
      return;
    }
    const pct = up.size ? Math.min(100, (up.sent / up.size) * 100) : 0;
    u.pct.textContent = `${Math.floor(pct)}%`;
    u.fill.style.width = `${pct.toFixed(1)}%`;
    u.bar.setAttribute('aria-valuenow', String(Math.floor(pct)));
    u.bar.classList.toggle('busy', up.state === 'finishing');
    u.bytes.textContent = `${fmtBytes(up.sent)} de ${fmtBytes(up.size)}`;
    const sp = up.state === 'sending' ? speed() : 0;
    u.speed.textContent = sp > 0 ? `${fmtBytes(sp)}/s` : '';
    u.eta.textContent = sp > 2048 && up.sent < up.size ? `faltam ${fmtDur((up.size - up.sent) / sp)}` : '';
    const wait = Math.max(0, Math.ceil((up.retryUntil - Date.now()) / 1000));
    u.line.textContent = up.state === 'finishing' ? 'guardando o vídeo e chamando o Bip…'
      : up.state === 'retry' ? `a rede piscou — tentando de novo em ${wait} s (tentativa ${up.attempt} de ${RETRY_WAIT.length})`
        : up.state === 'error' ? 'o envio parou' : `enviando ${up.file ? up.file.name : 'o vídeo'}`;
    u.err.replaceChildren(...(up.state === 'error' ? [notice('crit', sentence(up.error || 'não consegui enviar o vídeo'))] : []));
    u.retry.hidden = !(up.state === 'error' && up.id);
    u.cancel.textContent = up.state === 'error' ? 'Desistir' : 'Cancelar';
    u.cancel.disabled = up.state === 'finishing';
  }

  // velocidade pela média dos últimos segundos (o tique do relógio também amostra: rede parada mostra a velocidade caindo)
  function sample() {
    const now = performance.now();
    up.samples.push([now, up.sent]);
    while (up.samples.length > 2 && now - up.samples[0][0] > 8000) up.samples.shift();
  }
  function speed() {
    const s = up.samples;
    if (s.length < 2) return 0;
    const dt = (s[s.length - 1][0] - s[0][0]) / 1000;
    return dt > 0.8 ? Math.max(0, (s[s.length - 1][1] - s[0][1]) / dt) : 0;
  }
  const sleep = (ms) => new Promise((resolve) => {
    const h = later(() => { up.wake = null; resolve(); }, ms);
    up.wake = () => { drop(h); up.wake = null; resolve(); };     // cancelar acorda a espera na hora
  });
  function guardUnload(onNow) {
    if (onNow && !up.guard) up.guard = on(window, 'beforeunload', (e) => { e.preventDefault(); e.returnValue = ''; });
    else if (!onNow && up.guard) { up.guard(); up.guard = null; }
  }

  // um pedaço do arquivo, com XMLHttpRequest para ter o progresso dentro do pedaço
  function putChunk(offset, blob) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      up.xhr = xhr;
      xhr.open('PUT', `${API}/uploads/${up.id}?offset=${offset}`);
      xhr.setRequestHeader('Content-Type', 'application/octet-stream');
      xhr.timeout = 300000;
      xhr.upload.onprogress = (e) => { up.sent = offset + e.loaded; sample(); paintSoon(paintUpload); };
      xhr.onload = () => {
        up.xhr = null;
        let data = null;
        try { data = JSON.parse(xhr.responseText); } catch { data = null; }
        if (xhr.status >= 200 && xhr.status < 300 && data && Number.isFinite(data.received)) { resolve(data); return; }
        const fatal = xhr.status >= 400 && xhr.status < 500 && xhr.status !== 408 && xhr.status !== 429;      // o servidor recusou: repetir não adianta
        reject(Object.assign(new Error((data && data.detail) || `o Bip respondeu ${xhr.status}`), { status: xhr.status, fatal, gone: xhr.status === 404 }));
      };
      xhr.onerror = () => { up.xhr = null; reject(Object.assign(new Error('a rede caiu no meio do envio'), { network: true })); };
      xhr.ontimeout = () => { up.xhr = null; reject(Object.assign(new Error('o envio ficou parado'), { network: true })); };
      xhr.onabort = () => { up.xhr = null; reject(Object.assign(new Error('envio cancelado'), { aborted: true })); };
      xhr.send(blob);
    });
  }
  async function remoteOffset(fallback) {
    try {
      const s = await api(`${API}/uploads/${up.id}`);
      return Number.isFinite(s.received) ? s.received : fallback;
    } catch (err) {
      if (err.status === 404) throw Object.assign(new Error('o envio se perdeu (o Bip foi reiniciado?) — escolha o vídeo de novo'), { fatal: true, gone: true });
      return fallback;                                    // ainda sem rede: a próxima tentativa do pedaço descobre
    }
  }
  // os pedaços, um por vez; devolve false se o envio foi cancelado no caminho
  async function pump(run) {
    const file = up.file;
    let offset = up.sent, stalls = 0;
    up.attempt = 0;
    while (offset < file.size) {
      if (!up.active || run !== up.run) return false;
      up.state = 'sending';
      let res;
      try { res = await putChunk(offset, file.slice(offset, Math.min(file.size, offset + up.chunk))); } catch (err) {
        if (err.aborted || !up.active || run !== up.run) return false;
        if (err.fatal) throw err;
        if (up.attempt >= RETRY_WAIT.length) throw new Error('A rede caiu várias vezes seguidas. O que já chegou está guardado: dá para continuar de onde parou.');
        const wait = RETRY_WAIT[up.attempt] * 1000;
        Object.assign(up, { attempt: up.attempt + 1, state: 'retry', retryUntil: Date.now() + wait, samples: [] });
        paintUpload();
        await sleep(wait);
        if (!up.active || run !== up.run) return false;
        offset = await remoteOffset(offset);              // o servidor diz até onde o arquivo chegou
        up.sent = offset;
        continue;
      }
      if (res.received > offset) { stalls = 0; up.attempt = 0; } else if (++stalls > 3) throw new Error('o envio não está avançando — tente de novo');
      offset = res.received;                              // com `resync`, é daqui que o servidor quer continuar
      up.sent = offset;
      paintUpload();
    }
    return true;
  }
  async function finishUpload(run) {
    if (!(await pump(run)) || !up.active || run !== up.run) return;
    Object.assign(up, { state: 'finishing', sent: up.size });
    paintUpload();
    // fechar o envio também aguenta a rede piscando: as mesmas esperas dos pedaços
    let meta = null;
    for (let attempt = 0; ; attempt += 1) {
      try {
        meta = await api(`${API}/uploads/${up.id}/finish`, { method: 'POST', body: { name: up.name.trim(), notes: up.notes.trim(), analyze: true } });
        break;
      } catch (err) {
        if (!up.active || run !== up.run) return;
        if (err.status === 404 && attempt > 0) break;     // o pedido anterior chegou e a resposta se perdeu: a casa já existe
        if (err.status || attempt >= RETRY_WAIT.length) throw err;
        const wait = RETRY_WAIT[attempt] * 1000;
        Object.assign(up, { state: 'retry', attempt: attempt + 1, retryUntil: Date.now() + wait });
        paintUpload();
        await sleep(wait);
        if (!up.active || run !== up.run) return;
        up.state = 'finishing';
        paintUpload();
      }
    }
    if (run !== up.run) return;
    guardUnload(false);
    Object.assign(up, { active: false, state: 'idle', id: null, file: null, name: '', notes: '', sent: 0, error: '', samples: [] });
    if (!alive()) return;
    if (!meta) { toast('Vídeo recebido: o Bip começou a análise.', 'ok'); await goDefault(); return; }
    mergeMeta(meta);
    if (meta.status === 'erro') toast('Vídeo recebido, mas a análise não começou.', 'err'); else toast('Vídeo recebido: o Bip começou a análise.', 'ok');
    await openMap(meta.id);
  }
  function uploadFailed(err, run) {
    if (run !== up.run) return;
    guardUnload(false);
    // sem resposta do servidor (a rede caiu): a mensagem do navegador ("Failed to fetch") não diz nada ao dono
    const offline = !!err && !err.status && (err.network || err instanceof TypeError);
    const message = offline ? 'A rede caiu no meio do envio. O que já chegou está guardado: dá para continuar de onde parou.' : (err && err.message) || 'não consegui enviar o vídeo';
    // sem nada a retomar (o envio nem começou, ou se perdeu no servidor) volta para o formulário; senão oferece continuar
    if (!up.id || (err && err.gone)) Object.assign(up, { active: false, xhr: null, state: 'idle', id: null, sent: 0, error: message });
    else Object.assign(up, { active: false, xhr: null, state: 'error', error: message });
    if (alive()) paintUpload();
  }
  async function startUpload() {
    if (up.active || !up.file) return;
    const why = checkFile(up.file);
    if (why) { Object.assign(up, { file: null, error: why }); paintUpload(); return; }
    if (!uploadAllowed()) return;
    const file = up.file, run = (up.run = (up.run || 0) + 1);
    Object.assign(up, { active: true, state: 'sending', id: null, sent: 0, size: file.size, error: '', samples: [], attempt: 0 });
    guardUnload(true);
    paintUpload();
    try {
      const info = await api(`${API}/uploads`, { method: 'POST', body: { name: file.name, size: file.size } });
      if (!up.active || run !== up.run) { api(`${API}/uploads/${info.id}`, { method: 'DELETE' }).catch(() => {}); return; }   // cancelado enquanto o envio nascia
      Object.assign(up, { id: info.id, chunk: info.chunk || (st.status && st.status.chunk) || 8388608, sent: info.received || 0 });
      await finishUpload(run);
    } catch (err) { uploadFailed(err, run); }
  }
  async function resumeUpload() {
    if (up.active || !up.file || !up.id) return;
    const run = (up.run = (up.run || 0) + 1);
    Object.assign(up, { active: true, state: 'sending', error: '', samples: [], attempt: 0 });
    guardUnload(true);
    paintUpload();
    try { up.sent = await remoteOffset(up.sent); await finishUpload(run); } catch (err) { uploadFailed(err, run); }
  }
  function cancelUpload(silent = false) {
    const id = up.id, xhr = up.xhr;
    up.run = (up.run || 0) + 1;
    Object.assign(up, { active: false, state: 'idle', id: null, xhr: null, sent: 0, error: '', samples: [] });
    if (xhr) { try { xhr.abort(); } catch { /* já tinha terminado */ } }
    if (up.wake) up.wake();
    guardUnload(false);
    if (id) api(`${API}/uploads/${id}`, { method: 'DELETE' }).catch(() => {});       // solta o que já tinha chegado ao disco
    if (!silent) paintUpload();
  }

  function tipsBlock() {
    return el('div', { class: 'c3d-tipsbox' }, el('h4', { class: 'c3d-h4' }, 'Como filmar'),
      el('ul', { class: 'c3d-tips' }, ...TIPS.map(([icon, title, text]) => el('li', { class: 'c3d-tip' }, el('span', { class: 'c3d-tip-ic' }, ic(icon)), el('div', {}, el('b', {}, title), el('span', {}, text))))));
  }
  // para onde vão os quadros e a narração, dito antes do envio: um servidor da rede de casa que fala a língua da OpenAI
  // não é "a OpenAI" — e sem o campo `local` a tela fica com a nuvem (o aviso mais cauteloso)
  function privacyLine() {
    const vis = (st.status && st.status.vision) || {}, voice = narration();
    const model = modelName(vis.model) || 'o modelo de visão';
    if (visionLocal()) {
      const kept = voice === 'local' ? 'os quadros do vídeo e a narração não saem de casa' : voice === 'nuvem'
        ? 'os quadros do vídeo não saem de casa (só o áudio da narração sai, para virar texto)' : 'os quadros do vídeo não saem de casa';
      // o status só diz que o endereço é da rede local (pode ser esta máquina ou outra da casa)
      return el('div', { class: 'c3d-privacy local', title: vis.model || '' }, ic('home'),
        el('span', {}, 'A análise roda ', el('b', {}, 'neste computador ou na sua rede'), `, com ${model}: ${kept}.`));
    }
    return el('div', { class: 'c3d-privacy', title: vis.model || '' }, ic('cloud'),
      el('span', {}, `Os quadros do vídeo${voice ? ' e a narração' : ''} vão para `, el('b', {}, `${PROVIDER_PT[vis.provider] || 'um serviço fora daqui'} (${model})`), ' para a análise.'));
  }
  function statusLines() {
    ui.status = el('div', { class: 'c3d-status' });
    paintStatus();
    return ui.status;
  }
  function paintStatus() {
    const box = ui.status, s = st.status || {};
    if (!box) return;
    if (!uploadAllowed()) { box.replaceChildren(notice('warn', el('b', {}, 'Ainda não dá para analisar vídeos aqui. '), sentence(whyNotReady()))); return; }
    box.replaceChildren(...[privacyLine(), s.stt ? el('div', { class: 'c3d-facts' }, el('div', { class: 'c3d-fact' }, ic('chat'), el('span', {}, cap(s.stt)))) : null].filter(Boolean));
  }
  // o que depende do status (modelo de visão, perfil de privacidade), repintado quando ele é relido
  function paintReady() {
    paintStatus();
    paintUpload();
    paintRoomHelp();
    const sig = readySig();
    if (sig === st.readySig) return;                      // (o status é relido a cada evento das casas: quase sempre igual)
    st.readySig = sig;
    if (st.view === 'pendente' && st.pend && st.pend.sig !== sig) showPending(st.pend.kind);
    if (st.view === 'palco' && st.tab === 'check') renderSide();       // o "Continuar a análise" de lá
  }
  const readySig = () => { const vis = (st.status && st.status.vision) || {}; return JSON.stringify([visionOk(), uploadAllowed(), whyNotReady(), visionLocal(), vis.provider, vis.model, narration()]); };
  function uploadHero(first) {
    return el('div', { class: 'c3d-hero' },
      el('div', { class: 'c3d-hero-main' },
        el('div', { class: 'c3d-hero-head' },
          el('div', { class: 'c3d-hero-text' }, el('div', { class: 'c3d-kicker' }, first ? 'Casa 3D' : 'Outra casa, outro vídeo'),
            el('h2', { class: 'c3d-title' }, first ? 'A sua casa em 3D, a partir de um vídeo' : 'Enviar outro vídeo'),
            el('p', { class: 'c3d-lede' }, first
              ? 'Ande pela casa filmando e contando o que é cada cômodo. O Bip assiste, ouve a narração e monta a planta em 3D, com os móveis no lugar — para você passear por ela, arrumar o que ele errar e para ele saber onde fica cada coisa.'
              : 'Cada vídeo vira uma casa nova na lista. A que você marcar como principal é a que o Bip usa nas conversas.')),
          first ? heroArt() : null),
        uploadPanel(), statusLines(),
        first ? (ui.alt = el('div', { class: 'c3d-alt' }, el('span', { class: 'muted' }, 'Sem vídeo agora?'), btn([ic('cube'), 'Ver a casa de exemplo'], createDemo, 'sm'), btn([ic('plus'), 'Começar do zero'], createBlank, 'sm ghost'))) : null),
      el('div', { class: 'c3d-hero-side' }, tipsBlock()));
  }
  function showWelcome() {
    Object.assign(st, { id: null, meta: null, plan: null, back: null });
    setHash(null);
    setView('abertura', () => uploadHero(true));
    paintUpload();
  }
  function showUpload() {
    st.back = st.id;
    setView('envio', () => [el('div', { class: 'c3d-bar-top' }, btn([ic('left'), st.meta ? `Voltar para ${st.meta.name}` : 'Voltar'], leaveUpload, 'ghost sm')), uploadHero(false)]);
    paintUpload();
  }
  function leaveUpload() {
    const back = () => { const id = st.back; st.back = null; if (id && st.maps.some((m) => m.id === id)) openMap(id); else goDefault(); };
    if (!up.active) { if (up.state === 'error') cancelUpload(true); back(); return; }
    ask('Cancelar o envio?', 'O vídeo ainda está subindo. Se você voltar agora, o que já foi enviado é descartado.', () => { cancelUpload(true); back(); }, 'Cancelar o envio');
  }

  // ---------------------------------------------------------------------------------------------- a casa aberta: nome, troca e opções
  function mapLine(m) {
    const job = st.job && st.job.map_id === m.id && st.job.status === 'rodando' ? st.job : null;
    if (job && job.kind === 'analise') return `analisando… ${Math.round((job.progress || 0) * 100)}%`;
    if (!m.has_plan) return m.status === 'erro' ? 'a análise parou' : m.status === 'analisando' ? 'análise pela metade' : 'falta analisar o vídeo';
    const s = m.stats || {};
    return `${plural(s.rooms || 0, 'ambiente', 'ambientes')} · ${plural(s.items || 0, 'móvel', 'móveis')} · ${fmtArea(s.area || 0)}`;
  }

  function houseControls() {
    const name = el('b', {});
    const main = el('span', { class: 'c3d-badge', title: 'a casa que o Bip usa nas conversas' }, 'principal');
    const demo = el('span', { class: 'c3d-badge mute' }, 'exemplo');
    const pick = el('button', { class: 'c3d-house', type: 'button', title: 'trocar de casa ou criar outra', 'aria-haspopup': 'menu', 'aria-expanded': 'false', onclick: () => houseMenu(pick) },
      ic('home'), name, main, demo, ic('down', 'c3d-caret'));
    const more = el('button', { class: 'c3d-tb', type: 'button', title: 'opções desta casa', 'aria-label': 'opções desta casa', 'aria-haspopup': 'menu', 'aria-expanded': 'false', onclick: () => moreMenu(more) }, ic('dots'));
    const node = el('div', { class: 'c3d-pill c3d-popwrap' }, pick, more);
    const paint = () => {
      const m = st.meta;
      name.textContent = m ? m.name : 'Casa 3D';
      main.hidden = !(m && m.principal);
      demo.hidden = !(m && m.demo);
      more.hidden = !m;
    };
    return { node, paint };
  }
  function houseBar() {
    ui.hc = houseControls();
    ui.hc.paint();
    return el('div', { class: 'c3d-bar-top' }, ui.hc.node);
  }

  function houseMenu(anchor) {
    const list = st.maps.map((m) => el('button', { class: `c3d-mi${m.id === st.id ? ' on' : ''}`, type: 'button', role: 'menuitem', onclick: () => { closePop(); if (m.id !== st.id) openMap(m.id); } },
      ic(m.id === st.id ? 'check' : 'home'),
      el('span', { class: 'c3d-mi-t' }, el('span', {}, m.name, m.principal ? el('span', { class: 'c3d-badge' }, 'principal') : null), el('small', {}, mapLine(m)))));
    openPop(anchor, [el('div', { class: 'c3d-pop-h' }, st.maps.length > 1 ? 'Suas casas' : 'Sua casa'), ...list, sep(),
      mi('upload', 'Enviar um vídeo', showUpload, { hint: 'montar outra casa' }),
      st.maps.some((m) => m.demo) ? null : mi('cube', 'Ver a casa de exemplo', createDemo),
      mi('plus', 'Começar do zero', createBlank, { hint: 'uma casa vazia, para desenhar à mão' })]);
  }

  function moreMenu(anchor) {
    const m = st.meta;
    if (!m) return;
    const stored = !!(m.video && m.video.stored), source = stored || m.frames > 0, busy = jobRunning();
    const redoHint = !source ? 'esta casa não veio de um vídeo' : !visionOk() ? whyNotReady() : busy ? 'o Bip está no meio de outra análise' : 'pergunta tudo de novo ao modelo e refaz a planta';
    // a última análise desta casa parou (cancelada ou com erro) mas a planta de antes ficou: dá para retomar daqui
    const stopped = (st.job && st.job.map_id === m.id && st.job.kind === 'analise' && (st.job.status === 'cancelado' || st.job.status === 'erro')) || m.status === 'erro';
    openPop(anchor, [
      mi('upload', 'Enviar outro vídeo', showUpload),
      stopped && source ? mi('play', 'Continuar a análise', () => startAnalysis('faltantes'), { disabled: !visionOk() || busy, hint: busy ? 'o Bip está no meio de outra análise' : 'retoma de onde parou; o que já foi feito está guardado' }) : null,
      mi('refresh', 'Analisar de novo', reanalyzeHouse, { disabled: !source || !visionOk() || busy, hint: redoHint }),
      // só monta de novo o que o modelo já descreveu: não pergunta nada a ele (nem precisa dele disponível)
      m.analysis ? mi('floorplan', 'Remontar a planta (sem custo)', remountHouse, { disabled: busy, hint: busy ? 'o Bip está no meio de outra análise' : 'refaz a planta com o que o modelo já descreveu' }) : null,
      mi('edit', 'Renomear', renameHouse),
      m.principal ? mi('star', 'Esta é a casa principal', () => {}, { disabled: true, hint: 'a que o Bip usa nas conversas' })
        : mi('star', 'Tornar a casa principal', makePrincipal, { disabled: !m.has_plan, hint: 'a que o Bip usa nas conversas' }),
      st.plan ? mi('download', 'Baixar a planta (JSON)', downloadPlan) : null,
      st.plan && st.history > 0 ? mi('undo', 'Voltar à versão anterior', restoreVersion, { hint: 'desfaz a última gravação da planta' }) : null,
      stored ? mi('video', `Apagar o vídeo (${fmtBytes(m.video.size || 0)})`, deleteVideo, { hint: 'libera espaço; a planta e os quadros ficam' }) : null,
      sep(),
      mi('trash', 'Apagar a casa', deleteHouse, { danger: true }),
    ]);
  }

  function renameHouse() {
    const m = st.meta;
    const input = el('input', { class: 'input', value: m.name, maxlength: 80 });
    const go = async () => {
      const name = input.value.trim();
      if (!name) { input.focus(); return; }
      modal.close();
      if (name === m.name) return;
      try {
        const meta = await api(`${API}/maps/${m.id}`, { method: 'PUT', body: { name } });
        if (!alive()) return;
        mergeMeta(meta);
        if (st.id === meta.id && st.view === 'palco' && st.serverJson) {
          // o nome também mora na planta gravada: acerta as cópias daqui para a próxima comparação não ver "mudança"
          try { st.serverJson = JSON.stringify({ ...JSON.parse(st.serverJson), name: meta.name }); } catch { /* fica como estava */ }
          if (save.state === 'ok') save.json = JSON.stringify(planToSave());
        }
        paintHouse();
        toast('nome trocado', 'ok');
      } catch (err) { toast(errText(err), 'err'); }
    };
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
    openModal([el('h3', {}, 'Renomear a casa'), el('label', { class: 'field' }, el('span', { class: 'lab' }, 'Nome'), input),
      el('div', { class: 'row', style: { justifyContent: 'flex-end' } }, btn('Cancelar', modal.close, 'ghost'), btn('Salvar', go, 'primary'))]);
    later(() => { input.focus(); input.select(); }, 60);
  }
  async function makePrincipal() {
    try {
      const meta = await api(`${API}/maps/${st.id}`, { method: 'PUT', body: { principal: true } });
      if (!alive()) return;
      mergeMeta(meta);
      paintHouse();
      say(`“${meta.name}” agora é a casa que o Bip usa nas conversas`, 'ok');
    } catch (err) { say(errText(err), 'err'); }
  }
  function downloadPlan() {
    const plan = planToSave();
    if (plan) download(new Blob([JSON.stringify(plan, null, 2)], { type: 'application/json' }), `${slugify(st.meta.name) || 'casa'}.json`);
  }
  function restoreVersion() {
    const mid = st.id;
    ask('Voltar à versão anterior?', 'A planta volta a ser como era antes da última gravação (um ajuste do Bip ou uma edição sua). O Bip guarda as últimas 20 versões.', async () => {
      if (!stillOn(mid)) return;
      await flushSave();
      const out = await api(`${API}/maps/${mid}/undo`, { method: 'POST' });
      if (!alive() || !out || !out.plan || st.view !== 'palco' || st.id !== mid) return;     // a planta de uma casa não entra na maquete de outra
      st.history = Math.max(0, st.history - 1);
      await applyPlan(out.plan, true);
      toast('a planta voltou à versão anterior', 'ok');
    }, 'Voltar');
  }
  function deleteVideo() {
    const m = st.meta;
    ask('Apagar o vídeo?', `Libera ${fmtBytes((m.video && m.video.size) || 0)} neste computador. A planta e os quadros que o Bip separou ficam — só não dá mais para refazer a análise desde o começo.`, async () => {
      const meta = await api(`${API}/maps/${m.id}/video`, { method: 'DELETE' });
      if (!alive()) return;
      mergeMeta(meta);
      paintHouse();
      toast('vídeo apagado', 'ok');
    }, 'Apagar o vídeo');
  }
  function deleteHouse() {
    const m = st.meta;
    ask('Apagar a casa?', `“${m.name}” some de vez: a planta, o vídeo e os quadros. Não dá para desfazer.`, async () => {
      await flushSave();                                   // nada fica na fila para gravar numa casa que deixou de existir
      st.deleting = true;
      try { await api(`${API}/maps/${m.id}`, { method: 'DELETE' }); } finally { st.deleting = false; }
      if (save.mapId === m.id) forgetSave();
      if (!alive()) return;
      st.maps = st.maps.filter((x) => x.id !== m.id);
      toast('casa apagada', 'ok');
      if (st.id === m.id) { Object.assign(st, { id: null, meta: null, plan: null }); await goDefault(); }
    }, 'Apagar');
  }
  function reanalyzeHouse() {
    const mid = st.id, cost = visionLocal() ? 'leva o tempo de uma análise inteira' : 'gasta os créditos dele outra vez';     // um servidor de casa não cobra
    ask('Analisar o vídeo de novo?', `O Bip pergunta tudo de novo ao modelo (${cost}) e refaz a planta com os quadros que já estão guardados. As edições feitas à mão se perdem — mas a planta de agora fica no histórico, e dá para voltar a ela.`, async () => {
      if (!stillOn(mid)) return;
      await flushSave();
      await startAnalysis('modelo', mid);
    }, 'Analisar de novo');
  }
  // a montagem de novo, com os croquis que o modelo já escreveu (layout.py melhorou, ou a planta ficou torta): nada vai ao modelo
  function remountHouse() {
    const mid = st.id;
    ask('Remontar a planta?', 'Refaz a montagem a partir do que o modelo já descreveu, sem perguntar a ele de novo (não gasta nada) — as edições feitas à mão saem, mas ficam no histórico: “Voltar à versão anterior”, neste mesmo menu, traz a planta de agora de volta.', async () => {
      if (!stillOn(mid)) return;
      await flushSave();
      await startAnalysis('montagem', mid);
    }, 'Remontar');
  }

  // ---------------------------------------------------------------------------------------------- andamento da análise
  function showProgress() {
    st.progressAt = performance.now();
    setView('andamento', () => [houseBar(), buildProgress()]);
    paintProgress();
  }

  function buildProgress() {
    const g = ui.pg = { sig: '', logSig: '', thumbs: false };
    g.steps = el('ol', { class: 'c3d-steps' });
    g.pct = el('div', { class: 'c3d-run-pct' }, '0%');
    g.msg = el('div', { class: 'c3d-run-msg' }, 'Começando…');
    g.facts = el('div', { class: 'c3d-run-facts' });
    g.fill = el('i');
    g.bar = el('div', { class: 'c3d-bar', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-label': 'andamento da análise' }, g.fill);
    g.log = el('div', { class: 'c3d-log' });
    g.usage = el('div', { class: 'c3d-run-usage' });
    g.seen = el('div', { class: 'c3d-seen live', hidden: true });
    g.cancel = btn('Cancelar análise', cancelJob, 'sm');
    return el('div', { class: 'card c3d-run' },
      el('div', { class: 'c3d-run-head' }, el('div', { class: 'c3d-hero-text' }, el('div', { class: 'c3d-kicker' }, 'O Bip está montando a casa'), el('h2', { class: 'c3d-title sm' }, st.meta ? st.meta.name : 'Casa')), g.cancel),
      el('div', { class: 'c3d-run-grid' },
        el('div', { class: 'c3d-run-col' }, g.steps),
        el('div', { class: 'c3d-run-col' }, el('div', { class: 'c3d-run-now' }, g.pct, el('div', { class: 'c3d-run-nowt' }, g.msg, g.facts)), g.bar, g.log, g.usage)),
      g.seen);
  }

  function paintProgress() {
    const g = ui.pg, job = st.job;
    if (!g || !job || job.map_id !== st.id || job.kind !== 'analise') return;
    // remontar só passa pela montagem: as outras etapas (vídeo, quadros, modelo) ficariam "esperando" o tempo todo
    const stages = (job.stages || []).filter((s) => job.redo !== 'montagem' || s.key === 'montagem');
    const sig = `${stages.map((s) => `${s.key}:${s.state}`).join('|')}|${job.rooms_done}/${job.rooms_total}`;
    if (sig !== g.sig) {                                   // as etapas só são refeitas quando alguma muda de estado
      g.sig = sig;
      g.steps.replaceChildren(...stages.map((s, k) => el('li', { class: `c3d-step ${s.state}` },
        el('span', { class: 'c3d-step-dot' }, s.state === 'feito' ? ic('check') : String(k + 1)),
        el('div', { class: 'c3d-step-t' }, el('b', {}, s.label),
          s.key === 'comodos' && job.rooms_total > 0 && s.state !== 'espera'
            ? el('div', { class: 'c3d-step-rooms' }, el('div', { class: 'c3d-bar thin' }, el('i', { style: { width: `${Math.round((100 * job.rooms_done) / job.rooms_total)}%` } })), el('small', {}, `cômodos ${job.rooms_done} de ${job.rooms_total}`))
            : null))));
    }
    const pct = Math.round(clamp01(job.progress || 0) * 100);
    g.pct.textContent = `${pct}%`;
    g.fill.style.width = `${pct}%`;
    g.bar.setAttribute('aria-valuenow', String(pct));
    g.msg.textContent = cap(job.message || '');
    paintClock();
    const log = job.log || [], logSig = `${log.length}:${log.length ? log[log.length - 1].ts : 0}`;
    if (logSig !== g.logSig) {
      g.logSig = logSig;
      g.log.replaceChildren(...log.slice(-8).map((l) => el('div', {}, el('time', {}, new Date(l.ts * 1000).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit', second: '2-digit' })), l.text)));
      g.log.scrollTop = g.log.scrollHeight;
    }
    const u = job.usage || {};
    g.usage.textContent = (u.input_tokens || 0) + (u.output_tokens || 0) > 0
      ? `${modelName(u.model) || 'modelo'}: ${fmtK(u.input_tokens || 0)} tokens lidos · ${fmtK(u.output_tokens || 0)} escritos${Number.isFinite(u.cost) ? ` · US$ ${nf(u.cost, 2)}` : ''}` : '';
    // os quadros aparecem assim que o Bip termina de separá-los: é a sensação de que ele "está vendo" a casa
    const framed = (st.meta && st.meta.frames > 0) || stages.some((s) => s.key === 'quadros' && s.state === 'feito');
    if (framed && !g.thumbs && job.redo !== 'montagem') {                // remontando, o Bip não está olhando quadro nenhum
      g.thumbs = true;
      loadThumbs(g.seen, 'O que o Bip está vendo').then((ok) => { if (!ok) later(() => { g.thumbs = false; }, 5000); });
    }
    g.cancel.hidden = job.status !== 'rodando';
  }
  function paintClock() {
    const g = ui.pg, job = st.job;
    if (!g || !job || job.map_id !== st.id) return;
    g.facts.replaceChildren(ic('clock'), el('span', {}, [fmtDur(elapsedNow(job)), job.rooms_total > 0 ? `cômodos ${job.rooms_done} de ${job.rooms_total}` : null].filter(Boolean).join(' · ')));
  }

  // uma tira com ~10 quadros espalhados pelo vídeo
  async function loadThumbs(box, title) {
    const id = st.id;
    let list;
    try { list = (await api(`${API}/maps/${id}/frames`)).frames || []; } catch { return false; }
    if (!alive() || st.id !== id || !box.isConnected || !list.length) return false;
    const n = Math.min(10, list.length);
    const picked = Array.from({ length: n }, (_, k) => list[Math.round((k * (list.length - 1)) / Math.max(1, n - 1))]);
    box.replaceChildren(el('div', { class: 'c3d-seen-h' }, ic('eye'), el('b', {}, title), el('small', {}, plural(list.length, 'quadro separado do vídeo', 'quadros separados do vídeo'))),
      el('div', { class: 'c3d-thumbs' }, ...picked.map((f, k) => { const b = frameThumb(picked, k, st.meta ? st.meta.name : ''); b.style.setProperty('--i', String(k)); return b; })));
    box.hidden = false;
    return true;
  }

  // ---------------------------------------------------------------------------------------------- casa sem planta: o que houve e como retomar
  function showPending(kind) {
    st.pend = { kind, sig: readySig() };                  // refeita se o perfil de privacidade abrir ou fechar a análise
    setView('pendente', () => [houseBar(), buildPending(kind)]);
  }
  function buildPending(kind) {
    const m = st.meta, vid = m.video;
    const source = !!(vid && vid.stored) || m.frames > 0;
    const ready = visionOk() && (m.frames > 0 || !!(st.status && st.status.video && st.status.video.ok));
    const failed = kind === 'erro';
    const error = failed ? ((st.job && st.job.map_id === m.id && st.job.status === 'erro' && st.job.error) || m.error || 'a análise parou sem dizer o motivo') : '';
    const T = !source ? ['cube', 'Esta casa ainda não tem planta', 'Não há vídeo guardado para o Bip analisar. Envie um vídeo novo ou apague esta casa.'] : {
      erro: ['warn', 'A análise não terminou', 'O que já foi feito está guardado: tentar de novo continua de onde parou.'],
      interrompida: ['clock', 'A análise ficou pela metade', 'O Bip foi desligado no meio do trabalho. O que já foi feito está guardado.'],
      cancelada: ['clock', 'Análise cancelada', 'O que já foi feito está guardado: dá para continuar de onde parou.'],
      nova: ['video', 'Vídeo recebido — falta analisar', 'O Bip ainda não assistiu a este vídeo.'],
    }[kind];
    const goLabel = { erro: 'Tentar de novo', interrompida: 'Continuar de onde parou', cancelada: 'Continuar a análise', nova: 'Analisar agora' }[kind];
    const seen = el('div', { class: 'c3d-seen', hidden: true });
    if (m.frames > 0) loadThumbs(seen, 'O que o Bip já viu');
    const facts = vid ? [vid.name, vid.size ? fmtBytes(vid.size) : null, vid.duration ? fmtDur(vid.duration) : null, vid.stored ? null : 'vídeo já apagado'].filter(Boolean).join(' · ') : '';
    const go = source ? btn([ic(failed ? 'refresh' : 'play'), goLabel], () => startAnalysis('faltantes'), 'primary', { disabled: !ready || jobRunning() }) : btn([ic('upload'), 'Enviar um vídeo'], showUpload, 'primary');
    const busy = el('p', { class: 'small', hidden: !(source && jobRunning()) }, 'O Bip está no meio de outra análise. Quando ela terminar, é só pedir esta.');
    ui.pend = source ? { go, busy, ready } : null;
    return el('div', { class: 'card c3d-state' },
      el('div', { class: `c3d-state-ic${failed ? ' crit' : ''}` }, ic(T[0])),
      el('h3', {}, T[1]),
      failed ? notice('crit', sentence(error)) : null,
      el('p', {}, T[2]),
      facts ? el('div', { class: 'c3d-state-facts' }, ic('video'), el('span', {}, facts)) : null,
      source && !ready ? notice('warn', sentence(whyNotReady())) : null,
      source && ready ? privacyLine() : null,               // é aqui que os quadros saem: o aviso vem junto do botão
      el('div', { class: 'row c3d-state-acts' }, go, btn([ic('trash'), 'Apagar'], deleteHouse, 'danger')),
      busy, seen);
  }
  function paintPending() {
    const p = ui.pend;
    if (!p) return;
    p.go.disabled = !p.ready || jobRunning();
    p.busy.hidden = !jobRunning();
  }

  // ---------------------------------------------------------------------------------------------- o palco: maquete + barras por cima
  function seg(options, label, pick) {
    const btns = new Map();
    const node = el('div', { class: 'c3d-pill c3d-seg', role: 'group', 'aria-label': label });
    for (const [value, text, icon, tip] of options) {
      const b = el('button', { class: 'c3d-sb', type: 'button', title: `${text} — ${tip}`, 'aria-label': text, 'aria-pressed': 'false', onclick: () => pick(value) }, ic(icon), el('span', { class: 'c3d-t' }, text));
      btns.set(value, b);
      node.append(b);
    }
    const set = (value) => { for (const [val, b] of btns) { b.classList.toggle('on', val === value); b.setAttribute('aria-pressed', val === value ? 'true' : 'false'); } };
    return { node, set };
  }
  const tool = (icon, text, tip, fn, cls = '') => el('button', { class: `c3d-tb${cls ? ` ${cls}` : ''}`, type: 'button', title: tip, 'aria-label': text, onclick: fn }, ic(icon), el('span', { class: 'c3d-t' }, text));

  function buildStage() {
    ui.view = el('div', { class: 'c3d-view' });
    ui.veil = el('div', { class: 'c3d-veil' });
    // em cima, à esquerda: a casa e o resumo dela
    ui.hc = houseControls();
    ui.stats = el('span', { class: 'c3d-stats' });
    ui.warnText = el('span', {});
    ui.warn = el('button', { class: 'c3d-warnchip', type: 'button', title: 'ver o que vale conferir na planta', hidden: true, onclick: () => openTab('check') }, ic('warn'), ui.warnText);
    const left = el('div', { class: 'c3d-top-l' }, ui.hc.node, el('div', { class: 'c3d-pill c3d-pill-text' }, ui.stats), ui.warn);
    // em cima, à direita: como ver a maquete…
    ui.segMode = seg(MODES, 'modo de ver', setMode);
    ui.segWalk = seg(WALK_VIEWS, 'vista ao caminhar', setWalkView);      // só aparece no modo Caminhar
    ui.segWalls = seg(WALLS, 'paredes', setWalls);
    ui.segTime = seg(TIMES, 'horário', setTime);
    ui.segMode.node.classList.add('c3d-seg-mode');
    ui.segWalk.node.classList.add('c3d-seg-walk');
    ui.segWalls.node.classList.add('c3d-seg-walls');
    ui.segTime.node.classList.add('c3d-seg-time');
    const view = el('div', { class: 'c3d-top-v' }, ui.segMode.node, ui.segWalk.node, ui.segWalls.node, ui.segTime.node);
    // … e o que fazer com ela
    ui.bLabels = tool('tag', 'Rótulos', 'mostrar ou esconder os nomes dos cômodos', toggleLabels);
    ui.bTour = tool('play', 'Passeio', 'um passeio guiado pela casa, cômodo a cômodo', toggleTour);
    ui.bPhoto = tool('camera', 'Foto', 'baixar uma foto da maquete (casa-3d.png)', takePhoto);
    ui.bFull = tool('expand', 'Tela cheia', 'maquete em tela cheia', toggleFull);
    ui.bFull.hidden = !(document.fullscreenEnabled || document.webkitFullscreenEnabled);
    // no celular, paredes e horário cabem num menu só (o CSS mostra este botão e esconde os dois grupos)
    ui.bView = tool('layers', 'Vista', 'paredes e horário', () => viewMenu(ui.bView), 'c3d-tb-view');
    ui.bView.setAttribute('aria-haspopup', 'menu');
    ui.bView.setAttribute('aria-expanded', 'false');
    ui.bEdit = tool('edit', 'Editar', 'mover, girar, trocar e adicionar móveis e cômodos', () => setEditing(!st.editing), 'c3d-tb-edit');
    ui.bSide = tool('panel', 'Painel', 'mostrar ou esconder o painel dos cômodos', () => setSide(!st.sideOpen), 'c3d-tb-side');
    const tools = el('div', { class: 'c3d-top-t' }, el('div', { class: 'c3d-pill c3d-viewtools c3d-popwrap' }, ui.bView, ui.bLabels, ui.bTour, ui.bPhoto, ui.bFull),
      el('div', { class: 'c3d-pill c3d-edittools' }, ui.bEdit, ui.bSide));
    ui.top = el('div', { class: 'c3d-top' }, left, view, tools);
    // embaixo: desfazer e gravação (na edição), a dica do modo e a legenda do passeio
    ui.undo = tool('undo', 'Desfazer', 'desfazer a última mudança', () => { v('undo'); afterEdit(); });
    ui.redo = tool('redo', 'Refazer', 'refazer o que foi desfeito', () => { v('redo'); afterEdit(); });
    ui.saveState = el('button', { class: 'c3d-save', type: 'button', onclick: () => { if (save.state === 'error') saveNow(); } });
    ui.editBar = el('div', { class: 'c3d-pill c3d-editbar', hidden: true }, ui.undo, ui.redo, ui.saveState);
    ui.hint = el('div', { class: 'c3d-hint' });
    ui.peek = el('button', { class: 'c3d-peek', type: 'button', hidden: true, onclick: () => setSide(true) });
    ui.tourStep = el('span', { class: 'c3d-tour-step' });
    ui.tourName = el('div', { class: 'c3d-tour-name' });
    ui.tourNote = el('div', { class: 'c3d-tour-note' });
    ui.tourFill = el('i');
    ui.tour = el('div', { class: 'c3d-tour', hidden: true },
      el('div', { class: 'c3d-tour-text' }, el('div', { class: 'c3d-tour-kicker' }, 'Passeio pela casa', ui.tourStep), ui.tourName, ui.tourNote),
      btn([ic('stop'), 'Parar'], () => toggleTour(false), 'sm'), el('div', { class: 'c3d-tour-bar' }, ui.tourFill));
    ui.bottom = el('div', { class: 'c3d-bottom' }, ui.editBar, el('div', { class: 'c3d-bottom-c' }, ui.peek, ui.hint), ui.tour);
    ui.flash = el('div', { class: 'c3d-flash', role: 'status' });
    ui.hud = el('div', { class: 'c3d-hud' }, ui.top, ui.flash, ui.bottom);
    ui.area = el('div', { class: 'c3d-area' }, ui.view, ui.veil, ui.hud);
    // o painel lateral mora dentro do palco: assim aparece também em tela cheia
    ui.tabs = el('div', { class: 'c3d-tabs', role: 'tablist' });
    ui.sideBody = el('div', { class: 'c3d-side-body' });
    ui.side = el('aside', { class: 'c3d-side', 'aria-label': 'cômodos e detalhes da casa' },
      el('div', { class: 'c3d-side-head' }, ui.tabs, el('button', { class: 'c3d-tb', type: 'button', title: 'recolher o painel', 'aria-label': 'recolher o painel', onclick: () => setSide(false) }, ic('close'))),
      ui.sideBody);
    ui.side.addEventListener('keydown', stopKeys);
    ui.side.addEventListener('keyup', stopKeys);
    ui.stage = el('div', { class: `c3d-stage${st.sideOpen ? ' c3d-side-open' : ''}` }, ui.area, ui.side);
    return ui.stage;
  }

  function showStage() {
    if (st.view === 'palco' && ui.stage) {               // troca de casa: o palco e o viewer continuam
      resetStage();
      paintTop();
      paintHint();
      renderSide();
      if (viewer) loadPlan(false); else mountViewer();
      return;
    }
    setView('palco', buildStage);
    resetStage();
    measure();
    if ('ResizeObserver' in window) {
      ro = new ResizeObserver(() => paintSoon(measure));
      ro.observe(ui.stage);
      ro.observe(ui.area);
    }
    paintTop();
    paintHint();
    renderSide();
    mountViewer();
  }
  function resetStage() {
    flushOnLeave(false);                                  // troca de casa no palco: o que não pôde ser gravado tenta de novo, na casa que sai
    if (st.editing) v('setEditing', false);
    if (st.touring) v('stopTour');
    Object.assign(st, { mode: 'orbita', editing: false, touring: false, tour: null, tab: 'rooms', roomId: null, sel: null, level: null, query: '', hover: null, hoverKey: '', addRoom: null, addFilter: '' });
    drop(save.timer);
    Object.assign(save, { state: 'ok', msg: '', timer: 0, json: '' });   // `next`, se houver, já sabe para que casa vai
  }
  function teardownStage() {
    flushOnLeave(false);                                  // antes de soltar o viewer: a planta por gravar sai dele
    if (ro) { ro.disconnect(); ro = null; }
    if (ui.stage && fsEl() === ui.stage) exitFull();
    if (viewer) { try { viewer.dispose(); } catch (err) { console.warn(err); } viewer = null; }
    st.viewTk += 1;
    st.planTk += 1;
    drop(save.timer);
    Object.assign(save, { state: 'ok', msg: '', timer: 0, json: '', mapId: null });
    Object.assign(st, { editing: false, touring: false, tour: null, full: false, sel: null, roomId: null, hover: null, hoverKey: '' });
  }

  // o palco muda de arrumação pela largura dele (não a da janela): o painel vira gaveta, os rótulos dos botões somem
  function measure() {
    const s = ui.stage;
    if (!s || !ui.area) return;
    const layout = s.clientWidth < 780 ? 'sheet' : 'side';
    if (s.dataset.layout !== layout) {
      s.dataset.layout = layout;
      // num notebook estreito a maquete começa com a largura toda (o painel abre no botão ou pelo "ver detalhes")
      st.sideOpen = layout === 'side' ? (KEEP.sideSet ? KEEP.side : s.clientWidth >= 1000) : false;
      s.classList.toggle('c3d-side-open', st.sideOpen);
      paintTop();
      paintHint();
    }
    const w = ui.area.clientWidth;
    s.dataset.w = w >= 1400 ? 'xl' : w >= 1050 ? 'l' : w >= 760 ? 'm' : w >= 520 ? 's' : 'xs';
    v('resize');
    v('setInsets', hudInsets());
  }
  // o que as barras por cima da maquete tapam dela (px; a gaveta aberta do celular também): a planta vista de cima é
  // enquadrada pelo viewer no espaço que sobra
  function hudInsets() {
    const out = { top: 0, right: 0, bottom: 0, left: 0 }, a = ui.area && ui.area.getBoundingClientRect();
    if (!a || !a.height) return out;
    const top = ui.top && ui.top.getBoundingClientRect(), bottom = ui.bottom && ui.bottom.getBoundingClientRect();
    if (top && top.height) out.top = Math.max(0, top.bottom - a.top + 6);
    if (bottom && bottom.height) out.bottom = Math.max(0, a.bottom - bottom.top + 6);
    if (ui.stage.dataset.layout === 'sheet' && st.sideOpen && ui.side) out.bottom = Math.max(out.bottom, a.bottom - ui.side.getBoundingClientRect().top + 6);
    return out;
  }

  function veil(text) {
    if (!ui.veil) return;
    drop(st.veilT);
    ui.veil.replaceChildren(el('div', { class: 'c3d-veil-in' }, el('span', { class: 'c3d-spin big' }), el('span', {}, text)));
    ui.veil.classList.remove('out');
    ui.veil.hidden = false;
    ui.stage.classList.remove('c3d-noview');
  }
  function unveil() {
    if (!ui.veil) return;
    ui.veil.classList.add('out');
    drop(st.veilT);
    st.veilT = later(() => { if (ui.veil && ui.veil.classList.contains('out')) ui.veil.hidden = true; }, 400);
  }

  // ---- o viewer: carregado só agora (import dinâmico), e a tela segue de pé se ele faltar
  async function mountViewer() {
    const tk = ++st.viewTk;
    veil('carregando a maquete…');
    let mod;
    try { mod = await import(st.viewerTries ? `${VIEWER_URL}?r=${st.viewerTries}` : VIEWER_URL); } catch (err) {
      if (alive() && tk === st.viewTk && st.view === 'palco') {
        viewerFailed('O visualizador 3D não carregou', 'Pode ter sido a rede, ou falta o arquivo da maquete nesta instalação. A planta baixa e o painel ao lado continuam funcionando.', err && err.message ? err.message : String(err), { reload: true });
      }
      return;
    }
    if (!alive() || tk !== st.viewTk || st.view !== 'palco' || !ui.view) return;
    try {
      viewer = new mod.HouseViewer(ui.view, {
        catalog: st.catalog, quality: 'auto', walkView: st.walkView,      // já nasce na vista que o dono usou da última vez
        onSelect: (sel) => { if (alive()) handleSelect(sel); },
        onHover: (sel) => { if (alive()) handleHover(sel); },
        onChange: (plan) => { if (alive()) afterEdit(plan); },
        onTour: (info) => { if (alive()) handleTour(info); },
        onMode: (mode) => { if (alive() && mode) { st.mode = mode; if (mode === 'caminhar') pushWalkView(); paintTop(); paintHint(); } },
        onWalkView: () => { if (alive()) followWalkView(); },     // a tecla V (também conferida logo depois dela e no tique)
        onReady: () => { if (alive()) paintSoon(measure); },
      });
    } catch (err) {                                       // sem WebGL o construtor lança: a mensagem vai para o lugar da maquete
      viewer = null;
      const why = String((err && err.message) || err || '').trim();
      viewerFailed('A maquete 3D não abre neste navegador', `${why}${/[.!?…]$/.test(why) || !why ? '' : '.'} A planta baixa e o painel ao lado continuam funcionando.`.trim(), '');
      return;
    }
    await loadPlan(false);
  }

  // no lugar da maquete: o que houve, a planta baixa em PNG (desenhada pelo Bip) e o "tentar de novo"; o detalhe técnico vai miúdo
  function viewerFailed(title, text, detail = '', { reload = false } = {}) {
    if (!ui.veil) return;
    st.viewerTries = (st.viewerTries || 0) + 1;
    if (viewer) { try { viewer.dispose(); } catch { /* já estava no chão */ } viewer = null; }
    drop(st.veilT);
    ui.stage.classList.add('c3d-noview');
    const png = el('img', { class: 'c3d-fallback', alt: 'planta baixa da casa', src: `${API}/maps/${st.id}/planta.png?w=1100` });
    png.addEventListener('error', () => png.remove());
    ui.veil.replaceChildren(el('div', { class: 'c3d-veil-in wide' },
      el('div', { class: 'c3d-state-ic crit' }, ic('cube')), el('h3', {}, title), el('p', {}, text), png,
      el('div', { class: 'row' }, btn([ic('refresh'), 'Tentar de novo'], () => (reload ? retryLoad() : mountViewer()), 'sm primary')),
      detail ? el('div', { class: 'c3d-veil-detail' }, detail) : null));
    ui.veil.classList.remove('out');
    ui.veil.hidden = false;
    Object.assign(st, { editing: false, touring: false, tour: null });
    paintTop();
    paintTour();
    paintHint();
    renderSide();
  }

  // o import do viewer falhou: busca de novo (o ?r= refaz o viewer.js); se ainda falhar, recarrega a página — há navegador que
  // guarda a falha de um módulo que o viewer importa (house.js e os outros) até a página recarregar, e aí o ?r= não basta
  async function retryLoad() {
    try { await import(`${VIEWER_URL}?r=${Date.now()}`); } catch { location.reload(); return; }
    if (alive() && st.view === 'palco') mountViewer();
  }

  function syncFromViewer() {
    if (!viewer) return;
    if (viewer.mode) st.mode = viewer.mode;
    if (viewer.walls) st.walls = viewer.walls;
    if (viewer.time) st.time = viewer.time;
    if (typeof viewer.editing === 'boolean') st.editing = viewer.editing;
    if (typeof viewer.touring === 'boolean') st.touring = viewer.touring;
  }
  // a vista ao caminhar: a escolha do dono (KEEP) segue para o viewer ao montar a casa e ao entrar no modo; caminhando, a
  // tecla V troca a vista lá dentro e a tela vai atrás (pelo aviso do viewer, pela tecla e, por garantia, no tique)
  const hasWalkView = () => !!viewer && typeof viewer.setWalkView === 'function';
  function syncWalkView() {
    if (!hasWalkView() || st.mode !== 'caminhar') return false;
    const now = viewer.walkView;
    if (!WALK_IDS.has(now) || now === st.walkView) return false;
    st.walkView = KEEP.walkView = now;
    return true;
  }
  // a vista trocou lá dentro: o seletor, a dica e as paredes (cada vista tem as suas) acompanham
  function followWalkView() {
    if (!syncWalkView()) return;
    syncFromViewer();
    paintTop();
    paintHint();
  }
  function pushWalkView() {
    if (hasWalkView() && viewer.walkView !== st.walkView) v('setWalkView', st.walkView);
  }

  async function loadPlan(keepCamera) {
    if (!viewer || !st.plan) return;
    const tk = ++st.planTk, id = st.id;
    if (!keepCamera) veil('montando a casa…');
    save.mapId = id;                                      // daqui em diante a maquete tem a planta desta casa
    try { await viewer.setPlan(st.plan, { keepCamera: !!keepCamera }); } catch (err) {
      if (alive() && tk === st.planTk) {
        console.error(err);
        viewerFailed('Não consegui montar esta planta em 3D', 'Os cômodos e os móveis continuam no painel ao lado. Se a planta acabou de mudar, voltar à versão anterior (no menu ⋯) pode resolver.', err && err.message ? err.message : String(err));
      }
      return;
    }
    if (!alive() || tk !== st.planTk || st.id !== id || !viewer) return;
    if (!keepCamera) {                                    // o jeito de ver que o dono deixou da última vez
      if (viewer.walls !== st.walls) v('setWalls', st.walls);
      if (viewer.time !== st.time) v('setTime', st.time);
      v('setLabels', st.labels);
      pushWalkView();
      v('setLevel', st.level);                            // outra casa com o mesmo id de pavimento não herda o filtro da anterior
    }
    const fresh = v('getPlan');
    if (fresh && Array.isArray(fresh.rooms)) st.plan = fresh;      // a planta como o viewer a guarda: é com ela que as mudanças são comparadas
    save.json = JSON.stringify(planToSave());
    syncFromViewer();
    if (keepCamera) {
      if (st.level) v('setLevel', st.level);
      if (st.sel) v('select', st.sel); else if (st.roomId) v('select', { kind: 'room', id: st.roomId });
    }
    setSave('ok');
    unveil();
    paintTop();
    paintHint();
    renderSide();
    paintSoon(measure);
    if (st.wantEdit === id) { st.wantEdit = null; setEditing(true); if (st.editing) openTab('add'); }
  }

  // uma planta nova vinda do servidor (ajuste do Bip, versão anterior): entra no lugar sem mexer na câmera
  async function applyPlan(plan, keepCamera) {
    st.plan = plan;
    st.serverJson = JSON.stringify(plan);
    if (st.sel && !(st.sel.kind === 'item' ? itemById(st.sel.id) : openingById(st.sel.id))) st.sel = null;
    if (st.roomId && !roomById(st.roomId)) st.roomId = null;
    if (st.level && !levels().some((l) => l.id === st.level)) st.level = null;   // o pavimento escolhido sumiu: a lista mostra todos
    if (viewer) await loadPlan(keepCamera); else { paintTop(); renderSide(); }
  }
  const reloadPlan = debounce(() => { if (alive()) doReloadPlan(); }, 250);     // o fim de um ajuste e o evento do mapa chegam juntos: uma recarga só
  async function doReloadPlan() {
    if (st.view !== 'palco' || !st.id) return;
    const id = st.id;
    let data;
    try { data = await api(`${API}/maps/${id}`); } catch { return; }
    if (!alive() || st.id !== id || st.view !== 'palco' || !data || !data.plan) return;
    st.history = data.history || 0;
    mergeMeta(data.meta);
    if (JSON.stringify(data.plan) === st.serverJson) { paintHouse(); return; }      // nada mudou de verdade
    if (save.busy || save.timer || save.state === 'dirty') return;                   // há edição minha a caminho: ela vence
    await applyPlan(data.plan, true);
  }

  // ---- o que o viewer avisa
  function handleSelect(sel) {
    const before = `${st.tab}|${st.roomId}|${st.sel ? `${st.sel.kind}:${st.sel.id}` : ''}`;
    const quiet = st.tab === 'add' && Date.now() - st.addedAt < 600;      // acabou de adicionar pelo catálogo: a aba fica onde está
    if (!sel) {
      st.sel = null;
      if (st.tab === 'detail' && !(st.roomId && roomById(st.roomId))) st.tab = 'rooms';
    } else if (sel.kind === 'room') {
      st.sel = null;
      st.roomId = sel.id;
      if (!quiet) Object.assign(st, { tab: 'detail', addRoom: null });     // o "Adicionar em" passa a seguir o que foi escolhido
    } else if (sel.kind === 'item' || sel.kind === 'opening') {
      const d = (sel.kind === 'item' ? itemById(sel.id) : openingById(sel.id)) || sel.data;
      st.sel = { kind: sel.kind, id: sel.id };
      if (d && d.room) st.roomId = d.room;
      if (!quiet) Object.assign(st, { tab: 'detail', addRoom: null });
    }
    if (before === `${st.tab}|${st.roomId}|${st.sel ? `${st.sel.kind}:${st.sel.id}` : ''}`) return;
    renderSide();
    paintHint();
  }
  function describeSel(sel) {
    const d = sel.data || {};
    if (sel.kind === 'room') { const r = roomById(sel.id) || d; return { name: r.name || 'Cômodo', sub: r.w && r.d ? fmtArea(roomArea(r)) : '' }; }
    if (sel.kind === 'item') { const it = itemById(sel.id) || d; return { name: it.label || kindOf(it.type).label, sub: roomName(it.room) }; }
    const o = openingById(sel.id) || d;
    return { name: OPENING_PT[o.kind] || 'Abertura', sub: roomName(o.room) };
  }
  function handleHover(sel) {
    const key = sel ? `${sel.kind}:${sel.id}` : '';
    if (key === st.hoverKey) return;
    st.hoverKey = key;
    st.hover = sel ? describeSel(sel) : null;
    paintHint();
  }
  function handleTour(info) {
    st.tour = info || null;
    st.touring = !!info;
    paintTour();
    paintTop();
    paintHint();
  }

  // ---- os botões das barras
  function setMode(mode) {
    if (st.touring) toggleTour(false);
    if (mode === 'caminhar') pushWalkView();              // entra já na vista que o dono usou da última vez
    if (viewer && mode !== st.mode) {                     // as barras do modo novo antes: a planta se enquadra no que elas deixam livre
      st.mode = mode;
      paintTop();
      v('setInsets', hudInsets());
    }
    v('setMode', mode);
    st.mode = mode;
    if (mode === 'caminhar') pushWalkView();              // (de novo: um viewer que só aceita a troca caminhando)
    syncFromViewer();
    paintTop();
    paintHint();
  }
  function setWalkView(view) {
    if (!WALK_IDS.has(view)) return;
    v('setWalkView', view);
    syncFromViewer();                                     // cada vista tem as suas paredes (o recorte com o Bip, as altas nos olhos)
    st.walkView = KEEP.walkView = hasWalkView() && WALK_IDS.has(viewer.walkView) ? viewer.walkView : view;
    paintTop();
    paintHint();
  }
  function setWalls(walls) { v('setWalls', walls); st.walls = walls; syncFromViewer(); KEEP.walls = st.walls; paintTop(); }
  function setTime(time) { v('setTime', time); st.time = time; syncFromViewer(); KEEP.time = st.time; paintTop(); }
  function toggleLabels() { st.labels = KEEP.labels = !st.labels; v('setLabels', st.labels); paintTop(); }
  function toggleTour(want) {
    if (!viewer) return;
    const go = typeof want === 'boolean' ? want : !st.touring;
    if (go) {
      if (st.editing) setEditing(false);
      if (ui.stage.dataset.layout === 'sheet') setSide(false);
      v('startTour');
      st.touring = true;
    } else {
      v('stopTour');
      Object.assign(st, { touring: false, tour: null });
    }
    if (typeof viewer.touring === 'boolean') st.touring = viewer.touring;
    paintTour();
    paintTop();
    paintHint();
  }
  async function takePhoto() {
    if (!viewer) return;
    try {
      const blob = await viewer.screenshot();
      if (!(blob instanceof Blob)) throw new Error('a maquete não devolveu a imagem');
      download(blob, 'casa-3d.png');
      say('foto salva: casa-3d.png', 'ok');
    } catch (err) { say(`não consegui tirar a foto: ${err.message}`, 'err'); }
  }
  function toggleFull() {
    const s = ui.stage;
    if (!s) return;
    if (fsEl() === s) { exitFull(); return; }
    const req = s.requestFullscreen || s.webkitRequestFullscreen;
    if (!req) { say('este navegador não deixa pôr a maquete em tela cheia', ''); return; }
    try { const r = req.call(s); if (r && r.catch) r.catch((err) => say(`tela cheia: ${err.message}`, 'err')); } catch (err) { say(`tela cheia: ${err.message}`, 'err'); }
  }
  function onFullChange() {
    if (!ui.stage) return;
    st.full = fsEl() === ui.stage;
    ui.stage.classList.toggle('c3d-full', st.full);
    closePop();
    paintTop();
    paintSoon(measure);
  }
  function setSide(open) {
    if (!ui.stage) return;
    st.sideOpen = !!open;
    if (ui.stage.dataset.layout !== 'sheet') Object.assign(KEEP, { side: st.sideOpen, sideSet: true });
    ui.stage.classList.toggle('c3d-side-open', st.sideOpen);
    paintTop();
    paintHint();
    paintSoon(measure);
  }
  function openTab(tab) {
    st.tab = tab;
    setSide(true);
    renderSide();
  }
  function setEditing(onNow) {
    if (!viewer) return;
    if (onNow && jobRunning() && st.job.map_id === st.id) { say('O Bip está mexendo nesta planta agora. Assim que ele terminar, dá para editar.', ''); return; }
    if (onNow && st.touring) toggleTour(false);
    v('setEditing', !!onNow);
    st.editing = typeof viewer.editing === 'boolean' ? viewer.editing : !!onNow;
    if (!st.editing && save.state !== 'ok') saveNow();     // saiu da edição: o que faltava vai agora
    paintTop();
    paintHint();
    renderSide();
  }

  // ---- pinturas do palco
  function paintHouse() {
    if (ui.hc) ui.hc.paint();
    if (!ui.stats) return;
    const rs = rooms(), area = rs.filter((r) => !r.outdoor).reduce((a, r) => a + roomArea(r), 0);
    ui.stats.textContent = `${plural(rs.length, 'ambiente', 'ambientes')} · ${plural(items().length, 'móvel', 'móveis')} · ${fmtArea(area)}`;
    ui.stats.title = ui.stats.textContent;               // no palco estreito o resumo encolhe com reticências
    const n = warnings().length, bad = metaError();
    ui.warn.hidden = !n && !bad;
    ui.warn.classList.toggle('crit', !!bad);
    ui.warn.dataset.n = bad ? '!' : String(n);           // no celular o selo mostra só o número
    ui.warnText.textContent = bad ? 'a última análise parou' : plural(n, 'ponto para conferir', 'pontos para conferir');
    ui.warn.title = `${ui.warnText.textContent} — ver a lista`;
    ui.warn.setAttribute('aria-label', ui.warn.title);   // no palco estreito o texto some e fica só o número
  }
  function paintTop() {
    if (!ui.stage) return;
    paintHouse();
    ui.segMode.set(st.mode);
    ui.segWalk.set(st.walkView);
    const walkSeg = st.mode === 'caminhar' && hasWalkView();               // sem setWalkView no viewer, o botão não faria nada
    ui.segWalk.node.hidden = !walkSeg;
    ui.stage.classList.toggle('c3d-walkview', walkSeg);                    // o CSS abre espaço para ele na barra
    ui.segWalls.set(st.walls);
    ui.segTime.set(st.time);
    const press = (b, onNow) => { b.classList.toggle('on', !!onNow); b.setAttribute('aria-pressed', onNow ? 'true' : 'false'); };
    press(ui.bLabels, st.labels);
    press(ui.bTour, st.touring);
    press(ui.bEdit, st.editing);
    press(ui.bSide, st.sideOpen);
    press(ui.bFull, st.full);
    ui.bFull.firstChild.innerHTML = ICONS[st.full ? 'shrink' : 'expand'];
    ui.bFull.title = st.full ? 'sair da tela cheia' : 'maquete em tela cheia';
    const busyHere = jobRunning() && st.job.map_id === st.id;
    ui.bEdit.disabled = !viewer || (busyHere && !st.editing);
    ui.bEdit.title = busyHere ? 'o Bip está mexendo nesta planta agora' : 'mover, girar, trocar e adicionar móveis e cômodos';
    for (const b of [ui.bLabels, ui.bTour, ui.bPhoto, ui.bView]) b.disabled = !viewer;
    // andando, os nomes dos cômodos não aparecem (o viewer os esconde): o botão fica parado em vez de não fazer nada
    if (st.mode === 'caminhar') ui.bLabels.disabled = true;
    ui.bLabels.title = st.mode === 'caminhar' ? 'os nomes dos cômodos não aparecem ao caminhar' : 'mostrar ou esconder os nomes dos cômodos';
    ui.stage.classList.toggle('c3d-editing', st.editing);
    ui.editBar.hidden = !st.editing;
    paintHistory();
    paintSave();
  }
  function paintHistory() {
    if (!ui.undo) return;
    ui.undo.disabled = !v('canUndo');
    ui.redo.disabled = !v('canRedo');
  }
  function paintHint() {
    const h = ui.hint;
    if (!h) return;
    const t = detailTarget();
    // painel fechado e algo escolhido na maquete: no lugar da dica, o atalho para os detalhes
    const peek = !st.touring && !st.sideOpen && !!t && !st.hover && st.mode !== 'caminhar';    // andando, os comandos importam mais
    ui.peek.hidden = !peek;
    if (peek) ui.peek.replaceChildren(el('b', {}, t.kind === 'item' ? itemName(t.data) : t.data.label || t.data.name || t.tab), el('span', {}, 'ver detalhes'), ic('right'));
    h.hidden = st.touring || peek;
    if (h.hidden) return;
    h.classList.toggle('hot', !!st.hover);
    if (st.hover) { h.replaceChildren(...[el('b', {}, st.hover.name), st.hover.sub ? ` · ${st.hover.sub}` : null].filter(Boolean)); return; }
    const touch = coarse.matches;
    h.textContent = !viewer ? 'os cômodos e os móveis estão no painel'
      : st.editing ? (touch ? 'arraste os móveis · os campos ficam no painel' : 'arraste os móveis · R gira · Delete remove')
        : st.mode === 'caminhar' ? (!hasWalkView() ? (touch ? 'use o direcional para andar · arraste para olhar' : 'WASD ou setas para andar · arraste para olhar · clique no chão para ir até lá')
          : touch ? 'use o direcional para andar · toque no chão e o Bip vai até lá · arraste para olhar'
            : 'WASD ou setas · clique no chão e o Bip vai até lá · duplo clique corre · V troca a vista')
          : st.mode === 'planta' ? (touch ? 'arraste para mover · pince para aproximar · toque num cômodo ou móvel' : 'arraste para mover · role para aproximar · clique num cômodo ou móvel')
            : (touch ? 'arraste para girar · pince para aproximar · toque num cômodo ou móvel' : 'arraste para girar · role para aproximar · clique num cômodo ou móvel');
  }
  function paintTour() {
    const box = ui.tour;
    if (!box) return;
    ui.stage.classList.toggle('c3d-touring', st.touring);
    box.hidden = !st.touring;
    if (!st.touring) { ui.tourKey = ''; return; }
    const t = st.tour || {};
    const room = t.room ? (roomById(t.room.id) || t.room) : null;
    const total = Number.isFinite(t.total) ? t.total : 0;
    const at = total && Number.isFinite(t.index) ? Math.min(total, Math.max(1, t.index + 1)) : 0;
    const key = `${room ? room.id : ''}|${at}`;
    if (key === ui.tourKey) return;
    ui.tourKey = key;
    ui.tourName.textContent = room ? room.name : 'Começando o passeio…';
    const n = room ? itemsIn(room.id).length : 0;
    ui.tourNote.textContent = !room ? '' : room.notes ? `“${room.notes}”` : `${fmtArea(roomArea(room))}${n ? ` · ${plural(n, 'móvel', 'móveis')}` : ''}`;
    ui.tourNote.classList.toggle('plain', !(room && room.notes));
    ui.tourStep.textContent = at ? ` · ${at} de ${total}` : '';
    ui.tourFill.style.width = at ? `${(at / total) * 100}%` : '0%';
    box.classList.remove('swap');
    void box.offsetWidth;                                  // reinicia a animação de entrada a cada cômodo
    box.classList.add('swap');
  }

  // ---------------------------------------------------------------------------------------------- edição: o que mudou e a gravação automática
  // toda mudança passa por aqui, venha do viewer (arrasto, R, Delete) ou dos campos do painel
  function afterEdit(plan) {
    if (save.mapId !== st.id) return;                     // a maquete ainda tem a casa que está saindo: nada dela entra na outra
    const p = plan && Array.isArray(plan.rooms) ? plan : v('getPlan');
    if (p && Array.isArray(p.rooms)) st.plan = p;
    if (st.sel && !(st.sel.kind === 'item' ? itemById(st.sel.id) : openingById(st.sel.id))) st.sel = null;      // o que estava aberto pode ter sumido
    if (st.roomId && !roomById(st.roomId)) st.roomId = null;
    paintSoon(paintEdit);
    markDirty();
  }
  const edit = (method, ...args) => { const out = v(method, ...args); afterEdit(); return out; };
  function paintEdit() {
    paintHouse();
    paintHistory();
    if (!ui.side) return;
    const t = detailTarget();
    if (st.tab === 'detail') {
      // o formulário aberto só recebe os valores novos (quem está digitando não perde o foco); o resto é redesenhado
      const same = st.editing && ui.form && ui.paneSig === `detail|${t ? `${t.kind}:${t.id}` : ''}|true`;
      if (!same || !ui.form.sync()) renderSide();
    } else {
      paintTabs();
      if (st.tab === 'rooms') paintRoomList();
    }
  }

  function setSave(state, msg = '') {
    save.state = state;
    save.msg = msg;
    paintSave();
  }
  function paintSave() {
    const b = ui.saveState;
    if (!b) return;
    const [cls, text] = { ok: ['ok', 'alterações salvas'], dirty: ['run', 'salvando…'], saving: ['run', 'salvando…'], error: ['err', 'erro ao salvar — tentar de novo'], busy: ['wait', 'o Bip está ocupado — salvo em seguida'] }[save.state] || ['ok', ''];
    b.className = `c3d-save ${cls}`;
    b.title = save.msg || text;
    b.replaceChildren(el('i', {}), el('span', {}, text));
  }
  function markDirty() {
    if (st.view !== 'palco' || !st.plan) return;
    if (!save.busy) setSave('dirty');
    drop(save.timer);
    save.timer = later(() => { save.timer = 0; saveNow(); }, 1200);
  }
  function noteSaved(plan) {                               // o servidor devolve a planta normalizada: só os resumos são atualizados
    const m = st.meta, rs = plan.rooms || [];
    if (!m) return;
    m.stats = { ...(m.stats || {}), rooms: rs.length, items: (plan.items || []).length, openings: (plan.openings || []).length,
      area: Math.round(rs.filter((r) => !r.outdoor).reduce((a, r) => a + r.w * r.d, 0) * 10) / 10 };
    m.has_plan = true;
  }
  function put(snap) {
    setSave('saving');
    save.putAt = Date.now();
    const run = (async () => {
      try {
        const out = await api(`${API}/maps/${snap.id}/plan`, { method: 'PUT', body: { plan: snap.plan } });
        save.putAt = Date.now();
        if (st.id !== snap.id) return;
        save.json = snap.json;
        st.history = Math.min(20, st.history + 1);
        if (out && out.plan) { st.serverJson = JSON.stringify(out.plan); noteSaved(out.plan); }
        setSave(save.timer || save.next ? 'dirty' : 'ok');
      } catch (err) {
        if (!alive()) { toast(`a última alteração da Casa 3D não foi salva: ${errText(err)}`, 'err'); return; }
        if (st.id !== snap.id) { toast(`a última alteração em “${snap.plan.name || 'outra casa'}” não foi salva: ${errText(err)}`, 'err'); return; }
        if (err.status === 409) {                          // o Bip está analisando esta casa: tenta de novo daqui a pouco
          setSave('busy', errText(err));
          drop(save.timer);
          save.timer = later(() => { save.timer = 0; saveNow(); }, 5000);
        } else setSave('error', errText(err));
      } finally {
        save.busy = null;
        const next = save.next;
        save.next = null;
        if (next && !(st.id === next.id && next.json === save.json)) put(next);      // o que mudou enquanto esta gravação viajava
      }
    })();
    save.busy = run;
    return run;
  }
  function saveNow() {
    drop(save.timer);
    save.timer = 0;
    const id = save.mapId;
    const plan = st.view === 'palco' && id ? planToSave() : null;
    if (!plan) return;
    const snap = { id, plan, json: JSON.stringify(plan) };
    if (save.busy) { save.next = snap; return; }           // uma gravação por vez: esta sai quando a outra voltar
    if (snap.json === save.json) { setSave('ok'); return; }      // nada mudou de verdade (desfez, voltou ao que era)
    put(snap);
  }
  // a casa da maquete foi apagada: o que estava por gravar não tem mais para onde ir (nem pode cair em outra casa)
  function forgetSave() {
    drop(save.timer);
    Object.assign(save, { state: 'ok', msg: '', timer: 0, next: null, mapId: null });
    paintSave();
  }
  async function flushSave() {
    if (save.timer || save.state === 'dirty' || save.state === 'error' || save.state === 'busy') saveNow();
    while (save.busy) { try { await save.busy; } catch { /* o erro já apareceu no estado da gravação */ } }
  }
  // sair com alteração pendente: grava na hora (a planta sai do viewer antes de ele ser solto)
  function flushOnLeave(unloading) {
    const id = save.mapId;
    if (st.view !== 'palco' || !id) return;
    const pending = !!save.timer || save.state === 'dirty' || save.state === 'error' || save.state === 'busy';
    drop(save.timer);
    save.timer = 0;
    if (!pending) return;
    const plan = planToSave();
    if (!plan) return;
    const snap = { id, plan, json: JSON.stringify(plan) };
    if (!unloading) {                                      // saiu da tela mas o painel segue aberto: a gravação termina normalmente
      if (save.busy) save.next = snap; else if (snap.json !== save.json) put(snap);
      return;
    }
    if (snap.json === save.json) return;
    // a aba está fechando: melhor esforço (keepalive só leva corpos pequenos)
    try { fetch(`${API}/maps/${snap.id}/plan`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ plan }), keepalive: snap.json.length < 60000 }).catch(() => {}); } catch { /* sem rede */ }
    save.json = snap.json;
  }

  // ---------------------------------------------------------------------------------------------- painel lateral: abas
  function detailTarget() {
    if (st.sel) {
      const d = st.sel.kind === 'item' ? itemById(st.sel.id) : openingById(st.sel.id);
      if (d) return { kind: st.sel.kind, id: d.id, data: d, tab: st.sel.kind === 'item' ? 'Móvel' : OPENING_PT[d.kind] || 'Abertura' };
    }
    const r = st.roomId ? roomById(st.roomId) : null;
    return r ? { kind: 'room', id: r.id, data: r, tab: 'Cômodo' } : null;
  }
  function paintTabs() {
    if (!ui.tabs) return;
    const t = detailTarget(), n = warnings().length;
    const tabs = [['rooms', 'Cômodos'], t ? ['detail', t.tab] : null, st.editing ? ['add', 'Adicionar'] : null, n || metaError() ? ['check', 'Conferir', n] : null].filter(Boolean);
    const tight = tabs.length >= 4;                        // com as quatro abas, "Conferir" vira só o sinal e o número
    ui.tabs.replaceChildren(...tabs.map(([key, label, count]) => el('button', {
      class: `c3d-tab${st.tab === key ? ' on' : ''}`, type: 'button', role: 'tab', 'aria-selected': st.tab === key ? 'true' : 'false', onclick: () => { st.tab = key; renderSide(); },
      title: key === 'check' ? 'pontos para conferir na planta' : null, 'aria-label': key === 'check' && tight ? 'Conferir' : null,
    }, key === 'check' && tight ? ic('warn') : label, count ? el('span', { class: 'c3d-n' }, String(count)) : null)));
  }
  function renderSide() {
    if (!ui.side) return;
    const t = detailTarget();
    if (st.tab === 'detail' && !t) st.tab = 'rooms';
    if (st.tab === 'add' && !st.editing) st.tab = t ? 'detail' : 'rooms';
    if (st.tab === 'check' && !warnings().length && !metaError()) st.tab = 'rooms';
    paintTabs();
    Object.assign(ui, { form: null, roomList: null, help: null });
    const sig = `${st.tab}|${st.tab === 'detail' && t ? `${t.kind}:${t.id}` : ''}|${st.editing}`;
    const pane = !st.plan ? none('esta casa ainda não tem planta') : st.tab === 'rooms' ? paneRooms() : st.tab === 'detail' ? paneDetail(t) : st.tab === 'add' ? paneAdd() : paneCheck();
    ui.sideBody.replaceChildren(pane);
    if (sig !== ui.paneSig) ui.sideBody.scrollTop = 0;
    ui.paneSig = sig;
  }

  // ---- ir até um cômodo, um móvel, uma porta
  function openRoom(id) {
    if (!roomById(id)) return;
    revealLevel(id);
    Object.assign(st, { sel: null, roomId: id, tab: 'detail', addRoom: null });
    v('select', { kind: 'room', id });
    v('focusRoom', id);
    renderSide();
    paintHint();
  }
  function pickItem(id) {
    const it = itemById(id);
    if (!it) return;
    revealLevel(it.room);
    Object.assign(st, { sel: { kind: 'item', id }, roomId: it.room, tab: 'detail' });
    v('select', { kind: 'item', id });
    v('focusItem', id);
    renderSide();
    paintHint();
  }
  function pickOpening(id) {
    const op = openingById(id);
    if (!op) return;
    revealLevel(op.room);
    Object.assign(st, { sel: { kind: 'opening', id }, roomId: st.roomId && roomById(st.roomId) ? st.roomId : op.room, tab: 'detail' });
    v('select', { kind: 'opening', id });
    renderSide();
    paintHint();
  }
  function backToRooms() {
    Object.assign(st, { sel: null, roomId: null, tab: 'rooms' });
    v('select', null);
    v('focusRoom', null);
    renderSide();
    paintHint();
  }
  function backToRoom() {
    const id = st.roomId && roomById(st.roomId) ? st.roomId : null;
    if (!id) { backToRooms(); return; }
    st.sel = null;
    v('select', { kind: 'room', id });
    renderSide();
    paintHint();
  }

  // ---- aba "Cômodos": a busca e a lista por pavimento
  function findItems(q) {
    const words = norm(q).split(/[^a-z0-9]+/).filter((w) => w && !STOP_WORDS.has(w));
    if (!words.length) return null;                        // só palavras de ligação ("onde fica a…"): ainda não há o que procurar
    return items().filter((it) => { const hay = norm(`${it.label} ${kindOf(it.type).label} ${it.type} ${it.details || ''}`); return words.every((w) => hay.includes(w)); });
  }
  const roomRow = (r) => {
    const n = itemsIn(r.id).length;
    return el('button', { class: `c3d-row${st.roomId === r.id ? ' on' : ''}`, type: 'button', onclick: () => openRoom(r.id) },
      el('span', { class: 'c3d-sw', style: { background: floorColor(r) } }),
      el('span', { class: 'c3d-row-t' }, el('b', {}, r.name), el('small', {}, `${fmtArea(roomArea(r))} · ${n ? plural(n, 'móvel', 'móveis') : 'vazio'}${r.outdoor ? ' · área externa' : ''}`)),
      Number(r.confidence) < 0.5 ? el('span', { class: 'c3d-doubt', title: 'o Bip ficou em dúvida neste cômodo — vale conferir' }) : null,
      ic('right', 'go'));
  };
  const itemRow = (it, withRoom, depth = 0) => {
    const k = kindOf(it.type), label = it.label || k.label;
    // o que está em cima de outro móvel vem logo abaixo dele, recuado (sub d1, d2…)
    return el('button', { class: `c3d-row${st.sel && st.sel.kind === 'item' && st.sel.id === it.id ? ' on' : ''}${depth ? ` sub d${Math.min(depth, 3)}` : ''}`, type: 'button', onclick: () => pickItem(it.id) },
      el('span', { class: `c3d-sw${isHex(it.color) ? '' : ' plain'}`, style: isHex(it.color) ? { background: it.color } : null }),
      el('span', { class: 'c3d-row-t' }, el('b', {}, label), el('small', {}, [norm(k.label) !== norm(label) ? k.label : null, withRoom ? roomName(it.room) : `${nf(it.w)} × ${nf(it.d)} m`].filter(Boolean).join(' · '))),
      ic('right', 'go'));
  };
  const openingRow = (o, fromRoom) => {
    const other = o.room === fromRoom ? o.to : o.room;
    const where = o.kind === 'janela' ? `parede ${SIDE_PT[o.wall] || ''}` : `para ${other ? roomName(other) : 'fora da casa'}`;
    return el('button', { class: `c3d-row${st.sel && st.sel.kind === 'opening' && st.sel.id === o.id ? ' on' : ''}`, type: 'button', onclick: () => pickOpening(o.id) },
      el('span', { class: 'c3d-sw plain' }, ic(o.kind === 'janela' ? 'window' : 'door')),
      el('span', { class: 'c3d-row-t' }, el('b', {}, o.label || OPENING_PT[o.kind] || 'Abertura'), el('small', {}, `${where} · ${nf(o.width)} × ${nf(o.height)} m`)),
      ic('right', 'go'));
  };
  function paintRoomList() {
    const box = ui.roomList;
    if (!box) return;
    const q = st.query.trim();
    if (q) {
      const hits = findItems(q);
      if (!hits) { box.replaceChildren(none('diga o que procura: sofá, geladeira, “da Larissa”…')); return; }
      box.replaceChildren(el('div', { class: 'c3d-lh' }, el('span', {}, hits.length ? plural(hits.length, 'resultado', 'resultados') : 'nada encontrado'), hits.length > 1 ? el('span', {}, 'Enter destaca todos') : null),
        ...(hits.length ? hits.slice(0, 80).map((it) => itemRow(it, true)) : [none(`Nada parecido com “${q}” nesta casa.`)]));
      return;
    }
    const lvs = levels(), many = lvs.length > 1, out = [];
    for (const lv of many ? lvs : [null]) {
      if (lv && st.level && lv.id !== st.level) continue;
      const list = rooms().filter((r) => !lv || r.level === lv.id);
      if (!list.length) continue;
      if (lv) out.push(el('div', { class: 'c3d-lh' }, el('span', {}, lv.name), el('span', {}, plural(list.length, 'ambiente', 'ambientes'))));
      out.push(...list.map(roomRow));
    }
    // um pavimento sem cômodos (o de cima de uma casa térrea, um novo): na edição, é ali que entra o cômodo novo
    const empty = many && st.level && rooms().length ? (st.editing ? 'nenhum cômodo neste pavimento: o que for criado na aba Adicionar entra nele' : 'nenhum cômodo neste pavimento') : 'esta planta ainda não tem cômodos';
    box.replaceChildren(...(out.length ? out : [none(empty)]));
  }
  // o pavimento escolhido esconde os de cima: ir até um cômodo de um andar acima troca o pavimento (senão a câmera voaria
  // até um lugar escondido); os de baixo continuam à vista e ficam como estão
  function revealLevel(roomId) {
    const r = roomById(roomId);
    if (!r || !st.level || r.level === st.level) return;
    const cur = levels().find((l) => l.id === st.level), mine = levels().find((l) => l.id === r.level);
    if (!cur || !mine || (Number(mine.elevation) || 0) <= (Number(cur.elevation) || 0) + 1e-3) return;
    st.level = r.level;
    v('setLevel', r.level);
  }
  function aboutHouse() {
    const m = st.meta || {}, a = m.analysis, vid = m.video, sum = st.plan.meta && st.plan.meta.summary;
    const lines = [];
    if (a && a.model) lines.push(`Montada com ${modelName(a.model)}${a.frames ? `, a partir de ${plural(a.frames, 'quadro', 'quadros')} do vídeo` : ''}${a.seconds ? `, em ${fmtDur(a.seconds)}` : ''}${Number.isFinite(a.cost) ? ` (US$ ${nf(a.cost, 2)})` : ''}.`);
    if (vid && vid.name) lines.push(`Vídeo: ${vid.name}${vid.duration ? ` · ${fmtDur(vid.duration)}` : ''}${vid.stored ? ` · ${fmtBytes(vid.size || 0)} guardados` : ' · já apagado'}.`);
    if (m.demo) lines.push('Esta é a casa de exemplo: serve para conhecer a maquete e o editor.');
    if (!sum && !lines.length) return null;
    return el('div', { class: 'c3d-about' }, sum ? el('p', {}, sum) : null, ...lines.map((l) => el('p', { class: 'small' }, l)));
  }
  function paneRooms() {
    const input = el('input', { type: 'search', placeholder: 'onde fica…? sofá, geladeira, “da Larissa”', value: st.query, 'aria-label': 'procurar um móvel na casa', autocomplete: 'off', spellcheck: 'false' });
    const clearSearch = () => { input.value = ''; st.query = ''; v('highlight', []); paintRoomList(); };
    input.addEventListener('input', () => { st.query = input.value; if (!st.query.trim()) v('highlight', []); paintRoomList(); });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && st.query) { clearSearch(); return; }
      if (e.key !== 'Enter') return;
      const hits = findItems(st.query) || [];
      if (hits.length === 1) pickItem(hits[0].id);
      else if (hits.length > 1) { v('highlight', hits.map((h) => h.id)); say(`${plural(hits.length, 'resultado destacado', 'resultados destacados')} na maquete`, ''); }
    });
    ui.roomList = el('div', { class: 'c3d-list' });
    const lvs = levels();
    // um pavimento mostra ele e os de baixo na maquete; a lista fica só com os cômodos dele
    const picker = lvs.length > 1 ? el('div', { class: 'c3d-levels', role: 'group', 'aria-label': 'pavimento' }, ic('layers'),
      ...[[null, 'Todos'], ...lvs.map((l) => [l.id, l.name])].map(([id, name]) => el('button', {
        class: `c3d-chipb${st.level === id ? ' on' : ''}`, type: 'button', title: name, 'aria-pressed': st.level === id ? 'true' : 'false',
        onclick: () => { st.level = id; v('setLevel', id); renderSide(); },
      }, el('span', { class: 'c3d-chipt' }, name)))) : null;
    paintRoomList();
    return el('div', { class: 'c3d-pane' }, el('label', { class: 'c3d-search' }, ic('search'), input), picker, ui.roomList, aboutHouse());
  }

  // ---- aba do cômodo, do móvel ou da porta: a ficha (vendo) ou o formulário (editando)
  function paneDetail(t) {
    if (!t) return none('escolha um cômodo ou um móvel, na maquete ou na lista');
    if (t.kind === 'item') return st.editing ? itemForm(t.data) : itemPane(t.data);
    if (t.kind === 'opening') return st.editing ? openingForm(t.data) : openingPane(t.data);
    return st.editing ? roomForm(t.data) : roomPane(t.data);
  }

  const stat = (value, label) => el('div', { class: 'c3d-stat' }, el('b', {}, value), el('small', {}, label));
  const kv = (rows) => el('dl', { class: 'c3d-kv' }, ...rows.filter(Boolean).flatMap(([k, val]) => [el('dt', {}, k), el('dd', {}, val)]));
  const link = (label, fn) => el('button', { class: 'c3d-link', type: 'button', onclick: fn }, label);
  const itemName = (it) => it.label || kindOf(it.type).label;
  const typeName = (r) => (st.roomTypes.get(r.type) || {}).label || '';
  const MOUNT_PT = { parede: 'na parede', teto: 'no teto', sobre: 'em cima de um móvel' };
  const REMOVED = { porta: 'removida', janela: 'removida', vao: 'removido', portao: 'removido' };

  /** "Norte · a do fundo": a parede na planta e como a vê quem entra no cômodo. */
  function wallName(r, side) {
    const h = r && LOCAL[r.heading] ? r.heading : 'n';
    const local = Object.keys(LOCAL[h]).find((k) => LOCAL[h][k] === side);
    return `${cap(SIDE_PT[side] || side)}${local ? ` · ${LOCAL_PT[local]}` : ''}`;
  }
  /** "parede leste (a da direita)" */
  function wallPhrase(r, side) {
    const h = r && LOCAL[r.heading] ? r.heading : 'n';
    const local = Object.keys(LOCAL[h]).find((k) => LOCAL[h][k] === side);
    return `parede ${SIDE_PT[side] || side}${local ? ` (${LOCAL_PT[local]})` : ''}`;
  }
  /** O estilo que a maquete desenha de fato (a mesma leitura de styleOf, em house.js). */
  function effStyle(o) {
    const s = String(o.style || '').toLowerCase();
    if (!(STYLES[o.kind] || []).length) return '';
    if (o.kind === 'janela') return s.includes('bascul') ? 'basculante' : 'correr';
    if (o.kind === 'portao') return !s || s.includes('grade') ? 'grade' : 'chapa';
    if (s.includes('correr')) return 'correr';
    if (s.includes('vidro')) return 'vidro';
    return s.includes('grade') ? 'grade' : 'madeira';
  }
  // com quem o cômodo liga (portas, vãos, portões), quantas passagens dão para fora e quantas janelas ele tem
  function linksOf(r) {
    const seen = new Map();
    let outside = 0, windows = 0;
    for (const o of openings()) {
      if (o.room !== r.id && o.to !== r.id) continue;
      if (o.kind === 'janela') { if (o.room === r.id) windows += 1; continue; }
      const other = o.room === r.id ? o.to : o.room;
      if (other && roomById(other)) seen.set(other, roomById(other)); else outside += 1;
    }
    return { rooms: [...seen.values()], outside, windows };
  }
  // a ordem da lista de móveis: o que está em cima de outro vem logo abaixo dele ([móvel, profundidade])
  function orderItems(list) {
    const ids = new Set(list.map((i) => i.id)), kids = new Map(), out = [], done = new Set();
    for (const it of list) if (it.on && ids.has(it.on)) { if (!kids.has(it.on)) kids.set(it.on, []); kids.get(it.on).push(it); }
    const walk = (it, depth) => {
      if (done.has(it.id)) return;
      done.add(it.id);
      out.push([it, depth]);
      for (const k of kids.get(it.id) || []) walk(k, depth + 1);
    };
    for (const it of list) if (!(it.on && ids.has(it.on))) walk(it, 0);
    for (const it of list) walk(it, 0);                    // apoios em roda (não deveria haver): ninguém some da lista
    return out;
  }
  async function loadFrameTimes() {
    const id = st.id;
    if (!id || (st.frameTimes && st.frameTimes.id === id)) return;
    st.frameTimes = { id, map: new Map() };
    try {
      const out = await api(`${API}/maps/${id}/frames`);
      if (st.frameTimes && st.frameTimes.id === id) for (const f of (out && out.frames) || []) st.frameTimes.map.set(f.i, f.t);
    } catch { if (st.frameTimes && st.frameTimes.id === id) st.frameTimes = null; }
  }
  // os quadros em que o Bip se baseou para o cômodo: até seis, e o último diz quantos mais há
  function roomFrames(r) {
    const list = r.frames.map((i) => ({ i }));
    const shown = list.slice(0, 6), more = list.length - shown.length;
    return el('div', { class: 'c3d-thumbs room' }, ...shown.map((f, k) => frameThumb(list, k, r.name, k === shown.length - 1 && more > 0 ? `+${more}` : '')));
  }

  // ---- a ficha do cômodo
  function roomPane(r) {
    const m = st.meta || {};
    const lv = levels().length > 1 ? ((levels().find((l) => l.id === r.level) || {}).name || '') : '';
    const sub = [typeName(r) && norm(typeName(r)) !== norm(r.name) ? typeName(r) : null, lv || null, r.outdoor ? 'área externa' : null].filter(Boolean).join(' · ');
    const its = orderItems(itemsIn(r.id));
    const ops = openings().filter((o) => o.room === r.id || o.to === r.id);
    const ln = linksOf(r);
    const hasFrames = Array.isArray(r.frames) && r.frames.length > 0 && m.frames > 0;
    if (hasFrames) loadFrameTimes();
    const chips = [...ln.rooms.map((x) => el('button', { class: 'c3d-chipb', type: 'button', title: `ir para ${x.name}`, onclick: () => openRoom(x.id) }, ic('door'), x.name)),
      ln.outside ? el('span', { class: 'c3d-chipb static' }, ic('home'), ln.outside === 1 ? 'saída para fora' : `${ln.outside} saídas para fora`) : null,
      ln.windows ? el('span', { class: 'c3d-chipb static' }, ic('window'), plural(ln.windows, 'janela', 'janelas')) : null].filter(Boolean);
    return el('div', { class: 'c3d-pane' },
      crumb('Todos os cômodos', backToRooms),
      el('div', { class: 'c3d-head' }, el('span', { class: 'c3d-sw big', style: { background: floorColor(r) } }),
        el('div', { class: 'c3d-head-t' }, el('h4', {}, r.name), sub ? el('small', {}, sub) : null)),
      el('div', { class: 'c3d-stats3' }, stat(`${nfs(r.w)} × ${nfs(r.d)} m`, 'largura × fundo'), stat(fmtArea(roomArea(r)), 'área'), stat(`${nfs(r.h)} m`, 'pé-direito')),
      Number(r.confidence) < 0.5 ? notice('warn', 'O Bip ficou em dúvida neste cômodo: vale conferir as medidas e os móveis.') : null,
      r.notes ? el('figure', { class: 'c3d-quote' }, el('blockquote', {}, `“${r.notes}”`), el('figcaption', {}, 'o que você disse no vídeo')) : null,
      section('Liga com', null, chips.length ? el('div', { class: 'c3d-links' }, ...chips) : none('nenhuma porta registrada neste cômodo')),
      hasFrames ? section('No vídeo', r.frames.length, roomFrames(r)) : null,
      section('Móveis e objetos', its.length, its.length ? el('div', { class: 'c3d-list' }, ...its.map(([it, depth]) => itemRow(it, false, depth))) : none('nenhum móvel neste cômodo')),
      ops.length ? section('Portas e janelas', ops.length, el('div', { class: 'c3d-list' }, ...ops.map((o) => openingRow(o, r.id)))) : null,
      roomHelp(r),
      viewer ? el('div', { class: 'c3d-acts' }, btn([ic('edit'), 'Editar este cômodo'], () => setEditing(true), 'sm ghost')) : null);
  }

  // ---- "Ajustar com palavras" e "Olhar de novo o vídeo": o modelo de visão refaz só este cômodo
  function roomHelp(r) {
    const m = st.meta || {};
    const canLook = m.frames > 0 && Array.isArray(r.frames) && r.frames.length > 0;
    const h = ui.help = { roomId: r.id };
    h.text = el('textarea', { class: 'input', rows: 2, maxlength: 1200, placeholder: 'ex.: a geladeira fica do outro lado, junto da porta', 'aria-label': `o que mudar em ${r.name}` });
    h.text.value = st.drafts.get(r.id) || '';
    h.text.addEventListener('input', () => { if (h.text.value) st.drafts.set(r.id, h.text.value); else st.drafts.delete(r.id); paintRoomHelp(); });
    h.text.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); askAdjust(r.id); } });
    h.go = btn([ic('spark'), 'Pedir ao Bip'], () => askAdjust(r.id), 'sm primary');
    h.why = el('div', { class: 'c3d-help-why', hidden: true });
    h.hint = canLook ? el('input', { class: 'input', maxlength: 600, placeholder: 'dica opcional: “a cama fica embaixo da janela”', 'aria-label': 'dica para o Bip olhar de novo' }) : null;
    h.look = canLook ? btn([ic('eye'), 'Olhar de novo'], () => askLook(r.id), 'sm') : null;
    h.form = el('div', { class: 'c3d-help-form' }, h.text, el('div', { class: 'c3d-help-row' }, h.go),
      canLook ? el('div', { class: 'c3d-help-sub' }, el('b', {}, 'Olhar de novo o vídeo'),
        el('span', { class: 'c3d-fhint' }, `O modelo revê ${r.frames.length === 1 ? 'o quadro' : `os ${r.frames.length} quadros`} deste cômodo e refaz a descrição dele.`), h.hint, el('div', { class: 'c3d-help-row' }, h.look)) : null,
      h.why);
    h.title = el('b', {});
    h.msg = el('span', {});
    h.cancel = btn('Cancelar', cancelJob, 'sm ghost');
    h.live = el('div', { class: 'c3d-help-live', hidden: true }, el('span', { class: 'c3d-spin' }), el('div', { class: 'c3d-help-msg' }, h.title, h.msg), h.cancel);
    h.node = el('div', { class: 'c3d-help' },
      el('div', { class: 'c3d-help-h' }, ic('spark'), el('div', {}, el('b', {}, 'Ajustar com palavras'), el('small', {}, 'diga o que está errado e o Bip refaz este cômodo; o resto da casa fica como está'))),
      h.form, h.live);
    paintRoomHelp(true);
    return h.node;
  }
  function paintRoomHelp(force = false) {
    const h = ui.help;
    if (!h || !h.node || (!force && !h.node.isConnected)) return;          // force: o primeiro, antes de o nó entrar na página
    const job = st.job, run = jobRunning();
    const mine = run && job.map_id === st.id && (job.kind === 'ajuste' || job.kind === 'comodo') && job.room === h.roomId;
    h.form.hidden = mine;
    h.live.hidden = !mine;
    if (mine) {
      h.title.textContent = job.kind === 'comodo' ? 'Olhando de novo o vídeo' : 'Ajustando com palavras';
      h.msg.textContent = cap(job.message || 'o Bip está pensando…');
      return;
    }
    h.cancel.disabled = false;
    const why = !visionOk() ? `Indisponível agora: ${sentence(whyNotReady()).replace(/^./, (x) => x.toLowerCase())}`
      : run ? (job.map_id === st.id ? 'O Bip está mexendo nesta casa agora: espere ele terminar.' : 'O Bip está no meio de outra análise: espere ela terminar.') : '';
    h.text.disabled = !visionOk();
    h.go.disabled = !!why || h.text.value.trim().length < 4;
    if (h.look) { h.look.disabled = !!why; h.hint.disabled = !visionOk(); }
    h.why.textContent = why;
    h.why.hidden = !why;
  }
  async function askAdjust(roomId) {
    const h = ui.help, text = (st.drafts.get(roomId) || '').trim();
    if (text.length < 4) { if (h) h.text.focus(); return; }
    if (!visionOk() || jobRunning()) { paintRoomHelp(); return; }
    if (h) h.go.disabled = true;
    try {
      await flushSave();                                   // o Bip parte da planta como ela está agora
      if (!alive()) return;
      if (st.editing) setEditing(false);
      const out = await api(`${API}/maps/${st.id}/adjust`, { method: 'POST', body: { room: roomId, text } });
      if (alive()) onJob(out.job);
    } catch (err) { if (alive()) { say(errText(err), 'err'); paintRoomHelp(); } }
  }
  function askLook(roomId) {
    const r = roomById(roomId);
    if (!r || !visionOk() || jobRunning()) return;
    const hint = ui.help && ui.help.hint ? ui.help.hint.value.trim() : '', mid = st.id;
    ask('Olhar de novo o vídeo?', `O modelo revê os quadros de “${r.name}” e refaz a descrição dele: medidas, portas, janelas e móveis. O que foi arrumado à mão neste cômodo se perde, mas a planta de agora fica no histórico.`, async () => {
      if (!stillOn(mid)) return;                          // (ids de cômodo como "sala" se repetem de uma casa para outra)
      await flushSave();
      if (!alive()) return;
      if (st.editing) setEditing(false);
      const out = await api(`${API}/maps/${mid}/rooms/${encodeURIComponent(roomId)}/reanalyze`, { method: 'POST', body: { hint } });
      if (alive()) onJob(out.job);
    }, 'Olhar de novo');
  }

  // ---- a ficha do móvel
  function itemPane(it) {
    const k = kindOf(it.type), r = roomById(it.room), label = itemName(it), mount = k.mount || 'piso';
    const catLabel = (st.catalog.categories.find((c) => c.key === k.cat) || {}).label || '';
    const support = it.on ? itemById(it.on) : null;
    const above = items().filter((o) => o.on === it.id);
    const colors = [it.color, it.color2].filter(isHex);
    return el('div', { class: 'c3d-pane' },
      crumb(r ? r.name : 'Todos os cômodos', r ? backToRoom : backToRooms),
      el('div', { class: 'c3d-head' }, isHex(it.color) ? el('span', { class: 'c3d-sw big', style: { background: it.color } }) : el('span', { class: 'c3d-sw big plain' }, ic('cube')),
        el('div', { class: 'c3d-head-t' }, el('h4', {}, label), el('small', {}, [norm(k.label) !== norm(label) ? k.label : null, catLabel || null].filter(Boolean).join(' · ')))),
      r ? el('p', { class: 'c3d-where' }, ic('eye'), el('span', {}, `${cap(whereInRoom(r, it))} — ${r.name}`)) : null,
      kv([
        ['Medidas', el('span', {}, dims(it), el('small', { class: 'muted' }, ' · l × p × a'))],
        mount === 'parede' || (mount === 'piso' && it.y > 0.01) ? ['Altura do chão', fmtM(it.y)] : null,
        mount === 'teto' ? ['Preso', 'no teto'] : null,
        ['Cor', colors.length ? el('span', { class: 'c3d-colors' }, ...colors.map((c) => el('span', { class: 'c3d-colorchip' }, swatch(c), c.toUpperCase()))) : el('span', { class: 'muted' }, 'a do próprio móvel')],
        Number(it.seats) > 0 ? ['Lugares', String(it.seats)] : null,
        support ? ['Em cima de', link(itemName(support), () => pickItem(support.id))] : null,
        above.length ? ['Em cima dele', el('span', { class: 'c3d-links' }, ...above.map((o) => link(itemName(o), () => pickItem(o.id))))] : null,
      ]),
      it.details ? el('p', { class: 'c3d-details' }, it.details) : null,
      viewer ? el('div', { class: 'c3d-acts' }, btn([ic('eye'), 'Ver de perto'], () => v('focusItem', it.id), 'sm'), btn([ic('edit'), 'Editar'], () => setEditing(true), 'sm ghost')) : null);
  }

  // ---- a ficha da porta, janela, vão ou portão
  function openingPane(o) {
    const r = roomById(o.room), other = o.to ? roomById(o.to) : null;
    const kind = OPENING_PT[o.kind] || 'Abertura', style = effStyle(o);
    const back = (st.roomId && roomById(st.roomId)) || r;
    const sub = [o.label ? kind : null, style ? STYLE_PT[style] : null].filter(Boolean).join(' · ');
    return el('div', { class: 'c3d-pane' },
      crumb(back ? back.name : 'Todos os cômodos', back ? backToRoom : backToRooms),
      el('div', { class: 'c3d-head' }, el('span', { class: 'c3d-sw big plain' }, ic(o.kind === 'janela' ? 'window' : 'door')),
        el('div', { class: 'c3d-head-t' }, el('h4', {}, o.label || kind), sub ? el('small', {}, sub) : null),
        o.main ? el('span', { class: 'c3d-badge' }, 'entrada da casa') : null),
      el('div', { class: 'c3d-stats3' }, stat(fmtM(o.width), 'largura'), stat(fmtM(o.height), 'altura'), o.kind === 'janela' ? stat(fmtM(o.sill), 'peitoril') : null),
      kv([
        o.kind === 'janela'
          ? ['Fica em', r ? link(r.name, () => openRoom(r.id)) : '—']
          : ['Liga', el('span', { class: 'c3d-links' }, r ? link(r.name, () => openRoom(r.id)) : null, el('span', { class: 'muted' }, '↔'),
            other ? link(other.name, () => openRoom(other.id)) : el('span', {}, 'o lado de fora'))],
        r ? ['Parede', wallName(r, o.wall)] : null,
        o.kind === 'porta' ? ['Dobradiça', o.hinge === 'd' ? 'à direita' : 'à esquerda'] : null,
      ]),
      viewer ? el('div', { class: 'c3d-acts' }, btn([ic('edit'), 'Editar'], () => setEditing(true), 'sm ghost')) : null);
  }

  // ---------------------------------------------------------------------------------------------- edição: os formulários
  // Cada campo lê a planta e escreve pelo viewer (que confere e prende ao possível). `sync` traz para os campos o que mudou por
  // fora (arrasto, R, desfazer) sem atropelar quem está digitando; devolve false quando o formulário tem de ser refeito.
  function formKit(read, sig) {
    const binds = [], first = sig(read());
    return {
      bind(node, paint, always = false) { binds.push({ node, paint, always }); const d = read(); if (d) paint(d); return node; },
      sync() {
        const d = read();
        if (!d || sig(d) !== first) return false;
        const active = document.activeElement;
        for (const b of binds) if (b.always || !(active && b.node.contains(active))) b.paint(d);
        return true;
      },
    };
  }
  const toNum = (s) => { const n = parseFloat(String(s ?? '').trim().replace(',', '.')); return Number.isFinite(n) ? n : null; };
  // número para um campo: vírgula, sem zeros sobrando ("2,5", "0,82")
  const numStr = (n, digits = 2) => (n === null || n === undefined || n === '' || !Number.isFinite(Number(n)) ? ''
    : Number(n).toLocaleString('pt-BR', { minimumFractionDigits: 0, maximumFractionDigits: digits, useGrouping: false }));
  // vale enquanto o dono digita (depois de uma pausa) e na hora ao sair do campo ou apertar Enter
  function live(input, apply, wait = 450) {
    let h = 0;
    const run = () => { drop(h); h = 0; if (alive()) apply(); };
    input.addEventListener('input', () => { drop(h); h = later(run, wait); });
    input.addEventListener('change', run);
    if (input.tagName === 'INPUT') input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); run(); } });
    return input;
  }
  // as setas mudam o número de um passo (com Shift, de dez)
  function numKeys(input, step, min, max, digits) {
    input.addEventListener('keydown', (e) => {
      if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
      e.preventDefault();
      const cur = toNum(input.value) ?? min;
      const next = Math.round((cur + (e.key === 'ArrowUp' ? 1 : -1) * step * (e.shiftKey ? 10 : 1)) / step) * step;
      input.value = numStr(Math.min(max, Math.max(min, next)), digits);
      input.dispatchEvent(new Event('input'));
    });
  }
  const fieldBox = (label, control, hint = '', tag = 'label') => el(tag, { class: 'field c3d-field' }, el('span', { class: 'lab' }, label), control, hint ? el('span', { class: 'c3d-fhint' }, hint) : null);
  const opt = (value, label) => el('option', { value }, label);
  function numField(kit, label, get, set, { min = 0, max = 40, step = 0.05, unit = 'm', digits = 2, hint = '', empty = false } = {}) {
    const input = el('input', { class: 'input c3d-num', type: 'text', inputmode: 'decimal', autocomplete: 'off', 'aria-label': label });
    live(input, () => {
      const n = toNum(input.value);
      if (n === null) { if (empty && !input.value.trim()) set(null); return; }
      set(Math.min(max, Math.max(min, n)));
    });
    numKeys(input, step, min, max, digits);
    kit.bind(input, (d) => { const s = numStr(get(d), digits); if (input.value !== s) input.value = s; });
    return fieldBox(label, el('span', { class: 'c3d-numwrap' }, input, unit ? el('span', { class: 'c3d-unit' }, unit) : null), hint);
  }
  function textField(kit, label, get, set, { max = 160, area = false, placeholder = '' } = {}) {
    const input = el(area ? 'textarea' : 'input', { class: 'input', maxlength: max, placeholder, rows: area ? 2 : null, 'aria-label': label });
    live(input, () => set(input.value.trim()), 600);
    kit.bind(input, (d) => { const val = get(d) || ''; if (input.value !== val) input.value = val; });
    return fieldBox(label, input);
  }
  function selectField(kit, label, options, get, set) {
    const sel = el('select', { class: 'input', 'aria-label': label }, ...options);
    sel.addEventListener('change', () => set(sel.value));
    kit.bind(sel, (d) => { const val = String(get(d) ?? ''); if (sel.value !== val) sel.value = val; }, true);
    return fieldBox(label, sel);
  }
  // cor: o seletor do sistema (aplica enquanto o dono escolhe) e, sem cor, a do próprio móvel/material
  function colorField(kit, label, get, set, { clear = 'sem cor', fallback = '#c8c2b6' } = {}) {
    const input = el('input', { type: 'color', class: 'c3d-color', 'aria-label': label });
    const hex = el('span', { class: 'c3d-hex' });
    const reset = clear ? el('button', { class: 'c3d-chipb', type: 'button', title: 'voltar à cor padrão', onclick: () => set(null) }, clear) : null;
    let h = 0;
    input.addEventListener('input', () => { drop(h); h = later(() => set(input.value), 180); });
    input.addEventListener('change', () => { drop(h); set(input.value); });
    const box = el('div', { class: 'c3d-colorrow' }, el('label', { class: 'c3d-colorbox', title: 'escolher a cor' }, input, hex), reset);
    kit.bind(box, (d) => {
      const c = get(d), has = isHex(c);
      if (document.activeElement !== input) input.value = has ? c.toLowerCase() : fallback;
      hex.textContent = has ? c.toUpperCase() : 'automática';
      box.classList.toggle('auto', !has);
      if (reset) reset.hidden = !has;
    }, true);
    return fieldBox(label, box, '', 'div');
  }
  function segField(kit, label, options, get, set) {
    const btns = options.map(([value, text]) => el('button', { class: 'c3d-segb', type: 'button', 'aria-pressed': 'false', onclick: () => set(value) }, text));
    const box = el('div', { class: 'c3d-segf', role: 'group', 'aria-label': label }, ...btns);
    kit.bind(box, (d) => {
      const cur = get(d);
      btns.forEach((b, k) => { const onNow = options[k][0] === cur; b.classList.toggle('on', onNow); b.setAttribute('aria-pressed', onNow ? 'true' : 'false'); });
    }, true);
    return fieldBox(label, box, '', 'div');
  }
  function switchField(kit, label, get, set, hint = '') {
    const sw = el('button', { class: 'switch', type: 'button', role: 'switch', 'aria-label': label });
    sw.addEventListener('click', () => set(!sw.classList.contains('on')));
    kit.bind(sw, (d) => { const onNow = !!get(d); sw.classList.toggle('on', onNow); sw.setAttribute('aria-checked', onNow ? 'true' : 'false'); }, true);
    return el('div', { class: 'c3d-switchrow' }, el('div', {}, el('span', {}, label), hint ? el('small', {}, hint) : null), sw);
  }

  // só vai para o viewer o que mudou de verdade (cada chamada vira um passo do desfazer)
  const same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
  function diff(obj, patch) {
    const out = {};
    for (const [k, val] of Object.entries(patch)) if (!same(obj[k], val)) out[k] = val;
    return Object.keys(out).length ? out : null;
  }
  const patchItem = (id, patch) => { const it = itemById(id), d = it && diff(it, patch); if (d) edit('updateItem', id, d); };
  const patchRoom = (id, patch) => { const r = roomById(id), d = r && diff(r, patch); if (d) edit('updateRoom', id, d); };
  const patchOpening = (id, patch) => { const o = openingById(id), d = o && diff(o, patch); if (d) edit('updateOpening', id, d); };

  function kindOptions(value) {
    const groups = st.catalog.categories.map((c) => {
      const list = st.catalog.kinds.filter((k) => k.cat === c.key);
      return list.length ? el('optgroup', { label: c.label }, ...list.map((k) => opt(k.key, k.label))) : null;
    }).filter(Boolean);
    if (value && !st.kinds.has(value)) groups.unshift(opt(value, value));      // um tipo que o catálogo daqui não conhece
    return groups;
  }
  // trocar o tipo traz as medidas do tipo novo; o nome acompanha, a não ser que o dono tenha dado um
  function changeType(id, type) {
    const it = itemById(id), k = st.kinds.get(type);
    if (!it || !k || it.type === type) return;
    const patch = { type, w: k.w, d: k.d, h: k.h };
    if (!it.label || norm(it.label) === norm(kindOf(it.type).label)) patch.label = k.label;
    if (k.mount === 'parede') patch.y = k.y; else if (k.mount === 'piso') patch.y = 0;
    if (!SEATED.has(type)) patch.seats = null;
    patchItem(id, patch);
  }
  function duplicate(id) {
    const nid = edit('duplicateItem', id);
    if (!nid) return;
    st.sel = { kind: 'item', id: nid };
    v('select', st.sel);
    renderSide();
    paintHint();
    say('cópia criada ao lado: arraste para o lugar', 'ok');
  }
  function removeItemNow(id) {
    const it = itemById(id);
    if (!it) return;
    const name = itemName(it);
    edit('removeItem', id);
    if (st.sel && st.sel.id === id) st.sel = null;
    backToRoom();
    say(`${cap(name)} saiu da planta — Desfazer traz de volta`, '');
  }

  // ---- formulário do móvel
  function itemForm(it0) {
    const id = it0.id, read = () => itemById(id), k0 = kindOf(it0.type), mount = k0.mount || 'piso', room = roomById(it0.room);
    const kit = ui.form = formKit(read, (d) => `${d.type}|${d.room}|${d.on || ''}`);
    // um campo que ainda esperava a pausa da digitação não pode escrever na casa aberta depois (ids como "sala" se repetem)
    const mid = st.id, set = (patch) => { if (st.id === mid) patchItem(id, patch); };
    const title = el('h4', {}), sub = el('small', {}), where = el('span', {}), sw = el('span', { class: 'c3d-sw big' });
    kit.bind(title, (d) => {
      const r = roomById(d.room), k = kindOf(d.type);
      title.textContent = itemName(d);
      sub.textContent = [norm(k.label) !== norm(itemName(d)) ? k.label : null, r ? r.name : null].filter(Boolean).join(' · ');
      where.textContent = r ? cap(whereInRoom(r, d)) : '';
      sw.classList.toggle('plain', !isHex(d.color));
      sw.style.background = isHex(d.color) ? d.color : '';
      sw.replaceChildren(...(isHex(d.color) ? [] : [ic('cube')]));
    }, true);
    const turn = (step) => { const d = read(); if (d) set({ rot: (((Math.round(d.rot) + step) % 360) + 360) % 360 }); };
    const deg = el('input', { class: 'input c3d-num', type: 'text', inputmode: 'numeric', autocomplete: 'off', 'aria-label': 'giro em graus' });
    live(deg, () => { const n = toNum(deg.value); if (n !== null) set({ rot: ((Math.round(n) % 360) + 360) % 360 }); });
    numKeys(deg, 15, -360, 720, 0);
    kit.bind(deg, (d) => { const s = numStr(d.rot, 0); if (deg.value !== s) deg.value = s; });
    const rotBtn = (icon, text, step) => el('button', { class: 'btn sm icon', type: 'button', title: text, 'aria-label': text, onclick: () => turn(step) }, ic(icon));
    return el('div', { class: 'c3d-pane c3d-form' },
      crumb(room ? room.name : 'Todos os cômodos', room ? backToRoom : backToRooms),
      el('div', { class: 'c3d-head' }, sw, el('div', { class: 'c3d-head-t' }, title, sub)),
      el('p', { class: 'c3d-where' }, ic('eye'), where),
      textField(kit, 'Nome', (d) => d.label, (val) => set({ label: val }), { max: 160, placeholder: k0.label }),
      selectField(kit, 'Tipo', kindOptions(it0.type), (d) => d.type, (type) => changeType(id, type)),
      el('div', { class: 'c3d-fgrid three' },
        numField(kit, 'Largura', (d) => d.w, (n) => set({ w: n }), { min: 0.03, max: 14 }),
        numField(kit, 'Profundidade', (d) => d.d, (n) => set({ d: n }), { min: 0.01, max: 14 }),
        numField(kit, 'Altura', (d) => d.h, (n) => set({ h: n }), { min: 0.01, max: 8 })),
      el('div', { class: 'c3d-fgrid' },
        fieldBox('Giro', el('div', { class: 'c3d-rot' }, rotBtn('rotL', 'girar 90° no sentido anti-horário', 90),
          el('span', { class: 'c3d-numwrap' }, deg, el('span', { class: 'c3d-unit' }, '°')), rotBtn('rotR', 'girar 90° no sentido horário', -90)), '', 'div'),
        mount === 'parede' ? numField(kit, 'Altura do chão', (d) => d.y, (n) => set({ y: n }), { min: 0, max: room ? room.h : 6, hint: 'até a parte de baixo' }) : null),
      el('div', { class: 'c3d-fgrid' },
        colorField(kit, 'Cor', (d) => d.color, (c) => set({ color: c })),
        colorField(kit, 'Cor secundária', (d) => d.color2, (c) => set({ color2: c }))),
      SEATED.has(it0.type) ? numField(kit, 'Lugares', (d) => d.seats, (n) => set({ seats: n === null ? null : Math.round(n) }),
        { min: 0, max: 16, step: 1, unit: '', digits: 0, empty: true, hint: 'em branco, vale o que cabe na largura' }) : null,
      textField(kit, 'Detalhes', (d) => d.details, (val) => set({ details: val }), { max: 300, area: true, placeholder: 'ex.: o aspirador fica guardado aqui dentro' }),
      el('div', { class: 'c3d-acts' }, btn([ic('copy'), 'Duplicar'], () => duplicate(id), 'sm'), btn([ic('trash'), 'Remover'], () => removeItemNow(id), 'sm danger')));
  }

  // ---- formulário da porta, janela, vão ou portão
  function changeOpeningKind(id, kind) {
    const o = openingById(id);
    if (!o || o.kind === kind || !OPENING_NEW[kind]) return;
    patchOpening(id, { kind, ...OPENING_NEW[kind], style: (STYLES[kind] || [])[0] || '' });
  }
  function removeOpeningNow(id) {
    const o = openingById(id);
    if (!o) return;
    const name = o.label || OPENING_PT[o.kind] || 'Abertura';
    edit('removeOpening', id);
    if (st.sel && st.sel.id === id) st.sel = null;
    backToRoom();
    say(`${cap(name)} ${REMOVED[o.kind] || 'removida'} — Desfazer traz de volta`, '');
  }
  function openingForm(o0) {
    const id = o0.id, read = () => openingById(id), room = roomById(o0.room);
    const kit = ui.form = formKit(read, (d) => `${d.kind}|${d.room}|${d.wall}`);
    const mid = st.id, set = (patch) => { if (st.id === mid) patchOpening(id, patch); };
    const ns = o0.wall === 'n' || o0.wall === 's', wallLen = room ? (ns ? room.w : room.d) : 12;
    const title = el('h4', {}), sub = el('small', {});
    kit.bind(title, (d) => {
      const r = roomById(d.room), other = d.to ? roomById(d.to) : null;
      title.textContent = d.label || OPENING_PT[d.kind] || 'Abertura';
      sub.textContent = [r ? `${r.name} · ${wallPhrase(r, d.wall)}` : null, d.kind === 'janela' ? null : `para ${other ? other.name : 'o lado de fora'}`].filter(Boolean).join(' · ');
    }, true);
    // onde ela fica, de uma ponta à outra da parede
    const range = el('input', { type: 'range', step: 0.05, 'aria-label': 'posição na parede' });
    const pos = el('b', {});
    const fill = () => { const lo = Number(range.min), hi = Number(range.max), val = Number(range.value); range.style.setProperty('--pct', `${hi > lo ? ((val - lo) / (hi - lo)) * 100 : 50}%`); };
    const say2 = () => { pos.textContent = `${fmtM(Number(range.value))} do canto ${ns ? 'oeste' : 'norte'}`; };
    let rh = 0;
    range.addEventListener('input', () => { fill(); say2(); drop(rh); rh = later(() => set({ offset: Number(range.value) }), 120); });
    range.addEventListener('change', () => { drop(rh); set({ offset: Number(range.value) }); });
    kit.bind(range, (d) => {
      const r = roomById(d.room);
      if (!r) return;
      const len = ns ? r.w : r.d, lo = d.width / 2 + 0.02, hi = Math.max(lo, len - lo);
      range.min = lo.toFixed(3);
      range.max = hi.toFixed(3);
      if (document.activeElement !== range) range.value = String(d.offset);
      range.disabled = hi - lo < 0.02;
      fill();
      say2();
    }, true);
    const styles = STYLES[o0.kind] || [];
    const back = (st.roomId && roomById(st.roomId)) || room;
    return el('div', { class: 'c3d-pane c3d-form' },
      crumb(back ? back.name : 'Todos os cômodos', back ? backToRoom : backToRooms),
      el('div', { class: 'c3d-head' }, el('span', { class: 'c3d-sw big plain' }, ic(o0.kind === 'janela' ? 'window' : 'door')), el('div', { class: 'c3d-head-t' }, title, sub)),
      el('div', { class: 'c3d-fgrid' },
        selectField(kit, 'Tipo', Object.entries(OPENING_PT).map(([key, label]) => opt(key, label)), (d) => d.kind, (val) => changeOpeningKind(id, val)),
        styles.length ? selectField(kit, 'Estilo', styles.map((s) => opt(s, cap(STYLE_PT[s] || s))), (d) => effStyle(d), (val) => set({ style: val })) : null),
      el('div', { class: `c3d-fgrid${o0.kind === 'janela' ? ' three' : ''}` },
        numField(kit, 'Largura', (d) => d.width, (n) => set({ width: n }), { min: 0.4, max: Math.max(0.4, wallLen - 0.1) }),
        numField(kit, 'Altura', (d) => d.height, (n) => set({ height: n }), { min: o0.kind === 'janela' ? 0.3 : 1.6, max: room ? room.h - 0.08 : 6 }),
        o0.kind === 'janela' ? numField(kit, 'Peitoril', (d) => d.sill, (n) => set({ sill: n }), { min: 0, max: room ? Math.max(0, room.h - 0.38) : 3, hint: 'do chão até a janela' }) : null),
      fieldBox('Posição na parede', el('div', { class: 'range-wrap c3d-range' }, el('div', { class: 'c3d-range-v' }, 'centro a ', pos), range,
        el('div', { class: 'ends' }, el('span', {}, ns ? 'oeste' : 'norte'), el('span', {}, ns ? 'leste' : 'sul'))), '', 'div'),
      o0.kind === 'porta' ? segField(kit, 'Dobradiça', [['e', 'à esquerda'], ['d', 'à direita']], (d) => d.hinge, (val) => set({ hinge: val })) : null,
      el('div', { class: 'c3d-acts' }, btn([ic('trash'), 'Remover'], () => removeOpeningNow(id), 'sm danger')));
  }

  // ---- formulário do cômodo
  // trocar o tipo leva junto o que ainda era o padrão do tipo antigo (nome, área externa, piso); o que o dono mudou fica
  function changeRoomType(id, type) {
    const r = roomById(id), def = st.roomTypes.get(type);
    if (!r || !def || r.type === type) return;
    const old = st.roomTypes.get(r.type) || {}, f = r.floor || {};
    const patch = { type };
    if (!r.name || norm(r.name) === norm(old.label || '')) patch.name = def.label;
    if (r.outdoor === !!old.outdoor) patch.outdoor = !!def.outdoor;
    if (!f.material || (f.material === old.floor && (!f.color || f.color === old.color))) patch.floor = { ...f, material: def.floor, color: def.color };
    patchRoom(id, patch);
  }
  function setAccent(id, side) {
    const r = roomById(id);
    if (!r) return;
    const cur = r.wall && r.wall.accent;
    patchRoom(id, { wall: { ...(r.wall || {}), accent: side ? { side, color: (cur && cur.color) || '#b88a6a' } : null } });
  }
  function openingMenu(anchor, roomId, kind) {
    const r = roomById(roomId);
    if (!r) return;
    const what = kind === 'janela' ? 'Janela' : 'Porta';
    openPop(anchor, [el('div', { class: 'c3d-pop-h' }, `${what} em qual parede?`),
      ...['n', 'l', 's', 'o'].map((side) => mi(kind === 'janela' ? 'window' : 'door', wallName(r, side), () => {
        const nid = edit('addOpening', roomId, side, kind);
        if (nid) { pickOpening(nid); say(`${what} criada: ajuste a posição e as medidas`, 'ok'); } else say('não coube nesta parede', 'err');
      }, { hint: `${nf(side === 'n' || side === 's' ? r.w : r.d)} m de parede` }))]);
  }
  function removeRoomAsk(id) {
    const r = roomById(id);
    if (!r) return;
    const n = itemsIn(id).length, mid = st.id;
    ask('Remover o cômodo?', `“${r.name}” sai da planta${n ? ` com ${plural(n, 'móvel', 'móveis')}` : ''} e as portas e janelas dele. Dá para desfazer logo em seguida.`, () => {
      if (!stillOn(mid)) return;                          // o cômodo de mesmo id da casa que abriu no lugar fica onde está
      edit('removeRoom', id);
      if (st.addRoom === id) st.addRoom = null;
      backToRooms();
      say(`${r.name} saiu da planta — Desfazer traz de volta`, '');
    }, 'Remover');
  }
  function roomForm(r0) {
    const id = r0.id, read = () => roomById(id);
    // as listas do formulário (móveis, portas) e o que mostra ou esconde campos fazem parte da assinatura
    const kit = ui.form = formKit(read, (d) => JSON.stringify([d.outdoor, !!(d.wall && d.wall.accent), itemsIn(id).map((i) => [i.id, i.label, i.on, i.w, i.d]),
      openings().filter((o) => o.room === id || o.to === id).map((o) => [o.id, o.kind, o.label, o.to, o.width, o.height])]));
    const mid = st.id, set = (patch) => { if (st.id === mid) patchRoom(id, patch); };
    const title = el('h4', {}), sub = el('small', {}), sw = el('span', { class: 'c3d-sw big' });
    kit.bind(title, (d) => { title.textContent = d.name; sub.textContent = `${nfs(d.w)} × ${nfs(d.d)} m · ${fmtArea(roomArea(d))}`; sw.style.background = floorColor(d); }, true);
    const floors = st.catalog.floors && st.catalog.floors.length ? st.catalog.floors : Object.keys(FLOOR_PT);
    const its = orderItems(itemsIn(id));
    const ops = openings().filter((o) => o.room === id || o.to === id);
    const nested = (key, patch) => { const r = read(); if (r) set({ [key]: { ...(r[key] || {}), ...patch } }); };
    return el('div', { class: 'c3d-pane c3d-form' },
      crumb('Todos os cômodos', backToRooms),
      el('div', { class: 'c3d-head' }, sw, el('div', { class: 'c3d-head-t' }, title, sub)),
      el('div', { class: 'c3d-fgrid' },
        textField(kit, 'Nome', (d) => d.name, (val) => set({ name: val }), { max: 60, placeholder: typeName(r0) || 'Cômodo' }),
        selectField(kit, 'Tipo', (st.catalog.rooms || []).map((t) => opt(t.key, t.label)), (d) => d.type, (val) => changeRoomType(id, val))),
      el('div', { class: 'c3d-fgrid three' },
        numField(kit, 'Largura', (d) => d.w, (n) => set({ w: n }), { min: 0.8, max: 40, hint: 'oeste → leste' }),
        numField(kit, 'Profundidade', (d) => d.d, (n) => set({ d: n }), { min: 0.8, max: 40, hint: 'norte → sul' }),
        numField(kit, 'Pé-direito', (d) => d.h, (n) => set({ h: n }), { min: 2, max: 6 })),
      el('h5', { class: 'c3d-fsub' }, 'Piso'),
      el('div', { class: 'c3d-fgrid' },
        selectField(kit, 'Material', floors.map((f) => opt(f, FLOOR_PT[f] || cap(f))), (d) => (d.floor && d.floor.material) || '', (val) => nested('floor', { material: val, color: null })),
        colorField(kit, 'Cor', (d) => d.floor && d.floor.color, (c) => nested('floor', { color: c }), { clear: 'a do material' })),
      el('h5', { class: 'c3d-fsub' }, 'Paredes'),
      el('div', { class: 'c3d-fgrid' },
        colorField(kit, 'Cor', (d) => d.wall && d.wall.color, (c) => nested('wall', { color: c }), { clear: 'padrão' }),
        selectField(kit, 'Parede de destaque', [opt('', 'nenhuma'), ...['n', 'l', 's', 'o'].map((s) => opt(s, wallName(r0, s)))], (d) => (d.wall && d.wall.accent ? d.wall.accent.side : ''), (side) => setAccent(id, side))),
      r0.wall && r0.wall.accent ? colorField(kit, 'Cor do destaque', (d) => d.wall && d.wall.accent && d.wall.accent.color, (c) => {
        const r = read();
        if (r && r.wall && r.wall.accent) set({ wall: { ...r.wall, accent: { ...r.wall.accent, color: c || '#b88a6a' } } });
      }, { clear: '' }) : null,
      el('h5', { class: 'c3d-fsub' }, 'Lado de fora'),
      switchField(kit, 'Área externa', (d) => d.outdoor, (val) => set({ outdoor: val }), 'sem teto: quintal, jardim, garagem aberta'),
      r0.outdoor ? segField(kit, 'Cercado', Object.entries(FENCE_PT), (d) => d.fence, (val) => set({ fence: val })) : null,
      el('h5', { class: 'c3d-fsub' }, el('span', {}, 'Portas e janelas'), ops.length ? el('span', { class: 'c3d-n' }, String(ops.length)) : null),
      ops.length ? el('div', { class: 'c3d-list' }, ...ops.map((o) => openingRow(o, id))) : none('nenhuma porta ou janela ainda'),
      el('div', { class: 'c3d-acts c3d-popwrap' },
        btn([ic('door'), 'Adicionar porta'], (e) => openingMenu(e.currentTarget, id, 'porta'), 'sm'),
        btn([ic('window'), 'Adicionar janela'], (e) => openingMenu(e.currentTarget, id, 'janela'), 'sm')),
      el('h5', { class: 'c3d-fsub' }, el('span', {}, 'Móveis'), its.length ? el('span', { class: 'c3d-n' }, String(its.length)) : null),
      its.length ? el('div', { class: 'c3d-list' }, ...its.map(([it, depth]) => itemRow(it, false, depth))) : none('nenhum móvel: o catálogo está na aba Adicionar'),
      el('div', { class: 'c3d-acts' },
        btn([ic('plus'), 'Adicionar móvel aqui'], () => { st.addRoom = id; openTab('add'); }, 'sm'),
        btn([ic('trash'), 'Remover cômodo'], () => removeRoomAsk(id), 'sm danger')));
  }

  // ---- aba "Adicionar" (na edição): o catálogo por categoria e o cômodo novo
  const kindButton = (k) => el('button', {
    class: 'c3d-kind', type: 'button', onclick: () => addKind(k.key),
    title: `${k.label} · ${nf(k.w)} × ${nf(k.d)} × ${nf(k.h)} m${MOUNT_PT[k.mount] ? ` · ${MOUNT_PT[k.mount]}` : ''}`,
  }, el('span', {}, k.label), el('small', {}, MOUNT_PT[k.mount] || `${nf(k.w, 1)} × ${nf(k.d, 1)} m`));
  function addKind(type) {
    const rid = (st.addRoom && roomById(st.addRoom) && st.addRoom) || (st.roomId && roomById(st.roomId) && st.roomId) || (rooms()[0] || {}).id;
    if (!rid || !viewer) return;
    st.addedAt = Date.now();                               // o onSelect que vem junto não tira o dono desta aba
    const id = edit('addItem', type, rid);
    if (!id) { say('não consegui pôr este móvel na planta', 'err'); return; }
    Object.assign(st, { sel: { kind: 'item', id }, roomId: rid, addRoom: rid, addedAt: Date.now() });
    v('select', { kind: 'item', id });
    if (st.addFocus !== rid) { st.addFocus = rid; v('focusRoom', rid); }      // a câmera vai até o cômodo só da primeira vez
    paintTabs();
    paintHint();
    say(`${kindOf(type).label} entrou na planta (${roomName(rid)}): arraste até o lugar`, 'ok');
  }
  function newRoomBlock() {
    const sel = el('select', { class: 'input', 'aria-label': 'tipo do cômodo novo' }, ...(st.catalog.rooms || []).map((t) => el('option', { value: t.key, selected: t.key === 'quarto' }, t.label)));
    const create = () => {
      const patch = { type: sel.value };
      if (st.level) patch.level = st.level;
      const id = edit('addRoom', patch);
      if (!id) { say('não consegui criar o cômodo', 'err'); return; }
      openRoom(id);
      say(`${roomName(id) || 'Cômodo'} criado ao lado da casa: arraste para encaixar`, 'ok');
    };
    return section('Novo cômodo', null, el('div', { class: 'c3d-newroom' }, sel, btn([ic('plus'), 'Criar'], create, 'sm primary')),
      el('p', { class: 'c3d-note' }, 'Entra com 3 × 3 m, encostado na casa; depois é arrastar as bordas ou digitar as medidas.'));
  }
  function paneAdd() {
    const list = rooms(), out = [];
    const target = roomById(st.addRoom) || roomById(st.roomId) || list[0] || null;
    st.addRoom = target ? target.id : null;
    if (target) {
      const sel = el('select', { class: 'input', 'aria-label': 'cômodo onde o móvel entra' }, ...list.map((r) => el('option', { value: r.id, selected: r.id === target.id }, r.name)));
      sel.addEventListener('change', () => { st.addRoom = sel.value; });
      const filter = el('input', { type: 'search', placeholder: 'procurar: cama, vaso, churrasqueira…', value: st.addFilter, 'aria-label': 'procurar no catálogo', autocomplete: 'off', spellcheck: 'false' });
      const grid = el('div', { class: 'c3d-catalog' });
      const paint = () => {
        const words = norm(st.addFilter).split(/[^a-z0-9]+/).filter(Boolean);
        const hit = (k) => !words.length || words.every((w) => norm(`${k.label} ${k.key.replace(/_/g, ' ')}`).includes(w));
        const groups = st.catalog.categories.map((c) => [c, st.catalog.kinds.filter((k) => k.cat === c.key && hit(k))]).filter(([, ks]) => ks.length);
        grid.replaceChildren(...(groups.length ? groups.map(([c, ks]) => section(c.label, ks.length, el('div', { class: 'c3d-kinds' }, ...ks.map(kindButton))))
          : [none(`Nada no catálogo com “${st.addFilter.trim()}”. O que não existe nele entra como Objeto, uma caixa com o nome.`)]));
      };
      filter.addEventListener('input', () => { st.addFilter = filter.value; paint(); });
      filter.addEventListener('keydown', (e) => { if (e.key === 'Escape' && filter.value) { filter.value = ''; st.addFilter = ''; paint(); } });
      paint();
      out.push(section('Móveis e objetos', null, el('label', { class: 'c3d-addto' }, el('span', {}, 'Adicionar em'), sel), el('label', { class: 'c3d-search' }, ic('search'), filter)), grid);
    } else out.push(none('a planta ainda não tem cômodos: comece por um'));
    return el('div', { class: 'c3d-pane' }, newRoomBlock(), ...out);   // o cômodo novo em cima: numa casa vazia é o primeiro passo
  }

  // ---- aba "Conferir": o que a montagem não conseguiu fechar como no vídeo
  // os cômodos que um aviso cita (o nome mais comprido primeiro: "Banheiro da suíte" antes de "Banheiro")
  function roomsIn(text) {
    let hay = ` ${norm(text).replace(/[^a-z0-9]+/g, ' ')} `;
    const out = [];
    for (const r of [...rooms()].sort((a, b) => b.name.length - a.name.length)) {
      const n = norm(r.name).replace(/[^a-z0-9]+/g, ' ').trim();
      if (n.length < 3 || !hay.includes(` ${n} `)) continue;
      out.push(r);
      hay = hay.replace(` ${n} `, ' ');
      if (out.length >= 3) break;
    }
    return out;
  }
  const checkRow = (w) => {
    const found = roomsIn(w);
    return el('li', { class: 'c3d-check' }, ic('warn'), el('div', {}, el('span', {}, w),
      found.length ? el('div', { class: 'c3d-links' }, ...found.map((r) => el('button', { class: 'c3d-chipb', type: 'button', onclick: () => openRoom(r.id) }, ic('eye'), r.name))) : null));
  };
  function paneCheck() {
    const list = warnings(), bad = metaError(), m = st.meta || {};
    const source = !!(m.video && m.video.stored) || m.frames > 0;
    return el('div', { class: 'c3d-pane' },
      bad ? notice('crit', el('b', {}, 'A última análise parou: '), bad) : null,
      bad && source ? el('div', { class: 'c3d-acts' }, btn([ic('refresh'), 'Continuar a análise'], () => startAnalysis('faltantes'), 'sm primary', { disabled: !visionOk() || jobRunning() })) : null,
      list.length ? section('Pontos para conferir', list.length,
        el('p', { class: 'c3d-note' }, 'O Bip mede a olho e encaixa os cômodos pelas portas. Onde a montagem não fechou como no vídeo, ficou um aviso: arrume no editor ou peça em palavras, na ficha do cômodo.'),
        el('ol', { class: 'c3d-checks' }, ...list.map(checkRow))) : null);
  }

  // ---- no celular, paredes e horário num menu só
  function viewMenu(anchor) {
    const one = (onNow, icon, label, fn) => mi(onNow ? 'check' : icon, label, fn, { cls: onNow ? 'on' : '' });
    openPop(anchor, [el('div', { class: 'c3d-pop-h' }, 'Paredes'), ...WALLS.map(([val, label, icon]) => one(st.walls === val, icon, label, () => setWalls(val))),
      sep(), el('div', { class: 'c3d-pop-h' }, 'Horário'), ...TIMES.map(([val, label, icon]) => one(st.time === val, icon, label, () => setTime(val)))]);
  }

  // ---------------------------------------------------------------------------------------------- ligar a tela (e desligar ao sair)
  const wrap = el('div', { class: 'c3d' });
  root.replaceChildren(wrap);
  const ticker = setInterval(tick, 1000);
  S.refreshers.add(onEvent);
  on(document, 'fullscreenchange', onFullChange);
  on(document, 'webkitfullscreenchange', onFullChange);
  if (!('ResizeObserver' in window)) on(window, 'resize', () => paintSoon(measure));
  // a aba fechando, ou indo para o fundo no celular: a edição pendente sai na hora
  on(window, 'pagehide', () => flushOnLeave(true));
  on(document, 'visibilitychange', () => { if (document.hidden && st.view === 'palco' && (save.timer || save.state === 'dirty')) saveNow(); });

  // soltar o vídeo em qualquer ponto da tela de envio; no resto da tela, o arquivo solto não pode tirar o dono do painel
  const hasFiles = (e) => !!(e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files'));
  const dropHere = () => (st.view === 'abertura' || st.view === 'envio') && !up.active;
  let dragDepth = 0;
  const dragOff = () => { dragDepth = 0; wrap.classList.remove('c3d-dragging'); };
  on(window, 'dragenter', (e) => { if (!hasFiles(e)) return; e.preventDefault(); dragDepth += 1; if (dropHere() && uploadAllowed()) wrap.classList.add('c3d-dragging'); });
  on(window, 'dragover', (e) => { if (!hasFiles(e)) return; e.preventDefault(); e.dataTransfer.dropEffect = dropHere() && uploadAllowed() ? 'copy' : 'none'; });
  on(window, 'dragleave', (e) => { if (!hasFiles(e)) return; dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) wrap.classList.remove('c3d-dragging'); });
  on(window, 'drop', (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragOff();
    if (!dropHere()) return;
    if (!uploadAllowed()) { toast(`Ainda não dá para analisar vídeos aqui: ${sentence(whyNotReady()).replace(/^./, (x) => x.toLowerCase())}`, 'err'); return; }
    chooseFile(e.dataTransfer.files && e.dataTransfer.files[0]);
  });

  // sair da tela no meio do envio cancela o vídeo: os links do painel perguntam antes
  on(document, 'click', (e) => {
    if (!up.active || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const a = e.target && e.target.closest ? e.target.closest('a[href^="#/"]') : null;
    const href = a ? a.getAttribute('href') : '';
    if (!a || a.target === '_blank' || href === location.hash) return;
    e.preventDefault();
    ask('Sair no meio do envio?', 'O vídeo ainda está subindo. Saindo desta tela, o envio é cancelado e o que já chegou é descartado.', () => { cancelUpload(true); location.hash = href; }, 'Sair e cancelar');
  }, true);
  // Esc encerra o passeio (quando não está num campo); na captura, para valer também com o foco no painel lateral
  on(document, 'keydown', (e) => {
    if (e.key !== 'Escape' || !st.touring || e.defaultPrevented) return;
    const t = e.target;
    if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
    toggleTour(false);
    e.preventDefault();                                   // a tecla foi usada: o viewer (que ouve depois) não tira também a seleção
  }, true);
  // V troca a vista ao caminhar lá dentro do viewer (que ouve a janela, depois daqui): o seletor confere logo em seguida
  on(document, 'keydown', (e) => {
    if (e.code === 'KeyV' && st.view === 'palco' && st.mode === 'caminhar') later(followWalkView, 0);
  });

  function leave() {
    if (LIVE === leave) LIVE = null;
    if (dead) return;
    try { if (st.view === 'palco') teardownStage(); } catch (err) { console.warn(err); }      // grava o que faltava e solta o WebGL
    if (up.active || up.id) cancelUpload(true);                                              // o vídeo escolhido não sobrevive à visita
    dead = true;
    S.refreshers.delete(onEvent);                         // o roteador limpa a lista, mas a visita que a seguinte encerra (LIVE) se inscreveu depois disso
    clearInterval(ticker);
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    paints.clear();
    closePop();
    closeLightbox();
    for (const h of timers) clearTimeout(h);
    timers.clear();
    for (const off of [...offs]) off();
    if (ro) { ro.disconnect(); ro = null; }
    if (viewer) { try { viewer.dispose(); } catch (err) { console.warn(err); } viewer = null; }
    for (const k of Object.keys(ui)) delete ui[k];
  }
  S.leave = leave;
  LIVE = leave;

  try { await boot(); } catch (err) { console.error(err); if (alive()) showFatal(err, boot); }
}
