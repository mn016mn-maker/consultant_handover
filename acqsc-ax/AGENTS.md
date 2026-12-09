# 멀티 에이전트 협업 및 업무일지 규칙 (Claude / GPT / Antigravity)

이 저장소에서 작업하는 모든 AI 에이전트는 작업 이력을 공유하고 이어받기 위해 아래 규칙을 따른다.

## 1. `docs/WORKLOG.md` 자동 생성 규칙
- 작업을 시작하거나 기록할 때 `docs/WORKLOG.md` 파일이 없으면, `docs/` 디렉토리를 포함해 `docs/WORKLOG.md` 파일을 먼저 생성한다.
- 새 파일 생성 시 아래 헤더를 기본으로 넣는다:

```markdown
# 업무일지 (Worklog)

Claude, GPT, Antigravity가 작업 내역과 다음 모델 전달사항을 누적 기록하는 문서입니다.

---
```

## 2. 작업 시작 전
- `docs/WORKLOG.md`가 존재하면 반드시 먼저 읽고 직전 에이전트의 작업 내용, 결정 사항, 남은 이슈, 주의사항을 파악한다.
- `docs/WORKLOG.md`가 없으면 새로 생성한 뒤 현재 작업을 진행한다.

## 3. 작업 완료 후 (필수)
- 작업을 마친 뒤 `docs/WORKLOG.md`에 새 항목을 추가(append)한다.
- 기존 기록은 임의로 삭제하거나 수정하지 않는다.
- 아래 양식을 지켜 기록한다:

```markdown
### [YYYY-MM-DD HH:mm] | 모델명(Claude / GPT / Antigravity)
- **작업 공간 / 브랜치**: (예: main, feat/login, worktree 이름 등)
- **수행 내용**: 변경한 파일과 핵심 작업 내용 요약
- **확인 / 테스트 결과**: 실행한 검증 내역 (미실행 시 이유 명시)
- **다음 모델 전달사항**: 이어서 해야 할 일, 남은 이슈, 주의점
```