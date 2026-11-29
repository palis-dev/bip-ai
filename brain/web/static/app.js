/* Painel do robô — SPA sem build. Páginas: Início · Personalidade · Cérebro · Família · Sentimentos · Evolução · Código · Ferramentas · Placas · Câmeras. */
(() => {
  "use strict";

  // ------------------------------------------------------------------ utilidades
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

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

  async function api(path, opts = {}) {
    const init = { method: opts.method || (opts.body ? "POST" : "GET"), headers: {} };
    if (opts.body !== undefined) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(opts.body); }
    const r = await fetch(path, init);
    let data = null;
    try { data = await r.json(); } catch { data = null; }
    if (!r.ok) throw Object.assign(new Error((data && (data.detail || data.error)) || `${r.status} ${r.statusText}`), { status: r.status, code: (data && data.code) || "", fix: (data && data.fix) || "" });
    return data;
  }

  function toast(msg, kind = "") {
    const t = el("div", { class: `toast ${kind}` }, msg);
    $("#toasts").append(t);
    setTimeout(() => { t.style.opacity = "0"; t.style.transition = "opacity .3s"; setTimeout(() => t.remove(), 320); }, 3200);
  }
  const debounce = (fn, ms) => { let h; return (...a) => { clearTimeout(h); h = setTimeout(() => fn(...a), ms); }; };
  const fmtTime = (iso) => { try { const d = new Date(iso); return d.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" }); } catch { return ""; } };
  const fmtDate = (iso) => { try { return new Date(iso).toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit", year: "2-digit" }); } catch { return ""; } };
  const initials = (name) => (name || "?").split(" ").map((w) => w[0]).slice(0, 2).join("").toUpperCase();
  const LAYER_PT = { owner: "dono", people: "pessoas", life: "casa e vida", self: "o robô", world: "mundo" };
  const EMO_ICON = { feliz: "☺", curioso: "?", carinhoso: "♥", surpreso: "!", triste: "·", neutro: "–", sono: "z", animado: "★", pensativo: "…" };
  const EMO_KIND = { insulto: "ofensa", elogio: "elogio", desculpa: "desculpa", piada: "brincadeira", grito: "grito", tristeza_da_pessoa: "empatia", imitacao: "imitação", pedido_de_estilo: "pedido de estilo", ignorado: "ignorado", carinho: "carinho", confusao: "confusão", perdao: "perdão", reflexao: "reflexão" };
  const REL_PT = { affection: "afeição", trust: "confiança", familiarity: "familiaridade", annoyance: "irritação", amusement: "diversão", hurt: "mágoa", confusion: "confusão", pride: "orgulho", sadness: "tristeza",
    mood_valence: "humor geral", mood_sadness: "tristeza geral", mood_energy: "energia geral", style_humor: "estilo·humor", style_formality: "estilo·formalidade", style_verbosity: "estilo·extensão", style_energy: "estilo·energia", allow_sarcasm: "sarcasmo liberado" };
  const fmtDelta = (k, v) => `${REL_PT[k] || k.replace("style_", "estilo·").replace("mood_", "humor·")} ${k === "allow_sarcasm" ? (v ? "sim" : "não") : `${v > 0 ? "+" : ""}${Number(v).toFixed(2).replace(/\.?0+$/, "")}`}`;
  const AFFECT_PT = { neutro: "Neutro", calmo: "Calmo", feliz: "Feliz", animado: "Animado", carinhoso: "Carinhoso", surpreso: "Surpreso", bravo: "Bravo", gritando: "Gritando", ofegante: "Ofegante", triste: "Triste", ansioso: "Ansioso", cansado: "Cansado" };
  const ICON = {
    mic: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>',
    edit: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M4 20h4l10-10-4-4L4 16v4z"/></svg>',
    trash: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/></svg>',
    check: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M5 12l5 5L20 7"/></svg>',
    spark: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M12 3v4M12 17v4M3 12h4M17 12h4M5.6 5.6l2.8 2.8M15.6 15.6l2.8 2.8M18.4 5.6l-2.8 2.8M8.4 15.6l-2.8 2.8"/></svg>',
    send: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M4 12 20 4l-4 16-4-7-8-1z"/></svg>',
    plus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 5v14M5 12h14"/></svg>',
    warn: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 3 2 21h20L12 3zM12 10v5M12 18v.5"/></svg>',
    info: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="M12 10v6M12 7v.5"/></svg>',
    stop: '<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>',
    moon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/></svg>',
  };

  // ------------------------------------------------------------------ estado global
  const S = { state: null, profile: null, options: null, page: "inicio", feed: [], affectHistory: [], refreshers: new Set() };

  // drawer / modal
  const drawer = {
    open(title, body, foot = []) {
      $("#drawer-title").textContent = title;
      const b = $("#drawer-body"); b.replaceChildren(...[body].flat().filter(Boolean));
      $("#drawer-foot").replaceChildren(...foot.filter(Boolean));
      $("#drawer").classList.add("open"); $("#scrim").classList.add("open");
    },
    close() { $("#drawer").classList.remove("open"); $("#scrim").classList.remove("open"); if (S.agent && S.agent.inDrawer) S.agent.stop(); },
  };
  $("#drawer-close").onclick = drawer.close;
  $("#scrim").onclick = () => { drawer.close(); modal.close(); };
  const modal = {
    open(nodes) { $("#modal-box").replaceChildren(...[nodes].flat().filter(Boolean)); $("#modal").classList.add("open"); },
    close() { $("#modal").classList.remove("open"); $("#modal-box").querySelectorAll("input[type=password]").forEach((i) => { i.value = ""; }); },  // senha não fica no DOM
  };
  $("#modal").addEventListener("click", (e) => { if (e.target.id === "modal") modal.close(); });

  function confirmBox(title, text, onYes, yesLabel = "Confirmar") {
    modal.open([el("h3", {}, title), el("p", { class: "muted" }, text), el("div", { class: "row", style: { justifyContent: "flex-end" } },
      el("button", { class: "btn ghost", onclick: modal.close }, "Cancelar"),
      el("button", { class: "btn danger", onclick: async () => { modal.close(); await onYes(); } }, yesLabel))]);
  }

  // ------------------------------------------------------------------ fala do navegador (plano B)
  const speech = {
    rec: null,
    supported: () => !!(window.SpeechRecognition || window.webkitSpeechRecognition),
    listen(onResult, onEnd, { interim = true } = {}) {
      const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SR) { toast("Reconhecimento de voz do navegador indisponível (use Chrome ou Safari)", "err"); onEnd && onEnd(); return null; }
      const r = new SR(); r.lang = "pt-BR"; r.interimResults = interim; r.continuous = false; r.maxAlternatives = 1;
      let finalText = "";
      r.onresult = (e) => { let txt = ""; for (const res of e.results) txt += res[0].transcript; onResult(txt, e.results[e.results.length - 1].isFinal); if (e.results[e.results.length - 1].isFinal) finalText = txt; };
      r.onerror = (e) => { if (e.error !== "aborted") toast(`microfone: ${e.error}`, "err"); };
      r.onend = () => { speech.rec = null; onEnd && onEnd(finalText); };
      r.start(); speech.rec = r; return r;
    },
    stop() { if (speech.rec) { try { speech.rec.stop(); } catch {} } },
    say(text, onend) {
      if (!window.speechSynthesis || !text) { onend && onend(); return; }
      const u = new SpeechSynthesisUtterance(text); u.lang = "pt-BR"; u.rate = 1.05;
      const voices = speechSynthesis.getVoices().filter((v) => v.lang && v.lang.toLowerCase().startsWith("pt"));
      const pref = voices.find((v) => /luciana|francisca|joana|felipe/i.test(v.name)) || voices[0];
      if (pref) u.voice = pref;
      u.onend = () => onend && onend();
      speechSynthesis.cancel(); speechSynthesis.speak(u);
    },
  };

  // ------------------------------------------------------------------ eventos (SSE)
  let es = null;
  function connectEvents() {
    if (es) es.close();
    es = new EventSource("/api/events");
    es.onopen = () => { $("#live-dot").className = "dot on"; $("#live-text").textContent = "ao vivo"; };
    es.onerror = () => { $("#live-dot").className = "dot off"; $("#live-text").textContent = "reconectando…"; };
    const handle = (kind) => (e) => { let ev; try { ev = JSON.parse(e.data); } catch { return; } onEvent(kind, ev.data, ev); };
    for (const k of ["reply", "transcript", "presence", "affect", "memory", "parental", "profile", "speaker", "emotion", "evolution", "scene", "body", "loop", "selfcode", "tools", "placas", "casa3d", "modelos", "error"]) es.addEventListener(k, handle(k));
  }
  function onEvent(kind, data) {
    if (kind === "reply") { S.feed.push({ role: "user", text: data.user, who: data.speaker }); S.feed.push({ role: "robot", text: data.text, emotion: data.emotion, route: data.route }); }
    if (kind === "transcript") S.feed.push({ role: data.role, text: data.text, who: data.speaker, emotion: data.emotion });
    if (S.feed.length > 80) S.feed.splice(0, S.feed.length - 80);
    if (kind === "affect" && data.state) { S.affectHistory.push(data.state); if (S.affectHistory.length > 240) S.affectHistory.shift(); if (S.state) { S.state.affect = data.state; S.state.affect_description = data.description; } }
    if (kind === "presence" && S.state) S.state.presence = (data.present || []).map((label) => ({ label }));
    if (kind === "speaker" && S.state) { S.state.speaker = { ...(S.state.speaker || {}), ...(data.speaker || {}) }; S.state.voice_id = { ...(S.state.voice_id || {}), last: data }; if (data.decision === "desconhecido") toast("voz desconhecida — o robô vai perguntar o nome", ""); else if (data.decision === "conhecido" && data.changed_speaker) toast(`reconheci a voz de ${data.name}`, "ok"); }
    if (kind === "profile") { S.profile = data; }
    if (kind === "emotion" && data.kind && data.note && !["teste", "ajuste", "reset"].includes(data.kind)) toast(`💭 ${EMO_KIND[data.kind] || data.kind}: ${data.note}`, "");
    if (kind === "evolution" && data.kind === "ciclo" && ((data.applied && data.applied.length) || (data.reverted && data.reverted.length))) toast(`🧬 ${data.summary}`, "ok");
    if (kind === "evolution" && S.state && S.state.evolution) { if (data.kind === "ciclo") S.state.evolution.pending = data.pending ?? S.state.evolution.pending; refreshState(); }
    if (kind === "scene" && S.state) S.state.scene = data;
    if (kind === "loop" && data.event === "disjuntor_aberto") toast(`⚡ modelo local sem responder — respostas de reserva por ${Math.round(data.reset_s || 0)} s`, "err");
    if (kind === "loop" && data.event === "modelo_recuperado") toast("⚡ modelo local de volta", "ok");
    if (kind === "error") toast(data.text || "erro", "err");
    if (kind === "selfcode" && data) {
      if (data.kind === "restart" && data.ok) restartOverlay(data.reason);
      else if (data.kind === "restart" && !data.ok && data.message) toast(`🔧 ${data.message}`, "");
      else if (data.kind === "fala" && data.text) toast(`🤖 ${data.text}`, "ok");
      else if (data.kind === "proposal" && data.proposal && ["pronta", "com_falhas", "bloqueada"].includes(data.proposal.status) && S.page !== "codigo") toast(`⌘ proposta de código #${data.proposal.id} pronta para revisar`, "ok");
      else if (data.kind === "boot" && data.result === "ok") toast(`★ voltei com a mudança: ${data.title || ""}`, "ok");
      else if (data.kind === "boot" && (data.result === "rolled_back" || data.result === "rollback_failed")) toast(`↩ a mudança “${data.title || ""}” não subiu e foi desfeita`, "err");
      if (S.state && ["proposal", "intent", "applied", "boot"].includes(data.kind)) refreshState();
    }
    for (const fn of S.refreshers) { try { fn(kind, data); } catch (err) { console.warn(err); } }
    renderTopChips();
  }

  // ------------------------------------------------------------------ topo
  function renderTopChips() {
    const st = S.state; const box = $("#top-chips"); if (!st) return;
    const chips = [];
    const mode = st.mode || "idle";
    const modePt = { idle: "em repouso", listening: "ouvindo", thinking: "pensando", speaking: "falando" }[mode] || mode;
    chips.push(el("span", { class: `chip mode-${mode}` }, mode !== "idle" ? el("i", { class: "pulse" }) : null, `${st.robot} ${modePt}`));
    for (const p of st.presence || []) chips.push(el("span", { class: "chip" }, "👁 ", p.label));
    if (st.speaker && st.speaker.via && String(st.speaker.via).startsWith("voz")) chips.push(el("span", { class: "chip accent", title: st.speaker.score != null ? `confiança ${Number(st.speaker.score).toFixed(2)}` : "" }, "🎙 ", st.speaker.unknown ? "voz desconhecida" : st.speaker.name));
    if (st.affect && st.affect.notable) chips.push(el("span", { class: "chip accent", title: st.affect_description || "" }, "♥ ", AFFECT_PT[st.affect.label] || st.affect.label));
    if (st.mood && st.mood.label && !/tranquilo|de bom humor/.test(st.mood.label)) chips.push(el("span", { class: "chip", title: `valência ${st.mood.valence} · energia ${st.mood.energy}` }, "💭 ", st.mood.label));
    if (st.evolution && st.evolution.enabled && st.evolution.pending) chips.push(el("a", { class: "chip accent", href: "#/evolucao", title: "propostas da auto-evolução aguardando você" }, "🧬 ", `${st.evolution.pending} proposta${st.evolution.pending > 1 ? "s" : ""}`));
    if (st.selfcode && st.selfcode.current) chips.push(el("a", { class: "chip mode-thinking", href: "#/codigo", title: st.selfcode.current.message || "" }, el("i", { class: "pulse" }), "⌘ analisando código"));
    else if (st.selfcode && st.selfcode.review) chips.push(el("a", { class: "chip accent", href: "#/codigo", title: "propostas de mudança no código aguardando você" }, "⌘ ", `${st.selfcode.review} no código`));
    if (st.voice) chips.push(el("span", { class: "chip", title: st.voice.model || "" }, st.voice.mode === "realtime" ? (st.voice.connected ? "voz realtime" : "voz conectando") : st.voice.mode === "local" ? "voz local" : "texto"));
    box.replaceChildren(...chips);
    $("#count-facts").textContent = st.counts ? st.counts.facts : "";
    $("#count-children").textContent = st.counts && st.counts.children ? st.counts.children : "";
    $("#count-pending").textContent = st.evolution && st.evolution.pending ? st.evolution.pending : "";
    $("#count-code").textContent = st.selfcode && st.selfcode.review ? st.selfcode.review : "";
    const countBoards = $("#count-boards"); if (countBoards) countBoards.textContent = st.boards && st.boards.total ? `${st.boards.online || 0}/${st.boards.total}` : "";
    const countCams = $("#count-cameras"); if (countCams) countCams.textContent = st.cameras && st.cameras.total ? st.cameras.total : "";
    const countMesh = $("#count-malha"); if (countMesh) countMesh.textContent = st.mesh && st.mesh.connected ? (st.mesh.heard_1h || "") : "";
    const countMaps = $("#count-casa3d"); if (countMaps) countMaps.textContent = st.casa3d && st.casa3d.running ? "analisando" : "";
    $("#brand-name").textContent = st.robot;
    $("#foot-models").textContent = `${st.local_model} · ${st.embed_model} · roteador ${st.router}${st.remote ? ` · remoto ${st.remote.model} (${st.remote.state})` : ""}${st.cloud && st.cloud.available ? ` · nuvem ${st.cloud.model}` : ""}`;
    document.title = `${st.robot} · painel`;
  }
  async function refreshState() {
    try { S.state = await api("/api/state"); renderTopChips(); } catch (e) { $("#live-text").textContent = "sem conexão"; }
  }

  // ------------------------------------------------------------------ componentes de gráfico
  function bars(items, { max = 100, cls = "", refAt = null, fmt = (v) => v } = {}) {
    // uma série, uma cor (a identidade está no rótulo, não na cor); rótulos diretos; linha de referência opcional
    const box = el("div", { class: "bars" });
    for (const it of items) {
      const pct = Math.max(0, Math.min(100, (it.value / max) * 100));
      const trk = el("div", { class: "trk" }, el("div", { class: `fil ${cls}`, style: { width: "0%" } }));
      if (refAt !== null) trk.append(el("i", { class: "ref", style: { left: `${(refAt / max) * 100}%` }, title: "esperado para a idade" }));
      const row = el("div", { class: "bar", title: it.title || "" }, el("span", { class: "lab" }, it.label), trk, el("span", { class: "val" }, fmt(it.value)));
      box.append(row);
      requestAnimationFrame(() => { trk.firstChild.style.width = `${pct}%`; });
    }
    return box;
  }

  function sparkline(values, { w = 220, h = 46, min = null, max = null, color = "var(--data)", area = true, zero = null } = {}) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`); svg.setAttribute("class", "chart"); svg.style.height = `${h}px`;
    if (!values || values.length < 2) { svg.innerHTML = `<text x="4" y="${h / 2 + 4}">sem dados ainda</text>`; return svg; }
    const lo = min ?? Math.min(...values), hi = max ?? Math.max(...values); const span = hi - lo || 1;
    const px = (i) => 4 + (i / (values.length - 1)) * (w - 8); const py = (v) => h - 6 - ((v - lo) / span) * (h - 12);
    const d = values.map((v, i) => `${i ? "L" : "M"}${px(i).toFixed(1)},${py(v).toFixed(1)}`).join(" ");
    let inner = "";
    if (zero !== null && zero >= lo && zero <= hi) inner += `<line x1="4" x2="${w - 4}" y1="${py(zero)}" y2="${py(zero)}" class="grid"/>`;
    if (area) inner += `<path d="${d} L${px(values.length - 1)},${h - 6} L4,${h - 6} Z" fill="${color}" opacity="0.15"/>`;
    inner += `<path d="${d}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`;
    inner += `<circle cx="${px(values.length - 1)}" cy="${py(values[values.length - 1])}" r="3.5" fill="${color}" stroke="var(--surface-1)" stroke-width="2"/>`;
    svg.innerHTML = inner; return svg;
  }

  function moodMap(state, history = []) {
    const box = el("div", { class: "mood" }, el("div", { class: "axis-l" }), el("div", { class: "axis-h" }),
      el("span", { class: "lbl", style: { left: "8px", top: "6px" } }, "tenso"), el("span", { class: "lbl", style: { right: "8px", top: "6px" } }, "animado"),
      el("span", { class: "lbl", style: { left: "8px", bottom: "6px" } }, "triste"), el("span", { class: "lbl", style: { right: "8px", bottom: "6px" } }, "sereno"),
      el("span", { class: "lbl", style: { left: "50%", bottom: "6px", transform: "translateX(-50%)" } }, "valência −  →  +"),
      el("span", { class: "lbl vert", style: { left: "6px", top: "50%", transform: "translateY(-50%) rotate(180deg)" } }, "ativação ↑"));
    const pos = (s) => ({ left: `${((s.valence + 1) / 2) * 100}%`, top: `${(1 - s.arousal) * 100}%` });
    for (const h of history.slice(-12, -1)) box.append(el("i", { class: "trail", style: pos(h) }));
    const p = el("div", { class: "pt", style: pos(state || { valence: 0, arousal: 0.3 }), title: "estado atual" });
    box.append(p); return box;
  }

  function familyGraph(nodes, edges) {
    // radial: o dono no centro, parentes em anel por categoria; arestas canônicas em cinza; identidade pela etiqueta
    const w = 640, h = 480, cx = w / 2, cy = h / 2 - 6;
    const owner = nodes.find((n) => n.is_owner); const others = nodes.filter((n) => !n.is_owner);
    const order = ["partner", "parent", "child", "sibling", "parent_in_law", "sibling_in_law", "grandparent", "grandchild", "uncle_aunt", "cousin", "nephew_niece", "child_in_law", "stepparent", "stepchild", "friend", "pet", "colleague", "related", null];
    others.sort((a, b) => order.indexOf(a.category) - order.indexOf(b.category));
    const pos = new Map();
    if (owner) pos.set(owner.id, { x: cx, y: cy });
    const n = others.length || 1; const R1 = Math.min(w, h) * 0.34;
    others.forEach((nd, i) => { const ang = -Math.PI / 2 + (i / n) * Math.PI * 2; const r = R1 + (i % 2 ? 26 : 0); pos.set(nd.id, { x: cx + Math.cos(ang) * r, y: cy + Math.sin(ang) * r }); });
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`); svg.setAttribute("class", "chart"); svg.style.maxHeight = "520px";
    let inner = "";
    for (const e of edges) { const a = pos.get(e.src.id), b = pos.get(e.dst.id); if (!a || !b) continue; inner += `<line x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}" stroke="var(--border-strong)" stroke-width="${e.confidence < 0.7 ? 1 : 1.6}" ${e.confidence < 0.7 ? 'stroke-dasharray="4 4"' : ""}/>`; const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2; inner += `<text x="${mx}" y="${my - 4}" text-anchor="middle" style="font-size:10px;fill:var(--text-muted)">${esc(e.how)}</text>`; }
    for (const nd of nodes) { const p = pos.get(nd.id); if (!p) continue; const r = nd.is_owner ? 26 : 20; const fill = nd.is_owner ? "var(--accent)" : nd.placeholder ? "var(--surface-3)" : nd.gender === "F" ? "#e38bb0" : nd.gender === "M" ? "#6fa9f0" : "#9bd3b0";
      inner += `<g class="node" data-id="${nd.id}" style="cursor:pointer"><circle cx="${p.x}" cy="${p.y}" r="${r}" fill="${fill}" stroke="var(--surface-1)" stroke-width="3" ${nd.placeholder ? 'stroke-dasharray="3 3" stroke="var(--border-strong)"' : ""}/>`;
      inner += `<text x="${p.x}" y="${p.y + 4}" text-anchor="middle" style="fill:#1a1405;font-weight:700;font-size:${nd.is_owner ? 13 : 11}px">${esc(initials(nd.name))}</text>`;
      inner += `<text x="${p.x}" y="${p.y + r + 14}" text-anchor="middle" style="fill:var(--text-primary);font-size:11.5px;font-weight:600">${esc(nd.name)}</text>`;
      if (!nd.is_owner && nd.how) inner += `<text x="${p.x}" y="${p.y + r + 27}" text-anchor="middle" style="fill:var(--text-muted);font-size:10.5px">${esc(nd.how)}</text>`;
      inner += `</g>`; }
    svg.innerHTML = inner;
    svg.addEventListener("click", (e) => { const g = e.target.closest(".node"); if (g) openPerson(Number(g.dataset.id)); });
    return svg;
  }

  // ================================================================== EVOLUÇÃO
  const EVO_STATUS = { aplicada: ["aplicada", "info"], confirmada: ["confirmada", "ok"], revertida: ["revertida", "atencao"], pendente: ["aguardando o dono", "atencao"], rejeitada: ["descartada", ""], superada: ["superada", ""] };
  const EVO_GOAL_ICON = { humano: "☺", ambiente: "⌂", desempenho: "⚡" };
  function goalRing(score, size = 84) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.setAttribute("viewBox", "0 0 64 64"); svg.style.width = `${size}px`; svg.style.height = `${size}px`;
    const r = 26, c = 2 * Math.PI * r; const pct = Math.max(0, Math.min(100, Number(score) || 0));
    svg.innerHTML = `<circle cx="32" cy="32" r="${r}" fill="none" stroke="var(--surface-3)" stroke-width="6"/><circle cx="32" cy="32" r="${r}" fill="none" stroke="var(--data)" stroke-width="6" stroke-linecap="round" stroke-dasharray="${(pct / 100) * c} ${c}" transform="rotate(-90 32 32)"/><text x="32" y="37" text-anchor="middle" style="fill:var(--text-primary);font-size:15px;font-weight:650">${pct}</text>`;
    return svg;
  }
  function switchEl(on, onChange, title = "") {
    const sw = el("button", { class: `switch ${on ? "on" : ""}`, title, type: "button" });
    const mark = (v) => { sw.classList.toggle("on", v); sw.setAttribute("aria-checked", v ? "true" : "false"); };  // estado legível para leitor de tela
    sw.setAttribute("role", "switch"); if (title) sw.setAttribute("aria-label", title); mark(!!on);
    sw.onclick = async () => { const next = !sw.classList.contains("on"); mark(next); try { await onChange(next); } catch (e) { mark(!next); toast(e.message, "err"); } };
    return sw;
  }
  function corridorBar(key, value, anchor, [lo, hi]) {
    // trilho 0–100: faixa = corredor permitido ao redor da âncora do dono; traço = âncora; ponto = valor atual (uma cor, identidade no rótulo)
    const trk = el("div", { class: "corr" });
    trk.append(el("i", { class: "band", style: { left: `${lo}%`, width: `${Math.max(0, hi - lo)}%` } }));
    trk.append(el("i", { class: "anchor", style: { left: `${anchor}%` }, title: `definido pelo dono: ${anchor}` }));
    trk.append(el("i", { class: "dot", style: { left: `${value}%` }, title: `agora: ${value}` }));
    return el("div", { class: "corr-row" }, el("span", { class: "lab" }, key), trk, el("span", { class: "val" }, `${value}`, value !== anchor ? el("small", {}, ` (dono ${anchor})`) : null));
  }
  function routineStrip(routine) {
    // 24 células, uma tonalidade (quantidade de conversas) — identidade pela hora, não por cor
    const max = Math.max(1, ...routine.map((h) => h.n || 0));
    const box = el("div", { class: "routine" });
    for (const h of routine) {
      const a = (h.n || 0) / max;
      const tip = h.n ? `${h.hour}h · ${h.n} leituras · ${Number(h.people || 0).toFixed(1)} pessoas${h.children ? ` · criança ${Math.round(h.children * 100)}%` : ""}${h.dark ? ` · escuro ${Math.round(h.dark * 100)}%` : ""}${h.quiet ? ` · silêncio ${Math.round(h.quiet * 100)}%` : ""}` : `${h.hour}h · sem leituras`;
      box.append(el("i", { style: { opacity: h.n ? 0.25 + a * 0.75 : 0.08 }, title: tip }));
    }
    const labels = el("div", { class: "routine-labels" }, ...routine.map((h) => el("span", {}, h.hour % 6 === 0 ? `${h.hour}h` : "")));
    return el("div", {}, box, labels);
  }
  async function pageEvolucao(root) {
    let d = await api("/api/evolution");
    const goalsCard = el("div", { class: "card span-2" }); const envCard = el("div", { class: "card" });
    const fundCard = el("div", { class: "card span-2" }); const locksCard = el("div", { class: "card" });
    const timelineCard = el("div", { class: "card span-2" }); const evidenceCard = el("div", { class: "card" });
    let busy = false;
    const reload = async () => { d = await api("/api/evolution"); render(); };
    const fmtWhen = (ts) => ts ? `${fmtDate(new Date(ts * 1000).toISOString())} ${fmtTime(new Date(ts * 1000).toISOString())}` : "—";
    const fmtVal = (v) => v === null || v === undefined ? "—" : typeof v === "object" ? (v.note || JSON.stringify(v)) : String(v);

    const render = () => {
      const m = d.self_model; const g = d.goals; const st = d.settings;
      // ---- metas
      const runBtn = el("button", { class: "btn primary", html: ICON.spark + " Evoluir agora", disabled: busy, onclick: async () => { busy = true; render(); try { const r = await api("/api/evolution/cycle", { body: {} }); toast(r.report.summary, r.report.applied.length ? "ok" : ""); d = r.state; } catch (e) { toast(e.message, "err"); } busy = false; render(); } });
      const resetBtn = el("button", { class: "btn ghost sm", onclick: () => confirmBox("Zerar a auto-evolução?", "O perfil volta ao que o dono definiu; princípios, regras de ambiente e o histórico de mudanças são apagados. As travas ficam.", async () => { d = await api("/api/evolution/reset", { method: "POST" }); render(); toast("evolução zerada", "ok"); }, "Zerar") }, "zerar evolução");
      goalsCard.replaceChildren(el("div", { class: "row between" }, el("h3", {}, "Metas"), el("span", { class: "hint" }, d.enabled ? (d.running ? `thread ligada · próximo ciclo em ${d.next_cycle_in_s != null ? Math.round(d.next_cycle_in_s / 60) : "?"} min` : "ciclos sob demanda e após o sono") : "desligada (ROBO_EVOLUTION_ENABLED=false)")),
        el("div", { class: "goals" }, ...["humano", "ambiente", "desempenho"].map((k) => el("div", { class: "goal" }, goalRing(g[k].score), el("div", {}, el("b", {}, `${EVO_GOAL_ICON[k]} ${g[k].label}`), el("div", { class: "hint", style: { marginTop: "4px" } }, (g[k].why || []).slice(0, 3).join(" · ") || "ainda sem evidências"))))),
        el("div", { class: "row between", style: { marginTop: "14px", flexWrap: "wrap", gap: "8px" } },
          el("div", { class: "meta small muted" }, `${m.cycles} ciclos · última ${fmtWhen(m.last_cycle_ts)} · mudanças nas últimas 24h ${d.today_count}/${st.max_per_day} · corredor ±${st.corridor} · confiança mínima ${Math.round(st.min_confidence * 100)}% · ${st.use_llm ? "regras + auto-revisão pelo modelo local" : "só regras"}`),
          el("div", { class: "row" }, resetBtn, runBtn)),
        d.last_report ? el("div", { class: "hint", style: { marginTop: "6px" } }, d.last_report.summary) : null);
      // ---- ambiente
      const env = d.environment; const now = env && env.now;
      envCard.replaceChildren(el("h3", {}, "Ambiente agora"), now ? el("div", { class: "stack" },
        el("div", { style: { fontSize: "15px" } }, now.description),
        el("div", { class: "chips" }, ...now.tags.map((t) => el("span", { class: "chip" }, t))),
        bars([["luz", now.brightness], ["ruído", now.noise_db != null ? (now.noise_db + 90) / 90 : null], ["agitação", now.motion]].filter(([, v]) => v != null).map(([k, v]) => ({ label: k, value: Math.round(v * 100) })), { max: 100, fmt: (v) => `${v}%` }),
        now.brightness == null && now.noise_db == null ? el("div", { class: "hint" }, "sem câmera/microfone ligados agora: ele só sabe a hora e quem está na sala") : null,
        env.voice_hint ? el("div", { class: "small muted" }, env.voice_hint) : null,
        el("div", { class: "sep" }), el("h4", {}, "Rotina da casa"), routineStrip(env.routine), el("div", { class: "hint" }, "quando costuma haver conversa, quantas pessoas, criança, escuro, silêncio — por hora do dia (passe o mouse)")) : el("div", { class: "empty small" }, "sem leitura do ambiente"));
      // ---- fundamentos
      const keys = Object.keys(d.profile);
      const principles = m.principles || []; const rules = m.rules || [];
      const addInp = el("input", { class: "input", placeholder: "escreva um princípio seu: “Chame o Leo de Léo quando estiver brincando”" });
      addInp.onkeydown = async (e) => { if (e.key !== "Enter" || addInp.value.trim().length < 6) return; try { await api("/api/evolution/principles", { body: { text: addInp.value.trim() } }); addInp.value = ""; await reload(); toast("princípio guardado", "ok"); } catch (err) { toast(err.message, "err"); } };
      fundCard.replaceChildren(el("div", { class: "row between" }, el("h3", {}, "Fundamentos: o que ele mudou em si mesmo"), el("span", { class: "hint" }, "faixa = até onde pode ir sozinho · traço = o que você definiu · ponto = agora")),
        el("div", { class: "corrs" }, ...keys.map((k) => corridorBar(d.key_pt[k] || k, d.profile[k], m.anchors[k] ?? d.profile[k], d.corridors[k] || [0, 100]))),
        el("div", { class: "sep" }),
        el("div", { class: "grid cols-2" },
          el("div", {}, el("h4", {}, `Princípios aprendidos (${principles.length})`),
            principles.length ? el("div", { class: "list" }, ...principles.map((p) => el("div", { class: "item" }, el("div", {}, el("div", { class: "text" }, p.text), el("div", { class: "meta" }, el("span", { class: `tag ${p.source === "dono" ? "lay-owner" : p.source === "llm" ? "lay-self" : ""}` }, p.source === "dono" ? "do dono" : p.source === "llm" ? "auto-revisão" : "regra"), p.reason ? el("span", {}, p.reason) : null, el("span", {}, fmtWhen(p.ts)))),
              el("div", { class: "actions" }, el("button", { class: "btn sm ghost icon", html: ICON.trash, title: "remover", onclick: async () => { await api(`/api/evolution/principles/${encodeURIComponent(p.id)}`, { method: "DELETE" }); await reload(); } }))))) : el("div", { class: "empty small" }, "nenhum ainda — aparecem quando ele percebe um vício de fala (começar sempre igual, perguntar demais…)"),
            el("div", { style: { marginTop: "10px" } }, addInp)),
          el("div", {}, el("h4", {}, `Regras de ambiente (${rules.length})`),
            rules.length ? el("div", { class: "list" }, ...rules.map((r) => el("div", { class: `item ${r.enabled ? "" : "dim"}` }, el("div", {}, el("div", { class: "text" }, el("b", {}, `quando ${r.when_text}`), r.adjust_text ? ` → ${r.adjust_text}` : ""), r.note ? el("div", { class: "small muted", style: { marginTop: "3px" } }, r.note) : null, el("div", { class: "meta" }, el("span", { class: `tag ${r.source === "llm" ? "lay-self" : ""}` }, r.source === "llm" ? "auto-revisão" : "regra"), el("span", {}, `${r.hits} conversas`), r.reason ? el("span", {}, r.reason) : null)),
              el("div", { class: "actions", style: { alignItems: "center" } }, switchEl(r.enabled, async (on) => { await api(`/api/evolution/rules/${encodeURIComponent(r.id)}`, { method: "PUT", body: { enabled: on } }); await reload(); }, "ligar/desligar"), el("button", { class: "btn sm ghost icon", html: ICON.trash, title: "remover", onclick: async () => { await api(`/api/evolution/rules/${encodeURIComponent(r.id)}`, { method: "DELETE" }); await reload(); } }))))) : el("div", { class: "empty small" }, "nenhuma ainda — surgem da rotina: noite com a casa quieta, barulho, grupo, criança por perto"))));
      // ---- travas + pendentes
      const pending = d.pending || [];
      locksCard.replaceChildren(el("h3", {}, "Travas"), el("div", { class: "hint", style: { marginBottom: "8px" } }, "o que a evolução não pode tocar"),
        el("div", { class: "list" }, ...Object.entries(m.lockable).map(([k, label]) => el("div", { class: "row between", style: { padding: "6px 2px" } }, el("span", {}, label), switchEl(m.locks.includes(k), async (on) => { const locks = on ? [...m.locks, k] : m.locks.filter((x) => x !== k); await api("/api/evolution/locks", { method: "PUT", body: { locks } }); await reload(); })))),
        el("div", { class: "sep" }), el("h4", {}, `Aguardando você (${pending.length})`),
        pending.length ? el("div", { class: "list" }, ...pending.map((c) => el("div", { class: "item hl", style: { gridTemplateColumns: "1fr" } }, el("div", {}, el("div", { class: "text" }, el("b", {}, c.label || c.key), c.scope === "perfil" ? ` ${fmtVal(c.before)} → ${fmtVal(c.after)}` : ""), el("div", { class: "small muted", style: { margin: "4px 0" } }, c.reason), el("div", { class: "meta" }, el("span", { class: "score" }, `confiança ${Math.round(c.confidence * 100)}%`), ...(c.evidence || []).slice(0, 2).map((e) => el("span", { class: "chip" }, e)))),
          el("div", { class: "row", style: { marginTop: "8px" } }, el("button", { class: "btn sm primary", onclick: async () => { await api(`/api/evolution/changes/${c.id}/approve`, { method: "POST" }); await reload(); toast("aplicada", "ok"); } }, "aplicar"), el("button", { class: "btn sm ghost", onclick: async () => { await api(`/api/evolution/changes/${c.id}/reject`, { method: "POST" }); await reload(); } }, "não"))))) : el("div", { class: "empty small" }, "nada pendente: as mudanças com evidência forte ele aplica sozinho (e desfaz se piorar)"));
      // ---- linha do tempo
      const changes = (d.changes || []).filter((c) => c.status !== "pendente");
      timelineCard.replaceChildren(el("div", { class: "row between" }, el("h3", {}, "O que ele mudou e por quê"), el("span", { class: "hint" }, "cada mudança guarda a métrica que queria melhorar; se piorar nas falas seguintes, ele mesmo desfaz")),
        changes.length ? el("div", { class: "list" }, ...changes.slice(0, 30).map((c) => { const [stl, cls] = EVO_STATUS[c.status] || [c.status, ""]; return el("div", { class: "item" }, el("div", {},
          el("div", { class: "row", style: { gap: "8px", flexWrap: "wrap" } }, el("span", { class: `sev ${cls || "info"}`, style: cls === "" ? { opacity: 0.7 } : {} }, stl), el("b", {}, c.label || c.key), c.scope === "perfil" || (c.scope || "").startsWith("pessoa") ? el("span", { class: "small" }, `${fmtVal(c.before)} → ${fmtVal(c.after)}`) : el("span", { class: "small muted" }, fmtVal(c.after))),
          el("div", { class: "small", style: { margin: "4px 0" } }, c.reason),
          el("div", { class: "meta" }, `${fmtDate(c.ts)} ${fmtTime(c.ts)}`, el("span", { class: "tag" }, c.goal || ""), el("span", { class: `tag ${c.source === "llm" ? "lay-self" : c.source === "dono" ? "lay-owner" : ""}` }, c.source === "llm" ? "auto-revisão" : c.source === "dono" ? "dono" : "regra"), el("span", { class: "score" }, `confiança ${Math.round(c.confidence * 100)}%`), c.metric ? el("span", { class: "score" }, `métrica ${c.metric}${c.baseline != null ? ` (antes ${Number(c.baseline).toFixed(2)})` : ""}`) : null),
          (c.evidence || []).length ? el("div", { class: "chips", style: { marginTop: "6px" } }, ...c.evidence.slice(0, 4).map((e) => el("span", { class: "chip" }, e))) : null,
          c.effect ? el("div", { class: "small muted", style: { marginTop: "6px" } }, `→ ${c.effect}`) : null),
          el("div", { class: "actions" }, ["aplicada", "confirmada"].includes(c.status) ? el("button", { class: "btn sm ghost", title: "desfazer esta mudança", onclick: async () => { const out = await api(`/api/evolution/changes/${c.id}/revert`, { method: "POST" }); toast(out.effect || out.status, out.status === "revertida" ? "ok" : ""); await reload(); } }, "desfazer") : null)); })) : el("div", { class: "empty" }, "nenhuma mudança ainda — converse com ele; a cada ciclo ele se observa e decide se precisa mudar"));
      // ---- evidências
      const snap = d.snapshot; const cycles = d.cycles || [];
      const series = (fn) => cycles.map(fn).filter((v) => v != null && !Number.isNaN(v));
      evidenceCard.replaceChildren(el("h3", {}, "Evidências da última janela"),
        snap && snap.turns ? el("div", { class: "stack" }, el("div", { class: "grid cols-2", style: { gap: "10px" } },
          el("div", { class: "stat" }, el("span", { class: "num", style: { fontSize: "24px" } }, snap.turns), el("span", { class: "lbl" }, `falas (${snap.voice_turns} por voz)`)),
          el("div", { class: "stat" }, el("span", { class: "num", style: { fontSize: "24px" } }, `${Number(snap.reply_ratio).toFixed(1)}×`), el("span", { class: "lbl" }, "tamanho da resposta vs. a pessoa")),
          el("div", { class: "stat" }, el("span", { class: "num", style: { fontSize: "24px" } }, `${Math.round(snap.neutral_ratio * 100)}%`), el("span", { class: "lbl" }, "respostas neutras")),
          el("div", { class: "stat" }, el("span", { class: "num", style: { fontSize: "24px" } }, `${Math.round(snap.question_ratio * 100)}%`), el("span", { class: "lbl" }, "terminam com pergunta")),
          el("div", { class: "stat" }, el("span", { class: "num", style: { fontSize: "24px" } }, snap.interruptions), el("span", { class: "lbl" }, "interrupções")),
          el("div", { class: "stat" }, el("span", { class: "num", style: { fontSize: "24px" } }, `${Number(snap.latency_p50).toFixed(1)}s`), el("span", { class: "lbl" }, "latência local p50"))),
          el("div", { class: "list" }, ...snap.summary.map((line) => el("div", { class: "small muted" }, line)))) : el("div", { class: "empty small" }, "ainda sem falas novas desde o último ciclo"),
        el("div", { class: "sep" }), el("h4", {}, "Ao longo dos ciclos"),
        el("div", { class: "small muted" }, "parecer humano (0–100)"), sparkline(series((c) => c.goals && c.goals.humano && c.goals.humano.score), { w: 330, h: 48, min: 0, max: 100 }),
        el("div", { class: "small muted", style: { marginTop: "8px" } }, "razão de tamanho das respostas"), sparkline(series((c) => c.metrics && c.metrics.reply_ratio), { w: 330, h: 48, min: 0 }),
        el("div", { class: "small muted", style: { marginTop: "8px" } }, "respostas neutras (%)"), sparkline(series((c) => c.metrics && c.metrics.neutral_ratio != null ? Math.round(c.metrics.neutral_ratio * 100) : null), { w: 330, h: 48, min: 0, max: 100 }));
    };
    render();
    root.replaceChildren(el("div", { class: "grid cols-3", style: { alignItems: "start" } }, goalsCard, envCard), el("div", { class: "grid cols-3", style: { marginTop: "16px", alignItems: "start" } }, fundCard, locksCard),
      el("div", { class: "grid cols-3", style: { marginTop: "16px", alignItems: "start" } }, timelineCard, evidenceCard));
    S.refreshers.add(debounce(async (kind) => { if (["evolution", "profile", "reply", "transcript", "presence"].includes(kind)) await reload(); }, 400));
  }

  // ================================================================== CÓDIGO (software auto-evolutivo)
  const SC_STATUS = {
    gerando: ["gerando", "run"], validando: ["testando", "run"], pronta: ["pronta", "good"], com_falhas: ["testes falharam", "warn"],
    bloqueada: ["aguarda autorização", "warn"], aplicada: ["aplicada", "accent"], confirmada: ["no ar", "good"], rejeitada: ["recusada", "mute"],
    revertida: ["desfeita", "crit"], desatualizada: ["desatualizada", "warn"], erro: ["erro", "crit"], sem_mudanca: ["nada a mudar", "info"], cancelada: ["cancelada", "mute"],
  };
  const SC_INTENT = { nova: ["nova", "info"], na_fila: ["na fila", "run"], analisando: ["analisando", "run"], proposta: ["com proposta", "good"], falhou: ["falhou", "crit"],
    descartada: ["descartada", "mute"], aplicada: ["aplicada", "accent"], sem_mudanca: ["nada a mudar", "info"] };
  const SC_SOURCE = { dono: "👤 dono", painel: "🖥 painel", voz: "🎙 voz", cli: "⌨ terminal", erro: "⚠ erro observado", "cérebro": "🧠 o próprio Bip" };
  const SC_KIND = { corrigir: ["Corrigir", "algo que está errado"], feature: ["Criar", "uma feature nova"], melhoria: ["Melhorar", "algo que já existe"] };
  const SC_STAGES = [["contexto", "Contexto", "lê o mapa do projeto e escolhe os arquivos"], ["proposta", "Proposta", "o modelo escreve a mudança"],
    ["aplicação", "Aplicação", "aplica em memória, trecho a trecho"], ["riscos", "Riscos", "procura operações sensíveis"],
    ["sandbox", "Testes", "compila e roda a suíte numa cópia isolada"], ["pronta", "Pronta", "aguardando você"]];
  const SC_EXAMPLES = [
    ["corrigir", "A visão às vezes descreve a mesma cena duas vezes seguidas", "Quando nada muda na câmera, o Bip descreve de novo depois de poucos segundos."],
    ["feature", "Comando /piada que conta uma piada curta do repertório do Bip", "Uma piada por vez, sem repetir as últimas cinco; funciona no terminal e no chat."],
    ["melhoria", "Respostas mais curtas quando for tarde da noite", "Depois das 22h, frases mais curtas e voz mais calma."],
  ];
  const fill = (node, ...kids) => node.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
  const usd = (v) => v == null ? "—" : `US$ ${Number(v) < 0.01 && Number(v) > 0 ? Number(v).toFixed(4) : Number(v).toFixed(2)}`;
  const ago = (ts) => { if (!ts) return "—"; const s = Math.max(0, Date.now() / 1000 - ts); if (s < 60) return "agora"; if (s < 3600) return `há ${Math.round(s / 60)} min`; if (s < 86400) return `há ${Math.round(s / 3600)} h`; return fmtDate(new Date(ts * 1000).toISOString()); };
  const badge = (map, status) => { const [label, cls] = map[status] || [status, "mute"]; return el("span", { class: `badge ${cls}` }, cls === "run" ? el("i", { class: "pulse" }) : null, label); };
  const riskChip = (r) => r ? el("span", { class: `badge risk-${r}` }, `risco ${r === "medio" ? "médio" : r}`) : null;

  function diffView(diff) {
    // diff unificado → blocos por arquivo, com números de linha e cores (verde = entra, vermelho = sai)
    const files = []; let cur = null; let oldNo = 0; let newNo = 0;
    for (const line of String(diff || "").split("\n")) {
      if (line.startsWith("--- ")) { cur = { path: "", oldPath: line.slice(4).replace(/^a\//, ""), rows: [], add: 0, del: 0 }; files.push(cur); continue; }
      if (line.startsWith("+++ ") && cur) { const p = line.slice(4).replace(/^b\//, ""); cur.path = p === "/dev/null" ? cur.oldPath : p; cur.created = cur.oldPath === "/dev/null"; cur.deleted = p === "/dev/null"; continue; }
      if (!cur) continue;
      const m = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)$/.exec(line);
      if (m) { oldNo = Number(m[1]); newNo = Number(m[2]); cur.rows.push(["hunk", "", "", line]); continue; }
      if (line.startsWith("+")) { cur.rows.push(["add", "", newNo++, line.slice(1)]); cur.add++; }
      else if (line.startsWith("-")) { cur.rows.push(["del", oldNo++, "", line.slice(1)]); cur.del++; }
      else if (line.startsWith(" ")) { cur.rows.push(["ctx", oldNo++, newNo++, line.slice(1)]); }
      else if (line.startsWith("\\")) { cur.rows.push(["hunk", "", "", line]); }
    }
    if (!files.length) return el("div", { class: "empty small" }, "sem diff");
    return el("div", { class: "diff-files" }, ...files.map((f, i) => {
      const body = el("div", { class: "diff" }, ...f.rows.map(([k, a, b, t]) => el("div", { class: `dl ${k}` },
        el("span", { class: "ln" }, a), el("span", { class: "ln" }, b), el("span", { class: "sg" }, k === "add" ? "+" : k === "del" ? "−" : ""), el("code", {}, t))));
      const head = el("button", { class: "diff-head", onclick: () => body.classList.toggle("hidden") },
        el("span", { class: "fp" }, f.path), f.created ? el("span", { class: "badge good" }, "novo") : null, f.deleted ? el("span", { class: "badge crit" }, "apagado") : null,
        el("span", { class: "spacer" }), el("span", { class: "plus" }, `+${f.add}`), el("span", { class: "minus" }, `−${f.del}`));
      if (i > 3) body.classList.add("hidden");
      return el("div", { class: "diff-file" }, head, body);
    }));
  }

  function stepper(stage, status) {
    const idx = SC_STAGES.findIndex(([k]) => k === stage);
    const failed = ["erro", "cancelada"].includes(status);
    return el("div", { class: "stepper" }, ...SC_STAGES.map(([k, label, desc], i) => {
      let cls = "todo";
      if (status === "pronta" || (i < idx)) cls = "done";
      if (i === idx && !["pronta"].includes(status)) cls = failed ? "fail" : "active";
      if (k === "pronta" && status === "pronta") cls = "done";
      return el("div", { class: `step ${cls}`, title: desc }, el("span", { class: "dotc" }, cls === "done" ? el("span", { html: ICON.check }) : String(i + 1)), el("span", { class: "lab" }, label));
    }));
  }

  // ---- reinício: sobreposição até o Bip voltar (o boot_id muda), em qualquer página
  let restartShown = false;
  function restartOverlay(reason) {
    if (restartShown) return; restartShown = true;
    const before = S.state && S.state.boot_id;
    const steps = [["aplicar", "Mudança aplicada com backup"], ["parar", "Desligando câmera, voz e event loop"], ["subir", "Subindo com o código novo"], ["confirmar", "Confirmando que está tudo de pé"]];
    const list = el("div", { class: "rs-steps" }, ...steps.map(([k, t], i) => el("div", { class: `rs-step ${i === 0 ? "done" : i === 1 ? "active" : ""}`, dataset: { k } }, el("i"), t)));
    const msg = el("div", { class: "small muted" }, reason || "");
    const box = el("div", { class: "rs-overlay" }, el("div", { class: "rs-card" },
      el("div", { class: "rs-face", html: '<svg viewBox="0 0 64 64" width="72" height="72"><g class="rs-eyes"><circle cx="22" cy="28" r="8" fill="#f2c14e"/><circle cx="42" cy="28" r="8" fill="#f2c14e"/></g><path d="M22 44q10 8 20 0" stroke="#f2c14e" stroke-width="4" fill="none" stroke-linecap="round"/></svg>' }),
      el("h3", {}, `${(S.state && S.state.robot) || "Bip"} está reiniciando`), msg, list, el("div", { class: "rs-bar" }, el("i"))));
    document.body.append(box);
    const set = (k, cls) => { const n = list.querySelector(`[data-k="${k}"]`); if (n) n.className = `rs-step ${cls}`; };
    let down = false; const t0 = Date.now();
    const tick = async () => {
      let st = null; try { st = await api("/api/state"); } catch { st = null; }
      if (!st) { if (!down) { down = true; set("parar", "done"); set("subir", "active"); } }
      else if (st.boot_id && st.boot_id !== before) {
        set("parar", "done"); set("subir", "done"); set("confirmar", "active"); S.state = st;
        const sc = st.selfcode || {};
        const boot = sc.boot || {};
        if (boot.result === "rolled_back" || boot.result === "rollback_failed") { set("confirmar", "fail"); msg.textContent = "A mudança impediu o Bip de subir — o supervisor voltou ao código anterior."; }
        else { msg.textContent = "Voltou! Recarregando o painel…"; }
        setTimeout(() => { if (boot.result !== "confirmando") set("confirmar", boot.result === "rolled_back" ? "fail" : "done"); setTimeout(() => location.reload(), 1600); }, 900);
        return;
      }
      if (Date.now() - t0 > 120000) { msg.textContent = "Está demorando mais que o normal. Veja o terminal do Bip (o supervisor mostra o erro e desfaz se precisar)."; }
      setTimeout(tick, down ? 700 : 900);
    };
    setTimeout(tick, 1200);
  }

  async function pageCodigo(root, arg) {
    let d;
    try { d = await api("/api/selfcode"); } catch (e) { root.replaceChildren(el("div", { class: "card" }, el("h3", {}, "Código auto-evolutivo"), el("div", { class: "empty" }, e.message))); return; }
    let sel = arg ? Number(arg) : null; let detail = null; let kind = "corrigir"; const live = []; let loadingDetail = false;
    let reportSelected = null;
    const pickDefault = () => { const p = d.proposals.find((x) => ["pronta", "com_falhas", "bloqueada"].includes(x.status)) || d.proposals.find((x) => ["gerando", "validando"].includes(x.status)) || d.proposals[0]; return p ? p.id : null; };
    if (!sel) sel = pickDefault();
    const loadDetail = async () => { if (!sel) { detail = null; return; } loadingDetail = true; try { detail = await api(`/api/selfcode/proposals/${sel}`); } catch { detail = null; } loadingDetail = false; };
    await loadDetail();

    const hero = el("div", { class: "card sc-hero span-2" }); const composer = el("div", { class: "card" });
    const runCard = el("div", { class: "card sc-run" }); const listCard = el("div", { class: "card" }); const detailCard = el("div", { class: "card span-2" });
    const intentsCard = el("div", { class: "card" }); const reportCard = el("div", { class: "card sc-report" });

    const renderHero = () => {
      const review = d.proposals.filter((p) => ["pronta", "com_falhas", "bloqueada"].includes(p.status)).length;
      const live_ = d.proposals.filter((p) => p.status === "confirmada").length;
      fill(hero, 
        el("div", { class: "row between" }, el("h3", {}, "Software auto-evolutivo"),
          el("div", { class: "chips" },
            el("span", { class: `chip ${d.available ? "accent" : ""}`, title: "modelo de código (ROBO_SELFCODE_MODEL)" }, "⌘ ", `${d.model} · esforço ${d.effort}`),
            el("span", { class: `chip ${d.supervised ? "" : "warn"}`, title: d.supervised ? "o supervisor desfaz sozinho uma mudança que impeça o Bip de subir" : "rode pelo ./scripts/robo-sim (ou robo-painel) para ter rollback automático" }, d.supervised ? "🛡 rollback automático" : "⚠ sem supervisor"),
            d.run_tests ? el("span", { class: "chip" }, "🧪 testes no sandbox") : el("span", { class: "chip warn" }, "testes desligados"))),
        el("p", { class: "sc-lede" }, "O Bip levanta uma intenção — ", el("b", {}, "“preciso corrigir X”"), ", ", el("b", {}, "“preciso de uma feature Y”"),
          " — e o modelo de código lê o projeto, escreve a mudança e a testa numa cópia isolada. Nada muda sem você: aprove aqui e ele aplica com backup e reinicia."),
        !d.available ? el("div", { class: "notice warn" }, el("span", { html: ICON.warn }), "Sem OPENAI_API_KEY: as intenções ficam anotadas, mas a análise só roda com a chave configurada no .env.") : null,
        el("div", { class: "sc-flow" }, ...[["🧠", "Intenção", "você, a voz ou um erro que se repete"], ["⌘", "Análise", d.model], ["🧪", "Sandbox", "compila e roda os testes"], ["👀", "Você revisa", "diff, riscos e custo"], ["↻", "Reinício", "backup + supervisor"], ["★", "No ar", "ou rollback sozinho"]].map(([i, t, s_], k) =>
          el("div", { class: "sc-flow-step" }, el("span", { class: "ic" }, i), el("div", {}, el("b", {}, t), el("small", {}, s_)), k < 5 ? el("span", { class: "ar" }, "→") : null))),
        el("div", { class: "sc-stats" },
          el("div", { class: "stat" }, el("span", { class: "num" }, review), el("span", { class: "lbl" }, "aguardando você")),
          el("div", { class: "stat" }, el("span", { class: "num" }, live_), el("span", { class: "lbl" }, "mudanças no ar")),
          el("div", { class: "stat" }, el("span", { class: "num" }, `${d.runs_today}/${d.max_runs_per_day}`), el("span", { class: "lbl" }, "análises hoje (automáticas)")),
          el("div", { class: "stat" }, el("span", { class: "num" }, usd(d.total_cost_usd)), el("span", { class: "lbl" }, `gasto estimado (US$ ${d.prices.input}/${d.prices.output} por 1M tokens)`))),
        d.boot && d.boot.result && d.boot.result !== "confirmando" ? el("div", { class: `notice ${d.boot.result === "ok" ? "good" : "crit"}` },
          el("span", { html: d.boot.result === "ok" ? ICON.check : ICON.warn }),
          d.boot.result === "ok" ? `Último reinício: subiu com “${d.boot.title || "a mudança"}”.` : `Último reinício: a mudança “${d.boot.title || ""}” impediu o Bip de subir e foi desfeita automaticamente.`) : null);
    };

    const renderComposer = () => {
      const title = el("input", { class: "input", placeholder: kind === "corrigir" ? "o que está errado? ex.: a visão trava quando o gato aparece" : kind === "feature" ? "o que criar? ex.: um modo noturno com voz baixa" : "o que melhorar? ex.: responder mais rápido" });
      const desc = el("textarea", { class: "input", placeholder: "detalhes (opcional): quando acontece, o que você espera, exemplos…", rows: 3 });
      const seg = el("div", { class: "seg" }, ...Object.entries(SC_KIND).map(([k, [t, s]]) => el("button", { class: `seg-b ${k === kind ? "on" : ""}`, title: s, onclick: () => { kind = k; renderComposer(); } }, t)));
      const mic = speech.supported() ? el("button", { class: "btn ghost icon", html: ICON.mic, title: "ditar", onclick: () => { mic.classList.add("recording"); speech.listen((txt) => { desc.value = txt; }, () => mic.classList.remove("recording")); } }) : null;
      const go = el("button", { class: "btn primary", html: ICON.spark + " Pedir ao Bip", onclick: async () => {
        const t = title.value.trim(); if (t.length < 4) { toast("descreva a intenção", "err"); title.focus(); return; }
        go.disabled = true;
        try { const r = await api("/api/selfcode/intents", { body: { kind, title: t, description: desc.value.trim() } }); d = r.state; title.value = ""; desc.value = "";
          toast(r.intent.duplicate ? `já existe: intenção #${r.intent.id}` : r.intent.error ? r.intent.error : `intenção #${r.intent.id} na fila — o ${d.model} vai analisar`, r.intent.error ? "" : "ok"); renderAll(); }
        catch (e) { toast(e.message, "err"); } go.disabled = false; } });
      title.onkeydown = (e) => { if (e.key === "Enter") go.click(); };
      fill(composer, el("h3", {}, "Nova intenção"), el("div", { class: "stack" }, seg, title, el("div", { class: "row", style: { alignItems: "flex-start" } }, desc, mic),
        el("div", { class: "row between" }, el("span", { class: "hint" }, "ou fale: “Bip, corrige no seu código…”"), go),
        el("div", { class: "sep" }), el("div", { class: "small muted" }, "exemplos"),
        el("div", { class: "chips" }, ...SC_EXAMPLES.map(([k, t, ds]) => el("button", { class: "chip ex", onclick: () => { kind = k; renderComposer(); const [ti, de] = $$("input.input, textarea.input", composer); ti.value = t; de.value = ds; } }, `${SC_KIND[k][0]}: ${t}`)))));
    };

    const renderRun = () => {
      const cur = d.current;
      if (!cur) {
        const last = d.proposals[0];
        fill(runCard, el("div", { class: "row between" }, el("h3", {}, "Pipeline"), d.queued ? el("span", { class: "badge run" }, el("i", { class: "pulse" }), `${d.queued} na fila`) : el("span", { class: "hint" }, "ocioso")),
          el("div", { class: "sc-idle" }, el("div", { class: "sc-idle-ring" }, el("span", { html: ICON.spark })), el("div", {}, el("b", {}, "Pronto para a próxima intenção"),
            el("div", { class: "small muted" }, last ? `última proposta: #${last.id} ${SC_STATUS[last.status] ? SC_STATUS[last.status][0] : last.status} ${ago(last.updated_at)}` : "nenhuma proposta ainda"))));
        return;
      }
      const prop = d.proposals.find((p) => p.id === cur.proposal_id);
      fill(runCard, el("div", { class: "row between" }, el("h3", {}, "Pipeline"), el("div", { class: "row" }, el("span", { class: "badge run" }, el("i", { class: "pulse" }), `${Math.round(cur.elapsed_s)} s`),
          el("button", { class: "btn sm ghost", html: ICON.stop + " cancelar", onclick: async () => { await api("/api/selfcode/cancel", { method: "POST" }); toast("cancelando…"); } }))),
        el("div", { class: "sc-run-title" }, el("span", { class: "muted" }, `#${cur.intent_id} `), cur.title || ""),
        stepper(cur.stage, prop ? prop.status : "gerando"),
        el("div", { class: "sc-live mono" }, ...(live.length ? live.slice(-7) : [{ stage: cur.stage, message: cur.message, level: "info" }]).map((l) => el("div", { class: `ll ${l.level}` }, el("span", { class: "st" }, l.stage), l.message))));
    };

    const renderReport = () => {
      const iid = reportSelected || (d.current && d.current.intent_id) || (detail && detail.intent_id) || (d.intents[0] && d.intents[0].id);
      const r = (d.reports || []).find((x) => x.intent_id === iid);
      if (!r) { fill(reportCard, el("h3", {}, "Estado da intenção"), el("div", { class: "hint" }, "nenhuma intenção registrada")); return; }
      const cls = { normal: "info", atraso: "warn", fila_bloqueada: "crit", erro: "warn", bug: "crit" }[r.sinal] || "info";
      const label = { normal: "sem problema detectado", atraso: "possível travamento", fila_bloqueada: "fila bloqueada", erro: "erro", bug: "bug" }[r.sinal] || r.sinal;
      const when = (ts) => ts ? `${fmtDate(new Date(ts * 1000).toISOString())} ${fmtTime(new Date(ts * 1000).toISOString())}` : "pendente";
      fill(reportCard, el("div", { class: "row between" }, el("h3", {}, `Estado da intenção #${iid}`), el("span", { class: `badge ${cls}` }, label)),
        el("div", { class: "row between" }, el("b", {}, r.etapa), el("span", { class: "score" }, `${r.percentual}%`)),
        el("progress", { value: r.percentual, max: 100, style: { width: "100%", accentColor: "var(--data)" } }),
        el("div", { class: `notice ${cls}` }, r.diagnostico, r.sem_avanco_s != null ? ` · sem avanço há ${Math.round(r.sem_avanco_s)} s${r.limite_s ? ` (referência: ${Math.round(r.limite_s)} s)` : ""}` : ""),
        el("div", { class: "chips", style: { marginTop: "12px" } }, ...r.marcos.map((m) => el("span", { class: `chip ${m.ts ? "accent" : ""}`, title: when(m.ts) }, `${m.nome}: ${when(m.ts)}`))),
        el("h4", { style: { marginTop: "14px" } }, "Últimos eventos"),
        r.eventos.length ? el("div", { class: "sc-live mono" }, ...r.eventos.map((e) => el("div", { class: `ll ${e.level}` }, el("span", { class: "st" }, `${when(e.ts)} · ${e.stage || "—"}`), e.message))) : el("div", { class: "hint" }, "sem eventos ainda"));
    };

    const renderList = () => {
      const items = d.proposals;
      fill(listCard, el("div", { class: "row between" }, el("h3", {}, `Propostas (${items.length})`), el("span", { class: "hint" }, "mais recentes primeiro")),
        items.length ? el("div", { class: "list sc-list" }, ...items.map((p) => { const v = p.validation || {}; return el("button", { class: `sc-item ${p.id === sel ? "sel" : ""}`, onclick: async () => { sel = p.id; location.hash = `#/codigo/${p.id}`; } },
          el("div", { class: "row between" }, el("span", { class: "pid" }, `#${p.id}`), badge(SC_STATUS, p.status)),
          el("div", { class: "ttl" }, p.summary || p.intent_title || p.error || "—"), p.summary && p.intent_title ? el("div", { class: "small muted" }, `${SC_KIND[p.intent_kind] ? SC_KIND[p.intent_kind][0] : ""}: ${p.intent_title}`) : null,
          el("div", { class: "meta" }, riskChip(p.risk), p.files && p.files.length ? el("span", {}, `${p.files.length} arquivo${p.files.length > 1 ? "s" : ""}`) : null,
            v.summary ? el("span", { class: v.ok ? "ok" : v.stage === "bloqueada" ? "" : "bad" }, v.ok ? "✓ testes" : v.stage === "bloqueada" ? "⏸ testes" : "✗ testes") : null, p.cost_usd != null ? el("span", { class: "score" }, usd(p.cost_usd)) : null, el("span", {}, ago(p.ts)))); }))
          : el("div", { class: "empty small" }, "nenhuma proposta ainda — peça algo ao lado, por voz, ou espere o Bip notar um erro que se repete"));
    };

    const act = async (path, body, okMsg) => { try { const r = await api(`/api/selfcode/proposals/${sel}/${path}`, { body: body || {} }); if (r.restarting) restartOverlay(okMsg); else if (okMsg) toast(okMsg, "ok"); await reload(); return r; } catch (e) { toast(e.message, "err"); return null; } };
    const approveModal = (force) => {
      const n = (detail.files || []).length;
      modal.open([el("h3", {}, force ? "Aplicar mesmo assim?" : "Aplicar e reiniciar?"),
        el("p", { class: "muted" }, force ? "Os testes não passaram (ou não rodaram). O Bip faz backup, aplica e reinicia; se não subir, o supervisor desfaz sozinho — mas um erro que não impede a inicialização vai ficar no ar até você desfazer."
          : `O Bip faz backup de ${n} arquivo${n > 1 ? "s" : ""}, aplica a mudança e reinicia. Se ele não conseguir subir, o supervisor volta o código anterior sozinho.`),
        el("div", { class: "row", style: { justifyContent: "flex-end" } }, el("button", { class: "btn ghost", onclick: modal.close }, "Cancelar"),
          el("button", { class: `btn ${force ? "danger" : "primary"}`, html: ICON.check + (force ? " Aplicar mesmo assim" : " Aplicar e reiniciar"), onclick: async () => { modal.close(); await act("approve", { force }, `aplicando a proposta #${sel}`); } }))]);
    };
    const regenModal = () => {
      const ta = el("textarea", { class: "input", rows: 4, placeholder: "o que mudar nesta versão? ex.: “não mexa no painel, só no simulador” ou “use o event loop em vez de uma thread nova”" });
      modal.open([el("h3", {}, "Pedir outra versão"), el("p", { class: "muted small" }, "O modelo recebe a proposta atual e o seu pedido, e gera uma nova (que passa de novo pelos testes)."), ta,
        el("div", { class: "row", style: { justifyContent: "flex-end" } }, el("button", { class: "btn ghost", onclick: modal.close }, "Cancelar"),
          el("button", { class: "btn primary", html: ICON.send + " Gerar nova versão", onclick: async () => { modal.close(); await act("regenerate", { feedback: ta.value.trim() }, "gerando outra versão"); } }))]);
      setTimeout(() => ta.focus(), 50);
    };

    const renderDetail = () => {
      if (!detail) { fill(detailCard, el("h3", {}, "Proposta"), el("div", { class: "empty" }, loadingDetail ? "carregando…" : "selecione uma proposta")); return; }
      const p = detail; const v = p.validation || {}; const u = p.usage || {}; const it = p.intent || {};
      const buttons = [];
      if (p.status === "pronta") buttons.push(el("button", { class: "btn primary", html: ICON.check + " Aprovar e reiniciar", disabled: !p.can_approve, onclick: () => approveModal(false) }));
      if (p.status === "bloqueada") buttons.push(el("button", { class: "btn primary", html: ICON.spark + " Autorizar testes", onclick: () => act("validate", {}, "rodando os testes no sandbox") }));
      if (p.can_force) buttons.push(el("button", { class: "btn danger", onclick: () => approveModal(true) }, "Aplicar mesmo assim"));
      if (["pronta", "com_falhas", "bloqueada", "desatualizada", "erro", "sem_mudanca", "rejeitada", "revertida", "cancelada"].includes(p.status)) buttons.push(el("button", { class: "btn", html: ICON.edit + " Pedir outra versão", onclick: regenModal }));
      if (["pronta", "com_falhas", "bloqueada", "desatualizada"].includes(p.status)) buttons.push(el("button", { class: "btn ghost", onclick: () => act("reject", {}, "proposta recusada") }, "Recusar"));
      if (p.can_revert) buttons.push(el("button", { class: "btn danger", onclick: () => confirmBox("Desfazer esta mudança?", "Os arquivos voltam ao que eram antes dela (com backup do estado atual) e o Bip reinicia.", () => act("revert", {}, `desfazendo a proposta #${sel}`), "Desfazer e reiniciar") }, "Desfazer"));
      const warnings = p.warnings || [];
      const tests = v && v.stage ? el("div", { class: `sc-tests ${v.ok ? "ok" : v.stage === "bloqueada" ? "wait" : "bad"}` },
        el("div", { class: "row between" }, el("b", {}, v.ok ? "Testes passaram" : v.stage === "bloqueada" ? "Testes aguardando autorização" : v.stage === "compilacao" ? "Não compila" : "Testes falharam"), el("span", { class: "score" }, v.duration_s ? `${v.duration_s}s no sandbox` : "")),
        el("div", { class: "small" }, v.summary || ""),
        v.passed || v.failed ? el("div", { class: "sc-testbar" }, el("i", { class: "pass", style: { flex: v.passed || 0 } }), el("i", { class: "fail", style: { flex: (v.new_failures || []).length || 0 } }), el("i", { class: "pre", style: { flex: (v.preexisting || []).length || 0 } })) : null,
        v.passed || v.failed ? el("div", { class: "legend" }, el("span", {}, el("i", { style: { background: "var(--status-good)" } }), `${v.passed} passaram`), (v.new_failures || []).length ? el("span", {}, el("i", { style: { background: "var(--status-crit)" } }), `${v.new_failures.length} quebraram`) : null, (v.preexisting || []).length ? el("span", {}, el("i", { style: { background: "var(--text-muted)" } }), `${v.preexisting.length} já falhavam`) : null) : null,
        (v.compile_errors || []).map((c) => el("div", { class: "mono small bad" }, `${c.file}: ${c.error}`)),
        (v.new_failures || []).length ? el("div", { class: "mono small" }, ...(v.new_failures || []).slice(0, 8).map((f) => el("div", {}, `✗ ${f}`))) : null,
        (v.notes || []).map((n) => el("div", { class: "small muted" }, n)),
        v.output_tail && !v.ok ? el("details", {}, el("summary", { class: "small" }, "saída do pytest"), el("pre", { class: "prompt" }, v.output_tail.slice(-6000))) : null) : null;
      fill(detailCard, 
        el("div", { class: "row between", style: { alignItems: "flex-start" } },
          el("div", { style: { minWidth: 0, flex: 1 } }, el("div", { class: "row", style: { gap: "8px" } }, el("span", { class: "pid big" }, `#${p.id}`), badge(SC_STATUS, p.status), riskChip(p.risk), p.parent_id ? el("span", { class: "chip" }, `versão de #${p.parent_id}`) : null),
            el("h4", { class: "sc-title" }, p.summary || (p.status === "gerando" ? "gerando a proposta…" : "—")),
            el("div", { class: "small muted" }, `${SC_KIND[it.kind] ? SC_KIND[it.kind][0] : it.kind}: ${it.title || ""} · ${SC_SOURCE[it.source] || it.source || ""}`)),
          el("div", { class: "sc-cost" }, el("div", { class: "num" }, usd(u.cost_usd)), el("div", { class: "lbl" }, `${p.model || ""} · ${u.calls || 0} chamadas · ${p.rounds || 0} rodada${p.rounds === 1 ? "" : "s"}`),
            el("div", { class: "lbl" }, u.input_tokens ? `${Math.round(u.input_tokens / 1000)}k entrada · ${Math.round((u.output_tokens || 0) / 1000)}k saída` : ""))),
        buttons.length ? el("div", { class: "row sc-actions" }, ...buttons) : null,
        (p.stale || []).length ? el("div", { class: "notice warn" }, el("span", { html: ICON.warn }), `O código mudou desde a análise (${p.stale.join(", ")}). Peça outra versão.`) : null,
        p.error && !["pronta"].includes(p.status) ? el("div", { class: `notice ${p.status === "revertida" || p.status === "erro" ? "crit" : "warn"}` }, el("span", { html: ICON.warn }), el("div", { class: "pre-wrap" }, p.error)) : null,
        el("div", { class: "grid cols-2 sc-why" },
          el("div", {}, el("h4", {}, "Por quê"), el("div", { class: "small pre-wrap" }, p.rationale || "—"), p.test_plan ? el("div", { class: "small muted", style: { marginTop: "8px" } }, "🧪 ", p.test_plan) : null,
            p.notes ? el("div", { class: "notice info", style: { marginTop: "10px" } }, el("span", { html: ICON.info }), el("div", { class: "pre-wrap" }, p.notes)) : null),
          el("div", {}, tests || el("div", { class: "small muted" }, "ainda sem validação"),
            warnings.length ? el("div", { class: "sc-warn" }, el("h4", {}, `Riscos (${warnings.length})`), ...warnings.slice(0, 10).map((w) => el("div", { class: "row small", style: { gap: "6px" } }, el("span", { class: `badge risk-${w.level}` }, w.level === "medio" ? "médio" : w.level), el("span", { class: "mono" }, `${w.file}${w.line ? `:${w.line}` : ""}`), el("span", {}, w.label)))) : null)),
        (p.files || []).length ? el("div", { class: "sc-files" }, ...(p.files || []).map((f) => el("span", { class: `chip ${f.sensitive ? "warn" : ""}`, title: f.sensitive ? "parte sensível" : "" }, el("span", { class: "mono" }, f.path), el("span", { class: "plus" }, `+${f.added}`), el("span", { class: "minus" }, `−${f.removed}`)))) : null,
        p.diff ? diffView(p.diff) : null,
        (p.logs || []).length ? el("details", { class: "sc-logs" }, el("summary", { class: "small" }, `registro (${p.logs.length})`), el("div", { class: "sc-live mono" }, ...p.logs.slice(-60).map((l) => el("div", { class: `ll ${l.level}` }, el("span", { class: "st" }, `${fmtTime(new Date(l.ts * 1000).toISOString())} ${l.stage || ""}`), l.message)))) : null);
    };

    const renderIntents = () => {
      const items = d.intents;
      fill(intentsCard, el("h3", {}, `Intenções (${items.length})`),
        items.length ? el("div", { class: "list" }, ...items.slice(0, 20).map((i) => el("div", { class: "item" }, el("div", { style: { minWidth: 0 } },
          el("div", { class: "row", style: { gap: "6px" } }, el("span", { class: "pid" }, `#${i.id}`), badge(SC_INTENT, i.status), el("span", { class: "small muted" }, SC_KIND[i.kind] ? SC_KIND[i.kind][0] : i.kind)),
          el("button", { class: "btn sm ghost", style: { marginTop: "4px", whiteSpace: "normal", textAlign: "left" }, onclick: () => { reportSelected = i.id; renderReport(); } }, `Ver estado: ${i.title}`),
          el("div", { class: "meta" }, el("span", {}, SC_SOURCE[i.source] || i.source), el("span", {}, ago(i.ts)), i.has_trace ? el("span", { class: "chip warn" }, "traceback") : null),
          i.error ? el("div", { class: "small muted", style: { marginTop: "4px" } }, i.error) : null),
          el("div", { class: "actions" }, ["nova", "falhou"].includes(i.status) ? el("button", { class: "btn sm", title: "analisar agora", onclick: async () => { try { await api(`/api/selfcode/intents/${i.id}/analyze`, { method: "POST" }); await reload(); } catch (e) { toast(e.message, "err"); } } }, "analisar") : null,
            !["descartada", "aplicada"].includes(i.status) ? el("button", { class: "btn sm ghost icon", html: ICON.trash, title: "descartar", onclick: async () => { await api(`/api/selfcode/intents/${i.id}/dismiss`, { method: "POST" }); await reload(); } }) : null)))) : el("div", { class: "empty small" }, "nenhuma intenção ainda"));
    };

    const renderAll = () => { renderHero(); renderComposer(); renderRun(); renderList(); renderDetail(); renderIntents(); renderReport(); };
    const reload = async () => { d = await api("/api/selfcode"); if (!sel) sel = pickDefault(); await loadDetail(); renderHero(); renderRun(); renderList(); renderDetail(); renderIntents(); renderReport(); };
    renderAll();
    root.replaceChildren(el("div", { class: "grid cols-3", style: { alignItems: "start" } }, hero, composer),
      el("div", { class: "grid cols-3", style: { marginTop: "16px", alignItems: "start" } }, runCard, el("div", { class: "span-2 grid", style: { gap: "16px" } }, listCard)),
      el("div", { style: { marginTop: "16px" } }, reportCard),
      el("div", { class: "grid cols-3", style: { marginTop: "16px", alignItems: "start" } }, detailCard, intentsCard));
    const debounced = debounce(reload, 350);
    S.refreshers.add((kind, data) => {
      if (kind !== "selfcode" || !data) return;
      if (data.kind === "stage") { live.push(data); if (live.length > 40) live.shift(); if (d.current && d.current.proposal_id === data.proposal_id) { d.current.stage = data.stage; d.current.message = data.message; } renderRun(); if (data.proposal_id === sel) debounced(); return; }
      if (["proposal", "intent", "applied", "reverted", "boot", "erro"].includes(data.kind)) { if (data.kind === "proposal" && data.proposal && !sel) sel = data.proposal.id; debounced(); }
    });
    let ticks = 0;
    const timer = setInterval(() => { if (S.page !== "codigo") { clearInterval(timer); return; } if (d.current) { d.current.elapsed_s += 1; renderRun(); } if (++ticks % 10 === 0) reload().catch((e) => console.warn(e)); }, 1000);
  }

  // ------------------------------------------------------------------ roteamento
  const PAGES = { inicio: pageInicio, personalidade: pagePersonalidade, cerebro: pageCerebro, familia: pageFamilia, sentimento: pageSentimento, evolucao: pageEvolucao, codigo: pageCodigo, ferramentas: pageFerramentas, placas: pagePlacas, cameras: pageCameras, malha: pageMalha, casa3d: pageCasa3d };
  const TITLES = { inicio: ["Início", "o que o robô está vivendo agora"], personalidade: ["Personalidade", "voz, humanidade, personalidade e inteligência — aplicados de verdade ao cérebro"], cerebro: ["Cérebro", "tudo que ele aprendeu: pessoas, fatos e histórias — busque e edite por voz"], familia: ["Família", "modo parental: crianças da casa, restrições e acompanhamento do desenvolvimento"], sentimento: ["Sentimentos", "o que ele percebe em quem fala — e o que ele mesmo sente, por pessoa"], evolucao: ["Evolução", "ele olha para si mesmo, propõe e aplica mudanças no próprio jeito — com limites seus"], codigo: ["Código", "ele propõe mudanças no próprio software — você revisa o diff, aprova, e ele reinicia aplicando"], ferramentas: ["Ferramentas", "o que o Bip pode fazer no mundo — internet, lembretes, listas, telas da casa, desenhar — e quem pode pedir cada coisa"], placas: ["Placas", "os ESP e sensores da casa — ligue na USB, dê nome e função, e veja quem está online"], cameras: ["Câmeras", "as câmeras de segurança da casa — por onde o Bip vê cada cômodo"], malha: ["Malha", "o rádio LoRa do Bip (Meshtastic): quem anda pela malha, conversa com a família sem internet e o rosto no OLED da placa"], casa3d: ["Casa 3D", "a planta da casa em 3D, montada a partir de um vídeo narrado — passeie por ela e arrume os móveis"] };
  // Casa 3D: a tela mora em /static/casa3d/page.js (módulo à parte, com o three.js); daqui vai só a ponte para os utilitários do painel
  async function pageCasa3d(root, arg) {
    const mod = await import("/static/casa3d/page.js");
    return mod.default(root, arg, { el, api, toast, modal, drawer, confirmBox, debounce, esc, fmtTime, S, ICON, $, $$ });
  }
  // ================================================================== FERRAMENTAS
  async function pageFerramentas(root) {
    let d;
    try { d = await api("/api/tools"); } catch (e) { root.replaceChildren(el("div", { class: "card" }, el("h3", {}, "Ferramentas"), el("div", { class: "empty" }, e.message))); return; }
    const LVL = { livre: "todo mundo", casa: "quem o Bip conhece", dono: "só o dono" };
    const when = (ts) => fmtTime(new Date(ts * 1000).toISOString());
    const head = el("div", { class: "card span-2" });
    const grid = el("div", { class: "tools-cats" });
    const logCard = el("div", { class: "card" });
    const reload = async () => { d = await api("/api/tools"); render(); };

    const render = () => {
      head.replaceChildren(el("h3", {}, "O que o Bip pode fazer"),
        el("p", { class: "muted", style: "margin:.3em 0 0" }, "Você confia nele. Aqui você decide o que ele alcança e quem pode pedir cada coisa — vale na voz e no texto, em todos os aparelhos. Depois de ler a internet numa conversa, as ferramentas de “efeito forte” só rodam quando uma pessoa fala de novo."));

      grid.replaceChildren(...d.categories.map((cat) => el("div", { class: "card tool-cat" },
        el("h3", {}, `${cat.icon} ${cat.label}`),
        el("div", { class: "list" }, ...cat.tools.map((t) => {
          const sel = el("select", { class: "lvl", disabled: !t.enabled }, ...d.levels.map((l) => el("option", { value: l.key, selected: l.key === t.level }, LVL[l.key])));
          sel.onchange = async () => { try { await api(`/api/tools/${t.name}`, { method: "PUT", body: { level: sel.value } }); toast("salvo", "ok"); } catch (e) { toast(e.message, "err"); } };
          const sw = switchEl(t.enabled, async (v) => { try { await api(`/api/tools/${t.name}`, { method: "PUT", body: { enabled: v } }); sel.disabled = !v; row.classList.toggle("off", !v); } catch (e) { toast(e.message, "err"); } });
          const badges = [t.forte ? el("span", { class: "tbadge warn", title: "efeito forte: pede nova fala de uma pessoa depois de ler a internet" }, "forte") : null,
            t.reads_web ? el("span", { class: "tbadge", title: "lê conteúdo da internet" }, "web") : null,
            t.uses ? el("span", { class: "tbadge dim" }, `${t.uses}×`) : null];
          const row = el("div", { class: `tool-row ${t.enabled ? "" : "off"}` },
            el("div", { class: "tmain" }, el("div", { class: "trow1" }, el("b", {}, `${t.icon} ${t.label}`), ...badges.filter(Boolean)),
              el("small", { class: "muted" }, t.unavailable ? `indisponível: ${t.unavailable}` : t.description)),
            el("div", { class: "tctl" }, sel, sw));
          return row;
        })))));

      logCard.replaceChildren(el("h3", {}, "Atividade recente"),
        d.log.length ? el("div", { class: "list tool-log" }, ...d.log.slice(0, 40).map((e) => el("div", { class: `logrow ${e.ok ? "" : e.refused ? "refused" : "fail"}` },
          el("span", { class: "lic" }, e.icon), el("div", {}, el("div", {}, el("b", {}, e.label), " ", el("span", { class: "muted" }, e.summary || "")),
            el("small", { class: "muted" }, `${e.who}${e.device ? " · " + e.device : ""} · ${when(e.ts)}${e.ms ? " · " + e.ms + "ms" : ""}${e.refused ? " · recusado" : e.ok ? "" : " · falhou"}`)))))
          : el("div", { class: "empty" }, "o Bip ainda não usou nenhuma ferramenta"));
    };
    render();
    root.replaceChildren(head, grid, logCard);
    S.refreshers.add(debounce((kind) => { if (kind === "tools") reload(); }, 500));
  }

  // ================================================================== CÂMERAS (as câmeras de segurança da casa)
  const CAM_STATE = { online: ["online", "good"], offline: ["offline", "mute"], chave: ["chave recusada", "crit"] };
  const CAM = { gen: 0, shots: new Map() };  // gen: só a visita mais recente à página segue viva; shots: id → URL da última imagem vista

  async function pageCameras(root) {
    const gen = ++CAM.gen;
    const alive = () => gen === CAM.gen && S.page === "cameras";
    let d = null, loadErr = null, loading = false, sig = "", scanning = false;
    const opening = new Set();
    const mainCard = el("div", { class: "card" }), addCard = el("div", { class: "card" }), offCard = el("div", { class: "card" });
    const grid = el("div", { class: "pl-grid" }, mainCard, el("div", { class: "pl-side" }, addCard));
    const btn = (label, fn, cls = "", extra = {}) => el("button", { class: `btn ${cls}`, type: "button", onclick: fn, ...extra }, label);
    const field = (label, input, hint) => el("label", { class: "field" }, el("span", { class: "lab" }, label), input, hint ? el("span", { class: "small muted" }, hint) : null);
    const notice = (cls, ...kids) => el("div", { class: `notice ${cls}` }, el("span", { html: cls === "good" ? ICON.check : cls === "info" ? ICON.info : ICON.warn }), el("div", { class: "pre-wrap" }, ...kids));
    const q = (s) => `«${s}»`;
    const put = (node, ...kids) => node.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));  // replaceChildren(null) escreveria "null" na tela

    const apply = (nd) => { d = nd || {}; loadErr = null; render(); };
    const load = async () => {
      if (!alive() || loading) return;
      loading = true;
      try { const nd = await api("/api/cameras"); if (alive()) apply(nd); }
      catch (e) { if (alive()) { loadErr = e; if (e.status) d = null; render(true); } }
      finally { loading = false; }
    };

    // ---- ver agora (é também o teste da chave e do endereço)
    const openShot = async (c) => {
      if (opening.has(c.id)) return;
      opening.add(c.id); render(true);
      try {
        const r = await fetch(`/api/cameras/${encodeURIComponent(c.id)}/foto.jpg`, { cache: "no-store" });
        if (!r.ok) { let j = null; try { j = await r.json(); } catch { j = null; } throw new Error((j && j.detail) || `${r.status} ${r.statusText}`); }
        const url = URL.createObjectURL(await r.blob());
        const old = CAM.shots.get(c.id); if (old) URL.revokeObjectURL(old.url);
        CAM.shots.set(c.id, { url, at: Date.now() / 1000 });
      } catch (e) { toast(e.message, "err"); }
      opening.delete(c.id);
      if (alive()) { render(true); load(); }
    };
    const closeShot = (c) => { const s = CAM.shots.get(c.id); if (s) URL.revokeObjectURL(s.url); CAM.shots.delete(c.id); render(true); };

    // ---- adicionar / editar
    const camModal = (cam, preset) => {
      const editing = !!cam; const v = cam || preset || {};
      const brand = el("select", { class: "input" }, ...((d && d.brands) || [{ key: "intelbras", label: "Intelbras (Mibo)" }]).map((b) => el("option", { value: b.key, selected: b.key === (v.brand || "intelbras") }, b.label)));
      const name = el("input", { class: "input", value: v.name || "", maxlength: 40, placeholder: "ex.: Câmera da sala" });
      const room = el("input", { class: "input", value: v.room || "", maxlength: 32, placeholder: "ex.: sala" });
      const host = el("input", { class: "input mono", value: v.host || "", maxlength: 63, placeholder: "ex.: JZVL00000000X", autocapitalize: "characters", spellcheck: "false" });
      const user = el("input", { class: "input", value: v.user || "admin", maxlength: 32, autocapitalize: "none", spellcheck: "false" });
      const pass = el("input", { class: "input", type: "password", maxlength: 64, autocomplete: "new-password", placeholder: editing ? "em branco = fica a que está" : "a da etiqueta embaixo da câmera" });
      const msg = el("div", {});
      const foot = el("div", { class: "row", style: { justifyContent: "flex-end" } });
      let busy = false;
      const paintFoot = (retry) => put(foot, btn("Cancelar", modal.close, "ghost", { disabled: busy }),
        retry ? btn("Salvar sem testar", () => save(false), "", { disabled: busy }) : null,
        btn(busy ? "testando a câmera…" : "Salvar", () => save(true), "primary", { disabled: busy }));
      const save = async (test) => {
        if (busy) return;
        const body = { name: name.value.trim(), room: room.value.trim(), host: host.value.trim(), user: user.value.trim() || "admin", test };
        if (!body.name) { toast("dê um nome para a câmera", "err"); name.focus(); return; }
        if (!body.host) { toast("falta o endereço: o NS da etiqueta ou o IP", "err"); host.focus(); return; }
        if (!editing) { body.brand = brand.value; if (!pass.value) { toast("falta a chave de acesso", "err"); pass.focus(); return; } }
        if (pass.value) body.password = pass.value;
        busy = true; msg.replaceChildren(); paintFoot(false);
        try {
          const out = await api(editing ? `/api/cameras/${encodeURIComponent(cam.id)}` : "/api/cameras", { method: editing ? "PUT" : "POST", body });
          modal.close(); toast(editing ? "salvo" : "câmera adicionada", "ok");
          if (alive()) apply(out);
        } catch (e) {
          busy = false;
          msg.replaceChildren(notice("crit", el("div", {}, e.message), e.fix ? el("div", { class: "pl-fix" }, e.fix) : null));
          paintFoot(e.code === "sem_resposta");
          if (e.code === "chave") { pass.value = ""; pass.focus(); }
        }
      };
      for (const i of [name, room, host, user, pass]) i.onkeydown = (e) => { if (e.key === "Enter") save(true); };
      paintFoot(false);
      modal.open([el("h3", {}, editing ? "Editar câmera" : "Adicionar câmera"),
        field("Marca", brand, "por enquanto, só Intelbras (linha Mibo: iM3, iM4, iM5, iM7, iME 360)"),
        el("div", { class: "grid cols-2" }, field("Nome", name), field("Cômodo", room)),
        field("Endereço", host, "o NS da etiqueta embaixo da câmera (o Bip a encontra na rede mesmo se o IP mudar) ou o IP"),
        el("div", { class: "grid cols-2" }, field("Usuário", user), field("Chave de acesso", pass)),
        el("div", { class: "small muted" }, editing ? "Mudou o endereço, o usuário ou a chave? O Bip tira uma foto de teste antes de salvar." : "Ao salvar, o Bip tira uma foto de teste. A chave fica só neste notebook."),
        msg, foot]);
      setTimeout(() => (editing || v.host ? name : host).focus(), 50);
    };
    const removeCam = (c) => confirmBox("Remover a câmera?", `O Bip deixa de olhar por ${q(c.name)}. Nada muda na câmera, e você pode adicioná-la de novo quando quiser.`, async () => {
      try { const out = await api(`/api/cameras/${encodeURIComponent(c.id)}`, { method: "DELETE" }); closeShot(c); toast("câmera removida", "ok"); if (alive()) apply(out); } catch (e) { toast(e.message, "err"); load(); }
    }, "Remover");
    const scan = async () => {
      if (scanning) return;
      scanning = true; render(true);
      try { const out = await api("/api/cameras/scan", { method: "POST" }); if (alive()) { scanning = false; apply(out); } } catch (e) { toast(e.message, "err"); }
      scanning = false; if (alive()) render(true);
    };

    // ---- desenho
    const camItem = (c) => {
      const shot = CAM.shots.get(c.id); const busy = opening.has(c.id);
      const where = [c.ip, c.serial ? `NS ${c.serial}` : (c.host && c.host !== c.ip ? c.host : null)].filter(Boolean).join(" · ");
      return el("div", { class: `item ${c.online ? "" : "pl-off"}` },
        el("div", { style: { minWidth: 0 } },
          el("div", { class: "text pl-name" }, el("span", { class: `dot ${c.state === "online" ? "on" : c.state === "chave" ? "off" : ""}` }), el("b", {}, c.name), badge(CAM_STATE, c.state)),
          el("div", { class: "meta" }, el("span", { class: "tag" }, c.model || c.brand_label || c.brand), c.room ? el("span", { class: "tag lay-life" }, c.room) : el("span", { class: "tag" }, "sem cômodo"),
            where ? el("span", { class: "mono" }, where) : null, c.last_ok ? el("span", {}, `imagem ${ago(c.last_ok)}`) : null),
          c.state === "chave" ? el("div", { class: "small cam-err" }, `A câmera recusou a chave. Corrija em editar${c.blocked_s ? ` (o Bip volta a tentar em ${Math.ceil(c.blocked_s / 60)} min, para não travar a conta dela)` : ""}.`)
            : c.last_error ? el("div", { class: "small cam-err" }, c.last_error) : null,
          shot ? el("div", { class: "cam-shot" }, el("img", { src: shot.url, alt: `imagem de ${c.name}` }),
            el("div", { class: "row between small muted" }, el("span", {}, `tirada às ${new Date(shot.at * 1000).toLocaleTimeString("pt-BR")}`), btn("fechar", () => closeShot(c), "sm ghost"))) : null),
        el("div", { class: "actions" }, btn(busy ? "abrindo…" : shot ? "Atualizar" : "Ver agora", () => openShot(c), "sm", { disabled: busy }),
          btn("", () => camModal(c), "sm ghost icon", { title: "editar nome, cômodo, endereço e chave", html: ICON.edit }), btn("", () => removeCam(c), "sm ghost icon", { title: "remover", html: ICON.trash })));
    };
    const foundLine = (f) => el("div", { class: "cam-found" },
      el("div", { class: "pl-line" }, el("span", { class: "dot on" }), el("b", {}, f.model || "câmera"), el("span", { class: "mono muted" }, `NS ${f.serial}`), el("span", { class: "muted small" }, f.ip)),
      btn("Adicionar", () => camModal(null, { host: f.serial, brand: "intelbras" }), "sm primary"));
    const render = (force) => {
      if (!alive()) return;
      if (!d) {
        put(offCard, el("h3", {}, "Câmeras"), loadErr && loadErr.status === 409 ? notice("warn", el("div", {}, loadErr.message), loadErr.fix ? el("div", { class: "pl-fix" }, loadErr.fix) : null)
          : el("div", { class: "empty" }, loadErr ? (loadErr.status ? loadErr.message : "sem resposta do Bip — ele está rodando?") : "carregando…"));
        if (offCard.parentNode !== root) root.replaceChildren(offCard);
        sig = ""; return;
      }
      const now = JSON.stringify([d.cameras, d.found, !!loadErr]);
      if (!force && now === sig && grid.isConnected) return;  // a tela recarrega sozinha: só redesenha quando algo mudou (não pisca nem engole cliques)
      sig = now;
      const cams = d.cameras || [], found = d.found || [];
      put(mainCard, 
        el("div", { class: "row between" }, el("h3", {}, `Suas câmeras (${cams.length})`), cams.length ? el("span", { class: "hint" }, `${cams.filter((c) => c.online).length} online`) : null),
        loadErr ? notice("warn", "sem resposta do Bip agora — mostrando o último estado") : null,
        cams.length ? el("div", { class: "list" }, ...cams.map(camItem)) : el("div", { class: "empty" }, "nenhuma câmera ainda — adicione uma ao lado"),
        cams.length ? el("div", { class: "hint", style: { marginTop: "12px" } }, "Com a câmera aqui, é só pedir: “Bip, tem alguém na sala?”, “mostra a câmera da sala”, “vira a câmera para a esquerda”.") : null);
      put(addCard, el("h3", {}, "Adicionar câmera"),
        el("p", { class: "muted small", style: { margin: ".3em 0 10px" } }, "Ligue a câmera na tomada e ponha no Wi‑Fi de casa pelo app Mibo. Ela aparece aqui sozinha; você só informa a chave de acesso da etiqueta."),
        el("h4", { class: "pl-sub", style: { marginTop: "4px" } }, `Na rede, sem cadastro (${found.length})`),
        found.length ? el("div", { class: "pl-lines" }, ...found.map(foundLine)) : el("div", { class: "small muted" }, scanning ? "procurando…" : "nenhuma câmera nova respondendo agora"),
        el("div", { class: "row", style: { marginTop: "14px" } }, btn(scanning ? "procurando…" : "Procurar na rede", scan, "", { disabled: scanning }), btn("Adicionar pelo NS ou IP", () => camModal(null, null), "ghost")));
      if (grid.parentNode !== root) root.replaceChildren(grid);
    };

    render();
    await load();
    const timer = setInterval(() => { if (!alive()) { clearInterval(timer); return; } if (!document.hidden && !$("#modal").classList.contains("open")) load(); }, 5000);
  }

  // ================================================================== MALHA (o rádio LoRa: Heltec com Meshtastic)
  const MESH = { gen: 0 };
  const MESH_STATE = { "na fila": ["na fila", "mute"], enviada: ["enviada", "run"], transmitida: ["transmitida", "good"], "a caminho": ["a caminho", "run"], entregue: ["entregue ✓", "good"], "sem resposta": ["sem resposta", "warn"] };
  async function pageMalha(root) {
    const gen = ++MESH.gen;
    const alive = () => gen === MESH.gen && S.page === "malha";
    let d = null, loadErr = null, loading = false, sig = "";
    const mainCard = el("div", { class: "card" }), msgCard = el("div", { class: "card" }), ownCard = el("div", { class: "card" }), optCard = el("div", { class: "card" }), testCard = el("div", { class: "card" }), offCard = el("div", { class: "card" });
    const grid = el("div", { class: "pl-grid" }, el("div", { class: "pl-main" }, mainCard, msgCard), el("div", { class: "pl-side" }, ownCard, optCard, testCard));
    const btn = (label, fn, cls = "", extra = {}) => el("button", { class: `btn ${cls}`, type: "button", onclick: fn, ...extra }, label);
    const put = (node, ...kids) => node.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
    const notice = (cls, ...kids) => el("div", { class: `notice ${cls}` }, el("span", { html: cls === "good" ? ICON.check : ICON.warn }), el("div", { class: "pre-wrap" }, ...kids));
    const via = (n) => n.mqtt ? "internet" : n.hops === 0 ? "direto" : n.hops == null ? "rádio" : `${n.hops} salto${n.hops === 1 ? "" : "s"}`;
    const km = (v) => v == null ? "" : v < 1 ? `${Math.round(v * 1000)} m` : `${String(v.toFixed(1)).replace(".", ",")} km`;
    const load = async () => {
      if (!alive() || loading) return;
      loading = true;
      try { const nd = await api("/api/malha"); if (alive()) { d = nd; loadErr = null; render(); } } catch (e) { if (alive()) { loadErr = e; render(true); } }
      finally { loading = false; }
    };
    const save = async (changes) => { const nd = await api("/api/malha/config", { method: "PUT", body: { ...d.prefs, ...changes } }); d = nd; render(true); toast("salvo", "ok"); };

    // ---- mandar
    const text = el("input", { class: "input", maxlength: 190, placeholder: "mensagem (até ~190 letras)" });
    const dest = el("select", { class: "input" });
    let destWanted = "";  // o destino que a pessoa escolheu (a lista de nós muda a cada atualização)
    dest.onchange = () => { destWanted = dest.value; };
    const send = async () => {
      const v = text.value.trim(); if (!v) { text.focus(); return; }
      if (destWanted && dest.value !== destWanted) { toast("o destino escolhido sumiu da lista; escolha de novo", "err"); return; }
      try { await api("/api/malha/enviar", { body: { texto: v, para: destWanted || null } }); text.value = ""; toast(destWanted ? "na fila do rádio" : "na fila do canal", "ok"); load(); } catch (e) { toast(e.message, "err"); }
    };
    text.onkeydown = (e) => { if (e.key === "Enter") send(); };
    const sendBtn = btn("Mandar", send, "primary");
    const composer = el("div", { class: "row", style: { marginTop: "12px", gap: "8px" } }, el("div", { style: { flex: "1 1 220px" } }, text), el("div", { style: { flex: "0 1 220px" } }, dest), sendBtn);

    // ---- testar a conversa sem um segundo rádio
    const simIn = el("input", { class: "input", maxlength: 190, placeholder: "ex.: status · tem gás? · quem está em casa?" });
    const simOut = el("div", { class: "small", style: { marginTop: "8px" } });
    const simulate = async () => {
      const v = simIn.value.trim(); if (!v) { simIn.focus(); return; }
      simOut.replaceChildren(el("span", { class: "muted" }, "pensando…"));
      try { const r = await api("/api/malha/simular", { body: { texto: v } }); simOut.replaceChildren(...r.parts.map((p) => el("div", { class: "mesh-bubble" }, p)), el("div", { class: "muted" }, `(${r.source} · ${r.parts.length} mensagem${r.parts.length > 1 ? "s" : ""} de rádio)`)); }
      catch (e) { simOut.replaceChildren(el("span", { class: "cam-err" }, e.message)); }
    };
    simIn.onkeydown = (e) => { if (e.key === "Enter") simulate(); };
    const simRow = el("div", { class: "row", style: { gap: "8px" } }, el("div", { style: { flex: "1" } }, simIn), btn("Testar", simulate));
    const demoBtn = btn("Mostrar o rosto no OLED", async () => { try { const r = await api("/api/malha/demo", { body: {} }); toast(r.detail, "ok"); } catch (e) { toast(e.message, "err"); } });
    // a linha de mandar e a de testar são montadas uma vez só: redesenhar a cada atualização tiraria o foco de quem digita
    const msgList = el("div", {}), msgCardBody = [el("h3", {}, "Mensagens"), msgList, composer,
      el("div", { class: "hint", style: { marginTop: "8px" } }, "No canal, todo mundo ao alcance lê (a chave padrão do Meshtastic é pública). Mensagem direta vai cifrada com a chave do rádio de destino.")];
    const testHead = el("p", { class: "small muted" });
    const testCardBody = [el("h3", {}, "Testar"), el("div", { class: "row", style: { gap: "8px" } }, demoBtn),
      el("h4", { class: "pl-sub" }, "Conversa pela malha, sem um segundo rádio"), testHead, simRow, simOut];

    // ---- donos
    const ownerModal = () => {
      const id = el("input", { class: "input mono", maxlength: 9, placeholder: "!a1b2c3d4", spellcheck: "false", autocapitalize: "none" });
      const name = el("input", { class: "input", maxlength: 40, placeholder: "ex.: Leonardo" });
      const known = (d.nodes || []).filter((n) => !n.owner).slice(0, 30);
      const pick = known.length ? el("select", { class: "input", onchange: (e) => { const n = known.find((x) => x.id === e.target.value); if (n) { id.value = n.id; if (!name.value) name.value = n.name; } } },
        el("option", { value: "" }, "— escolher um nó que a placa ouviu —"), ...known.map((n) => el("option", { value: n.id }, `${n.name} (${n.id})`))) : null;
      const ok = async () => {
        try { await save({ owners: [...d.prefs.owners, { id: id.value.trim(), name: name.value.trim() }] }); modal.close(); } catch (e) { toast(e.message, "err"); }
      };
      modal.open([el("h3", {}, "Rádio de alguém da família"),
        el("p", { class: "small muted" }, "O id é o !xxxxxxxx do rádio da pessoa (no app do Meshtastic: Configurações › Usuário, ou na lista de nós). Só esses rádios conversam com o Bip pela malha e recebem os avisos."),
        pick ? el("label", { class: "field" }, el("span", { class: "lab" }, "Da lista da placa"), pick) : null,
        el("div", { class: "grid cols-2" }, el("label", { class: "field" }, el("span", { class: "lab" }, "Id do rádio"), id), el("label", { class: "field" }, el("span", { class: "lab" }, "Quem usa"), name)),
        el("div", { class: "row", style: { justifyContent: "flex-end" } }, btn("Cancelar", modal.close, "ghost"), btn("Salvar", ok, "primary"))]);
      setTimeout(() => (pick || id).focus(), 50);
    };
    const removeOwner = (o) => confirmBox(`Tirar ${o.name}?`, `O rádio ${o.id} deixa de conversar com o Bip e de receber os avisos.`, async () => { try { await save({ owners: d.prefs.owners.filter((x) => x.id !== o.id) }); } catch (e) { toast(e.message, "err"); } }, "Tirar");

    const toggle = (label, hint, on, fn) => el("div", { class: "tool-row" }, el("div", { class: "tmain" }, el("b", {}, label), hint ? el("small", { class: "muted" }, hint) : null), el("div", { class: "tctl" }, switchEl(on, fn)));
    const inList = (key, v) => (d.prefs[key] || []).includes(v);
    const setList = (key, v, on) => save({ [key]: on ? [...new Set([...(d.prefs[key] || []), v])] : (d.prefs[key] || []).filter((x) => x !== v) });

    const bars = (by) => { const peak = Math.max(1, ...by); return el("div", { class: "mesh-bars", title: "pacotes ouvidos pelo rádio por hora do dia (24 h)" }, ...by.map((c, h) => el("div", { class: "mesh-bar", title: `${h}h: ${c}` }, el("i", { style: { height: `${Math.max(c ? 6 : 2, (c / peak) * 100)}%` } }), h % 6 === 0 ? el("span", {}, `${h}h`) : null))); };

    const render = (force) => {
      if (!alive()) return;
      if (!d || d.off) {
        put(offCard, el("h3", {}, "Malha LoRa"), d && d.off ? notice("warn", el("div", {}, d.detail), d.fix ? el("div", { class: "pl-fix" }, d.fix) : null)
          : el("div", { class: "empty" }, loadErr ? "sem resposta do Bip — ele está rodando?" : "carregando…"));
        if (offCard.parentNode !== root) root.replaceChildren(offCard);
        sig = ""; return;
      }
      const now = JSON.stringify([d.status, d.nodes, d.messages, d.prefs, d.by_hour, !!loadErr]);
      if (!force && now === sig && grid.isConnected) return;
      sig = now;
      const st = d.status, r = st.radio || {}, p = d.prefs;
      const head = el("div", { class: "row between" }, el("h3", {}, "A placa"), el("span", { class: `badge ${st.connected ? "good" : st.paused_s ? "warn" : "mute"}` }, st.connected ? "conectada" : st.paused_s ? `pausada (${st.paused_s}s)` : "desconectada"));
      put(mainCard, head,
        st.connected ? el("div", { class: "meta", style: { margin: "4px 0 10px" } }, el("b", {}, st.name || "placa"), el("span", { class: "mono" }, st.id), el("span", { class: "tag" }, `${r.region || "?"} · ${r.preset || "?"}`),
          r.tx === false ? el("span", { class: "tag warn" }, "transmissão desligada") : null,
          r.wifi === undefined ? null : el("span", { class: `tag ${r.wifi ? "" : "warn"}`, title: "o microfone da placa (segurar o botão 2 s) manda a voz pelo Wi‑Fi: ./scripts/malha-wifi" }, r.wifi ? "Wi‑Fi ligado · ouvido pronto" : "Wi‑Fi desligado · sem ouvido"),
          d.ear && d.ear.utterances ? el("span", { class: "muted small" }, `ouviu ${d.ear.utterances} fala${d.ear.utterances > 1 ? "s" : ""} pela placa (última ${ago(d.ear.last_at)})`) : null, el("span", { class: "tag" }, st.battery == null ? "sem bateria" : st.battery > 100 ? "no cabo" : `bateria ${st.battery}%`), el("span", { class: "muted mono small" }, st.port || ""))
          : notice("info", el("div", {}, "Ligue a Heltec na USB do notebook: o Bip a encontra sozinho."), st.last_error ? el("div", { class: "pl-fix" }, st.last_error) : null),
        r.region === "UNSET" ? notice("crit", "A placa está sem região: o rádio fica desligado. Escolha BR_902 no app do Meshtastic.") : null,
        el("div", { class: "mesh-stats" },
          el("div", { class: "stat" }, el("span", { class: "num" }, d.radio || 0), el("span", { class: "lbl" }, "nós pelo rádio (24 h)")),
          el("div", { class: "stat" }, el("span", { class: "num" }, d.direct || 0), el("span", { class: "lbl" }, "direto")),
          el("div", { class: "stat" }, el("span", { class: "num" }, d.relayed || 0), el("span", { class: "lbl" }, "por repetidora")),
          el("div", { class: "stat" }, el("span", { class: "num" }, d.far ? km(d.far.km) : "—"), el("span", { class: "lbl" }, d.far ? `mais longe: ${d.far.name}` : "mais longe"))),
        (d.by_hour || []).some(Boolean) ? bars(d.by_hour) : null,
        el("h4", { class: "pl-sub" }, `Ouvidos nas últimas 24 h (${(d.nodes || []).length} · ${d.known} conhecidos)`),
        (d.nodes || []).length ? el("div", { class: "list" }, ...d.nodes.slice(0, 40).map((n) => el("div", { class: `item ${n.mqtt ? "pl-off" : ""}` },
          el("div", { style: { minWidth: 0 } }, el("div", { class: "text pl-name" }, el("span", { class: `dot ${n.hops === 0 && !n.mqtt ? "on" : ""}` }), el("b", {}, n.name), n.owner ? el("span", { class: "badge good" }, "família") : null),
            el("div", { class: "meta" }, el("span", { class: "tag" }, via(n)), n.snr != null ? el("span", {}, `SNR ${n.snr > 0 ? "+" : ""}${n.snr.toFixed(1)} dB`) : null, n.km != null ? el("span", {}, km(n.km)) : null,
              n.hw ? el("span", { class: "muted" }, n.hw) : null, el("span", { class: "mono muted" }, n.id), el("span", {}, ago(n.last))))))) 
          : el("div", { class: "empty" }, "ninguém ouvido nas últimas 24 h — os nós se anunciam a cada poucas horas; deixe a placa numa janela alta, com a antena em pé"));

      const opts = [el("option", { value: "" }, "o canal (todo mundo ao alcance)"), ...p.owners.map((o) => el("option", { value: o.id }, `${o.name} (direta)`)),
        ...(d.nodes || []).filter((n) => !n.owner && !n.mqtt).slice(0, 20).map((n) => el("option", { value: n.id }, `${n.name} (direta)`))];
      const hasWanted = !destWanted || [...opts].some((o) => o.value === destWanted);
      if (!hasWanted) opts.push(el("option", { value: destWanted }, `${destWanted} (fora da lista)`));
      dest.replaceChildren(...opts); dest.value = destWanted;
      sendBtn.disabled = !st.connected;
      demoBtn.disabled = !st.connected;
      testHead.textContent = `Como se ${p.owners[0] ? p.owners[0].name : "o dono"} mandasse pelo rádio; a resposta aparece aqui e não sai pelo ar.`;
      if (msgCard.firstChild !== msgCardBody[0]) msgCard.replaceChildren(...msgCardBody);
      if (testCard.firstChild !== testCardBody[0]) testCard.replaceChildren(...testCardBody);
      put(msgList,
        (d.messages || []).length ? el("div", { class: "mesh-msgs" }, ...[...d.messages].reverse().slice(0, 30).map((m) => el("div", { class: `mesh-msg ${m.mine ? "mine" : ""}` },
          el("div", { class: "small muted" }, m.mine ? `para ${m.to_name}${m.why ? " · " + m.why : ""}` : `${m.from_name}${m.dm ? " · direta" + (m.pki ? " 🔒" : "") : " · canal"}`, " · ", ago(m.ts),
            m.mine && m.state ? el("span", { style: { marginLeft: "6px" } }, badge(MESH_STATE, m.state)) : null),
          el("div", {}, m.text))))
          : el("div", { class: "empty" }, "nenhuma mensagem desde que o Bip ligou"));

      put(ownCard, el("div", { class: "row between" }, el("h3", {}, "Família com rádio"), btn("Adicionar", ownerModal, "sm")),
        p.owners.length ? el("div", { class: "list" }, ...p.owners.map((o) => el("div", { class: "item" }, el("div", {}, el("b", {}, o.name), " ", el("span", { class: "mono muted" }, o.id)),
          el("div", { class: "actions" }, btn("", () => removeOwner(o), "sm ghost icon", { title: "tirar", html: ICON.trash })))))
          : el("div", { class: "small muted" }, "Ninguém ainda. Com o rádio de alguém aqui, a pessoa conversa com o Bip pela malha — “status”, “tem gás?”, ou qualquer pergunta — e pode receber os alarmes da casa, mesmo sem internet."));

      put(optCard, el("h3", {}, "O que o Bip faz"),
        el("p", { class: "small muted", style: { margin: ".2em 0 8px" } }, "Por padrão a malha só vai para a memória dele: ele sabe quem anda por ela, sem falar nada. O resto você liga aqui."),
        el("div", { class: "list" },
          toggle("Rosto no OLED da placa", "a tela da Heltec vira um segundo rosto do Bip: expressão, ouvindo/pensando, a frase que ele fala, o alarme", p.mirror_face, (v) => save({ mirror_face: v })),
          toggle("Voz no alto-falante da placa", "o que o Bip escreve na tela da placa também sai em voz (precisa do alto-falante I2S e do Wi‑Fi dela)", p.board_voice !== false, (v) => save({ board_voice: v })),
          toggle("Alarme de gás pelo rádio", "manda para a família com rádio", inList("radio_alerts", "gas"), (v) => setList("radio_alerts", "gas", v)),
          toggle("Alarme do toque no metal pelo rádio", "alguém segurando a porta ou a cerca", inList("radio_alerts", "toque"), (v) => setList("radio_alerts", "toque", v)),
          toggle("Falar dos nós novos", "“ouvi um nó novo na malha…”", inList("speak", "nos_novos"), (v) => setList("speak", "nos_novos", v)),
          toggle("Falar das mensagens do canal", "avisa que chegou (sem ler)", inList("speak", "mensagens"), (v) => setList("speak", "mensagens", v)),
          inList("speak", "mensagens") ? toggle("…e ler o texto", "vem de desconhecidos pelo rádio", inList("speak", "texto"), (v) => setList("speak", "texto", v)) : null,
          toggle("Responder a quem não é da família", "uma frase fixa, uma vez por dia por rádio; nada da casa", p.reply_strangers, (v) => save({ reply_strangers: v })),
          toggle("Exigir a chave do rádio (PKI)", "só vale como família a mensagem cifrada com a chave do próprio rádio — o id, qualquer um copia", p.require_pki, (v) => save({ require_pki: v }))));

      if (grid.parentNode !== root) root.replaceChildren(grid);
    };
    render();
    await load();
    S.refreshers.add(debounce((kind) => { if (kind === "malha" && alive()) load(); }, 700));
    const timer = setInterval(() => { if (!alive()) { clearInterval(timer); return; } if (!document.hidden && !$("#modal").classList.contains("open")) load(); }, 8000);
  }

  // ================================================================== PLACAS (ESP e sensores da casa)
  const PL_GAS = { ok: ["ar normal", "good"], gas: ["GÁS", "crit"], aquecendo: ["aquecendo", "warn"], falha: ["sem leitura", "crit"] };
  const PL_WIRED = { rosto: "rosto", toque: "toque no metal", servos: "servos" };
  const PL_OWNER = { rosto: "é o rosto do Bip — não mexo nela", toque: "é a placa do toque — não mexo nela", servos: "é a placa dos servos — não mexo nela" };
  const PL_REFUSED = { rosto: "Esta é a placa do rosto. Não gravo por cima dela.", toque: "Esta é a placa do toque. Não gravo por cima dela.", servos: "Esta é a placa dos servos. Não gravo por cima dela." };
  const PL_STEPS = ["Identificar", "Nome e função", "Gravar e configurar", "Pronto"];
  const PL_PHASE = { porta: "reservando a porta…", identificar: "ouvindo o que a placa fala…", chip: "lendo o chip…", gravar: "gravando o firmware (cerca de 1 min)…", acordar: "esperando a placa ligar…",
    autoteste: "conferindo a assinatura da placa…", redes: "vendo as redes que a placa enxerga…", configurar: "mandando a rede pelo cabo…", wifi: "a placa está entrando no Wi‑Fi…", rede: "esperando o primeiro sinal pela rede…", pronto: "pronto" };
  // só entram quando a tarefa veio sem mensagem; o normal é mostrar error + fix como o Bip mandou
  const PL_FALLBACK = { senha: "A senha do Wi‑Fi não foi aceita. Confira em «Wi‑Fi das placas».", rede: "A placa não achou a rede. Elas só enxergam 2,4 GHz — confira o nome (maiúsculas contam).",
    tempo: "A placa não conseguiu entrar no Wi‑Fi a tempo. Aproxime do roteador e tente de novo.", rede_invisivel: "A placa não está enxergando a rede guardada." };
  const PL_NO_RETRY = new Set(["recusada", "usb_nativa", "porta_dono", "chip_sem_suporte", "flash_pequena", "outro_bip"]);
  const PL_LVL = new Set(["info", "aviso", "erro", "ok"]);
  const PL = { gen: 0, last: null };  // gen: só a visita mais recente à página segue viva (timer e respostas atrasadas); last: último pedido de instalação (sem segredo)

  async function pagePlacas(root) {
    const gen = ++PL.gen;
    const alive = () => gen === PL.gen && S.page === "placas";
    let d = null, loadErr = null, loading = false, again = false, polling = false, reqN = 0, appliedN = 0, curJob = null, first = true, ticks = 0, wiz = null, polledAt = 0, pollTimer = null;
    const mainCard = el("div", { class: "card" }), usbCard = el("div", { class: "card" }), wifiCard = el("div", { class: "card" }), offCard = el("div", { class: "card" });
    const radarHead = el("div", {}), radarDraw = el("div", { class: "rd-draw" }), radarList = el("div", { class: "rd-side" });
    // a varredura fica fora do que é redesenhado a cada segundo: assim ela gira sem dar tranco
    const radarCard = el("div", { class: "card rd-card", hidden: true }, radarHead,
      el("div", { class: "rd-body" }, el("div", { class: "rd-scope" }, el("div", { class: "rd-sweep" }), radarDraw), radarList));
    const grid = el("div", { class: "pl-grid" }, el("div", { class: "pl-main" }, radarCard, mainCard), el("div", { class: "pl-side" }, usbCard, wifiCard));
    const wizBox = el("div", { class: "pl-wiz" });
    let rd = null, rdLoading = false;

    // ---- utilidades da página
    const sigs = new WeakMap();
    const paint = (node, ...kids) => {  // só troca o DOM quando o conteúdo mudou: a tela recarrega a cada poucos segundos e não pode piscar nem engolir cliques
      const list = kids.flat(2).filter((k) => k !== null && k !== undefined && k !== false);
      const sig = list.map((k) => (k instanceof Node ? k.outerHTML : String(k))).join("\n");
      if (sigs.get(node) === sig) return false;
      const act = document.activeElement; let at = null;  // a tela se redesenha sozinha: o foco do teclado não pode cair no nada
      const alike = (tag, text, title) => Array.from(node.querySelectorAll(tag)).filter((x) => x.textContent === text && x.title === title);
      if (act && act !== node && node.contains(act)) at = { tag: act.tagName, text: act.textContent, title: act.title, n: alike(act.tagName, act.textContent, act.title).indexOf(act) };
      sigs.set(node, sig); node.replaceChildren(...list);
      if (at) { const again = alike(at.tag, at.text, at.title)[Math.max(0, at.n)]; if (again && !again.disabled) again.focus({ preventScroll: true }); }
      return true;
    };
    const q = (s) => `«${s}»`;
    const shortId = (id) => { const s = String(id || ""); return s.length > 9 ? `${s.slice(0, 4)}…${s.slice(-4)}` : s || "?"; };
    const signal = (rssi) => `sinal ${String(rssi).replace("-", "−")} dBm`;
    const hex4 = (v) => (typeof v === "number" ? v.toString(16).toUpperCase().padStart(4, "0") : String(v));
    const clock = (t) => { try { return new Date(t * 1000).toLocaleTimeString("pt-BR"); } catch { return ""; } };
    const btn = (label, fn, cls = "", extra = {}) => el("button", { class: `btn ${cls}`, type: "button", onclick: fn, ...extra }, label);
    const field = (label, input) => el("label", { class: "field" }, el("span", { class: "lab" }, label), input);
    const notice = (cls, ...kids) => el("div", { class: `notice ${cls}` }, el("span", { html: cls === "good" ? ICON.check : cls === "info" ? ICON.info : ICON.warn }), el("div", { class: "pre-wrap" }, ...kids));
    const errBlock = (msg, fix) => notice("crit", el("div", {}, msg || "não deu certo"), fix ? el("div", { class: "pl-fix" }, fix) : null);
    const gasBadge = (estado) => (estado ? badge(PL_GAS, estado) : null);
    const redesList = (redes) => (redes && redes.length
      ? el("div", { class: "pl-lines" }, ...redes.map((r) => el("div", { class: "pl-line" }, el("b", {}, r.ssid), el("span", { class: "muted small" }, [r.rssi != null ? signal(r.rssi) : null, r.canal != null ? `canal ${r.canal}` : null].filter(Boolean).join(" · ")))))
      : el("div", { class: "small muted" }, "a placa não enxergou rede nenhuma — aproxime do roteador"));

    // ---- carga e acompanhamento da tarefa
    const jobSig = (j) => (j ? [j.id, j.kind, j.port, j.status, j.phase, j.progress, (j.log || []).length, j.error_code, j.warning].join("|") : "");
    const dropGone = () => {  // a porta saiu da USB: o que eu sabia dela (tarefa, pedido, identificação) não vale para a próxima placa
      const ports = new Set(((d && d.usb) || []).map((u) => u.port)); const busy = curJob && curJob.status === "rodando" ? curJob.port : null;
      if (PL.last && !ports.has(PL.last.port)) PL.last = null;
      if (curJob && curJob.status !== "rodando" && !ports.has(curJob.port)) PL.gone = curJob.id;
      if (wiz && wiz.port !== busy && !ports.has(wiz.port)) { wiz.last = null; wiz.probe = null; }
    };
    const setJob = (job) => {
      const prev = curJob; curJob = job;
      if (jobSig(prev) === jobSig(job)) return;
      const ended = !!prev && !!job && prev.id === job.id && prev.status === "rodando" && job.status !== "rodando";
      const shown = wizShown();
      if (shown && wiz.view === "job") renderWiz();
      else if (!shown && ended && job.kind === "instalar") {  // visto terminar agora, com o assistente fechado (nunca a partir de evento antigo do SSE)
        if (job.status === "ok") toast("placa configurada — pode tirar da USB", "ok");
        else if (job.status === "cancelada") toast("configuração da placa cancelada");
        else toast(`a placa não ficou pronta: ${job.error || "veja em «Na USB agora»"}`, "err");
      }
      if (d) { dropGone(); renderUsb(); }
      if (ended) load();  // o cadastro e a lista da USB mudaram
    };
    const load = async () => {
      if (!alive()) return;
      if (loading) { again = true; return; }
      loading = true; const n = ++reqN;
      try {
        const nd = await api("/api/boards");
        if (!alive()) return;
        d = nd || {}; loadErr = null;
        if (n >= appliedN) { appliedN = n; setJob(d.job || null); }
      } catch (e) {
        if (!alive()) return;
        loadErr = e; if (e.status) d = null;  // 409 (placas desligadas), 403…: não há o que mostrar. Queda de rede: fica o último estado na tela
      } finally { loading = false; }
      render();
      if (first && d) { first = false; if (curJob && curJob.status === "rodando") followJob(); }  // abriu a página no meio de uma tarefa: reabre no passo certo
      if (again) { again = false; load(); }
    };
    const pollJob = async () => {
      if (!alive() || polling) return;
      polling = true; polledAt = Date.now(); const n = ++reqN;
      try { const j = await api("/api/boards/job"); if (alive() && n >= appliedN) { appliedN = n; setJob(j || null); } } catch (e) { /* o próximo tique tenta de novo */ } finally { polling = false; }
    };
    const pollSoon = () => {  // eventos de tarefa chegam em rajada na gravação: no máximo uma leitura a cada 400 ms, sem perder o último
      if (pollTimer) return;
      pollTimer = setTimeout(() => { pollTimer = null; pollJob(); }, Math.max(0, 400 - (Date.now() - polledAt)));
    };
    const send = async (path, body) => {  // POST que devolve a tarefa: vale mais que qualquer leitura pedida antes dele
      const job = await api(path, { method: "POST", body });
      appliedN = ++reqN; if (alive()) setJob(job || null);
      return job;
    };

    // ---- cartão: suas placas (+ ligadas no notebook, sem cadastro, sensores antigos)
    const editBoard = (b) => {
      const name = el("input", { class: "input", value: b.name || "", maxlength: 40, placeholder: "ex.: Gás da cozinha" });
      const place = el("input", { class: "input", value: b.place || "", maxlength: 32, placeholder: "ex.: cozinha" });
      const save = async () => {
        const n = name.value.trim(); if (!n) { toast("dê um nome para a placa", "err"); name.focus(); return; }
        try { await api(`/api/boards/${encodeURIComponent(b.id)}`, { method: "PUT", body: { name: n, place: place.value.trim() } }); modal.close(); toast("salvo", "ok"); await load(); } catch (e) { toast(e.message, "err"); }
      };
      name.onkeydown = place.onkeydown = (e) => { if (e.key === "Enter") save(); };
      modal.open([el("h3", {}, "Editar placa"), field("Nome", name), field("Cômodo", place),
        el("div", { class: "small muted" }, "Nome e cômodo ficam só no Bip: não precisa ligar a placa na USB. Para trocar a função, ligue na USB e use Configurar."),
        el("div", { class: "row", style: { justifyContent: "flex-end" } }, btn("Cancelar", modal.close, "ghost"), btn("Salvar", save, "primary"))]);
      setTimeout(() => name.focus(), 50);
    };
    const forgetBoard = (b) => confirmBox("Esquecer a placa?", `O Bip deixa de ouvir ${q(b.name || shortId(b.id))}. Ela continua com o Wi‑Fi gravado até você configurá-la de novo pela USB.`, async () => {
      try { await api(`/api/boards/${encodeURIComponent(b.id)}/forget`, { method: "POST" }); toast("placa esquecida", "ok"); } catch (e) { toast(e.message, "err"); }
      await load();
    }, "Esquecer");
    const boardItem = (b) => {
      const data = b.data || {}; const isGas = b.role === "gas";
      const where = b.online ? ["online", b.ip, b.rssi != null ? signal(b.rssi) : null].filter(Boolean).join(" · ") : b.last_seen ? `visto ${ago(b.last_seen)}` : "ainda não apareceu na rede";
      const extra = Object.entries(data).filter(([k]) => !isGas || !["estado", "raw", "base", "limiar"].includes(k));
      return el("div", { class: `item ${b.online ? "" : "pl-off"}` },
        el("div", { style: { minWidth: 0 } },
          el("div", { class: "text pl-name", title: [b.chip, b.fw, b.id].filter(Boolean).join(" · ") },
            el("span", { class: `dot ${b.online ? "on" : "off"}`, title: b.online ? "online" : "offline" }), el("b", {}, b.name || `placa ${shortId(b.id)}`),
            isGas ? (b.online ? gasBadge(data.estado) : el("span", { class: "badge warn" }, "sem contato")) : null,
            b.fw_current === false ? el("span", { class: "tbadge warn", title: `roda ${b.fw || "um firmware antigo"}${d.tools && d.tools.firmware ? ` · o atual é ${d.tools.firmware}` : ""} — ligue na USB e clique em Configurar para atualizar` }, "firmware antigo") : null),
          el("div", { class: "meta" }, el("span", { class: "tag" }, b.role_label || b.role || "sem função"), b.place ? el("span", { class: "tag lay-life" }, b.place) : null, el("span", {}, where)),
          isGas && b.online && data.raw != null ? el("div", { class: "small muted pl-read" }, `leitura ${data.raw}${data.limiar != null ? ` · alarme acima de ${data.limiar}` : ""}`) : null,
          b.online && extra.length ? el("div", { class: "small muted mono pl-read" }, extra.map(([k, v]) => `${k} ${v !== null && typeof v === "object" ? JSON.stringify(v) : v}`).join(" · ")) : null),
        el("div", { class: "actions" }, btn("", () => editBoard(b), "sm ghost icon", { title: "editar nome e cômodo", html: ICON.edit }), btn("", () => forgetBoard(b), "sm ghost icon", { title: "esquecer", html: ICON.trash })));
    };
    const wiredLine = (w) => el("div", { class: "pl-line" }, el("span", { class: `dot ${w.connected ? "on" : ""}` }), el("span", {}, PL_WIRED[w.kind] || w.kind || "placa"),
      w.port ? el("span", { class: "mono muted" }, w.port) : null, el("span", { class: "muted small" }, w.connected ? (w.fw || "ligada") : "sem resposta agora"));
    const unknownLine = (u) => el("div", { class: "pl-line", title: [u.id, u.fw].filter(Boolean).join(" · ") }, el("span", { class: "dot" }),
      el("span", {}, `placa ${shortId(u.id)}${u.ip ? ` em ${u.ip}` : ""} — ${u.why === "assinatura" ? "a assinatura não confere: ligue na USB e configure de novo" : "ligue na USB para adotar"}`));
    const legacyLine = (l) => el("div", { class: "pl-line", title: l.id || "" }, el("span", { class: `dot ${l.online ? "on" : "off"}` }),
      el("span", {}, `sensor de gás antigo${l.local ? ` (${l.local})` : ""}${l.ip ? ` em ${l.ip}` : ""} — ligue na USB para atualizar`), l.online ? gasBadge(l.estado) : el("span", { class: "badge mute" }, "sem contato"));
    const renderMain = () => {
      const boards = d.boards || [], wired = d.wired || [], unknown = d.unknown || [], legacy = d.legacy || [];
      const on = boards.filter((b) => b.online).length;
      paint(mainCard,
        el("div", { class: "row between" }, el("h3", {}, `Suas placas (${boards.length})`), boards.length ? el("span", { class: "hint" }, `${on} online`) : null),
        loadErr ? notice("warn", "sem resposta do Bip agora — mostrando o último estado") : null,
        d.listening === false ? notice("crit", `não consegui abrir a porta UDP${d.port ? ` ${d.port}` : ""}${d.last_error ? ` (${d.last_error})` : ""}: as placas não aparecem online`) : null,
        boards.length ? el("div", { class: "list" }, ...boards.map(boardItem)) : el("div", { class: "empty" }, "nenhuma placa ainda — ligue uma na USB do notebook e ela aparece ao lado"),
        wired.length ? [el("h4", { class: "pl-sub" }, "Ligadas no notebook"), el("div", { class: "pl-lines" }, ...wired.map(wiredLine))] : null,
        unknown.length ? [el("h4", { class: "pl-sub" }, "Na rede, sem cadastro"), el("div", { class: "pl-lines" }, ...unknown.map(unknownLine))] : null,
        legacy.length ? [el("h4", { class: "pl-sub" }, "Sensores antigos"), el("div", { class: "pl-lines" }, ...legacy.map(legacyLine))] : null);
    };

    // ---- cartão: radar de pessoas (o sinal de Wi‑Fi de cada placa balança quando alguém passa)
    const RD_ZONE = { movimento: ["movimento agora", "warn"], recente: ["há pouco", "info"], livre: ["parado", "mute"] };
    const RD_LINK = { movimento: "balançando", livre: "parado", calibrando: "aprendendo o sinal", "sem sinal": "sem sinal" };
    const rdAgo = (s) => (s == null ? "" : s < 5 ? "agora" : s < 90 ? `há ${Math.round(s)} s` : s < 5400 ? `há ${Math.floor(s / 60)} min` : `há ${Math.floor(s / 3600)} h`);
    const rdDb = (v) => String(v).replace("-", "−").replace(".", ",");
    const rdBeat = () => `animation-delay:-${Date.now() % 1600}ms`;  // o pulso segue o relógio: redesenhar não o reinicia
    const rdScope = (r) => {
      const C = 150, R = 112, n = r.links.length, routerOn = r.zones.some((z) => z.router && z.state === "movimento");
      let s = `<svg viewBox="0 0 300 300" role="img" aria-label="radar: o roteador no centro e uma placa em cada ponta">`;
      for (const k of [1 / 3, 2 / 3, 1]) s += `<circle class="rd-ring" cx="${C}" cy="${C}" r="${(R * k).toFixed(1)}"/>`;
      s += `<path class="rd-ring" d="M${C - R} ${C}H${C + R}M${C} ${C - R}V${C + R}"/>`;
      r.links.forEach((l, i) => {
        const a = (-90 + (360 * i) / n) * Math.PI / 180;
        const far = l.rssi == null ? 1 : Math.min(1, Math.max(0.34, (-30 - l.rssi) / 60));  // sinal forte = perto do roteador
        const x = C + R * far * Math.cos(a), y = C + R * far * Math.sin(a), hit = l.state === "movimento";
        const cls = l.state === "sem sinal" ? "off" : l.state === "calibrando" ? "cal" : hit ? "hit" : "ok";
        s += `<line class="rd-link ${cls}" x1="${C}" y1="${C}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" style="stroke-opacity:${hit ? (0.45 + 0.55 * l.activity).toFixed(2) : ""}"/>`;
        if (hit && l.where === "placa") s += `<circle class="rd-pulse" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="7" style="${rdBeat()}"/>`;
        s += `<circle class="rd-blip ${cls}" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="6"/>`;
        const lx = C + (R * far + 14) * Math.cos(a), ly = C + (R * far + 14) * Math.sin(a) + 4, name = l.place || l.name || "";
        const anchor = Math.abs(Math.cos(a)) < 0.3 ? "middle" : Math.cos(a) > 0 ? "start" : "end";
        s += `<text class="rd-label" x="${lx.toFixed(1)}" y="${(ly + (Math.sin(a) > 0.3 ? 8 : Math.sin(a) < -0.3 ? -6 : 0)).toFixed(1)}" text-anchor="${anchor}">${esc(name.length > 16 ? `${name.slice(0, 15)}…` : name)}</text>`;
      });
      if (routerOn) s += `<circle class="rd-pulse" cx="${C}" cy="${C}" r="9" style="${rdBeat()}"/>`;
      s += `<circle class="rd-router${routerOn ? " hit" : ""}" cx="${C}" cy="${C}" r="8"/><text class="rd-label rd-center" x="${C}" y="${C + 24}" text-anchor="middle">roteador</text>`;
      return `${s}</svg>`;
    };
    const rdSpark = (vals) => {
      if (!vals || vals.length < 2) return "";
      const lo = Math.min(...vals) - 1, hi = Math.max(...vals) + 1, w = 96, h = 22;
      const pts = vals.map((v, i) => `${((i / (vals.length - 1)) * w).toFixed(1)},${(h - ((v - lo) / (hi - lo)) * h).toFixed(1)}`).join(" ");
      return `<svg class="rd-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true"><polyline points="${pts}"/></svg>`;
    };
    const rdHeadline = (r) => {
      const on = r.zones.filter((z) => z.state === "movimento").map((z) => z.label);
      if (!r.online) return "Sem sinal: nenhuma placa online agora";
      if (!r.ready) return "Aprendendo como é o sinal com a casa parada…";
      if (!on.length) return "Ninguém se mexendo agora";
      return `Movimento ${on.length > 1 ? `em ${on.length} lugares: ` : "em: "}${on.join(", ")}`;
    };
    const renderRadar = () => {
      const r = rd;
      radarCard.hidden = !(r && r.enabled !== false && r.boards);
      if (radarCard.hidden) return;
      const moving = r.zones.some((z) => z.state === "movimento");
      radarCard.classList.toggle("rd-live", r.ready > 0);
      paint(radarHead,
        el("div", { class: "row between" }, el("h3", {}, "Radar de pessoas"), el("span", { class: "hint" }, `${r.ready} de ${r.boards} ${r.boards === 1 ? "placa pronta" : "placas prontas"}`)),
        el("div", { class: `rd-now${moving ? " on" : ""}` }, rdHeadline(r)));
      paint(radarDraw, el("div", { html: rdScope(r) }));
      const zone = (z) => el("div", { class: "rd-zone" }, el("b", {}, z.label), badge(RD_ZONE, z.state),
        el("span", { class: "muted small" }, z.state === "movimento" ? (z.for_s >= 5 ? `faz ${Math.round(z.for_s)} s` : "") : z.state === "recente" ? rdAgo(z.last_s) : ""));
      const link = (l) => el("div", { class: "rd-line", title: l.id },
        el("div", { class: "rd-line-name" }, el("b", {}, l.name), el("span", { class: "muted small" }, RD_LINK[l.state] + (l.state === "calibrando" ? ` ${l.calib}%` : ""))),
        el("span", { html: rdSpark(l.spark) }),
        el("span", { class: "muted small mono" }, l.rssi == null ? "" : `${rdDb(l.rssi)} dBm · ±${rdDb((l.sigma || 0).toFixed(1))}`));
      const moves = (r.events || []).filter((e) => e.kind === "movimento").slice(0, 4);
      paint(radarList,
        el("h4", { class: "pl-sub" }, "Cômodos"), el("div", { class: "rd-zones" }, ...r.zones.map(zone)),
        el("h4", { class: "pl-sub" }, "Sinal de cada placa"), el("div", { class: "rd-lines" }, ...r.links.map(link)),
        moves.length ? [el("h4", { class: "pl-sub" }, "Últimos movimentos"), el("div", { class: "small muted" }, moves.map((e) => `${e.zone} (${rdAgo(e.age_s)})`).join(" · "))] : null,
        el("div", { class: "hint rd-hint" }, r.crossed
          ? "O corpo de quem passa balança o sinal entre a placa e o roteador. Se só uma placa balança, é no cômodo dela; se todas balançam juntas, é perto do roteador. Sente movimento, não gente parada."
          : "Com duas placas ou mais, em cômodos diferentes, o radar cruza os sinais e separa o cômodo da placa do lado do roteador. Sente movimento, não gente parada."));
    };
    const loadRadar = async () => {
      if (!alive() || rdLoading) return;
      rdLoading = true;
      try { const nr = await api("/api/boards/radar"); if (alive()) { rd = nr; renderRadar(); } } catch (e) { /* o próximo tique tenta de novo */ } finally { rdLoading = false; }
    };

    // ---- cartão: na USB agora
    const usbHelp = () => modal.open([el("h3", {}, "A placa não apareceu?"),
      el("div", { class: "pl-help" },
        el("div", {}, el("b", {}, "Cabo só de carga. "), "É o caso mais comum: a luz da placa acende, mas o notebook não vê nada. Troque por um cabo que passe dados."),
        el("div", {}, el("b", {}, "Porta certa. "), "No ESP32‑S3 há duas USB: use a marcada UART ou COM."),
        el("div", {}, el("b", {}, "Direto no notebook. "), "Ligue fora de hub ou adaptador."),
        el("div", {}, el("b", {}, "Outro programa. "), "Feche o monitor serial (Arduino, PlatformIO) que estiver com a porta aberta.")),
      el("div", { class: "small muted" }, "Depois de plugar, a placa aparece sozinha na lista em poucos segundos."),
      el("div", { class: "row", style: { justifyContent: "flex-end" } }, btn("Entendi", modal.close, "primary"))]);
    const usbItem = (u) => {
      const t = d.tools || {}; const mine = curJob && curJob.port === u.port && curJob.id !== PL.gone ? curJob : null; const running = !!curJob && curJob.status === "rodando";
      let state = null; const acts = [];
      if (u.owner) state = PL_OWNER[u.owner] || `é da placa de ${u.owner} — não mexo nela`;
      else if (u.native) state = "USB nativa da Espressif (a do rosto é assim) — não gravo por ela. No ESP32‑S3, use a porta marcada UART/COM.";
      else if (mine && mine.status === "rodando") { state = el("span", { class: "badge run" }, el("i", { class: "pulse" }), mine.kind === "instalar" ? "configurando…" : "identificando…"); acts.push(btn("acompanhar", () => followJob(), "sm")); }
      else if (u.busy) state = u.busy;
      else {
        const done = mine && mine.kind === "instalar" && mine.status === "ok"; const failed = mine && mine.kind === "instalar" && mine.status === "erro";
        if (done) state = "configurada · pode tirar da USB"; else if (failed) state = "a última tentativa não deu certo";
        const why = t.usb_owner === false ? "outro Bip neste notebook cuida da USB" : running ? "já tem uma placa sendo configurada" : null;
        acts.push(btn(done ? "Configurar de novo" : "Configurar", () => openWizard(u.port), done ? "sm" : "sm primary", { disabled: !!why, title: why }));
        if (done || failed) acts.push(btn(failed ? "ver o que houve" : "ver", () => followJob(), "sm ghost"));
      }
      return el("div", { class: "item pl-usb" }, el("div", { style: { minWidth: 0 } },
        el("div", { class: "text" }, el("b", {}, u.label || "placa USB")), el("div", { class: "mono muted pl-port", title: [u.vid != null ? `VID ${hex4(u.vid)}` : null, u.pid != null ? `PID ${hex4(u.pid)}` : null, u.serial ? `série ${u.serial}` : null].filter(Boolean).join(" · ") }, u.port || ""),
        state ? el("div", { class: "pl-state" }, state) : null, acts.length ? el("div", { class: "pl-act" }, ...acts) : null));
    };
    const renderUsb = () => {
      const usb = d.usb || [], t = d.tools || {};
      paint(usbCard,
        el("div", { class: "row between" }, el("h3", {}, "Na USB agora"), btn("Não apareceu?", usbHelp, "sm ghost pl-link")),
        usb.length ? el("div", { class: "list" }, ...usb.map(usbItem)) : el("div", { class: "empty small" }, "nenhuma placa na USB — use um cabo de dados (cabo só de carga não aparece). No ESP32‑S3, a porta marcada UART"),
        t.usb_owner === false ? notice("warn", "Outro Bip aberto neste notebook já cuida da USB. Configure as placas pelo painel dele, ou feche-o e reinicie este.") : null,
        t.esptool === false ? notice("warn", "Para gravar placas novas falta o esptool. Instale com .venv/bin/pip install esptool ou aponte ROBO_BOARDS_ESPTOOL para ele no .env. Placa que já tem o bip-node dá para configurar assim mesmo.") : null,
        t.firmware_ready === false ? notice("warn", "Para gravar placas novas falta o firmware pronto (firmware/bip_node/pronto). Rode ./scripts/placas-firmware.") : null,
        t.firmware_stale ? notice("warn", "o firmware pronto é mais antigo que o código — rode ./scripts/placas-firmware") : null);
    };

    // ---- cartão: wi‑fi das placas
    const wifiModal = (onDone, redes) => {
      const cur = (d && d.wifi) || {};
      const ssid = el("input", { class: "input", value: cur.ssid || "", placeholder: "nome da rede, igual aparece no celular", autocomplete: "off", autocapitalize: "none", autocorrect: "off", spellcheck: "false" });
      const pass = el("input", { class: "input", type: "password", autocomplete: "new-password", placeholder: "senha do Wi‑Fi (deixe vazio se a rede for aberta)" });  // nunca preenchido com valor vindo da API
      const err = el("div", {}); const saveBtn = btn("Salvar", () => save(), "primary");
      const insecure = location.protocol !== "https:" && !["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
      const back = () => { pass.value = ""; modal.close(); if (onDone) onDone(); };
      const save = async () => {
        const s = ssid.value.trim(); if (!s) { toast("escreva o nome da rede", "err"); ssid.focus(); return; }
        saveBtn.disabled = true;
        if (insecure) {  // o Bip diz se este canal vale (o notebook pelo IP da rede vale; um celular por http não): pergunta antes de mandar a senha
          let me = null; try { me = await api("/api/home/hello"); } catch (e) { me = null; }
          if (me && !(me.local || me.secure)) {
            fill(err, errBlock("por segurança, a senha do Wi‑Fi só é aceita no próprio notebook ou pelo endereço https do Bip — não mandei nada", "abra o painel no notebook do Bip (ou pelo endereço https) e digite de novo"));
            saveBtn.disabled = false; return;
          }
        }
        try {
          const out = await api("/api/boards/wifi", { method: "PUT", body: { ssid: s, password: pass.value } });
          if (d && out) d.wifi = out;
          toast("wi‑fi salvo", "ok"); back(); render(); load();
        } catch (e) { fill(err, errBlock(e.message, e.fix)); saveBtn.disabled = false; }  // inclui o 400 do canal seguro, do jeito que o Bip mandou
      };
      ssid.onkeydown = (e) => { if (e.key === "Enter") pass.focus(); };
      pass.onkeydown = (e) => { if (e.key === "Enter") save(); };
      modal.open([el("h3", {}, cur.ssid ? "Trocar o Wi‑Fi das placas" : "Definir o Wi‑Fi das placas"),
        insecure ? notice("warn", "Você abriu o painel por http pela rede: a senha viajaria sem proteção, e o Bip costuma recusar. Prefira digitar no próprio notebook (http://localhost:8765/painel) ou pelo endereço https do Bip.") : null,
        field("Rede", ssid),
        redes && redes.length ? el("div", {}, el("div", { class: "small muted", style: { marginBottom: "6px" } }, "redes que a placa enxerga — clique para usar o nome"),
          el("div", { class: "chips" }, ...redes.map((r) => el("button", { class: "chip ex", type: "button", title: r.rssi != null ? signal(r.rssi) : "", onclick: () => { ssid.value = r.ssid || ""; pass.focus(); } }, r.ssid)))) : null,
        field("Senha", pass),
        el("div", { class: "small muted" }, "As placas só usam Wi‑Fi de 2,4 GHz. A senha fica só neste notebook e vai para a placa pelo cabo USB."),
        err,
        el("div", { class: "row", style: { justifyContent: "flex-end" } }, btn("Cancelar", back, "ghost"), saveBtn)]);
      setTimeout(() => (cur.ssid ? pass : ssid).focus(), 50);
    };
    const forgetWifi = () => confirmBox("Apagar o Wi‑Fi guardado?", "O Bip esquece a rede e a senha. As placas já configuradas continuam funcionando; para configurar outra, defina o Wi‑Fi de novo.", async () => {
      try { await api("/api/boards/wifi", { method: "DELETE" }); toast("wi‑fi apagado", "ok"); } catch (e) { toast(e.message, "err"); }
      await load();
    }, "Apagar");
    const renderWifi = () => {
      const w = d.wifi || {};
      paint(wifiCard, el("h3", {}, "Wi‑Fi das placas"),
        w.ssid ? [el("div", {}, el("b", {}, w.ssid), el("span", { class: "muted" }, w.has_password ? " · senha guardada neste notebook" : " · rede aberta, sem senha")),
          el("div", { class: "hint", style: { marginTop: "4px" } }, `${w.saved_at ? `salvo ${ago(w.saved_at)} · ` : ""}vai para cada placa pelo cabo USB, na hora de configurar`),
          el("div", { class: "row", style: { marginTop: "12px" } }, btn("trocar", () => wifiModal(), "sm"), btn("apagar", forgetWifi, "sm ghost"))]
          : [notice("warn", "Falta a rede: sem ela não dá para configurar placas"), el("div", { class: "row", style: { marginTop: "12px" } }, btn("Definir Wi‑Fi", () => wifiModal(), "primary"))]);
    };

    // ---- assistente "Placa nova" (modal): Identificar → Nome e função → Gravar e configurar → Pronto
    const wizShown = () => !!wiz && wizBox.isConnected && $("#modal").classList.contains("open");
    const showWiz = () => modal.open([wizBox]);
    const backToWiz = () => { showWiz(); renderWiz(); };
    const newWiz = (port, view) => ({ port, view, probe: null, form: { name: "", role: "", place: "", allow: false, env: "" }, err: null, posting: false, last: PL.last && PL.last.port === port ? PL.last.body : null });
    const openWizard = (port) => { wiz = newWiz(port, "post"); wiz.last = null; showWiz(); startProbe(); };
    const followJob = () => {  // reabre o assistente em cima da tarefa que existe (fechar o modal nunca cancela nada)
      if (!curJob) return;
      if (!wiz || wiz.port !== curJob.port) wiz = newWiz(curJob.port, "job"); else { wiz.view = "job"; wiz.err = null; }
      showWiz(); renderWiz();
    };
    const startProbe = async () => {
      const w = wiz; w.view = "post"; w.err = null; w.posting = true; w.probe = null; renderWiz();
      try { await send("/api/boards/usb/probe", { port: w.port }); w.view = "job"; } catch (e) { w.err = e; }
      w.posting = false; if (wiz === w) renderWiz();
    };
    const startSetup = async (extra) => {
      const w = wiz; if (!w.last || w.posting) return;
      PL.last = { port: w.port, body: w.last };
      w.err = null; w.posting = true; renderWiz();
      try { await send("/api/boards/usb/setup", { ...w.last, ...(extra || {}) }); w.view = "job"; } catch (e) { w.err = e; }
      w.posting = false; if (wiz === w) renderWiz();
    };
    const cancelJob = async () => { try { await send("/api/boards/job/cancel"); toast("cancelando…"); } catch (e) { toast(e.message, "err"); } };
    const submitForm = () => {
      const w = wiz, f = w.form, p = w.probe || {};
      if (!f.name.trim()) { toast("dê um nome para a placa", "err"); const i = $("input.input", wizBox); if (i) i.focus(); return; }
      if (!f.role) { toast("escolha a função da placa", "err"); return; }
      if (!(d && d.wifi && d.wifi.ssid)) { toast("defina o Wi‑Fi das placas primeiro", "err"); return; }
      if (p.needs_confirm && !f.allow) { toast("ligue «pode gravar» para continuar", "err"); return; }
      w.last = { port: w.port, name: f.name.trim(), role: f.role, place: f.place.trim(), flash: "auto", allow_erase: !!(p.needs_confirm && f.allow) };
      if (f.env) w.last.env = f.env;
      startSetup();
    };
    const adopt = (job) => {  // a identificação terminou bem: guarda o achado e semeia o formulário com o que o Bip já sabe da placa
      const p = job.result || {}; const k = p.known || null; const f = wiz.form;
      wiz.probe = p; wiz.view = "achado";
      wiz.form = { name: (k && k.name) || f.name, role: (k && k.role) || f.role || (p.kind === "gas-antigo" ? "gas" : ""), place: (k && k.place) || f.place, allow: false, env: "" };
    };
    const plStepper = (idx, st) => el("div", { class: "stepper pl-steps" }, ...PL_STEPS.map((label, i) => {
      const cls = st === "done" || i < idx ? "done" : i === idx ? st : "todo";
      return el("div", { class: `step ${cls}` }, el("span", { class: "dotc" }, cls === "done" ? el("span", { html: ICON.check }) : String(i + 1)), el("span", { class: "lab" }, label));
    }));
    const phaseLine = (text) => el("div", { class: "pl-phase" }, el("span", { class: "badge run" }, el("i", { class: "pulse" }), "trabalhando"), el("span", {}, text));
    const logView = (j) => { const log = (j && j.log) || []; return log.length ? el("div", { class: "sc-live mono" }, ...log.slice(-80).map((l) => el("div", { class: `ll ${PL_LVL.has(l.lvl) ? l.lvl : "info"}` }, l.t ? el("span", { class: "st" }, clock(l.t)) : null, l.text || ""))) : null; };
    const probeView = (p, f, t) => {
      const refused = p.refused || PL_REFUSED[p.kind] || "";
      if (refused) return [notice("crit", refused)];
      const k = p.known || null;
      const headline = p.kind === "node" ? `Já é uma placa do Bip${p.fw ? ` (${p.fw})` : ""}${k ? ` — ${q(k.name || shortId(k.id))}, função ${k.role_label || k.role || "?"}` : " — ainda sem cadastro neste Bip"}`
        : p.kind === "gas-antigo" ? `Placa do Bip com firmware antigo${p.fw ? ` (${p.fw})` : ""}: vou atualizar`
        : p.kind === "muda" ? "Placa sem firmware do Bip" : p.kind === "outra" ? "Placa com outro programa gravado" : "Placa encontrada";
      const chipName = ((t.envs || []).find((e) => e.key === p.env) || {}).label || p.chip;
      const facts = [chipName, p.flash_mb ? `${p.flash_mb} MB` : null, p.mac ? `MAC ${p.mac}` : null].filter(Boolean).join(" · ");  // p.label repete o título em frase: fica só no log
      const envs = t.envs || [];
      return [el("div", {}, el("b", {}, headline), facts ? el("div", { class: "small muted", style: { marginTop: "3px" } }, facts) : null),
        el("div", { class: "small muted" }, p.flash_needed ? "Próximo passo: você dá nome e função, e o Bip grava o firmware dele e manda a rede pelo cabo." : "O firmware já é o atual: falta só o nome, a função e mandar a rede pelo cabo."),
        p.needs_env ? el("div", {}, el("div", { style: { marginBottom: "8px" } }, "Não consegui descobrir o chip. Que placa é?"),
          envs.length ? el("div", { class: "seg pl-seg" }, ...envs.map((e) => el("button", { class: `seg-b ${f.env === e.key ? "on" : ""}`, type: "button", onclick: () => { f.env = e.key; renderWiz(); } }, e.label || e.key)))
            : el("div", { class: "small muted" }, "não há firmware pronto para escolher — rode ./scripts/placas-firmware"),
          el("div", { class: "small muted", style: { marginTop: "8px" } }, "Se escolher errado não estraga nada: a gravação recusa e você tenta de novo.")) : null];
    };
    const renderWiz = () => {
      if (!wiz) return;
      const w = wiz, t = (d && d.tools) || {}, wifi = (d && d.wifi) || {};
      if (w.view === "job" && curJob && curJob.port && curJob.port !== w.port) { w.port = curJob.port; w.probe = null; w.last = null; }  // a tarefa em curso é de outra porta: segue ela
      if (w.view === "job" && curJob && curJob.kind === "identificar" && curJob.status === "ok") adopt(curJob);
      const f = w.form, p = w.probe || {};
      const netList = (curJob && curJob.error_code === "rede_invisivel" && curJob.result && curJob.result.redes) || p.redes || null;
      const toWifi = () => wifiModal(backToWiz, netList);
      const close = btn("Fechar", modal.close, "ghost");
      let idx = 0, st = "now"; const body = [], foot = [];

      if (w.view === "post") {  // pedindo a identificação
        if (w.err) {
          st = "fail"; body.push(errBlock(w.err.message, w.err.fix)); foot.push(close);
          if (w.err.code === "ja_rodando" && curJob && curJob.status === "rodando") foot.push(btn("Acompanhar a que está rodando", () => followJob(), "primary"));
          else if (!PL_NO_RETRY.has(w.err.code)) foot.push(btn("Tentar de novo", () => startProbe(), "primary"));
        } else { st = "active"; body.push(phaseLine("pedindo ao Bip para olhar a porta…")); foot.push(close); }
      } else if (w.view === "achado") {  // o que a placa é
        const refused = !!(p.refused || PL_REFUSED[p.kind]);
        st = refused ? "fail" : "now"; body.push(...probeView(p, f, t));
        if (refused) foot.push(btn("Fechar", modal.close, "primary"));
        else foot.push(close, btn("Continuar", () => { if (p.needs_env && !f.env) { toast("escolha o tipo da placa", "err"); return; } w.view = "dados"; w.err = null; renderWiz(); }, "primary"));
      } else if (w.view === "dados") {  // nome, função, cômodo
        idx = 1;
        const name = el("input", { class: "input", value: f.name, maxlength: 40, placeholder: "ex.: Gás da cozinha", oninput: () => { f.name = name.value; }, onkeydown: (e) => { if (e.key === "Enter") submitForm(); } });
        const place = el("input", { class: "input", value: f.place, maxlength: 32, placeholder: "ex.: cozinha", oninput: () => { f.place = place.value; }, onkeydown: (e) => { if (e.key === "Enter") submitForm(); } });
        const roles = (d && d.roles) || [];
        const opts = el("div", { class: "options" }, ...roles.map((r) => {
          const pick = () => { f.role = r.key; $$(".option", opts).forEach((x) => { x.classList.toggle("selected", x === o); x.setAttribute("aria-pressed", x === o ? "true" : "false"); }); };
          const o = el("div", { class: `option ${r.key === f.role ? "selected" : ""}`, role: "button", tabindex: "0", "aria-pressed": r.key === f.role ? "true" : "false", onclick: pick, onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } } },
            el("div", { class: "name" }, r.label || r.key), r.desc ? el("div", { class: "desc" }, r.desc) : null, r.pins ? el("div", { class: "desc" }, `ligação: ${r.pins}`) : null);
          return o;
        }));
        const blind = !!wifi.ssid && (Array.isArray(p.redes) ? !p.redes.some((r) => r.ssid === wifi.ssid) : p.sees_wifi === false);
        body.push(w.err ? errBlock(w.err.message, w.err.fix) : null, field("Nome", name),
          el("div", { class: "field" }, el("span", { class: "lab" }, "Função"), roles.length ? opts : el("div", { class: "small muted" }, "o Bip não mandou a lista de funções")),
          field("Cômodo", place),
          wifi.ssid ? el("div", { class: "row between" }, el("span", {}, el("span", { class: "muted" }, "Wi‑Fi: "), el("b", {}, wifi.ssid)), btn("trocar", toWifi, "sm ghost"))
            : notice("warn", el("div", {}, "Falta a rede: sem ela não dá para configurar placas"), el("div", { style: { marginTop: "8px" } }, btn("Definir Wi‑Fi", toWifi, "sm primary"))),
          blind ? notice("warn", `Daqui a placa não está enxergando a rede ${q(wifi.ssid)}. Elas só usam 2,4 GHz — confira o nome (maiúsculas contam) ou aproxime do roteador.`) : null,
          p.needs_confirm ? notice("warn", el("div", {}, "Esta placa não se identificou. Gravar apaga o programa que estiver nela."),
            el("div", { class: "row pl-allow" }, switchEl(f.allow, (v) => { f.allow = v; }, "pode gravar"), el("span", {}, "pode gravar"))) : null);
        foot.push(btn("Voltar", () => { w.view = "achado"; w.err = null; renderWiz(); }, "ghost"),
          btn(w.posting ? "começando…" : p.flash_needed ? "Gravar e configurar" : "Configurar", submitForm, "primary", { disabled: w.posting }));
      } else {  // acompanhando a tarefa
        const j = curJob;
        if (!j) { st = "fail"; body.push(notice("warn", "Não achei mais a tarefa — o Bip pode ter reiniciado.")); foot.push(close, btn("Começar de novo", () => startProbe(), "primary")); }
        else {
          const inst = j.kind === "instalar"; idx = inst ? 2 : 0;
          if (w.err) body.push(errBlock(w.err.message, w.err.fix));
          if (j.status === "rodando") {
            st = "active"; body.push(phaseLine(PL_PHASE[j.phase] || "trabalhando…"));
            if (inst && j.phase === "gravar") { const pct = Math.max(0, Math.min(100, Math.round(Number(j.progress) || 0))); body.push(el("div", { class: "row" }, el("progress", { class: "pl-progress", value: pct, max: 100 }), el("span", { class: "score" }, `${pct}%`))); }
            body.push(logView(j), el("div", { class: "small muted" }, "Pode fechar esta janela: a tarefa continua, e a tela avisa quando terminar. Não tire a placa da USB."));
            foot.push(btn("", cancelJob, "ghost", { html: ICON.stop + " cancelar" }), close);
          } else if (inst && j.status === "ok") {
            idx = 3; st = "done";
            const r = j.result || {}; const b = r.board || {}; const live = ((d && d.boards) || []).find((x) => x.id === b.id);
            const online = live ? !!live.online : !j.warning;
            body.push(notice("good", `${b.name || (w.last && w.last.name) ? q(b.name || w.last.name) : "A placa"} ${online ? "está online" : "está configurada"}${r.ip ? ` (${r.ip})` : ""}. Pode tirar da USB e ligar na tomada.`),
              j.warning ? notice("warn", j.warning) : null);
            foot.push(btn("Fechar", modal.close, "primary"));
          } else {  // erro ou cancelada
            st = "fail";
            const code = j.error_code || ""; const canceled = j.status === "cancelada";
            if (canceled) body.push(notice("warn", el("div", {}, j.error || "Cancelado."), el("div", { class: "pl-fix" }, j.fix || (inst ? "Se parou no meio da gravação, a placa ficou sem programa: é só configurar de novo." : ""))));
            else body.push(errBlock(j.error || PL_FALLBACK[code], j.fix));
            if (code === "rede_invisivel") body.push(el("div", {}, el("div", { class: "small muted", style: { marginBottom: "6px" } }, "redes que a placa enxerga agora:"), redesList(j.result && j.result.redes)));
            body.push(logView(j));
            foot.push(close);
            if (inst && w.probe) foot.push(btn("Voltar", () => { w.view = "dados"; w.err = null; renderWiz(); }, "ghost"));
            if (["senha", "rede", "rede_invisivel", "sem_wifi"].includes(code)) foot.push(btn(code === "sem_wifi" ? "Definir Wi‑Fi" : "Trocar Wi‑Fi", toWifi));
            if (code === "rede_invisivel" && w.last) foot.push(btn("Tentar mesmo assim", () => startSetup({ skip_scan: true }), "", { disabled: w.posting }));
            if (!PL_NO_RETRY.has(code)) foot.push(inst && w.last ? btn(w.posting ? "começando…" : "Tentar de novo", () => startSetup(), "primary", { disabled: w.posting }) : btn(inst ? "Começar de novo" : "Tentar de novo", () => startProbe(), "primary"));
          }
        }
      }
      const known = p.known || null;
      const changed = paint(wizBox, el("div", { class: "row between" }, el("h3", {}, known ? `Placa ${q(known.name || shortId(known.id))}` : "Placa nova"), el("span", { class: "mono muted pl-port" }, w.port || "")),
        plStepper(idx, st), ...body, el("div", { class: "row pl-foot" }, ...foot));
      if (changed) { const lg = $(".sc-live", wizBox); if (lg) lg.scrollTop = lg.scrollHeight; }
    };

    // ---- página
    const render = () => {
      if (!alive()) return;
      if (!d) {
        const off = loadErr && loadErr.status === 409;
        paint(offCard, el("h3", {}, "Placas"),
          off ? [notice("warn", el("div", {}, loadErr.message), loadErr.fix ? el("div", { class: "pl-fix" }, loadErr.fix) : null), el("div", { class: "hint", style: { marginTop: "10px" } }, "esta tela volta sozinha quando o Bip subir com as placas ligadas")]
            : el("div", { class: "empty" }, loadErr ? (loadErr.status ? loadErr.message : "sem resposta do Bip — ele está rodando?") : "carregando…"));
        if (!offCard.isConnected) root.replaceChildren(offCard);
        return;
      }
      dropGone(); renderMain(); renderUsb(); renderWifi();
      if (!grid.isConnected) root.replaceChildren(grid);
      if (wizShown() && wiz.view !== "dados") renderWiz();  // no formulário não: redesenhar tiraria o cursor do campo
    };
    const soon = debounce(load, 400);
    S.refreshers.add((kind, data) => { if (kind !== "placas") return; if (data && data.kind === "tarefa") pollSoon(); else soon(); });  // o evento só avisa; os dados vêm de GET /api/boards (só do dono)
    const timer = setInterval(() => {  // 3 s com a página aberta, 1 s com tarefa rodando; para sozinho ao sair da página
      if (!alive()) { clearInterval(timer); return; }
      if (document.hidden) return;
      ticks += 1;
      if (curJob && curJob.status === "rodando" && Date.now() - polledAt > 900) pollJob();
      if (ticks % 3 === 0) load();
      if (d) loadRadar();  // o radar anda de segundo em segundo, como o batimento das placas
    }, 1000);
    await load();
    if (d) loadRadar();
  }

  async function route() {
    $("#drawer").classList.remove("open"); $("#scrim").classList.remove("open"); modal.close();
    const hash = location.hash.replace(/^#\/?/, "") || "inicio";
    const [page, arg] = hash.split("/");
    S.page = PAGES[page] ? page : "inicio";
    $$("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.page === S.page));
    const [t, sub] = TITLES[S.page]; $("#page-title").textContent = t; $("#page-sub").textContent = sub;
    S.refreshers.clear();
    if (S.leave) { const leave = S.leave; S.leave = null; try { leave(); } catch (err) { console.warn(err); } }  // a página que sai solta o que segura (a Casa 3D: o contexto WebGL)
    const root = $("#page"); root.className = "fade-in"; root.replaceChildren(el("div", { class: "empty" }, "carregando…"));
    try { await PAGES[S.page](root, arg); } catch (e) { root.replaceChildren(el("div", { class: "empty" }, `erro: ${e.message}`)); console.error(e); }
  }
  window.addEventListener("hashchange", route);

  // ================================================================== INÍCIO
  async function pageInicio(root) {
    const st = S.state || await api("/api/state"); S.state = st;
    const log = await api("/api/log?limit=30");
    if (!S.feed.length) S.feed = log.episodes.filter((e) => e.role !== "obs").map((e) => ({ role: e.role, text: e.text, who: e.speaker }));
    const feed = el("div", { class: "feed tall", id: "feed" });
    const renderFeed = () => { feed.replaceChildren(...S.feed.map((m) => el("div", { class: `bubble ${m.role === "user" ? "user" : "robot"}` }, el("span", { class: "who" }, m.role === "user" ? (m.who || st.owner) : `${st.robot}${m.emotion ? " · " + m.emotion : ""}${m.route ? " · " + m.route : ""}`), m.text))); feed.scrollTop = feed.scrollHeight; };
    renderFeed();
    const input = el("input", { class: "input", placeholder: `Fale com ${st.robot} por texto…` });
    const send = async () => { const t = input.value.trim(); if (!t) return; input.value = ""; try { const r = await api("/api/chat", { body: { text: t } }); if (!r.queued) { onEvent("reply", { user: t, speaker: st.owner, ...r.reply }); } } catch (e) { toast(e.message, "err"); } };
    input.onkeydown = (e) => { if (e.key === "Enter") send(); };
    const micBtn = el("button", { class: "btn icon", title: "ditar", html: ICON.mic });
    micBtn.onclick = () => { micBtn.classList.add("recording"); speech.listen((txt) => { input.value = txt; }, () => { micBtn.classList.remove("recording"); if (input.value.trim()) send(); }); };

    const affectCard = el("div", { class: "card" });
    const presenceCard = el("div", { class: "card" });
    const statsCard = el("div", { class: "card" });
    const renderSide = () => {
      const a = S.state.affect || {}; const notable = a.notable;
      affectCard.replaceChildren(el("h3", {}, "Sentimento percebido"),
        el("div", { class: "row between" }, el("div", { class: "stat" }, el("span", { class: "num", style: { fontSize: "24px" } }, AFFECT_PT[a.label] || "—"), el("span", { class: "lbl" }, notable ? `confiança ${Math.round((a.confidence || 0) * 100)}%` : "nada digno de nota")), moodMiniGauge(a)),
        el("p", { class: "small muted", style: { margin: "8px 0 0" } }, S.state.affect_description || "Fale com o robô (espaço na janela) para ele perceber o tom de voz."),
        el("a", { href: "#/sentimento", class: "small" }, "ver em detalhe →"));
      presenceCard.replaceChildren(el("h3", {}, "Na frente da câmera"),
        (S.state.presence || []).length ? el("div", { class: "chips" }, ...S.state.presence.map((p) => el("span", { class: "chip" }, p.label))) : el("div", { class: "muted small" }, "ninguém reconhecido agora"),
        el("div", { class: "sep" }), el("div", { class: "small muted" }, speakerLine(S.state)),
        S.state.voice_id ? el("div", { class: "small muted" }, S.state.voice_id.enabled ? `reconhecimento de voz: ${S.state.voice_id.engine} · ${S.state.voice_id.samples} amostra(s)` : "reconhecimento de voz desligado (sem microfone/modelo)") : null);
      const c = S.state.counts || {};
      statsCard.replaceChildren(el("h3", {}, "Memória"), el("div", { class: "grid cols-2", style: { gap: "10px" } },
        el("div", { class: "stat" }, el("span", { class: "num" }, c.facts ?? 0), el("span", { class: "lbl" }, "fatos")),
        el("div", { class: "stat" }, el("span", { class: "num" }, c.people ?? 0), el("span", { class: "lbl" }, "pessoas")),
        el("div", { class: "stat" }, el("span", { class: "num" }, c.documents ?? 0), el("span", { class: "lbl" }, "histórias")),
        el("div", { class: "stat" }, el("span", { class: "num" }, c.episodes ?? 0), el("span", { class: "lbl" }, "falas registradas"))),
        el("div", { class: "sep" }), el("div", { class: "row" },
          el("button", { class: "btn sm", html: ICON.moon + " Dormir (consolidar)", onclick: async (e) => { e.currentTarget.disabled = true; try { const r = await api("/api/sleep", { method: "POST" }); toast(r.summary, "ok"); await refreshState(); renderSide(); } catch (err) { toast(err.message, "err"); } e.currentTarget.disabled = false; } }),
          el("a", { href: "#/cerebro", class: "btn sm ghost" }, "abrir o cérebro")));
    };
    renderSide();
    const profCard = el("div", { class: "card" }, el("h3", {}, "Perfil ativo"), el("p", { style: { margin: 0 } }, st.profile_summary), el("div", { class: "row", style: { marginTop: "10px" } }, el("a", { href: "#/personalidade", class: "btn sm" }, "ajustar personalidade")));
    const loopCard = el("div", { class: "card" });
    const LOOP_PT = { responder: "responder", ouvir: "transcrever", olhar: "olhar", cumprimentar: "cumprimentar", sono: "sono (memória)" };
    const PRIO_PT = { interactive: "pessoa", reactive: "reação", background: "fundo" };
    const TIER_PT = { local: "local", local_grande: "local maior", remoto: "remoto", nuvem: "nuvem" };
    const modelsBlock = (md) => {  // roteador de modelos: em que nível cada decisão rodou, quantas vezes subiu, e se alguma imagem saiu
      if (!md || !md.tiers) return null;
      const tiers = md.tiers.map((t) => el("span", { class: `chip${t.available ? " accent" : ""}`, title: t.available ? (t.model || "") : (t.why || "indisponível") }, `${TIER_PT[t.tier] || t.tier}${t.available ? "" : " ✕"}`));
      const rows = Object.entries(md.decisions || {}).sort((a, b) => b[1].n - a[1].n).slice(0, 8).map(([name, d]) => el("div", { class: "small", style: { padding: "2px 0" } },
        el("b", {}, name), el("span", { class: "muted" }, ` ${d.n}× · ` + Object.entries(d.niveis).filter(([, v]) => v.n).map(([k, v]) => `${TIER_PT[k] || k} ${v.n}${v.media_s != null ? ` (${Number(v.media_s).toFixed(1)} s)` : ""}`).join(" · ")
          + (d.subidas ? ` · ${d.subidas} subida${d.subidas > 1 ? "s" : ""}` : "") + (d.erros ? ` · ${d.erros} erro${d.erros > 1 ? "s" : ""}` : ""))));
      const out = Object.entries(md.images_out || {});
      const egress = (md.image_egress || []).map((t) => TIER_PT[t] || t).join(" e ");
      return el("div", { style: { marginTop: "10px", borderTop: "1px solid var(--border)", paddingTop: "8px" } },
        el("div", { class: "row between" }, el("b", { class: "small" }, "Roteador de modelos"), el("div", { class: "chips" }, ...tiers)),
        rows.length ? el("div", { style: { marginTop: "4px" } }, ...rows) : el("div", { class: "hint" }, "nenhuma decisão passou por ele ainda"),
        el("div", { class: "hint", style: { marginTop: "4px" } }, out.length ? `imagens que saíram do notebook: ${out.map(([k, n]) => `${n} para ${TIER_PT[k] || k}`).join(", ")}` : egress ? `imagem de câmera pode ir para: ${egress} (nenhuma saiu ainda)` : "nenhuma imagem sai do notebook"),
        (md.warnings || []).length ? el("div", { class: "small", style: { color: "#f3d28f" } }, md.warnings.join(" · ")) : null);
    };
    const renderLoop = async () => { let d; try { d = await api("/api/loop"); } catch { return; }
      let md = null; try { md = await api("/api/models"); } catch { md = null; }
      if (!d.enabled) { loopCard.replaceChildren(el("h3", {}, "Fila do cérebro"), el("div", { class: "hint" }, "sem event loop (modo antigo)")); return; }
      const g = d.model_gate || {}; const m = d.model || {};
      const row = (t, icon) => el("div", { class: "small", style: { display: "grid", gridTemplateColumns: "1fr auto", gap: "8px", alignItems: "center", padding: "3px 0" } },
        el("span", { style: { overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", minWidth: 0 }, title: t.label || "" }, `${icon} ${LOOP_PT[t.kind] || t.kind}`, t.label && t.label !== t.kind ? el("span", { class: "muted" }, ` · ${t.label}`) : null),
        el("span", { class: "chip", style: { whiteSpace: "nowrap" } }, `${PRIO_PT[t.priority] || t.priority}${t.state === "running" ? ` · ${Number(t.ran_s).toFixed(0)}s` : ` · ~${Number(t.est_s).toFixed(0)}s`}`));
      loopCard.replaceChildren(el("div", { class: "row between" }, el("h3", {}, "Fila do cérebro"), m.breaker_open ? el("span", { class: "sev urgente" }, "modelo fora") : el("span", { class: "hint" }, `${d.stats.delivered} entregues`)),
        (d.active.length || d.queued.length || d.ready.length) ? el("div", {}, ...d.active.map((t) => row(t, "▶")), ...d.queued.slice(0, 5).map((t) => row(t, "·")), ...d.ready.map((t) => row(t, "✓"))) : el("div", { class: "hint" }, "ocioso — nada esperando"),
        el("div", { class: "hint", style: { marginTop: "6px" } }, `modelo: ${g.active ? `ocupado (${(g.holders || []).map((h) => h.who).join(", ")})` : "livre"}${g.waiting ? ` · ${g.waiting} esperando` : ""} · ${g.preemptions || 0} vezes a pessoa passou na frente do fundo · espera máx ${g.max_wait_s || 0}s`),
        modelsBlock(md)); };
    renderLoop();
    const debouncedLoop = debounce(renderLoop, 400);
    const sceneCard = el("div", { class: "card" });
    const renderScene = () => { const sc = (S.state || st).scene; const vis = (S.state || st).vision;
      sceneCard.replaceChildren(el("h3", {}, "O que ele vê"), sc ? el("div", { class: "stack" }, el("div", { style: { fontSize: "15px" } }, sc.text),
        sc.change ? el("div", { class: "small muted" }, `mudou: ${sc.change}`) : null,
        el("div", { class: "chips" }, ...(sc.animals || []).map((a) => el("span", { class: "chip accent" }, `🐾 ${a}`)), ...(sc.objects || []).slice(0, 4).map((o) => el("span", { class: "chip" }, o)), ...(sc.expressions || []).map((e) => el("span", { class: "chip" }, `☺ ${e}`)), sc.light ? el("span", { class: "chip" }, `luz ${sc.light}`) : null),
        el("div", { class: "hint" }, `há ${Math.round(sc.age_s || 0)} s · ${Number(sc.latency_s || 0).toFixed(1)} s para descrever · ${sc.people} pessoa(s) na imagem${vis && vis.stats ? ` · ${vis.stats.descricoes} descrições` : ""}`))
        : el("div", { class: "hint" }, vis && vis.enabled ? "visão contínua ligada: a primeira descrição aparece quando a câmera mostrar algo" : "visão contínua desligada (sem câmera real ou cérebro falso)")); };
    renderScene();
    const evoCard = el("div", { class: "card" });
    const renderEvo = () => { const ev = (S.state || st).evolution; if (!ev || !ev.enabled) { evoCard.replaceChildren(el("h3", {}, "Auto-evolução"), el("div", { class: "hint" }, "desligada")); return; }
      evoCard.replaceChildren(el("h3", {}, "Auto-evolução"), el("div", { class: "row", style: { gap: "14px" } }, ...Object.entries(ev.goals || {}).map(([k, v]) => el("div", { class: "stat" }, el("span", { class: "num", style: { fontSize: "22px" } }, v), el("span", { class: "lbl" }, k)))),
        el("div", { class: "small muted", style: { marginTop: "8px" } }, `${ev.environment}`), el("div", { class: "hint", style: { marginTop: "4px" } }, `${ev.cycles} ciclos · ${ev.principles} princípios · ${ev.rules} regras de ambiente${ev.pending ? ` · ${ev.pending} aguardando você` : ""}`),
        ev.last_summary ? el("div", { class: "hint" }, ev.last_summary) : null, el("div", { class: "row", style: { marginTop: "10px" } }, el("a", { href: "#/evolucao", class: "btn sm" }, "ver a evolução"))); };
    renderEvo();
    root.replaceChildren(el("div", { class: "grid cols-3" },
      el("div", { class: "card span-2" }, el("h3", {}, "Conversa ao vivo"), feed, el("div", { class: "row", style: { marginTop: "12px" } }, input, micBtn, el("button", { class: "btn primary icon", html: ICON.send, onclick: send }))),
      el("div", { class: "stack" }, presenceCard, sceneCard, loopCard, affectCard, evoCard, statsCard, profCard)));
    S.refreshers.add((kind) => { if (kind === "reply" || kind === "transcript") renderFeed(); if (kind === "affect" || kind === "presence" || kind === "memory" || kind === "speaker") renderSide(); if (kind === "evolution" || kind === "reply") setTimeout(renderEvo, 600); if (kind === "scene") renderScene(); if (kind === "loop" || kind === "reply" || kind === "modelos") debouncedLoop(); if (kind === "profile") profCard.querySelector("p").textContent = S.state.profile_summary = summarizeProfile(S.profile); });
  }
  function speakerLine(st) {
    const sp = st.speaker || {};
    if (sp.unknown) return "quem fala: voz desconhecida — o robô vai perguntar o nome";
    const via = sp.via ? ` · via ${sp.via}${sp.score != null ? ` (${Number(sp.score).toFixed(2)})` : ""}` : "";
    return `quem fala: ${sp.name || st.owner}${via}${sp.is_child ? " · modo criança" : ""}`;
  }
  function moodMiniGauge(a) {
    const conf = Math.round((a.confidence || 0) * 100);
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.setAttribute("viewBox", "0 0 64 64"); svg.style.width = "64px"; svg.style.height = "64px";
    const r = 26, c = 2 * Math.PI * r; svg.innerHTML = `<circle cx="32" cy="32" r="${r}" fill="none" stroke="var(--surface-3)" stroke-width="7"/><circle cx="32" cy="32" r="${r}" fill="none" stroke="var(--accent)" stroke-width="7" stroke-linecap="round" stroke-dasharray="${(conf / 100) * c} ${c}" transform="rotate(-90 32 32)"/><text x="32" y="36" text-anchor="middle" style="fill:var(--text-primary);font-size:13px;font-weight:600">${conf}%</text>`;
    return svg;
  }
  function summarizeProfile(p) { if (!p) return ""; return `voz ${p.voice} · velocidade ${Number(p.speed).toFixed(2)} · humanidade ${p.humanity} · personalidade ${p.personality} · inteligência ${p.intelligence}`; }

  // ================================================================== PERSONALIDADE
  async function pagePersonalidade(root) {
    const data = await api("/api/profile"); S.profile = data.profile; S.options = data.options;
    let draft = JSON.parse(JSON.stringify(data.profile)); let effects = data.effects; let dirty = false;
    const opts = data.options;

    const voiceGrid = el("div", { class: "options" });
    const persGrid = el("div", { class: "options" });
    const effectsBox = el("div", { class: "stack" });
    const saveBtn = el("button", { class: "btn primary", html: ICON.check + " Salvar e aplicar" });
    const summary = el("div", { class: "muted small" });

    const rangeField = (key, label, { min = 0, max = 100, step = 1, ends = ["", ""], describe = null } = {}) => {
      const inp = el("input", { type: "range", min, max, step, value: draft[key] });
      const val = el("b", {}, fmtVal(key, draft[key]));
      const desc = el("div", { class: "hint" }, describe ? describe(draft[key]) : "");
      const setPct = () => inp.style.setProperty("--pct", `${((inp.value - min) / (max - min)) * 100}%`);
      setPct();
      inp.oninput = () => { draft[key] = step < 1 ? Number(inp.value) : Number(inp.value); val.textContent = fmtVal(key, draft[key]); if (describe) desc.textContent = describe(draft[key]); setPct(); markDirty(); preview(); };
      return el("label", { class: "field" }, el("span", { class: "lab" }, label, val), el("div", { class: "range-wrap" }, inp, el("div", { class: "ends" }, el("span", {}, ends[0]), el("span", {}, ends[1]))), desc);
    };
    function fmtVal(key, v) { if (key === "speed") return `${Number(v).toFixed(2)}×`; if (key === "intelligence") return `${v} · ${intelLabel(v)}`; return String(v); }
    // "Só local" exatamente quando a nuvem está fechada (o mesmo corte de Profile.allows_cloud, vindo do servidor)
    const localOnly = (v) => v <= (opts.local_only_max ?? 10);
    const intelLevel = (v) => { if (localOnly(v)) return opts.intelligence_levels[0]; let pick = opts.intelligence_levels[1]; for (const lv of opts.intelligence_levels.slice(1)) if (v >= lv.value - 12) pick = lv; return pick; };
    function intelLabel(v) { return intelLevel(v).nome; }
    const humanityDesc = (v) => v >= 75 ? "Soa como gente: interjeições, hesitações, emoção na voz e no texto." : v >= 45 ? "Caloroso e natural, com uma pitada de emoção." : v >= 20 ? "Cordial e direto: pouca emoção, sem floreios." : "Máquina educada: objetivo, literal, sem emoção.";
    const intelDesc = (v) => intelLevel(v).descricao;
    const verbDesc = (v) => v < 25 ? "1 frase, no máximo 2" : v < 55 ? "1 a 3 frases" : v < 80 ? "2 a 4 frases" : "até um parágrafo curto";

    const traitsBox = el("div", { class: "stack" });
    const renderTraits = () => {
      traitsBox.replaceChildren(...opts.traits.map((t) => {
        const inp = el("input", { type: "range", min: 0, max: 100, value: draft.traits[t] }); const val = el("b", {}, draft.traits[t]);
        const setPct = () => inp.style.setProperty("--pct", `${inp.value}%`); setPct();
        inp.oninput = () => { draft.traits[t] = Number(inp.value); val.textContent = inp.value; setPct(); markDirty(); preview(); };
        return el("label", { class: "field" }, el("span", { class: "lab" }, t[0].toUpperCase() + t.slice(1), val), inp);
      }));
    };
    const renderVoices = () => voiceGrid.replaceChildren(...opts.voices.map((v) => el("div", { class: `option ${draft.voice === v.id ? "selected" : ""}`, onclick: () => { draft.voice = v.id; renderVoices(); markDirty(); preview(); } }, el("div", { class: "name" }, el("i", { class: `gen ${v.genero}` }), v.nome), el("div", { class: "desc" }, v.descricao))));
    const renderPers = () => persGrid.replaceChildren(...opts.personalities.map((p) => el("div", { class: `option ${draft.personality === p.id ? "selected" : ""}`, onclick: () => { draft.personality = p.id; draft.traits = { ...p.traits }; renderPers(); renderTraits(); markDirty(); preview(); } }, el("div", { class: "name" }, p.nome), el("div", { class: "desc" }, p.descricao))));
    renderVoices(); renderPers(); renderTraits();

    const renderEffects = () => {
      const e = effects; if (!e) return;
      const routeChip = (r) => el("span", { class: `route ${r.route}` }, { local: "local", local_think: "local (raciocínio)", cloud: "nuvem (OpenAI)" }[r.route] || r.route);
      const probs = (p) => el("div", { class: "probs", title: `local ${p.local} · raciocínio ${p.local_think} · nuvem ${p.cloud}` }, ...["local", "local_think", "cloud"].map((k) => el("i", { class: `p-${k}`, style: { width: `${(p[k] || 0) * 100}%` } })));
      effectsBox.replaceChildren(
        el("div", {}, el("h4", {}, "Como o roteador local/nuvem decide com este perfil"), el("div", { class: "hint" }, `viés de nuvem ${e.cloud_bias > 0 ? "+" : ""}${e.cloud_bias} · ${e.allows_cloud ? "nuvem permitida" : "nuvem desligada"} · nível ${e.intelligence_label}`)),
        el("div", { class: "list" }, ...Object.entries(e.router_samples).map(([k, r]) => el("div", { class: "item" }, el("div", {}, el("div", { class: "text small" }, `“${r.text}”`), el("div", { class: "meta" }, probs(r.probs))), routeChip(r)))),
        el("div", { class: "legend" }, el("span", {}, el("i", { style: { background: "var(--series-3)" } }), "local"), el("span", {}, el("i", { style: { background: "#9085e9" } }), "raciocínio local"), el("span", {}, el("i", { style: { background: "var(--series-1)" } }), "nuvem")),
        el("div", { class: "sep" }),
        el("h4", {}, "Persona que entra no prompt"), el("p", { class: "small", style: { margin: 0 } }, e.persona),
        el("ul", { class: "small muted", style: { margin: "6px 0 0", paddingLeft: "18px" } }, ...e.style_rules.map((r) => el("li", {}, r.replace(/^- /, "")))),
        el("h4", { style: { marginTop: "10px" } }, "Entrega da voz (Realtime)"), el("p", { class: "small", style: { margin: 0 } }, e.voice_style),
        el("div", { class: "hint", style: { marginTop: "6px" } }, `voz local (plano B): ${e.local_voice} a ${e.local_rate} ppm · respostas: ${e.sentence_budget}`),
        el("details", { style: { marginTop: "10px" } }, el("summary", { class: "small muted", style: { cursor: "pointer" } }, "ver o trecho do system prompt"), el("pre", { class: "prompt" }, e.prompt_excerpt)));
    };
    renderEffects();
    const preview = debounce(async () => { try { const r = await api("/api/profile/preview", { body: draft }); effects = r.effects; summary.textContent = r.summary; renderEffects(); } catch (e) { console.warn(e); } }, 350);
    function markDirty() { dirty = true; saveBtn.disabled = false; saveBtn.innerHTML = ICON.check + " Salvar e aplicar"; }
    saveBtn.onclick = async () => { saveBtn.disabled = true; saveBtn.textContent = "aplicando…"; try { const r = await api("/api/profile", { method: "PUT", body: draft }); S.profile = r.profile; draft = JSON.parse(JSON.stringify(r.profile)); effects = r.effects; summary.textContent = r.summary; renderEffects(); dirty = false; saveBtn.innerHTML = ICON.check + " Aplicado"; toast("Perfil aplicado ao cérebro e à voz", "ok"); await refreshState(); } catch (e) { toast(e.message, "err"); saveBtn.disabled = false; saveBtn.innerHTML = ICON.check + " Salvar e aplicar"; } };
    saveBtn.disabled = true; saveBtn.innerHTML = ICON.check + " Aplicado"; summary.textContent = data.summary;
    const custom = el("textarea", { class: "input", placeholder: "ex.: fale como um surfista; nunca use gírias; chame o Leo de capitão", oninput: (e) => { draft.custom_instructions = e.target.value; markDirty(); preview(); } }, draft.custom_instructions || "");

    root.replaceChildren(el("div", { class: "grid cols-3" },
      el("div", { class: "stack span-2" },
        el("div", { class: "card" }, el("h3", {}, "Voz"), el("div", { class: "hint", style: { marginBottom: "10px" } }, "Voz da OpenAI Realtime (a voz local do Mac acompanha). Trocar a voz reconecta a sessão de voz em segundos."), voiceGrid,
          el("div", { style: { marginTop: "14px" } }, rangeField("speed", "Velocidade da fala", { min: 0.5, max: 1.5, step: 0.05, ends: ["devagar", "rápido"] }))),
        el("div", { class: "card" }, el("h3", {}, "Quão humano"), rangeField("humanity", "Humanidade", { ends: ["máquina", "gente"], describe: humanityDesc }),
          el("div", { style: { marginTop: "12px" } }, rangeField("verbosity", "Tamanho das respostas", { ends: ["curtas", "longas"], describe: verbDesc }))),
        el("div", { class: "card" }, el("h3", {}, "Personalidade"), persGrid, el("div", { class: "sep" }), el("h4", {}, "Traços finos"), traitsBox),
        el("div", { class: "card" }, el("h3", {}, "Inteligência"), rangeField("intelligence", "Nível de inteligência", { ends: ["só o cérebro local", "quase tudo pela OpenAI"], describe: intelDesc }),
          el("div", { class: "hint", style: { marginTop: "8px" } }, "Interfere de verdade: desloca o limiar do roteador, multiplica o peso da nuvem na heurística e libera (ou bloqueia) a auto-escalação [[AJUDA]] do modelo local.")),
        el("div", { class: "card" }, el("h3", {}, "Instruções do dono"), custom)),
      el("div", { class: "stack" },
        el("div", { class: "card", style: { position: "sticky", top: "16px" } }, el("h3", {}, "Efeito real"), summary, el("div", { class: "sep" }), effectsBox, el("div", { class: "sep" }), el("div", { class: "row" }, saveBtn, el("button", { class: "btn ghost", onclick: () => { if (dirty) confirmBox("Descartar alterações?", "As mudanças não salvas serão perdidas.", () => route(), "Descartar"); } }, "Descartar"))))));
  }

  // ================================================================== CÉREBRO
  async function pageCerebro(root, arg) {
    const q = decodeURIComponent(arg || "");
    const input = el("input", { placeholder: "Busque ou fale: “minha vó foi pra São Paulo”, “o que o Bip sabe do Antônio?”", value: q });
    const micBtn = el("button", { class: "btn icon ghost", title: "falar a busca", html: ICON.mic });
    const results = el("div", { class: "stack", style: { marginTop: "16px" } });
    const editBtn = el("button", { class: "btn primary", html: ICON.spark + " Editar por voz" });
    let current = null; // resultados atuais (foco do agente)

    const doSearch = async () => {
      const text = input.value.trim();
      results.replaceChildren(el("div", { class: "empty" }, "procurando…"));
      try {
        if (!text) { current = null; await renderOverview(); return; }
        const r = await api(`/api/brain/search?q=${encodeURIComponent(text)}`); current = r; renderResults(r);
        history.replaceState(null, "", `#/cerebro/${encodeURIComponent(text)}`);
      } catch (e) { results.replaceChildren(el("div", { class: "empty" }, e.message)); }
    };
    input.onkeydown = (e) => { if (e.key === "Enter") doSearch(); };
    micBtn.onclick = () => { micBtn.classList.add("recording"); speech.listen((txt) => { input.value = txt; }, () => { micBtn.classList.remove("recording"); doSearch(); }); };
    editBtn.onclick = () => openAgent({ mode: "brain", query: input.value.trim(), fact_ids: current ? current.facts.map((f) => f.id) : [], story_ids: current ? current.documents.map((d) => d.id) : [], person_ids: current ? current.people.map((p) => p.id) : [] }, "Editar a memória por voz");

    async function renderOverview() {
      const ov = await api("/api/brain/overview");
      const layerItems = Object.entries(ov.layers).map(([k, v]) => ({ label: LAYER_PT[k] || k, value: v }));
      const maxL = Math.max(1, ...layerItems.map((i) => i.value));
      results.replaceChildren(
        el("div", { class: "grid cols-4" },
          el("div", { class: "card stat" }, el("span", { class: "num" }, ov.counts.facts), el("span", { class: "lbl" }, `fatos ativos · ${ov.counts.superseded} superados (histórico)`)),
          el("div", { class: "card stat" }, el("span", { class: "num" }, ov.counts.people), el("span", { class: "lbl" }, `pessoas · ${ov.counts.relations} relações`)),
          el("div", { class: "card stat" }, el("span", { class: "num" }, ov.counts.documents), el("span", { class: "lbl" }, "histórias")),
          el("div", { class: "card stat" }, el("span", { class: "num" }, ov.counts.faces), el("span", { class: "lbl" }, "rostos cadastrados"))),
        el("div", { class: "grid cols-3" },
          el("div", { class: "card span-2" }, el("div", { class: "row between" }, el("h3", {}, "Pessoas"), el("button", { class: "btn sm ghost", html: ICON.plus + " pessoa", onclick: () => personForm() })), peopleGrid(ov.people)),
          el("div", { class: "card" }, el("h3", {}, "Camadas da memória"), bars(layerItems, { max: maxL }), el("div", { class: "hint", style: { marginTop: "10px" } }, ov.vector_info))),
        el("div", { class: "card" }, el("div", { class: "row between" }, el("h3", {}, "Aprendido recentemente"), el("button", { class: "btn sm ghost", html: ICON.plus + " fato", onclick: () => factForm() })), factList(ov.recent_facts)));
    }
    function renderResults(r) {
      const nothing = !r.people.length && !r.facts.length && !r.documents.length && !r.episodes.length;
      const blocks = [];
      if (r.references && r.references.length) blocks.push(el("div", { class: "chips" }, ...r.references.map((x) => el("span", { class: "chip accent" }, `“${x.relation}” → ${x.of || "?"}`)), ...(r.unknown_relations || []).map((x) => el("span", { class: "chip" }, `“${x}”: ninguém no grafo ainda`))));
      if (r.people.length) blocks.push(el("div", { class: "card" }, el("h3", {}, "Pessoas relacionadas"), peopleGrid(r.people)));
      blocks.push(el("div", { class: "grid cols-2" },
        el("div", { class: "card" }, el("div", { class: "row between" }, el("h3", {}, `Fatos relacionados (${r.facts.length})`), el("button", { class: "btn sm ghost", html: ICON.plus, title: "novo fato", onclick: () => factForm({ text: r.query }) })), r.facts.length ? factList(r.facts, { highlight: true }) : el("div", { class: "empty" }, "nenhum fato bate com a busca")),
        el("div", { class: "card" }, el("div", { class: "row between" }, el("h3", {}, `Histórias (${r.documents.length})`), el("button", { class: "btn sm ghost", html: ICON.plus, title: "nova história", onclick: () => storyForm() })), r.documents.length ? storyList(r.documents) : el("div", { class: "empty" }, "nenhuma história relacionada"))));
      if (r.episodes.length) blocks.push(el("div", { class: "card" }, el("h3", {}, "Conversas parecidas"), el("div", { class: "list" }, ...r.episodes.map((e) => el("div", { class: "item" }, el("div", {}, el("div", { class: "text" }, `“${e.text}”`), el("div", { class: "meta" }, fmtDate(e.ts), el("span", { class: "score" }, `sim ${e.score}`))))))));
      if (nothing) blocks.push(el("div", { class: "card" }, el("div", { class: "empty" }, "Nada na memória sobre isso ainda. Use “Editar por voz” para ensinar, ou adicione um fato.")));
      results.replaceChildren(...blocks);
    }
    root.replaceChildren(el("div", { class: "row" }, el("div", { class: "search", style: { flex: 1 } }, input, micBtn, el("button", { class: "btn sm", onclick: doSearch }, "Buscar")), editBtn), results);
    await doSearch();
    S.refreshers.add((kind) => { if (kind === "memory") doSearch(); });
  }

  function peopleGrid(people) {
    const list = people.filter((p) => !p.placeholder || p.facts > 0);
    if (!list.length) return el("div", { class: "empty" }, "nenhuma pessoa conhecida ainda — apresente alguém ao robô");
    return el("div", { class: "people" }, ...list.map((p) => el("div", { class: "person", onclick: () => openPerson(p.id) },
      el("div", { class: "row" }, el("div", { class: `avatar ${p.placeholder ? "ph" : p.gender || ""}` }, initials(p.name)), el("div", {}, el("div", { class: "nm" }, p.name, p.is_child ? el("span", { class: "tag child", style: { marginLeft: "6px" } }, "criança") : null), el("div", { class: "rel" }, p.is_owner ? "dono" : p.label_for_owner || p.relation || (p.placeholder ? "nome ainda desconhecido" : "sem relação conhecida")))),
      p.attributes && Object.keys(p.attributes).length ? el("div", { class: "attrs" }, ...Object.entries(p.attributes).slice(0, 3).map(([k, v]) => el("span", {}, `${k}: ${v}`))) : null,
      el("div", { class: "cnt" }, el("span", {}, `${p.facts ?? 0} fatos`), el("span", {}, `${p.stories ?? 0} histórias`), p.faces ? el("span", {}, `${p.faces} rostos`) : null, p.voices ? el("span", {}, `🎙 ${p.voices} vozes`) : null))));
  }
  function impDots(n) { return el("span", { class: "imp", title: `importância ${n}/5` }, ...[1, 2, 3, 4, 5].map((i) => el("i", { class: i <= n ? "on" : "" }))); }
  function factList(facts, { highlight = false } = {}) {
    return el("div", { class: "list" }, ...facts.map((f) => el("div", { class: `item ${highlight && f.score && f.score > 0.6 ? "hl" : ""}`, dataset: { id: f.id } },
      el("div", {}, el("div", { class: "text" }, f.entity && !f.entity.name.startsWith(S.state?.owner || "§") && !f.text.toLowerCase().startsWith(f.entity.name.toLowerCase()) ? el("b", {}, `${f.entity.name}: `) : null, f.text),
        el("div", { class: "meta" }, el("span", { class: `tag lay-${f.layer}` }, LAYER_PT[f.layer] || f.layer), f.predicate ? el("span", { class: "tag" }, `${f.predicate} = ${f.value}`) : null, f.sensitivity === "privada" ? el("span", { class: "tag privada" }, "privado") : null, impDots(f.importance), f.score != null ? el("span", { class: "score" }, `#${f.id} · ${f.score}`) : el("span", { class: "score" }, `#${f.id}`), f.updated_at ? fmtDate(f.updated_at) : null)),
      el("div", { class: "actions" }, el("button", { class: "btn sm ghost icon", title: "editar", html: ICON.edit, onclick: () => factForm(f) }), el("button", { class: "btn sm ghost icon", title: "apagar", html: ICON.trash, onclick: () => confirmBox("Apagar este fato?", f.text, async () => { await api(`/api/brain/facts/${f.id}`, { method: "DELETE" }); toast("fato apagado", "ok"); route(); }, "Apagar") })))));
  }
  function storyList(docs) {
    return el("div", { class: "list" }, ...docs.map((d) => el("div", { class: "item", dataset: { id: d.id } },
      el("div", {}, el("div", { class: "text" }, el("b", {}, d.title), d.when ? el("span", { class: "muted" }, ` · ${d.when}`) : null), el("div", { class: "small", style: { marginTop: "4px" } }, d.text), el("div", { class: "meta" }, ...d.entities.map((e) => el("span", { class: "tag lay-people" }, e.name)), el("span", { class: "score" }, `#${d.id}${d.score != null ? " · " + d.score : ""}`))),
      el("div", { class: "actions" }, el("button", { class: "btn sm ghost icon", html: ICON.edit, onclick: () => storyForm(d) }), el("button", { class: "btn sm ghost icon", html: ICON.trash, onclick: () => confirmBox("Apagar esta história?", d.title, async () => { await api(`/api/brain/stories/${d.id}`, { method: "DELETE" }); toast("história apagada", "ok"); route(); }, "Apagar") })))));
  }
  function factForm(f = {}) {
    const text = el("textarea", { class: "input" }, f.text || "");
    const about = el("input", { class: "input", placeholder: "sobre quem (nome ou “minha mãe”); vazio = casa/vida", value: f.entity ? f.entity.name : "" });
    const imp = el("input", { type: "range", min: 1, max: 5, value: f.importance || 4 }); imp.style.setProperty("--pct", `${((imp.value - 1) / 4) * 100}%`); imp.oninput = () => imp.style.setProperty("--pct", `${((imp.value - 1) / 4) * 100}%`);
    const priv = el("div", { class: `switch ${f.sensitivity === "privada" ? "on" : ""}`, onclick: (e) => e.currentTarget.classList.toggle("on") });
    const pred = el("input", { class: "input", placeholder: "atributo (opcional): cidade, profissão…", value: f.predicate || "" });
    const val = el("input", { class: "input", placeholder: "valor", value: f.value || "" });
    modal.open([el("h3", {}, f.id ? `Editar fato #${f.id}` : "Novo fato"), el("label", { class: "field" }, el("span", { class: "lab" }, "Texto"), text),
      f.id ? null : el("label", { class: "field" }, el("span", { class: "lab" }, "Sobre"), about),
      f.id ? null : el("div", { class: "grid cols-2", style: { gap: "10px" } }, pred, val),
      el("div", { class: "row between" }, el("label", { class: "field", style: { flex: 1 } }, el("span", { class: "lab" }, "Importância"), imp), el("label", { class: "field" }, el("span", { class: "lab" }, "Privado"), priv)),
      el("div", { class: "row", style: { justifyContent: "flex-end" } }, el("button", { class: "btn ghost", onclick: modal.close }, "Cancelar"), el("button", { class: "btn primary", onclick: async () => {
        try {
          if (f.id) await api(`/api/brain/facts/${f.id}`, { method: "PUT", body: { text: text.value, importance: Number(imp.value), sensitivity: priv.classList.contains("on") ? "privada" : "normal" } });
          else await api("/api/brain/facts", { body: { text: text.value, about: about.value || null, importance: Number(imp.value), private: priv.classList.contains("on"), predicate: pred.value || null, value: val.value || null } });
          modal.close(); toast("memória atualizada", "ok"); route();
        } catch (e) { toast(e.message, "err"); } } }, "Salvar"))]);
  }
  function storyForm(d = {}) {
    const title = el("input", { class: "input", placeholder: "título", value: d.title || "" }); const text = el("textarea", { class: "input" }, d.text || "");
    const when = el("input", { class: "input", placeholder: "quando (ex.: infância do Leo, 2015)", value: d.when || "" });
    const parts = el("input", { class: "input", placeholder: "participantes separados por vírgula", value: d.entities ? d.entities.map((e) => e.name).join(", ") : "" });
    modal.open([el("h3", {}, d.id ? `Editar história #${d.id}` : "Nova história"), title, text, when, d.id ? null : parts,
      el("div", { class: "row", style: { justifyContent: "flex-end" } }, el("button", { class: "btn ghost", onclick: modal.close }, "Cancelar"), el("button", { class: "btn primary", onclick: async () => {
        try {
          if (d.id) await api(`/api/brain/stories/${d.id}`, { method: "PUT", body: { title: title.value, text: text.value, when: when.value } });
          else await api("/api/brain/stories", { body: { title: title.value, text: text.value, when: when.value || null, participants: parts.value.split(",").map((s) => s.trim()).filter(Boolean) } });
          modal.close(); toast("história salva", "ok"); route();
        } catch (e) { toast(e.message, "err"); } } }, "Salvar"))]);
  }
  function personForm() {
    const name = el("input", { class: "input", placeholder: "nome" }); const rel = el("input", { class: "input", placeholder: "relação com o dono (opcional): mãe, noiva, filho, amigo…" }); const age = el("input", { class: "input", placeholder: "idade (opcional)", type: "number", min: 0, max: 120 });
    modal.open([el("h3", {}, "Nova pessoa"), name, rel, age, el("div", { class: "row", style: { justifyContent: "flex-end" } }, el("button", { class: "btn ghost", onclick: modal.close }, "Cancelar"), el("button", { class: "btn primary", onclick: async () => {
      try { if (!name.value.trim()) return; if (rel.value.trim()) await api("/api/brain/relations", { body: { a: name.value.trim(), how: rel.value.trim(), b: "eu" } }); else await api("/api/brain/facts", { body: { text: `${name.value.trim()} é uma pessoa conhecida da família.`, about: name.value.trim(), importance: 2 } });
        if (age.value) { const p = await api(`/api/brain/search?q=${encodeURIComponent(name.value.trim())}`); const person = p.people[0]; if (person) await api(`/api/brain/people/${person.id}`, { method: "PUT", body: { age: Number(age.value) } }); }
        modal.close(); toast("pessoa cadastrada", "ok"); route(); } catch (e) { toast(e.message, "err"); } } }, "Salvar"))]);
  }
  async function openPerson(id) {
    let d; try { d = await api(`/api/brain/people/${id}`); } catch (e) { toast(e.message, "err"); return; }
    const e = d.entity;
    const body = [
      el("div", { class: "row" }, el("div", { class: `avatar ${e.placeholder ? "ph" : e.gender || ""}`, style: { width: "52px", height: "52px", fontSize: "18px" } }, initials(e.name)), el("div", {}, el("div", { style: { fontSize: "18px", fontWeight: 650 } }, e.name, e.is_child ? el("span", { class: "tag child", style: { marginLeft: "8px" } }, "criança") : null), el("div", { class: "muted small" }, e.is_owner ? "dono" : e.label_for_owner || e.relation || "sem relação conhecida", e.aliases.length ? ` · também: ${e.aliases.join(", ")}` : ""))),
      e.attributes && Object.keys(e.attributes).length ? el("div", { class: "attrs" }, ...Object.entries(e.attributes).map(([k, v]) => el("span", {}, `${k}: ${v}`))) : null,
      el("div", { class: "row small muted" }, el("span", {}, `👁 ${e.faces || 0} amostra(s) de rosto`), e.faces ? el("button", { class: "btn sm ghost", onclick: () => confirmBox("Esquecer o rosto?", `O robô deixa de reconhecer ${e.name} pela câmera até uma nova apresentação.`, async () => { await api(`/api/brain/people/${e.id}/faces`, { method: "DELETE" }); toast("rostos apagados", "ok"); openPerson(e.id); }, "Esquecer") }, "esquecer") : null,
        el("span", {}, `🎙 ${e.voices || 0} amostra(s) de voz${d.voice_sources && Object.keys(d.voice_sources).length ? " (" + Object.entries(d.voice_sources).map(([k, v]) => `${k} ${v}`).join(", ") + ")" : ""}`), e.voices ? el("button", { class: "btn sm ghost", onclick: () => confirmBox("Esquecer a voz?", `O robô deixa de reconhecer ${e.name} pela voz até ela se apresentar de novo.`, async () => { await api(`/api/brain/people/${e.id}/voices`, { method: "DELETE" }); toast("vozes apagadas", "ok"); openPerson(e.id); }, "Esquecer") }, "esquecer") : null),
      d.relatives.length ? el("div", {}, el("h4", {}, "Família e relações"), el("div", { class: "chips" }, ...d.relatives.map((r) => el("span", { class: "chip", style: { cursor: "pointer" }, onclick: () => openPerson(r.id) }, `${r.name} · ${r.how}`)))) : null,
      el("div", {}, el("div", { class: "row between" }, el("h4", {}, `Fatos (${d.facts.length})`), el("button", { class: "btn sm ghost", html: ICON.plus, onclick: () => factForm({ entity: { name: e.name } }) })), d.facts.length ? factList(d.facts) : el("div", { class: "empty" }, "nada ainda")),
      d.mentioned_in.length ? el("div", {}, el("h4", {}, "Citado em"), factList(d.mentioned_in)) : null,
      d.documents.length ? el("div", {}, el("h4", {}, "Histórias"), storyList(d.documents)) : null,
      d.history.length ? el("details", {}, el("summary", { class: "small muted", style: { cursor: "pointer" } }, `histórico: ${d.history.length} fato(s) superado(s)`), el("div", { class: "list", style: { marginTop: "8px", opacity: 0.7 } }, ...d.history.map((f) => el("div", { class: "item" }, el("div", { class: "text small" }, f.text, " ", el("span", { class: "score" }, fmtDate(f.updated_at))))))) : null,
      el("details", {}, el("summary", { class: "small muted", style: { cursor: "pointer" } }, "ficha como o cérebro vê"), el("pre", { class: "prompt" }, d.profile)),
    ];
    const foot = [
      el("button", { class: "btn", html: ICON.spark + " Editar por voz", onclick: () => openAgent({ mode: "brain", query: e.name, fact_ids: d.facts.map((f) => f.id), story_ids: d.documents.map((x) => x.id), person_ids: [e.id] }, `Editar ${e.name} por voz`) }),
      el("button", { class: "btn", html: ICON.edit + " Dados", onclick: () => editPersonForm(e) }),
      el("span", { style: { flex: 1 } }),
      e.is_owner ? null : el("button", { class: "btn danger sm", html: ICON.trash, title: "apagar pessoa", onclick: () => confirmBox(`Apagar ${e.name}?`, "Fatos, histórias e rostos ligados a essa pessoa também somem.", async () => { await api(`/api/brain/people/${e.id}`, { method: "DELETE" }); drawer.close(); toast("pessoa apagada", "ok"); route(); }, "Apagar") }),
    ];
    drawer.open(e.name, body, foot.filter(Boolean));
  }
  function editPersonForm(e) {
    const name = el("input", { class: "input", value: e.name }); const gender = el("select", { class: "input" }, el("option", { value: "" }, "gênero: não sei"), el("option", { value: "F", selected: e.gender === "F" }, "feminino"), el("option", { value: "M", selected: e.gender === "M" }, "masculino"));
    const age = el("input", { class: "input", type: "number", placeholder: "idade", value: e.attributes && e.attributes.idade ? parseInt(e.attributes.idade) : "" });
    const attrs = el("textarea", { class: "input", placeholder: "atributos, um por linha: cidade: Campinas" }, Object.entries(e.attributes || {}).filter(([k]) => k !== "idade").map(([k, v]) => `${k}: ${v}`).join("\n"));
    modal.open([el("h3", {}, `Dados de ${e.name}`), name, gender, age, attrs, el("div", { class: "row", style: { justifyContent: "flex-end" } }, el("button", { class: "btn ghost", onclick: modal.close }, "Cancelar"), el("button", { class: "btn primary", onclick: async () => {
      const attributes = {}; for (const line of attrs.value.split("\n")) { const [k, ...rest] = line.split(":"); if (k && rest.length) attributes[k.trim()] = rest.join(":").trim(); }
      try { await api(`/api/brain/people/${e.id}`, { method: "PUT", body: { name: name.value !== e.name ? name.value : null, gender: gender.value || null, attributes, age: age.value || null } }); modal.close(); toast("pessoa atualizada", "ok"); openPerson(e.id); route(); } catch (err) { toast(err.message, "err"); } } }, "Salvar"))]);
  }

  // ================================================================== FAMÍLIA
  async function pageFamilia(root, arg) {
    const [ov, fam] = await Promise.all([api("/api/parental"), api("/api/family")]);
    const kids = ov.children;
    const detail = el("div", { class: "stack" });
    const kidsBox = el("div", { class: "people" });
    let selected = arg ? Number(arg) : (kids[0] ? kids[0].entity_id : null);
    const renderKids = () => kidsBox.replaceChildren(...kids.map((k) => el("div", { class: `person ${selected === k.entity_id ? "hl" : ""}`, style: selected === k.entity_id ? { borderColor: "var(--accent)" } : {}, onclick: () => { selected = k.entity_id; history.replaceState(null, "", `#/familia/${k.entity_id}`); renderKids(); renderDetail(); } },
      el("div", { class: "row" }, el("div", { class: `avatar ${k.gender || ""}` }, initials(k.name)), el("div", {}, el("div", { class: "nm" }, k.name), el("div", { class: "rel" }, `${k.age != null ? k.age + " anos" : "idade?"}${k.relation ? " · " + k.relation : ""}`))),
      el("div", { class: "cnt" }, el("span", {}, `${k.turns} falas`), k.open_attention ? el("span", { class: "sev atencao" }, `${k.open_attention} atenção`) : null, !k.enabled ? el("span", { class: "tag" }, "modo desligado") : null))),
      el("div", { class: "person", style: { borderStyle: "dashed", alignContent: "center", justifyItems: "center", color: "var(--text-muted)" }, onclick: () => childForm(ov) }, el("div", { html: ICON.plus, style: { width: "22px" } }), "adicionar criança"));
    renderKids();

    async function renderDetail() {
      if (!selected) { detail.replaceChildren(el("div", { class: "card" }, el("div", { class: "empty" }, "Quando alguém disser “esse é meu filho, tem 9 anos”, o modo criança liga sozinho e a criança aparece aqui. Você também pode adicionar manualmente."))); return; }
      detail.replaceChildren(el("div", { class: "empty" }, "carregando…"));
      let rep; try { rep = await api(`/api/parental/children/${selected}`); } catch (e) { detail.replaceChildren(el("div", { class: "empty" }, e.message)); return; }
      const child = rep.child; const latest = rep.latest;
      const areaItems = Object.entries(rep.areas).map(([k, a]) => ({ key: k, label: a.nome, value: latest ? latest.areas[k].score : 50, title: latest ? `${latest.areas[k].nota} · confiança ${Math.round(latest.areas[k].confianca * 100)}%` : a.descricao }));
      const assessBtn = el("button", { class: "btn sm", html: ICON.spark + " Avaliar agora", onclick: async (e) => { e.currentTarget.disabled = true; e.currentTarget.textContent = "avaliando…"; try { await api(`/api/parental/children/${selected}/assess`, { method: "POST" }); toast("avaliação atualizada", "ok"); renderDetail(); } catch (err) { toast(err.message, "err"); renderDetail(); } } });
      const histSeries = rep.history.length >= 2 ? el("div", { class: "grid cols-3", style: { gap: "10px" } }, ...Object.entries(rep.areas).map(([k, a]) => el("div", {}, el("div", { class: "small muted" }, a.nome), sparkline(rep.history.map((h) => h.scores[k]), { w: 260, h: 44, min: 0, max: 100, zero: 50 })))) : el("div", { class: "hint" }, "A evolução aparece aqui a partir da segunda avaliação (o robô reavalia sozinho a cada conversas novas).");
      const evid = latest ? Object.entries(latest.areas).filter(([, a]) => a.evidencias && a.evidencias.length).map(([k, a]) => el("div", { class: "item" }, el("div", {}, el("div", { class: "text small" }, el("b", {}, rep.areas[k].nome), a.nota ? ` — ${a.nota}` : ""), el("div", { class: "meta" }, ...a.evidencias.slice(0, 2).map((q) => el("span", { class: "chip" }, `“${q}”`)))))) : [];
      const attention = rep.attention;
      const sevIcon = (s) => s === "urgente" ? ICON.warn : ICON.info;
      detail.replaceChildren(
        el("div", { class: "card" }, el("div", { class: "row between" }, el("div", { class: "row" }, el("div", { class: `avatar ${child.gender || ""}`, style: { width: "48px", height: "48px" } }, initials(child.name)), el("div", {}, el("div", { style: { fontSize: "18px", fontWeight: 650 } }, child.name), el("div", { class: "muted small" }, `${child.age != null ? child.age + " anos" : "idade não informada"} · faixa ${child.age_band} · ${rep.turns} falas registradas${child.relation ? " · " + child.relation + " de " + S.state.owner : ""}`))),
          el("div", { class: "row" }, el("label", { class: "row small muted" }, "modo criança", el("div", { class: `switch ${child.enabled ? "on" : ""}`, onclick: async (e) => { const on = !e.currentTarget.classList.contains("on"); await api(`/api/parental/children/${selected}`, { method: "PUT", body: { enabled: on } }); e.currentTarget.classList.toggle("on", on); toast(on ? "modo criança ligado" : "modo criança desligado", "ok"); } })), el("button", { class: "btn sm ghost", html: ICON.edit, title: "editar", onclick: () => childForm(ov, child) }))),
          el("div", { class: "hint", style: { marginTop: "10px" } }, `Com ${child.name}, o ${S.state.robot} vira um amigo da mesma idade: vocabulário da faixa etária, sem sermão, ensina brincando e respeita as restrições abaixo.`)),
        el("div", { class: "grid cols-2" },
          el("div", { class: "card" }, el("div", { class: "row between" }, el("h3", {}, "Desenvolvimento por área"), assessBtn),
            latest ? bars(areaItems, { max: 100, refAt: 50, fmt: (v) => v }) : el("div", { class: "empty" }, "Ainda sem avaliação. Deixe a criança conversar com o robô e clique em “Avaliar agora”."),
            el("div", { class: "legend" }, el("span", {}, el("i", { style: { background: "var(--data)" } }), "nível aparente (0–100)"), el("span", {}, el("i", { style: { background: "var(--text-muted)", width: "2px", height: "12px", borderRadius: 0 } }), "50 = esperado para a idade")),
            latest ? el("div", { class: "hint", style: { marginTop: "8px" } }, `avaliado ${fmtDate(latest.ts)} ${fmtTime(latest.ts)} com ${latest.episodes} falas · ${latest.model === "heuristica" ? "heurística léxica (sem modelo)" : "modelo " + latest.model}`) : null),
          el("div", { class: "card" }, el("h3", {}, "Resumo para os pais"), latest ? el("p", { style: { margin: 0 } }, latest.summary) : el("div", { class: "empty" }, "—"),
            latest && latest.strengths.length ? el("div", { style: { marginTop: "10px" } }, el("div", { class: "small muted" }, "pontos fortes"), el("div", { class: "chips" }, ...latest.strengths.map((s) => el("span", { class: "chip accent" }, s)))) : null,
            latest && latest.suggestions.length ? el("div", { style: { marginTop: "10px" } }, el("div", { class: "small muted" }, "sugestões"), el("ul", { class: "small", style: { margin: "4px 0 0", paddingLeft: "18px" } }, ...latest.suggestions.map((s) => el("li", {}, s)))) : null)),
        el("div", { class: "grid cols-2" },
          el("div", { class: "card" }, el("div", { class: "row between" }, el("h3", {}, `Pontos de atenção (${attention.filter((a) => !a.resolved).length} em aberto)`)),
            attention.length ? el("div", { class: "list" }, ...attention.map((a) => el("div", { class: "item", style: a.resolved ? { opacity: 0.5 } : {} }, el("div", {}, el("div", { class: "row" }, el("span", { class: `sev ${a.severity}`, html: sevIcon(a.severity) + " " + a.severity }), el("span", { class: "text" }, a.text)), el("div", { class: "meta" }, fmtDate(a.ts), ...a.evidence.slice(0, 1).map((q) => el("span", { class: "chip" }, `“${q}”`)))), el("div", { class: "actions" }, el("button", { class: "btn sm ghost icon", title: a.resolved ? "reabrir" : "resolver", html: ICON.check, onclick: async () => { await api(`/api/parental/attention/${a.id}`, { method: "PUT", body: { resolved: !a.resolved } }); renderDetail(); } }))))) : el("div", { class: "empty" }, "nada que mereça atenção por enquanto")),
          el("div", { class: "card" }, el("h3", {}, "Evidências"), evid.length ? el("div", { class: "list" }, ...evid) : el("div", { class: "empty" }, "as frases da criança que sustentam a avaliação aparecem aqui"))),
        el("div", { class: "card" }, el("h3", {}, "Evolução"), histSeries),
        el("div", { class: "card" }, el("div", { class: "row between" }, el("h3", {}, "Restrições"), el("div", { class: "row" }, el("button", { class: "btn sm", html: ICON.plus + " regra", onclick: () => ruleForm(selected) }), el("button", { class: "btn sm primary", html: ICON.mic + " Adicionar por voz", onclick: () => openAgent({ mode: "parental", child_id: selected, person_ids: [selected] }, `Restrições para ${child.name} — por voz`) }))),
          rulesList(rep.rules, () => renderDetail()), el("div", { class: "hint", style: { marginTop: "8px" } }, "Temas bloqueados são barrados antes do modelo; horário, tempo e linguagem entram como instruções no cérebro e na voz.")),
        rep.recent.length ? el("div", { class: "card" }, el("h3", {}, "Últimas conversas"), el("div", { class: "feed" }, ...rep.recent.map((e) => el("div", { class: `bubble ${e.role === "user" ? "user" : "robot"}` }, el("span", { class: "who" }, e.role === "user" ? child.name : S.state.robot), e.text)))) : null);
    }
    const graphCard = el("div", { class: "card" }, el("h3", {}, "Grafo da família"), fam.nodes.length > 1 ? familyGraph(fam.nodes, fam.edges) : el("div", { class: "empty" }, "o grafo cresce conforme a família se apresenta ao robô"), el("div", { class: "hint", style: { marginTop: "6px" } }, "Clique numa pessoa para ver a ficha. Linhas tracejadas = parentesco deduzido."));
    const globalRules = el("div", { class: "card" }, el("div", { class: "row between" }, el("h3", {}, "Regras para todas as crianças"), el("div", { class: "row" }, el("button", { class: "btn sm", html: ICON.plus, onclick: () => ruleForm(null) }), el("button", { class: "btn sm", html: ICON.mic, title: "por voz", onclick: () => openAgent({ mode: "parental" }, "Restrições gerais — por voz") }))), rulesList(ov.global_rules, () => route()));
    root.replaceChildren(el("div", { class: "stack" }, el("div", { class: "card" }, el("h3", {}, `Crianças da casa (${kids.length})`), kidsBox), detail, el("div", { class: "grid cols-2" }, globalRules, graphCard)));
    renderDetail();
    S.refreshers.add((kind) => { if (kind === "parental") renderDetail(); });
  }
  function rulesList(rules, onChange) {
    if (!rules.length) return el("div", { class: "empty" }, "nenhuma regra ainda");
    const KIND_PT = { tema: "tema", horario: "horário", tempo: "tempo", linguagem: "linguagem", comportamento: "comportamento", outro: "outro" };
    return el("div", { class: "list" }, ...rules.map((r) => el("div", { class: "item", style: r.active ? {} : { opacity: 0.5 } },
      el("div", {}, el("div", { class: "text" }, r.text), el("div", { class: "meta" }, el("span", { class: "tag" }, KIND_PT[r.kind] || r.kind), r.params.topics ? el("span", { class: "chip" }, `bloqueia: ${r.params.topics.join(", ")}`) : null, r.params.after ? el("span", { class: "chip" }, `depois das ${r.params.after}`) : null, r.params.before ? el("span", { class: "chip" }, `antes das ${r.params.before}`) : null, r.params.max_minutes ? el("span", { class: "chip" }, `máx. ${r.params.max_minutes} min`) : null, el("span", { class: "score" }, `#${r.id} · ${r.created_by}`), r.child_id ? null : el("span", { class: "tag" }, "todas"))),
      el("div", { class: "actions" }, el("div", { class: `switch ${r.active ? "on" : ""}`, title: "ativa", onclick: async (e) => { const on = !e.currentTarget.classList.contains("on"); await api(`/api/parental/rules/${r.id}`, { method: "PUT", body: { active: on } }); onChange(); } }), el("button", { class: "btn sm ghost icon", html: ICON.trash, onclick: () => confirmBox("Remover esta regra?", r.text, async () => { await api(`/api/parental/rules/${r.id}`, { method: "DELETE" }); toast("regra removida", "ok"); onChange(); }, "Remover") })))));
  }
  function ruleForm(childId) {
    const text = el("textarea", { class: "input", placeholder: "ex.: não fale de videogame depois das 21h · nada de assuntos assustadores · no máximo 30 minutos por dia" });
    const micBtn = el("button", { class: "btn icon", html: ICON.mic, onclick: () => { micBtn.classList.add("recording"); speech.listen((t) => { text.value = t; }, () => micBtn.classList.remove("recording")); } });
    modal.open([el("h3", {}, childId ? "Nova regra para esta criança" : "Nova regra para todas as crianças"), el("div", { class: "row" }, text, micBtn), el("div", { class: "hint" }, "O sistema classifica a regra (tema, horário, tempo, linguagem) e extrai os parâmetros."),
      el("div", { class: "row", style: { justifyContent: "flex-end" } }, el("button", { class: "btn ghost", onclick: modal.close }, "Cancelar"), el("button", { class: "btn primary", onclick: async () => { try { const r = await api("/api/parental/rules", { body: { text: text.value, child_id: childId } }); modal.close(); toast(`regra adicionada (${r.kind})`, "ok"); route(); } catch (e) { toast(e.message, "err"); } } }, "Adicionar"))]);
  }
  function childForm(ov, child = null) {
    const sel = el("select", { class: "input" }, el("option", { value: "" }, "— pessoa nova —"), ...ov.candidates.map((c) => el("option", { value: c.id }, `${c.name}${c.relation ? " (" + c.relation + ")" : ""}`)));
    const name = el("input", { class: "input", placeholder: "nome (se for pessoa nova)" }); const rel = el("input", { class: "input", placeholder: "relação com você: filho, filha, sobrinha, neto…" });
    const age = el("input", { class: "input", type: "number", min: 1, max: 17, placeholder: "idade", value: child ? child.age ?? "" : "" });
    const interests = el("input", { class: "input", placeholder: "interesses separados por vírgula (dinossauros, futebol…)", value: child ? child.interests.join(", ") : "" });
    modal.open([el("h3", {}, child ? `Editar ${child.name}` : "Adicionar criança"), child ? null : sel, child ? null : name, child ? null : rel, age, interests,
      el("div", { class: "row", style: { justifyContent: "flex-end" } }, el("button", { class: "btn ghost", onclick: modal.close }, "Cancelar"), el("button", { class: "btn primary", onclick: async () => {
        try {
          const body = { age: age.value ? Number(age.value) : null, interests: interests.value.split(",").map((s) => s.trim()).filter(Boolean) };
          if (child) await api(`/api/parental/children/${child.entity_id}`, { method: "PUT", body });
          else await api("/api/parental/children", { body: { ...body, entity_id: sel.value || null, name: name.value || null, relation: rel.value || null } });
          modal.close(); toast("criança salva", "ok"); route();
        } catch (e) { toast(e.message, "err"); } } }, "Salvar"))].filter(Boolean));
  }

  // ================================================================== SENTIMENTO
  async function pageSentimento(root) {
    let data = await api("/api/affect");
    if (!S.affectHistory.length && data.history) S.affectHistory = data.history.map((h) => ({ ...h }));
    const big = el("div", { class: "card" }); const map = el("div", { class: "card" }); const srcCard = el("div", { class: "card" }); const prosCard = el("div", { class: "card" }); const histCard = el("div", { class: "card" }); const ctxCard = el("div", { class: "card" });
    const render = () => {
      const st = data.state;
      big.replaceChildren(el("h3", {}, "Agora"), el("div", { class: "row between" }, el("div", { class: "stat" }, el("span", { class: "num", style: { fontSize: "40px" } }, AFFECT_PT[st.label] || st.label), el("span", { class: "lbl" }, st.notable ? `confiança ${Math.round(st.confidence * 100)}% · valência ${st.valence > 0 ? "+" : ""}${st.valence.toFixed(2)} · ativação ${st.arousal.toFixed(2)}` : "nada digno de nota — estado neutro/calmo")), moodMiniGauge(st)),
        el("p", { style: { margin: "10px 0 0" } }, data.description || "Fale com o robô para ele perceber como você está."),
        st.cues && st.cues.length ? el("div", { class: "chips", style: { marginTop: "10px" } }, ...st.cues.map((c) => el("span", { class: "chip accent" }, c))) : null,
        data.guidance ? el("div", { class: "hint", style: { marginTop: "12px" } }, el("b", {}, "orientação ao cérebro: "), data.guidance) : null,
        data.voice_hint ? el("div", { class: "hint" }, data.voice_hint) : null);
      map.replaceChildren(el("h3", {}, "Mapa do humor"), moodMap(st, S.affectHistory), el("div", { class: "hint", style: { marginTop: "8px" } }, "horizontal: valência (negativo → positivo) · vertical: ativação (calmo → agitado) · rastro = últimos estados"));
      const srcs = st.sources || {}; const total = Object.values(srcs).reduce((a, b) => a + b, 0) || 1;
      const srcItems = [["voz", "s1"], ["texto", "s2"], ["visao", "s3"]].map(([k, cls]) => ({ label: { voz: "tom de voz", texto: "palavras", visao: "câmera" }[k], value: Math.round(((srcs[k] || 0) / total) * 100), cls }));
      srcCard.replaceChildren(el("h3", {}, "Peso de cada fonte"), el("div", { class: "bars" }, ...srcItems.map((it) => { const trk = el("div", { class: "trk" }, el("div", { class: `fil ${it.cls}`, style: { width: `${it.value}%` } })); return el("div", { class: "bar" }, el("span", { class: "lab" }, it.label), trk, el("span", { class: "val" }, `${it.value}%`)); })),
        el("div", { class: "legend" }, el("span", {}, el("i", { style: { background: "var(--series-1)" } }), "voz"), el("span", {}, el("i", { style: { background: "var(--series-2)" } }), "texto"), el("span", {}, el("i", { style: { background: "var(--series-3)" } }), "câmera")),
        el("div", { class: "sep" }), el("h4", {}, "Pontuação por rótulo"), st.scores && Object.keys(st.scores).length ? bars(Object.entries(st.scores).sort((a, b) => b[1] - a[1]).slice(0, 6).map(([k, v]) => ({ label: AFFECT_PT[k] || k, value: Math.round(v * 100) })), { max: 100, fmt: (v) => `${v}%` }) : el("div", { class: "empty small" }, "—"));
      const p = data.prosody;
      const base = data.baselines && (data.baselines[data.speaker.name] || data.baselines["_"]);
      prosCard.replaceChildren(el("h3", {}, "Última fala medida (prosódia)"), p ? el("dl", { class: "kv" },
        el("dt", {}, "volume"), el("dd", {}, `${p.loudness_db.toFixed(1)} dBFS (pico ${p.peak_db.toFixed(1)})${base && base.loudness_db != null ? ` · normal ${base.loudness_db.toFixed(1)}` : ""}`),
        el("dt", {}, "tom (f0)"), el("dd", {}, p.pitch_hz ? `${Math.round(p.pitch_hz)} Hz · variação ${p.pitch_range_st.toFixed(1)} st${base && base.pitch_hz ? ` · normal ${Math.round(base.pitch_hz)} Hz` : ""}` : "sem tom claro"),
        el("dt", {}, "velocidade"), el("dd", {}, `${p.speech_rate.toFixed(1)} picos/s${base && base.speech_rate ? ` · normal ${base.speech_rate.toFixed(1)}` : ""}`),
        el("dt", {}, "pausas"), el("dd", {}, `${Math.round(p.pause_ratio * 100)}% do trecho`),
        el("dt", {}, "ofegância"), el("dd", {}, `${p.breathiness.toFixed(2)} rajadas/s`),
        el("dt", {}, "aspereza"), el("dd", {}, `${Math.round(p.harshness * 100)}% de energia aguda`),
        el("dt", {}, "duração"), el("dd", {}, `${p.duration_s}s (${p.speech_s}s de fala)`)) : el("div", { class: "empty" }, "nenhuma fala medida ainda — aperte espaço na janela e fale"),
        el("div", { class: "hint", style: { marginTop: "8px" } }, "O normal de cada pessoa é aprendido ao longo das conversas; o modelo trabalha com os desvios."));
      const hist = S.affectHistory;
      histCard.replaceChildren(el("h3", {}, "Linha do tempo"), el("div", { class: "small muted" }, "ativação"), sparkline(hist.map((h) => h.arousal), { w: 640, h: 64, min: 0, max: 1 }), el("div", { class: "small muted", style: { marginTop: "6px" } }, "valência"), sparkline(hist.map((h) => h.valence), { w: 640, h: 64, min: -1, max: 1, zero: 0, color: "var(--series-1)" }),
        el("div", { class: "chips", style: { marginTop: "8px" } }, ...hist.slice(-8).map((h) => el("span", { class: "chip" }, AFFECT_PT[h.label] || h.label))));
      const tester = el("input", { class: "input", placeholder: "teste uma frase: “QUE SACO, CALA A BOCA!!!”" }); const out = el("div", { class: "small muted", style: { marginTop: "8px" } });
      tester.onkeydown = async (e) => { if (e.key !== "Enter") return; const r = await api("/api/affect/text", { body: { text: tester.value } }); out.replaceChildren(el("div", { class: "chips" }, el("span", { class: "chip accent" }, `${r.dominant || "neutro"} · valência ${r.valence} · ativação ${r.arousal}`), ...r.cues.map((c) => el("span", { class: "chip" }, c)))); };
      ctxCard.replaceChildren(el("h3", {}, "Como chega ao cérebro"), el("pre", { class: "prompt" }, data.context_block || "(sem estado notável: nada é adicionado ao prompt)"), el("div", { class: "sep" }), el("h4", {}, "Testar o léxico"), tester, out, el("div", { class: "row", style: { marginTop: "12px" } }, el("button", { class: "btn sm ghost", onclick: async () => { await api("/api/affect/reset", { method: "POST" }); S.affectHistory = []; data = await api("/api/affect"); render(); } }, "zerar estado")));
    };
    render();
    // ---- como o próprio robô se sente (por pessoa) + sentidos
    let emo = await api("/api/emotion");
    const moodCard = el("div", { class: "card" }); const relCard = el("div", { class: "card" }); const sensesCard = el("div", { class: "card" }); const evCard = el("div", { class: "card" });
    const renderEmo = () => {
      const mood = emo.mood || {};
      moodCard.replaceChildren(el("h3", {}, `Como o ${S.state.robot} está`), el("div", { class: "row between" }, el("div", { class: "stat" }, el("span", { class: "num", style: { fontSize: "26px" } }, mood.label || "—"), el("span", { class: "lbl" }, `valência ${Number(mood.valence || 0).toFixed(2)} · energia ${Number(mood.energy || 0).toFixed(2)}`)), moodMiniGauge({ confidence: (Number(mood.valence || 0) + 1) / 2 })),
        el("div", { class: "hint", style: { marginTop: "8px" } }, "O humor geral volta devagar para a linha de base do perfil (traços carinho e energia). As emoções fortes são por pessoa, abaixo."),
        el("details", { style: { marginTop: "10px" } }, el("summary", { class: "small muted", style: { cursor: "pointer" } }, "o que entra no prompt agora"), el("pre", { class: "prompt" }, emo.feelings_block || "—")),
        el("div", { class: "row", style: { marginTop: "10px" } }, el("button", { class: "btn sm ghost", onclick: async () => { confirmBox("Zerar as emoções do robô?", "Relações e eventos emocionais voltam ao início (o estilo aprendido também).", async () => { await api("/api/emotion/reset", { body: {} }); emo = await api("/api/emotion"); renderEmo(); }, "Zerar"); } }, "zerar tudo")));
      const rels = emo.relationships || [];
      relCard.replaceChildren(el("div", { class: "row between" }, el("h3", {}, "Com cada pessoa"), el("span", { class: "hint" }, "afeição e confiança são lentas; irritação e diversão passam em minutos")),
        rels.length ? el("div", { class: "grid cols-2", style: { gap: "10px" } }, ...rels.map((r) => el("div", { class: "item", style: { display: "block" } },
          el("div", { class: "row between" }, el("div", { class: "row" }, el("div", { class: "avatar", style: { width: "30px", height: "30px", fontSize: "12px" } }, initials(r.name)), el("b", {}, r.label)), el("div", { class: "row" }, r.annoyance >= 0.2 || r.hurt >= 0.2 ? el("button", { class: "btn sm ghost", title: "zerar irritação e mágoa", onclick: async () => { await api(`/api/emotion/people/${r.entity_id}/forgive`, { method: "POST" }); emo = await api("/api/emotion"); renderEmo(); toast("deixou pra lá", "ok"); } }, "deixar pra lá") : null)),
          el("div", { class: "small", style: { margin: "6px 0" } }, r.feeling),
          bars([["affection", r.affection], ["trust", r.trust], ["amusement", r.amusement], ["annoyance", r.annoyance], ["hurt", r.hurt]].map(([k, v]) => ({ label: REL_PT[k], value: Math.round(v * 100) })), { max: 100, fmt: (v) => `${v}%` }),
          el("div", { class: "meta", style: { marginTop: "8px" } }, el("span", { class: "tag" }, "estilo aprendido"), ...(r.style_words || []).map((w) => el("span", { class: "chip" }, w)), ...(r.style_notes || []).slice(-2).map((n) => el("span", { class: "chip accent" }, n))),
          el("div", { class: "meta" }, `${r.interactions} falas · ${r.praises} elogios · ${r.jokes} brincadeiras · ${r.insults} ofensas${r.imitation_count ? ` · ${r.imitation_count} imitações` : ""}`)))) : el("div", { class: "empty" }, "ainda sem convivência registrada — converse com o robô"));
      const sen = emo.senses || {}; const pic = sen.picture;
      sensesCard.replaceChildren(el("h3", {}, "Seus sentidos"), pic ? el("div", { class: "stack" }, el("div", { class: "small" }, pic.seen && pic.seen.length ? `vê: ${pic.seen.join(", ")}${pic.unknown_faces ? ` + ${pic.unknown_faces} desconhecido(s)` : ""}` : "vê: ninguém reconhecido"), el("div", { class: "small" }, `ouve: ${pic.heard || "—"}`), pic.mouth ? el("div", { class: "small" }, pic.mouth) : null,
        ...(pic.incongruences || []).map((i) => el("div", { class: "item" }, el("div", {}, el("div", { class: "row" }, el("span", { class: `sev ${i.kind === "imitacao" ? "atencao" : i.kind === "identidade_falsa" ? "urgente" : "info"}` }, { imitacao: "imitação", identidade_falsa: "identidade falsa", contradicao: "contradição" }[i.kind] || i.kind), el("span", { class: "score" }, `confiança ${Math.round(i.confidence * 100)}%`)), el("div", { class: "small", style: { marginTop: "4px" } }, i.text))))) : el("div", { class: "empty small" }, "nada fora do comum: o que ele vê e ouve bate"),
        sen.history && sen.history.length ? el("details", { style: { marginTop: "8px" } }, el("summary", { class: "small muted", style: { cursor: "pointer" } }, `histórico (${sen.history.length})`), el("div", { class: "list", style: { marginTop: "6px" } }, ...sen.history.slice().reverse().map((i) => el("div", { class: "item" }, el("div", { class: "small" }, `${fmtTime(new Date(i.ts * 1000).toISOString())} · ${i.kind}: ${i.text}`))))) : null,
        el("div", { class: "hint", style: { marginTop: "8px" } }, "Imitação = uma só pessoa conhecida na frente, boca se mexendo, mas a voz não é a dela. Identidade falsa = disse ser outra pessoa com o próprio rosto (e voz) na câmera."));
      const tester = el("input", { class: "input", placeholder: "teste: “Bip, você é burro” · “desculpa Bip” · “fala mais curto comigo”" }); const out = el("div", { class: "small muted", style: { marginTop: "8px" } });
      tester.onkeydown = async (e) => { if (e.key !== "Enter" || !tester.value.trim()) return; const r = await api("/api/emotion/appraise", { body: { text: tester.value } }); out.replaceChildren(el("div", { class: "chips" }, ...(r.events.length ? r.events.map((ev) => el("span", { class: "chip accent" }, `${EMO_KIND[ev.kind] || ev.kind}: ${ev.note}`)) : [el("span", { class: "chip" }, "nada que mexa com ele")])), el("div", { style: { marginTop: "6px" } }, r.feeling)); emo = await api("/api/emotion"); renderEmo(); tester.value = ""; };
      evCard.replaceChildren(el("h3", {}, "O que mexeu com ele"), (emo.events || []).length ? el("div", { class: "list" }, ...emo.events.slice(0, 12).map((ev) => el("div", { class: "item" }, el("div", {}, el("div", { class: "text small" }, el("b", {}, EMO_KIND[ev.kind] || ev.kind), ` — ${ev.note}`), el("div", { class: "meta" }, `${fmtDate(ev.ts)} ${fmtTime(ev.ts)}`, ev.entity_id ? el("span", { class: "chip" }, (emo.relationships.find((r) => r.entity_id === ev.entity_id) || {}).name || `#${ev.entity_id}`) : null, el("span", { class: "score" }, Object.entries(ev.deltas || {}).map(([k, v]) => fmtDelta(k, v)).join(" · "))))))) : el("div", { class: "empty small" }, "nenhum evento ainda"),
        el("div", { class: "sep" }), el("h4", {}, "Testar uma frase (como se o dono dissesse)"), tester, out);
    };
    renderEmo();
    root.replaceChildren(el("div", { class: "grid cols-3" }, el("div", { class: "stack span-2" }, big, el("div", { class: "grid cols-2" }, srcCard, prosCard), histCard), el("div", { class: "stack" }, map, ctxCard)),
      el("h2", { style: { fontSize: "18px", margin: "28px 0 12px" } }, `O que o ${S.state.robot} sente`),
      el("div", { class: "grid cols-3" }, el("div", { class: "stack span-2", style: { alignContent: "start" } }, relCard, evCard), el("div", { class: "stack", style: { alignContent: "start" } }, moodCard, sensesCard)));
    S.refreshers.add(debounce(async (kind) => { if (kind === "affect" || kind === "reply" || kind === "transcript") { data = await api("/api/affect"); render(); } if (kind === "emotion" || kind === "reply" || kind === "transcript" || kind === "speaker") { emo = await api("/api/emotion"); renderEmo(); } }, 250));
  }

  // ================================================================== AGENTE DE EDIÇÃO POR VOZ
  class VoiceAgent {
    constructor(focus, title) { this.focus = focus; this.title = title; this.mode = "idle"; this.pc = null; this.dc = null; this.stream = null; this.history = []; this.inDrawer = true; this.realtime = false; }
    async open() {
      const cfg = await api("/api/brain/edit-agent/config");
      this.realtime = cfg.realtime;
      this.orb = el("div", { class: "orb off" });
      this.status = el("div", { class: "muted small", style: { textAlign: "center" } }, "pronto");
      this.feed = el("div", { class: "feed", style: { minHeight: "160px" } });
      this.input = el("input", { class: "input", placeholder: "ou digite o ajuste…" });
      this.input.onkeydown = (e) => { if (e.key === "Enter" && this.input.value.trim()) { const t = this.input.value.trim(); this.input.value = ""; this.handleText(t); } };
      this.startBtn = el("button", { class: "btn primary", html: ICON.mic + (this.realtime ? " Conversar (Realtime)" : " Falar"), onclick: () => this.toggle() });
      const modeSel = el("select", { class: "input", style: { width: "auto" } }, el("option", { value: "realtime", selected: this.realtime, disabled: !this.realtime }, this.realtime ? "OpenAI Realtime (voz natural)" : "OpenAI Realtime (sem chave)"), el("option", { value: "browser", selected: !this.realtime }, "voz do navegador + cérebro local"));
      modeSel.onchange = () => { this.realtime = modeSel.value === "realtime"; this.startBtn.innerHTML = ICON.mic + (this.realtime ? " Conversar (Realtime)" : " Falar"); };
      const focusInfo = el("div", { class: "hint" }, this.describeFocus());
      drawer.open(this.title, [this.orb, this.status, focusInfo, this.feed, el("div", { class: "row" }, this.input, el("button", { class: "btn icon", html: ICON.send, onclick: () => { const t = this.input.value.trim(); if (t) { this.input.value = ""; this.handleText(t); } } }))],
        [this.startBtn, modeSel, el("span", { style: { flex: 1 } }), el("button", { class: "btn ghost", onclick: () => drawer.close() }, "Fechar")]);
      this.push("robot", this.focus.mode === "parental" ? "Diga a regra que você quer para as conversas com a criança. Ex.: “não fale de videogame depois das 21h”." : "O que você quer ajustar na memória? Ex.: “minha vó foi pra São Paulo”, “apaga esse fato”, “o Pedro tem 9 anos”.");
    }
    describeFocus() { const f = this.focus; const parts = []; if (f.query) parts.push(`busca “${f.query}”`); if (f.fact_ids && f.fact_ids.length) parts.push(`${f.fact_ids.length} fatos na tela`); if (f.story_ids && f.story_ids.length) parts.push(`${f.story_ids.length} histórias`); if (f.person_ids && f.person_ids.length) parts.push(`${f.person_ids.length} pessoa(s)`); return parts.length ? `O agente vê: ${parts.join(" · ")}.` : "O agente busca na memória o que você citar."; }
    push(role, text, extra = "") { const b = el("div", { class: `bubble ${role === "user" ? "user" : role === "tool" ? "tool" : "robot"}` }, role === "tool" ? text : [el("span", { class: "who" }, role === "user" ? "você" : "agente"), text]); this.feed.append(b); this.feed.scrollTop = this.feed.scrollHeight; if (role !== "tool") this.history.push({ role: role === "user" ? "user" : "assistant", content: text }); return b; }
    setMode(m, text) { this.mode = m; this.orb.className = `orb ${m === "idle" ? "off" : m}`; if (text) this.status.textContent = text; }
    async toggle() { if (this.pc || speech.rec || this.mode === "listening") { this.stop(); return; } if (this.realtime) await this.startRealtime(); else this.startBrowser(); }
    stop() { if (this.pc) { try { this.pc.close(); } catch {} this.pc = null; this.dc = null; } if (this.stream) { this.stream.getTracks().forEach((t) => t.stop()); this.stream = null; } speech.stop(); if (window.speechSynthesis) speechSynthesis.cancel(); this.setMode("idle", "parado"); this.startBtn.innerHTML = ICON.mic + (this.realtime ? " Conversar (Realtime)" : " Falar"); this.startBtn.classList.remove("recording"); }
    // ---- plano B: Web Speech API + cérebro local
    startBrowser() {
      this.setMode("listening", "ouvindo… fale o ajuste"); this.startBtn.classList.add("recording"); this.startBtn.innerHTML = ICON.stop + " Parar";
      let bubble = null;
      speech.listen((txt, isFinal) => { if (!bubble) bubble = this.push("user", txt); else bubble.lastChild.textContent = txt; if (isFinal) this.history[this.history.length - 1].content = txt; }, (finalText) => { this.startBtn.classList.remove("recording"); this.startBtn.innerHTML = ICON.mic + " Falar"; if (finalText && finalText.trim()) { if (bubble) bubble.remove(); this.history.pop(); this.handleText(finalText.trim()); } else this.setMode("idle", "não ouvi nada"); });
    }
    async handleText(text) {
      this.push("user", text); this.setMode("thinking", "pensando…");
      try {
        const r = await api("/api/brain/edit-agent/text", { body: { text, focus: this.focus, history: this.history.slice(-8) } });
        for (const res of r.results) this.push("tool", `🔧 ${res.name} → ${res.result.split("\n")[0]}`);
        this.push("robot", r.reply);
        this.setMode("speaking", r.source === "regras" ? "respondendo (interpretador local)" : "respondendo (Qwen local)");
        speech.say(r.reply, () => this.setMode("idle", "pronto"));
        if (r.changed) { toast("memória ajustada", "ok"); }
      } catch (e) { this.push("robot", `erro: ${e.message}`); this.setMode("idle", "erro"); }
    }
    // ---- OpenAI Realtime via WebRTC
    async startRealtime() {
      this.setMode("thinking", "abrindo sessão de voz…"); this.startBtn.innerHTML = ICON.stop + " Encerrar"; this.startBtn.classList.add("recording");
      try {
        const sess = await api("/api/brain/edit-agent/session", { body: { focus: this.focus } });
        const pc = new RTCPeerConnection(); this.pc = pc;
        const audioEl = $("#agent-audio"); pc.ontrack = (e) => { audioEl.srcObject = e.streams[0]; };
        this.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
        for (const t of this.stream.getTracks()) pc.addTrack(t, this.stream);
        const dc = pc.createDataChannel("oai-events"); this.dc = dc;
        dc.onmessage = (e) => this.onRealtimeEvent(JSON.parse(e.data));
        dc.onopen = () => { this.setMode("listening", "pode falar — o agente ouve e interrompe quando você fala"); };
        const offer = await pc.createOffer(); await pc.setLocalDescription(offer);
        const r = await fetch(sess.calls_url, { method: "POST", body: offer.sdp, headers: { Authorization: `Bearer ${sess.client_secret}`, "Content-Type": "application/sdp" } });
        if (!r.ok) throw new Error(`OpenAI recusou a chamada (${r.status}): ${(await r.text()).slice(0, 200)}`);
        await pc.setRemoteDescription({ type: "answer", sdp: await r.text() });
        pc.onconnectionstatechange = () => { if (["failed", "disconnected", "closed"].includes(pc.connectionState) && this.pc) { this.setMode("idle", `conexão ${pc.connectionState}`); } };
      } catch (e) { toast(e.message, "err"); this.push("robot", `Não consegui abrir a voz Realtime (${e.message}). Usando a voz do navegador.`); this.stop(); this.realtime = false; this.startBtn.innerHTML = ICON.mic + " Falar"; }
    }
    send(obj) { if (this.dc && this.dc.readyState === "open") this.dc.send(JSON.stringify(obj)); }
    async onRealtimeEvent(ev) {
      const t = ev.type;
      if (t === "input_audio_buffer.speech_started") { this.setMode("listening", "ouvindo…"); this._userBubble = null; }
      else if (t === "input_audio_buffer.speech_stopped") this.setMode("thinking", "processando…");
      else if (t === "conversation.item.input_audio_transcription.completed") { if (ev.transcript && ev.transcript.trim()) this.push("user", ev.transcript.trim()); }
      else if (t === "response.output_audio_transcript.delta") { if (!this._robotBubble) this._robotBubble = this.push("robot", ""); this._robotBubble.lastChild.textContent += ev.delta || ""; this.setMode("speaking", "falando"); }
      else if (t === "response.output_audio_transcript.done") { if (this._robotBubble) { this._robotBubble.lastChild.textContent = ev.transcript || this._robotBubble.lastChild.textContent; this.history[this.history.length - 1].content = ev.transcript || ""; } this._robotBubble = null; }
      else if (t === "response.done") { if (this.mode !== "listening") this.setMode("listening", "pode falar"); }
      else if (t === "response.function_call_arguments.done") {
        let args = {}; try { args = JSON.parse(ev.arguments || "{}"); } catch {}
        this.push("tool", `🔧 ${ev.name}(${JSON.stringify(args).slice(0, 80)})`);
        let out; try { out = await api("/api/brain/edit-agent/tool", { body: { name: ev.name, arguments: args } }); } catch (e) { out = { result: `erro: ${e.message}`, changed: false }; }
        this.push("tool", `→ ${String(out.result).split("\n")[0].slice(0, 160)}`);
        if (out.changed) toast("memória ajustada", "ok");
        this.send({ type: "conversation.item.create", item: { type: "function_call_output", call_id: ev.call_id, output: String(out.result) } });
        this.send({ type: "response.create" });
      } else if (t === "error") { const msg = (ev.error && ev.error.message) || "erro"; if (!/cancel/i.test(msg)) { toast(`realtime: ${msg}`, "err"); } }
    }
  }
  async function openAgent(focus, title) {
    if (S.agent) S.agent.stop();
    S.agent = new VoiceAgent(focus, title);
    try { await S.agent.open(); } catch (e) { toast(e.message, "err"); }
  }

  // ------------------------------------------------------------------ init
  (async () => {
    await refreshState();
    connectEvents();
    setInterval(refreshState, 5000);
    if (window.speechSynthesis) speechSynthesis.getVoices();
    await route();
  })();
})();
