/* GPL-3.0-or-later. Hashes SetupAPI paths exactly as flarm-iq.c does. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <wincrypt.h>
#include <limits.h>
#include <stdio.h>
#include <string.h>
#include "soapy-stable-identity.h"

int frw_rtlsdr_key_from_path(const char *path, char key[69])
{
    HCRYPTPROV provider = 0;
    HCRYPTHASH hash = 0;
    BYTE digest[32];
    DWORD digest_length = sizeof(digest);
    int result = -1;
    if (!path || !*path || !key) return -1;
    if (!CryptAcquireContextA(&provider, NULL, NULL, PROV_RSA_AES,
                              CRYPT_VERIFYCONTEXT | CRYPT_SILENT)) goto done;
    if (!CryptCreateHash(provider, CALG_SHA_256, 0, 0, &hash)) goto done;
    if (!CryptHashData(hash, (const BYTE *)path, (DWORD)strlen(path), 0)) goto done;
    if (!CryptGetHashParam(hash, HP_HASHVAL, digest, &digest_length, 0) ||
        digest_length != sizeof(digest)) goto done;
    memcpy(key, "rtl:", 4);
    for (size_t i = 0; i < sizeof(digest); ++i)
        snprintf(key + 4 + i * 2, 3, "%02x", digest[i]);
    result = 0;
done:
    if (hash) CryptDestroyHash(hash);
    if (provider) CryptReleaseContext(provider, 0);
    return result;
}

int frw_rtlsdr_select_key(const char *const *keys, size_t count,
                          const char *expected_key)
{
    int selected = -1;
    if (!keys || !expected_key || strlen(expected_key) != 68 ||
        memcmp(expected_key, "rtl:", 4) != 0) return -1;
    for (size_t j = 4; j < 68; ++j)
        if (!((expected_key[j] >= '0' && expected_key[j] <= '9') ||
              (expected_key[j] >= 'a' && expected_key[j] <= 'f'))) return -1;
    for (size_t i = 0; i < count; ++i) {
        if (keys[i] && strcmp(keys[i], expected_key) == 0) {
            if (selected >= 0) return -2;
            if (i > INT_MAX) return -3;
            selected = (int)i;
        }
    }
    return selected;
}
