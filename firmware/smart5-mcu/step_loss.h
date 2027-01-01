// What the step loss detector (step_loss.c) and the stall detector (stall.c) share.
#include <stdint.h>

struct motor {              // QIDI's motor struct, 0x134 bytes, by offset
    uint8_t pad0[0x28];
    volatile int32_t count;         // 0x28 steps, 128 a cycle
    uint8_t pad1[0x3c - 0x2c];
    volatile float current;         // 0x3c set current, A
    volatile float sin_i, cos_i;    // 0x40, 0x44 the commanded angle's table values
    volatile float va, vb;          // 0x48, 0x4c voltage for the next period
    uint8_t pad2[0x68 - 0x50];
    volatile float ia, ib;          // 0x68, 0x6c measured current
};

struct slip {
    float va, vb;           // the voltage applied over the period that just ended
    float fa, fb;           // the rotor magnet's flux, Wb, once it changes faster than the leak
    float ia, ib;           // the current at the last tick
    float speed;            // commanded speed, steps a tick, filtered
    int32_t count;          // step count at the last tick
    float angle;            // the rotor's angle, in steps, 128 a cycle
    float ahead;            // how far the rotor is ahead of the command, in steps
    float r;                // the coils' and bridge's resistance at this current, ohm, measured at rest
    int32_t rest;           // ticks since the last step
    int32_t tracking;       // whether the rotor is being followed
    int32_t still;          // steps commanded in a row with the rotor not turning
    // For the host, which only reads them.
    int32_t cycles;         // cycles lost, ahead of the command or, negative, behind it
    uint32_t slips;         // slips seen while the rotor was followed
    uint32_t stopped;       // moves the rotor didn't start with at all
    uint32_t ticks;         // proves it runs
};

struct slip_state { uint32_t magic, version; struct slip y, x; };

#define SLIP_STEPS 96.f     // three quarters of a cycle, past where the motor could pull the rotor back
#define MOTOR_X ((struct motor *)0x200021dc)
#define MOTOR_Y ((struct motor *)0x200020a8)
