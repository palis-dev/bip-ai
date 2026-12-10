// bip-mesa: dois sensores de distância a laser em ângulo reto medem onde a caneta está. Ver README.md.
//
// A placa descobre sozinha se cada sensor é VL53L0X ou VL53L1X (a plaquinha "VL53L0/1XV2" aceita os dois).
// Os dois saem de fábrica no endereço 0x29: o XSHUT segura um desligado enquanto o outro muda de endereço.
// As medidas são alternadas (X, depois Y), para um sensor não enxergar o laser do outro.
//
// Fala pela serial (115200), uma linha JSON por amostra:
//   {"ev":"hello","fw":"bip-mesa/0.1","chip_x":"VL53L1X","chip_y":"VL53L1X","modelo":1}
//   {"ev":"amostra","t":1234,"dx":251,"sx":2.113,"ax":0.020,"okx":1,"dy":263,"sy":1.870,"ay":0.031,"oky":1,"x":48.2,"y":51.9}
//   d = distância (mm), s = sinal de volta (MCPS), a = luz ambiente (MCPS), ok = medida válida.
//   x, y (mm) só aparecem com modelo gravado (modelo_pesos.h) e os dois sensores vendo a caneta.
//
// Gestos: um desenho feito na área (círculo, L, Z...) é recortado e reconhecido aqui (gesto_modelo.h), e a ação
// escolhida para ele sai pela porta USB nativa, com a placa se apresentando como teclado. Ao fim de cada gesto:
//   {"ev":"gesto","i":0,"nome":"circulo","p":0.97,"palpite":"circulo","n":23,"agiu":1,"pts":[...]}
//   nome "nada" = não reconhecido; pts = as entradas da rede (o app desenha e grava exemplos com elas).
//   {"ev":"acoes","usb":1,"pausado":0,"lista":[{"t":"k","m":8,"k":6,"c":0,"x":""},...]}   uma por gesto, na ordem
//
// Linhas que a placa aceita:
//   ?                                repete o hello e as ações
//   A <gesto> <tipo> <mods> <tecla> <midia> <texto>     define a ação de um gesto e guarda na memória da placa
//       tipo: n nenhuma, k atalho (mods: 1 ctrl, 2 shift, 4 alt, 8 cmd/win; tecla: código HID),
//             m tecla de mídia (midia: código HID "consumer"), x digita o texto
//   T <gesto>                        dispara a ação agora (para testar)
//   P <0|1>                          1 = reconhece mas não age
#include <Arduino.h>
#include <Preferences.h>
#include <USB.h>
#include <USBHIDConsumerControl.h>
#include <USBHIDKeyboard.h>
#include <VL53L0X.h>
#include <VL53L1X.h>
#include <Wire.h>

#include "gesto_modelo.h"
#include "mesa_modelo.h"

static const char* FW = "bip-mesa/0.2";
static const int PIN_SDA = 8;
static const int PIN_SCL = 9;
static const int PIN_XSHUT_X = 4;
static const int PIN_XSHUT_Y = 5;
static const uint8_t END_FABRICA = 0x29;
static const uint8_t END_X = 0x30;        // o sensor Y fica no de fábrica
static const uint32_t ORCAMENTO_US = 20000;  // tempo de cada medida; 20 ms é o mínimo dos dois chips
static const int DIST_MAX_MM = 600;       // além disso não é a caneta

struct Leitura {
  int mm = 0;
  float sinal = 0;
  float amb = 0;
  bool ok = false;
};

class Tof {
 public:
  // Espera o sensor recém-ligado no endereço de fábrica; deixa-o em `endereco`.
  bool liga(uint8_t endereco) {
    tipo_ = NENHUM;
    if (le8(0xC0) == 0xEE) {
      l0_.setBus(&Wire);
      l0_.setTimeout(100);
      if (!l0_.init()) return false;
      l0_.setMeasurementTimingBudget(ORCAMENTO_US);
      if (endereco != END_FABRICA) l0_.setAddress(endereco);
      tipo_ = L0X;
    } else if (le16(0x010F) == 0xEA) {
      l1_.setBus(&Wire);
      l1_.setTimeout(100);
      if (!l1_.init()) return false;
      l1_.setDistanceMode(VL53L1X::Short);
      l1_.setMeasurementTimingBudget(ORCAMENTO_US);
      if (endereco != END_FABRICA) l1_.setAddress(endereco);
      tipo_ = L1X;
    }
    return tipo_ != NENHUM;
  }

  Leitura mede() {
    Leitura r;
    if (tipo_ == L0X) {
      r.mm = l0_.readRangeSingleMillimeters();
      // O bloco de resultado traz também o sinal e a luz ambiente (ponto fixo 9.7), que a biblioteca não expõe.
      uint8_t b[12] = {0};
      l0_.readMulti(VL53L0X::RESULT_RANGE_STATUS, b, sizeof(b));
      r.sinal = ((b[6] << 8) | b[7]) / 128.0f;
      r.amb = ((b[8] << 8) | b[9]) / 128.0f;
      r.ok = !l0_.timeoutOccurred() && ((b[0] & 0x78) >> 3) == 11 && r.mm < DIST_MAX_MM;
    } else if (tipo_ == L1X) {
      r.mm = l1_.readSingle(true);
      r.sinal = l1_.ranging_data.peak_signal_count_rate_MCPS;
      r.amb = l1_.ranging_data.ambient_count_rate_MCPS;
      r.ok = !l1_.timeoutOccurred() && l1_.ranging_data.range_status == VL53L1X::RangeValid && r.mm < DIST_MAX_MM;
    }
    return r;
  }

  const char* chip() const { return tipo_ == L0X ? "VL53L0X" : tipo_ == L1X ? "VL53L1X" : "nenhum"; }

 private:
  // O VL53L0X tem registradores de 8 bits; o VL53L1X, de 16. Ler o 0xC0 primeiro não escreve nada em nenhum dos dois.
  static uint8_t le8(uint8_t reg) {
    Wire.beginTransmission(END_FABRICA);
    Wire.write(reg);
    if (Wire.endTransmission(false) != 0) return 0;
    Wire.requestFrom(END_FABRICA, (uint8_t)1);
    return Wire.available() ? Wire.read() : 0;
  }
  static uint8_t le16(uint16_t reg) {
    Wire.beginTransmission(END_FABRICA);
    Wire.write((uint8_t)(reg >> 8));
    Wire.write((uint8_t)(reg & 0xFF));
    if (Wire.endTransmission(false) != 0) return 0;
    Wire.requestFrom(END_FABRICA, (uint8_t)1);
    return Wire.available() ? Wire.read() : 0;
  }

  enum { NENHUM, L0X, L1X } tipo_ = NENHUM;
  VL53L0X l0_;
  VL53L1X l1_;
};

static Tof sensor_x, sensor_y;

// O XSHUT já tem um resistor para os 2,8 V do sensor: desligar é puxar para o GND, ligar é soltar o pino.
static void desliga(int pino) {
  pinMode(pino, OUTPUT);
  digitalWrite(pino, LOW);
}
static void solta(int pino) {
  pinMode(pino, INPUT);
  delay(10);
}

static bool liga_sensores() {
  desliga(PIN_XSHUT_X);
  desliga(PIN_XSHUT_Y);
  delay(10);
  solta(PIN_XSHUT_X);
  if (!sensor_x.liga(END_X)) {
    Serial.println("{\"ev\":\"erro\",\"msg\":\"sensor X nao respondeu\"}");
    return false;
  }
  solta(PIN_XSHUT_Y);
  if (!sensor_y.liga(END_FABRICA)) {
    Serial.println("{\"ev\":\"erro\",\"msg\":\"sensor Y nao respondeu\"}");
    return false;
  }
  return true;
}

// ---------------------------------------------------------------- gestos e ações

struct Acao {
  char tipo = 'n';
  uint8_t mods = 0;
  uint8_t tecla = 0;
  uint16_t midia = 0;
  char texto[41] = "";
};

static Acao acoes[GESTO_NADA];
static Preferences memoria;
static USBHIDKeyboard teclado;
static USBHIDConsumerControl midia;
static GestoSegmentador segmentador;
static volatile bool usb_ligado = false;  // a porta USB nativa está num computador
static bool pausado = false;

static void evento_usb(void*, esp_event_base_t base, int32_t id, void*) {
  if (base != ARDUINO_USB_EVENTS) return;
  if (id == ARDUINO_USB_STARTED_EVENT || id == ARDUINO_USB_RESUME_EVENT) usb_ligado = true;
  if (id == ARDUINO_USB_STOPPED_EVENT || id == ARDUINO_USB_SUSPEND_EVENT) usb_ligado = false;
}

static void carrega_acoes() {
  memoria.begin("mesa", false);
  for (int i = 0; i < GESTO_NADA; i++) {
    char chave[8];
    snprintf(chave, sizeof(chave), "a%d", i);
    Acao lida;
    if (memoria.getBytes(chave, &lida, sizeof(lida)) == sizeof(lida)) {
      lida.texto[sizeof(lida.texto) - 1] = 0;
      acoes[i] = lida;
    }
  }
}

static void manda_acoes() {
  Serial.printf("{\"ev\":\"acoes\",\"usb\":%d,\"pausado\":%d,\"lista\":[", usb_ligado, pausado);
  for (int i = 0; i < GESTO_NADA; i++) {
    const Acao& a = acoes[i];
    Serial.printf("%s{\"t\":\"%c\",\"m\":%d,\"k\":%d,\"c\":%d,\"x\":\"", i ? "," : "", a.tipo, a.mods, a.tecla, a.midia);
    for (const char* c = a.texto; *c; c++) {
      if (*c == '"' || *c == '\\') Serial.print('\\');
      Serial.print(*c);
    }
    Serial.print("\"}");
  }
  Serial.println("]}");
}

// Executa a ação do gesto pela USB. Falso se não há ação, se está pausado ou se a USB nativa não está ligada.
static bool age(int i) {
  const Acao& a = acoes[i];
  if (a.tipo == 'n' || !usb_ligado) return false;
  if (a.tipo == 'k') {
    for (int bit = 0; bit < 4; bit++)
      if (a.mods & (1 << bit)) teclado.pressRaw(0xE0 + bit);
    if (a.tecla) teclado.pressRaw(a.tecla);
    delay(40);
    teclado.releaseAll();
  } else if (a.tipo == 'm') {
    midia.press(a.midia);
    delay(40);
    midia.release();
  } else if (a.tipo == 'x') {
    teclado.print(a.texto);
  }
  return true;
}

static void hello() {
  Serial.printf("{\"ev\":\"hello\",\"fw\":\"%s\",\"chip_x\":\"%s\",\"chip_y\":\"%s\",\"modelo\":%d,\"gestos\":[", FW,
                sensor_x.chip(), sensor_y.chip(), MESA_TEM_MODELO);
  for (int i = 0; i < GESTO_NADA; i++) Serial.printf("%s\"%s\"", i ? "," : "", GESTO_NOMES[i]);
  Serial.println("]}");
  manda_acoes();
}

static void trata_linha(char* linha) {
  if (linha[0] == 'A') {
    int i = -1, mods = 0, tecla = 0, cod = 0, onde = 0;
    char tipo = 'n';
    if (sscanf(linha + 1, " %d %c %d %d %d %n", &i, &tipo, &mods, &tecla, &cod, &onde) >= 5 && i >= 0 &&
        i < GESTO_NADA && strchr("nkmx", tipo)) {
      Acao& a = acoes[i];
      a.tipo = tipo;
      a.mods = mods & 0x0F;
      a.tecla = tecla;
      a.midia = cod;
      size_t n = 0;
      for (const char* c = linha + 1 + onde; *c && n < sizeof(a.texto) - 1; c++)
        if (*c >= 0x20 && *c < 0x7F) a.texto[n++] = *c;  // o teclado USB só digita o ASCII
      a.texto[n] = 0;
      char chave[8];
      snprintf(chave, sizeof(chave), "a%d", i);
      memoria.putBytes(chave, &a, sizeof(a));
    }
    manda_acoes();
  } else if (linha[0] == 'T') {
    const int i = atoi(linha + 1);
    if (i >= 0 && i < GESTO_NADA) age(i);
    manda_acoes();
  } else if (linha[0] == 'P') {
    pausado = atoi(linha + 1) != 0;
    manda_acoes();
  } else {
    hello();
  }
}

static void le_serial() {
  static char linha[96];
  static size_t n = 0;
  while (Serial.available()) {
    const char c = Serial.read();
    if (c == '\n' || c == '\r') {
      linha[n] = 0;
      if (n || c == '\n') trata_linha(linha);
      n = 0;
    } else if (n < sizeof(linha) - 1) {
      linha[n++] = c;
    }
  }
}

// Passa a amostra ao segmentador; quando um gesto termina, classifica, age e avisa.
static void acompanha_gesto(bool presente, float x, float y) {
  if (!segmentador.alimenta(presente && gesto_no_portao(x, y), x, y)) return;
  float prob, entradas[GESTO_N_IN];
  int palpite;
  const int i = gesto_classifica(segmentador.xs(), segmentador.ys(), segmentador.n(), &prob, entradas, &palpite);
  const bool agiu = i != GESTO_NADA && !pausado && age(i);
  Serial.printf("{\"ev\":\"gesto\",\"i\":%d,\"nome\":\"%s\",\"p\":%.2f,\"palpite\":\"%s\",\"n\":%d,\"agiu\":%d,\"pts\":[", i,
                GESTO_NOMES[i], prob, GESTO_NOMES[palpite], segmentador.n(), agiu);
  for (int k = 0; k < GESTO_N_IN; k++) Serial.printf("%s%.3f", k ? "," : "", entradas[k]);
  Serial.println("]}");
}

void setup() {
  Serial.begin(115200);
  carrega_acoes();
  USB.onEvent(evento_usb);
  teclado.begin();
  midia.begin();
  USB.begin();
  Wire.begin(PIN_SDA, PIN_SCL, 400000);
  while (!liga_sensores()) {
    le_serial();
    delay(2000);
  }
  hello();
}

void loop() {
  le_serial();

  const Leitura x = sensor_x.mede();
  const Leitura y = sensor_y.mede();
  Serial.printf("{\"ev\":\"amostra\",\"t\":%lu,\"dx\":%d,\"sx\":%.3f,\"ax\":%.3f,\"okx\":%d,\"dy\":%d,\"sy\":%.3f,\"ay\":%.3f,\"oky\":%d",
                (unsigned long)millis(), x.mm, x.sinal, x.amb, x.ok, y.mm, y.sinal, y.amb, y.ok);
  // Onde o dedo está: a rede de calibração, se foi gravada; senão a conta de régua (cada sensor dá um eixo).
  float px = x.mm - GESTO_DIST, py = GESTO_AREA + GESTO_DIST - y.mm;
#if MESA_TEM_MODELO
  if (x.ok && y.ok) {
    mesa_prever(x.mm, x.sinal, y.mm, y.sinal, &px, &py);
    Serial.printf(",\"x\":%.1f,\"y\":%.1f", px, py);
  }
#endif
  Serial.println("}");
  acompanha_gesto(x.ok && y.ok, px, py);
}
