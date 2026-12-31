// Klipper's extruder step generation, with the extruder's position readable at any time.
// Stands in for chelper's pyhelper.c and stepcompress.c, which it doesn't need.
#include <math.h>
#include <stdint.h>
#include <time.h>
#include "kin_extruder.c"

void errorf(const char *fmt, ...) {}
int stepcompress_append(struct stepcompress *sc, int sdir, double print_time, double step_time) { return 0; }
int stepcompress_commit(struct stepcompress *sc) { return 0; }
int stepcompress_get_step_dir(struct stepcompress *sc) { return 0; }

double host_position(struct stepper_kinematics *sk, struct trapq *tq, double t)
{
    struct move *m;
    trapq_check_sentinels(tq);
    list_for_each_entry(m, &tq->moves, node)
        if (t < m->print_time + m->move_t)
            return sk->calc_position_cb(sk, m, t - m->print_time);
    return NAN;
}

// Nanoseconds one position takes, over the moves from start to end
double host_cost(struct stepper_kinematics *sk, struct trapq *tq, double start, double end)
{
    struct move *m;
    struct timespec a, b;
    volatile double sum = 0.;
    long n = 0;
    trapq_check_sentinels(tq);
    clock_gettime(CLOCK_MONOTONIC, &a);
    list_for_each_entry(m, &tq->moves, node)
        if (m->print_time >= start && m->print_time + m->move_t <= end)
            for (double t = 0.; t < m->move_t; t += 1e-6, n++)
                sum += sk->calc_position_cb(sk, m, t);
    clock_gettime(CLOCK_MONOTONIC, &b);
    return ((b.tv_sec - a.tv_sec) * 1e9 + (b.tv_nsec - a.tv_nsec)) / n;
}
