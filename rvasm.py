#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
rvasm.py — 최소 기능 RV32IM (+Zicsr) 2-pass 어셈블러

  사용법:  python3 rvasm.py prog.s            -> prog.bin, prog.lst
           python3 rvasm.py prog.s -o out.bin --lst out.lst
           python3 rvasm.py prog.s --expand prog.expanded.s   (검증용, LLVM 으로 다시 어셈블할 소스)

  메모리 배치 (과제 명세):
    .text  : 0x00010000 부터 (첫 명령 = 진입점)
    .data  : text 끝을 16바이트(또는 data 안의 최대 .align)로 올린 주소부터, 파일에 이어 붙임
    .bss   : data 끝을 16바이트로 올린 주소부터, 파일에는 기록하지 않음
  미리 정의된 심볼: TEXT_START, _data_start, _bss_start, _bss_end, _stack_top

  외부 라이브러리 없이 파이썬 3.8+ 표준 라이브러리만 사용한다.
"""

import argparse
import os
import re
import sys

TEXT_START = 0x00010000
STACK_TOP = 0x00040000
SECTIONS = ("text", "data", "bss")
SEC_LETTER = {"text": "T", "data": "D", "bss": "B"}
PREDEFINED_NAMES = ("TEXT_START", "_data_start", "_bss_start", "_bss_end", "_stack_top")

# ---------------------------------------------------------------------------
# 레지스터 / CSR 표
# ---------------------------------------------------------------------------
ABI_NAMES = ["zero", "ra", "sp", "gp", "tp", "t0", "t1", "t2",
             "s0", "s1", "a0", "a1", "a2", "a3", "a4", "a5",
             "a6", "a7", "s2", "s3", "s4", "s5", "s6", "s7",
             "s8", "s9", "s10", "s11", "t3", "t4", "t5", "t6"]
REGS = {f"x{i}": i for i in range(32)}
REGS.update({name: i for i, name in enumerate(ABI_NAMES)})
REGS["fp"] = 8

CSRS = {"mstatus": 0x300, "mie": 0x304, "mtvec": 0x305, "mscratch": 0x340,
        "mepc": 0x341, "mcause": 0x342, "mtval": 0x343, "mip": 0x344,
        "mhartid": 0xF14}
CSR_NAME_BY_NUM = {v: k for k, v in CSRS.items()}

# ---------------------------------------------------------------------------
# 명령 표 (CPU 명령 56개)
# ---------------------------------------------------------------------------
R_TYPE = {  # name: (funct7, funct3)   opcode 0110011
    "add": (0x00, 0), "sub": (0x20, 0), "sll": (0x00, 1), "slt": (0x00, 2),
    "sltu": (0x00, 3), "xor": (0x00, 4), "srl": (0x00, 5), "sra": (0x20, 5),
    "or": (0x00, 6), "and": (0x00, 7),
    "mul": (0x01, 0), "mulh": (0x01, 1), "mulhsu": (0x01, 2), "mulhu": (0x01, 3),
    "div": (0x01, 4), "divu": (0x01, 5), "rem": (0x01, 6), "remu": (0x01, 7),
}
I_ARITH = {"addi": 0, "slti": 2, "sltiu": 3, "xori": 4, "ori": 6, "andi": 7}  # 0010011
SHIFT_I = {"slli": (0x00, 1), "srli": (0x00, 5), "srai": (0x20, 5)}           # 0010011
LOADS = {"lb": 0, "lh": 1, "lw": 2, "lbu": 4, "lhu": 5}                      # 0000011
STORES = {"sb": 0, "sh": 1, "sw": 2}                                          # 0100011
BRANCHES = {"beq": 0, "bne": 1, "blt": 4, "bge": 5, "bltu": 6, "bgeu": 7}     # 1100011
U_TYPE = {"lui": 0x37, "auipc": 0x17}
CSR_REG = {"csrrw": 1, "csrrs": 2, "csrrc": 3}
CSR_IMM = {"csrrwi": 5, "csrrsi": 6, "csrrci": 7}
FIXED = {"ecall": 0x00000073, "ebreak": 0x00100073, "fence": 0x0FF0000F,
         "mret": 0x30200073, "wfi": 0x10500073}

REAL_INSNS = (set(R_TYPE) | set(I_ARITH) | set(SHIFT_I) | set(LOADS) | set(STORES)
              | set(BRANCHES) | set(U_TYPE) | set(CSR_REG) | set(CSR_IMM) | set(FIXED)
              | {"jal", "jalr"})

# 가상 명령: 명세의 20개 + 예제가 쓰는 것(csrs, bgtz, bltz) + 같은 계열의 표준 가상 명령
PSEUDO_INSNS = {
    "li", "la", "mv", "nop", "not", "neg", "j", "jr", "call", "tail", "ret",
    "beqz", "bnez", "blez", "bgez", "bltz", "bgtz",
    "bgt", "ble", "bgtu", "bleu",
    "seqz", "snez", "sltz", "sgtz",
    "csrr", "csrw", "csrs", "csrc", "csrwi", "csrsi", "csrci",
}
ALL_MNEMONICS = REAL_INSNS | PSEUDO_INSNS

DIRECTIVES = {".text", ".data", ".bss", ".globl", ".global", ".equ",
              ".byte", ".half", ".word", ".ascii", ".asciz", ".space", ".align"}


class AsmError(Exception):
    """어셈블 오류 (줄 번호는 호출한 쪽에서 붙인다)"""


class NotConstant(Exception):
    """Pass 1 에서 아직 값을 알 수 없는(주소에 의존하는) 식"""


# ---------------------------------------------------------------------------
# 문자 / 문자열 리터럴
# ---------------------------------------------------------------------------
SIMPLE_ESCAPES = {"n": 10, "t": 9, "r": 13, "0": 0, "\\": 92, '"': 34, "'": 39,
                  "b": 8, "f": 12, "v": 11, "a": 7, "e": 27}


def parse_escape(s, i):
    """s[i] 가 '\\' 일 때, (바이트 값, 다음 인덱스) 반환"""
    if i + 1 >= len(s):
        raise AsmError("문자열이 '\\' 로 끝남")
    c = s[i + 1]
    if c in "xX":
        m = re.match(r"[0-9a-fA-F]{1,2}", s[i + 2:])
        if not m:
            raise AsmError("잘못된 \\x 이스케이프")
        return int(m.group(0), 16), i + 2 + len(m.group(0))
    if c in "01234567" and re.match(r"[0-7]{2,3}", s[i + 1:]):  # \ooo (8진). \0 단독은 0
        m = re.match(r"[0-7]{1,3}", s[i + 1:])
        return int(m.group(0), 8) & 0xFF, i + 1 + len(m.group(0))
    if c in SIMPLE_ESCAPES:
        return SIMPLE_ESCAPES[c], i + 2
    raise AsmError(f"알 수 없는 이스케이프 '\\{c}'")


def parse_string_literal(text):
    """'"..."' 하나를 bytes 로. 따옴표 밖에 다른 글자가 있으면 오류"""
    t = text.strip()
    if len(t) < 2 or t[0] != '"' or t[-1] != '"':
        raise AsmError(f"문자열 리터럴이 아님: {text.strip()}")
    body, out, i = t[1:-1], bytearray(), 0
    while i < len(body):
        ch = body[i]
        if ch == "\\":
            v, i = parse_escape(body, i)
            out.append(v)
        elif ch == '"':
            raise AsmError("문자열 안의 \" 는 \\\" 로 써야 함")
        else:
            out += ch.encode("utf-8")
            i += 1
    return bytes(out)


# ---------------------------------------------------------------------------
# 식 계산기:  숫자, 'A', 심볼, 단항 - ~ + !, 이항 * / % + - << >> & ^ |, 괄호
# (명세상 수식은 '지원하지 않아도 되는 것' 이지만, 예제가 (1 << IRQ) | ... 등을 쓰므로 구현)
# ---------------------------------------------------------------------------
TOKEN_RE = re.compile(r"""\s*(?:
    (?P<num>0[xX][0-9a-fA-F_]+|0[bB][01_]+|[0-9][0-9_]*)
  | (?P<chr>'(?:\\[xX][0-9a-fA-F]{1,2}|\\[0-7]{1,3}|\\.|[^\\'])')
  | (?P<id>[A-Za-z_.$][A-Za-z0-9_.$]*)
  | (?P<op><<|>>|[-+*/%&|^~()!])
)""", re.X)


def tokenize_expr(text):
    toks, pos = [], 0
    text = text.rstrip()
    m = re.search(r"%\s*([A-Za-z_]+)\s*\(", text)
    if m:
        raise AsmError(f"식을 해석할 수 없음: %{m.group(1)}() 같은 재배치 연산자는 지원하지 않음")
    while pos < len(text):
        m = TOKEN_RE.match(text, pos)
        if not m or m.end() == pos:
            raise AsmError(f"식을 해석할 수 없음: '{text.strip()}' ({pos + 1}번째 글자 근처)")
        pos = m.end()
        if m.group("num") is not None:
            s = m.group("num").replace("_", "")
            if s[:2].lower() == "0x":
                v = int(s[2:], 16)
            elif s[:2].lower() == "0b":
                v = int(s[2:], 2)
            else:
                v = int(s, 10)
            toks.append(("num", v))
        elif m.group("chr") is not None:
            body = m.group("chr")[1:-1]
            if body.startswith("\\"):
                v, end = parse_escape(body, 0)
                if end != len(body):
                    raise AsmError(f"잘못된 문자 상수 {m.group('chr')}")
            else:
                b = body.encode("utf-8")
                if len(b) != 1:
                    raise AsmError(f"문자 상수는 ASCII 한 글자여야 함: {m.group('chr')}")
                v = b[0]
            toks.append(("num", v))
        elif m.group("id") is not None:
            toks.append(("id", m.group("id")))
        else:
            toks.append(("op", m.group("op")))
    return toks


class ExprParser:
    """재귀 하강 파서. 결과 = (값, 주소의존여부)"""
    BINARY_LEVELS = [["|"], ["^"], ["&"], ["<<", ">>"], ["+", "-"], ["*", "/", "%"]]

    def __init__(self, text, resolver):
        self.text = text
        self.toks = tokenize_expr(text)
        self.i = 0
        self.resolver = resolver
        if not self.toks:
            raise AsmError("값이 비어 있음")

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def take(self):
        t = self.peek()
        self.i += 1
        return t

    def parse(self):
        v = self.binary(0)
        if self.i != len(self.toks):
            raise AsmError(f"식 뒤에 해석할 수 없는 부분이 있음: '{self.text.strip()}'")
        return v

    def binary(self, level):
        if level == len(self.BINARY_LEVELS):
            return self.unary()
        lv, ld = self.binary(level + 1)
        while True:
            kind, op = self.peek()
            if kind != "op" or op not in self.BINARY_LEVELS[level]:
                return lv, ld
            self.take()
            rv, rd = self.binary(level + 1)
            lv, ld = self.apply(op, lv, rv), (ld or rd)

    @staticmethod
    def apply(op, a, b):
        if op == "+": return a + b
        if op == "-": return a - b
        if op == "*": return a * b
        if op in ("/", "%"):
            if b == 0:
                raise AsmError("0 으로 나눔")
            q = abs(a) // abs(b) * (1 if (a >= 0) == (b >= 0) else -1)   # 0 방향 절사
            return q if op == "/" else a - q * b
        if op == "<<":
            if b < 0 or b > 63:
                raise AsmError("시프트 양이 범위를 벗어남")
            return a << b
        if op == ">>":
            if b < 0 or b > 63:
                raise AsmError("시프트 양이 범위를 벗어남")
            return a >> b
        if op == "&": return a & b
        if op == "|": return a | b
        if op == "^": return a ^ b
        raise AsmError(f"알 수 없는 연산자 {op}")

    def unary(self):
        kind, val = self.peek()
        if kind == "op" and val in ("-", "+", "~", "!"):
            self.take()
            v, d = self.unary()
            return {"-": -v, "+": v, "~": ~v, "!": int(not v)}[val], d
        return self.primary()

    def primary(self):
        kind, val = self.take()
        if kind == "num":
            return val, False
        if kind == "id":
            return self.resolver(val)
        if kind == "op" and val == "(":
            v = self.binary(0)
            k2, v2 = self.take()
            if (k2, v2) != ("op", ")"):
                raise AsmError(f"괄호가 닫히지 않음: '{self.text.strip()}'")
            return v
        raise AsmError(f"식이 올바르지 않음: '{self.text.strip()}'")


# ---------------------------------------------------------------------------
# 소스 줄 파싱
# ---------------------------------------------------------------------------
def strip_comment(line):
    """# 부터 줄 끝까지 제거 (문자열 / 문자 상수 안의 # 는 제외)"""
    i, n = 0, len(line)
    while i < n:
        c = line[i]
        if c == '"':
            i += 1
            while i < n and line[i] != '"':
                i += 2 if line[i] == "\\" else 1
            i += 1
        elif c == "'":
            m = re.match(r"'(?:\\[xX][0-9a-fA-F]{1,2}|\\[0-7]{1,3}|\\.|[^\\'])'", line[i:])
            i += len(m.group(0)) if m else 1
        elif c == "#":
            return line[:i]
        else:
            i += 1
    return line


def split_operands(text):
    """최상위 쉼표로 나눈다 (문자열·문자 상수·괄호 안의 쉼표는 무시)"""
    ops, cur, depth, i, n = [], [], 0, 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            cur.append(text[i:j + 1])
            i = j + 1
            continue
        if c == "'":
            m = re.match(r"'(?:\\[xX][0-9a-fA-F]{1,2}|\\[0-7]{1,3}|\\.|[^\\'])'", text[i:])
            if m:
                cur.append(m.group(0))
                i += len(m.group(0))
                continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        if c == "," and depth == 0:
            ops.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    last = "".join(cur).strip()
    if last or ops:
        ops.append(last)
    return ops


LABEL_RE = re.compile(r"\s*([A-Za-z_.$][A-Za-z0-9_.$]*)\s*:")
MNEM_RE = re.compile(r"\s*([A-Za-z_.][A-Za-z0-9_.]*)")
SYMBOL_RE = re.compile(r"^[A-Za-z_.$][A-Za-z0-9_.$]*$")


class Stmt:
    """소스 한 줄"""
    def __init__(self, lineno, src):
        self.lineno = lineno
        self.src = src.rstrip("\n").rstrip("\r")
        self.labels = []
        self.mn = None          # 소문자 명령 / 지시어
        self.ops = []
        self.section = None
        self.offset = 0
        self.size = 0
        self.li_size = None     # li 의 크기를 Pass1 에서 정해 두고 Pass2 가 따른다


def parse_line(lineno, raw):
    st = Stmt(lineno, raw)
    body = strip_comment(st.src)
    while True:
        m = LABEL_RE.match(body)
        if not m:
            break
        st.labels.append(m.group(1))
        body = body[m.end():]
    if body.strip() == "":
        return st
    m = MNEM_RE.match(body)
    if not m:
        raise AsmError(f"해석할 수 없는 줄: '{body.strip()}'")
    st.mn = m.group(1).lower()
    rest = body[m.end():]
    if rest and not rest[0].isspace():
        raise AsmError(f"명령 이름 뒤에 공백이 필요함: '{body.strip()}'")
    if ";" in rest and '"' not in rest and "'" not in rest:
        raise AsmError("한 줄에 여러 명령(;)은 지원하지 않음")
    st.ops = split_operands(rest)
    if any(o == "" for o in st.ops):
        raise AsmError("빈 피연산자가 있음 (쉼표 확인)")
    return st


# ---------------------------------------------------------------------------
# 실제 명령 한 개 (가상 명령은 이것 여러 개로 펼쳐진다)
# ---------------------------------------------------------------------------
def sext(v, bits):
    v &= (1 << bits) - 1
    return v - (1 << bits) if v & (1 << (bits - 1)) else v


def to_u32(v, what="값"):
    if not (-(1 << 31) <= v <= 0xFFFFFFFF):
        raise AsmError(f"{what} {v} 이(가) 32비트 범위를 벗어남")
    return v & 0xFFFFFFFF


def hi_lo(v):
    """32비트 값 v 를 (hi20, lo12) 로: (hi << 12) + lo == v (mod 2^32)"""
    v = to_u32(v)
    lo = sext(v, 12)
    hi = ((v - lo) >> 12) & 0xFFFFF
    return hi, lo


class Insn:
    __slots__ = ("mn", "a", "vtext")

    def __init__(self, mn, a, vtext):
        self.mn = mn        # 실제 명령 이름
        self.a = a          # 필드 dict
        self.vtext = vtext  # 검증용(LLVM) 소스 텍스트


def check_range(v, lo, hi, what):
    if not (lo <= v <= hi):
        raise AsmError(f"{what} {v} 이(가) 범위({lo} ~ {hi})를 벗어남")


def encode(ins, pc):
    """Insn -> 32비트 정수"""
    mn, a = ins.mn, ins.a
    if mn in R_TYPE:
        f7, f3 = R_TYPE[mn]
        return (f7 << 25) | (a["rs2"] << 20) | (a["rs1"] << 15) | (f3 << 12) | (a["rd"] << 7) | 0x33
    if mn in I_ARITH:
        check_range(a["imm"], -2048, 2047, f"{mn} 즉시값")
        return ((a["imm"] & 0xFFF) << 20) | (a["rs1"] << 15) | (I_ARITH[mn] << 12) | (a["rd"] << 7) | 0x13
    if mn in SHIFT_I:
        check_range(a["imm"], 0, 31, f"{mn} 시프트 양")
        f7, f3 = SHIFT_I[mn]
        return (f7 << 25) | (a["imm"] << 20) | (a["rs1"] << 15) | (f3 << 12) | (a["rd"] << 7) | 0x13
    if mn in LOADS or mn == "jalr":
        check_range(a["imm"], -2048, 2047, f"{mn} 오프셋")
        opc, f3 = (0x03, LOADS[mn]) if mn in LOADS else (0x67, 0)
        return ((a["imm"] & 0xFFF) << 20) | (a["rs1"] << 15) | (f3 << 12) | (a["rd"] << 7) | opc
    if mn in STORES:
        imm = a["imm"]
        check_range(imm, -2048, 2047, f"{mn} 오프셋")
        imm &= 0xFFF
        return (((imm >> 5) & 0x7F) << 25) | (a["rs2"] << 20) | (a["rs1"] << 15) | \
               (STORES[mn] << 12) | ((imm & 0x1F) << 7) | 0x23
    if mn in BRANCHES:
        off = a["off"]
        if off % 2:
            raise AsmError(f"분기 오프셋 {off} 이(가) 짝수가 아님")
        if not (-4096 <= off <= 4094):
            raise AsmError(f"분기 거리 초과: 오프셋 {off} (허용 -4096 ~ 4094)")
        o = off & 0x1FFF
        return (((o >> 12) & 1) << 31) | (((o >> 5) & 0x3F) << 25) | (a["rs2"] << 20) | \
               (a["rs1"] << 15) | (BRANCHES[mn] << 12) | (((o >> 1) & 0xF) << 8) | \
               (((o >> 11) & 1) << 7) | 0x63
    if mn == "jal":
        off = a["off"]
        if off % 2:
            raise AsmError(f"jal 오프셋 {off} 이(가) 짝수가 아님")
        if not (-(1 << 20) <= off <= (1 << 20) - 2):
            raise AsmError(f"jal 거리 초과: 오프셋 {off} (허용 ±1 MiB)")
        o = off & 0x1FFFFF
        return (((o >> 20) & 1) << 31) | (((o >> 1) & 0x3FF) << 21) | (((o >> 11) & 1) << 20) | \
               (((o >> 12) & 0xFF) << 12) | (a["rd"] << 7) | 0x6F
    if mn in U_TYPE:
        check_range(a["imm"], 0, 0xFFFFF, f"{mn} 20비트 즉시값")
        return (a["imm"] << 12) | (a["rd"] << 7) | U_TYPE[mn]
    if mn in CSR_REG:
        return (a["csr"] << 20) | (a["rs1"] << 15) | (CSR_REG[mn] << 12) | (a["rd"] << 7) | 0x73
    if mn in CSR_IMM:
        check_range(a["uimm"], 0, 31, f"{mn} 5비트 상수")
        return (a["csr"] << 20) | (a["uimm"] << 15) | (CSR_IMM[mn] << 12) | (a["rd"] << 7) | 0x73
    if mn in FIXED:
        return FIXED[mn]
    raise AsmError(f"내부 오류: 인코딩할 수 없는 명령 {mn}")


def disasm(ins, pc):
    """리스팅에 보일 실제 명령 텍스트"""
    mn, a = ins.mn, ins.a
    r = lambda k: ABI_NAMES[a[k]]
    if mn in R_TYPE:
        return f"{mn:<7}{r('rd')}, {r('rs1')}, {r('rs2')}"
    if mn in I_ARITH or mn in SHIFT_I:
        return f"{mn:<7}{r('rd')}, {r('rs1')}, {a['imm']}"
    if mn in LOADS or mn == "jalr":
        return f"{mn:<7}{r('rd')}, {a['imm']}({r('rs1')})"
    if mn in STORES:
        return f"{mn:<7}{r('rs2')}, {a['imm']}({r('rs1')})"
    if mn in BRANCHES:
        return f"{mn:<7}{r('rs1')}, {r('rs2')}, 0x{(pc + a['off']) & 0xFFFFFFFF:x}"
    if mn == "jal":
        return f"{mn:<7}{r('rd')}, 0x{(pc + a['off']) & 0xFFFFFFFF:x}"
    if mn in U_TYPE:
        return f"{mn:<7}{r('rd')}, 0x{a['imm']:x}"
    if mn in CSR_REG or mn in CSR_IMM:
        c = CSR_NAME_BY_NUM.get(a["csr"], f"0x{a['csr']:x}")
        last = r("rs1") if mn in CSR_REG else str(a["uimm"])
        return f"{mn:<7}{r('rd')}, {c}, {last}"
    return mn


# ---------------------------------------------------------------------------
# 어셈블러 본체
# ---------------------------------------------------------------------------
class Assembler:
    def __init__(self, text, filename="<input>"):
        self.filename = filename
        self.lines = text.splitlines()
        self.errors = []     # (lineno, msg)
        self.warnings = []
        self.stmts = []
        self.equs = {}       # name -> (expr text, lineno)
        self.label_defs = {}  # name -> lineno   (Pass 0 에서 이름만)
        self.labels = {}     # name -> (section, offset)
        self.globals = {}    # name -> lineno
        self.size = {s: 0 for s in SECTIONS}
        self.max_align = {s: 1 for s in SECTIONS}
        self.base = {}
        self.out = {s: bytearray() for s in SECTIONS}
        self.listing = []    # (addr or None, code text, disasm text, src text)
        self.expanded = []   # 검증용 소스 줄
        self.pcrel_counter = 0
        self._equ_stack = []
        self._equ_cache = {}

    # ---------------- 공통 ----------------
    def error(self, lineno, msg):
        self.errors.append((lineno, msg))

    def warn(self, lineno, msg):
        self.warnings.append((lineno, msg))

    def addr_of(self, name):
        sec, off = self.labels[name]
        return self.base[sec] + off

    def predefined(self, name, const_only):
        if name == "TEXT_START":
            return TEXT_START, False
        if name == "_stack_top":
            return STACK_TOP, False
        if name in ("_data_start", "_bss_start", "_bss_end"):
            if const_only:
                raise NotConstant(name)
            return {"_data_start": self.base["data"], "_bss_start": self.base["bss"],
                    "_bss_end": self.base["bss"] + self.size["bss"]}[name], True
        return None

    def make_resolver(self, const_only):
        def resolve(name):
            p = self.predefined(name, const_only)
            if p is not None:
                return p
            if name in self.equs:
                if name in self._equ_stack:
                    raise AsmError(f".equ 순환 정의: {' -> '.join(self._equ_stack + [name])}")
                key = (name, const_only)
                if key in self._equ_cache:
                    return self._equ_cache[key]
                self._equ_stack.append(name)
                try:
                    v = ExprParser(self.equs[name][0], resolve).parse()
                finally:
                    self._equ_stack.pop()
                self._equ_cache[key] = v
                return v
            if name in self.label_defs:
                if const_only:
                    raise NotConstant(name)
                return self.addr_of(name), True
            raise AsmError(f"미정의 심볼 '{name}'")
        return resolve

    def value(self, text, const_only=False):
        """식 -> (값, 주소의존)"""
        return ExprParser(text, self.make_resolver(const_only)).parse()

    def const(self, text, what="값"):
        """Pass 1 에서 바로 알아야 하는 상수 (.space, .align 등)"""
        try:
            return self.value(text, const_only=True)[0]
        except NotConstant as e:
            raise AsmError(f"{what} 자리에는 라벨(주소)을 쓸 수 없음: '{e}'")

    # ---------------- 피연산자 해석 ----------------
    @staticmethod
    def reg(text):
        t = text.strip().lower()
        if t not in REGS:
            raise AsmError(f"잘못된 레지스터 '{text.strip()}'")
        return REGS[t]

    def imm(self, text):
        return self.value(text)[0]

    def mem(self, text):
        """'imm(rs1)' / '(rs1)' -> (imm, rs1, imm 텍스트)"""
        t = text.strip()
        if not t.endswith(")"):
            raise AsmError(f"메모리 피연산자는 imm(rs1) 형식이어야 함: '{t}'")
        depth, i = 0, len(t) - 1
        while i >= 0:
            if t[i] == ")":
                depth += 1
            elif t[i] == "(":
                depth -= 1
                if depth == 0:
                    break
            i -= 1
        if i < 0:
            raise AsmError(f"괄호가 맞지 않음: '{t}'")
        rs1 = self.reg(t[i + 1:-1])
        immtext = t[:i].strip()
        imm = self.imm(immtext) if immtext else 0
        return imm, rs1, (immtext or "0")

    def csr(self, text):
        t = text.strip()
        if t.lower() in CSRS:
            return CSRS[t.lower()], t.lower()
        v = self.imm(t)
        check_range(v, 0, 0xFFF, "CSR 번호")
        return v, t

    def target(self, text, pc):
        """분기 / jal 대상. 라벨(주소) -> PC 상대 오프셋, 순수 숫자 -> 그 자체가 오프셋"""
        v, is_addr = self.value(text)
        return (v - pc) if is_addr else v

    # ---------------- 가상 명령 크기 (Pass 1) ----------------
    def insn_size(self, st):
        mn = st.mn
        if mn == "la":
            return 8
        if mn == "li":
            if len(st.ops) != 2:
                raise AsmError(f"'li' 는 피연산자 2개가 필요함 (현재 {len(st.ops)}개)")
            try:
                v = self.value(st.ops[1], const_only=True)[0]
            except NotConstant:
                st.li_size = 8          # 라벨 / 주소 값은 항상 lui + addi
                return 8
            v = sext(to_u32(v, "li 즉시값"), 32)
            st.li_size = 4 if -2048 <= v <= 2047 else 8
            return st.li_size
        if mn in ALL_MNEMONICS:
            return 4
        raise AsmError(f"알 수 없는(지원하지 않는) 명령 '{mn}'")

    # ---------------- 명령 펼치기 (Pass 2) ----------------
    def expand(self, st, pc):
        mn, ops = st.mn, st.ops
        n = len(ops)
        R = lambda i: self.reg(ops[i])
        RN = lambda r: ABI_NAMES[r]

        def need(*counts):
            if n not in counts:
                want = " 또는 ".join(str(c) for c in counts)
                raise AsmError(f"'{mn}' 는 피연산자 {want}개가 필요함 (현재 {n}개)")

        def ins_r(m, rd, rs1, rs2):
            return Insn(m, {"rd": rd, "rs1": rs1, "rs2": rs2}, f"{m} {RN(rd)}, {RN(rs1)}, {RN(rs2)}")

        def ins_i(m, rd, rs1, imm, immtext=None):
            return Insn(m, {"rd": rd, "rs1": rs1, "imm": imm},
                        f"{m} {RN(rd)}, {RN(rs1)}, {immtext if immtext is not None else imm}")

        def ins_jalr(rd, rs1, imm, immtext=None):
            return Insn("jalr", {"rd": rd, "rs1": rs1, "imm": imm},
                        f"jalr {RN(rd)}, {immtext if immtext is not None else imm}({RN(rs1)})")

        def ins_b(m, rs1, rs2, ttext):
            return Insn(m, {"rs1": rs1, "rs2": rs2, "off": self.target(ttext, pc)},
                        f"{m} {RN(rs1)}, {RN(rs2)}, {ttext}")

        def ins_jal(rd, ttext):
            return Insn("jal", {"rd": rd, "off": self.target(ttext, pc)}, f"jal {RN(rd)}, {ttext}")

        def ins_csr(m, rd, csrtext, src):
            num, ctext = self.csr(csrtext)
            if m in CSR_REG:
                return Insn(m, {"rd": rd, "csr": num, "rs1": src}, f"{m} {RN(rd)}, {ctext}, {RN(src)}")
            return Insn(m, {"rd": rd, "csr": num, "uimm": src}, f"{m} {RN(rd)}, {ctext}, {src}")

        # ---- 실제 명령 ----
        if mn in R_TYPE:
            need(3)
            return [ins_r(mn, R(0), R(1), R(2))]
        if mn in I_ARITH or mn in SHIFT_I:
            need(3)
            return [ins_i(mn, R(0), R(1), self.imm(ops[2]), ops[2])]
        if mn in LOADS:
            need(2)
            imm, rs1, it = self.mem(ops[1])
            rd = R(0)
            return [Insn(mn, {"rd": rd, "rs1": rs1, "imm": imm}, f"{mn} {RN(rd)}, {it}({RN(rs1)})")]
        if mn in STORES:
            need(2)
            imm, rs1, it = self.mem(ops[1])
            rs2 = R(0)
            return [Insn(mn, {"rs2": rs2, "rs1": rs1, "imm": imm}, f"{mn} {RN(rs2)}, {it}({RN(rs1)})")]
        if mn in BRANCHES:
            need(3)
            return [ins_b(mn, R(0), R(1), ops[2])]
        if mn == "jal":
            need(1, 2)
            if n == 1:                       # jal label  ==  jal ra, label
                return [ins_jal(1, ops[0])]
            return [ins_jal(R(0), ops[1])]
        if mn == "jalr":
            need(1, 2, 3)
            if n == 1:                       # jalr rs  ==  jalr ra, 0(rs)
                return [ins_jalr(1, R(0), 0)]
            if n == 2:
                if ops[1].strip().endswith(")"):
                    imm, rs1, it = self.mem(ops[1])
                    return [ins_jalr(R(0), rs1, imm, it)]
                return [ins_jalr(R(0), R(1), 0)]
            return [ins_jalr(R(0), R(1), self.imm(ops[2]), ops[2])]
        if mn in U_TYPE:
            need(2)
            rd, v = R(0), self.imm(ops[1])
            return [Insn(mn, {"rd": rd, "imm": v}, f"{mn} {RN(rd)}, {ops[1]}")]
        if mn in CSR_REG:
            need(3)
            return [ins_csr(mn, R(0), ops[1], R(2))]
        if mn in CSR_IMM:
            need(3)
            return [ins_csr(mn, R(0), ops[1], self.imm(ops[2]))]
        if mn in FIXED:
            if mn == "fence" and n:
                raise AsmError("fence 는 인자 없이만 지원 (fence iorw, iorw 로 고정)")
            need(0)
            return [Insn(mn, {}, mn)]

        # ---- 가상 명령 ----
        if mn == "li":
            need(2)
            rd = R(0)
            v = sext(to_u32(self.imm(ops[1]), "li 즉시값"), 32)
            if st.li_size == 4:
                return [Insn("addi", {"rd": rd, "rs1": 0, "imm": v}, f"li {RN(rd)}, {ops[1]}")]
            hi, lo = hi_lo(v)
            return [Insn("lui", {"rd": rd, "imm": hi}, f"lui {RN(rd)}, %hi({ops[1]})"),
                    Insn("addi", {"rd": rd, "rs1": rd, "imm": lo}, f"addi {RN(rd)}, {RN(rd)}, %lo({ops[1]})")]
        if mn == "la":
            need(2)
            rd = R(0)
            sym, _ = self.value(ops[1])
            hi, lo = hi_lo((sym - pc) & 0xFFFFFFFF)
            self.pcrel_counter += 1
            lbl = f".Lpcrel_hi{self.pcrel_counter}"
            return [Insn("auipc", {"rd": rd, "imm": hi}, f"{lbl}: auipc {RN(rd)}, %pcrel_hi({ops[1]})"),
                    Insn("addi", {"rd": rd, "rs1": rd, "imm": lo}, f"addi {RN(rd)}, {RN(rd)}, %pcrel_lo({lbl})")]
        if mn == "mv":
            need(2); return [ins_i("addi", R(0), R(1), 0)]
        if mn == "nop":
            need(0); return [ins_i("addi", 0, 0, 0)]
        if mn == "not":
            need(2); return [ins_i("xori", R(0), R(1), -1)]
        if mn == "neg":
            need(2); return [ins_r("sub", R(0), 0, R(1))]
        if mn == "seqz":
            need(2); return [ins_i("sltiu", R(0), R(1), 1)]
        if mn == "snez":
            need(2); return [ins_r("sltu", R(0), 0, R(1))]
        if mn == "sltz":
            need(2); return [ins_r("slt", R(0), R(1), 0)]
        if mn == "sgtz":
            need(2); return [ins_r("slt", R(0), 0, R(1))]
        if mn == "j":
            need(1); return [ins_jal(0, ops[0])]
        if mn == "call":
            need(1); return [ins_jal(1, ops[0])]
        if mn == "tail":
            need(1); return [ins_jal(0, ops[0])]
        if mn == "jr":
            need(1); return [ins_jalr(0, R(0), 0)]
        if mn == "ret":
            need(0); return [ins_jalr(0, 1, 0)]
        if mn in ("beqz", "bnez", "bltz", "bgez"):
            need(2)
            real = {"beqz": "beq", "bnez": "bne", "bltz": "blt", "bgez": "bge"}[mn]
            return [ins_b(real, R(0), 0, ops[1])]
        if mn in ("bgtz", "blez"):            # bgtz rs == blt x0, rs  /  blez rs == bge x0, rs
            need(2)
            return [ins_b({"bgtz": "blt", "blez": "bge"}[mn], 0, R(0), ops[1])]
        if mn in ("bgt", "ble", "bgtu", "bleu"):   # 피연산자 순서를 바꾼다
            need(3)
            real = {"bgt": "blt", "ble": "bge", "bgtu": "bltu", "bleu": "bgeu"}[mn]
            return [ins_b(real, R(1), R(0), ops[2])]
        if mn == "csrr":
            need(2); return [ins_csr("csrrs", R(0), ops[1], 0)]
        if mn in ("csrw", "csrs", "csrc"):
            need(2)
            return [ins_csr({"csrw": "csrrw", "csrs": "csrrs", "csrc": "csrrc"}[mn], 0, ops[0], R(1))]
        if mn in ("csrwi", "csrsi", "csrci"):
            need(2)
            return [ins_csr({"csrwi": "csrrwi", "csrsi": "csrrsi", "csrci": "csrrci"}[mn], 0, ops[0],
                            self.imm(ops[1]))]
        raise AsmError(f"알 수 없는(지원하지 않는) 명령 '{mn}'")

    # ---------------- Pass 0: 줄 해석, .equ / 라벨 이름 수집 ----------------
    def pass0(self):
        for lineno, raw in enumerate(self.lines, 1):
            try:
                st = parse_line(lineno, raw)
            except AsmError as e:
                self.error(lineno, str(e))
                continue
            self.stmts.append(st)
            for lb in st.labels:
                if lb in self.label_defs or lb in self.equs:
                    first = self.label_defs.get(lb) or self.equs[lb][1]
                    self.error(lineno, f"중복 라벨 '{lb}' (처음 정의: {first}번째 줄)")
                elif lb in PREDEFINED_NAMES:
                    self.error(lineno, f"'{lb}' 는 미리 정의된 심볼이라 라벨로 쓸 수 없음")
                else:
                    self.label_defs[lb] = lineno
            if st.mn == ".equ":
                if len(st.ops) != 2 or not SYMBOL_RE.match(st.ops[0]):
                    self.error(lineno, "형식: .equ NAME, value")
                    st.mn = None
                    continue
                name = st.ops[0]
                if name in self.equs or name in self.label_defs:
                    first = self.equs[name][1] if name in self.equs else self.label_defs[name]
                    self.error(lineno, f".equ '{name}' 재정의 불가 (처음 정의: {first}번째 줄)")
                elif name in PREDEFINED_NAMES:
                    self.error(lineno, f"'{name}' 는 미리 정의된 심볼이라 재정의할 수 없음")
                elif name.lower() in REGS:
                    self.error(lineno, f"레지스터 이름 '{name}' 은(는) .equ 이름으로 쓸 수 없음")
                else:
                    self.equs[name] = (st.ops[1], lineno)

    # ---------------- Pass 1: 주소 배정 ----------------
    def pass1(self):
        sec = "text"
        for st in self.stmts:
            lc = self.size[sec]
            for lb in st.labels:
                if self.label_defs.get(lb) == st.lineno and lb not in self.labels:
                    self.labels[lb] = (sec, lc)
            st.section, st.offset = sec, lc
            if st.mn is None:
                continue
            try:
                if st.mn.startswith("."):
                    size, sec = self.directive_size(st, sec, lc)
                else:
                    if sec == "bss":
                        raise AsmError(".bss 안에는 명령을 둘 수 없음")
                    size = self.insn_size(st)
                    if lc % 4:
                        self.warn(st.lineno, f"명령이 4바이트 경계가 아닌 주소에 놓임 (.align 2 필요)")
            except AsmError as e:
                self.error(st.lineno, str(e))
                st.mn = None
                continue
            st.size = size
            self.size[st.section] += size

    def directive_size(self, st, sec, lc):
        d, ops = st.mn, st.ops
        if d not in DIRECTIVES:
            raise AsmError(f"알 수 없는(지원하지 않는) 지시어 '{d}'")
        if d in (".text", ".data", ".bss"):
            if ops:
                raise AsmError(f"{d} 는 피연산자가 없음")
            return 0, d[1:]
        if d in (".globl", ".global"):
            if not ops:
                raise AsmError(f"{d} 뒤에 심볼 이름이 필요함")
            for o in ops:
                if not SYMBOL_RE.match(o):
                    raise AsmError(f"잘못된 심볼 이름 '{o}'")
                self.globals.setdefault(o, st.lineno)
            return 0, sec
        if d == ".equ":
            return 0, sec
        if d == ".align":
            if len(ops) != 1:
                raise AsmError(".align 은 피연산자 1개 (.align k -> 2^k 바이트 경계)")
            k = self.const(ops[0], ".align")
            check_range(k, 0, 12, ".align 지수")
            a = 1 << k
            self.max_align[sec] = max(self.max_align[sec], a)
            return (a - lc % a) % a, sec
        if d == ".space":
            if len(ops) != 1:
                raise AsmError(".space 는 피연산자 1개 (.space n)")
            nbytes = self.const(ops[0], ".space")
            check_range(nbytes, 0, 0x01000000, ".space 크기")
            return nbytes, sec
        # 여기부터는 값을 기록하는 지시어
        if sec == "bss":
            raise AsmError(f".bss 안에서는 값을 넣는 지시어({d})를 쓸 수 없음 (.space 만 허용)")
        if not ops:
            raise AsmError(f"{d} 뒤에 값이 필요함")
        if d == ".byte":
            return len(ops), sec
        if d == ".half":
            if lc % 2:
                self.warn(st.lineno, ".half 가 2의 배수가 아닌 주소에 놓임 (정렬되지 않음)")
            return 2 * len(ops), sec
        if d == ".word":
            if lc % 4:
                self.warn(st.lineno, ".word 가 4의 배수가 아닌 주소에 놓임 (정렬되지 않음)")
            return 4 * len(ops), sec
        if d in (".ascii", ".asciz"):
            total = 0
            for o in ops:
                total += len(parse_string_literal(o)) + (1 if d == ".asciz" else 0)
            return total, sec
        raise AsmError(f"내부 오류: {d}")

    # ---------------- 배치 ----------------
    @staticmethod
    def align_up(v, a):
        return (v + a - 1) // a * a

    def layout(self):
        self.base["text"] = TEXT_START
        self.base["data"] = self.align_up(TEXT_START + self.size["text"], max(16, self.max_align["data"]))
        self.base["bss"] = self.align_up(self.base["data"] + self.size["data"], max(16, self.max_align["bss"]))
        self._equ_cache.clear()

    # ---------------- Pass 2: 인코딩 ----------------
    def pass2(self):
        sec = "text"
        self.expanded += [".option norelax", ".option norvc", ".text"]
        for st in self.stmts:
            sec = st.section
            pc = self.base[sec] + st.offset
            for lb in st.labels:
                self.expanded.append(f"{lb}:")
            if st.mn is None:
                if st.labels:
                    self.listing.append((pc, "", "", st.src))
                elif st.src.strip():
                    self.listing.append((None, "", "", st.src))
                continue
            if len(self.out[sec]) != st.offset and sec != "bss":
                self.error(st.lineno, "내부 오류: 위치 카운터 불일치")
                return
            try:
                if st.mn.startswith("."):
                    self.emit_directive(st, sec, pc)
                else:
                    insns = self.expand(st, pc)
                    if 4 * len(insns) != st.size:
                        raise AsmError("내부 오류: Pass 1 / Pass 2 크기 불일치")
                    codes = []
                    for k, ins in enumerate(insns):
                        codes.append((pc + 4 * k, encode(ins, pc + 4 * k), ins))
                    for k, (a, c, ins) in enumerate(codes):
                        self.out[sec] += c.to_bytes(4, "little")
                        self.listing.append((a, f"{c:08X}", disasm(ins, a), st.src if k == 0 else ""))
                        self.expanded.append("    " + ins.vtext)
            except AsmError as e:
                self.error(st.lineno, str(e))
                # 이후 주소가 어긋나지 않도록 자리만 채운다 (출력은 어차피 만들지 않음)
                if sec != "bss":
                    self.out[sec] += bytes(st.offset + st.size - len(self.out[sec]))

    def emit_directive(self, st, sec, pc):
        d, ops = st.mn, st.ops
        if d in (".text", ".data", ".bss"):
            self.expanded.append({"text": ".text", "data": ".data",
                                  "bss": '.section .bss,"aw",@nobits'}[d[1:]])
            self.listing.append((None, "", "", st.src))
            return
        if d in (".globl", ".global", ".equ"):
            if d == ".equ":
                self.expanded.append(f".equ {ops[0]}, {ops[1]}")
                try:  # 미정의 심볼 등은 여기서 보고
                    self.value(ops[1])
                except AsmError as e:
                    raise AsmError(f".equ {ops[0]}: {e}")
            else:
                self.expanded.append(f"{d} {', '.join(ops)}")
            self.listing.append((None, "", "", st.src))
            return
        data = bytearray()
        if d == ".align":
            data += bytes(st.size)
            self.expanded.append(f".p2align {self.const(ops[0])}, 0")
        elif d == ".space":
            data += bytes(st.size)
            self.expanded.append(f".space {ops[0]}")
        elif d in (".byte", ".half", ".word"):
            width = {".byte": 1, ".half": 2, ".word": 4}[d]
            lo = {1: -128, 2: -32768, 4: -(1 << 31)}[width]
            hi = (1 << (8 * width)) - 1
            for o in ops:
                v = self.imm(o)
                check_range(v, lo, hi, f"{d} 값")
                data += (v & hi).to_bytes(width, "little")
            self.expanded.append(f"{d} {', '.join(ops)}")
        elif d in (".ascii", ".asciz"):
            for o in ops:
                data += parse_string_literal(o) + (b"\0" if d == ".asciz" else b"")
            self.expanded.append(f"{d} {', '.join(ops)}")
        if len(data) != st.size:
            raise AsmError("내부 오류: 지시어 크기 불일치")
        if sec == "bss":
            self.listing.append((pc, f"(bss {st.size}B)" if st.size else "", "", st.src))
            return
        self.out[sec] += data
        self.list_data(pc, data, d, st.src)

    def list_data(self, pc, data, d, src):
        if not data:
            self.listing.append((pc, "", "", src))
            return
        if d == ".word":
            chunks = [(pc + i, f"{int.from_bytes(data[i:i + 4], 'little'):08X}") for i in range(0, len(data), 4)]
        else:
            chunks = [(pc + i, " ".join(f"{b:02X}" for b in data[i:i + 4])) for i in range(0, len(data), 4)]
        if d in (".space", ".align") and len(chunks) > 2:
            chunks = [chunks[0], (None, f"... ({len(data)} 바이트 0)")]
        for k, (a, txt) in enumerate(chunks):
            self.listing.append((a, txt, "", src if k == 0 else ""))

    # ---------------- 전체 ----------------
    def assemble(self):
        self.pass0()
        self.pass1()
        if self.errors:
            # Pass 1 오류가 있어도 Pass 2 를 돌려 가능한 많은 오류를 보고한다
            pass
        self.layout()
        self.pass2()
        for name, lineno in self.globals.items():
            if name not in self.labels and name not in self.equs:
                self.error(lineno, f".globl 로 지정한 심볼 '{name}' 이(가) 정의되지 않음")
        self.errors.sort()
        self.warnings.sort()
        return not self.errors

    def binary(self):
        img = bytearray(self.out["text"])
        if self.out["data"]:
            img += bytes(self.base["data"] - TEXT_START - len(img))
            img += self.out["data"]
        return bytes(img)

    def listing_text(self):
        lines = [f"; rvasm listing — {os.path.basename(self.filename)}",
                 f"; .text {self.base['text']:08X} ~ {self.base['text'] + self.size['text']:08X} ({self.size['text']} B)",
                 f"; .data {self.base['data']:08X} ~ {self.base['data'] + self.size['data']:08X} ({self.size['data']} B)",
                 f"; .bss  {self.base['bss']:08X} ~ {self.base['bss'] + self.size['bss']:08X} ({self.size['bss']} B, 파일에 없음)",
                 ";",
                 "; 주소      기계어     실제 명령                         | 원본 소스",
                 ""]
        text_end = self.base["text"] + self.size["text"]
        pad_listed = False
        for addr, code, dis, src in self.listing:
            if (not pad_listed and self.out["data"] and addr is not None and addr >= self.base["data"]):
                for a in range(text_end, self.base["data"], 4):
                    lines.append(f"{a:08X}  {'00000000':<9}  {'(패딩)':<32}  |")
                pad_listed = True
            a = f"{addr:08X}" if addr is not None else " " * 8
            lines.append(f"{a}  {code:<9}  {dis:<32}  | {src}".rstrip())
        lines += ["", "SYMBOLS", f"{'이름':<20} {'값':<9} 영역"]
        syms = []
        for name, (sec, off) in self.labels.items():
            g = " G" if name in self.globals else ""
            syms.append((self.base[sec] + off, name, f"{SEC_LETTER[sec]}{g}"))
        for a, name, kind in sorted(syms):
            lines.append(f"{name:<20} {a:08X}  {kind}")
        for name in sorted(self.equs):
            try:
                v = self.value(self.equs[name][0])[0] & 0xFFFFFFFF
                lines.append(f"{name:<20} {v:08X}  =")
            except AsmError:
                pass
        lines.append("")
        lines.append("; 미리 정의된 심볼")
        for name, v in (("TEXT_START", TEXT_START), ("_data_start", self.base["data"]),
                        ("_bss_start", self.base["bss"]), ("_bss_end", self.base["bss"] + self.size["bss"]),
                        ("_stack_top", STACK_TOP)):
            lines.append(f"{name:<20} {v:08X}  =")
        return "\n".join(lines) + "\n"

    def expanded_text(self):
        return "\n".join(self.expanded) + "\n"


# ---------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description="최소 기능 RV32IM 어셈블러 (출력: raw binary, 0x00010000 에 로드)")
    ap.add_argument("source", help="어셈블리 소스 (.s)")
    ap.add_argument("-o", "--output", help="출력 .bin (기본: 소스이름.bin)")
    ap.add_argument("--lst", help="리스팅 파일 (기본: 소스이름.lst)")
    ap.add_argument("--no-lst", action="store_true", help="리스팅 파일을 만들지 않음")
    ap.add_argument("--expand", help="검증용: 가상 명령을 펼친 LLVM 호환 소스를 이 경로에 저장")
    ap.add_argument("-q", "--quiet", action="store_true", help="요약 출력 생략")
    args = ap.parse_args(argv)

    try:
        with open(args.source, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        print(f"오류: 소스를 열 수 없음: {e}", file=sys.stderr)
        return 2
    stem = os.path.splitext(args.source)[0]
    out_bin = args.output or stem + ".bin"
    out_lst = args.lst or (os.path.splitext(out_bin)[0] + ".lst")

    asm = Assembler(text, args.source)
    ok = asm.assemble()
    src_lines = asm.lines
    for lineno, msg in asm.warnings:
        print(f"{args.source}:{lineno}: 경고: {msg}", file=sys.stderr)
    for lineno, msg in asm.errors:
        print(f"{args.source}:{lineno}: 오류: {msg}", file=sys.stderr)
        if 1 <= lineno <= len(src_lines):
            print(f"    {src_lines[lineno - 1].strip()}", file=sys.stderr)
    if not ok:
        print(f"오류 {len(asm.errors)}개 — {out_bin} 을(를) 만들지 않았습니다.", file=sys.stderr)
        if os.path.exists(out_bin):
            os.remove(out_bin)   # 이전 실행의 결과가 남아 착각하지 않도록
        return 1

    img = asm.binary()
    with open(out_bin, "wb") as f:
        f.write(img)
    if not args.no_lst:
        with open(out_lst, "w", encoding="utf-8") as f:
            f.write(asm.listing_text())
    if args.expand:
        with open(args.expand, "w", encoding="utf-8") as f:
            f.write(asm.expanded_text())
    if not args.quiet:
        print(f"{out_bin}: {len(img)} 바이트  "
              f"(.text {asm.size['text']} B @ {asm.base['text']:08X}, "
              f".data {asm.size['data']} B @ {asm.base['data']:08X}, "
              f".bss {asm.size['bss']} B @ {asm.base['bss']:08X})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
