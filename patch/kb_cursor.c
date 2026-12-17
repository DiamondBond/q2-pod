/* The keyboard's space bar as a trackpad: held for KB_HOLD_MS the keys fade, and the finger, now
 * anywhere on the screen, slides the cursor through the text, a character every KB_STEP_PX. Its
 * release types nothing. A shorter press is stock's space.
 * ponytail: the cursor stops with the finger at the screen's edge; a text longer than one slide
 * takes a second. */
#include "navigation.h"

#define KB_HOLD_MS 400
#define KB_POLL_MS 25
#define KB_STEP_PX 10 /* a little under a letter at the boxes' size */
#define KB_FADE 90    /* the keys' opacity, of 255 */

/* kb: the keyboard whose space is down, 0 none. x: the finger's, from the slide's start the one the
 * cursor was last moved at. */
static struct {
    widget_t *kb;
    unsigned timer, at;
    int x, sliding;
} kc;

static void fade(widget_t *kb, int opacity) {
    widget_t *panel = widget_lookup(kb, "panel", 1);
    if (panel) widget_set_opacity(panel, (unsigned)opacity);
}

/* The text box being typed in, 0 for none. */
static widget_t *box(void) {
    input_method_t *im = input_method();
    widget_t *edit = im ? P(im, IM_WIDGET) : (void *)0;
    return edit && !tk_strcmp(widget_get_type(edit), "edit") ? edit : (void *)0;
}

static void put(widget_t *edit, int at) {
    edit_set_cursor(edit, (unsigned)at);
    /* or the next key replaces what focus selected */
    edit_set_select(edit, (unsigned)at, (unsigned)at);
    text_edit_set_caret_visible(P(edit, EDIT_MODEL), 1); /* not in its blink's dark half */
    widget_invalidate_force(edit, (void *)0);
}

static void end(void) {
    if (kc.timer) timer_remove(kc.timer);
    if (kc.sliding) fade(kc.kb, 255);
    memset(&kc, 0, sizeof kc);
}

static int hold_due(const void *info) {
    if (time_now_ms() - kc.at < KB_HOLD_MS) return 8; /* RET_REPEAT */
    /* A letter key's letter is open to the key's next press for 800 ms, which would replace
     * whatever is left of the cursor by then. Its own timer, due now, settles it, and the next
     * poll slides. */
    unsigned letter = (unsigned)I(kc.kb, KB_LETTER_TIMER);
    if (letter) {
        timer_modify(letter, 1);
        return 8;
    }
    kc.timer = 0;
    widget_t *edit = box();
    if (!edit) return 0;
    kc.sliding = 1;
    fade(kc.kb, KB_FADE);
    put(edit, (int)edit_get_cursor(edit));
    return 0;
}

static int space_down(void *kb, event_t *event) {
    end();
    kc.kb = kb;
    kc.x = I(event, EVENT_X);
    kc.at = time_now_ms();
    kc.timer = timer_add(hold_due, 0, KB_POLL_MS);
    return 0;
}

/* The keyboard's own, before its keys': the space bar keeps its grab, so a finger that has left it,
 * or the keyboard, still comes here. */
static int slide(void *kb, event_t *event) {
    if (kb != kc.kb) return 0;
    unsigned type = I(event, EVENT_TYPE);
    if (type == EVT_POINTER_MOVE_BEFORE) {
        int x = I(event, EVENT_X);
        if (!kc.sliding) {
            kc.x = x;
            return 0;
        }
        widget_t *edit = box();
        int by = (x - kc.x) / KB_STEP_PX;
        if (edit && by) {
            const unsigned *text = widget_get_text(edit);
            int at = (int)edit_get_cursor(edit) + by, n = text ? (int)wide_len(text) : 0;
            kc.x += by * KB_STEP_PX;
            put(edit, at < 0 ? 0 : at > n ? n : at);
        }
        return STOP;
    }
    int slid = kc.sliding;
    if (type == EVT_DESTROY) kc.sliding = 0; /* its panel is going too */
    /* first: the abort comes back here */
    end();
    if (!slid || type != EVT_POINTER_UP_BEFORE) return 0;
    unsigned abort_event[12];
    pointer_event_init(abort_event, EVT_POINTER_ABORT, kb, 0, 0);
    widget_dispatch_event_to_target_recursive(kb, (event_t *)abort_event);
    return STOP;
}

/* ringnav_ui_load: a keyboard as it loads, its every page's space. */
void kb_cursor(widget_t *kb) {
    if (tk_strcmp(widget_get_type(kb), "keyboard")) return;
    static const unsigned short kinds[] = { EVT_POINTER_MOVE_BEFORE, EVT_POINTER_UP_BEFORE,
                                            EVT_POINTER_ABORT, EVT_DESTROY };
    widget_t *panel = widget_lookup(kb, "panel", 1);
    for (unsigned p = 0, n = panel ? widget_count_children(panel) : 0; p < n; ++p) {
        widget_t *space = widget_lookup(widget_get_child(panel, p), "space", 1);
        if (space) widget_on(space, EVT_POINTER_DOWN, space_down, kb);
    }
    for (unsigned i = 0; i < sizeof kinds / sizeof *kinds; ++i) widget_on(kb, kinds[i], slide, kb);
}
