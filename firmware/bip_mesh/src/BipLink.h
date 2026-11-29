// A ligação da placa com o Bip (o computador de casa, ligado nela pela USB).
//
// O Bip conversa com a placa pela mesma porta USB do app do Meshtastic, com pacotes na porta PRIVATE_APP (256)
// endereçados à própria placa: o Meshtastic entrega esses pacotes aqui dentro, sem transmitir nada pelo rádio.
//
//   Bip → placa  "B>comando argumento"  (só os que vêm pelo cabo/app ligado na placa: from == 0; do rádio, nunca)
//       oi <nome>            sinal de vida (a cada 30 s)            tchau            o Bip vai desligar
//       rosto <expressão>    neutro feliz surpreso curioso sono dormindo triste alerta
//       modo <estado>        parado ouvindo pensando falando
//       fala <frase>         a boca fala e a frase corre na linha de baixo
//       diz <texto>          uma resposta que toma a tela por 12 s
//       alarme <texto>       alarme da casa (a tela pisca); "alarme" sem texto encerra
//       vibra <padrão>       toque, duplo, longo, alarme (o motor de vibração, se houver um ligado)
//       ouvido <ip> <porta> <token> <assinatura>  para onde mandar a voz (UDP pelo Wi‑Fi da placa). A assinatura é o
//                            HMAC-SHA256 (16 primeiros hex) de "<ip> <porta> <token>" com o segredo gravado junto com o
//                            firmware (BipSecret.h, gerado pelo aplicar.py a partir de data/malha/segredo): com o Wi‑Fi
//                            ligado, o Meshtastic aceita comandos de qualquer aparelho da rede (API TCP sem senha), e sem
//                            isso qualquer um poderia mandar a voz para si. O mesmo token abre o alto-falante
//                            (BipVoice): a voz do Bip chega por UDP na porta BIP_VOICE_PORT, assinada
//   placa → Bip  "P>pedido"   casa (menu "Como está a casa?") · chamar (menu "Chamar o Bip")
//
// O motor de vibração (opcional): um motor pequeno de vibracall num módulo com transistor, entrada no GPIO BIP_VIBRA_PIN
// (7, o pino marcado "7" na placa) — ou no pino que estiver em external_notification.output_vibra. A placa vibra quando
// o botão é apertado (um toque leve no clique, um mais firme no toque longo), quando chega a resposta do Bip e no alarme.
#pragma once

#include "SinglePortModule.h"
#include "concurrency/OSThread.h"
#if !MESHTASTIC_EXCLUDE_INPUTBROKER
#include "Observer.h"
#include "input/InputBroker.h"
#endif

#ifndef BIP_VIBRA_PIN
#define BIP_VIBRA_PIN 7
#endif

// O microfone I2S (INMP441 ou parecido): SCK, WS e SD nestes pinos, VDD no 3V3, GND no GND, L/R no GND (ou no 3V3: a
// placa lê os dois canais e fica com o que tiver som).
#ifndef BIP_MIC_SCK
#define BIP_MIC_SCK 4
#endif
#ifndef BIP_MIC_WS
#define BIP_MIC_WS 5
#endif
#ifndef BIP_MIC_SD
#define BIP_MIC_SD 6
#endif

// O ouvido da placa. Na tela do rosto, segurar o botão por 2 s faz a placa ouvir: a voz vai pelo Wi‑Fi (UDP, 16 kHz,
// 16 bits) para o Bip, que transcreve e responde em voz alta. Para sozinha quando a pessoa para de falar (1,2 s de
// silêncio), com um clique, ou em 12 s. Soltar antes dos 2 s abre o menu, como antes.
// Pacote: "BIPA" + token (u32) + sequência (u16) + flags (u8: 1 começo, 2 fim, 4 sem fala) + kHz (u8) + amostras int16.
class BipEar : public concurrency::OSThread
{
  public:
    BipEar();
    void holdStarted(); // toque longo na tela do rosto, com o botão ainda apertado
    void click();       // clique enquanto ouve: manda já
    // Este aperto do botão começou na tela do rosto: o "segurou demais, desliga" do Meshtastic não vale para ele (quem
    // fala segurando o botão passaria dos 3,9 s e desligaria a placa ao soltar).
    bool ownsPress() const { return pressOwned; }
    void setTarget(uint32_t ip, uint16_t port, uint32_t token);
    bool listening() const { return state == OUVINDO; }

  protected:
    int32_t runOnce() override;

  private:
    enum State : uint8_t { PARADO, SEGURANDO, OUVINDO };
    volatile State state = PARADO;
    uint32_t holdAt = 0, releasedAt = 0;
    bool pressOwned = false;
    uint32_t targetIp = 0, token = 0;
    uint8_t earKey[32] = {}; // a chave da voz, derivada do segredo e do token (ver setTarget)
    uint8_t capKey[32] = {}; // o par da fala em curso
    uint32_t capToken = 0;
    uint16_t targetPort = 0;
    volatile bool stopFlag = false, running = false;
    volatile uint8_t result = 0; // 1 mandou, 2 não ouviu fala, 3 o microfone não respondeu
    void start();
    void capture();
    static void taskMain(void *arg);
};

extern BipEar *bipEar;

// O alto-falante I2S (um MAX98357A): BCLK, LRC e DIN nestes pinos, VIN no 5V (só existe com a placa na USB), GND no
// GND; GAIN e SD soltos. Os dois fios do alto-falante (4 ou 8 ohms) vão no borne do módulo.
#ifndef BIP_SPK_BCLK
#define BIP_SPK_BCLK 39
#endif
#ifndef BIP_SPK_LRC
#define BIP_SPK_LRC 40
#endif
#ifndef BIP_SPK_DIN
#define BIP_SPK_DIN 2
#endif
#ifndef BIP_VOICE_PORT
#define BIP_VOICE_PORT 8769 // a porta UDP em que a placa espera a voz do Bip
#endif

// A voz do Bip na placa: o caminho do ouvido ao contrário. Quando o Bip fala, ele manda a fala pelo Wi‑Fi (UDP, 16 kHz,
// 16 bits, um canal) e a placa toca no alto-falante. Só vale o pacote assinado com a chave do token que o Bip passou
// no "ouvido" (HMAC-SHA256 de "voz <token>" com o segredo do firmware) — ninguém da rede fala pela placa — e cada fala
// tem um número que só cresce, então uma fala gravada da rede não toca de novo. Enquanto a placa ouve, não toca.
// Pacote: "BIPV" + token (u32) + fala (u32) + sequência (u16) + flags (u8: 1 começo, 2 fim) + kHz (u8) + amostras int16
// + 8 bytes de assinatura. A flag 8 é o teste dos fios: os três pinos ficam em 3,3 V por 30 s. No fim de cada fala a placa responde a quem mandou com um diagnóstico ("BIPS": pacotes
// tocados, recusados por token, por assinatura, velhos, e o estado do I2S).
class BipVoice
{
  public:
    BipVoice();
    void setToken(uint32_t token); // o token novo do "ouvido" (o de antes ainda vale: a troca pode cruzar com uma fala)
    bool playing() const { return on; }

  private:
    struct Key {
        uint32_t token = 0;
        uint8_t key[32] = {};
    };
    Key keys[2];
    volatile bool on = false;
    void run();
    bool begin(int rate);
    void end(bool drain);
    static void taskMain(void *arg);
};

extern BipVoice *bipVoice;

// Toca padrões no motor de vibração sem travar a placa: cada passo liga ou desliga o pino e marca a próxima volta.
class BipVibra : public concurrency::OSThread
{
  public:
    enum Pattern : uint8_t { TOQUE, FIRME, DUPLO, LONGO, ALARME, OUVIR, DESLIGAR };
    BipVibra();
    void play(Pattern p);

  protected:
    int32_t runOnce() override;

  private:
    uint8_t pin = 0;
    const uint16_t *steps = nullptr; // ms ligado, ms desligado, ligado… (0 encerra)
    uint8_t step = 0;
    void write(bool on);
};

extern BipVibra *bipVibra;

class BipLinkModule : public SinglePortModule
{
  public:
    BipLinkModule();

    // Manda um pedido ao Bip ("casa", "chamar"). Só chega se ele estiver ligado na placa.
    void ask(const char *what);

  protected:
    virtual ProcessMessage handleReceived(const meshtastic_MeshPacket &mp) override;

#if !MESHTASTIC_EXCLUDE_INPUTBROKER
    // o botão da placa: vibra a cada clique
    CallbackObserver<BipLinkModule, const InputEvent *> inputObserver =
        CallbackObserver<BipLinkModule, const InputEvent *>(this, &BipLinkModule::handleInputEvent);

  public:
    int handleInputEvent(const InputEvent *event);
#endif
};

extern BipLinkModule *bipLinkModule;
