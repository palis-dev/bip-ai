// bip-node: o firmware único das placas do Bip (ESP32-S3 DevKitC-1 ou ESP8266 NodeMCU / Wemos D1 mini).
//
// A placa não sabe nada ao ser gravada. O Bip manda pelo cabo USB a rede Wi-Fi, a função (gás, só presença) e uma
// chave só dela; ela guarda, reinicia, entra no Wi-Fi e passa a mandar um batimento assinado por segundo, em
// broadcast UDP (porta 8268). O Bip não precisa de endereço nenhum, e ninguém na rede consegue se passar por ela.
//
// Pelo cabo (115200, um JSON por linha, linha de até 767 bytes; o que não começa com `{` é ignorado):
//   placa → Bip   {"ev":"hello","fw":"bip-node/1.0","id":"5ce522750714","chip":"esp32s3","funcao":"gas","cfg":true,
//                  "wifi":"MinhaRede","ip":"192.168.68.57","boot":7}                       ao ligar e em resposta a hello
//                 {"ev":"estado","wifi":"ok","ip":"192.168.68.57","up":61,"estado":"ok","raw":212,"base":198,"limiar":317}   a cada 2 s
//                 {"ev":"wifi","estado":"conectando","ssid":"MinhaRede"} · {"ev":"wifi","estado":"ok","ip":"…","rssi":-58}
//                 {"ev":"wifi","estado":"erro","motivo":"senha"}          motivo: senha | rede | tempo (20 s tentando; ela continua)
//   Bip → placa   {"cmd":"hello"} · {"cmd":"config","ssid":"…","senha":"…","funcao":"gas","chave":"<32 hex>","porta":8268}
//                 {"cmd":"autoteste"} · {"cmd":"redes"} · {"cmd":"piscar","s":5} · {"cmd":"apagar"} · {"cmd":"reiniciar"}
//   resposta      {"ok":true,"cmd":"config"} ou {"ok":false,"cmd":"config","erro":"senha"}
// Pela rede, 1×/s: {"fw":"bip-node/1.0","id":"5ce522750714","funcao":"gas","up":61,"b":7,"seq":57,"rssi":-61,"estado":"ok",…,"sig":"<16 hex>"}
//
// A senha do Wi-Fi e a chave entram pelo cabo e nunca saem: nenhuma linha, resposta ou pacote as carrega.
// O laço não bloqueia: tudo anda por millis(). README.md tem a ligação, o LED e o protocolo por extenso.

#include <Arduino.h>
#include <ArduinoJson.h>
#include <WiFiUdp.h>
#if defined(ESP32)
#include <WiFi.h>
#else
#include <ESP8266WiFi.h>
#endif

#if defined(CONFIG_IDF_TARGET_ESP32S3)
static const char *const CHIP = "esp32s3";  // igual ao nome do env e à pasta em pronto/
#elif defined(ESP8266)
static const char *const CHIP = "esp8266";
#else
#error "chip sem suporte: falta um env no platformio.ini, o nome aqui e uma entrada no manifesto (scripts/placas-firmware)"
#endif

#define FW_VERSION "1.0"
#define FW "bip-node/" FW_VERSION

#include "assina.h"
#include "config.h"
#include "roles.h"

// ---------------------------------------------------------------- tempos
static const uint32_t BATIMENTO_MS = 1000;    // um pacote UDP por segundo
static const uint32_t ESTADO_MS = 2000;       // a linha na serial (é ela que faz o toque e o rosto do Bip largarem esta porta)
static const uint32_t WIFI_ERRO_MS = 20000;   // tentando há tanto tempo: avisa o motivo e continua tentando
static const uint32_t WIFI_DENOVO_MS = 30000; // novo WiFi.begin enquanto não entra
static const uint32_t REDES_PRAZO_MS = 7000;  // a varredura responde antes disso (o Bip espera 8 s)
static const size_t MAX_REDES = 12;

enum Wifi : uint8_t { WF_SEM_CONFIG, WF_CONECTANDO, WF_OK, WF_ERRO };
static const char *const WIFI_NOMES[] = {"sem-config", "conectando", "ok", "erro"};

static char idPlaca[13];             // MAC da estação, 12 hex minúsculos, na ordem em que se escreve o MAC
static uint32_t boot = 0, seq = 0;   // contador de boot (persistente) e de pacotes desde o boot
static const Role *role = &ROLES[0];
static WiFiUDP udp;

static Wifi wifi = WF_SEM_CONFIG;
static uint32_t tTenta = 0, tBegin = 0;           // começo desta tentativa; último WiFi.begin
static volatile bool viuSenha = false, viuRede = false;  // o que os avisos de desconexão disseram desde a última conexão

static bool varrendo = false, varreRodando = false, varrePausou = false;
static uint32_t tVarre = 0, tVarreTenta = 0;

static char linha[768];
static size_t nLinha = 0;
static bool linhaEstourou = false;

static uint32_t tBat = 0, tEstado = 0, piscaAte = 0, tReinicia = 0;
static bool piscando = false, reiniciando = false;

// ---------------------------------------------------------------- identidade
static void fazId() {
  uint8_t m[6];
#if defined(ESP32)
  uint64_t e = ESP.getEfuseMac();  // byte 0 do MAC no byte baixo; WiFi.macAddress() dá zeros antes do WiFi.mode()
  for (int i = 0; i < 6; i++) m[i] = (uint8_t)(e >> (8 * i));
#else
  WiFi.macAddress(m);
#endif
  paraHex(m, 6, idPlaca);
}

// ---------------------------------------------------------------- o que a placa fala pelo cabo
static void solta(const JsonDocument &d) {
  serializeJson(d, Serial);
  Serial.write('\n');
}

static void responde(const char *cmd, const char *erro = nullptr) {
  JsonDocument d;
  d["ok"] = erro == nullptr;
  d["cmd"] = cmd;
  if (erro) d["erro"] = erro;
  solta(d);
}

static void hello() {
  JsonDocument d;
  d["ev"] = "hello";
  d["fw"] = FW;
  d["id"] = idPlaca;
  d["chip"] = CHIP;
  d["funcao"] = role->nome;
  d["cfg"] = temCfg;
  d["wifi"] = temCfg ? (const char *)cfg.ssid : "";
  if (wifi == WF_OK) d["ip"] = WiFi.localIP().toString();
  else d["ip"] = nullptr;
  d["boot"] = boot;
  solta(d);
}

static void linhaEstado(uint32_t agora) {
  char buf[320], ip[24] = "null";
  if (wifi == WF_OK) snprintf(ip, sizeof ip, "\"%s\"", WiFi.localIP().toString().c_str());
  int n = snprintf(buf, sizeof buf, "{\"ev\":\"estado\",\"wifi\":\"%s\",\"ip\":%s,\"up\":%lu", WIFI_NOMES[wifi], ip, agora / 1000UL);
  n += role->campos(buf + n, sizeof buf - n - 2);
  buf[n++] = '}';
  buf[n++] = '\n';
  Serial.write((const uint8_t *)buf, n);
}

// ---------------------------------------------------------------- Wi-Fi
// Os códigos são os mesmos nos dois chips: 15/202/204 = a senha não passou; 201 e 210 a 212 = a rede não apareceu.
static void anotaMotivo(uint8_t r) {
  if (r == 15 || r == 202 || r == 204) viuSenha = true;
  else if (r == 201 || (r >= 210 && r <= 212)) viuRede = true;
}

#if defined(ESP32)
static void aoCair(WiFiEvent_t, WiFiEventInfo_t info) { anotaMotivo(info.wifi_sta_disconnected.reason); }
#else
static WiFiEventHandler aoCair;
#endif

static void larga() {  // para de tentar conectar, sem esperar
#if defined(ESP32)
  WiFi.disconnectAsync();
#else
  WiFi.disconnect();
#endif
}

static void wifiTenta(uint32_t agora) {
  WiFi.begin(cfg.ssid, cfg.senha[0] ? cfg.senha : nullptr);
  tBegin = agora;
}

static void wifiConectando(uint32_t agora) {
  wifi = WF_CONECTANDO;
  tTenta = tBegin = agora;
  JsonDocument d;
  d["ev"] = "wifi";
  d["estado"] = "conectando";
  d["ssid"] = (const char *)cfg.ssid;
  solta(d);
}

static void wifiPasso(uint32_t agora) {
  if (!temCfg) return;
  bool ligado = WiFi.status() == WL_CONNECTED;
  if (ligado) {
    if (wifi == WF_OK) return;
    wifi = WF_OK;
    viuSenha = false;  // os motivos valem desde a última vez que a rede entrou
    viuRede = false;
    JsonDocument d;
    d["ev"] = "wifi";
    d["estado"] = "ok";
    d["ip"] = WiFi.localIP().toString();
    d["rssi"] = (int)WiFi.RSSI();
    solta(d);
    return;
  }
  if (wifi == WF_OK) {  // caiu: o reconectar automático tenta sozinho; o WiFi.begin de reforço vem em 30 s
    wifiConectando(agora);
    return;
  }
#if !defined(ESP32)
  wl_status_t s = WiFi.status();
  if (s == WL_WRONG_PASSWORD) viuSenha = true;
  else if (s == WL_NO_SSID_AVAIL) viuRede = true;
#endif
  if (wifi == WF_CONECTANDO && agora - tTenta >= WIFI_ERRO_MS) {
    wifi = WF_ERRO;
    JsonDocument d;
    d["ev"] = "wifi";
    d["estado"] = "erro";
    d["motivo"] = viuSenha ? "senha" : viuRede ? "rede" : "tempo";
    solta(d);
  }
  if (!varrendo && agora - tBegin >= WIFI_DENOVO_MS) {
    larga();
    wifiTenta(agora);
  }
}

// ---------------------------------------------------------------- redes à vista (varredura que não para o laço)
struct Rede {
  char ssid[33];
  int rssi, canal;
};

static void redesFim(uint32_t agora) {
  varrendo = varreRodando = false;
  WiFi.scanDelete();
  WiFi.setAutoReconnect(true);
  if (varrePausou && temCfg && WiFi.status() != WL_CONNECTED) {  // volta a tentar a rede guardada
    wifiConectando(agora);
    wifiTenta(agora);
  }
  varrePausou = false;
}

static void redesComeca(uint32_t agora) {
  if (varrendo) return responde("redes", "ocupada");
  varrendo = true;
  varreRodando = varrePausou = false;
  tVarre = agora;
  tVarreTenta = agora - 250;  // primeira tentativa já na próxima volta
  if (temCfg && WiFi.status() != WL_CONNECTED) {  // tentando conectar o rádio não varre: larga a rede e retoma no fim
    varrePausou = true;
    WiFi.setAutoReconnect(false);
    larga();
    tVarreTenta = agora - 100;  // 150 ms para a tentativa em curso parar
  }
}

// As até 12 redes mais fortes, a mais forte primeiro, sem repetir nome e sem rede de nome vazio.
static void redesResponde(int achadas) {
  static Rede lista[MAX_REDES];
  size_t qtd = 0;
  for (int i = 0; i < achadas; i++) {
    String nome = WiFi.SSID(i);
    if (nome.length() < 1 || nome.length() > 32) continue;
    int rssi = (int)WiFi.RSSI(i), canal = (int)WiFi.channel(i);
    size_t j = 0;
    while (j < qtd && strcmp(lista[j].ssid, nome.c_str())) j++;
    if (j < qtd) {  // a mesma rede em outro ponto de acesso: fica o sinal mais forte
      if (rssi <= lista[j].rssi) continue;
      for (size_t k = j; k + 1 < qtd; k++) lista[k] = lista[k + 1];
      qtd--;
    }
    size_t p = 0;
    while (p < qtd && lista[p].rssi >= rssi) p++;
    if (p >= MAX_REDES) continue;
    if (qtd < MAX_REDES) qtd++;
    for (size_t k = qtd - 1; k > p; k--) lista[k] = lista[k - 1];
    strlcpy(lista[p].ssid, nome.c_str(), sizeof lista[p].ssid);
    lista[p].rssi = rssi;
    lista[p].canal = canal;
  }
  JsonDocument d;
  d["ok"] = true;
  d["cmd"] = "redes";
  JsonArray a = d["redes"].to<JsonArray>();
  for (size_t i = 0; i < qtd; i++) {
    JsonObject o = a.add<JsonObject>();
    o["ssid"] = (const char *)lista[i].ssid;
    o["rssi"] = lista[i].rssi;
    o["canal"] = lista[i].canal;
  }
  solta(d);
}

static void redesPasso(uint32_t agora) {
  if (!varrendo) return;
  if (!varreRodando) {
    if (agora - tVarreTenta >= 250) {
      tVarreTenta = agora;
#if defined(ESP32)
      int n = WiFi.scanNetworks(true, false, false, 200);  // assíncrona, até 200 ms por canal
#else
      int n = WiFi.scanNetworks(true);
#endif
      varreRodando = n != WIFI_SCAN_FAILED;
    }
  } else {
    int n = WiFi.scanComplete();
    if (n >= 0) {
      redesResponde(n);
      redesFim(agora);
      return;
    }
    if (n == WIFI_SCAN_FAILED) varreRodando = false;  // tenta de novo até o prazo
  }
  if (agora - tVarre >= REDES_PRAZO_MS) {
    responde("redes", "ocupada");
    redesFim(agora);
  }
}

// ---------------------------------------------------------------- comandos
static void reiniciaJa(uint32_t agora) {  // a resposta sai, 150 ms depois a placa reinicia (sem parar o laço)
  Serial.flush();
  reiniciando = true;
  tReinicia = agora + 150;
}

// De uma linha que não é JSON válido, o nome do comando, se der para ler (só letras, números, - e _).
static void cmdDaLinha(const char *texto, char *out, size_t cap) {
  out[0] = 0;
  const char *p = strstr(texto, "\"cmd\"");
  if (!p) return;
  p += 5;
  while (*p == ' ' || *p == ':') p++;
  if (*p++ != '"') return;
  size_t n = 0;
  while (n + 1 < cap && ((*p >= 'a' && *p <= 'z') || (*p >= '0' && *p <= '9') || *p == '-' || *p == '_')) out[n++] = *p++;
  out[n] = 0;
}

// Valida tudo antes de gravar; em erro diz só qual campo, nunca o valor.
static void config(JsonDocument &d, uint32_t agora) {
  Config n;
  memset(&n, 0, sizeof(n));
  JsonVariant vs = d["ssid"], vp = d["senha"], vf = d["funcao"], vc = d["chave"], vo = d["porta"];
  const char *ssid = vs.is<const char *>() ? vs.as<const char *>() : nullptr;
  if (!ssid || strlen(ssid) < 1 || strlen(ssid) > 32) return responde("config", "ssid");
  const char *senha = vp.isNull() ? "" : vp.is<const char *>() ? vp.as<const char *>() : nullptr;
  if (!senha || (senha[0] && (strlen(senha) < 8 || strlen(senha) > 63))) return responde("config", "senha");
  const char *funcao = vf.isNull() ? "vazia" : vf.is<const char *>() ? vf.as<const char *>() : nullptr;
  if (!achaRole(funcao)) return responde("config", "funcao");
  if (!vc.is<const char *>() || !deHex16(vc.as<const char *>(), n.chave)) return responde("config", "chave");
  long porta = vo.isNull() ? PORTA_PADRAO : vo.is<long>() ? vo.as<long>() : 0;
  if (porta < 1 || porta > 65535) return responde("config", "porta");
  strlcpy(n.ssid, ssid, sizeof n.ssid);
  strlcpy(n.senha, senha, sizeof n.senha);
  strlcpy(n.funcao, funcao, sizeof n.funcao);
  n.porta = (uint16_t)porta;
  if (!cfgSalva(n)) return responde("config", "gravacao");
  responde("config");
  reiniciaJa(agora);
}

static void trata(const char *texto, uint32_t agora) {
  JsonDocument d;
  if (deserializeJson(d, texto) || !d.is<JsonObject>()) {
    char cmd[16];
    cmdDaLinha(texto, cmd, sizeof cmd);
    return responde(cmd, "json");
  }
  const char *cmd = d["cmd"] | "";
  if (!strcmp(cmd, "hello")) {
    hello();
  } else if (!strcmp(cmd, "config")) {
    config(d, agora);
  } else if (!strcmp(cmd, "autoteste")) {
    char sig[17];
    autoteste(sig);
    JsonDocument r;
    r["ok"] = true;
    r["cmd"] = "autoteste";
    r["sig"] = (const char *)sig;
    solta(r);
  } else if (!strcmp(cmd, "redes")) {
    redesComeca(agora);
  } else if (!strcmp(cmd, "piscar")) {
    long s = d["s"] | 5L;
    piscando = true;
    piscaAte = agora + (uint32_t)constrain(s, 1L, 30L) * 1000UL;
    responde("piscar");
  } else if (!strcmp(cmd, "apagar")) {
    if (!cfgApaga()) return responde("apagar", "gravacao");
    responde("apagar");
    reiniciaJa(agora);
  } else if (!strcmp(cmd, "reiniciar")) {
    responde("reiniciar");
    reiniciaJa(agora);
  } else {
    char eco[25];
    strlcpy(eco, cmd, sizeof eco);
    responde(eco, "comando desconhecido");
  }
}

static void leSerial(uint32_t agora) {
  while (Serial.available() && !reiniciando) {
    char c = (char)Serial.read();
    if (c != '\n') {
      if (nLinha < sizeof(linha) - 1) linha[nLinha++] = c;
      else linhaEstourou = true;
      continue;
    }
    while (nLinha && linha[nLinha - 1] == '\r') nLinha--;
    linha[nLinha] = 0;
    if (linha[0] == '{') {
      if (linhaEstourou) {  // linha maior que o buffer: descartada, mas quem mandou fica sabendo
        char cmd[16];
        cmdDaLinha(linha, cmd, sizeof cmd);
        responde(cmd, "json");
      } else {
        trata(linha, agora);
      }
    }
    memset(linha, 0, sizeof linha);  // a linha do config tem a senha: não fica na memória
    nLinha = 0;
    linhaEstourou = false;
  }
}

// ---------------------------------------------------------------- batimento
static void batimento(uint32_t agora) {
  char buf[360];
  int n = cabecalho(buf, sizeof buf, FW, idPlaca, role->nome, agora / 1000UL, boot, ++seq, (int)WiFi.RSSI());
  if (!n) return;
  n += role->campos(buf + n, sizeof buf - n);
  n = fecha(buf, n, sizeof buf, cfg.chave);
  if (!n) return;
  IPAddress todos((uint32_t)WiFi.localIP() | ~(uint32_t)WiFi.subnetMask());
  udp.beginPacket(todos, cfg.porta);
  udp.write((const uint8_t *)buf, n);
  udp.endPacket();
}

// ---------------------------------------------------------------- LED
// Prioridade: piscar > a função > o Wi-Fi. No ESP8266 (um LED só, aceso em LOW) vale aceso/apagado.
static void ledPasso(uint32_t agora) {
  uint8_t c[3] = {0, 0, 0};
  if (piscando && (int32_t)(agora - piscaAte) >= 0) piscando = false;
  if (piscando) {
#ifdef RGB_BUILTIN
    if ((agora / 100) % 2) c[0] = c[1] = c[2] = 20;  // branco, 5 Hz
#else
    if ((agora / 50) % 2) c[0] = 24;                 // 10 Hz
#endif
  } else if (!role->led(agora, c)) {
    uint32_t f = agora % 2000;
    switch (wifi) {
      case WF_SEM_CONFIG:  // azul, 1 Hz
        if ((agora / 500) % 2) c[2] = 24;
        break;
      case WF_CONECTANDO:  // âmbar, 4 Hz
        if ((agora / 125) % 2) { c[0] = 24; c[1] = 10; }
        break;
      case WF_ERRO:        // vermelho, duas piscadas a cada 2 s
        if (f < 150 || (f >= 300 && f < 450)) c[0] = 24;
        break;
      case WF_OK:          // verde fraco fixo; apaga 50 ms a cada batimento
        if (agora - tBat >= 50) c[1] = 8;
        break;
    }
  }
  static uint8_t antes[3] = {255, 255, 255};  // só escreve no LED quando muda
  if (!memcmp(antes, c, 3)) return;
  memcpy(antes, c, 3);
#ifdef RGB_BUILTIN
  rgbLedWrite(RGB_BUILTIN, c[0], c[1], c[2]);
#else
  digitalWrite(LED_BUILTIN, (c[0] | c[1] | c[2]) ? LOW : HIGH);
#endif
}

// ---------------------------------------------------------------- setup e laço
void setup() {
  Serial.setRxBufferSize(1024);  // a linha do config passa dos 256 bytes do buffer padrão
#if defined(ESP32)
  Serial.setTxBufferSize(1024);  // a lista de redes sai sem segurar o laço
#endif
  Serial.begin(115200);
#ifndef RGB_BUILTIN
  pinMode(LED_BUILTIN, OUTPUT);
  digitalWrite(LED_BUILTIN, HIGH);
#endif
  fazId();
  cfgInicia();
  boot = contaBoot();
  if (temCfg) {
    const Role *r = achaRole(cfg.funcao);
    if (r) role = r;
  }

  char nome[16];
  snprintf(nome, sizeof nome, "bip-%s", idPlaca + 6);
  WiFi.persistent(false);  // a rede fica só na nossa Config, não na área do SDK
#if defined(ESP32)
  WiFi.setHostname(nome);
  WiFi.mode(WIFI_STA);
  WiFi.onEvent(aoCair, ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
#else
  WiFi.mode(WIFI_STA);
  WiFi.hostname(nome);
  aoCair = WiFi.onStationModeDisconnected([](const WiFiEventStationModeDisconnected &e) { anotaMotivo((uint8_t)e.reason); });
#endif
  WiFi.setAutoReconnect(true);
  role->inicia();

  Serial.write('\n');  // o hello começa numa linha limpa, depois do que o boot imprimiu
  hello();
  uint32_t agora = millis();
  if (temCfg) {
    wifiConectando(agora);
    wifiTenta(agora);
  } else {
    larga();  // sem configuração a placa fica parada (rede antiga guardada pelo SDK não vale)
  }
}

void loop() {
  uint32_t agora = millis();
  leSerial(agora);
  if (reiniciando) {
    if ((int32_t)(agora - tReinicia) >= 0) ESP.restart();
    return;
  }
  role->passo(agora);
  wifiPasso(agora);
  redesPasso(agora);
  if (wifi == WF_OK && agora - tBat >= BATIMENTO_MS) {
    tBat = agora;
    batimento(agora);
  }
  if (agora - tEstado >= ESTADO_MS) {
    tEstado = agora;
    linhaEstado(agora);
  }
  ledPasso(agora);
}
