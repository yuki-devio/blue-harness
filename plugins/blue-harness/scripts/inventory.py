"""워크스페이스의 지침, 훅, 이슈 규칙과 적용 범위를 조사한다."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess

import issues

GUIDES = {"agent.md", "agents.md", "agents.override.md", "claude.md", "claude.local.md", "rule.md", "rules.md",
          "룰.md", "규칙.md", "에이전트.md", "클로드.md", "copilot-instructions.md", "contributing.md", "review.md"}
GIT_HOOKS = {"pre-commit", "commit-msg", "prepare-commit-msg", "post-commit", "pre-push", "post-checkout",
             "pre-rebase", "post-merge", "post-rewrite", "pre-merge-commit", "applypatch-msg", "pre-applypatch"}


def hook_details(path):
    try:
        with path.open("rb") as stream:
            hooks = json.loads(stream.read(1024 * 1024)).get("hooks", {})
        details = []
        for event, groups in hooks.items():
            if not isinstance(groups, list):
                continue
            matchers = set()
            purposes = []
            for group in groups:
                if not isinstance(group, dict):
                    continue
                if isinstance(group.get("matcher"), str):
                    matchers.add(group["matcher"])
                for handler in group.get("hooks", []):
                    command = handler.get("command") if isinstance(handler, dict) else None
                    if command == 'cat "$CLAUDE_PLUGIN_ROOT/AGENTS.md"':
                        purposes.append("프로젝트에서 따를 공통 개발 지침을 세션에 전달합니다.")
                    elif command == 'python3 "$CLAUDE_PLUGIN_ROOT/scripts/worker_hook.py"':
                        purposes.append("해당 활동을 워커의 실행 이력에 기록합니다.")
            details.append(dict(event=event, count=len(groups), matchers=sorted(matchers),
                                purpose=" ".join(dict.fromkeys(purposes))))
        return details
    except (ValueError, AttributeError, TypeError):
        return None


def describe(path, kind):
    with path.open("rb") as f:
        value = f.read(32768).decode("utf-8", "replace")
    lines = value.splitlines()
    if kind in {"이슈 설정", "하네스 규칙"}:
        try:
            obj = json.loads(value)
            if kind == "이슈 설정":
                return " · ".join(filter(None, [str(obj.get("repository", "")), str(obj.get("body_template", "")),
                    ", ".join(map(str, obj.get("labels", []))), " ".join(map(str, obj.get("instructions", []))) ]))[:400] or "프로젝트 이슈 양식"
            rules = []
            for group, entries in obj.items():
                if not isinstance(entries, dict):
                    continue
                for name, rule in ([("공통", entries)] if group == "common" else entries.items()):
                    if isinstance(rule, dict):
                        parts = [*rule.get("instructions", []), *rule.get("required_fields", []),
                                 *rule.get("instruction_files", [])]
                        if rule.get("template_file") or rule.get("template"):
                            parts.append(rule.get("template_file") or rule.get("template"))
                        rules.append(str(name) + " · " + ", ".join(map(str, parts)))
            return " / ".join(rules)[:450] or "프로젝트 하네스 규칙"
        except (ValueError, AttributeError, TypeError):
            return "설정 형식 확인 필요"
    if kind in {"Git 훅", "훅 스크립트"}:
        comment = next((s.lstrip("#/ ").strip() for s in lines[:12] if s.startswith(("# ", "// "))), "")
        return comment[:160] or f"{path.name} 시점에 호출하는 프로젝트 훅"
    if path.suffix in {".yaml", ".yml", ".toml"} or lines[:1] == ["---"]:
        keys = re.findall(r'(?im)^\s*(?:-\s*)?(description|about|labels|label|paths|globs|title|name)\s*[:=]\s*(.+)$', value)
        info = " · ".join(f"{k}: {v.strip()}" for k,v in keys[:10])
        if info:
            return info[:420]
    content = []
    for line in lines:
        line = line.strip()
        if line and not line.startswith(("#", "<", "```", "---", "[!", "![")):
            content.append(line.lstrip("-* ")[:160])
        if len(content) == 3:
            break
    return " · ".join(content)[:360] or next((s.lstrip("# ").strip() for s in lines if s.startswith("# ")), path.stem)


def scan(root, index, config, refresh, cached):
    import workspace
    records = []
    boundaries = {root / p["path"] for p in index["projects"]}
    ignored = {root / p for p in index["linked_worktrees"]}
    repos = {}
    plugin_roots = set()

    def add(group, kind, path, scope, summary=None):
        if path.is_symlink() or not path.is_file() or path.resolve() != path:
            return
        owner = workspace.owner_of(scope, boundaries) or root
        extra = {}
        if kind == "훅 설정":
            events = hook_details(path)
            if events == []:
                return
            info = "설정 형식 확인 필요" if events is None else " / ".join(e["event"] for e in events)
            extra["hook_events"] = events or []
        else:
            info = describe(path, kind) if summary is None else summary
        records.append(dict(group=group, kind=kind, project=owner.relative_to(root).as_posix(),
                            scope=scope.relative_to(root).as_posix(), path=path.relative_to(root).as_posix(),
                            summary=info, **extra))

    for parent, dirs, files in os.walk(root):
        folder = Path(parent)
        hidden = set(dirs)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in workspace.SKIP
                         and not (folder/d).is_symlink() and folder/d not in ignored)
        if any((folder / tag / "plugin.json").is_file() for tag in (".claude-plugin", ".codex-plugin")):
            plugin_roots.add(folder)
        if ".git" in hidden or ".git" in files:
            hooks_path = subprocess.run(["git", "config", "--path", "--get", "core.hooksPath"],
                                        cwd=folder, capture_output=True, text=True).stdout.strip()
            if hooks_path:
                configured = (folder / hooks_path).resolve()
                if root in (configured, *configured.parents) and configured.is_dir():
                    for hook in sorted(configured.iterdir()):
                        if hook.name in GIT_HOOKS:
                            add("hooks", "Git 훅", hook, folder)
        if (folder / ".git").exists() or (folder / ".blue-harness/issues.json").is_file():
            try:
                repo = issues.repository(folder, issues.issue_format(folder))
                repos[folder.relative_to(root).as_posix()] = repo
            except (ValueError, OSError):
                pass
        for name in sorted(files):
            path = folder / name
            if name in {"Jenkinsfile", ".gitlab-ci.yml"}:
                add("automation", "CI 워크플로우", path, folder)
            elif name.lower() in GUIDES:
                add("guides", "폴더 지침", path, folder)
            elif (folder.name == "agents" and path.suffix == ".md"):
                add("agents", "에이전트", path, folder.parent)
            elif name.lower() == "skill.md" and folder.parent.name == "skills":
                add("agents", "스킬", path, folder.parent.parent)
            elif folder.name == "hooks" and name == "hooks.json":
                add("hooks", "훅 설정", path, folder.parent)
            elif folder.name == "rules" and path.suffix == ".md":
                add("guides", "규칙 문서", path, folder)
        for host, pattern, group, kind in (
            (".claude", "CLAUDE.md", "guides", "폴더 지침"), (".claude", "agents/**/*.md", "agents", "에이전트"), (".codex", "agents/*.toml", "agents", "에이전트"),
            (".agents", "skills/*/SKILL.md", "agents", "스킬"), (".claude", "skills/*/SKILL.md", "agents", "스킬"),
            (".github", "agents/*.agent.md", "agents", "에이전트"),
            (".claude", "hooks.json", "hooks", "훅 설정"),
            (".claude", "rules/**/*.md", "guides", "조건부 규칙"), (".cursor", "rules/**/*.mdc", "guides", "조건부 규칙"),
            (".github", "instructions/*.instructions.md", "guides", "조건부 규칙"),
            (".github", "copilot-instructions.md", "guides", "저장소 지침"),
            (".claude", "settings*.json", "hooks", "훅 설정"), (".codex", "hooks.json", "hooks", "훅 설정"),
            (".github", "ISSUE_TEMPLATE*", "issues", "이슈 양식"), (".github", "ISSUE_TEMPLATE/*", "issues", "이슈 양식"),
            (".github", "labels.y*ml", "issues", "라벨 정의"), (".blue-harness", "issues.json", "issues", "이슈 설정"),
            (".blue-harness", "rules.json", "guides", "하네스 규칙"),
            (".github", "workflows/*.y*ml", "automation", "CI 워크플로우"),
            (".github", "*ull_request_template.md", "automation", "PR 양식"),
            (".github", "PULL_REQUEST_TEMPLATE*", "automation", "PR 양식"),
            (".github", "PULL_REQUEST_TEMPLATE/*", "automation", "PR 양식"),
            (".githooks", "*", "hooks", "Git 훅"), (".husky", "*", "hooks", "Git 훅"),
            (".git", "hooks/*", "hooks", "Git 훅"),
        ):
            if host not in hidden:
                continue
            directory = folder / host
            if not directory.is_dir() or directory.is_symlink():
                continue
            for path in sorted(directory.glob(pattern)):
                if kind == "Git 훅" and path.name not in GIT_HOOKS:
                    continue
                add(group, kind, path, folder)
    for project in index["projects"]:
        for title, doc in project.get("documents", {}).items():
            records.append(dict(group="documents", kind=title, project=project["path"], scope=project["path"],
                                path=" · ".join(doc["examples"]), summary=doc["usage"]))
    records = list({(r["group"], r["scope"], r["path"]): r for r in records}.values())
    confirmed = {}
    for topic, policy in config.get("policies", {}).items():
        if policy:
            confirmed.setdefault(policy["source"], []).append(topic)
            add("policies", "확정 정책", root/policy["source"], root/policy["project"],
                " · ".join(filter(None, [topic, policy.get("locator")])))
    for item in index["policy_candidates"]:
        if item["source"] not in confirmed and not workspace.owner_of((root/item["source"]).parent, plugin_roots):
            add("policies", "문서 후보", root/item["source"], root/item["project"], item["title"])
    remote = {}
    for repo in sorted(set(repos.values())):
        snapshot = dict(cached.get(repo, {}))
        if refresh:
            snapshot = fetch_github(repo, snapshot, root)
        remote[repo] = snapshot
    for project, repo in repos.items():
        snapshot = remote[repo]
        for resource, label in (("labels", "GitHub 라벨"), ("issues", "최근 이슈")):
            item = snapshot.get(resource, {})
            records.append(dict(group="issues", kind="조회 상태", project=project, scope=repo, path=repo,
                                summary=f"{label} · {item.get('status', '미조회')} · {item.get('at', '')}"))
            for entry in item.get("items", []):
                is_label = resource == "labels"
                records.append(dict(group="issues", kind=label, project=project, scope=repo,
                                    path=entry["name"] if is_label else f"#{entry['number']} {entry['title']}",
                                    summary=(entry.get("description") or "") if is_label else
                                    ", ".join(v["name"] for v in entry["labels"])))
    return dict(records=records, github=remote)


def fetch_github(repo, snapshot, cwd):
    queries = {"labels": ["api", "--hostname", "github.com", "--paginate", "--slurp", f"repos/{repo}/labels?per_page=100"],
               "issues": ["issue", "list", "--repo", "github.com/"+repo, "--state", "all", "--limit", "30",
                          "--json", "number,title,labels"]}
    for resource, command in queries.items():
        try:
            result = subprocess.run(["gh", *command], capture_output=True, text=True, cwd=cwd,
                                    env={**os.environ, "GH_PROMPT_DISABLED": "1"}, timeout=12, check=True)
            data = json.loads(result.stdout)
            if resource == "labels":
                data = [{"name": row["name"], "description": row.get("description")} for page in data for row in page]
            snapshot[resource] = dict(status="조회 완료", at=datetime.now(timezone.utc).isoformat(timespec="seconds"), items=data)
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            snapshot[resource] = {**snapshot.get(resource, {}), "status": "조회 실패"}
    return snapshot
