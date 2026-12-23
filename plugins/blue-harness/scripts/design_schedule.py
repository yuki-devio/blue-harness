"""Install the per-workspace daily design reader for the current OS user."""
import os
from pathlib import Path
import plistlib
import subprocess
import sys

import design_master as master
import profiles
import workspace


def prepare(root):
    # Keep the small reader available after a host cleans its versioned plugin cache.
    base = master.directory(root)
    target = base / "reader"
    if target.resolve() != target:
        raise ValueError("시안 예약 실행 경로를 확인하세요.")
    for sub in ("scripts", "templates"):
        folder = target / sub
        if folder.resolve() != folder:
            raise ValueError("시안 예약 실행 경로를 확인하세요.")
        folder.mkdir(parents=True, exist_ok=True)
    for name in ("workspace.py", "profiles.py", "design_master.py", "design_sources.py", "design_pen_export.py",
                 "design_approval.py", "ui_review.py", "ui_html.py", "ui_figma.py", "design_followups.py", "team_design.py",
                 "ui_policy.py", "ui_source.py", "design_audit.py"):
        master.write(target/"scripts"/name, Path(__file__).with_name(name).read_bytes())
    master.write(target/"templates/service.pen", (master.TEMPLATES/"service.pen").read_bytes())
    args = [sys.executable, str(target/"scripts/design_sources.py"), str(root)]
    if profiles.current():
        args.extend([str(profiles.home()), os.environ[profiles.SCOPE_ENV]])
    return args


def service_name(root):
    scope = profiles.current()
    identity = workspace.runtime_dir(root) if scope else root
    return "dev.blue-harness.design-" + master.sha(os.fsencode(identity))[:16]


def configure(root, enable=True):
    name = service_name(root)
    try:
        if sys.platform == "darwin":
            plist = Path.home()/"Library/LaunchAgents"/(name+".plist")
            domain = "gui/" + str(os.getuid())
            if not enable:
                if plist.exists():
                    subprocess.run(["launchctl", "bootout", domain, str(plist)], capture_output=True)
                    plist.unlink()
                return "해제"
            args = prepare(root)
            plist.parent.mkdir(parents=True, exist_ok=True)
            master.write(plist, plistlib.dumps(dict(Label=name, ProgramArguments=args,
                         StartCalendarInterval=dict(Hour=10, Minute=0), RunAtLoad=True)))
            if subprocess.run(["launchctl", "print", domain+"/"+name], capture_output=True).returncode:
                subprocess.run(["launchctl", "bootstrap", domain, str(plist)], capture_output=True, check=True)
            return "launchd · 매일 10:00"
        if sys.platform.startswith("linux"):
            folder = Path(os.environ.get("XDG_CONFIG_HOME", Path.home()/".config"))/"systemd/user"
            unit, timer = folder/(name+".service"), folder/(name+".timer")
            ctl = ["systemctl", "--user"]
            if not enable:
                if timer.exists():
                    subprocess.run([*ctl, "disable", "--now", timer.name], check=True, capture_output=True)
                    timer.unlink()
                    unit.unlink(missing_ok=True)
                    subprocess.run([*ctl, "daemon-reload"], check=True, capture_output=True)
                return "해제"
            args = prepare(root)
            folder.mkdir(parents=True, exist_ok=True)
            # systemd expands percent specifiers and dollars even inside quotes.
            cmd = " ".join('"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"' for s in args)
            master.write(unit, ("[Unit]\nDescription=Blue Harness design sync\n[Service]\nType=oneshot\nExecStart="+cmd+"\n").encode())
            master.write(timer, ("[Unit]\nDescription=Daily design sync\n[Timer]\nOnCalendar=*-*-* 10:00:00\n"
                                 "Persistent=true\n[Install]\nWantedBy=timers.target\n").encode())
            subprocess.run([*ctl, "daemon-reload"], check=True, capture_output=True)
            subprocess.run([*ctl, "enable", "--now", timer.name], check=True, capture_output=True)
            return "systemd 사용자 타이머 · 매일 10:00"
    except (OSError, subprocess.SubprocessError) as exc:
        return f"예약 설정 실패 · {exc}. workflow design-sync로 재시도할 수 있습니다."
    return "자동 예약 미지원 · workflow design-sync로 갱신하세요."
