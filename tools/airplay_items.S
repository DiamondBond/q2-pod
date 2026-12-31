/*
 * shairport, the loop over the items of a sender's song information (SET_PARAMETER,
 * application/x-dmap-tagged) from 0x405044: $20 the information's length, $30 where the item's
 * text starts in it, $23 the text's length as sent. Stock took that length on trust: one past the
 * end copied what lay after it, or copied to malloc's null, and the receiver ended. Such an item,
 * or one whose header is cut short, now ends the loop, the items before it kept. The room is
 * stock's debug line, which this build has no option to print.
 */
.set noreorder
.set noat
.text

/* Stock's code after the loop as a label: clang reads a branch's number as an offset. */
.set done, items + 0x405120 - BASE

.globl items
items:
    subu  $2, $20, $30        /* what is left from the text on */
    sltu  $2, $2, $23
    sltu  $3, $20, $30        /* less than none: the header passed the end */
    or    $2, $2, $3
    bnez  $2, done
    addiu $4, $23, 1
    jalr  $25                 /* malloc(length + 1) */
    addu  $16, $23, $30       /* the next item, as stock */
    beqz  $2, done
    lw    $28, 0x10($sp)
    addu  $5, $18, $30
    move  $6, $23
    lw    $25, -0x7c88($28)
    jalr  $25                 /* strncpy(copy, text, length), which returns the copy */
    move  $4, $2
    move  $30, $2
    addu  $6, $2, $23
    sb    $zero, 0($6)
