// bip-node: o batimento assinado. O pacote é um texto JSON montado em ordem fixa; a assinatura (`sig`) são os
// 8 primeiros bytes, em hex, do HMAC-SHA256 com a chave da placa sobre o texto do `{` até logo antes de `,"sig":"`.
// Assina-se o texto como vai: não há canonicalização. `brain/boards/link.py` confere do outro lado.
//
// Não depende do Arduino: fora da placa compila no Mac (CommonCrypto) para conferir o vetor de teste.
#pragma once

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#if defined(ESP32)
#include <mbedtls/md.h>
#elif defined(ESP8266)
#include <bearssl/bearssl_hmac.h>
#elif defined(__APPLE__)
#include <CommonCrypto/CommonHMAC.h>
#else
#error "assina.h: falta um HMAC-SHA256 para esta plataforma"
#endif

static void hmac256(const uint8_t *chave, size_t nChave, const uint8_t *msg, size_t nMsg, uint8_t out[32]) {
#if defined(ESP32)
  memset(out, 0, 32);
  mbedtls_md_hmac(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), chave, nChave, msg, nMsg, out);
#elif defined(ESP8266)
  br_hmac_key_context kc;
  br_hmac_context ctx;
  br_hmac_key_init(&kc, &br_sha256_vtable, chave, nChave);
  br_hmac_init(&ctx, &kc, 0);
  br_hmac_update(&ctx, msg, nMsg);
  br_hmac_out(&ctx, out);
#else
  CCHmac(kCCHmacAlgSHA256, chave, nChave, msg, nMsg, out);
#endif
}

// `out` recebe 2n caracteres minúsculos e o zero final.
static void paraHex(const uint8_t *p, size_t n, char *out) {
  static const char D[] = "0123456789abcdef";
  for (size_t i = 0; i < n; i++) {
    out[2 * i] = D[p[i] >> 4];
    out[2 * i + 1] = D[p[i] & 15];
  }
  out[2 * n] = 0;
}

// A chave chega como exatamente 32 hex (maiúsculas ou minúsculas).
static bool deHex16(const char *s, uint8_t out[16]) {
  if (!s || strlen(s) != 32) return false;
  for (int i = 0; i < 32; i++) {
    char c = s[i];
    int v = (c >= '0' && c <= '9') ? c - '0' : (c >= 'a' && c <= 'f') ? c - 'a' + 10 : (c >= 'A' && c <= 'F') ? c - 'A' + 10 : -1;
    if (v < 0) return false;
    if (i % 2 == 0) out[i / 2] = (uint8_t)(v << 4);
    else out[i / 2] |= (uint8_t)v;
  }
  return true;
}

static void assina(const uint8_t chave[16], const char *corpo, size_t n, char sig[17]) {
  uint8_t mac[32];
  hmac256(chave, 16, (const uint8_t *)corpo, n, mac);
  paraHex(mac, 8, sig);
}

// O começo de todo batimento, na ordem do protocolo: fw, id, funcao, up, b, seq, rssi. Não fecha a chave: depois
// vêm os campos da função (cada um começando com vírgula) e, por último, `fecha`. Devolve o tamanho, 0 se não coube.
static int cabecalho(char *buf, size_t cap, const char *fw, const char *id, const char *funcao, unsigned long up,
                     unsigned long boot, unsigned long seq, int rssi) {
  int n = snprintf(buf, cap, "{\"fw\":\"%s\",\"id\":\"%s\",\"funcao\":\"%s\",\"up\":%lu,\"b\":%lu,\"seq\":%lu,\"rssi\":%d", fw, id, funcao,
                   up, boot, seq, rssi);
  return (n > 0 && (size_t)n < cap) ? n : 0;
}

// Assina os `n` bytes já escritos e acrescenta `,"sig":"<16 hex>"}`. Devolve o tamanho final, 0 se não coube.
static int fecha(char *buf, int n, size_t cap, const uint8_t chave[16]) {
  char sig[17];
  if (n <= 0 || (size_t)n + 27 > cap) return 0;
  assina(chave, buf, (size_t)n, sig);
  return n + snprintf(buf + n, cap - (size_t)n, ",\"sig\":\"%s\"}", sig);
}

// Vetor de teste do protocolo (README.md). O comando `autoteste` assina este corpo com esta chave e o Bip compara
// com "3ffa70ccae8f5a95": prova que o HMAC desta placa bate com o do Bip antes de ela receber a rede.
static const uint8_t TESTE_CHAVE[16] = {0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x0e, 0x0f};
static const char TESTE_CORPO[] =
  "{\"fw\":\"bip-node/1.0\",\"id\":\"5ce522750714\",\"funcao\":\"gas\",\"up\":61,\"b\":7,\"seq\":57,\"rssi\":-61,"
  "\"estado\":\"ok\",\"raw\":212,\"base\":198,\"limiar\":317";

static void autoteste(char sig[17]) { assina(TESTE_CHAVE, TESTE_CORPO, sizeof(TESTE_CORPO) - 1, sig); }
