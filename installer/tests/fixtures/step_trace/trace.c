// Test only: installer/tests/step_trace.py puts this into a test copy of
// serialqueue.c. The library that ships doesn't have it.
//
// Writes every message Klipper hands to a serial queue to the file
// VO_STEP_TRACE names, in the order it hands them over, a line each:
//   <board's queue> <command queue> <min_clock> <req_clock> <message in hex>
// Command queues are numbered as they first send. The idea is Kaliru's
// (https://github.com/Rusti3D/kaliru, tools/ref_trace.patch).
static void
vo_trace_batch(struct serialqueue *sq, struct command_queue *cq
               , struct list_head *msgs)
{
    static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
    static struct command_queue *queues[1024];
    static FILE *file;
    const char *path = getenv("VO_STEP_TRACE");
    if (!path)
        return;
    pthread_mutex_lock(&lock);
    if (!file)
        file = fopen(path, "w");
    int id = 0;
    while (id < ARRAY_SIZE(queues) && queues[id] && queues[id] != cq)
        id++;
    if (!file || id >= ARRAY_SIZE(queues))
        abort();
    queues[id] = cq;
    struct queue_message *qm;
    list_for_each_entry(qm, msgs, node) {
        fprintf(file, "%s %d %llu %llu ", sq->name, id
                , (unsigned long long)qm->min_clock
                , (unsigned long long)qm->req_clock);
        int i;
        for (i = 0; i < qm->len; i++)
            fprintf(file, "%02x", qm->msg[i]);
        fputc('\n', file);
    }
    fflush(file);
    pthread_mutex_unlock(&lock);
}

