// Step loss detector for the Smart 5's mainboard, which drives the X and Y coils itself. It runs after QIDI's own
// control step for each motor, 50000 times a second, on the voltage and current that step used. The voltage a turning
// rotor's magnet makes gives the rotor's angle, and a rotor that falls a whole electrical cycle (128 steps, 0.78 mm of
// belt) behind or ahead of the commanded steps has slipped.
//
// It has no loops and no waiting, calls nothing of QIDI's but the control step it follows, and writes only its own
// state, which Klipper reads with debug_read (installer/klipper/extras/step_loss_monitor.py).
// scripts/generate_smart5_mcu_manifest.py compiles it into firmware/smart5-mcu-valve-oil-v1.json.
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

#define DT 20e-6f
#define RES 1.2f            // ohm
#define DROP 0.65f          // V lost in the bridge
#define IND 2.5e-3f         // H
#define LEAK (188.f * DT)   // forgets errors over 5 ms
#define FLUX 4.2e-3f        // Wb, the rotor magnet's
#define FLUX_MIN2 (0.3f * FLUX * 0.3f * FLUX)
#define FLUX_START2 (0.45f * FLUX * 0.45f * FLUX)
#define STEPS_PER_RAD (128.f / 6.2831853f)
#define SLIP_STEPS 96.f     // three quarters of a cycle, past where the motor could pull the rotor back
#define REST_TICKS 500      // 10 ms
#define SPEED_K 0.02f       // filters the speed over about 1 ms
#define SPEED_MIN (25.f / 0.78f * 128.f * DT)   // 25 mm/s of belt, in steps a tick; below it the flux fades by itself
#define STILL_STEPS 80      // of the 128 in the shortest slip

static void slip_tick(struct motor *m, struct slip *s)
{
    float ia = m->ia, ib = m->ib, set = m->current;
    int32_t count = m->count, moved = s->ticks ? count - s->count : 0;
    s->count = count;
    s->ticks++;
    s->speed += SPEED_K * ((float)moved - s->speed);

    // Voltage over current at a standstill is the resistance, the bridge's drop included. It changes with the set
    // current and as the motor warms.
    if (s->r == 0.f)
        s->r = set > 0.1f ? RES + DROP / set : RES;
    s->rest = moved ? 0 : s->rest < REST_TICKS + 1 ? s->rest + 1 : s->rest;
    float power = ia * ia + ib * ib;
    if (s->rest > REST_TICKS && power > 0.04f) {
        float now = (s->va * ia + s->vb * ib) / power;
        if (now > 0.5f && now < 8.f)
            s->r += 0.004f * (now - s->r);
    }
    float r = s->r;
    // The coils' own flux is taken off as it changes, so a magnet that stands still leaves nothing.
    float fa = s->fa + DT * (s->va - r * ia) - IND * (ia - s->ia);
    float fb = s->fb + DT * (s->vb - r * ib) - IND * (ib - s->ib);
    s->fa = fa -= LEAK * fa;
    s->fb = fb -= LEAK * fb;
    s->ia = ia;
    s->ib = ib;
    s->va = m->va;
    s->vb = m->vb;

    float mag = fa * fa + fb * fb;
    float speed = s->speed < 0.f ? -s->speed : s->speed;
    int32_t steps = moved < 0 ? -moved : moved;

    if (!(speed > SPEED_MIN)) {
        s->tracking = 0;
        s->still = 0;
        return;
    }
    s->ahead -= (float)moved;
    if (mag > (s->tracking ? FLUX_MIN2 : FLUX_START2)) {
        // The leak turns the estimate ahead of a rotor at the commanded speed. Turn it back.
        float k = LEAK * STEPS_PER_RAD / s->speed;
        float x = fa + k * fb, y = fb - k * fa;
        float ax = x < 0.f ? -x : x, ay = y < 0.f ? -y : y;
        float t = ax > ay ? ay / ax : ax / ay;
        t *= (0.9724f - 0.1919f * t * t) * STEPS_PER_RAD;
        if (ay > ax)
            t = 32.f - t;
        if (x < 0.f)
            t = 64.f - t;
        if (y < 0.f)
            t = -t;
        float turned = t - (s->tracking ? s->angle : (float)(count & 127));
        if (turned >= 64.f)
            turned -= 128.f;
        else if (turned < -64.f)
            turned += 128.f;
        s->ahead = s->tracking ? s->ahead + turned : turned;
        s->angle = t;
        s->tracking = 1;
        s->still = 0;
    } else if (!s->tracking) {
        int32_t before = s->still;
        s->still = before + steps;
        if (before < STILL_STEPS && s->still >= STILL_STEPS)
            s->stopped++;
    }
    if (s->tracking && (s->ahead > SLIP_STEPS || s->ahead < -SLIP_STEPS)) {
        s->slips++;
        if (s->ahead > 0.f) {
            s->ahead -= 128.f;
            s->cycles++;
        } else {
            s->ahead += 128.f;
            s->cycles--;
        }
    }
}

// Linked right after QIDI's code in the fast memory. Klipper finds it by its magic number, and reads the motors' slip
// structs behind it.
struct { uint32_t magic, version; struct slip y, x; } slip_state __attribute__((section(".state"))) = {
    .magic = 0x504c5356, .version = 1};

#define CONTROL_STEP ((void (*)(struct motor *))0x2d41)    // QIDI's
#define MOTOR_X ((struct motor *)0x200021dc)
#define MOTOR_Y ((struct motor *)0x200020a8)

// In place of QIDI's control step in the motors' function table.
void slip_hook(struct motor *m)
{
    CONTROL_STEP(m);
    if (m == MOTOR_X)
        slip_tick(m, &slip_state.x);
    else if (m == MOTOR_Y)
        slip_tick(m, &slip_state.y);
}
