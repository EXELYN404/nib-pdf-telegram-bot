"""Uji pelacak PDF duplikat (hash SHA-256 + jendela waktu)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from services.duplicates import DuplicateTracker, file_digest


class FileDigestTest(unittest.TestCase):
    def test_same_content_same_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            first = Path(tmp) / "a.pdf"
            second = Path(tmp) / "b.pdf"
            first.write_bytes(b"%PDF-1.4 isi sama")
            second.write_bytes(b"%PDF-1.4 isi sama")
            self.assertEqual(file_digest(first), file_digest(second))

    def test_different_content_different_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            first = Path(tmp) / "a.pdf"
            second = Path(tmp) / "b.pdf"
            first.write_bytes(b"%PDF-1.4 satu")
            second.write_bytes(b"%PDF-1.4 dua")
            self.assertNotEqual(file_digest(first), file_digest(second))


class DuplicateTrackerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tracker = DuplicateTracker(window_seconds=3600)

    def test_unknown_digest_is_not_duplicate(self) -> None:
        self.assertIsNone(self.tracker.check(1, "abc"))

    def test_remembered_digest_is_duplicate(self) -> None:
        self.tracker.remember(1, "abc", "nib.pdf")
        seen = self.tracker.check(1, "abc")
        self.assertIsNotNone(seen)
        self.assertEqual(seen.file_name, "nib.pdf")

    def test_duplicate_is_per_user(self) -> None:
        self.tracker.remember(1, "abc", "nib.pdf")
        self.assertIsNone(self.tracker.check(2, "abc"))

    def test_window_expires(self) -> None:
        with mock.patch("services.duplicates.time.time", return_value=1000.0):
            self.tracker.remember(1, "abc", "nib.pdf")
        with mock.patch("services.duplicates.time.time", return_value=1000.0 + 3601):
            self.assertIsNone(self.tracker.check(1, "abc"))

    def test_oldest_entries_are_pruned(self) -> None:
        tracker = DuplicateTracker(window_seconds=3600, max_entries=2)
        with mock.patch("services.duplicates.time.time", return_value=1000.0):
            tracker.remember(1, "a", "a.pdf")
        with mock.patch("services.duplicates.time.time", return_value=1001.0):
            tracker.remember(1, "b", "b.pdf")
        with mock.patch("services.duplicates.time.time", return_value=1002.0):
            tracker.remember(1, "c", "c.pdf")
            self.assertEqual(len(tracker), 2)
            self.assertIsNone(tracker.check(1, "a"))
            self.assertIsNotNone(tracker.check(1, "c"))

    def test_forget_removes_entry(self) -> None:
        self.tracker.remember(1, "abc", "nib.pdf")
        self.tracker.forget(1, "abc")
        self.assertIsNone(self.tracker.check(1, "abc"))


if __name__ == "__main__":
    unittest.main()
