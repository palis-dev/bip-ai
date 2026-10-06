/* Bip — motor de visualizações. Recebe uma especificação (só dados, vinda de brain/web/visuals.py) e desenha em tela cheia
   sobre o rosto do Bip: grafo vivo, números que contam, barras, rosca, radar, linha do tempo, cartões, tabela.
   Nada aqui executa HTML vindo de fora: tudo entra por textContent. */
(function () {
  "use strict";
  var NS = "http://www.w3.org/2000/svg";
  var REDUCED = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  var PAL = ["#ffb347", "#ff7a90", "#7dd3c0", "#8ab4ff", "#c79bff", "#ffd86b", "#9be28a", "#ff9f6b"];
  var GROUP = { dono: "#ffb347", crianca: "#7dd3c0", pessoa: "#8ab4ff", family: "#ff7a90", friend: "#c79bff", other: "#8ab4ff" };

  function el(tag, cls, text, parent) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null && text !== "") n.textContent = String(text);
    if (parent) parent.appendChild(n);
    return n;
  }
  function sv(tag, attrs, parent) {
    var n = document.createElementNS(NS, tag);
    for (var k in attrs) n.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(n);
    return n;
  }
  function num(x, d) { x = Number(x); return isFinite(x) ? x : (d || 0); }
  function fmt(v) { return typeof v === "number" ? (Math.abs(v) >= 1000 ? v.toLocaleString("pt-BR") : String(Math.round(v * 10) / 10)) : String(v); }
  function colorAt(i) { return PAL[i % PAL.length]; }

  // ------------------------------------------------------------------ números que contam
  function countUp(node, to, suffix) {
    if (typeof to !== "number" || REDUCED) { node.textContent = fmt(to) + (suffix || ""); return; }
    var t0 = performance.now(), dur = 900, from = 0;
    (function tick(t) {
      var p = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - p, 3);
      node.textContent = fmt(from + (to - from) * e) + (suffix || "");
      if (p < 1) requestAnimationFrame(tick);
    })(t0);
  }

  // ------------------------------------------------------------------ blocos
  var B = {};

  B.kpis = function (b, host, accent) {
    var g = el("div", "bv-kpis", null, host);
    (b.items || []).forEach(function (it, i) {
      var c = el("div", "bv-kpi", null, g);
      c.style.setProperty("--c", colorAt(i));
      c.style.animationDelay = (i * 60) + "ms";
      var v = el("div", "bv-kpi-v", null, c);
      countUp(v, it.value, it.suffix);
      el("div", "bv-kpi-l", it.label, c);
    });
  };

  B.bars = function (b, host) {
    var items = (b.items || []).slice(0, 14);
    var max = num(b.max) || Math.max.apply(null, items.map(function (i) { return Math.abs(num(i.value)); }).concat([1]));
    var w = el("div", "bv-bars", null, host);
    items.forEach(function (it, i) {
      var row = el("div", "bv-bar", null, w);
      el("span", "bv-bar-l", it.label, row);
      var tr = el("div", "bv-bar-t", null, row), fill = el("i", null, null, tr);
      fill.style.background = "linear-gradient(90deg," + colorAt(i) + "," + colorAt(i + 1) + ")";
      fill.style.transitionDelay = (i * 45) + "ms";
      requestAnimationFrame(function () { requestAnimationFrame(function () { fill.style.width = Math.max(2, Math.abs(num(it.value)) / max * 100) + "%"; }); });
      el("span", "bv-bar-v", fmt(it.value), row);
    });
  };

  B.donut = function (b, host) {
    var items = (b.items || []).filter(function (i) { return num(i.value) > 0; });
    var total = items.reduce(function (s, i) { return s + num(i.value); }, 0) || 1;
    var wrap = el("div", "bv-donut", null, host);
    var s = sv("svg", { viewBox: "-60 -60 120 120", "class": "bv-donut-svg" }, wrap), R = 44, C = 2 * Math.PI * R, off = 0;
    sv("circle", { r: R, fill: "none", stroke: "rgba(255,238,214,.07)", "stroke-width": 13 }, s);
    items.forEach(function (it, i) {
      var len = num(it.value) / total * C;
      var c = sv("circle", { r: R, fill: "none", stroke: colorAt(i), "stroke-width": 13, "stroke-linecap": "butt", transform: "rotate(-90)",
        "stroke-dasharray": "0 " + C, "stroke-dashoffset": -off }, s);
      c.style.transition = "stroke-dasharray 1s cubic-bezier(.2,.8,.2,1) " + (i * 120) + "ms";
      requestAnimationFrame(function () { requestAnimationFrame(function () { c.setAttribute("stroke-dasharray", Math.max(0, len - 1.5) + " " + C); }); });
      off += len;
    });
    var mid = sv("text", { "text-anchor": "middle", y: 6, "class": "bv-donut-n" }, s); mid.textContent = fmt(total);
    var lg = el("div", "bv-legend", null, wrap);
    items.forEach(function (it, i) {
      var r = el("div", "bv-leg", null, lg);
      el("i", null, null, r).style.background = colorAt(i);
      el("span", null, it.label, r);
      el("b", null, fmt(it.value), r);
    });
  };

  B.radar = function (b, host) {
    var ax = (b.axes || []).slice(0, 12), n = ax.length;
    if (n < 3) return B.bars({ items: ax }, host);
    var s = sv("svg", { viewBox: "-130 -122 260 244", "class": "bv-radar" }, host), R = 88;
    function pt(i, r) { var a = -Math.PI / 2 + i * 2 * Math.PI / n; return [Math.cos(a) * r, Math.sin(a) * r]; }
    [0.25, 0.5, 0.75, 1].forEach(function (f) {
      sv("polygon", { points: ax.map(function (_, i) { return pt(i, R * f).join(","); }).join(" "), fill: "none", stroke: "rgba(255,238,214,.10)" }, s);
    });
    ax.forEach(function (a, i) {
      var p = pt(i, R); sv("line", { x1: 0, y1: 0, x2: p[0], y2: p[1], stroke: "rgba(255,238,214,.08)" }, s);
      var q = pt(i, R + 17), t = sv("text", { x: q[0], y: q[1] + 3, "text-anchor": Math.abs(q[0]) < 8 ? "middle" : q[0] > 0 ? "start" : "end", "class": "bv-radar-l" }, s);
      t.textContent = a.label;
    });
    var max = num(b.max) || (ax.some(function (a) { return num(a.value) > 100; }) ? Math.max.apply(null, ax.map(function (a) { return num(a.value); })) : 100);
    var poly = sv("polygon", { fill: "rgba(255,179,71,.22)", stroke: "#ffb347", "stroke-width": 2, "stroke-linejoin": "round", "class": "bv-radar-p" }, s);
    function shape(k) { return ax.map(function (a, i) { return pt(i, R * Math.min(1, num(a.value) / max) * k).join(","); }).join(" "); }
    poly.setAttribute("points", shape(0.02));
    var dots = ax.map(function (a, i) { var p = pt(i, 0); return sv("circle", { cx: p[0], cy: p[1], r: 3.2, fill: "#ffd86b" }, s); });
    var t0 = performance.now();
    (function tick(t) {
      var p = REDUCED ? 1 : Math.min(1, (t - t0) / 900), e = 1 - Math.pow(1 - p, 3);
      poly.setAttribute("points", shape(Math.max(0.02, e)));
      ax.forEach(function (a, i) { var q = pt(i, R * Math.min(1, num(a.value) / max) * e); dots[i].setAttribute("cx", q[0]); dots[i].setAttribute("cy", q[1]); });
      if (p < 1) requestAnimationFrame(tick);
    })(t0);
  };

  B.line = function (b, host) {
    var series = (b.series || []).slice(0, 5), W = 320, H = 130, P = 8;
    var all = [].concat.apply([], series.map(function (s) { return (s.points || []).map(num); }));
    if (!all.length) return;
    var lo = Math.min.apply(null, all), hi = Math.max.apply(null, all); if (hi === lo) hi = lo + 1;
    var s = sv("svg", { viewBox: "0 0 " + W + " " + H, "class": "bv-line" }, host);
    series.forEach(function (se, k) {
      var pts = (se.points || []).map(num), n = pts.length; if (n < 2) return;
      var xy = pts.map(function (v, i) { return [P + i * (W - 2 * P) / (n - 1), H - P - (v - lo) / (hi - lo) * (H - 2 * P)]; });
      var d = xy.map(function (p, i) { return (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1); }).join(" ");
      sv("path", { d: d + " L" + xy[n - 1][0] + " " + H + " L" + xy[0][0] + " " + H + " Z", fill: colorAt(k), opacity: 0.12 }, s);
      var path = sv("path", { d: d, fill: "none", stroke: colorAt(k), "stroke-width": 2.2, "stroke-linecap": "round", "stroke-linejoin": "round" }, s);
      if (!REDUCED && path.getTotalLength) { var L = path.getTotalLength(); path.style.strokeDasharray = L; path.style.strokeDashoffset = L; path.getBoundingClientRect(); path.style.transition = "stroke-dashoffset 1.1s cubic-bezier(.2,.8,.2,1)"; path.style.strokeDashoffset = 0; }
    });
  };

  B.timeline = function (b, host) {
    var t = el("div", "bv-timeline", null, host);
    (b.items || []).slice(0, 60).forEach(function (it, i) {
      var r = el("div", "bv-tl" + (it.side ? " " + String(it.side).replace(/[^a-z]/g, "") : ""), null, t);
      r.style.animationDelay = Math.min(i, 14) * 50 + "ms";
      el("i", "bv-tl-dot", null, r).style.background = colorAt(i);
      var c = el("div", "bv-tl-c", null, r);
      var h = el("div", "bv-tl-h", null, c);
      el("b", null, it.title, h);
      if (it.when) el("span", null, it.when, h);
      if (it.text) el("p", null, it.text, c);
    });
  };

  B.cards = function (b, host) {
    var g = el("div", "bv-cards", null, host);
    (b.items || []).slice(0, 60).forEach(function (it, i) {
      var c = el("div", "bv-card", null, g);
      c.style.animationDelay = Math.min(i, 16) * 40 + "ms";
      c.style.setProperty("--c", colorAt(i));
      if (it.tag) el("em", null, it.tag, c);
      el("b", null, it.title, c);
      if (it.text) el("p", null, it.text, c);
    });
  };

  B.table = function (b, host) {
    var w = el("div", "bv-table-w", null, host), t = el("table", "bv-table", null, w), th = el("tr", null, null, el("thead", null, null, t));
    (b.columns || []).forEach(function (c) { el("th", null, c, th); });
    var tb = el("tbody", null, null, t);
    (b.rows || []).slice(0, 80).forEach(function (r) { var tr = el("tr", null, null, tb); (r || []).forEach(function (c) { el("td", null, c, tr); }); });
  };

  B.tags = function (b, host) {
    var g = el("div", "bv-tags", null, host);
    (b.items || []).slice(0, 60).forEach(function (t, i) { var n = el("span", null, t, g); n.style.setProperty("--c", colorAt(i)); n.style.animationDelay = i * 30 + "ms"; });
  };

  B.text = function (b, host) { el("pre", "bv-text", b.text, host); };

  B.person = function (b, host) {
    var c = el("div", "bv-person", null, host);
    var av = el("div", "bv-avatar", (b.name || "?").trim().charAt(0).toUpperCase(), c);
    if (b.is_owner) av.classList.add("owner");
    var m = el("div", "bv-person-m", null, c);
    el("h3", null, b.name, m);
    el("div", "bv-person-s", [b.relation, b.gender].filter(Boolean).join(" · "), m);
    if (b.notes) el("p", null, b.notes, m);
    var at = b.attributes || {}, ks = Object.keys(at);
    if (ks.length) { var tg = el("div", "bv-tags", null, m); ks.slice(0, 12).forEach(function (k, i) { var n = el("span", null, k + ": " + at[k], tg); n.style.setProperty("--c", colorAt(i)); }); }
    if ((b.stats || []).length) B.kpis({ items: b.stats }, c);
  };

  // ------------------------------------------------------------------ grafo vivo
  B.graph = function (b, host) {
    var wrap = el("div", "bv-graph", null, host);
    var cv = el("canvas", null, null, wrap), ctx = cv.getContext("2d");
    var info = el("div", "bv-ginfo", null, wrap);
    var hint = el("div", "bv-ghint", "arraste · aproxime com dois dedos · toque numa pessoa", wrap);
    var legend = b.legend || {}, lg = el("div", "bv-glegend", null, wrap);
    Object.keys(legend).forEach(function (k) { var r = el("span", null, k === "crianca" ? "criança" : k, lg); el("i", null, null, r).style.background = legend[k]; });

    var nodes = (b.nodes || []).slice(0, 250).map(function (n, i) {
      var a = i * 2.399963;
      return { id: n.id, label: String(n.label || "?"), sub: n.sub || "", group: n.group || "pessoa", size: num(n.size, 1) || 1, ghost: !!n.ghost, info: n.info || {},
        x: Math.cos(a) * (40 + i * 9), y: Math.sin(a) * (40 + i * 9), vx: 0, vy: 0, deg: 0, pulse: Math.random() * 6 };
    });
    var byId = {}; nodes.forEach(function (n) { byId[n.id] = n; });
    var seen = {}, edges = [];
    (b.edges || []).forEach(function (e) {
      var s = byId[e.from], t = byId[e.to]; if (!s || !t || s === t) return;
      var key = s.id < t.id ? s.id + "-" + t.id : t.id + "-" + s.id; seen[key] = (seen[key] || 0) + 1;
      edges.push({ s: s, t: t, label: e.label || "", k: seen[key] - 1 }); s.deg++; t.deg++;
    });
    nodes.forEach(function (n) { n.r = (13 + Math.min(n.deg, 6) * 1.6) * n.size; n.color = legend[n.group] || GROUP[n.group] || "#8ab4ff"; });
    if (!nodes.length) { el("div", "bv-empty", "Ainda não há ninguém no grafo.", wrap); return; }

    var W = 0, H = 0, dpr = Math.min(2, window.devicePixelRatio || 1), view = { x: 0, y: 0, k: 1 }, alpha = 1, sel = null, drag = null, ptrs = {}, pinch = null, fitted = false, raf = 0, dead = false, t0 = performance.now();
    function resize() {
      var r = wrap.getBoundingClientRect(); W = Math.max(200, r.width); H = Math.max(240, r.height);
      cv.width = W * dpr; cv.height = H * dpr; cv.style.width = W + "px"; cv.style.height = H + "px"; wake();
    }
    function toWorld(px, py) { return [(px - W / 2 - view.x) / view.k, (py - H / 2 - view.y) / view.k]; }
    function step() {
      var i, j, a, c, dx, dy, d2, d, f, n = nodes.length;
      for (i = 0; i < n; i++) for (j = i + 1; j < n; j++) {
        a = nodes[i]; c = nodes[j]; dx = c.x - a.x; dy = c.y - a.y; d2 = dx * dx + dy * dy + 0.01; d = Math.sqrt(d2);
        f = (4200 * (a.size + c.size) / 2) / d2 * alpha; dx = dx / d * f; dy = dy / d * f; a.vx -= dx; a.vy -= dy; c.vx += dx; c.vy += dy;
      }
      edges.forEach(function (e) {
        var dx = e.t.x - e.s.x, dy = e.t.y - e.s.y, d = Math.sqrt(dx * dx + dy * dy) || 1, want = 125 + (e.s.r + e.t.r), f = (d - want) * 0.045 * alpha;
        dx = dx / d * f; dy = dy / d * f; e.s.vx += dx; e.s.vy += dy; e.t.vx -= dx; e.t.vy -= dy;
      });
      nodes.forEach(function (n) {
        n.vx -= n.x * 0.012 * alpha; n.vy -= n.y * 0.012 * alpha;
        if (n !== (drag && drag.node)) { n.x += n.vx; n.y += n.vy; }
        n.vx *= 0.82; n.vy *= 0.82;
      });
      alpha = Math.max(0, alpha - 0.0035);
    }
    function fit(snap) {
      var x0 = 1e9, x1 = -1e9, y0 = 1e9, y1 = -1e9;
      nodes.forEach(function (n) { x0 = Math.min(x0, n.x - n.r - 30); x1 = Math.max(x1, n.x + n.r + 30); y0 = Math.min(y0, n.y - n.r - 18); y1 = Math.max(y1, n.y + n.r + 36); });
      var k = Math.min(2.2, Math.min(W / Math.max(120, x1 - x0), H / Math.max(120, y1 - y0))), tx = -(x0 + x1) / 2 * k, ty = -(y0 + y1) / 2 * k;
      if (snap) { view.k = k; view.x = tx; view.y = ty; } else { view.k += (k - view.k) * 0.08; view.x += (tx - view.x) * 0.08; view.y += (ty - view.y) * 0.08; }
    }
    function hex(c, a) { var n = parseInt(c.slice(1), 16); return "rgba(" + (n >> 16) + "," + ((n >> 8) & 255) + "," + (n & 255) + "," + a + ")"; }
    function neighbors(n) { var s = {}; s[n.id] = 1; edges.forEach(function (e) { if (e.s === n) s[e.t.id] = 1; if (e.t === n) s[e.s.id] = 1; }); return s; }
    function draw(now) {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, H);
      ctx.translate(W / 2 + view.x, H / 2 + view.y); ctx.scale(view.k, view.k);
      var nb = sel ? neighbors(sel) : null, tt = (now - t0) / 1000;
      edges.forEach(function (e) {
        var on = !nb || (nb[e.s.id] && nb[e.t.id] && (e.s === sel || e.t === sel));
        var mx = (e.s.x + e.t.x) / 2, my = (e.s.y + e.t.y) / 2, dx = e.t.x - e.s.x, dy = e.t.y - e.s.y, d = Math.sqrt(dx * dx + dy * dy) || 1, bend = e.k * 26 + 0;
        var cx = mx - dy / d * bend, cy = my + dx / d * bend;
        var g = ctx.createLinearGradient(e.s.x, e.s.y, e.t.x, e.t.y); g.addColorStop(0, hex(e.s.color, on ? 0.75 : 0.12)); g.addColorStop(1, hex(e.t.color, on ? 0.75 : 0.12));
        ctx.strokeStyle = g; ctx.lineWidth = on && nb ? 2.4 : 1.6; ctx.beginPath(); ctx.moveTo(e.s.x, e.s.y); ctx.quadraticCurveTo(cx, cy, e.t.x, e.t.y); ctx.stroke();
        if (!REDUCED && on) { var p = ((tt * 0.35 + e.s.pulse) % 1), qx = (1 - p) * (1 - p) * e.s.x + 2 * (1 - p) * p * cx + p * p * e.t.x, qy = (1 - p) * (1 - p) * e.s.y + 2 * (1 - p) * p * cy + p * p * e.t.y; ctx.fillStyle = "rgba(255,240,210,.85)"; ctx.beginPath(); ctx.arc(qx, qy, 1.8, 0, 6.3); ctx.fill(); }
        if (e.label && on && (view.k > 0.55 || nb)) {
          ctx.font = "600 10.5px ui-rounded,system-ui,sans-serif"; var tw = ctx.measureText(e.label).width + 12, lx = (e.s.x + 2 * cx + e.t.x) / 4, ly = (e.s.y + 2 * cy + e.t.y) / 4;
          ctx.fillStyle = "rgba(20,16,12,.82)"; ctx.beginPath(); ctx.roundRect ? ctx.roundRect(lx - tw / 2, ly - 9, tw, 18, 9) : ctx.rect(lx - tw / 2, ly - 9, tw, 18); ctx.fill();
          ctx.fillStyle = "#e9dcc6"; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(e.label, lx, ly + 0.5);
        }
      });
      nodes.forEach(function (n) {
        var on = !nb || nb[n.id], pr = n.r * (n === sel ? 1.18 : 1) * (REDUCED ? 1 : 1 + Math.sin(tt * 1.6 + n.pulse) * 0.03);
        ctx.globalAlpha = on ? 1 : 0.25;
        var gl = ctx.createRadialGradient(n.x, n.y, pr * 0.4, n.x, n.y, pr * 2.6); gl.addColorStop(0, hex(n.color, n === sel || n.group === "dono" ? 0.5 : 0.28)); gl.addColorStop(1, hex(n.color, 0));
        ctx.fillStyle = gl; ctx.beginPath(); ctx.arc(n.x, n.y, pr * 2.6, 0, 6.3); ctx.fill();
        var fg = ctx.createRadialGradient(n.x - pr * 0.35, n.y - pr * 0.4, pr * 0.1, n.x, n.y, pr); fg.addColorStop(0, "#fff6e0"); fg.addColorStop(0.25, n.color); fg.addColorStop(1, hex(n.color, 0.7));
        ctx.fillStyle = n.ghost ? "rgba(20,16,12,.8)" : fg; ctx.beginPath(); ctx.arc(n.x, n.y, pr, 0, 6.3); ctx.fill();
        ctx.lineWidth = n === sel ? 3 : 1.5; ctx.strokeStyle = n.ghost ? n.color : "rgba(255,248,230,.55)"; if (n.ghost) ctx.setLineDash([4, 3]); ctx.stroke(); ctx.setLineDash([]);
        ctx.fillStyle = "rgba(30,20,6,.85)"; ctx.font = "800 " + Math.round(pr * 0.95) + "px ui-rounded,system-ui,sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
        if (!n.ghost) ctx.fillText(n.label.charAt(0).toUpperCase(), n.x, n.y + 1);
        ctx.font = "700 12.5px ui-rounded,system-ui,sans-serif"; ctx.fillStyle = "#f7efe2"; ctx.textBaseline = "top"; ctx.fillText(n.label, n.x, n.y + pr + 6);
        if (n.sub) { ctx.font = "500 10.5px ui-rounded,system-ui,sans-serif"; ctx.fillStyle = "#a99c88"; ctx.fillText(n.sub, n.x, n.y + pr + 21); }
        ctx.globalAlpha = 1;
      });
    }
    function frame(now) {
      raf = 0; if (dead || !wrap.isConnected) return;
      for (var s = 0; s < 2 && alpha > 0.002; s++) step();
      if (!fitted) { fit(false); if (alpha < 0.35) fitted = true; }
      draw(now);
      if (alpha > 0.002 || !REDUCED || drag) raf = requestAnimationFrame(frame);
    }
    function wake(a) { if (a != null) alpha = Math.max(alpha, a); if (!raf && !dead) raf = requestAnimationFrame(frame); }
    function pick(px, py) {
      var w = toWorld(px, py), best = null, bd = 1e9;
      nodes.forEach(function (n) { var d = Math.hypot(n.x - w[0], n.y - w[1]); if (d < Math.max(n.r + 10, 22 / view.k) && d < bd) { best = n; bd = d; } });
      return best;
    }
    function showInfo(n) {
      info.textContent = ""; info.classList.toggle("on", !!n); if (!n) return;
      var h = el("div", "bv-ginfo-h", null, info); el("b", null, n.label, h); if (n.sub) el("span", null, n.sub, h);
      var x = el("button", "bv-ginfo-x", "×", h); x.setAttribute("aria-label", "fechar"); x.onclick = function () { sel = null; showInfo(null); wake(); };
      Object.keys(n.info).forEach(function (k) { var r = el("div", "bv-ginfo-r", null, info); el("em", null, k, r); el("span", null, n.info[k], r); });
      var rel = edges.filter(function (e) { return e.s === n || e.t === n; }).map(function (e) { var o = e.s === n ? e.t : e.s; return (e.label ? e.label + " → " : "") + o.label; });
      if (rel.length) { var tg = el("div", "bv-tags", null, info); rel.slice(0, 14).forEach(function (t, i) { var s = el("span", null, t, tg); s.style.setProperty("--c", colorAt(i)); }); }
    }
    function pos(e) { var r = cv.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; }
    cv.addEventListener("pointerdown", function (e) {
      cv.setPointerCapture(e.pointerId); var p = pos(e); ptrs[e.pointerId] = { x: p[0], y: p[1] }; hint.classList.add("off"); fitted = true;
      var ids = Object.keys(ptrs);
      if (ids.length === 2) { var a = ptrs[ids[0]], c = ptrs[ids[1]]; pinch = { d: Math.hypot(a.x - c.x, a.y - c.y), k: view.k }; drag = null; return; }
      var n = pick(p[0], p[1]); drag = { node: n, sx: p[0], sy: p[1], vx: view.x, vy: view.y, moved: false };
      if (n) wake(0.25);
    });
    cv.addEventListener("pointermove", function (e) {
      if (!ptrs[e.pointerId]) return; var p = pos(e); ptrs[e.pointerId] = { x: p[0], y: p[1] };
      if (pinch) { var ids = Object.keys(ptrs); if (ids.length >= 2) { var a = ptrs[ids[0]], c = ptrs[ids[1]]; view.k = Math.max(0.25, Math.min(3.5, pinch.k * Math.hypot(a.x - c.x, a.y - c.y) / pinch.d)); wake(); } return; }
      if (!drag) return; if (Math.hypot(p[0] - drag.sx, p[1] - drag.sy) > 5) drag.moved = true;
      if (drag.node) { var w = toWorld(p[0], p[1]); drag.node.x = w[0]; drag.node.y = w[1]; drag.node.vx = drag.node.vy = 0; wake(0.3); }
      else { view.x = drag.vx + p[0] - drag.sx; view.y = drag.vy + p[1] - drag.sy; wake(); }
    });
    function up(e) {
      delete ptrs[e.pointerId]; if (pinch) { if (Object.keys(ptrs).length < 2) pinch = null; return; }
      if (drag && !drag.moved) { sel = drag.node || null; showInfo(sel); wake(); }
      drag = null; wake();
    }
    cv.addEventListener("pointerup", up); cv.addEventListener("pointercancel", up);
    cv.addEventListener("wheel", function (e) { e.preventDefault(); var k0 = view.k; view.k = Math.max(0.25, Math.min(3.5, view.k * Math.exp(-e.deltaY * 0.0015))); var p = pos(e), f = view.k / k0; view.x = (p[0] - W / 2) - ((p[0] - W / 2) - view.x) * f; view.y = (p[1] - H / 2) - ((p[1] - H / 2) - view.y) * f; fitted = true; wake(); }, { passive: false });
    if (window.ResizeObserver) new ResizeObserver(resize).observe(wrap); else window.addEventListener("resize", resize);
    resize();
    if (REDUCED) { for (var i = 0; i < 400; i++) step(); alpha = 0; fit(true); fitted = true; }
    wake(1);
    wrap._dispose = function () { dead = true; cancelAnimationFrame(raf); };
  };

  // ------------------------------------------------------------------ overlay
  var root = null, open = false;
  function ensure() {
    if (root) return root;
    root = el("div", "bv-root"); root.id = "bip-visual"; root.setAttribute("role", "dialog"); root.setAttribute("aria-modal", "true"); root.hidden = true;
    document.body.appendChild(root);
    document.addEventListener("keydown", function (e) { if (open && e.key === "Escape") close(); });
    return root;
  }
  function show(spec) {
    if (!spec || !spec.blocks) return false;
    var r = ensure(); dispose(); r.textContent = "";
    r.style.setProperty("--accent", spec.accent || "#ffb347");
    el("div", "bv-aurora", null, r);
    var head = el("header", "bv-head", null, r), tt = el("div", "bv-titles", null, head);
    el("h2", null, spec.title || "Bip", tt); if (spec.subtitle) el("p", null, spec.subtitle, tt);
    var x = el("button", "bv-close", "×", head); x.setAttribute("aria-label", "fechar"); x.onclick = close;
    var body = el("main", "bv-body", null, r), cur = null;
    spec.blocks.forEach(function (b, i) {
      var fn = B[b.type]; if (!fn) return;
      var wide = b.type === "graph" || b.type === "timeline" || b.type === "table" || b.type === "kpis" || b.type === "text" || b.type === "person" || b.type === "cards" || b.type === "tags";
      var sec = el("section", "bv-sec" + (wide ? " wide" : "") + (b.type === "graph" ? " graph" : ""), null, body);
      sec.style.animationDelay = Math.min(i, 8) * 90 + "ms";
      if (b.title) el("h4", null, b.title, sec);
      try { fn(b, sec, spec.accent); } catch (err) { console.warn("visual:", b.type, err); sec.remove(); }
      cur = sec;
    });
    r.hidden = false; open = true; document.body.classList.add("bv-open");
    requestAnimationFrame(function () { r.classList.add("on"); });
    return true;
  }
  function dispose() { if (!root) return; root.querySelectorAll(".bv-graph").forEach(function (g) { if (g._dispose) g._dispose(); }); }
  function close() {
    if (!root || !open) return; open = false; dispose(); root.classList.remove("on"); document.body.classList.remove("bv-open");
    setTimeout(function () { if (!open) { root.hidden = true; root.textContent = ""; } }, 320);
  }
  window.BipVisuals = { show: show, close: close, isOpen: function () { return open; } };
})();
