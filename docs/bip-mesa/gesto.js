// Do traço ao gesto, como a placa faz (firmware/bip_mesa/src/gesto_modelo.h), em JavaScript.
// Usa os pesos de rede.js (window.REDE). Pontos em milímetros, origem no canto de baixo à esquerda da área.
(function (raiz) {
  const R = raiz.REDE;
  const N_PTS = 16;

  // As 33 entradas da rede: 16 pontos igualmente espaçados ao longo do traço, centrados e divididos pelo
  // tamanho, mais o tamanho. Devolve null se o traço é curto ou pequeno demais para ser um gesto.
  function caracteristicas(pontos) {
    if (pontos.length < R.minPts) return null;
    const acum = [0];
    for (let i = 1; i < pontos.length; i++) {
      acum.push(acum[i - 1] + Math.hypot(pontos[i][0] - pontos[i - 1][0], pontos[i][1] - pontos[i - 1][1]));
    }
    const total = acum[acum.length - 1];
    if (total < R.minCaminho) return null;
    const r = [];
    let j = 0;
    for (let k = 0; k < N_PTS; k++) {
      const alvo = (total * k) / (N_PTS - 1);
      while (j < acum.length - 2 && acum[j + 1] < alvo) j++;
      const trecho = acum[j + 1] - acum[j];
      const t = trecho > 0 ? Math.min(1, Math.max(0, (alvo - acum[j]) / trecho)) : 0;
      r.push([pontos[j][0] + t * (pontos[j + 1][0] - pontos[j][0]), pontos[j][1] + t * (pontos[j + 1][1] - pontos[j][1])]);
    }
    const xs = r.map((p) => p[0]), ys = r.map((p) => p[1]);
    const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
    const lado = Math.max(x1 - x0, y1 - y0);
    if (lado < R.minLado) return null;
    const f = [];
    for (const [x, y] of r) f.push((x - (x0 + x1) / 2) / lado, (y - (y0 + y1) / 2) / lado);
    f.push(lado / R.area);
    return f;
  }

  // A rede: duas camadas tanh e softmax. Devolve as 10 probabilidades (nove gestos e "nada").
  function probabilidades(f) {
    let h = f;
    for (let k = 0; k < 3; k++) {
      const w = R.w[k], b = R.b[k];
      const saida = b.slice();
      for (let i = 0; i < h.length; i++) {
        const hi = h[i], linha = w[i];
        for (let o = 0; o < saida.length; o++) saida[o] += hi * linha[o];
      }
      h = k < 2 ? saida.map(Math.tanh) : saida;
    }
    const maior = Math.max(...h);
    const e = h.map((v) => Math.exp(v - maior));
    const soma = e.reduce((a, v) => a + v, 0);
    return e.map((v) => v / soma);
  }

  // Para um traço: { i (o gesto decidido, ou o índice de "nada"), p (certeza), palpite, prob, f }.
  function classifica(pontos) {
    const nada = R.nomes.length - 1;
    const f = caracteristicas(pontos);
    if (!f) return { i: nada, p: 1, palpite: nada, prob: null, f: null };
    const prob = probabilidades(f);
    let palpite = 0;
    for (let k = 1; k < prob.length; k++) if (prob[k] > prob[palpite]) palpite = k;
    return { i: prob[palpite] >= R.limiar ? palpite : nada, p: prob[palpite], palpite, prob, f };
  }

  raiz.Gesto = { caracteristicas, probabilidades, classifica };
})(typeof window !== "undefined" ? window : globalThis);
