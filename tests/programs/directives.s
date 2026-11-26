# directives.s — 지시어 11개, 식, 문자 상수, 미리 정의된 심볼, .bss 검증
        .equ    LEDR,    0xFF200000
        .equ    IRQ,     16
        .equ    MASK,    (1 << IRQ) | (1 << 18)
        .equ    N,       3
        .equ    LEN,     N * 4 + 1          # 13
        .equ    TWICE,   LEN * 2
        .equ    LATER,   AFTER + 1          # 뒤에서 정의되는 .equ 참조
        .equ    AFTER,   0b1010
        .globl  _start, task_a

_start: li      sp, _stack_top
        li      t0, MASK
        li      t1, 0x80000000 | IRQ
        li      t2, -'a' + 10
        li      t3, LATER
        li      t4, TWICE
        la      a0, table
        la      a1, _data_start
        la      a2, _bss_start
        la      a3, _bss_end
        la      a4, buf
        la      a5, tcb
        li      a6, TEXT_START
        lw      t0, LEN - 1(sp)
        addi    t0, t0, '0'
        addi    t0, t0, -'0'
        li      t0, ','
        li      t0, '#'             # 문자 상수 안의 # 는 주석이 아님
        li      t0, '\n'
        li      t0, '\\'
        li      t0, ' '
task_a: nop
task_b: nop
task_c: j       task_a
        .byte   0x11                # text 안의 .byte -> .align 2 로 정렬 회복
        .align  2
after_align:
        nop

        .data
table:  .word   task_a, task_b, task_c   # 점프 테이블 (라벨 = 주소)
ntask:  .word   N
flags:  .byte   1, 0, 1, 255, -128, 'Z'
period: .half   100, 250, 65535, -32768  # 정렬 안 됨 (경고)
name:   .asciz  "rtos"
esc:    .ascii  "a\tb\n\0\\\"#,", "x"
        .asciz  "한글"
        .align  2
value:  .word   42, -1, 0xFFFFFFFF, -2147483648, LEDR, MASK
addrs:  .word   _data_start, _bss_start, _bss_end, _stack_top, TEXT_START
        .space  5
        .align  3
dbl:    .word   0x12345678
        .text                       # text 로 다시 (이어 붙인다)
more:   addi    a0, a0, 1
        ret
        .data
tail:   .byte   0xAA
        .bss
        .align  4
buf:    .space  128
tcb:    .space  LEN
        .align  2
end_b:  .space  4
