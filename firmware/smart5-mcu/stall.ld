SECTIONS {
  . = STALL_STATE;  /* the end of step_loss.c, which the build gives */
  .state : { KEEP(*(.state)) }
  .text : { *(.text*) *(.rodata*) . = ALIGN(4); }
  /DISCARD/ : { *(.ARM.*) *(.comment) }
}
