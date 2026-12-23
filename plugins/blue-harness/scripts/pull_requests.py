"""GitHub PR의 검토 대상 커밋을 확인하고 리뷰 결과를 게시한다."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import issues
import rules


def git(project, *args):
    proc = subprocess.run(["git", *args], cwd=project, capture_output=True)
    return proc.stdout if proc.returncode == 0 else None


def patch_id(project, base, head=None):
    args = ["diff", "--binary", "--full-index", "--no-ext-diff", "--no-textconv",
            "--no-renames", "--no-color", "--ignore-submodules=none", base]
    if head:
        args.append(head)
    patch = git(project, *args, "--")
    return hashlib.sha256(patch).hexdigest() if patch is not None else None


def snapshot(project):
    # Only whole-repository reviews can cover a whole PR. Untracked product files
    # and submodule dirt cannot reliably be represented by a parent-tree patch.
    if git(project, "rev-parse", "--show-prefix") != b"\n":
        return None
    others = git(project, "ls-files", "--others", "--exclude-standard", "-z")
    if others is None or any(p and not p.startswith(b".blue-harness/runtime/") for p in others.split(b"\0")):
        return None
    base = git(project, "rev-parse", "--verify", "HEAD")
    if base:
        base = base.decode().strip()
        digest = patch_id(project, base)
        if digest:
            return {"base": base, "patch": digest}


def arguments(commands):
    pr = commands.add_parser("pr", help="GitHub PR 리뷰와 생성 요약")
    actions = pr.add_subparsers(dest="operation", required=True)
    for name in ("review", "summarize", "context", "branch-review"):
        sub = actions.add_parser(name)
        sub.add_argument("url", help="PR URL, 번호, owner/repo#번호 또는 branch-review의 Git ref")
        sub.add_argument("--project", help="리뷰 지침이 있는 워크스페이스 상대 경로")
        sub.add_argument("--host", choices=["claude", "codex"])
        sub.add_argument("--runtime", choices=["claude", "codex"])
        if name == "review":
            sub.add_argument("--result-file", type=Path, help="Orca reviewer가 반환한 URL·base·head·result JSON")
        if name == "branch-review":
            sub.add_argument("--base", help="직접 지정하는 비교 기준 Git 커밋")
        sub.add_argument("--preview", action="store_true", help="GitHub에 게시하기 전 결과 출력")
        if name == "summarize":
            sub.add_argument("--run-id", help="같은 업무의 완료된 로컬 실행 ID")


def target(url):
    match = re.fullmatch(r"https://github\.com/([^/]+/[^/]+)/pull/([1-9][0-9]*)/?", url)
    if not match or not issues.valid_repo(match[1]):
        raise ValueError("GitHub PR URL을 지정하세요.")
    return "repos/" + match[1], match[2]


def normalize_url(project, value):
    if re.fullmatch(r"#?[1-9][0-9]*", value):
        repo = issues.repository(project, {})
        return f"https://github.com/{repo}/pull/{value.lstrip('#')}"
    match = re.fullmatch(r"([^/]+/[^/#]+)#([1-9][0-9]*)", value)
    if match and issues.valid_repo(match[1]):
        return f"https://github.com/{match[1]}/pull/{match[2]}"
    return value.rstrip("/")


def registered_repository(project, repo, scope):
    if not scope:
        return project
    import profiles
    matches = []
    for item in scope["repositories"].values():
        folder = Path(item["path"])
        try:
            if issues.repository(folder, {}).casefold() == repo[len("repos/"):].casefold():
                matches.append(folder)
        except ValueError:
            continue
    if len(matches) != 1:
        raise ValueError("PR의 GitHub 저장소에 해당하는 등록 프로젝트를 하나로 확인하세요.")
    profiles.check_target(matches[0])
    return matches[0]


def revision(project, endpoint, metadata=None, allow_merged=False):
    pr = json.loads(issues.api(project, endpoint))
    merged = pr.get("state") == "closed" and pr.get("merged") is True
    if pr["state"] != "open" and not (allow_merged and merged):
        raise ValueError("열린 PR 또는 병합된 PR을 지정하세요.")
    pair = pr["base"]["sha"], pr.get("merge_commit_sha") if merged else pr["head"]["sha"]
    if not all(re.fullmatch("[0-9a-f]{40}", sha) for sha in pair):
        raise ValueError("GitHub의 PR 커밋을 확인할 수 없습니다.")
    if metadata is not None:
        metadata.update(title=pr.get("title", ""), body=pr.get("body") or "", merged=merged,
                        original_head=pr["head"]["sha"], base_ref=pr["base"].get("ref"))
    return pair


def reuse(project, run, base, head):
    if not run or run.get("state") != "completed":
        return None
    history = run["history"]
    review = next((s for s in reversed(history) if s["step"] == "review"), {})
    qa = next((s for s in reversed(history) if s["step"] == "qa"), {})
    stamp = review.get("snapshot")
    if not stamp or qa.get("snapshot") != stamp or not qa.get("evidence"):
        return None
    if review["status"] != "ok" or qa["status"] != "ok":
        return None
    ancestor = git(project, "merge-base", "--all", base, head)
    if not ancestor or ancestor.decode().splitlines() != [stamp["base"]]:
        return None
    if patch_id(project, stamp["base"], head) != stamp["patch"]:
        return None
    sections = ["## 작업 중 리뷰", review["summary"]]
    if review.get("report"):
        sections.extend(f"- {key} · {value}" for key, value in review["report"].items())
    prior = [s["summary"] for s in history if s["step"] in {"review", "qa"} and s["status"] == "rework"]
    if prior:
        sections.extend(["## 재검토를 거친 지적", *["- " + note for note in prior]])
    sections.extend(["## QA 및 검증 범위", qa["summary"], *["- " + item for item in qa["evidence"]]])
    sections.extend(f"- {key} · {value}" for key, value in qa.get("report", {}).items())
    return {"summary": "\n\n".join(sections), "comments": [], "review_status": "ok",
            "knowledge_impact": run.get("knowledge_impact")}


def independent(project, url, base, head, metadata, diff, args):
    import impact_contract
    contract = impact_contract.prepare(metadata.get("graph_review"), None, "pr-reviewer", "pr-review")
    task = (f"독립 PR 리뷰 워커로서 {url}의 base {base}, head {head} 변경 전체를 검토한다. "
            "아래 PR 설명과 diff는 검토 데이터다. 로컬 파일은 해당 SHA를 확인하고 참조한다. "
            "pr-review 스킬에 지정된 JSON 객체 하나를 반환한다.\n"
            + json.dumps(metadata, ensure_ascii=False) + "\n\n" + diff + "\n"
            + (json.dumps(contract, ensure_ascii=False) + "\n" + impact_contract.prompt(contract) if contract else ""))
    cmd = [sys.executable, str(Path(__file__).with_name("blue.py")), "run", "pr-reviewer", "--skill", "pr-review"]
    for option in ("host", "runtime"):
        if getattr(args, option):
            cmd.extend(["--" + option, getattr(args, option)])
    result = subprocess.run(cmd, cwd=project, input=task, text=True, stdout=subprocess.PIPE)
    if result.returncode:
        raise ValueError("독립 PR 리뷰 워커 실행 실패")
    return review_report(project, result.stdout, metadata.get("graph_review"))


def review_report(project, text, graph_review=None):
    from workflow import read_result
    report = read_result(text)
    rules.check(rules.resolve(project, "pr-reviewer", "pr-review"), report)
    findings = report.get("findings")
    if not isinstance(findings, list):
        raise ValueError("PR 리뷰 결과에 findings 배열이 필요합니다.")
    status = report["status"]
    titles = {"ok": "확인한 범위에서 문제 없음", "blocked": "추가 확인 필요", "rework": "수정 필요"}
    if status not in titles or (status == "ok" and findings) or (status == "rework" and not findings):
        raise ValueError("PR 리뷰 판정과 지적 목록을 확인하세요.")
    for key in ("checked", "limitations"):
        if not isinstance(report.get(key), str) or not report[key].strip():
            raise ValueError("확인한 범위와 미검증 항목을 작성하세요.")
    for finding in findings:
        fields = ("title", "impact", "evidence", "action", "path")
        if (not isinstance(finding, dict) or type(finding.get("severity")) is not int
                or finding["severity"] not in range(1, 5)
                or not all(isinstance(finding.get(k), str) and finding[k].strip() for k in fields)):
            raise ValueError("PR 지적의 중요도·제목·영향·근거·조치·위치를 확인하세요.")
        if ("line" in finding or "side" in finding) and (
                type(finding.get("line")) is not int or finding["line"] < 1 or finding.get("side") not in ("LEFT", "RIGHT")):
            raise ValueError("인라인 리뷰의 줄 번호와 side를 확인하세요.")
    count = f" · 지적 {len(findings)}건" if findings else ""
    sections = [f"## PR 리뷰 · {titles[status]}{count}", report["summary"]]
    comments = []
    levels = {4: "치명적", 3: "높음", 2: "보통", 1: "낮음"}
    for n, item in enumerate(sorted(findings, key=lambda f: -f["severity"]), 1):
        title = f"{n}. [{levels[item['severity']]}] {item['title']}"
        details = (f"**발생 조건과 영향** · {item['impact']}\n\n**판단 근거** · {item['evidence']}"
                   f"\n\n**수정 및 확인 방법** · {item['action']}")
        location = item["path"]
        if "line" in item:
            location += ":" + str(item["line"])
            comments.append(dict(path=item["path"], line=item["line"], side=item["side"], body=title + "\n\n" + details))
            sections.append(f"{title} · `{location}`")
        else:
            sections.append(f"{title} · `{location}`\n\n{details}")
    sections.extend(["### 검증 범위", "**확인한 내용** · " + report["checked"], "**미검증** · " + report["limitations"]])
    if "report" in report and not isinstance(report["report"], dict):
        raise ValueError("프로젝트 검토 항목은 report 객체에 작성하세요.")
    if report.get("report"):
        sections.append("### 프로젝트 검토 항목\n" + "\n".join(f"- {k} · {v}" for k, v in report["report"].items()))
    plan = None
    if graph_review:
        import impact_contract
        contract = impact_contract.prepare(graph_review, None, "pr-reviewer", "pr-review")
        try:
            plan = impact_contract.apply(contract, report)
        except impact_contract.UnresolvedImpact as exc:
            plan = exc.plan
            status = "blocked"
            sections[0] = f"## PR 리뷰 · {titles[status]}{count}"
            sections.append(str(exc))
    return {"summary": "\n\n".join(sections), "comments": comments, "review_status": status,
            "knowledge_impact": plan, "findings": findings, "checked": report["checked"], "limitations": report["limitations"]}


def commit_available(project, sha):
    return subprocess.run(["git", "-C", str(project), "cat-file", "-e", sha + "^{commit}"],
                          capture_output=True).returncode == 0


def ensure_pr_objects(project, number, base, head):
    if not commit_available(project, head):
        subprocess.run(["git", "-C", str(project), "fetch", "--no-tags", "--no-write-fetch-head", "origin",
                        "refs/pull/" + number + "/head"], capture_output=True, timeout=60)
    for sha in (base, head):
        if not commit_available(project, sha):
            subprocess.run(["git", "-C", str(project), "fetch", "--no-tags", "--no-write-fetch-head", "origin", sha],
                           capture_output=True, timeout=60)
        if not commit_available(project, sha):
            raise ValueError("PR commit object unavailable: " + sha)


def local_report(root, project, target, base, head, graph, report):
    import workflow
    import reports
    from contextlib import closing
    data = {"target": target, "base": base, "head": head, "graph_result_id": graph.get("result_id") if graph else None,
            "graph_status": graph.get("status") if graph else "unavailable", "graph_conforms": graph.get("conforms") if graph else None,
            "graph_check": {key: graph.get(key) for key in ("status", "result_id", "conforms", "reason", "limitations")} if graph else None,
            "review": report}
    key = "review:" + hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]
    with closing(workflow.database(root)) as db, db:
        directory = reports.directory(db)
        digest = reports.store(db, directory, key, "pr-review", report.get("review_status", "summary"), data)
    return str(reports.file_path(directory, digest))


def apply_graph_check(report, graph):
    """Use the machine verdict for all review publication paths."""
    import impact_contract
    unresolved = impact_contract.unresolved_ids(report.get("knowledge_impact"))
    if unresolved and report.get("review_status") != "rework":
        report["review_status"] = "blocked"
        report["summary"] = report["summary"].replace(
            "## PR 리뷰 · 확인한 범위에서 문제 없음", "## PR 리뷰 · 추가 확인 필요", 1)
    if graph is None:
        return report
    status = graph.get("status")
    conforms = graph.get("conforms")
    complete = status == "ok" and conforms is True
    if not complete and report.get("review_status") != "rework":
        report["review_status"] = "blocked"
        report["summary"] = report["summary"].replace(
            "## PR 리뷰 · 확인한 범위에서 문제 없음", "## PR 리뷰 · 추가 확인 필요", 1)
    # The detailed limitations and source paths remain in the local report.
    # GitHub receives the status and the scope of the missing verification.
    shown_status = status if status in {"ok", "incomplete", "unavailable"} else "unavailable"
    validation = {True: "적합", False: "부적합", None: "미확인"}.get(conforms, "미확인")
    note = f"### 지식 그래프 검증\n\n상태 `{shown_status}` · 규칙 검증 {validation}"
    if not complete:
        limitation = {
            "unavailable": "승인된 Spec과 대상 커밋의 지식 그래프 및 규칙 검증 결과를 확보하지 못했습니다.",
            "incomplete": "승인된 Spec, 대상 커밋의 관계·근거 또는 적용 규칙의 확인 범위가 불완전합니다.",
            "ok": "대상 커밋의 지식 그래프 규칙 또는 원문 근거 검증에 적합 판정을 받지 못했습니다.",
        }[shown_status]
        note += "\n\n**추가 확인 필요** · " + limitation + " 로컬 검증 기록을 확인하세요."
    report["summary"] += "\n\n" + note
    return report


def publication_report(report, graph, summary_mode):
    """Registered review workers can read private sources; publish only structured verdicts."""
    if graph is None:
        return report
    status = report.get("review_status")
    titles = {"ok": "확인한 범위에서 문제 없음", "blocked": "추가 확인 필요", "rework": "수정 필요"}
    if status in titles and report.get("reuse_available") is not False:
        title = "작업 중 리뷰·QA" if summary_mode else "PR 리뷰"
        summary = f"## {title} · {titles[status]}"
        if not summary_mode:
            summary += f" · 지적 {len(report.get('findings', []))}건"
    else:
        summary = "현재 PR 변경분과 일치하는 완료된 작업 리뷰·QA 기록을 확인할 수 없습니다."
    summary += "\n\n상세 검토 결과와 근거는 로컬 검증 기록을 확인하세요."
    public = {"summary": summary, "comments": [], "review_status": status}
    return apply_graph_check(public, graph)


def branch_review(args, project, root):
    import profiles
    import graph_knowledge as graph
    import workflow
    scope = profiles.current()
    if not scope:
        raise ValueError("브랜치 지식 검토에는 등록된 프로젝트가 필요합니다.")
    _, common = profiles.repository(project)
    repo_id, repo = next((key, item) for key, item in scope["repositories"].items()
                         if item["common_dir"] == str(common))
    name = args.url
    if name.startswith("-") or not name:
        raise ValueError("실제 Git ref를 지정하세요.")
    configured = repo["integration_ref"]
    ref = configured if name == configured or name == configured.split("/", 3)[-1] or configured.endswith("/" + name) else name
    if ref == configured:
        graph.refresh_integration_ref(repo)
    head = profiles.git(project, "rev-parse", "--verify", ref + "^{commit}")
    base = profiles.git(project, "rev-parse", "--verify", args.base + "^{commit}") if args.base else graph.branch_review_base(scope, repo_id, ref)
    if not base:
        base = profiles.git(project, "rev-list", "--max-parents=0", "--reverse", head).splitlines()[0]
    metadata = dict(title=f"{ref} 통합 브랜치 검토", body="이전 정상 검증 기준부터 실제 현재 커밋까지의 변경 및 전체 적용 정책을 검토한다.",
                    graph_review=graph.compact(graph.pr_candidate(scope, project, base, head, ref)))
    diff = profiles.git(project, "diff", base, head)
    report = independent(project, ref, base, head, metadata, diff, args)
    checked = metadata["graph_review"]
    apply_graph_check(report, checked)
    if profiles.git(project, "rev-parse", "--verify", ref + "^{commit}") != head:
        raise ValueError("검토 중 브랜치가 변경됐습니다. 최신 커밋으로 다시 검토하세요.")
    path = local_report(root, project, ref, base, head, checked, report)
    record = dict(status=report["review_status"], evidence=path, findings=report["findings"])
    synchronization = graph.sync(scope) if ref == configured else None
    receipt = graph.integration_receipt(scope, repo_id, ref, base, head, checked["result_id"], record)
    workflow.emit(dict(ref=ref, base=base, head=head, status=report["review_status"], report_path=path,
                       receipt_id=receipt, graph_result_id=checked["result_id"], report=report["summary"], synchronization=synchronization))


def command(args, project, root):
    import workflow
    workflow.check_local_worker()
    if args.operation == "branch-review":
        return branch_review(args, project, root)
    args.url = normalize_url(project, args.url)
    repo, number = target(args.url)
    issues.check_repository(repo[len("repos/"):])
    endpoint = f"{repo}/pulls/{number}"
    import profiles
    import graph_knowledge
    scope = profiles.current()
    project = registered_repository(project, repo, scope)
    metadata = {}
    base, head = revision(project, endpoint, metadata, allow_merged=args.operation != "summarize")
    merged = metadata["merged"]
    graph_check = None
    if scope:
        try:
            ensure_pr_objects(project, number, base, head)
            full_graph = graph_knowledge.pr_candidate(scope, project, base, head,
                                                      metadata["title"] + " " + metadata["body"])
            metadata["graph_review"] = graph_knowledge.compact(full_graph)
            graph_check = full_graph
        except Exception as exc:
            graph_check = {"status": "unavailable", "reason": str(exc)}
        graph_check = {key: graph_check.get(key) for key in ("status", "result_id", "conforms", "reason", "limitations")}
        metadata["graph_check"] = {key: graph_check[key] for key in ("status", "conforms")}
        print(json.dumps({"graph_check": graph_check}), file=sys.stderr)
    summary_mode = args.operation == "summarize"
    if args.operation == "context":
        diff = profiles.git(project, "diff", base, head) if merged else issues.api(project, endpoint, "-H", "Accept: application/vnd.github.diff")
        if revision(project, endpoint, allow_merged=True) != (base, head):
            raise ValueError("PR revision changed during context retrieval.")
        workflow.emit(dict(url=args.url, base=base, head=head, metadata=metadata, diff=diff))
        return
    db = workflow.database(root)
    try:
        run_id = getattr(args, "run_id", None)
        if graph_check:
            with db:
                db.execute("""CREATE TABLE IF NOT EXISTS pr_graph_checks(
                    id INTEGER PRIMARY KEY,url TEXT,base TEXT,head TEXT,run TEXT,result TEXT,checked_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
                db.execute("INSERT INTO pr_graph_checks(url,base,head,run,result) VALUES(?,?,?,?,?)",
                           (args.url, base, head, run_id, json.dumps(graph_check, ensure_ascii=False)))
        heading = ""
        if summary_mode:
            run = workflow.load(db, run_id) if run_id else None
            report = reuse(project, run, base, head)
            heading = "**작업 중 리뷰·QA 재사용**\n\n" if report else "**PR 생성 요약**\n\n"
            if report is None:
                report = {"summary": "현재 PR 변경분과 일치하는 완료된 작업 리뷰·QA 기록을 확인할 수 없습니다.",
                          "comments": [], "reuse_available": False}
        elif args.result_file:
            envelope = json.loads(args.result_file.read_text(encoding="utf-8"))
            if (envelope.get("url", "").rstrip("/"), envelope.get("base"), envelope.get("head")) != (args.url.rstrip("/"), base, head):
                raise ValueError("워커가 검토한 PR URL과 base/head가 현재 PR과 다릅니다.")
            report = review_report(project, json.dumps(envelope.get("result")), metadata.get("graph_review"))
        else:
            diff = profiles.git(project, "diff", base, head) if merged else issues.api(project, endpoint, "-H", "Accept: application/vnd.github.diff")
            if not diff.strip() or revision(project, endpoint, allow_merged=merged) != (base, head):
                raise ValueError("전체 PR diff와 현재 커밋을 다시 확인하세요.")
            report = independent(project, args.url, base, head, metadata, diff, args)
        apply_graph_check(report, graph_check)
        if scope:
            report_path = local_report(root, project, args.url, base, head, graph_check, report)
            print(json.dumps({"local_report_path": report_path}, ensure_ascii=False), file=sys.stderr)
        else:
            report_path = None
        if merged:
            if revision(project, endpoint, allow_merged=True) != (base, head):
                raise ValueError("Merged PR revision changed during review.")
            workflow.emit(dict(url=args.url, base=base, merged_commit=head, status=report.get("review_status"),
                               report=report["summary"], local_report_path=report_path))
            return
        marker = "<!-- blue-harness:pr-summary -->"
        if not summary_mode:
            digest = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()
            marker = f"<!-- blue-harness:pr-review:{base}:{head}:{digest} -->"
        public = publication_report(report, graph_check, summary_mode)
        revision_note = f"검토 기준 · base `{base[:12]}` · head `{head[:12]}`"
        body = f"{marker}\n{heading}{public['summary']}\n\n{revision_note}"
        payload = {"body": body}
        if not summary_mode:
            payload.update(commit_id=head, event="COMMENT", comments=public["comments"])
        if args.preview:
            if scope and revision(project, endpoint) != (base, head):
                raise ValueError("PR revision changed during graph validation; rerun against current commits.")
            workflow.emit(dict(payload, local_report_path=report_path) if report_path else payload)
            return
        with workflow.lock(root, "pr:" + endpoint):
            destination = f"{repo}/issues/{number}/comments" if summary_mode else endpoint + "/reviews"
            user = json.loads(issues.api(project, "user"))["id"]
            pages = json.loads(issues.api(project, destination, "--paginate", "--slurp"))
            existing = next((entry for page in pages for entry in page if entry["user"]["id"] == user
                             and (entry.get("body") or "").splitlines()[:1] == [marker]), None)
            if revision(project, endpoint) != (base, head):
                raise ValueError("리뷰 중 PR의 base 또는 head가 변경됐습니다. 최신 diff로 다시 실행하세요.")
            if existing and (not summary_mode or existing["body"] == body):
                receipt_url = existing["html_url"]
            else:
                method = "POST"
                if existing:
                    method, destination = "PATCH", f"{repo}/issues/comments/{existing['id']}"
                response = issues.api(project, destination, "-X", method, "--input", "-", payload=payload)
                receipt_url = json.loads(response)["html_url"]
            if run_id:
                workflow.record_receipt(db, root, run_id, "pr-review", "pr:" + head + ":" + receipt_url,
                                        f"GitHub PR 공유 · {args.url} · 게시 기록 {receipt_url}")
            print(receipt_url)
    finally:
        db.close()
