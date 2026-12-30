import contextlib
import csv
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import requests
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from shoseki import output
from shoseki.catalog import Catalog, RankingUnavailable
from shoseki.cli import build_arg_parser, main
from shoseki.config import Settings, load_settings, save_settings
from shoseki.menu import Menu
from shoseki.models import RankedBook, Ranking
from shoseki.names.sources import SourceUnavailable
from shoseki.parser import _parse_guide, parse_entry, split_volume_and_edition
from shoseki.sales import SalesEstimator, add_sales_estimates
from shoseki.scraper import list_posts
from shoseki.search import search_books

DOWN, UP, ENTER, CTRL_C = "\x1b[B", "\x1b[A", "\r", "\x03"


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
        series, vol, edition = split_volume_and_edition("女の園の星　５")
        self.assertEqual(series, "女の園の星")
        self.assertEqual(vol, "5")
        self.assertIsNone(edition)

    def test_volume_and_edition_special(self):
        series, vol, edition = split_volume_and_edition("女の園の星＜特装版＞　５")
        self.assertEqual(series, "女の園の星")
        self.assertEqual(vol, "5")
        self.assertEqual(edition, "＜特装版＞")

    def test_volume_and_edition_with_booklet(self):
        title = "あなたのお城の小人さん〜御飯下さい、働きますっ〜＜特装版＞　小冊子付き　５"
        series, vol, edition = split_volume_and_edition(title)
        self.assertEqual(series, "あなたのお城の小人さん〜御飯下さい、働きますっ〜")
        self.assertEqual(vol, "5")
        self.assertIn("特装版", edition)
        self.assertIn("小冊子付き", edition)

    def test_kanji_volume(self):
        series, vol, edition = split_volume_and_edition("ハイキュー！！　キャラクターリミックス　絆　日向と影山（上）")
        self.assertEqual(vol, "Part 1")
        self.assertIsNone(edition)

        series2, vol2, _ = split_volume_and_edition("ハイキュー！！　キャラクターリミックス　絆　日向と影山（下）")
        self.assertEqual(vol2, "Part 2")

    def test_title_layouts(self):
        # raw title -> (series, volume, edition), each taken from a real post
        cases = {
            "ボクラノキセキ＜特装版＞描き下ろし小冊子付き　３５": ("ボクラノキセキ", "35", "＜特装版＞ 描き下ろし小冊子付き"),
            "地縛少年　花子くん＜特装版＞　つやつやシール付き　２６": ("地縛少年　花子くん", "26", "＜特装版＞ つやつやシール付き"),
            "天は赤い河のほとり＜愛蔵版＞　７": ("天は赤い河のほとり", "7", "＜愛蔵版＞"),
            "ひゃくえむ。＜新装版＞（上）": ("ひゃくえむ。", "Part 1", "＜新装版＞"),
            "君に届け　３０　特装版": ("君に届け", "30", "特装版"),
            "鬼滅の刃　２０巻ポストカードセット付き特装版": ("鬼滅の刃", "20", "ポストカードセット付き特装版"),
            "イジらないで、長瀞さん７特装版": ("イジらないで、長瀞さん", "7", "特装版"),
            "天堂家物語＜特装版＞　描き下ろしマンガ小冊子付き１３": ("天堂家物語", "13", "＜特装版＞ 描き下ろしマンガ小冊子付き"),
            "ドラえもん　０巻": ("ドラえもん", "0", None),
            "薬屋のひとりごと　１巻〜３巻お買い得バリューパック": ("薬屋のひとりごと", "1–3", "お買い得バリューパック"),
            "ばらかもん　１８＋１": ("ばらかもん", "18+1", None),
            "落第忍者乱太郎　公式ストーリーガイド（上）　２０２６": ("落第忍者乱太郎　公式ストーリーガイド　２０２６", "Part 1", None),
            "この世界の片隅に　上": ("この世界の片隅に", "Part 1", None),
            "金色のガッシュ！！２　７": ("金色のガッシュ！！２", "7", None),
            "シバつき物件　９": ("シバつき物件", "9", None),
            "この男、腐れ縁につき": ("この男、腐れ縁につき", None, None),
            "神の庭付き楠木邸　６": ("神の庭付き楠木邸", "6", None),
            "名探偵コナン＜劇場版＞　銀翼の奇術師　２": ("名探偵コナン＜劇場版＞　銀翼の奇術師", "2", None),
            "異世界商人　スキル＜異世界渡航＞を駆使して　６": ("異世界商人　スキル＜異世界渡航＞を駆使して", "6", None),
        }
        for title, expected in cases.items():
            with self.subTest(title):
                self.assertEqual(split_volume_and_edition(title), expected)

    def test_post_with_tabs_instead_of_links(self):
        page = '<div class="entry_body">1\t9784088803173 \t暗殺教室　１３\t集英社\t松井優征\t2015/3/4<br>'
        entry = parse_entry(page, 1, "", "monthly").entries[0]
        self.assertEqual((entry.rank, entry.isbn, entry.series_ja), (1, "9784088803173", "暗殺教室"))
        self.assertEqual((entry.volume, entry.author, entry.release_date), ("13", "松井優征", "2015.03.04"))

    def _parse_rows(self, *rows):
        lines = "".join(f'{i} <a href="x"> 9784088831909 </a>{row}<br>' for i, row in enumerate(rows, start=1))
        return parse_entry(f'<div class="entry_body">{lines}', 1, "", "yearly").entries

    def test_row_layouts_across_the_years(self):
        rows = [
            " 鬼滅の刃　１４ 集英社 吾峠呼世晴 2019.1.4",
            ' <img src="x" width="1" /> 鬼滅の刃　１４ 集英社 吾峠呼世晴 2019/01/04',
            " 鬼滅の刃　１４ 集英社 吾峠呼世晴 43469",
            " 鬼滅の刃　　　　　１４\t集英社　　\t吾峠呼世晴 2019.01.04",
            " 鬼滅の刃　　　　　１４\t集英社　　\t吾峠呼世晴　　\t2019/1/4\t400",
        ]
        for entry in self._parse_rows(*rows):
            with self.subTest(entry.rank):
                self.assertEqual((entry.series_ja, entry.volume), ("鬼滅の刃", "14"))
                self.assertEqual(
                    (entry.publisher, entry.author, entry.release_date), ("集英社", "吾峠呼世晴", "2019.01.04")
                )

    def test_row_without_author(self):
        [entry] = self._parse_rows(" ハルタ ＫＡＤＯＫ 2020.04.15")
        self.assertEqual((entry.title_ja, entry.publisher, entry.author), ("ハルタ", "ＫＡＤＯＫ", ""))

    def test_volumes_glued_to_every_title(self):
        entries = self._parse_rows(
            " 呪術廻戦２２ 集英社 芥見下々 2023/03/03", " 怪獣８号９ 集英社 松本直也 2023/03/03",
            " ダイヤのＡ　ａｃｔ２３３ 講談社 寺嶋裕二 2022/11/17",
        )
        self.assertEqual(
            [(e.series_ja, e.volume) for e in entries],
            [("呪術廻戦", "22"), ("怪獣８号", "9"), ("ダイヤのＡ　ａｃｔ２", "33")],
        )

    def test_last_part_is_numbered_after_a_middle_part(self):
        entries = self._parse_rows(*(f" 結構です。（{part}） 講談社 作者 2026.01.01" for part in "上中下"))
        self.assertEqual([e.volume for e in entries], ["Part 1", "Part 2", "Part 3"])

    def test_guide_parsing_standard(self):
        text = "目安 30位10350/50位7200/100位3950"
        cps = _parse_guide(text)
        self.assertEqual(cps, [(30, 10350), (50, 7200), (100, 3950)])

    def test_guide_parsing_man_units(self):
        text = "目安 100位17.8万/200位12.2万/300位9.3万"
        cps = _parse_guide(text)
        self.assertEqual(cps, [(100, 178000), (200, 122000), (300, 93000)])


class TestListPosts(unittest.TestCase):
    def test_sidebar_links_are_ignored(self):
        link = '2026/12/28 : <a href="http://shosekiranking.blog.fc2.com/blog-entry-{}.html" title="{}">'
        page = f'<ul class="list_body">{link.format(1, "週")}</ul><ul>{link.format(2, "日")}</ul>'
        with patch("shoseki.scraper.fetch", lambda url: page if url.endswith("category-6.html") else ""):
            self.assertEqual(list_posts("weekly", max_pages=5), [(1, "週", "2026-12-28")])


def _book(rank, title, **details):
    fields = {
        "volume": None, "edition": None, "author": "Ann Author", "publisher": "Kodansha",
        "release_date": "2026.12.09", "isbn": str(rank), "series_ja": "本",
    }
    return RankedBook(rank=rank, title=title, **{**fields, **details})


def _ranking(*books, checkpoints=()):
    return Ranking(1, "weekly", "Dec 14–20, 2026", "http://blog/1", list(books), list(checkpoints))


class TestSearch(unittest.TestCase):
    def setUp(self):
        self.books = [
            _book(1, "Kingdom"), _book(2, "My Hero Academia", series_ja="僕のヒーローアカデミア"),
            _book(3, "The Apothecary Diaries"),
        ]

    def _find(self, query):
        return [book.title for book in search_books(self.books, query)]

    def test_part_of_a_title_is_enough(self):
        self.assertEqual(self._find("my hero"), ["My Hero Academia"])

    def test_typos_are_forgiven(self):
        self.assertEqual(self._find("apothecery"), ["The Apothecary Diaries"])

    def test_japanese_titles_can_be_searched(self):
        self.assertEqual(self._find("僕のヒーローアカデミア"), ["My Hero Academia"])

    def test_unrelated_query_finds_nothing(self):
        self.assertEqual(self._find("zzzzqqqq"), [])


class TestOutput(unittest.TestCase):
    def _draw(self, *books, width=80, detailed=False, checkpoints=()):
        buffer = io.StringIO()
        output.print_table(Console(file=buffer, width=width), _ranking(*books, checkpoints=checkpoints), books, detailed)
        return buffer.getvalue()

    def test_edition_follows_the_title(self):
        self.assertIn("Kingdom [Special Edition]", self._draw(_book(1, "Kingdom", edition="Special Edition")))

    def test_square_brackets_in_titles_survive(self):
        self.assertIn("[oshi no ko]", self._draw(_book(1, "[oshi no ko]")))

    def test_long_words_are_wrapped_not_cut(self):
        self.assertNotIn("…", self._draw(_book(1, "Supercalifragilisticexpialidocious"), width=40))

    def test_table_never_overflows_the_terminal(self):
        book = _book(1, "The Fragrant Flower Blooms with Dignity", volume="Part 1", publisher="Square Enix")
        for width in (60, 80, 120):
            with self.subTest(width=width):
                self.assertIn("2026.12.09 │", self._draw(book, width=width, detailed=True))

    def test_sales_column_appears_only_with_a_sales_guide(self):
        self.assertNotIn("sales", self._draw(_book(1, "Kingdom")))
        self.assertIn("Est. sales", self._draw(_book(1, "Kingdom"), checkpoints=[(30, 100), (50, 50)]))

    def test_csv_and_json_hold_the_same_books(self):
        books = [_book(1, 'Say "Hi", Kingdom'), _book(2, "Pokémon")]
        rows = list(csv.DictReader(io.StringIO(output.to_csv(books))))
        records = json.loads(output.to_json(_ranking(*books), books))["books"]
        self.assertEqual([row["title"] for row in rows], ['Say "Hi", Kingdom', "Pokémon"])
        self.assertEqual([record["title"] for record in records], ['Say "Hi", Kingdom', "Pokémon"])

    def test_estimates_are_filled_in(self):
        books = [_book(1, "Kingdom"), _book(30, "Blue Lock")]
        add_sales_estimates(books, [(30, 100), (50, 50)], extrapolate=False)
        self.assertEqual([book.estimated_sales for book in books], [None, 100])


class FakeWeb:
    """Answers as the blog does, or fails like a dead connection."""

    POSTS = {
        "daily": [(5, "12/27 漫画ランキング", "2026-12-28"), (6, "12/26 漫画ランキング", "2026-01-02")],
        "weekly": [(4, "2026年12/14-12/20 漫画ランキング", "2026-12-21")],
        "monthly": [(3, "2026年11月 漫画ランキング", "2026-12-02")],
        "half-yearly": [(2, "2026年上半期 漫画ランキング", "2026-07-02"), (1, "2025年漫画ランキング", "2026-01-02")],
        "yearly": [(2, "2026年上半期 漫画ランキング", "2026-07-02"), (1, "2025年漫画ランキング", "2026-01-02")],
    }

    def __init__(self):
        self.is_down = False
        self.requested = []
        self.empty_posts = set()

    def list_posts(self, period, max_pages):
        self._record(f"{max_pages} pages of {period}")
        return self.POSTS[period]

    def get_page(self, entry_id):
        self._record(f"page {entry_id}")
        found = [post for posts in self.POSTS.values() for post in posts if post[0] == entry_id]
        if not found:
            response = requests.Response()
            response.status_code = 404
            raise requests.HTTPError("not found", response=response)
        _, heading, posted = found[0]
        row = '1 <a href="x">9784000000001</a> 薬屋のひとりごと　５ スクウェア・エニックス ねこクラゲ 2026.09.08<br>'
        row = "" if entry_id in self.empty_posts else row
        return (
            f'<h2 id="e{entry_id}" class="entry_header">{heading}</h2> dc:date="{posted}T00:00:00"'
            f'<div class="entry_body">{row}fc2_footer', f"http://blog/{entry_id}",
        )

    def refuse(self, *arguments, **options):
        raise SourceUnavailable("the tests never use the title services")

    def _record(self, name):
        if self.is_down:
            raise requests.ConnectionError("no network")
        self.requested.append(name)


class OnlineTestCase(unittest.TestCase):
    """Runs the tool in an empty folder against a fake web."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.folder)
        self.web = FakeWeb()
        self._patch("shoseki.names.sources._request_json", self.web.refuse)
        self._patch("shoseki.scraper.list_posts", self.web.list_posts)
        self._patch("shoseki.scraper.fetch_entry_html", self.web.get_page)
        self._patch("shoseki.config.SETTINGS_PATH", self.folder / "settings.json")

    def _patch(self, target, replacement):
        patcher = patch(target, replacement)
        self.addCleanup(patcher.stop)
        patcher.start()

    def catalog(self):
        return Catalog(cache_folder=self.folder / "cache")


class TestCatalog(OnlineTestCase):
    def test_ranking_shows_the_blog_in_english(self):
        ranking = self.catalog().load_latest("daily")
        self.assertEqual(ranking.dates, "Dec 27, 2026")
        self.assertEqual((ranking.books[0].rank, ranking.books[0].title), (1, "The Apothecary Diaries"))
        self.assertEqual(ranking.books[0].release_date, "2026.09.08")

    def test_seen_ranking_is_not_downloaded_again(self):
        self.catalog().load_latest("daily")
        self.web.requested.clear()
        self.catalog().load_latest("daily")
        self.assertEqual(self.web.requested, [])

    def test_recent_ranking_is_downloaded_again_in_case_it_was_edited(self):
        summary = self.catalog().summaries("weekly")[0]
        self.catalog().load(summary)
        for days_later, requested in ((1, ["page 4"]), (5, [])):
            with self.subTest(days_later):
                saved_on = datetime.fromisoformat(summary.posted) + timedelta(days=days_later)
                os.utime(self.folder / "cache" / "posts" / "4.json", (saved_on.timestamp(),) * 2)
                self.web.requested.clear()
                self.catalog().load(summary)
                self.assertEqual(self.web.requested, requested)

    def test_empty_newest_post_is_skipped(self):
        self.web.empty_posts = {5}
        self.assertEqual(self.catalog().load_latest("daily").entry_id, 6)

    def test_only_the_requested_rows_are_named(self):
        self.assertEqual(self.catalog().load_latest("daily", rows=0).books, [])

    def test_older_rankings_are_listed_only_when_asked_for(self):
        catalog = self.catalog()
        catalog.summaries("daily")
        catalog.summaries("daily", has_older=True)
        self.assertEqual(self.web.requested, ["1 pages of daily", "8 pages of daily"])
        # the longer list also answers the shorter question
        catalog.summaries("daily")
        self.assertEqual(len(self.web.requested), 2)

    def test_yearly_and_half_yearly_are_told_apart(self):
        self.assertEqual([s.dates for s in self.catalog().summaries("yearly")], ["2025"])
        self.assertEqual([s.dates for s in self.catalog().summaries("half-yearly")], ["First Half of 2026"])

    def test_offline_shows_the_saved_ranking(self):
        self.catalog().load_latest("daily")
        for path in (self.folder / "cache").rglob("*.json"):
            os.utime(path, (0, 0))
        self.web.is_down = True
        self.assertEqual(self.catalog().load_latest("daily").books[0].title, "The Apothecary Diaries")

    def test_offline_with_nothing_saved_explains_itself(self):
        self.web.is_down = True
        with self.assertRaisesRegex(RankingUnavailable, "internet connection"):
            self.catalog().load_latest("daily")

    def test_damaged_saved_files_are_replaced(self):
        self.catalog().load_latest("daily")
        for path in (self.folder / "cache").rglob("*.json"):
            path.write_text("{broken")
        self.assertEqual(self.catalog().load_latest("daily").books[0].title, "The Apothecary Diaries")

    def test_unknown_id_is_explained(self):
        with self.assertRaisesRegex(RankingUnavailable, "no ranking 99"):
            self.catalog().find(99)


class TestMenu(OnlineTestCase):
    def _press(self, *keys):
        """Run the menu with these keys, then quit, and return what was printed."""
        screen = io.StringIO()
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            pipe.send_text("".join(keys) + CTRL_C)
            Menu(self.catalog(), Console(file=screen, width=100)).run()
        return screen.getvalue()

    def test_enter_shows_the_latest_daily_ranking(self):
        screen = self._press(ENTER)
        self.assertIn("Daily manga ranking: Dec 27, 2026", screen)
        self.assertIn("The Apothecary Diaries", screen)

    def test_menu_returns_after_each_ranking(self):
        screen = self._press(ENTER, DOWN, ENTER)
        self.assertIn("Daily manga ranking", screen)
        self.assertIn("Weekly manga ranking", screen)

    def test_search(self):
        self.assertIn("The Apothecary Diaries", self._press(DOWN * 5, ENTER, "apothecary", ENTER, ENTER))
        self.assertIn('Nothing like "zzzz"', self._press(DOWN * 5, ENTER, "zzzz", ENTER, ENTER))

    def test_browse_by_year(self):
        self.assertIn("Dec 26, 2025", self._press(DOWN * 6, ENTER, ENTER, DOWN, ENTER, ENTER))

    def test_back_returns_to_the_menu(self):
        self.assertIn("Dec 27, 2026", self._press(DOWN * 6, ENTER, UP, ENTER, ENTER))

    def test_save_never_overwrites(self):
        self._press(ENTER, DOWN * 7, ENTER, ENTER, DOWN * 7, ENTER, ENTER)
        names = sorted(path.name for path in self.folder.glob("*.csv"))
        self.assertEqual(names, ["shoseki-daily-dec-27-2026-2.csv", "shoseki-daily-dec-27-2026.csv"])

    def test_settings_apply_and_are_remembered(self):
        settings_row = DOWN * 7
        screen = self._press(settings_row, ENTER, DOWN, ENTER, UP, ENTER, ENTER)
        self.assertIn("Nekokurage", screen)
        self.assertIn("Nekokurage", self._press(ENTER))

    def test_quit(self):
        self.assertEqual(self._press(UP, ENTER), "")

    def test_offline_message_keeps_the_menu_open(self):
        self.web.is_down = True
        self.assertEqual(self._press(ENTER, ENTER).count("Check your internet connection"), 2)


class TestSettings(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "folder" / "settings.json"

    def test_saved_settings_come_back(self):
        save_settings(Settings(rows=10, detailed=True), self.path)
        self.assertEqual(load_settings(self.path), Settings(rows=10, detailed=True))

    def test_damaged_settings_fall_back_to_the_defaults(self):
        self.path.parent.mkdir()
        for content in ("not json", "[]", '{"rows": "ten"}', '{"rows": 0}'):
            with self.subTest(content):
                self.path.write_text(content)
                self.assertEqual(load_settings(self.path), Settings())


class TestCommand(OnlineTestCase):
    def _run(self, *arguments):
        screen = io.StringIO()
        with patch("shoseki.cli.Catalog", self.catalog), contextlib.redirect_stdout(screen):
            main(list(arguments))
        return screen.getvalue()

    def test_no_options_outside_a_terminal_shows_the_daily_ranking(self):
        self.assertIn("Daily manga ranking", self._run())

    def test_list(self):
        self.assertEqual(self._run("--list"), "5\tDec 27, 2026\n6\tDec 26, 2025\n")

    def test_older_ranking_by_id(self):
        self.assertIn("Dec 26, 2025", self._run("--entry-id", "6"))
        # the id is enough, whatever the period
        self.assertIn("Dec 26, 2025", self._run("--entry-id", "6", "--period", "weekly"))

    def test_no_format_contains_japanese(self):
        for name in ("table", "csv", "json"):
            with self.subTest(name):
                self.assertNotRegex(self._run("--format", name, "--detailed"), "[\u3000-\u9fff\uff00-\uffef]")

    def test_file_output(self):
        for name in ("table", "csv", "json"):
            with self.subTest(name):
                self._run("--format", name, "-o", f"out.{name}")
                self.assertIn("The Apothecary Diaries", (self.folder / f"out.{name}").read_text(encoding="utf-8"))

    def test_problems_end_with_one_plain_sentence(self):
        self.web.is_down = True
        with self.assertRaises(SystemExit) as stopped:
            self._run()
        self.assertEqual(stopped.exception.code, "Couldn't connect. Check your internet connection and try again.")

    def test_counts_must_be_positive(self):
        for flag, value in (("--top", "0"), ("--top", "-1"), ("--count", "0")):
            with self.subTest(flag=flag, value=value), patch("sys.stderr", io.StringIO()):
                with self.assertRaises(SystemExit):
                    build_arg_parser().parse_args([flag, value])


if __name__ == "__main__":
    unittest.main()
