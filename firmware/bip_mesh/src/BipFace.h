// A tela do rosto do Bip no Meshtastic (ver BipFaceCore.h e BipFace.cpp).
#pragma once

#include "configuration.h"
#if HAS_SCREEN

#include <OLEDDisplay.h>
#include <OLEDDisplayUi.h>
#include <stddef.h>

namespace graphics
{
namespace BipFace
{

// Quadros por segundo enquanto o rosto está na tela (as outras telas ficam em 1).
constexpr uint32_t FRAMERATE = 15;

// O Bip conta como ligado por este tempo depois do último comando (ele manda "oi" a cada 30 s).
constexpr uint32_t ONLINE_MS = 75000;

// A tela do rosto: entra na lista de telas como qualquer outra.
void drawBipFrame(OLEDDisplay *display, OLEDDisplayUiState *state, int16_t x, int16_t y);

// Chegou uma mensagem de texto: o rosto fica feliz e mexe a boca.
void noteMessage();

// Um comando do Bip, sem o "B>" da frente (ver BipLink.h): "rosto feliz", "modo pensando", "fala Oi!", "alarme Gás na
// cozinha", "diz texto", "oi Bip", "tchau".
void command(const char *text, size_t len);

// O Bip está mostrando o rosto nesta placa agora? (o espelho do rosto ligado)
bool bipOnline();

// O Bip está ligado na placa agora? (com ou sem o espelho do rosto: é o que o ouvido e o botão precisam)
bool bipLinked();

// A placa está ouvindo para o Bip (segurou o botão 2 s): o rosto fica atento e a linha de baixo diz o que fazer.
// `line` vazio = parou de ouvir.
void setEar(const char *line);

// A tela do rosto está à vista agora (desenhada há pouco)?
bool visible();

} // namespace BipFace
} // namespace graphics

#endif
