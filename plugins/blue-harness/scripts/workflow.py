"""워크플로우의 단계를 실행하고 진행 상태를 저장해 중단된 작업을 재개한다."""
import argparse
from contextvars import ContextVar
from contextlib import contextmanager, ExitStack
import fcntl
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from uuid import uuid4

import activity
import design_master
import design_sources
import design_schedule
import issues
import handoff
import health
import knowledge
import pull_requests
import rules
import workspace
import workers
import reports
import regression
import parallel_work
import orca_handoff
import runtime_layout
import profiles
import graph_knowledge
import impact_contract
import work_scope
import style_guide
import ui_review
import ui_policy
import ui_figma
import ui_pen_parallel
import ui_source
import design_changes
import design_followups
import design_audit
import team_design

RUN_GUARD = ContextVar("run_guard", default=None)

PLUGIN = Path(__file__).resolve().parents[1]
DEFINITIONS = PLUGIN / "workflows"
NAMES = sorted(p.stem for p in DEFINITIONS.glob("*.json"))
STATES = {"ok", "decision", "blocked", "rework", "already_implemented"}


def steps(name, parents=()):
    if name not in NAMES or name in parents:
        raise ValueError(f"유효하지 않은 워크플로우 참조: {name}")
    definition = json.loads((DEFINITIONS / (name + ".json")).read_text(encoding="utf-8"))
    result = []
    for step in definition["steps"]:
        if "include" in step:
            result.extend(steps(step["include"], (*parents, name)))
        else:
            result.append(step)
    return result


def arguments(commands):
    parser = commands.add_parser("workflow", help="로컬 업무 흐름 실행·관찰·재개")
    parser.add_argument("--workspace", help="현재 worktree 바깥에서 초기화한 워크스페이스 경로")
    actions = parser.add_subparsers(dest="operation", required=True)
    organize = actions.add_parser("organize-runtime", help="작업 폴더 색인과 구버전 이슈 자료·잠금 정리를 미리 봅니다.")
    organize.add_argument("--apply", action="store_true", help="계획을 현재 워크스페이스에 적용합니다.")
    organize.add_argument("--offline", action="store_true", help="구버전 CLI·외부 기록 도구를 종료한 뒤 참조 없는 자료와 잠금을 이동합니다.")
    actions.add_parser("list")
    actions.add_parser("archive-reports", help="종료된 과거 실행의 검토·검증 보고서를 로컬 HTML로 보관")
    audit = actions.add_parser("health", help="정기점검 또는 기존 지침 유지 결정 기록")
    audit.add_argument("mode", choices=("check", "list", "keep"), nargs="?", default="check")
    audit.add_argument("id", nargs="?", help="그대로 둘 제안 ID")
    evidence = actions.add_parser("evidence", help="한 실행에서 지정한 선행 단계의 근거만 조회")
    evidence.add_argument("id")
    evidence.add_argument("--entry", type=int, required=True, help="인계에 표시된 1부터 시작하는 번호")
    evidence.add_argument("--field", help="예: report, handoff, validation")
    archive = actions.add_parser("ui-reviews", help="이슈별 화면 시안과 승인 이력 조회")
    import visual_external
    visual_external.arguments(actions)
    source_check = actions.add_parser("ui-source", help="현재 제품 소스와 팀 브랜치의 UI 변경 비교")
    source_check.add_argument("--project")
    source_check.add_argument("--source", type=Path, help="같은 제품의 Git 작업 트리")
    source_check.add_argument("--screen", action="append", default=[])
    followups = actions.add_parser("design-followups", help="완료 이슈의 미반영 시안까지 다시 점검")
    followups.add_argument("--all", action="store_true")
    locate = actions.add_parser("design-locate", help="담당자가 추가한 실제 팀 시안 요소를 후속 변경에 연결")
    locate.add_argument("id")
    for key in ("revision", "target", "anchor"):
        locate.add_argument("--"+key, required=True)
    finish = actions.add_parser("design-finish", help="내 변경까지 팀 시안에 반영된 근거 기록")
    finish.add_argument("id")
    for key in ("revision", "target", "sha256", "note"):
        finish.add_argument("--"+key, required=True)
    actions.add_parser("design-inbox", help="팀 시안 반영·보류·검토 제안 목록")
    audit_ui = actions.add_parser("design-audit", help="Git UI 변경과 팀 시안 검토 기록 대조")
    audit_ui.add_argument("--project")
    audit_ui.add_argument("--base", help="PR 기준 커밋")
    audit_ui.add_argument("--check", action="store_true", help="미확인 항목이 있으면 실패 코드 반환")
    ack = actions.add_parser("design-ack", help="코드 변경에 대한 시안 영향 검토 영수증 기록")
    ack.add_argument("--project")
    ack.add_argument("screen")
    ack.add_argument("commit")
    ack.add_argument("--note", required=True)
    ack.add_argument("--evidence", help="점검 화면에서 확인한 원본 근거 해시")
    ack.add_argument("--decision", choices=("confirmed","deferred"), default="confirmed")
    for action, description in (("design-stage","승인판에서 팀 시안 작업 사본 준비"),
                                ("design-propose","팀 시안 작업 사본의 실제 변경 제안 등록"),
                                ("design-review","팀 시안 후보의 전후 비교를 열고 검토")):
        command = actions.add_parser(action, help=description)
        command.add_argument("id")
        command.add_argument("--revision", required=True)
        if action == "design-stage":
            command.add_argument("--target", required=True, action="append")
            command.add_argument("--include-prerequisite", help="선행 변경도 맡기로 한 명시적 범위")
            command.add_argument("--confirm-baseline", help="자동 식별할 수 없는 원본에서 확인한 대상 요소·위치")
    change = actions.add_parser("design-changes", help="실행에 고정한 팀 시안과 최신 버전의 변경 비교")
    change.add_argument("id")
    actions.add_parser("design-master", help="개인용 전체 시안과 화면별 변경자·버전 이력 조회")
    design_link = actions.add_parser("design-link", help="팀 시안 원본을 로컬 Pen 보드에 연결")
    design_link.add_argument("path", type=Path)
    design_link.add_argument("--assets", type=Path, help="원본 파일 옆의 자산 폴더")
    design_link.add_argument("--viewport", nargs=2, type=int, default=(1440, 900), metavar=("폭", "높이"), help="팀 정적 HTML의 표시 크기")
    design_link.add_argument("--local", action="store_true", help="현재 로컬 파일에서 읽기")
    design_link.add_argument("--manual", action="store_true", help="이 연결은 수동으로만 갱신")
    design_sync = actions.add_parser("design-sync", help="승인판과 연결한 원본 즉시 갱신")
    design_sync.add_argument("--due", action="store_true", help="일일 갱신 대상만 확인")
    remove = actions.add_parser("design-unlink", help="원본 연결·자동 갱신 해제 및 로컬 이력 보존")
    remove.add_argument("source_id")
    for command in ("ui-figma-prepare", "ui-figma-finish"):
        fig = actions.add_parser(command, help="서비스 Figma 파일의 이슈 섹션과 실제 PNG 배정 관리")
        fig.add_argument("--directory", required=True, type=Path)
        if command == "ui-figma-prepare":
            fig.add_argument("--project")
            fig.add_argument("--run-id", required=True)
            fig.add_argument("--issue-url")
            fig.add_argument("--plan", required=True, type=Path)
    pen_prepare = actions.add_parser("ui-pen-prepare", help="Orca UI 워커가 나눠 편집할 초안 캔버스와 프레임 배정 준비")
    pen_prepare.add_argument("--directory", type=Path, required=True, help="screens.json이 있는 이번 판의 작업 폴더")
    pen_prepare.add_argument("--plan", type=Path, required=True, help="pen_flows를 담은 설계 결과 JSON 또는 흐름 배열")
    pen_finish = actions.add_parser("ui-pen-finish", help="Orca 워커가 완성한 캔버스의 실제 프레임을 HTML 비교 자료로 내보내기")
    pen_finish.add_argument("--directory", type=Path, required=True)
    external = actions.add_parser("ui-import", help="외부 Orca 실행에서 검토한 HTML을 로컬 이슈별 이력에 저장")
    external.add_argument("--surface-mode", choices=("affected", "all"))
    external.add_argument("--review-level", choices=("interaction","feature","discovery"), default="feature")
    external.add_argument("--run-id", required=True)
    external.add_argument("--project", help="연결된 작업 트리 사용 시 원 프로젝트의 상대 경로")
    external.add_argument("--source", required=True, type=Path)
    external.add_argument("--directory", required=True, type=Path)
    external.add_argument("--issue-url")
    external.add_argument("--approved-revision")
    external.add_argument("--validation-file", type=Path, help="독립 검증 워커의 결과 JSON")
    archive.add_argument("--issue", default="", help="번호, OWNER/REPO#번호 또는 이슈 URL")
    for name, help_text in (("issue-context", "담당 이슈의 기존 실행·작업 위치·재개 조건 조회"),
                            ("continue-issue", "담당 이슈의 기존 실행에 연결하거나 중단된 로컬 단계 재개")):
        follow = actions.add_parser(name, help=help_text)
        follow.add_argument("issue_url")
        follow.add_argument("--run-id", help="같은 이슈에 여러 실행이 있을 때 선택할 ID")
    feedback = actions.add_parser("feedback", help="실행에 사용자 피드백 또는 워커의 검증된 개선 제안 연결")
    feedback.add_argument("id")
    feedback.add_argument("--project", help="해당 피드백을 적용할 워크스페이스 프로젝트")
    feedback.add_argument("--role", required=True, choices=rules.ROLES)
    feedback.add_argument("--note", required=True)
    feedback.add_argument("--source", choices=["user", "worker"], default="user")
    feedback.add_argument("--feedback-id", help="원인·예방 검사를 연결할 기존 관찰 ID")
    feedback.add_argument("--worker", help="보고한 워커 또는 Orca Dispatch ID")
    for field in ("cause", "evidence", "prevention"):
        feedback.add_argument("--" + field)
    retro = actions.add_parser("retrospective", help="실행의 피드백·근거·예방 검사를 HTML로 조회")
    retro.add_argument("id")
    lesson = actions.add_parser("knowledge", help="프로젝트별 안티패턴 조회 및 검증된 교훈 채택")
    lesson.add_argument("knowledge_action", metavar="list|accept|dismiss", choices=["list", "accept", "dismiss"])
    lesson.add_argument("key", nargs="?")
    lesson.add_argument("--project", help="워크스페이스 상대 경로")
    show = actions.add_parser("show")
    show.add_argument("name", choices=NAMES)
    brief = actions.add_parser("brief", help="다른 조정자가 사용할 단계 지침 출력")
    brief.add_argument("name", choices=["auto", *NAMES])
    brief.add_argument("--step", required=True)
    brief.add_argument("--task")
    brief.add_argument("--run-id")
    brief.add_argument("--role", choices=work_scope.ROLES, help="이번 구현 Dispatch의 역할")
    brief.add_argument("--issue-url")
    brief.add_argument("--topic")
    brief.add_argument("--host", choices=["claude", "codex"])
    brief.add_argument("--project", help="워크스페이스 상대 경로")
    brief.add_argument("--issue-project", help="이슈 형식을 소유하는 프로젝트의 상대 경로")
    post = actions.add_parser("publish-issue", help="Orca 등 외부 조정자가 요청한 GitHub 이슈 한 건 게시")
    post.add_argument("--request-id", required=True, help="재시도에도 동일한 Orca Run과 작업 식별자")
    post.add_argument("--run-id", help="게시 영수증을 연결할 실제 Orca Run ID")
    post.add_argument("--project", required=True, help="이슈 대상 프로젝트 상대 경로")
    post.add_argument("--fields-file", required=True, help="양식에 대입할 JSON 객체 파일, 표준 입력은 -")
    post.add_argument("--retry-unconfirmed", action="store_true", help="이전 요청이 미생성임을 확인한 뒤 재시도")
    change = actions.add_parser("issue-event", help="기존 GitHub 라벨 이벤트 또는 댓글을 확인해 실행에 연결")
    change.add_argument("id", help="로컬 실행 ID 또는 orca:<Run ID>")
    change.add_argument("--issue-url", required=True)
    kind = change.add_mutually_exclusive_group(required=True)
    kind.add_argument("--label-event-id", type=int)
    kind.add_argument("--comment-id", type=int)
    link = actions.add_parser("issue-link", help="워크스페이스에 두 GitHub 이슈의 직접 관계를 기록")
    link.add_argument("issue_url", help="기준 이슈 URL (subissue에서는 상위 이슈)")
    link.add_argument("relation", choices=["related", "subissue"])
    link.add_argument("target_url", help="연결할 이슈 URL")
    link.add_argument("--remove", action="store_true", help="저장한 관계 해제")
    announce = actions.add_parser("announce", help="Orca가 확인한 실제 Dispatch의 단계 전환 알림")
    announce.add_argument("name", choices=["auto", *NAMES])
    announce.add_argument("--step", required=True)
    announce.add_argument("--task")
    announce.add_argument("--run-id", help="같은 Orca Run의 Dispatch를 묶을 식별자")
    announce.add_argument("--dispatch", required=True)
    announce.add_argument("--runtime", required=True, choices=["claude", "codex"])
    announce.add_argument("--event", required=True, choices=["started", "progress", "waiting", "approval_required", "auto_rework", "completed", "failed"])
    announce.add_argument("--worker-directory", help="확인된 Orca 워커의 실제 작업 폴더")
    announce.add_argument("--message", help="워커가 보고한 현재 작업 또는 결과 요약")
    announce.add_argument("--role", choices=work_scope.ROLES, help="구현 Dispatch의 담당 역할")
    announce.add_argument("--project", help="회고를 저장할 워크스페이스 상대 프로젝트")
    announce.add_argument("--result-file", type=Path, help="회고를 포함한 해당 Dispatch의 JSON 결과")
    announce.add_argument("--trace-file", type=Path, help="이번 검증 Dispatch의 실제 Codex JSONL 또는 Claude stream-json 기록")
    announce.add_argument("--parent-dispatch", help="이 배정을 유발한 실제 상위 Dispatch ID")
    announce.add_argument("--policy-decision", help="이 워커에 실제 전달한 승인된 정책")
    announce.add_argument("--issue-url", help="이 배정과 연결된 실제 작업 이슈 URL")
    orca_handoff.arguments(actions)
    coordinator = actions.add_parser("orca-run", help="확인된 Orca Run의 시작·대기·종료 기록")
    for action in (coordinator, announce):
        action.add_argument("--tab-label", help="Orca 탭에 표시할 짧은 작업명")
    announce.add_argument("--orca-task-id", help="현재 Dispatch의 실제 Orca Task ID")
    coordinator.add_argument("id")
    coordinator.add_argument("--event", required=True, choices=["started", "waiting", "approval_required", "completed", "failed"])
    coordinator.add_argument("--task", required=True, help="이 Run의 작업 제목 또는 요청")
    coordinator.add_argument("--issue-url", help="이 Run이 담당하는 GitHub 이슈 URL")
    start = actions.add_parser("start")
    start.add_argument("name", choices=["auto", *NAMES])
    start.add_argument("--separate-run", action="store_true", help="사용자가 별도 범위를 지정한 신규 작업")
    coordinator.add_argument("--separate-run", action="store_true", help="사용자가 별도 범위를 지정한 신규 Orca Run")
    start.add_argument("--host", choices=["claude", "codex"])
    start.add_argument("--team-screen", action="append", help="이 실행의 기준으로 고정할 team/... 화면 ID")
    start.add_argument("--ui-level", choices=("interaction","feature","discovery"), help="이 작업에 요청하는 최소 UI 검토 수준")
    start.add_argument("--surface-mode", choices=("affected", "all"))
    start.add_argument("--design-run", help="별도 UX 작업에서 승인된 실행 ID")
    start.add_argument("--design-revision", help="구현 기준으로 선택한 승인 SHA-256")
    start.add_argument("--role", action="append", choices=[*work_scope.ROLES, "all"], help="이번 실행의 담당 역할. 여러 번 지정 가능, all은 전체 담당")
    start.add_argument("--regression", action="store_true", help="구현 전 기준 실행과 QA 재검사를 같은 조건으로 대조")
    start.add_argument("--task", required=True)
    start.add_argument("--topic", help="정책 원본 키")
    start.add_argument("--project", help="작업 프로젝트의 워크스페이스 상대 경로")
    start.add_argument("--worktree", action="store_true", help="대상 저장소 HEAD에서 별도 브랜치와 작업 트리 생성")
    start.add_argument("--qa-resource", help="같은 워크스페이스에서 순차 검증할 공용 QA 환경 이름")
    start.add_argument("--publish-issue", action="store_true", help="이슈 초안 다음에 GitHub 게시 실행")
    start.add_argument("--issue-url", help="정책 변경을 기록할 기존 작업 이슈 URL")
    start.add_argument("--issue-project", help="이슈 대상 프로젝트의 워크스페이스 상대 경로")
    for op in ("status", "watch", "journal"):
        sub = actions.add_parser(op)
        sub.add_argument("id", nargs="?")
        if op == "journal":
            sub.add_argument("--save", action="store_true", help="실행 문서를 재생성하고 경로 출력")
        if op == "watch":
            sub.add_argument("--worker", help="이 워커 ID의 실행 기록만 관찰")
            sub.add_argument("--follow", action="store_true", help="새 단계와 다음 실행도 중단할 때까지 관찰")
    shown = actions.add_parser("question-shown", help="호스트가 실제 사용자 질문을 표시한 뒤 전달 사실을 기록")
    shown.add_argument("id")
    shown.add_argument("--request-id", required=True)
    resume = actions.add_parser("resume")
    resume.add_argument("id")
    resume.add_argument("--role", action="append", choices=[*work_scope.ROLES, "all"], help="담당 범위 질문에 대한 이번 실행의 선택")
    resume.add_argument("--adopt-screen", action="append", metavar="ID@VERSION", help="수정 시안 재검토에 명시적으로 채택할 팀 화면 판")
    resume.add_argument("--answer", required=True, help="결정 내용 또는 실패·중단 뒤 확인한 재시도 근거")
    resume.add_argument("--request-id", help="답변 대상 질문 ID 검증")
    resume.add_argument("--revise", action="store_true", help="화면 시안 수정 요청 후 새 판으로 재검토")
    resume.add_argument("--approve", action="store_true", help="사용자가 확정한 결정을 해당 실행에 적용")
    resume.add_argument("--policy-change", action="store_true", help="이번 구현 결정을 정책 원본에 먼저 반영")
    resume.add_argument("--issue-url", help="정책 변경을 기록할 기존 작업 이슈 URL")
    resume.add_argument("--topic", help="재개할 정책 원본 키")
    resume.add_argument("--retry-unconfirmed", action="store_true", help="이전 게시가 미생성임을 확인한 뒤 재시도")
    cancel = actions.add_parser("cancel", help="대기·중단한 실행 종료")
    cancel.add_argument("id")
    cancel.add_argument("--reason", required=True)
    actions.add_parser("notify").add_argument("setting", choices=["on", "off", "status"])


def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2), flush=True)


def database(root):
    if not profiles.current():
        workspace.prepare_local_state(root)
    directory = workspace.runtime_dir(root)
    if profiles.current():
        profiles.directory(directory, "Execution data for the pinned registered workspace.")
    if directory.is_symlink():
        raise ValueError(f"실행 기록 경로를 확인하세요: {directory}")
    directory.mkdir(parents=True, exist_ok=True)
    dbpath = directory / "workflows.sqlite3"
    if dbpath.is_symlink():
        raise ValueError(f"실행 기록 파일이 심볼릭 링크입니다: {dbpath}")
    db = sqlite3.connect(str(dbpath), timeout=10)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS team_design_events (seq INTEGER PRIMARY KEY,run TEXT,revision TEXT,status TEXT,data TEXT);
        CREATE TABLE IF NOT EXISTS design_followups(run TEXT, revision TEXT, target TEXT, issue TEXT, scope TEXT,
            observation TEXT, closed TEXT, PRIMARY KEY(run,revision,target));
        CREATE INDEX IF NOT EXISTS team_design_run ON team_design_events(run,revision,seq);
        CREATE TABLE IF NOT EXISTS ui_reviews (run TEXT, version TEXT, revision TEXT, path TEXT, status TEXT,
            PRIMARY KEY(run,version));
        CREATE TABLE IF NOT EXISTS ui_validations (run TEXT, version TEXT, report TEXT NOT NULL, PRIMARY KEY(run,version));
        CREATE TABLE IF NOT EXISTS orca_checks (run TEXT PRIMARY KEY, baseline TEXT, verified TEXT);
        CREATE TABLE IF NOT EXISTS reports (id TEXT PRIMARY KEY, run TEXT NOT NULL, step TEXT NOT NULL, status TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS reports_run ON reports(run);
        CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, run TEXT, message TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS lessons (
            id TEXT PRIMARY KEY, project TEXT NOT NULL, run TEXT NOT NULL, worker TEXT NOT NULL,
            symptom TEXT NOT NULL, data TEXT NOT NULL, status TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS feedback (id TEXT PRIMARY KEY, project TEXT NOT NULL, run TEXT NOT NULL,
            role TEXT NOT NULL, source TEXT NOT NULL, worker TEXT NOT NULL, note TEXT NOT NULL, dismissed INTEGER NOT NULL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS feedback_project ON feedback(project,role);
        CREATE INDEX IF NOT EXISTS feedback_run ON feedback(run);
        CREATE TABLE IF NOT EXISTS lesson_occurrences (lesson TEXT NOT NULL, run TEXT NOT NULL, worker TEXT NOT NULL,
            evidence TEXT NOT NULL, feedback TEXT NOT NULL, PRIMARY KEY(lesson,run,worker,evidence,feedback));
        CREATE TABLE IF NOT EXISTS lesson_checks (lesson TEXT, run TEXT, worker TEXT, role TEXT, outcome TEXT,
            evidence TEXT, PRIMARY KEY(lesson,run,worker));
        CREATE TABLE IF NOT EXISTS orca_lesson_handoffs (run TEXT, worker TEXT, project TEXT, ids TEXT,
            PRIMARY KEY(run,worker));
        CREATE INDEX IF NOT EXISTS lesson_checks_run ON lesson_checks(run);
        CREATE INDEX IF NOT EXISTS occurrence_run ON lesson_occurrences(run);
        CREATE INDEX IF NOT EXISTS occurrence_feedback ON lesson_occurrences(feedback);
        CREATE INDEX IF NOT EXISTS lessons_project ON lessons(project,status);
        CREATE TABLE IF NOT EXISTS issue_links (
            origin TEXT NOT NULL, relation TEXT NOT NULL, target TEXT NOT NULL,
            PRIMARY KEY(origin,relation,target));
        CREATE TABLE IF NOT EXISTS design_approvals (
            run TEXT NOT NULL, revision TEXT NOT NULL, project TEXT NOT NULL,
            author TEXT NOT NULL, approved_at TEXT NOT NULL, PRIMARY KEY(run, revision));
        CREATE TABLE IF NOT EXISTS run_issues (
            run TEXT PRIMARY KEY, repository TEXT NOT NULL COLLATE NOCASE, number INTEGER NOT NULL,
            source TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS health_findings (
            id TEXT PRIMARY KEY, path TEXT NOT NULL, data TEXT NOT NULL, active INTEGER NOT NULL,
            seen TEXT NOT NULL, decision TEXT NOT NULL DEFAULT 'open');
        CREATE TABLE IF NOT EXISTS prompt_sizes (
            worker TEXT PRIMARY KEY, run TEXT NOT NULL, step TEXT NOT NULL, prompt_bytes INTEGER NOT NULL,
            prior_bytes INTEGER NOT NULL, history_bytes INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS preferences (key TEXT PRIMARY KEY, value TEXT);
    """)
    return db


def load(db, run_id):
    row = db.execute("SELECT data FROM runs WHERE id=?", (run_id,)).fetchone()
    if row is None:
        raise ValueError(f"실행 ID를 찾을 수 없습니다: {run_id}")
    return reports.unpack(db, json.loads(row[0]))


def notifications(db):
    row = db.execute("SELECT value FROM preferences WHERE key='notify'").fetchone()
    return row is not None and row[0] == "on"


def desktop_notice(message):
    script = ('on run argv\n'
              'display notification (item 1 of argv) with title "Blue Harness"\nend run')
    try:
        subprocess.run(["osascript", "-e", script, message], capture_output=True, timeout=4, check=True)
    except (OSError, subprocess.SubprocessError) as error:
        print(f"macOS 알림 전송 실패: {error}", file=sys.stderr)


def store_run_issue(db, run_id, url, source):
    endpoint = issues.linked_issue(url)
    _, owner, repo, _, number = endpoint.split("/")
    repository = owner + "/" + repo
    db.execute("""INSERT INTO run_issues(run,repository,number,source) VALUES(?,?,?,?)
                  ON CONFLICT(run) DO UPDATE SET repository=excluded.repository, number=excluded.number,
                  source=excluded.source WHERE run_issues.source='published' AND excluded.source='assigned'""",
               (run_id, repository, int(number), source))
    if source == "assigned" and not db.execute(
            "SELECT 1 FROM run_issues WHERE run=? AND repository=? AND number=?",
            (run_id, repository, int(number))).fetchone():
        raise ValueError("진행 중인 작업 이슈가 다릅니다.")


def record_receipt(db, root, run_id, source, key, note, published=None):
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS event_receipts (run TEXT, receipt TEXT, PRIMARY KEY(run, receipt))")
        inserted = db.execute("INSERT OR IGNORE INTO event_receipts VALUES (?,?)", (run_id, key))
        if published:
            store_run_issue(db, run_id, published["url"], "published")
        if inserted.rowcount:
            line = activity.line_for(run_id, source, note)
            db.execute("INSERT INTO events(run,message) VALUES(?,?)", (run_id, line))
    activity.refresh_document(db, root, run_id)


def record(db, root, run, message, worker_result=False):
    import task_folders
    if profiles.current():
        scope = json.loads(os.environ[profiles.SCOPE_ENV])
        if "profile_scope" in run and run["profile_scope"] != scope:
            raise ValueError("Run scope changed.")
        run["profile_scope"] = scope
    run["task_folder"] = str(task_folders.directory(workspace.runtime_dir(root), run["id"]))
    current = run.get("current") or {}
    if run.get("approval") and run["state"] == "waiting" and not run.get("request_id"):
        run["request_id"] = uuid4().hex
    if worker_result and current.get("worker"):
        worker = dict(kind="cli", worker=current["worker"], role=current["agent"], step=current["step"],
                      runtime=current["runtime"], skill=current["skill"], parent=run["id"])
        message = workers.message(worker, message, run.get("reason") or "")
    line = activity.line_for(run["id"], run["workflow"], message)
    new_approval = False
    with db:
        if run["state"] in {"completed", "cancelled"}:
            doc = knowledge.retrospective(db, run["id"])
            if doc:
                run["retrospective"] = doc
        if run.get("work_issue"):
            store_run_issue(db, run["id"], run["work_issue"], "assigned")
        elif run.get("issue"):
            store_run_issue(db, run["id"], run["issue"]["url"], "published")
        if run.get("ui_preview"):
            review = run["ui_preview"]
            if review.get("validation") and worker_result and current.get("step") == "ui-design-review":
                db.execute("INSERT OR REPLACE INTO ui_validations VALUES(?,?,?)",
                           (run["id"], review["version"], json.dumps({"document": reports.pack_validation(db, run["id"], review["validation"])})))
            db.execute("""INSERT INTO ui_reviews(run,version,revision,path,status) VALUES(?,?,?,?,?)
                       ON CONFLICT(run,version) DO UPDATE SET status=excluded.status""",
                       (run["id"], review["version"], review["revision"],
                        str(Path(review["path"]).relative_to(workspace.runtime_dir(root) / "ui-reviews")), review["status"]))
            if review["status"] == "승인":
                new_approval = design_master.register(db, run["id"], review["revision"], run["project"])
        db.execute("INSERT OR REPLACE INTO runs(id,data) VALUES(?,?)",
                   (run["id"], json.dumps(reports.pack(db, run), ensure_ascii=False)))
        db.execute("INSERT INTO events(run,message) VALUES(?,?)", (run["id"], line))
    if new_approval:
        projection = design_master.queue_projection(root)
        print(f"로컬 전체 시안 · {projection}", file=sys.stderr)
    activity.refresh_document(db, root, run["id"])
    print(activity.readable(line), file=sys.stderr, flush=True)
    if sys.platform == "darwin" and notifications(db):
        desktop_notice(activity.readable(line) if message.startswith(workers.PREFIX) else message)


@contextmanager
def lock(root, key, *, shared=False, wait=False):
    runtime = workspace.runtime_dir(root)
    with ExitStack() as opened:
        with runtime_layout.layout_guard(runtime):
            file = opened.enter_context(runtime_layout.lock_path(runtime, key).open("a"))
            try:
                mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
                fcntl.flock(file, mode if wait else mode | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("이미 해당 실행 또는 프로젝트에서 워크플로우를 실행 중입니다.")
        yield file


@contextmanager
def run_guard(root, run_id):
    # Keep ownership while the dispatched serial CLI is alive, even if the coordinator dies.
    with lock(root, "run:" + run_id) as guard:
        token = RUN_GUARD.set(guard.fileno())
        try:
            yield
        finally:
            RUN_GUARD.reset(token)


def observed(db, root, run_id):
    run = load(db, run_id)
    if run["state"] in {"ready", "running"}:
        try:
            with lock(root, "run:" + run_id):
                run = load(db, run_id)
                if run["state"] in {"ready", "running"}:
                    run.update(state="interrupted", reason="조정자가 종료됐습니다. 작업 트리와 남은 프로세스를 확인한 뒤 재개하세요.")
        except ValueError:
            pass  # The coordinator still holds this run.
    run["resume_requires_approval"] = activity.needs_approval(run)
    return run


def check_local_worker():
    if os.environ.get("BLUE_HARNESS_CHILD") == "1":
        raise ValueError("위임받은 단계는 직접 수행하세요. 하위 실행기를 중복 시작할 수 없습니다.")


def provider(root, owner, role, host, is_policy, settings):
    cfg = owner if (owner / ".blue-harness.json").exists() else root
    if is_policy and (root / ".blue-harness.json").exists():
        cfg = root
    primary, agents = settings(cfg)
    fallback = (agents.get("developer") or agents.get("implementer")) if role in (*work_scope.ROLES, "developer") else None
    return agents.get(role) or fallback or host or primary


def summary(run, root):
    result = {k: run.get(k) for k in ("id", "workflow", "state", "current", "directory", "reason")}
    result["approval"] = activity.needs_approval(run)
    path = activity.document_path(workspace.runtime_dir(root), run["id"])
    if path.is_file():
        result["journal_path"] = str(path)
    if run.get("retrospective"):
        result["retrospective_path"] = str(reports.file_path(workspace.runtime_dir(root) / "reports", run["retrospective"]))
    for key in ("ui_change", "ui_source", "team_pins", "visual_report", "design_basis"):
        if run.get(key):
            result[key] = run[key]
    if run.get("implementation_roles"):
        result["implementation_roles"] = run["implementation_roles"]
    if run.get("health_notice"):
        result["health_notice"] = run["health_notice"]
    if run["workflow"] == "health-check" and run["history"]:
        result["health_report"] = run["history"][-1].get("summary")
    if run["workflow"] == "issue-triage" and run["history"]:
        result["issue_summary"] = run["history"][-1].get("summary")
    if run.get("pending_policy") is not None:
        result["pending_policy"] = run["pending_policy"]
    if run.get("applied_policies"):
        result["applied_policies"] = run["applied_policies"]
    if run.get("ui_preview"):
        result["ui_preview"] = run["ui_preview"]
    if run.get("issue"):
        result["issue"] = run["issue"]
    candidates = [row["graph_analysis"]["revision"] for row in run.get("history", [])
                  if row.get("graph_analysis", {}).get("status") == "candidate"]
    spec_candidate = (run.get("graph_context") or {}).get("synchronization", {}).get("spec_candidate")
    if spec_candidate:
        candidates.append(spec_candidate)
    if candidates:
        result["knowledge_candidates"] = list(dict.fromkeys(candidates))
    return result


def issue_context(db, root, url, selected=None):
    repo, number = issues.issue_key(url).rsplit("#", 1)
    matches = list(db.execute("""SELECT run FROM run_issues
        WHERE repository=? COLLATE NOCASE AND number=? AND source='assigned' ORDER BY rowid DESC""", (repo, int(number))))
    # Snapshots created before the issue index may still contain an authoritative assignment.
    for key, data in db.execute("SELECT id,data FROM runs WHERE id NOT IN (SELECT run FROM run_issues)"):
        if (json.loads(data).get("work_issue") or "").rstrip("/").casefold() == url.rstrip("/").casefold():
            matches.append((key,))
    active, finished = [], []
    for (key,) in matches:
        if selected and selected != key:
            continue
        if key.startswith("orca:"):
            last = db.execute("SELECT message FROM events WHERE run=? AND instr(message,?)>0 ORDER BY seq DESC LIMIT 1",
                              (key, " | "+activity.COORDINATOR)).fetchone()
            event = json.loads(last[0].partition(" | ")[2][len(activity.COORDINATOR):]) if last else {}
            entry = dict(id=key, coordinator="orca", state=event.get("state", "unknown"), task=event.get("task"),
                         next_action="bind_orca", orca_run=key[5:])
            last_worker = db.execute("SELECT message FROM events WHERE run=? AND instr(message,?)>0 ORDER BY seq DESC LIMIT 1",
                                     (key, " | "+workers.PREFIX)).fetchone()
            if last_worker:
                info = json.loads(last_worker[0].partition(" | ")[2][len(workers.PREFIX):])
                entry["current"] = {k:info[k] for k in ("step","worker","state","detail","location") if k in info}
        else:
            run = observed(db, root, key)
            entry = summary(run, root)
            stage = run.get("current") or {}
            history = run["history"]
            last = next((h for h in reversed(history) if h.get("worker")), {})
            entry.update(coordinator="blue-harness", project=run["project"], task=run["task"].splitlines()[0][:200] if run["task"] else "",
                         last_result={k:last[k] for k in ("step","status","document") if k in last},
                         stage=stage.get("step"), location=run.get("checkpoint_location"), requested_roles=run.get("requested_roles", []))
            state = run["state"]
            if activity.approval_prompt(run):
                entry.update(next_action="answer_question", approval_request=activity.approval_prompt(run),
                             request_id=run.get("request_id"))
                if run.get("question_shown") == "terminal":
                    try:
                        with lock(root, "run:" + key):
                            pass
                    except ValueError:
                        entry["next_action"] = "answer_in_terminal"
                if stage.get("step") == "ui-approval" and run.get("ui_preview"):
                    entry["preview_url"] = Path(run["ui_preview"]["path"]).as_uri()
            elif state == "interrupted" or (state == "failed" and run.get("reason") == "실행 중단"):
                entry["next_action"] = "resume_checkpoint"
            else:
                entry["next_action"] = "watch" if state in {"running","ready"} else "resolve_blocker"
        path = activity.document_path(workspace.runtime_dir(root), key)
        if path.is_file():
            entry["journal_path"] = str(path)
        if entry["state"] in {"completed","cancelled"}:
            entry["next_action"] = "view_history"
            finished.append(entry)
        else:
            active.append(entry)
    if selected and not (active or finished):
        raise ValueError("이 실행은 해당 GitHub 이슈의 담당 실행이 아닙니다.")
    return dict(issue=repo+"#"+number, active=active, completed=finished,
                next_action="choose_run" if len(active)>1 else active[0]["next_action"] if active else "new_run")


def watch(db, root, run_id, worker=None):
    if run_id is None:
        row = db.execute("SELECT events.run FROM events JOIN runs ON runs.id=events.run ORDER BY events.seq DESC LIMIT 1").fetchone()
        if row is None:
            raise ValueError("관찰할 실행이 없습니다.")
        run_id = row[0]
    load(db, run_id)
    cursor = 0
    while True:
        # Read state before events so a terminal transition cannot hide its final event.
        state = observed(db, root, run_id)["state"]
        for cursor, message in db.execute("SELECT seq,message FROM events WHERE run=? AND seq>? ORDER BY seq",
                                          (run_id, cursor)):
            if activity.from_worker(message, worker):
                print(activity.readable(message), flush=True)
        if state in {"completed", "waiting", "failed", "cancelled", "interrupted"}:
            if state == "interrupted":
                print("조정자 종료 감지. workflow status로 재개 조건을 확인하세요.", flush=True)
            return
        time.sleep(0.5)


def read_result(text):
    value = text.strip()
    if value.startswith("```") and value.endswith("```"):
        value = value.partition("\n")[2][:-3].strip()
    result = json.loads(value)
    if (not isinstance(result, dict) or not isinstance(result.get("status"), str) or result["status"] not in STATES
            or not isinstance(result.get("summary"), str) or not result["summary"].strip()):
        raise ValueError("단계 결과에는 지원하는 status 및 비어 있지 않은 summary가 필요합니다.")
    return result


def destination(root, run):
    if run["workflow"] in ("policy-change", "decision-resolution"):
        if not run["topic"]:
            raise ValueError("정책 작업은 init으로 확인한 키를 --topic에 지정하세요.")
        entry = workspace.target(root, run["topic"])
        return Path(entry["project"]), entry
    owner = workspace.local_path(root, run["project"], directory=True)
    profiles.check_target(owner)
    return owner, {}


def checkout(root, run, owner):
    if not run["isolate"]:
        return owner
    repo = subprocess.check_output(["git", "rev-parse", "--show-toplevel"], cwd=owner, text=True).strip()
    tree_id = run["id"]
    if run.get("policy_return"):
        original = workspace.local_path(root, run["project"], directory=True)
        original_repo = workers.git(original, "rev-parse", "--show-toplevel")
        if repo != original_repo:
            tree_id += "-policy-" + hashlib.sha256(repo.encode()).hexdigest()[:10]
    path = workspace.runtime_dir(root) / "worktrees" / tree_id
    branch = "blue/" + tree_id
    relative = owner.relative_to(Path(repo))
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "worktree", "add", "-b", branch, str(path), "HEAD"], cwd=owner,
                       stdout=sys.stderr, check=True)
    actual = subprocess.check_output(["git", "branch", "--show-current"], cwd=path, text=True).strip()
    if actual != branch or not (path / relative).is_dir():
        raise ValueError(f"기존 작업 트리와 브랜치를 확인하세요: {path}")
    return path / relative


def execute_step(db, root, run, step, invoke, settings, locks, held):
    role = step["agent"]
    routing = role == "router" and run["workflow"] == "auto"
    owner, policy = destination(root, run)
    folder = owner if routing else checkout(root, run, owner)
    if not routing and folder not in held:
        locks.enter_context(lock(root, "project:" + str(folder)))
        held.add(folder)
    if policy:
        policy = dict(policy, source=str(folder / Path(policy["source"]).relative_to(owner)), project=str(folder))
        if not Path(policy["source"]).is_file():
            raise ValueError("작업 트리에서 등록된 정책 원본을 찾을 수 없습니다.")
    runtime = run.get("ui_runtime") if role == "ui-ux" else None
    runtime = runtime or provider(root, owner, role, run["host"], bool(policy), settings)
    skill = step.get("skill")
    run.update(state="running", directory=str(folder), current=dict(step=step["id"], agent=role, skill=skill, runtime=runtime))
    role_text = (PLUGIN / "agents" / (role + ".md")).read_text(encoding="utf-8")
    if role in work_scope.ROLES:
        role_text += "\n" + (PLUGIN / "agents/developer.md").read_text(encoding="utf-8")
    skill_text = (PLUGIN / "skills" / skill / "SKILL.md").read_text(encoding="utf-8") if skill else ""
    profile = workspace.profile(root, owner)
    context = dict(task=run["task"], step=step["task"], project=handoff.profile(profile, role), topic=run["topic"],
                   policy=policy, workspace=str(root), working_directory=str(folder), prior=handoff.prior(run["history"], step["id"], role))
    impact = None
    if profiles.current() and not routing and (role in impact_contract.ANALYSIS_ROLES or run.get("graph_context")):
        if "graph_context" not in run:
            run["graph_context"] = graph_knowledge.context(run["task"], run["id"])
        impact = impact_contract.prepare(run["graph_context"], run.get("knowledge_impact"), role, step["id"])
        if impact:
            context["impact_contract"] = impact
            # Full context is needed for the initial investigation and actual design. Other stages reuse the plan.
            if impact["mode"] in {"assess", "design"}:
                context["graph_context"] = run["graph_context"]
            else:
                context["graph_reference"] = impact["source"]
    if run.get("task_folder"):
        context["task_folder"] = run["task_folder"]
        context["task_artifacts"] = str(Path(run["task_folder"]) / "artifacts")
    if run.get("continuation") and run["continuation"]["step"] == step["id"]:
        context["continuation"] = run["continuation"]
    if run.get("implementation_roles"):
        context["assigned_roles"] = run["implementation_roles"]
    if step.get("role_scope"):
        if run.get("work_issue"):
            run["issue_scope"] = work_scope.issue_scope(owner, run["work_issue"])
            context["issue_scope"] = run["issue_scope"]
        context["requested_roles"] = run.get("requested_roles", [])
        context["scope_priority"] = "이번 명시적 요청이 우선. 개인/팀 지침과 대상 라벨을 대조하고 본문에 언급된 타인 담당은 제외한다."
    if run["history"]:
        context["evidence_lookup"] = dict(cli=str(PLUGIN / "scripts/blue.py"), workspace=str(root),
                                          run=run["id"], entries=len(run["history"]))
    if (role in {*work_scope.ROLES, "developer", "reviewer", "qa"} and len(run["task"]) > 2500
            and any(row.get("handoff", {}).get("constraints") for row in context["prior"])):
        context["task"] = run["task"][:600] + "…"
        context["task_lookup"] = {"entry": 0, "field": "task"}
    if run.get("ui_policy"):
        context["ui_review_policy"] = run["ui_policy"]
        if step.get("role_scope"):
            context["ui_classification"] = ui_policy.GUIDANCE
            mappings = ui_policy.settings(root,owner)["mappings"]
            if mappings:
                context["mapped_screens"] = [{k:m[k] for k in ("screen_id","code","design")} for m in mappings]
        if run.get("ui_change"):
            context["ui_change"] = run["ui_change"]
        if run.get("ui_source"):
            context["ui_source"] = run["ui_source"]
        if run.get("ui_flow"):
            context["ui_flow"] = run["ui_flow"]
        if run.get("team_pins"):
            context["team_design_versions"] = run["team_pins"]
            context["team_design_index"] = str(workspace.runtime_dir(root) / "design-master/index.json")
            context["team_design_lookup"] = "screens[ID].history에서 지정한 version의 상태와 자산을 사용한다."
        if run.get("design_basis"):
            context["design_basis"] = run["design_basis"]
            context["design_basis_check"] = "승인판이 현재 소스·요청 범위와 맞는지 확인한다. 달라졌으면 decision으로 새 시안 검토를 요청한다."
    if run.get("ui_change", {}).get("level") == "visual" and role in {*work_scope.ROLES,"developer","qa","reviewer"}:
        import visual_evidence
        context["capture_helper"] = str(PLUGIN / "scripts/ui_capture.py")
        context["visual_evidence"] = dict(directory=str(visual_evidence.evidence_dir(root,run["id"])),
                                           instructions=visual_evidence.PROMPT)
        context["visual_evidence_directory"] = context["visual_evidence"]["directory"]
    if role in {"ui-ux", "ui-ux-reviewer"} or run.get("approved_ui"):
        guide = style_guide.context(root, owner)
        context["style_guide"] = guide if role in {"ui-ux", "ui-ux-reviewer"} else {
            k: guide[k] for k in ("project", "path", "revision")}
    if step["id"] == "ui-design-review":
        ui_review.verify(run["ui_preview"], folder)
        preview = run["ui_preview"]
        previous_validation = ui_review.prior_validation(db, run["id"], preview["version"])
        context["ui_preview"] = {k: v for k, v in preview.items() if k not in {"state_index", "validation"}}
        context["review_scope"] = ui_review.review_scope(preview, guide, previous_validation)
    if role == "harness-auditor":
        health.check(db, root, owner, full=True)
        context["health"] = health.report(db)
    worker_directory = folder
    if role == "ui-ux":
        worker_directory = workspace.runtime_dir(root) / "ui-reviews" / run["id"] / uuid4().hex[:12]
        if worker_directory.resolve() != worker_directory:
            raise ValueError("화면 시안 폴더 경로를 확인하세요.")
        worker_directory.mkdir(parents=True)
        context.update(working_directory=str(worker_directory), source_directory=str(folder),
                       capture_helper=str(PLUGIN / "scripts/ui_capture.py"))
        if step["id"] == "ui-sync":
            ui_review.stage_targets(root, run["approved_ui"], worker_directory)
        else:
            if run.get("ui_preview"):
                previous_preview = run["ui_preview"]
                context["previous_preview"] = {k: previous_preview[k] for k in ("path", "revision", "states")}
                context["previous_preview"]["findings"] = previous_preview.get("validation", {}).get("findings", [])
            context["ownership_file"] = str(workspace.state_dir(root) / "ownership.json")
            context["design_candidates"] = ui_review.design_candidates(root)
    if step["id"] == "ui-preview":
        import ui_pen_canvas
        run["ui_draft"] = str(worker_directory)
        cfg = ui_policy.settings(root, owner)
        context["design_tool"] = cfg["design_tool"]
        if cfg["design_tool"] == "figma" and cfg.get("figma_file"):
            context["figma_template"] = str(PLUGIN / "templates/figma-section.js")
            context["figma_target"] = ui_figma.assignment(cfg, run.get("work_issue"), run["id"])
        context["pen_parallel_available"] = cfg["design_tool"] == "pen" and cfg.get("pen_parallel", True) and ui_pen_canvas.available()
    if run.get("approved_ui"):
        ui_review.verify_board(run["approved_ui"])
        approved = run["approved_ui"]
        context["approved_ui"] = approved if step["id"] == "ui-sync" else {
            k: approved[k] for k in ("path", "version", "revision", "states", "reviewer") if k in approved}
        if step["id"] != "ui-sync" and approved.get("validation"):
            context["approved_ui"]["validation"] = {"guide_revision": approved["validation"]["guide_revision"]}
    context.update(knowledge.context(db, owner.relative_to(root).as_posix(), role, run["task"], context["prior"], run["id"]))
    if run.get("implementation_plan") and run["workflow"] in {"implementation", "bug-fix"}:
        context["implementation_plan"] = run["implementation_plan"]
    if run.get("applied_policies"):
        context["applied_policies"] = run["applied_policies"]
    if role == "qa" and run.get("qa_resource"):
        context["qa_resource"] = run["qa_resource"]
    if run.get("work_issue"):
        context["work_issue"] = run["work_issue"]
    target = owner
    if step["id"] == "issue-draft":
        target = issue_project(root, run, owner)
        fmt = issues.issue_format(target)
        if run["flags"].get("publish_issue") or (workspace.state_dir(target) / "issues.json").is_file():
            context["issue_format"] = fmt
            context["issue_project"] = str(target)
            context["issue_conventions"] = workspace.profile(root, target).get("conventions", {})
    project_rules = rules.resolve(target, role, skill, run["workflow"], step["id"])
    if project_rules:
        context["project_rules"] = project_rules
    instructions = (PLUGIN / "AGENTS.md").read_text(encoding="utf-8")
    output = ('JSON 객체 한 개만 반환한다. status는 ok, blocked, decision, rework, already_implemented 중 하나다. '
              'summary에 근거 파일, 실행한 검사와 결과, 후속 단계에 필요한 사실을 기록한다. '
              '기존 계약으로 답이 정해진 결함은 rework로, 정책·권한·인수 기준을 사람이 선택해야 하면 decision으로 보고한다. '
              'blocked는 환경·설계·수동 검사 차단, decision은 사용자 결정, rework는 실제 수정이 필요한 검토 결과다. '
              'blocked, decision, rework 결과에는 원인과 남은 조치를 한 문장으로 적은 reason을 포함한다. '
              'decision 또는 선택지 정리 단계에서는 question에 사용자에게 할 질문을, 실제 선택지가 있으면 options 문자열 배열에 넣는다. '
              'already_implemented는 구현 전 점검에서만 쓴다.')
    if step["id"] == "ui-flow":
        output += " 이 단계는 화면을 렌더링하지 않는다. 사용자 과업과 진입→행동→결과를 handoff.constraints, 확인할 과업을 handoff.checks에 기록한다. 제품 선택이 남으면 decision과 대안을 반환한다."
    if step["id"] == "ui-sync":
        output += " 파일이 이미 승인 시안과 완전히 일치하면 unchanged_evidence에 실제 파일을 대조한 근거를 기록한다."
    if step["id"] == "implementation-plan":
        output += ' ok이면 plan에 순서대로 {"task":"구현 단위","verify":"완료 확인 방법"} 객체 배열을 넣는다.'
    output += knowledge.PROMPT
    if context.get("graph_context") and role in graph_knowledge.ANALYSIS_ROLES:
        output += "\n" + graph_knowledge.ANALYSIS_PROMPT
    if impact:
        output += "\n" + impact_contract.prompt(impact)
    output += rules.prompt(project_rules)
    if "issue_format" in context:
        output += ' ok 결과에 fields 객체를 포함한다. issue_format의 모든 {{이름}}에 대응하는 문자열을 작성한다.'
    if step["id"] in handoff.ANALYSIS or routing:
        output += (" 다음 워커에게 필요한 파일·섹션, 적용 조건과 검증 방법을 handoff 객체의 files, constraints, checks "
                   "문자열 배열로 선별한다. 경로에는 관련 이유를 붙인다.")
    if step.get("assess"):
        output += ' ok인 경우 flags 객체에 다음 각 키의 불리언을 포함한다: ' + ', '.join(step["assess"])
    if run["workflow"] in ("implementation", "bug-fix"):
        output += (" 제품 정책 결정이 필요한 경우 status=decision, decision_kind=policy 및 확인된 정책 키를 "
                   "policy_topic에 넣는다. 키를 모르면 생략하고 summary에 필요한 결정을 묻는다. "
                   "승인된 applied_policies가 있으면 그 원본·결정으로 이전 구현과 인수 조건을 다시 대조한다.")
    if role == "qa":
        output += ' ok인 경우 실제 실행한 명령·결과 또는 재현 관찰을 evidence 문자열 배열에 넣는다.'
    if routing:
        output += (' 원인 조사만 요청했거나 실패한 CI를 진단할 때는 investigation을 선택한다. route 값: ' + ', '.join(NAMES + ["inquiry", "clarification"])
                   + '. 정책 워크플로우에는 요청에 대응하는 등록된 topic을 함께 반환한다.')
    comparing = step.get("observation") or (role == "qa" and any("comparison" in h for h in run["history"]))
    before = next((h["comparison"]["before"] for h in run["history"] if h.get("comparison", {}).get("before")), None)
    if comparing:
        output += "\n" + regression.PROMPT
        if before:
            context["baseline_cases"] = before
    prompt = (f"{instructions}\n{role_text}\n{skill_text}\n"
              "현재 단계를 직접 수행하고 다른 실행기를 호출하지 않는다. 원격 게시·병합·배포는 수행하지 않는다. "
              "변경은 지정된 작업 디렉터리에서만 한다. 로컬 이슈·PR 초안은 결과에 포함한다.\n"
              + json.dumps(context, ensure_ascii=False) + "\n" + output)
    writable = role in {*work_scope.ROLES, "developer", "specification", "architect", "policy", "planner", "qa"} and not step.get("readonly")
    worker = dict(kind="cli", worker=uuid4().hex[:12], step=step["id"], role=role,
                  skill=skill, runtime=runtime, parent=run["id"])
    run["current"]["worker"] = worker["worker"]
    with db:
        db.execute("INSERT INTO prompt_sizes VALUES(?,?,?,?,?,?)",
                   (worker["worker"], run["id"], step["id"], len(prompt.encode()),
                    len(json.dumps(context["prior"], ensure_ascii=False).encode()),
                    len(json.dumps(run["history"], ensure_ascii=False).encode())))
    trace = {}
    if run.get("router_worker"):
        trace["routed_by"] = run["router_worker"]
    detour = run.get("policy_return")
    if detour:
        trace["policy_phase"] = str(detour["start"])
        trace["policy_reason"] = detour["decision"]
        trace["policy_topic"] = run["topic"]
        trace["requested_by"] = detour.get("requested_by")
    if role in {*work_scope.ROLES, "developer"} and context.get("applied_policies"):
        trace["delivered"] = context["applied_policies"]
    if run.get("work_issue"):
        trace["issue_url"] = run["work_issue"]
    if run.get("parallel") and step["id"] == "ui-preview":
        trace["routed_by"] = run["parallel"].get("designed_by")
    location = workers.location(folder)
    run["checkpoint_location"] = location
    record(db, root, run, workers.message(worker, "오케스트레이터 배정", step["task"],
                                         location=location, explain=True, **trace))
    observer = dict(root=str(root), run=run["id"], source=run["workflow"], worker=worker)
    if context.get("visual_evidence"):
        observer["visual_evidence"] = True
    if comparing:
        observer["compare_outputs"] = True
    stamp = pull_requests.snapshot(folder) if role in {"reviewer", "qa"} else None
    response = invoke(runtime, worker_directory, prompt, writable=writable or role == "ui-ux", capture=True, observer=observer)
    if response.returncode:
        raise ValueError(f"{runtime} 종료 코드 {response.returncode}. 실제 변경을 확인하고 재개하세요.")
    result = read_result(response.stdout.decode("utf-8"))
    result.pop("comparison", None)
    if comparing and result["status"] in {"ok", "rework"}:
        try:
            tree = stamp or pull_requests.snapshot(folder)
            revision = (tree["base"] + " · " + tree["patch"]) if tree else workers.git(folder, "rev-parse", "HEAD")
            comparison = regression.compare(result.get("comparisons"), response.observations,
                revision or "로컬 작업 트리", before if role == "qa" else None,
                defect=step.get("observation") == "defect", distinct_versions=run["workflow"] == "regression-test")
        except ValueError as exc:
            result.update(status="blocked", reason=str(exc), summary=str(exc))
        else:
            result["comparison"] = comparison
            if role == "qa":
                result["evidence"] = [f"{k} · {v['actual']}" for k, v in comparison["after"].items()]
                if not all(v["passed"] for v in comparison["after"].values()):
                    result.update(status="rework" if step.get("retry") else "blocked",
                                  summary="동일 조건 재검사에서 기대 동작을 충족하지 못했습니다.")
    if step.get("role_scope") and result["status"] == "ok":
        roles, question = work_scope.resolve(run, result)
        if question:
            run["scope_question"] = True
            result.update(status="decision", summary=question, question=question, reason=question)
        else:
            run.pop("scope_question", None)
            run["implementation_roles"] = roles
            if (roles != ["backend"] and run.get("ui_policy") and isinstance(result.get("flags"), dict)
                    and (result.get("ui_change") or run["ui_policy"].get("minimum"))):
                result["flags"]["ui_review"] = True
            if roles == ["backend"] and isinstance(result.get("flags"), dict):
                result["flags"]["ui_review"] = False
            if roles and "backend" not in roles and isinstance(result.get("flags"), dict):
                if result["flags"].get("implementation_design"):
                    result["flags"]["implementation_plan"] = True
                result["flags"]["implementation_design"] = False
            if run.get("ui_policy") and result.get("flags", {}).get("ui_review"):
                item = ui_policy.classify(result.get("ui_change"), run["ui_policy"])
                floor = run["ui_policy"].get("minimum", "visual")
                if ui_policy.LEVELS.index(floor) > ui_policy.LEVELS.index(item["level"]):
                    item["level"] = floor
                try:
                    source = ui_source.inspect(root, owner, folder, db, item["screens"], item.get("files", []))
                except ValueError as exc:
                    return dict(status="blocked", summary=str(exc))
                run["ui_source"] = source
                if source["pending_design"]:
                    result["regression_check"] = True
                if item["level"] == "visual":
                    import visual_evidence
                    item["files"] = result["ui_change"].get("files", [])
                    run["visual_baseline"] = visual_evidence.baseline(folder, item["files"])
                run["ui_change"] = item
    if step["id"] == "ui-flow" and result["status"] == "ok":
        flow = handoff.selection(result.get("handoff"))
        if not flow.get("constraints") or not flow.get("checks"):
            raise ValueError("신규 화면의 진입·주 행동·종료 경로와 확인할 과업을 인계하세요.")
        run["ui_flow"] = dict(summary=result["summary"], **flow)
    if role == "qa" and run.get("ui_change", {}).get("level") == "visual" and result["status"] == "ok":
        import visual_evidence
        try:
            run["visual_report"] = visual_evidence.publish(root, run, folder, visual_evidence.evidence_dir(root, run["id"]))
            visual_evidence.archive(root, db, run, run["visual_report"])
            result["evidence"] = [*result.get("evidence", []), run["visual_report"]["path"]]
        except (OSError, ValueError) as exc:
            result.update(status="blocked", summary=str(exc), reason=str(exc))
    if step["id"] == "ui-preview" and result["status"] == "ok":
        result.pop("pen_canvas", None)
        figma = context.get("figma_target")
        if figma and not result.get("figma_flows"):
            raise ValueError("등록된 Figma 파일에서 담당 프레임을 준비하고 figma_flows를 반환하세요.")
        if result.get("figma_flows") and not figma:
            raise ValueError("먼저 해당 서비스의 ui_review.figma_file을 등록하세요.")
        if figma or result.get("pen_flows"):
            if not figma and not context["pen_parallel_available"]:
                raise ValueError("Pen 병렬 편집기를 사용할 수 없습니다. 이 시안은 HTML 경로로 준비하세요.")
            editor = "figma" if figma else "pen"
            runtimes = cfg.get(editor + "_runtimes", [])
            if run.get("ui_runtime"):
                runtimes = [runtime] * (len(runtimes) or 3)

            def pen_event(child, state, detail):
                record(db, root, run, workers.message(child, state, detail, location=location,
                                                      routed_by=worker["worker"]))

            try:
                outcome = ui_pen_parallel.design(worker_directory, context, result[editor + "_flows"], invoke,
                                                 runtime, runtimes, observer, pen_event, project_rules)
            except (ValueError, OSError) as exc:
                outcome = dict(status="blocked", summary=str(exc), reason=str(exc))
            if outcome["status"] != "ok":
                return outcome
            result[editor + "_canvas"] = outcome[editor + "_canvas"]
        review = ui_review.render(worker_directory, folder, run.get("work_issue", ""),
                                  require_platforms=step.get("platform_review", False),
                                  require_all_surfaces=step.get("all_surface_review", False),
                                  surface_mode=run.get("ui_policy", {}).get("surface_mode"))
        ui_source.check_board(run.get("ui_source", {}), workspace.read_object(worker_directory / "screens.json"))
        review.update(design_targets=ui_review.design_targets(root, worker_directory),
                      guide_revision=context["style_guide"]["revision"], version=worker_directory.name, status="검증 대기")
        review["review_level"] = run.get("ui_change", {}).get("level", "feature")
        mappings = ui_policy.settings(root, owner)["mappings"]
        ids = {v.get("screen_id") for v in review["state_index"].values()}
        for m in mappings:
            if m["screen_id"] in ids and (root / m["design"]).is_file():
                name = m["design"]
                review["design_targets"][name] = ui_review.digest(ui_review.local_file(root,name).read_bytes())
        if run.get("ui_policy", {}).get("team_scope") and review["design_targets"]:
            manifest = workspace.read_object(worker_directory / "screens.json")
            targets = review["design_targets"]
            review["team_targets"] = targets
            scope = team_design.scope(root, targets, manifest.get("design_scope"), run["task"][:180])
            review["design_scope"] = scope
            review["design_targets"] = {k:v for k,v in targets.items() if scope[k]["present"]}
        if result.get("pen_canvas"):
            review["pen_canvas"] = result["pen_canvas"]
        result["ui_preview"] = review
    if step["id"] == "ui-design-review" and result["status"] in ("ok", "rework"):
        result["validation"] = ui_review.validation(result, preview, guide, root, previous_validation)
    if step["id"] == "ui-sync" and result["status"] == "ok":
        targets = run["approved_ui"]["design_targets"]
        result["sync"] = dict(directory=str(worker_directory), hashes={
            n: ui_review.digest(ui_review.local_file(worker_directory, n).read_bytes()) for n in targets})
        if result["sync"]["hashes"] == targets and not str(result.get("unchanged_evidence") or "").strip():
            raise ValueError("팀 원본에 반영할 변경 또는 이미 일치한다는 검증 근거가 필요합니다.")
    result.pop("snapshot", None)
    if stamp and result["status"] == "ok" and pull_requests.snapshot(folder) == stamp:
        result["snapshot"] = stamp
    try:
        rules.check(project_rules, result)
    except ValueError as error:
        # Preserve completed edits and partial evidence for the worker retrying this stage.
        run["history"].append(dict(step=step["id"], status="incomplete_report", summary=result["summary"],
                                   report=result.get("report"), project_rules=project_rules, reason=str(error)))
        raise
    if impact:
        try:
            plan = impact_contract.apply(impact, result)
            if plan and (impact["mode"] == "assess" or run.get("knowledge_impact")):
                result["knowledge_impact"] = plan
                run["knowledge_impact"] = plan
                for review in plan.get("integration_reviews", []):
                    graph_knowledge.integration_receipt(profiles.current(), review["repository"], review["ref"],
                        review["base"], review["head"], plan["source"].get("result_id"), review)
        except ValueError as error:
            result.update(status="blocked", reason=str(error), summary=str(error))
    with db:
        knowledge.record_checks(db, run["id"], worker["worker"], role, context, result)
    result.pop("project_rules", None)
    if project_rules:
        result["project_rules"] = project_rules
    result.pop("draft", None)
    if "issue_format" in context and result["status"] == "ok":
        result["draft"] = issues.render(context["issue_format"], result.get("fields"))
    return result


def issue_project(root, run, owner):
    target = workspace.local_path(root, run["issue_project"], directory=True) if run.get("issue_project") else owner
    profiles.check_target(target)
    return target


def check_run_targets(root, run):
    if not profiles.current():
        return
    owner = workspace.local_path(root, run["project"], directory=True)
    profiles.check_target(owner)
    issue_project(root, run, owner)
    if run.get("topic"):
        workspace.target(root, run["topic"])
    issues.check_issue_target(run.get("work_issue"))
    if run.get("directory"):
        profiles.check_target(Path(run["directory"]))


ROUTE = dict(id="route", agent="router", task="요청을 분류한다. 질문이면 답을 summary에 반환한다.")


def begin_policy_change(root, run, topic, decision):
    if not isinstance(topic, str) or not topic.strip():
        raise ValueError("정책 변경에는 등록된 원본 키가 필요합니다. --topic으로 지정하세요.")
    workspace.target(root, topic)
    parent = {k: run[k] for k in ("workflow", "task", "steps", "cursor", "topic", "flags", "reworks")}
    implementation = next(i for i, step in enumerate(parent["steps"]) if step["id"] == "implement")
    revisit = next((i for i, step in enumerate(parent["steps"]) if step["id"] in
                    {"implementation-design", "ui-preview", "implementation-plan"} and parent["flags"].get(step.get("when"))), implementation)
    parent["cursor"] = min(parent["cursor"], revisit)
    run.pop("approved_ui", None)
    parallel_work.discard(root, run)
    parent["flags"]["implemented"] = False
    parent.update(decision=decision, start=len(run["history"]), requested_by=(run.get("current") or {}).get("worker"))
    policy_steps = [s for s in steps("policy-change") if s["id"] not in {"issue-draft", "issue-publish"}]
    policy_steps.append(dict(id="policy-handoff", action="return-to-implementation"))
    run.update(policy_return=parent, pending_policy=None, workflow="policy-change", steps=policy_steps,
               topic=topic, cursor=0, flags={}, reworks=0, task=decision)


def finish_policy_change(db, root, run):
    parent = run["policy_return"]
    owner, policy = destination(root, run)
    folder = Path(run["directory"])
    source = Path(policy["source"]).relative_to(owner)
    results = run["history"][parent["start"]:]
    edit = next(s for s in reversed(results) if s["step"] == "policy" and s["status"] == "ok")
    record_entry = dict(topic=run["topic"], decision=parent["decision"], source=str(folder / source),
                        locator=policy["locator"], summary=edit["summary"])
    if run.get("work_issue"):
        body = (f"**승인한 정책 변경 · {run['topic']}**\n\n{parent['decision']}\n\n"
                f"정책 원본 `{source}` · {policy['locator']}\n\n{edit['summary']}\n\n"
                "정책 리뷰를 마쳤습니다. 이 결정을 기준으로 구현과 회귀 검증을 다시 진행합니다.")
        key = f"{run['id']}:policy:{parent['start']}"
        record_entry["issue_comment"] = issues.comment_decision(owner, run["work_issue"], key, body)
    run.setdefault("applied_policies", []).append(record_entry)
    run["history"].append(dict(step="policy-handoff", status="ok",
                               summary=record_entry.get("issue_comment") or edit["summary"]))
    del run["policy_return"]
    for k in ("workflow", "task", "steps", "cursor", "topic", "flags", "reworks"):
        run[k] = parent[k]
    run.update(current=None, state="ready", reason="")
    handoff = f"정책 리뷰 완료 · {record_entry['topic']} · {source} → 원래 {activity.WORKFLOWS.get(run['workflow'], run['workflow'])} 흐름 복귀"
    if record_entry.get("issue_comment"):
        handoff += " · GitHub 결정 댓글 확인 " + record_entry["issue_comment"]
    record(db, root, run, handoff)


def dispatch_roles(db, root, run, settings, lanes):
    batch = run["parallel"]
    source = Path(run["directory"])
    owner = destination(root, run)[0]
    for lane in lanes:
        if lane not in batch["jobs"]:
            task = batch["tasks"][lane]
            role = task.get("role", lane)
            runtime = provider(root, owner, role, run["host"], False, settings)
            project_rules = rules.resolve(owner, role, "implement-step", run["workflow"], "implement")
            project = owner.relative_to(root).as_posix()
            memory = knowledge.context(db, project, role, task["task"], run=run["id"])
            if profiles.current():
                if "graph_context" not in run:
                    run["graph_context"] = graph_knowledge.context(run["task"], run["id"])
                contract = impact_contract.prepare(run["graph_context"], run.get("knowledge_impact"), role, "implement")
                memory = dict(memory, impact_contract=contract, impact_instructions=impact_contract.prompt(contract))
            key = parallel_work.prepare(root, run, source, lane, runtime, project_rules, project, memory)
            batch["jobs"][lane] = key
            record(db, root, run, activity.AGENTS[role] + " 작업 사본 준비 · " + key)
        parallel_work.launch(root, run["id"], batch["jobs"][lane])


def join_roles(db, root, run, settings, locks, held):
    batch = run["parallel"]
    source = checkout(root, run, destination(root, run)[0])
    if source not in held:
        locks.enter_context(lock(root, "project:" + str(source)))
        held.add(source)
    run["directory"] = str(source)
    run.update(state="running", current={"step":"implement"})
    # A resumed coordinator may find a prepared job whose process was never launched.
    dispatch_roles(db, root, run, settings, list(batch["jobs"]))
    summaries = {}
    plan = run.get("knowledge_impact")
    while len(summaries) < len(batch["tasks"]):
        for lane, key in batch["jobs"].items():
            if lane in summaries:
                continue
            result = parallel_work.result_if_ready(root, run["id"], key)
            if result is None:
                continue
            if result["status"] != "ok":
                batch["retry_role"] = lane
                return result
            role = batch["tasks"][lane].get("role", lane)
            contract = impact_contract.prepare(run.get("graph_context"), plan, role, "implement")
            try:
                updated = impact_contract.apply(contract, result)
            except ValueError as exc:
                batch["retry_role"] = lane
                return dict(status="blocked", summary=str(exc), reason=str(exc))
            if updated:
                plan = updated
            summaries[lane] = activity.AGENTS[role] + " · " + result["summary"]
        slots = parallel_work.MAX_ACTIVE - (len(batch["jobs"]) - len(summaries))
        queued = [lane for lane in batch["tasks"] if lane not in batch["jobs"]]
        if slots > 0 and queued:
            dispatch_roles(db, root, run, settings, queued[:slots])
        elif len(summaries) < len(batch["tasks"]):
            time.sleep(0.15)
    try:
        parallel_work.integrate(root, run, source)
    except ValueError as exc:
        parallel_work.discard(root, run)
        return dict(status="blocked", summary=str(exc) + " 재개하면 담당 범위의 현재 원본에서 순차 구현합니다.")

    batch["joined"] = True
    result = dict(status="ok", summary="역할별 구현 합류 · " + "\n".join(summaries[lane] for lane in batch["tasks"]))
    if plan:
        run["knowledge_impact"] = plan
        result["knowledge_impact"] = plan
    return result


def drive(db, root, run, invoke, settings, retry_unconfirmed=False):
    locks = ExitStack()
    held = set()
    try:
        while run["cursor"] < len(run["steps"]):
            check_run_targets(root, run)
            step = run["steps"][run["cursor"]]
            run["current"] = dict(step=step["id"])
            if (step.get("when") and not run["flags"].get(step["when"])) or run["flags"].get(step.get("unless")):
                run["cursor"] += 1
                record(db, root, run, step["id"] + " 조건에 따라 생략")
                continue
            change = run.get("ui_change") or {}
            if (run.get("ui_policy") and (change or run.get("design_basis"))
                    and step["id"] in {"ui-preview", "implement", "qa"}):
                owner = destination(root, run)[0]
                folder = checkout(root, run, owner)
                try:
                    run["ui_source"] = ui_source.inspect(root, owner, folder, db, change.get("screens", []), change.get("files", []))
                    prior_ui = run.get("approved_ui")
                    first_impl = not any(h["step"] == "implement" for h in run["history"])
                    if step["id"] == "implement" and prior_ui and first_impl and prior_ui.get("source_files"):
                        ui_review.verify_board(prior_ui)
                        try:
                            ui_review.verify(prior_ui, folder)
                        except ValueError as exc:
                            run.pop("design_basis", None)
                            run.pop("approved_ui", None)
                            run["flags"].update(ui_review=True, ui_has_target=False, ui_sync=False)
                            run["cursor"] = next(i for i, entry in enumerate(run["steps"]) if entry["id"] == "ui-preview")
                            record(db, root, run, "구현 기준 변경 · 최신 소스에서 시안 재검토 · " + str(exc))
                            continue
                except ValueError as exc:
                    run.update(state="waiting", approval=False, reason=str(exc))
                    record(db, root, run, "화면 기준 확인 대기 · " + str(exc))
                    return
            batch = run.get("parallel")
            if batch and not batch.get("joined") and step["id"] in {"ui-flow", "ui-preview", "implementation-plan"}:
                backend = [lane for lane, task in batch["tasks"].items() if task.get("role", lane) == "backend"]
                dispatch_roles(db, root, run, settings, backend[:parallel_work.MAX_ACTIVE])
            if step["id"] == "implement" and len(run.get("implementation_roles", [])) == 1:
                step = dict(step, agent=run["implementation_roles"][0])
            if "approval" in step:
                run.update(state="waiting", current={"step": step["id"]}, reason=step["approval"], approval=True)
                if step["id"] == "ui-approval":
                    run["reason"] += "\n" + Path(run["ui_preview"]["path"]).as_uri()
                elif step["id"] == "ui-sync-choice":
                    run["reason"] += "\n" + "\n".join(run["approved_ui"]["design_targets"]) + "\n반영(검토용 제안 작성) / 건너뛰기(보류 기록)"
                record(db, root, run, "질문 전달 대기 · " + run["reason"])
                return
            if step.get("action") == "return-to-implementation":
                finish_policy_change(db, root, run)
                continue
            if step.get("action") == "github-create":
                owner, _ = destination(root, run)
                target = issue_project(root, run, owner)
                run.update(state="running", current={"step": step["id"], "action": "github-create"})
                record(db, root, run, "GitHub 이슈 게시 시작")
                fields = next((item["fields"] for item in reversed(run["history"]) if item.get("draft")), None)
                if fields is None:
                    raise ValueError("게시할 이슈 초안이 없습니다.")
                issue = issues.publish(db, target, "local:" + run["id"], fields, retry_unconfirmed)
                run["issue"] = issue
                run["history"].append(dict(step=step["id"], status="ok", issue=issue))
                run["cursor"] += 1
                record(db, root, run, issues.publication_note(db, "local:" + run["id"], issue))
                continue
            with ExitStack() as stage_locks:
                if step["agent"] == "router" and run["workflow"] == "auto":
                    owner, _ = destination(root, run)
                    stage_locks.enter_context(lock(root, "project:" + str(owner), shared=True))
                if step["agent"] == "qa" and run.get("qa_resource"):
                    resource = run["qa_resource"]
                    run.update(state="running", current=dict(step=step["id"], resource=resource))
                    record(db, root, run, "공용 QA 환경 사용 순서 대기 · " + resource)
                    stage_locks.enter_context(lock(root, "qa:" + resource, wait=True))
                    record(db, root, run, "공용 QA 환경 확보 · " + resource)
                if step["id"] == "implement" and batch and not batch.get("joined"):
                    result = join_roles(db, root, run, settings, locks, held)
                elif step["id"] == "ui-sync" and run.get("pending_ui_sync"):
                    result = run["pending_ui_sync"]
                else:
                    result = execute_step(db, root, run, step, invoke, settings, locks, held)
                if step["id"] == "ui-sync" and result["status"] == "ok":
                    run["pending_ui_sync"] = result
                    record(db, root, run, "승인된 팀 시안 반영 준비")
                    sync = result["sync"]
                    for name in sorted(sync["hashes"]):
                        stage_locks.enter_context(lock(root, "ui-target:" + name))
                    proposal = team_design.propose(db, root, run["id"], run["approved_ui"], Path(sync["directory"]), sync["hashes"])
                    result["summary"] += " · " + proposal["status_label"] + " · " + proposal["proposal"]["path"]
                    run.pop("pending_ui_sync")

            status, detail = result["status"], result["summary"]
            item = dict(step=step["id"], status=status, summary=detail)
            if result.get("knowledge_impact"):
                item["knowledge_impact"] = result["knowledge_impact"]
            analysis = graph_knowledge.record_analysis(result, run["id"], step["agent"])
            if analysis:
                item["graph_analysis"] = analysis
            if status == "ok" and (step.get("parallel_contract") or
                    step.get("role_scope") and not result.get("flags", {}).get("implementation_design")):
                if result.get("parallel_plan"):
                    candidate = parallel_work.plan(result["parallel_plan"], run.get("implementation_roles", []), Path(run["directory"]))
                    if candidate:
                        candidate["designed_by"] = run["current"].get("worker")
                        run["parallel"] = candidate
                    else:
                        item["summary"] += " · 독립 범위가 확인되지 않아 순차 구현"
            if "comparison" in result:
                item["comparison"] = result["comparison"]
                if step.get("observation"):
                    run["flags"]["regression_check"] = False
            if step.get("role_scope") and status == "ok":
                item["scope_evidence"] = result.get("scope_evidence") or run.get("issue_scope", {}).get("labels", [])
                if not any("comparison" in h for h in run["history"]):
                    run["flags"]["regression_check"] = run["flags"].get("regression_check") or result.get("regression_check") is True
            if result.get("handoff"):
                item["handoff"] = handoff.selection(result["handoff"])
            if step["id"] == "ui-preview" and status == "ok":
                run.pop("approved_ui", None)
                run["ui_preview"] = item["ui_preview"] = result["ui_preview"]
                run["flags"].update(ui_has_target=bool(run["ui_preview"]["design_targets"]), ui_sync=False)
            if step["id"] == "ui-design-review" and status in {"ok", "rework"}:
                item["validation"] = result["validation"]
                run["ui_preview"].update(status="검토 대기" if status == "ok" else "검증 수정 요청",
                                         validation=result["validation"], reviewer=run["current"]["worker"])
            role = step["agent"]
            project = destination(root, run)[0].relative_to(root).as_posix()
            worker = run["current"].get("worker")
            if worker:
                with db:
                    if status == "rework":
                        target = next((s.get("agent") for s in run["steps"] if s["id"] == step.get("retry")), role)
                        if target == "developer" and len(run.get("implementation_roles", [])) == 1:
                            target = run["implementation_roles"][0]
                        findings = (result.get("validation") or {}).get("findings", [])
                        note = "\n".join(f"{v['state']} · {v['problem']} → {v['fix']}" for v in findings)
                        knowledge.observe(db, project, run["id"], target, "rework", worker,
                                          note or result.get("reason") or detail)
                    if result.get("antipatterns"):
                        item["antipatterns"] = knowledge.proposals(result["antipatterns"])
                        item["project"] = project
                        knowledge.save(db, project, run["id"], worker, item["antipatterns"],
                                       None if role in {"reviewer","qa","bug-analysis"} else role)
            if result.get("decision_kind") == "ui" and status == "decision" and step["agent"] in {*work_scope.ROLES, "developer", "reviewer", "qa"} and any(s["id"] == "ui-preview" for s in run["steps"]):
                run["history"].append(item)
                parallel_work.discard(root, run)
                run["flags"].update(ui_review=True, implemented=False)
                run.pop("design_basis", None)
                if run.get("ui_policy"):
                    run["ui_change"] = ui_policy.classify(None, run["ui_policy"])
                run.pop("approved_ui", None)
                run["cursor"] = next(i for i, s in enumerate(run["steps"]) if s["id"] == "ui-preview")
                record(db, root, run, "화면 변경 발견 · 시안 검토로 이동", worker_result=True)
                continue
            if step["id"] == "implementation-plan" and status == "ok":
                plan = result.get("plan")
                if not isinstance(plan, list) or not plan or not all(isinstance(v, dict) and all(
                        isinstance(v.get(k), str) and v[k].strip() for k in ("task", "verify")) for v in plan):
                    raise ValueError("구현 계획에는 작업별 task와 verify가 필요합니다.")
                run["implementation_plan"] = item["plan"] = [dict(task=v["task"], verify=v["verify"]) for v in plan]
            if status == "decision" or step["id"] == "options":
                if isinstance(result.get("question"), str):
                    item["question"] = result["question"].strip()
                options = result.get("options")
                if isinstance(options, list) and all(isinstance(v, str) and v.strip() for v in options):
                    item["options"] = options[:10]
            if status in {"blocked", "decision", "rework"} and isinstance(result.get("reason"), str):
                item["reason"] = result["reason"].strip()
            if step["agent"] == "qa" and status == "ok":
                evidence = result.get("evidence")
                if not isinstance(evidence, list) or not evidence or not all(isinstance(v, str) and v.strip() for v in evidence):
                    raise ValueError("QA 통과에는 실행 증거가 필요합니다.")
                item["evidence"] = evidence
            if "snapshot" in result:
                item["snapshot"] = result["snapshot"]
            if "project_rules" in result:
                item["project_rules"] = result["project_rules"]
            if isinstance(result.get("report"), dict):
                item["report"] = result["report"]
            if "draft" in result and step["id"] == "issue-draft":
                item.update(draft=result["draft"], fields=result["fields"])
            item["worker"] = run["current"].get("worker")
            if run.get("graph_context"):
                item["graph_result_id"] = run["graph_context"].get("result_id")
            run["history"].append(item)
            if status == "decision" and result.get("decision_kind") == "policy" and run["workflow"] in ("implementation", "bug-fix"):
                run["pending_policy"] = {"topic": result.get("policy_topic")}
            if status in ("blocked", "decision"):
                run.update(state="waiting", reason=detail, approval=status == "decision")
                record(db, root, run, "대기 · " + status, worker_result=True)
                return
            if status == "rework":
                target = step.get("retry")
                counter = "ui_reworks" if step["id"] == "ui-design-review" else "reworks"
                if not target or run.get(counter, 0) >= 3:
                    limit = "자동 재작업 3회 소진" if target else "자동 재작업 단계 미지정"
                    run.update(state="waiting", reason=f"{limit} · {detail}", approval=True)
                    record(db, root, run, "질문 전달 대기", worker_result=True)
                    return
                run[counter] = run.get(counter, 0) + 1
                run["flags"]["implemented"] = False
                run["cursor"] = next(i for i, s in enumerate(run["steps"]) if s["id"] == target)
                record(db, root, run, "재작업 → " + activity.STEPS.get(target, target), worker_result=True)
                continue
            if status == "already_implemented":
                if step["agent"] != "preflight":
                    raise ValueError("이미 구현됨은 구현 전 점검에서만 반환할 수 있습니다.")
                run["flags"]["implemented"] = True
            for key in (step.get("assess", []) if status != "already_implemented" else []):
                flags = result.get("flags")
                if not isinstance(flags, dict) or not isinstance(flags.get(key), bool):
                    raise ValueError(f"영향 분석 결과 flags.{key}에 불리언 값이 필요합니다.")
                run["flags"][key] = flags[key]
            if step["id"] == "preflight" and run.get("ui_policy"):
                level = run.get("ui_change", {}).get("level")
                if run.get("design_basis") or level == "visual":
                    run["flags"]["ui_review"] = False
                run["flags"]["ui_flow"] = bool(run["flags"].get("ui_review") and level in ("feature","discovery"))
            if step["id"] == "preflight" and run["flags"].get("implementation_design"):
                run["flags"]["implementation_plan"] = True
            if run["workflow"] == "auto":
                route = result.get("route")
                if route == "clarification":
                    run.update(state="waiting", reason=detail)
                    record(db, root, run, "분류 확인 대기", worker_result=True)
                    return
                if route != "inquiry":
                    run["steps"] = steps(route)
                    if route == "ui-review":
                        level = run.get("ui_policy", {}).get("minimum", "interaction")
                        run["flags"].update(ui_review=True, ui_flow=level in ("feature","discovery"))
                        run["ui_change"] = dict(level=level, reason="단독 시안 검토")
                    if run["flags"].get("publish_issue") and not any(s["id"] == "issue-publish" for s in run["steps"]):
                        run["steps"].extend(steps("issue-create"))
                    run["router_worker"] = item["worker"]
                    run.update(workflow=route, cursor=0, topic=run["topic"] or result.get("topic"))
                    record(db, root, run, "업무 분류 → " + activity.WORKFLOWS.get(route, route), worker_result=True)
                    continue
            run["cursor"] += 1
            record(db, root, run, "완료 · " + workers.compact(detail), worker_result=True)
        run.update(state="completed", current=None, reason="")
        record(db, root, run, "로컬 워크플로우 완료")
    except (OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        run.update(state="failed", reason=str(exc) or "실행 중단")
        record(db, root, run, "중단" if (run.get("current") or {}).get("worker") else "중단 | " + run["reason"], worker_result=True)
    finally:
        locks.close()


def pin_approved(db, root, run, source_run, revision):
    if not source_run or not revision or not re.fullmatch("[0-9a-f]{64}",revision):
        raise ValueError("--design-run과 정확한 승인판 SHA-256이 필요합니다.")
    row = db.execute("""SELECT u.path,a.project FROM ui_reviews u JOIN design_approvals a
                     ON a.run=u.run AND a.revision=u.revision
                     WHERE u.run=? AND u.revision=? AND u.status='승인'""",(source_run,revision)).fetchone()
    if not row or row[1] != run["project"]:
        raise ValueError("이 프로젝트에서 승인한 디자인 실행과 판을 확인하세요.")
    archive = workspace.runtime_dir(root) / "ui-reviews"
    path = ui_review.local_file(archive,row[0])
    preview = dict(path=str(path), revision=revision, version=revision)
    ui_review.verify_board(preview)
    prior = db.execute("SELECT report FROM ui_validations v JOIN ui_reviews u USING(run,version) WHERE u.run=? AND u.revision=?", (source_run,revision)).fetchone()
    if not prior:
        raise ValueError("해당 승인판의 독립 검증 기록이 필요합니다.")
    validated = json.loads(prior[0])
    if "document" in validated:
        validated = reports.load(reports.directory(db), validated["document"])[1]["validation"]
    if validated.get("revision") != revision:
        raise ValueError("검증한 판과 선택한 판이 다릅니다.")
    for name, digest in validated.get("source_files", {}).items():
        source = ui_review.local_file(root / run["project"], name)
        if ui_review.digest(source.read_bytes()) != digest:
            raise ValueError(f"승인 시안의 기준 소스가 달라졌습니다. {name} 변경을 반영한 새 판을 검토하세요.")
    preview["source_files"] = validated.get("source_files", {})
    preview["states"] = list(validated.get("checks", {}))
    run["design_basis"] = dict(run=source_run,revision=revision)
    run["approved_ui"] = preview


def design_command(args, root, owner, db):
    op = args.operation
    if op == "design-inbox":
        emit(team_design.inbox(db))
        return 0
    if op == "design-changes":
        run = load(db,args.id)
        pins = run.get("team_pins", {})
        emit(dict(pins=pins, changes=design_changes.compare(root,pins), design_basis=run.get("design_basis")))
        return 0
    if op in {"design-audit","design-ack"}:
        project = workspace.local_path(root,args.project,directory=True) if args.project else owner
        if op == "design-ack":
            check_local_worker()
            emit(design_audit.acknowledge(db,root,project,args.screen,args.commit,args.note,args.decision,args.evidence))
            return 0
        rows = design_audit.audit(root,project,db,args.base)
        emit(rows)
        return int(args.check and any(r["needs_review"] for r in rows))
    check_local_worker()
    with lock(root,"team-proposal:"+args.id):
        current = team_design.current_revision(db, args.id)
        if current != args.revision:
            raise ValueError("현재 승인판과 다른 팀 변경 제안입니다. 최신 승인판에서 새 제안을 준비하세요.")
        project = db.execute("SELECT project FROM design_approvals WHERE run=? AND revision=?", (args.id,args.revision)).fetchone()
        if project:
            owner = workspace.local_path(root, project[0], directory=True)
        elif args.id.startswith("orca:"):
            receipt = db.execute("SELECT data FROM visual_baselines WHERE run=?", (args.id,)).fetchone()
            owner = workspace.local_path(root, json.loads(receipt[0])["identity"]["project"], directory=True)
        else:
            owner = workspace.local_path(root, load(db,args.id)["project"], directory=True)
        policy = ui_policy.settings(root, owner)
        if op == "design-stage":
            mapped = [m["design"] for m in policy["mappings"]]
            emit(team_design.stage(root, db, args.id, args.revision, args.target, mapped,
                                        include_prior=args.include_prerequisite, confirmed=args.confirm_baseline))
            return 0
        entry = team_design.latest(db,args.id,args.revision)
        if not entry or not entry.get("review"):
            raise ValueError("이 판의 팀 시안 제안을 먼저 준비하세요.")
        review = entry["review"]
        if op == "design-propose":
            if entry["status"] != "제안 작성 중":
                raise ValueError("design-stage로 준비한 새 작업 사본이 필요합니다.")
            folder = Path(entry["directory"])
            hashes = {n:ui_review.digest(ui_review.local_file(folder,n).read_bytes()) for n in review["design_targets"]}
            emit(team_design.propose(db,root,args.id,review,folder,hashes))
            return 0
        if not entry.get("proposal") or entry["status"] in {"로컬 원본 반영", "원본과 일치"}:
            raise ValueError("검토 대기 중인 제안을 확인하세요.")
        import design_proposal
        import team_review
        proposal = entry["proposal"]
        design_proposal.verify(root,review,proposal)
        response = team_review.decision(proposal, pull_request=policy["team_delivery"] == "pull-request")
        if response["choice"] == "apply":
            with ExitStack() as guards:
                for name in sorted(review["design_targets"]):
                    guards.enter_context(lock(root,"ui-target:"+name))
                current = team_design.current_revision(db, args.id)
                if current != args.revision:
                    raise ValueError("검토 중 이 실행의 승인 시안이 바뀌었습니다.")
                if ui_policy.settings(root, owner)["team_delivery"] == "pull-request":
                    raise ValueError("팀 원본 변경은 이 프로젝트의 PR 검토를 거쳐야 합니다.")
                design_proposal.apply(root,review,proposal)
            status = "로컬 원본 반영"
        elif response["choice"] == "handoff":
            design_proposal.verify(root,review,proposal)
            status = "팀 PR 인계 대기"
        else:
            status = "반영 보류"
        team_design.save(db,args.id,args.revision,status,dict(review=review,proposal=proposal,**response))
        emit(dict(status=status,proposal=proposal["digest"]))
    return 0


def command(args, root, default_project, invoke, settings):
    while True:
        result = command_once(args, root, default_project, invoke, settings)
        if not isinstance(result, argparse.Namespace):
            return result
        args = result


def command_once(args, root, default_project, invoke, settings):
    op = args.operation
    if profiles.current():
        profiles.check_target(default_project)
        for field in ("project", "issue_project"):
            value = getattr(args, field, None)
            if value:
                profiles.check_target(workspace.local_path(root, value, directory=True))
        for field in ("issue_url", "target_url"):
            issues.check_issue_target(getattr(args, field, None))
        if getattr(args, "topic", None) and op != "brief":
            workspace.target(root, args.topic)
    if op == "organize-runtime":
        emit(runtime_layout.organize(root, args.apply, args.offline))
        return 0
    if op == "list":
        emit(NAMES)
        return 0
    if op == "show":
        emit(steps(args.name))
        return 0
    if op == "brief":
        defined = [ROUTE] if args.name == "auto" else steps(args.name)
        if args.name != "auto" and not any(s["id"] == "issue-draft" for s in defined):
            defined += steps("issue-create")
        step = next((s for s in defined if s["id"] == args.step), None)
        if step is None:
            raise ValueError(f"단계를 찾을 수 없습니다: {args.step}")
        if args.role and step["id"] == "implement":
            step = dict(step, agent=args.role)
        brief = dict(workflow=args.name, **step)
        if "agent" in step:
            brief["instructions"] = (PLUGIN / "agents" / (step["agent"] + ".md")).read_text(encoding="utf-8")
            brief["procedure"] = ((PLUGIN / "skills" / step["skill"] / "SKILL.md").read_text(encoding="utf-8")
                                  if step.get("skill") else "")
        owner = workspace.local_path(root, args.project, directory=True) if args.project else default_project
        profiles.check_target(owner)
        if args.topic:
            brief["destination"] = workspace.target(root if (root / workspace.STATE / workspace.INDEX).is_file() else None,
                                                    args.topic)
            owner = Path(brief["destination"]["project"])
        target = owner
        if args.issue_project and (profiles.current() or step["id"] in {"issue-draft", "issue-publish"}):
            issue_target = workspace.local_path(root, args.issue_project, directory=True)
            profiles.check_target(issue_target)
            if step["id"] in {"issue-draft", "issue-publish"}:
                target = issue_target
        if args.issue_url and step.get("role_scope"):
            brief["issue_scope"] = work_scope.issue_scope(owner, args.issue_url)
        if step.get("observation") or step["id"] == "qa":
            brief["comparison_procedure"] = regression.PROMPT
        brief["ui_review_policy"] = {k:v for k,v in ui_policy.settings(root, owner).items() if k != "mappings"}
        if step.get("role_scope"):
            brief["ui_classification"] = ui_policy.GUIDANCE
        brief["project"] = handoff.profile(workspace.profile(root, owner), step.get("agent"))
        if "agent" in step:
            brief["runtime"] = provider(root, owner, step["agent"], args.host, bool(args.topic), settings)
        if step["id"] in {"issue-draft", "issue-publish"}:
            brief["issue_project"] = target.relative_to(root).as_posix()
            brief["issue_format"] = issues.issue_format(target)
            brief["issue_conventions"] = workspace.profile(root, target).get("conventions", {})
        if "agent" in step:
            project_rules = rules.resolve(target, step["agent"], step.get("skill"), args.name, step["id"])
            if project_rules:
                brief["project_rules"] = project_rules
                brief["procedure"] += "\n" + rules.prompt(project_rules)
        if brief.get("agent") in {"ui-ux", "ui-ux-reviewer"}:
            brief["style_guide"] = style_guide.context(root, owner)
        if step.get("agent"):
            brief.update(knowledge.existing_context(root, owner, step["agent"], step["task"]))
        if profiles.current():
            scope = profiles.current()
            run_key = "orca:" + args.run_id if args.run_id else None
            graph = graph_knowledge.context(args.task or step["task"], run_key)
            previous = graph_knowledge.load_impact(scope, run_key)
            contract = impact_contract.prepare(graph, previous, step.get("agent"), step["id"])
            brief["profile_scope"] = json.loads(os.environ[profiles.SCOPE_ENV])
            if contract and step.get("agent"):
                brief["impact_contract"] = contract
                if contract["mode"] in {"assess", "design"}:
                    brief["graph_context"] = graph
                    if step["agent"] in graph_knowledge.ANALYSIS_ROLES:
                        brief["procedure"] += "\n" + graph_knowledge.ANALYSIS_PROMPT
                else:
                    brief["graph_reference"] = contract["source"]
                brief["procedure"] += "\n" + impact_contract.prompt(contract)
            elif not step.get("agent"):
                brief["graph_reference"] = {"result_id": graph.get("result_id")} if graph else {}
        brief["working_directory"] = str(owner)
        brief["common_instructions"] = (PLUGIN / "AGENTS.md").read_text(encoding="utf-8")
        emit(brief)
        return 0
    db = database(root)
    admission = ExitStack()
    try:
        if op in {"design-link", "design-unlink", "design-sync", "design-master"}:
            check_local_worker()
            if op == "design-unlink":
                with design_master.locked(root) as (_, index):
                    if args.source_id not in index["sources"]:
                        raise ValueError("연결된 원본 ID를 확인하세요.")
                    del index["sources"][args.source_id]
                    daily = any(s["daily"] for s in index["sources"].values())
                    if not daily:
                        index["schedule"] = design_schedule.configure(root, False)
                        index["schedule_error"] = index["schedule"].startswith("예약 설정 실패")
                    schedule = index.get("schedule")
                emit(dict(removed=args.source_id, schedule=schedule))
                return 0
            if op == "design-master":
                emit(design_master.report(root, db))
                return 0
            projection = design_master.sync_approvals(root, db)
            key = None
            if op == "design-link":
                key = design_sources.link(root, args.path, args.assets, local=args.local, schedule=not args.manual, viewport=args.viewport)
            results = design_sources.sync(root, key, getattr(args, "due", False))
            with design_master.locked(root) as (_, index):
                daily = any(s["daily"] for s in index["sources"].values())
                projection["screens"] = len(index["screens"])
                if op == "design-link" or daily and index.get("schedule_error"):
                    index["schedule"] = design_schedule.configure(root, daily)
                    index["schedule_error"] = index["schedule"].startswith(("예약 설정 실패", "자동 예약 미지원"))
                schedule = index.get("schedule")
                schedule_error = daily and index.get("schedule_error")
            emit(dict(**projection, sources=results, source_id=key, schedule=schedule,
                      outstanding_design_changes=design_followups.refresh(root, db)))
            return int(bool(schedule_error or projection["pending"] or any(s["error"] for s in results.values())))
        if op == "design-followups":
            design_followups.refresh(root, db)
            emit(design_followups.rows(db, args.all))
            return 0
        if op == "design-locate":
            check_local_worker()
            emit(design_followups.locate(root, db, args.id, args.revision, args.target, args.anchor))
            return 0
        if op == "design-finish":
            check_local_worker()
            emit(design_followups.finish(root, db, args.id, args.revision, args.target, args.sha256, args.note))
            return 0
        if op == "ui-source":
            import visual_external
            owner = workspace.local_path(root, args.project, directory=True) if args.project else default_project
            source = (args.source or owner).resolve()
            visual_external._project_tree(source, owner)
            emit(ui_source.inspect(root, owner, source, db, args.screen))
            return 0
        if op in {"visual-baseline","visual-publish"}:
            import visual_external
            return visual_external.command(args,root,default_project,db)
        if op in {"design-changes","design-audit","design-ack","design-inbox","design-stage","design-propose","design-review"}:
            return design_command(args, root, default_project, db)
        if op == "issue-context":
            emit(issue_context(db, root, args.issue_url, args.run_id))
            return 0
        if op == "health":
            if args.mode == "check":
                health.check(db, root, root, full=True)
            if args.mode == "keep":
                check_local_worker()
                with db:
                    if not db.execute("UPDATE health_findings SET decision='keep' WHERE id=? AND active=1", (args.id,)).rowcount:
                        raise ValueError("현재 점검에 표시된 제안 ID가 필요합니다.")
            result = health.report(db)
            if args.mode == "check":
                result["outstanding_design_changes"] = design_followups.refresh(root, db)
                result["team_design_followup"] = [{k:e[k] for k in ("run","revision","status")} for e in team_design.inbox(db) if e["status"] not in {"로컬 원본 반영", "원본과 일치"}]
                if ui_policy.settings(root, default_project)["mappings"]:
                    result["team_design_audit"] = design_audit.audit(root, default_project, db)
            emit(result)
            return 0
        if op == "archive-reports":
            check_local_worker()
            converted = 0
            for key, raw in db.execute("SELECT id,data FROM runs").fetchall():
                prior = json.loads(raw)
                if prior["state"] not in {"completed", "cancelled"}:
                    continue
                with db:
                    stored = json.dumps(reports.pack(db, prior), ensure_ascii=False)
                    if stored != raw:
                        changed = db.execute("UPDATE runs SET data=? WHERE id=? AND data=?", (stored, key, raw))
                        converted += changed.rowcount
                if stored != raw:
                    activity.refresh_document(db, root, key)
            with db:
                for run_id, version, raw in db.execute("SELECT run,version,report FROM ui_validations").fetchall():
                    data = json.loads(raw)
                    if "document" not in data:
                        doc = reports.pack_validation(db, run_id, data)
                        db.execute("UPDATE ui_validations SET report=? WHERE run=? AND version=? AND report=?",
                                   (json.dumps({"document": doc}), run_id, version, raw))
            emit(dict(converted_runs=converted, directory=str(reports.directory(db))))
            return 0
        if op == "evidence":
            run = load(db, args.id)
            if args.entry == 0 and args.field in {"task", "graph_context", "knowledge_impact"}:
                emit(run.get(args.field))
                return 0
            history = run["history"]
            if not 1 <= args.entry <= len(history):
                raise ValueError("해당 실행에 없는 단계 기록입니다.")
            entry = history[args.entry - 1]
            if args.field and args.field not in entry:
                raise ValueError("이 기록에서 조회할 수 있는 항목: " + ", ".join(entry))
            emit(entry[args.field] if args.field else entry)
            return 0
        if op == "ui-reviews":
            rows = ui_review.archived(db, args.issue)
            for row in rows:
                row["path"] = str(workspace.runtime_dir(root) / "ui-reviews" / row["path"])
            emit(rows)
            return 0
        if op in ("ui-figma-prepare", "ui-figma-finish"):
            directory = args.directory.resolve()
            with lock(root, "orca-figma:" + str(directory), wait=True):
                if op == "ui-figma-prepare":
                    owner = workspace.local_path(root, args.project, directory=True) if args.project else default_project
                    cfg = ui_policy.settings(root, owner)
                    if cfg["design_tool"] != "figma" or not cfg.get("figma_file"):
                        raise ValueError("해당 프로젝트에 Figma 작업 파일을 등록하세요.")
                    target = ui_figma.assignment(cfg, args.issue_url, "orca:" + args.run_id)
                    plan = workspace.read_object(args.plan)
                    emit(ui_figma.prepare_orca(directory, target, plan.get("figma_flows")))
                else:
                    emit(ui_figma.finish_orca(directory))
            return 0
        if op in ("ui-pen-prepare", "ui-pen-finish"):
            import ui_pen_orca
            directory = args.directory.resolve()
            with lock(root, "orca-pen:" + str(directory)):
                if op == "ui-pen-prepare":
                    emit(ui_pen_orca.prepare(directory, args.plan))
                else:
                    emit(ui_pen_orca.finish(directory))
            return 0
        if op == "ui-import":
            if not args.run_id.strip() or not re.fullmatch(r"[0-9a-f]{64}", args.approved_revision or "0"*64):
                raise ValueError("Orca Run ID와 검토한 판의 SHA-256을 확인하세요.")
            run_id = "orca:" + args.run_id
            if args.issue_url:
                issues.linked_issue(args.issue_url)
            registered = {row[0] for row in db.execute("SELECT revision FROM ui_reviews WHERE run=?", (run_id,))}
            source = args.source.resolve()
            draft = args.directory.resolve()
            if (draft / "orca-pen-plan.json").exists():
                admission.enter_context(lock(root, "orca-pen:" + str(draft), wait=True))
            if args.project:
                owner = workspace.local_path(root, args.project, directory=True)
            elif source == root or root in source.parents:
                owner = source
            else:
                owner = default_project
            import visual_external
            visual_external._project_tree(source, owner)
            cfg = ui_policy.settings(root, owner)
            mode = args.surface_mode or cfg["surface_mode"]
            manifest = workspace.read_object(ui_review.local_file(draft, "screens.json"))
            if (draft / "orca-figma-plan.json").exists() or "figma" in manifest:
                admission.enter_context(lock(root, "orca-figma:" + str(draft), wait=True))
                plan = workspace.read_object(ui_review.local_file(draft, "orca-figma-plan.json"))
                finished = workspace.read_object(ui_review.local_file(draft, "orca-figma-finished.json"))
                if finished.get("manifest") != ui_review.digest((draft / "screens.json").read_bytes()):
                    raise ValueError("처음 내보낸 Figma 판이 변경됐습니다. 프레임을 다시 검증하세요.")
                target = ui_figma.assignment({"figma_file": plan["target"]["file"]}, args.issue_url, run_id)
                if target != plan["target"] or ui_figma.check(manifest, target) != plan["canvas"]:
                    raise ValueError("이 이슈에 배정한 Figma 섹션만 등록할 수 있습니다.")
            try:
                review = ui_review.render(args.directory.resolve(), args.source.resolve(), args.issue_url or "", surface_mode=mode)
            except ValueError:
                if not registered:
                    raise
                review = ui_review.render(args.directory.resolve(), args.source.resolve(), args.issue_url or "",
                                          legacy_revisions=registered)
                if review["revision"] not in registered:
                    raise ValueError("기존 형식의 판은 이미 해당 실행에 등록한 비교서만 허용됩니다.")
            if args.approved_revision in registered and review["revision"] != args.approved_revision:
                review = ui_review.render(args.directory.resolve(), args.source.resolve(), args.issue_url or "",
                                          legacy_revisions={args.approved_revision})
            if ("figma" not in manifest and cfg["design_tool"] == "figma" and cfg.get("figma_file")
                    and review["revision"] not in registered):
                raise ValueError("Figma 설계 결과를 먼저 ui-figma-prepare 및 ui-figma-finish로 준비하세요.")
            source_info = ui_source.inspect(root, owner, args.source.resolve(), db,
                                            {r.get("screen_id") for r in review["state_index"].values()})
            ui_source.check_board(source_info, workspace.read_object(args.directory.resolve() / "screens.json"))
            review["review_level"] = args.review_level
            version = review["revision"]
            if args.approved_revision and args.approved_revision != version:
                raise ValueError("사용자가 검토한 화면과 가져오는 판이 다릅니다.")
            guide = style_guide.context(root, owner)
            previous = ui_review.prior_validation(db, run_id, version)
            scope = ui_review.review_scope(review, guide, previous)
            targets = {}
            if args.approved_revision:
                manifest = workspace.read_object(ui_review.local_file(args.directory.resolve(), "screens.json"))
                if "design_targets" in manifest:
                    targets = ui_review.design_targets(root, args.directory.resolve())
                states = {v.get("screen_id") for v in review.get("state_index", {}).values()}
                for mapping in ui_policy.settings(root, owner)["mappings"]:
                    if mapping["screen_id"] in states and (root / mapping["design"]).is_file():
                        name = mapping["design"]
                        targets[name] = ui_review.digest(ui_review.local_file(root,name).read_bytes())
            if args.approved_revision and not args.validation_file:
                raise ValueError("승인 등록에는 독립 검증 워커의 --validation-file이 필요합니다.")
            if args.validation_file:
                report = workspace.read_object(args.validation_file)
                if report.get("status") not in ("ok", "rework") or args.approved_revision and report["status"] != "ok":
                    raise ValueError("시안 검증을 통과한 판만 승인 등록할 수 있습니다.")
                report["validation"] = ui_review.validation(report, review, guide, root, previous)
            archive = workspace.runtime_dir(root) / "ui-reviews"
            target = archive / hashlib.sha256(run_id.encode()).hexdigest() / version / "comparison.html"
            if target.resolve() != target:
                raise ValueError("시안 저장 경로를 확인하세요.")
            target.parent.mkdir(parents=True, exist_ok=True)
            pen_canvas = None
            if (draft / "orca-pen-plan.json").exists():
                import ui_pen_orca
                admission.enter_context(lock(root, "orca-pen-archive:" + str(target), wait=True))
                pen_canvas = ui_pen_orca.archive(draft, target.parent)
            data = Path(review["path"]).read_bytes()
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
                out.write(data)
            Path(out.name).replace(target)
            status = "승인" if args.approved_revision else "검토 대기"
            if args.validation_file and report["status"] == "rework":
                status = "검증 수정 요청"
            with db:
                if args.validation_file:
                    existing = db.execute("SELECT status FROM ui_reviews WHERE run=? AND version=?",
                                          (run_id, version)).fetchone()
                    if existing and existing[0] == "승인" and report["status"] != "ok":
                        raise ValueError("승인 후 수정 지적은 새 판과 함께 등록하세요.")
                    db.execute("INSERT OR REPLACE INTO ui_validations VALUES(?,?,?)",
                               (run_id, version, json.dumps({"document": reports.pack_validation(db, run_id, report["validation"])})))
                if args.issue_url:
                    store_run_issue(db, run_id, args.issue_url, "assigned")
                db.execute("""INSERT INTO ui_reviews VALUES(?,?,?,?,?) ON CONFLICT(run, version)
                           DO UPDATE SET status=CASE WHEN excluded.status='승인' OR ui_reviews.status!='승인' AND ?
                           THEN excluded.status ELSE ui_reviews.status END""",
                           (run_id,version,version,str(target.relative_to(archive)),status,bool(args.validation_file)))
                if args.approved_revision:
                    design_master.register(db, run_id, version, owner.relative_to(root).as_posix())
                    if targets and not team_design.latest(db, run_id, version):
                        requirement = team_design.scope(root, targets, manifest.get("design_scope"), "승인판의 화면 변경")
                        team_design.record_scope(root, db, run_id, version, targets, requirement, args.issue_url)
            projection = design_master.queue_projection(root) if args.approved_revision else None
            progress = "독립 검증 통과" if args.validation_file and not args.approved_revision and report["status"] == "ok" else status
            record_receipt(db, root, run_id, "Orca", f"ui:{version}:{progress}", f"시안 {progress} · {version[:12]} · {target}")
            emit(dict(run=run_id, revision=version, path=str(target), pen_canvas=pen_canvas, review_scope=scope, design_master=projection,
                      captured_states=review["captured_states"]))
            return 0
        if op in {"feedback", "retrospective"}:
            check_local_worker()
            local = db.execute("SELECT data FROM runs WHERE id=?", (args.id,)).fetchone()
            if not local and not db.execute("SELECT 1 FROM events WHERE run=?", (args.id,)).fetchone():
                raise ValueError("기록된 실행 ID가 필요합니다.")
            with db:
                if op == "feedback":
                    if not local and not args.project:
                        raise ValueError("외부 실행은 --project로 소유 프로젝트를 지정하세요.")
                    default = json.loads(local[0])["project"] if local else "."
                    project = workspace.local_path(root, args.project or default, directory=True).relative_to(root).as_posix()
                    fields = [args.cause, args.evidence, args.prevention]
                    if any(v is not None for v in fields) and not all(v and v.strip() for v in fields):
                        raise ValueError("교훈 후보에는 cause, evidence, prevention을 함께 입력하세요.")
                    worker = args.worker or args.source
                    if args.feedback_id:
                        if not all(fields) or not db.execute(
                            "SELECT 1 FROM feedback WHERE id=? AND project=? AND role=?",
                            (args.feedback_id, project, args.role)).fetchone():
                            raise ValueError("기존 관찰과 동일한 프로젝트·역할 및 검증한 교훈이 필요합니다.")
                        key = args.feedback_id
                    else:
                        key = knowledge.observe(db, project, args.id, args.role, args.source, worker, args.note)
                    if all(fields):
                        knowledge.save(db, project, args.id, worker, [dict(symptom=args.note.strip(), cause=args.cause.strip(),
                            evidence=args.evidence.strip(), prevention=args.prevention.strip(), role=args.role, feedback_id=key)])
                doc = knowledge.retrospective(db, args.id)
                if local and doc:
                    original = json.loads(local[0])
                    if original["state"] in {"completed", "cancelled"} and original.get("retrospective") != doc:
                        original["retrospective"] = doc
                        db.execute("UPDATE runs SET data=? WHERE id=? AND data=?",
                                   (json.dumps(original, ensure_ascii=False), args.id, local[0]))
            if local and doc:
                activity.refresh_document(db, root, args.id)
            emit(dict(run=args.id, path=str(reports.file_path(reports.directory(db), doc)) if doc else None,
                      feedback_id=key if op == "feedback" else None))
            return 0
        if op == "knowledge":
            project = workspace.local_path(root, args.project, directory=True) if args.project else default_project
            key = project.relative_to(root).as_posix()
            if args.knowledge_action != "list":
                check_local_worker()
                with db:
                    changed = db.execute("UPDATE lessons SET status=? WHERE id=? AND project=?",
                                         ("accepted" if args.knowledge_action == "accept" else "dismissed", args.key, key))
                    if not changed.rowcount and args.knowledge_action == "dismiss":
                        changed = db.execute("UPDATE feedback SET dismissed=1 WHERE id=? AND project=?", (args.key, key))
                    if not changed.rowcount:
                        raise ValueError("이 프로젝트의 교훈 후보 ID가 필요합니다. 원인과 증거가 없는 피드백은 채택할 수 없습니다.")
            emit([dict(id=i, run=r, worker=w, status=t, **json.loads(v)) for i,r,w,t,v in db.execute(
                "SELECT id,run,worker,status,data FROM lessons WHERE project=? ORDER BY rowid DESC", (key,))])
            return 0
        if op == "question-shown":
            check_local_worker()
            with lock(root, "run:" + args.id):
                run = load(db, args.id)
                if not activity.approval_prompt(run) or args.request_id != run.get("request_id"):
                    raise ValueError("현재 대기 중인 질문과 요청 ID가 다릅니다.")
                if not run.get("question_shown"):
                    run["question_shown"] = "session"
                    record(db, root, run, "사람 승인 요청 · 세션에 질문 전달")
            return 0
        if op == "issue-link":
            origin, target = (issues.issue_key(url) for url in (args.issue_url, args.target_url))
            if origin == target:
                raise ValueError("서로 다른 두 이슈를 지정하세요.")
            if args.relation == "related":
                origin, target = sorted((origin, target))
            edge = (origin, args.relation, target)
            with db:
                if args.remove:
                    db.execute("DELETE FROM issue_links WHERE origin=? AND relation=? AND target=?", edge)
                else:
                    db.execute("BEGIN IMMEDIATE")
                    if args.relation == "subissue":
                        other_parent = db.execute("SELECT 1 FROM issue_links WHERE relation='subissue' "
                                                  "AND target=? AND origin<>?", (target, origin)).fetchone()
                        cycle = db.execute("""WITH RECURSIVE children(id) AS (VALUES (?)
                            UNION SELECT target FROM issue_links JOIN children ON origin=id WHERE relation='subissue')
                            SELECT 1 FROM children WHERE id=?""", (target, origin)).fetchone()
                        if other_parent or cycle:
                            raise ValueError("기존 상위 이슈 또는 순환 관계를 확인하세요.")
                    db.execute("INSERT OR IGNORE INTO issue_links VALUES(?,?,?)", edge)
            emit(dict(issue=origin, relation=args.relation, target=target, removed=args.remove))
            return 0
        if op == "publish-issue":
            check_local_worker()
            project = workspace.local_path(root, args.project, directory=True)
            profiles.check_target(project)
            fields = json.load(sys.stdin) if args.fields_file == "-" else workspace.read_object(Path(args.fields_file))
            if not args.request_id.strip():
                raise ValueError("같은 이슈를 식별할 request-id가 필요합니다.")
            key = "external:" + args.request_id
            with lock(root, key):
                issue = issues.publish(db, project, key, fields, args.retry_unconfirmed)
                if args.run_id:
                    run_id = "orca:" + args.run_id
                    note = issues.publication_note(db, key, issue)
                    record_receipt(db, root, run_id, "issue-create", key, note, published=issue)
                emit(issue)
            return 0
        if op == "issue-event":
            row = db.execute("SELECT data FROM runs WHERE id=?", (args.id,)).fetchone()
            if row:
                run = json.loads(row[0])
                linked = [run.get("work_issue"), (run.get("issue") or {}).get("url")]
                if args.issue_url.rstrip("/") not in linked:
                    raise ValueError("이 실행에 연결된 GitHub 작업 이슈를 지정하세요.")
                source = run["workflow"]
            elif args.id.startswith("orca:") and db.execute("SELECT 1 FROM events WHERE run=?", (args.id,)).fetchone():
                source = "Orca"
            else:
                raise ValueError("기록된 실행 ID가 필요합니다.")
            key, note = issues.event_receipt(root, args.issue_url, args.label_event_id, args.comment_id)
            record_receipt(db, root, args.id, source, key, note)
            print(note)
            return 0
        if op in {"orca-forward", "orca-accept"}:
            orca_handoff.table(db)
            result = (orca_handoff.accept(db, root, args.ticket) if op == "orca-accept"
                      else orca_handoff.submit(db, root, default_project, args, settings))
            emit(result)
            return 0
        if op == "orca-run":
            if not args.id.strip() or not args.task.strip():
                raise ValueError("확인한 Run ID와 요청을 지정하세요.")
            run_id = "orca:" + args.id
            if args.event == "started" and args.issue_url:
                admission.enter_context(lock(root, "issue:"+issues.issue_key(args.issue_url), wait=True))
                found = issue_context(db, root, args.issue_url)
                if (found["active"] and not args.separate_run
                        and all(v["id"] != run_id for v in found["active"])):
                    emit(dict(found, message="이 이슈의 기존 실행을 이어서 사용하세요."))
                    return 0
            if args.event == "completed" and db.execute(
                    "SELECT 1 FROM orca_checks WHERE run=? AND verified IS NULL", (run_id,)).fetchone():
                raise ValueError("실제 기준 검사와 동일 조건의 QA 통과 보고서가 필요합니다.")
            graph_context = graph_knowledge.context(args.task, run_id) if profiles.current() else None
            graph_id = graph_context.get("result_id") if graph_context else None
            message = activity.COORDINATOR + json.dumps(dict(state=args.event, task=args.task, graph_result_id=graph_id), ensure_ascii=False)
            with db:
                if args.issue_url:
                    store_run_issue(db, run_id, args.issue_url, "assigned")
                if args.event == "completed":
                    knowledge.retrospective(db, run_id)
                activity.external_event(db, run_id, "Orca", message)
            activity.refresh_document(db, root, run_id)
            if args.event == "started" and args.tab_label:
                import orca_tabs
                orca_tabs.apply(args.id, args.tab_label, args.issue_url)
            return 0
        if op == "announce":
            defined = [ROUTE] if args.name == "auto" else steps(args.name)
            step = next((s for s in defined if s["id"] == args.step and "agent" in s), None)
            if step is None:
                raise ValueError("알림에 해당하는 에이전트 단계를 찾을 수 없습니다.")
            if args.event in {"progress", "approval_required", "auto_rework"} and not (args.message or "").strip():
                raise ValueError("진행 중인 작업을 --message에 지정하세요.")
            if args.role and step["id"] == "implement":
                step = dict(step, agent=args.role)
            owner = workspace.local_path(root, args.project, directory=True) if args.project else default_project
            profiles.check_target(owner)
            if args.worker_directory:
                folder = Path(args.worker_directory)
                if not folder.is_absolute() or not folder.is_dir():
                    raise ValueError("--worker-directory에는 워커의 실제 절대 경로를 지정하세요.")
                profiles.check_target(folder)
            worker = dict(kind="orca", worker=args.dispatch, step=args.step, role=step["agent"],
                          skill=step.get("skill"), runtime=args.runtime, parent=args.run_id)
            extra = {}
            if profiles.current() and args.run_id:
                graph_context = graph_knowledge.context(args.task or step["task"], "orca:" + args.run_id)
                if graph_context:
                    extra["graph_result_id"] = graph_context.get("result_id")
            if args.parent_dispatch:
                extra["routed_by"] = args.parent_dispatch
            if args.issue_url:
                issues.linked_issue(args.issue_url)
                extra["issue_url"] = args.issue_url
            if args.policy_decision:
                extra["delivered"] = [{"decision": args.policy_decision}]
            if args.worker_directory:
                extra["location"] = workers.location(folder)
            phase = "진행" if args.event == "progress" else activity.ORCA_EVENTS[args.event]
            state = f"Orca {phase} · 배정 {args.dispatch}"
            detail = args.message or (step["task"] if args.event == "started" else "")
            message = workers.message(worker, state, detail, explain=args.event == "started", **extra)
            run_id = "orca:" + (args.run_id or args.dispatch)
            with db:
                check = db.execute("SELECT baseline FROM orca_checks WHERE run=?", (run_id,)).fetchone()
                comparing = step.get("observation") or (args.step == "qa" and
                    (check or args.name in {"bug-fix", "regression-test"}))
                if comparing and args.event == "started":
                    if step.get("observation"):
                        db.execute("INSERT OR REPLACE INTO orca_checks VALUES(?,NULL,NULL)", (run_id,))
                    else:
                        db.execute("UPDATE orca_checks SET verified=NULL WHERE run=?", (run_id,))
                if comparing and args.event in {"completed", "auto_rework"}:
                    if not args.trace_file:
                        raise ValueError("현재 Dispatch의 --trace-file로 실제 명령과 관찰값을 확인하세요.")
                    final, commands = regression.decode(args.runtime, args.trace_file.read_bytes())
                    result = read_result(final.decode())
                    if result["status"] not in {"ok", "rework"}:
                        raise ValueError("완료 또는 재작업 판정을 담은 Dispatch 기록이 필요합니다.")
                    before = None
                    if args.step == "qa":
                        if not check or not check[0]:
                            raise ValueError("이 Orca Run의 수정 전 기준 검사 보고서가 필요합니다.")
                        before = reports.load(reports.directory(db), check[0])[1]["comparison"]["before"]
                    values = regression.compare(result.get("comparisons"), commands, "외부 Dispatch", before,
                                                defect=step.get("observation") == "defect", distinct_versions=args.name == "regression-test")
                    passed = all(v["passed"] for v in values.get("after", {}).values())
                    if args.event == "completed" and (not passed or result["status"] != "ok"):
                        raise ValueError("현재 관찰값이 기대값과 다릅니다. 재작업으로 기록하세요.")
                    doc = reports.store(db, reports.directory(db), run_id, args.step, result["status"],
                                        {"summary": result["summary"], "comparison": values, "dispatch": args.dispatch})
                    if before is None:
                        db.execute("INSERT OR REPLACE INTO orca_checks VALUES(?,?,NULL)", (run_id, doc))
                    else:
                        db.execute("UPDATE orca_checks SET verified=? WHERE run=?",
                                   (doc if args.event == "completed" else None, run_id))
                    extra["document"] = doc
                    message = workers.message(worker, state, detail, **extra)
                if args.result_file and not args.project:
                    raise ValueError("외부 워커 결과의 소유 --project가 필요합니다.")
                if profiles.current() and args.event in {"completed", "auto_rework"}:
                    graph = graph_knowledge.context(args.task or step["task"], run_id)
                    previous = graph_knowledge.load_impact(profiles.current(), run_id)
                    contract = impact_contract.prepare(graph, previous, step.get("agent"), step["id"])
                    if contract and contract["required"] and contract["mode"] in {"assess", "design", "verify"} and not args.result_file:
                        raise ValueError("영향 검증 인계에 외부 워커의 --result-file이 필요합니다.")
                    if args.result_file:
                        returned = read_result(args.result_file.read_text(encoding="utf-8"))
                        if contract and args.event == "completed" and returned["status"] not in {"ok", "already_implemented"}:
                            raise ValueError("지식 영향 계약의 정상 완료에는 성공 판정이 필요합니다.")
                        plan = impact_contract.apply(contract, returned)
                        if plan and (contract["mode"] == "assess" or previous):
                            graph_knowledge.save_impact(profiles.current(), run_id, plan)
                            for review in plan.get("integration_reviews", []):
                                graph_knowledge.integration_receipt(profiles.current(), review["repository"], review["ref"],
                                    review["base"], review["head"], plan["source"].get("result_id"), review)
                            extra["knowledge_impact"] = plan
                if args.project:
                    project = owner.relative_to(root).as_posix()
                    if args.event == "started":
                        memory = knowledge.context(db, project, step["agent"], step["task"])
                        ids = [v["id"] for v in memory.get("verified_antipatterns", [])]
                        db.execute("INSERT OR IGNORE INTO orca_lesson_handoffs VALUES(?,?,?,?)",
                                   (run_id, args.dispatch, project, json.dumps(ids)))
                    if args.event == "auto_rework":
                        target = next((s["agent"] for s in defined if s["id"] == step.get("retry")), step["agent"])
                        knowledge.observe(db, project, run_id, target, "rework", args.dispatch, args.message)
                    if args.result_file:
                        result = read_result(args.result_file.read_text(encoding="utf-8"))
                        analysis = graph_knowledge.record_analysis(result, run_id, step["agent"])
                        if analysis:
                            extra["graph_analysis"] = analysis
                            analysis_detail = analysis.get("revision") or analysis.get("reason", "")
                            message = workers.message(worker, state, "지식 후보 " + analysis["status"] + " " +
                                                      analysis_detail + " · " + detail, **extra)
                        delivery = db.execute("SELECT ids FROM orca_lesson_handoffs WHERE run=? AND worker=? AND project=?",
                                              (run_id, args.dispatch, project)).fetchone()
                        memory = {"verified_antipatterns":[{"id": k} for k in json.loads(delivery[0])]} if delivery else {}
                        knowledge.record_checks(db, run_id, args.dispatch, step["agent"], memory, result)
                        knowledge.save(db, project, run_id, args.dispatch, knowledge.proposals(result.get("antipatterns")),
                                       step["agent"])
                activity.external_event(db, run_id, args.name, message)
            activity.refresh_document(db, root, run_id)
            if args.event == "started" and args.run_id and args.tab_label:
                import orca_tabs
                issue = db.execute("SELECT number FROM run_issues WHERE run=?", (run_id,)).fetchone()
                orca_tabs.apply(args.run_id, args.tab_label, args.issue_url or (str(issue[0]) if issue else None),
                                task_id=args.orca_task_id, dispatch_id=args.dispatch, role=step["agent"])
            if sys.platform == "darwin" and notifications(db):
                desktop_notice(state + " · " + step["agent"])
            return 0
        if op == "notify":
            if args.setting != "status":
                with db:
                    db.execute("INSERT OR REPLACE INTO preferences VALUES('notify',?)", (args.setting,))
            emit({"macOS_notifications": notifications(db)})
            return 0
        if op == "status":
            if args.id:
                emit(observed(db, root, args.id))
            else:
                emit([summary(observed(db, root, row[0]), root) for row in db.execute("SELECT id FROM runs ORDER BY rowid DESC")])
            return 0
        if op == "journal":
            run_id = args.id or activity.latest_run(db)
            if args.save and run_id:
                print(activity.save_document(db, root, run_id, observed))
            else:
                activity.journal(db, root, run_id, observed)
            return 0
        if op == "watch":
            if args.follow:
                activity.follow(db, args.id, args.worker)
            else:
                watch(db, root, args.id, args.worker)
            return 0
        if op == "cancel":
            with lock(root, "run:" + args.id):
                run = load(db, args.id)
                if run["state"] not in {"completed", "cancelled"}:
                    parallel_work.discard(root, run)
                    run.update(state="cancelled", reason=args.reason)
                    if run.get("ui_preview", {}).get("status") in {"검토 대기", "검증 대기"}:
                        run["ui_preview"]["status"] = "취소"
                    record(db, root, run, "실행 취소")
                emit(summary(run, root))
            return 0
        continuing = None
        if op == "resume" and args.issue_url:
            admission.enter_context(lock(root, "issue:"+issues.issue_key(args.issue_url), wait=True))
            prior = load(db, args.id)
            if not prior.get("work_issue"):
                found = issue_context(db, root, args.issue_url)
                if any(v["id"] != args.id for v in found["active"]):
                    emit(dict(found, message="다른 실행이 이 이슈를 담당하고 있습니다. 기존 실행을 확인하세요."))
                    return 0
        if op in {"start", "continue-issue"} and args.issue_url:
            check_local_worker()
            admission.enter_context(lock(root, "issue:"+issues.issue_key(args.issue_url), wait=True))
            found = issue_context(db, root, args.issue_url, getattr(args, "run_id", None))
            if found["active"] and not getattr(args, "separate_run", False):
                print("기존에 작업하던 이슈가 있습니다 · " + found["issue"], file=sys.stderr, flush=True)
                existing = found["active"][0]
                scope_changed = op == "start" and (
                    (args.project is not None and existing.get("project", args.project) != args.project)
                    or (args.role and set(args.role) != set(existing.get("requested_roles") or existing.get("implementation_roles", [])))
                    or (args.name != "auto" and existing.get("workflow", args.name) != args.name))
                if len(found["active"]) > 1 or scope_changed:
                    emit(dict(found, next_action="choose_run", message="기존 범위를 확인하고 이어갈 실행 ID를 선택하세요."))
                    return 0
                if existing["next_action"] not in {"resume_checkpoint","answer_question"}:
                    emit(dict(existing, existing_issue=True, issue=found["issue"]))
                    return 0
                if existing["next_action"] == "answer_question" and not (sys.stdin.isatty() and sys.stderr.isatty()):
                    emit(dict(existing, existing_issue=True, waiting_for="question_delivery"))
                    return 0
                continuing = existing
                op = "continue-issue"
            elif op == "continue-issue":
                emit(found)
                return 0
            elif found["completed"]:
                print("이 이슈의 이전 종료 기록 · " + found["completed"][0]["id"], file=sys.stderr)
                previous = found["completed"][0]
                if not args.separate_run and previous["state"] == "completed" and previous["coordinator"] == "blue-harness":
                    prior = load(db, previous["id"])
                    if args.task == prior["task"] and args.name in {prior["workflow"], "auto"} and (
                            not args.project or args.project == prior["project"]) and not args.role:
                        emit(dict(previous, existing_issue=True))
                        return 0
        if op == "start":
            project = args.project if args.project is not None else default_project.relative_to(root).as_posix()
            workspace.local_path(root, project, directory=True)
            run = dict(id=uuid4().hex[:12], workflow=args.name, host=args.host, topic=args.topic,
                       task=args.task, steps=[ROUTE] if args.name == "auto" else steps(args.name),
                       project=project, isolate=args.worktree, history=[], cursor=0, flags={},
                       state="ready", current=None, reworks=0, reason="")
            cfg = ui_policy.settings(root,root/project)
            run["ui_policy"] = {k:cfg[k] for k in ("preapproved_rules","surface_mode")}
            run["ui_policy"]["team_scope"] = True
            if getattr(args, "ui_level", None):
                run["ui_policy"]["minimum"] = args.ui_level
            if getattr(args, "surface_mode", None):
                run["ui_policy"]["surface_mode"] = args.surface_mode
            if getattr(args, "team_screen", None):
                run["team_pins"] = design_changes.snapshot(root, args.team_screen)
                if set(run["team_pins"]) != set(args.team_screen):
                    raise ValueError("연결된 팀 시안의 현재 화면 ID를 확인하세요.")
            if getattr(args, "design_run", None) or getattr(args,"design_revision",None):
                if args.name not in {"implementation", "bug-fix"}:
                    raise ValueError("승인 시안의 인계는 implementation 또는 bug-fix 실행에 지정하세요.")
                pin_approved(db, root, run, args.design_run, args.design_revision)
            if getattr(args, "regression", False):
                run["flags"]["regression_check"] = True
            if getattr(args, "role", None):
                run["requested_roles"] = args.role
            pending = design_followups.refresh(root, db)
            if pending:
                print(f"팀 시안 미반영 {len(pending)}건 · workflow design-followups", file=sys.stderr)
                for row in pending[:5]:
                    print(f"  {row['status']} · {row['issue'] or row['run']} · {row['change']}", file=sys.stderr)
            if args.name != "health-check":
                notice = health.notice(health.check(db, root, root / project))
                if notice:
                    run["health_notice"] = notice
                    print(notice, file=sys.stderr, flush=True)
            if args.name == "ui-review":
                run["ui_change"] = dict(level=run["ui_policy"].get("minimum", "interaction"), reason="단독 시안 검토")
                run["flags"].update(ui_review=True, ui_flow=run["ui_change"]["level"] in ("feature","discovery"))
            if getattr(args, "ui_runtime", None):
                run["ui_runtime"] = args.ui_runtime
            if args.qa_resource:
                run["qa_resource"] = args.qa_resource.strip()
            if args.issue_url:
                issues.linked_issue(args.issue_url)
                run["work_issue"] = args.issue_url.rstrip("/")
            if args.issue_project:
                workspace.local_path(root, args.issue_project, directory=True)
                run["issue_project"] = args.issue_project
            run["flags"]["publish_issue"] = args.publish_issue or args.name == "issue-create"
            if args.publish_issue and args.name != "auto" and not any(s["id"] == "issue-publish" for s in run["steps"]):
                run["steps"].extend(steps("issue-create"))
            run_id = run["id"]
        else:
            run_id = continuing["id"] if continuing else args.id
        check_local_worker()
        with run_guard(root, run_id):
            if continuing:
                run = load(db, run_id)
                check_run_targets(root, run)
                if (run["state"] not in {"running", "ready", "interrupted", "waiting"}
                        and not (run["state"] == "failed" and run.get("reason") == "실행 중단")):
                    emit(summary(run, root))
                    return 0
                if run.get("directory") and not Path(run["directory"]).is_dir():
                    raise ValueError("기존 작업 폴더를 복구한 후 같은 실행을 재개하세요: " + run["directory"])
                location = run.get("checkpoint_location") or {}
                if location.get("branch") and workers.location(location["directory"]).get("branch") != location["branch"]:
                    raise ValueError("기존 실행의 작업 브랜치를 먼저 확인하세요: " + location["branch"])
                if run["state"] != "waiting":
                    if getattr(args, "task", None) and args.task != run["task"]:
                        run["history"].append(dict(step=continuing["stage"], status="user", summary=args.task, approved=False))
                    run["continuation"] = dict(step=(run.get("current") or {}).get("step"), previous=run.get("current"),
                                               instruction="현재 작업 트리의 diff·미추적 파일·선행 결과를 확인하고 남은 작업만 수행한다.")
                    run.update(state="ready", reason="")

            if op == "resume":
                run = load(db, run_id)
                check_run_targets(root, run)
                if run["state"] in {"completed", "cancelled"}:
                    raise ValueError("이미 종료한 실행입니다.")
                if getattr(args, "request_id", None) and args.request_id != run.get("request_id"):
                    raise ValueError("이미 처리되었거나 다른 질문에 대한 답변입니다.")
                if not args.answer.strip():
                    raise ValueError("재개 근거를 입력하세요.")
                if getattr(args, "role", None):
                    if (run.get("current") or {}).get("step") != "preflight":
                        raise ValueError("담당 역할 변경은 구현 전 점검에서만 가능합니다.")
                    run["requested_roles"] = args.role
                if run.get("parallel", {}).get("retry_role"):
                    batch = run["parallel"]
                    lane = batch.pop("retry_role")
                    batch["jobs"].pop(lane, None)
                    batch["tasks"][lane]["resume"] = {"reason": run.get("reason", ""), "answer": args.answer}
                needs_approval = activity.needs_approval(run)
                revising = getattr(args, "revise", False)
                ui_gate = (run.get("current") or {}).get("step") == "ui-approval" and run["state"] == "waiting"
                sync_choice = (run.get("current") or {}).get("step") == "ui-sync-choice" and run["state"] == "waiting"
                if getattr(args, "adopt_screen", None):
                    if not revising or not ui_gate or args.request_id != run.get("request_id"):
                        raise ValueError("시안 승인 질문에서 현재 요청 ID와 --revise로 새 버전 검토를 시작하세요.")
                    for item in args.adopt_screen:
                        key, _, value = item.rpartition("@")
                        if key not in run.get("team_pins", {}) or not value.isdigit() or design_changes.snapshot(root,[key]).get(key) != int(value):
                            raise ValueError("변경 비교에서 확인한 화면 ID와 최신 버전이 필요합니다.")
                        run["team_pins"][key] = int(value)
                if sync_choice:
                    if args.request_id != run.get("request_id") or not args.approve or args.answer.strip() not in {"반영", "건너뛰기"}:
                        raise ValueError("현재 질문 ID와 --approve, --answer 반영 또는 건너뛰기가 필요합니다.")
                    run["flags"]["ui_sync"] = args.answer.strip() == "반영"
                    if not run["flags"]["ui_sync"]:
                        team_design.save(db, run["id"], run["approved_ui"]["revision"], "반영 보류",
                                         dict(targets=run["approved_ui"]["design_targets"], issue=run.get("work_issue")))
                    if run["flags"]["ui_sync"]:
                        for name, sha in run["approved_ui"]["design_targets"].items():
                            if ui_review.digest(ui_review.local_file(root, name).read_bytes()) != sha:
                                raise ValueError(f"팀 원본 변경 확인 필요: {name}. 건너뛰거나 새 시안으로 재검토하세요.")
                if revising and (not ui_gate or args.approve):
                    raise ValueError("화면 승인 대기에서 --approve 또는 --revise 하나를 선택하세요.")
                if ui_gate and args.request_id != run.get("request_id"):
                    raise ValueError("현재 시안의 --request-id를 지정하세요.")
                if ui_gate and args.approve:
                    if args.answer.strip() not in {"승인", "/approve"}:
                        raise ValueError("사용자가 해당 판을 승인하면 --answer 승인, 수정 의견은 --revise로 전달하세요.")
                    preview = run["ui_preview"]
                    if run.get("ui_policy"):
                        owner = destination(root, run)[0]
                        screens = {v["screen_id"] for v in preview.get("state_index", {}).values() if v.get("screen_id")}
                        run["ui_source"] = ui_source.inspect(root, owner, Path(run["directory"]), db, screens)
                    if any(s["id"] == "ui-design-review" for s in run["steps"]):
                        guide = style_guide.context(root, destination(root, run)[0])
                        ui_review.validation(dict(status="ok", validation=preview.get("validation")), preview, guide, root)
                    ui_review.verify(preview, Path(run["directory"]))
                    run["ui_preview"]["status"] = "승인"
                    run["approved_ui"] = run["ui_preview"]
                    if preview.get("design_scope"):
                        team_design.record_scope(root, db, run["id"], preview["revision"], preview["team_targets"],
                                                 preview["design_scope"], run.get("work_issue"))
                    elif preview.get("design_targets"):
                        team_design.save(db, run["id"], preview["revision"], "공유 여부 확인",
                                         dict(targets=preview["design_targets"], issue=run.get("work_issue")))
                if needs_approval and not (args.approve or revising):
                    raise ValueError("사용자가 확정한 결정은 --approve와 함께 기록하세요. 거절은 workflow cancel로 종료하세요.")
                policy_change = args.policy_change or run.get("pending_policy") is not None
                if policy_change and not (run["workflow"] in ("implementation", "bug-fix")
                                          and run["state"] == "waiting" and run.get("approval") and args.approve
                                          and run["history"] and run["history"][-1]["status"] == "decision"):
                    raise ValueError("구현 도중 대기 중인 정책 결정을 승인한 뒤 재개하세요.")
                if args.issue_url:
                    issues.linked_issue(args.issue_url)
                    if run.get("work_issue") and run["work_issue"] != args.issue_url.rstrip("/"):
                        raise ValueError("진행 중인 작업 이슈가 다릅니다.")
                    run["work_issue"] = args.issue_url.rstrip("/")
                if args.topic and not policy_change:
                    if run["topic"] and args.topic != run["topic"]:
                        raise ValueError("진행 중인 정책의 소유 대상을 바꿀 수 없습니다.")
                    run["topic"] = args.topic
                step = run["steps"][run["cursor"]] if run["cursor"] < len(run["steps"]) else {}
                run["history"].append(dict(step=step.get("id"), status="user", summary=args.answer, approved=needs_approval and not revising))
                if policy_change:
                    topic = args.topic or (run.get("pending_policy") or {}).get("topic") or run["topic"]
                    begin_policy_change(root, run, topic, args.answer)
                elif revising:
                    project = destination(root, run)[0].relative_to(root).as_posix()
                    knowledge.observe(db, project, run["id"], "ui-ux", "user",
                                      run["ui_preview"]["version"], args.answer)
                    prior_batch = parallel_work.discard(root, run)
                    run["ui_reworks"] = 0
                    run["ui_preview"]["status"] = "수정 요청"
                    run.pop("approved_ui", None)
                    restart = "ui-preview"
                    if prior_batch:
                        restart = "implementation-design" if run["flags"].get("implementation_design") else "preflight"
                    run["cursor"] = next(i for i,s in enumerate(run["steps"]) if s["id"] == restart)
                elif step["id"] == "ui-design-review" and run["ui_preview"]["status"] == "검증 수정 요청" and run.get("ui_reworks", 0) >= 3:
                    run["ui_reworks"] = 0
                    run["cursor"] = next(i for i, s in enumerate(run["steps"]) if s["id"] == "ui-preview")
                elif (needs_approval and args.approve and step.get("retry")
                      and run.get("reason", "").startswith("자동 재작업 3회 소진")):
                    # Explicitly approved rework resumes the implementation target, not the failed review.
                    run["reworks"] = 0
                    run["flags"]["implemented"] = False
                    run["cursor"] = next(i for i, candidate in enumerate(run["steps"]) if candidate["id"] == step["retry"])
                elif "approval" in step and run["state"] == "waiting":
                    run["cursor"] += 1
                run.pop("question_shown", None)
                run.pop("request_id", None)
                run.update(state="ready", reason="", approval=False)
            transition = ("기존 이슈 작업 이어서 진행 · " + found["issue"] if continuing else
                          "오케스트레이터 시작" if op == "start" else "오케스트레이터 재개 · " + args.answer)
            if op == "resume" and needs_approval and not revising:
                transition = "오케스트레이터 재개 · 사용자 승인 반영 · " + args.answer
            if op == "resume" and policy_change:
                transition = f"사용자 정책 결정 승인 · {run['topic']} · {args.answer} → 정책 변경 흐름 시작"
            record(db, root, run, transition)
            admission.close()
            if not (continuing and run["state"] == "waiting"):
                drive(db, root, run, invoke, settings, getattr(args, "retry_unconfirmed", False))
            result = summary(run, root)
            if continuing:
                result.update(existing_issue=True, resumed_from=continuing["stage"])
            question = activity.approval_prompt(run)
            if question:
                result.update(approval_request=question, request_id=run.get("request_id"),
                              waiting_for="question_delivery")
                if (run.get("current") or {}).get("step") == "ui-approval":
                    result["preview_url"] = Path(run["ui_preview"]["path"]).as_uri()
                if sys.stdin.isatty() and sys.stderr.isatty():
                    if (run.get("current") or {}).get("step") == "ui-approval":
                        import webbrowser
                        webbrowser.open(Path(run["ui_preview"]["path"]).as_uri())
                    print(f"\n[{run_id}] {question}\n결정 내용을 입력하세요 (실행 취소: /cancel).", file=sys.stderr, flush=True)
                    run["question_shown"] = "terminal"
                    record(db, root, run, "사람 승인 요청 · 터미널 입력 대기")
                    try:
                        reply = input("> ").strip()
                        while not reply:
                            reply = input("> ").strip()
                    except (EOFError, KeyboardInterrupt):
                        run.pop("question_shown", None)
                        record(db, root, run, "질문 입력 종료 · 미응답")
                        return 0
                    last = (run["history"] or [{}])[-1]
                    is_rework = last.get("status") == "rework"
                    if (run.get("current") or {}).get("step") == "ui-sync-choice":
                        while reply not in {"반영", "건너뛰기", "/cancel"}:
                            print("반영 또는 건너뛰기를 선택하세요.", file=sys.stderr, flush=True)
                            try:
                                reply = input("> ").strip()
                            except (EOFError, KeyboardInterrupt):
                                run.pop("question_shown", None)
                                record(db, root, run, "질문 입력 종료 · 미응답")
                                return 0
                    if reply == "/cancel" or (is_rework and reply.upper() == "B"):
                        parallel_work.discard(root, run)
                        run.update(state="cancelled", reason="사용자가 터미널에서 실행 취소")
                        if run.get("ui_preview", {}).get("status") in {"검토 대기", "검증 대기"}:
                            run["ui_preview"]["status"] = "취소"
                        record(db, root, run, "실행 취소 · 사용자 답변")
                        return 0
                    ui_gate = (run.get("current") or {}).get("step") == "ui-approval"
                    revise = ui_gate and reply not in {"/approve", "승인"}
                    choices = last.get("options") or []
                    if len(reply) == 1 and "A" <= reply.upper() < chr(65 + len(choices)):
                        reply = choices[ord(reply.upper()) - 65]
                    elif is_rework and reply.upper() == "A":
                        reply = "같은 단계 재검토 승인"
                    return argparse.Namespace(operation="resume", id=run_id, answer=reply, approve=not revise, revise=revise,
                                              policy_change=False, topic=None, issue_url=None,
                                              request_id=run["request_id"], retry_unconfirmed=False)
            emit(result)
            if question:
                print(f"\n[질문 전달 대기 · {run_id}] {question}\n호스트 세션에서 실제 질문을 표시한 뒤 question-shown으로 기록하고 답변을 기다리세요.", file=sys.stderr, flush=True)
            return 1 if run["state"] == "failed" else 0
    finally:
        admission.close()
        db.close()
