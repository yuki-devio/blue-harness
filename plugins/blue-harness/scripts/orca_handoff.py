"""Hand an independent user request from a live Dispatch to its own coordinator."""
import hashlib
import json
import os
import shlex
import re
import sys
from uuid import uuid4

import activity
import issues
import orca_tabs
import workspace
import profiles


def arguments(actions):
    forward = actions.add_parser("orca-forward", help="현재 워커의 별도 요청을 담당 총괄에 인계")
    for name in ("run", "task", "dispatch"):
        forward.add_argument("--source-" + name, required=True)
    forward.add_argument("--issue-url")
    forward.add_argument("--project", help="새 총괄이 사용할 등록 작업 폴더의 워크스페이스 상대 경로")
    forward.add_argument("--runtime", choices=("claude", "codex"))
    forward.add_argument("--retry-launch", action="store_true", help="이전 탭이 열리지 않았음을 확인한 후 같은 인계로 다시 시작")
    forward.add_argument("--label", required=True, help="탭에 표시할 짧은 작업명")
    forward.add_argument("--request", help="사용자가 맡긴 요청 전문. 생략하면 표준 입력을 사용")
    accept = actions.add_parser("orca-accept", help="새 총괄 탭에서 요청을 접수하고 독립 Run 생성")
    accept.add_argument("ticket")


def current():
    terminal = orca_tabs.command("terminal", "show")["terminal"]
    if not terminal.get("connected") or terminal.get("orphaned") or not terminal.get("handle"):
        raise ValueError("현재 Orca 터미널의 연결을 확인하세요.")
    return terminal["handle"]


def table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS orca_handoffs (
        ticket TEXT PRIMARY KEY, target TEXT NOT NULL, handle TEXT, run TEXT, label TEXT NOT NULL,
        issue TEXT, project TEXT NOT NULL, state TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS orca_handoff_requests (
        id TEXT PRIMARY KEY, ticket TEXT NOT NULL, source_run TEXT NOT NULL, source_dispatch TEXT NOT NULL,
        request TEXT NOT NULL, delivery TEXT NOT NULL)""")


def note(db, root, run, key, message):
    import workflow
    workflow.record_receipt(db, root, "orca:" + run, "orca-handoff", key, message)


def finished(db, run):
    marker = " | " + activity.COORDINATOR
    event = db.execute("SELECT message FROM events WHERE run=? AND instr(message,?)>0 ORDER BY seq DESC LIMIT 1",
                       ("orca:" + run, marker)).fetchone()
    return bool(event and json.loads(event[0].partition(marker)[2]).get("state") in {"completed", "failed", "cancelled"})


def recover_handle(db, ticket, label, issue, project):
    title = orca_tabs.title("총괄 준비", label, issue) + " " + ticket[:8]
    terminals = orca_tabs.command("terminal", "list", "--worktree", "path:" + project)["terminals"]
    matches = [t["handle"] for t in terminals if t.get("connected") and not t.get("orphaned") and t.get("title") == title]
    if len(matches) != 1:
        return None
    with db:
        db.execute("UPDATE orca_handoffs SET handle=?,state='opened' WHERE ticket=? AND state IN ('launching','opened')",
                   (matches[0], ticket))
    return matches[0]


def launch(db, ticket, label, issue, folder, runtime):
    # The command line contains only trusted text, the selected agent and a generated ticket.
    prompt = (f"Blue Harness 독립 총괄입니다. 설치된 blue.py workflow orca-accept {ticket} 명령을 지금 실행하세요. "
              "반환된 지시와 요청을 읽고 자신을 이 작업의 총괄로 소개한 뒤 실제 작업을 시작하세요.")
    title = orca_tabs.title("총괄 준비", label, issue) + " " + ticket[:8]
    command = runtime + ' "' + prompt + '"'
    if profiles.current():
        profiles.check_target(folder)
        command = "env " + shlex.quote("BLUE_HARNESS_HOME=" + str(profiles.home())) + " " + shlex.quote(
            profiles.SCOPE_ENV + "=" + os.environ[profiles.SCOPE_ENV]) + " " + command
    result = orca_tabs.command("terminal", "create", "--worktree", "path:" + str(folder),
                               "--title", title, "--command", command)
    terminal = result.get("terminal", result)
    handle = terminal.get("handle") or result.get("terminalHandle")
    if not handle:
        handle = recover_handle(db, ticket, label, issue, str(folder))
    if not handle:
        raise ValueError(f"새 탭 생성 결과가 불확실합니다. Orca에서 인계 {ticket}의 탭을 확인하세요.")
    with db:
        db.execute("UPDATE orca_handoffs SET handle=?,state='opened' WHERE ticket=?", (handle, ticket))
    return handle


def submit(db, root, project, args, settings):
    import workflow
    request = args.request if args.request is not None else sys.stdin.read()
    if not request.strip() or not args.label.strip():
        raise ValueError("새 작업의 요청과 짧은 제목이 필요합니다.")
    dispatch = orca_tabs.command("orchestration", "dispatch-show", "--task", args.source_task)["dispatch"]
    if (dispatch.get("task_id") != args.source_task or dispatch.get("id") != args.source_dispatch
            or dispatch.get("run_id") != args.source_run or dispatch.get("assignee_handle") != current()
            or dispatch.get("completed_at") or dispatch.get("capability_revoked_at")
            or dispatch.get("status") in {"failed", "completed", "stopped", "cancelled", "superseded"}):
        raise ValueError("이 탭에 현재 배정된 Run·Task·Dispatch에서만 새 작업을 전달할 수 있습니다.")
    folder = workspace.local_path(root, args.project, directory=True) if args.project else project
    profiles.check_target(folder)
    if folder != root and root not in folder.parents:
        raise ValueError("--project에 원래 워크스페이스의 대상 프로젝트를 지정하세요.")
    url = args.issue_url.rstrip("/") if args.issue_url else None
    issues.check_issue_target(url)
    target = ("issue:" + issues.issue_key(url) if url else
              "task:" + hashlib.sha256((str(folder) + "\n" + request.strip()).encode()).hexdigest())
    ident = hashlib.sha256(json.dumps([target, args.source_run, args.source_dispatch, request]).encode()).hexdigest()
    runtime = args.runtime or settings(folder if (folder / ".blue-harness.json").exists() else root)[0]
    with workflow.lock(root, target, wait=True):
        prior = db.execute("""SELECT h.ticket,h.run,h.handle,q.delivery,h.state FROM orca_handoffs h
            JOIN orca_handoff_requests q ON q.ticket=h.ticket WHERE q.id=?""", (ident,)).fetchone()
        if prior:
            ticket, run, handle, delivery, state = prior
            if state in {"launching", "opened"} and (not handle or args.retry_launch):
                label, issue, location = db.execute("SELECT label,issue,project FROM orca_handoffs WHERE ticket=?", (ticket,)).fetchone()
                tabs = orca_tabs.command("terminal", "list")["terminals"]
                if not any(t.get("handle") == handle and t.get("connected") for t in tabs):
                    handle = recover_handle(db, ticket, label, issue, location)
                    if not handle and args.retry_launch:
                        handle = launch(db, ticket, label, issue, location, runtime)
                state = "opened" if handle else "launch_unconfirmed"
            return dict(ticket=ticket, run=run, terminal=handle, delivery=delivery, state=state)
        active = workflow.issue_context(db, root, url)["active"] if url else []
        if any(a["id"] == "orca:" + args.source_run for a in active):
            raise ValueError("현재 Run의 담당 이슈입니다. 범위 보충이나 우선순위 변경은 현재 총괄에 전달하세요.")
        if len(active) > 1 or any(a["coordinator"] != "orca" for a in active):
            return dict(state="existing_work", runs=active, message="기존 실행의 담당 세션에서 이어가세요.")
        run = active[0]["orca_run"] if active else None
        ticket = handle = None
        state = "launching"
        saved = db.execute("""SELECT ticket,handle,run,state FROM orca_handoffs
            WHERE target=? ORDER BY rowid DESC LIMIT 1""", (target,)).fetchone()
        if saved and (saved[2] == run or (not url and saved[2])):
            ticket, handle, run, state = saved
            if not url and run and finished(db, run):
                ticket = handle = run = None
                state = "launching"
        if run:
            info = orca_tabs.command("orchestration", "run-show", "--id", run)["run"]
            if info.get("id") != run or not info.get("coordinator_handle"):
                raise ValueError("기존 총괄의 Run을 확인할 수 없습니다.")
            handle, state = info["coordinator_handle"], "accepted"
        fresh = ticket is None
        ticket = ticket or uuid4().hex
        with db:
            if fresh:
                db.execute("INSERT INTO orca_handoffs VALUES(?,?,?,?,?,?,?,?)",
                           (ticket, target, handle, run, args.label, url, str(folder), state))
            db.execute("INSERT INTO orca_handoff_requests VALUES(?,?,?,?,?,?)",
                       (ident, ticket, args.source_run, args.source_dispatch, request, "sending" if run else "queued"))
        if run:
            # Orca inbox data never becomes terminal shell input.
            orca_tabs.command("orchestration", "send", "--to", "run:" + run, "--subject",
                              orca_tabs.title("새 요청", args.label, url), "--body", request, "--type", "status")
            with db:
                db.execute("UPDATE orca_handoff_requests SET delivery='sent' WHERE id=?", (ident,))
        elif fresh:
            handle = launch(db, ticket, args.label, url, folder, runtime)
            state = "opened"
        note(db, root, args.source_run, ident, f"별도 작업 인계 · {args.label} · {ticket} · {state}")
        return dict(ticket=ticket, run=run, terminal=handle, state=state, delivery="sent" if run else "queued")


def accept(db, root, token):
    import workflow
    row = db.execute("SELECT target,handle,run,label,issue,project FROM orca_handoffs WHERE ticket=?", (token,)).fetchone()
    if not row or not re.fullmatch("[a-f0-9]{32}", token):
        raise ValueError("이 워크스페이스에 등록된 인계 번호를 확인하세요.")
    target = row[0]
    with workflow.lock(root, target, wait=True):
        handle, run, label, issue, project, state = db.execute(
            "SELECT handle,run,label,issue,project,state FROM orca_handoffs WHERE ticket=?", (token,)).fetchone()
        profiles.check_target(project)
        issues.check_issue_target(issue)
        if not handle:
            handle = recover_handle(db, token, label, issue, project)
        if current() != handle:
            raise ValueError("인계 요청을 받은 새 총괄 탭에서 접수하세요.")
        if state == "redirected":
            return dict(state="redirected", run=run, message="기존 총괄로 인계된 작업입니다.")
        if run and finished(db, run):
            return dict(state="finished", run=run, message="이미 종료된 작업입니다. 새 Task를 배정하지 마세요.")
        active = workflow.issue_context(db, root, issue)["active"] if issue else []
        if any(a["id"] != "orca:"+str(run) for a in active):
            if len(active) != 1 or active[0]["coordinator"] != "orca":
                return dict(state="existing_work", runs=active, message="기존 실행을 확인하세요. 이 탭에서 새 Run을 만들지 마세요.")
            existing = active[0]["orca_run"]
            entries = list(db.execute("SELECT id, request FROM orca_handoff_requests WHERE ticket=? AND delivery='queued'", (token,)))
            for ident, request in entries:
                with db:
                    db.execute("UPDATE orca_handoff_requests SET delivery='sending' WHERE id=?", (ident,))
                orca_tabs.command("orchestration", "send", "--to", "run:"+existing, "--type", "status",
                                  "--subject", label, "--body", request)
                with db:
                    db.execute("UPDATE orca_handoff_requests SET delivery='sent' WHERE id=?", (ident,))
            with db:
                db.execute("UPDATE orca_handoffs SET state='redirected',run=? WHERE ticket=?", (existing, token))
            return dict(state="redirected", run=existing, message="기존 총괄에 연결했습니다. 별도 Run을 만들지 마세요.")
        requests = db.execute("SELECT request FROM orca_handoff_requests WHERE ticket=? AND delivery IN ('accepted','queued') ORDER BY rowid", (token,)).fetchall()
        if not run:
            objective = f"{label} [blue-handoff {token}]"
            # A lost run-create reply still has a durable objective and owning terminal.
            opts = []
            while True:
                page = orca_tabs.command("orchestration", "run-list", *opts)
                match = next((r for r in page["runs"] if r.get("objective") == objective and r.get("coordinator_handle") == handle), None)
                if match or not page.get("nextCursor"):
                    break
                opts = ["--cursor", str(page["nextCursor"])]
            created = match or orca_tabs.command("orchestration", "run-create", "--objective", objective)["run"]
            if created.get("coordinator_handle") != handle or not created.get("id"):
                raise ValueError("새 총괄 탭과 생성한 Run의 소유권을 확인하세요.")
            run = created["id"]
            with db:
                db.execute("UPDATE orca_handoffs SET run=?,state='accepted' WHERE ticket=?", (run, token))
                if issue:
                    workflow.store_run_issue(db, "orca:"+run, issue, "assigned")
                message = activity.COORDINATOR + json.dumps(dict(state="started", task=label), ensure_ascii=False)
                activity.external_event(db, "orca:"+run, "Orca", message, stream=sys.stderr)
            orca_tabs.apply(run, label, issue)
        with db:
            db.execute("UPDATE orca_handoff_requests SET delivery='accepted' WHERE ticket=? AND delivery='queued'", (token,))
        note(db, root, run, token, "새 총괄이 독립 작업 접수 · " + label)
        return dict(state="coordinate", run=run, terminal=handle, issue=issue, project=project,
                    requests=[r[0] for r in requests], instructions=
                    "현재 세션이 이 작업의 총괄임을 알린다. 기존 Task와 Dispatch를 확인해 중복을 피하고 "
                    "orca-workflow에 따라 이 Run에서 실제 Task를 만들고 필요한 워커를 배정·감독한다.")
