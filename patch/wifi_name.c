/* Wi-Fi network names. wpa_supplicant's SCAN_RESULTS escapes a name with printf escapes: a doubled
 * backslash for a backslash, \" for a double quote, \e \n \r \t, and \xHH for other bytes (a UTF-8
 * apostrophe is \xe2\x80\x99). Stock's decoder in networkGetWifiResult (0x5c16bc) reads only \xHH,
 * so a name with a backslash or a double quote kept its escapes, and the name sent to the
 * supplicant was not the network's: wifi_name_scan takes that call (0x5c376c). networkGetSsidList
 * reads a saved name from the config, where the supplicant writes it raw between its quotes, and
 * stock stops at the first quote: wifi_name_close takes that call (0x5c4f20) and gives the last one
 * on the line. A name without an escape or a quote comes out as it went in. */
#include <stddef.h>

/* The caller's name buffer is 129 bytes: 128 for the name and its NUL. A SSID is at most 32 bytes.
 */
#define WIFI_NAME_MAX 128

static int hex_digit(int c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

/* Decodes src, one line of the scan result, into dst as printf_decode would. A decoded NUL, CR or
 * LF ends the name, as does the end of the line. ponytail: a name over 128 bytes is cut there, and
 * a NUL or line break inside a name is cut too (a SSID can hold one; no screen shows it). */
void wifi_name_scan(const char *src, char *dst) {
    unsigned n = 0;
    for (;;) {
        int c = (unsigned char)*src++;
        if (c == '\\' && *src) {
            int e = (unsigned char)*src;
            int h = e == 'x' ? hex_digit((unsigned char)src[1]) : -1;
            int l = h >= 0 ? hex_digit((unsigned char)src[2]) : -1;
            if (l >= 0) {
                c = h * 16 + l;
                src += 3;
            } else if (e == '\\' || e == '"') {
                c = e;
                src++;
            } else if (e == 'e' || e == 'n' || e == 'r' || e == 't') {
                c = e == 'e' ? 27 : e == 'n' ? '\n' : e == 'r' ? '\r' : '\t';
                src++;
            }
            /* any other escape stays as it is: the backslash is copied, and the byte after it on
             * the next pass */
        }
        if (c == 0 || c == '\n' || c == '\r' || n == WIFI_NAME_MAX) break;
        dst[n++] = (char)c;
    }
    dst[n] = 0;
}

/* from is a saved name's second character (stock's strchr searched from there; an empty name's
 * closing quote is the one before it). Returns the last double quote on that config line, its
 * closing quote, so a name with quotes in it is read whole. A line with no quote after the name
 * gets strchr's answer: the first one after from. ponytail: a name with a line break in it is cut
 * at the break, as the config line is read. */
char *wifi_name_close(const char *from) {
    const char *p = from - 1, *last = NULL;
    for (; *p && *p != '\n'; p++)
        if (*p == '"') last = p;
    if (last) return (char *)last;
    for (p = from; *p; p++)
        if (*p == '"') return (char *)p;
    return NULL;
}
