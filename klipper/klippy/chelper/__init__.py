# Wrapper around C helper code
#
# Copyright (C) 2016-2021  Kevin O'Connor <kevin@koconnor.net>
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, logging


######################################################################
# c_helper.so compiling
######################################################################

GCC_CMD = "gcc"
COMPILE_ARGS = ("-Wall -g -O2 -shared -fPIC"
                " -flto -fwhole-program -fno-use-linker-plugin"
                " -o %s %s")
SSE_FLAGS = "-mfpmath=sse -msse2"
SOURCE_FILES = [
    'pyhelper.c', 'serialqueue.c', 'stepcompress.c', 'steppersync.c',
    'itersolve.c', 'trapq.c', 'pollreactor.c', 'msgblock.c', 'trdispatch.c',
    'kin_cartesian.c', 'kin_corexy.c', 'kin_corexz.c', 'kin_delta.c',
    'kin_deltesian.c', 'kin_polar.c', 'kin_rotary_delta.c', 'kin_winch.c',
    'kin_extruder.c', 'kin_shaper.c', 'kin_idex.c', 'kin_generic.c',
    'phase_shift.c'
]
DEST_LIB = "c_helper.so"
OTHER_FILES = [
    'list.h', 'serialqueue.h', 'stepcompress.h', 'steppersync.h',
    'itersolve.h', 'pyhelper.h', 'trapq.h', 'pollreactor.h', 'msgblock.h',
    'phase_shift.h'
]

defs_stepcompress = """
    struct pull_history_steps {
        uint64_t first_clock, last_clock;
        int64_t start_position;
        int step_count, interval, add;
    };

    void stepcompress_fill(struct stepcompress *sc, uint32_t oid
        , uint32_t max_error, int32_t queue_step_msgtag
        , int32_t set_next_step_dir_msgtag);
    void stepcompress_set_invert_sdir(struct stepcompress *sc
        , uint32_t invert_sdir);
    int stepcompress_reset(struct stepcompress *sc, uint64_t last_step_clock);
    int stepcompress_set_last_position(struct stepcompress *sc
        , uint64_t clock, int64_t last_position);
    int64_t stepcompress_find_past_position(struct stepcompress *sc
        , uint64_t clock);
    int stepcompress_extract_old(struct stepcompress *sc
        , struct pull_history_steps *p, int max
        , uint64_t start_clock, uint64_t end_clock);
"""

defs_steppersync = """
    struct stepcompress *syncemitter_get_stepcompress(struct syncemitter *se);
    void syncemitter_set_stepper_kinematics(struct syncemitter *se
        , struct stepper_kinematics *sk);
    struct stepper_kinematics *syncemitter_get_stepper_kinematics(
        struct syncemitter *se);
    void syncemitter_queue_msg(struct syncemitter *se, uint64_t req_clock
        , uint32_t *data, int len);
    struct syncemitter *steppersync_alloc_syncemitter(struct steppersync *ss
        , char name[16], int alloc_stepcompress);
    void steppersync_setup_movequeue(struct steppersync *ss
        , struct serialqueue *sq, int move_num);
    void steppersync_set_time(struct steppersync *ss
        , double time_offset, double mcu_freq);
    struct steppersyncmgr *steppersyncmgr_alloc(void);
    void steppersyncmgr_free(struct steppersyncmgr *ssm);
    struct steppersync *steppersyncmgr_alloc_steppersync(
        struct steppersyncmgr *ssm);
    struct syncemitter *steppersyncmgr_gen_steps(struct steppersyncmgr *ssm
        , double flush_time, double gen_steps_time, double clear_history_time
        , int partial);
"""

defs_itersolve = """
    double itersolve_check_active(struct stepper_kinematics *sk
        , double flush_time);
    int32_t itersolve_is_active_axis(struct stepper_kinematics *sk, char axis);
    void itersolve_set_trapq(struct stepper_kinematics *sk, struct trapq *tq
        , double step_dist);
    struct trapq *itersolve_get_trapq(struct stepper_kinematics *sk);
    double itersolve_calc_position_from_coord(struct stepper_kinematics *sk
        , double x, double y, double z);
    void itersolve_set_position(struct stepper_kinematics *sk
        , double x, double y, double z);
    double itersolve_get_commanded_pos(struct stepper_kinematics *sk);
    double itersolve_get_gen_steps_pre_active(struct stepper_kinematics *sk);
    double itersolve_get_gen_steps_post_active(struct stepper_kinematics *sk);
    int itersolve_has_position_filter(struct stepper_kinematics *sk);
    void itersolve_set_position_filter_offset(struct stepper_kinematics *sk
        , double offset);
"""

defs_trapq = """
    struct pull_move {
        double print_time, move_t;
        double start_v, accel;
        double start_x, start_y, start_z;
        double x_r, y_r, z_r;
    };

    struct trapq *trapq_alloc(void);
    void trapq_free(struct trapq *tq);
    void trapq_append(struct trapq *tq, double print_time
        , double accel_t, double cruise_t, double decel_t
        , double start_pos_x, double start_pos_y, double start_pos_z
        , double axes_r_x, double axes_r_y, double axes_r_z
        , double start_v, double cruise_v, double accel);
    void trapq_finalize_moves(struct trapq *tq, double print_time
        , double clear_history_time);
    void trapq_set_position(struct trapq *tq, double print_time
        , double pos_x, double pos_y, double pos_z);
    double trapq_get_queued_end(struct trapq *tq);
    int trapq_extract_old(struct trapq *tq, struct pull_move *p, int max
        , double start_time, double end_time);
"""

defs_kin_cartesian = """
    struct stepper_kinematics *cartesian_stepper_alloc(char axis);
"""
defs_kin_generic_cartesian = """
    struct stepper_kinematics *generic_cartesian_stepper_alloc(double a_x
        , double a_y, double a_z);
    void generic_cartesian_stepper_set_coeffs(struct stepper_kinematics *sk
        , double a_x, double a_y, double a_z);
"""

defs_kin_corexy = """
    struct stepper_kinematics *corexy_stepper_alloc(char type);
"""

defs_kin_corexz = """
    struct stepper_kinematics *corexz_stepper_alloc(char type);
"""

defs_kin_delta = """
    struct stepper_kinematics *delta_stepper_alloc(double arm2
        , double tower_x, double tower_y);
"""

defs_kin_deltesian = """
    struct stepper_kinematics *deltesian_stepper_alloc(double arm2
        , double arm_x);
"""

defs_kin_polar = """
    struct stepper_kinematics *polar_stepper_alloc(char type);
"""

defs_kin_rotary_delta = """
    struct stepper_kinematics *rotary_delta_stepper_alloc(
        double shoulder_radius, double shoulder_height
        , double angle, double upper_arm, double lower_arm);
"""

defs_kin_winch = """
    struct stepper_kinematics *winch_stepper_alloc(double anchor_x
        , double anchor_y, double anchor_z);
"""

defs_kin_extruder = """
    struct stepper_kinematics *extruder_stepper_alloc(void);
    void extruder_stepper_free(struct stepper_kinematics *sk);
    void extruder_set_pressure_advance(struct stepper_kinematics *sk
        , double print_time, double pressure_advance, double smooth_time);
    int extruder_set_pressure_curve(struct stepper_kinematics *sk
        , double print_time, const double *velocity, const double *extra
        , int num_points, double smooth_time);
"""

defs_kin_shaper = """
    int input_shaper_set_shaper_params(struct stepper_kinematics *sk, char axis
        , int n, double a[], double t[]);
    int input_shaper_set_sk(struct stepper_kinematics *sk
        , struct stepper_kinematics *orig_sk);
    void input_shaper_update_sk(struct stepper_kinematics *sk);
    struct stepper_kinematics * input_shaper_alloc(void);
"""

defs_kin_idex = """
    void dual_carriage_set_sk(struct stepper_kinematics *sk
        , struct stepper_kinematics *orig_sk);
    int dual_carriage_set_transform(struct stepper_kinematics *sk
        , char axis, double scale, double offs);
    struct stepper_kinematics * dual_carriage_alloc(void);
"""

# Valve Oil: step-timing phase correction (phase_shift.c)
defs_phase_shift = """
    struct phase_shift *phase_shift_alloc(void);
    void phase_shift_free(struct phase_shift *ps);
    void phase_shift_limits(int *maxh, int *nspd);
    double phase_shift_velocity_window(void);
    void phase_shift_set_mute(struct phase_shift *ps, int mute);
    void phase_shift_set_params(struct phase_shift *ps, double origin
        , double angle0, double k, double vmin, double vfull
        , double vfade0, double vfade1, double vband);
    int phase_shift_set_harmonics(struct phase_shift *ps, int nh, int *h);
    int phase_shift_set_table(struct phase_shift *ps, int dir, int slot
        , int n, double *v, double *mag_mm, double *pha);
    double phase_shift_eval(struct phase_shift *ps, double pos
        , double velocity);
    void phase_shift_install(struct stepper_kinematics *sk
        , struct phase_shift *ps);
"""

defs_serialqueue = """
    #define MESSAGE_MAX 64
    struct pull_queue_message {
        uint8_t msg[MESSAGE_MAX];
        int len;
        double sent_time, receive_time;
        uint64_t notify_id;
    };

    struct serialqueue *serialqueue_alloc(int serial_fd, char serial_fd_type
        , int client_id, char name[16]);
    void serialqueue_exit(struct serialqueue *sq);
    void serialqueue_free(struct serialqueue *sq);
    struct command_queue *serialqueue_alloc_commandqueue(void);
    void serialqueue_free_commandqueue(struct command_queue *cq);
    void serialqueue_send(struct serialqueue *sq, struct command_queue *cq
        , uint8_t *msg, int len, uint64_t min_clock, uint64_t req_clock
        , uint64_t notify_id);
    void serialqueue_pull(struct serialqueue *sq
        , struct pull_queue_message *pqm);
    void serialqueue_set_wire_frequency(struct serialqueue *sq
        , double frequency);
    void serialqueue_set_receive_window(struct serialqueue *sq
        , int receive_window);
    void serialqueue_set_clock_est(struct serialqueue *sq, double est_freq
        , double conv_time, uint64_t conv_clock);
    void serialqueue_get_stats(struct serialqueue *sq, char *buf, int len);
    int serialqueue_extract_old(struct serialqueue *sq, int sentq
        , struct pull_queue_message *q, int max);
    typedef void (*fastsink_cb)(void *ctx, double eventtime
        , uint8_t *data, int len);
    struct fastsink *serialqueue_add_fastsink(struct serialqueue *sq
        , uint8_t *prefix, int prefix_len, fastsink_cb cb, void *ctx);
    void serialqueue_free_fastsink(struct serialqueue *sq
        , struct fastsink *fs);
"""

defs_trdispatch = """
    void trdispatch_start(struct trdispatch *td, uint32_t dispatch_reason);
    void trdispatch_stop(struct trdispatch *td);
    struct trdispatch *trdispatch_alloc(void);
    struct trdispatch_mcu *trdispatch_mcu_alloc(struct trdispatch *td
        , struct serialqueue *sq, struct command_queue *cq, uint32_t trsync_oid
        , uint32_t set_timeout_msgtag, uint32_t trigger_msgtag
        , uint32_t state_msgtag);
    void trdispatch_mcu_setup(struct trdispatch_mcu *tdm
        , uint64_t last_status_clock, uint64_t expire_clock
        , uint64_t expire_ticks, uint64_t min_extend_ticks);
"""

defs_pyhelper = """
    void set_python_logging_callback(void (*func)(const char *));
    double get_monotonic(void);
    int set_thread_name(char name[16]);
"""

defs_std = """
    void free(void*);
"""

# Valve Oil: vo_klippy.so's functions (klippy/vo_klippy.py), a library of its
# own that opens with this FFI, declared here so _chelper_cdef.py holds them
# parsed too
defs_vo_klippy = """
    size_t vo_bulk_ring_bytes(uint32_t slots);
    int32_t vo_bulk_ring_init(void *ring, size_t bytes, uint32_t slots
        , uint32_t prefix_len);
    void vo_bulk_ring_sink(void *ring, double eventtime, uint8_t *data
        , int32_t len);
    void vo_bulk_ring_clear(void *ring);
    uint32_t vo_bulk_ring_pending(void *ring);
    uint64_t vo_bulk_ring_dropped(void *ring);
    struct vo_bulk_decode_args {
        int64_t last_sequence;
        int32_t samples_per_block;
        int32_t bytes_per_sample;
        double time_base;
        double chip_base;
        double inv_freq;
        int32_t axis_index[3];
        double axis_scale[3];
        int32_t round6;
    };
    struct vo_bulk_decode_result {
        uint32_t samples;
        uint32_t frames;
        int64_t last_chip_clock;
    };
    int32_t vo_bulk_decode(void *ring, const struct vo_bulk_decode_args *a
        , double *out, uint32_t out_samples
        , struct vo_bulk_decode_result *r);
    int32_t vo_bulk_pack_live(const double *samples, uint64_t count
        , uint8_t *out);

    struct vo_aht20_out {
        int32_t event;
        int32_t humidity;
        double temperature;
        const char *fault;
        double wait;
        int32_t off;
        int32_t write_len;
        uint8_t write[4];
        int32_t read_len;
    };
    size_t vo_aht20_bytes(void);
    int32_t vo_aht20_init(void *state, size_t bytes, uint32_t prefix_len);
    void vo_aht20_sink(void *state, double eventtime, uint8_t *data
        , int32_t len);
    int32_t vo_aht20_step(void *state, double now, double report_wait
        , int32_t off, struct vo_aht20_out *out);

    typedef void (*vo_tag_send_fn)(void *sq, void *cq, const uint8_t *msg
        , int32_t len, uint64_t min_clock, uint64_t req_clock
        , uint64_t notify_id);
    struct vo_tag_prefix {
        uint32_t len;
        uint8_t bytes[8];
    };
    struct vo_tag_link {
        void *serialqueue;
        void *command_queue;
        vo_tag_send_fn send;
        struct vo_tag_prefix commands[3];
        struct vo_tag_prefix replies[3];
    };
    struct vo_tag_out {
        int32_t doing;
        double wait;
        int32_t what;
        int32_t block;
        int32_t second;
        uint8_t key[6];
    };
    struct vo_tag_decoded {
        char brand[96];
        char material[96];
        char kind[96];
        char alias[96];
        char code[96];
        uint32_t codes[3];
        uint32_t color_count;
        uint8_t colors[15];
        uint8_t spare;
    };
    struct vo_tag {
        int32_t status;
        int32_t kind;
        int32_t layout;
        int32_t page;
        int32_t blank;
        int32_t has_block;
        int32_t held;
        uint32_t held_len;
        uint32_t id;
        uint32_t uid_len;
        uint8_t sak;
        uint8_t uid[10];
        uint8_t ident[20];
        uint8_t block[16];
        char name[96];
        struct vo_tag_decoded decoded;
    };
    struct vo_tag_check {
        int32_t writable;
        int32_t no_room;
        const char *reason;
        int32_t number;
        int32_t chip;
        int32_t written;
        int32_t verified;
        int32_t lost;
    };
    struct vo_tag_report {
        uint64_t blocks;
        uint8_t keys[16];
        uint32_t version_len;
        uint8_t version[16];
    };
    struct vo_tag_slot {
        int32_t end;
        int32_t confirmed;
        int32_t blank;
        uint32_t blank_id;
        int32_t stayed;
        uint32_t looks;
        uint8_t block[16];
    };
    struct vo_tag_ack {
        uint8_t answered;
        uint8_t error;
        uint16_t bits;
        uint8_t data[4];
    };
    struct vo_tag_found {
        struct vo_tag tag;
        struct vo_tag_check check;
        struct vo_tag_decoded now;
        struct vo_tag_report report;
        struct vo_tag_slot slot;
        uint8_t memory[1024];
        uint32_t ack_count;
        struct vo_tag_ack acks[224];
    };
    struct vo_tag_filament {
        char id[6];
        uint16_t color_count;
        uint8_t colors[12];
    };
    int32_t vo_box_tag_filament(const struct vo_tag_decoded *decoded
        , int32_t layout, const uint8_t *library, uint32_t library_len
        , const uint8_t *catalog, uint32_t catalog_len, double limit
        , uint8_t *out, uint32_t room);
    int32_t vo_box_tags(const uint8_t *call, uint32_t len, uint8_t *out
        , uint32_t room);
    size_t vo_tag_bytes(void);
    size_t vo_tag_found_bytes(void);
    int32_t vo_tag_init(void *state, size_t bytes
        , const struct vo_tag_link *link);
    void *vo_tag_sink_of(void *state, int32_t which);
    void vo_tag_sink(void *sink, double eventtime, uint8_t *data
        , int32_t len);
    int32_t vo_tag_start(void *state, int32_t what, const uint8_t *ident
        , int32_t openspool, const uint8_t *data, size_t len);
    int32_t vo_tag_step(void *state, double now, struct vo_tag_out *out);
    int32_t vo_tag_answer(void *state, double now, int32_t status
        , int32_t logged_in, const uint8_t *data, size_t len);
    void vo_tag_stop(void *state);
    void vo_tag_spool_turns(void *state, const double *legs, size_t count);
    void vo_tag_spool_stopped(void *state);
    int32_t vo_tag_write_next(void *state, uint32_t id
        , const uint8_t *area);
    const struct vo_tag_found *vo_tag_found(const void *state);
    int32_t vo_tag_area(const char *id, const char *name
        , const uint8_t *colors, uint32_t count, uint8_t *out);
    int32_t vo_tag_openspool(const char *name, const char *vendor
        , const char *kind, const char *low, const char *high
        , const uint8_t *colors, uint32_t count, uint8_t *out
        , size_t capacity);
    int32_t vo_tag_filament(const uint8_t *block
        , struct vo_tag_filament *out);
    int32_t vo_tag_ident(const uint8_t *uid, size_t len, uint8_t sak
        , uint8_t *out);

    struct vo_box_filament {
        uint32_t name;
        uint32_t name_len;
        uint32_t entry;
        uint32_t entry_len;
        uint32_t id;
        uint32_t id_len;
    };
    struct vo_box_reading {
        int32_t temperature;
        int32_t target;
        int32_t humidity;
        uint8_t inserted[4];
    };
    struct vo_box_status_in {
        const uint8_t *saved;
        const uint8_t *library;
        const struct vo_box_filament *index;
        uint32_t saved_len;
        uint32_t library_len;
        uint32_t filaments;
        int32_t hub;
        int32_t toolhead;
        int32_t has_box;
        uint32_t version;
        struct vo_box_reading boxes[4];
    };
    size_t vo_box_status_bytes(void);
    int32_t vo_box_status_init(void *state, size_t bytes);
    int32_t vo_box_library_read(const uint8_t *text, uint32_t len
        , struct vo_box_filament *index, uint32_t room);
    int32_t vo_box_status_update(void *state
        , const struct vo_box_status_in *in, uint8_t *out, uint32_t room);
    int32_t vo_box_command(const uint8_t *call, uint32_t len
        , const uint8_t *library, uint32_t library_len
        , uint8_t *out, uint32_t room);
    size_t vo_box_feed_bytes(void);
    int32_t vo_box_feed_init(void *state, size_t bytes);
    int32_t vo_box_feed(void *state, const uint8_t *call, uint32_t len
        , double step, uint8_t *out, uint32_t room);
    int32_t vo_box_lights(const int8_t *states, uint32_t slots, double now
        , uint8_t *levels);
    double vo_box_heat_left(int32_t has_failed, int64_t sets_since
        , double target, int32_t flow_runs, int32_t flow_waits
        , int32_t prints, int32_t command_runs);
    int32_t vo_box_slot_read(int32_t end, const uint8_t *block, int32_t slot
        , uint8_t *out, uint32_t room);

    typedef void (*vo_trapq_append_fn)(void *tq, double print_time
        , double accel_t, double cruise_t, double decel_t
        , double start_pos_x, double start_pos_y, double start_pos_z
        , double axes_r_x, double axes_r_y, double axes_r_z
        , double start_v, double cruise_v, double accel);
    struct vo_sweep_args {
        const double *seq;
        uint32_t count;
        double start_pos[3];
        double dir[3];
        double end_accel;
    };
    struct vo_sweep_bounds {
        double min_pos[3];
        double max_pos[3];
        double max_v;
        double max_accel;
        double test_accel;
    };
    struct vo_sweep_out {
        double end_time;
        double end_pos[3];
        double end_v;
        double freq;
        int32_t new_hz;
        int32_t done;
    };
    size_t vo_sweep_bytes(void);
    int32_t vo_sweep_init(void *state, size_t bytes
        , const struct vo_sweep_args *a, struct vo_sweep_bounds *bounds);
    int32_t vo_sweep_append(void *state, void *tq, vo_trapq_append_fn append
        , double print_time, double max_duration, struct vo_sweep_out *out);
    int32_t vo_sweep_stop(void *state, void *tq, vo_trapq_append_fn append
        , double print_time, double accel, struct vo_sweep_out *out);
    struct vo_sweep_gen {
        double freq_start;
        double freq_end;
        double accel_per_hz;
        double hz_per_sec;
        double sweeping_accel;
        double sweeping_period;
    };
    int64_t vo_sweep_generate(const struct vo_sweep_gen *gen, double *out
        , uint64_t capacity);

    struct vo_mbus_step {
        uint32_t unanswered;
        uint32_t len;
        uint8_t data[48];
        double wait;
    };
    struct vo_mbus_heard {
        int32_t kind;
        uint32_t address;
        uint32_t ends;
    };
    size_t vo_mbus_bytes(void);
    int32_t vo_mbus_init(void *state, size_t bytes);
    int32_t vo_mbus_register(void *state, uint32_t address);
    int32_t vo_mbus_add(void *state, const uint8_t *data, size_t len
        , int32_t expects_reply);
    int32_t vo_mbus_frame(uint32_t address, uint32_t function
        , const uint8_t *data, size_t len, uint8_t *into);
    int32_t vo_mbus_next(void *state, double now, struct vo_mbus_step *step);
    int32_t vo_mbus_hear(void *state, double now, const uint8_t *data
        , size_t len, struct vo_mbus_heard *heard);
    void vo_mbus_stop(void *state);
    const char *vo_mbus_message(int32_t code);

    struct vo_mup_step {
        int32_t kind, status;
        uint32_t value, len;
        uint8_t data[56];
        double wait, percent;
    };
    size_t vo_mup_bytes(void);
    int32_t vo_mup_init(void *state, size_t bytes, uint32_t address
        , const uint8_t *name, size_t len, size_t size);
    int32_t vo_mup_next(void *state, double now, const uint8_t *image
        , size_t len, struct vo_mup_step *step);
    int32_t vo_mup_hear(void *state, double now, uint32_t byte
        , const uint8_t *image, size_t len);
    int32_t vo_mup_reply(void *state, double now, const uint8_t *data
        , size_t len);
    const char *vo_mup_message(int32_t status);

    struct vo_cld_config {
        uint32_t address;
        uint32_t run_current;
        uint32_t home_current;
        uint32_t microstep;
        uint32_t homing_trigger_sval;
        uint32_t homing_trigger_eval;
        uint32_t trigger_current;
        uint32_t trigger_time;
        uint32_t trigger_speed;
        uint32_t batch;
        double query_cycle;
        uint8_t axis;
    };
    struct vo_cld_action {
        int32_t kind;
        uint32_t len;
        double until;
        uint8_t data[48];
        char text[640];
    };
    struct vo_cld_status {
        const char *state;
        char version[16];
        char hardware[8];
        int32_t answers;
        int32_t has_temperature;
        int32_t temperature;
        int32_t has_faults;
        int32_t ours;
        char faults[96];
    };
    size_t vo_cld_bytes(void);
    size_t vo_cld_job_bytes(void);
    int32_t vo_cld_init(void *state, size_t bytes
        , const struct vo_cld_config *config);
    int32_t vo_cld_begin(void *state, void *job, size_t bytes, int32_t kind
        , uint32_t command, double first, double second);
    int32_t vo_cld_step(void *job, double now, int32_t stopped
        , const uint8_t *reply, size_t len, struct vo_cld_action *action);
    int32_t vo_cld_hear(void *state, int32_t stopped, const uint8_t *data
        , size_t len, struct vo_cld_action *action);
    int32_t vo_cld_status(void *state, struct vo_cld_status *status);
    int32_t vo_cld_homes(void *state);
    void vo_cld_set_homes(void *state, int32_t homes);
    void vo_cld_motor_off(void *state);
    int32_t vo_cld_is_set_up(void *state);
    double vo_cld_ready(void *state, double now);
    const char *vo_cld_command_name(uint32_t command);
    const char *vo_cld_command_help(uint32_t command);
    const char *vo_cld_command_value(uint32_t command, uint32_t value
        , uint32_t *highest);

    struct vo_cuc_options {
        int32_t motor;
        int32_t microsteps;
        double current;
        double threshold;
        double gains[6];
    };
    struct vo_cuc_numbers {
        uint32_t motor;
        uint32_t microsteps;
        uint32_t current;
        uint32_t after_restart;
        uint32_t threshold;
        uint32_t gains[6];
    };
    struct vo_cuc_touches {
        uint32_t short_ones;
    };
    struct vo_cuc_touch {
        int32_t reason;
        int32_t watching;
        uint32_t clock;
        uint64_t began;
        uint64_t now;
        double frequency;
    };
    int32_t vo_cuc_numbers(const struct vo_cuc_options *options
        , struct vo_cuc_numbers *into);
    int32_t vo_cuc_current(double amperes, uint32_t *into);
    uint32_t vo_cuc_look(uint64_t began, uint64_t again);
    int32_t vo_cuc_ended(struct vo_cuc_touches *touches
        , const struct vo_cuc_touch *touch, uint64_t *clock);
    const char *vo_cuc_message(int32_t code);

    struct vo_lc_setup {
        double frequency;
        uint32_t oid;
        uint32_t trsync_oid;
        uint32_t threshold;
        int32_t commands[8];
        uint32_t prefix_lens[6];
    };
    struct vo_lc_run {
        int32_t op;
        uint64_t clock;
        int32_t action;
        uint32_t len;
        uint8_t data[64];
        double pause;
        int32_t value;
        uint32_t homing;
        uint32_t trigger_clock;
        char text[80];
        uint32_t place;
        uint32_t asked;
    };
    struct vo_lc_console {
        const char *name;
        const char *help;
        int32_t op;
    };
    int32_t vo_lc_config(double delta_v, int32_t one_board);
    double vo_lc_millivolts(int32_t counts);
    const char *vo_lc_command(uint32_t place);
    const char *vo_lc_reply(uint32_t place);
    int32_t vo_lc_console(uint32_t place, struct vo_lc_console *command);
    size_t vo_lc_bytes(void);
    int32_t vo_lc_init(void *state, size_t bytes
        , const struct vo_lc_setup *setup);
    void *vo_lc_mailbox(void *state, uint32_t place);
    void vo_lc_sink(void *mailbox, double eventtime, uint8_t *data
        , int32_t len);
    int32_t vo_lc_next(void *state, struct vo_lc_run *run);
    int32_t vo_lc_touch(void *state, const struct vo_lc_run *run
        , uint32_t reason, uint64_t now, uint64_t *trigger);
    const char *vo_lc_message(int32_t code);

    struct vo_zh_check {
        int32_t action;
        uint32_t zero;
        uint32_t lifts;
        uint32_t count;
        uint32_t failed;
        double lift;
        double heights[3];
        char text[320];
    };
    int32_t vo_zh_next(struct vo_zh_check *check, double height);

    struct vo_exact_home {
        double cycle[2];
        double turn[2];
        double at[2];
        double learned[2];
        double seen[20][2];
        int32_t whole[2];
        uint32_t since;
        uint32_t held;
        uint32_t known;
        uint32_t count;
        int32_t action;
        double off[2];
    };
    int32_t vo_exact_home(struct vo_exact_home *home);
"""

defs_all = [
    defs_pyhelper, defs_serialqueue, defs_std, defs_stepcompress,
    defs_steppersync, defs_itersolve, defs_trapq, defs_trdispatch,
    defs_kin_cartesian, defs_kin_corexy, defs_kin_corexz, defs_kin_delta,
    defs_kin_deltesian, defs_kin_polar, defs_kin_rotary_delta, defs_kin_winch,
    defs_kin_extruder, defs_kin_shaper, defs_kin_idex,
    defs_kin_generic_cartesian, defs_phase_shift, defs_vo_klippy,
]

# Update filenames to an absolute path
def get_abs_files(srcdir, filelist):
    return [os.path.join(srcdir, fname) for fname in filelist]

# Return the list of file modification times
def get_mtimes(filelist):
    out = []
    for filename in filelist:
        try:
            t = os.path.getmtime(filename)
        except os.error:
            continue
        out.append(t)
    return out

# Check if the code needs to be compiled
def check_build_code(sources, target):
    src_times = get_mtimes(sources)
    obj_times = get_mtimes([target])
    return not obj_times or max(src_times) > min(obj_times)

# Check if the current gcc version supports a particular command-line option
def check_gcc_option(option):
    cmd = "%s %s -S -o /dev/null -xc /dev/null > /dev/null 2>&1" % (
        GCC_CMD, option)
    res = os.system(cmd)
    return res == 0

# Check if the current gcc version supports a particular command-line option
def do_build_code(cmd):
    res = os.system(cmd)
    if res:
        msg = "Unable to build C code module (error=%s)" % (res,)
        logging.error(msg)
        raise Exception(msg)

# Build the main c_helper.so c code library
def check_build_c_library():
    srcdir = os.path.dirname(os.path.realpath(__file__))
    srcfiles = get_abs_files(srcdir, SOURCE_FILES)
    ofiles = get_abs_files(srcdir, OTHER_FILES)
    destlib = get_abs_files(srcdir, [DEST_LIB])[0]
    if not check_build_code(srcfiles+ofiles+[__file__], destlib):
        # Code already built
        return destlib
    # Select command line options
    if check_gcc_option(SSE_FLAGS):
        cmd = "%s %s %s" % (GCC_CMD, SSE_FLAGS, COMPILE_ARGS)
    else:
        cmd = "%s %s" % (GCC_CMD, COMPILE_ARGS)
    # Invoke compiler
    logging.info("Building C code module %s", DEST_LIB)
    tempdestlib = get_abs_files(srcdir, ["_temp_" + DEST_LIB])[0]
    do_build_code(cmd % (tempdestlib, ' '.join(srcfiles)))
    # Rename from temporary file to final file name
    os.rename(tempdestlib, destlib)
    return destlib

FFI_main = None
FFI_lib = None
pyhelper_logging_callback = None

# Helper invoked from C errorf() code to log errors
def logging_callback(msg):
    logging.error(FFI_main.string(msg))

# Valve Oil: the digest _chelper_cdef.py records of the declarations it was
# made from
def defs_sha256():
    import hashlib
    return hashlib.sha256("\0".join(defs_all).encode()).hexdigest()

# Valve Oil: an FFI with defs_all declared. _chelper_cdef.py holds them
# already parsed (cffi's out-of-line ABI mode), so Klipper doesn't load
# pycparser and parse them at every start, which took about 1.3 s and 4 MB
# on the printers. scripts/build_klipper_chelper.py makes it from defs_all,
# and it is used only when made from these exact declarations.
def _declared_ffi():
    try:
        from . import _chelper_cdef
        if _chelper_cdef.DEFS_SHA256 == defs_sha256():
            return _chelper_cdef.ffi
        logging.info("chelper: _chelper_cdef.py is for other declarations;"
                     " parsing them")
    except Exception:
        logging.info("chelper: _chelper_cdef.py can't be used; parsing the"
                     " declarations", exc_info=True)
    import cffi
    ffi = cffi.FFI()
    for d in defs_all:
        ffi.cdef(d)
    return ffi

# Valve Oil: the FFI with defs_all declared, without building or opening
# c_helper.so, for vo_klippy.so
FFI_declared = None
def get_declared_ffi():
    global FFI_declared
    if FFI_declared is None:
        FFI_declared = _declared_ffi()
    return FFI_declared

# Return the Foreign Function Interface api to the caller
def get_ffi():
    global FFI_main, FFI_lib, pyhelper_logging_callback
    if FFI_lib is None:
        # Check if library needs to be built, and build if so
        destlib = check_build_c_library()
        # Open library
        FFI_main = get_declared_ffi()
        FFI_lib = FFI_main.dlopen(destlib)
        # Setup error logging
        pyhelper_logging_callback = FFI_main.callback("void func(const char *)",
                                                      logging_callback)
        FFI_lib.set_python_logging_callback(pyhelper_logging_callback)
    return FFI_main, FFI_lib


######################################################################
# hub-ctrl hub power controller
######################################################################

HC_COMPILE_CMD = "gcc -Wall -g -O2 -o %s %s -lusb"
HC_SOURCE_FILES = ['hub-ctrl.c']
HC_SOURCE_DIR = '../../lib/hub-ctrl'
HC_TARGET = "hub-ctrl"
HC_CMD = "sudo %s/hub-ctrl -h 0 -P 2 -p %d"

def run_hub_ctrl(enable_power):
    srcdir = os.path.dirname(os.path.realpath(__file__))
    hubdir = os.path.join(srcdir, HC_SOURCE_DIR)
    srcfiles = get_abs_files(hubdir, HC_SOURCE_FILES)
    destlib = get_abs_files(hubdir, [HC_TARGET])[0]
    if check_build_code(srcfiles, destlib):
        logging.info("Building C code module %s", HC_TARGET)
        do_build_code(HC_COMPILE_CMD % (destlib, ' '.join(srcfiles)))
    os.system(HC_CMD % (hubdir, enable_power))


if __name__ == '__main__':
    get_ffi()
