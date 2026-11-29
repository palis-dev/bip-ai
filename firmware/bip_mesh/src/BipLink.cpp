// A ligação da placa com o Bip: ver BipLink.h.

#include "BipLink.h"
#include "SerialConsole.h"
#include "MeshService.h"
#include "NodeDB.h"
#include "configuration.h"
#include "main.h"
#include <stdio.h>
#include <string.h>
#if HAS_SCREEN
#include "graphics/Screen.h"
#include "graphics/draw/BipFace.h"
#include "graphics/draw/MenuHandler.h"
#endif
#if HAS_WIFI
#include "mesh/wifi/WiFiAPClient.h"
#include <WiFi.h>
#include <WiFiUdp.h>
#include <lwip/sockets.h>
#endif
#include <driver/i2s.h>
#include <math.h>
#include <stdlib.h>

#if __has_include("BipSecret.h")
#include "BipSecret.h" // o segredo desta placa (gerado pelo aplicar.py; fora do git)
#endif
#include "mbedtls/md.h"

BipLinkModule *bipLinkModule;

// A assinatura do "ouvido": HMAC-SHA256 de `msg` com o segredo gravado no firmware, os 16 primeiros hex. Sem segredo
// compilado, nunca vale (a voz não sai sem quem gravou a placa saber para onde).
static bool hmacRaw(const uint8_t *key, size_t keyLen, const uint8_t *msg, size_t len, uint8_t out[32])
{
    const mbedtls_md_info_t *md = mbedtls_md_info_from_type(MBEDTLS_MD_SHA256);
    return md && mbedtls_md_hmac(md, key, keyLen, msg, len, out) == 0;
}

// HMAC-SHA256 de `msg` com o segredo gravado no firmware (sem segredo compilado: nunca vale)
static bool secretMac(const char *msg, uint8_t out[32])
{
#ifdef BIP_SECRET
    return hmacRaw((const uint8_t *)BIP_SECRET, strlen(BIP_SECRET), (const uint8_t *)msg, strlen(msg), out);
#else
    (void)msg, (void)out;
    return false;
#endif
}

static void toHex16(const uint8_t mac[32], char out[17])
{
    static const char HEXD[] = "0123456789abcdef"; // (HEX é uma macro do Arduino)
    for (int i = 0; i < 8; i++)
        out[2 * i] = HEXD[mac[i] >> 4], out[2 * i + 1] = HEXD[mac[i] & 15];
    out[16] = 0;
}

static bool hmacHex(const char *msg, char out[17])
{
    uint8_t mac[32];
    if (!secretMac(msg, mac))
        return false;
    toHex16(mac, out);
    return true;
}

// A sessão com o Bip, depois da prova: os "P>" (os pedidos do botão) vão assinados com uma chave que só quem sabe o
// segredo deriva do desafio, e com um contador — pelo Wi‑Fi o Bip não aceita pedido sem isso (a API TCP não tem senha).
static uint8_t sessKey[32];
static bool sessOn = false;
static uint32_t sessSeq = 0;

static bool signedOk(const char *msg, const char *sig)
{
    char want[17];
    if (strlen(sig) != 16 || !hmacHex(msg, want))
        return false;
    uint8_t diff = 0;
    for (int i = 0; i < 16; i++) // compara tudo, sempre: o tempo não diz onde errou
        diff |= (uint8_t)(sig[i] ^ want[i]);
    return diff == 0;
}
BipVibra *bipVibra;
BipEar *bipEar;
BipVoice *bipVoice;

// ---------------------------------------------------------------- o motor de vibração
// ms ligado, ms desligado, … ; 0 encerra. Curto: o motor pequeno precisa de ~20 ms só para começar a girar.
static const uint16_t P_TOQUE[] = {35, 0};
static const uint16_t P_FIRME[] = {90, 0};
static const uint16_t P_DUPLO[] = {45, 90, 45, 0};
static const uint16_t P_LONGO[] = {350, 0};
static const uint16_t P_ALARME[] = {250, 150, 250, 150, 600, 0};
static const uint16_t P_OUVIR[] = {60, 70, 60, 70, 180, 0}; // "pode falar": diferente do toque firme do menu

BipVibra::BipVibra() : concurrency::OSThread("BipVibra")
{
    pin = moduleConfig.external_notification.output_vibra ? moduleConfig.external_notification.output_vibra : BIP_VIBRA_PIN;
    pinMode(pin, OUTPUT);
    write(false);
    disable(); // só acorda quando há um padrão para tocar
}

void BipVibra::write(bool on)
{
    digitalWrite(pin, on ? HIGH : LOW);
}

void BipVibra::play(Pattern p)
{
    static const uint16_t *const PATTERNS[] = {P_TOQUE, P_FIRME, P_DUPLO, P_LONGO, P_ALARME, P_OUVIR};
    if (p == DESLIGAR) {
        steps = nullptr;
        write(false);
        disable();
        return;
    }
    steps = PATTERNS[p];
    step = 0;
    write(true);
    enabled = true;
    setIntervalFromNow(steps[0]);
}

int32_t BipVibra::runOnce()
{
    if (!steps) {
        write(false);
        return disable();
    }
    step++;
    const uint16_t ms = steps[step];
    if (ms == 0) { // acabou
        steps = nullptr;
        write(false);
        return disable();
    }
    write(step % 2 == 0); // passos pares ligam, ímpares desligam
    return ms;
}

static void vibra(BipVibra::Pattern p)
{
    if (bipVibra)
        bipVibra->play(p);
}

// ---------------------------------------------------------------- o módulo
BipLinkModule::BipLinkModule() : SinglePortModule("bip", meshtastic_PortNum_PRIVATE_APP)
{
    if (!bipVibra)
        bipVibra = new BipVibra();
    if (!bipEar)
        bipEar = new BipEar();
    if (!bipVoice)
        bipVoice = new BipVoice();
#if !MESHTASTIC_EXCLUDE_INPUTBROKER
    if (inputBroker)
        inputObserver.observe(inputBroker);
#endif
}

#if !MESHTASTIC_EXCLUDE_INPUTBROKER
int BipLinkModule::handleInputEvent(const InputEvent *event)
{
    switch (event->inputEvent) {
    case INPUT_BROKER_USER_PRESS: // clique: próxima tela, ou anda no menu (ouvindo: manda a voz já)
        if (bipEar && bipEar->listening()) {
            bipEar->click();
            return 1; // só manda: a tela não troca
        }
        vibra(BipVibra::TOQUE);
        break;
    case INPUT_BROKER_ALT_PRESS:
    case INPUT_BROKER_UP:
    case INPUT_BROKER_DOWN:
    case INPUT_BROKER_LEFT:
    case INPUT_BROKER_RIGHT:
        vibra(BipVibra::TOQUE);
        break;
    case INPUT_BROKER_SELECT: // toque longo: abre o menu, ou escolhe (na tela do rosto: o começo do "segure para falar")
    case INPUT_BROKER_SELECT_LONG:
#if HAS_SCREEN
        vibra(graphics::BipFace::visible() ? BipVibra::TOQUE : BipVibra::FIRME);
#else
        vibra(BipVibra::FIRME);
#endif
        break;
    default:
        break;
    }
    return 0; // os outros (a tela, o menu) também recebem o evento
}
#endif

ProcessMessage BipLinkModule::handleReceived(const meshtastic_MeshPacket &mp)
{
    // Só o que vem de quem está ligado na placa (USB, Bluetooth, Wi-Fi): o Meshtastic zera o `from` desses pacotes.
    // Um pacote nesta porta vindo do rádio é de outra pessoa da malha e não mexe no rosto.
    const auto &d = mp.decoded;
    const bool ours = d.payload.size >= 2 && (d.payload.bytes[0] == 'B' || d.payload.bytes[0] == 'P') && d.payload.bytes[1] == '>';
    if (mp.from != 0) {
        // Veio do rádio. Um "B>"/"P>" daqui é alguém da malha imitando o Bip ou o botão (o cabeçalho de um pacote LoRa
        // pode dizer qualquer `from`, até o nosso): para aqui, sem chegar ao Bip pelo cabo nem à tela.
        return ours ? ProcessMessage::STOP : ProcessMessage::CONTINUE;
    }
    if (!ours || d.payload.bytes[0] != 'B')
        return ProcessMessage::CONTINUE;
    const char *cmd = reinterpret_cast<const char *>(d.payload.bytes) + 2;
    const size_t len = d.payload.size - 2;
    // a vibração que acompanha os comandos (e o "vibra <padrão>" que o Bip pede)
    if (len >= 6 && strncmp(cmd, "vibra ", 6) == 0) {
        const char *a = cmd + 6;
        const size_t n = len - 6;
        auto is = [&](const char *w) { return n == strlen(w) && strncmp(a, w, n) == 0; };
        vibra(is("duplo") ? BipVibra::DUPLO : is("longo") ? BipVibra::LONGO : is("alarme") ? BipVibra::ALARME
              : is("parar") ? BipVibra::DESLIGAR : BipVibra::TOQUE);
        return ProcessMessage::STOP;
    }
    if (len > 6 && strncmp(cmd, "prova ", 6) == 0) {
        // "prova <nonce> <assinatura>": o Bip quer saber se esta é mesmo a placa dele. Pelo Wi‑Fi qualquer aparelho da
        // rede pode dizer o id e o número do nó desta placa; o segredo gravado no firmware, não. A resposta assina o
        // desafio, o id e o IP do Wi‑Fi (assim ninguém repassa esta prova como se fosse sua), e conta ao Bip esse IP.
        // O pedido também vem assinado, e o nonce (16 hex: hora em ms + sorteio) só vale se for maior que o último —
        // senão qualquer cliente da API sem senha trocaria a chave da sessão (ou repetiria um pedido velho) e o botão
        // ficaria mudo.
        char buf[64];
        const size_t n = len - 6 < sizeof(buf) - 1 ? len - 6 : sizeof(buf) - 1;
        memcpy(buf, cmd + 6, n);
        buf[n] = 0;
        char *sig = strchr(buf, ' ');
        if (!sig)
            return ProcessMessage::STOP;
        *sig++ = 0;
        const char *nonce = buf;
        if (strlen(nonce) != 16)
            return ProcessMessage::STOP;
        for (size_t i = 0; i < 16; i++)
            if (!isxdigit((unsigned char)nonce[i]) || isupper((unsigned char)nonce[i]))
                return ProcessMessage::STOP;
        char asked[40];
        snprintf(asked, sizeof(asked), "pedir prova %s", nonce);
        static char lastNonce[17] = "";
        if (!signedOk(asked, sig) || strcmp(nonce, lastNonce) <= 0)
            return ProcessMessage::STOP;
        memcpy(lastNonce, nonce, 17);
        // a placa saiu do cabo e o Bip a procura pelo Wi‑Fi: a serial que ficou para trás (sem nada há mais de 40 s —
        // pelo cabo o Bip manda sinal de vida a cada 30 s) não leva mais a resposta para o cabo vazio
        if (console && console->isConnected() && console->msSinceContact() > 40000)
            console->close();
        char ip[20] = "-";
#if HAS_WIFI
        if (isWifiAvailable() && WiFi.status() == WL_CONNECTED)
            snprintf(ip, sizeof(ip), "%s", WiFi.localIP().toString().c_str());
#endif
        char msg[96], mac[17], out[64];
        snprintf(msg, sizeof(msg), "prova %s %s %s", nonce, nodeDB->getNodeId().c_str(), ip);
        if (hmacHex(msg, mac)) {
            snprintf(out, sizeof(out), "prova %s %s", ip, mac);
            ask(out); // (a prova mesma vai sem a assinatura da sessão: é ela que a abre)
            char sm[48];
            snprintf(sm, sizeof(sm), "sessao %s", nonce);
            sessOn = secretMac(sm, sessKey);
            sessSeq = 0;
        }
        return ProcessMessage::STOP;
    }
    if (len > 7 && strncmp(cmd, "ouvido ", 7) == 0) { // "ouvido 192.168.0.10 8768 1a2b3c4d"
        char buf[64];
        const size_t n = len - 7 < sizeof(buf) - 1 ? len - 7 : sizeof(buf) - 1;
        memcpy(buf, cmd + 7, n);
        buf[n] = 0;
        unsigned a, b, c, e, port;
        unsigned long tok;
        char *sig = strrchr(buf, ' ');
        if (sig) // "<ip> <porta> <token>" é o que foi assinado; a assinatura vem depois do último espaço
            *sig++ = 0;
        if (bipEar && sig && signedOk(buf, sig) && sscanf(buf, "%u.%u.%u.%u %u %lx", &a, &b, &c, &e, &port, &tok) == 6 && a < 256 &&
            b < 256 && c < 256 && e < 256 && port > 0 && port < 65536) {
            bipEar->setTarget(a | (b << 8) | (c << 16) | (e << 24), port, (uint32_t)tok);
            if (bipVoice) // o mesmo token abre o alto-falante para a voz do Bip
                bipVoice->setToken((uint32_t)tok);
        }
        return ProcessMessage::STOP;
    }
    if (len >= 4 && strncmp(cmd, "diz ", 4) == 0) {
        if (!(bipEar && bipEar->listening())) // no meio de uma fala, não: a resposta espera o fim da escuta na tela
            vibra(BipVibra::DUPLO);           // chegou a resposta do Bip
    }
    else if (len > 7 && strncmp(cmd, "alarme ", 7) == 0)
        vibra(BipVibra::ALARME);
#if HAS_SCREEN
    graphics::BipFace::command(cmd, len);
#endif
    return ProcessMessage::STOP;
}

void BipLinkModule::ask(const char *what)
{
    meshtastic_MeshPacket *p = allocDataPacket();
    p->to = nodeDB->getNodeNum();
    p->from = nodeDB->getNodeNum();
    char *buf = reinterpret_cast<char *>(p->decoded.payload.bytes);
    int n;
    if (sessOn && strncmp(what, "prova ", 6) != 0) { // "P>casa <contador> <assinatura>"
        char msg[160], mac[17];
        uint8_t raw[32];
        snprintf(msg, sizeof(msg), "%s %lu", what, (unsigned long)++sessSeq);
        hmacRaw(sessKey, sizeof(sessKey), (const uint8_t *)msg, strlen(msg), raw);
        toHex16(raw, mac);
        n = snprintf(buf, sizeof(p->decoded.payload.bytes), "P>%s %s", msg, mac);
    } else {
        n = snprintf(buf, sizeof(p->decoded.payload.bytes), "P>%s", what);
    }
    p->decoded.payload.size = n < 0 ? 0 : (n >= (int)sizeof(p->decoded.payload.bytes) ? sizeof(p->decoded.payload.bytes) - 1 : n);
    service->sendToPhone(p); // vai só para quem está ligado na placa; nada sai pelo rádio
}

// ---------------------------------------------------------------- o ouvido (microfone I2S → Wi‑Fi → Bip)
namespace
{
constexpr uint32_t HOLD_MS = 1500;      // o toque longo chega aos 0,5 s: mais 1,5 s segurando = 2 s
constexpr int RATE = 16000;
constexpr int BLOCK = 512;              // amostras por pacote (32 ms)
constexpr int SKIP_BLOCKS = 10;         // o começo não conta: o INMP441 leva 2^18 ciclos de SCK (~256 ms) acordando, e o clique
constexpr int SIDE_BLOCKS = 6;          // depois disso, tantos blocos para decidir de que lado do I2S vem o som
constexpr int SILENCE_BLOCKS = 38;      // 1,2 s de silêncio depois da fala: acabou
constexpr int NO_SPEECH_BLOCKS = 160;   // 5 s sem ninguém falar: desiste
constexpr int MAX_BLOCKS = 375;         // 12 s no máximo
constexpr size_t MAC_BYTES = 8;         // a assinatura de cada pacote (HMAC-SHA256 com a chave do token, truncado)
#pragma pack(push, 1)
struct Head {
    char magic[4];
    uint32_t token;
    uint16_t seq;
    uint8_t flags;
    uint8_t khz;
};
#pragma pack(pop)
} // namespace

static void banner(const char *text)
{
#if HAS_SCREEN
    if (screen)
        screen->showSimpleBanner(text, 2500);
#endif
}

BipEar::BipEar() : concurrency::OSThread("BipEar")
{
    disable();
}

void BipEar::setTarget(uint32_t ip, uint16_t port, uint32_t tok)
{
    // a chave da voz deste token: cada pacote leva os 8 primeiros bytes do HMAC dele com ela. O token vai em claro
    // pela rede; a chave, só quem sabe o segredo deriva — ninguém da rede manda voz como se fosse a placa
    char msg[24];
    snprintf(msg, sizeof(msg), "ouvido %08lx", (unsigned long)tok);
    uint8_t key[32];
    if (!secretMac(msg, key))
        return;
    memcpy(earKey, key, sizeof(earKey));
    targetIp = ip, targetPort = port, token = tok;
}

void BipEar::holdStarted()
{
    pressOwned = true; // até soltar: o "segurou demais, desliga" não vale para este aperto
    releasedAt = 0;
    enabled = true;
    setIntervalFromNow(30);
    if (state != PARADO)
        return;
    state = SEGURANDO;
    holdAt = millis();
}

void BipEar::click()
{
    stopFlag = true;
}

int32_t BipEar::runOnce()
{
    // o aperto "é nosso" até um pouco depois de soltar: o aviso de desligar do Meshtastic chega no soltar
    if (pressOwned) {
        if (digitalRead(BUTTON_PIN) == LOW)
            releasedAt = 0;
        else if (!releasedAt)
            releasedAt = millis() ? millis() : 1;
        else if (millis() - releasedAt > 400)
            pressOwned = false;
    }
    if (state == SEGURANDO) {
        const bool held = digitalRead(BUTTON_PIN) == LOW; // o botão da Heltec liga o pino ao GND
        if (!held) { // soltou antes dos 2 s: é o toque longo de sempre, abre o menu
            state = PARADO;
#if HAS_SCREEN
            graphics::menuHandler::bipBaseMenu();
#endif
            return disable();
        }
        if (millis() - holdAt >= HOLD_MS) {
            start();
            return 30;
        }
        return 30;
    }
    if (state == OUVINDO) {
        if (running)
            return pressOwned ? 30 : 100;
        state = PARADO; // a tarefa do microfone terminou
#if HAS_SCREEN
        graphics::BipFace::setEar("");
        if (screen)
            screen->focusBip();
#endif
        if (result == 2)
            banner("Não ouvi ninguém falar");
        else if (result == 3)
            banner("O microfone não respondeu:\nconfira os fios");
        else if (result == 4)
            banner("Perdi o Wi-Fi no meio");
        vibra(result == 1 ? BipVibra::TOQUE : BipVibra::DUPLO);
        return pressOwned ? 30 : disable();
    }
    return pressOwned ? 30 : disable();
}

void BipEar::start()
{
    state = PARADO;
#if HAS_SCREEN
    if (!graphics::BipFace::bipLinked()) {
        banner("O Bip não está\nligado na placa");
        vibra(BipVibra::DUPLO);
        return;
    }
#endif
#if HAS_WIFI
    if (!isWifiAvailable() || WiFi.status() != WL_CONNECTED) {
        banner("Ligue o Wi-Fi da placa\n(veja o README)");
        vibra(BipVibra::DUPLO);
        return;
    }
#else
    banner("Esta placa não tem Wi-Fi");
    return;
#endif
    if (!targetIp || !targetPort) {
        banner("O Bip ainda não mandou\npara onde vai a voz");
        vibra(BipVibra::DUPLO);
        return;
    }
    stopFlag = false;
    result = 0;
    capToken = token; // o token e a chave desta fala, juntos: o Bip pode mandar outro par enquanto ela corre
    memcpy(capKey, earKey, sizeof(capKey));
    running = true;
    state = OUVINDO;
    vibra(BipVibra::OUVIR);
#if HAS_SCREEN
    graphics::BipFace::setEar("Pode soltar e falar...");
    if (screen)
        screen->focusBip();
#endif
    // num núcleo e numa tarefa só dela: o laço do Meshtastic (rádio, tela) segue sem esperar o microfone
    if (xTaskCreatePinnedToCore(taskMain, "bipEar", 8192, this, 4, nullptr, 0) != pdPASS) {
        running = false;
        result = 3;
    }
}

void BipEar::taskMain(void *arg)
{
    static_cast<BipEar *>(arg)->capture();
    vTaskDelete(nullptr);
}

void BipEar::capture()
{
#if HAS_WIFI
    i2s_config_t cfg = {};
    cfg.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX);
    cfg.sample_rate = RATE;
    cfg.bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT; // o INMP441 manda 24 bits dentro de 32
    cfg.channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT; // os dois lados: fica com o que tiver som (L/R ligado ao GND ou ao 3V3)
    cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
    cfg.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
    cfg.dma_buf_count = 6;
    cfg.dma_buf_len = 256;
    i2s_pin_config_t pins = {};
    pins.mck_io_num = I2S_PIN_NO_CHANGE;
    pins.bck_io_num = BIP_MIC_SCK;
    pins.ws_io_num = BIP_MIC_WS;
    pins.data_out_num = I2S_PIN_NO_CHANGE;
    pins.data_in_num = BIP_MIC_SD;
    if (i2s_driver_install(I2S_NUM_0, &cfg, 0, nullptr) != ESP_OK) {
        result = 3;
        running = false;
        return;
    }
    if (i2s_set_pin(I2S_NUM_0, &pins) != ESP_OK) {
        i2s_driver_uninstall(I2S_NUM_0);
        result = 3;
        running = false;
        return;
    }
    gpio_pulldown_en((gpio_num_t)BIP_MIC_SD); // o lado vazio do I2S (e um microfone desligado) lê zero, não ruído

    static int32_t raw[BLOCK * 2];               // estático: a pilha da tarefa é pequena
    static uint8_t pkt[sizeof(Head) + BLOCK * 2 + MAC_BYTES];
    uint8_t key[32];
    memcpy(key, capKey, sizeof(key)); // (copiados no start(), junto com o token: um par só)
    auto seal = [&](size_t len) -> size_t { // a assinatura vai no fim do pacote
        uint8_t mac[32];
        hmacRaw(key, sizeof(key), pkt, len, mac);
        memcpy(pkt + len, mac, MAC_BYTES);
        return len + MAC_BYTES;
    };
    Head *h = reinterpret_cast<Head *>(pkt);
    memcpy(h->magic, "BIPA", 4);
    h->token = capToken;
    h->khz = RATE / 1000;
    int16_t *out = reinterpret_cast<int16_t *>(pkt + sizeof(Head));
    WiFiUDP udp;
    const IPAddress dest(targetIp);

    int side = -1;            // 0 = esquerdo, 1 = direito (decidido pelo som dos primeiros blocos)
    uint64_t sideSum[2] = {0, 0};
    float prevX = 0, prevY = 0; // tira o nível DC do microfone
    float floorRms = 1e9f;
    int blocks = 0, speech = 0, quiet = 0, silent = 0;
    bool anyData = false;
    uint16_t seq = 0;

    while (!stopFlag && blocks < MAX_BLOCKS) {
        size_t got = 0;
        if (i2s_read(I2S_NUM_0, raw, sizeof(raw), &got, pdMS_TO_TICKS(200)) != ESP_OK || got == 0)
            continue;
        const int frames = got / 8;
        blocks++;
        // espera o microfone acordar; depois escolhe o lado pelo som dos blocos seguintes
        if (side < 0) {
            if (blocks <= SKIP_BLOCKS)
                continue;
            for (int i = 0; i < frames; i++) {
                sideSum[0] += (uint64_t)abs(raw[2 * i] >> 13);
                sideSum[1] += (uint64_t)abs(raw[2 * i + 1] >> 13);
            }
            if (blocks < SKIP_BLOCKS + SIDE_BLOCKS)
                continue;
            side = sideSum[1] > sideSum[0] ? 1 : 0;
            anyData = sideSum[0] + sideSum[1] > 0;
            if (!anyData) // só zeros: o SD não está ligado (ou o microfone sem energia)
                break;
        }
        double energy = 0;
        for (int i = 0; i < frames; i++) {
            const float x = (float)(raw[2 * i + side] >> 13); // 24 bits no topo de 32 → satura só acima de ~100 dB SPL
            const float y = x - prevX + 0.995f * prevY;
            prevX = x, prevY = y;
            int32_t s = (int32_t)y;
            s = s > 32767 ? 32767 : s < -32768 ? -32768 : s;
            out[i] = (int16_t)s;
            energy += (double)s * s;
        }
        const float rms = sqrtf(energy / (frames ? frames : 1));
        if (blocks < SKIP_BLOCKS + SIDE_BLOCKS + 8 && rms < floorRms)
            floorRms = rms; // o piso de ruído: os primeiros instantes, já com o microfone acordado
        // voz: 3× o piso da sala, e no mínimo ~58 dB SPL (fala normal a 1 m passa de 60)
        const bool voice = rms > (floorRms * 3.0f > 120.0f ? floorRms * 3.0f : 120.0f);
        if (voice)
            speech++, quiet = 0;
        else if (speech)
            quiet++;
        silent = speech ? 0 : silent + 1;

        h->seq = seq++;
        h->flags = seq == 1 ? 1 : 0;
        if (WiFi.status() != WL_CONNECTED) {
            result = 4;
            break;
        }
        const size_t plen = seal(sizeof(Head) + frames * 2);
        udp.beginPacket(dest, targetPort);
        udp.write(pkt, plen);
        udp.endPacket();

        if (speech >= 3 && quiet >= SILENCE_BLOCKS)
            break; // falou e parou
        if (!speech && silent >= NO_SPEECH_BLOCKS)
            break; // ninguém falou
    }
    i2s_driver_uninstall(I2S_NUM_0);

    if (result != 4) {
        if (!anyData)
            result = 3;
        else
            result = speech >= 3 ? 1 : 2;
    }
    // o fim (três vezes: é UDP), com o motivo
    h->seq = seq;
    h->flags = 2 | (result == 1 ? 0 : 4);
    const size_t elen = seal(sizeof(Head));
    for (int i = 0; i < 3 && WiFi.status() == WL_CONNECTED; i++) {
        udp.beginPacket(dest, targetPort);
        udp.write(pkt, elen);
        udp.endPacket();
        vTaskDelay(pdMS_TO_TICKS(20));
    }
#else
    result = 3;
#endif
    running = false;
}

// ---------------------------------------------------------------- a voz (Bip → Wi‑Fi → alto-falante I2S)
namespace
{
constexpr int V_BLOCK = 512;         // amostras por pacote, no máximo (32 ms a 16 kHz)
constexpr uint32_t V_GAP_MS = 700;   // sem pacote por esse tempo no meio de uma fala: acabou (o fim se perdeu)
constexpr uint32_t V_DRAIN_MS = 260; // o que ainda está na fila do I2S quando chega o fim
constexpr uint32_t V_PINS_MS = 30000; // o teste dos fios: os três pinos do alto-falante ficam em 3,3 V por esse tempo
constexpr uint8_t VF_END = 2, VF_PINS = 8;
// Fora de uma fala os três pinos ficam em 0 V (parados, não soltos); no teste dos fios, em 3,3 V. Com `only` (1 BCLK,
// 2 LRC, 3 DIN) só esse sobe e os outros dois ficam em 0 V: é como se acha dois fios trocados entre si.
void spkPins(bool high, uint8_t only = 0)
{
    uint8_t n = 0;
    for (int p : {BIP_SPK_BCLK, BIP_SPK_LRC, BIP_SPK_DIN}) {
        n++;
        pinMode(p, OUTPUT);
        digitalWrite(p, (high && (!only || only == n)) ? HIGH : LOW);
    }
}
void micPins(bool high) // o teste dos fios vale também para o microfone: SCK e WS em 3,3 V, e o SD puxado para 3,3 V
{
    for (int p : {BIP_MIC_SCK, BIP_MIC_WS}) {
        pinMode(p, OUTPUT);
        digitalWrite(p, high ? HIGH : LOW);
    }
    // o SD é a saída do microfone: aqui só um resistor interno o puxa (sem relógio o microfone o deixa solto)
    pinMode(BIP_MIC_SD, high ? INPUT_PULLUP : INPUT_PULLDOWN);
}
#pragma pack(push, 1)
struct VHead {
    char magic[4];
    uint32_t token;
    uint32_t stream;
    uint16_t seq;
    uint8_t flags;
    uint8_t khz;
};
// O que a placa conta de volta a quem mandou a voz (no fim de cada fala, e no máximo 1×/s quando recusa pacotes): sem
// isso, um alto-falante mudo não diz se a voz nem chegou, se a chave não bateu ou se foi o I2S.
struct VStat {
    char magic[4]; // "BIPS"
    uint32_t stream;
    uint16_t played, noToken, badMac, stale, i2sFail;
    uint8_t i2s; // 0 nunca abriu, 1 abriu, 2 a instalação falhou, 3 os pinos falharam
    uint8_t listening;
};
#pragma pack(pop)
portMUX_TYPE voiceMux = portMUX_INITIALIZER_UNLOCKED;
VStat vstat = {{'B', 'I', 'P', 'S'}, 0, 0, 0, 0, 0, 0, 0, 0};
} // namespace

BipVoice::BipVoice()
{
#if HAS_WIFI
    // uma tarefa só dela, no núcleo 0: fica parada no recvfrom e não custa nada ao laço do Meshtastic
    xTaskCreatePinnedToCore(taskMain, "bipVoice", 8192, this, 3, nullptr, 0);
#endif
}

void BipVoice::setToken(uint32_t tok)
{
    char msg[24];
    snprintf(msg, sizeof(msg), "voz %08lx", (unsigned long)tok);
    uint8_t key[32];
    if (!tok || !secretMac(msg, key))
        return;
    portENTER_CRITICAL(&voiceMux);
    if (keys[0].token != tok) {
        keys[1] = keys[0];
        keys[0].token = tok;
        memcpy(keys[0].key, key, sizeof(key));
    }
    portEXIT_CRITICAL(&voiceMux);
}

void BipVoice::taskMain(void *arg)
{
    static_cast<BipVoice *>(arg)->run();
    vTaskDelete(nullptr);
}

bool BipVoice::begin(int rate)
{
    i2s_config_t cfg = {};
    cfg.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_TX);
    cfg.sample_rate = rate;
    cfg.bits_per_sample = I2S_BITS_PER_SAMPLE_16BIT;
    cfg.channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT; // os dois lados iguais: com o SD solto o MAX98357A toca a média deles
    cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
    cfg.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
    cfg.dma_buf_count = 6; // ~190 ms de fila: cobre o atraso do Wi‑Fi sem gastar a memória da placa
    cfg.dma_buf_len = 512;
    cfg.tx_desc_auto_clear = true; // faltou pacote: silêncio, não o último pedaço repetido
    i2s_pin_config_t pins = {};
    pins.mck_io_num = I2S_PIN_NO_CHANGE;
    pins.bck_io_num = BIP_SPK_BCLK;
    pins.ws_io_num = BIP_SPK_LRC;
    pins.data_out_num = BIP_SPK_DIN;
    pins.data_in_num = I2S_PIN_NO_CHANGE;
    if (i2s_driver_install(I2S_NUM_1, &cfg, 0, nullptr) != ESP_OK) { // (o microfone usa o I2S 0)
        vstat.i2s = 2, vstat.i2sFail++;
        return false;
    }
    if (i2s_set_pin(I2S_NUM_1, &pins) != ESP_OK) {
        i2s_driver_uninstall(I2S_NUM_1);
        vstat.i2s = 3, vstat.i2sFail++;
        return false;
    }
    i2s_zero_dma_buffer(I2S_NUM_1);
    vstat.i2s = 1;
    on = true;
    return true;
}

void BipVoice::end(bool drain)
{
    if (!on)
        return;
    if (drain)
        vTaskDelay(pdMS_TO_TICKS(V_DRAIN_MS)); // deixa tocar o que já está na fila
    i2s_zero_dma_buffer(I2S_NUM_1);
    i2s_driver_uninstall(I2S_NUM_1); // sem relógio o MAX98357A desliga sozinho: nada de chiado entre as falas
    spkPins(false);
    on = false;
}

void BipVoice::run()
{
#if HAS_WIFI
    static uint8_t pkt[sizeof(VHead) + V_BLOCK * 2 + MAC_BYTES + 8];
    static int16_t stereo[V_BLOCK * 2];
    int sock = -1;
    uint32_t stream = 0;  // a fala mais nova já vista: uma mais velha (ou repetida) não toca
    uint32_t nextSeq = 0; // dentro da fala, só para a frente
    uint32_t lastAt = 0, toldAt = 0;
    uint32_t pinsUntil = 0; // o teste dos fios em curso (até quando)
    spkPins(false);
    struct sockaddr_in from = {};
    auto tell = [&]() { // o diagnóstico, para quem mandou o último pacote
        vstat.stream = stream;
        vstat.listening = bipEar && bipEar->listening();
        sendto(sock, &vstat, sizeof(vstat), 0, (struct sockaddr *)&from, sizeof(from));
        toldAt = millis();
    };
    auto refuse = [&](uint16_t &count) { // um pacote que não vale: conta, e avisa no máximo 1×/s
        count++;
        if (millis() - toldAt > 1000)
            tell();
    };
    for (;;) {
        if (!isWifiAvailable() || WiFi.status() != WL_CONNECTED) {
            end(false);
            if (sock >= 0)
                closesocket(sock), sock = -1;
            vTaskDelay(pdMS_TO_TICKS(1000));
            continue;
        }
        if (sock < 0) {
            sock = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
            struct sockaddr_in addr = {};
            addr.sin_family = AF_INET;
            addr.sin_port = htons(BIP_VOICE_PORT);
            addr.sin_addr.s_addr = htonl(INADDR_ANY);
            struct timeval tv = {0, 250000};
            if (sock < 0 || bind(sock, (struct sockaddr *)&addr, sizeof(addr)) != 0 ||
                setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv)) != 0) {
                if (sock >= 0)
                    closesocket(sock), sock = -1;
                vTaskDelay(pdMS_TO_TICKS(2000));
                continue;
            }
        }
        socklen_t fromLen = sizeof(from);
        const int n = recvfrom(sock, pkt, sizeof(pkt), 0, (struct sockaddr *)&from, &fromLen);
        const uint32_t now = millis();
        if (pinsUntil && (int32_t)(now - pinsUntil) >= 0) { // o teste dos fios acabou
            spkPins(false);
            if (!(bipEar && bipEar->listening()))
                micPins(false);
            pinsUntil = 0;
        }
        if (n <= 0) {
            if (on && now - lastAt > V_GAP_MS) {
                end(false);
                tell();
            }
            continue;
        }
        if ((size_t)n < sizeof(VHead) + MAC_BYTES)
            continue;
        const VHead *h = reinterpret_cast<const VHead *>(pkt);
        if (memcmp(h->magic, "BIPV", 4) != 0 || !h->token)
            continue;
        uint8_t key[32];
        bool known = false;
        portENTER_CRITICAL(&voiceMux);
        for (const Key &k : keys)
            if (k.token == h->token) {
                memcpy(key, k.key, sizeof(key));
                known = true;
                break;
            }
        portEXIT_CRITICAL(&voiceMux);
        if (!known) {
            refuse(vstat.noToken);
            continue;
        }
        const size_t body = (size_t)n - MAC_BYTES;
        uint8_t mac[32], diff = 0;
        if (!hmacRaw(key, sizeof(key), pkt, body, mac))
            continue;
        for (size_t i = 0; i < MAC_BYTES; i++)
            diff |= (uint8_t)(mac[i] ^ pkt[body + i]);
        if (diff) {
            refuse(vstat.badMac);
            continue;
        }
        if (h->stream < stream || (h->stream == stream && h->seq < nextSeq)) {
            if (!(h->flags & 2)) // (as cópias do fim são esperadas)
                refuse(vstat.stale);
            continue; // fala velha, ou pacote repetido / fora de ordem
        }
        if (h->stream != stream) { // outra fala: a anterior para aqui
            end(false);
            stream = h->stream;
        }
        nextSeq = (uint32_t)h->seq + 1;
        lastAt = now;
        if (h->flags & VF_PINS) { // o teste dos fios: os três pinos em 3,3 V parados, para medir com o multímetro
            end(false);
            uint8_t only = (h->khz >= 1 && h->khz <= 3) ? h->khz : 0; // no teste, o campo dos kHz escolhe um pino só
            spkPins(true, only);
            if (!(bipEar && bipEar->listening())) // (a escuta em curso fica com os pinos dela)
                micPins(!only);
            pinsUntil = (now + V_PINS_MS) ? (now + V_PINS_MS) : 1;
            nextSeq = 0x10000;
            tell();
            continue;
        }
        if (pinsUntil) // durante o teste a placa não toca
            continue;
        if (bipEar && bipEar->listening()) { // a placa está ouvindo alguém: não toca por cima
            end(false);
            continue;
        }
        const size_t frames = (body - sizeof(VHead)) / 2;
        const int rate = (int)h->khz * 1000;
        if (frames && frames <= (size_t)V_BLOCK && rate >= 8000 && rate <= 48000 && (on || begin(rate))) {
            const int16_t *in = reinterpret_cast<const int16_t *>(pkt + sizeof(VHead));
            for (size_t i = 0; i < frames; i++)
                stereo[2 * i] = stereo[2 * i + 1] = in[i];
            size_t wrote = 0;
            i2s_write(I2S_NUM_1, stereo, frames * 4, &wrote, pdMS_TO_TICKS(300));
            if (wrote)
                vstat.played++;
        }
        if (h->flags & 2) { // o fim: as cópias dele (é UDP) já não passam
            end(true);
            nextSeq = 0x10000;
            tell();
        }
    }
#endif
}
