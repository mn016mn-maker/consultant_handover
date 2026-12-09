# SC_AX 에이전트

카드 모집인의 업무 질문을 담당 에이전트로 연결하고, MCP 데이터 조회 또는 업무 문서 검색(RAG)을 통해 답변하는 FastAPI 서비스입니다. 대화 문맥 보정, 업무 분류, 추가 입력(HITL), SSE 응답, 로그·관측 및 오류 메일 알림을 함께 제공합니다.

이 README는 전체 개요와 실행·확인 방법만 다룹니다. 세부 시나리오, 파라미터, 코드 수정 위치 및 오류 처리 기준은 **handover 문서**를 참고합니다.

## 업무 구성과 전체 흐름

사내 운영 구성에서는 아래 **6개 업무가 모두 활성화**되어 있습니다.

| 업무 | 에이전트 코드 | 담당 범위 |
|---|---|---|
| 실적 | `PERFORMANCE_FEE` | 실적·환산점수·수수료 내역 조회 |
| 자격기준 | `QUALIFICATION` | 카드 입회·발급 자격과 필요 서류 안내 |
| RP | `RP` | 자동납부 업무 안내 및 아파트 연결 가능 단지 조회 |
| 태블릿 | `TABLET` | 태블릿 업무·접수 관련 안내 |
| 수수료기준 | `FEE_POLICY` | 수수료·환산 인정 기준 및 정책 안내 |
| 상품안내 | `PRODUCT_GUIDE` | 카드 상품·혜택·서비스 안내 |

**로컬과 사내 코드의 범위를 구분해야 합니다.** 현재 로컬에는 태블릿·수수료기준·상품안내의 전체 실행 코드가 포함되어 있지 않습니다. 이는 사내 운영 환경에서 해당 기능이 비활성화되어 있다는 뜻이 아닙니다.

```text
질문 접수 → 대화 문맥 보정·마스터 분류 → 업무 전환 확인(필요 시)
→ 서브에이전트의 세부 시나리오·파라미터 선택
→ MCP 조회 / 문서 검색 / 고정 안내 → 답변 생성·출력 검사 → SSE 응답
```

추가 입력이 필요한 경우 HITL 상태를 저장하고 후속 요청으로 이어갑니다. 대화이력은 대화 문맥 유지에, Langfuse와 서버 로그는 실행 과정·장애 확인에 사용합니다.

## 인수인계 문서

사내 handover의 안내 순서는 다음 01~09 구성을 기준으로 합니다.

| 순서 | 문서 | 주요 내용 |
|---|---|---|
| 01 | [마스터](docs/handover/01_MASTER_AGENT_REQUEST_TO_SUBAGENT.md) | 공통 요청 흐름, 질문보정, 업무 분류와 재개 |
| 02 | [실적](docs/handover/02_PERFORMANCE_FEE_SCENARIO_TO_ANSWER.md) | 실적·수수료 조회와 데이터 기반 답변 |
| 03 | [자격기준](docs/handover/03_QUALIFICATION_SCENARIO_TO_ANSWER.md) | 자격 분류, 문서 검색과 답변 |
| 04 | [RP](docs/handover/04_RP_SCENARIO_TO_ANSWER.md) | 자동납부 안내, 아파트 조회와 추가 입력 |
| 05 | 태블릿 — 사내 handover 참조 | 태블릿 업무 처리 |
| 06 | 수수료기준 — 사내 handover 참조 | 수수료·환산 정책 안내 |
| 07 | 상품안내 — 사내 handover 참조 | 상품·혜택 안내 |
| 08 | [로그안내](docs/handover/05_ERROR_WARNING_CRITICAL_LOGGING.md) | 서버 로그, 사용량, Langfuse와 장애 추적 |
| 09 | [알람메일](docs/handover/06_BUSINESS_EMAIL_ALERT_POLICY.md) | 메일 설정, 오류 알림 호출과 운영 확인 |

현재 로컬의 handover 파일은 6개이며, 로그·메일 문서는 각각 파일명에 05·06을 사용합니다. 위 표는 사내 9개 문서의 업무 순서로 정리했으며 **실제 존재하는 로컬 파일에만 링크**했습니다. 태블릿·수수료기준·상품안내의 상세는 사내본을 참고합니다.

## 주요 디렉터리

| 위치 | 내용 |
|---|---|
| `main.py` | 서버 실행 진입점 |
| `app/` | API, 실행 그래프, 업무 처리와 공통 모듈 |
| `prompts/` | 질문보정·분류·답변 생성 프롬프트 |
| `static/` | tester 및 Langfuse monitor 화면 |
| `tools/` | Langfuse monitor 로컬 중계 도구 |
| `docs/handover/` | 상세 인수인계 문서 |

## 서버 실행

프로젝트 루트에서 의존성을 설치하고, 실행 환경에 맞는 설정·인증값을 주입한 뒤 시작합니다.

```powershell
python -m pip install -r requirements.txt
python main.py
```

기본 포트는 **8080**입니다. 변경하려면 실행 전에 `PORT` 환경변수를 지정합니다.

```powershell
$env:PORT = "8000"
python main.py
```

- 설정 이름은 [.env.example](.env.example)을 참고하되, 실제 값은 실행 프로세스의 환경변수·Secret으로 주입합니다. `.env` 파일이 자동 로딩된다고 가정하지 않습니다.
- LLM·MCP·가드레일 인증, Redis 및 Langfuse·메일 설정은 해당 handover 문서와 사내 배포 구성을 따릅니다.
- 로컬 `memory` 저장소는 프로세스 간 공유되지 않습니다. 다중 worker 운영은 Redis 구성을 확인합니다.

## Tester 사용

서버 실행 후 [http://localhost:8080/tester](http://localhost:8080/tester)에 접속합니다. 원격 서버나 다른 포트를 사용하면 해당 서버 주소의 `/tester`로 접속합니다.

1. Access Token, 사번, Session ID, 부서정보·서비스 별칭을 실제 테스트 환경에 맞게 입력합니다.
2. 프론트 선택 에이전트와 질문을 지정하고 **스트리밍 실행**을 누릅니다.
3. 답변과 SSE 이벤트를 확인하고, 업무 전환·주소·다음 페이지 등 action이 나오면 화면에서 응답합니다.
4. 연속 대화를 확인할 때는 같은 사번·세션·에이전트 문맥을 유지합니다.

tester는 실제 `/chat` 요청을 보내는 화면입니다. HTML 파일을 직접 열지 말고 서버의 `/tester`를 사용하며, 화면의 예시 사번·토큰은 실제 연계값으로 교체합니다. 로컬에 없는 업무의 검증은 사내 전체 코드가 배포된 환경에서 진행합니다.

## Langfuse Monitor 사용

tester가 **질문을 실행하는 화면**이라면, monitor는 **저장된 실행 기록을 조회하는 화면**입니다. 별도 터미널에서 로컬 중계를 실행합니다.

```powershell
python tools/langfuse_monitor.py --port 8766
```

[http://localhost:8766/langfuse/monitor](http://localhost:8766/langfuse/monitor)에 접속한 뒤:

1. 조회할 배포 서버의 `/langfuse/traces` API 주소와 접근용 Authorization을 입력합니다.
2. 사번과 조회 기간을 지정하고, 필요하면 세션을 추가하여 조회합니다.
3. 목록에서 기록을 선택해 질문보정·업무 분류·MCP·답변·소요시간·오류를 확인합니다.

기본 허용 대상 외의 호스트를 조회하려면 `--allow-host`를 추가합니다.

```powershell
python tools/langfuse_monitor.py --port 8766 --allow-host agent-api.example.com
```

위 호스트는 예시이므로 실제 조회 API 호스트로 바꿉니다. 실제 조회는 **Python 중계로 연 화면**에서 사용하며, HTML 직접 열기나 샘플 보기는 실제 로그 조회와 다릅니다. 화면에는 게이트웨이 접근용 인증값을 사용하고 Langfuse Secret Key를 입력하지 않습니다.

## 운영 시 참고

- 환경설정·프롬프트 변경 후에는 서버를 재시작합니다.
- `/health`는 서버 상태 확인용이며 모든 외부 연계의 성공을 보장하지 않습니다.
- 장애는 요청 식별정보로 서버 로그와 Langfuse를 함께 확인합니다. 로그·메일의 상세 동작과 수정 위치는 handover 08·09를 따릅니다.
- 인증값·개인정보·실제 조회 결과를 README나 공유 문서에 복사하지 않습니다.
