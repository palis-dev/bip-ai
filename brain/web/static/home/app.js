/* Bip — o app da casa (qualquer aparelho). Sem build: um arquivo, módulos por seção.
   Rosto e corpo animados em canvas (60 fps), voz natural (OpenAI Realtime por WebRTC — o áudio vai direto do aparelho)
   ou voz local (o notebook transcreve e responde). Sem cadastro: a câmera do aparelho mostra ao Bip quem está falando
   (o notebook reconhece o rosto) e ele descobre de quem é cada aparelho conversando. PWA. */
(() => {
  "use strict";

  // =================================================================== utilidades
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const lerp = (a, b, t) => a + (b - a) * t;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const now = () => performance.now() / 1000;
  const initials = (name) => (name || "?").trim().split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
  const colorFor = (name) => `c${(Array.from(name || "?").reduce((a, c) => a + c.charCodeAt(0), 0) % 5) + 1}`;

  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") node.className = v;
      else if (k === "html") node.innerHTML = v;
      else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
      else if (k === "style" && typeof v === "object") Object.assign(node.style, v);
      else if (k === "dataset") Object.assign(node.dataset, v);
      else node.setAttribute(k, v === true ? "" : v);
    }
    for (const c of children.flat()) {
      if (c === null || c === undefined || c === false) continue;
      node.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return node;
  }

  const prefs = {
    get(k, d) { try { const v = localStorage.getItem("bip." + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
    set(k, v) { try { localStorage.setItem("bip." + k, JSON.stringify(v)); } catch { /* modo privado */ } },
  };

  class ApiError extends Error { constructor(msg, status, data) { super(msg); this.status = status; this.data = data; } }
  async function api(path, opts = {}) {
    const init = { method: opts.method || (opts.body !== undefined ? "POST" : "GET"), headers: {}, credentials: "same-origin" };
    if (opts.raw !== undefined) { init.body = opts.raw; init.headers["Content-Type"] = opts.type || "application/octet-stream"; }
    else if (opts.body !== undefined) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(opts.body); }
    let r;
    try { r = await fetch(path, init); } catch (e) { throw new ApiError("sem conexão com o notebook", 0); }
    let data = null;
    try { data = await r.json(); } catch { data = null; }
    if (r.status === 401 && data && data.reload) App.reloadOnce();
    if (!r.ok) throw new ApiError((data && (data.detail || data.error)) || `${r.status}`, r.status, data);
    return data;
  }

  function toast(msg, kind = "", ms = 3200) {
    let box = $(".toasts");
    if (!box) { box = el("div", { class: "toasts" }); document.body.append(box); }
    const t = el("div", { class: `toast ${kind}` }, msg);
    box.append(t);
    setTimeout(() => { t.style.transition = "opacity .3s"; t.style.opacity = "0"; setTimeout(() => t.remove(), 320); }, ms);
  }

  const ICON = {
    mic: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round"><rect x="8.5" y="3" width="7" height="12" rx="3.5" fill="currentColor" stroke="none"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3"/></svg>',
    stop: '<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6.5" y="6.5" width="11" height="11" rx="3"/></svg>',
    keyboard: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><rect x="2.5" y="6" width="19" height="12" rx="3"/><path d="M6.5 10h.01M10 10h.01M13.5 10h.01M17 10h.01M7.5 14h9"/></svg>',
    chat: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3h11A2.5 2.5 0 0 1 20 5.5v8a2.5 2.5 0 0 1-2.5 2.5H10l-4.5 4v-4H6.5A2.5 2.5 0 0 1 4 13.5z"/></svg>',
    menu: '<svg viewBox="0 0 24 24" fill="currentColor"><circle cx="5.5" cy="12" r="1.9"/><circle cx="12" cy="12" r="1.9"/><circle cx="18.5" cy="12" r="1.9"/></svg>',
    eye: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/></svg>',
    send: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M3.4 20.6 21 12 3.4 3.4l-.1 6.7L15 12 3.3 13.9z"/></svg>',
    close: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M6 6l12 12M18 6 6 18"/></svg>',
    chev: '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="m9 6 6 6-6 6"/></svg>',
    face: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><rect x="3" y="4" width="18" height="16" rx="5"/><path d="M8.5 10v2M15.5 10v2M9.5 15.5q2.5 1.8 5 0" stroke-linecap="round"/></svg>',
    body: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><rect x="7" y="2.5" width="10" height="7" rx="2.5"/><rect x="7.5" y="10.5" width="9" height="7" rx="2.5"/><path d="M7.5 12.5 4.5 15M16.5 12.5l3 2.5M10 17.5v4M14 17.5v4"/></svg>',
    tv: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><rect x="2.5" y="4.5" width="19" height="13" rx="2.5"/><path d="M8 21h8"/></svg>',
    shield: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"><path d="M12 3 4.5 6v5.5c0 4.6 3.2 8.4 7.5 9.5 4.3-1.1 7.5-4.9 7.5-9.5V6z"/><path d="m8.8 12 2.2 2.2 4.3-4.4" stroke-linecap="round"/></svg>',
    devices: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><rect x="2.5" y="4" width="13" height="10" rx="2"/><rect x="15.5" y="8" width="6" height="12" rx="1.8"/><path d="M5.5 18h7"/></svg>',
    panel: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><rect x="3" y="3" width="18" height="18" rx="4"/><path d="M9 3v18M13 8h5M13 12h5M13 16h3" stroke-linecap="round"/></svg>',
    out: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M14 4h4.5A1.5 1.5 0 0 1 20 5.5v13a1.5 1.5 0 0 1-1.5 1.5H14M10 16l-4-4 4-4M6 12h10"/></svg>',
    flip: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M4 9a8 8 0 0 1 14.5-3M20 15a8 8 0 0 1-14.5 3"/><path d="M18.5 2.5V6H15M5.5 21.5V18H9"/></svg>',
    voice: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 10v4M8 7v10M12 4v16M16 7v10M20 10v4"/></svg>',
    install: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M12 3v12M7.5 10.5 12 15l4.5-4.5M5 20h14"/></svg>',
    card: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><rect x="3" y="5" width="18" height="14" rx="3"/><circle cx="8.5" cy="11" r="2.2"/><path d="M13 10h5M13 14h5M5.5 15.5c.5-1.5 1.6-2.2 3-2.2s2.5.7 3 2.2" stroke-linecap="round"/></svg>',
    spark: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 2.5c.6 4.4 2.6 6.4 7 7-4.4.6-6.4 2.6-7 7-.6-4.4-2.6-6.4-7-7 4.4-.6 6.4-2.6 7-7z"/></svg>',
  };

  // =================================================================== emoções → parâmetros do rosto
  // mesma tabela do rosto em Python (brain/sim/face_window.py), em unidades do rosto
  const STYLE = {
    neutro: { ew: 1, eh: 1, lid: 0, tilt: 0, mouth: 0.15, open: 0 },
    feliz: { ew: 1, eh: 0.85, lid: 0.05, tilt: 0, mouth: 0.9, open: 0.18, squint: 0.15 },
    carinhoso: { ew: 1, eh: 0.6, lid: 0, tilt: 0, mouth: 0.8, open: 0, arc: 1, blush: 1, hearts: 1 },
    curioso: { ew: 1.04, eh: 1.06, lid: 0, tilt: 0, mouth: 0.25, open: 0.25, asym: 0.25, gx: 0.15, gy: -0.1 },
    surpreso: { ew: 1.14, eh: 1.24, lid: 0, tilt: 0, mouth: 0, open: 0.85 },
    triste: { ew: 1, eh: 0.85, lid: 0.18, tilt: -0.45, mouth: -0.8, open: 0, gy: 0.25 },
    sono: { ew: 1.04, eh: 0.16, lid: 0, tilt: 0, mouth: 0.1, open: 0.1, zzz: 1, gy: 0.25 },
    animado: { ew: 1.12, eh: 1.18, lid: 0, tilt: 0, mouth: 1, open: 0.5, sparkle: 1 },
    pensativo: { ew: 1, eh: 0.95, lid: 0.28, tilt: -0.08, mouth: 0.05, open: 0, gx: 0.5, gy: -0.45 },
    irritado: { ew: 1, eh: 0.82, lid: 0.3, tilt: 0.42, mouth: -0.35, open: 0 },
    ironico: { ew: 1, eh: 0.9, lid: 0.22, tilt: 0, mouth: 0.35, open: 0, asym: 0.35, smirk: 1, gx: 0.35, gy: -0.2 },
    confuso: { ew: 1, eh: 1.05, lid: 0, tilt: 0, mouth: 0, open: 0.15, asym: 0.5, gx: 0.4, gy: -0.3, question: 1 },
    envergonhado: { ew: 1, eh: 0.8, lid: 0.15, tilt: -0.1, mouth: 0.3, open: 0, blush: 1, gx: 0.35, gy: 0.4 },
    // alarme do toque no metal (alguém segurando a porta/cerca): olhos e boca vermelhos; não é uma emoção do modelo
    alerta: { ew: 1.1, eh: 1.08, lid: 0.22, tilt: 0.35, mouth: -0.4, open: 0.3, red: 1 },
  };
  const KEYS = ["ew", "eh", "lid", "tilt", "mouth", "open", "arc", "blush", "asym", "smirk", "squint", "sparkle", "zzz", "question", "hearts", "red"];
  const EMO_LABEL = { neutro: "tranquilo", feliz: "feliz", carinhoso: "carinhoso", curioso: "curioso", surpreso: "surpreso", triste: "triste", sono: "com sono",
    animado: "animado", pensativo: "pensativo", irritado: "irritado", ironico: "irônico", confuso: "confuso", envergonhado: "envergonhado", alerta: "em alerta" };
  // emoção ao vivo pelas palavras enquanto ele fala (o servidor confirma no fim da fala)
  const CUES = [["animado", /\b(uau|incr[ií]vel|demais|que m[aá]ximo|sensacional|oba|eba)\b/i], ["carinhoso", /\b(te amo|carinho|querid[oa]|fofo|abra[cç]o|saudade)\b/i],
    ["surpreso", /\b(s[eé]rio\?|nossa|caramba|n[aã]o acredito|jura\?)\b/i], ["triste", /\b(triste|sinto muito|que pena|poxa|lament)\w*/i],
    ["confuso", /\b(n[aã]o entendi|como assim|hm+|confus)\w*/i], ["feliz", /(ha){2,}|\b(que bom|legal|feliz|adorei|amei|massa|show)\b/i],
    ["curioso", /\?\s*$/]];
  const guessEmotion = (text) => { for (const [e, re] of CUES) if (re.test(text)) return e; return null; };
  const visualExpression = (emotion, mode = "natural") => {
    if (emotion === "irritado") return "pensativo";
    if (emotion === "ironico") return "neutro";
    if (emotion === "animado" || emotion === "surpreso") emotion = "feliz";
    if (!STYLE[emotion]) return "neutro"; // renderizador antigo ou expressão desconhecida
    if (mode === "serio" && (emotion === "feliz" || emotion === "carinhoso")) return "neutro";
    if (mode === "alegre" && emotion === "neutro") return "feliz";
    return emotion;
  };

  // =================================================================== rosto (canvas)
  class FaceRig {
    constructor() {
      this.p = { ...STYLE.neutro, arc: 0, blush: 0, asym: 0, smirk: 0, squint: 0, sparkle: 0, zzz: 0, question: 0, hearts: 0, red: 0 };
      this.target = { ...this.p };
      this.emotion = "neutro";
      this.mode = "idle";
      this.gx = 0; this.gy = 0; this.tgx = 0; this.tgy = 0;
      this.blink = 0; this.nextBlink = now() + 2; this.blinkT = -1;
      this.nextSaccade = now() + 1.5; this.sacX = 0; this.sacY = 0;
      this.talk = 0; this.level = 0;
      this.look = null; // [yaw, pitch] do corpo (alguém na frente da câmera)
      this.particles = [];
      this.reducedMotion = false;
      this.t0 = now();
    }
    setEmotion(e) { if (!STYLE[e]) e = "neutro"; this.emotion = e; }
    setMode(m) { this.mode = m; }
    update(dt) {
      const t = now();
      const base = STYLE[this.emotion] || STYLE.neutro;
      const tgt = {};
      for (const k of KEYS) tgt[k] = base[k] ?? (k === "ew" || k === "eh" ? 1 : 0);
      if (this.mode === "listening") { tgt.ew *= 1.05; tgt.eh *= 1.08; tgt.lid = Math.min(tgt.lid, 0.05); }
      if (this.mode === "thinking") { tgt.lid = Math.max(tgt.lid, 0.12); }
      tgt.ew = clamp(lerp(1, tgt.ew, 0.7), 0.85, 1.1);
      tgt.eh = clamp(lerp(1, tgt.eh, 0.7), 0.65, 1.15);
      tgt.lid = clamp(tgt.lid * 0.7, 0, 0.2);
      tgt.tilt = clamp(tgt.tilt * 0.7, -0.18, 0.18);
      tgt.mouth = clamp(lerp(0.15, tgt.mouth, 0.7), -0.65, 0.7);
      tgt.open = clamp(tgt.open * 0.7, 0, 0.45);
      tgt.arc = 0; tgt.sparkle = 0;
      const reduced = this.reducedMotion || window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      const k = reduced ? 1 : 1 - Math.exp(-dt * 6);
      for (const key of KEYS) this.p[key] = lerp(this.p[key], tgt[key], k);
      // olhar: emoção > pensando > alguém na câmera > vagando
      let gx = base.gx ?? 0, gy = base.gy ?? 0;
      if (this.mode === "thinking") { gx = 0.5; gy = -0.5; }
      else if (this.mode === "listening") { gx *= 0.3; gy *= 0.3; }
      if (this.look && base.gx === undefined && this.mode !== "thinking") { gx = clamp(this.look[0] / 38, -1, 1) * 0.8; gy = clamp(-this.look[1] / 24, -1, 1) * 0.6; }
      if (!reduced && t > this.nextSaccade) { this.sacX = (Math.random() - 0.5) * 0.35; this.sacY = (Math.random() - 0.5) * 0.22; this.nextSaccade = t + 1.2 + Math.random() * 3.2; }
      this.tgx = reduced ? 0 : clamp(gx + this.sacX, -1, 1); this.tgy = reduced ? 0 : clamp(gy + this.sacY, -1, 1);
      const kg = reduced ? 1 : 1 - Math.exp(-dt * 14);
      this.gx = lerp(this.gx, this.tgx, kg); this.gy = lerp(this.gy, this.tgy, kg);
      // piscar (às vezes duas vezes)
      if (reduced) { this.blinkT = -1; this.blink = 0; }
      if (!reduced && this.blinkT < 0 && t > this.nextBlink && this.emotion !== "sono") { this.blinkT = 0; }
      if (!reduced && this.blinkT >= 0) {
        this.blinkT += dt;
        const d = 0.16;
        this.blink = this.blinkT < d / 2 ? this.blinkT / (d / 2) : Math.max(0, 1 - (this.blinkT - d / 2) / (d / 2));
        if (this.blinkT >= d) { this.blinkT = -1; this.blink = 0; this.nextBlink = t + (Math.random() < 0.18 ? 0.22 : 2.2 + Math.random() * 3.8); }
      }
      // boca: nível do áudio (rápido para abrir, mais lento para fechar)
      const lv = this.mode === "speaking" ? this.level : 0;
      this.talk = reduced ? (this.mode === "speaking" ? 0.12 : 0) : lv > this.talk ? lerp(this.talk, lv, 1 - Math.exp(-dt * 30)) : lerp(this.talk, lv, 1 - Math.exp(-dt * 12));
      if (reduced) this.particles = [];
      // partículas
      const spawn = (kind, rate) => { if (Math.random() < rate * dt) this.particles.push({ kind, x: (Math.random() - 0.5) * 1.6, y: -0.25 + (Math.random() - 0.5) * 0.5, age: 0, life: 1.6 + Math.random(), s: 0.6 + Math.random() * 0.6 }); };
      if (!reduced && this.p.sparkle > 0.5) spawn("spark", 3.2);
      if (!reduced && this.p.zzz > 0.5) spawn("z", 0.9);
      if (!reduced && this.p.hearts > 0.5) spawn("heart", 0.9);
      if (!reduced && this.p.question > 0.5 && !this.particles.some((q) => q.kind === "q")) this.particles.push({ kind: "q", x: 0.78, y: -0.55, age: 0, life: 2.4, s: 1 });
      for (const q of this.particles) q.age += dt;
      this.particles = this.particles.filter((q) => q.age < q.life);
    }
  }

  function roundRect(ctx, x, y, w, h, r) {
    r = Math.max(0, Math.min(r, w / 2, h / 2));
    ctx.beginPath();
    ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
  }

  const AMBER = "#f5c451", AMBER2 = "#ffe39a", GLOW = "rgba(245,196,81,0.55)";
  // cores do rosto: âmbar do Bip, indo para o vermelho do alarme com p.red (0..1)
  const hexRgb = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
  const mixHex = (a, b, t) => { const x = hexRgb(a), y = hexRgb(b); return `rgb(${x.map((v, i) => Math.round(v + (y[i] - v) * t)).join(",")})`; };
  function facePalette(red) {
    const r = clamp(red || 0, 0, 1);
    const rgb = hexRgb("#f5c451").map((v, i) => Math.round(v + ([255, 59, 48][i] - v) * r)).join(",");
    return { a: mixHex(AMBER, "#ff3b30", r), a2: mixHex(AMBER2, "#ff9a8f", r), a3: mixHex("#e8a92e", "#c62828", r), rgb, glow: `rgba(${rgb},0.55)` };
  }

  /** Desenha o rosto com centro (cx, cy) e unidade U (≈ metade da largura do rosto). */
  function drawFace(ctx, rig, cx, cy, U, t, { glow = true } = {}) {
    const p = rig.p;
    const pal = facePalette(p.red);
    const gx = rig.gx, gy = rig.gy;
    const breathe = 1 + Math.sin(t * 1.6) * 0.008;
    const think = rig.mode === "thinking";
    // ---- olhos
    for (const side of [-1, 1]) {
      const asym = side > 0 ? p.asym : 0;
      const ex = cx + side * 0.36 * U + gx * 0.09 * U;
      const ey = cy - 0.08 * U + gy * 0.07 * U;
      const persp = 1 + 0.07 * gx * side;
      const w = 0.30 * U * p.ew * persp * (1 - 0.18 * asym) * breathe;
      const fullH = 0.52 * U * p.eh * (1 - 0.28 * asym) * breathe;
      const h = Math.max(0.035 * U, fullH * (1 - 0.94 * rig.blink));
      const top = ey - h / 2;
      // pálpebras: superior (lid + inclinação) e inferior (squint, sorriso dos olhos)
      // sem pálpebra, a máscara se afasta do olho para o brilho não virar um retângulo
      const reach = w / 2 + 0.34 * U;
      const padTop = 0.34 * U * clamp(1 - (p.lid + Math.abs(p.tilt) * 0.5) * 9, 0, 1);
      const padBot = 0.34 * U * clamp(1 - p.squint * 9, 0, 1);
      const openGlow = Math.min(padTop, padBot) / (0.34 * U); // 1 = olho livre (brilho por sombra); 0 = pálpebra (halo suave)
      if (glow && openGlow < 1 && p.arc < 0.98) { // halo fora da máscara: a pálpebra corta o olho, não a luz
        const vt = top + Math.max(0, p.lid) * h, vb = top + h - p.squint * h * 0.5;
        const vis = Math.max(0.02 * U, vb - vt), hr = w / 2 + 0.2 * U, vr = vis / 2 + 0.16 * U;
        ctx.save();
        ctx.globalAlpha = (1 - openGlow) * (1 - p.arc);
        ctx.translate(ex, (vt + vb) / 2); ctx.scale(1, vr / hr);
        const hg = ctx.createRadialGradient(0, 0, 0, 0, 0, hr);
        hg.addColorStop(0, `rgba(${pal.rgb},0.34)`); hg.addColorStop(0.55, `rgba(${pal.rgb},0.14)`); hg.addColorStop(1, `rgba(${pal.rgb},0)`);
        ctx.fillStyle = hg; ctx.beginPath(); ctx.arc(0, 0, hr, 0, Math.PI * 2); ctx.fill();
        ctx.restore();
      }
      ctx.save();
      const lidY = top + p.lid * h - padTop;
      const slant = p.tilt * h * 0.55 * (reach / w);
      const outer = ex + side * reach, inner = ex - side * reach; // canto de fora: o lado longe do nariz
      ctx.beginPath();
      ctx.moveTo(outer, lidY - slant); ctx.lineTo(inner, lidY + slant);
      const botY = ey + h / 2 - p.squint * h * 0.5 + padBot;
      ctx.lineTo(inner, botY); ctx.lineTo(outer, botY); ctx.closePath();
      ctx.clip();
      const arc = p.arc;
      if (arc < 0.98) {
        ctx.globalAlpha = 1 - arc;
        if (glow && openGlow > 0.02) { ctx.shadowColor = `rgba(${pal.rgb},${(0.55 * openGlow).toFixed(3)})`; ctx.shadowBlur = 0.22 * U; }
        const g = ctx.createLinearGradient(0, top, 0, top + h);
        g.addColorStop(0, pal.a2); g.addColorStop(0.55, pal.a); g.addColorStop(1, pal.a3);
        ctx.fillStyle = g;
        roundRect(ctx, ex - w / 2, top, w, h, Math.min(w, h) * 0.48);
        ctx.fill();
        ctx.shadowBlur = 0;
        if (rig.blink < 0.5 && h > 0.12 * U) { // reflexo: dá vida ao olhar
          ctx.fillStyle = "rgba(255,250,235,0.85)";
          ctx.beginPath(); ctx.ellipse(ex - w * 0.2 + gx * 0.03 * U, top + h * 0.24, w * 0.13, w * 0.13, 0, 0, Math.PI * 2); ctx.fill();
          ctx.fillStyle = "rgba(255,250,235,0.45)";
          ctx.beginPath(); ctx.ellipse(ex + w * 0.16, top + h * 0.5, w * 0.06, w * 0.06, 0, 0, Math.PI * 2); ctx.fill();
        }
      }
      ctx.restore();
      if (arc > 0.02) { // olhos de sorriso fechado (^ ^)
        ctx.save();
        ctx.globalAlpha = arc;
        if (glow) { ctx.shadowColor = pal.glow; ctx.shadowBlur = 0.16 * U; }
        ctx.strokeStyle = pal.a; ctx.lineWidth = 0.075 * U; ctx.lineCap = "round";
        ctx.beginPath(); ctx.arc(ex, ey + 0.07 * U, 0.13 * U, Math.PI * 1.12, Math.PI * 1.88); ctx.stroke();
        ctx.restore();
      }
    }
    // ---- bochechas
    if (p.blush > 0.02) {
      ctx.save();
      ctx.globalAlpha = 0.55 * p.blush;
      ctx.fillStyle = "#ff7f9b"; ctx.shadowColor = "#ff7f9b"; ctx.shadowBlur = 0.12 * U;
      for (const side of [-1, 1]) { ctx.beginPath(); ctx.ellipse(cx + side * 0.6 * U, cy + 0.22 * U, 0.1 * U, 0.055 * U, 0, 0, Math.PI * 2); ctx.fill(); }
      ctx.restore();
    }
    // ---- boca
    const mx = cx + gx * 0.05 * U, my = cy + 0.36 * U + gy * 0.03 * U;
    const mw = 0.36 * U * (1 + 0.12 * Math.abs(p.mouth));
    const curve = p.mouth * 0.11 * U;
    const smirk = p.smirk * 0.06 * U;
    const open = clamp(p.open * 0.14 * U + rig.talk * 0.2 * U, 0, 0.26 * U);
    ctx.save();
    if (glow) { ctx.shadowColor = pal.glow; ctx.shadowBlur = 0.1 * U; }
    ctx.lineCap = "round"; ctx.lineJoin = "round";
    const lx = mx - mw / 2, rx = mx + mw / 2, ly = my - curve * 0.25, ry = my - curve * 0.25 - smirk;
    if (open < 0.018 * U) {
      ctx.strokeStyle = pal.a; ctx.lineWidth = 0.06 * U;
      ctx.beginPath(); ctx.moveTo(lx, ly); ctx.quadraticCurveTo(mx, my + curve, rx, ry); ctx.stroke();
    } else {
      const wOpen = mw * (1 - 0.18 * clamp(open / (0.2 * U), 0, 1));
      const l2 = mx - wOpen / 2, r2 = mx + wOpen / 2;
      const mouth = new Path2D();
      mouth.moveTo(l2, ly); mouth.quadraticCurveTo(mx, my + curve * 0.55 - open * 0.25, r2, ry);
      mouth.quadraticCurveTo(mx, my + curve + open * 1.05, l2, ly);
      mouth.closePath();
      ctx.fillStyle = "#3a2209"; ctx.fill(mouth);
      ctx.shadowBlur = 0;
      ctx.save(); ctx.clip(mouth);
      ctx.fillStyle = "rgba(255,127,155,0.8)"; // língua
      ctx.beginPath(); ctx.ellipse(mx, my + curve + open * 0.95, wOpen * 0.3, open * 0.5, 0, 0, Math.PI * 2); ctx.fill();
      ctx.restore();
      if (glow) { ctx.shadowColor = pal.glow; ctx.shadowBlur = 0.08 * U; }
      ctx.strokeStyle = pal.a; ctx.lineWidth = 0.05 * U; ctx.stroke(mouth);
    }
    ctx.restore();
    // ---- partículas e acentos
    for (const q of rig.particles) {
      const a = Math.sin(Math.PI * clamp(q.age / q.life, 0, 1));
      ctx.save();
      ctx.globalAlpha = a;
      if (q.kind === "spark") {
        const x = cx + q.x * U, y = cy + q.y * U - q.age * 0.05 * U, r = 0.05 * U * q.s * (0.6 + 0.4 * Math.sin(q.age * 9));
        ctx.fillStyle = AMBER2; ctx.shadowColor = AMBER; ctx.shadowBlur = 0.08 * U;
        ctx.beginPath(); ctx.moveTo(x, y - r); ctx.quadraticCurveTo(x, y, x + r, y); ctx.quadraticCurveTo(x, y, x, y + r); ctx.quadraticCurveTo(x, y, x - r, y); ctx.quadraticCurveTo(x, y, x, y - r); ctx.fill();
      } else if (q.kind === "z") {
        ctx.fillStyle = AMBER2; ctx.font = `800 ${0.16 * U * q.s}px ${getComputedStyle(document.body).fontFamily}`;
        ctx.fillText("z", cx + (0.55 + q.age * 0.12) * U, cy - (0.35 + q.age * 0.28) * U);
      } else if (q.kind === "heart") {
        const x = cx + (0.65 * Math.sign(q.x || 1) + Math.sin(q.age * 3) * 0.05) * U, y = cy - (0.2 + q.age * 0.3) * U, s = 0.06 * U * q.s;
        ctx.fillStyle = "#ff8fa3"; ctx.shadowColor = "#ff8fa3"; ctx.shadowBlur = 0.06 * U;
        ctx.beginPath(); ctx.moveTo(x, y + s * 0.9); ctx.bezierCurveTo(x - s * 1.6, y - s * 0.2, x - s * 0.6, y - s * 1.4, x, y - s * 0.5);
        ctx.bezierCurveTo(x + s * 0.6, y - s * 1.4, x + s * 1.6, y - s * 0.2, x, y + s * 0.9); ctx.fill();
      } else if (q.kind === "q") {
        ctx.fillStyle = AMBER2; ctx.font = `800 ${0.3 * U}px ${getComputedStyle(document.body).fontFamily}`;
        ctx.fillText("?", cx + q.x * U, cy + q.y * U - Math.sin(q.age * 3) * 0.03 * U);
      }
      ctx.restore();
    }
    if (think) { // reticências de quem está pensando
      for (let i = 0; i < 3; i++) {
        const ph = (t * 2.2 - i * 0.35) % 1.4;
        const a = clamp(Math.sin(Math.PI * clamp(ph, 0, 1)), 0, 1);
        ctx.save(); ctx.globalAlpha = 0.25 + 0.75 * a; ctx.fillStyle = "#c8beff"; ctx.shadowColor = "#a99bff"; ctx.shadowBlur = 0.08 * U;
        ctx.beginPath(); ctx.arc(cx + (0.62 + i * 0.13) * U, cy - (0.66 + i * 0.05) * U - a * 0.03 * U, 0.035 * U, 0, Math.PI * 2); ctx.fill();
        ctx.restore();
      }
    }
  }

  // =================================================================== corpo (16 servos, cinemática 2D — mesma de brain/sim/body_view.py)
  const SHELL = "#f2ebe1", SHELL_2 = "#ddd3c6", LIMB = "#d6ccbf", JOINT = "#6f655c", SCREEN = "#120f0d";
  const rad = (d) => (d * Math.PI) / 180;

  function drawBody(ctx, rig, pose, cx, floorY, k, t) {
    const g = (j) => Number(pose[j] || 0);
    // pernas: joelhos dobrados abaixam o corpo
    const thigh = 50 * k, shin = 46 * k;
    const lk = rad(g("l_knee")), rk = rad(g("r_knee")), lh = rad(g("l_hip")), rh = rad(g("r_hip"));
    const legH = (hip, knee) => thigh * Math.cos(hip * 0.6) * Math.cos(knee * 0.5) + shin * Math.cos(knee * 0.9);
    const drop = Math.max(0, thigh + shin - Math.min(legH(lh, lk), legH(rh, rk)));
    const hipY = floorY - 14 * k - (thigh + shin - drop);
    const tyaw = rad(g("torso_yaw")), tpitch = rad(g("torso_pitch"));
    const tw = 122 * k * (0.82 + 0.18 * Math.cos(tyaw)), th = 120 * k * (1 - 0.12 * Math.max(0, Math.sin(tpitch)));
    const shift = 14 * k * Math.sin(tyaw);
    const torsoTop = hipY - th;
    const tx0 = cx + shift - tw / 2, tx1 = cx + shift + tw / 2;
    // sombra
    ctx.save();
    const sg = ctx.createRadialGradient(cx, floorY + 6 * k, 0, cx, floorY + 6 * k, 120 * k);
    sg.addColorStop(0, "rgba(0,0,0,0.55)"); sg.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = sg; ctx.beginPath(); ctx.ellipse(cx, floorY + 6 * k, 120 * k, 16 * k, 0, 0, Math.PI * 2); ctx.fill();
    ctx.restore();
    const limb = (x0, y0, x1, y1, wdt, color = LIMB) => {
      ctx.save(); ctx.strokeStyle = color; ctx.lineWidth = wdt; ctx.lineCap = "round";
      ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x1, y1); ctx.stroke(); ctx.restore();
    };
    const dot = (x, y, r, color) => { ctx.fillStyle = color; ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill(); };
    // pernas
    for (const [side, hip, knee] of [[-1, lh, lk], [1, rh, rk]]) {
      const hx = cx + shift + side * 28 * k;
      const kx = hx + side * (6 * k + 16 * k * Math.sin(knee));
      const ky = hipY + thigh * Math.cos(hip * 0.6) * Math.cos(knee * 0.5) + 10 * k * Math.sin(hip);
      const fx = hx + side * 4 * k, fy = floorY - 10 * k;
      limb(hx, hipY, kx, ky, 26 * k); limb(kx, ky, fx, fy, 24 * k);
      dot(kx, ky, 11 * k, JOINT);
      ctx.fillStyle = SHELL_2; roundRect(ctx, fx - 24 * k + side * 6 * k, fy - 5 * k, 48 * k, 15 * k, 8 * k); ctx.fill();
    }
    // tronco
    const tg = ctx.createLinearGradient(tx0, torsoTop, tx1, hipY);
    tg.addColorStop(0, "#fffaf2"); tg.addColorStop(1, SHELL_2);
    ctx.save(); ctx.shadowColor = "rgba(0,0,0,0.35)"; ctx.shadowBlur = 24 * k; ctx.shadowOffsetY = 8 * k;
    ctx.fillStyle = tg; roundRect(ctx, tx0, torsoTop, tx1 - tx0, hipY + 6 * k - torsoTop, 30 * k); ctx.fill(); ctx.restore();
    ctx.fillStyle = "rgba(120,104,88,0.16)"; roundRect(ctx, tx0 + 18 * k, torsoTop + 28 * k, tx1 - tx0 - 36 * k, hipY - torsoTop - 46 * k, 14 * k); ctx.fill();
    // luz do peito (pulsa com a fala)
    const pulse = rig.mode === "speaking" ? 0.55 + 0.45 * rig.talk * 2 : 0.55 + 0.25 * Math.sin(t * 2);
    ctx.save(); ctx.fillStyle = AMBER; ctx.globalAlpha = clamp(pulse, 0.3, 1); ctx.shadowColor = AMBER; ctx.shadowBlur = 18 * k;
    ctx.beginPath(); ctx.arc(cx + shift, torsoTop + 50 * k, 9 * k, 0, Math.PI * 2); ctx.fill(); ctx.restore();
    // braços
    const upper = 54 * k, fore = 46 * k;
    for (const [side, pre] of [[1, "l_"], [-1, "r_"]]) {
      const sh = g(pre + "shoulder"), fwd = g(pre + "shoulder_fwd"), elb = g(pre + "elbow");
      const f = clamp(fwd / 90, 0, 1);
      const short = Math.max(0.35, Math.cos(rad(clamp(fwd, 0, 89) * 0.9)));
      const sx = side > 0 ? tx1 - 6 * k : tx0 + 6 * k, sy = torsoTop + 24 * k;
      const pu = rad(sh);
      const ex = sx + side * upper * short * Math.sin(pu), ey = sy + upper * short * Math.cos(pu);
      const pf = rad(sh + elb * (1 - f) - elb * f);
      const hx = ex + side * fore * short * Math.sin(pf), hy = ey + fore * short * Math.cos(pf);
      dot(sx, sy, 14 * k, JOINT);
      limb(sx, sy, ex, ey, 22 * k); limb(ex, ey, hx, hy, 20 * k);
      dot(ex, ey, 10 * k, JOINT);
      ctx.save(); ctx.fillStyle = "#fffaf2"; ctx.shadowColor = "rgba(0,0,0,0.25)"; ctx.shadowBlur = 6 * k;
      ctx.beginPath(); ctx.arc(hx, hy, 15 * k, 0, Math.PI * 2); ctx.fill(); ctx.restore();
    }
    // cabeça
    const hyaw = g("head_yaw"), hpitch = g("head_pitch"), hroll = g("head_roll");
    const lean = Math.sin(tpitch);
    const hs = 1 + 0.1 * lean;
    const hw = 168 * k * hs * (0.9 + 0.1 * Math.cos(rad(hyaw) * 0.8)), hh = 130 * k * hs;
    const hcx = cx + shift + 26 * k * Math.sin(tyaw) + 8 * k * Math.sin(rad(hyaw));
    const hcy = torsoTop - 12 * k - hh / 2 + 26 * k * lean;
    ctx.fillStyle = JOINT; ctx.fillRect(hcx - 16 * k, hcy + hh / 2 - 10 * k, 32 * k, torsoTop + 6 * k - (hcy + hh / 2 - 10 * k));
    ctx.save();
    ctx.translate(hcx, hcy); ctx.rotate(rad(hroll));
    // antenas/orelhas
    const ears = g("ears");
    for (const side of [-1, 1]) {
      const bx = side * (hw / 2 - 28 * k), by = -hh / 2 + 6 * k;
      const spread = 8 * k + 22 * k * Math.sin(rad(Math.max(0, ears)));
      const droop = 14 * k * Math.sin(rad(Math.max(0, -ears)));
      const tx = bx + side * (spread + droop * 0.6), ty = by - 30 * k * Math.cos(rad(Math.abs(ears)) * 0.8) + droop;
      limb(bx, by, tx, ty, 6 * k, JOINT);
      ctx.save(); ctx.fillStyle = AMBER; ctx.shadowColor = AMBER; ctx.shadowBlur = 14 * k; ctx.beginPath(); ctx.arc(tx, ty, 9 * k, 0, Math.PI * 2); ctx.fill(); ctx.restore();
    }
    const hg = ctx.createLinearGradient(0, -hh / 2, 0, hh / 2);
    hg.addColorStop(0, "#fffbf4"); hg.addColorStop(1, SHELL_2);
    ctx.save(); ctx.shadowColor = "rgba(0,0,0,0.35)"; ctx.shadowBlur = 22 * k; ctx.shadowOffsetY = 6 * k;
    ctx.fillStyle = hg; roundRect(ctx, -hw / 2, -hh / 2, hw, hh, 32 * k); ctx.fill(); ctx.restore();
    // tela do rosto
    const sx0 = -hw / 2 + 12 * k, sy0 = -hh / 2 + 12 * k, sw = hw - 24 * k, sh2 = hh - 26 * k;
    ctx.save();
    roundRect(ctx, sx0, sy0, sw, sh2, 22 * k); ctx.fillStyle = SCREEN; ctx.fill(); ctx.clip();
    const sgl = ctx.createRadialGradient(0, -sh2 * 0.1, 0, 0, 0, sw * 0.7);
    sgl.addColorStop(0, "rgba(245,196,81,0.10)"); sgl.addColorStop(1, "rgba(245,196,81,0)");
    ctx.fillStyle = sgl; ctx.fillRect(sx0, sy0, sw, sh2);
    // o rosto desliza na tela com o giro/inclinação da cabeça
    const fcx = -(hyaw / 60) * sw * 0.09, fcy = sy0 + sh2 * 0.5 + (hpitch / 30) * sh2 * 0.09;
    drawFace(ctx, rig, fcx, fcy - sh2 * 0.02, sw * 0.36, t, { glow: true });
    ctx.fillStyle = "rgba(255,255,255,0.06)"; // reflexo
    ctx.beginPath(); ctx.ellipse(sx0 + 34 * k, sy0 + 16 * k, 28 * k, 7 * k, -0.35, 0, Math.PI * 2); ctx.fill();
    ctx.restore();
    ctx.restore();
  }

  // =================================================================== palco: laço de animação
  class Stage {
    constructor(canvas) {
      this.canvas = canvas; this.ctx = canvas.getContext("2d");
      this.rig = new FaceRig();
      this.view = "face";
      this.compact = false;
      this.pose = {}; this.poseTarget = {};
      this.levelFn = () => 0;
      this.synthTalk = false;
      this.last = now();
      this.running = false;
      this.dust = Array.from({ length: 26 }, () => ({ x: Math.random(), y: Math.random(), r: 0.6 + Math.random() * 1.8, v: 0.004 + Math.random() * 0.012, p: Math.random() * 6 }));
      this.resize = this.resize.bind(this);
      window.addEventListener("resize", this.resize);
      this.resize();
    }
    resize() {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const r = this.canvas.getBoundingClientRect();
      this.W = Math.max(1, r.width); this.H = Math.max(1, r.height);
      this.canvas.width = Math.round(this.W * dpr); this.canvas.height = Math.round(this.H * dpr);
      this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
    setPose(p) { if (p) this.poseTarget = p; }
    start() { if (this.running) return; this.running = true; const loop = () => { if (!this.running) return; this.frame(); requestAnimationFrame(loop); }; requestAnimationFrame(loop); }
    stop() { this.running = false; }
    frame() {
      const t = now(), dt = Math.min(0.05, t - this.last); this.last = t;
      let lv = 0;
      try { lv = this.levelFn() || 0; } catch { lv = 0; }
      if (this.rig.mode === "speaking" && !this.rig.reducedMotion && !window.matchMedia("(prefers-reduced-motion: reduce)").matches && (this.synthTalk || lv < 0.004)) { // sem medir o áudio (alguns navegadores): fala simulada
        lv = 0.25 + 0.3 * Math.abs(Math.sin(t * 11.3) * Math.sin(t * 4.7 + 1.3));
      }
      this.rig.level = clamp(lv * 1.6, 0, 1);
      this.rig.update(dt);
      const kp = 1 - Math.exp(-dt * 10);
      for (const [j, v] of Object.entries(this.poseTarget)) this.pose[j] = lerp(this.pose[j] ?? v, v, kp);
      const { ctx, W, H } = this;
      ctx.clearRect(0, 0, W, H);
      // poeira dourada flutuando (bem sutil)
      ctx.save();
      for (const d of this.dust) {
        d.y -= d.v * dt; if (d.y < -0.05) { d.y = 1.05; d.x = Math.random(); }
        ctx.globalAlpha = 0.12 + 0.12 * Math.sin(t * 0.8 + d.p);
        ctx.fillStyle = "#ffd98a"; ctx.beginPath(); ctx.arc(d.x * W, d.y * H, d.r, 0, Math.PI * 2); ctx.fill();
      }
      ctx.restore();
      if (this.compact) {
        drawFace(ctx, this.rig, W / 2, H * 0.47, Math.min(W * 0.4, H * 0.62), t);
      } else if (this.view === "body") {
        // o robô inteiro entre a barra do topo e as legendas
        const k = Math.min(H * 0.5 / 400, W * 0.86 / 300);
        const floorY = Math.min(H * 0.66, H * 0.12 + 420 * k);
        drawBody(ctx, this.rig, this.pose, W / 2, floorY, k, t);
      } else {
        const U = Math.min(W * 0.36, H * 0.32);
        drawFace(ctx, this.rig, W / 2, H * 0.43, U, t);
      }
    }
  }

  // =================================================================== áudio: medir nível (boca e anel do microfone)
  const Sound = {
    ctx: null,
    ensure() {
      if (!this.ctx) { const C = window.AudioContext || window.webkitAudioContext; if (C) this.ctx = new C(); }
      if (this.ctx && this.ctx.state === "suspended") this.ctx.resume().catch(() => {});
      return this.ctx;
    },
    meter(stream) {
      const ctx = this.ensure();
      if (!ctx || !stream) return () => 0;
      try {
        const src = ctx.createMediaStreamSource(stream);
        const an = ctx.createAnalyser(); an.fftSize = 512; src.connect(an);
        const buf = new Float32Array(an.fftSize);
        return () => { an.getFloatTimeDomainData(buf); let s = 0; for (let i = 0; i < buf.length; i++) s += buf[i] * buf[i]; return Math.sqrt(s / buf.length) * 3.2; };
      } catch { return () => 0; }
    },
    meterElement(audioEl) {
      const ctx = this.ensure();
      if (!ctx) return () => 0;
      try {
        if (!audioEl._bipSource) { audioEl._bipSource = ctx.createMediaElementSource(audioEl); audioEl._bipAn = ctx.createAnalyser(); audioEl._bipAn.fftSize = 512; audioEl._bipSource.connect(audioEl._bipAn); audioEl._bipAn.connect(ctx.destination); }
        const an = audioEl._bipAn, buf = new Float32Array(an.fftSize);
        return () => { an.getFloatTimeDomainData(buf); let s = 0; for (let i = 0; i < buf.length; i++) s += buf[i] * buf[i]; return Math.sqrt(s / buf.length) * 3.2; };
      } catch { return () => 0; }
    },
  };

  // =================================================================== voz natural: OpenAI Realtime por WebRTC (o áudio vai direto do aparelho)
  class RealtimeVoice {
    constructor(app) {
      this.app = app; this.pc = null; this.dc = null; this.mic = null; this.track = null; this.ready = false;
      this.listening = false; this.heard = false; this.responding = false; this.speaking = false;
      this.robotText = ""; this.userText = ""; this.lastActivity = 0; this.noSpeechTimer = null; this.forceTimer = null; this.idleTimer = null;
      this.continuous = prefs.get("continuous", false);
      // gate: com `governed`, o servidor da OpenAI NÃO responde sozinho — o cérebro processa a fala e só então libera a resposta
      this.governed = false; this.gateMs = 1600; this.gateWaiting = false; this.gateTimer = null; this.turnPrepared = false;
    }
    get active() { return !!this.pc; }
    gateArm() {
      this.gateWaiting = true; clearTimeout(this.gateTimer);
      if (this.turnPrepared) { this.gateOpen(); return; }  // a transcrição chegou antes do fim do turno: o cérebro já deixou tudo pronto
      this.gateTimer = setTimeout(() => this.gateOpen(), this.gateMs);  // prazo: o cérebro demorou, a voz responde com o que já sabia
    }
    gateCancel() { this.gateWaiting = false; clearTimeout(this.gateTimer); }
    gateOpen() {
      clearTimeout(this.gateTimer);
      if (!this.gateWaiting) return;
      this.gateWaiting = false;
      if (!this.responding) this.send({ type: "response.create" });
    }
    async connect() {
      this.app.setMode("thinking", "conectando a voz…");
      const sess = await api("/api/voice/session", { body: {} });
      this.governed = !!sess.governed; this.gateMs = Number(sess.gate_budget_ms) || 1600; this.gateWaiting = false; this.turnPrepared = false;
      const pc = new RTCPeerConnection();
      this.pc = pc;
      const audioEl = $("#bip-audio");
      pc.ontrack = (e) => { audioEl.srcObject = e.streams[0]; audioEl.play().catch(() => {}); this.app.stage.levelFn = Sound.meter(e.streams[0]); };
      this.mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      this.track = this.mic.getAudioTracks()[0];
      this.track.enabled = false;
      pc.addTrack(this.track, this.mic);
      this.micLevel = Sound.meter(this.mic);
      const dc = pc.createDataChannel("oai-events");
      this.dc = dc;
      dc.onmessage = (e) => { try { this.onEvent(JSON.parse(e.data)); } catch (err) { console.warn(err); } };
      const opened = new Promise((res) => { dc.onopen = res; });
      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      const r = await fetch(sess.calls_url, { method: "POST", body: offer.sdp, headers: { Authorization: `Bearer ${sess.client_secret}`, "Content-Type": "application/sdp" } });
      if (!r.ok) throw new Error(`a OpenAI recusou a chamada (${r.status})`);
      await pc.setRemoteDescription({ type: "answer", sdp: await r.text() });
      await Promise.race([opened, sleep(10000).then(() => { throw new Error("a voz não respondeu a tempo"); })]);
      pc.onconnectionstatechange = () => {
        if (["failed", "disconnected", "closed"].includes(pc.connectionState) && this.pc === pc) {
          this.close(); this.app.setMode("idle"); this.app.hint("a voz caiu — toque para falar de novo");
        }
      };
      this.ready = true;
      this.touch();
    }
    touch() {
      this.lastActivity = Date.now();
      clearTimeout(this.idleTimer);
      // sessão parada por 3 min fecha sozinha (economia); o próximo toque reabre em ~1 s
      this.idleTimer = setTimeout(() => { if (!this.listening && !this.speaking && !this.responding && !this.continuous) this.close(); }, 180000);
    }
    async listen() {
      if (!this.ready) await this.connect();
      this.listening = true; this.heard = false; this.userText = "";
      this.track.enabled = true;
      this.app.setMode("listening");
      this.app.captionUser("", false);
      this.app.reportState("listening");
      clearTimeout(this.noSpeechTimer);
      this.noSpeechTimer = setTimeout(() => {
        if (this.listening && !this.heard && !this.continuous) { this.track.enabled = false; this.listening = false; this.app.setMode("idle"); this.app.hint("não ouvi nada — toque e fale"); this.app.reportState("idle"); }
      }, 9000);
      this.touch();
    }
    stopListening() {
      // a pessoa tocou para terminar: o microfone fecha; se ela falou, o servidor fecha o turno (ou forçamos)
      if (!this.track) return;
      if (!this.continuous) this.track.enabled = false;
      this.listening = false;
      clearTimeout(this.noSpeechTimer);
      if (this.heard) {
        this.app.setMode("thinking");
        clearTimeout(this.forceTimer);
        this.forceTimer = setTimeout(() => { if (!this.responding) { this.send({ type: "input_audio_buffer.commit" }); if (this.governed) this.gateArm(); else this.send({ type: "response.create" }); } }, 2200);
      } else { this.app.setMode("idle"); this.app.reportState("idle"); }
    }
    interrupt() {
      this.send({ type: "response.cancel" });
      this.send({ type: "output_audio_buffer.clear" });
      this.speaking = false; this.responding = false;
      this.app.reportState("listening");
    }
    async sendText(text) {
      this.send({ type: "conversation.item.create", item: { type: "message", role: "user", content: [{ type: "input_text", text }] } });
      this.app.setMode("thinking");
      if (this.governed) await Promise.race([this.userTurn(text), sleep(this.gateMs)]);  // o cérebro processa a fala antes de a voz responder
      else this.userTurn(text);
      this.send({ type: "response.create" });
      this.touch();
    }
    setContinuous(on) { this.continuous = on; prefs.set("continuous", on); if (this.track) this.track.enabled = on || this.listening; }
    send(obj) { if (this.dc && this.dc.readyState === "open") this.dc.send(JSON.stringify(obj)); }
    close() {
      clearTimeout(this.noSpeechTimer); clearTimeout(this.forceTimer); clearTimeout(this.idleTimer);
      try { if (this.pc) this.pc.close(); } catch { /* já fechada */ }
      if (this.mic) this.mic.getTracks().forEach((t) => t.stop());
      this.pc = null; this.dc = null; this.mic = null; this.track = null; this.ready = false;
      this.listening = this.speaking = this.responding = false;
      this.app.stage.levelFn = () => 0;
      this.app.reportState("idle");
      this.app.refreshMicSession();
    }
    async userTurn(text) {
      try {
        const out = await api("/api/voice/event", { body: { role: "user", text } });
        if (out && out.speaker) this.app.setSpeaker(out.speaker);
        if (out && out.instructions) this.send({ type: "session.update", session: { type: "realtime", instructions: out.instructions } });
        if (out && out.felt && out.felt.length) this.app.felt(out.felt);
      } catch (e) { console.warn("evento de fala", e); }
    }
    async onEvent(ev) {
      const t = ev.type;
      this.touch();
      if (t === "input_audio_buffer.speech_started") {
        this.gateCancel(); this.turnPrepared = false;  // a pessoa continuou falando: o turno ainda não acabou
        this.heard = true; clearTimeout(this.noSpeechTimer);
        if (this.speaking || this.responding) { this.speaking = false; this.app.stage.rig.talk = 0; }
        this.listening = true;
        this.app.setMode("listening");
        this.app.captionUser("…", false);
      } else if (t === "input_audio_buffer.speech_stopped") {
        if (!this.continuous && this.track) this.track.enabled = false;
        this.listening = false;
        this.app.setMode("thinking");
        this.app.reportState("thinking");
        if (this.governed) this.gateArm();
      } else if (t === "conversation.item.input_audio_transcription.delta") {
        this.userText += ev.delta || "";
        this.app.captionUser(this.userText, false);
      } else if (t === "conversation.item.input_audio_transcription.completed") {
        const text = (ev.transcript || this.userText || "").trim();
        this.userText = "";
        if (text) { this.app.captionUser(text, true); this.app.pushHistory("user", text, this.app.personName()); }
        if (this.governed) { if (text) await this.userTurn(text); this.turnPrepared = true; this.gateOpen(); }
        else if (text) this.userTurn(text);
      } else if (t === "response.created") {
        this.responding = true; this.robotText = "";
        clearTimeout(this.forceTimer);
      } else if (t === "response.output_audio_transcript.delta") {
        this.robotText += ev.delta || "";
        this.app.captionBip(this.robotText);
        const e = guessEmotion(this.robotText);
        if (e) this.app.setEmotion(e);
      } else if (t === "output_audio_buffer.started") {
        this.speaking = true; this.app.setMode("speaking"); this.app.reportState("speaking");
      } else if (t === "output_audio_buffer.stopped" || t === "output_audio_buffer.cleared") {
        this.speaking = false;
        if (this.continuous) this.app.setMode("listening"); else if (!this.listening) this.app.setMode("idle");
        this.app.reportState(this.continuous ? "listening" : "idle");
      } else if (t === "response.output_audio_transcript.done") {
        const text = (ev.transcript || this.robotText || "").trim();
        if (text) {
          this.app.captionBip(text);
          this.app.pushHistory("robot", text);
          api("/api/voice/event", { body: { role: "robot", text } }).then((r) => { if (r && r.emotion) this.app.setEmotion(r.expression || r.emotion, true); }).catch(() => {});
        }
      } else if (t === "response.function_call_arguments.done") {
        let args = {};
        try { args = JSON.parse(ev.arguments || "{}"); } catch { args = {}; }
        if (ev.name === "olhar") this.app.setMode("thinking", "olhando…");
        let out;
        try { out = await api("/api/voice/tool", { body: { name: ev.name, arguments: args } }); } catch (e) { out = { result: `erro: ${e.message}` }; }
        this.send({ type: "conversation.item.create", item: { type: "function_call_output", call_id: ev.call_id, output: String(out.result) } });
        if (out.instructions) this.send({ type: "session.update", session: { type: "realtime", instructions: out.instructions } });
        if (ev.name !== "gesto") this.send({ type: "response.create" });
        if (window.BipVisuals) { if (out.visual) window.BipVisuals.show(out.visual); else if (ev.name === "fechar_visual") window.BipVisuals.close(); }
        this.app.toolUsed(ev.name, out.result);
      } else if (t === "response.done") {
        this.responding = false;
        const st = ev.response && ev.response.status;
        if (st === "failed") { const msg = ev.response.status_details && ev.response.status_details.error && ev.response.status_details.error.message; if (msg) toast(`voz: ${msg}`, "err"); }
        setTimeout(() => { if (!this.speaking && !this.responding && !this.listening) { this.app.setMode(this.continuous ? "listening" : "idle"); this.app.reportState(this.continuous ? "listening" : "idle"); } }, 900);
      } else if (t === "error") {
        const msg = (ev.error && ev.error.message) || "erro";
        if (!/cancel|no active response|buffer.*empty|too small/i.test(msg)) toast(`voz: ${msg}`, "err");
      }
    }
  }

  // =================================================================== voz local: o notebook transcreve (Whisper) e responde (cérebro local)
  function encodeWav(samples, rate) {
    const buf = new ArrayBuffer(44 + samples.length * 2), v = new DataView(buf);
    const w = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
    w(0, "RIFF"); v.setUint32(4, 36 + samples.length * 2, true); w(8, "WAVE"); w(12, "fmt "); v.setUint32(16, 16, true);
    v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
    w(36, "data"); v.setUint32(40, samples.length * 2, true);
    for (let i = 0; i < samples.length; i++) v.setInt16(44 + i * 2, clamp(samples[i], -1, 1) * 0x7fff, true);
    return new Blob([buf], { type: "audio/wav" });
  }
  function downsample(chunks, from, to) {
    const len = chunks.reduce((a, c) => a + c.length, 0), all = new Float32Array(len);
    let o = 0; for (const c of chunks) { all.set(c, o); o += c.length; }
    if (from === to) return all;
    const ratio = from / to, out = new Float32Array(Math.floor(len / ratio));
    for (let i = 0; i < out.length; i++) { const s = Math.floor(i * ratio), e = Math.min(len, Math.floor((i + 1) * ratio)); let acc = 0; for (let j = s; j < e; j++) acc += all[j]; out[i] = acc / Math.max(1, e - s); }
    return out;
  }

  class LocalVoice {
    constructor(app) { this.app = app; this.recording = false; this.stream = null; this.proc = null; this.chunks = []; this.rec = null; }
    get active() { return this.recording; }
    async listen() {
      const hello = this.app.hello;
      if (!hello.voice.stt) return this.listenBrowser();
      const ctx = Sound.ensure();
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      const src = ctx.createMediaStreamSource(this.stream);
      const proc = ctx.createScriptProcessor(4096, 1, 1);
      this.proc = proc; this.chunks = []; this.recording = true;
      let spoke = false, silentSince = 0, floor = 0.01, level = 0;
      const t0 = Date.now();
      this.app.stage.levelFn = () => level;
      this.app.setMode("listening"); this.app.captionUser("", false); this.app.reportState("listening");
      proc.onaudioprocess = (e) => {
        if (!this.recording) return;
        const x = e.inputBuffer.getChannelData(0);
        this.chunks.push(new Float32Array(x));
        let s = 0; for (let i = 0; i < x.length; i++) s += x[i] * x[i];
        const rms = Math.sqrt(s / x.length);
        level = rms * 4;
        if (!spoke) floor = floor * 0.95 + rms * 0.05;
        const thr = Math.max(0.018, floor * 2.6);
        const t = Date.now();
        if (rms > thr) { spoke = true; silentSince = 0; } else if (spoke && !silentSince) silentSince = t;
        if ((spoke && silentSince && t - silentSince > 1100) || t - t0 > 15000 || (!spoke && t - t0 > 8000)) this.finish(spoke, ctx.sampleRate);
      };
      src.connect(proc); proc.connect(ctx.destination);
    }
    stop() { if (this.recording) this.finish(true, Sound.ctx ? Sound.ctx.sampleRate : 48000); if (this.rec) { try { this.rec.stop(); } catch { /* */ } } }
    async finish(spoke, rate) {
      if (!this.recording) return;
      this.recording = false;
      try { this.proc.disconnect(); } catch { /* */ }
      this.stream.getTracks().forEach((t) => t.stop());
      this.app.stage.levelFn = () => 0;
      if (!spoke) { this.app.setMode("idle"); this.app.hint("não ouvi nada — toque e fale"); this.app.reportState("idle"); return; }
      this.app.setMode("thinking", "entendendo…");
      const wav = encodeWav(downsample(this.chunks, rate, 16000), 16000);
      this.chunks = [];
      try {
        const r = await api("/api/hear", { raw: wav, type: "audio/wav" });
        const text = (r.text || "").trim();
        if (!text) { this.app.setMode("idle"); this.app.hint("não entendi — pode repetir?"); return; }
        await this.app.talk(text);
      } catch (e) { this.app.setMode("idle"); toast(e.message, "err"); }
    }
    listenBrowser() { // sem Whisper no notebook: reconhecimento do próprio navegador (Safari/Chrome)
      const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SR) { toast("este navegador não reconhece fala — digite a mensagem", "err"); this.app.openType(); return; }
      const r = new SR(); r.lang = "pt-BR"; r.interimResults = true; r.continuous = false;
      this.rec = r; this.recording = true;
      let final = "";
      this.app.setMode("listening"); this.app.reportState("listening");
      r.onresult = (e) => { let txt = ""; for (const res of e.results) txt += res[0].transcript; this.app.captionUser(txt, false); if (e.results[e.results.length - 1].isFinal) final = txt; };
      r.onerror = (e) => { if (e.error !== "aborted" && e.error !== "no-speech") toast(`microfone: ${e.error}`, "err"); };
      r.onend = () => { this.recording = false; this.rec = null; if (final.trim()) this.app.talk(final.trim()); else { this.app.setMode("idle"); this.app.hint("não ouvi nada — toque e fale"); } };
      r.start();
    }
  }

  // =================================================================== a câmera deste aparelho: o Bip vê quem está falando
  // Quadros pequenos (360 px, ~1,4 por segundo) vão para o notebook, que reconhece o rosto na hora e não guarda a imagem.
  // Emprestada ("olhos do Bip"), a câmera também alimenta a percepção do robô (quadros maiores; pode ser a traseira).
  class Camera {
    constructor(app) {
      this.app = app; this.stream = null; this.timer = null; this.busy = false; this.video = null;
      this.facing = "user"; this.borrow = false; this.wanted = prefs.get("camera", true);
      this.canvas = document.createElement("canvas"); this.c2 = this.canvas.getContext("2d");
      document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "hidden") this.pause();
        else if (this.wanted && prefs.get("camera.ok", false) && !this.stream && this.allowed()) this.start().catch(() => {});
      });
    }
    get active() { return !!this.stream; }
    allowed() { return this.app.micReady() && this.app.hello && this.app.hello.camera === "aparelho"; }
    async start() {
      if (this.stream || !this.allowed()) return;
      this.stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: this.facing, width: { ideal: 640 }, height: { ideal: 480 } }, audio: false });
      prefs.set("camera.ok", true);
      if (!this.video) { this.video = el("video", { autoplay: true, playsinline: true, muted: true }); this.video.muted = true; }
      this.video.srcObject = this.stream; await this.video.play().catch(() => {});
      this.app.mirrorOn(this.video, this.facing);
      clearInterval(this.timer);
      this.timer = setInterval(() => this.tick(), 700);
      setTimeout(() => this.tick(), 250);
    }
    tick() {
      const v = this.video;
      if (this.busy || !v || !v.videoWidth || document.visibilityState !== "visible") return;
      const side = this.borrow ? 640 : 360;
      const k = Math.min(1, side / Math.max(v.videoWidth, v.videoHeight));
      this.canvas.width = Math.round(v.videoWidth * k); this.canvas.height = Math.round(v.videoHeight * k);
      this.c2.drawImage(v, 0, 0, this.canvas.width, this.canvas.height);
      this.busy = true;
      this.canvas.toBlob((b) => {
        if (!b) { this.busy = false; return; }
        fetch(`/api/home/see?ident=${this.facing === "user" ? 1 : 0}&olhos=${this.borrow ? 1 : 0}`, { method: "POST", body: b, headers: { "Content-Type": "image/jpeg" }, credentials: "same-origin" })
          .then((r) => (r.ok ? r.json() : null)).then((d) => { if (d) this.app.onSight(d); })
          .catch(() => {}).finally(() => { this.busy = false; });
      }, "image/jpeg", 0.72);
    }
    pause() {
      clearInterval(this.timer); this.timer = null;
      if (this.stream) this.stream.getTracks().forEach((t) => t.stop());
      this.stream = null;
      this.app.mirrorOff();
    }
    stop() { this.pause(); fetch("/api/home/see", { method: "DELETE", credentials: "same-origin" }).catch(() => {}); }
    async setWanted(on) { this.wanted = on; prefs.set("camera", on); if (on) await this.start(); else this.stop(); }
    async setBorrow(on) {
      this.borrow = on;
      const facing = on ? prefs.get("eyes.facing", "user") : "user";
      if (facing !== this.facing) { this.facing = facing; if (this.stream) { this.pause(); await this.start(); } }
      else if (on && !this.stream) await this.start();
      if (!on) fetch("/api/vision/frame", { method: "DELETE", credentials: "same-origin" }).catch(() => {});
    }
    async flip() {
      this.facing = this.facing === "user" ? "environment" : "user";
      if (this.borrow) prefs.set("eyes.facing", this.facing);
      if (this.stream) { this.pause(); await this.start(); }
    }
  }

  // =================================================================== eventos ao vivo (SSE)
  class Live {
    constructor(app) { this.app = app; this.es = null; this.retry = 0; }
    connect() {
      if (this.es) this.es.close();
      const es = new EventSource("/api/events", { withCredentials: true });
      this.es = es;
      es.onopen = () => { this.retry = 0; document.body.classList.remove("offline"); };
      es.onerror = () => { document.body.classList.add("offline"); if (es.readyState === 2) setTimeout(() => this.connect(), Math.min(15000, 1000 * 2 ** this.retry++)); };
      const on = (kind, fn) => es.addEventListener(kind, (e) => { try { fn(JSON.parse(e.data).data || {}); } catch (err) { console.warn(err); } });
      on("body", (d) => { if (d.kind === "pose") this.app.bodyTelemetry(d); else if (d.kind === "toque") this.app.touched(d); });
      on("reply", (d) => this.app.remoteReply(d));
      on("transcript", (d) => this.app.remoteTranscript(d));
      on("presence", () => this.app.refreshNow());
      on("voice_state", (d) => this.app.remoteVoiceState(d));
      on("home", (d) => this.app.homeEvent(d));
      on("selfcode", (d) => { if (d.kind === "restart" && d.ok) this.app.restarting(); });
      on("scene", () => this.app.refreshNow());
      on("mostrar", (d) => this.app.showCard(d));
      on("anuncio", (d) => this.app.announce(d));
      // visual vindo da voz do notebook: só aparece na tela do próprio notebook (a voz do aparelho já recebe o visual na resposta da ferramenta)
      on("visual", (d) => { if (!window.BipVisuals) return; if (d.close) window.BipVisuals.close(); else if (/^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname) && d.spec) window.BipVisuals.show(d.spec); });
    }
  }

  // =================================================================== o app
  const STATUS = { idle: "pronto", listening: "ouvindo…", thinking: "pensando…", speaking: "falando" };
  const App = {
    hello: null, stage: null, mode: "idle", rt: null, local: null, camera: null, live: null, sight: null, speaker: null, faceLook: null,
    history: [], pendingTalk: null, emotionLockUntil: 0, capTimer: null, hintTimer: null, chromeTimer: null, nowTimer: null,
    wakeLock: null, installPrompt: null, ttsAudio: null, sheet: null,

    // ---------------------------------------------------------------- início
    async boot() {
      window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); this.installPrompt = e; });
      if ("serviceWorker" in navigator && window.isSecureContext) navigator.serviceWorker.register("/sw.js").catch(() => {});
      try { this.hello = await api("/api/home/hello"); }
      catch (e) { this.renderOffline(e.message); return; }
      const qs = new URLSearchParams(location.search);
      if (qs.get("so-dono")) setTimeout(() => toast(`o painel completo abre no notebook — ou num aparelho do ${this.hello.owner} em que o ${this.hello.robot} já o viu pela câmera`, "", 5200), 600);
      const first = !prefs.get("welcomed", false);
      prefs.set("welcomed", true);
      this.renderMain(first);
      if (qs.toString()) history.replaceState(null, "", "/");
    },
    reloadOnce() { if (!sessionStorage.getItem("bip.reloaded")) { try { sessionStorage.setItem("bip.reloaded", "1"); } catch { /* */ } location.reload(); } },
    async refreshHello() {
      try { this.hello = await api("/api/home/hello"); if (this.hello.sight) this.onSight(this.hello.sight); if (this.sheet && this.sheet.kind === "menu") this.sheet.refresh(); } catch { /* */ }
    },
    renderOffline(msg) {
      document.body.className = "screen-pair";
      const app = $("#app");
      app.replaceChildren(el("div", { class: "pair" }, el("div", { class: "pair-card" },
        el("div", { class: "boot-eyes", style: { opacity: ".5" } }, el("i"), el("i")),
        el("h1", {}, "Não achei o Bip"), el("p", {}, "O notebook do Bip está ligado e na mesma rede Wi‑Fi?"), el("p", { class: "note" }, msg),
        el("button", { class: "btn primary", onclick: () => location.reload() }, "Tentar de novo"))));
    },
    teardown() {
      if (this.rt) this.rt.close();
      if (this.camera) this.camera.pause();
      if (this.live && this.live.es) this.live.es.close();
      if (this.stage) this.stage.stop();
      clearInterval(this.nowTimer);
    },

    // ---------------------------------------------------------------- tela principal
    renderMain(first = false) {
      const h = this.hello;
      document.body.className = "screen-main mode-idle";
      const canvas = el("canvas");
      const stage = el("div", { class: "stage" }, el("div", { class: "aura" }), canvas);
      const status = el("span", { class: "pill status" }, el("i"), el("span", {}, "pronto"));
      const people = el("div", { class: "people" });
      const devicesBtn = h.owner_access && h.home ? el("button", { class: "icon-btn", html: ICON.devices, title: "aparelhos da casa", onclick: () => this.openDevices() }) : null;
      const mirrorName = el("span", { class: "tag" });
      const mirror = el("div", { class: "mirror", title: `o ${h.robot} vê quem está falando por esta câmera` }, el("div", { class: "cam" }), mirrorName);
      mirror.addEventListener("click", (e) => { e.stopPropagation(); if (this.camera.borrow) this.camera.flip(); else this.hint(`o ${h.robot} usa a câmera para saber quem está falando — nada é gravado`, 4200); });
      const top = el("div", { class: "top" }, el("div", { class: "brand" }, el("span", { class: "name" }, h.robot), status), el("div", { class: "spacer" }), people, devicesBtn,
        el("button", { class: "icon-btn", html: ICON.menu, title: "ajustes", onclick: () => this.openMenu() }));
      const capUser = el("div", { class: "cap-user" }), capBip = el("div", { class: "cap-bip" }), capHint = el("div", { class: "cap-hint" });
      const captions = el("div", { class: "captions" }, capUser, capBip, capHint);
      const mic = el("button", { class: "mic", "aria-label": "falar com o Bip" }, el("span", { class: "ripple" }), el("span", { class: "ring" }), el("span", { class: "level" }), el("span", { html: ICON.mic }));
      const camBtn = el("button", { class: "icon-btn", html: ICON.eye, title: `o ${h.robot} te vê (câmera)`, onclick: () => this.toggleCamera() });
      const dock = el("div", { class: "dock" },
        el("button", { class: "icon-btn", html: ICON.chat, title: "conversa", onclick: () => this.openHistory() }),
        el("button", { class: "icon-btn", html: ICON.keyboard, title: "escrever", onclick: () => this.openType() }),
        mic, camBtn,
        el("button", { class: "icon-btn", html: prefs.get("view", "face") === "body" ? ICON.face : ICON.body, title: "rosto / corpo", onclick: (e) => this.toggleView(e.currentTarget) }));
      const input = el("input", { placeholder: `mensagem para o ${h.robot}…`, enterkeyhint: "send" });
      const typebar = el("div", { class: "typebar" }, input, el("button", { class: "send", html: ICON.send, onclick: () => this.sendTyped() }));
      input.addEventListener("keydown", (e) => { if (e.key === "Enter") this.sendTyped(); if (e.key === "Escape") this.closeType(); });
      input.addEventListener("blur", () => setTimeout(() => { if (!input.value.trim()) this.closeType(); }, 150));
      $("#app").replaceChildren(stage, top, mirror, captions, dock, typebar);
      this.ui = { status, people, capUser, capBip, capHint, mic, camBtn, mirror, mirrorName, typebar, input, top, dock };
      this.stage = new Stage(canvas);
      this.stage.view = prefs.get("view", "face");
      this.stage.rig.reducedMotion = prefs.get("reduceMotion", false);
      this.stage.start();
      this.rt = new RealtimeVoice(this);
      this.local = new LocalVoice(this);
      this.camera = new Camera(this);
      this.ttsAudio = new Audio(); this.ttsAudio.setAttribute("playsinline", ""); this.ttsAudio.preload = "auto";
      mic.addEventListener("click", () => this.onMic());
      // toques no palco: duplo = rosto/corpo; no modo vitrine, um toque mostra os controles
      let lastTap = 0;
      stage.addEventListener("click", () => {
        const t = Date.now();
        if (t - lastTap < 320) { this.toggleView(); lastTap = 0; return; }
        lastTap = t;
        if (document.body.classList.contains("kiosk")) this.showChrome();
      });
      document.addEventListener("keydown", (e) => { if (e.code === "Space" && document.activeElement === document.body) { e.preventDefault(); this.onMic(); } });
      document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible" && document.body.classList.contains("kiosk")) this.keepAwake(true); });
      if (prefs.get("kiosk", false)) this.setKiosk(true);
      this.live = new Live(this);
      this.live.connect();
      this.refreshNow();
      this.nowTimer = setInterval(() => this.refreshNow(), 8000);
      this.securityBanner();
      if (h.sight) this.onSight(h.sight);
      const who = h.person && h.person.name;
      this.hint(first ? `Oi${who ? ", " + who : ""}! Eu sou o ${h.robot}. Toque no botão e fale comigo.` : (who ? `oi, ${who}! toque e fale` : (this.micReady() ? "toque e fale" : "toque para conversar")), first ? 6500 : 4000);
      if (first) { this.stage.rig.setEmotion("animado"); this.emotionLockUntil = Date.now() + 5000; }
      if (h.camera !== "aparelho") this.ui.camBtn.classList.add("hidden");
      else this.ui.people.classList.add("hidden");
      if (this.camera.allowed() && this.camera.wanted) {
        if (prefs.get("camera.ok", false)) this.camera.start().catch(() => prefs.set("camera.ok", false));
        else setTimeout(() => this.cameraInvite(), first ? 2600 : 900);
      }
    },
    cameraInvite() {
      if ($(".invite") || this.camera.active || !this.camera.allowed()) return;
      const h = this.hello;
      const close = () => { box.classList.remove("open"); setTimeout(() => box.remove(), 500); };
      const box = el("div", { class: "invite" }, el("div", { class: "peek" }, el("i"), el("i")),
        el("b", {}, `Deixa o ${h.robot} te ver?`),
        el("p", {}, `Assim ele sabe quem está falando por este aparelho. A câmera só mostra o rosto ao ${h.robot} no notebook da casa — nada é gravado.`),
        el("div", { class: "acts" },
          el("button", { class: "btn sm", onclick: () => { close(); this.camera.setWanted(false); this.hint("tudo bem — dá para ligar no olho, embaixo", 4000); } }, "Agora não"),
          el("button", { class: "btn sm primary", onclick: async () => { close(); try { await this.camera.setWanted(true); } catch (e) { this.cameraError(e); } } }, "Pode ver")));
      $("#app").append(box);
      requestAnimationFrame(() => box.classList.add("open"));
    },
    cameraError(e) {
      prefs.set("camera.ok", false);
      toast(e && e.name === "NotAllowedError" ? "a câmera foi bloqueada — libere nos ajustes do navegador" : e && e.name === "NotFoundError" ? "nenhuma câmera neste aparelho" : (e && e.message) || String(e), "err", 5000);
    },
    async toggleCamera() {
      if (!this.micReady()) { this.openSecure(); return; }
      if (this.camera.active) { await this.camera.setWanted(false); this.hint(`câmera desligada — o ${this.hello.robot} vai se guiar pelo aparelho e pela voz`, 4200); return; }
      try { await this.camera.setWanted(true); this.hint(`o ${this.hello.robot} está te vendo 👀`, 2600); } catch (e) { this.cameraError(e); }
    },
    mirrorOn(video, facing) {
      if (!this.ui) return;
      const m = this.ui.mirror;
      m.firstChild.replaceChildren(video);
      m.classList.toggle("back", facing !== "user");
      m.classList.add("on");
      this.ui.camBtn.classList.add("on");
    },
    mirrorOff() {
      if (!this.ui) return;
      this.ui.mirror.classList.remove("on", "known", "unknown");
      this.ui.camBtn.classList.remove("on");
      this.ui.mirrorName.textContent = "";
      this.faceLook = null;
    },
    setSpeaker(name) { this.speaker = name && name !== "alguém" ? name : null; },
    onSight(d) {
      if (!d) return;
      this.sight = d;
      if (d.speaker) this.speaker = d.speaker.name; else if (d.unknown) this.speaker = null;
      if (d.device && this.hello) this.hello.device = d.device;
      if (!this.ui) return;
      const s = d.sees, m = this.ui.mirror;
      const known = !!(s && s.id), unknown = !!(s && s.unknown);
      m.classList.toggle("known", known); m.classList.toggle("unknown", unknown);
      this.ui.mirrorName.textContent = known ? s.name : unknown ? "quem é você?" : (this.camera && this.camera.borrow ? "olhos do Bip" : "");
      // os olhos do Bip seguem o rosto na frente do aparelho
      if (d.face && this.camera && this.camera.facing === "user") {
        this.faceLook = { x: clamp((0.5 - d.face.x) * 2.2, -1, 1), y: clamp((d.face.y - 0.42) * 2, -1, 1), t: Date.now() };
        this.stage.rig.look = [this.faceLook.x * 38 / 0.8, -this.faceLook.y * 24 / 0.6];
      } else if (this.faceLook && Date.now() - this.faceLook.t > 2500) { this.faceLook = null; this.stage.rig.look = null; }
      if (known && s.id !== this._greeted) {
        this._greeted = s.id;
        m.classList.remove("hello"); void m.offsetWidth; m.classList.add("hello");
        if (this.mode === "idle" && Date.now() > this.emotionLockUntil) { this.stage.rig.setEmotion("feliz"); this.emotionLockUntil = Date.now() + 2500; }
        if (this._seenOnce) this.hint(`oi, ${s.name}! 👋`, 2600);
        this._seenOnce = true;
      }
      if (!known) this._greeted = unknown ? "?" : this._greeted;
    },
    micReady() { return !!(window.isSecureContext && navigator.mediaDevices && navigator.mediaDevices.getUserMedia); },
    voiceMode() { const p = prefs.get("voice", "auto"); if (p === "local") return "local"; if (p === "realtime" && this.hello.voice.realtime) return "realtime"; return this.hello.voice.realtime ? "realtime" : "local"; },
    personName() { return this.speaker || (this.hello.person && this.hello.person.name) || "você"; },

    securityBanner() {
      const h = this.hello;
      $(".banner") && $(".banner").remove();
      if (this.micReady()) return;
      const msg = h.https_enabled ? [el("div", {}, el("b", {}, "Voz desligada neste aparelho. "), "O microfone só funciona na conexão segura.")] : [el("div", {}, el("b", {}, "Voz indisponível. "), "Converse por texto (o notebook está sem HTTPS).")];
      const b = el("div", { class: "banner" }, el("span", { html: ICON.shield, style: { color: "var(--amber)", width: "22px", flex: "none" } }), ...msg,
        h.https_enabled ? el("button", { class: "btn sm primary", onclick: () => this.openSecure() }, "Ativar") : null);
      $("#app").append(b);
    },
    // (o resto do app usa el(), que já ignora nulos)

    // ---------------------------------------------------------------- estados
    setMode(mode, label) {
      this.mode = mode;
      document.body.classList.remove("mode-idle", "mode-listening", "mode-thinking", "mode-speaking");
      document.body.classList.add(`mode-${mode}`);
      if (this.stage) this.stage.rig.setMode(mode);
      if (this.ui) {
        this.ui.status.lastChild.textContent = label || STATUS[mode] || mode;
        this.ui.mic.lastChild.innerHTML = mode === "listening" || mode === "speaking" ? ICON.stop : ICON.mic;
        this.refreshMicSession();
      }
      if (mode !== "speaking" && this.stage) this.stage.synthTalk = false;
    },
    refreshMicSession() { if (this.ui) this.ui.mic.classList.toggle("session", !!(this.rt && this.rt.active)); },
    setEmotion(e, confirm = false) {
      if (!e || !this.stage) return;
      this.stage.rig.setEmotion(visualExpression(e, this.hello && this.hello.visual_mode));
      this.emotionLockUntil = Date.now() + (confirm ? 9000 : 6000);
    },
    reportState(mode) {
      if (this._lastReport === mode && mode !== "speaking") return;
      this._lastReport = mode;
      clearInterval(this._beat); clearInterval(this._levelBeat);
      const send = () => fetch("/api/voice/state", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode }) }).catch(() => {});
      send();
      if (mode === "speaking") {
        this._beat = setInterval(send, 5000); // o corpo continua "falando" enquanto a voz toca
        // o volume medido da voz vai para a boca do rosto de verdade (a tela do ESP32); sem medida, ela fala sozinha
        let lastSent = -1, lastAt = 0, busy = false;
        this._levelBeat = setInterval(() => {
          let lv = 0;
          try { lv = this.stage && !this.stage.synthTalk ? this.stage.levelFn() || 0 : 0; } catch { lv = 0; }
          if (lv < 0.004 || busy) return;
          lv = clamp(lv * 1.6, 0, 1);
          const t = Date.now();
          if (Math.abs(lv - lastSent) < 0.05 && t - lastAt < 400) return;
          lastSent = lv; lastAt = t; busy = true;
          fetch("/api/voice/level", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ level: Math.round(lv * 100) / 100 }) })
            .catch(() => {}).finally(() => { busy = false; });
        }, 100);
      }
    },
    captionUser(text, final) {
      const c = this.ui && this.ui.capUser; if (!c) return;
      c.replaceChildren(el("b", {}, this.personName() === "você" ? "Você" : this.personName()), text || "…");
      c.classList.toggle("show", !!text || !final);
      this.ui.capHint.classList.remove("show");
      this.scheduleCaptionHide();
    },
    captionBip(text) {
      const c = this.ui && this.ui.capBip; if (!c) return;
      c.textContent = text; c.classList.toggle("show", !!text);
      this.ui.capHint.classList.remove("show");
      this.scheduleCaptionHide();
    },
    scheduleCaptionHide() {
      clearTimeout(this.capTimer);
      this.capTimer = setTimeout(() => { if (this.mode === "idle" && this.ui) { this.ui.capUser.classList.remove("show"); this.ui.capBip.classList.remove("show"); } }, 14000);
    },
    hint(text, ms = 4000) {
      if (!this.ui) return;
      this.ui.capHint.textContent = text; this.ui.capHint.classList.add("show");
      clearTimeout(this.hintTimer); this.hintTimer = setTimeout(() => this.ui && this.ui.capHint.classList.remove("show"), ms);
    },
    pushHistory(role, text, who) {
      this.history.push({ role, text, who, ts: Date.now() });
      if (this.history.length > 200) this.history.shift();
      if (this.sheet && this.sheet.kind === "history") this.sheet.refresh();
    },
    felt(list) { const top = list[0]; if (top && top.note) this.hint(`💭 ${top.note}`, 3500); },
    toolUsed(name) { if (name === "olhar") this.setMode("thinking"); if (name === "este_aparelho" || name === "apresentar") this.refreshHello(); },

    // ---------------------------------------------------------------- falar
    async onMic() {
      Sound.ensure(); // iOS: o áudio só destrava num toque
      if (!this.micReady()) { this.openSecure(); return; }
      try {
        if (this.voiceMode() === "realtime") {
          const v = this.rt;
          if (v.speaking || (v.responding && this.mode === "speaking")) { v.interrupt(); await v.listen(); return; }
          if (v.listening) { v.stopListening(); return; }
          if (this.mode === "thinking" && v.active) return;
          await v.listen();
        } else {
          if (this.local.active) { this.local.stop(); return; }
          if (this.mode === "speaking") this.stopSpeech();
          if (this.mode === "thinking") return;
          await this.local.listen();
        }
      } catch (e) {
        this.setMode("idle");
        if (e && (e.name === "NotAllowedError" || e.name === "SecurityError")) toast("o microfone foi bloqueado — libere nos ajustes do navegador", "err", 5000);
        else if (e && e.name === "NotFoundError") toast("nenhum microfone encontrado", "err");
        else {
          toast(e.message || String(e), "err", 5000);
          if (this.voiceMode() === "realtime" && this.rt) { this.rt.close(); if (this.hello.voice.stt || window.SpeechRecognition || window.webkitSpeechRecognition) this.hint("usando a voz local por enquanto", 4000); }
        }
      }
    },
    async talk(text) {
      this.captionUser(text, true);
      this.captionBip("");
      this.pushHistory("user", text, this.personName());
      this.setMode("thinking"); this.reportState("thinking");
      this.pendingTalk = text;
      try {
        const r = await api("/api/talk", { body: { text } });
        this.setEmotion(r.expression || r.emotion, true);
        this.captionBip(r.text);
        this.pushHistory("robot", r.text);
        await this.speak(r.text);
      } catch (e) { this.setMode("idle"); this.reportState("idle"); toast(e.message, "err"); }
      finally { setTimeout(() => { this.pendingTalk = null; }, 3000); }
    },
    speak(text) {
      return new Promise((resolve) => {
        const done = () => { this.stage.levelFn = () => 0; this.stage.synthTalk = false; if (this.mode === "speaking") { this.setMode("idle"); this.reportState("idle"); } resolve(); };
        this.setMode("speaking"); this.reportState("speaking");
        if (this.hello.voice.tts && prefs.get("serverVoice", true)) {
          const a = this.ttsAudio;
          a.onended = done; a.onerror = () => this.browserSay(text, done);
          a.src = `/api/tts?text=${encodeURIComponent(text.slice(0, 1100))}`;
          this.stage.levelFn = Sound.meterElement(a);
          a.play().catch(() => this.browserSay(text, done));
        } else this.browserSay(text, done);
      });
    },
    browserSay(text, done) {
      if (!window.speechSynthesis) { this.stage.synthTalk = true; setTimeout(done, Math.min(12000, 600 + text.length * 55)); return; }
      const u = new SpeechSynthesisUtterance(text); u.lang = "pt-BR"; u.rate = 1.05; u.pitch = 1.1;
      const voices = speechSynthesis.getVoices().filter((v) => (v.lang || "").toLowerCase().startsWith("pt"));
      const pref = voices.find((v) => /luciana|francisca|thalita|joana|google português/i.test(v.name)) || voices[0];
      if (pref) u.voice = pref;
      this.stage.synthTalk = true;
      u.onend = done; u.onerror = done;
      speechSynthesis.cancel(); speechSynthesis.speak(u);
    },
    stopSpeech() {
      try { this.ttsAudio.pause(); } catch { /* */ }
      if (window.speechSynthesis) speechSynthesis.cancel();
      this.setMode("idle"); this.reportState("idle");
    },
    openType() { const tb = this.ui.typebar; tb.classList.add("open"); setTimeout(() => this.ui.input.focus(), 60); },
    closeType() { this.ui.typebar.classList.remove("open"); this.ui.input.blur(); },
    sendTyped() {
      const text = this.ui.input.value.trim();
      if (!text) return;
      this.ui.input.value = "";
      this.closeType();
      Sound.ensure();
      if (this.rt && this.rt.ready) { this.captionUser(text, true); this.pushHistory("user", text, this.personName()); this.rt.sendText(text); }
      else this.talk(text);
    },

    // ---------------------------------------------------------------- o que vem do notebook
    // alguém apertou o botão do rosto de verdade (a tela do ESP32): o Bip daqui também sente o carinho
    touched(d) {
      if (!this.stage || this.mode !== "idle") return;
      this.stage.rig.setEmotion(d.gesto === "clique" ? "feliz" : "carinhoso");
      this.emotionLockUntil = Date.now() + 2500;
    },
    bodyTelemetry(d) {
      if (!this.stage) return;
      this.stage.setPose(d.pose);
      const fl = this.faceLook;
      if (fl && Date.now() - fl.t < 2500) this.stage.rig.look = [fl.x * 38 / 0.8, -fl.y * 24 / 0.6];
      else { const look = d.look || [0, 0]; this.stage.rig.look = Math.abs(look[0]) + Math.abs(look[1]) > 2 ? look : null; }
      if (d.emotion && Date.now() > this.emotionLockUntil && this.mode === "idle") this.stage.rig.setEmotion(visualExpression(d.emotion, this.hello && this.hello.visual_mode));
    },
    mine(d) { return this.hello.device && (d.device_id === this.hello.device.id); },
    remoteReply(d) {
      if ((this.pendingTalk && d.user === this.pendingTalk) || this.mine(d)) return; // a resposta é minha (já mostrada)
      this.pushHistory("user", d.user, d.speaker);
      this.pushHistory("robot", d.text);
      if (this.isKiosk() && this.mode === "idle") this.showRemote(d.user, d.speaker, d.text, d.expression || d.emotion);
    },
    remoteTranscript(d) {
      if (this.mine(d)) return;
      this.pushHistory(d.role, d.text, d.role === "user" ? d.speaker : null);
      if (this.isKiosk() && this.mode === "idle") {
        if (d.role === "user") this.captionUser(d.text, true);
        else { this.captionBip(d.text); if (d.emotion) this.setEmotion(d.emotion); }
      }
    },
    remoteVoiceState(d) {
      if (this.mine(d) || !this.isKiosk() || (this.rt && this.rt.active) || this.local.active) return;
      this.stage.rig.setMode(d.mode);
      this.stage.synthTalk = d.mode === "speaking";
      document.body.classList.remove("mode-idle", "mode-listening", "mode-thinking", "mode-speaking");
      document.body.classList.add(`mode-${d.mode}`);
    },
    showRemote(user, speaker, text, emotion) {
      this.captionUser(user, true);
      this.ui.capUser.firstChild.textContent = speaker || "alguém";
      this.captionBip(text);
      if (emotion) this.setEmotion(emotion);
      this.stage.rig.setMode("speaking"); this.stage.synthTalk = true;
      setTimeout(() => { if (this.mode === "idle") { this.stage.rig.setMode("idle"); this.stage.synthTalk = false; } }, Math.min(9000, 800 + text.length * 50));
    },
    forMe(d) {
      if (!d) return false;
      const dev = this.hello.device || {};
      if (d.broadcast) return true;
      if (d.kiosk) return this.isKiosk();
      if (d.device_id) return d.device_id === dev.id;
      if (d.person_id && this.hello.person) return d.person_id === this.hello.person.id;
      return !d.person_id;  // sem destino: a casa toda
    },
    cardNode(card) {
      if (!card) return null;
      const box = el("div", { class: "card-inner" });
      if (card.title) box.append(el("h3", {}, card.title));
      if (card.type === "clima" && card.days) {
        box.append(el("div", { class: "wx-now" }, el("span", { class: "wx-ic" }, card.icon || "🌡️"), el("b", {}, `${card.temp}°`), el("span", {}, card.desc || "")));
        box.append(el("div", { class: "wx-days" }, ...card.days.map((x) => el("div", { class: "wx-day" }, el("small", {}, x.dia), el("span", {}, x.icone),
          el("b", {}, `${Math.round(x.max)}°`), el("small", { class: "mn" }, `${Math.round(x.min)}°`), x.chuva != null ? el("small", { class: "rain" }, `💧${x.chuva}%`) : null))));
      }
      if (card.type === "imagens" && card.images) box.append(el("div", { class: "card-imgs" }, ...card.images.slice(0, 6).map((im) =>
        el("a", { href: im.pagina || im.url || "#", target: "_blank", rel: "noopener" }, el("img", { src: im.thumb || im.url, alt: im.titulo || "", loading: "lazy" })))));
      if (card.image) box.append(el("img", { class: "card-img", src: card.image, alt: card.title || "", loading: "lazy" }));
      if (card.items && card.items.length) box.append(el("ul", { class: "card-list" }, ...card.items.map((it) =>
        el("li", { class: typeof it === "object" && it.done ? "done" : "" }, typeof it === "object" ? it.text : it))));
      if (card.list && card.list.items) box.append(el("ul", { class: "card-list" }, ...card.list.items.map((it) =>
        el("li", { class: it.done ? "done" : "" }, it.text))));
      if (card.text) box.append(el("p", { class: "card-text" }, card.text));
      if (card.link) box.append(el("a", { class: "card-link", href: card.link, target: "_blank", rel: "noopener" }, "abrir ↗"));
      return box;
    },
    showCard(d) {
      if (!this.forMe(d) || !d.card) return;
      const inner = this.cardNode(d.card);
      if (!inner) return;
      $(".bip-card") && $(".bip-card").remove();
      const close = () => { card.classList.remove("show"); setTimeout(() => card.remove(), 400); };
      const card = el("div", { class: "bip-card" }, el("button", { class: "x", html: ICON.close, onclick: () => close() }), inner);
      $("#app").append(card);
      requestAnimationFrame(() => card.classList.add("show"));
      clearTimeout(this._cardTimer);
      this._cardTimer = setTimeout(close, d.card.type === "clima" || d.card.items || d.card.list ? 30000 : 60000);
      if (this.mode === "idle" && Date.now() > this.emotionLockUntil) this.stage.rig.setEmotion("animado");
    },
    announce(d) {
      if (!this.forMe(d) || !d.text) return;
      toast((d.kind === "lembrete" ? "⏰ " : d.kind === "aviso" ? "📣 " : d.kind === "alarme" ? "🚨 " : "") + d.text, "", d.kind === "alarme" ? 12000 : 7000);
      this.captionBip(d.text);
      // a expressão do aviso (o toque no metal manda "alerta", o vermelho do alarme); o corpo a mantém depois, pela telemetria
      const expr = d.expression && STYLE[d.expression] ? d.expression : d.kind === "lembrete" ? "animado" : "feliz";
      if (d.kind === "alarme") this.emotionLockUntil = Date.now() + 4000;
      if (this.mode === "idle" && this.stage) { this.stage.rig.setMode("speaking"); this.stage.synthTalk = true; this.stage.rig.setEmotion(expr); }
      if (d.speak && !(this.rt && this.rt.active)) this.browserSay(d.text, () => { if (this.mode === "idle") { this.stage.rig.setMode("idle"); this.stage.synthTalk = false; } });
      else setTimeout(() => { if (this.mode === "idle" && this.stage) { this.stage.rig.setMode("idle"); this.stage.synthTalk = false; } }, Math.min(8000, 1500 + d.text.length * 55));
    },
    homeEvent(d) {
      const me = this.hello && this.hello.device;
      if (d && d.kind === "dono" && d.device && me && d.device.id === me.id) {
        const was = me.owner && me.owner.id;
        this.hello.device = d.device;
        if (d.device.owner && d.device.owner.id !== was) this.hint(`📱 anotado: este é o ${d.device.label}`, 3800);
        if (this.sheet && this.sheet.kind === "menu") this.sheet.refresh();
      }
      if (this.sheet && this.sheet.kind === "devices" && this.sheet.reload) this.sheet.reload();
    },
    restarting() {
      toast(`${this.hello.robot} está reiniciando com o código novo…`, "", 6000);
      const before = this.hello;
      let down = false;
      const poll = async () => {
        try { const h = await api("/api/home/hello"); if (down) { location.reload(); return; } this.hello = h || before; } catch { down = true; }
        setTimeout(poll, 1500);
      };
      setTimeout(poll, 1500);
    },
    async refreshNow() {
      if (this._nowBusy) return;
      this._nowBusy = true;
      try {
        const n = await api("/api/home/now");
        const known = (n.presence || []).filter((p) => p.name).slice(0, 4);
        const unknown = (n.presence || []).filter((p) => !p.name).length;
        this.ui.people.replaceChildren(...known.map((p) => el("div", { class: `avatar ${colorFor(p.name)}`, title: `o ${this.hello.robot} está vendo ${p.label}` }, initials(p.name))),
          ...(unknown ? [el("div", { class: "avatar unknown", title: "alguém que o Bip ainda não conhece" }, "?")] : []));
        if (n.body && n.body.pose) this.bodyTelemetry(n.body);
        if (n.sight && !(this.camera && this.camera.active)) this.onSight(n.sight);
        this.eyesState = n.eyes;
      } catch { /* sem conexão: o SSE avisa */ }
      finally { this._nowBusy = false; }
    },

    // ---------------------------------------------------------------- olhos, visão, vitrine
    async toggleEyes() {
      if (!this.micReady()) { this.openSecure(); return; }
      const on = !this.camera.borrow;
      try {
        await this.camera.setBorrow(on);
        this.hint(on ? `agora o ${this.hello.robot} também enxerga por este aparelho — toque na bolinha da câmera para virar` : `${this.hello.robot} voltou a enxergar pelo notebook`, 5000);
      } catch (e) { this.camera.borrow = false; this.cameraError(e); }
      if (this.sheet && this.sheet.kind === "menu") this.sheet.refresh();
    },
    toggleView(btn) {
      const v = this.stage.view === "face" ? "body" : "face";
      this.stage.view = v; prefs.set("view", v);
      const b = btn || $$(".dock .icon-btn").slice(-1)[0];
      if (b) b.innerHTML = v === "body" ? ICON.face : ICON.body;
    },
    isKiosk() { return document.body.classList.contains("kiosk"); },
    setKiosk(on) {
      document.body.classList.toggle("kiosk", on); prefs.set("kiosk", on);
      this.keepAwake(on);
      if (on) { this.hint("modo vitrine: toque na tela para ver os controles", 4500); if (document.documentElement.requestFullscreen && !document.fullscreenElement) document.documentElement.requestFullscreen().catch(() => {}); }
      else if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen().catch(() => {});
    },
    showChrome() { document.body.classList.add("chrome"); clearTimeout(this.chromeTimer); this.chromeTimer = setTimeout(() => document.body.classList.remove("chrome"), 5000); },
    async keepAwake(on) {
      try {
        if (on && "wakeLock" in navigator) this.wakeLock = await navigator.wakeLock.request("screen");
        else if (!on && this.wakeLock) { await this.wakeLock.release(); this.wakeLock = null; }
      } catch { /* sem wake lock: o aparelho pode apagar a tela */ }
    },

    // ---------------------------------------------------------------- folhas
    openSheet(kind, title, build, { wide = false } = {}) {
      this.closeSheet(true);
      const scrim = el("div", { class: "scrim" });
      const body = el("div", { class: "body" });
      const sheet = el("div", { class: "sheet", style: wide ? { width: "min(720px, 100vw)" } : {} }, el("div", { class: "grab" }),
        el("header", {}, el("h2", {}, title), el("div", { class: "spacer" }), el("button", { class: "icon-btn", html: ICON.close, onclick: () => this.closeSheet() })), body);
      scrim.onclick = () => this.closeSheet();
      // arrastar para baixo fecha (celular)
      let y0 = null;
      sheet.addEventListener("touchstart", (e) => { if (body.scrollTop <= 0) y0 = e.touches[0].clientY; }, { passive: true });
      sheet.addEventListener("touchmove", (e) => { if (y0 !== null && e.touches[0].clientY - y0 > 90) { y0 = null; this.closeSheet(); } }, { passive: true });
      $("#app").append(scrim, sheet);
      const refresh = () => { const nodes = build(); body.replaceChildren(...[nodes].flat().filter(Boolean)); };
      this.sheet = { kind, scrim, sheet, refresh, timers: [] };
      refresh();
      requestAnimationFrame(() => { scrim.classList.add("open"); sheet.classList.add("open"); });
      return this.sheet;
    },
    closeSheet(instant = false) {
      const s = this.sheet; if (!s) return;
      this.sheet = null;
      s.timers.forEach(clearInterval);
      s.scrim.classList.remove("open"); s.sheet.classList.remove("open");
      setTimeout(() => { s.scrim.remove(); s.sheet.remove(); }, instant ? 0 : 420);
    },
    row({ icon, title, sub, right, below, onclick }) {
      return el("div", { class: `row ${onclick ? "tap" : ""}`, onclick }, icon ? el("span", { class: "ic", html: icon }) : null,
        el("div", { class: "lab" }, el("b", {}, title), sub ? el("small", {}, sub) : null, below ? el("div", { class: "below" }, below) : null),
        right === undefined && onclick ? el("span", { class: "chev", html: ICON.chev }) : right);
    },
    switchEl(on, onchange) { const s = el("button", { class: `switch ${on ? "on" : ""}`, role: "switch", "aria-checked": on ? "true" : "false" }); s.onclick = (e) => { e.stopPropagation(); const v = !s.classList.contains("on"); s.classList.toggle("on", v); onchange(v); }; return s; },
    seg(options, value, onchange) {
      const box = el("div", { class: "seg" });
      for (const [v, label, disabled] of options) {
        const b = el("button", { class: v === value ? "on" : "", disabled: !!disabled }, label);
        b.onclick = (e) => { e.stopPropagation(); $$("button", box).forEach((x) => x.classList.remove("on")); b.classList.add("on"); onchange(v); };
        box.append(b);
      }
      return box;
    },

    async openHistory() {
      let server = [];
      const sheet = this.openSheet("history", "Conversa", () => {
        const items = server.length ? server.concat(this.history.filter((h) => h.ts > (this._histLoadedAt || 0))) : this.history;
        if (!items.length) return el("div", { class: "empty" }, `Ainda não conversamos por aqui. Toque no botão e fale com o ${this.hello.robot}.`);
        const chat = el("div", { class: "chat" }, ...items.slice(-80).map((m) => el("div", { class: `bubble ${m.role === "user" ? "user" : "robot"}` },
          el("small", {}, m.role === "user" ? (m.who || "alguém") : this.hello.robot), m.text)));
        requestAnimationFrame(() => { const b = sheet.sheet.querySelector(".body"); b.scrollTop = b.scrollHeight; });
        return chat;
      });
      try {
        const r = await api("/api/home/history?limit=40");
        server = (r.items || []).map((e) => ({ role: e.role, text: e.text, who: e.speaker, ts: 0 }));
        this._histLoadedAt = Date.now();
        if (this.sheet === sheet) sheet.refresh();
      } catch { /* fica com o histórico deste aparelho */ }
    },

    openMenu() {
      const h = this.hello;
      this.openSheet("menu", "Ajustes", () => {
        const dev = h.device || {};
        const voiceOpts = [["auto", "Automática"], ["realtime", "Natural", !h.voice.realtime], ["local", "Local"]];
        const owner = dev.owner;
        const whose = h.camera !== "aparelho" ? `o próprio notebook do ${h.robot}` : owner ? owner.summary : `ainda não sei de quem é — diga “esse ${dev.kind_label === "celular" ? "celular" : dev.kind_label} é meu”`;
        const groups = [
          el("div", { class: "group" }, el("h3", {}, "Este aparelho"),
            this.row({ icon: ICON.devices, title: dev.label || "este aparelho", sub: whose, onclick: h.camera === "aparelho" ? () => this.renameDevice() : null }),
            h.person ? this.row({ icon: ICON.card, title: "Meu cartão", sub: `o que o ${h.robot} sabe de você — você decide e pode apagar`, onclick: () => this.openCard() }) : null,
            h.camera === "aparelho" ? this.row({ icon: ICON.eye, title: `O ${h.robot} te vê`, sub: this.camera.active ? (this.sight && this.sight.sees && this.sight.sees.name ? `vendo ${this.sight.sees.name} agora · nada é gravado` : "a câmera frontal mostra quem está falando · nada é gravado") : "ligue para ele saber quem está falando por aqui", right: this.switchEl(this.camera.active, () => this.toggleCamera().then(() => this.sheet && this.sheet.refresh())) }) : null,
            this.row({ icon: ICON.voice, title: `Voz do ${h.robot}`, sub: h.voice.realtime ? `natural: OpenAI ${h.voice.model} · local: cérebro do notebook` : "local: o notebook transcreve e responde", below: this.seg(voiceOpts, prefs.get("voice", "auto"), (v) => { prefs.set("voice", v); if (this.rt) this.rt.close(); }) }),
            this.row({ icon: ICON.mic, title: "Conversa contínua", sub: "ouve sem precisar tocar de novo (voz natural)", right: this.switchEl(prefs.get("continuous", false), (v) => { this.rt.setContinuous(v); if (v && this.rt.ready) this.rt.listen(); }) }),
            this.row({ icon: ICON.face, title: "Mostrar", sub: `rosto grande ou o ${h.robot} inteiro (toque duas vezes nele)`, below: this.seg([["face", "Rosto"], ["body", "Corpo"]], this.stage.view, (v) => { if (v !== this.stage.view) this.toggleView(); }) }),
            this.row({ icon: ICON.face, title: "Reduzir animações do rosto", sub: "mantém a expressão, sem piscadas, partículas ou boca pulsando; segue também o ajuste do sistema", right: this.switchEl(prefs.get("reduceMotion", false), (v) => { prefs.set("reduceMotion", v); this.stage.rig.reducedMotion = v; }) }),
            this.row({ icon: ICON.tv, title: "Modo vitrine", sub: `tela cheia e sempre acesa — para um tablet ou TV ser o rosto do ${h.robot}`, right: this.switchEl(this.isKiosk(), (v) => this.setKiosk(v)) }),
            h.camera === "aparelho" ? this.row({ icon: ICON.flip, title: "Emprestar os olhos", sub: this.camera.borrow ? `o ${h.robot} está enxergando por aqui também` : `a câmera deste aparelho vira os olhos do ${h.robot} (ex.: um tablet na sala)`, right: this.switchEl(this.camera.borrow, () => this.toggleEyes()) }) : null),
          el("div", { class: "group" }, el("h3", {}, "Conexão"),
            this.row({ icon: ICON.shield, title: window.isSecureContext ? "Conexão segura" : "Conexão sem criptografia", sub: window.isSecureContext ? "microfone e câmera liberados" : "toque para ativar a voz e a câmera neste aparelho", onclick: () => this.openSecure() }),
            this.row({ icon: ICON.install, title: "Instalar o app", sub: "abre em tela cheia, como um app", onclick: () => this.openInstall() })),
        ];
        if (h.owner_access) {
          groups.push(el("div", { class: "group" }, el("h3", {}, `Só do ${h.owner}`),
            h.home ? this.row({ icon: ICON.devices, title: "Aparelhos da casa", sub: `o que o ${h.robot} descobriu de cada um · abrir em outro aparelho`, onclick: () => this.openDevices() }) : null,
            this.row({ icon: ICON.panel, title: "Painel completo", sub: "personalidade, memória, família, evolução, código", onclick: () => { location.href = "/painel"; } })));
        }
        groups.push(el("p", { class: "note", style: { textAlign: "center" } }, `${h.robot} · ${h.urls.mdns ? h.urls.mdns + " · " : ""}${location.host}`));
        return groups;
      });
    },
    async renameDevice() {
      const dev = this.hello.device;
      if (!dev || dev.id === "notebook") return;
      const name = prompt("Um apelido para este aparelho (ex.: iPad da sala). Deixe vazio para o Bip chamar pelo dono.", dev.name || "");
      if (name === null) return;
      try { this.hello = await api("/api/home/me", { method: "PUT", body: { name } }); if (this.sheet) this.sheet.refresh(); } catch (e) { toast(e.message, "err"); }
    },

    openSecure() {
      const h = this.hello;
      const http = h.urls.http || `http://${location.hostname}:8765`;
      const https = h.urls.https;
      const ua = navigator.userAgent;
      const plat = /iphone|ipad|ipod/i.test(ua) || (/macintosh/i.test(ua) && "ontouchend" in document) ? "ios" : /android/i.test(ua) ? "android" : /mac/i.test(ua) ? "mac" : "pc";
      let tab = plat;
      this.openSheet("secure", "Ativar a voz", () => {
        if (window.isSecureContext) return [el("div", { class: "group" }, this.row({ icon: ICON.shield, title: "Tudo certo", sub: "este aparelho já usa a conexão segura — microfone e câmera liberados" }))];
        if (!h.https_enabled || !https) return [el("p", { class: "note" }, "O notebook está sem HTTPS (rodando com --sem-https). Converse por texto ou rode ./scripts/bip normalmente.")];
        const steps = {
          ios: [["Toque em ", el("b", {}, "Baixar certificado"), " abaixo e depois em ", el("b", {}, "Permitir"), "."],
            ["Abra ", el("b", {}, "Ajustes"), " › ", el("b", {}, "Perfil Baixado"), " (logo no topo) › ", el("b", {}, "Instalar"), "."],
            ["Em ", el("b", {}, "Ajustes › Geral › Sobre › Ajustes de Confiança de Certificados"), ", ative o certificado do Bip."],
            ["Volte aqui e toque em ", el("b", {}, "Abrir versão segura"), "."]],
          android: [["Toque em ", el("b", {}, "Baixar certificado"), "."], ["Abra ", el("b", {}, "Configurações › Segurança › Criptografia e credenciais › Instalar certificado › Certificado CA"), " e escolha o arquivo baixado."], ["Volte e toque em ", el("b", {}, "Abrir versão segura"), "."]],
          mac: [["Baixe o certificado e abra o arquivo (vai para o ", el("b", {}, "Acesso às Chaves"), ")."], ["Dê dois cliques no certificado do Bip › ", el("b", {}, "Confiar"), " › ", el("b", {}, "Sempre confiar"), "."], ["Abra a versão segura."]],
          pc: [["Baixe o certificado e abra o arquivo › ", el("b", {}, "Instalar certificado"), " › ", el("b", {}, "Autoridades de Certificação Raiz Confiáveis"), "."], ["Abra a versão segura."]],
        };
        const tabs = el("div", { class: "tabs" }, this.seg([["ios", "iPhone/iPad"], ["android", "Android"], ["mac", "Mac"], ["pc", "Windows"]], tab, (v) => { tab = v; this.sheet.refresh(); }));
        const file = tab === "ios" ? `${http}/ca.mobileconfig` : `${http}/ca.crt`;
        return [
          el("p", { class: "note" }, `Navegadores só liberam o microfone em conexão segura. O ${h.robot} cria um certificado só da sua casa — instale uma vez em cada aparelho.`),
          el("div", { class: "group" }, tabs, el("ol", { class: "steps" }, ...steps[tab].map((s) => el("li", {}, ...s)))),
          el("a", { class: "btn primary block", href: file }, "Baixar certificado"),
          el("a", { class: "btn block", href: `${https}/` }, "Abrir versão segura"),
          el("p", { class: "note" }, "Atalho: na versão segura, o navegador avisa que a conexão não é privada — toque em ", el("b", {}, "Mostrar detalhes › visitar este site"), ". Funciona, mas o certificado instalado é o jeito certo (e permite instalar o app)."),
          h.cert && h.cert.fingerprint ? el("p", { class: "note", style: { fontFamily: "var(--mono)", fontSize: "11px", wordBreak: "break-all" } }, `impressão digital: ${h.cert.fingerprint}`) : null,
        ];
      });
    },
    async openCard() {
      let d = null;
      const h = this.hello;
      const sheet = this.openSheet("card", "Meu cartão", () => {
        if (!d) return el("div", { class: "empty" }, "carregando…");
        if (!d.known) return el("div", { class: "empty" }, `O ${h.robot} ainda não sabe quem é você neste aparelho. Diga seu nome ("eu sou a Lari") e tente de novo.`);
        const c = d.card;
        const bio = el("textarea", { class: "field", rows: "3", maxlength: "600", placeholder: `conte ao ${h.robot} o que quiser que ele saiba de você (gostos, trabalho, aniversário…)` }, c.bio || "");
        const linksWrap = el("div", { class: "card-links" });
        const drawLinks = (links) => {
          linksWrap.replaceChildren(...links.map((l, i) => {
            const inp = el("input", { class: "field", value: l.url, placeholder: "https://…" });
            inp.oninput = () => { links[i].url = inp.value; };
            const del = el("button", { class: "icon-btn sm", html: ICON.close, title: "remover", onclick: () => { links.splice(i, 1); drawLinks(links); } });
            return el("div", { class: "row-link" }, el("span", { class: "lk" }, (l.tipo || "site")), inp, del);
          }), el("button", { class: "btn sm", onclick: () => { links.push({ tipo: "site", url: "" }); drawLinks(links); } }, "+ link"));
        };
        const links = (c.links || []).map((l) => ({ ...l }));
        drawLinks(links);
        const learned = c.learned && c.learned.length
          ? el("div", { class: "group" }, el("h3", {}, `o que o ${h.robot} aprendeu dos seus links`),
              ...c.learned.map((x) => el("div", { class: "row" }, el("div", { class: "lab" }, el("small", {}, x.text)))))
          : null;
        const save = async (then) => {
          try { const r = await api("/api/home/card", { method: "PUT", body: { bio: bio.value, links: links.filter((l) => l.url.trim()) } }); d.card = r.card; if (then) await then(); else { toast("salvo — e é só seu", "ok"); sheet.refresh(); } }
          catch (e) { toast(e.message, "err"); }
        };
        return [
          el("p", { class: "note" }, `Isto é opt-in e só seu: o ${h.robot} guarda o que VOCÊ escreve e os links que VOCÊ colar. Ninguém é investigado por fora, e você apaga quando quiser.`),
          el("div", { class: "group" }, el("h3", {}, "Sobre você"), bio),
          el("div", { class: "group" }, el("h3", {}, "Seus perfis e links (públicos)"), linksWrap),
          el("button", { class: "btn primary block", onclick: () => save() }, "Salvar"),
          el("button", { class: "btn block", onclick: () => save(async () => {
            toast(`deixa o ${h.robot} dar uma olhada…`); 
            try { const r = await api("/api/home/card/learn", { body: {} }); d.card = r.card; toast(r.lidos ? `${h.robot} leu ${r.lidos} link(s)` : "não consegui ler esses links (muitos bloqueiam robôs) — o que você escreveu já vale", "ok", 5000); sheet.refresh(); }
            catch (e) { toast(e.message, "err"); }
          }) }, `Salvar e deixar o ${h.robot} ler meus links`),
          learned,
          el("button", { class: "btn block danger", onclick: async () => { if (!confirm(`Apagar tudo que o ${h.robot} sabe de você pelo cartão?`)) return; try { await api("/api/home/card", { method: "DELETE" }); toast("apagado", "ok"); d.card = { bio: "", links: [], learned: [] }; sheet.refresh(); } catch (e) { toast(e.message, "err"); } } }, "Apagar o que o Bip sabe de mim"),
        ];
      });
      try { d = await api("/api/home/card"); if (this.sheet === sheet) sheet.refresh(); } catch (e) { toast(e.message, "err"); }
    },
    openInstall() {
      const ios = /iphone|ipad|ipod/i.test(navigator.userAgent) || (/macintosh/i.test(navigator.userAgent) && "ontouchend" in document);
      this.openSheet("install", "Instalar o app", () => {
        if (window.matchMedia("(display-mode: standalone)").matches) return el("div", { class: "group" }, this.row({ icon: ICON.install, title: "Já instalado", sub: "você está usando o app" }));
        if (this.installPrompt) return [el("p", { class: "note" }, `O ${this.hello.robot} vira um app na tela inicial, em tela cheia.`), el("button", { class: "btn primary block", onclick: async () => { this.installPrompt.prompt(); await this.installPrompt.userChoice; this.installPrompt = null; this.closeSheet(); } }, "Instalar")];
        return [el("div", { class: "group" }, el("ol", { class: "steps", style: { paddingTop: "14px" } },
          ...(ios ? [[`No Safari, toque em `, el("b", {}, "Compartilhar"), " (o quadrado com a seta)."], ["Escolha ", el("b", {}, "Adicionar à Tela de Início"), "."], [`Pronto: o ${this.hello.robot} abre em tela cheia, como um app.`]]
            : [["Abra o menu do navegador (⋮)."], ["Escolha ", el("b", {}, "Instalar app"), " ou ", el("b", {}, "Adicionar à tela inicial"), "."]]).map((s) => el("li", {}, ...s)))),
          !window.isSecureContext ? el("p", { class: "note" }, "Dica: instale a partir da versão segura (Ajustes › Conexão) para o app ter microfone.") : null];
      });
    },
    async openDevices() {
      let data = null;
      const h = this.hello;
      const when = (ts) => new Date(ts * 1000).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
      const sheet = this.openSheet("devices", "Aparelhos da casa", () => {
        if (!data) return el("div", { class: "empty" }, "carregando…");
        const open = el("div", { class: "group" }, el("h3", {}, "Abrir em outro aparelho"), el("div", { class: "code-card" },
          data.qr ? el("div", { class: "qr", html: data.qr }) : null,
          el("div", {}, el("p", { class: "note", style: { margin: 0 } }, "Aponte a câmera do celular para o código, ou abra:"),
            el("div", { class: "open-url" }, data.open_url),
            el("p", { class: "note" }, `Sem cadastro: qualquer aparelho no Wi‑Fi de casa conversa com o ${h.robot}. Quem está falando ele vê pela câmera; de quem é cada aparelho ele descobre conversando.`))));
        const people = data.people || [];
        const list = el("div", { class: "group" }, el("h3", {}, `O que o ${h.robot} descobriu (${data.devices.length})`),
          ...(data.devices.length ? data.devices.map((d) => {
            const sel = el("select", { "aria-label": "de quem é" }, el("option", { value: "" }, "não sei"),
              ...people.map((p) => el("option", { value: p.id, selected: d.owner && d.owner.id === p.id }, p.name)));
            sel.onchange = async () => { try { await api(`/api/home/devices/${d.id}`, { method: "PUT", body: { owner_id: sel.value ? Number(sel.value) : null } }); toast("anotado", "ok"); load(); } catch (e) { toast(e.message, "err"); } };
            const del = el("button", { class: "btn sm danger", onclick: async () => { if (!confirm(`Esquecer “${d.label}”? Na próxima vez ele começa do zero.`)) return; await api(`/api/home/devices/${d.id}`, { method: "DELETE" }); load(); } }, "esquecer");
            const how = d.owner ? `${d.owner.summary}${d.owner.seen ? " · rosto confirmado" : ""}` : (d.seen && d.seen.length ? `a câmera já viu ${d.seen.map((x) => x.name).filter(Boolean).slice(0, 3).join(", ")}` : "ninguém disse de quem é ainda");
            const live = d.now && d.now.sees ? `vendo ${d.now.sees.name || "alguém novo"} agora` : d.now && d.now.camera ? "câmera ligada" : `visto ${when(d.last_seen)}`;
            const mine = this.hello.device && this.hello.device.id === d.id;
            return el("div", { class: "row device-row" }, el("span", { class: "ic", html: d.kind === "tv" ? ICON.tv : ICON.devices }),
              el("div", { class: "lab" }, el("b", {}, d.label, mine ? el("span", { class: "me" }, "este") : null),
                el("small", { class: "meta" }, how), el("small", { class: "meta" }, `${d.kind_label} · ${live}`),
                el("div", { class: "below ctl" }, sel, del)));
          }) : [el("div", { class: "empty" }, "nenhum aparelho abriu o Bip ainda")]));
        return [open, list];
      }, { wide: true });
      const load = async () => { try { data = await api("/api/home/devices"); if (this.sheet === sheet) sheet.refresh(); } catch (e) { toast(e.message, "err"); } };
      sheet.reload = load;
      await load();
      sheet.timers.push(setInterval(load, 15000));
    },
  };

  window.BipApp = App; // depuração no console
  App.boot();
})();
