from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pixel_panel import adb, phone_files


class ListingParsingTests(unittest.TestCase):
    def test_parse_listing_dirs_first_and_ignores_dot_entries(self) -> None:
        output = "zeta.txt\nCamera/\n.\n..\nalpha.txt\nDocuments/\nMy File.pdf\n"
        entries = phone_files.parse_listing(output)
        self.assertEqual(
            entries,
            [
                phone_files.PhoneEntry("Camera", True),
                phone_files.PhoneEntry("Documents", True),
                phone_files.PhoneEntry("alpha.txt", False),
                phone_files.PhoneEntry("My File.pdf", False),
                phone_files.PhoneEntry("zeta.txt", False),
            ],
        )

    def test_parse_listing_handles_crlf_and_duplicates(self) -> None:
        output = "b.txt\r\na.txt\r\nb.txt\r\n\r\nFolder/\r\n"
        entries = phone_files.parse_listing(output)
        self.assertEqual(
            entries,
            [
                phone_files.PhoneEntry("Folder", True),
                phone_files.PhoneEntry("a.txt", False),
                phone_files.PhoneEntry("b.txt", False),
            ],
        )

    def test_list_directory_quotes_remote_path(self) -> None:
        with mock.patch.object(phone_files.adb, "run", return_value="a.txt\nSub/\n") as run:
            entries = phone_files.list_directory("SERIAL", "/sdcard/My Files")
        run.assert_called_once_with(
            "SERIAL",
            ["shell", "ls -1Ap -- '/sdcard/My Files'"],
            timeout=phone_files.LIST_TIMEOUT,
        )
        self.assertEqual(
            entries,
            [
                phone_files.PhoneEntry("Sub", True),
                phone_files.PhoneEntry("a.txt", False),
            ],
        )


class PathAndNameTests(unittest.TestCase):
    def test_normalize_remote_path(self) -> None:
        self.assertEqual(phone_files.normalize_remote_path(""), "/sdcard")
        self.assertEqual(phone_files.normalize_remote_path("Download"), "/sdcard/Download")
        self.assertEqual(phone_files.normalize_remote_path("//sdcard/Download/"), "/sdcard/Download")
        self.assertEqual(phone_files.normalize_remote_path("/sdcard/a/../b"), "/sdcard/b")
        self.assertEqual(phone_files.normalize_remote_path("/sdcard/odd\\name.txt"), "/sdcard/odd\\name.txt")
        self.assertEqual(phone_files.normalize_remote_path(".."), "/")

    def test_join_and_parent(self) -> None:
        self.assertEqual(phone_files.join_remote("/sdcard/Download", "a.txt"), "/sdcard/Download/a.txt")
        self.assertEqual(phone_files.join_remote("/", "sdcard"), "/sdcard")
        self.assertEqual(phone_files.parent_remote("/sdcard/Download/a.txt"), "/sdcard/Download")
        self.assertEqual(phone_files.parent_remote("/sdcard"), "/")
        self.assertEqual(phone_files.parent_remote("/"), "/")

    def test_sanitize_local_name(self) -> None:
        self.assertEqual(phone_files.sanitize_local_name("photo.jpg"), "photo.jpg")
        self.assertEqual(phone_files.sanitize_local_name("../../etc/passwd"), "passwd")
        self.assertEqual(phone_files.sanitize_local_name("..\\secret.txt"), "secret.txt")
        self.assertEqual(phone_files.sanitize_local_name(".."), "phone-file")
        self.assertEqual(phone_files.sanitize_local_name(""), "phone-file")

    def test_unique_name(self) -> None:
        self.assertEqual(phone_files.unique_name("a.txt", set()), "a.txt")
        self.assertEqual(phone_files.unique_name("a.txt", {"a.txt"}), "a (1).txt")
        self.assertEqual(
            phone_files.unique_name("a.txt", {"a.txt", "a (1).txt"}),
            "a (2).txt",
        )
        self.assertEqual(phone_files.unique_name("report", {"report"}), "report (1)")
        self.assertEqual(phone_files.unique_name(".nomedia", {".nomedia"}), ".nomedia (1)")
        self.assertEqual(
            phone_files.unique_name("archive.tar.gz", {"archive.tar.gz"}),
            "archive.tar (1).gz",
        )

    def test_unique_destination_checks_disk_and_reservations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "photo.jpg").write_bytes(b"old")
            taken: set[str] = set()
            first = phone_files.unique_destination(folder, "photo.jpg", taken)
            second = phone_files.unique_destination(folder, "photo.jpg", taken)
            other = phone_files.unique_destination(folder, "new.txt", taken)
            self.assertEqual(first, folder / "photo (1).jpg")
            self.assertEqual(second, folder / "photo (2).jpg")
            self.assertEqual(other, folder / "new.txt")
            self.assertEqual(taken, {"photo (1).jpg", "photo (2).jpg", "new.txt"})


class TransferTests(unittest.TestCase):
    def test_push_files_creates_folder_and_avoids_remote_collisions(self) -> None:
        calls: list[list[str]] = []

        def fake_run(serial: str, args: list[str], timeout: float = 8.0) -> str:
            del serial, timeout
            calls.append(args)
            if args[:2] == ["shell", "ls -1Ap -- /sdcard/Download/PixelPanel"]:
                return "existing.txt\n"
            return ""

        with tempfile.TemporaryDirectory() as tmp:
            first = Path(tmp) / "existing.txt"
            second = Path(tmp) / "fresh file.txt"
            first.write_text("one", encoding="utf-8")
            second.write_text("two", encoding="utf-8")
            with mock.patch.object(phone_files.adb, "run", side_effect=fake_run):
                sent, errors = phone_files.push_files("SERIAL", [first, second])

        self.assertEqual((sent, errors), (2, ""))
        self.assertEqual(calls[0], ["shell", "mkdir -p /sdcard/Download/PixelPanel"])
        pushes = [args for args in calls if args and args[0] == "push"]
        self.assertEqual(
            pushes,
            [
                ["push", str(first), "/sdcard/Download/PixelPanel/existing (1).txt"],
                ["push", str(second), "/sdcard/Download/PixelPanel/fresh file.txt"],
            ],
        )
        scans = [
            args
            for args in calls
            if len(args) == 2 and args[0] == "shell" and "MEDIA_SCANNER" in args[1]
        ]
        self.assertEqual(len(scans), 2)
        self.assertIn("file:///sdcard/Download/PixelPanel/existing%20%281%29.txt", scans[0][1])
        self.assertIn("file:///sdcard/Download/PixelPanel/fresh%20file.txt", scans[1][1])

    def test_push_files_reports_partial_failure(self) -> None:
        calls: list[list[str]] = []

        def fake_run(serial: str, args: list[str], timeout: float = 8.0) -> str:
            del serial, timeout
            calls.append(args)
            if args[0] == "push" and args[1].endswith("bad.bin"):
                raise adb.AdbError("permission denied")
            return ""

        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "good.txt"
            bad = Path(tmp) / "bad.bin"
            good.write_text("ok", encoding="utf-8")
            bad.write_bytes(b"\x00")
            with mock.patch.object(phone_files.adb, "run", side_effect=fake_run):
                sent, errors = phone_files.push_files("SERIAL", [bad, good])

        self.assertEqual(sent, 1)
        self.assertIn("bad.bin", errors)
        self.assertIn("permission denied", errors)

    def test_pull_files_collision_safe_and_removes_partial_failure(self) -> None:
        calls: list[list[str]] = []

        def fake_run(serial: str, args: list[str], timeout: float = 8.0) -> str:
            del serial, timeout
            calls.append(args)
            if args[0] == "pull":
                remote, local = args[1], Path(args[2])
                if remote.endswith("missing.txt"):
                    local.write_text("partial", encoding="utf-8")
                    raise adb.AdbError("remote object does not exist")
                local.write_text(f"from {remote}", encoding="utf-8")
            return ""

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "saved"
            folder.mkdir()
            (folder / "report.pdf").write_text("already here", encoding="utf-8")
            with mock.patch.object(phone_files.adb, "run", side_effect=fake_run):
                saved, errors = phone_files.pull_files(
                    "SERIAL",
                    [
                        "/sdcard/Download/report.pdf",
                        "/sdcard/Download/missing.txt",
                        "/sdcard/Download/report.pdf",
                    ],
                    folder,
                )
            self.assertEqual(
                saved,
                [folder / "report (1).pdf", folder / "report (2).pdf"],
            )
            self.assertEqual(
                (folder / "report (1).pdf").read_text(encoding="utf-8"),
                "from /sdcard/Download/report.pdf",
            )
            self.assertEqual((folder / "report.pdf").read_text(encoding="utf-8"), "already here")
            self.assertIn("missing.txt", errors)
            self.assertIn("remote object does not exist", errors)
            self.assertFalse((folder / "missing.txt").exists())
            self.assertEqual(len(calls), 3)

    def test_pull_files_rejects_directory_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(phone_files.adb, "run") as run:
                saved, errors = phone_files.pull_files("SERIAL", ["/sdcard/Download/"], Path(tmp))
        self.assertEqual(saved, [])
        self.assertIn("not a file", errors)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
