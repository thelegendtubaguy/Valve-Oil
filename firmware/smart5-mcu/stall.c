// Stall detector for the Smart 5's mainboard, which homes X and Y by their motors' stall. QIDI's own detector waits for
// the voltage to jump, which it does once the rotor has been thrown back a cycle. This one ends a touch before that, as
// soon as the rotor is further behind the commanded steps than it ever is in free travel.
//
// It takes how far the rotor is behind from the step loss detector (step_loss.c), 50000 times a second, and only while
// QIDI's detector for that motor is on. To end a touch it sets QIDI's own mark that the motor stalled, so QIDI's code
// ends it as it ends its own, and Klipper can't tell them apart. QIDI's detector keeps running and ends the touch if it
// sees the stall first.
//
// It is off until Klipper sets a limit (klippy/extras/cuc.py), and what it measures is there without one. It has no
// loops and no waiting, and calls nothing but step_loss.c.
// scripts/generate_smart5_mcu_manifest.py compiles it into firmware/smart5-mcu-valve-oil-v1.json.
#include "step_loss.h"

struct qidi_detector {      // QIDI's, for one motor
    uint8_t pad0[8];
    volatile uint8_t on;            // 0x08 a touch is being watched
    volatile uint8_t stalled;       // 0x09 its task ends the touch for this, and clears it
    uint8_t pad1[2];
    volatile float tripped_at;      // 0x0c the voltage squared its own detector saw at a stall, 0 before one
};

enum ended { NOT_ENDED, BY_QIDI, BY_US };

struct stall {
    // Klipper writes this one.
    volatile uint32_t limit;        // steps behind that are a stall, 128 a cycle, or 0 for off
    // Klipper only reads these. They are about the last touch, and stay until the next one begins.
    uint32_t touches;       // touches watched since the mainboard started
    float furthest;         // the furthest behind once steady, in steps, up to the stall
    float before;           // the same, but only up to 20 to 41 ms before the stall, so on the way to it
    uint32_t ended;         // which detector saw the stall
    float behind;           // how far behind the rotor was at the stall
    int32_t count;          // the motor's step count at the stall
    uint32_t ticks;         // from the detector going on to the stall, or to now
    // The rest is its own.
    float latest, tripped_at;
    uint32_t watching, steady, over, window;
    int32_t from, steps;
};

struct stall_state {
    uint32_t magic, version;
    // Klipper can write these two.
    volatile uint32_t wait;         // ticks at a steady speed before it counts
    volatile uint32_t hold;         // ticks in a row past the limit that are a stall
    struct stall y, x;
};

// Whatever is written, a stall is never a distance the rotor is behind for long in free travel, nor one where step_loss.c
// has already counted a lost cycle. On the 0.6 A Klipper homes with, the most in free travel was 14.8 to 16.2 steps. A
// false stall needs the rotor past the limit for the whole hold, so a peak of a tick or two over it isn't one.
#define LIMIT_MIN 16
#define LIMIT_MAX 90
#define WAIT_MIN 1000       // 20 ms
#define WAIT_MAX 50000      // 1 s
#define HOLD_MIN 10         // 0.2 ms
#define HOLD_MAX 500        // 10 ms
#define WINDOW 250          // 5 ms, over which the speed is compared with the 5 ms before
#define BEFORE_TICKS 1024   // 20 ms, a power of two

_Static_assert(LIMIT_MAX < SLIP_STEPS, "a limit the rotor can't reach before its cycle is counted");

// Linked right behind step_loss.c. Klipper finds it by its magic number.
struct stall_state stall_state __attribute__((section(".state"))) = {
    .magic = 0x4c545356, .version = 1, .wait = 1500, .hold = 10};

static uint32_t within(uint32_t value, uint32_t least, uint32_t most)
{
    return value < least ? least : value > most ? most : value;
}

static void stall_tick(const struct slip *slip, struct qidi_detector *qidi, struct stall *s)
{
    uint32_t on = qidi->on;
    if (!on && !s->watching)
        return;
    if (!s->watching) {
        s->touches++;
        s->furthest = s->before = s->latest = s->behind = 0.f;
        s->ended = NOT_ENDED;
        s->count = 0;
        s->ticks = s->steady = s->over = s->window = 0;
        s->from = slip->count;
        s->steps = 0;
        s->tripped_at = qidi->tripped_at;
    }
    s->watching = on;
    if (s->ended)
        return;
    s->ticks++;
    float behind = slip->speed < 0.f ? slip->ahead : -slip->ahead;
    if (qidi->tripped_at != s->tripped_at) {
        // QIDI's check comes after this one, so it was in the last period, and its task may have switched it off since.
        s->ended = BY_QIDI;
        s->behind = behind;
        s->count = slip->count;
        return;
    }
    if (!on)
        return;

    // At a steady speed the steps of a window are within an eighth of the last one's.
    if (++s->window >= WINDOW) {
        int32_t steps = slip->count - s->from, change = steps - s->steps;
        if ((change < 0 ? -change : change) > (steps < 0 ? -steps : steps) / 8)
            s->steady = 0;
        s->window = 0;
        s->from = slip->count;
        s->steps = steps;
    }
    if (!slip->tracking)
        s->steady = 0;
    if (!(s->ticks % BEFORE_TICKS)) {
        s->before = s->latest;
        s->latest = s->furthest;
    }
    if (s->steady < within(stall_state.wait, WAIT_MIN, WAIT_MAX)) {
        s->steady++;
        s->over = 0;
        return;
    }
    if (behind > s->furthest)
        s->furthest = behind;
    uint32_t limit = s->limit;
    if (!limit || !(behind > (float)within(limit, LIMIT_MIN, LIMIT_MAX))) {
        s->over = 0;
        return;
    }
    if (++s->over >= within(stall_state.hold, HOLD_MIN, HOLD_MAX)) {
        s->ended = BY_US;
        s->behind = behind;
        s->count = slip->count;
        qidi->stalled = 1;
    }
}

#define SLIP_STATE ((const struct slip_state *)0x3650)
#define QIDI_X ((struct qidi_detector *)0x200025b4)
#define QIDI_Y ((struct qidi_detector *)0x20002578)

// In place of QIDI's control step in the motors' function table. SLIP_HOOK is step_loss.c's, which calls QIDI's.
void stall_hook(struct motor *m)
{
    ((void (*)(struct motor *))SLIP_HOOK)(m);
    if (m == MOTOR_X)
        stall_tick(&SLIP_STATE->x, QIDI_X, &stall_state.x);
    else if (m == MOTOR_Y)
        stall_tick(&SLIP_STATE->y, QIDI_Y, &stall_state.y);
}
