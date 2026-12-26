// Stands in for chelper's pyhelper.c and serialqueue.c, which need Linux, in
// installer/tests/klipper/test_box_pull_steps.py. The messages Klipper's
// step generation sends each board are kept, encoded, for the test to run.
//
// This file may be distributed under the terms of the GNU GPLv3 license.

#include <stdarg.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "pyhelper.h"
#include "serialqueue.h"

#define MAX_BOARDS 4
static uint8_t *sent[MAX_BOARDS];
static int sent_len[MAX_BOARDS];

void
errorf(const char *fmt, ...)
{
    va_list args;
    va_start(args, fmt);
    vfprintf(stderr, fmt, args);
    va_end(args);
    fputc('\n', stderr);
}

void
report_errno(char *where, int rc)
{
    errorf("%s: %d", where, rc);
}

int
set_thread_name(char name[16])
{
    return 0;
}

struct command_queue *
serialqueue_alloc_commandqueue(void)
{
    return NULL;
}

void
serialqueue_free_commandqueue(struct command_queue *cq)
{
}

// The test passes each board's number as its serialqueue
void
serialqueue_send_batch(struct serialqueue *sq, struct command_queue *cq
                       , struct list_head *msgs)
{
    int board = (int)(intptr_t)sq;
    while (!list_empty(msgs)) {
        struct queue_message *qm = list_first_entry(
            msgs, struct queue_message, node);
        list_del(&qm->node);
        sent[board] = realloc(sent[board], sent_len[board] + qm->len);
        memcpy(&sent[board][sent_len[board]], qm->msg, qm->len);
        sent_len[board] += qm->len;
        free(qm);
    }
}

// Take the bytes sent to 'board' so far
int
host_take(int board, uint8_t *out, int max)
{
    int len = sent_len[board] < max ? sent_len[board] : max;
    if (!len)
        return 0;
    memcpy(out, sent[board], len);
    memmove(sent[board], &sent[board][len], sent_len[board] - len);
    sent_len[board] -= len;
    return len;
}
