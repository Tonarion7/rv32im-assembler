#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_errors.py — 잘못된 소스가 반드시 오류로 잡히는지, 오류가 있으면 .bin 을 만들지 않는지 검사
  사용:  python3 tests/test_errors.py
"""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RVASM = os.path.join(ROOT, "rvasm.py")

# (설명, 소스, 오류 메시지에 들어 있어야 하는 문자열, 오류가 나야 하는 줄)
CASES = [
    ("미정의 라벨",            "j nowhere",                                   "미정의 심볼 'nowhere'", 1),
    ("중복 라벨",              "loop: nop\nloop: nop",                       "중복 라벨 'loop'", 2),
    ("즉시값 범위 초과 (addi)", "addi t0, t0, 5000",                          "범위", 1),
    ("오프셋 범위 초과 (lw)",   "lw t0, 4096(sp)",                            "범위", 1),
    ("즉시값 범위 (sw 음수)",   "sw t0, -2049(sp)",                           "범위", 1),
    ("분기 거리 초과",          "beq a0, a1, far\n.space 4096\nfar: nop",     "분기 거리 초과", 1),
    ("분기 최대 거리는 통과",   None, None, None),   # 아래 OK_CASES 참고
    ("홀수 분기 오프셋",        "beq a0, a1, 3",                              "짝수", 1),
    ("jal 거리 초과",           "jal ra, far\n.space 0x100000\nfar: nop",     "jal 거리 초과", 1),
    ("피연산자 개수",           "add t0, t1",                                 "피연산자 3개", 1),
    ("잘못된 레지스터 x32",     "lw x32, 0(sp)",                              "잘못된 레지스터 'x32'", 1),
    ("잘못된 레지스터 이름",    "add t7, t0, t1",                             "잘못된 레지스터 't7'", 1),
    ("알 수 없는 명령",         "fadd.s f0, f1, f2",                          "알 수 없는(지원하지 않는) 명령 'fadd.s'", 1),
    ("알 수 없는 지시어",       ".section .rodata",                           "지원하지 않는) 지시어 '.section'", 1),
    (".bss 안의 .word",         ".bss\nx: .word 1",                           ".bss 안에서는 값을 넣는 지시어", 2),
    (".bss 안의 명령",          ".bss\nnop",                                  ".bss 안에는 명령", 2),
    (".equ 재정의",             ".equ A, 1\n.equ A, 2",                       "재정의 불가", 2),
    ("시프트 양 32",            "slli t0, t0, 32",                            "시프트 양", 1),
    ("lui 범위",                "lui t0, 0x100000",                           "20비트", 1),
    (".byte 범위",              ".data\n.byte 256",                           ".byte 값 256", 2),
    (".half 범위",              ".data\n.half 70000",                         ".half 값", 2),
    ("csr 상수 범위",           "csrrwi x0, mstatus, 32",                     "5비트 상수", 1),
    ("모르는 CSR 이름",         "csrr t0, sstatus",                           "미정의 심볼 'sstatus'", 1),
    ("%hi 연산자 (미지원)",     "lui t0, %hi(x)",                             "식을 해석할 수 없음", 1),
    ("지역 라벨 1: (미지원)",   "1: nop",                                     "해석할 수 없는 줄", 1),
    ("fence 인자 (미지원)",     "fence rw, rw",                               "fence", 1),
    ("한 줄 여러 명령 (미지원)", "nop ; nop",                                 "여러 명령", 1),
    (".space 에 라벨",          "x: nop\n.space x",                           "라벨(주소)을 쓸 수 없음", 2),
    ("li 32비트 초과",          "li t0, 0x100000000",                         "32비트 범위", 1),
    ("메모리 피연산자 형식",    "lw t0, 4",                                   "imm(rs1)", 1),
    ("닫히지 않은 문자열",      ".data\n.asciz \"abc",                        "문자열", 2),
    (".equ 순환 정의",          ".equ A, B\n.equ B, A\nli t0, A",             "순환", 3),
    ("0 으로 나눔",             "li t0, 1/0",                                 "0 으로 나눔", 1),
    (".globl 미정의",           ".globl main\nnop",                           "정의되지 않음", 1),
]

# 오류가 나면 안 되는 경계값
OK_CASES = [
    ("분기 최대 +4094 근처",    "beq a0, a1, far\n.space 4088\nfar: nop"),   # 오프셋 4092
    ("분기 최소 -4096",         "back: nop\n.space 4092\nbeq a0, a1, back"),  # 오프셋 -4096
    ("addi 경계",               "addi t0, t0, -2048\naddi t0, t0, 2047"),
    ("li 0xFFFFFFFF = -1",      "li t0, 0xFFFFFFFF"),
    ("주석/빈 줄만",            "# only comment\n\n   \n"),
]


def assemble(src):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "t.s")
        b = os.path.join(d, "t.bin")
        open(p, "w", encoding="utf-8").write(src + "\n")
        r = subprocess.run([sys.executable, RVASM, p, "-o", b, "--no-lst", "-q"],
                           capture_output=True, text=True)
        return r.returncode, r.stderr, os.path.exists(b)


def main():
    fails = 0
    total = 0
    for name, src, want, line in CASES:
        if src is None:
            continue
        total += 1
        rc, err, made = assemble(src)
        ok = rc != 0 and want in err and f"t.s:{line}: 오류" in err and not made
        fails += not ok
        first = next((l for l in err.splitlines() if "오류:" in l), err.strip())
        print(f"[{'PASS' if ok else 'FAIL'}] {name:<22} -> {first.split('t.s:')[-1] if first else '(오류 없음!)'}")
        if not ok:
            print(f"        기대: 줄 {line}, '{want}' / .bin 생성됨={made}\n        실제 stderr:\n{err}")
    for name, src in OK_CASES:
        total += 1
        rc, err, made = assemble(src)
        ok = rc == 0 and made
        fails += not ok
        print(f"[{'PASS' if ok else 'FAIL'}] {name:<22} -> {'정상 어셈블' if ok else err.strip()}")
    print(f"\n{total - fails}/{total} 통과")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
