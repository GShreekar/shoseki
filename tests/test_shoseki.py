import unittest

from shoseki.models import RankingEntry
from shoseki.parser import _parse_guide, _split_volume_and_edition
from shoseki.sales import SalesEstimator
from shoseki.titles import TitleResolver


class TestSalesEstimator(unittest.TestCase):
    def setUp(self):
        # Blog checkpoints from entry 5823
        self.checkpoints = [
            (30, 10350), (50, 7200), (100, 3950), (200, 1950),
            (300, 1400), (400, 1050), (500, 850),
        ]
        self.estimator = SalesEstimator(self.checkpoints)

    def test_exact_checkpoint(self):
        sales, is_ext = self.estimator.estimate_with_meta(30)
        self.assertEqual(sales, 10350)
        self.assertFalse(is_ext)

        sales, is_ext = self.estimator.estimate_with_meta(50)
        self.assertEqual(sales, 7200)
        self.assertFalse(is_ext)

    def test_linear_interpolation(self):
        sales, is_ext = self.estimator.estimate_with_meta(31)
        self.assertEqual(sales, 10192)
        self.assertFalse(is_ext)

    def test_power_law_extrapolation(self):
        sales, is_ext = self.estimator.estimate_with_meta(1)
        self.assertIsNotNone(sales)
        self.assertTrue(sales > 100_000)
        self.assertTrue(is_ext)

        sales_29, is_ext_29 = self.estimator.estimate_with_meta(29)
        self.assertIsNotNone(sales_29)
        self.assertTrue(sales_29 > 10350)
        self.assertTrue(is_ext_29)

    def test_no_extrapolate(self):
        sales, is_ext = self.estimator.estimate_with_meta(1, extrapolate=False)
        self.assertIsNone(sales)
        self.assertFalse(is_ext)


class TestParser(unittest.TestCase):
    def test_volume_and_edition_standard(self):
        series, vol, edition = _split_volume_and_edition("女の園の星　５")
        self.assertEqual(series, "女の園の星")
        self.assertEqual(vol, "5")
        self.assertIsNone(edition)

    def test_volume_and_edition_special(self):
        series, vol, edition = _split_volume_and_edition("女の園の星＜特装版＞　５")
        self.assertEqual(series, "女の園の星")
        self.assertEqual(vol, "5")
        self.assertEqual(edition, "＜特装版＞")

    def test_volume_and_edition_with_booklet(self):
        title = "あなたのお城の小人さん〜御飯下さい、働きますっ〜＜特装版＞　小冊子付き　５"
        series, vol, edition = _split_volume_and_edition(title)
        self.assertEqual(series, "あなたのお城の小人さん〜御飯下さい、働きますっ〜")
        self.assertEqual(vol, "5")
        self.assertIn("特装版", edition)
        self.assertIn("小冊子付き", edition)

    def test_kanji_volume(self):
        series, vol, edition = _split_volume_and_edition("ハイキュー！！　キャラクターリミックス　絆　日向と影山（上）")
        self.assertEqual(vol, "Part 1")
        self.assertIsNone(edition)

        series2, vol2, _ = _split_volume_and_edition("ハイキュー！！　キャラクターリミックス　絆　日向と影山（下）")
        self.assertEqual(vol2, "Part 2")

    def test_guide_parsing_standard(self):
        text = "目安 30位10350/50位7200/100位3950"
        cps = _parse_guide(text)
        self.assertEqual(cps, [(30, 10350), (50, 7200), (100, 3950)])

    def test_guide_parsing_man_units(self):
        text = "目安 100位17.8万/200位12.2万/300位9.3万"
        cps = _parse_guide(text)
        self.assertEqual(cps, [(100, 178000), (200, 122000), (300, 93000)])


class TestTitleVariants(unittest.TestCase):
    def test_generate_variants(self):
        resolver = TitleResolver()
        variants = resolver._generate_variants("メイド　イン　アビス")
        self.assertIn("メイドインアビス", variants)

        variants_nfkc = resolver._generate_variants("魔入りました！入間くん")
        self.assertIn("魔入りました!入間くん", variants_nfkc)

        variants_sub = resolver._generate_variants("ティアムーン帝国物語〜断頭台から始まる〜＠ＣＯＭＩＣ")
        self.assertIn("ティアムーン帝国物語", variants_sub)

    def test_known_titles(self):
        resolver = TitleResolver()
        self.assertEqual(resolver.resolve("タワーダンジョン"), "Tower Dungeon")
        self.assertEqual(
            resolver.resolve("ドラゴンクエスト　ダイの大冒険　勇者アバンと獄炎の魔王"),
            "Dragon Quest: The Adventure of Dai",
        )

    def test_clean_title_disambiguation(self):
        resolver = TitleResolver()
        self.assertEqual(resolver._clean_title("Wind Breaker (manga)"), "Wind Breaker")
        self.assertEqual(resolver._clean_title("Silver Mountain (manga)"), "Silver Mountain")
        self.assertEqual(resolver._clean_title("Solo Leveling (novel)"), "Solo Leveling")

    def test_clean_title_subtitle_trimming(self):
        resolver = TitleResolver()
        long_title = "The Re-Reincarnated Boy Lives Peacefully as an S-Rank Adventurer: I, a Sage and Hero in My Previous Lives, Will Live a Simple Life in My Next"
        cleaned = resolver._clean_title(long_title)
        self.assertEqual(cleaned, "The Re-Reincarnated Boy Lives Peacefully as an S-Rank Adventurer")

        short_title = "Not Quite Love"
        self.assertEqual(resolver._clean_title(short_title), "Not Quite Love")

    def test_clean_title_keeps_short_lead_in(self):
        # a short lead-in before the colon (e.g. a one-word brand name) isn't
        # a complete title on its own, so the long subtitle must be kept
        resolver = TitleResolver()
        title = (
            'Drawing: The Greatest Mangaka Becomes a Skilled "Martial Artist" '
            "in Another World"
        )
        self.assertEqual(resolver._clean_title(title), title)

    def test_translate_post_title(self):
        from shoseki.titles import translate_post_title
        resolver = TitleResolver()
        title_ja = "2026年9/7-9/13 漫画ランキング コミック売上BEST500【女の園の星5】"
        translated = translate_post_title(title_ja, resolver)
        self.assertEqual(
            translated,
            "Sep 7–13, 2026 Manga Ranking: Top 500 Comic Sales [Onna no Sono no Hoshi Vol. 5]",
        )


class TestCLIArgs(unittest.TestCase):
    def test_detailed_flag(self):
        from shoseki.cli import build_arg_parser
        parser = build_arg_parser()
        args = parser.parse_args(["--period", "weekly"])
        self.assertFalse(args.detailed)

        args_detailed = parser.parse_args(["--period", "weekly", "--detailed"])
        self.assertTrue(args_detailed.detailed)

        args_short = parser.parse_args(["--period", "weekly", "-d"])
        self.assertTrue(args_short.detailed)

    def test_extrapolate_flag(self):
        from shoseki.cli import build_arg_parser
        parser = build_arg_parser()
        args_default = parser.parse_args(["--period", "weekly"])
        self.assertFalse(args_default.extrapolate)

        args_ext = parser.parse_args(["--period", "weekly", "--extrapolate"])
        self.assertTrue(args_ext.extrapolate)

        args_short = parser.parse_args(["--period", "weekly", "-e"])
        self.assertTrue(args_short.extrapolate)


if __name__ == "__main__":
    unittest.main()

