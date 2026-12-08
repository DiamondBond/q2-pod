/* Up Next (docs/internals.md#queue-menu): View Queue's list while a shuffle is on, the tracks
 * played, the one playing and those after it, in play order. View Queue opens it (view_queue),
 * from the hold menu (queue_menu.c qm_run) and from Now Playing's ⋯ page (up_next_more), and
 * ringnav_keylong hands a Play/Pause hold on a row to un_hold. */
#include "navigation.h"

/* Up Next's snapshot cap, at most half of it played rows. ponytail: ringnav navigates at most
 * MAX_ENTRIES (512) rows; a table_client page for more */
#define UP_NEXT_ROWS 500
#define PLAYMORE_CLICK_FN ((int (*)(void *, event_t *))PLAYMORE_CLICK)
static struct {
    widget_t *page;             /* Up Next's page, one at a time */
    unsigned idx[UP_NEXT_ROWS]; /* its rows' queue indices */
    widget_t *view;             /* its list */
    unsigned n, hash, row;      /* its rows, the queue_hash they were taken from, a hold's */
    unsigned now, pos;          /* the playing row, the MCL_POS the rows were taken at */
} un __attribute__((section(".scratch")));

/* The rows: what played before (playback_played, at most half the cap), the playing track, then
 * what plays after it; *now gets the playing row. None without a playing track. */
static unsigned un_rows(unsigned *idx, unsigned *now) {
    void *q = P(mcl_pdeqplaylist, 0);
    unsigned at = (unsigned)MCL(MCL_POS), p = *now = playback_played(idx, UP_NEXT_ROWS / 2);
    if (!q || at >= deque_size(q)) return 0;
    idx[p] = at;
    return p + 1 + playback_upcoming(idx + p + 1, UP_NEXT_ROWS - p - 1);
}

/* View Queue while a shuffle is on (Up Next): the tracks in the order they play, which a shuffle's
 * order differs from the queue's that stock's playerqueue_page lists. A row plays its track as
 * stock's does (player_start_queue, unless Require Output forbids it), a played one again from
 * there, the order going on after it (playback_move, as a hold's), and the page closes, as its
 * snapshot is then stale. ponytail: a snapshot taken on open, on a hold's move (un_move) and when
 * the playing track changes (up_next_poll), capped at UP_NEXT_ROWS; a queue replaced at the same
 * place while it is open (a folder play's next folder) leaves a row's tap naming another track; a
 * hold checks. */
static int un_play(void *ctx, event_t *event) {
    void *q = P(mcl_pdeqplaylist, 0);
    unsigned row = (unsigned)(long)ctx, at = un.idx[row];
    int keeps = q && playback_keeps(q, (int)at);
    if (!keeps && q && at < deque_size(q) && !check_forbid_play_no_headset(0)) {
        if (row < un.now) playback_move(at);
        press_stamp(), player_start_queue((int)at);
    }
    navigator_back();
    if (keeps) playback_np();
    return 0;
}
/* The rows, taken again; the playing one's title after a ▶ (U+25B6), as stock's queue marks it
 * (row_layout.c stock_row_style). */
static void un_fill(void) {
    void *q = P(mcl_pdeqplaylist, 0);
    unsigned *idx = un.idx, n = un.n = un_rows(idx, &un.now);
    un.hash = q ? queue_hash(q) : 0;
    un.pos = (unsigned)MCL(MCL_POS);
    widget_t *view = un.view =
        page_list_or(un.page, un.page, tr("View Queue"), tr("Nothing to play next"), n, 64);
    char name[512], mark[516];
    for (unsigned i = 0; i < n; i++) { /* the title over the artist, if tagged */
        void *t = deque_at(q, idx[i]);
        const char *artist = P(t, REC_ARTIST), *title = track_name(name, sizeof name, t);
        if (i == un.now) {
            tk_snprintf(mark, sizeof mark, "\xe2\x96\xb6 %s", title ? title : "");
            title = mark;
        }
        page_row_detail(view, i, title, artist ? artist : "", un_play);
    }
}
static void un_select(unsigned row) {
    if (un.n) ringnav_select(un.view, (int)(row < un.n ? row : un.n - 1), (int)un.n);
}
/* Each UI pass (playback_poll): the playing track changed under the page, the rows are taken
 * again, the selection staying on the playing row if it was there, else on its row. */
void up_next_poll(void) {
    if (!un.page || (unsigned)MCL(MCL_POS) == un.pos) return;
    int sel = widget_get_prop_int(un.view, SEL, -1);
    int now = sel < 0 || (unsigned)sel == un.now;
    un_fill();
    un_select(now ? un.now : (unsigned)sel);
}
/* The page gone: the next View Queue opens a new one. */
static int un_closed(void *ctx, event_t *event) {
    un.page = 0;
    return 0;
}
void up_next(void) {
    if (un.page || !(un.page = page_open("upnext_page", un_closed, page_keyup))) return;
    un_fill();
    un_select(un.now);
}
/* View Queue: Up Next while a shuffle's order is up (playback_listable), else 0, for stock's queue
 * page, whose list order is then the play order. A Play Next stock's Shuffle was holding
 * (ringnav_shuffle) goes first in it, as advanced play has no forced pick. */
int view_queue(void) {
    if (!playback_listable()) return 0;
    void *queue = P(mcl_pdeqplaylist, 0);
    unsigned at = st.qm_forced - 1;
    st.qm_forced = 0;
    if (queue && at < deque_size(queue) && rec_hash(deque_at(queue, at)) == st.qm_forced_hash)
        playback_move(at);
    up_next();
    return 1;
}
/* Now Playing's ⋯ page's Queue row (onlinematch.c ringnav_playermore): stock's click on its button,
 * through un_queue, so it opens what View Queue opens. */
static int un_queue(void *ctx, event_t *event) {
    return view_queue() ? 0 : PLAYMORE_CLICK_FN(ctx, event);
}
void up_next_more(widget_t *view) {
    for (unsigned i = 0; i < PLAYMORE_COUNT; ++i) {
        int queue = ((const int *)PLAYMORE_ROWS)[i] == PLAYMORE_QUEUE;
        widget_t *row = queue ? widget_get_child(view, i) : (void *)0,
                 *button = row ? widget_get_child(row, 0) : (void *)0;
        void *item = button ? click_bound(button, (void *)PLAYMORE_CLICK_FN) : (void *)0;
        if (item) {
            void *ctx = P(item, 0);
            widget_off_by_func(button, EVT_CLICK, (void *)PLAYMORE_CLICK_FN, ctx);
            widget_on(button, EVT_CLICK, un_queue, ctx);
        }
    }
}
/* A Play/Pause hold on a row (un_hold, deferred out of its dispatch): the row's track plays next
 * (playback_move) and the rows are taken again, the selection on it after the playing row. The
 * playing row, or the one already next, stays. A queue changed under the page, or a row no longer
 * listed, takes the rows again and says "Queue changed"; a page gone or a row out of range does
 * nothing. */
static int un_move(const void *unused) {
    unsigned row = un.row, rows[UP_NEXT_ROWS], now, n = un_rows(rows, &now), i = 0;
    void *q = P(mcl_pdeqplaylist, 0);
    if (!un.page || row >= un.n || !q) return 0;
    unsigned at = un.idx[row];
    while (i < n && rows[i] != at) ++i;
    int stale = queue_hash(q) != un.hash || i == n, playing = !stale && at == rows[now];
    if (!stale && !playing && !(now + 1 < n && rows[now + 1] == at)) stale = playback_move(at) < 0;
    un_fill();
    un_select(un.now + (!stale && !playing));
    if (stale) toast(tr("Queue changed"));
    return 0;
}
int un_hold(widget_t *top) {
    int row = top && top == un.page ? widget_get_prop_int(un.view, SEL, -1) : -1;
    if (row < 0 || !timer_add(un_move, (void *)0, 0)) return 0;
    un.row = (unsigned)row;
    return 1;
}
