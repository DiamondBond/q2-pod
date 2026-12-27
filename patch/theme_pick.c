/* Appearance → Theme's installed themes (settings.c ringnav_display, after the built-ins): each
 * folder .q2/themes/<id> on the card (or Q2Pod/themes/<id>, until it is moved; id as a card app's,
 * valid_id) whose theme.txt is one to pick (card_theme_head: whole, a name, and a base that takes a
 * card theme's colours), by its name;
 * then "Theme" while the Studio's file applies, or is on the card beside a pick. The row ticked
 * is what this start runs (card_theme_on): the pick (IPOD THEME_ID names it), else "Theme", else
 * the built-in. A pick copies the theme's files to /mnt/data (copies), names it in THEME_ID, writes
 * its base as THEME with its preset, then its home and clock lines (pick_lines), and restarts
 * (card_theme_load reads the copy). "Theme" ends a pick and restarts. The App Store's worker
 * keeps the pick's copies in step with its theme (theme_sync, theme_removing).
 * Variant's rows (theme_variant_rows) pick among a collection's variants, merged over its theme.txt
 * (variant_text). A bundle stages its dark palette in CT_PICK and its light one in CT_PAIR,
 * which also serves as a separate pair's optional partner.
 * ponytail: rows in readdir's order, unsorted, as the Language page's. */
#include "card_paths.h"
#include "navigation.h"

#define TP_MAX 32
/* A pick's files, the theme folder's name and its copy: theme.txt, the one checked, the only one
 * required and CT_MAX at most, first, then the fonts and pictures, CT_FILE_MAX each but the last
 * three's CT_SMALL_MAX (LICENSE.txt is not copied). */
static const char *const copies[][3] = { { "theme.txt", CT_PICK, CT_PAIR },
                                         { "regular.ttf", CT_REGULAR },
                                         { "bold.ttf", CT_BOLD },
                                         { "bar.png", CT_BAR, CT_PAIR ".bar.png" },
                                         { "select.png", CT_SELECT, CT_PAIR ".select.png" },
                                         { "playing.png", CT_PLAYING, CT_PAIR ".playing.png" },
                                         { "backdrop.png", CT_BACKDROP, CT_PAIR ".backdrop.png" },
                                         { "overlay.png", CT_OVERLAY, CT_PAIR ".overlay.png" },
                                         { "mask.png", CT_MASK, CT_PAIR ".mask.png" },
                                         { "motion.png", CT_MOTION, CT_PAIR ".motion.png" },
                                         { "select2.png", CT_SELECT2, CT_PAIR ".select2.png" },
                                         { "marks.png", CT_MARKS, CT_PAIR ".marks.png" } };
#define TP_FILES (sizeof copies / sizeof *copies)
#define TP_LARGE (TP_FILES - 1 - 3) /* theme.txt first, three small sheets last */
/* Left free on /mnt/data (17.7 MB in all) after a pick's copies, for database.db and config.ini
 * to grow. */
#define TP_KEEP_MB 2
/* The rows' ids, a row's ctx its place; on, the ticked one's, -1 none. */
static struct {
    char id[TP_MAX][16];
    int on;
} tp __attribute__((section(".scratch")));

/* The first declared variant is the default. Keep the selected id in the staged copy
 * with its files, so a failed pick changes neither and a plain pick has no extra setting.
 * The App Store's copy uses its own list, separate from the open menu. */
struct variants {
    char id[TV_MAX][16], name[TV_MAX][CT_NAME];
    int n, on;
};
static struct variants menu __attribute__((section(".scratch")));

static void variants(struct variants *v, const char *text, const char *wanted) {
    v->n = v->on = 0;
    for (const char *q = text, *e; *q && v->n < TV_MAX; q = e + 1) {
        for (e = q; *e != '\n'; ++e)
            if (!*e) return;
        if (strncmp(q, "variant ", 8)) continue;
        const char *word = q + 8, *space = word;
        while (space < e && *space != ' ') ++space;
        char *id = v->id[v->n];
        if (space == e || space - word >= 16) continue;
        memcpy(id, word, space - word);
        id[space - word] = 0;
        unsigned len = (unsigned)(e - space - 1) - (e[-1] == '\r');
        if (!valid_id(id) || len >= CT_NAME || !card_words(v->name[v->n], space + 1, len)) continue;
        int i = 0;
        while (i < v->n && strcmp(id, v->id[i])) ++i;
        if (i != v->n) continue;
        if (wanted && !strcmp(id, wanted)) v->on = i;
        ++v->n;
    }
}

/* A bundle names its installed folder. A retired id is only an alias of that bundle.
 * Distinguish a bad declaration (-1) from a plain theme (0). */
int theme_bundle(const char *text, const char *id, char *old) {
    char self[16];
    const char *b = strstr(text, "\nbundle "), *r = strstr(text, "\nreplaces ");
    *old = 0;
    if (!b) return r ? -1 : 0;
    if (strstr(b + 1, "\nbundle ") || strstr(text, "\npair ") || strstr(text, "\nboot ") ||
        !card_theme_words(text, "bundle ", self, sizeof self) || strcmp(self, id))
        return -1;
    if (r && (strstr(r + 1, "\nreplaces ") || !card_theme_words(text, "replaces ", old, 16) ||
              !valid_id(old) || !strcmp(old, id)))
        return -1;
    return 1;
}

/* A variant can supply just pictures, a fragment of theme.txt, or a whole q2theme file.
 * Modes (half 1 or 2) require a palette. Merge the variant last, on both modes. */
static char *variant_text(const char *root, const char *path, const char *id, int half) {
    unsigned size = 0, end = strlen(root);
    while (root[end - 1] == '\n' || root[end - 1] == '\r') --end;
    end -= 3; /* before the checked root's final end */
    char *file = 0;
    if ((half || !card_absent(path)) && !(file = read_all(path, CT_MAX, &size))) return 0;
    const char *s = file ? file : "";
    char *out = 0;
    if ((file && !size) || strlen(s) != size) goto done;
    if (!strncmp(s, "\xef\xbb\xbf", 3)) s += 3, size -= 3;
    while (size && (s[size - 1] == '\r' || s[size - 1] == '\n')) --size;
    int footer = size >= 3 && !memcmp(s + size - 3, "end", 3) && (size == 3 || s[size - 4] == '\n');
    if (half && footer) goto done; /* only a variant may be a whole theme */
    if (footer) size -= 3;
    if (!strncmp(s, "q2theme", 7)) {
        if (!footer || strncmp(s, "q2theme 1", 9)) goto done;
        unsigned head = 9 + (s[9] == '\r');
        if (s[head] != '\n') goto done;
        size -= ++head;
        s += head;
    }
    int shared = id && strstr(root, "\nbundle ");
    for (unsigned i = 0; i < size; ++i) {
        if (i && s[i - 1] != '\n') continue;
        if (!strncmp(s + i, "variant ", 8) || !strncmp(s + i, "pair ", 5) ||
            !strncmp(s + i, "base ", 5) || !strncmp(s + i, "variant-id ", 11) ||
            !strncmp(s + i, "bundle ", 7) || !strncmp(s + i, "replaces ", 9) ||
            (shared && (!strncmp(s + i, "name ", 5) || !strncmp(s + i, "version ", 8) ||
                        !strncmp(s + i, "author ", 7) || !strncmp(s + i, "boot ", 5))))
            goto done;
    }
    unsigned total = end + size + (size && s[size - 1] != '\n') + sizeof "end\n" - 1;
    if (id) total += strlen(id) + sizeof "variant-id \n" - 1;
    if (total > CT_MAX || !(out = calloc(1, total + 1))) goto done;
    memcpy(out, root, end);
    memcpy(out + end, s, size);
    unsigned start = end;
    end += size;
    if (out[end - 1] != '\n') out[end++] = '\n';
    if (half && !card_theme_palette(out + start, half)) {
        free(out);
        out = 0;
    } else if (id)
        tk_snprintf(out + end, total + 1 - end, "variant-id %s\nend\n", id);
    else
        memcpy(out + end, "end\n", sizeof "end\n");
done:
    free(file);
    return out;
}

static const char *const modes[] = { "", "dark", "light" };

/* text[0] borrows root for a plain theme. All other copies belong to the caller. */
static void free_views(char **text, char *root) {
    if (text[0] != root) free(text[0]);
    free(text[1]);
}
static int views(char **text, char *root, int base, const char *folder, int bundle,
                 const char *vid) {
    char path[128], name[CT_NAME];
    text[0] = text[1] = 0;
    for (int i = 0; i <= bundle; ++i) {
        char *b = root;
        if (bundle) {
            tk_snprintf(path, sizeof path, "%s/%s/theme.txt", folder, modes[i + 1]);
            b = variant_text(root, path, 0, i + 1);
        }
        if (b && vid) {
            tk_snprintf(path, sizeof path, "%s/variants/%s/theme.txt", folder, vid);
            char *merged = variant_text(b, path, vid, 0);
            if (b != root) free(b);
            b = merged;
        }
        text[i] = b;
        if (!b || card_theme_head(b, strlen(b), name) != base) return 0;
    }
    return !bundle || card_theme_modes(text[0], text[1]);
}

/* A bundle's larger download budget belongs to separate folders. Check the size of
 * each file before committing a replacement, including pictures in unselected modes. */
enum { ROOT_FILES, MODE_FILES, VARIANT_DIRS, VARIANT_FILES };
static int bundle_folder(const char *folder, int kind, const struct variants *v, unsigned *mask) {
    void *d = opendir(folder);
    if (!d) return 0;
    unsigned files = 0, bytes = 0;
    int ok = 1, content = 0;
    for (struct dirent *e; ok && (e = readdir(d));) {
        const char *name = e->d_name;
        if (!strcmp(name, ".") || !strcmp(name, "..")) continue;
        if (kind == ROOT_FILES && (!strcmp(name, "dark") || !strcmp(name, "light") ||
                                   (v->n && !strcmp(name, "variants"))))
            continue;
        if (kind == VARIANT_DIRS) {
            int i = 0;
            while (i < v->n && strcmp(v->id[i], name)) ++i;
            ok = i < v->n;
            continue;
        }
        unsigned k = 0;
        while (k < TP_FILES && strcmp(name, copies[k][0])) ++k;
        if (kind == MODE_FILES ? k == TP_FILES || !copies[k][2]
                               : k == TP_FILES && strcmp(name, "LICENSE.txt")) {
            ok = 0;
            break;
        }
        char path[128];
        tk_snprintf(path, sizeof path, "%s/%s", folder, name);
        long size = file_size(path);
        unsigned cap = k == TP_FILES   ? 32768
                       : !k            ? CT_MAX
                       : k <= TP_LARGE ? CT_FILE_MAX
                                       : CT_SMALL_MAX;
        if (k < TP_FILES) content = 1;
        *mask |= 1u << k; /* one bit per filename, including the licence */
        ok = size > 0 && (unsigned long)size <= cap && ++files <= TH_FILES &&
             (bytes += (unsigned)size) <= TH_UNPACK_MAX;
    }
    closedir(d);
    return ok && (kind == VARIANT_DIRS || content);
}

/* Overriding a picture still counts once. Eight files at CT_FILE_MAX fit TH_UNPACK_MAX. */
static int view_fits(unsigned mask) {
    unsigned n = 0;
    for (; mask; mask &= mask - 1) ++n;
    return n <= TH_FILES;
}

/* Check every staged combination before replacing an installation. Only the default
 * variant may live entirely in the root. Keep the check separate from the open menu. */
int theme_package_ok(const char *folder, const char *bundle) {
    struct variants v = { 0 };
    char path[128], name[CT_NAME], old[16];
    unsigned n = 0;
    tk_snprintf(path, sizeof path, "%s/theme.txt", folder);
    char *root = read_all(path, CT_MAX, &n);
    int base = root ? card_theme_head(root, n, name) : -1;
    int ok = base >= 0 && theme_bundle(root, bundle ? bundle : "", old) == !!bundle;
    unsigned files[3] = { 0 };
    if (ok) {
        variants(&v, root, 0);
        ok = v.n >= 2 || (bundle && !strstr(root, "\nvariant "));
    }
    if (ok && bundle) {
        int rows = 0;
        for (const char *q = root; (q = strstr(q, "\nvariant ")); ++q) ++rows;
        ok = rows == v.n && !strstr(root, "\nvariant-id ") &&
             bundle_folder(folder, ROOT_FILES, &v, &files[0]);
        for (int i = 1; ok && i < v.n; ++i)
            for (int j = 0; j < i; ++j)
                if (!strcmp(v.name[i], v.name[j])) ok = 0;
        for (int i = 1; ok && i <= 2; ++i) {
            tk_snprintf(path, sizeof path, "%s/%s", folder, modes[i]);
            ok = bundle_folder(path, MODE_FILES, &v, &files[i]);
        }
        if (ok && v.n) {
            tk_snprintf(path, sizeof path, "%s/variants", folder);
            ok = bundle_folder(path, VARIANT_DIRS, &v, 0);
        }
    }
    for (int i = 0; ok && i < (v.n ? v.n : 1); ++i) {
        unsigned shared = files[0];
        if (v.n) {
            tk_snprintf(path, sizeof path, "%s/variants/%s", folder, v.id[i]);
            if ((i && access(path, 0)) || (bundle && (i || !card_absent(path)) &&
                                           !bundle_folder(path, VARIANT_FILES, &v, &shared))) {
                ok = 0;
                break;
            }
        }
        if (!view_fits(shared | files[1]) || !view_fits(shared | files[2])) {
            ok = 0;
            break;
        }
        char *text[2];
        ok = views(text, root, base, folder, !!bundle, v.n ? v.id[i] : 0);
        free_views(text, root);
    }
    free(root);
    return ok;
}

static void discard(int set) {
    for (unsigned k = 0; k < TP_FILES; ++k)
        if (copies[k][set]) unlink(copies[k][set]);
}

static void clear_stage(int set) {
    char tmp[64];
    for (unsigned k = 0; k < TP_FILES; ++k)
        if (copies[k][set]) {
            tk_snprintf(tmp, sizeof tmp, "%s.tmp", copies[k][set]);
            unlink(tmp);
        }
}

/* A bundle's design choice is independent of Light Mode and of its accent. Remember
 * the id at boot so returning to this theme also restores a migrated variant. */
static void bundle_variant(const char *id, char *saved, const char *picked) {
    char key[32];
    tk_snprintf(key, sizeof key, "VARIANT_%s", id);
    *saved = 0;
    toolsReadConfig("/mnt/data/config.ini", "IPOD", key, saved, "");
    if (picked && strcmp(saved, picked))
        toolsWriteConfig("/mnt/data/config.ini", "IPOD", key, picked);
}

/* Variant pictures override a mode's, then the root supplies any shared files. */
static int stage_set(int set, const char *folder, int mode, const char *vid, char *text) {
    char tmp[64], path[128];
    for (unsigned k = 0; k < TP_FILES; ++k) {
        if (!copies[k][set]) continue;
        char *b = text;
        unsigned n = 0;
        if (k) {
            const char *file = copies[k][0];
            if (vid) tk_snprintf(path, sizeof path, "%s/variants/%s/%s", folder, vid, file);
            if (!vid || card_absent(path)) {
                if (mode && copies[k][2])
                    tk_snprintf(path, sizeof path, "%s/%s/%s", folder, modes[mode], file);
                if (!mode || !copies[k][2] || card_absent(path)) {
                    tk_snprintf(path, sizeof path, "%s/%s", folder, file);
                    if (card_absent(path)) continue;
                }
            }
            b = read_all(path, k <= TP_LARGE ? CT_FILE_MAX : CT_SMALL_MAX, &n);
        } else
            n = strlen(text);
        tk_snprintf(tmp, sizeof tmp, "%s.tmp", copies[k][set]);
        int ok = b && blob_io(tmp, tmp, b, n, 1);
        if (k) free(b);
        if (!ok) return 0;
    }
    return 1;
}

/* Stage both modes together while the previous pick is still intact. A separate legacy
 * partner (set 2, no fonts) remains optional. Publish pictures first and CT_PICK last,
 * after saving its id: a power cut among the moves leaves no pick with another's pictures. */
static int copy_set(const char *id, const char *partner, int half, int theme, const char *wanted) {
    int set = partner ? 2 : 1;
    char folder[64], path[128], name[CT_NAME], *text[2] = { 0 };
    for (int i = set; i <= 2; ++i) clear_stage(i);
    if (!card_room("/mnt/data", 1 + TP_KEEP_MB, 0)) return -1;
    tk_snprintf(folder, sizeof folder, "%s/%s", card_theme_dir(id), id);
    tk_snprintf(path, sizeof path, "%s/theme.txt", folder);
    unsigned n = 0;
    char *root = read_all(path, CT_MAX, &n);
    int base = root ? card_theme_head(root, n, name) : -1;
    int bundle = base < 0 ? -1 : theme_bundle(root, id, name);
    struct variants v;
    const char *vid = 0;
    if (!partner && base >= 0) {
        char saved[256];
        if (bundle == 1 && !wanted && strstr(root, "\nvariant ")) {
            bundle_variant(id, saved, 0);
            wanted = saved;
        }
        variants(&v, root, wanted);
        if (v.n) vid = v.id[v.on];
    }
    int ok = bundle >= 0 &&
             (!partner || (!bundle && base == theme && card_theme_pair(root, name) == 3 - half &&
                           !strcmp(name, partner))) &&
             views(text, root, base, folder, bundle, vid) &&
             stage_set(set, folder, bundle, vid, text[0]) &&
             (!bundle || stage_set(2, folder, 2, vid, text[1]));
    free_views(text, root);
    free(root);
    if (!ok || !card_mounted() || !card_room("/mnt/data", TP_KEEP_MB, 0) ||
        (!card_absent(copies[0][set]) && unlink(copies[0][set]))) {
        for (int i = set; i <= 2; ++i) clear_stage(i);
        return -1;
    }
    if (!partner && !bundle) discard(2);
    for (int i = set; i <= set + bundle; ++i)
        for (unsigned k = TP_FILES; k-- > (i == 1);)
            if (copies[k][i]) {
                char tmp[64];
                tk_snprintf(tmp, sizeof tmp, "%s.tmp", copies[k][i]);
                if (rename(tmp, copies[k][i])) {
                    unlink(copies[k][i]);
                    if (!k) return -1;
                }
            }
    return base;
}
void theme_unpick(void) {
    discard(1);
    discard(2);
}

/* A second, optional set, sharing the pick's fonts and layout. Follow one reciprocal link only.
 * A missing partner or too little room for its copies leaves the pick usable on its own. */
static int copy_pair(const char *id, const char *changed, int removing) {
    unsigned n = 0;
    char *b = read_all(CT_PICK, CT_MAX, &n), other[16], name[CT_NAME];
    int base = b ? card_theme_head(b, n, name) : -1;
    int half = base >= 0 ? card_theme_pair(b, other) : 0;
    free(b);
    if (!half || !strcmp(id, other) || (changed && strcmp(changed, other))) return 0;
    if (removing)
        discard(2);
    else if (copy_set(other, id, half, base, 0) < 0)
        return -1;
    unlink(CT_TRY);
    return half;
}
static int pick_copy(const char *id, const char *wanted, int selecting) {
    int base = copy_set(id, 0, 0, 0, wanted);
    if (base < 0) return -1;
    if (selecting) theme_remember(); /* still the running pick's id */
    /* A cut while changing ids leaves no pick, never the new theme with the old theme's
     * preferences, even on the same base. Variants and store refreshes keep the id. */
    char old[256];
    int change = selecting && !wanted;
    if (change) {
        theme_id(old);
        if (toolsWriteConfig("/mnt/data/config.ini", "IPOD", "THEME_ID", id)) {
            unlink(CT_PICK ".tmp");
            return -1;
        }
    }
    if (rename(CT_PICK ".tmp", CT_PICK)) {
        if (change) toolsWriteConfig("/mnt/data/config.ini", "IPOD", "THEME_ID", old);
        return -1;
    }
    unlink(CT_TRY);
    copy_pair(id, 0, 0);
    return base;
}

/* IPOD THEME_ID, the pick's theme, into id (256 bytes, a config line): 1 when it names one. */
int theme_id(char *id) {
    *id = 0; /* stock leaves it alone when the key is missing */
    toolsReadConfig("/mnt/data/config.ini", "IPOD", "THEME_ID", id, "");
    return *id != 0;
}
/* A bundle upgrade switches the copies on a worker. Resolve a retired id from the
 * published copy even before the next start, when the UI can update config.ini. */
static int resolve_id(char *id, const char *text) {
    char self[16], old[16];
    if (!card_theme_words(text, "bundle ", self, sizeof self) || !valid_id(self) ||
        theme_bundle(text, self, old) != 1 || !*old || strcmp(id, old))
        return 0;
    tk_snprintf(id, 256, "%s", self);
    return 1;
}
static int picked_id(char *id) {
    if (!theme_id(id) || !valid_id(id)) return 0;
    unsigned n = 0;
    char *b = read_all(CT_PICK, CT_MAX, &n);
    if (!b) return 0;
    resolve_id(id, b);
    free(b);
    return 1;
}
int theme_picked_bundle(const char *id, char *old) {
    unsigned n = 0;
    char *b = read_all(CT_PICK, CT_MAX, &n);
    int bundle = b && theme_bundle(b, id, old) == 1;
    free(b);
    return bundle;
}
int theme_boot_id(char *id, const char *text) {
    if (!theme_id(id) || !valid_id(id)) return 0;
    if (resolve_id(id, text)) {
        char old[16], key[32];
        card_theme_words(text, "replaces ", old, sizeof old);
        tk_snprintf(key, sizeof key, "BLUR_%d_%s", st.theme, old);
        int mask = config_value("Q2POD", key, 16, -1);
        if (mask >= 0) {
            tk_snprintf(key, sizeof key, "BLUR_%d_%s", st.theme, id);
            write_int_config(mask, "Q2POD", key);
        }
        toolsWriteConfig("/mnt/data/config.ini", "IPOD", "THEME_ID", id);
    }
    char saved[256], vid[16], old[16];
    int bundle = theme_bundle(text, id, old);
    if (bundle == 1 && card_theme_words(text, "variant-id ", vid, sizeof vid) && valid_id(vid))
        bundle_variant(id, saved, vid);
    return bundle >= 0;
}

/* A manual copy may still be in progress. Never let its root alone hide a usable pair. */
static int available(char *root, const char *id, int base, char *old) {
    int bundle = theme_bundle(root, id, old);
    if (bundle != 1) return bundle;
    char folder[64], *text[2];
    tk_snprintf(folder, sizeof folder, "%s/%s", card_theme_dir(id), id);
    int ok = views(text, root, base, folder, 1, 0);
    free_views(text, root);
    return ok ? 1 : -1;
}

/* Only fold an old row into the new one when its own link points back. In particular
 * installing a theme never removes the other folder or anything copied there by hand. */
static int replaces(const char *id, const char *old, int base) {
    char path[96], name[CT_NAME];
    tk_snprintf(path, sizeof path, "%s/%s/theme.txt", card_theme_dir(id), id);
    unsigned n = 0;
    char *b = read_all(path, CT_MAX, &n);
    int ok = b && base >= 0 && card_theme_head(b, n, name) == base &&
             available(b, id, base, name) == 1 && !strcmp(name, old);
    free(b);
    return ok;
}

/* On a manual install (changed == 0), only upgrade separate pairs. A store
 * install also refreshes the current theme or its separate, optional partner. */
static const char *refresh(const char *changed, int removing) {
    char was[256], other[16], name[CT_NAME], vid[16];
    if (!theme_id(was) || !valid_id(was) || access(CT_PICK, 0)) return 0;
    unsigned n = 0;
    char *b = read_all(CT_PICK, CT_MAX, &n);
    if (!b) return N_("Could not save theme");
    resolve_id(was, b);
    int base = card_theme_head(b, n, name);
    int paired = base >= 0 && card_theme_pair(b, other);
    card_theme_words(b, "variant-id ", vid, sizeof vid);
    free(b);
    const char *id = 0;
    if (changed && !strcmp(changed, was))
        id = was;
    else if (paired && !removing) {
        if (!changed && replaces(was, other, base))
            id = was;
        else if ((!changed || !strcmp(changed, other)) && replaces(other, was, base))
            id = other;
    }
    if (!id) {
        if (!changed) return 0;
        int copied = copy_pair(was, changed, removing);
        if (!copied) return 0;
        if (copied < 0) return N_("Could not save theme");
    } else if (removing)
        theme_unpick(), unlink(CT_TRY);
    else if (pick_copy(id, vid, 0) < 0)
        return N_("Could not save theme");
    return removing ? N_("Theme removed. Restart to finish") : N_("Theme saved. Restart to apply");
}
const char *theme_upgrade(void) { return refresh(0, 0); }
const char *theme_sync(const char *id) { return refresh(id, 0); }
const char *theme_removing(const char *id) { return refresh(id, 1); }

/* After its base's preset, a pick's own (FORMAT.md): its copy's last "home split|full" line as
 * Home, "clock off|on" as Time in Title, and "playing left|centred|centred 1.x" as Now Playing
 * layout, written whatever the preset left (it compares with the running values); a last line out
 * of shape, or none, writes nothing. A last "corners R X Y" line turns Rounded Corners on, which
 * its shape shows under. A returning pick (palette >= 0) already has its saved layout and starts on
 * its own saved accent. */
static void pick_lines(int palette) {
    static const struct {
        int setting;
        const char *key, *values[3];
    } says[] = { { SETTING_HOME, "home ", { "split", "full" } },
                 { SETTING_TIMETITLE, "clock ", { "off", "on" } },
                 { SETTING_NPCENTRED, "playing ", { "left", "centred", "centred 1.x" } } };
    unsigned n = 0;
    char *b = read_all(CT_PICK, CT_MAX, &n), words[12];
    for (unsigned k = 0; palette < 0 && b && k < sizeof says / sizeof *says; ++k) {
        if (!card_theme_words(b, says[k].key, words, sizeof words)) continue;
        for (int v = 0; v < 3 && says[k].values[v]; ++v)
            if (!strcmp(words, says[k].values[v]))
                /* Installed themes use the shared keys even when picked from Classic. */
                write_int_config(v, "IPOD", setting_keys[says[k].setting]);
    }
    unsigned char round[3];
    if (palette < 0 && b && card_theme_words(b, "corners ", words, sizeof words) &&
        card_theme_corners(words, round))
        write_int_config(1, "IPOD", option_key(theme(), SETTING_ROUNDED));
    card_theme_accent_restore(palette < 0 ? 0 : palette);
    /* A manual pick shows the selected half. Auto keeps the owner's schedule. */
    char other[16];
    int half = b && st.light != 2 && !access(CT_PAIR, 0) ? card_theme_pair(b, other) : 0;
    if (half) write_int_config(half - 1, "IPOD", "LIGHT");
    free(b);
}
static int save_pick(const char *id, const char *vid) {
    int base;
    /* held for an App Store job (shelf_hold_restart), as every restart asked for: its theme_sync
     * shares pick_copy's files, and a check writes none */
    if (shelf_hold_restart() || !restart_asked()) return 0;
    if ((base = pick_copy(id, vid, 1)) < 0) {
        toast(tr("Could not save theme"));
        return 0;
    }
    pick_lines(restart_into(SETTING_THEME, base, id));
    ringnav_reboot();
    return 0;
}
static int store_pick(void *ctx, event_t *event) {
    int i = (int)(long)ctx;
    return i == tp.on ? 0 : save_pick(tp.id[i], 0);
}

const char *theme_variant_name(void) {
    if (card_theme_on() != 2) return 0;
    unsigned n = 0;
    char *b = read_all(CT_PICK, CT_MAX, &n), id[16];
    if (!b) return 0;
    card_theme_words(b, "variant-id ", id, sizeof id);
    variants(&menu, b, id);
    free(b);
    return menu.n ? menu.name[menu.on] : 0;
}
static int variant_pick(void *ctx, event_t *event) {
    int i = (int)(long)ctx;
    char id[256];
    if (i < 0 || i >= menu.n || i == menu.on || !picked_id(id)) return 0;
    return save_pick(id, menu.id[i]);
}
void theme_variant_rows(widget_t *view) {
    for (int i = 0; i < menu.n; ++i) pick_row(view, menu.on == i, menu.name[i], variant_pick, i);
}

static int studio_pick(void *ctx, event_t *event) {
    if (card_theme_on() == 2) restart_confirm(SETTING_THEME, st.theme);
    return 0;
}

void theme_pick_rows(widget_t *view) {
    char was[256] = "", path[64], name[CT_NAME];
    int on = card_theme_on(), k = 0;
    if (on == 2) picked_id(was);
    tp.on = -1;
    static const char *const dirs[] = { SD_THEMES, OLD_THEMES };
    for (int pass = 0; pass < 2 && k < TP_MAX; ++pass) {
        void *d = opendir(dirs[pass]);
        for (struct dirent *e; d && k < TP_MAX && (e = readdir(d));) {
            unsigned n = 0;
            if (!valid_id(e->d_name) || strcmp(card_theme_dir(e->d_name), dirs[pass])) continue;
            tk_snprintf(path, sizeof path, "%s/%s/theme.txt", dirs[pass], e->d_name);
            char *b = read_all(path, CT_MAX, &n);
            int base = b ? card_theme_head(b, n, name) : -1;
            char other[16];
            if (base >= 0 && (available(b, e->d_name, base, other) < 0 ||
                              (card_theme_pair(b, other) && replaces(other, e->d_name, base))))
                base = -1;
            free(b);
            if (base < 0) continue;
            tk_snprintf(tp.id[k], sizeof tp.id[k], "%s", e->d_name);
            if (!strcmp(was, tp.id[k])) tp.on = k;
            pick_row(view, tp.on == k, name, store_pick, k);
            ++k;
        }
        if (d) closedir(d);
    }
    /* What runs is ticked with no row listed too (the card out, its folder gone): the pick by its
     * name, a row a press leaves (ctx -1, tp.on's), and "Theme" while the Studio file applies. Show
     * "Theme" otherwise only beside a running pick while the Studio's file is on the card, where a
     * press ends the pick (elsewhere a press would do nothing). */
    if (on == 2 && tp.on < 0) pick_row(view, 1, card_theme_name(), store_pick, -1);
    if (on == 1 || (on == 2 && !access(studio_file(), 0)))
        pick_row(view, on == 1, tr("Theme"), studio_pick, 0);
}
