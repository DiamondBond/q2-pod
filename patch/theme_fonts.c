/* A picked theme's fonts (docs/internals.md, Themes: Installed themes): the pick's copies of its
 * regular.ttf and bold.ttf (theme_pick.c), each mapped and checked as the CJK font is (face_file:
 * CT_FILE_MAX bytes at most, sfnt_whole), read once at the start after the failed-start guard
 * passes, and only while the pick's copy runs (card_theme_load's ct.store), never because a copy
 * is there. script.c's glyph hook draws a character in them where the face has it: regular's for
 * text asked in stock's default face, bold's for bold and classic-light, regular's there too when
 * the theme has no bold.ttf. A character the face lacks goes the way it went (CJK, a pack's
 * scripts). The faces are named neither default, bold nor classic-light, so script.c's tests on
 * those names never take them. ponytail: the line's height and baseline stay the asked face's
 * (stb's vertical metrics), so FORMAT.md holds a face's ascent near stock's; a glyph that makes
 * stb fault past the guard's first seconds is not counted (the themes repo draws every glyph). */
#include "navigation.h"

static font_t *faces[2]; /* regular's, bold's (regular's without bold.ttf) */

/* card_theme_load: on, the pick's faces, after the guard passes; 0, none (drop) */
void theme_fonts(int on) {
    faces[0] = on ? face_file(CT_REGULAR, "q2-theme", CT_FILE_MAX) : 0;
    faces[1] = on ? face_file(CT_BOLD, "q2-theme", CT_FILE_MAX) : 0;
    if (!faces[1]) faces[1] = faces[0];
}

/* The theme's face to draw chr in for a face asked by name (font_t's name heads it) when it has
 * a glyph for chr (stock's stbtt_FindGlyphIndex on the face's stbtt_fontinfo), else 0. */
font_t *picked_face(const font_t *asked, unsigned chr) {
    const char *name = (const char *)asked;
    font_t *f = !faces[1] || !asked                                       ? 0
                : !strcmp(name, "default")                                ? faces[0]
                : !strcmp(name, "bold") || !strcmp(name, "classic-light") ? faces[1]
                                                                          : 0;
    return f && stbtt_FindGlyphIndex((const char *)f + STB_INFO, (int)chr) ? f : 0;
}
