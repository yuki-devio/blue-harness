"""프로젝트별 화면 스타일 근거와 개발자가 편집하는 가이드를 관리한다."""
from collections import Counter, defaultdict
import hashlib
import os
from pathlib import Path
import re
import tempfile

import workspace
import profiles

BASELINE = Path(__file__).resolve().parents[1] / "references/design-baseline.md"
DESIGN = re.compile(r"design[-_ ]?(?:system|token|guide)|style[-_ ]?guide|(?:^|[ /_-])ux(?:$|[ /_.-])|디자인|스타일|typography|팔레트", re.I)
THEME = re.compile(r"theme|tokens?|palette|tailwind\.config|colors?\.xml|dimens\.xml|styles\.xml", re.I)
DECLARATION = re.compile(r"--[\w-]+\s*:|font-(?:size|weight|family)|line-height|letter-spacing|(?:gap|color|margin|padding|border-radius)\s*:|ThemeData|TextStyle|EdgeInsets|ColorScheme|fontSize|spacing|<dimen|<color", re.I)
CSS_RULE = re.compile(r"([-.#:\w][^{}]{0,120})\{([^{}]+)\}")
CSS_FIELD = re.compile(r"(?:^|;)\s*(--[\w-]+|font(?:-size|-weight|-family)?|letter-spacing|line-height|gap|(?:margin|padding)(?:-[a-z]+)?|border-radius|(?:min-)?height|background(?:-color)?|color)\s*:\s*([^;{}]+)")
STYLES = {".css", ".scss", ".sass", ".less"}
CUSTOM = """# 개발자가 조정하는 스타일 가이드

이 파일을 편집하면 다음 화면 설계와 검증에 적용됩니다. 같은 폴더의 reference.md에서 프로젝트 원본과 공통 지침을 확인하세요.

| 대상·상태 | 적용할 규칙 또는 토큰 | 근거·목적 | 예외 범위와 확인 방법 |
| --- | --- | --- | --- |
"""


def directory(root, project):
    key = hashlib.sha256(project.encode()).hexdigest()[:16]
    target = workspace.runtime_dir(root) / "design-guides" / key
    if target.resolve() != target:
        raise ValueError("스타일 가이드 경로를 확인하세요.")
    return target


def write_reference(path, body):
    if path.is_symlink():
        raise ValueError("스타일 가이드가 심볼릭 링크입니다.")
    if path.is_file() and path.read_text(encoding="utf-8") == body:
        return
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        stream.write(body)
    Path(stream.name).replace(path)


def material(path):
    ext = path.suffix.lower()
    system_doc = "design-system" in path.parts and (path.stem.lower() == "master" or "pages" in path.parts)
    if ext in workspace.DOCS and (DESIGN.search(path.stem) or system_doc):
        return 0
    if ext in STYLES or (THEME.search(path.name) and ext in {".json", ".js", ".ts", ".dart", ".swift", ".kt", ".xml", ".yaml", ".tsx"}):
        return 1 if THEME.search(path.name) or path.stem in {"globals", "global", "base"} else 2
    return None


def project_boundaries(root, projects, configured):
    # An inferred source folder (e.g. Next.js app/) belongs to its containing package.
    return {root / p["path"] for p in projects if p["path"] in configured or p.get("evidence")
            or (root / p["path"] / ".git").exists()}


def generate(root, project, boundaries, excluded, force=False):
    key = project["path"]
    owner = root / key
    if not profiles.owns_path(owner):
        return
    sources = {}
    for label, doc in project.get("documents", {}).items():
        if DESIGN.search(label + " " + doc["usage"]):
            for name in doc["examples"]:
                path = workspace.local_path(root, name)
                if profiles.owns_path(path):
                    sources[path] = 0
    for relative in (".claude/docs", ".agents/docs"):
        docs = owner / relative
        if docs.is_dir() and docs.resolve() == docs:
            for candidate in docs.iterdir():
                if (candidate.is_file() and not candidate.is_symlink() and material(candidate) == 0
                        and profiles.owns_path(candidate)):
                    sources[candidate] = 0
    for name, dirs, files in os.walk(owner):
        folder = Path(name)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in workspace.SKIP
                         and folder / d not in boundaries and folder / d not in excluded and not (folder / d).is_symlink())
        for filename in files:
            path = folder / filename
            rank = material(path)
            if (rank is not None and not path.is_symlink() and path.is_file()
                    and not filename.endswith(".min.css") and profiles.owns_path(path)):
                sources.setdefault(path, rank)
    if not (force or sources or set(project.get("roles", [])) & {"frontend", "app"}):
        return
    folder = directory(root, key)
    folder.mkdir(parents=True, exist_ok=True)
    lines = [f"# {key} 디자인 가이드", "", "## 프로젝트 원본과 관찰값", ""]
    observations = defaultdict(Counter)
    origins = {}
    for path in sorted(sources, key=lambda p: (sources[p], str(p)))[:40]:
        lines.append(f"- `{path.relative_to(root).as_posix()}`")
        if path.suffix.lower() not in workspace.DOCS | STYLES | {".dart", ".swift", ".kt", ".xml", ".json", ".yaml", ".ts", ".js", ".tsx"}:
            continue
        sample = workspace.excerpt(path)
        if path.suffix.lower() in STYLES:
            for block in CSS_RULE.finditer(sample):
                selector = " ".join(block[1].split())[:90]
                for field, value in CSS_FIELD.findall(block[2]):
                    value = value.strip()
                    if len(value) > 90 or "url(" in value:
                        continue
                    observations[field][value] += 1
                    origins.setdefault((field, value), (selector, path.relative_to(root)))
        samples = [(n, line.strip()) for n, line in enumerate(sample.splitlines(), 1)
                   if line.strip() and (path.suffix.lower() in workspace.DOCS or DECLARATION.search(line)
                                        or sources[path] <= 1 and re.search(r'#[\da-fA-F]{3,8}\b|\d+(?:px|rem|sp|dp)\b', line))]
        for number, line in samples[:8]:
            lines.append(f"  - L{number} · {line[:200]}")
    if not sources:
        lines.append("발견한 스타일 원본이 없습니다. 아래 기준으로 시작하고 첫 화면에서 확인한 프로젝트 규칙을 guide.md에 기록하세요.")
    if observations:
        lines.extend(["", "## 화면에서 관찰한 스타일 값", "", "속성별로 반복된 값과 적용 사례를 표시합니다. 역할·상태별 차이는 원본 선택자에서 확인하세요.", ""])
        for field, values in sorted(observations.items()):
            for value, count in values.most_common(4):
                selector, path = origins[(field, value)]
                lines.append(f"- {field} · {value} · {selector} ({path}, 표본 {count}회)")
    lines.extend(["", BASELINE.read_text(encoding="utf-8")])
    write_reference(folder / "reference.md", "\n".join(lines))
    custom = folder / "guide.md"
    if custom.is_symlink():
        raise ValueError("개발자 가이드 경로를 확인하세요.")
    try:
        with custom.open("x", encoding="utf-8") as stream:
            stream.write(CUSTOM)
    except FileExistsError:
        pass
    project["style_guide"] = str(custom if profiles.current() else custom.relative_to(root))


def context(root, owner):
    profiles.check_target(owner)
    if not profiles.owns_path(owner):
        raise ValueError("Style guide owner is outside the registered project.")
    key = owner.relative_to(root).as_posix()
    folder = directory(root, key)
    if not (folder / "reference.md").is_file():
        index_path = workspace.state_dir(root) / workspace.INDEX
        index = workspace.read_object(index_path) if index_path.is_file() else {"projects": []}
        project = next((p for p in index["projects"] if p["path"] == key), {"path": key})
        generate(root, project, project_boundaries(root, index["projects"], workspace.ownership(root).get("projects", {})),
                 {root / p for p in index.get("linked_worktrees", [])}, force=True)
    result = {}
    for name in ("reference.md", "guide.md"):
        path = workspace.local_path(folder, name)
        result[name] = path.read_text(encoding="utf-8")
    # Generated references in existing workspaces can embed an older plugin baseline.
    baseline = BASELINE.read_text(encoding="utf-8")
    heading = baseline.splitlines()[0]
    reference, marker, _ = result["reference.md"].partition("\n" + heading + "\n")
    if marker:
        result["reference.md"] = reference + "\n" + baseline
    else:
        result["harness_baseline"] = baseline
    summary = folder / "project.md"
    if summary.exists():
        result["project.md"] = workspace.local_path(folder, "project.md").read_text(encoding="utf-8")
    revision = hashlib.sha256("\0".join(result.values()).encode()).hexdigest()
    return dict(project=key, path=str(folder / "guide.md"), revision=revision, **result)
