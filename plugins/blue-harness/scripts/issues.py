"""프로젝트 양식으로 GitHub 이슈를 작성하고 생성된 번호와 링크를 기록한다."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import quote

import workspace
import profiles

FIELD = re.compile(r"\{\{([\w-]+)\}\}")
REPO = re.compile(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+")


def issue_format(project):
    directory = workspace.state_dir(project)
    path = directory / "issues.json"
    config = workspace.read_object(path) if path.exists() or path.is_symlink() else {}
    if config.keys() - {"repository", "title", "body", "body_template", "labels", "instructions"}:
        raise ValueError(f"{path}: repository, title, body, body_template, labels, instructions를 확인하세요.")
    if "body_template" in config:
        if "body" in config:
            raise ValueError("body 또는 body_template 중 하나를 선택하세요.")
        template = workspace.local_path(project, config.pop("body_template"))
        config["body"] = template.read_text(encoding="utf-8")
    fmt = {"title": "{{title}}", "body": "{{body}}", "labels": [], **config}
    if (not isinstance(fmt["labels"], list)
            or not all(isinstance(s, str) and s.strip() for s in [fmt["title"], fmt["body"], *fmt["labels"]])):
        raise ValueError(f"{path}: 제목·본문·각 라벨은 비어 있지 않은 문자열이어야 합니다.")
    rules = fmt.get("instructions", [])
    if not isinstance(rules, list) or not all(isinstance(rule, str) and rule.strip() for rule in rules):
        raise ValueError(f"{path}: instructions는 본문 작성 지침을 담은 문자열 배열이어야 합니다.")
    if "repository" in fmt and not valid_repo(fmt["repository"]):
        raise ValueError(f"{path}: repository는 GitHub의 OWNER/REPO 형식입니다.")
    return fmt


def valid_repo(repo):
    return isinstance(repo, str) and REPO.fullmatch(repo) and repo.split("/")[1] not in (".", "..")


def render(fmt, fields):
    if not isinstance(fields, dict):
        raise ValueError("프로젝트 이슈 양식에 사용할 fields 객체가 필요합니다.")

    def fill(match):
        key = match.group(1)
        value = fields.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"이슈 양식에 필요한 값이 없습니다: {key}")
        return value.strip()

    title = FIELD.sub(fill, fmt["title"]).strip()
    body = FIELD.sub(fill, fmt["body"]).strip()
    extra = fields.get("extra_labels", [])
    if not isinstance(extra, list) or not all(isinstance(s, str) and s.strip() for s in extra):
        raise ValueError("extra_labels는 추가 라벨 이름의 배열이어야 합니다.")
    labels = list(dict.fromkeys([FIELD.sub(fill, label).strip() for label in fmt["labels"]] +
                                [s.strip() for s in extra]))
    if len(title.splitlines()) != 1 or any(len(label.splitlines()) != 1 for label in labels):
        raise ValueError("이슈 제목과 각 라벨은 한 줄로 작성하세요.")
    return dict(title=title, body=body, labels=labels)


def repository(project, fmt):
    if "repository" in fmt:
        return fmt["repository"]
    origin = subprocess.run(["git", "remote", "get-url", "origin"], cwd=project, capture_output=True, text=True)
    match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([^\s]+)",
                         origin.stdout.strip().rstrip("/"), re.I)
    if match:
        repo = re.sub(r"\.git$", "", match[1])
        if valid_repo(repo):
            return repo
    raise ValueError(f"{project}/.blue-harness/issues.json에 repository를 지정하세요.")


def check_repository(repo):
    record = profiles.current()
    if not record:
        return
    owners = set()
    for profile in profiles.profiles():
        for project in profiles.projects(profile["profile_id"]):
            for entry in project["repositories"].values():
                folder = Path(entry["path"])
                # An issue configuration can redirect publication, so inspect
                # both the configured destination and the Git origin.
                names = set()
                try:
                    names.add(repository(folder, {}).casefold())
                except (ValueError, OSError):
                    pass
                try:
                    config = workspace.state_dir(folder) / "issues.json"
                    configured = workspace.read_object(config).get("repository") if config.is_file() else None
                    if valid_repo(configured):
                        names.add(configured.casefold())
                except (ValueError, OSError):
                    pass
                if repo.casefold() in names:
                    owners.add((project["profile_id"], project["project_id"]))
    if owners and owners != {(record["profile_id"], record["project_id"])}:
        raise ValueError("Issue belongs to a different or ambiguous profile/project.")


def check_issue_target(url):
    if profiles.current() and url:
        check_repository(issue_key(url).split("#", 1)[0])


class GitHubError(ValueError):
    pass


def api(project, endpoint, *options, payload=None):
    try:
        result = subprocess.run(["gh", "api", "--hostname", "github.com", endpoint, *options],
                                cwd=project, input=json.dumps(payload, ensure_ascii=False) if payload else None,
                                capture_output=True, text=True, timeout=90)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("GitHub API 응답 시간이 초과됐습니다. 같은 실행 ID로 재개하세요.") from exc
    if result.returncode:
        raise GitHubError(result.stderr.strip() or "GitHub API 호출 실패")
    return result.stdout


def receipt(repo, issue, labels):
    number = issue.get("number")
    url = issue.get("html_url")
    if (type(number) is not int or number <= 0 or not isinstance(url, str)
            or url.lower() != f"https://github.com/{repo}/issues/{number}".lower()):
        raise ValueError("GitHub 응답에서 대상 저장소의 이슈 번호와 URL을 확인하지 못했습니다.")
    actual = {label["name"].casefold() for label in issue.get("labels", [])}
    missing = [label for label in labels if label.casefold() not in actual]
    if missing:
        raise ValueError(f"#{number} {url} 생성됨. 누락된 라벨을 적용한 뒤 재개하세요: {', '.join(missing)}")
    return dict(repository=repo, number=number, url=url)


def publish(db, project, key, fields, retry_unconfirmed=False):
    """Caller holds the request lock. A lost POST response must be reconciled first."""
    profiles.check_target(project)
    db.execute("""CREATE TABLE IF NOT EXISTS issue_posts (
        id TEXT PRIMARY KEY, project TEXT NOT NULL, repo TEXT NOT NULL, draft TEXT NOT NULL, receipt TEXT)""")
    previous = db.execute("SELECT project, repo, draft, receipt FROM issue_posts WHERE id=?", (key,)).fetchone()
    marker = "<!-- blue-harness:" + hashlib.sha256(key.encode()).hexdigest() + " -->"
    if previous:
        saved_project, repo, saved_draft, saved_receipt = previous
        if saved_project != str(project):
            raise ValueError("이 요청 ID는 다른 프로젝트에 이미 연결되어 있습니다.")
        check_repository(repo)
        if saved_receipt:
            return json.loads(saved_receipt)
        draft = json.loads(saved_draft)
    else:
        fmt = issue_format(project)
        repo = repository(project, fmt)
        check_repository(repo)
        draft = render(fmt, fields)
        draft["body"] += "\n\n" + marker
    endpoint = f"repos/{repo}/issues"
    found = []
    if previous:
        query = ('.[] | select((.pull_request == null) and ((.body // "") | contains('
                 + json.dumps(marker) + '))) | {number,html_url,labels} | @json')
        found = api(project, endpoint + "?state=all&per_page=100", "--paginate", "--jq", query).splitlines()
        if len(found) > 1:
            raise ValueError("동일 실행 표시가 있는 이슈가 여러 개입니다. 저장소에서 확인하세요.")
        if not found and not retry_unconfirmed:
            raise ValueError("이전 게시 결과가 불명확합니다. 대상 저장소에서 미생성을 확인한 뒤 --retry-unconfirmed로 재개하세요.")
    if found:
        issue = json.loads(found[0])
    else:
        canonical = api(project, f"repos/{repo}", "--jq", ".full_name").strip()
        if canonical.casefold() != repo.casefold():
            raise ValueError(f"GitHub 대상이 다릅니다: {repo} → {canonical}. 프로젝트 설정을 확인하세요.")
        for label in draft["labels"]:
            api(project, f"repos/{repo}/labels/{quote(label, safe='')}")
        with db:
            db.execute("INSERT OR IGNORE INTO issue_posts(id,project,repo,draft) VALUES(?,?,?,?)",
                       (key, str(project), repo, json.dumps(draft, ensure_ascii=False)))
        try:
            data = api(project, endpoint, "--method", "POST", "--input", "-", payload=draft)
        except GitHubError as exc:
            if re.search(r"\(HTTP (?:400|401|403|404|410|422|429)\)", str(exc)):
                with db:
                    db.execute("DELETE FROM issue_posts WHERE id=?", (key,))
            raise
        issue = json.loads(data)
    if not isinstance(issue, dict):
        raise ValueError("GitHub 이슈 생성 응답을 확인하세요.")
    result = receipt(repo, issue, draft["labels"])
    with db:
        db.execute("UPDATE issue_posts SET receipt=? WHERE id=?", (json.dumps(result), key))
    return result


def linked_issue(url):
    match = re.fullmatch(r"https://github\.com/([^/]+/[^/]+)/issues/([1-9][0-9]*)/?", url)
    if not match or not valid_repo(match[1]):
        raise ValueError("작업 중인 기존 GitHub 이슈의 전체 URL을 지정하세요.")
    return f"repos/{match[1]}/issues/{match[2]}"


def issue_key(url):
    _, owner, repo, _, number = linked_issue(url).lower().split("/")
    return f"{owner}/{repo}#{number}"


def comment_decision(project, url, key, body):
    profiles.check_target(project)
    check_issue_target(url)
    endpoint = linked_issue(url)
    if "pull_request" in json.loads(api(project, endpoint)):
        raise ValueError("연결 대상은 PR이 아닌 작업 이슈여야 합니다.")
    marker = "<!-- blue-harness:policy:" + hashlib.sha256(key.encode()).hexdigest() + " -->"
    author = json.loads(api(project, "user"))["id"]
    comments = endpoint + "/comments"
    pages = json.loads(api(project, comments, "--paginate", "--slurp"))
    for page in pages:
        for note in page:
            if note["user"]["id"] == author and (note.get("body") or "").splitlines()[:1] == [marker]:
                return note["html_url"]
    posted = api(project, comments, "--method", "POST", "--input", "-", payload={"body": marker + "\n" + body})
    return json.loads(posted)["html_url"]


def event_receipt(project, url, event_id, comment_id):
    """Verify a specific remote change and its issue before linking it to a run."""
    check_issue_target(url)
    issue = linked_issue(url)
    repo = issue.rsplit("/issues/", 1)[0]
    identifier = event_id if event_id is not None else comment_id
    if identifier <= 0:
        raise ValueError("양의 정수 GitHub ID가 필요합니다.")
    if event_id is not None:
        endpoint = f"{repo}/issues/events/{identifier}"
        item = json.loads(api(project, endpoint))
        if (item.get("issue") or {}).get("url", "").lower() != ("https://api.github.com/" + issue).lower():
            raise ValueError("라벨 이벤트가 지정한 작업 이슈와 다릅니다.")
        action = {"labeled": "라벨 추가", "unlabeled": "라벨 제거"}.get(item.get("event"))
        name = (item.get("label") or {}).get("name")
        if not action or not name:
            raise ValueError("GitHub 라벨 추가·제거 이벤트를 지정하세요.")
        description = action + " · " + name
        link = f"{url.rstrip('/')}#event-{identifier}"
        actor = item.get("actor")
    else:
        endpoint = f"{repo}/issues/comments/{identifier}"
        item = json.loads(api(project, endpoint))
        if item.get("issue_url", "").lower() != ("https://api.github.com/" + issue).lower():
            raise ValueError("댓글이 지정한 작업 이슈와 다릅니다.")
        description = "이슈 댓글 확인"
        link = item["html_url"]
        actor = item.get("user")
    if item.get("id") != identifier:
        raise ValueError("GitHub 응답의 이벤트 ID가 다릅니다.")
    return endpoint, f"GitHub {description} · {(actor or {}).get('login') or '사용자 미확인'} · {item['created_at']} · {link}"


def publication_note(db, key, issue):
    note = f"GitHub 이슈 #{issue['number']} 등록 확인 · {issue['url']}"
    row = db.execute("SELECT draft FROM issue_posts WHERE id=?", (key,)).fetchone()
    if row:
        labels = json.loads(row[0]).get("labels")
        if labels:
            note += " · 등록 시 확인한 라벨 " + ", ".join(labels)
    return note
