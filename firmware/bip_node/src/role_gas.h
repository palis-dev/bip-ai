// bip-node, função "gas": sensor de gás MQ (placa "MH-Sensor-Series"). É a lógica do bip-gas (firmware/bip_gas),
// igual: a placa mede, decide sozinha se há gás e põe a leitura no batimento.
//
//   estado  aquecendo  os primeiros 2 min: o MQ precisa esquentar, a leitura começa alta e desce
//           ok         ar normal; "base" acompanha devagar a leitura (umidade e temperatura mudam ao longo do dia)
//           gas        a leitura passou do limiar (base × 1,4 + 40) por 2 s; volta a ok depois de 5 s abaixo
//           falha      leitura zerada: o fio do AO soltou ou o sensor está sem 5 V
//
// Ligação (README.md): VCC → 5 V, GND → GND, AO → 10 kΩ → entrada, entrada → 20 kΩ → GND. O DO não é usado.
// A entrada é o GPIO4 no ESP32-S3 e o A0 no ESP8266. "raw" vai de 0 a 1023 para 0 a 3,3 V na entrada, nas duas placas.
#pragma once

#include <Arduino.h>

namespace gas {

// ---------------------------------------------------------------- ajustes
static const uint32_t AQUECE_MS = 120000;   // aquecimento a cada vez que liga
#if defined(ESP32)
static const int PIN_MQ = 4;                // entrada analógica: GPIO4 (ADC1; os pinos do ADC2 não funcionam com o Wi-Fi ligado)
#endif
static const uint32_t AMOSTRA_MS = 50;      // no ESP8266, ler o A0 rápido demais derruba o Wi-Fi
static const uint8_t N_AMOSTRAS = 20;       // 20 × 50 ms: uma leitura (média) por segundo
static const float GANHO = 1.4f;            // limiar = base × GANHO + MARGEM
static const int MARGEM = 40;
static const int BASE_MAX = 450;            // teto da base: se ele ligar já no meio do gás, o limiar não sobe junto
static const int FALHA_ABAIXO = 3;          // leitura assim por FALHA_S segundos = fio solto
static const uint8_t LIGA_S = 2, DESLIGA_S = 5, FALHA_S = 5;
static const int PIN_BUZZER = -1;           // buzzer ativo opcional (ex.: D5): apita com gás mesmo sem o Bip

enum Estado : uint8_t { E_AQUECENDO, E_OK, E_GAS, E_FALHA };
static const char *const NOMES[] = {"aquecendo", "ok", "gas", "falha"};

static Estado estado = E_AQUECENDO;
static bool calibrado = false;
static int raw = 0;
static float base = 0, aquecendo = -1;
static uint8_t nAcima = 0, nAbaixo = 0, nFalha = 0;
static uint32_t soma = 0, tAmostra = 0;
static uint8_t nAmostras = 0;

static int limiar() { return (int)(base * GANHO) + MARGEM; }

// A entrada na mesma escala nas duas placas: 0 a 1023 para 0 a 3,3 V.
static int leEntrada() {
#if defined(ESP32)
  return (int)(analogReadMilliVolts(PIN_MQ) * 1023UL / 3300UL);
#else
  return analogRead(A0);
#endif
}

// Uma leitura por segundo (média de N_AMOSTRAS): decide o estado.
static void leitura(int v) {
  raw = v;
  if (v <= FALHA_ABAIXO) { if (nFalha < 255) nFalha++; } else nFalha = 0;

  if (nFalha >= FALHA_S) {
    estado = E_FALHA;
  } else if (!calibrado) {
    estado = E_AQUECENDO;
    aquecendo = aquecendo < 0 ? v : aquecendo + (v - aquecendo) * 0.2f;
    if (millis() >= AQUECE_MS) {
      base = min(aquecendo, (float)BASE_MAX);
      calibrado = true;
      estado = E_OK;
    }
  } else if (estado == E_GAS) {
    if (v < base + (limiar() - base) * 0.6f) {
      if (++nAbaixo >= DESLIGA_S) { estado = E_OK; nAcima = 0; }
    } else {
      nAbaixo = 0;
    }
  } else {
    estado = E_OK;  // também quem volta de uma falha
    if (v >= limiar()) {
      if (++nAcima >= LIGA_S) { estado = E_GAS; nAbaixo = 0; }
    } else {
      nAcima = 0;
      // a base desce rápido (o sensor ainda esfriando a leitura) e sobe bem devagar (um vazamento não vira "normal")
      base += (v - base) * (v < base ? 0.05f : 0.0005f);
      if (base > BASE_MAX) base = BASE_MAX;
    }
  }
}

static void inicia() {
  if (PIN_BUZZER >= 0) pinMode(PIN_BUZZER, OUTPUT);
#if defined(ESP32)
  analogSetPinAttenuation(PIN_MQ, ADC_11db);  // mede até ~3,1 V
#endif
}

static void passo(uint32_t agora) {
  if (agora - tAmostra >= AMOSTRA_MS) {
    tAmostra = agora;
    soma += leEntrada();
    if (++nAmostras >= N_AMOSTRAS) {
      leitura(soma / nAmostras);
      soma = 0;
      nAmostras = 0;
    }
  }
  if (PIN_BUZZER >= 0) digitalWrite(PIN_BUZZER, estado == E_GAS && (agora / 250) % 2 ? HIGH : LOW);
}

// Os mesmos nomes e valores que o bip-gas mandava (o `GasLink` do Bip lê estes quatro).
static int campos(char *buf, size_t cap) {
  int n = snprintf(buf, cap, ",\"estado\":\"%s\",\"raw\":%d,\"base\":%d,\"limiar\":%d", NOMES[estado], raw, (int)base, calibrado ? limiar() : 0);
  return (n > 0 && (size_t)n < cap) ? n : 0;
}

// Com gás, aquecendo ou sem leitura quem manda no LED é o sensor; em `ok` ele mostra o Wi-Fi.
static bool led(uint32_t agora, uint8_t rgb[3]) {
  rgb[0] = rgb[1] = rgb[2] = 0;
  switch (estado) {
    case E_GAS:  // vermelho, 5 Hz
      if ((agora / 100) % 2) rgb[0] = 24;
      return true;
    case E_AQUECENDO: {
#ifdef RGB_BUILTIN
      uint32_t f = agora % 2000;  // âmbar respirando: sobe 1 s, desce 1 s
      uint32_t nivel = f < 1000 ? f : 2000 - f;
      rgb[0] = (uint8_t)(2 + nivel * 22 / 1000);
      rgb[1] = (uint8_t)(1 + nivel * 9 / 1000);
#else
      if ((agora / 1000) % 2) rgb[0] = 24;  // um LED só: pisca lento, 1 s aceso e 1 s apagado
#endif
      return true;
    }
    case E_FALHA:
#ifdef RGB_BUILTIN
      rgb[0] = 16;  // roxo fixo
      rgb[2] = 16;
#else
      if (agora % 3000 < 60) rgb[0] = 24;  // apagado, com um lampejo a cada 3 s
#endif
      return true;
    default:
      return false;
  }
}

}  // namespace gas

#define ROLE_GAS {"gas", gas::inicia, gas::passo, gas::campos, gas::led}
