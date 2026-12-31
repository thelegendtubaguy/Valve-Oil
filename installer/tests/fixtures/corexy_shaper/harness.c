// Test harness for the CoreXY input shaper (kin_shaper.c), driven through
// ctypes by installer/tests/klipper/test_corexy_shaper.py.
//
// This file may be distributed under the terms of the GNU GPLv3 license.

#include "trapq.c"
#include "kin_corexy.c"
#include "kin_shaper.c"

void
errorf(const char *fmt, ...)
{
}

// The shaped position of the CoreXY stepper 'type' at 'count' times within
// each of 'moves' moves but the first and last, from the CoreXY version and
// from the general one. A move is its duration, start x, y, direction x, y,
// start speed and acceleration. Returns how many positions it wrote, or -1
// if the CoreXY version isn't the one the stepper uses.
int
harness_positions(char type, int nx, double *ax, double *tx, int ny
                  , double *ay, double *ty, double (*moves)[7], int move_count
                  , int count, double *corexy, double *general)
{
    struct trapq *tq = trapq_alloc();
    double print_time = 1.;
    int i, j, n = 0;
    for (i = 0; i < move_count; i++) {
        double *m = moves[i];
        trapq_append(tq, print_time, m[0], 0., 0., m[1], m[2], 0.
                     , m[3], m[4], 0., m[5], m[5] + m[6] * m[0], m[6]);
        print_time += m[0];
    }
    struct stepper_kinematics *orig = corexy_stepper_alloc(type);
    struct stepper_kinematics *sk = input_shaper_alloc();
    if (input_shaper_set_sk(sk, orig)
        || sk->calc_position_cb == shaper_xyz_calc_position)
        return -1;
    input_shaper_set_shaper_params(sk, 'x', nx, ax, tx);
    input_shaper_set_shaper_params(sk, 'y', ny, ay, ty);
    input_shaper_update_sk(sk);
    if (sk->calc_position_cb == shaper_xyz_calc_position)
        return -1;
    struct move *first = list_first_entry(&tq->moves, struct move, node), *m;
    list_for_each_entry(m, &tq->moves, node) {
        if (m == first || m->print_time < 1. + moves[0][0] - .000000001
            || m->print_time + m->move_t
               > print_time - moves[move_count - 1][0] + .000000001)
            continue;
        for (j = 0; j < count; j++, n++) {
            double t = m->move_t * j / (count - 1);
            corexy[n] = sk->calc_position_cb(sk, m, t);
            general[n] = shaper_xyz_calc_position(sk, m, t);
        }
    }
    free(sk);
    free(orig);
    trapq_free(tq);
    return n;
}
