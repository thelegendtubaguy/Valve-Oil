// fm17550_transceive oid=%c data=%*s  ->  fm17550_transceive_return oid=%c status=%c data=%*s
//
// data: reader command (0x0c Transceive or 0x0e MFAuthent), timeout units for
// QIDI's timer setup, then the bytes for the FIFO. Frames go out with the
// CRC setting left by fm17550_select (on), so the reader appends and checks CRC.
// status: 1 when the reader reported no error, else 0.
// data: error flags, Status2Reg (bit 3 = Crypto1 on), received bit count
// (little-endian u16), then the received bytes (at most 44).
#include "qidi_box_02_03_01_21.h"

void fm17550_transceive_cb(uint32_t *args)
{
    uint32_t oid = args[0], len = args[1];
    const uint8_t *data = (const uint8_t *)args[2];
    uint8_t *obj = lookup_reader(oid);
    void *spi = OBJ_SPI(obj);
    uint8_t out[48];
    uint8_t rx[96];
    int32_t bits = 0;
    uint32_t status = 0, count = 4, i, error = 0xff;

    for (i = 0; i < 4; i++)
        out[i] = 0;
    if (len >= 3 && len <= 34 && (data[0] == 0x0c || data[0] == 0x0e)) {
        fm_set_timeout(obj, data[1]);
        error = fm_execute(obj, data[0], data + 2, len - 2, rx, &bits);
        if (bits < 0)
            bits = 0;
        count = ((uint32_t)bits + 7) / 8;
        if (count > sizeof(out) - 4)
            count = sizeof(out) - 4;
        for (i = 0; i < count; i++)
            out[4 + i] = rx[i];
        count += 4;
        status = error == 0;
        out[1] = reg_read(spi, 0x08);
        out[2] = (uint8_t)bits;
        out[3] = (uint8_t)(bits >> 8);
    }
    out[0] = (uint8_t)error;
    command_sendf(ENCODER_TRANSCEIVE_RETURN, oid, status, count, out);
}

// QIDI's reader exchange (fm_execute) waits for the reader's interrupt bits
// with no limit of its own, so a reader that stops answering mid-exchange held
// the Box in that loop until its watchdog reset it. A limit per exchange is
// not enough: QIDI's tag read runs its authentication or block read and then
// its halt back to back, its card poll runs a select for each reader, and the
// USB task runs every command in its buffer, all without going back to the
// task loop, where the only watchdog reload is. So every wait in a pass shares
// one deadline, counted from that reload.
//
// fm_kick_stamp replaces "ldr.w r2, [sl, #4]", the task loop's read of
// DWT->CYCCNT right after it reloads the watchdog: it does that and records
// the value at 0x200003ac, padding before the u64 at 0x200003b0 that nothing
// else touches. r3 is dead there, and lr is unused by the task loop.
__attribute__((naked, used)) void fm_kick_stamp(void)
{
    __asm volatile(
        "ldr.w r2, [sl, #4]\n"
        "movw r3, #0x03ac\n"
        "movt r3, #0x2000\n"
        "str r2, [r3]\n"
        "bx lr\n");
}

// fm_wait_check replaces "ldrb.w r4, [sp, #0xc]", the wait's load of the
// reader's ComIrqReg, and runs on fm_execute's stack frame (sp unchanged by
// the bl) with r2 and r3, which are dead there. Once 200 ms (16,800,000 cycles
// at 84 MHz) have passed since the watchdog was last reloaded, it leaves the
// wait through QIDI's own timeout ending at 0x0800ab32 with error 0x20 and
// nothing received, as when the reader's timer runs out. Every later wait in
// the same pass ends at its first check. The watchdog takes at least about
// 350 ms; a pass starts at most about 100 ms after the reload (Klipper's
// periodic wake), which leaves a reader that answers about 100 ms.
__attribute__((naked, used)) void fm_wait_check(void)
{
    __asm volatile(
        "ldrb.w r4, [sp, #0xc]\n"
        "movw r2, #0x1004\n"
        "movt r2, #0xe000\n"
        "ldr r2, [r2]\n"
        "movw r3, #0x03ac\n"
        "movt r3, #0x2000\n"
        "ldr r3, [r3]\n"
        "subs r2, r2, r3\n"
        "movw r3, #0x5900\n"
        "movt r3, #0x0100\n"
        "cmp r2, r3\n"
        "bhi 1f\n"
        "bx lr\n"
        "1:\n"
        "movs r7, #0x20\n"
        "movw r3, #0xab33\n"
        "movt r3, #0x0800\n"
        "bx r3\n");
}

// QIDI's fm17550_read_card_cb sets status 1 (obj+0xf6) once the select
// succeeds, then authenticates and reads block 4 into its data (obj+0xe6,
// the 16 bytes before the status) without checking either. A tag that
// refused the login, or a reader that stopped answering, left status 1 with
// whatever an earlier read had left in the data, which QIDI's host takes for
// the tag's filament. read_card_block replaces "bl fm_read_block"
// (0x0800fb9c) there: when the login or the read fails it clears the data and
// the status, so the read answers no tag, as when the select fails.
__attribute__((naked, used)) void read_card_block(void)
{
    __asm volatile(
        "push {r0, r1, r2, lr}\n"
        "movw r3, #0xfb9d\n"
        "movt r3, #0x0800\n"
        "blx r3\n"
        "pop {r1, r2}\n"
        "cbz r0, 2f\n"
        "movs r0, #0\n"
        "movs r3, #17\n"
        "1:\n"
        "subs r3, #1\n"
        "strb r0, [r2, r3]\n"
        "bne 1b\n"
        "2:\n"
        "pop {r3, pc}\n");
}
