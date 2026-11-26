# PDF ".text .data .bss" 슬라이드 예제 (puts 본체는 채워 넣음)
        .text
_start: li      sp, _stack_top
        la      a0, msg
        call    puts
halt:   j       halt
        .data
msg:    .asciz "hello"
count:  .word    0
        .bss
buf:    .space 128
        .text             # 다시 text 로
puts:   lbu     t0, 0(a0)
        beqz    t0, puts_done
        addi    a0, a0, 1
        j       puts
puts_done:
        ret
