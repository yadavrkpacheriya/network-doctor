"""Disk rescue: the order that keeps files, the guard on the destructive step, and the carver."""
import io
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_carve as C  # noqa: E402
import nd_rescue as R  # noqa: E402

GOOD = {"Number": 2, "SerialNumber": "SN12345", "FriendlyName": "SanDisk SSD",
        "Size": 240057409536, "PartitionStyle": "GPT", "OperationalStatus": "Online",
        "volumes": [{"FileSystem": "NTFS"}]}


class Verdict(unittest.TestCase):
    def test_no_size_is_locked(self):
        self.assertEqual(R.verdict({"Size": 0, "OperationalStatus": "No Media"})[0], R.LOCKED)

    def test_formatted_disk_has_no_table(self):
        d = dict(GOOD, PartitionStyle="RAW", volumes=[])
        self.assertEqual(R.verdict(d)[0], R.NO_TABLE)

    def test_unreadable_filesystem_is_raw(self):
        self.assertEqual(R.verdict(dict(GOOD, volumes=[{"FileSystem": ""}]))[0], R.RAW_FS)

    def test_healthy_disk_reads(self):
        self.assertEqual(R.verdict(GOOD)[0], R.READABLE)

    def test_locked_disk_is_told_the_truth(self):
        _, meaning, can = R.verdict({"Size": 0})
        self.assertIn("no software", (meaning + can).lower())


class Destructive(unittest.TestCase):
    def test_needs_the_serial_typed_back(self):
        self.assertTrue(R.make_usable_commands(GOOD, "SN12345"))
        self.assertEqual(R.make_usable_commands(GOOD, "sn12345"), [])
        self.assertEqual(R.make_usable_commands(GOOD, ""), [])

    def test_never_the_disk_windows_runs_from(self):
        self.assertEqual(R.make_usable_commands(dict(GOOD, IsBoot=True), "SN12345"), [])
        self.assertEqual(R.make_usable_commands(dict(GOOD, IsSystem=True), "SN12345"), [])

    def test_deep_clean_writes_the_whole_surface(self):
        self.assertIn("clean all", R.make_usable_commands(GOOD, "SN12345", deep=True)[0])
        self.assertNotIn("clean all", " ".join(R.make_usable_commands(GOOD, "SN12345")))

    def test_label_cannot_smuggle_a_command(self):
        cmds = R.make_usable_commands(GOOD, "SN12345", label="A; Remove-Item C:\\ -Recurse")
        self.assertNotIn("Remove-Item", " ".join(cmds))

    def test_look_commands_only_read(self):
        text = " ".join(c for _, c in R.look_commands())
        # Format-Table / Format-List only print; Format-Volume writes
        for bad in ("Clear-Disk", "Format-Volume", "Remove-", "Initialize-", "New-Partition", "diskpart",
                    "Set-Disk", "Set-Partition"):
            self.assertNotIn(bad, text)


class Stages(unittest.TestCase):
    def test_runs_in_order_and_stops_when_the_disk_returns(self):
        self.assertEqual(R.next_stage(set(), False), "rescan")
        self.assertEqual(R.next_stage({"rescan"}, False), "controller")
        self.assertIsNone(R.next_stage({"rescan"}, True))
        self.assertIsNone(R.next_stage(set(R.STAGES), False))

    def test_the_last_word_is_honest(self):
        text = " ".join(t for _, t in R.linux_plan()).lower()
        self.assertIn("lab", text)
        self.assertIn("ddrescue", text)


class Imaging(unittest.TestCase):
    def test_a_bad_spot_does_not_shift_everything_after_it(self):
        data = bytes(range(256)) * (4 * 4096)          # 4 MiB

        class Bad(io.BytesIO):
            def read(self, n=-1):
                if 2 << 20 <= self.tell() < (2 << 20) + 65536:
                    raise OSError("bad sector")
                return super().read(n)
        out = io.BytesIO()
        res = R.read_image(Bad(data), out, len(data))
        img = out.getvalue()
        self.assertEqual(len(img), len(data))          # same size: offsets preserved
        self.assertEqual(res["bad_bytes"], 65536)
        self.assertEqual(res["bad_ranges"], [(2 << 20, (2 << 20) + 65536)])
        self.assertEqual(img[:2 << 20], data[:2 << 20])
        tail = (2 << 20) + 65536
        self.assertEqual(img[tail:], data[tail:])      # everything after the hole still lines up

    def test_stop_is_obeyed(self):
        src = io.BytesIO(b"x" * (4 << 20))
        res = R.read_image(src, io.BytesIO(), 4 << 20, should_stop=lambda: True)
        self.assertTrue(res["stopped"])
        self.assertEqual(res["copied"], 0)


class Protecting(unittest.TestCase):
    def test_only_real_counters_raise_a_line(self):
        self.assertEqual(R.health_judge({"Wear": 10, "Temperature": 40, "PowerOnHours": 100}), [])
        self.assertEqual(R.health_judge({}), [])
        self.assertEqual(R.health_judge({"Wear": "", "Temperature": None}), [])

    def test_an_uncorrected_read_error_is_critical(self):
        sev, key, text = R.health_judge({"ReadErrorsUncorrected": 1})[0]
        self.assertEqual((sev, key), ("critical", "ReadErrorsUncorrected"))
        self.assertIn("today", text)

    def test_worn_out_flash_reports_the_number_it_was_given(self):
        self.assertIn("95%", R.health_judge({"Wear": 95})[0][2])

    def test_the_health_command_only_reads(self):
        c = R.health_command(2)
        for bad in ("Clear-Disk", "Format-Volume", "Set-", "Remove-", "diskpart"):
            self.assertNotIn(bad, c)

    def test_the_rules_name_the_two_things_that_killed_the_drives(self):
        joined = " ".join(R.RULES).lower()
        self.assertIn("usb-sata", joined)
        self.assertIn("firmware", joined)


class Carving(unittest.TestCase):
    def _image(self, d):
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("word/document.xml", "<x>" + "a" * 9000 + "</x>")
        path = os.path.join(d, "x.img")
        with open(path, "wb") as f:
            f.write(b"\x00" * 5000)
            f.write(b"\xff\xd8\xff" + b"J" * 9000 + b"\xff\xd9")
            f.write(b"\x11" * 3000)
            f.write(b"\x89PNG\r\n\x1a\n" + b"P" * 9000 + b"IEND\xaeB`\x82")
            f.write(b"\x22" * 1000)
            f.write(b"%PDF-1.4" + b"D" * 9000 + b"%%EOF")
            f.write(b"\x33" * 500)
            f.write(z.getvalue())
            f.write(b"\x00" * 4000)
        return path

    def test_finds_photos_and_documents_with_no_filesystem(self):
        with tempfile.TemporaryDirectory() as d:
            res = C.carve(self._image(d), os.path.join(d, "out"))
            self.assertEqual(res["found"], {"jpg": 1, "png": 1, "pdf": 1, "docx": 1})
            for path, _, _, size in res["files"]:
                self.assertEqual(os.path.getsize(path), size)

    def test_a_carved_docx_really_opens(self):
        with tempfile.TemporaryDirectory() as d:
            res = C.carve(self._image(d), os.path.join(d, "out"))
            docx = [p for p, k, _, _ in res["files"] if k == "docx"][0]
            with zipfile.ZipFile(docx) as zf:
                self.assertIn("word/document.xml", zf.namelist())

    def test_an_empty_image_says_why_instead_of_failing(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "blank.img")
            with open(path, "wb") as f:
                f.write(b"\x00" * (1 << 20))
            res = C.carve(path, os.path.join(d, "out"))
            self.assertEqual(res["found"], {})
            self.assertIn("TRIM", C.summary(res))

    def test_a_header_on_a_chunk_boundary_is_not_missed(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "b.img")
            chunk = 1 << 16
            with open(path, "wb") as f:
                f.write(b"\x00" * (chunk - 2))
                f.write(b"\xff\xd8\xff" + b"J" * 9000 + b"\xff\xd9")
                f.write(b"\x00" * 1000)
            res = C.carve(path, os.path.join(d, "out"), chunk=chunk, overlap=1 << 14)
            self.assertEqual(res["found"].get("jpg"), 1)

    def test_noise_is_not_written_out(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "n.img")
            with open(path, "wb") as f:
                f.write(b"\xff\xd8\xff" + b"J" * 50 + b"\xff\xd9")   # far below MIN_SIZE
            res = C.carve(path, os.path.join(d, "out"))
            self.assertEqual(res["found"], {})


def load_tests(loader, tests, pattern):
    s = unittest.TestSuite()
    for c in (Verdict, Destructive, Stages, Imaging, Protecting, Carving):
        s.addTests(loader.loadTestsFromTestCase(c))
    return s


if __name__ == "__main__":
    unittest.main()
