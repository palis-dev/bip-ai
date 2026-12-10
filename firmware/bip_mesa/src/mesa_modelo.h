// A rede que transforma as leituras dos dois sensores em (x, y) em milímetros. Sem nada de Arduino: o mesmo
// arquivo compila no computador, e é assim que tools/mesa.py confere que a placa faz a mesma conta que o treino.
//
// Entradas, nesta ordem (o treino usa as 2 primeiras ou as 4, conforme MESA_N_IN):
//   distância X (mm), distância Y (mm), ln(sinal X + 0,01), ln(sinal Y + 0,01)
// Duas camadas escondidas com tanh, saída linear. Os pesos vêm de modelo_pesos.h.
#pragma once
#include <math.h>

#include "modelo_pesos.h"

#if MESA_TEM_MODELO

// Peso da entrada i para a saída j em w[i * n_out + j].
static inline void mesa_camada(const float* w, const float* b, const float* in, int n_in, float* out, int n_out,
                               bool com_tanh) {
  for (int j = 0; j < n_out; j++) {
    float soma = b[j];
    for (int i = 0; i < n_in; i++) soma += in[i] * w[i * n_out + j];
    out[j] = com_tanh ? tanhf(soma) : soma;
  }
}

static inline void mesa_prever(float dx, float sx, float dy, float sy, float* x, float* y) {
  const float cru[4] = {dx, dy, logf(sx + 0.01f), logf(sy + 0.01f)};
  float in[MESA_N_IN], h1[MESA_N_H1], h2[MESA_N_H2], out[2];
  for (int i = 0; i < MESA_N_IN; i++) in[i] = (cru[i] - MESA_MEDIA[i]) / MESA_ESCALA[i];
  mesa_camada(MESA_W1, MESA_B1, in, MESA_N_IN, h1, MESA_N_H1, true);
  mesa_camada(MESA_W2, MESA_B2, h1, MESA_N_H1, h2, MESA_N_H2, true);
  mesa_camada(MESA_W3, MESA_B3, h2, MESA_N_H2, out, 2, false);
  *x = out[0] * MESA_SAIDA_ESCALA + MESA_SAIDA_CENTRO;
  *y = out[1] * MESA_SAIDA_ESCALA + MESA_SAIDA_CENTRO;
}

#endif
