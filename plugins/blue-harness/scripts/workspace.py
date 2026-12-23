"""워크스페이스의 프로젝트 경계를 찾고 정책을 소유한 프로젝트와 원본을 확인한다."""
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

STATE = ".blue-harness"
INDEX = "workspace.json"
SKIP = {"node_modules", "vendor", "dist", "build", "target", "coverage", "__pycache__",
        "venv", "Pods", "DerivedData"}
MANIFESTS = {"package.json", "pyproject.toml", "setup.py", "requirements.txt", "go.mod",
             "Cargo.toml", "pom.xml", "build.gradle", "build.gradle.kts", "Gemfile",
             "composer.json", "pubspec.yaml", "Package.swift", "mix.exs", "CMakeLists.txt"}
DOCS = {".md", ".mdx", ".rst", ".adoc", ".txt"}
POLICY = re.compile(r"polic(?:y|ies)|정책|규정", re.I)
FLUTTER_SDK = re.compile(r"""(?:^\s*|[{,]\s*)sdk:\s*['"]?flutter['"]?\s*(?:[},]|#|$)""", re.M)
FLUTTER_RUNNERS = {"android", "android/app", "linux", "linux/flutter", "linux/runner",
                   "windows", "windows/flutter", "windows/runner"}
ROLE_PATTERNS = {
    "frontend": r"""\b(?:frontend|front-end|react|next\.?js|vue|svelte|angular)\b|"next"\s*:|프론트엔드""",
    "backend": r"\b(?:backend|back-end|express|fastapi|django|nestjs|spring.boot|flask)\b|백엔드",
    "planning": r"\b(?:planning|requirements|prd|specifications)\b|기획|요구사항",
}


def state_dir(root):
    directory = root / STATE
    if directory.is_symlink():
        raise ValueError(f"워크스페이스 상태 폴더가 심볼릭 링크입니다: {directory}")
    return directory


def runtime_dir(root):
    import profiles
    scope = profiles.current()
    if scope:
        return profiles.runtime_path(scope)
    return state_dir(root) / "runtime"


def prepare_local_state(root):
    directory = state_dir(root)
    directory.mkdir(exist_ok=True)
    ignore = directory / ".gitignore"
    if ignore.is_symlink() or (ignore.exists() and not ignore.is_file()):
        raise ValueError(f"Git 제외 규칙 파일을 확인하세요: {ignore}")
    patterns = b"/runtime/\n/workspace.json\n/.workspace-index-*.tmp\n"
    if ignore.is_file() and (b"\n" + ignore.read_bytes()).endswith(b"\n" + patterns):
        return directory
    fd = os.open(ignore, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "a+b") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.seek(0)
        existing = stream.read()
        if not (b"\n" + existing).endswith(b"\n" + patterns):
            # A freshly generated ignore file is itself local to this workspace.
            if not existing:
                stream.write(b"/.gitignore\n")
            elif not existing.endswith(b"\n"):
                stream.write(b"\n")
            stream.write(patterns)
    return directory


def find_root(start):
    for parent in (start, *start.parents):
        if (parent / STATE / INDEX).is_file():
            state_dir(parent)
            return parent
    return None


def read_object(path):
    if path.is_symlink():
        raise ValueError(f"상태 파일이 심볼릭 링크입니다: {path}")
    obj = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(obj, dict):
        raise ValueError(f"JSON 객체가 필요합니다: {path}")
    return obj


def local_path(root, value, directory=False):
    if not isinstance(value, str) or not value or Path(value).is_absolute() or ".." in Path(value).parts:
        raise ValueError(f"워크스페이스 상대 경로가 필요합니다: {value!r}")
    path = root / value
    if path.resolve() != path or not (path.is_dir() if directory else path.is_file()):
        raise ValueError(f"이동·삭제된 경로 또는 심볼릭 링크입니다. init을 다시 실행하세요: {value}")
    return path


def excerpt(path):
    with path.open("rb") as stream:
        return stream.read(8192).decode("utf-8", errors="replace")


def fail_scan(error):
    raise error


def scan(root, extra):
    boundaries = {local_path(root, p, directory=True) for p in extra}
    flutter = set()
    samples = {}
    evidence = []
    docs = []
    source_folders = []
    worktrees = []
    # Keep walking through repositories and grouping directories to find nested packages.
    for name, dirs, files in os.walk(root, onerror=fail_scan):
        folder = Path(name)
        if folder != root and ".git" in files and not (folder / ".git").is_symlink():
            # A submodule may also have a .git file. Only linked worktrees have a different common dir.
            git = subprocess.run(["git", "rev-parse", "--git-dir", "--git-common-dir"],
                                 cwd=folder, text=True, capture_output=True)
            paths = [(folder / line).resolve() for line in git.stdout.splitlines()]
            if git.returncode == 0 and len(paths) == 2 and paths[0] != paths[1]:
                worktrees.append(folder.relative_to(root).as_posix())
                dirs.clear()
                continue
        repo = ".git" in dirs or ".git" in files
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP
                         and not (folder / d).is_symlink())
        files = sorted(f for f in files if not f.startswith(".") and not (folder / f).is_symlink()
                       and (folder / f).is_file())
        manifests = [folder / f for f in files if f in MANIFESTS or f.endswith(".csproj")]
        if "pubspec.yaml" in files and FLUTTER_SDK.search(excerpt(folder / "pubspec.yaml")):
            flutter.add(folder)
        parent_project = owner_of(folder.parent, boundaries)
        if parent_project in flutter and folder.relative_to(parent_project).as_posix() in FLUTTER_RUNNERS:
            manifests = [p for p in manifests if p.name not in {"build.gradle", "build.gradle.kts", "CMakeLists.txt"}]
        if files:
            samples[folder] = files[:4]
        readmes = [folder / f for f in files if Path(f).stem.lower() == "readme"]
        texts = [folder / f for f in files if Path(f).suffix.lower() in DOCS]
        if repo or manifests:
            boundaries.add(folder)
        evidence.extend(manifests + readmes)
        if texts or readmes:
            docs.append((folder, texts, readmes))
        # Standalone source trees can lack a manifest and documentation.
        if folder != root and any(Path(f).suffix.lower() in
                                  {".py", ".go", ".js", ".ts", ".java", ".rs", ".swift", ".kt", ".rb", ".c", ".cpp"}
                                  for f in files):
            source_folders.append(folder)
    container = root not in flutter and (root not in boundaries or any(p != root for p in boundaries))
    # Resolve stronger boundaries first, before assigning loose files to a top-level tree.
    for folder, _, readmes in docs:
        parent_owner = owner_of(folder.parent, boundaries)
        if readmes and (folder == root or parent_owner is None or (container and parent_owner == root)):
            boundaries.add(folder)
    for folder in source_folders + [folder for folder, _, _ in docs]:
        if folder == root:
            boundaries.add(root)
            continue
        owner = owner_of(folder, boundaries)
        if owner is None or (container and owner == root):
            boundaries.add(root / folder.relative_to(root).parts[0])
    if not boundaries:
        boundaries.add(root)
    # A directory with unfamiliar files can be an independent project. Keep evidence for
    # init to inspect without treating every source or asset directory as a project.
    review = {}
    anchors = set(boundaries)
    for folder, names in samples.items():
        if folder in boundaries:
            continue
        ancestor = owner_of(folder.parent, anchors)
        if ancestor in review and ancestor != root:
            continue
        anchors.add(folder)
        review[folder] = dict(path=folder.relative_to(root).as_posix(), sample_files=names)
    return boundaries, evidence, docs, worktrees, flutter, list(review.values())


def owner_of(path, boundaries):
    return next((p for p in (path, *path.parents) if p in boundaries), None)


def heading(body, default):
    return next((line.lstrip("# ").strip()[:180] for line in body.splitlines()
                 if line.startswith("# ") and line[2:].strip()), default)


def conventions(root, project):
    """Index filenames only, including repository conventions inherited by nested packages."""
    groups = {
        "instructions": ("AGENTS.md", "CLAUDE.md", "CONTRIBUTING*", ".github/CONTRIBUTING*"),
        "issue_templates": (".github/ISSUE_TEMPLATE/*", ".github/ISSUE_TEMPLATE.md"),
        "pr_templates": (".github/PULL_REQUEST_TEMPLATE*", ".github/pull_request_template.md",
                         ".github/PULL_REQUEST_TEMPLATE/*", "docs/pull_request_template.md"),
        "ci": (".github/workflows/*.yml", ".github/workflows/*.yaml", ".gitlab-ci.yml", "Jenkinsfile"),
    }
    found = {}
    for directory in (project, *project.parents):
        for group, patterns in groups.items():
            for pattern in patterns:
                for path in sorted(directory.glob(pattern)):
                    if path.is_file() and path.resolve() == path:
                        found.setdefault(group, []).append(path.relative_to(root).as_posix())
        if directory == root or (directory / ".git").exists():
            break
    return found


def profile(root, owner):
    index = state_dir(root) / INDEX
    if index.is_file():
        return next((p for p in read_object(index)["projects"] if root / p["path"] == owner), {})
    return {}


def discover(root, extra):
    boundaries, evidence, docs, worktrees, flutter, review = scan(root, extra)
    projects = {}
    for path in sorted(boundaries):
        key = path.relative_to(root).as_posix()
        technologies = ["Flutter", "Dart"] if path in flutter else []
        projects[key] = dict(path=key, description="", roles=[], technologies=technologies, evidence=[],
                             conventions=conventions(root, path))
    signals = {key: [] for key in projects}
    for path in evidence:
        owner = owner_of(path.parent, boundaries)
        if owner is None:
            continue
        key = owner.relative_to(root).as_posix()
        item = projects[key]
        if path.parent != owner:
            continue
        item["evidence"].append(path.relative_to(root).as_posix())
        body = excerpt(path)
        if path.name == "pubspec.yaml" and owner not in flutter:
            item["technologies"] = ["Dart"]
        if path.stem.lower() == "readme":
            lines = [line.strip() for line in body.splitlines() if line.strip()
                     and not line.startswith(("#", "!", "[!", "<", "```"))]
            item["description"] = (lines[0] if lines else heading(body, path.parent.name))[:240]
        elif path.name == "package.json" and not item["description"]:
            try:
                manifest = json.loads(body)
            except ValueError:  # An excerpt of a large manifest can be incomplete.
                manifest = {}
            if isinstance(manifest, dict) and isinstance(manifest.get("description"), str):
                item["description"] = manifest["description"][:240]
        signals[key].append(body)
    candidates = []
    for folder, paths, _ in docs:
        owner = owner_of(folder, boundaries)
        if owner is None:
            continue
        key = owner.relative_to(root).as_posix()
        for path in paths:
            body = excerpt(path)
            title = heading(body, path.stem)
            if POLICY.search(path.relative_to(owner).as_posix()) or POLICY.search(title):
                candidates.append(dict(title=title, project=key, source=path.relative_to(root).as_posix()))
    for key, project in projects.items():
        text = "\n".join(signals[key])
        project["roles"] = [role for role, pattern in ROLE_PATTERNS.items() if re.search(pattern, text, re.I)]
        entrypoint = root / key / "lib" / "main.dart"
        if root / key in flutter and entrypoint.resolve() == entrypoint and entrypoint.is_file():
            project["roles"].append("app")
            project["evidence"].append(entrypoint.relative_to(root).as_posix())
        if any(c["project"] == key for c in candidates):
            project["roles"].append("policy-documents")
        override = extra.get(key, {})
        if not isinstance(override, dict) or override.keys() - {"description", "roles", "technologies", "documents", "evidence"}:
            raise ValueError(f"projects.{key}: description, roles, technologies, documents, evidence를 지원합니다.")
        if "description" in override and not isinstance(override["description"], str):
            raise ValueError(f"projects.{key}.description은 문자열이어야 합니다.")
        for field in ("roles", "technologies", "evidence"):
            if field in override and not (isinstance(override[field], list)
                                         and all(isinstance(v, str) for v in override[field])):
                raise ValueError(f"projects.{key}.{field}에는 문자열 배열이 필요합니다.")
        documents = override.get("documents", {})
        if not isinstance(documents, dict):
            raise ValueError(f"projects.{key}.documents에는 이 프로젝트의 문서 종류별 기록을 넣으세요.")
        for label, record in documents.items():
            if not label.strip() or not isinstance(record, dict) or set(record) != {"usage", "examples"}:
                raise ValueError(f"{key}/{label}: usage와 examples가 필요합니다.")
            if not isinstance(record["usage"], str) or not isinstance(record["examples"], list):
                raise ValueError(f"{key}/{label}: usage는 설명, examples는 경로 배열입니다.")
            for example in record["examples"]:
                local_path(root, example)
        evidence_paths = list(project["evidence"])
        for example in override.get("evidence", []):
            local_path(root, example)
            if example not in evidence_paths:
                evidence_paths.append(example)
        project.update(override)
        project["evidence"] = evidence_paths
        if not project["description"]:
            project["description"] = " · ".join(project["roles"]) or "역할 확인 필요"
    return dict(version=1, projects=list(projects.values()), candidate_directories=review,
                policy_candidates=candidates, linked_worktrees=worktrees)


def ownership(root):
    path = state_dir(root) / "ownership.json"
    obj = read_object(path) if path.exists() or path.is_symlink() else {}
    if obj.keys() - {"projects", "policies"} or not all(isinstance(v, dict) for v in obj.values()):
        raise ValueError("ownership.json에는 projects, policies 객체를 사용하세요.")
    return obj


def policy_entry(root, index, entry):
    if (not isinstance(entry, dict) or not {"project", "source"} <= entry.keys()
            or entry.keys() - {"project", "source", "related", "locator"}):
        raise ValueError("정책에는 project와 source가 필요합니다.")
    owner = local_path(root, entry["project"], directory=True)
    source = local_path(root, entry["source"])
    boundaries = {root / p["path"] for p in index["projects"]}
    if owner not in boundaries or owner != owner_of(source.parent, boundaries):
        raise ValueError(f"등록된 소유 프로젝트와 원본 위치가 다릅니다: {entry}")
    locator = entry.get("locator", "")
    if not isinstance(locator, str):
        raise ValueError("locator에는 원본 안의 섹션이나 항목 식별자를 문자열로 적으세요.")
    related = entry.get("related", {})
    if not isinstance(related, dict):
        raise ValueError("related는 프로젝트에서 쓰는 문서 이름별 경로 배열을 담은 객체여야 합니다.")
    for kind, paths in related.items():
        if not isinstance(paths, list):
            raise ValueError(f"related.{kind}에는 워크스페이스 상대 경로 배열이 필요합니다.")
        for path in paths:
            local_path(root, path)
    profile = next(p for p in index["projects"] if root / p["path"] == owner)
    return {"project": str(owner), "source": str(source), "locator": locator,
            "related": related, "documents": profile.get("documents", {})}


def initialize(root, github=False):
    import inventory
    import style_guide
    config = ownership(root)
    index = discover(root, config.get("projects", {}))
    for entry in config.get("policies", {}).values():
        if entry is not None:
            policy_entry(root, index, entry)
    directory = prepare_local_state(root)
    boundaries = style_guide.project_boundaries(root, index["projects"], config.get("projects", {}))
    excluded = {root / path for path in index["linked_worktrees"]}
    for project in index["projects"]:
        style_guide.generate(root, project, boundaries, excluded)
    if (runtime_dir(root) / "design-master").is_dir() or any(p.get("style_guide") for p in index["projects"]):
        import design_master
        import design_schedule
        with design_master.locked(root) as (_, master_index):
            if any(source["daily"] for source in master_index["sources"].values()):
                design_schedule.prepare(root)
    path = directory / INDEX
    if path.is_symlink():
        raise ValueError(f"상태 파일이 심볼릭 링크입니다: {path}")
    old = read_object(path) if path.exists() else {}
    index["inventory"] = inventory.scan(root, index, config, github, old.get("inventory", {}).get("github", {}))
    # Full init may supply Korean summaries for project-specific terminology.
    # Retain them only while the source record (including its description) is unchanged.
    fields = ("project", "kind", "scope", "path", "summary")
    translations = {tuple(row.get(k) for k in fields): row["korean"] for row in old.get("inventory", {}).get("records", [])
                    if isinstance(row.get("korean"), dict)}
    for row in index["inventory"]["records"]:
        translation = translations.get(tuple(row.get(k) for k in fields))
        if translation:
            row["korean"] = {k: v for k, v in translation.items() if k in {"name", "description"} and isinstance(v, str)}
    data = json.dumps(index, ensure_ascii=False, indent=2) + "\n"
    file = tempfile.NamedTemporaryFile(mode="w", dir=directory, prefix=".workspace-index-",
                                       suffix=".tmp", delete=False, encoding="utf-8")
    temp = Path(file.name)
    try:
        with file:
            file.write(data)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return index


def target(root, topic):
    if root is None:
        raise ValueError("프로젝트들을 포함하는 폴더에서 Blue Harness init을 실행하세요.")
    index = read_object(state_dir(root) / INDEX)
    policies = ownership(root).get("policies", {})
    if policies.get(topic) is None:
        candidates = [c["source"] for c in index["policy_candidates"] if topic.casefold() in
                      (c["title"] + " " + c["source"]).casefold()]
        raise ValueError(f"확인된 정책 소유자가 없습니다: {topic}. init에서 원본을 확인하세요. "
                         f"관련 후보: {', '.join(candidates) or '없음'}")
    entry = policy_entry(root, index, policies[topic])
    import profiles
    if profiles.current():
        profiles.check_target(Path(entry["project"]))
        profiles.check_target(Path(entry["source"]))
        for paths in entry["related"].values():
            for path in paths:
                profiles.check_target(local_path(root, path))
    return entry
