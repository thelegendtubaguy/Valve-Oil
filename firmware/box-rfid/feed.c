// When QIDI's Box auto-feed (MCB) starts and ends a feed.
//
// QIDI's feed queues chunks of up to 128 steps into the slot stepper's step
// queue, the queue Klipper's moves use, and moves on by the time it planned,
// not by whether those steps ran. A feed that starts behind a move Klipper
// queued for the slot seconds ahead waits behind it, and with the buffer
// switch still pressed the next feed starts at once behind that one, until
// the Box's move slots run out. So a feed starts only once the slot motor has
// no steps left to run, and ends (clock and direction put back, MCB_DONE,
// motor off) only once its own steps have run. mcb_auto_abort stopped only a
// feed still queuing steps; one whose steps were all queued kept them and
// stayed armed. It now stops both.
//
// QIDI's move_alloc sends "Move queue overflow" with interrupts masked and
// returns without unmasking them; it now puts the saved mask back.
//
// The code sits in the bodies of QIDI's sdio_set_speed and
// sdio_read_data_buffer handlers. The Box has no SD card, and both commands
// are gone from the data dictionary.
#include "qidi_box_02_03_01_21.h"

// The state 1 branch of QIDI's MCB timer, at 0x0800b852, in place of
// "cmp r3, #0; beq <reschedule>": r3 is the buffer signal. Returns to start a
// feed; otherwise goes to QIDI's reschedule at 0x0800b7de, which needs r1.
// Keeps r1, r2, r4-r7, ip.
__attribute__((naked, used)) void feed_start_gate(void)
{
    __asm volatile(
        "cbz r3, 1f\n"
        "push {r0, lr}\n"
        "ldrb r0, [r4, #0x11]\n"
        "bl slot_busy\n"
        "mov r3, r0\n"
        "pop {r0, lr}\n"
        "cbnz r3, 1f\n"
        "bx lr\n"
        "1:\n"
        "movw r3, #0xb7df\n"
        "movt r3, #0x0800\n"
        "bx r3\n");
}

// The state 3 branch, at 0x0800b794, in place of "ldr r3, =0x20000250;
// ldrb r2, [r4, #0x11]". Returns with those loaded to end the feed; otherwise
// waits for the next tick.
__attribute__((naked, used)) void feed_end_gate(void)
{
    __asm volatile(
        "push {r0, lr}\n"
        "ldrb r0, [r4, #0x11]\n"
        "bl slot_busy\n"
        "mov r3, r0\n"
        "pop {r0, lr}\n"
        "cbnz r3, 1f\n"
        "movw r3, #0x0250\n"
        "movt r3, #0x2000\n"
        "ldrb r2, [r4, #0x11]\n"
        "bx lr\n"
        "1:\n"
        "movw r3, #0xb7df\n"
        "movt r3, #0x0800\n"
        "bx r3\n");
}

// r0: stepper oid. Returns r0 nonzero while that stepper has steps to run
// (count, or moves queued). Changes only r0 and r3.
static __attribute__((naked, used)) void slot_busy(void)
{
    __asm volatile(
        "push {r1, r2}\n"
        "movs r1, #0\n"
        "movw r2, #0x0244\n"
        "movt r2, #0x2000\n"
        "ldrb r2, [r2]\n"
        "cmp r0, r2\n"
        "bhs 1f\n"
        "movw r2, #0x0248\n"
        "movt r2, #0x2000\n"
        "ldr r2, [r2]\n"
        "add.w r2, r2, r0, lsl #3\n"
        "ldr r0, [r2]\n"
        "ldr r2, [r2, #4]\n"
        "movw r3, #0xa7bd\n"
        "movt r3, #0x0800\n"
        "cmp r0, r3\n"
        "bne 1f\n"
        "ldr r1, [r2, #0x14]\n"
        "ldr r0, [r2, #0x34]\n"
        "orrs r1, r0\n"
        "1:\n"
        "mov r0, r1\n"
        "pop {r1, r2}\n"
        "bx lr\n");
}

// mcb_auto_abort, at 0x0800a4e6, in place of "ldrb.w r3, [r4, #0x27]": a feed
// whose steps are all queued (state 3) is stopped as one still queuing them.
__attribute__((naked, used)) void abort_state(void)
{
    __asm volatile(
        "ldrb.w r3, [r4, #0x27]\n"
        "cmp r3, #3\n"
        "it eq\n"
        "moveq r3, #2\n"
        "bx lr\n");
}

// move_alloc's empty-pool path, at 0x08009600, in place of "bl command_sendf":
// r2 holds the interrupt mask move_alloc saved.
__attribute__((naked, used)) void alloc_overflow(void)
{
    __asm volatile(
        "push {r2, lr}\n"
        "movw r3, #0x83a5\n"
        "movt r3, #0x0800\n"
        "blx r3\n"
        "pop {r2, lr}\n"
        "msr primask, r2\n"
        "bx lr\n");
}

