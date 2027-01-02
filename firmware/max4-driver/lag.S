@ Ends a Max 4's X or Y touch once the homing motor is further behind its steps than it ever is in free travel. The
@ driver's own detector (QIDI's firmware 03.01.10.15) waits for the motor to slow down, and by then the motor has often
@ slipped a cycle against the frame.
@
@ It runs in QIDI's detector (0x8013bf0), and so only while a touch is armed (0x56 1). To end a touch it takes QIDI's own
@ way out, which pulls the end stop line for 20 ms and counts the touch in 0xF2. QIDI's detector stays as it is, and
@ whichever sees the frame first ends the touch.
@
@ The limit is the position error that 0x89 sets, in 1024ths of an electrical cycle (0.78 mm of belt). QIDI's firmware
@ uses that setting only with 0x88 on, which a Max 4 never has, and its default is 400. Anything but 160 to 250 is off. A
@ motor pushes hardest at 256. Whole cycles don't count, since a motor that slipped keeps them in its position error.
@
@ The last four data bytes of 0xF2, which QIDI's firmware always sends as 0, tell about the last touch: two that aren't 0
@ when the limit ended it, and the furthest the motor was behind. That works without a limit too. The third byte of the
@ version (0x40) is 1 instead of 0, which Klipper shows as valve_oil_firmware.
@
@ scripts/generate_max4_driver_manifest.py builds it into firmware/max4-driver-valve-oil-v1.json, into the 116 blank bytes
@ behind QIDI's firmware. The driver writes the 32 after those itself.
    .syntax unified
    .cpu cortex-m4
    .fpu fpv4-sp-d16
    .thumb
    .text

    .equ LIMIT_MIN, 160
    .equ LIMIT_MAX, 250
    .equ LIMIT, 0x4e        @ 0x89's setting, from SEEN
@ SEEN is 0xF2's unused counter: the furthest behind in its low half, and the mark in its high half.
@ BEHIND is the position error, a float in radians of the electrical cycle, which the control interrupt writes at 20 kHz.

@ In place of the call that starts QIDI's detector.
    .global start
    .thumb_func
start:
    ldr r1, =SEEN
    movs r0, #0
    str r0, [r1]
    b.w QIDI_START

@ In place of a call in the two loops that wait, 1 ms at a time, for the motor to have moved 3.8 mm and to be fast enough.
@ QIDI_END is the part of QIDI's detector that ends the touch. It is in the function this was called from.
    .global waiting
    .thumb_func
waiting:
    mov ip, lr
    bl too_far
    mov lr, ip
    bcc.w QIDI_END
    b.w QIDI_LOADER

@ In place of the call that takes the speed's absolute value, in the loop that ends the touch once it is under the limit
@ of 0x51.
    .global falling
    .thumb_func
falling:
    push {r0, lr}
    bl too_far
    pop.w {r0, lr}
    bcs.w QIDI_ABS
    strh r1, [r1, #2]
    movs r0, #0
    bx lr

@ Carry clear when the motor is too far behind. Leaves SEEN in r1, and ip as it is.
    .thumb_func
too_far:
    ldr r1, =BEHIND
    vldr s0, [r1]
    vldr s1, TO_COUNTS
    vmul.f32 s0, s0, s1
    vcvt.s32.f32 s0, s0
    vmov r2, s0
    lsls r2, r2, #22        @ without whole cycles, -512 to 511
    asrs r2, r2, #22
    it mi
    rsbmi r2, r2, #0
    ldr r1, =SEEN
    ldrh r3, [r1]
    cmp r2, r3
    it hi
    strhhi r2, [r1]
    ldrh r3, [r1, #LIMIT]
    sub r0, r3, #LIMIT_MIN
    cmp r0, #LIMIT_MAX - LIMIT_MIN + 1
    it cc
    cmpcc r3, r2
    bx lr
    .align 2
TO_COUNTS: .float 162.97466  @ 1024 / 2 pi
