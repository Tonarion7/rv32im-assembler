# all_insns.s — CPU 명령 56개 + 가상 명령 전부를 한 번 이상 쓰는 검증용 프로그램
# (실행용이 아니라 인코딩 비교용. LLVM 결과와 바이트 단위로 비교한다)

        .equ    NEG,    -2048
        .equ    POS,    2047
        .equ    BIG,    0x12345FFF
        .text
        .globl  _start
_start:
# ---- R-type 18 ----
        add     x1, x2, x3
        sub     t0, a0, a1
        sll     s11, t6, a7
        slt     ra, sp, gp
        sltu    tp, t1, t2
        xor     s0, s1, a2
        srl     fp, a3, a4
        sra     a5, a6, s2
        or      s3, s4, s5
        and     s6, s7, s8
        mul     s9, s10, t3
        mulh    t4, t5, t6
        mulhsu  x31, x30, x29
        mulhu   zero, x0, x1
        div     a0, a1, a2
        divu    a3, a4, a5
        rem     a6, a7, t0
        remu    a0, a0, a2
# ---- I-type 산술 9 ----
        addi    sp, sp, -16
        addi    t0, t0, NEG
        addi    t0, t0, POS
        slti    t1, t2, -1
        sltiu   t1, t2, 1
        xori    a0, a0, -1
        ori     a0, a0, 0x7FF
        andi    a0, a0, 0x1FF
        slli    t0, t0, 0
        slli    t0, t0, 31
        srli    t1, t1, 16
        srai    t2, t2, 31
# ---- 로드 5 + jalr ----
        lb      t0, -2048(sp)
        lh      t0, 2047(sp)
        lw      ra, 12(sp)
        lw      t0, (a0)
        lbu     t0, 0(a0)
        lhu     t1, 2(a1)
        jalr    x0, 0(ra)
        jalr    ra, 4(t0)
        jalr    t1
        jalr    ra, t2, -4
# ---- S 3 ----
        sb      t0, -1(sp)
        sh      t1, 2(sp)
        sw      t0, 8(sp)
        sw      ra, -2048(s0)
        sw      a0, 2047(a1)
# ---- B 6 (전방/후방) ----
back:   beq     a0, a1, fwd
        bne     a0, x0, back
        blt     t0, t1, fwd
        bge     t0, t1, back
        bltu    s0, s1, fwd
        bgeu    s0, s1, back
fwd:
# ---- U 2 · J 1 · 시스템 3 ----
        lui     t0, 0xFF200
        lui     t0, 0
        lui     t0, 0xFFFFF
        auipc   t1, 0
        auipc   t1, 0x12345
        jal     ra, func
        jal     x0, back
        jal     func
        ecall
        ebreak
        fence
# ---- CSR 6 + mret + wfi ----
        csrrw   x0, mtvec, t0
        csrrs   t0, mstatus, x0
        csrrc   t1, mie, t2
        csrrwi  x0, mscratch, 31
        csrrsi  x0, mstatus, 8
        csrrci  a0, mip, 0
        csrrs   a0, mepc, x0
        csrrs   a0, mcause, x0
        csrrs   a0, mtval, x0
        csrrs   a0, mhartid, x0
        csrrs   a0, 0x300, x0
        csrrw   a1, 0xF14, a2
        mret
        wfi
# ---- 가상 명령 ----
        li      a0, 0
        li      a0, -1
        li      a0, 2047
        li      a0, -2048
        li      a0, 2048
        li      a0, -2049
        li      t0, BIG
        li      t0, 0x80000000
        li      t0, 0xFFFFFFFF
        li      t0, 0x7FFFF800
        li      t0, 0x7FFFFFFF
        li      t0, 0x00001000
        li      t0, 0xFF200000
        li      a0, 'A'
        li      sp, _stack_top
        li      t0, func
        la      a0, func
        la      a1, back
        la      a2, _start
        mv      a0, a1
        nop
        not     t0, t1
        neg     t0, t1
        seqz    a0, a1
        snez    a0, a1
        sltz    a0, a1
        sgtz    a0, a1
        j       back
        jr      t0
        call    func
        tail    func
        beqz    a0, back
        bnez    a0, fwd2
        blez    a0, back
        bgez    a0, fwd2
        bltz    a0, back
        bgtz    a0, fwd2
        bgt     a0, a1, back
        ble     a0, a1, fwd2
        bgtu    a0, a1, back
        bleu    a0, a1, fwd2
fwd2:
        csrr    t0, mcause
        csrw    mtvec, t0
        csrs    mie, t0
        csrc    mie, t0
        csrwi   mscratch, 5
        csrsi   mstatus, 8
        csrci   mstatus, 8
func:
        ret
