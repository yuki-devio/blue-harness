"""현재 소스에서 기준 HTML 또는 실행 화면 PNG를 만들고 재현 근거를 보관한다."""
import argparse
import json
from pathlib import Path
import subprocess

from ui_html import SourcePage
from ui_review import digest, local_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--file", action="append", default=[], dest="files")
    parser.add_argument("--html", help="프로젝트 기준 실제 정적 HTML 진입점")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if bool(command) == bool(args.html):
        parser.error("실제 화면을 출력하는 명령 또는 --html <원본> 중 하나를 지정하세요.")
    root = args.source.resolve()
    files = {name: digest(local_file(root, name).read_bytes()) for name in args.files}
    if args.html:
        page = SourcePage(root)
        data = page.bundle(local_file(root, args.html))
        files.update(page.files)
        tool = "source-html"
    else:
        if not files:
            parser.error("프로젝트 렌더러의 소스 근거를 --file로 지정하세요.")
        data = subprocess.check_output(command, cwd=root)
        tool = Path(command[0]).name
        if args.output.suffix.lower() == ".html":
            # Prerendered output must already include its CSS and assets or use --html.
            page = SourcePage(root)
            page.base = root
            page.feed(data.decode("utf-8"))
            page.close()
            data = "".join(page.parts).encode()
            files.update(page.files)
        elif not data.startswith(b"\x89PNG\r\n\x1a\n"):
            parser.error("캡처 명령에서 실제 화면 PNG가 필요합니다.")
    if any(digest(local_file(root, name).read_bytes()) != sha for name, sha in files.items()):
        parser.error("캡처 중 원본이 바뀌었습니다.")
    with args.output.open("xb") as output:
        output.write(data)
    receipt = dict(source=str(root), files=files, sha256=digest(data), tool=tool)
    with args.output.with_suffix(".capture.json").open("x", encoding="utf-8") as out:
        json.dump(receipt, out, ensure_ascii=False)


if __name__ == "__main__":
    main()
