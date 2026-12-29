# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

import ast
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, call, patch
from zipfile import ZipFile

from screentime import APP_NAME
from screentime.model import Notice, parse_minutes
from screentime.release import APP_FILES, INSTALLED_LAUNCHERS, MODULES, RENDERER, RUNTIME_FILES, verify_bundle
from screentime.session_agent import notify


class ReleaseTests(unittest.TestCase):
    def test_project_headers(self):
        root = Path(__file__).resolve().parents[1]
        for folder in ("screentime", "scripts", "tests"):
            for path in (root / folder).rglob("*.py"):
                with self.subTest(file=path.name):
                    self.assertRegex(path.read_text(encoding="utf-8"),
                                     r"^# Project: STASI\n# Date: \d{4}-\d{2}-\d{2}\n# Author: \S[^\n]*\n")

    def test_zip_has_only_release_files_and_includes_parent_guide(self):
        from scripts import package

        with TemporaryDirectory() as folder:
            root = Path(folder)
            runtime, renderer, output = root / "python.zip", root / RENDERER, root / "release.zip"
            with ZipFile(runtime, "w") as archive:
                for name in RUNTIME_FILES:
                    archive.writestr(name, b"stub")
            renderer.write_bytes(b"stub")
            with self.assertRaisesRegex(ValueError, "checksum"):
                package.package(output, runtime, renderer)
            self.assertFalse(output.exists())
            with patch.object(package, "HASH", sha256(runtime.read_bytes()).hexdigest()):
                package.package(output, runtime, renderer)
            with ZipFile(output) as archive:
                expected = {
                    *INSTALLED_LAUNCHERS, "README.md", "CHANGELOG.md", "START HERE.txt", "docs/INSTALL.md",
                    "docs/HTTPS.md", "docs/BUILD.md", "docs/RELEASE-CHECKS.txt",
                    *(f"runtime/{name}" for name in RUNTIME_FILES),
                    *(f"screentime/{name}" for name in (*APP_FILES, RENDERER)),
                }
                self.assertCountEqual(archive.namelist(), [f"STASI/{name}" for name in expected])
                guide = archive.read("STASI/START HERE.txt").decode("utf-8")
                self.assertTrue(guide.startswith(APP_NAME + "\r\n"))
                for text in ("Open STASI Admin.cmd", "Export certificate", "Android", "macOS", "iPhone"):
                    self.assertIn(text, guide)
                for name in INSTALLED_LAUNCHERS:
                    self.assertIn(b"\r\n", archive.read(f"STASI/{name}"))
                archive.extractall(root / "extracted")
            verify_bundle(root / "extracted" / "STASI")

    def test_admin_weekly_minutes_disallow_invalid_strings(self):
        for value in ("", " 5", "1 ", "+5", "-1", "1.0", "1e2", "1\n5", "1_0", "０１", "00001",
                      "1441", "999999", "٠١", None, 10, False):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_minutes(value)
        for value in ("0", "0005", "10", "1440"):
            self.assertEqual(parse_minutes(value), int(value))

    def test_sound_types_and_unavailable_device(self):
        sound = Mock(MB_ICONHAND=16, MB_ICONEXCLAMATION=48, MB_ICONASTERISK=64)
        with patch.dict("sys.modules", {"winsound": sound}):
            notify(Notice("Two minutes left", "", 12.5))
            notify(Notice("One minute added", "", 12.5, tone="extra_time"))
            notify(Notice("Restrictions lifted", "", 12.5, tone="lifted"))
            notify(Notice("Save now", "", 60, until_closed=True))
            notify(Notice("Sign-out", "", 60), final=True)
            self.assertEqual(sound.MessageBeep.call_args_list, [call(i) for i in (48, 64, 64, 16, 16)])
            sound.MessageBeep.side_effect = RuntimeError("No sound device")
            notify(Notice("Sign-out", "", 60), final=True)

    def test_launcher_modules_and_relative_imports_are_in_bundle(self):
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(len(INSTALLED_LAUNCHERS), 2)
        for file in INSTALLED_LAUNCHERS:
            entry = (root / file).read_text().split("-m screentime.")[1].split()[0]
            self.assertIn(entry, MODULES)
        for file in APP_FILES:
            path = root / "screentime" / file
            self.assertTrue(path.is_file(), file)
            if file.endswith(".py"):
                for node in ast.walk(ast.parse(path.read_bytes())):
                    if isinstance(node, ast.ImportFrom) and node.level and node.module:
                        self.assertIn(node.module, MODULES, f"{file} requires {node.module}")

    def test_incomplete_extraction_fails_before_install(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for file in (*INSTALLED_LAUNCHERS, *(f"runtime/{name}" for name in RUNTIME_FILES),
                         *(f"screentime/{name}" for name in APP_FILES)):
                path = root / file
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            with self.assertRaisesRegex(OSError, RENDERER):
                verify_bundle(root)
            (root / "screentime" / RENDERER).touch()
            verify_bundle(root)
            (root / "runtime" / "_ssl.pyd").unlink()
            with self.assertRaisesRegex(OSError, "_ssl.pyd"):
                verify_bundle(root)
