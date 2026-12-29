# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Build the STASI Windows x64 release using the pinned Python distribution."""
from argparse import ArgumentParser
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import sys
from textwrap import fill
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

VERSION = "3.14.11"
HASH = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
URL = f"https://www.python.org/ftp/python/{VERSION}/python-{VERSION}-embed-amd64.zip"
ROOT = Path(__file__).resolve().parents[1]


sys.path.insert(0, str(ROOT))
from screentime import APP_NAME
from screentime.release import APP_FILES, INSTALLED_LAUNCHERS, RENDERER

GUIDES = ("docs/INSTALL.md", "docs/HTTPS.md")


def windows_text(text):
    return text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8")


def parent_guide():
    """Make the Markdown guides readable in Notepad, using the same instructions."""
    lines = [APP_NAME, "Windows x64  |  Parent guide", ""]
    for name in GUIDES:
        for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
            line = re.sub(r"\[([^]]+)\]\(([^)]+)\)", r"\1 (\2)", line)
            line = line.replace("**", "").replace("`", "")
            if line.startswith("#"):
                title = line.lstrip("# ")
                lines.extend([title, ("=" if line.startswith("# ") else "-") * len(title)])
            else:
                indent = "   " if re.match(r"^(?:[0-9]+\.|-) ", line) else ""
                lines.append(fill(line, 86, subsequent_indent=indent, break_long_words=False,
                                  break_on_hyphens=False))
        lines.extend(["", ""])
    return windows_text("\n".join(lines))


def package(output, runtime, composition):
    if runtime:
        data = runtime.read_bytes()
    else:
        with urlopen(URL, timeout=30) as response:
            data = response.read(30_000_000)
    if sha256(data).hexdigest() != HASH:
        raise ValueError("Python runtime checksum did not match the published SHA-256.")

    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(BytesIO(data)) as python, ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for member in python.infolist():
            contents = python.read(member)
            if member.filename == "python314._pth":
                contents = contents.rstrip() + b"\r\n..\r\n"
            archive.writestr("STASI/runtime/" + member.filename, contents)
        for relative in APP_FILES:
            archive.write(ROOT / "screentime" / relative, "STASI/screentime/" + relative)
        for name in INSTALLED_LAUNCHERS:
            archive.writestr("STASI/" + name, windows_text((ROOT / name).read_text(encoding="ascii")))
        for name in ("README.md", "CHANGELOG.md", *GUIDES, "docs/RELEASE-CHECKS.txt", "docs/BUILD.md"):
            archive.write(ROOT / name, "STASI/" + name)
        archive.writestr("STASI/START HERE.txt", parent_guide())
        archive.write(composition, "STASI/screentime/" + RENDERER)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--runtime", type=Path, help="Use a downloaded official Windows embeddable package.")
    parser.add_argument("--composition", type=Path, required=True, help="Path to the x64 DirectComposition DLL.")
    args = parser.parse_args()
    package(args.output, args.runtime, args.composition)
