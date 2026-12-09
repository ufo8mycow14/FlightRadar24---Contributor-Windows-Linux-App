/* Native, hardware-free selector tests. GPL-3.0-or-later. */
#include <stdio.h>
#include <string.h>
#include "soapy-stable-identity.h"

static int expect(int condition, const char *name)
{
    if (!condition) fprintf(stderr, "FAIL: %s\n", name);
    else printf("PASS: %s\n", name);
    return condition ? 0 : 1;
}

int main(void)
{
    const char *a = "USB\\VID_0BDA&PID_2838\\000001";
    const char *b = "USB\\VID_0BDA&PID_2838\\000002";
    char ka[69], kb[69];
    const char *original[2];
    const char *reordered[2];
    const char *missing[1];
    const char *duplicate[2];
    int failures = 0;
    if (frw_rtlsdr_key_from_path(a, ka) || frw_rtlsdr_key_from_path(b, kb))
        return 2;
    failures += expect(strlen(ka) == 68 && strncmp(ka, "rtl:", 4) == 0,
                       "key uses rtl: plus 64 lowercase hex characters");
    failures += expect(strcmp(ka, "rtl:5dee75b3a992fa381334d057320a5213b7030e526a4f81babde3920572cedbe0") == 0 &&
                       strcmp(ka, kb) != 0,
                       "known SetupAPI path hashes identically to the app key; distinct path differs");
    original[0] = ka; original[1] = kb;
    reordered[0] = kb; reordered[1] = ka;
    missing[0] = kb;
    duplicate[0] = ka; duplicate[1] = ka;
    failures += expect(frw_rtlsdr_select_key(original, 2, ka) == 0,
                       "selects original inventory index");
    failures += expect(frw_rtlsdr_select_key(reordered, 2, ka) == 1,
                       "same stable key follows a reordered inventory");
    failures += expect(frw_rtlsdr_select_key(missing, 1, ka) == -1,
                       "missing saved key fails closed");
    failures += expect(frw_rtlsdr_select_key(duplicate, 2, ka) == -2,
                       "duplicate saved key fails closed");
    failures += expect(frw_rtlsdr_select_key(original, 2, "rtl:bad") == -1,
                       "malformed key fails closed");
    return failures ? 1 : 0;
}
