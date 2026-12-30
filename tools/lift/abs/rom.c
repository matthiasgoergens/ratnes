#include "rom.h"
#include "../../kit/ines.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint32_t rol32(uint32_t v, int n) {
    return (v << n) | (v >> (32 - n));
}

static void sha1_block(uint32_t h[5], const uint8_t block[64]) {
    uint32_t w[80];
    for (int i = 0; i < 16; i++) {
        w[i] = ((uint32_t)block[i * 4] << 24) |
               ((uint32_t)block[i * 4 + 1] << 16) |
               ((uint32_t)block[i * 4 + 2] << 8) |
               ((uint32_t)block[i * 4 + 3]);
    }
    for (int i = 16; i < 80; i++) {
        w[i] = rol32(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1);
    }
    uint32_t a = h[0], b = h[1], c = h[2], d = h[3], e = h[4];
    for (int i = 0; i < 80; i++) {
        uint32_t f, k;
        if (i < 20) {
            f = (b & c) | ((~b) & d);
            k = 0x5A827999u;
        } else if (i < 40) {
            f = b ^ c ^ d;
            k = 0x6ED9EBA1u;
        } else if (i < 60) {
            f = (b & c) | (b & d) | (c & d);
            k = 0x8F1BBCDCu;
        } else {
            f = b ^ c ^ d;
            k = 0xCA62C1D6u;
        }
        uint32_t tmp = rol32(a, 5) + f + e + k + w[i];
        e = d;
        d = c;
        c = rol32(b, 30);
        b = a;
        a = tmp;
    }
    h[0] += a;
    h[1] += b;
    h[2] += c;
    h[3] += d;
    h[4] += e;
}

void sha1_compute(const uint8_t *data, size_t len, uint8_t out[20]) {
    uint32_t h[5] = {
        0x67452301u, 0xEFCDAB89u, 0x98BADCFEu, 0x10325476u, 0xC3D2E1F0u
    };
    size_t i = 0;
    while (i + 64 <= len) {
        sha1_block(h, data + i);
        i += 64;
    }
    uint8_t tail[128];
    memset(tail, 0, sizeof(tail));
    size_t rem = len - i;
    if (rem > 0) memcpy(tail, data + i, rem);
    tail[rem] = 0x80u;
    size_t pad_len = (rem < 56) ? 64 : 128;
    uint64_t bit_len = (uint64_t)len * 8u;
    for (int j = 0; j < 8; j++) {
        tail[pad_len - 1 - (size_t)j] = (uint8_t)(bit_len >> (j * 8));
    }
    sha1_block(h, tail);
    if (pad_len == 128) sha1_block(h, tail + 64);
    for (int j = 0; j < 5; j++) {
        out[j * 4 + 0] = (uint8_t)(h[j] >> 24);
        out[j * 4 + 1] = (uint8_t)(h[j] >> 16);
        out[j * 4 + 2] = (uint8_t)(h[j] >> 8);
        out[j * 4 + 3] = (uint8_t)(h[j]);
    }
}

void sha1_hex(const uint8_t sha1[20], char out[41]) {
    static const char HEX[] = "0123456789abcdef";
    for (int i = 0; i < 20; i++) {
        out[i * 2]     = HEX[sha1[i] >> 4];
        out[i * 2 + 1] = HEX[sha1[i] & 0x0Fu];
    }
    out[40] = '\0';
}

bool rom_load_bytes(const uint8_t *data, size_t len, NromRom *out, char *err, size_t err_len) {
    KitImage im;
    memset(out, 0, sizeof(*out));
    const char *why = kit_nrom(data, len, &im, out->prg, out->chr);
    if (why) {
        snprintf(err, err_len, "%s", why);
        return false;
    }
    sha1_compute(data, len, out->sha1);
    out->prg_mask = (uint16_t)(im.prg_len - 1u);
    out->has_chr_rom = im.chr_len != 0;
    sha1_compute(out->prg, 32768u, out->prg_sha1);
    return true;
}

bool rom_load_file(const char *path, NromRom *out, char *err, size_t err_len) {
    FILE *f = fopen(path, "rb");
    long sz = -1;
    uint8_t *buf = NULL;
    if (f && !fseek(f, 0, SEEK_END) && (sz = ftell(f)) >= 0 && !fseek(f, 0, SEEK_SET) && (buf = malloc((size_t)sz + 1u)) &&
        fread(buf, 1, (size_t)sz, f) != (size_t)sz) {
        free(buf);
        buf = NULL;
    }
    if (f) fclose(f);
    if (!buf) {
        snprintf(err, err_len, "cannot read ROM file: %s", path);
        return false;
    }
    bool ok = rom_load_bytes(buf, (size_t)sz, out, err, err_len);
    free(buf);
    return ok;
}
