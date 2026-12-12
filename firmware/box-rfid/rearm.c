// Stopping QIDI's Box auto-feed (MCB) before it is armed again.
//
// Arming auto-feed again (mcb_auto_start) or binding it to another slot
// (mcb_config_stepper) during a feed dropped the feed without putting the
// slot's step clock back, and its queued steps still ran, so the slot's clock
// stayed off from Klipper's. Both now stop the feed first, as a finished
// mcb_auto_abort does.
//
// QIDI's queue_pwm_out sends "Move queue overflow" with interrupts masked and
// returns without unmasking them; it now puts the saved mask back.
//
// The code sits in the body of QIDI's fm17550_read_fifo_cb debug handler
// (command 17), whose table entry fm17550_transceive took over.
#include "qidi_box_02_03_01_21.h"

#define stepper_abort ((args_fn)FN(0x0800bd84))
#define set_last_step_clk ((args_fn)FN(0x0800bb9c))
#define set_next_step_dir ((args_fn)FN(0x08009bd0))
#define sched_del_timer ((obj_fn)FN(0x080082b8))
#define SAVED_CLOCK (*(volatile uint32_t *)0x20000250)
#define SAVED_DIR (*(volatile uint8_t *)0x2000024c)

// QIDI's MCB object.
#define MCB_STEPPER_OID 0x11
#define MCB_STATE 0x27  // 1 armed, 2 feeding, 3 feed queued, 5 aborting
#define MCB_ENABLE_REGS 0x5c
#define MCB_ENABLE_BIT 0x60
#define MCB_ENABLE_INVERT 0x64

typedef void (*args_fn)(uint32_t *args);

// Stop a feed (states 2, 3, 5) and put the slot's step clock and direction
// back, as a finished abort does, then leave auto-feed idle.
static __attribute__((used, noinline)) void mcb_stop_feed(uint8_t *mcb)
{
    uint32_t primask, state, args[2];

    __asm volatile("mrs %0, primask\n cpsid i" : "=r"(primask) : : "memory");
    state = mcb[MCB_STATE];
    if (state == 2 || state == 3 || state == 5) {
        args[0] = mcb[MCB_STEPPER_OID];
        if (state != 5)
            stepper_abort(args);
        args[1] = SAVED_CLOCK;
        set_last_step_clk(args);
        args[1] = SAVED_DIR != 0;
        set_next_step_dir(args);
        uint32_t bit = *(uint32_t *)(mcb + MCB_ENABLE_BIT);
        *(volatile uint32_t *)(*(uint8_t **)(mcb + MCB_ENABLE_REGS) + 0x18) =
            mcb[MCB_ENABLE_INVERT] ? bit : bit << 16;
        mcb[MCB_STATE] = 0;
    }
    __asm volatile("msr primask, %0" : : "r"(primask) : "memory");
}

// mcb_config_stepper, at 0x08009b48, in place of "ldr r4, [r3, #4];
// strb r1, [r4, #0x10]": stop the feed on the slot it was bound to first.
__attribute__((naked, used)) void config_stepper_hook(void)
{
    __asm volatile(
        "push {r0, r1, r3, lr}\n"
        "ldr r0, [r3, #4]\n"
        "bl mcb_stop_feed\n"
        "pop {r0, r1, r3, lr}\n"
        "ldr r4, [r3, #4]\n"
        "strb r1, [r4, #0x10]\n"
        "bx lr\n");
}

// mcb_auto_start, at 0x08009e86, in place of "bl sched_del_timer".
__attribute__((used)) void auto_start_hook(uint8_t *mcb)
{
    mcb_stop_feed(mcb);
    sched_del_timer(mcb);
}

// queue_pwm_out's empty-pool path, jumped to from 0x0800d572 in place of
// "pop.w {r3, r4, r5, lr}": r1 holds the saved interrupt mask.
__attribute__((naked, used)) void pwm_overflow(void)
{
    __asm volatile(
        "msr primask, r1\n"
        "pop.w {r3, r4, r5, lr}\n"
        "movw r0, #0x02b0\n"
        "movt r0, #0x0801\n"
        "movw r3, #0x83a5\n"
        "movt r3, #0x0800\n"
        "bx r3\n");
}
