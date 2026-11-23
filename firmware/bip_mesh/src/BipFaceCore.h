// O rosto do Bip numa tela pequena de uma cor só (OLED 128x64 da Heltec V3 com Meshtastic).
//
// É o mesmo desenho do rosto de verdade (firmware/bip_face): olhos de retângulo arredondado com pálpebra e
// bochecha, boca em curva que abre. Os números de cada expressão são os de lá, na escala da tela redonda de 240 px;
// aqui tudo é multiplicado por S (0,5) e desenhado ponto a ponto, porque o OLED não tem meio-tom.
//
// Este arquivo não conhece o Meshtastic nem o Arduino: recebe o que aconteceu (`Inputs`) e devolve pontos acesos
// por uma função. Assim o mesmo código roda no notebook para gerar as imagens de conferência (preview/).
//
// Duas fontes mandam no rosto. Sozinha, a placa reage à malha (pacote, nó novo, mensagem, silêncio). Com o Bip ligado
// nela pela USB (BipLink), quem manda é ele: a expressão, ouvindo/pensando/falando e o alarme da casa; a malha só
// mexe no rosto quando o Bip está parado e neutro.

#pragma once

#include <math.h>
#include <stdint.h>

namespace bipface
{

enum Expr : uint8_t { NEUTRO, FELIZ, SURPRESO, CURIOSO, SONO, DORMINDO, TRISTE, ALERTA, N_EXPR };

// O que o Bip está fazendo (no computador): o rosto acompanha.
enum BipMode : uint8_t { PARADO, OUVINDO, PENSANDO, FALANDO };

// Todos os campos são float para a transição ser uma interpolação campo a campo.
struct Face {
    float eyeW, eyeH, eyeR, spacing;
    float lidTop, lidAngle, lidBot; // pálpebra de cima (fração), inclinação (+ bravo, − triste), bochecha (sorriso nos olhos)
    float mouthCurve, mouthOpen, mouthW;
    float asym, gx, gy; // olho esquerdo menor, olhar desviado (−1..1)
};
static const int NF = sizeof(Face) / sizeof(float);

static const Face FACES[N_EXPR] = {
    //  W   H   R  esp  lidT   lidA  lidB  curva  abre boca  asym   gx     gy
    {50, 64, 18, 46, 0.00f, 0.00f, 0.00f, 0.35f, 0.00f, 30, 0.00f, 0.00f, 0.00f},   // NEUTRO
    {54, 60, 20, 46, 0.00f, 0.00f, 0.50f, 1.00f, 0.15f, 36, 0.00f, 0.00f, 0.00f},   // FELIZ
    {58, 72, 29, 48, 0.00f, 0.00f, 0.00f, 0.00f, 0.75f, 18, 0.00f, 0.00f, 0.00f},   // SURPRESO
    {52, 66, 20, 46, 0.00f, 0.00f, 0.00f, 0.25f, 0.25f, 18, 0.25f, 0.55f, -0.10f},  // CURIOSO
    {52, 62, 18, 46, 0.58f, -0.10f, 0.00f, 0.10f, 0.20f, 20, 0.00f, 0.00f, 0.25f},  // SONO
    {50, 6, 3, 46, 0.00f, 0.00f, 0.00f, 0.00f, 0.25f, 14, 0.00f, 0.00f, 0.00f},     // DORMINDO
    {48, 56, 18, 46, 0.12f, -0.45f, 0.00f, -0.80f, 0.00f, 26, 0.00f, 0.00f, 0.25f}, // TRISTE
    {54, 60, 16, 46, 0.22f, 0.42f, 0.00f, -0.35f, 0.35f, 24, 0.00f, 0.00f, 0.00f},  // ALERTA (alarme da casa: bravo, boca aberta)
};

// O que o rosto fica sabendo do mundo a cada quadro. Os contadores só crescem; o rosto reage à mudança.
struct Inputs {
    uint32_t nowMs = 0;
    uint32_t packets = 0;  // pacotes bons recebidos pelo rádio
    uint32_t messages = 0; // mensagens de texto recebidas
    uint16_t nodes = 0;    // nós conhecidos
    int battery = -1;      // 0..100, ou -1 sem bateria
    bool usb = false;      // ligado no cabo
    bool radioOk = true;   // tem região e a transmissão está ligada

    // o Bip, quando está ligado na placa (BipLink)
    bool bip = false;          // ele deu sinal de vida há pouco
    Expr bipExpr = NEUTRO;     // a expressão dele agora
    BipMode bipMode = PARADO;  // ouvindo, pensando, falando
    uint32_t bipTalkAt = 0, bipTalkMs = 0; // a boca fala por bipTalkMs a partir de bipTalkAt (a frase que ele está dizendo)
    bool alarm = false;        // alarme da casa (gás, toque no metal)
};

typedef void (*PixelFn)(int16_t x, int16_t y, void *ctx);

class Core
{
  public:
    static constexpr float S = 0.5f;                  // da tela de 240 px para a de 128
    static constexpr int16_t W = 128, H = 64;         // a tela
    // o rosto fica um pouco acima do meio: a linha de baixo (texto, pontos 53..61) não pode cobrir a boca
    static constexpr float EYE_Y = 22.0f, MOUTH_Y = 44.0f;
    static constexpr int16_t MOUTH_MAX_Y = 51;
    static constexpr uint32_t DROWSY_MS = 4UL * 60000; // sem novidade por esse tempo: sono
    static constexpr uint32_t SLEEP_MS = 6UL * 60000;  // e por esse: dorme
    static constexpr int LOW_BATTERY = 15;

    Expr expression() const { return target; }
    bool asleep() const { return target == DORMINDO; }
    // Todo prazo é "começou em X, dura Y" e se compara pelo tempo passado (now - X < Y, sem sinal): continua certo quando o
    // millis() dá a volta, a cada 49,7 dias — uma placa da malha fica ligada meses.
    bool talking() const { return started && (now - talkAt < talkMs || bipTalk); }
    bool thinking() const { return thinkingNow; }

    // Alguém mexeu na placa (apertou o botão, voltou para esta tela): acorda.
    void poke(uint32_t nowMs)
    {
        if (started && idleFor(nowMs) > DROWSY_MS)
            react(SURPRESO, nowMs, 700);
        lastActivity = nowMs;
    }

    void update(const Inputs &in)
    {
        float dt = started ? (in.nowMs - now) / 1000.0f : 0.0f;
        if (dt < 0 || dt > 0.5f)
            dt = 0.5f; // a tela ficou apagada: não tenta recuperar o tempo perdido
        now = in.nowMs;
        if (!started) { // liga já sabendo o estado: não reage ao que veio antes
            started = true;
            packets = in.packets, messages = in.messages, nodes = in.nodes;
            lastActivity = now;
            blinkAt = now, blinkGap = 1800;
            glanceAt = now, glanceGap = 2500;
            cur = FACES[NEUTRO];
        }

        if (in.messages != messages) { // mensagem: feliz, e a boca fala um pouco
            react(FELIZ, now, 6000);
            talkAt = now, talkMs = 2600;
            lastActivity = now;
        } else if (in.nodes > nodes) { // nó novo: susto, depois alegria
            react(SURPRESO, now, 2200, FELIZ, 2600);
            lastActivity = now;
        } else if (in.packets != packets) { // ouviu alguém: olha de lado
            if (!reacting())
                react(CURIOSO, now, 2000);
            lastActivity = now;
        }
        packets = in.packets, messages = in.messages, nodes = in.nodes;

        bipTalk = in.bip && (in.bipMode == FALANDO || now - in.bipTalkAt < in.bipTalkMs);
        thinkingNow = in.bip && in.bipMode == PENSANDO;
        const bool listening = in.bip && in.bipMode == OUVINDO;
        if (in.bip || in.alarm)
            lastActivity = now; // com o Bip ligado, quem decide o sono é ele (manda "sono" ou "dormindo")

        Expr base = NEUTRO;
        uint32_t idle = idleFor(now);
        if (in.bip)
            base = in.bipExpr < N_EXPR ? in.bipExpr : NEUTRO;
        else if (idle > SLEEP_MS)
            base = DORMINDO;
        else if (idle > DROWSY_MS || (in.battery >= 0 && in.battery < LOW_BATTERY && !in.usb))
            base = SONO;
        else if (!in.radioOk)
            base = TRISTE;

        // a malha só mexe no rosto quando o Bip não está fazendo nada
        const bool meshFree = !in.bip || (base == NEUTRO && in.bipMode == PARADO && !bipTalk);
        if (in.alarm)
            target = ALERTA;
        else if (meshFree && now - reactAt < reactMs)
            target = reaction;
        else if (meshFree && now - reactAt < reactMs + thenMs)
            target = reactionThen;
        else
            target = base;

        // transição: cada campo anda para o alvo
        const float k = 1.0f - expf(-dt / 0.11f);
        float *c = reinterpret_cast<float *>(&cur);
        const float *t = reinterpret_cast<const float *>(&FACES[target]);
        for (int i = 0; i < NF; i++)
            c[i] += (t[i] - c[i]) * k;

        // piscar (acordado): fecha em 70 ms, abre em 110
        const uint32_t sinceBlink = now - blinkAt;
        if (target == DORMINDO) {
            blink = 1.0f;
            blinkAt = now, blinkGap = 1500;
        } else if (sinceBlink >= blinkGap) {
            uint32_t e = sinceBlink - blinkGap;
            blink = e < 70 ? 1.0f - e / 70.0f : e < 180 ? (e - 70) / 110.0f : 1.0f;
            if (e >= 180) // (inclusive quando a tela ficou apagada muito tempo)
                blinkAt = now, blinkGap = 2400 + rnd() % 3800, blink = 1.0f;
        } else {
            blink = 1.0f;
        }

        // olhar passeando de vez em quando (só quando não há reação mandando no olhar)
        if (now - glanceAt >= glanceGap) {
            glanceAt = now, glanceGap = 2500 + rnd() % 5000;
            glance = (rnd() % 3 == 0) ? ((int)(rnd() % 200) - 100) / 140.0f : 0.0f;
        }
        // pensando: olha para cima e de lado; ouvindo: olha para quem fala, de olhos um pouco maiores
        const float wantGaze = thinkingNow ? -0.45f : (target == NEUTRO && !listening) ? glance : 0.0f;
        gaze += (wantGaze - gaze) * k;
        lookUp += ((thinkingNow ? -0.75f : 0.0f) - lookUp) * k;
        attn += ((listening ? 1.0f : 0.0f) - attn) * k;

        // falando: sílabas inventadas, uma a cada 95 ms
        if (talking()) {
            uint32_t slot = now / 95;
            if (slot != talkSlot) {
                talkSlot = slot;
                talkOpen = (rnd() % 4 == 0) ? 0.05f : 0.25f + (rnd() % 60) / 100.0f;
            }
        } else {
            talkOpen = 0.0f;
        }
        mouthOpen += ((talking() ? talkOpen : cur.mouthOpen) - mouthOpen) * (1.0f - expf(-dt / 0.045f));
    }

    // Desenha o rosto deste quadro, deslocado de (ox, oy): chama `px` para cada ponto aceso.
    void draw(PixelFn px, void *ctx, int16_t ox = 0, int16_t oy = 0) const
    {
        float gx = cur.gx + gaze, gy = cur.gy + lookUp;
        float breath = (target == DORMINDO) ? sinf(now / 1000.0f * 1.3f) : 0.0f;
        for (int side = -1; side <= 1; side += 2) {
            float cx = W / 2.0f + side * cur.spacing * S + gx * 4.0f;
            float cy = EYE_Y + gy * 4.0f + breath * 0.6f;
            drawEye(px, ctx, ox, oy, side, cx, cy, gx);
        }
        drawMouth(px, ctx, ox, oy, W / 2.0f + gx * 2.0f, MOUTH_Y + breath * 0.5f);
    }

  private:
    Face cur = FACES[NEUTRO];
    Expr target = NEUTRO, reaction = NEUTRO, reactionThen = NEUTRO;
    bool started = false, bipTalk = false, thinkingNow = false;
    uint32_t now = 0, lastActivity = 0, reactAt = 0, reactMs = 0, thenMs = 0, talkAt = 0, talkMs = 0, talkSlot = 0;
    uint32_t blinkAt = 0, blinkGap = 1800, glanceAt = 0, glanceGap = 2500;
    uint32_t packets = 0, messages = 0, seed = 0x2545F491u;
    uint16_t nodes = 0;
    float blink = 1.0f, gaze = 0.0f, glance = 0.0f, talkOpen = 0.0f, mouthOpen = 0.0f, lookUp = 0.0f, attn = 0.0f;

    uint32_t idleFor(uint32_t t) const { return t - lastActivity; }
    uint32_t rnd()
    {
        seed ^= seed << 13, seed ^= seed >> 17, seed ^= seed << 5;
        return seed;
    }
    bool reacting() const { return now - reactAt < reactMs + thenMs; }
    void react(Expr e, uint32_t t, uint32_t ms, Expr then = NEUTRO, uint32_t afterMs = 0)
    {
        reaction = e, reactAt = t, reactMs = ms;
        reactionThen = then, thenMs = afterMs;
    }

    static void plot(PixelFn px, void *ctx, int16_t x, int16_t y)
    {
        if (x >= 0 && x < W && y >= 0 && y < H)
            px(x, y, ctx);
    }

    void drawEye(PixelFn px, void *ctx, int16_t ox, int16_t oy, int side, float cx, float cy, float gx) const
    {
        const Face &f = cur;
        const float grow = 1.0f + 0.1f * attn;                     // ouvindo: olhos atentos
        float w = f.eyeW * S * (1.0f + 0.08f * gx * side) * grow; // o olho do lado para onde olha cresce um pouco
        float h = f.eyeH * S * blink * grow;
        h *= side < 0 ? 1.0f - 0.35f * f.asym : 1.0f + 0.12f * f.asym;
        if (h < 2.5f)
            h = 2.5f;
        float r = fminf(f.eyeR * S, fminf(w, h) / 2.0f);
        float hw = w / 2.0f, hh = h / 2.0f;
        float lidY = cy - hh + f.lidTop * h;                                       // pálpebra de cima
        float cheekR = w * 0.9f, cheekY = cy + hh + cheekR - f.lidBot * h;        // bochecha
        bool cheek = f.lidBot > 0.01f && h > 4.0f;
        bool shine = h > 15.0f;                                                    // brilhinho: um furo no olho
        float sx = cx - w * 0.2f, sy = cy - h * 0.22f, sr = w * 0.11f;

        for (int y = (int)floorf(cy - hh); y <= (int)ceilf(cy + hh); y++) {
            for (int x = (int)floorf(cx - hw); x <= (int)ceilf(cx + hw); x++) {
                float dx = fabsf(x + 0.5f - cx), dy = fabsf(y + 0.5f - cy);
                if (dx > hw || dy > hh)
                    continue;
                float qx = dx - (hw - r), qy = dy - (hh - r);
                if (qx > 0 && qy > 0 && qx * qx + qy * qy > r * r)
                    continue; // canto arredondado
                if (y + 0.5f < lidY + f.lidAngle * (x + 0.5f - cx) * -side)
                    continue; // acima da pálpebra
                float ex = x + 0.5f - cx, ey = y + 0.5f - cheekY;
                if (cheek && ex * ex + ey * ey < cheekR * cheekR)
                    continue; // a bochecha deixa o olho em "^"
                float bx = x + 0.5f - sx, by = y + 0.5f - sy;
                if (shine && bx * bx + by * by < sr * sr)
                    continue;
                plot(px, ctx, x + ox, y + oy);
            }
        }
    }

    void drawMouth(PixelFn px, void *ctx, int16_t ox, int16_t oy, float mx, float my) const
    {
        const Face &f = cur;
        float speak = talking() ? 1.0f : 0.0f;
        float width = (f.mouthW + (32 - f.mouthW) * speak) * S; // falando: a boca fica com a largura neutra
        float open = mouthOpen;
        float curve = f.mouthCurve * (1.0f - 0.4f * speak);
        float pos = curve > 0 ? curve : 0;
        const int n = (int)(width * 2.0f) + 2; // meio ponto por passo: a linha não falha
        int lastT = 0, lastB = 0;
        for (int i = 0; i <= n; i++) {
            float t = -1.0f + 2.0f * i / n;
            float c = my + curve * 9.0f * S * (1.0f - t * t);
            float o = open * 12.0f * S * sqrtf(fmaxf(0.0f, 1.0f - t * t));
            int x = (int)lroundf(mx + t * width / 2.0f);
            int yt = (int)lroundf(c - o * (1.0f - pos * 0.8f)), yb = (int)lroundf(c + o * (1.0f + pos * 0.6f));
            if (yb > MOUTH_MAX_Y)
                yb = MOUTH_MAX_Y;
            if (yt > yb)
                yt = yb;
            // traço de 2 pontos, ligando com a coluna anterior para a curva não quebrar
            int t0 = i ? (lastT < yt ? lastT : yt) : yt, t1 = i ? (lastT > yt ? lastT : yt) : yt;
            for (int y = t0; y <= t1 + 1; y++)
                plot(px, ctx, x + ox, y + oy);
            if (open > 0.04f) {
                int b0 = i ? (lastB < yb ? lastB : yb) : yb, b1 = i ? (lastB > yb ? lastB : yb) : yb;
                for (int y = b0; y <= b1 + 1; y++)
                    plot(px, ctx, x + ox, y + oy);
            }
            lastT = yt, lastB = yb;
        }
    }
};

} // namespace bipface
