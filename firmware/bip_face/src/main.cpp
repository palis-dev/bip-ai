// bip-face: o rosto do Bip numa tela redonda GC9A01 (240x240) com ESP32-S3.
//
// É o corpo do Bip. O cérebro (no Mac) diz o que ele sente e o que está fazendo; o rosto desenha sozinho, a ~40 fps:
// piscar, olhar em volta, olhar para quem a câmera vê, a boca acompanhando a voz, o anel de estado na borda.
// Sem o cérebro por perto, ele vive sozinho (como o rostinho): faz caretas, fica com sono e dorme.
//
// Protocolo: JSON, uma mensagem por linha, pela USB (115200). O lado do cérebro é brain/body/face.py.
//   cérebro → rosto  {"cmd":"face","expr":"feliz","intensity":0.7}   expressão de fundo (a emoção do Bip)
//                    {"cmd":"mode","mode":"listening"}                idle | listening | thinking | speaking
//                    {"cmd":"talk","on":true,"level":0.6}             fala; level 0..1 = volume medido (sem level, a boca fala sozinha)
//                    {"cmd":"look","yaw":-15,"pitch":5}               olhar para alguém (graus, como a cabeça do corpo)
//                    {"cmd":"react","expr":"riso","ms":1500}          reação rápida por cima da expressão
//                    {"cmd":"sleep","on":true}                        dormir / acordar
//                    {"cmd":"ping","seen":true}                       batimento (1×/s); seen = tem alguém na frente da câmera
//                    {"cmd":"hello"}                                  pede o hello de novo
//   rosto → cérebro  {"ev":"hello","fw":"bip-face/1.0",...}  {"ev":"pong",...}  {"ev":"toque","kind":"clique|duplo|segurar"}
//
// Pinos da placa "JXL-ESP32S3-SPI" (SKU 6WLE8), os mesmos do rostinho (palis-site/rostinho):
//   tela  SPI3: SCLK 3, MOSI 10, CS 2, DC 18; luz 42; reset em 21 ou 40 (pulsa os dois). Única entrada: o botão BOOT (GPIO0).
//
// Teclas soltas no monitor serial (debug): ? estado; n h r l u s a z w d (neutro feliz riso love surpreso triste irritado dormir piscadinha tonto)

#include <Arduino.h>
#include <ArduinoJson.h>
#include <LovyanGFX.hpp>

static const char *FW = "bip-face/1.0";
static const int PIN_RST_A = 21, PIN_RST_B = 40;
static const int PIN_BL = 42;
static const int PIN_BOOT = 0;

class LGFX : public lgfx::LGFX_Device {
  lgfx::Panel_GC9A01 _panel;
  lgfx::Bus_SPI _bus;

 public:
  LGFX() {
    auto b = _bus.config();
    b.spi_host = SPI3_HOST;
    b.spi_mode = 0;
    b.freq_write = 40000000;
    b.freq_read = 16000000;
    b.spi_3wire = true;
    b.use_lock = true;
    b.dma_channel = SPI_DMA_CH_AUTO;
    b.pin_sclk = 3;
    b.pin_mosi = 10;
    b.pin_miso = -1;
    b.pin_dc = 18;
    _bus.config(b);
    _panel.setBus(&_bus);

    auto p = _panel.config();
    p.pin_cs = 2;
    p.pin_rst = -1;  // reset feito à mão nos dois pinos possíveis
    p.pin_busy = -1;
    p.panel_width = 240;
    p.panel_height = 240;
    p.invert = true;
    p.rgb_order = false;
    p.bus_shared = false;
    _panel.config(p);
    setPanel(&_panel);
  }
};

static LGFX lcd;
static LGFX_Sprite canvas(&lcd);

// ---------------------------------------------------------------- expressões
// As do Bip (brain/body/poses.py: EMOTION_POSES) + as do rosto (riso, love, dormindo, piscadinha, tonto).

enum Expr {
  NEUTRO, FELIZ, RISO, LOVE, SURPRESO, TRISTE, IRRITADO, SONO, DORMINDO, PISCADINHA, TONTO,
  CARINHOSO, CURIOSO, PENSATIVO, OUVINDO, CONFUSO, ENVERGONHADO, ANIMADO, IRONICO, N_EXPR
};
static const char *EXPR_NOME[N_EXPR] = {
    "neutro",    "feliz",   "riso",      "love",    "surpreso", "triste",       "irritado", "sono",    "dormindo", "piscadinha",
    "tonto",     "carinhoso", "curioso", "pensativo", "ouvindo", "confuso", "envergonhado", "animado", "ironico"};

// Todos os campos são float para a transição ser uma interpolação campo a campo.
struct Face {
  float eyeW, eyeH, eyeR, spacing;
  float lidTop, lidAngle, lidBot;  // pálpebra de cima (fração), inclinação (+ bravo, − triste), bochecha (sorriso nos olhos)
  float mouthCurve, mouthOpen, mouthW;
  float blush, heart, spiral, wink;
  float asym, gx, gy, skew;  // olho esquerdo menor, olhar desviado (−1..1), boca torta
  float cr, cg, cb;          // cor dos olhos e da boca (âmbar do Bip)
};
static const int NF = sizeof(Face) / sizeof(float);

static const Face FACES[N_EXPR] = {
    //  W   H   R   esp  lidT  lidA   lidB  curva  abre  boca blush hrt spr wnk  asym  gx    gy    skew   cor
    {50, 64, 18, 46, 0.00, 0.00, 0.00, 0.35, 0.00, 30, 0.30, 0, 0, 0, 0.00, 0.00, 0.00, 0.0, 245, 196, 81},   // NEUTRO
    {54, 60, 20, 46, 0.00, 0.00, 0.50, 1.00, 0.15, 36, 0.90, 0, 0, 0, 0.00, 0.00, 0.00, 0.0, 255, 205, 90},   // FELIZ
    {56, 56, 20, 46, 0.00, 0.00, 0.62, 1.00, 0.90, 42, 1.00, 0, 0, 0, 0.00, 0.00, 0.00, 0.0, 255, 212, 100},  // RISO
    {54, 60, 20, 46, 0.00, 0.00, 0.00, 0.80, 0.25, 34, 1.00, 1, 0, 0, 0.00, 0.00, 0.00, 0.0, 255, 95, 155},   // LOVE
    {58, 72, 29, 48, 0.00, 0.00, 0.00, 0.00, 0.75, 18, 0.15, 0, 0, 0, 0.00, 0.00, 0.00, 0.0, 255, 215, 120},  // SURPRESO
    {48, 56, 18, 46, 0.12, -0.45, 0.00, -0.80, 0.00, 26, 0.00, 0, 0, 0, 0.00, 0.00, 0.25, 0.0, 140, 175, 240},  // TRISTE
    {54, 50, 14, 46, 0.20, 0.40, 0.00, -0.45, 0.05, 26, 0.00, 0, 0, 0, 0.00, 0.00, 0.00, 0.0, 255, 140, 70},   // IRRITADO
    {52, 62, 18, 46, 0.58, -0.10, 0.00, 0.10, 0.20, 20, 0.20, 0, 0, 0, 0.00, 0.00, 0.25, 0.0, 215, 170, 70},   // SONO
    {50, 6, 3, 46, 0.00, 0.00, 0.00, 0.00, 0.25, 14, 0.15, 0, 0, 0, 0.00, 0.00, 0.00, 0.0, 190, 150, 60},      // DORMINDO
    {54, 60, 20, 46, 0.00, 0.00, 0.40, 1.00, 0.10, 34, 0.90, 0, 0, 1, 0.00, 0.00, 0.00, 0.0, 255, 205, 90},    // PISCADINHA
    {50, 60, 18, 46, 0.00, 0.00, 0.00, -0.20, 0.35, 24, 0.10, 0, 1, 0, 0.00, 0.00, 0.00, 0.0, 230, 200, 255},  // TONTO
    {54, 58, 20, 46, 0.00, 0.00, 0.55, 0.85, 0.00, 30, 1.00, 0, 0, 0, 0.00, 0.00, 0.10, 0.0, 255, 175, 120},   // CARINHOSO
    {52, 66, 20, 46, 0.00, 0.00, 0.00, 0.25, 0.25, 18, 0.20, 0, 0, 0, 0.25, 0.15, -0.10, 0.0, 250, 202, 92},   // CURIOSO
    {50, 60, 18, 46, 0.28, -0.08, 0.00, 0.05, 0.00, 22, 0.10, 0, 0, 0, 0.00, 0.50, -0.45, 0.4, 235, 190, 90},  // PENSATIVO
    {52, 68, 20, 46, 0.00, 0.00, 0.00, 0.45, 0.08, 26, 0.35, 0, 0, 0, 0.00, 0.00, 0.00, 0.0, 250, 202, 92},    // OUVINDO
    {50, 64, 18, 46, 0.00, 0.00, 0.00, 0.00, 0.15, 22, 0.10, 0, 0, 0, 0.50, 0.40, -0.30, 0.7, 245, 196, 81},   // CONFUSO
    {50, 52, 18, 46, 0.15, -0.10, 0.00, 0.30, 0.00, 20, 1.00, 0, 0, 0, 0.00, 0.35, 0.40, 0.0, 245, 180, 110},  // ENVERGONHADO
    {58, 70, 26, 46, 0.00, 0.00, 0.00, 1.00, 0.50, 40, 0.80, 0, 0, 0, 0.00, 0.00, 0.00, 0.0, 255, 215, 100},   // ANIMADO
    {50, 58, 18, 46, 0.22, 0.00, 0.00, 0.35, 0.00, 26, 0.10, 0, 0, 0, 0.35, 0.35, -0.20, 0.8, 245, 196, 81},   // IRONICO
};

static Expr exprFromName(const char *s) {
  if (!s) return N_EXPR;
  for (int i = 0; i < N_EXPR; i++)
    if (!strcmp(s, EXPR_NOME[i])) return (Expr)i;
  if (!strcmp(s, "bravo")) return IRRITADO;
  if (!strcmp(s, "apaixonado")) return LOVE;
  return N_EXPR;
}

enum Mode { IDLE, LISTENING, THINKING, SPEAKING, N_MODE };
static const char *MODE_NOME[N_MODE] = {"idle", "listening", "thinking", "speaking"};

static Face cur = FACES[NEUTRO];

static const uint16_t BG = lgfx::color565(8, 10, 20);
static const uint8_t BG_R = 8, BG_G = 10, BG_B = 20;

static inline float clampf(float v, float lo, float hi) { return v < lo ? lo : (v > hi ? hi : v); }
static inline uint16_t mix(uint8_t r, uint8_t g, uint8_t b, float a) {  // mistura com o fundo
  a = clampf(a, 0, 1);
  return lgfx::color565(BG_R + (r - BG_R) * a, BG_G + (g - BG_G) * a, BG_B + (b - BG_B) * a);
}

// ---------------------------------------------------------------- estado

static Expr expr = NEUTRO, pendExpr = N_EXPR;
static uint32_t reactUntil = 0, pendDur = 0;
static uint32_t lastInteract = 0, nextIdle = 0, nextLook = 0, nextBlink = 0, blinkStart = 0;
static bool blinkDouble = false;
static float lookX = 0, lookY = 0, lookTX = 0, lookTY = 0;
static float tSec = 0;
static int backlight = 255, backlightT = 255;

static int sleepLevel = 0;        // 0 acordado, 1 com sono, 2 dormindo
static bool sleepForced = false;  // o cérebro mandou dormir: só acorda quando ele mandar, ou com o botão, ou se falar

// o cérebro
static uint32_t hostAt = 0;  // última mensagem
static bool wasLinked = false;
static Expr hostExpr = NEUTRO;
static float hostIntensity = 0.6f;
static Mode mode = IDLE;
static bool talkOn = false;
static float talkLevel = 0, talk = 0;
static uint32_t talkAt = 0, talkLevelAt = 0;
static float hostLookX = 0, hostLookY = 0;
static bool hostLooking = false, hostSeen = false;
static uint32_t hostLookAt = 0;
static float modeK[N_MODE] = {1, 0, 0, 0};  // mistura suave entre os modos
static float ringR = BG_R, ringG = BG_G, ringB = BG_B, ringA = 0;

static bool linked() { return hostAt && millis() - hostAt < 4000; }

static void setBacklight(int v) { analogWrite(PIN_BL, v); }

static void react(Expr e, uint32_t ms, Expr then = N_EXPR, uint32_t thenMs = 0) {
  expr = e;
  reactUntil = millis() + ms;
  pendExpr = then;
  pendDur = thenMs;
}

static void sendEvent(const char *ev, const char *kind = nullptr) {
  if (kind) Serial.printf("{\"ev\":\"%s\",\"kind\":\"%s\"}\n", ev, kind);
  else Serial.printf("{\"ev\":\"%s\"}\n", ev);
}

static void sendHello() {
  Serial.printf("{\"ev\":\"hello\",\"fw\":\"%s\",\"w\":240,\"h\":240,\"exprs\":%d}\n", FW, (int)N_EXPR);
}

static void sendState(const char *ev) {
  Serial.printf("{\"ev\":\"%s\",\"expr\":\"%s\",\"base\":\"%s\",\"mode\":\"%s\",\"sleep\":%d,\"linked\":%s,\"up_s\":%lu}\n", ev,
                EXPR_NOME[expr], EXPR_NOME[hostExpr], MODE_NOME[mode], sleepLevel, linked() ? "true" : "false",
                (unsigned long)(millis() / 1000));
}

static Expr baseExpr() {
  if (sleepLevel == 2) return DORMINDO;
  if (sleepLevel == 1) return SONO;
  return linked() ? hostExpr : NEUTRO;
}

static void wakeUp() {
  bool dormia = sleepLevel == 2;
  sleepLevel = 0;
  sleepForced = false;
  if (dormia) react(SURPRESO, 900, FELIZ, 1600);
  else react(FELIZ, 1200);
}

// Qualquer interação acorda o rosto (menos o sono que o cérebro mandou). Retorna true se ele estava dormindo.
static bool interact(bool strong = false) {
  uint32_t now = millis();
  lastInteract = now;
  nextIdle = now + random(9000, 18000);
  if (sleepLevel > 0 && (!sleepForced || strong)) {
    wakeUp();
    return true;
  }
  return false;
}

// ---------------------------------------------------------------- botão BOOT
// clique = feliz/riso, duplo = apaixonado, segurar = carinho. O cérebro fica sabendo (o clique espera 450 ms para não virar duplo).

static uint32_t btnDown = 0, btnLastClick = 0, clickPending = 0;
static bool btnPrev = false, btnLong = false;

static void readButton() {
  bool down = digitalRead(PIN_BOOT) == LOW;
  uint32_t now = millis();
  if (down && !btnPrev) {
    btnDown = now;
    btnLong = false;
  } else if (down && !btnLong && now - btnDown > 900) {
    btnLong = true;
    clickPending = 0;
    interact(true);
    react(LOVE, 2500);
    sendEvent("toque", "segurar");
  } else if (down && btnLong) {
    reactUntil = now + 1200;  // continua apaixonado enquanto recebe carinho
    lastInteract = now;
  } else if (!down && btnPrev && !btnLong && now - btnDown > 30) {
    bool acordou = interact(true);
    if (now - btnLastClick < 450) {
      clickPending = 0;
      react(LOVE, 2800);
      sendEvent("toque", "duplo");
    } else {
      if (!acordou) react(random(3) ? FELIZ : RISO, 1800);
      clickPending = now;
    }
    btnLastClick = now;
  }
  if (clickPending && now - clickPending > 450) {
    clickPending = 0;
    sendEvent("toque", "clique");
  }
  btnPrev = down;
}

// ---------------------------------------------------------------- serial: o cérebro

static void handleJson(const char *line) {
  JsonDocument doc;
  if (deserializeJson(doc, line)) return;
  const char *cmd = doc["cmd"] | "";
  uint32_t now = millis();
  hostAt = now;

  if (!strcmp(cmd, "ping")) {
    hostSeen = doc["seen"] | false;
    if (hostSeen) interact();  // tem alguém na frente da câmera: não dorme
    sendState("pong");
  } else if (!strcmp(cmd, "hello")) {
    sendHello();
  } else if (!strcmp(cmd, "face")) {
    Expr e = exprFromName(doc["expr"] | "");
    if (e == N_EXPR) return;
    hostIntensity = clampf(doc["intensity"] | 0.6f, 0, 1);
    if (e == DORMINDO) e = SONO;  // dormir de verdade é com {"cmd":"sleep"}
    if (e != hostExpr) interact();
    hostExpr = e;
    if (reactUntil && pendExpr == N_EXPR && expr != LOVE) reactUntil = now;  // a emoção nova aparece já
  } else if (!strcmp(cmd, "mode")) {
    const char *m = doc["mode"] | "idle";
    for (int i = 0; i < N_MODE; i++)
      if (!strcmp(m, MODE_NOME[i])) mode = (Mode)i;
    if (mode != IDLE) interact(mode == SPEAKING);
  } else if (!strcmp(cmd, "talk")) {
    talkOn = doc["on"] | false;
    talkAt = now;
    if (!doc["level"].isNull()) {
      talkLevel = clampf(doc["level"] | 0.0f, 0, 1);
      talkLevelAt = now;
    }
    if (talkOn) interact(true);
  } else if (!strcmp(cmd, "look")) {
    float yaw = doc["yaw"] | 0.0f, pitch = doc["pitch"] | 0.0f;
    hostLooking = fabsf(yaw) > 0.5f || fabsf(pitch) > 0.5f;
    hostLookX = clampf(yaw / 38.0f, -1, 1) * 0.8f;  // mesmo mapeamento do rosto do app (web/static/home/app.js)
    hostLookY = clampf(-pitch / 24.0f, -1, 1) * 0.6f;
    hostLookAt = now;
    if (hostLooking) interact();
  } else if (!strcmp(cmd, "react")) {
    Expr e = exprFromName(doc["expr"] | "");
    if (e == N_EXPR) return;
    interact();
    react(e, clampf(doc["ms"] | 1500, 200, 8000));
  } else if (!strcmp(cmd, "sleep")) {
    if (doc["on"] | false) {
      sleepLevel = 2;
      sleepForced = true;
      reactUntil = 0;
    } else if (sleepLevel > 0) {
      wakeUp();
      lastInteract = now;
    }
  }
}

static void legacyKey(char c) {
  if (c == '?') {
    sendState("estado");
    return;
  }
  const char *keys = "nhrlusazwd";
  static const Expr map[] = {NEUTRO, FELIZ, RISO, LOVE, SURPRESO, TRISTE, IRRITADO, DORMINDO, PISCADINHA, TONTO};
  const char *p = strchr(keys, c);
  if (!p || !c) return;
  Expr e = map[p - keys];
  if (e == DORMINDO) {
    sleepLevel = 2;
    reactUntil = 0;
    lastInteract = millis() - 600000;
  } else {
    interact(true);
    react(e, 3000);
  }
}

static char lineBuf[640];
static size_t lineLen = 0;

static void readSerial() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      if (lineLen) {
        lineBuf[lineLen] = 0;
        handleJson(lineBuf);
      }
      lineLen = 0;
      continue;
    }
    if (lineLen == 0 && c != '{') {  // tecla solta (monitor serial)
      legacyKey(c);
      continue;
    }
    if (lineLen < sizeof(lineBuf) - 1) lineBuf[lineLen++] = c;
    else lineLen = 0;  // linha comprida demais: descarta
  }
}

// ---------------------------------------------------------------- comportamento

static void behave() {
  uint32_t now = millis();
  bool lk = linked();

  if (lk != wasLinked) {
    wasLinked = lk;
    if (lk) {  // o cérebro chegou: "oi!"
      interact(true);
      react(SURPRESO, 600, FELIZ, 1400);
    } else {  // o cérebro sumiu: volta a viver sozinho
      mode = IDLE;
      talkOn = false;
      hostLooking = false;
      hostSeen = false;
      hostExpr = NEUTRO;
      if (sleepForced) {
        sleepForced = false;
        sleepLevel = 1;
      }
    }
  }
  if (talkOn && now - talkAt > 3000) talkOn = false;  // o cérebro parou de mandar no meio da fala
  if (hostLooking && !hostSeen && now - hostLookAt > 4000) hostLooking = false;

  if (reactUntil && now > reactUntil) {
    if (pendExpr != N_EXPR) react(pendExpr, pendDur);
    else reactUntil = 0;
  }

  // sono por falta de companhia (com o cérebro ligado, demora mais e nunca no meio de uma conversa)
  uint32_t parado = now - lastInteract;
  uint32_t sonoMs = lk ? 180000 : 90000, dormeMs = lk ? 240000 : 120000;
  bool ocupado = mode != IDLE || talkOn || hostSeen;
  if (ocupado) lastInteract = now;
  if (!reactUntil && !ocupado) {
    if (parado > dormeMs && sleepLevel < 2) {
      sleepLevel = 2;
      Serial.println("[bip] dormindo");
    } else if (parado > sonoMs && sleepLevel == 0) {
      sleepLevel = 1;
      Serial.println("[bip] com sono");
    }
  }
  if (!reactUntil) expr = baseExpr();
  backlightT = sleepLevel == 2 ? 40 : 255;

  // caretas sozinho (só quando vive sozinho; com o cérebro, quem decide a emoção é ele)
  if (!lk && !reactUntil && sleepLevel == 0 && now > nextIdle) {
    static const Expr idle[] = {FELIZ, FELIZ, PISCADINHA, SURPRESO, LOVE, RISO, CURIOSO, TRISTE};
    Expr e = idle[random(sizeof(idle) / sizeof(idle[0]))];
    react(e, e == SURPRESO ? 900 : random(1800, 3200));
    nextIdle = now + random(8000, 17000);
  }

  // olhar: para quem a câmera vê; senão, em volta
  if (hostLooking) {
    lookTX = hostLookX;
    lookTY = hostLookY;
  } else if (now > nextLook) {
    float amp = lk ? 0.6f : 1.0f;
    if (expr == DORMINDO || random(10) < 4) {
      lookTX = 0;
      lookTY = 0;
    } else {
      lookTX = random(-100, 101) / 100.0f * amp;
      lookTY = random(-70, 71) / 100.0f * amp;
    }
    nextLook = now + random(700, 3500);
  }

  // piscar
  if (expr != DORMINDO && now > nextBlink) {
    blinkStart = now;
    blinkDouble = random(5) == 0;
    nextBlink = now + random(1800, 5500);
  }
}

// ---------------------------------------------------------------- desenho

static Face face;  // o rosto deste quadro: `cur` + o modo (ouvindo/pensando)
static float gazeX = 0, gazeY = 0;

static void drawHeart(float x, float y, float s, uint16_t col) {
  canvas.fillSmoothCircle(x - s * 0.5f, y - s * 0.3f, s * 0.56f, col);
  canvas.fillSmoothCircle(x + s * 0.5f, y - s * 0.3f, s * 0.56f, col);
  canvas.fillTriangle(x - s * 1.04f, y - s * 0.12f, x + s * 1.04f, y - s * 0.12f, x, y + s * 1.05f, col);
  canvas.fillSmoothCircle(x - s * 0.62f, y - s * 0.48f, s * 0.16f, lgfx::color565(255, 220, 235));
}

static void drawSparkle(float x, float y, float s, uint16_t col) {
  canvas.fillTriangle(x - s, y, x + s, y, x, y - s * 2.2f, col);
  canvas.fillTriangle(x - s, y, x + s, y, x, y + s * 2.2f, col);
  canvas.fillTriangle(x, y - s, x, y + s, x - s * 2.2f, y, col);
  canvas.fillTriangle(x, y - s, x, y + s, x + s * 2.2f, y, col);
}

static void drawEye(int side, float cx, float cy, float open, uint16_t col) {
  const Face &f = face;
  float special = fmaxf(f.heart, f.spiral);
  float squash = clampf(1 - 2 * special, 0, 1);
  float scale = 1 + 0.08f * gazeX * side;  // o olho do lado para onde olha cresce um pouco
  float w = f.eyeW * scale;
  float h = f.eyeH * scale * open * squash;
  h *= side < 0 ? 1 - 0.35f * f.asym : 1 + 0.12f * f.asym;
  if (side > 0) h *= 1 - 0.88f * f.wink;

  if (f.heart > 0.5f) {
    float s = 25 * (2 * f.heart - 1) * (1 + 0.08f * sinf(tSec * 9));
    drawHeart(cx, cy, s, col);
    return;
  }
  if (f.spiral > 0.5f) {
    float k = 2 * f.spiral - 1;
    for (int i = 0; i < 46; i++) {
      float a = i * 0.34f + tSec * 7 * side;
      float r = (2 + i * 0.55f) * k;
      canvas.fillSmoothCircle(cx + cosf(a) * r, cy + sinf(a) * r, 2.6f, col);
    }
    return;
  }

  h = fmaxf(h, 5);
  float r = fminf(f.eyeR, fminf(w, h) / 2);
  canvas.fillSmoothRoundRect(cx - w / 2, cy - h / 2, w, h, r, col);
  if (h > 30)  // brilhinho
    canvas.fillSmoothCircle(cx - w * 0.2f, cy - h * 0.22f, w * 0.11f, lgfx::color565(255, 248, 225));

  // pálpebra de cima: tudo acima de uma reta inclinada vira fundo
  if (f.lidTop > 0.01f || fabsf(f.lidAngle) > 0.01f) {
    float yTop = cy - h / 2 + f.lidTop * h;
    float x0 = cx - w / 2 - 3, x1 = cx + w / 2 + 3;
    float y0 = yTop + f.lidAngle * (x0 - cx) * -side;
    float y1 = yTop + f.lidAngle * (x1 - cx) * -side;
    float up = cy - h / 2 - 60;
    canvas.fillTriangle(x0, y0, x1, y1, x1, up, BG);
    canvas.fillTriangle(x0, y0, x1, up, x0, up, BG);
  }
  // bochecha: um círculo de fundo por baixo deixa o olho em "^"
  float bot = f.lidBot;
  if (side > 0) bot = fmaxf(bot, f.wink * 0.6f);
  if (bot > 0.01f && h > 8) {
    float R = w * 0.9f;
    canvas.fillSmoothCircle(cx, cy + h / 2 + R - bot * h, R, BG);
  }
}

static void drawMouth(float mx, float my, uint16_t col) {
  const Face &f = face;
  float W = f.mouthW;
  float open = fmaxf(f.mouthOpen, talk * 0.95f);  // falando: a boca abre com o volume da voz
  if (expr == DORMINDO) open *= 0.7f + 0.3f * sinf(tSec * 1.3f);
  if (talk > 0.05f) W += talk * 8;
  float pos = fmaxf(f.mouthCurve, 0);
  const int N = 28;
  float yt[N + 1], yb[N + 1], xs[N + 1];
  for (int i = 0; i <= N; i++) {
    float t = -1 + 2.0f * i / N;
    float c = my + f.mouthCurve * 9 * (1 - t * t) - f.skew * 5 * t;
    float o = open * 12 * sqrtf(fmaxf(0, 1 - t * t));
    xs[i] = mx + t * W / 2;
    yt[i] = c - o * (1 - pos * 0.8f);
    yb[i] = c + o * (1 + pos * 0.6f);
  }
  if (open > 0.04f) {
    uint16_t inner = lgfx::color565(60, 16, 26);
    for (int i = 0; i < N; i++) {
      float x = xs[i], x2 = xs[i + 1];
      canvas.fillTriangle(x, yt[i], x2, yt[i + 1], x2, yb[i + 1], inner);
      canvas.fillTriangle(x, yt[i], x2, yb[i + 1], x, yb[i], inner);
    }
    if (open > 0.35f) {
      float yc = yb[N / 2];
      canvas.fillSmoothCircle(mx, yc - open * 6, W * 0.2f * open, lgfx::color565(255, 110, 130));
    }
  }
  for (int i = 0; i < N; i++) {
    canvas.drawWideLine(xs[i], yt[i], xs[i + 1], yt[i + 1], 2.3f, col);
    if (open > 0.04f) canvas.drawWideLine(xs[i], yb[i], xs[i + 1], yb[i + 1], 2.3f, col);
  }
}

static void drawOverlays(float lx, float ly, float rx, float ry) {
  if (expr == DORMINDO || sleepLevel == 2) {
    canvas.setFont(&fonts::FreeSansBold12pt7b);
    canvas.setTextDatum(middle_center);
    for (int i = 0; i < 3; i++) {
      float ph = fmodf(tSec / 2.6f + i / 3.0f, 1);
      canvas.setTextSize(0.6f + ph * 0.9f);
      canvas.setTextColor(mix(255, 225, 160, sinf(ph * PI)));
      canvas.drawString("z", 160 + ph * 28 + sinf(ph * 6) * 4, 72 - ph * 40);
    }
  }
  if (expr == TRISTE) {
    float ph = fmodf(tSec / 1.7f, 1);
    float x = lx - 12, y = ly + 28 + ph * 55;
    uint16_t c = mix(120, 200, 255, 1 - ph * 0.8f);
    canvas.fillSmoothCircle(x, y, 5, c);
    canvas.fillTriangle(x - 4.8f, y - 1.5f, x + 4.8f, y - 1.5f, x, y - 12, c);
  }
  if (expr == IRRITADO) {  // veinha pulsando
    float s = 1 + 0.15f * sinf(tSec * 10);
    uint16_t c = lgfx::color565(255, 120, 80);
    float x = 178, y = 52;
    for (int k = 0; k < 4; k++) {
      float a = k * PI / 2 + PI / 4;
      canvas.drawWideLine(x + cosf(a) * 4 * s, y + sinf(a) * 4 * s, x + cosf(a) * 11 * s, y + sinf(a) * 11 * s, 2.5f, c);
    }
  }
  if (expr == LOVE || expr == CARINHOSO) {  // coraçõezinhos subindo
    int n = expr == LOVE ? 3 : 2;
    for (int i = 0; i < n; i++) {
      float ph = fmodf(tSec / 2.4f + i / (float)n, 1);
      float x = n == 3 ? 120 + (i - 1) * 70 : 120 + (i ? 62 : -62);
      x += sinf(ph * 8 + i) * 6;
      float y = 205 - ph * 60;
      drawHeart(x, y, 6 + 3 * ph, mix(255, 90, 150, sinf(ph * PI)));
    }
  }
  if (expr == CONFUSO) {  // um "?" balançando
    canvas.setFont(&fonts::FreeSansBold18pt7b);
    canvas.setTextDatum(middle_center);
    canvas.setTextSize(1);
    canvas.setTextColor(mix(255, 225, 150, 0.85f));
    canvas.drawString("?", 182 + sinf(tSec * 2.2f) * 3, 52 + sinf(tSec * 3.1f) * 2);
  }
  if (expr == ANIMADO) {  // brilhinhos
    for (int i = 0; i < 4; i++) {
      float ph = fmodf(tSec / 1.3f + i / 4.0f, 1);
      static const float px[4] = {44, 196, 62, 182}, py[4] = {62, 70, 170, 160};
      drawSparkle(px[i], py[i], 2 + 3 * sinf(ph * PI), mix(255, 235, 170, sinf(ph * PI)));
    }
  }
}

// O anel na borda da tela diz o que o Bip está fazendo (as cores do app): verde-água ouvindo, violeta pensando, âmbar falando.
static void drawRing(float dt) {
  static const uint8_t COL[N_MODE][3] = {{BG_R, BG_G, BG_B}, {111, 227, 193}, {169, 155, 255}, {245, 196, 81}};
  float a = 0;
  if (mode == LISTENING) a = 0.45f + 0.25f * sinf(tSec * 2.9f);
  else if (mode == THINKING) a = 0.22f;
  else if (mode == SPEAKING) a = 0.25f + 0.65f * talk;
  float k = 1 - expf(-dt * 8);
  ringR += (COL[mode][0] - ringR) * k;
  ringG += (COL[mode][1] - ringG) * k;
  ringB += (COL[mode][2] - ringB) * k;
  ringA += (a - ringA) * k;
  if (ringA < 0.02f) return;
  canvas.fillArc(120, 120, 111, 118, 0, 360, mix(ringR, ringG, ringB, ringA));
  canvas.fillArc(120, 120, 105, 111, 0, 360, mix(ringR, ringG, ringB, ringA * 0.25f));
  if (mode == THINKING) {  // um pedaço do anel girando
    float a0 = fmodf(tSec * 240, 360);
    canvas.fillArc(120, 120, 109, 118, a0, a0 + 70, mix(ringR, ringG, ringB, 0.95f));
    canvas.fillArc(120, 120, 109, 118, a0 + 180, a0 + 215, mix(ringR, ringG, ringB, 0.6f));
  }
}

static void render(float dt) {
  // alvo: a expressão atual (a emoção do cérebro, mais ou menos marcada pela intensidade)
  Face tgt = FACES[expr];
  if (linked() && !reactUntil && sleepLevel == 0) {
    float w = 0.55f + 0.45f * hostIntensity;
    float *t = (float *)&tgt;
    const float *n = (const float *)&FACES[NEUTRO];
    for (int i = 0; i < NF; i++) t[i] = n[i] + (t[i] - n[i]) * w;
  }
  float k = 1 - expf(-dt * 11);
  float *c = (float *)&cur;
  const float *t = (const float *)&tgt;
  for (int i = 0; i < NF; i++) c[i] += (t[i] - c[i]) * k;

  // o modo por cima: ouvindo = olhos mais abertos; pensando = pálpebra baixa e olhar para cima
  float km = 1 - expf(-dt * 7);
  for (int i = 0; i < N_MODE; i++) modeK[i] += ((i == mode ? 1.0f : 0.0f) - modeK[i]) * km;
  face = cur;
  float kL = sleepLevel ? 0 : modeK[LISTENING], kT = sleepLevel ? 0 : modeK[THINKING];
  face.eyeH *= 1 + 0.08f * kL;
  face.lidTop *= 1 - kL;
  face.lidTop = fmaxf(face.lidTop, 0.14f * kT);

  float kl = 1 - expf(-dt * 18);
  lookX += (lookTX - lookX) * kl;
  lookY += (lookTY - lookY) * kl;
  gazeX = clampf(lookX + face.gx, -1.2f, 1.2f);
  gazeY = clampf(lookY + face.gy, -1.2f, 1.2f);
  gazeX += (0.5f - gazeX) * kT;
  gazeY += (-0.45f - gazeY) * kT;

  // boca da fala: o volume medido pelo cérebro; sem medida, uma fala de mentirinha
  float lv = 0;
  if (talkOn) {
    uint32_t now = millis();
    if (now - talkLevelAt < 700) lv = talkLevel * (0.85f + 0.15f * sinf(tSec * 23));
    else lv = 0.25f + 0.35f * fabsf(sinf(tSec * 11.3f) * sinf(tSec * 4.7f + 1.3f));
  }
  talk += (lv - talk) * (1 - expf(-dt * (lv > talk ? 30 : 12)));

  // piscada (dupla às vezes)
  float open = 1;
  uint32_t since = millis() - blinkStart;
  const float BLINK = 150;
  if (since < BLINK) open = 1 - sinf(PI * since / BLINK);
  else if (blinkDouble && since > 220 && since < 220 + BLINK) open = 1 - sinf(PI * (since - 220) / BLINK);

  float bob = expr == DORMINDO ? sinf(tSec * 1.3f) * 3 : sinf(tSec * 2.1f) * 1.6f;
  if (expr == RISO) bob = -fabsf(sinf(tSec * 13)) * 4;
  if (talk > 0.05f) bob -= talk * 1.5f;

  canvas.fillScreen(BG);
  drawRing(dt);
  uint16_t col = lgfx::color565(face.cr, face.cg, face.cb);
  float ex = gazeX * 14, ey = gazeY * 10;
  float lx = 120 - face.spacing + ex, rx = 120 + face.spacing + ex, y = 102 + ey + bob;
  drawEye(-1, lx, y, open, col);
  drawEye(+1, rx, y, open, col);

  if (face.blush > 0.02f) {
    uint16_t bc = mix(255, 105, 120, face.blush * 0.7f);
    canvas.fillEllipse(120 - 66 + ex * 0.5f, 146 + ey * 0.4f + bob, 15, 8, bc);
    canvas.fillEllipse(120 + 66 + ex * 0.5f, 146 + ey * 0.4f + bob, 15, 8, bc);
  }
  drawMouth(120 + ex * 0.4f, 160 + ey * 0.4f + bob, col);
  drawOverlays(lx, y, rx, y);

  canvas.pushSprite(0, 0);
}

// ---------------------------------------------------------------- setup / loop

void setup() {
  Serial.begin(115200);
  Serial.setTxTimeoutMs(0);  // sem ninguém lendo a USB, escrever não trava o rosto
  pinMode(PIN_BOOT, INPUT_PULLUP);

  for (int p : {PIN_RST_A, PIN_RST_B}) {
    pinMode(p, OUTPUT);
    digitalWrite(p, LOW);
  }
  delay(20);
  for (int p : {PIN_RST_A, PIN_RST_B}) digitalWrite(p, HIGH);
  delay(120);

  lcd.init();
  lcd.setRotation(0);
  lcd.fillScreen(BG);
  setBacklight(255);

  canvas.setColorDepth(16);
  if (!canvas.createSprite(240, 240)) {
    canvas.setPsram(true);
    canvas.createSprite(240, 240);
  }

  randomSeed(esp_random());
  uint32_t now = millis();
  lastInteract = now;
  nextIdle = now + 6000;
  nextBlink = now + 1500;
  react(SURPRESO, 700, FELIZ, 1800);  // "oi!" ao ligar
  sendHello();
}

void loop() {
  static uint32_t last = millis();
  uint32_t now = millis();
  float dt = (now - last) / 1000.0f;
  last = now;
  tSec += dt;

  readSerial();
  readButton();
  behave();

  if (backlight != backlightT) {
    backlight += backlightT > backlight ? 15 : -5;
    if (abs(backlight - backlightT) < 15) backlight = backlightT;
    setBacklight(backlight);
  }

  render(dt);
  int32_t sobra = 25 - (int32_t)(millis() - now);  // ~40 fps no máximo
  if (sobra > 0) delay(sobra);
}
