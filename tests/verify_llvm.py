#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
verify_llvm.py — rvasm 이 만든 .bin 을 LLVM(llvm-mc + ld.lld + llvm-objcopy)이 만든 이미지와
바이트 단위로 비교한다.

  방법
   1. rvasm.py --expand 로 '가상 명령을 실제 명령으로 펼친 소스'를 만든다.
      - 라벨·식·.equ 는 원문 그대로 둔다 (주소/값 계산은 LLVM 이 독립적으로 한다)
      - li(2명령) -> lui %hi(식) / addi %lo(식),  la -> auipc %pcrel_hi / addi %pcrel_lo
   2. llvm-mc 로 오브젝트를 만들고, ld.lld 로 .text=0x10000, .data=16바이트 정렬로 링크
   3. llvm-objcopy -O binary 로 raw 이미지를 뽑아 rvasm 의 .bin 과 비교
  => 인코딩(비트 배치), 분기 오프셋, li/la 보정, data 배치, 문자열/이스케이프가 모두 검증된다.

  사용:  python3 tests/verify_llvm.py examples/*.s tests/programs/*.s
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RVASM = os.path.join(ROOT, "rvasm.py")

LINKER_SCRIPT = """
ENTRY(_start_entry)
SECTIONS {
  TEXT_START = 0x00010000;
  _stack_top = 0x00040000;
  . = 0x00010000;
  _start_entry = .;
  .text : { *(.text) }
  . = ALIGN(16);
  .data : { _data_start = .; *(.data) }
  . = ALIGN(16);
  .bss (NOLOAD) : { _bss_start = .; *(.bss) _bss_end = .; }
  /DISCARD/ : { *(.riscv.attributes) *(.comment) }
}
"""


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"$ {' '.join(cmd)}\n{r.stdout}{r.stderr}")
    return r.stdout


def disasm_word(word, addr):
    """LLVM 으로 한 워드를 역어셈블 (차이 보고용)"""
    with tempfile.TemporaryDirectory() as d:
        p, o = os.path.join(d, "w.bin"), os.path.join(d, "w.o")
        open(p, "wb").write(word.to_bytes(4, "little"))
        try:
            run(["llvm-objcopy", "-I", "binary", "-O", "elf32-littleriscv", p, o])
            out = run(["llvm-objdump", "-D", "--mattr=+m,+zicsr", "--no-show-raw-insn", o])
        except Exception:
            return "?"
        for line in out.splitlines():
            if line.strip().startswith("0:"):
                return " ".join(line.split(":", 1)[1].split("<")[0].split())  # (분기 대상은 상대값)
    return "?"


def verify(src):
    with tempfile.TemporaryDirectory() as d:
        mine = os.path.join(d, "mine.bin")
        exp = os.path.join(d, "exp.s")
        r = subprocess.run([sys.executable, RVASM, src, "-o", mine, "--no-lst", "-q", "--expand", exp],
                           capture_output=True, text=True)
        if r.returncode != 0:
            return False, "rvasm 실패:\n" + r.stderr
        obj, elf, ref = (os.path.join(d, x) for x in ("a.o", "a.elf", "ref.bin"))
        ld = os.path.join(d, "link.ld")
        open(ld, "w").write(LINKER_SCRIPT)
        try:
            run(["llvm-mc", "-triple=riscv32", "-mattr=+m,+zicsr,-c,-relax", "-filetype=obj", exp, "-o", obj])
            run(["ld.lld", "-T", ld, "--no-relax", obj, "-o", elf])
            run(["llvm-objcopy", "-O", "binary", "--only-section=.text", "--only-section=.data", elf, ref])
        except RuntimeError as e:
            return False, f"LLVM 단계 실패 (펼친 소스: {exp})\n{e}"
        a, b = open(mine, "rb").read(), open(ref, "rb").read()
        if a == b:
            return True, f"일치 ({len(a)} 바이트, 명령 {sum(1 for l in open(exp) if l.startswith('    '))}개)"
        msg = [f"불일치: rvasm {len(a)} 바이트 / LLVM {len(b)} 바이트"]
        shown = 0
        for off in range(0, max(len(a), len(b)), 4):
            wa, wb = a[off:off + 4], b[off:off + 4]
            if wa != wb:
                ia = int.from_bytes(wa.ljust(4, b"\0"), "little")
                ib = int.from_bytes(wb.ljust(4, b"\0"), "little")
                addr = 0x10000 + off
                msg.append(f"  {addr:08X}: rvasm {ia:08X} ({disasm_word(ia, addr)})  "
                           f"LLVM {ib:08X} ({disasm_word(ib, addr)})")
                shown += 1
                if shown >= 10:
                    msg.append("  ...")
                    break
        return False, "\n".join(msg)


def main():
    files = sys.argv[1:]
    if not files:
        print(__doc__)
        return 2
    bad = 0
    for f in files:
        ok, msg = verify(f)
        print(f"[{'PASS' if ok else 'FAIL'}] {f}: {msg}")
        bad += not ok
    print(f"\n{len(files) - bad}/{len(files)} 통과")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
