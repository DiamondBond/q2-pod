/* The library and folder sorts (tools/build.py RECORD_SORTS): stock hands each list to libcstl's
 * algo_sort_if, which moves every stSongInfo by the type's copy: each move
 * frees the strings it lands on and duplicates the ones it takes, and each swap allocates and frees
 * a spare row. A row owns its strings and nothing points into it (REC_SIZE), so its 88 bytes moved
 * whole are the same row. This is libcstl 2.2.0's algo_sort_if step for step: the same questions of
 * the same rows in the same order, the same moves, each a copy of the bytes, and nothing allocated
 * or freed. Stock's scans and its insertion sort's walk stop only on the comparator's answers (a
 * pivot not before itself, answers that repeat); here they also stop at the list's ends, which only
 * a comparator that has stock read outside the list reaches. Anything else (another type, a part of
 * a deque) is stock's, untouched. */
#include "navigation.h"

typedef void (*row_less)(const void *, const void *, unsigned *);
typedef struct {
    void *w[7]; /* libcstl's iterator by value: the element, its block, the block's end, its map
                   slot, the deque, ... */
} row_it;

enum { BLOCK_ROWS = 16 }; /* libcstl 2.2.0, _deque_iterator_next_n */
struct rows {
    void **blocks;
    row_less less;
    unsigned start, n;
    unsigned spare[REC_SIZE / 4];
};

/* Sorting never grows the deque. Index its map directly instead of constructing and advancing a
 * fresh iterator in deque_at for each side of every comparison and move. */
static inline __attribute__((always_inline)) void *row(struct rows *s, unsigned i) {
    i += s->start;
    return (char *)s->blocks[i / BLOCK_ROWS] + i % BLOCK_ROWS * REC_SIZE;
}
/* Whether row a comes before row b. r is the asking routine's answer word, cleared once on its
 * entry, as libcstl's: a comparator that leaves it alone answers what it last held. */
static int before(struct rows *s, const void *a, const void *b, unsigned *r) {
    s->less(a, b, r);
    return *r != 0;
}
/* Aligned stSongInfo rows and the spare have the same 22 words, padding included. */
static void copy_row(void *dst, const void *src) {
    song_word *to = dst;
    const song_word *from = src;
#pragma GCC unroll 32
    for (unsigned k = 0; k < REC_SIZE / 4; ++k) to[k] = from[k];
}

/* Shift [first, last) right one row. Work backwards, filling each block's
 * gap from the previous block until we reach first. */
static void shift(struct rows *s, unsigned first, unsigned last) {
    while (last > first) {
        unsigned n = (s->start + last) % BLOCK_ROWS;
        if (n > last - first) n = last - first;
        last -= n;
        char *gap = row(s, last);
        if (n) memmove(gap + REC_SIZE, gap, n * REC_SIZE);
        if (last == first) break;
        --last;
        copy_row(gap, row(s, last));
    }
}

/* Scan backwards within each block. A deque can start partway through the first one. */
static unsigned insertion_point(struct rows *s, unsigned at, unsigned *r) {
    while (at) {
        unsigned left = 1 + (s->start + at - 1) % BLOCK_ROWS;
        if (left > at) left = at;
        char *p = (char *)row(s, at - 1) + REC_SIZE;
        do {
            p -= REC_SIZE;
            if (!before(s, s->spare, p, r)) return at;
            --at;
        } while (--left);
    }
    return 0;
}

/* _algo_insertion_sort_if, for 200 rows or fewer */
static void insertion(struct rows *s, unsigned n) {
    unsigned r = 0;
    void *first = row(s, 0);
    for (unsigned b = 1; b < n; ++b) {
        copy_row(s->spare, row(s, b));
        unsigned at = before(s, s->spare, first, &r) ? 0 : insertion_point(s, b, &r);
        if (at != b) {
            shift(s, at, b);
            copy_row(row(s, at), s->spare);
        }
    }
}

/* _algo_median_of_three_if: one of the three */
static void *median(struct rows *s, void *a, void *b, void *c) {
    unsigned r = 0;
    if (before(s, a, b, &r)) return before(s, b, c, &r) ? b : before(s, a, c, &r) ? c : a;
    return before(s, a, c, &r) ? a : before(s, b, c, &r) ? c : b;
}

/* _algo_adjust_heap: the row at i, of the heap of n rows at from, sifts down by swaps */
static void sift(struct rows *s, unsigned from, unsigned n, unsigned i) {
    unsigned r = 0;
    if (i >= n / 2) return;
    void *parent = row(s, from + i);
    for (unsigned l = 2 * i + 1; l < n; l = 2 * i + 1) {
        void *child = row(s, from + l);
        if (l + 1 < n) {
            void *right = row(s, from + l + 1);
            if (!before(s, right, child, &r)) child = right, ++l;
        }
        if (before(s, child, parent, &r)) return;
        song_exchange(parent, child);
        parent = child;
        i = l;
    }
}
/* algo_partial_sort_if(first, last, last): algo_make_heap_if, then algo_sort_heap_if */
static void heap(struct rows *s, unsigned from, unsigned to) {
    unsigned n = to - from;
    for (unsigned p = n / 2; p--;) sift(s, from, n, p);
    void *root = row(s, from);
    while (n > 1) {
        song_exchange(root, row(s, from + --n));
        sift(s, from, n, 0);
    }
}

/* _algo_intro_sort_if: down to one row, the depth limit's heap sort below it; stock's second call,
 * for the right part, is the loop. A range's size is signed, as iterator_distance's: a scan that
 * passed its range's end (answers that did not repeat) leaves an empty right part, as in stock. */
static void intro(struct rows *s, unsigned first, unsigned last, unsigned depth) {
    while ((int)(last - first) >= 2) {
        unsigned r = 0, b = first, e = last;
        if (!depth) {
            heap(s, first, last);
            return;
        }
        --depth;
        /* the pivot: its row's bytes, compared and never written back, so its strings stay that
         * row's */
        void *pivot =
            median(s, row(s, first), row(s, first + (last - first) / 2), row(s, last - 1));
        copy_row(s->spare, pivot);
        for (;;) {
            /* Initially b < last. After a swap ++b is at most e, still inside the list. */
            void *left = row(s, b), *right;
            while (before(s, left, s->spare, &r)) {
                if (++b >= s->n) break;
                left = row(s, b);
            }
            do right = row(s, --e);
            while (before(s, s->spare, right, &r) && e);
            if (b >= e) break;
            song_exchange(left, right);
            ++b;
        }
        if (b - first > 1) intro(s, first, b, depth);
        first = b;
    }
}

static unsigned lg(unsigned n) { /* _algo_lg: floor(log2 n) */
    unsigned k = 0;
    while (n >>= 1) ++k;
    return k;
}

/* Called as stock's algo_sort_if. */
void ringnav_record_sort(row_it first, row_it last, row_less less) {
    struct rows s; /* the spare is written before it is read */
    _Static_assert(sizeof s.spare == REC_SIZE, "one whole row");
    row_it b, e;
    const char *type;
    void *deque = first.w[4];
    if (!less || !deque || deque != last.w[4] || !(type = P(deque, DEQUE_TYPE)) ||
        I(type, 0) != REC_SIZE || strcmp(type + 4, "stSongInfo"))
        goto stock;
    deque_begin(&b, deque), deque_end(&e, deque);
    if (first.w[0] != b.w[0] || first.w[3] != b.w[3] || last.w[0] != e.w[0] || last.w[3] != e.w[3])
        goto stock;
    s.n = deque_size(deque);
    if (s.n < 2) return;
    /* deque_init starts at the end of a spare block: offset 16 means row 0 is in the next
     * block. A deque that has lost rows at the front can start inside a block instead. */
    unsigned long offset = (unsigned long)b.w[0] - (unsigned long)b.w[1];
    if (!b.w[3] || (unsigned long)b.w[2] - (unsigned long)b.w[1] != BLOCK_ROWS * REC_SIZE ||
        offset > BLOCK_ROWS * REC_SIZE || offset % REC_SIZE)
        goto stock;
    s.blocks = b.w[3], s.start = offset / REC_SIZE, s.less = less;
    if (s.n <= 200)
        insertion(&s, s.n);
    else
        intro(&s, 0, s.n, 2 * lg(s.n));
    return;
stock: /* as stock calls it: nothing has moved */
    algo_sort_if(first.w[0], first.w[1], first.w[2], first.w[3], first.w[4], first.w[5], first.w[6],
                 last.w[0], last.w[1], last.w[2], last.w[3], last.w[4], last.w[5], last.w[6], less);
}
