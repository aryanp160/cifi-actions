import os
import tempfile
import unittest
from pathlib import Path

import run_cifi


class FakeExporter:
    def write_json(
        self,
        report,
        handle,
        *,
        pretty,
        redact_secrets,
        max_bytes,
    ):
        handle.write('{"ok": true}')


@unittest.skipUnless(
    run_cifi._supports_descriptor_io(),
    "descriptor-relative no-follow operations are POSIX-only",
)
class DescriptorFilesystemTests(unittest.TestCase):
    def test_input_symlink_swap_after_validation_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            workspace = Path(temporary_directory) / "workspace"
            workspace.mkdir()
            input_path = workspace / "build.log"
            input_path.write_text("original", encoding="utf-8")
            outside = Path(temporary_directory) / "outside.log"
            outside.write_text("outside sentinel", encoding="utf-8")

            # Simulate an attacker replacing the input after path validation.
            run_cifi.workspace_file("build.log", "log-file", workspace, must_exist=True)
            input_path.unlink()
            input_path.symlink_to(outside)

            with self.assertRaises(OSError):
                run_cifi.read_workspace_log(workspace, "build.log", 1024)
            self.assertEqual(outside.read_text(encoding="utf-8"), "outside sentinel")

    def test_parent_directory_symlink_swap_after_validation_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            workspace = root / "workspace"
            source = workspace / "logs"
            source.mkdir(parents=True)
            (source / "build.log").write_text("original", encoding="utf-8")
            outside = root / "outside"
            outside.mkdir()
            (outside / "build.log").write_text("outside sentinel", encoding="utf-8")

            run_cifi.workspace_file(
                "logs/build.log", "log-file", workspace, must_exist=True
            )
            source.rename(workspace / "logs-original")
            (workspace / "logs").symlink_to(outside, target_is_directory=True)

            with self.assertRaises(OSError):
                run_cifi.read_workspace_log(workspace, "logs/build.log", 1024)
            self.assertEqual(
                (outside / "build.log").read_text(encoding="utf-8"),
                "outside sentinel",
            )

    def test_output_symlink_is_replaced_without_touching_its_target(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            workspace = root / "workspace"
            workspace.mkdir()
            outside = root / "outside-report.json"
            outside.write_text("do not overwrite", encoding="utf-8")
            target = workspace / "report.json"
            target.symlink_to(outside)

            run_cifi.write_workspace_report(
                workspace,
                "report.json",
                FakeExporter(),
                object(),
                max_bytes=1024,
                redact_secrets=True,
            )

            self.assertFalse(target.is_symlink())
            self.assertEqual(target.read_text(encoding="utf-8"), '{"ok": true}\n')
            self.assertEqual(outside.read_text(encoding="utf-8"), "do not overwrite")

    def test_output_symlink_parent_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            workspace = root / "workspace"
            workspace.mkdir()
            outside = root / "outside"
            outside.mkdir()
            (workspace / "reports").symlink_to(outside, target_is_directory=True)

            with self.assertRaises(OSError):
                run_cifi.write_workspace_report(
                    workspace,
                    "reports/report.json",
                    FakeExporter(),
                    object(),
                    max_bytes=1024,
                    redact_secrets=True,
                )
            self.assertFalse((outside / "report.json").exists())


class PortableFilesystemTests(unittest.TestCase):
    def test_reads_regular_log_within_limit(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            workspace = Path(temporary_directory)
            (workspace / "build.log").write_bytes(b"build failed")
            value = run_cifi.read_workspace_log(workspace, "build.log", 64)
            self.assertEqual(value, "build failed")

    def test_rejects_oversized_log_during_descriptor_read(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            workspace = Path(temporary_directory)
            (workspace / "build.log").write_bytes(b"x" * 33)
            with self.assertRaisesRegex(ValueError, "exceeds the configured maximum"):
                run_cifi.read_workspace_log(workspace, "build.log", 32)


if __name__ == "__main__":
    unittest.main()
