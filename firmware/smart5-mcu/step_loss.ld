SECTIONS {
  . = 0x3650;  /* the end of QIDI's code in the fast memory */
  .state : { KEEP(*(.state)) }
  .text : { *(.text*) *(.rodata*) . = ALIGN(4); }
  /DISCARD/ : { *(.ARM.*) *(.comment) }
}
