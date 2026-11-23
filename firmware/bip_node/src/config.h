// bip-node: o que a placa guarda. A Config (rede, função, chave) fica na EEPROM com CRC; o contador de boot fica
// fora dela (Preferences no ESP32, um arquivo LittleFS no ESP8266), para um boot nunca arriscar a Config.
// Regravar o firmware não apaga nenhum dos dois; `apagar` zera só a Config.
#pragma once

#include <Arduino.h>
#include <EEPROM.h>
#if defined(ESP32)
#include <Preferences.h>
#else
#include <LittleFS.h>
#endif

static const uint32_t CFG_MAGIC = 0x42495031;  // "BIP1"
static const uint8_t CFG_VER = 1;
static const uint16_t PORTA_PADRAO = 8268;     // = ROBO_BOARDS_PORT no Bip

struct Config {              // 198 bytes
  uint32_t magic;            // CFG_MAGIC
  uint8_t ver;               // CFG_VER
  char ssid[33];
  char senha[64];            // "" = rede aberta
  char funcao[13];           // nome de uma função de roles.h: "vazia" | "gas"
  uint8_t chave[16];         // segredo desta placa (assina o batimento)
  uint16_t porta;            // UDP do batimento
  uint8_t livre[61];         // campo novo no futuro sai daqui; zero tem de ser um padrão aceitável
  uint32_t crc;              // CRC32 de tudo antes
} __attribute__((packed));
static_assert(sizeof(Config) == 198, "a Config gravada nas placas tem 198 bytes");

static Config cfg;           // zerada enquanto não há configuração válida
static bool temCfg = false;

static uint32_t crc32b(const uint8_t *p, size_t n) {
  uint32_t c = 0xFFFFFFFF;
  while (n--) {
    c ^= *p++;
    for (int i = 0; i < 8; i++) c = (c >> 1) ^ (0xEDB88320 & -(c & 1));
  }
  return ~c;
}

static bool cfgValida(const Config &c) {
  return c.magic == CFG_MAGIC && c.ver == CFG_VER && c.crc == crc32b((const uint8_t *)&c, sizeof(Config) - 4);
}

static void cfgInicia() {
  EEPROM.begin(sizeof(Config));
  EEPROM.get(0, cfg);
  temCfg = cfgValida(cfg);
  if (!temCfg) memset(&cfg, 0, sizeof(cfg));
}

// Grava, fecha a EEPROM e lê de novo da flash: só vale se o que voltou é o que foi.
static bool cfgGrava(const Config &n) {
  EEPROM.put(0, n);
  if (!EEPROM.commit()) return false;
  EEPROM.end();
  EEPROM.begin(sizeof(Config));
  Config lida;
  EEPROM.get(0, lida);
  return memcmp(&lida, &n, sizeof(Config)) == 0;
}

static bool cfgSalva(Config &n) {
  n.magic = CFG_MAGIC;
  n.ver = CFG_VER;
  n.crc = crc32b((const uint8_t *)&n, sizeof(Config) - 4);
  return cfgGrava(n);
}

static bool cfgApaga() {
  Config zero;
  memset(&zero, 0, sizeof(zero));
  return cfgGrava(zero);
}

// Contador de boot: sobe 1 a cada vez que a placa liga e nunca volta (o Bip recusa pacote de boot antigo).
// Devolve 0 se não deu para ler nem gravar.
static uint32_t contaBoot() {
  uint32_t n = 0;
#if defined(ESP32)
  Preferences p;
  if (!p.begin("bipb", false)) return 0;
  n = p.getUInt("boot", 0) + 1;
  p.putUInt("boot", n);
  p.end();
#else
  if (!LittleFS.begin()) return 0;  // na primeira vez formata a área de arquivos: pode levar alguns segundos
  const char *nomes[] = {"/boot", "/boot.tmp"};
  for (const char *nome : nomes) {  // o .tmp só sobra se a energia caiu entre gravar e renomear
    File f = LittleFS.open(nome, "r");
    uint32_t v = 0;
    if (f && f.size() == 4 && f.read((uint8_t *)&v, 4) == 4 && v > n) n = v;
    if (f) f.close();
  }
  n++;
  File t = LittleFS.open("/boot.tmp", "w");
  if (t) {
    bool ok = t.write((const uint8_t *)&n, 4) == 4;
    t.close();
    if (ok) LittleFS.rename("/boot.tmp", "/boot");  // troca de uma vez: ou vale o antigo, ou o novo
  }
  LittleFS.end();
#endif
  return n;
}
