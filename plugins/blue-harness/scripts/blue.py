"""워크스페이스 초기화, 실행기 선택, 역할 실행과 워크플로우 명령을 처리한다."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from uuid import uuid4

import regression
import activity
import knowledge
import health
from contextlib import closing
import pull_requests

import rules
import workspace
import profiles
import workflow
import workers

PLUGIN = Path(__file__).resolve().parents[1]
RUNTIMES = ("claude", "codex")
ROLES = rules.ROLES


def project_root(catalog_root=None):
    proc = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                          capture_output=True, text=True)
    if proc.returncode:
        if catalog_root:
            return catalog_root
        raise ValueError("대상 Git 프로젝트 안에서 실행하거나 상위 폴더에서 init을 먼저 실행하세요.")
    root = Path(proc.stdout.rstrip("\r\n"))
    if catalog_root and root != catalog_root and catalog_root not in root.parents:
        return catalog_root
    return root


def settings(root):
    path = root / ".blue-harness.json"
    config = json.loads(path.read_text(encoding="utf-8")) if path.exists() else profiles.personal_settings()
    if not isinstance(config, dict) or config.keys() - {"primary", "agents", "ui_review"}:
        raise ValueError(f"{path}: primary, agents, ui_review를 설정할 수 있습니다.")
    primary = config.get("primary", "claude")
    agents = config.get("agents", {})
    if primary not in RUNTIMES or not isinstance(agents, dict):
        raise ValueError(f"{path}: primary는 claude 또는 codex, agents는 객체입니다.")
    for role, runtime in agents.items():
        if role not in ROLES or runtime not in RUNTIMES:
            raise ValueError(f"{path}: 지원하지 않는 역할 또는 실행기 {role}={runtime}")
    return primary, agents


def role_definition(role):
    return rules.markdown_definition(PLUGIN / "agents" / (role + ".md"))


def register_codex(root):
    directory = root / ".codex" / "agents"
    if (root / ".codex").is_symlink() or directory.is_symlink():
        raise ValueError(f"심볼릭 링크 대상에 쓸 수 없습니다: {directory}")
    pending = {}
    upgrades = {}
    for role in ROLES:
        name = "blue_" + role
        description, instructions = role_definition(role)
        fields = dict(name=name, description=description, developer_instructions=instructions)
        content = "".join(f"{key} = {json.dumps(value, ensure_ascii=False)}\n"
                          for key, value in fields.items())
        target = directory / (name + ".toml")
        if target.is_symlink():
            raise ValueError(f"기존 에이전트와 충돌합니다: {target}")
        if not target.exists():
            pending[target] = content
            continue
        old = target.read_text(encoding="utf-8")
        if old == content:
            continue
        # 0.4 generated the same TOML with the role body before the new rubric.
        legacy_body = instructions.partition("\n\n## 기본 평가 기준과 보고 형식")[0]
        legacy = content.replace(json.dumps(instructions, ensure_ascii=False), json.dumps(legacy_body, ensure_ascii=False))
        prior_reviewer = role == "ui-ux-reviewer" and hashlib.sha256(old.encode()).hexdigest() == "e4b67090eacb994a10580fbcf24bf26cb01f828a82af33f48996cf69c878dc35"
        prior_ui = role == "ui-ux" and hashlib.sha256(old.encode()).hexdigest() == "b5b0c2bcda736fc0902937d51dcc430b6814b2c4b2228ef384edaceb7f180d3a"
        if old != legacy and not (prior_reviewer or prior_ui):
            raise ValueError(f"기존 에이전트와 충돌합니다: {target}")
        upgrades[target] = (old, content)
    directory.mkdir(parents=True, exist_ok=True)
    for path, content in pending.items():
        with path.open("x", encoding="utf-8") as file:
            file.write(content)
    for path, (old, content) in upgrades.items():
        if path.is_symlink() or path.read_text(encoding="utf-8") != old:
            raise ValueError(f"등록 중 에이전트가 변경됐습니다: {path}")
        with tempfile.NamedTemporaryFile(mode="w", dir=directory, encoding="utf-8", delete=False) as file:
            temp = Path(file.name)
            try:
                file.write(content)
                file.flush()
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)
    print(f"{directory} 에이전트 {len(ROLES)}개 확인, 신규 {len(pending)}개, 기본 지침 갱신 {len(upgrades)}개")


def run_role(runtime, role, task, root, context="", skill=None, observer=None, findings=None):
    if os.environ.get("BLUE_HARNESS_CHILD") == "1":
        raise ValueError("위임받은 에이전트는 현재 단계를 직접 수행하세요.")
    _, instructions = role_definition(role)
    common_rules = (PLUGIN / "AGENTS.md").read_text(encoding="utf-8")
    prompt = (f"{common_rules}\n\n## 위임된 역할 — {role}\n{instructions}\n"
              "이 단계를 직접 수행하고 결과를 반환한다. 추가 실행기를 시작하지 않는다.\n"
              f"{context}\n## 작업 및 인수 조건\n{task}\n")
    writable = role in ("backend", "frontend", "app", "implementer", "developer", "specification", "architect", "policy", "qa")
    if skill:
        prompt += "\n" + (PLUGIN / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    project_rules = rules.resolve(root, role, skill)
    if project_rules:
        prompt += "\n" + rules.prompt(project_rules) + "\nproject_rules=" + json.dumps(project_rules, ensure_ascii=False)
    required = project_rules.get("required_fields")
    if not required and findings is None:
        return run_cli(runtime, root, prompt, writable=writable, observer=observer)
    prompt += "\nJSON 객체 하나로 status, summary, report를 반환한다. 상태는 ok, blocked, decision, rework 또는 already_implemented 중 하나다."
    response = run_cli(runtime, root, prompt, writable=writable, capture=True, observer=observer)
    output = response.stdout.decode("utf-8")
    if not required:
        print(output, end="")
    if response.returncode:
        return response.returncode if response.returncode >= 0 else 128 - response.returncode
    try:
        result = workflow.read_result(output)
    except ValueError:
        if required:
            raise
        return 0
    rules.check(project_rules, result)
    if findings is not None:
        findings.update(result)
    if required:
        workflow.emit(result)
    return 0


def run_cli(runtime, root, prompt, writable, capture=False, observer=None, cancel_file=None):
    compare = capture and observer and observer.get("compare_outputs")
    extra = []
    if writable and observer and observer.get("visual_evidence"):
        import visual_evidence
        folder = visual_evidence.evidence_dir(Path(observer["root"]), observer["run"])
        extra = ["--add-dir", str(folder)]
    if runtime == "codex":
        sandbox = "workspace-write" if writable else "read-only"
        args = ["codex", "exec", "--sandbox", sandbox, *extra]
        if subprocess.run(["git", "rev-parse", "--git-dir"], cwd=root,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
            args.append("--skip-git-repo-check")
        if compare:
            args.append("--json")
        args.append("-")
    else:
        args = ["claude", "-p", "--output-format", "text"]
        if compare:
            args = ["claude", "-p", "--verbose", "--output-format", "stream-json"]
        args += extra
        if not writable:
            args += ["--permission-mode", "plan"]
    env = {**os.environ, "BLUE_HARNESS_CHILD": "1"}
    if observer:
        env["BLUE_HARNESS_OBSERVER"] = json.dumps(observer)
    if cancel_file is None:
        guard = workflow.RUN_GUARD.get()
        result = subprocess.run(args, cwd=root, input=prompt.encode("utf-8"), env=env,
                                pass_fds=(guard,) if guard is not None else (),
                                stdout=subprocess.PIPE if capture else None)
    else:
        with subprocess.Popen(args, cwd=root, env=env, start_new_session=True, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as child:
            data = prompt.encode("utf-8")
            while True:
                if cancel_file.exists():
                    os.killpg(child.pid, signal.SIGKILL)
                    child.communicate()
                    raise ValueError("배정이 취소되어 병렬 워커를 종료했습니다.")
                try:
                    output, _ = child.communicate(data, timeout=0.5)
                    break
                except subprocess.TimeoutExpired:
                    data = None
            result = subprocess.CompletedProcess(args, child.returncode, output)
    if compare and result.returncode == 0:
        result.stdout, result.observations = regression.decode(runtime, result.stdout)
    if capture:
        return result
    return result.returncode if result.returncode >= 0 else 128 - result.returncode


def main():
    parser = argparse.ArgumentParser(description="Blue Harness 실행기 선택")
    parser.add_argument("--profile", help="Company profile or legacy")
    parser.add_argument("--project-id", help="Registered project ID")
    commands = parser.add_subparsers(dest="action", required=True)
    init = commands.add_parser("init", help="지정 폴더 아래의 프로젝트와 정책 문서 후보 분석")
    init.add_argument("folder", nargs="?", default=".")
    init.add_argument("--scan-only", action="store_true", help="모델 호출 없이 프로젝트 목록만 갱신")
    init.add_argument("--github", action="store_true", help="로컬 재스캔 시 GitHub 라벨과 최근 이슈를 읽어 갱신")
    init.add_argument("--runtime", choices=RUNTIMES, help="분석에 사용할 CLI")
    lookup = commands.add_parser("policy-target", help="등록된 정책의 작업 위치와 원본 확인")
    lookup.add_argument("--topic", required=True)
    lookup.add_argument("--workspace", help="init을 실행한 워크스페이스 경로")
    start = commands.add_parser("start", help="주 실행기로 대화 시작")
    start.add_argument("--runtime", choices=RUNTIMES)
    for name in ("resolve", "run"):
        sub = commands.add_parser(name, help="역할 실행기 조회" if name == "resolve" else "역할 작업 실행")
        sub.add_argument("role", choices=ROLES)
        sub.add_argument("--project", help="대상 프로젝트의 워크스페이스 상대 경로")
        sub.add_argument("--host", choices=RUNTIMES, help="현재 대화 실행기")
        sub.add_argument("--runtime", choices=RUNTIMES, help="이번 역할 실행기")
        if name == "run":
            sub.add_argument("--skill", choices=rules.SKILLS)
            sub.add_argument("--topic", help="policy 역할에 필요한 정책 키")
            sub.add_argument("--task", help="생략하면 표준 입력에서 읽기")
    dashboard_cli = commands.add_parser("dashboard", help="이 워크스페이스의 로컬 실행 기록 대시보드")
    dashboard_cli.add_argument("--workspace", help="실행 기록을 저장한 워크스페이스 경로")
    dashboard_cli.add_argument("--port", type=int, default=8765, help="로컬 포트 (기본 8765, 0이면 자동 선택)")
    profiles.arguments(commands)
    import graph_knowledge
    graph_knowledge.arguments(commands)
    pull_requests.arguments(commands)
    rules.arguments(commands)
    workflow.arguments(commands)
    commands.add_parser("register-codex", help="이 프로젝트에 Codex 네이티브 역할 등록")
    args = parser.parse_args()
    if args.action in {"profile", "project"}:
        workflow.emit(profiles.command(args))
        return 0
    if args.action == "graph":
        profiles.pin(profiles.get_project(args.profile, args.project_id), Path.cwd())
        workflow.emit(graph_knowledge.command(args))
        return 0
    if args.profile or args.project_id or not os.environ.get(profiles.SCOPE_ENV):
        location = Path.cwd()
        if getattr(args, "workspace", None):
            location = Path(args.workspace).resolve()
        elif args.action == "init":
            location = Path(args.folder).resolve()
        if getattr(args, "project", None):
            location = (workspace.find_root(location) or location) / args.project
        scope = profiles.select(location, args.profile, args.project_id)
        if scope is None and location != Path.cwd() and not args.profile:
            scope = profiles.select(Path.cwd())
        checkout_location = Path.cwd() if getattr(args, "workspace", None) and not getattr(args, "project", None) else None
        profiles.pin(scope, location, checkout_location)
    if args.action == "init":
        directory = Path(args.folder).resolve(strict=True)
        if not directory.is_dir():
            raise ValueError(f"폴더를 지정하세요: {directory}")
        if not args.scan_only:
            if os.environ.get("BLUE_HARNESS_CHILD") == "1":
                raise ValueError("init 분석 중에는 --scan-only를 사용하세요.")
            runtime = args.runtime or settings(directory)[0]
            instructions = (PLUGIN / "skills/init/SKILL.md").read_text(encoding="utf-8")
            prompt = (f"현재 작업 폴더에서 아래 Blue Harness 초기화 절차를 직접 완료한다. "
                      f"스캔 스크립트의 절대 경로는 {Path(__file__).resolve()} 이다.\n{instructions}")
            status = run_cli(runtime, directory, prompt, writable=True)
            if status:
                return status
            if not (workspace.state_dir(directory) / "ownership.json").is_file():
                raise ValueError("분석 결과 ownership.json이 없습니다. 실행기의 쓰기 권한과 출력을 확인하세요.")
        index = workspace.initialize(directory, github=args.github or not args.scan_only)
        inspected = health.inspect(directory, index, directory, full=True)
        if inspected[1] or (workspace.runtime_dir(directory) / "workflows.sqlite3").is_file():
            with closing(workflow.database(directory)) as db:
                notice = health.notice(health.check(db, directory, directory, full=True, inspected=inspected))
            if notice:
                index["health_notice"] = notice
                print(notice, file=sys.stderr)
        print(json.dumps(index, ensure_ascii=False, indent=2))
        return 0
    catalog_root = workspace.find_root(Path.cwd())
    pinned = profiles.pinned_workspace()
    if pinned and (pinned / workspace.STATE / workspace.INDEX).is_file():
        catalog_root = pinned
    if args.action == "dashboard":
        import dashboard
        if args.workspace:
            root = Path(args.workspace).resolve(strict=True)
        elif catalog_root:
            root = catalog_root
        else:
            try:
                root = project_root()
            except ValueError:
                root = Path.cwd()
        if not root.is_dir():
            raise ValueError("워크스페이스 디렉터리를 지정하세요.")
        dashboard.serve(root, args.port)
        return 0
    if getattr(args, "workspace", None):
        catalog_root = Path(args.workspace).resolve(strict=True)
        if not (workspace.state_dir(catalog_root) / workspace.INDEX).is_file():
            if pinned != catalog_root:
                raise ValueError("--workspace에는 init을 실행한 상위 폴더를 지정하세요.")
            catalog_root = None
    if args.action == "policy-target":
        print(json.dumps(workspace.target(catalog_root, args.topic), ensure_ascii=False))
        return 0
    if args.action == "rules" and args.operation == "check":
        brief = workspace.read_object(Path(args.brief))
        if not all(brief.get(key) for key in ("workflow", "id", "agent")):
            raise ValueError("--brief에는 workflow brief로 조회한 에이전트 단계를 전달하세요.")
        result = workflow.read_result(Path(args.result).read_text(encoding="utf-8"))
        rules.check(brief.get("project_rules", {}), result)
        print("단계 결과의 필수 항목 확인")
        return 0
    if args.action == "workflow" and args.operation in {"list", "show"}:
        return workflow.command(args, catalog_root or Path.cwd(), Path.cwd(), run_cli, settings)
    if catalog_root and args.action in {"rules", "workflow", "run", "resolve", "pr"}:
        index = workspace.read_object(workspace.state_dir(catalog_root) / workspace.INDEX)
        boundaries = {catalog_root / entry["path"] for entry in index["projects"]}
        root = workspace.owner_of(Path.cwd(), boundaries) or project_root(catalog_root)
    elif args.action == "workflow" and args.operation == "brief":
        try:
            root = project_root(pinned)
        except ValueError:
            root = Path.cwd()
    else:
        root = project_root(catalog_root or pinned)
    if args.action in {"rules", "run", "resolve", "pr"} and args.project:
        root = workspace.local_path(catalog_root or root, args.project, directory=True)
    profiles.check_target(root)
    if args.action == "pr":
        pull_requests.command(args, root, catalog_root or pinned or root)
        return 0
    if args.action == "rules":
        if args.operation == "validate":
            for personal in (False, True):
                rules.validate(root, rules.read(root, personal), workflow.NAMES, workflow.steps)
            print(f"{workspace.state_dir(root) / 'rules.json'} 규칙 확인")
        elif args.operation == "set":
            patch = json.load(sys.stdin) if args.file == "-" else workspace.read_object(Path(args.file))
            rules.update(root, args.scope, args.name, patch, workflow.NAMES, workflow.steps, args.personal)
            print(f"{rules.rule_path(root, args.personal)} 저장 완료")
        else:
            workflow.emit(rules.resolve(root, args.role, args.skill))
        return 0
    if args.action == "workflow":
        execution_root = catalog_root or pinned or root
        return workflow.command(args, execution_root, root, run_cli, settings)
    if args.action == "register-codex":
        register_codex(root)
        return 0
    config_root = root if (root / ".blue-harness.json").exists() else catalog_root or root
    if getattr(args, "role", None) == "policy" and catalog_root and (catalog_root / ".blue-harness.json").is_file():
        config_root = catalog_root
    primary, agents = settings(config_root)
    if args.action == "start":
        if os.environ.get("BLUE_HARNESS_CHILD") == "1":
            raise ValueError("위임된 단계에서는 새 대화를 시작할 수 없습니다.")
        runtime = args.runtime or primary
        os.chdir(root)
        os.execvp(runtime, [runtime])
    inherited = (agents.get("developer") or agents.get("implementer")) if args.role in workflow.work_scope.ROLES else None
    if args.role == "pr-reviewer":
        inherited = agents.get("reviewer")
    runtime = args.runtime or agents.get(args.role) or inherited or args.host or primary
    if args.action == "resolve":
        print(runtime)
        return 0
    task = args.task
    if task is None and not sys.stdin.isatty():
        task = sys.stdin.read()
    if not task or not task.strip():
        raise ValueError("--task 또는 표준 입력으로 작업 내용을 전달하세요.")
    if args.role == "ui-ux":
        if args.skill and args.skill != "ui-ux-review":
            raise ValueError("화면 시안에는 ui-ux-review 스킬을 사용하세요.")
        request = argparse.Namespace(operation="start", name="ui-review", task=task, host=args.host,
                                     ui_runtime=runtime, project=None, topic=None, worktree=False, qa_resource=None,
                                     issue_url=None, issue_project=None, publish_issue=False)
        return workflow.command(request, catalog_root or pinned or root, root, run_cli, settings)
    context = ""
    if args.role == "policy":
        if not args.topic:
            raise ValueError("policy 역할에는 --topic으로 확인된 정책 키를 지정하세요.")
        destination = workspace.target(catalog_root, args.topic)
        root = Path(destination["project"])
        source = Path(destination["source"]).relative_to(root)
        context = (f"정책 키: {args.topic}\n정책 원본(작업 디렉터리 기준): {source}\n"
                   f"원본 안의 위치: {destination['locator']}\n"
                   f"워크스페이스 기준 폴더: {catalog_root}\n"
                   f"소유 프로젝트 문서 관례: {json.dumps(destination['documents'], ensure_ascii=False)}\n"
                   f"영향 검토 문서: {json.dumps(destination['related'], ensure_ascii=False)}\n")
    elif catalog_root:
        context = f"프로젝트 목록과 역할: {catalog_root / workspace.STATE / workspace.INDEX}\n"
    workflow.check_local_worker()
    db = workflow.database(catalog_root or pinned or root)
    run_id = "role:" + uuid4().hex[:12]
    worker = dict(kind="cli", worker=run_id, role=args.role, skill=args.skill, runtime=runtime)
    observer = dict(root=str(catalog_root or pinned or root), run=run_id, source="run", worker=worker)
    try:
        if args.role == "harness-auditor":
            health.check(db, catalog_root or pinned or root, root, full=True)
            context += "\n점검 결과 · " + json.dumps(health.report(db), ensure_ascii=False)
        else:
            notice = health.notice(health.check(db, catalog_root or pinned or root, root))
            if notice:
                print(notice, file=sys.stderr)
        graph_context = graph_knowledge.context(task, run_id) if args.role != "pr-reviewer" else None
        if graph_context:
            context += "\ngraph_context=" + json.dumps(graph_context, ensure_ascii=False)
        memory = knowledge.context(db, root.relative_to(catalog_root or pinned or root).as_posix(), args.role, task)
        if memory:
            context += "\n프로젝트 회고 · " + json.dumps(memory, ensure_ascii=False)
        activity.external_event(db, run_id, "run", workers.message(worker, "호출", task, location=workers.location(root), explain=True), sys.stderr)
        try:
            with tempfile.TemporaryDirectory(prefix="blue-retrospective-") as directory:
                output = Path(directory).resolve() / "findings.json"
                context += ("\n" + knowledge.PROMPT + "\n단일 역할 실행에서 기록할 교훈이나 실제 검사 결과가 있으면 "
                            + str(output) + "에 antipatterns, lesson_checks를 포함한 JSON 객체를 저장한다. "
                            "실행기에서 쓸 수 없으면 결과 본문에 포함해 조정자에게 전달한다.")
                if graph_context and args.role in graph_knowledge.ANALYSIS_ROLES:
                    context += "\n" + graph_knowledge.ANALYSIS_PROMPT + "\n같은 결과 파일에 graph_candidate를 포함한다."
                findings = {}
                capture = findings if graph_context and args.role in graph_knowledge.ANALYSIS_ROLES else None
                code = run_role(runtime, args.role, task, root, context, args.skill, observer, capture)
                if output.is_file() and output.resolve() == output:
                    findings.update(workspace.read_object(output))
                if findings:
                    analysis = graph_knowledge.record_analysis(findings, run_id, args.role)
                    if analysis:
                        activity.external_event(db, run_id, "run", workers.message(
                            worker, "지식 후보", json.dumps(analysis, ensure_ascii=False)), sys.stderr)
                    project = root.relative_to(catalog_root or pinned or root).as_posix()
                    with db:
                        knowledge.record_checks(db, run_id, run_id, args.role, memory, findings)
                        knowledge.save(db, project, run_id, run_id, knowledge.proposals(findings.get("antipatterns")), args.role)
                        knowledge.retrospective(db, run_id)
        except (ValueError, OSError, KeyboardInterrupt) as exc:
            activity.external_event(db, run_id, "run", workers.message(worker, "중단", str(exc)), sys.stderr)
            raise
        activity.external_event(db, run_id, "run", workers.message(worker, f"종료 코드 {code}"), sys.stderr)
        return code
    finally:
        db.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError) as exc:
        sys.exit(f"blue-harness: {exc}")
