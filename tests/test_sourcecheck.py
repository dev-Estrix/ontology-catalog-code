"""Offline checks with disposable trees and invented patterns."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ontology_catalog.sourcecheck import check_tree


class SourceTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tree = Path(directory.name)

    def refused(self, root=None):
        messages = StringIO()
        with redirect_stdout(messages), redirect_stderr(messages):
            with self.assertRaises(ValueError) as caught:
                check_tree(self.tree if root is None else root)
        self.assertEqual(str(caught.exception), "Source tree check stopped")
        self.assertEqual(messages.getvalue(), "")

    def test_regular_files_counted_once_and_generated_output_ignored(self):
        self.assertEqual(check_tree(self.tree), 0)
        for folder in (".git", ".venv", "build", "lib/__pycache__", "out", "dist", "site", "_site", "generated"):
            path = self.tree / folder
            path.mkdir(parents=True, exist_ok=True)
            (path / ".env").write_bytes(b"")
        workflow = self.tree / ".github" / "workflows" / "test.yml"
        workflow.parent.mkdir(parents=True)
        workflow.write_bytes(b"token: \x24{{ secrets.GITHUB_TOKEN }}")
        note = self.tree / "README.md"
        text = b"https://example.org/home/demo\nUse the sample file."
        note.write_bytes(text)
        self.assertEqual(check_tree(self.tree), 2)
        self.assertEqual(note.read_bytes(), text)

    def test_credential_files_are_rejected_even_when_empty(self):
        for name in (".env", ".env.test", ".netrc", "bundle.PEM", "server.key", "id_ed25519",
                     "local.pfx", "client.p12", "credentials.json", "secrets.yml"):
            with self.subTest(name=name):
                target = self.tree / name
                target.touch()
                self.refused()
                target.unlink()

    def test_local_and_runner_paths(self):
        note = self.tree / "note"
        for path in ("Users/sample", "home/runner/work", "root/work", "__w/task",
                     "private/var/folders/demo", "private/tmp/task"):
            with self.subTest(path=path):
                note.write_bytes(b"input = " + b"/" + path.encode())
                self.refused()
        note.write_bytes(b"file:" + b"/" * 3 + b"Users/sample/test")
        self.refused()
        note.write_bytes(b"C:" + b"\\".join([b"", b"Users", b"sample"]))
        self.refused()
        note.write_bytes(b"~" + b"/folder")
        self.refused()

    def test_credential_markers_cross_read_boundaries(self):
        note = self.tree / "example"
        for sample in (
            b"ghp_" + b"x" * 36,
            b"github_pat_" + b"x" * 40,
            b"AKIA" + b"0" * 16,
            b"Bearer " + b"x" * 30,
            b"-----BEGIN " + b"OPENSSH PRIVATE KEY-----",
        ):
            note.write_bytes(b" " * (65536 - 3) + sample)
            self.refused()

    def test_links_are_never_accepted(self):
        source = self.tree / "source"
        source.mkdir()
        target = source / "note"
        target.touch()
        for name, destination in (("link", target), ("site", source), ("broken", self.tree / "missing")):
            link = self.tree / name
            link.symlink_to(destination, target_is_directory=destination.is_dir())
            self.refused()
            if name == "site":
                self.refused(link)
            link.unlink()

    def test_missing_root_has_no_path_in_diagnostics(self):
        self.refused(self.tree / "marker")
