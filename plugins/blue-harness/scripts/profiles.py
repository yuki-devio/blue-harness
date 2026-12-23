"""User-owned profile registry and isolated storage paths."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

SCOPE_ENV = "BLUE_HARNESS_SCOPE"
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")


def identifier(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value) or value == "legacy":
        raise ValueError(f"Invalid profile/project identifier: {value!r}")
    return value


def home():
    return Path(os.path.abspath(os.path.expanduser(os.environ.get("BLUE_HARNESS_HOME", "~/.blue-harness"))))


def checked(path):
    if path.resolve() != path:
        raise ValueError(f"Managed path contains a symbolic link: {path}")
    return path


def directory(path, description):
    checked(path).mkdir(parents=True, exist_ok=True)
    readme = checked(path / "README.md")
    try:
        with readme.open("x", encoding="utf-8") as stream:
            stream.write(f"# {path.name}\n\n{description}\n")
    except FileExistsError:
        pass
    return path


def read(path):
    return json.loads(checked(path).read_text(encoding="utf-8"))


def write(path, value):
    checked(path)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


@contextmanager
def lock():
    directory(home(), "User-owned registry. Back up this directory with its profiles. Source repositories remain external.")
    with checked(home() / ".registry.lock").open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def layers(base):
    for name, explanation in {
        "knowledge": "Approved reusable RDF knowledge.",
        "ontology": "Approved vocabulary and SHACL constraints.",
        "candidates": "Proposed knowledge and ontology awaiting explicit approval.",
    }.items():
        directory(base / name, explanation)


def profile_path(profile):
    return checked(home() / "profiles" / identifier(profile))


def project_path(profile, project):
    return checked(profile_path(profile) / "projects" / identifier(project))


def create_profile(profile):
    base = directory(profile_path(profile), "Independent company or personal project profile.")
    layers(base)
    for name in ("projects", "runtime", "cache"):
        directory(base / name, f"Profile-owned {name}; keep separate from other profiles.")
    path = base / "profile.json"
    checked(path)
    if not path.exists():
        write(path, {"version": 1, "profile_id": profile})
    return read(path)


def initialize(profile="personal"):
    with lock():
        personal = directory(home() / "personal", "Personal reusable knowledge and settings across company profiles.")
        layers(personal)
        settings = directory(personal / "settings", "Personal developer settings. execution.json supplies defaults for registered projects.")
        config = checked(settings / "execution.json")
        if not config.exists():
            write(config, {"primary": "claude", "agents": {}})
        directory(home() / "profiles", "Independent company profiles, including personal projects.")
        create_profile("personal")
        return create_profile(identifier(profile))


def profiles():
    base = checked(home() / "profiles")
    return [read(path) for path in sorted(base.glob("*/profile.json"))]


def projects(profile):
    base = profile_path(profile)
    if not (base / "profile.json").is_file():
        raise ValueError(f"Unknown profile: {profile}")
    return [read(path) for path in sorted((base / "projects").glob("*/project.json"))]


def git(path, *args):
    result = subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True)
    if result.returncode:
        raise ValueError(f"Git command failed in {path}: {result.stderr.strip()}")
    return result.stdout.strip()


def repository(path):
    path = Path(path).expanduser().resolve(strict=True)
    root = Path(git(path, "rev-parse", "--show-toplevel")).resolve()
    common = Path(git(root, "rev-parse", "--git-common-dir"))
    return root, (root / common).resolve()


def source_entries(values, repos=False):
    result = {}
    for value in values:
        key, sep, path = value.partition("=")
        identifier(key)
        if not sep or key in result:
            raise ValueError("Use unique ID=PATH source arguments.")
        if repos:
            root, common = repository(path)
            result[key] = {"path": str(root), "common_dir": str(common)}
        else:
            source = Path(path).expanduser()
            if source.is_symlink():
                raise ValueError(f"Spec root must not be a symbolic link: {source}")
            source = source.resolve(strict=True)
            if not (source.is_file() or source.is_dir()):
                raise ValueError(f"Spec must be a file or directory: {source}")
            result[key] = {"path": str(source)}
            if source.is_dir():
                result[key]["kind"] = "directory"
    return result


def overlapping(first, second):
    first, second = Path(first), Path(second)
    return first == second or first in second.parents or second in first.parents


def source_roots(record):
    roots = [item["path"] for group in ("repositories", "specs") for item in record[group].values()]
    roots.extend(item["common_dir"] for item in record["repositories"].values())
    if record.get("workspace"):
        roots.append(record["workspace"])
    return roots


def other_projects(record):
    for profile in profiles():
        for existing in projects(profile["profile_id"]):
            if (existing["profile_id"], existing["project_id"]) != (record["profile_id"], record["project_id"]):
                yield existing


def check_spec_scope(record, path, others=None):
    if overlapping(path, home()):
        raise ValueError("Spec overlaps the managed user home.")
    others = list(other_projects(record)) if others is None else others
    source = Path(path)
    try:
        _, common = repository(source.parent if source.is_file() else source)
    except (ValueError, OSError):
        common = None
    for existing in others:
        if any(overlapping(path, root) for root in source_roots(existing)):
            raise ValueError("Spec overlaps another registered profile or project source.")
        if any(str(common) == repo["common_dir"] for repo in existing["repositories"].values()):
            raise ValueError("Spec belongs to a different registered repository.")


def register(profile, project, repos, specs, integration_ref, workspace=None, repo_refs=None):
    identifier(project)
    if not repos or not specs:
        raise ValueError("Register at least one repository and one Spec.")
    repo_refs = repo_refs or {}
    if set(repo_refs) - set(repos):
        raise ValueError("Integration ref override names an unknown repository.")
    for repo_id, repo in repos.items():
        ref = repo_refs.get(repo_id, integration_ref)
        if not ref.startswith("refs/"):
            raise ValueError("Integration ref must be a full Git ref, e.g. refs/heads/main.")
        git(repo["path"], "rev-parse", "--verify", ref + "^{commit}")
        repo["integration_ref"] = ref
    common = {entry["common_dir"] for entry in repos.values()}
    if len(common) != len(repos):
        raise ValueError("Duplicate repository in project.")
    if workspace:
        workspace = Path(workspace).resolve(strict=True)
        if not workspace.is_dir() or any(workspace not in (Path(repo["path"]), *Path(repo["path"]).parents)
                                         for repo in repos.values()):
            raise ValueError("Registered workspace must contain all source repositories.")
        workspace = str(workspace)
    record = dict(version=1, profile_id=profile, project_id=project, repositories=repos, specs=specs, workspace=workspace)
    with lock():
        others = list(other_projects(record))
        for spec in specs.values():
            check_spec_scope(record, spec["path"], others)
        for root in source_roots(record):
            if (Path(root) == home() or home() in Path(root).parents or
                    (root != workspace and Path(root) in home().parents)):
                raise ValueError("Registered source overlaps the managed user home.")
            if any(overlapping(root, spec["path"]) for existing in others for spec in existing["specs"].values()):
                raise ValueError("Registered source overlaps another profile or project Spec.")
        for item in profiles():
            for existing in projects(item["profile_id"]):
                if (existing["profile_id"], existing["project_id"]) == (profile, project):
                    if existing != record:
                        raise ValueError("Conflicting registration; existing record preserved.")
                    return existing
                if common.intersection(entry["common_dir"] for entry in existing["repositories"].values()):
                    raise ValueError("Repository already belongs to another registered project.")
                if workspace and existing.get("workspace") == workspace:
                    raise ValueError("Workspace already belongs to another registered project.")
        if not (profile_path(profile) / "profile.json").is_file():
            raise ValueError(f"Unknown profile: {profile}")
        base = directory(project_path(profile, project), "Service registry links external Git repositories and Specs.")
        layers(base)
        graphs = directory(base / "graphs", "Content-addressed graph revisions and transactional index.")
        for name in ("expected", "observed", "candidate", "evidence"):
            directory(graphs / name, f"Immutable {name} graph and evidence objects.")
        for kind in ("runtime", "cache"):
            directory(runtime_path(record, kind), f"{kind} isolated for project {project}.")
        write(base / "project.json", record)
    return record


def get_project(profile, project):
    return read(project_path(profile, project) / "project.json")


def detect(path):
    path = Path(path).resolve()
    try:
        _, common = repository(path.parent if path.is_file() else path)
    except (ValueError, OSError):
        common = None
    matches = []
    for item in profiles():
        for record in projects(item["profile_id"]):
            if any(str(common) == repo["common_dir"] or Path(repo["common_dir"]) in (path, *path.parents)
                   for repo in record["repositories"].values()) or (
                (common is None and record.get("workspace") == str(path)) or
                any(spec["path"] == str(path) or (spec.get("kind") == "directory" and
                    Path(spec["path"]) in path.parents) for spec in record["specs"].values())
            ):
                matches.append(record)
    if len(matches) > 1:
        raise ValueError("Ambiguous project registry.")
    return matches[0] if matches else None


def select(path, profile=None, project=None):
    if profile == "legacy":
        return None
    detected = detect(path)
    explicit = get_project(profile, project) if profile and project else None
    if project and not profile:
        raise ValueError("--project-id requires --profile.")
    if detected and (profile and detected["profile_id"] != profile or explicit and detected != explicit):
        raise ValueError("Explicit selection conflicts with detected repository.")
    if profile and not (explicit or detected):
        raise ValueError("Select a registered project with --project-id.")
    if explicit and not detected:
        try:
            _, common = repository(path)
        except (ValueError, OSError):
            common = None
        if common and str(common) not in {r["common_dir"] for r in explicit["repositories"].values()}:
            raise ValueError("Current Git repository is outside the selected project.")
    return explicit or detected


def pin(record, location=None, checkout_location=None):
    if record is None:
        os.environ[SCOPE_ENV] = json.dumps({"legacy": True})
        return
    root = record.get("workspace")
    checkout = None
    for candidate in (checkout_location or location or Path.cwd(), location or Path.cwd(), Path.cwd()):
        try:
            tree, common = repository(candidate)
        except (ValueError, OSError):
            continue
        if str(common) in {repo["common_dir"] for repo in record["repositories"].values()}:
            checkout = str(tree)
            break
    if not root:
        root = checkout or next(iter(record["repositories"].values()))["path"]
    key = hashlib.sha256(os.fsencode(root)).hexdigest()[:24]
    os.environ[SCOPE_ENV] = json.dumps(dict(home=str(home()), profile_id=record["profile_id"],
                                          project_id=record["project_id"], workspace_root=root, workspace_key=key,
                                          checkout_root=checkout))
    directory(runtime_path(record), "Execution data for the pinned registered workspace.")


def pinned_workspace():
    scope = json.loads(os.environ.get(SCOPE_ENV, "{}"))
    return Path(scope["workspace_root"]) if scope.get("workspace_root") else None


def pinned_checkout():
    scope = json.loads(os.environ.get(SCOPE_ENV, "{}"))
    return Path(scope["checkout_root"]) if scope.get("checkout_root") else pinned_workspace()


def personal_settings():
    if not current():
        return {}
    path = checked(home() / "personal/settings/execution.json")
    return read(path) if path.is_file() else {}


def check_target(path):
    record = current()
    if not record:
        return
    detected = detect(path)
    if detected and (detected["profile_id"], detected["project_id"]) != (record["profile_id"], record["project_id"]):
        raise ValueError("Target belongs to a different profile or project.")


def owns_path(path):
    record = current()
    if not record:
        return True
    detected = detect(path)
    return detected is not None and (detected["profile_id"], detected["project_id"]) == (
        record["profile_id"], record["project_id"])


def current():
    raw = os.environ.get(SCOPE_ENV)
    if not raw:
        return None
    scope = json.loads(raw)
    if scope.get("legacy"):
        return None
    if scope["home"] != str(home()):
        raise ValueError("Pinned scope belongs to a different user home.")
    return get_project(scope["profile_id"], scope["project_id"])


def runtime_path(record, kind="runtime"):
    base = checked(profile_path(record["profile_id"]) / kind / record["project_id"])
    if kind == "runtime":
        scope = json.loads(os.environ.get(SCOPE_ENV, "{}"))
        if (scope.get("profile_id"), scope.get("project_id")) == (record["profile_id"], record["project_id"]):
            return checked(base / identifier(scope["workspace_key"]))
    return base


def arguments(commands):
    profile = commands.add_parser("profile").add_subparsers(dest="operation", required=True)
    profile.add_parser("init")
    profile.add_parser("list")
    for name in ("create", "show"):
        profile.add_parser(name).add_argument("profile_id")
    project = commands.add_parser("project").add_subparsers(dest="operation", required=True)
    project.add_parser("detect").add_argument("path", nargs="?", default=".")
    for name in ("register", "show", "list"):
        sub = project.add_parser(name)
        sub.add_argument("profile_id")
        if name != "list":
            sub.add_argument("project_id")
        if name == "register":
            sub.add_argument("--repo", action="append", required=True)
            sub.add_argument("--spec", action="append", required=True, help="ID=FILE or ID=DIRECTORY (recursive MD/HTML)")
            sub.add_argument("--integration-ref", default="refs/heads/main")
            sub.add_argument("--repo-ref", action="append", default=[], help="Override a repository integration ref: ID=REF")
            sub.add_argument("--workspace")


def command(args):
    op = args.operation
    if args.action == "profile":
        if op == "init":
            return initialize()
        if op == "create":
            return initialize(args.profile_id)
        if op == "list":
            return profiles()
        return read(profile_path(args.profile_id) / "profile.json")
    if op == "detect":
        return detect(args.path)
    if op == "list":
        return projects(args.profile_id)
    if op == "show":
        record = get_project(args.profile_id, args.project_id)
        for group in ("repositories", "specs"):
            for source in record[group].values():
                path = Path(source["path"])
                source["missing"] = not path.exists() or path.resolve() != path
        return record
    overrides = {}
    for value in args.repo_ref:
        key, sep, ref = value.partition("=")
        if not sep or key in overrides:
            raise ValueError("--repo-ref requires unique ID=REF arguments.")
        overrides[key] = ref
    return register(args.profile_id, args.project_id, source_entries(args.repo, True),
                    source_entries(args.spec), args.integration_ref, args.workspace, overrides)
