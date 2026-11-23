// Gera no notebook os quadros do rosto do Bip, com o mesmo código que vai para a placa (src/BipFaceCore.h).
// Saída: para cada cena, uma linha com o nome e 64 linhas de 128 caracteres ('#' aceso, '.' apagado).
// O preview.py compila, roda e monta uma imagem só. Ver README.md.

#include "../src/BipFaceCore.h"
#include <cstdio>
#include <cstring>

using namespace bipface;

static char fb[Core::H][Core::W + 1];

static void px(int16_t x, int16_t y, void *) { fb[y][x] = '#'; }

static void dump(const char *name, const Core &c)
{
    for (int y = 0; y < Core::H; y++) {
        memset(fb[y], '.', Core::W);
        fb[y][Core::W] = 0;
    }
    c.draw(px, nullptr);
    printf("%s\n", name);
    for (int y = 0; y < Core::H; y++)
        puts(fb[y]);
}

// Anda o relógio de 66 em 66 ms (15 quadros por segundo, como na placa) até `untilMs`.
static void run(Core &c, Inputs &in, uint32_t untilMs)
{
    while (in.nowMs < untilMs) {
        in.nowMs += 66;
        c.update(in);
    }
}

int main()
{
    {
        Core c;
        Inputs in;
        run(c, in, 1500);
        dump("neutro", c);
        run(c, in, 1800 + 70); // o primeiro piscar começa em 1,8 s
        dump("piscando", c);
    }
    {
        Core c;
        Inputs in;
        run(c, in, 1000);
        in.packets++;
        run(c, in, 1700);
        dump("ouviu um pacote (curioso)", c);
    }
    {
        Core c;
        Inputs in;
        run(c, in, 1000);
        in.nodes++;
        run(c, in, 1700);
        dump("no novo (surpreso)", c);
        run(c, in, 4200);
        dump("...e depois feliz", c);
    }
    {
        Core c;
        Inputs in;
        run(c, in, 1000);
        in.messages++;
        run(c, in, 1500);
        dump("mensagem (falando 1)", c);
        run(c, in, 1700);
        dump("mensagem (falando 2)", c);
        run(c, in, 5000);
        dump("mensagem (feliz)", c);
    }
    {
        Core c;
        Inputs in;
        run(c, in, Core::DROWSY_MS + 20000);
        dump("4 min de silencio (sono)", c);
        run(c, in, Core::SLEEP_MS + 20000);
        dump("6 min de silencio (dormindo)", c);
        c.poke(in.nowMs);
        run(c, in, in.nowMs + 400);
        dump("apertou o botao (acorda)", c);
    }
    {
        Core c;
        Inputs in;
        in.radioOk = false;
        run(c, in, 2500);
        dump("radio desligado (triste)", c);
    }
    {
        Core c;
        Inputs in;
        in.battery = 9;
        run(c, in, 2500);
        dump("bateria em 9% (sono)", c);
    }
    // com o Bip ligado na placa (BipLink): ele manda no rosto
    {
        Core c;
        Inputs in;
        in.bip = true;
        in.bipExpr = FELIZ;
        run(c, in, 2500);
        dump("Bip: feliz", c);
        in.bipExpr = NEUTRO;
        in.bipMode = OUVINDO;
        run(c, in, 4500);
        dump("Bip: ouvindo", c);
        in.bipMode = PENSANDO;
        run(c, in, 6500);
        dump("Bip: pensando", c);
        in.bipMode = FALANDO;
        run(c, in, 7400);
        dump("Bip: falando", c);
        in.bipMode = PARADO;
        in.bipExpr = TRISTE;
        run(c, in, 9500);
        dump("Bip: triste", c);
        in.alarm = true;
        run(c, in, 11500);
        dump("alarme da casa", c);
    }
    return 0;
}
