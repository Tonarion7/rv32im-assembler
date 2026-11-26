# rvasm — 최소 기능 RV32IM 어셈블러

`.s` 어셈블리 소스를 읽어 **0x00010000 에 그대로 올려 실행하는 raw binary(`.bin`)** 와
사람이 확인하는 리스팅(`.lst`)을 만드는 2-pass 어셈블러입니다.
CPUlator `rv32-de10-lite` 에서 실행하는 것을 목표로 합니다.

- 언어: Python 3.8+ (표준 라이브러리만 사용, 설치할 것 없음)
- 파일 하나: [`rvasm.py`](rvasm.py)
- 구현 범위: CPU 명령 56개(RV32I 40 + M 8 + Zicsr/특권 8), 가상 명령, 지시어 11개, 미리 정의된 심볼 5개
- **AI(Claude)를 사용해 작성했습니다.** 사용한 프롬프트와 과정은 [`docs/04_AI_사용기록.md`](docs/04_AI_사용기록.md) 에 있습니다.

## 빠른 사용법

```sh
python3 rvasm.py examples/asm_example1.s
# -> examples/asm_example1.bin  (text ‖ 패딩 ‖ data, 0x00010000 에 로드)
# -> examples/asm_example1.lst  (주소 · 기계어 · 실제 명령 · 원본 소스 · 심볼 표)
```

| 옵션 | 의미 |
|---|---|
| `-o out.bin` | 출력 파일 이름 (기본: 소스이름.bin) |
| `--lst out.lst` / `--no-lst` | 리스팅 경로 지정 / 만들지 않음 |
| `--expand x.s` | 검증용: 가상 명령을 펼친 LLVM 호환 소스 저장 |
| `-q` | 요약 출력 생략 |

오류가 하나라도 있으면 `파일:줄: 오류: …` 를 모두 출력하고 **`.bin` 을 만들지 않습니다** (종료 코드 1).

## CPUlator 에서 실행하기

1. <https://cpulator.01xz.net/?sys=rv32-de10-lite> 접속
2. **File → Load/Save Memory…** → Format: **Raw**, Start address: **10000** → **Load from file …** 로 `.bin` 선택
   (메시지 창에 `Loaded N bytes starting at address 00010000` 이 뜨면 성공)
3. 왼쪽 Registers 창에서 **pc** 값을 더블클릭 → `10000` 입력 → Enter
4. **Continue (F3)**
5. (권장) Settings → Debugging Checks 에서 *SP moved beyond current stack frame*, *Function clobbered …*,
   *Interrupt clobbered …* 를 끈다. ELF 의 함수 정보 없이 raw 로 올린 코드에서는 이 휴리스틱 경고가
   잘못 뜰 수 있다 (자세한 내용은 [`docs/03_결과.md`](docs/03_결과.md)).

## 검증 한 번에 돌리기

```sh
./run_tests.sh
```
1. 예제 4개 + PDF 예제를 어셈블
2. 오류 처리 테스트 38개 ([`tests/test_errors.py`](tests/test_errors.py))
3. **LLVM(llvm-mc + ld.lld) 이 만든 이미지와 바이트 단위 비교** ([`tests/verify_llvm.py`](tests/verify_llvm.py))

결과: 오류 테스트 38/38, LLVM 비교 9/9 (예제 4개 포함) 일치. CPUlator 실행 확인 4/4.

## 폴더 구성

```
rvasm.py                  어셈블러 본체
run_tests.sh              전체 검증 스크립트
examples/                 수업 예제 4개 (.s) 와 어셈블 결과 (.bin, .lst)
tests/
  verify_llvm.py          LLVM 과 바이트 단위 비교
  test_errors.py          오류 처리 테스트
  programs/               검증용 소스: 명령 56개 전부, 지시어 전부, PDF 슬라이드 예제 3개
docs/
  01_설계_동작상세.md      어셈블러 구조, 인코딩, li/la 규칙, 배치, 오류 처리
  02_검증과정.md           무엇을 어떻게 검증했는지 (명령과 출력 포함)
  03_결과.md              검증 결과, CPUlator 실행 결과
  04_AI_사용기록.md        사용한 프롬프트, 과정에서 난 오류와 수정, 명세의 문제점
```

## 명세와 다르게 처리한 것 (요약)

| 항목 | 명세 | 이 구현 | 이유 |
|---|---|---|---|
| `jal label` (피연산자 1개) | `jal a0, label` | **`jal ra, label`** | 명세 표의 오타로 판단. 표준(GNU/LLVM)은 ra 이고, 예제 1~4 가 `jal SUB` … `ret` 으로 돌아오므로 a0 로 하면 전부 고장 |
| 수식 `(1 << IRQ) \| …` | 지원 안 해도 됨 | 지원 (`+ - * / % << >> & \| ^ ~`, 괄호) | AI 사용 시 "예제가 모두 돌아야 함". 예제 1·3·4 가 수식 사용 |
| `csrs`, `bgtz`, `bltz` 등 | 표에 없음 | 지원 | 예제 1·3·4 가 사용 |
| 문자열 `\b`, 문자 상수 `'\r'` | `\n \t \0 \\ \"` 만 | `\b \r \a \f \v \e \' \xHH \ooo` 추가 | 예제 4 가 사용 |

자세한 근거는 [`docs/04_AI_사용기록.md`](docs/04_AI_사용기록.md) 의 "명세에서 발견한 문제" 참고.
