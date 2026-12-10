// Reconhece os gestos desenhados na mesa. Sem nada de Arduino: o mesmo arquivo compila no computador, e é assim
// que tools/gestos.py confere que a placa recorta e classifica igual ao Python.
//
//   amostras -> GestoSegmentador (um gesto é o trecho em movimento entre duas paradas, ou até o dedo sair)
//            -> gesto_classifica (16 pontos igualmente espaçados, centrados e divididos pelo tamanho, mais o
//               tamanho; rede com duas camadas tanh e softmax) -> índice em GESTO_NOMES, ou GESTO_NADA
//
// Os pesos e as constantes vêm de gesto_pesos.h, gerado por `mesa.py gestos`.
#pragma once
#include <math.h>

#include "gesto_pesos.h"

static inline bool gesto_no_portao(float x, float y) {
  return x >= -GESTO_PORTAO && x <= GESTO_AREA + GESTO_PORTAO && y >= -GESTO_PORTAO && y <= GESTO_AREA + GESTO_PORTAO;
}

// Peso da entrada i para a saída j em w[i * n_out + j].
static inline void gesto_camada(const float* w, const float* b, const float* in, int n_in, float* out, int n_out,
                                bool com_tanh) {
  for (int j = 0; j < n_out; j++) {
    float soma = b[j];
    for (int i = 0; i < n_in; i++) soma += in[i] * w[i * n_out + j];
    out[j] = com_tanh ? tanhf(soma) : soma;
  }
}

// As entradas da rede (GESTO_N_IN valores) para um gesto de n pontos. Falso se ele é curto ou pequeno demais.
static inline bool gesto_caracteristicas(const float* xs, const float* ys, int n, float* f) {
  static float acum[GESTO_MAX_PTS + 1];
  if (n < GESTO_MIN_PTS || n > GESTO_MAX_PTS + 1) return false;
  acum[0] = 0;
  for (int i = 1; i < n; i++) acum[i] = acum[i - 1] + hypotf(xs[i] - xs[i - 1], ys[i] - ys[i - 1]);
  const float total = acum[n - 1];
  if (total < GESTO_MIN_CAMINHO) return false;
  float min_x = 1e9f, max_x = -1e9f, min_y = 1e9f, max_y = -1e9f;
  int j = 1;
  for (int k = 0; k < GESTO_N_PTS; k++) {
    const float alvo = total * k / (GESTO_N_PTS - 1);
    while (j < n - 1 && acum[j] < alvo) j++;
    const float trecho = acum[j] - acum[j - 1];
    const float u = trecho > 0 ? (alvo - acum[j - 1]) / trecho : 0;
    const float x = xs[j - 1] + u * (xs[j] - xs[j - 1]);
    const float y = ys[j - 1] + u * (ys[j] - ys[j - 1]);
    f[2 * k] = x;
    f[2 * k + 1] = y;
    min_x = fminf(min_x, x);
    max_x = fmaxf(max_x, x);
    min_y = fminf(min_y, y);
    max_y = fmaxf(max_y, y);
  }
  const float lado = fmaxf(max_x - min_x, max_y - min_y);
  if (lado < GESTO_MIN_LADO) return false;
  for (int k = 0; k < GESTO_N_PTS; k++) {
    f[2 * k] = (f[2 * k] - (min_x + max_x) / 2) / lado;
    f[2 * k + 1] = (f[2 * k + 1] - (min_y + max_y) / 2) / lado;
  }
  f[2 * GESTO_N_PTS] = lado / GESTO_AREA;
  return true;
}

// Devolve o gesto decidido (GESTO_NADA se a rede disse nada ou não teve certeza). `prob` é a certeza do palpite e
// `palpite` o que a rede achou mais provável; `entradas` sai preenchido (zerado se o gesto era curto demais).
static inline int gesto_classifica(const float* xs, const float* ys, int n, float* prob, float* entradas,
                                   int* palpite) {
  float h1[GESTO_N_H1], h2[GESTO_N_H2], saida[GESTO_N_CLASSES];
  *prob = 1.0f;
  *palpite = GESTO_NADA;
  if (!gesto_caracteristicas(xs, ys, n, entradas)) {
    for (int i = 0; i < GESTO_N_IN; i++) entradas[i] = 0;
    return GESTO_NADA;
  }
  gesto_camada(GESTO_W1, GESTO_B1, entradas, GESTO_N_IN, h1, GESTO_N_H1, true);
  gesto_camada(GESTO_W2, GESTO_B2, h1, GESTO_N_H1, h2, GESTO_N_H2, true);
  gesto_camada(GESTO_W3, GESTO_B3, h2, GESTO_N_H2, saida, GESTO_N_CLASSES, false);
  int melhor = 0;
  for (int i = 1; i < GESTO_N_CLASSES; i++)
    if (saida[i] > saida[melhor]) melhor = i;
  float soma = 0;
  for (int i = 0; i < GESTO_N_CLASSES; i++) soma += expf(saida[i] - saida[melhor]);
  *prob = 1.0f / soma;
  *palpite = melhor;
  return *prob >= GESTO_LIMIAR ? melhor : GESTO_NADA;
}

// Recorta os gestos do fluxo de amostras. alimenta() devolve verdadeiro quando um gesto acabou de terminar; os
// pontos dele ficam em xs()/ys() até a próxima chamada.
struct GestoSegmentador {
  bool alimenta(bool presente, float x, float y) {
    if (!presente) {
      if (++faltas_ < GESTO_FALTAS) return false;
      const bool fim = movendo_;
      n_saida_ = n_;
      zera();
      return fim;
    }
    faltas_ = 0;
    if (tem_filtro_) {
      fx_ = GESTO_SUAVE * fx_ + (1 - GESTO_SUAVE) * x;
      fy_ = GESTO_SUAVE * fy_ + (1 - GESTO_SUAVE) * y;
    } else {
      fx_ = x;
      fy_ = y;
      tem_filtro_ = true;
    }
    if (n_janela_ == GESTO_JANELA) {
      for (int i = 1; i < GESTO_JANELA; i++) {
        jx_[i - 1] = jx_[i];
        jy_[i - 1] = jy_[i];
      }
      n_janela_--;
    }
    jx_[n_janela_] = fx_;
    jy_[n_janela_] = fy_;
    n_janela_++;
    const bool cheia = n_janela_ == GESTO_JANELA;
    bool parado = false;
    if (cheia) {
      float min_x = jx_[0], max_x = jx_[0], min_y = jy_[0], max_y = jy_[0];
      for (int i = 1; i < GESTO_JANELA; i++) {
        min_x = fminf(min_x, jx_[i]);
        max_x = fmaxf(max_x, jx_[i]);
        min_y = fminf(min_y, jy_[i]);
        max_y = fmaxf(max_y, jy_[i]);
      }
      parado = hypotf(max_x - min_x, max_y - min_y) < GESTO_PARADO_MM;
    }
    if (!movendo_) {
      if (cheia && !parado) {
        movendo_ = true;
        for (n_ = 0; n_ < GESTO_JANELA; n_++) {
          xs_[n_] = jx_[n_];
          ys_[n_] = jy_[n_];
        }
      }
      return false;
    }
    if (n_ >= GESTO_MAX_PTS) {  // movimento longo demais: não é gesto
      movendo_ = false;
      n_ = 0;
      return false;
    }
    xs_[n_] = fx_;
    ys_[n_] = fy_;
    n_++;
    if (parado) {
      n_saida_ = n_ - (GESTO_JANELA - 1);
      movendo_ = false;
      n_ = 0;
      return true;
    }
    return false;
  }

  const float* xs() const { return xs_; }
  const float* ys() const { return ys_; }
  int n() const { return n_saida_; }

 private:
  void zera() {
    tem_filtro_ = movendo_ = false;
    n_janela_ = n_ = faltas_ = 0;
  }

  float xs_[GESTO_MAX_PTS + 1], ys_[GESTO_MAX_PTS + 1];
  float jx_[GESTO_JANELA], jy_[GESTO_JANELA];
  float fx_ = 0, fy_ = 0;
  int n_ = 0, n_saida_ = 0, n_janela_ = 0, faltas_ = 0;
  bool tem_filtro_ = false, movendo_ = false;
};
