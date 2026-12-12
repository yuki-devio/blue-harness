"""독립 작업의 사본을 실행하고 명시된 파일만 원래 작업 트리에 합친다."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
from uuid import uuid4

import activity
import knowledge
import rules
import ui_review
import workers
import workspace

PLUGIN = Path(__file__).resolve().parents[1]
MAX_ACTIVE = 3


def path_for(folder, name):
    path = Path(name)
    if (not path.parts or path.is_absolute() or path.as_posix() != name
            or any(v.casefold() in {".", "..", ".git", ".blue-harness"} for v in path.parts)):
        raise ValueError(f"배정할 프로젝트 상대 파일 경로를 확인하세요: {name}")
    target = folder / path
    if target.resolve() != target or (target.exists() and not target.is_file()):
        raise ValueError(f"일반 파일만 배정할 수 있습니다: {name}")
    return target


def plan(value, roles, folder):
    if not isinstance(value, dict) or not isinstance(value.get("contract"), str) or not value["contract"].strip():
        return None
    tasks = value.get("tasks")
    if not isinstance(tasks, list) or len(tasks) < 2 or not all(isinstance(t, dict) for t in tasks):
        return None
    selected = {}
    claimed = set()
    counts = {}
    for task in tasks:
        role = task.get("role")
        if (role not in roles or task.get("independent") is not True
                or not all(isinstance(task.get(k), str) and task[k].strip() for k in ("task", "verify"))):
            return None
        files = task.get("files")
        if not isinstance(files, list) or not files or not all(isinstance(n, str) for n in files):
            return None
        for name in files:
            path = path_for(folder, name)
            key = Path(str(path).casefold())
            if any(key == p or p in key.parents or key in p.parents for p in claimed):
                return None
            claimed.add(key)
        counts[role] = counts.get(role, 0) + 1
        lane = role if counts[role] == 1 else f"{role}-{counts[role]}"
        selected[lane] = {k: task[k] for k in ("role", "task", "verify", "files")}
    if set(counts) == set(roles):
        return dict(contract=value["contract"], tasks=selected, jobs={})
    return None


def fingerprint(path):
    if not path.exists():
        return None
    return [hashlib.sha256(path.read_bytes()).hexdigest(), stat.S_IMODE(path.stat().st_mode)]


def save(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as out:
        json.dump(value, out, ensure_ascii=False)
    Path(out.name).replace(path)


def job_folder(root, run, key):
    folder = workspace.state_dir(root) / "runtime/parallel" / run / key
    if folder != folder.resolve():
        raise ValueError("병렬 작업 경로를 확인하세요.")
    return folder


def prepare(root, run, source, lane, runtime, project_rules, project, memory):
    batch = run["parallel"]
    task = batch["tasks"][lane]
    role = task.get("role", lane)
    key = uuid4().hex[:16]
    folder = job_folder(root, run["id"], key)
    draft = folder / "work"
    draft.mkdir(parents=True)
    before = {}
    for name in task["files"]:
        origin = path_for(source, name)
        target = path_for(draft, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        if origin.exists():
            shutil.copy2(origin, target)
        before[name] = fingerprint(target)
    worker = dict(kind="cli", worker=key, parent=run["id"], step="implement-"+lane,
                  role=role, skill="implement-step", runtime=runtime)
    context = dict(task=task["task"], verify=task["verify"], files=task["files"], contract=batch["contract"],
                   source_directory=str(source), working_directory=str(draft), project_rules=project_rules,
                   work_issue=run.get("work_issue"), policy=run.get("applied_policies", []),
                   implementation_plan=run.get("implementation_plan", []))
    if task.get("resume"):
        context["resume"] = task["resume"]
    if role != "backend" and run.get("ui_source"):
        context["ui_source"] = run["ui_source"]
    if run.get("team_pins"):
        context["team_design_versions"] = run["team_pins"]
    if run.get("ui_change"):
        context["ui_change"] = run["ui_change"]
    if role != "backend" and run.get("ui_change", {}).get("level") == "visual":
        import visual_evidence
        context["visual_evidence_directory"] = str(visual_evidence.evidence_dir(root,run["id"]))
        context["capture_helper"] = str(PLUGIN/"scripts/ui_capture.py")
        context["visual_evidence"] = dict(directory=context["visual_evidence_directory"], instructions=visual_evidence.PROMPT)
    context.update(memory)
    context["assigned_roles"] = run.get("implementation_roles", [])
    if role != "backend" and (run.get("flags", {}).get("ui_review") or run.get("design_basis")):
        approved = run.get("approved_ui")
        if not approved:
            raise ValueError("화면 승인 전 클라이언트 워커를 시작할 수 없습니다.")
        ui_review.verify_board(approved)
        context["approved_ui"] = {k:approved[k] for k in ("path","revision","states")}
    save(folder / "job.json", dict(worker=worker, context=context, before=before, workflow=run["workflow"], project=project,
                                  designed_by=batch.get("designed_by")))
    return key


def launch(root, run_id, key):
    folder = job_folder(root, run_id, key)
    with (folder / "lease").open("a") as lease:
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        if (folder / "result.json").exists() or os.fstat(lease.fileno()).st_size:
            return
        with (folder / "worker.log").open("ab") as log:
            subprocess.Popen([sys.executable, str(Path(__file__).resolve()), str(root), run_id, key, str(lease.fileno())],
                             pass_fds=(lease.fileno(),), start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=log, stderr=log)
            lease.write("dispatched\n")
            lease.flush()


def discard(root, run):
    batch = run.pop("parallel", None)
    if batch:
        for key in batch["jobs"].values():
            (job_folder(root, run["id"], key) / "cancelled").touch()
    return batch


def result_if_ready(root, run_id, key):
    folder = job_folder(root, run_id, key)
    result = folder / "result.json"
    if result.exists():
        return workspace.read_object(result)
    with (folder / "lease").open("a") as lease:
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        if result.exists():
            return workspace.read_object(result)
        return dict(status="blocked", summary="병렬 워커가 결과 없이 종료됐습니다. 작업 사본과 로그를 확인하세요.")


def integrate(root, run, source):
    updates = []
    for key in run["parallel"]["jobs"].values():
        folder = job_folder(root, run["id"], key)
        job = workspace.read_object(folder / "job.json")
        for name, before in job["before"].items():
            original = path_for(source, name)
            draft = path_for(folder / "work", name)
            after = fingerprint(draft)
            current = fingerprint(original)
            if before == after or current == after:
                continue
            if current != before:
                raise ValueError(f"작업 중 원본이 변경되어 합류를 중단했습니다: {name}. 변경을 대조하고 재개하세요.")
            updates.append((draft, original))
    for draft, original in updates:
        if not draft.exists():
            original.unlink()
            continue
        original.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=original.parent, delete=False) as out:
            tmp = Path(out.name)
        try:
            shutil.copy2(draft, tmp)
            tmp.replace(original)
        finally:
            tmp.unlink(missing_ok=True)


def work(root, run_id, key):
    import blue
    import workflow
    folder = job_folder(root, run_id, key)
    job = workspace.read_object(folder / "job.json")
    context, worker = job["context"], job["worker"]
    with workflow.database(root) as db:
        def event(state, message):
            activity.external_event(db, run_id, job["workflow"], workers.message(worker, state, message,
                routed_by=job["designed_by"], location={"directory":str(folder / "work")}), quiet=True)
        event("오케스트레이터 배정", context["task"])
        try:
            text = "\n".join(p.read_text() for p in [PLUGIN/"AGENTS.md", PLUGIN/"agents/developer.md",
                PLUGIN/"agents"/(worker["role"]+".md"), PLUGIN/"skills/implement-step/SKILL.md"])
            prompt = (text + "\n담당 파일 사본만 편집한다. 원본 프로젝트는 읽기 전용 참조다. 승인된 API 계약·담당 범위가 바뀌면 decision으로 중단한다. "
                      "source_directory의 관련 AGENTS.md·CLAUDE.md 및 중첩 지침을 확인한다. 제품 원본에 직접 쓰거나 커밋·게시하지 않는다. 전체 프로젝트 테스트는 합류 후 QA가 수행한다. "
                      "JSON 객체로 status(ok/decision/blocked), summary, 필요한 question·reason·report를 반환한다.\n"
                      + knowledge.PROMPT + "\n" + json.dumps(context, ensure_ascii=False))
            response = blue.run_cli(worker["runtime"], folder/"work", prompt, writable=True, capture=True,
                                    observer=dict(root=str(root), run=run_id, source=job["workflow"], worker=worker,
                                                  visual_evidence=bool(context.get("visual_evidence"))),
                                    cancel_file=folder / "cancelled")
            if response.returncode:
                raise ValueError(f"실행기 종료 코드 {response.returncode}")
            result = workflow.read_result(response.stdout.decode())
            rules.check(context["project_rules"], result)
            if result["status"] not in ("ok", "decision", "blocked"):
                result["status"] = "blocked"
            outputs = {p.relative_to(folder/"work").as_posix() for p in (folder/"work").rglob("*") if p.is_file() or p.is_symlink()}
            if outputs - set(job["before"]):
                raise ValueError("담당 파일 밖에 변경이 있습니다: " + ", ".join(sorted(outputs-set(job["before"]))))
            with db:
                knowledge.record_checks(db, run_id, key, worker["role"], context, result)
            if result.get("antipatterns") and "project" in job:
                entries = knowledge.proposals(result["antipatterns"])
                with db:
                    knowledge.save(db, job["project"], run_id, key, entries, worker["role"])
        except Exception as exc:
            result = dict(status="blocked", summary=str(exc))
        event("완료 · 작업 사본 준비" if result["status"] == "ok" else "대기 · "+result["status"], result["summary"])
        save(folder/"result.json", result)


if __name__ == "__main__":
    work(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
