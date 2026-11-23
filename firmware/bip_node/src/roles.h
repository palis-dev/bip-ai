// bip-node: as funções ("roles") que uma placa pode ter. O firmware é um só; qual função roda vem da Config.
//
// Função nova: um arquivo role_xxx.h com as quatro funções e o #define ROLE_XXX, um #include aqui e uma entrada em
// ROLES[]. Do lado do Bip, uma entrada em ROLES de brain/boards/registry.py. O README.md tem o passo a passo.
#pragma once

#include <Arduino.h>

struct Role {
  const char *nome;                             // o que vai em "funcao" (até 12 letras, sem aspas nem barra)
  void (*inicia)();                             // pinos e estado inicial; chamada uma vez no setup
  void (*passo)(uint32_t agora);                // cada volta do loop; não pode bloquear
  int (*campos)(char *buf, size_t cap);         // escreve ,"chave":valor… (começa com vírgula); devolve o tamanho
  bool (*led)(uint32_t agora, uint8_t rgb[3]);  // true = a função manda no LED agora (rgb até 24; no LED único, ≠ 0 acende)
};

// "vazia" (só presença): placa sem sensor ainda. Só o batimento.
static void vaziaInicia() {}
static void vaziaPasso(uint32_t) {}
static int vaziaCampos(char *buf, size_t cap) {
  if (cap) buf[0] = 0;
  return 0;
}
static bool vaziaLed(uint32_t, uint8_t *) { return false; }
#define ROLE_VAZIA {"vazia", vaziaInicia, vaziaPasso, vaziaCampos, vaziaLed}

#include "role_gas.h"

static const Role ROLES[] = {ROLE_VAZIA, ROLE_GAS};
static const size_t N_ROLES = sizeof(ROLES) / sizeof(ROLES[0]);

static const Role *achaRole(const char *nome) {
  for (size_t i = 0; i < N_ROLES; i++)
    if (nome && !strcmp(nome, ROLES[i].nome)) return &ROLES[i];
  return nullptr;
}
