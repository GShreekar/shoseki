import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from shoseki.labels import read_heading
from shoseki.models import RankingEntry
from shoseki.names.checks import find_name_problem, find_volume_problem
from shoseki.names.editions import translate_edition
from shoseki.names.matching import clean_english_title, is_western_european, title_key
from shoseki.names.memory import load_memory
from shoseki.names.naming import BookNamer
from shoseki.names.people import name_authors
from shoseki.names.restore import restore_cut_rows
from shoseki.names.romanize import Romanized, Romanizer, strip_volume_reading
from shoseki.names.sources import (
    BookRecord,
    SourceUnavailable,
    TitleMatch,
    _to_anilist_record,
    alternate_wikipedia_pages,
    find_on_anilist,
    find_on_mangadex,
    is_same_work,
    likely_wikipedia_pages,
)
from shoseki.names.titles import Name, Series, SeriesNamer, separate_lookalikes
from shoseki.parser import split_volume_and_edition

ROMANIZER = Romanizer()


class TestTitleMatching(unittest.TestCase):
    def test_wikipedia_candidates(self):
        self.assertIn("メイドインアビス", alternate_wikipedia_pages("メイド　イン　アビス"))
        self.assertIn("魔入りました!入間くん", likely_wikipedia_pages("魔入りました！入間くん"))
        self.assertIn(
            "ティアムーン帝国物語", alternate_wikipedia_pages("ティアムーン帝国物語〜断頭台から始まる〜＠ＣＯＭＩＣ")
        )

    def test_clean_title_disambiguation(self):
        self.assertEqual(clean_english_title("Wind Breaker (manga)"), "Wind Breaker")
        self.assertEqual(clean_english_title("Solo Leveling (novel)"), "Solo Leveling")
        self.assertEqual(clean_english_title("The New Gate (novel series)"), "The New Gate")

    def test_clean_title_subtitle_trimming(self):
        long_title = (
            "The Re-Reincarnated Boy Lives Peacefully as an S-Rank Adventurer: "
            "I, a Sage and Hero in My Previous Lives, Will Live a Simple Life in My Next"
        )
        self.assertEqual(
            clean_english_title(long_title), "The Re-Reincarnated Boy Lives Peacefully as an S-Rank Adventurer"
        )
        self.assertEqual(clean_english_title("Not Quite Love"), "Not Quite Love")
        self.assertEqual(clean_english_title("Zatsu Tabi: That's Journey: That's Journey"), "Zatsu Tabi: That's Journey")

    def test_clean_title_keeps_short_lead_in(self):
        title = 'Drawing: The Greatest Mangaka Becomes a Skilled "Martial Artist" in Another World'
        self.assertEqual(clean_english_title(title), title)

    def test_spinoff_redirecting_to_its_parent_is_not_the_same_work(self):
        self.assertFalse(is_same_work("ケンガンオメガ", "ケンガンアシュラ"))
        self.assertFalse(is_same_work("魔入りました！入間くん　僕同盟のゲーム道", "魔入りました!入間くん"))
        self.assertTrue(is_same_work("魔入りました！入間くん", "魔入りました!入間くん"))
        self.assertTrue(is_same_work("ＭＩＸ", "MIX (漫画)"))
        self.assertFalse(is_same_work("もやしもん＋", "もやしもん"))

    def test_hyphen_typed_as_long_vowel_still_matches(self):
        self.assertEqual(title_key("オ－バ－ロ－ド"), title_key("オーバーロード"))


class TestRomanizer(unittest.TestCase):
    def _title(self, title, reading=""):
        return ROMANIZER.title(title, reading).text

    def test_plain_title(self):
        self.assertEqual(self._title("薬屋のひとりごと"), "Kusuriya no Hitorigoto")

    def test_loanwords_use_their_english_spelling(self):
        self.assertEqual(self._title("スーパーホテルのメイド"), "Super Hotel no Maid")

    def test_loanwords_are_not_found_inside_names(self):
        self.assertEqual(self._title("葬送のフリーレン"), "Sousou no Furiiren")

    def test_katakana_words_are_not_broken_up(self):
        self.assertEqual(self._title("ムルシエラゴ"), "Murcielago")

    def test_small_tsu_never_reaches_the_screen(self):
        self.assertEqual(self._title("先生ですかっ！"), "Sensei desu ka!")
        self.assertEqual(self._title("一本のナイフ", "イッポンノナイフ"), "Ippon no Knife")

    def test_common_manga_words_use_their_usual_reading(self):
        self.assertEqual(self._title("偽世界転生"), "Nise Sekai Tensei")
        self.assertEqual(self._title("おっさんの恋愛"), "Ossan no Ren'ai")

    def test_words_are_not_run_together(self):
        self.assertEqual(self._title("史上最強の弟子ケンイチ"), "Shijou Saikyou no Deshi Ken'ichi")

    def test_official_reading_corrects_the_dictionary(self):
        self.assertEqual(self._title("皇妃になる", "コウヒニナル"), "Kouhi ni Naru")

    def test_reading_that_does_not_fit_is_not_trusted(self):
        romanized = ROMANIZER.title("夜明けの図書館", "マッタクチガウ")
        self.assertEqual(romanized.text, "Yoake no Toshokan")
        self.assertFalse(romanized.is_confirmed)

    def test_reading_printed_beside_kanji_wins(self):
        self.assertEqual(self._title("青薔薇－ブルーローズ－アンティーク"), "Blue Rose Antique")
        self.assertEqual(self._title("禍＜わざわい＞の魔女"), "Wazawai no Majo")

    def test_quotes_and_subtitles_are_punctuated_in_english(self):
        self.assertEqual(self._title("「魔王」が来た〜東京編〜"), '"Maou" ga Kita: Tokyo Hen')

    def test_honorifics_are_hyphenated(self):
        self.assertEqual(self._title("山田さん"), "Yamada-san")

    def test_volume_number_is_dropped_from_the_reading(self):
        self.assertEqual(strip_volume_reading("オニヒメジュウニ", "12"), "オニヒメ")
        self.assertEqual(strip_volume_reading("オニヒメ(012)", "12"), "オニヒメ")
        self.assertEqual(strip_volume_reading("オニヒメ", None), "オニヒメ")

    def test_people_are_named_given_name_first(self):
        self.assertEqual(ROMANIZER.person("青山剛昌", "アオヤマ, ゴウショウ, 1963-").text, "Gosho Aoyama")
        self.assertEqual(ROMANIZER.person("坂月さかな", "サカツキサカナ").text, "Sakana Sakatsuki")

    def test_given_names_are_not_mistaken_for_english_words(self):
        self.assertEqual(ROMANIZER.person("田中まい").text, "Mai Tanaka")

    def test_one_word_pen_names_stay_whole(self):
        self.assertEqual(ROMANIZER.person("ナガノ").text, "Nagano")
        self.assertEqual(ROMANIZER.person("ＣＬＡＭＰ").text, "CLAMP")


class TestSeriesNamer(unittest.TestCase):
    def setUp(self):
        self.wikipedia = self._patch("find_on_wikipedia", {})
        self.anilist = self._patch("find_on_anilist", {})
        self.mangadex = self._patch("find_on_mangadex", None)
        self._patch("WIKIPEDIA_BATCH_DELAY", None, new=0)
        self.namer = SeriesNamer({"タワーダンジョン": "Tower Dungeon"}, ROMANIZER)

    def _patch(self, name, result, **options):
        patcher = patch(f"shoseki.names.sources.{name}", **(options or {"return_value": result}))
        self.addCleanup(patcher.stop)
        return patcher.start()

    def _name(self, title, **details):
        return self.namer.name_all([Series(title, **details)])[title]

    def test_corrections_need_no_lookup(self):
        self.assertEqual(self._name("タワーダンジョン"), Name("Tower Dungeon", "correction"))
        self.mangadex.assert_not_called()

    def test_series_without_an_english_title_is_romanized(self):
        name = self._name("女の園の星", reading="オンナノソノノホシゴ", volume="5")
        self.assertEqual(name, Name("Onna no Sono no Hoshi", "official reading"))

    def test_parent_series_is_never_shown_for_a_spinoff(self):
        self.wikipedia.return_value = {"ケンガンオメガ": ("ケンガンアシュラ", "Kengan Ashura")}
        self.assertNotEqual(self._name("ケンガンオメガ").text, "Kengan Ashura")

    def test_article_filed_under_a_romanized_title_is_not_english(self):
        self.wikipedia.return_value = {"妹は知っている": ("妹は知っている", "Imōto wa Shitte Iru")}
        self.assertEqual(self._name("妹は知っている").text, "Imouto wa Shitte Iru")
        self.mangadex.return_value = TitleMatch(english="A Little Sister Knows")
        self.assertEqual(self._name("妹は知っている").text, "A Little Sister Knows")

    def test_half_translated_title_is_rejected(self):
        self.mangadex.return_value = TitleMatch(english="Miss Kobayashi's Dragon Maid: エルマ's Diary")
        self.assertIsNone(find_name_problem(self._name("小林さんちのメイドラゴン　エルマのＯＬ日記").text))

    def test_romanized_title_listed_as_english_is_spelled_our_way(self):
        self.mangadex.return_value = TitleMatch(english="Kusuriya no Hitori Goto")
        self.assertEqual(self._name("薬屋のひとりごと").text, "Kusuriya no Hitorigoto")

    def test_spinoff_title_is_composed_only_from_translatable_words(self):
        self.wikipedia.side_effect = lambda session, pages: {
            p: ("ブルーロック", "Blue Lock") for p in pages if p == "ブルーロック"
        }
        self.assertEqual(self._name("ブルーロック　公式アンソロジー").text, "Blue Lock: Official Anthology")
        self.assertEqual(self._name("ブルーロック　謎の本").source, "dictionary reading")

    def test_spinoff_suffix_stuck_to_the_name(self):
        self.wikipedia.side_effect = lambda session, pages: {
            p: ("メダリスト", "Medalist") for p in pages if p == "メダリスト"
        }
        self.assertEqual(self._name("メダリスト公式ファンブック").text, "Medalist: Official Fan Book")

    def test_long_spinoff_title_keeps_its_subtitle(self):
        name = "From Old Country Bumpkin to Master Swordsman: The Twin Dragonblade's Journey to the Top"
        self.mangadex.return_value = TitleMatch(english=name)
        self.assertEqual(self._name("片田舎のおっさん、剣聖になる外伝　竜双剣の軌跡").text, name)

    def test_latin_title_is_shown_as_is(self):
        self.assertEqual(self._name("Ｍｅｌｏｄｒａｍａ").text, "Melodrama")

    def test_all_sources_down_still_gives_a_readable_name(self):
        for source in (self.wikipedia, self.anilist, self.mangadex):
            source.side_effect = SourceUnavailable("down")
        self.assertEqual(self._name("薬屋のひとりごと").text, "Kusuriya no Hitorigoto")
        self.assertEqual(self.namer.unanswered, {"薬屋のひとりごと"})

    def test_different_series_never_share_a_name(self):
        names = {"小隊": Name("Platoon", "MangaDex"), "小隊戦記": Name("Platoon", "AniList")}
        series = {"小隊": Series("小隊", "甲"), "小隊戦記": Series("小隊戦記", "乙")}
        renamed = separate_lookalikes(names, series, self.namer)
        self.assertEqual([*renamed], ["小隊戦記"])
        self.assertNotEqual(renamed["小隊戦記"].text, "Platoon")

    def test_printed_reading_does_not_make_another_series(self):
        titles = ("チート能力－スキル－を手にした俺は", "チート能力を手にした俺は")
        names = {title: Name("I Got a Cheat Skill", "MangaDex") for title in titles}
        series = {title: Series(title, author) for title, author in zip(titles, ("甲", "乙"))}
        self.assertEqual(separate_lookalikes(names, series, self.namer), {})

    def test_two_spellings_of_one_series_may_share_a_name(self):
        names = {"花嫁": Name("The Bride", "MangaDex"), "花嫁〜副題〜": Name("The Bride", "MangaDex")}
        series = {"花嫁": Series("花嫁", "甲"), "花嫁〜副題〜": Series("花嫁〜副題〜", "甲")}
        self.assertEqual(separate_lookalikes(names, series, self.namer), {})


class TestAuthors(unittest.TestCase):
    def test_wikipedia_spelling_is_preferred(self):
        found = {"尾田栄一郎": ("尾田栄一郎", "Eiichirō Oda (artist)")}
        with patch("shoseki.names.sources.find_on_wikipedia", return_value=found):
            names, _ = name_authors({"尾田栄一郎": "", "ナガノ": ""}, {}, ROMANIZER, None)
        self.assertEqual({author: name.text for author, name in names.items()}, {
            "尾田栄一郎": "Eiichiro Oda", "ナガノ": "Nagano",
        })


    def test_rare_kanji_and_notes_do_not_reach_the_name(self):
        self.assertEqual(ROMANIZER.person("髙橋美由紀").text, "Miyuki Takahashi")
        self.assertEqual(ROMANIZER.person("森薫（漫画家）").text, "Kaoru Mori")
        self.assertEqual(ROMANIZER.person("Ｍｅｇ（漫画家）").text, "Meg")


class TestNameCleanup(unittest.TestCase):
    def test_letters_of_other_languages_are_rejected(self):
        self.assertIsNotNone(find_name_problem("ปิ๊งรักหนุ่มสุดเลิฟ"))
        self.assertIsNone(find_name_problem("Hunter × Hunter"))
        self.assertFalse(is_western_european("Bắt đầu tình cảm"))
        self.assertFalse(is_western_european("Kalbimin Ağrımasının"))
        self.assertTrue(is_western_european("Fushigi Yûgi"))

    def test_artist_note_is_dropped(self):
        self.assertEqual(clean_english_title('Make You Say "I Love You!" (NAGATA Masami)'), 'Make You Say "I Love You!"')

    def test_unlisted_foreign_words_get_their_original_spelling(self):
        self.assertEqual(ROMANIZER.title("純愛ストラテジー").text, "Jun'ai Strategy")
        self.assertEqual(ROMANIZER.title("東京タラレバ娘").text, "Tokyo Tarareba Musume")

    def test_suffix_after_a_foreign_word_is_set_apart(self):
        self.assertEqual(ROMANIZER.title("アオアシスピンオフ集").text, "Aoashi Spin-off-shuu")
        self.assertEqual(ROMANIZER.title("満月珈琲店").text, "Mangetsu Coffee-ten")

    def test_reading_after_a_latin_title_is_not_repeated(self):
        self.assertEqual(ROMANIZER.title("ＷＯＲＳＴ（ワースト）").text, "WORST")
        self.assertEqual(ROMANIZER.title("ＨＩＫＡＲＩーＭＡＮ").text, "HIKARI-MAN")

    def test_known_phrases_keep_their_accepted_spelling(self):
        romanizer = Romanizer({"遊戯王": "Yu-Gi-Oh!"})
        self.assertEqual(romanizer.title("遊戯王５Ｄ’ｓ").text, "Yu-Gi-Oh! 5D's")

    def test_edition_in_front_of_the_title(self):
        self.assertEqual(split_volume_and_edition("愛蔵版　東京クレイジーパラダイス　３"), ("東京クレイジーパラダイス", "3", "愛蔵版"))

    def test_one_series_with_its_english_title_added_may_share_a_name(self):
        names = {t: Name("Silver Spoon", "MangaDex") for t in ("銀の匙", "銀の匙　Ｓｉｌｖｅｒ　Ｓｐｏｏｎ")}
        series = {t: Series(t, "荒川弘") for t in names}
        self.assertEqual(separate_lookalikes(names, series, SeriesNamer({}, ROMANIZER)), {})


class TestAniListMatching(unittest.TestCase):
    def _find(self, title, author, *media):
        with patch("shoseki.names.sources._search_anilist", side_effect=lambda session, texts: [
            [_to_anilist_record(m) for m in media] for _ in texts
        ]):
            return find_on_anilist(None, [title], {title: author}).get(title)

    def _media(self, native, english, author):
        return {
            "title": {"native": native, "english": english, "romaji": None}, "synonyms": [],
            "staff": {"nodes": [{"name": {"native": author}}]},
        }

    def test_short_common_title_needs_matching_author(self):
        platoon = self._media("小隊", "Platoon", "別の作者")
        self.assertIsNone(self._find("小隊", "柏葉比呂樹", platoon))
        self.assertEqual(self._find("小隊", "別の作者", platoon).english, "Platoon")

    def test_subtitle_is_dropped_only_for_the_same_author(self):
        base = self._media("薬屋のひとりごと", "The Apothecary Diaries", "ねこクラゲ")
        self.assertIsNone(self._find("薬屋のひとりごと〜猫猫の後宮謎解き手帳〜", "倉田三ノ路", base))
        self.assertEqual(
            self._find("薬屋のひとりごと〜副題〜", "ねこクラゲ", base).english, "The Apothecary Diaries"
        )


class TestMangaDexMatching(unittest.TestCase):
    def _find(self, title, *names):
        record = {"attributes": {"title": {"en": "Solo Leveling"}, "altTitles": [{"ja": n} for n in names]}}
        with patch("shoseki.names.sources._request_json", return_value={"data": [record]}):
            return find_on_mangadex(None, title)

    def test_side_story_listed_as_an_alias_of_the_main_series_is_rejected(self):
        names = ("俺だけレベルアップな件", "俺だけレベルアップな件〜外伝〜")
        self.assertIsNone(self._find("俺だけレベルアップな件外伝", *names))
        self.assertEqual(self._find("俺だけレベルアップな件", *names).english, "Solo Leveling")

    def test_similar_name_is_not_a_match(self):
        self.assertIsNone(self._find("俺だけレベルアップな件", "俺だけレベルアップな話"))


class TestDates(unittest.TestCase):
    def test_header_formats(self):
        cases = {
            "2026年9/7-9/13 漫画ランキング コミック売上BEST500【女の園の星5】": ("weekly", "Sep 7–13, 2026"),
            "2025年12/29-2026年1/4 漫画ランキング コミック売上BEST500【】": ("weekly", "Dec 29, 2025 – Jan 4, 2026"),
            "2022年1/3-1-9 漫画ランキング コミック売上BEST500【】": ("weekly", "Jan 3–9, 2022"),
            "2015年6/29-7/5 漫画ランキング コミック売上BES500【】": ("weekly", "Jun 29–Jul 5, 2015"),
            "2015年8/10-8/16　漫画ランキング コミック売上ＢＥＳＴ500【】": ("weekly", "Aug 10–16, 2015"),
            "2012年10月 コミック売上ランキングBEST500【NARUTO-ナルト-62】": ("monthly", "Oct 2012"),
            "2026年上半期(1/1-6/30) 漫画ランキング コミック売上BEST500【】": ("half-yearly", "First Half of 2026"),
            "2012年 コミック年間売上ランキングBEST500【ワンピース65】": ("yearly", "2012"),
            "2025年漫画ランキング コミック売上BEST500【ワンピース111】": ("yearly", "2025"),
            "12/27 漫画ランキング コミック売上BEST500【【推しの子】16】": ("daily", "Dec 27, 2026"),
        }
        for header, expected in cases.items():
            with self.subTest(header):
                self.assertEqual(read_heading(header, date(2026, 12, 28)), expected)

    def test_december_ranking_posted_in_january_belongs_to_last_year(self):
        self.assertEqual(read_heading("12/31 漫画ランキング", date(2027, 1, 1)), ("daily", "Dec 31, 2026"))

    def test_other_posts_are_not_rankings(self):
        self.assertIsNone(read_heading("お知らせ", date(2026, 12, 28)))


class TestChecks(unittest.TestCase):
    def test_bad_names_are_caught(self):
        for name in ("", "—", "キングダム", "Kingdom　", "Kingdom（1）", "킹덤", "Blue Lock:", "Blue Lock ("):
            with self.subTest(name):
                self.assertIsNotNone(find_name_problem(name))

    def test_good_names_pass(self):
        for name in ("Spy × Family", "Haikyu!!", "Pokémon", "20", "Yu☆Gi☆Oh! OCG", "Where Is It?"):
            with self.subTest(name):
                self.assertIsNone(find_name_problem(name))

    def test_volume_labels(self):
        for volume in (None, "116", "18+1", "1–3", "Part 2", "Final Part"):
            with self.subTest(volume):
                self.assertIsNone(find_volume_problem(volume))
        self.assertIsNotNone(find_volume_problem("上"))

    def test_every_edition_note_has_an_english_name(self):
        self.assertEqual(translate_edition("＜特装版＞ 小冊子付き"), "Special Edition with Booklet")
        self.assertEqual(translate_edition("お買い得バリューパック"), "Value Pack")
        self.assertEqual(translate_edition("＜特装版＞ なんか楽しくて遊べるかるた付き"), "Special Edition with Karuta Cards")
        self.assertEqual(translate_edition("＜謎版＞"), "Special Edition")


class TestCutRows(unittest.TestCase):
    FILLER = "あ" * 22

    def _restore(self, title, author="", record=None, known=None):
        series, volume, edition = split_volume_and_edition(title)
        entry = RankingEntry(1, "1", title, series, volume, "集英社", author, "", edition)
        filler = RankingEntry(2, "2", self.FILLER, self.FILLER, None, "集英社", "", "")
        records = {"1": record, "2": BookRecord(self.FILLER)} if record else {"2": BookRecord(self.FILLER)}
        unfinished = restore_cut_rows([entry, filler], records, known or {})
        return entry, bool(unfinished)

    def test_publisher_record_completes_a_title(self):
        record = BookRecord("ニーチェ先生 : コンビニに、さとり世代の新人が舞い降りた 4")
        entry, _ = self._restore("ニーチェ先生～コンビニに、さとり世代の新　４", record=record)
        self.assertEqual((entry.series_ja, entry.volume), ("ニーチェ先生 〜コンビニに、さとり世代の新人が舞い降りた〜", "4"))

    def test_volume_that_was_cut_off_is_recovered(self):
        record = BookRecord("悪役令嬢になりたくないので、王子様と一緒に完璧令嬢を目指します! 1")
        entry, _ = self._restore("悪役令嬢になりたくないので、王子様と一緒に完", record=record)
        self.assertEqual((entry.series_ja[-6:], entry.volume), ("目指します!", "1"))

    def test_other_volumes_by_the_same_author_complete_a_title(self):
        known = {"ダンジョンに出会いを求めるのは間違っているだろうか": "九二枝",
                 "ソード・オラトリア 〜ダンジョンに出会いを求めるのは間違っているだろうか外伝〜": "矢樹貴"}
        entry, is_unfinished = self._restore("ダンジョンに出会いを求めるのは間違って　１０", "矢樹貴", known=known)
        self.assertFalse(is_unfinished)
        self.assertEqual(entry.series_ja, "ソード・オラトリア 〜ダンジョンに出会いを求めるのは間違っているだろうか外伝〜")

    def test_title_cut_before_the_limit_is_completed(self):
        entry, _ = self._restore("ＳＰＹ×ＦＡＭＩＬＹ　公式ファンブックＥＹ", record=BookRecord("SPY×FAMILY公式ファンブックEYES ONLY"))
        self.assertEqual(entry.series_ja, "SPY×FAMILY公式ファンブックEYES ONLY")
        entry, _ = self._restore("こちら葛飾区亀有公園前派出所　１９６", record=BookRecord("こちら葛飾区亀有公園前派出所 第196巻 (夢の巻)"))
        self.assertEqual(entry.series_ja, "こちら葛飾区亀有公園前派出所")

    def test_volume_stuck_to_a_cut_title_is_split_off(self):
        known = {"私がモテないのはどう考えてもお前らが悪い！": "谷川ニコ"}
        entry, is_unfinished = self._restore("私がモテないのはどう考えてもお前らが悪い１５", "谷川ニコ", known=known)
        self.assertFalse(is_unfinished)
        self.assertEqual((entry.series_ja, entry.volume), ("私がモテないのはどう考えてもお前らが悪い！", "15"))

    def test_volume_right_after_an_arc_name_is_found(self):
        record = BookRecord("無職転生 : 異世界行ったら本気だす 失意の魔術師編1")
        entry, _ = self._restore("無職転生　～異世界行ったら本気だす　失意の魔", record=record)
        self.assertEqual((entry.series_ja, entry.volume), ("無職転生 〜異世界行ったら本気だす 失意の魔術師編〜", "1"))

    def test_decimal_in_a_title_is_not_a_volume(self):
        record = BookRecord("とある魔術の禁書目録 (インデックス) コミックガイド11.5")
        entry, _ = self._restore("とある魔術の禁書目録　コミックガイド１１．５", record=record)
        self.assertEqual((entry.series_ja, entry.volume), ("とある魔術の禁書目録コミックガイド11.5", None))

    def test_volume_label_leaves_nothing_behind(self):
        for registered in ("名探偵コナン volume 75", "名探偵コナン(075)", "名探偵コナン 巻ノ75 : 特別版"):
            entry, _ = self._restore("名探偵コナン　７５　特別版　ねんどろいどぷち", record=BookRecord(registered))
            self.assertEqual((entry.series_ja, entry.volume), ("名探偵コナン", "75"))

    def test_cut_subtitle_is_dropped(self):
        entry, is_unfinished = self._restore("シャングリラ・フロンティア　６　～クソゲーハ")
        self.assertFalse(is_unfinished)
        self.assertEqual((entry.series_ja, entry.volume), ("シャングリラ・フロンティア", "6"))

    def test_title_that_cannot_be_completed_is_reported(self):
        self.assertTrue(self._restore("俺がお嬢様学校に「庶民サンプル」として拉　９")[1])

    def test_cut_author_is_completed(self):
        record = BookRecord("x", authors={"サンドロビッチ・ヤバ子": ""})
        self.assertEqual(self._restore("ケンガンアシュラ　１", "サンドロビッチ・ヤ", record)[0].author, "サンドロビッチ・ヤバ子")
        self.assertEqual(self._restore("おそ松さん　１", "赤塚不二夫（『おそ")[0].author, "赤塚不二夫")


class TestBookNamer(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "folder" / "names.json"
        # an empty starting set, so that every name has to be looked up
        self._patch("shoseki.names.memory.load_memory.__defaults__", new=(Path(directory.name) / "none.json",))
        self._patch("shoseki.names.memory.save_memory.__defaults__", new=(Path(directory.name) / "none.json",))
        self.mangadex = self._patch("shoseki.names.sources.find_on_mangadex", return_value=None)
        self.wikipedia = self._patch("shoseki.names.sources.find_on_wikipedia", return_value={})
        self._patch("shoseki.names.sources.find_on_anilist", return_value={})
        self._patch("shoseki.names.sources.MANGADEX_INTERVAL", new=0)
        self._patch("shoseki.names.sources.WIKIPEDIA_BATCH_DELAY", new=0)
        self.records = self._patch("shoseki.names.sources.find_book_records", return_value={"1": BookRecord()})

    def _patch(self, target, **options):
        patcher = patch(target, **options)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def _entry(self, series_ja="女の園の星", author="ナガノ", **details):
        return RankingEntry(1, "1", series_ja, series_ja, "4", "講談社", author, "2026.09.08", **details)

    def _title(self, *arguments, **details):
        return BookNamer(self.path).name_books([self._entry(*arguments, **details)])[0].title

    def _age_saved_names(self):
        saved = json.loads(self.path.read_text())
        for known in saved["titles"].values():
            known[3] = "2020-01-01"
        self.path.write_text(json.dumps(saved))

    def test_every_part_is_named(self):
        book = BookNamer(self.path).name_books([self._entry(edition="特装版")])[0]
        self.assertEqual((book.title, book.author), ("Onna no Sono no Hoshi", "Nagano"))
        self.assertEqual((book.publisher, book.edition), ("Kodansha", "Special Edition"))

    def test_known_name_is_not_looked_up_again(self):
        self._title()
        for service in (self.mangadex, self.wikipedia, self.records):
            service.reset_mock()
        self.assertEqual(self._title(), "Onna no Sono no Hoshi")
        for service in (self.mangadex, self.wikipedia, self.records):
            service.assert_not_called()

    def test_offline_names_are_shown_and_improved_later(self):
        self.mangadex.side_effect = SourceUnavailable("down")
        self.assertEqual(self._title(), "Onna no Sono no Hoshi")
        self.mangadex.side_effect = None
        self.mangadex.return_value = TitleMatch(english="Star of the Girls' School")
        self.assertEqual(self._title(), "Star of the Girls' School")

    def test_one_lost_answer_does_not_stop_the_other_lookups(self):
        self.mangadex.side_effect = lambda session, title: (
            TitleMatch(english="Star of the Girls' School") if title == "女の園の星" else self._lose_answer()
        )
        books = BookNamer(self.path).name_books([self._entry("謎の本"), self._entry()])
        self.assertEqual(books[1].title, "Star of the Girls' School")
        saved = load_memory(self.path).titles
        self.assertEqual([bool(saved[title].checked) for title in ("謎の本", "女の園の星")], [False, True])

    def _lose_answer(self):
        raise SourceUnavailable("down")

    def test_offline_author_is_looked_up_again(self):
        self.wikipedia.side_effect = SourceUnavailable("down")
        self.assertEqual(BookNamer(self.path).name_books([self._entry(author="尾田栄一郎")])[0].author, "Eiichiro Oda")
        self.assertFalse(load_memory(self.path).authors["尾田栄一郎"].checked)

    def test_new_english_title_is_found_by_itself_after_a_month(self):
        self._title()
        self.mangadex.return_value = TitleMatch(english="Star of the Girls' School")
        self.assertEqual(self._title(), "Onna no Sono no Hoshi")
        self._age_saved_names()
        self.assertEqual(self._title(), "Star of the Girls' School")

    def test_english_title_is_never_looked_up_again(self):
        self.mangadex.return_value = TitleMatch(english="Star of the Girls' School")
        self._title()
        self._age_saved_names()
        self.mangadex.reset_mock()
        self._title()
        self.mangadex.assert_not_called()

    def test_correction_always_wins(self):
        self.mangadex.return_value = TitleMatch(english="Monster Tale")
        self.assertEqual(self._title("化物語"), "Bakemonogatari")

    def test_title_that_stays_cut_says_so(self):
        self._patch("shoseki.names.sources.complete_on_mangadex", return_value=None)
        self.assertEqual(self._title("女の園の星", is_cut=True), "Onna no Sono no Hoshi…")

    def test_damaged_memory_is_replaced(self):
        self.path.parent.mkdir()
        for content in ("{broken", "[]", '{"titles": {"a": 1}, "authors": {}, "completed": {}}'):
            with self.subTest(content):
                self.path.write_text(content)
                self.assertEqual(self._title(), "Onna no Sono no Hoshi")

    def test_unwritable_folder_does_not_stop_the_ranking(self):
        self.path.parent.write_text("a file where the folder should be")
        self.assertEqual(self._title(), "Onna no Sono no Hoshi")

    def test_unreadable_name_never_shows_japanese(self):
        self._patch("shoseki.names.romanize.Romanizer.title", return_value=Romanized("謎 Kingdom", False))
        self.assertEqual(self._title("謎"), "Kingdom")


class TestStarterNames(unittest.TestCase):
    def test_every_starter_name_is_fit_to_show(self):
        memory = load_memory(Path("no such file"))
        self.assertGreater(len(memory.titles), 2000)
        for known in [*memory.titles.values(), *memory.authors.values()]:
            with self.subTest(known.ja):
                self.assertIsNone(find_name_problem(known.name))


if __name__ == "__main__":
    unittest.main()
