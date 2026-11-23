// bip-gas: sensor de gás MQ (placa "MH-Sensor-Series") num ESP32-S3 (DevKitC-1) ou ESP8266 (NodeMCU, Wemos D1 mini).
//
// O ESP mede, decide sozinho se há gás e conta ao Bip pelo Wi-Fi de casa: uma linha JSON por segundo, em
// broadcast UDP na porta 8267 (a mesma linha sai na serial, 115200). O Bip não precisa de endereço nenhum:
// quem estiver na rede ouve. `brain/body/gas.py` é o outro lado.
//
//   {"fw":"bip-gas/0.1","id":"a1b2c3","local":"cozinha","estado":"ok","raw":120,"base":95,"limiar":173,"up":412}
//
//   estado  aquecendo  os primeiros 2 min: o MQ precisa esquentar, a leitura começa alta e desce
//           ok         ar normal; "base" acompanha devagar a leitura (umidade e temperatura mudam ao longo do dia)
//           gas        a leitura passou do limiar (base × 1,4 + 40) por 2 s; volta a ok depois de 5 s abaixo
//           falha      leitura zerada: o fio do AO soltou ou o sensor está sem 5 V
//
// Ligação (README.md): VCC → 5 V, GND → GND, AO → 10 kΩ → entrada, entrada → 20 kΩ → GND. O DO não é usado.
// A entrada é o GPIO4 no ESP32-S3 e o A0 no ESP8266. "raw" vai de 0 a 1023 para 0 a 3,3 V na entrada, nas duas placas.
// LED da placa: pisca devagar aquecendo (âmbar no S3), um lampejo a cada 3 s em ok (verde), pisca rápido com gás
// (vermelho), aceso em falha (azul).

#include <Arduino.h>
#if defined(ESP32)
#include <WiFi.h>
#else
#include <ESP8266WiFi.h>
#endif
#include <WiFiUdp.h>

#if __has_include("secrets.h")
#include "secrets.h"
#else
#error "copie src/secrets.example.h para src/secrets.h e preencha o Wi-Fi de casa"
#endif
#ifndef LOCAL
#define LOCAL "cozinha"
#endif

// ---------------------------------------------------------------- ajustes
static const uint16_t UDP_PORT = 8267;      // = ROBO_GAS_PORT no Bip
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
#if !defined(ESP32)
static const int PIN_LED = LED_BUILTIN;     // ESP8266: LED azul da placa, aceso em LOW
#endif
static const int PIN_BUZZER = -1;           // buzzer ativo opcional (ex.: D5): apita com gás mesmo sem o Bip

enum Estado : uint8_t { E_AQUECENDO, E_OK, E_GAS, E_FALHA };
static const char* const NOMES[] = {"aquecendo", "ok", "gas", "falha"};

static Estado estado = E_AQUECENDO;
static bool calibrado = false;
static int raw = 0;
static float base = 0, aquecendo = -1;
static uint8_t nAcima = 0, nAbaixo = 0, nFalha = 0;
static uint32_t soma = 0, tAmostra = 0;
static uint8_t nAmostras = 0;
static bool temWifi = false;
static WiFiUDP udp;

static int limiar() { return (int)(base * GANHO) + MARGEM; }

// A entrada na mesma escala nas duas placas: 0 a 1023 para 0 a 3,3 V.
static int leEntrada() {
#if defined(ESP32)
  return (int)(analogReadMilliVolts(PIN_MQ) * 1023UL / 3300UL);
#else
  return analogRead(A0);
#endif
}

static uint32_t idDaPlaca() {
#if defined(ESP32)
  return (uint32_t)(ESP.getEfuseMac() >> 24) & 0xFFFFFF;
#else
  return ESP.getChipId();
#endif
}

static void envia() {
  char buf[220];
  int len = snprintf(buf, sizeof buf,
                     "{\"fw\":\"bip-gas/0.1\",\"id\":\"%06x\",\"local\":\"%s\",\"estado\":\"%s\",\"raw\":%d,\"base\":%d,\"limiar\":%d,\"up\":%lu}",
                     (unsigned)idDaPlaca(), LOCAL, NOMES[estado], raw, (int)base, calibrado ? limiar() : 0, millis() / 1000UL);
  Serial.println(buf);
  if (WiFi.status() != WL_CONNECTED) return;
  IPAddress todos((uint32_t)WiFi.localIP() | ~(uint32_t)WiFi.subnetMask());
  udp.beginPacket(todos, UDP_PORT);
  udp.write((const uint8_t*)buf, len);
  udp.endPacket();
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
  envia();
}

static void sinais(uint32_t agora) {
  bool led;
  switch (estado) {
    case E_AQUECENDO: led = (agora / 500) % 2; break;
    case E_GAS:       led = (agora / 100) % 2; break;
    case E_FALHA:     led = true; break;
    default:        led = (agora % 3000) < 60; break;
  }
#if defined(ESP32)
#ifdef RGB_BUILTIN
  static int8_t antes = -1;
  static Estado estadoAntes = E_AQUECENDO;
  if (led != antes || estado != estadoAntes) {  // só escreve no LED RGB quando muda
    antes = led;
    estadoAntes = estado;
    uint8_t r = 0, g = 0, b = 0;
    if (led) {
      if (estado == E_GAS) r = 60;
      else if (estado == E_FALHA) b = 40;
      else if (estado == E_AQUECENDO) { r = 30; g = 14; }
      else g = 24;
    }
    rgbLedWrite(RGB_BUILTIN, r, g, b);
  }
#endif
#else
  digitalWrite(PIN_LED, led ? LOW : HIGH);
#endif
  if (PIN_BUZZER >= 0) digitalWrite(PIN_BUZZER, estado == E_GAS && (agora / 250) % 2 ? HIGH : LOW);
}

void setup() {
  Serial.begin(115200);
  if (PIN_BUZZER >= 0) pinMode(PIN_BUZZER, OUTPUT);
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
#if defined(ESP32)
  analogSetPinAttenuation(PIN_MQ, ADC_11db);  // mede até ~3,1 V
  WiFi.setHostname("bip-gas");
#else
  pinMode(PIN_LED, OUTPUT);
  WiFi.hostname("bip-gas");
#endif
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.printf("\n{\"ev\":\"hello\",\"fw\":\"bip-gas/0.1\",\"local\":\"%s\",\"wifi\":\"%s\"}\n", LOCAL, WIFI_SSID);
}

void loop() {
  uint32_t agora = millis();
  if (agora - tAmostra >= AMOSTRA_MS) {
    tAmostra = agora;
    soma += leEntrada();
    if (++nAmostras >= N_AMOSTRAS) {
      leitura(soma / nAmostras);
      soma = 0;
      nAmostras = 0;
    }
  }
  bool wifi = WiFi.status() == WL_CONNECTED;
  if (wifi != temWifi) {
    temWifi = wifi;
    if (wifi) Serial.printf("{\"ev\":\"wifi\",\"ip\":\"%s\"}\n", WiFi.localIP().toString().c_str());
    else Serial.println("{\"ev\":\"wifi\",\"ip\":null}");
  }
  sinais(agora);
}
