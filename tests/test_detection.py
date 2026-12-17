"""検出と仮名化のテスト。氏名、番号、会社名はすべて架空の値。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pii-mask"))

from masker.pipeline import StaticMaskingPipeline  # noqa: E402


class DetectionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pipeline = StaticMaskingPipeline()

    def mask(self, text, suffix=""):
        masked, mapping = self.pipeline.process_text(text, suffix=suffix)
        self.assertEqual(self.pipeline.restore_text(masked, mapping), text, "復元結果が原文と一致しない")
        return masked

    def check(self, cases, suffix=""):
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(self.mask(text, suffix), expected)

    def test_ginza_results_are_used(self):
        self.check([
            ("山田太郎は田中電機の社員", "[人名_1]は[組織名_1]の社員"),
            ("トヨタ自動車とソニーに訪問", "[組織名_1]と[組織名_2]に訪問"),
        ])

    def test_company_boundaries(self):
        self.check([
            ("佐藤より株式会社サンプル商事へ送付", "[人名_1]より[組織名_1]へ送付"),
            ("昨日、株式会社サンプル商事の鈴木様と佐藤が実施。", "昨日、[組織名_1]の[人名_1]様と[人名_2]が実施。"),
            ("昨日株式会社アルファの件で相談した", "昨日[組織名_1]の件で相談した"),
            ("サンプル商事株式会社代表取締役 佐藤太郎", "[組織名_1]代表取締役 [人名_1]"),
            ("㈱アルファと(株)ベータと（株）ガンマ", "[組織名_1]と[組織名_2]と[組織名_3]"),
            ("株式会社の件と地方銀行の件と電気自動車", "株式会社の件と地方銀行の件と電気自動車"),
        ])

    def test_ids_next_to_japanese(self):
        self.check([("社員EMP-009812が案件PRJ-2026-042を更新", "社員[社内ID_1]が案件[社内ID_2]を更新")])

    def test_phone_notations(self):
        for number in (
            "03-1234-5678", "０９０－１２３４－５６７８", "090 1234 5678", "09012345678", "0312345678",
            "+81-90-1234-5678", "(03)1234-5678", "03(1234)5678", "0120-123-456",
        ):
            self.check([(f"電話{number}に連絡", "電話[電話番号_1]に連絡")])

    def test_long_numbers_are_not_phone_or_postal(self):
        self.check([
            ("注文番号 2026090123456780", "注文番号 2026090123456780"),
            ("伝票 123-4567-8901", "伝票 123-4567-8901"),
            ("2026-12-17 12:30:45 v1.2.3", "2026-12-17 12:30:45 v1.2.3"),
        ])

    def test_single_character_surnames(self):
        self.check([
            ("林さんと森さんが来訪", "[人名_1]さんと[人名_2]さんが来訪"),
            ("担当: 林", "担当: [人名_1]"),
            ("1,林,主担当", "1,[人名_1],主担当"),
            ("森の中を歩く。皆様へ", "森の中を歩く。皆様へ"),
        ])

    def test_added_entities(self):
        self.check([
            ("東京都港区芝公園4-2-8 東京タワービル3F", "[住所_1]"),
            ("大阪府大阪市北区梅田一丁目2番3号 サンプルマンション101号室に居住", "[住所_1]に居住"),
            ("住所は芝公園4-2-8です", "住所は[住所_1]です"),
            ("カード番号 4111 1111 1111 1111", "カード番号 [カード番号_1]"),
            ("4111111111111111で決済", "[カード番号_1]で決済"),
            ("IP 192.168.10.5 から fe80::1 へ", "IP [IPアドレス_1] から [IPアドレス_2] へ"),
            ("https://example.co.jp/u/satoを参照", "[URL_1]を参照"),
            ("マイナンバー 123456789018", "マイナンバー [マイナンバー_1]"),
            ("生年月日 1985年4月1日", "生年月日 [生年月日_1]"),
            ("昭和60年4月1日生まれ", "[生年月日_1]生まれ"),
            ("Taro Yamada attended", "[人名_1] attended"),
        ])

    def test_anchor_stops_at_name(self):
        self.check([
            ("担当者：佐藤,鈴木,高橋", "担当者：[人名_1],[人名_2],[人名_3]"),
            ("担当者：佐藤 090-1234-5678", "担当者：[人名_1] [電話番号_1]"),
            ("氏名：山田さくら様", "氏名：[人名_1]様"),
            ("担当：未定", "担当：未定"),
        ])

    def test_csv_columns(self):
        text = '氏名,会社名,生年月日,電話,備考\r\n"林, 一",未知社,19850401,内線12,"済, 確認"\r\n未定,,,,\r\n'
        expected = '氏名,会社名,生年月日,電話,備考\r\n"[人名_1]",[組織名_1],[生年月日_1],[電話番号_1],"済, 確認"\r\n未定,,,,\r\n'
        self.check([(text, expected)], suffix=".csv")

    def test_surface_variants_restore_exactly(self):
        self.check([("山田 太郎と山田太郎と山田　太郎", "[人名_1]と[人名_1-2]と[人名_1-3]")])

    def test_existing_tag_is_not_reused(self):
        self.check([("既存タグ[人名_1]と佐藤", "既存タグ[人名_1]と[人名_2]")])

    def test_text_longer_than_sudachi_limit(self):
        for unit in ("佐藤が来た。\n", "佐藤が来た。", "佐藤 来た "):
            text = unit * 6000
            masked = self.mask(text)
            self.assertNotIn("佐藤", masked)
            self.assertEqual(masked.count("[人名_1]"), 6000)

    def test_path_uses_same_numbers(self):
        self.pipeline.process_text("鈴木と佐藤太郎が面談")
        path = self.pipeline.process_path(Path("鈴木/佐藤太郎_面談.md"))
        self.assertEqual(path.as_posix(), "[人名_1]/[人名_2]_面談.md")
        # list は SudachiPy の辞書に人名としてもある
        self.assertEqual(self.pipeline.process_path(Path("meeting_and_list.txt")).name, "meeting_and_list.txt")
        self.assertEqual(self.mask("yamada が対応"), "[人名_1] が対応")

    def test_no_network_access(self):
        import socket
        from unittest import mock

        with mock.patch.object(socket.socket, "connect", side_effect=AssertionError("通信した")):
            StaticMaskingPipeline().process_text("k.sato@example.co.jp と https://example.co.jp/")


if __name__ == "__main__":
    unittest.main()
