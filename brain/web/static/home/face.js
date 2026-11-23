/* Bip — o rosto (e o corpo) desenhados em canvas. Um só código para o app da casa (app.js) e para a tela da TV (tv.js):
   quem carrega este arquivo recebe window.BipFace. Script clássico, sem build; nada aqui toca em rede, em DOM fixo ou no app.
   A página que usa o rosto precisa de uma fonte no <body> (as partículas "z" e "?" são texto desenhado com ela). */
(() => {
  "use strict";

  // cópias privadas dos utilitários do app (o app.js continua com os dele)
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const lerp = (a, b, t) => a + (b - a) * t;
  const now = () => performance.now() / 1000;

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
      this.forceMotion = false; // true: anima mesmo com "reduzir movimento" (a tela da TV não é de uma pessoa só)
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
      const reduced = !this.forceMotion && (this.reducedMotion || window.matchMedia("(prefers-reduced-motion: reduce)").matches);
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
      this.glow = true; // false: sem o brilho dos olhos e da boca (o que mais pesa numa tela grande e lenta)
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
      if (this.rig.mode === "speaking" && (this.rig.forceMotion || (!this.rig.reducedMotion && !window.matchMedia("(prefers-reduced-motion: reduce)").matches)) && (this.synthTalk || lv < 0.004)) { // sem medir o áudio (alguns navegadores): fala simulada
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
        drawFace(ctx, this.rig, W / 2, H * 0.47, Math.min(W * 0.4, H * 0.62), t, { glow: this.glow });
      } else if (this.view === "body") {
        // o robô inteiro entre a barra do topo e as legendas
        const k = Math.min(H * 0.5 / 400, W * 0.86 / 300);
        const floorY = Math.min(H * 0.66, H * 0.12 + 420 * k);
        drawBody(ctx, this.rig, this.pose, W / 2, floorY, k, t);
      } else {
        const U = Math.min(W * 0.36, H * 0.32);
        drawFace(ctx, this.rig, W / 2, H * 0.43, U, t, { glow: this.glow });
      }
    }
  }

  window.BipFace = { STYLE, KEYS, EMO_LABEL, guessEmotion, visualExpression, FaceRig, drawFace, drawBody, Stage };
})();
