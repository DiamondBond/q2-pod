/* Controls → Shortcut Gesture (Centre + Return). Share Shortcut's targets, including card apps by id, without
 * changing either Home row. Only this picker offers the three settings destinations. */
#include "navigation.h"

enum { QUICK = SETTING_N_SHORTCUT, SYSTEM, PLAYBACK, TARGETS };
static const char *const pages[] = { N_("Quick Settings"), N_("System Settings"),
                                     N_("Playback Settings") };
static char app[16] __attribute__((section(".scratch")));

int centre_return_target(void) {
    int s = config_value("Q2POD", "CENTRERETURN", TARGETS, QUICK);
    if (s == SHORTCUT_APP) {
        char id[256] = "";
        toolsReadConfig("/mnt/data/config.ini", "Q2POD", "CENTRERETURN_APP", id, "");
        if (!valid_id(id)) return QUICK;
        tk_snprintf(app, sizeof app, "%s", id);
    } else if (s < QUICK && !shortcut_names[s])
        return QUICK;
    return s;
}

int centre_return_rows(widget_t *view, int (*press)(void *, event_t *), const char **chosen) {
    int s = centre_return_target();
    for (int i = QUICK; i < TARGETS; ++i) pick_row(view, s == i, tr(pages[i - QUICK]), press, i);
    *chosen = app;
    return s;
}
int centre_return_set(int target, const char *id) {
    if ((id && toolsWriteConfig("/mnt/data/config.ini", "Q2POD", "CENTRERETURN_APP", id)) ||
        write_int_config(target, "Q2POD", "CENTRERETURN")) {
        toast(tr("Could not save setting"));
        return 0;
    }
    return 1;
}

void centre_return_open(widget_t *top, int target) {
    const char *page = widget_get_prop_str(top, "name", "");
    if (!tk_strcmp(page, "statusbar_dialog"))
        dialog_quit(top, 0);
    else if (target == QUICK)
        quick_pull();
    else if (target == SYSTEM) {
        if (tk_strcmp(page, "sysset_page")) navigator_to("systemset/sysset_page");
    } else if (target == PLAYBACK) {
        if (tk_strcmp(page, "playset_page")) navigator_to("playset/playset_page");
    } else
        shortcut_open(target, app, 0, 0);
}
