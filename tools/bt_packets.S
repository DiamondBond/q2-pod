/*
 * bluealsa's receivers (docs/internals.md#bluetooth-receive-audio). tools/build.py (patch_bluealsa) links this
 * at BT_PACKETS. Each reads a packet, then takes its sound from past the RTP header, as long as the header
 * says it is, without a look at the packet's length: a shorter one's sound had a length below 0.
 */
.set noreorder
.set noat
.text

/* In place of a receiver's jal of the header's reader (0x414864: a0 the packet, v0 its sound, 0 for none, which each
 * receiver skips). The packet's length is in the register that each keeps it in, above 0. */
.globl sbc
sbc:
    b     1f
    addiu $5, $18, -1       /* one byte more: SBC and LDAC have a header of their own after it */
.globl aac
aac:
    b     1f
    move  $5, $16
.globl aptxhd
aptxhd:
    b     1f
    move  $5, $21
.globl ldac
ldac:
    addiu $5, $17, -1
1:  lbu   $2, 0($4)
    andi  $2, $2, 15
    sll   $2, $2, 2
    addiu $2, $2, 12        /* the header, and 4 bytes for each source it counts */
    sltu  $2, $5, $2
    bnez  $2, 2f
    nop
    j     0x414864
    nop
2:  jr    $31
    move  $2, $zero

/* 0x416b44, in place of jal ffb_init(a0 the buffer, a1 its new size, a2 1): the AAC receiver joins the parts of a frame until one
 * has the marker that ends it, and made room for as many as came. A frame is under 2 KB, so past 16 KB there is no more: stock
 * looks at the room again after this and drops the part. */
.globl latm
latm:
    sltiu $2, $5, 16385
    beqz  $2, 3f
    nop
    j     0x404540
    nop
3:  jr    $31
    move  $2, $zero
