// A tela do rosto do Bip no Meshtastic: junta o que a placa sabe (pacotes, nós, mensagens, bateria) e o que o Bip manda
// pela USB (BipLink), e entrega ao desenho (BipFaceCore.h).
//
// Embaixo, à esquerda, quantos nós a placa conhece; à direita, a bateria; no meio, "Bip" quando ele está ligado na placa
// (ou os pontinhos de "pensando"). Enquanto o Bip fala, a linha de baixo mostra a frase, correndo se não couber. Uma
// resposta dele ("Como está a casa?") toma a tela por alguns segundos; o alarme da casa faz a tela piscar.
//
// OLED marca: com o Bip ligado pela USB o Meshtastic deixa a tela acesa para sempre (estado SERIAL, sem tempo para
// apagar). Por isso a tela do rosto se apaga sozinha depois de IDLE_OFF_MS sem nada do Bip (fala, expressão, resposta,
// alarme) nem do botão, e acende de novo no próximo; e o rosto anda alguns pontos de tempos em tempos.
// Todo prazo é "começou em X, dura Y" (now - X < Y, sem sinal): continua certo quando o millis() dá a volta (49,7 dias).

#include "configuration.h"
#if HAS_SCREEN

#include "BipFace.h"
#include "BipFaceCore.h"
#include "NodeDB.h"
#include "PowerStatus.h"
#include "graphics/Screen.h"
#include "graphics/ScreenFonts.h"
#include "graphics/SharedUIDisplay.h"
#include "main.h"
#include <RadioLibInterface.h>
#include <string.h>

namespace graphics
{
namespace BipFace
{

static bipface::Core core;
static uint32_t messages = 0;
static uint32_t lastDraw = 0;

// o que o Bip mandou
static uint32_t bipSeen = 0; // millis() do último comando; 0 = nunca
static bipface::Expr bipExpr = bipface::NEUTRO;
static bipface::BipMode bipMode = bipface::PARADO;
static uint32_t bipTalkAt = 0, bipTalkMs = 0;
static char caption[200] = ""; // a frase que ele está falando
static uint32_t captionAt = 0, captionMs = 0;
static char said[600] = ""; // a resposta que toma a tela ("diz" + "diz2" + "diz3": até 3 pacotes)
static uint32_t saidAt = 0, saidMs = 0; // saidMs cresce quando a resposta não cabe e precisa rolar
constexpr uint8_t MAX_SAID_LINES = 96;
static uint16_t saidLine[MAX_SAID_LINES]; // onde começa cada linha da resposta (quebradas aqui, ver wrapSaid)
static uint8_t saidLines = 0, saidTop = 0; // quantas linhas; a primeira na tela (as de cima já foram lidas)
static bool saidDirty = true;             // a resposta mudou: quebrar as linhas de novo
static uint32_t saidStepAt = 0;
static bool saidOn = false;
static bool alarm = false;
static char alarmText[64] = "";
static uint32_t attentionAt = 0; // a última vez que aconteceu algo que vale olhar (Bip ou botão)
static bool dimmed = false;      // fomos nós que apagamos a tela

constexpr uint32_t SAID_MS = 12000;           // a resposta fica na tela pelo menos esse tempo
constexpr uint32_t DIZ_MORE_MS = 15000;       // o "diz2"/"diz3" só vale logo depois do "diz" da mesma resposta
constexpr uint32_t SAID_FIRST_MS = 3500;      // não coube: a primeira tela fica esse tempo antes de rolar
constexpr uint32_t SAID_STEP_MS = 1800;       // depois sobe uma linha a cada tanto
constexpr uint32_t SAID_LAST_MS = 5000;       // e a última tela fica esse tempo
constexpr uint32_t SAID_MAX_MS = 75000;       // uma resposta de 3 pedaços leva ~25 linhas para rolar
constexpr uint32_t ALARM_MAX_MS = 600000;     // o Bip sumiu no meio do alarme: a tela para de piscar depois disso
constexpr uint32_t IDLE_OFF_MS = 10UL * 60000; // sem nada para olhar por esse tempo, com o Bip ligado: apaga a tela

void noteMessage()
{
    messages++;
}

// Dois "ligados": o Bip está mostrando o rosto nesta placa (bipSeen: qualquer comando, menos o "oi -") e o Bip está
// ligado na placa (bipAlive: qualquer comando, inclusive o "oi -" que ele manda com o espelho do rosto desligado — o
// ouvido e o botão dependem disso, o rosto da placa não).
static uint32_t bipAlive = 0;

bool bipOnline()
{
    return bipSeen != 0 && millis() - bipSeen < ONLINE_MS;
}

bool bipLinked()
{
    return bipAlive != 0 && millis() - bipAlive < ONLINE_MS;
}

static void copyText(char *dst, size_t cap, const char *src)
{
    size_t n = strlen(src);
    if (n >= cap)
        n = cap - 1;
    // não corta uma letra acentuada no meio (UTF-8: os bytes de continuação são 10xxxxxx)
    while (n > 0 && (static_cast<uint8_t>(src[n]) & 0xC0) == 0x80)
        n--;
    memcpy(dst, src, n);
    dst[n] = 0;
}

static bipface::Expr exprNamed(const char *s)
{
    static const char *names[bipface::N_EXPR] = {"neutro", "feliz", "surpreso", "curioso", "sono", "dormindo", "triste", "alerta"};
    for (int i = 0; i < bipface::N_EXPR; i++)
        if (strcmp(s, names[i]) == 0)
            return static_cast<bipface::Expr>(i);
    return bipface::NEUTRO;
}

// Aconteceu algo que vale olhar: acende a tela se fomos nós que a apagamos.
static void attention(uint32_t now)
{
    attentionAt = now;
    if (dimmed && screen) {
        dimmed = false;
        screen->setOn(true);
    }
}

static void showMe()
{
    if (!screen)
        return;
    dimmed = false;
    screen->setOn(true);
    screen->focusBip();
}

static char earLine[48] = ""; // "ouvindo…": a placa está mandando a voz para o Bip

void setEar(const char *line)
{
    copyText(earLine, sizeof(earLine), line ? line : "");
    const uint32_t now = millis();
    if (earLine[0]) {
        saidOn = false; // uma resposta antiga na tela não esconde o "pode falar"
    } else if (saidOn) { // uma resposta chegou enquanto ouvia (ficou guardada): aparece inteira agora
        saidAt = saidStepAt = now, saidMs = SAID_MS, saidTop = 0;
    }
    attention(now);
}

bool visible()
{
    return lastDraw != 0 && millis() - lastDraw < 250;
}

void command(const char *text, size_t len)
{
    char buf[232];
    if (len >= sizeof(buf))
        len = sizeof(buf) - 1;
    memcpy(buf, text, len);
    buf[len] = 0;
    for (size_t i = 0; i < len; i++) // uma linha só
        if (buf[i] == '\n' || buf[i] == '\r' || buf[i] == '\t')
            buf[i] = ' ';
    char *arg = strchr(buf, ' ');
    if (arg)
        *arg++ = 0;
    else
        arg = buf + len;

    const uint32_t now = millis();
    bipAlive = now ? now : 1;
    if (!(strcmp(buf, "oi") == 0 && strcmp(arg, "-") == 0)) // "oi -": ligado, sem o espelho do rosto
        bipSeen = now ? now : 1;
    if (strcmp(buf, "tchau") == 0) { // o Bip vai desligar: a placa volta a ser só dela
        bipSeen = 0, bipAlive = 0, bipMode = bipface::PARADO, bipExpr = bipface::NEUTRO, alarm = false, captionMs = 0, bipTalkMs = 0;
        attention(now);
    } else if (strcmp(buf, "rosto") == 0) {
        bipExpr = exprNamed(arg);
        attention(now);
    } else if (strcmp(buf, "modo") == 0) {
        bipMode = strcmp(arg, "ouvindo") == 0    ? bipface::OUVINDO
                  : strcmp(arg, "pensando") == 0 ? bipface::PENSANDO
                  : strcmp(arg, "falando") == 0  ? bipface::FALANDO
                                                 : bipface::PARADO;
        if (bipMode != bipface::PARADO)
            attention(now);
    } else if (strcmp(buf, "fala") == 0) { // a frase que ele começou a falar: a boca mexe e a legenda corre embaixo
        copyText(caption, sizeof(caption), arg);
        const uint32_t ms = 900 + 70 * strlen(caption); // ~14 letras por segundo
        captionAt = now, captionMs = ms + 2000, bipTalkAt = now, bipTalkMs = ms;
        attention(now);
    } else if (strcmp(buf, "diz") == 0) { // uma resposta para quem está olhando a placa
        copyText(said, sizeof(said), arg);
        saidAt = now, saidMs = SAID_MS, saidTop = 0, saidStepAt = now, saidOn = true, saidDirty = true;
        attention(now);
        showMe();
    } else if ((strcmp(buf, "diz2") == 0 || strcmp(buf, "diz3") == 0) && said[0] && now - saidAt < DIZ_MORE_MS) {
        // o resto de uma resposta longa (vem logo atrás do "diz"): junta, e a rolagem segue até o fim
        const size_t used = strlen(said);
        if (*arg && used + 2 < sizeof(said)) {
            said[used] = ' ';
            copyText(said + used + 1, sizeof(said) - used - 1, arg);
            saidDirty = true;
        }
    } else if (strcmp(buf, "alarme") == 0) {
        const bool was = alarm;
        alarm = *arg != 0;
        copyText(alarmText, sizeof(alarmText), arg);
        if (alarm && !was) {
            attention(now);
            showMe();
        }
    }
    // "oi" (sinal de vida) só renova bipSeen
}

static void pixel(int16_t x, int16_t y, void *ctx)
{
    static_cast<OLEDDisplay *>(ctx)->setPixel(x, y);
}

// Texto na linha de baixo, correndo da direita para a esquerda quando não cabe.
static void drawRunning(OLEDDisplay *display, int16_t x, int16_t y, const char *text, uint32_t elapsed)
{
    const int16_t w = display->getWidth();
    const int16_t tw = display->getStringWidth(text, strlen(text), true);
    display->setTextAlignment(TEXT_ALIGN_LEFT);
    if (tw <= w) {
        display->setTextAlignment(TEXT_ALIGN_CENTER);
        display->drawString(x + w / 2, y, text);
        display->setTextAlignment(TEXT_ALIGN_LEFT);
        return;
    }
    const int16_t gap = 24;
    const int16_t off = elapsed < 700 ? 0 : ((elapsed - 700) / 22) % (tw + gap); // ~45 pontos por segundo
    display->drawString(x - off, y, text);
    if (tw - off < w)
        display->drawString(x - off + tw + gap, y, text);
}

// A resposta em linhas, quebradas aqui e não pela drawStringMaxWidth da biblioteca: ela parte uma palavra mais larga
// que a tela no meio de uma letra acentuada (sai "¿") e deixa a linha seguinte passar da borda. Aqui é sempre letra
// UTF-8 inteira, medida com a fonte de verdade, quebrando no último espaço (ou depois do último hífen/barra) que coube.
static void wrapSaid(OLEDDisplay *display, int16_t W)
{
    saidLines = 0;
    const size_t len = strlen(said);
    size_t i = 0;
    while (saidLines < MAX_SAID_LINES) {
        while (i < len && said[i] == ' ')
            i++;
        if (i >= len)
            break;
        saidLine[saidLines++] = (uint16_t)i;
        size_t j = i, brk = 0;
        while (j < len) {
            size_t k = j + 1; // o fim da letra que começa em j
            while (k < len && (static_cast<uint8_t>(said[k]) & 0xC0) == 0x80)
                k++;
            if (said[j] == ' ') { // o espaço não precisa caber (o fim da linha é aparado): só marca onde quebrar
                brk = j;
                j = k;
                continue;
            }
            if (j > i && display->getStringWidth(said + i, k - i, true) > W)
                break; // a letra j já não cabe nesta linha
            if ((said[j] == '-' || said[j] == '/') && j > i)
                brk = k; // quebra depois do hífen (um hífen sozinho no começo da linha não vira uma linha)
            j = k;
        }
        if (j >= len)
            break; // o resto coube
        i = brk > i ? brk : j;
    }
}

void drawBipFrame(OLEDDisplay *display, OLEDDisplayUiState *state, int16_t x, int16_t y)
{
    const uint32_t now = millis();
    // Voltou para esta tela (ou a tela acendeu) depois de um tempo: alguém está olhando, então acorda.
    if (lastDraw == 0 || now - lastDraw > 1500) {
        core.poke(now);
        attentionAt = now, dimmed = false; // (o botão acendeu a tela)
    }
    lastDraw = now;

    const bool online = bipOnline();
    if (alarm && (bipSeen == 0 || now - bipSeen > ALARM_MAX_MS))
        alarm = false;

    bipface::Inputs in;
    in.nowMs = now;
    in.packets = RadioLibInterface::instance ? RadioLibInterface::instance->rxGood : 0;
    in.messages = messages;
    in.nodes = nodeDB ? nodeDB->getNumMeshNodes() : 0;
    in.battery = (powerStatus && powerStatus->getHasBattery()) ? powerStatus->getBatteryChargePercent() : -1;
    in.usb = powerStatus && powerStatus->getHasUSB();
    in.radioOk = config.lora.region != meshtastic_Config_LoRaConfig_RegionCode_UNSET && config.lora.tx_enabled;
    in.bip = online || earLine[0];
    in.bipExpr = bipExpr;
    in.bipMode = earLine[0] ? bipface::OUVINDO : bipMode; // ouvindo para o Bip: olhos atentos
    in.bipTalkAt = bipTalkAt;
    in.bipTalkMs = bipTalkMs;
    in.alarm = alarm;
    core.update(in);

    const int16_t W = display->getWidth(), H = display->getHeight();
    display->setFont(FONT_SMALL);
    const int16_t textY = y + H - FONT_HEIGHT_SMALL;
    char buf[24];

    // com o Bip ligado e nada acontecendo há muito tempo: apaga a tela (ela acende no próximo comando ou no botão)
    if (online && !alarm && !earLine[0] && now - attentionAt > IDLE_OFF_MS && screen && !dimmed) {
        dimmed = true;
        screen->setOn(false);
        return;
    }

    if (saidOn && !earLine[0] && now - saidAt >= saidMs) // enquanto ouve, o prazo não corre (recomeça no fim)
        saidOn = false;
    // a resposta do Bip toma a tela (o rosto volta sozinho depois de saidMs)
    if (saidOn && !alarm && !earLine[0]) { // ouvindo: o "pode falar" fica; a resposta espera
        display->setColor(WHITE);
        display->setTextAlignment(TEXT_ALIGN_LEFT);
        display->drawString(x, y, "Bip:");
        if (saidDirty) {
            wrapSaid(display, W);
            saidDirty = false;
            if (saidTop >= saidLines)
                saidTop = 0;
        }
        // só linhas inteiras (a 4ª passaria da tela e a barra de tempo fica na última linha de pontos)
        const int16_t lineH = FONT_HEIGHT_SMALL - 1; // a biblioteca avança a altura da fonte; FONT_HEIGHT_SMALL soma 1
        const int16_t rows = (H - 1 - FONT_HEIGHT_SMALL) / lineH;
        char line[160];
        for (int16_t r = 0; r < rows && saidTop + r < saidLines; r++) {
            const uint8_t n = saidTop + r;
            const size_t a = saidLine[n];
            size_t b = n + 1 < saidLines ? saidLine[n + 1] : strlen(said);
            while (b > a && said[b - 1] == ' ')
                b--;
            const size_t m = b - a < sizeof(line) ? b - a : sizeof(line) - 1;
            memcpy(line, said + a, m);
            line[m] = 0;
            display->drawString(x, y + FONT_HEIGHT_SMALL + r * lineH, line);
        }
        if (saidTop + rows < saidLines) { // ainda tem linha embaixo: depois de um tempo, sobe uma
            if (now - saidStepAt >= (saidTop == 0 ? SAID_FIRST_MS : SAID_STEP_MS)) {
                saidTop++;
                saidStepAt = now;
            }
            const uint32_t need = (now - saidAt) + SAID_STEP_MS + SAID_LAST_MS; // até a última tela ser lida
            if (need > saidMs)
                saidMs = need < SAID_MAX_MS ? need : SAID_MAX_MS;
        }
        const uint32_t elapsed = now - saidAt;
        const uint32_t left = saidMs > elapsed ? saidMs - elapsed : 0;
        const int16_t bar = (int16_t)((uint64_t)W * left / saidMs); // quanto tempo ainda fica
        display->drawHorizontalLine(x, y + H - 1, bar);
        return;
    }

    // alarme: a tela pisca (fundo aceso e rosto apagado, alternando)
    const bool flash = alarm && (now / 400) % 2;
    if (flash) {
        display->setColor(WHITE);
        display->fillRect(x, y, W, H);
        display->setColor(BLACK);
    } else {
        display->setColor(WHITE);
    }

    // O rosto é desenhado para 128x64; em tela maior fica centralizado. De tempos em tempos ele anda uns pontos para os
    // lados (a cada 2 min, entre -2 e +2), para o OLED não marcar sempre os mesmos pontos.
    static const int8_t SHIFT[] = {0, 1, 2, 1, 0, -1, -2, -1};
    const int16_t ox = x + (W - bipface::Core::W) / 2 + SHIFT[(now / 120000) % 8];
    const int16_t oy = y + (H - bipface::Core::H) / 2;
    core.draw(pixel, display, ox, oy);

    // a faixa do texto de baixo fica limpa (a boca nunca desce até ela; isto é só a garantia)
    display->setColor(flash ? WHITE : BLACK);
    display->fillRect(x, textY + 2, W, H - textY - 2);
    display->setColor(flash ? BLACK : WHITE);

    if (alarm) {
        drawRunning(display, x, textY, alarmText[0] ? alarmText : "ALARME", now - captionAt);
        display->setColor(WHITE);
        display->setTextAlignment(TEXT_ALIGN_LEFT);
        return;
    }
    if (earLine[0]) { // ouvindo: a linha de baixo diz o que fazer
        drawRunning(display, x, textY, earLine, 0);
        display->setTextAlignment(TEXT_ALIGN_LEFT);
        return;
    }
    if (online && now - captionAt < captionMs && caption[0]) { // o que ele está falando
        drawRunning(display, x, textY, caption, now - captionAt);
        display->setTextAlignment(TEXT_ALIGN_LEFT);
        return;
    }

    display->setTextAlignment(TEXT_ALIGN_LEFT);
    if (config.lora.region == meshtastic_Config_LoRaConfig_RegionCode_UNSET) {
        display->drawString(x, textY, "sem região");
    } else if (!config.lora.tx_enabled) {
        display->drawString(x, textY, "TX desl.");
    } else {
        const int others = in.nodes > 0 ? in.nodes - 1 : 0; // a lista inclui a própria placa
        snprintf(buf, sizeof(buf), others == 1 ? "%d nó" : "%d nós", others);
        display->drawString(x, textY, buf);
    }

    if (online) { // no meio: o Bip está aqui (ou pensando)
        display->setTextAlignment(TEXT_ALIGN_CENTER);
        if (core.thinking()) {
            const int dots = 1 + (now / 300) % 3;
            display->drawString(x + W / 2, textY, dots == 1 ? "." : dots == 2 ? ".." : "...");
        } else {
            display->drawString(x + W / 2, textY, "Bip");
        }
    }

    display->setTextAlignment(TEXT_ALIGN_RIGHT);
    if (in.battery >= 0 && in.battery <= 100) {
        snprintf(buf, sizeof(buf), "%d%%", in.battery);
        display->drawString(x + W, textY, buf);
    } else if (in.usb) {
        display->drawString(x + W, textY, "USB");
    }

    if (core.asleep()) { // dormindo: os "z" sobem devagar
        const int step = (now / 700) % 3;
        display->drawString(x + W - 4, y + 12 - step * 3, "z");
        if (step > 0)
            display->drawString(x + W - 12, y + 4 - step, "Z");
    }
    display->setTextAlignment(TEXT_ALIGN_LEFT);
}

} // namespace BipFace
} // namespace graphics

#endif
