/* Setup (docs/internals.md#setup): the first-run screens Q2 Pod 2.0 opens over Home once. Welcome,
 * Playback, System, Power and Theme, one decision each. A screen is the page's rows built again, a
 * settings screen with Continue selected; the rows are Settings' own (settings.c pod_label and
 * pod_click), and Auto-shutdown's is the Standby page's (system.c). */
#include "navigation.h"

#define SETUP_CONFIG "/mnt/data/config.ini"

/* The screens, in order. Setup writes its key (SU_WELCOME) when it opens; only whether the key is
 * there is read: a key that is missing means Setup has not run. */
enum { SU_WELCOME, SU_PLAYBACK, SU_SYSTEM, SU_POWER, SU_THEME };

static struct {
    widget_t *page;     /* the Setup window, 0 while it is not open */
    widget_t *shutdown; /* Power's Auto-shutdown row's label */
    int screen;         /* the screen on show */
    int next;           /* the screen the timer shows next, or -1 to leave Setup */
    int checked;        /* the key has been read this start: Setup opens at most once */
    int pods[3];        /* each row's Settings row (a POD_* id) on the screen, by index */
    unsigned go;        /* the timer that shows next */
} su __attribute__((section(".scratch")));

/* Stock's and the assets' keys, not literals: tools/langpack.py marks only tr() and N_() literals,
 * and every pack already translates these keys. The assets' keys are their English, so tr() finds
 * them; Power and Auto-shutdown are the keys stock's own pages use for those words, which only
 * stock's path translates (tr_key). */
static const char *const titles[] = { [SU_PLAYBACK] = "Playback",
                                      [SU_SYSTEM] = "System",
                                      [SU_POWER] = "system_powermanager",
                                      [SU_THEME] = "Theme" };
static const char *const shutdown_caption = "standbyoff_saver";

/* The Theme rows' detail lines, in the picker's order: each theme's words in the user guide. */
static const char *const lines[THEME_N] = {
    N_("Pill-shaped bars and rounded tiles"),
    N_("Full-width bars in the accent colour"),
    N_("The iPod look: a glossy bar, smaller rows"),
    N_("Classic with flat Quick Settings and prompts"),
};

static void screen_show(void);
/* A screen change or Setup's end runs from the next UI pass, not in the click that asks for it: the
 * rebuild would free the row being clicked (radio.c's later). It waits while another window is over
 * Setup: Centre's click runs from a timer, so a Return in that pass arms this one after it, and the
 * click's question (Auto-shutdown's, Restart to apply?) runs the UI loop with that row in use. */
static int step(const void *ctx) {
    if (window_manager_get_top_window(window_manager()) != su.page) return 8; /* RET_REPEAT */
    if (su.next < 0) {
        window_close(su.page);
    } else {
        su.screen = su.next;
        screen_show();
    }
    return 0;
}
static void later(int next) {
    su.next = next;
    rearm(&su.go, step, 0);
}

static int setup_closed(void *ctx, event_t *event) {
    stop_timer(&su.go);
    su.page = su.shutdown = 0;
    return 0;
}
/* Return goes back a screen, and leaves Setup on the first one, as any page does. */
static int setup_keyup(void *ctx, event_t *event) {
    if (I(event, EVENT_KEY) != KEY_RETURN) return 0;
    later(su.screen - 1);
    return STOP;
}

static int next_click(void *ctx, event_t *event) {
    later(su.screen + 1);
    return 0;
}
static int leave_click(void *ctx, event_t *event) {
    later(-1);
    return 0;
}
static int theme_click(void *ctx, event_t *event) {
    if (theme_setup(theme_rows[(int)(long)ctx])) later(-1);
    return 0;
}
static int pod_row_click(void *ctx, event_t *event) {
    return pod_click((void *)(long)su.pods[(int)(long)ctx], event);
}

/* Auto-shutdown's row: Off, 10min, 30min, 1h, then Off, writing the Standby page's own mode and
 * reloading its countdown. A time that is not one of these is shown as it is, and goes to Off. */
static void shutdown_text(void) {
    /* modes run 0 to 10: the unsigned read is the same value */
    int m = (unsigned char)g_savepower_mode;
    char s[96];
    tk_snprintf(s, sizeof s, "%s: %s", tr_key(shutdown_caption),
                (unsigned)m - 1 < SHUTDOWN_TIMES ? tr_key(shutdown_names[m - 1]) : tr("Off"));
    widget_set_text_utf8(su.shutdown, s);
}
static int shutdown_click(void *ctx, event_t *event) {
    /* modes run 0 to 10: the unsigned read is the same value */
    int m = (unsigned char)g_savepower_mode;
    int next = m == 0 ? 4 : m == 4 ? 8 : m == 8 ? 10 : 0;
    /* Off to on asks while Charge Limit is on, as the Standby page does; the question's loop ran
     * under this click, so the mode must still be Off. */
    if (!m && st.charge_limit && (!shutdown_asked() || (signed char)g_savepower_mode)) return 0;
    g_savepower_mode = (unsigned char)next;
    write_int_config(next, "SYSSET", "SAVEPOWERMODE");
    reset_poweroptions_timer(1, 1, 0);
    shutdown_text();
    return 0;
}

/* A Settings row for pod id pod, at index: its label and click are Settings' own. */
static void pod_row(widget_t *view, int index, int pod) {
    su.pods[index] = pod;
    pod_label(widget_get_child(page_row_detail(view, index, "", 0, pod_row_click), 0), pod);
}
static void continue_row(widget_t *view, int index) {
    page_row_detail(view, index, tr("Continue"), 0, next_click);
    ringnav_select(view, index, index + 1);
}

static void screen_welcome(void) {
    widget_t *view = page_list(su.page, su.page, 0, tr("Welcome to Q2 Pod"), 2, 48);
    page_row_detail(view, 0, tr("Get Started"), 0, next_click);
    page_row_detail(view, 1, tr("Skip"), 0, leave_click);
    ringnav_select(view, 0, 2);
}
static void screen_playback(void) {
    widget_t *view = page_list(su.page, su.page, 0, tr(titles[SU_PLAYBACK]), 4, 48);
    pod_row(view, 0, POD_ALBUM_GRID);
    pod_row(view, 1, POD_ARTISTS);
    pod_row(view, 2, POD_COVERMODE);
    continue_row(view, 3);
}
static void screen_system(void) {
    widget_t *view = page_list(su.page, su.page, 0, tr(titles[SU_SYSTEM]), 3, 48);
    pod_row(view, 0, POD_TIME24H);
    pod_row(view, 1, POD_KEYTONE);
    continue_row(view, 2);
}
static void screen_power(void) {
    widget_t *view = page_list(su.page, su.page, 0, tr_key(titles[SU_POWER]), 4, 48);
    su.shutdown = widget_get_child(page_row_detail(view, 0, "", 0, shutdown_click), 0);
    shutdown_text();
    pod_row(view, 1, POD_CHARGE);
    pod_row(view, 2, POD_SMART_WIFI);
    continue_row(view, 3);
}
static void screen_theme(void) {
    widget_t *view = page_list(su.page, su.page, 0, tr(titles[SU_THEME]), THEME_N, 64);
    int running = 0;
    for (int i = 0; i < THEME_N; ++i) {
        if (theme_rows[i] == st.theme) running = i;
        page_row_detail(view, i, themes[theme_rows[i]].name, tr(lines[i]), theme_click);
    }
    ringnav_select(view, running, THEME_N);
}
static void (*const screens[])(void) = { screen_welcome, screen_playback, screen_system,
                                         screen_power, screen_theme };

/* Builds su.screen's rows in the page. */
static void screen_show(void) { screens[su.screen](); }

/* Setup opens over Home: the key is written and Auto-standby turned off first, so a stall after
 * this is not a loop. Writing needs config.ini, as stock's own defaults come from it. */
static void setup_open(void) {
    write_int_config(SU_WELCOME, "Q2POD", "SETUP");
    g_standbyflag = 0;
    write_int_config(0, "SYSSET", "STANDBYMODE");
    su.page = page_open("setup_page", setup_closed, setup_keyup);
    if (!su.page) return;
    su.screen = SU_WELCOME;
    screen_show();
}

/* power_poll, each UI pass: Setup opens on the first pass with Home on top and the screen lit, when
 * config.ini is there and has no key. The key is read once per start (checked): one read decides,
 * and Setup's own write is what keeps it from opening again. */
void setup_poll(void) {
    if (su.checked || su.page || !g_backlight_status) return;
    widget_t *top = window_manager_get_top_window(window_manager());
    if (!top || tk_strcmp(widget_get_prop_str(top, "name", ""), "home_page")) return;
    if (access(SETUP_CONFIG, 0)) return;
    /* toolsReadConfig's line: 255 bytes at most, and "" leaves it alone when missing */
    char v[256] = "";
    toolsReadConfig(SETUP_CONFIG, "Q2POD", "SETUP", v, "");
    su.checked = 1;
    if (!*v) setup_open();
}
