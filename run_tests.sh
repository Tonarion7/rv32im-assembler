#!/bin/sh
# 모든 검증을 한 번에 실행한다. (LLVM 비교에는 llvm-mc, ld.lld, llvm-objcopy 가 필요)
set -e
cd "$(dirname "$0")"
echo "== 1. 예제 4개 + PDF 예제 어셈블 (.bin / .lst 생성) =="
for f in examples/*.s tests/programs/*.s; do python3 rvasm.py "$f"; done
echo
echo "== 2. 오류 처리 테스트 =="
python3 tests/test_errors.py
echo
echo "== 3. LLVM 과 바이트 단위 비교 =="
if command -v llvm-mc >/dev/null 2>&1 && command -v ld.lld >/dev/null 2>&1; then
    python3 tests/verify_llvm.py examples/*.s tests/programs/*.s
else
    echo "(llvm-mc / ld.lld 가 없어 건너뜀)"
fi
