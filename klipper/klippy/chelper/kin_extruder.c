// Extruder stepper pulse time generation
//
// Copyright (C) 2018-2019  Kevin O'Connor <kevin@koconnor.net>
//
// This file may be distributed under the terms of the GNU GPLv3 license.

#include <stddef.h> // offsetof
#include <stdlib.h> // malloc
#include <string.h> // memset
#include "compiler.h" // __visible
#include "itersolve.h" // struct stepper_kinematics
#include "list.h" // list_node
#include "pyhelper.h" // errorf
#include "trapq.h" // move_get_distance

// Valve Oil: one straight piece of a pressure advance curve. From
// extruder velocity "start_v" up to the next piece's, the additional
// filament is "offset + pressure_advance * velocity".
struct pa_piece {
    double start_v, offset, pressure_advance;
};

struct pa_params {
    double pressure_advance, active_print_time;
    struct list_node node;
    // Valve Oil: with pieces, they replace pressure_advance
    int num_pieces;
    struct pa_piece pieces[];
};

// Without pressure advance, the extruder stepper position is:
//     extruder_position(t) = nominal_position(t)
// When pressure advance is enabled, additional filament is pushed
// into the extruder during acceleration (and retracted during
// deceleration). The formula is:
//     pa_position(t) = (nominal_position(t)
//                       + pressure_advance * nominal_velocity(t))
// Which is then "smoothed" using a weighted average:
//     smooth_position(t) = (
//         definitive_integral(pa_position(x) * (smooth_time/2 - abs(t-x)) * dx,
//                             from=t-smooth_time/2, to=t+smooth_time/2)
//         / ((smooth_time/2)**2))

// Calculate the definitive integral of the motion formula:
//   position(t) = base + t * (start_v + t * half_accel)
static double
extruder_integrate(double base, double start_v, double half_accel
                   , double start, double end)
{
    double half_v = .5 * start_v, sixth_a = (1. / 3.) * half_accel;
    double si = start * (base + start * (half_v + start * sixth_a));
    double ei = end * (base + end * (half_v + end * sixth_a));
    return ei - si;
}

// Calculate the definitive integral of time weighted position:
//   weighted_position(t) = t * (base + t * (start_v + t * half_accel))
static double
extruder_integrate_time(double base, double start_v, double half_accel
                        , double start, double end)
{
    double half_b = .5 * base, third_v = (1. / 3.) * start_v;
    double eighth_a = .25 * half_accel;
    double si = start * start * (half_b + start * (third_v + start * eighth_a));
    double ei = end * end * (half_b + end * (third_v + end * eighth_a));
    return ei - si;
}

// Calculate the definitive integral of the extruder over the part of a
// move that has one pressure advance
static double
pa_part_integrate(struct move *m, double pressure_advance, double base
                  , double start, double end, double time_offset)
{
    // Calculate base position and velocity with pressure advance
    base += pressure_advance * m->start_v;
    double start_v = m->start_v + pressure_advance * 2. * m->half_accel;
    // Calculate definitive integral
    double ha = m->half_accel;
    double iext = extruder_integrate(base, start_v, ha, start, end);
    double wgt_ext = extruder_integrate_time(base, start_v, ha, start, end);
    return wgt_ext - time_offset * iext;
}

// Valve Oil: calculate the definitive integral with a pressure advance
// curve, by splitting the time range where the velocity enters another
// piece of the curve. Each piece integrates exactly.
static double
pa_curve_integrate(struct move *m, struct pa_params *pa, double base
                   , double start, double end, double time_offset)
{
    double accel = 2. * m->half_accel, res = 0.;
    double v = m->start_v + accel * start;
    int i = 0, last = pa->num_pieces - 1;
    while (i < last && v >= pa->pieces[i + 1].start_v)
        i++;
    while (start < end) {
        struct pa_piece *p = &pa->pieces[i];
        double part_end = end;
        int next = i;
        if (accel > 0. && i < last) {
            double t = (pa->pieces[i + 1].start_v - m->start_v) / accel;
            if (t < end) {
                part_end = t;
                next = i + 1;
            }
        } else if (accel < 0. && i > 0) {
            double t = (p->start_v - m->start_v) / accel;
            if (t < end) {
                part_end = t;
                next = i - 1;
            }
        }
        if (part_end > start) {
            res += pa_part_integrate(m, p->pressure_advance, base + p->offset
                                     , start, part_end, time_offset);
            start = part_end;
        }
        if (next == i)
            break;
        i = next;
    }
    return res;
}

// Calculate the definitive integral of extruder for a given move
static double
pa_move_integrate(struct move *m, struct list_head *pa_list
                  , double base, double start, double end, double time_offset)
{
    if (start < 0.)
        start = 0.;
    if (end > m->move_t)
        end = m->move_t;
    // Determine pressure_advance value
    int can_pressure_advance = m->axes_r.y != 0.;
    double pressure_advance = 0.;
    if (can_pressure_advance) {
        struct pa_params *pa = list_last_entry(pa_list, struct pa_params, node);
        while (unlikely(pa->active_print_time > m->print_time) &&
                !list_is_first(&pa->node, pa_list)) {
            pa = list_prev_entry(pa, node);
        }
        if (pa->num_pieces)
            return pa_curve_integrate(m, pa, base, start, end, time_offset);
        pressure_advance = pa->pressure_advance;
    }
    return pa_part_integrate(m, pressure_advance, base, start, end
                             , time_offset);
}

// Calculate the definitive integral of the extruder over a range of moves
static double
pa_range_integrate(struct move *m, double move_time
                   , struct list_head *pa_list, double hst)
{
    // Calculate integral for the current move
    double res = 0., start = move_time - hst, end = move_time + hst;
    double start_base = m->start_pos.x;
    res += pa_move_integrate(m, pa_list, 0., start, move_time, start);
    res -= pa_move_integrate(m, pa_list, 0., move_time, end, end);
    // Integrate over previous moves
    struct move *prev = m;
    while (unlikely(start < 0.)) {
        prev = list_prev_entry(prev, node);
        start += prev->move_t;
        double base = prev->start_pos.x - start_base;
        res += pa_move_integrate(prev, pa_list, base, start
                                 , prev->move_t, start);
    }
    // Integrate over future moves
    while (unlikely(end > m->move_t)) {
        end -= m->move_t;
        m = list_next_entry(m, node);
        double base = m->start_pos.x - start_base;
        res -= pa_move_integrate(m, pa_list, base, 0., end, end);
    }
    return res;
}

struct extruder_stepper {
    struct stepper_kinematics sk;
    struct list_head pa_list;
    double half_smooth_time, inv_half_smooth_time2;
};

static double
extruder_calc_position(struct stepper_kinematics *sk, struct move *m
                       , double move_time)
{
    struct extruder_stepper *es = container_of(sk, struct extruder_stepper, sk);
    double hst = es->half_smooth_time;
    if (!hst)
        // Pressure advance not enabled
        return m->start_pos.x + move_get_distance(m, move_time);
    // Apply pressure advance and average over smooth_time
    double area = pa_range_integrate(m, move_time, &es->pa_list, hst);
    return m->start_pos.x + area * es->inv_half_smooth_time2;
}

// Set the smooth time and free the pressure advance parameters step
// generation no longer needs
static void
extruder_set_smooth_time(struct stepper_kinematics *sk, double smooth_time)
{
    struct extruder_stepper *es = container_of(sk, struct extruder_stepper, sk);
    double hst = smooth_time * .5, old_hst = es->half_smooth_time;
    es->half_smooth_time = hst;
    es->sk.gen_steps_pre_active = es->sk.gen_steps_post_active = hst;

    // Cleanup old pressure advance parameters
    double cleanup_time = sk->last_flush_time - (old_hst > hst ? old_hst : hst);
    struct pa_params *first_pa = list_first_entry(
            &es->pa_list, struct pa_params, node);
    while (!list_is_last(&first_pa->node, &es->pa_list)) {
        struct pa_params *next_pa = list_next_entry(first_pa, node);
        if (next_pa->active_print_time >= cleanup_time) break;
        list_del(&first_pa->node);
        free(first_pa);
        first_pa = next_pa;
    }

    if (hst)
        es->inv_half_smooth_time2 = 1. / (hst * hst);
}

void __visible
extruder_set_pressure_advance(struct stepper_kinematics *sk, double print_time
                              , double pressure_advance, double smooth_time)
{
    struct extruder_stepper *es = container_of(sk, struct extruder_stepper, sk);
    extruder_set_smooth_time(sk, smooth_time);
    if (!es->half_smooth_time)
        return;

    struct pa_params *last = list_last_entry(
            &es->pa_list, struct pa_params, node);
    if (!last->num_pieces && last->pressure_advance == pressure_advance) {
        // Retain old pa_params
        return;
    }
    // Add new pressure advance parameters
    struct pa_params *pa = malloc(sizeof(*pa));
    memset(pa, 0, sizeof(*pa));
    pa->pressure_advance = pressure_advance;
    pa->active_print_time = print_time;
    list_add_tail(&pa->node, &es->pa_list);
}

// Valve Oil: use a pressure advance curve. "velocity" and "extra" are
// the curve's points, the additional filament (mm) at each extruder
// velocity (mm/s), both rising and starting at 0. The last piece carries
// on past the last point.
int __visible
extruder_set_pressure_curve(struct stepper_kinematics *sk, double print_time
                            , const double *velocity, const double *extra
                            , int num_points, double smooth_time)
{
    struct extruder_stepper *es = container_of(sk, struct extruder_stepper, sk);
    int i, num_pieces = num_points - 1;
    if (num_pieces < 1 || !(smooth_time > 0.) || velocity[0] || extra[0])
        return -1;
    for (i = 0; i < num_pieces; i++)
        if (!(velocity[i + 1] > velocity[i]) || !(extra[i + 1] >= extra[i]))
            return -1;
    struct pa_params *pa = malloc(
        sizeof(*pa) + num_pieces * sizeof(pa->pieces[0]));
    if (!pa)
        return -1;
    memset(pa, 0, sizeof(*pa));
    pa->active_print_time = print_time;
    pa->num_pieces = num_pieces;
    for (i = 0; i < num_pieces; i++) {
        struct pa_piece *p = &pa->pieces[i];
        p->start_v = velocity[i];
        p->pressure_advance = ((extra[i + 1] - extra[i])
                               / (velocity[i + 1] - velocity[i]));
        p->offset = extra[i] - p->pressure_advance * velocity[i];
    }
    extruder_set_smooth_time(sk, smooth_time);
    list_add_tail(&pa->node, &es->pa_list);
    return 0;
}

struct stepper_kinematics * __visible
extruder_stepper_alloc(void)
{
    struct extruder_stepper *es = malloc(sizeof(*es));
    memset(es, 0, sizeof(*es));
    es->sk.calc_position_cb = extruder_calc_position;
    es->sk.active_flags = AF_X;
    list_init(&es->pa_list);
    struct pa_params *pa = malloc(sizeof(*pa));
    memset(pa, 0, sizeof(*pa));
    list_add_tail(&pa->node, &es->pa_list);
    return &es->sk;
}

void __visible
extruder_stepper_free(struct stepper_kinematics *sk)
{
    struct extruder_stepper *es = container_of(sk, struct extruder_stepper, sk);
    while (!list_empty(&es->pa_list)) {
        struct pa_params *pa = list_first_entry(
                &es->pa_list, struct pa_params, node);
        list_del(&pa->node);
        free(pa);
    }
    free(sk);
}
