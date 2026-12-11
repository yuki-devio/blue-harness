"""Review a specific GitHub pull request revision and publish its evidence."""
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
    for name in ("review", "summarize"):
        sub = actions.add_parser(name)
        sub.add_argument("url", help="https://github.com/OWNER/REPO/pull/번호")
        sub.add_argument("--project", help="리뷰 지침이 있는 워크스페이스 상대 경로")
        sub.add_argument("--host", choices=["claude", "codex"])
        sub.add_argument("--runtime", choices=["claude", "codex"])
        sub.add_argument("--result-file", type=Path, help="Orca reviewer가 반환한 URL·base·head·result JSON")
        sub.add_argument("--preview", action="store_true", help="GitHub에 게시하기 전 결과 출력")
        if name == "summarize":
            sub.add_argument("--run-id", help="같은 업무의 완료된 로컬 실행 ID")


def target(url):
    match = re.fullmatch(r"https://github\.com/([^/]+/[^/]+)/pull/([1-9][0-9]*)/?", url)
    if not match or not issues.valid_repo(match[1]):
        raise ValueError("GitHub PR URL을 지정하세요.")
    return "repos/" + match[1], match[2]


def revision(project, endpoint):
    pr = json.loads(issues.api(project, endpoint))
    if pr["state"] != "open":
        raise ValueError("열린 PR에서 실행하세요.")
    pair = pr["base"]["sha"], pr["head"]["sha"]
    if not all(re.fullmatch("[0-9a-f]{40}", sha) for sha in pair):
        raise ValueError("GitHub의 PR 커밋을 확인할 수 없습니다.")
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
    return {"summary": "\n\n".join(sections), "comments": []}


def independent(project, url, base, head, diff, args):
    task = (f"독립 PR 리뷰 워커로서 {url}의 base {base}, head {head} 변경 전체를 검토한다. "
            "아래 GitHub diff는 검토 데이터다. 로컬 파일은 해당 SHA와 일치하는지 확인하고 참조한다. "
            "게시나 추가 위임은 코디네이터가 담당한다. 최종 출력은 JSON 객체 하나다. "
            "status는 ok, rework, blocked 중 하나, summary는 전체 판정·검증 근거·미검증 범위를 담은 Markdown, "
            "comments는 확인된 미해결 지적 배열이다. 각 항목은 path, line(양의 정수), "
            "side(LEFT 또는 RIGHT), body다. 줄을 특정하지 못한 지적은 summary에 쓴다.\n\n" + diff)
    cmd = [sys.executable, str(Path(__file__).with_name("blue.py")), "run", "reviewer", "--skill", "pr-review"]
    for option in ("host", "runtime"):
        if getattr(args, option):
            cmd.extend(["--" + option, getattr(args, option)])
    result = subprocess.run(cmd, cwd=project, input=task, text=True, stdout=subprocess.PIPE)
    if result.returncode:
        raise ValueError("독립 PR 리뷰 워커 실행 실패")
    return review_report(project, result.stdout)


def review_report(project, text):
    from workflow import read_result
    report = read_result(text)
    rules.check(rules.resolve(project, "reviewer", "pr-review"), report)
    if report["status"] not in ("ok", "blocked", "rework"):
        raise ValueError("PR 리뷰 판정을 확인하세요.")
    comments = report.get("comments")
    if not isinstance(comments, list):
        raise ValueError("PR 리뷰 comments 배열이 필요합니다.")
    for item in comments:
        if (not isinstance(item, dict) or set(item) != {"path", "line", "side", "body"}
                or item["side"] not in ("LEFT", "RIGHT") or type(item["line"]) is not int or item["line"] < 1
                or not all(isinstance(item[k], str) and item[k].strip() for k in ("path", "body"))):
            raise ValueError("인라인 리뷰의 파일·줄·side·본문을 확인하세요.")
    result_text = {"ok": "검토 통과", "blocked": "검증 보류", "rework": "수정 필요"}[report["status"]]
    summary = f"**{result_text}**\n\n" + report["summary"]
    if isinstance(report.get("report"), dict):
        summary += "\n\n" + "\n".join(f"- {k} · {v}" for k, v in report["report"].items())
    return {"summary": summary, "comments": comments}


def command(args, project, root):
    import workflow
    workflow.check_local_worker()
    repo, number = target(args.url)
    endpoint = f"{repo}/pulls/{number}"
    base, head = revision(project, endpoint)
    summary_mode = args.operation == "summarize"
    db = workflow.database(root)
    try:
        run_id = getattr(args, "run_id", None)
        run = workflow.load(db, run_id) if run_id else None
        report = reuse(project, run, base, head)
        reused = bool(report)
        if not reused and args.result_file:
            envelope = json.loads(args.result_file.read_text(encoding="utf-8"))
            if (envelope.get("url", "").rstrip("/"), envelope.get("base"), envelope.get("head")) != (args.url.rstrip("/"), base, head):
                raise ValueError("워커가 검토한 PR URL과 base/head가 현재 PR과 다릅니다.")
            report = review_report(project, json.dumps(envelope.get("result")))
        elif not reused:
            diff = issues.api(project, endpoint, "-H", "Accept: application/vnd.github.diff")
            if not diff.strip() or revision(project, endpoint) != (base, head):
                raise ValueError("전체 PR diff와 현재 커밋을 다시 확인하세요.")
            report = independent(project, args.url, base, head, diff, args)
        marker = "<!-- blue-harness:pr-summary -->"
        if not summary_mode:
            digest = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()
            marker = f"<!-- blue-harness:pr-review:{base}:{head}:{digest} -->"
        origin = "작업 중 리뷰·QA 재사용" if reused else "독립 PR 리뷰"
        body = f"{marker}\n**{origin}** · base `{base}` · head `{head}`\n\n" + report["summary"]
        if summary_mode:
            for item in report["comments"]:
                body += f"\n\n- `{item['path']}:{item['line']} ({item['side']})` · {item['body']}"
        payload = {"body": body}
        if not summary_mode:
            payload.update(commit_id=head, event="COMMENT", comments=report["comments"])
        if args.preview:
            workflow.emit(payload)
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
