"""CLI のテスト。氏名はすべて架空の値。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "pii-mask"


class CliTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def write(self, name, data):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def run_cli(self, script, *args):
        # 別のフォルダーから実行しても動くことを、すべてのテストで兼ねて確かめる
        return subprocess.run(
            [sys.executable, str(ROOT / script), *args],
            cwd=self.dir,
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True,
            encoding="utf-8",
        )

    def test_round_trip_keeps_bytes(self):
        sources = {
            "lf.txt": "佐藤\n鈴木様\n".encode(),
            "crlf.TXT": "佐藤\r\n".encode(),
            "bom.csv": "\ufeff氏名\r\n山田 太郎\r\n".encode(),
            "sjis.csv": "氏名\r\n高橋\r\n".encode("cp932"),
            "euc.txt": "昨日は高橋と鈴木が打ち合わせに参加した\n".encode("euc_jp"),
            "utf16.txt": b"\xff\xfe" + "佐藤\r\n".encode("utf-16-le"),
            "佐藤太郎/佐藤太郎_面談.md": "佐藤太郎\n".encode(),
            "鈴木_面談.md": "鈴木\n".encode(),
            "高橋_面談.md": "高橋\n".encode(),
        }
        for name, data in sources.items():
            self.write(f"in/{name}", data)
        result = self.run_cli("run_masker.py", "-i", "in", "-o", "out", "--save-mapping")
        self.assertEqual(result.returncode, 0, result.stderr)

        names = [p.relative_to(self.dir / "out").as_posix() for p in (self.dir / "out").rglob("*")]
        shown = "\n".join(names) + result.stdout + result.stderr
        for person in ("佐藤", "鈴木", "高橋"):
            self.assertNotIn(person, shown)
        # マスクした結果、同じ名前になるファイルを上書きしない
        self.assertIn("[人名_1]_面談.md", names)
        self.assertIn("[人名_1]_面談_2.md", names)
        self.assertNotIn("out.mapping.json", names)
        self.assertEqual((self.dir / "out/lf.txt").read_bytes(), "[人名_1]\n[人名_2]様\n".encode())

        result = self.run_cli("run_restore.py", "-i", "out", "-m", "out.mapping.json", "-o", "restored")
        self.assertEqual(result.returncode, 0, result.stderr)
        for name, data in sources.items():
            self.assertEqual((self.dir / "restored" / name).read_bytes(), data, name)

    def test_one_failure_does_not_stop_others(self):
        self.write("in/a.txt", b"\x00\x01\x02")
        self.write("in/b.txt", "佐藤\n")
        self.write("in/c.docx", b"x")
        result = self.run_cli("run_masker.py", "-i", "in", "-o", "out")
        self.assertEqual(result.returncode, 1)
        self.assertIn("失敗 1 件", result.stdout)
        self.assertIn(".docx 1 件", result.stderr)
        self.assertEqual((self.dir / "out/b.txt").read_text(encoding="utf-8"), "[人名_1]\n")

    def test_never_overwrites_source(self):
        source = self.write("in/a.txt", "佐藤\n")
        for target in ("in", "in/a.txt"):
            result = self.run_cli("run_masker.py", "-i", target, "-o", "in")
            self.assertEqual(result.returncode, 2)
        self.assertEqual(source.read_text(encoding="utf-8"), "佐藤\n")

    def test_output_inside_input_is_not_processed_again(self):
        self.write("in/a.txt", "佐藤\n")
        for _ in range(2):
            self.assertEqual(self.run_cli("run_masker.py", "-i", "in", "-o", "in/out").returncode, 0)
        files = [p.relative_to(self.dir).as_posix() for p in self.dir.rglob("*") if p.is_file()]
        self.assertEqual(sorted(files), ["in/a.txt", "in/out/a.txt"])

    def test_mapping_is_protected(self):
        self.write("in/a.txt", "佐藤\n")
        result = self.run_cli("run_masker.py", "-i", "in", "-o", "out", "--save-mapping", "out/m.json")
        self.assertEqual(result.returncode, 2)
        self.write("m.json", "{}")
        result = self.run_cli("run_masker.py", "-i", "in", "-o", "out", "--save-mapping", "m.json")
        self.assertEqual(result.returncode, 2)
        self.assertEqual((self.dir / "m.json").read_text(), "{}")

    def test_shared_numbers_avoid_tags_in_later_files(self):
        rules = (ROOT / "config/rules.yaml").read_text(encoding="utf-8")
        self.write("rules.yaml", rules.replace("reset_counter_per_file: true", "reset_counter_per_file: false"))
        self.write("in/1.txt", "佐藤\n")
        self.write("in/2.txt", "鈴木と佐藤と[人名_1]\n")
        result = self.run_cli("run_masker.py", "-i", "in", "-o", "out", "-c", "rules.yaml")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.dir / "out/1.txt").read_text(encoding="utf-8"), "[人名_2]\n")
        self.assertEqual((self.dir / "out/2.txt").read_text(encoding="utf-8"), "[人名_3]と[人名_2]と[人名_1]\n")

    def test_entity_missing_from_tag_map_is_rejected(self):
        rules = (ROOT / "config/rules.yaml").read_text(encoding="utf-8")
        self.write("rules.yaml", rules.replace("custom_terms: []", 'custom_terms: [{entity: TYPO, terms: ["x"]}]'))
        self.write("a.txt", "x")
        result = self.run_cli("run_masker.py", "-i", "a.txt", "-o", "out", "-c", "rules.yaml")
        self.assertEqual(result.returncode, 2)
        self.assertIn("TYPO", result.stderr)

    def test_restore_renamed_file_and_reject_unsafe_path(self):
        self.write("edited.md", "要約: [人名_1] と [人名_9]")
        entry = {"output": "sub/a.md", "source": "../evil.md", "mapping": {"[人名_1]": "佐藤"}}
        self.write("m.json", json.dumps({"version": 1, "files": [entry]}))
        result = self.run_cli("run_restore.py", "-i", "edited.md", "-m", "m.json", "-o", "r", "--as", "sub/a.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("対応表にないタグ: 1 件", result.stdout)
        self.assertEqual((self.dir / "r/edited.md").read_text(encoding="utf-8"), "要約: 佐藤 と [人名_9]")

        self.write("sub/a.md", "[人名_1]")
        result = self.run_cli("run_restore.py", "-i", "sub/a.md", "-m", "m.json", "-o", "r")
        self.assertEqual(result.returncode, 1)
        self.assertFalse((self.dir / "evil.md").exists())


if __name__ == "__main__":
    unittest.main()
