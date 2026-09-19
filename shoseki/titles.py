import json
import re
import time
import unicodedata
from pathlib import Path
from typing import Optional

import requests

from .models import RankingEntry

WIKI_API = "https://ja.wikipedia.org/w/api.php"
USER_AGENT = "ShosekiRankingFetcher/1.0 (manga ranking tool; https://github.com/shoseki; contact@example.com)"
DEFAULT_CACHE_PATH = Path(__file__).resolve().parent.parent / "cache" / "title_cache.json"

# Curated overrides for notable manga titles without Japanese Wikipedia interlanguage links
KNOWN_TITLES: dict[str, str] = {
    "タワーダンジョン": "Tower Dungeon",
    "ドラゴンクエスト　ダイの大冒険　勇者アバンと獄炎の魔王": "Dragon Quest: The Adventure of Dai",
    "ハイキュー！！　キャラクターリミックス　絆　日向と影山": "Haikyu!! Character Remix: Bonds - Hinata & Kageyama",
}

EDITION_TERMS: dict[str, str] = {
    "キャラクターリミックス": "Character Remix",
    "リミックス": "Remix",
    "公式アンソロジー": "Official Anthology",
    "アンソロジー": "Anthology",
    "アンソロジーコミック": "Anthology Comic",
    "短編集": "Short Stories",
    "短編": "Short Stories",
    "外伝": "Side Story",
    "スピンオフ": "Spin-Off",
    "特別編": "Special Edition",
    "番外編": "Extra Edition",
    "劇場版": "The Movie",
    "総集編": "Omnibus Edition",
    "新装版": "New Edition",
    "愛蔵版": "Collector's Edition",
    "完全版": "Complete Edition",
    "絆": "Bonds",
    "日向と影山": "Hinata & Kageyama",
    "の日常": "The Daily Life",
    "日常": "Daily Life",
}


DISAMBIG_RE = re.compile(
    r"\s*\((?:manga|comic|comics|series|light novel|novel|franchise|anime|webtoon|\d{4} manga|tv series)\)\s*$",
    re.IGNORECASE,
)
MONTHS = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# some sources (MangaDex in particular) mistakenly tag a romanized Japanese
# title as "en" - counting common English function words tells a real
# translation apart from a romaji string dressed up as one
_EN_STOPWORD_RE = re.compile(
    r"\b(the|a|an|of|in|is|are|with|my|to|for|that|this|and|but|his|her|its|on|at|as|i|you|we|it|not|from)\b",
    re.IGNORECASE,
)


def _english_likeness(text: Optional[str]) -> int:
    return len(_EN_STOPWORD_RE.findall(text)) if text else -1


# cache sentinel: the fast tier (cache + known titles + batched Wikipedia
# lookup) tried this title and found nothing. Distinct from a real title
# string and from a plain None (which isn't otherwise stored), so a later
# call with the slower fallback chain still retries it instead of treating
# the fast miss as a permanent answer.
_FAST_MISS = "\x00FAST_MISS\x00"


class TitleResolver:
    """Resolves Japanese manga series titles to official English titles by
    following interlanguage links from Japanese Wikipedia to English Wikipedia.
    Lookups are cached locally to keep runs fast and avoid hammering Wikipedia.
    """

    def __init__(self, cache_path: Path = DEFAULT_CACHE_PATH, delay: float = 0.5):
        self.cache_path = cache_path
        self.delay = delay
        self.cache: dict[str, Optional[str]] = self._load_cache()
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})

    def _load_cache(self) -> dict[str, Optional[str]]:
        if self.cache_path.exists():
            try:
                return json.loads(self.cache_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                return {}
        return {}

    def save(self) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(
            json.dumps(self.cache, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )

    def resolve(self, series_ja: str) -> Optional[str]:
        if series_ja in KNOWN_TITLES:
            return self._clean_title(KNOWN_TITLES[series_ja])
        cached = self.cache.get(series_ja)
        if cached and cached != _FAST_MISS:
            return self._clean_title(cached)
        results = self._batch_resolve([series_ja])
        val = results.get(series_ja)
        return self._clean_title(val) if val else None

    def resolve_entries(self, entries: list[RankingEntry], slow_fallback: bool = True) -> None:
        """Resolves English titles for a list of entries in batch.

        slow_fallback controls whether unresolved titles (no Wikipedia
        interlanguage link) go through the much slower per-title chain
        (MangaDex, AniList, search, machine translation). For a handful of
        entries that's fine; for a full 500-entry scan (e.g. --search) it
        can take minutes, so callers doing bulk resolution should pass
        False and accept that some entries will be left without an English
        title rather than block for a long time.
        """
        needed: list[str] = []
        author_map = {e.series_ja: e.author for e in entries if e.author}

        for e in entries:
            if e.series_ja in KNOWN_TITLES:
                e.title_en = self._clean_title(KNOWN_TITLES[e.series_ja])
                continue
            cached = self.cache.get(e.series_ja)
            if cached and cached != _FAST_MISS:
                e.title_en = self._clean_title(cached)
            elif cached == _FAST_MISS and not slow_fallback:
                pass  # fast tier already tried this and found nothing - don't repeat it
            elif e.series_ja not in needed:
                needed.append(e.series_ja)

        if not needed:
            return

        batch_results = self._batch_resolve(needed, author_map=author_map, slow_fallback=slow_fallback)
        for e in entries:
            if e.title_en:
                e.title_en = self._clean_title(e.title_en)
                continue
            if e.series_ja in KNOWN_TITLES:
                e.title_en = self._clean_title(KNOWN_TITLES[e.series_ja])
            elif e.series_ja in batch_results and batch_results[e.series_ja]:
                e.title_en = self._clean_title(batch_results[e.series_ja])
            else:
                cached = self.cache.get(e.series_ja)
                if cached and cached != _FAST_MISS:
                    e.title_en = self._clean_title(cached)

    def _generate_variants(self, title: str) -> list[str]:
        variants: list[str] = [title]

        def _add(t: str) -> None:
            t = t.strip()
            if t and t not in variants:
                variants.append(t)

        nfkc = unicodedata.normalize("NFKC", title)
        _add(nfkc)

        no_bracket = re.sub(r"[【（(][^【（()）]*?[】）)]", "", title).strip()
        _add(no_bracket)
        _add(unicodedata.normalize("NFKC", no_bracket))

        no_sub = re.sub(r"〜.*?〜", "", title)
        # strip dash-wrapped reading annotations too, e.g. "工房主－アトリエマイスター－"
        no_sub = re.sub(r"－.*?－", "", no_sub)
        no_sub = re.sub(r"[@＠].*$", "", no_sub).strip()
        _add(no_sub)
        _add(unicodedata.normalize("NFKC", no_sub))

        no_space = title.replace("　", "").replace(" ", "")
        _add(no_space)

        no_prefix = re.sub(r"^新[・･]", "", title).strip()
        _add(no_prefix)

        return variants

    def _post_wiki(self, data: dict, max_retries: int = 2) -> Optional[dict]:
        for attempt in range(max_retries + 1):
            try:
                resp = self.session.post(WIKI_API, data=data, timeout=10)
                if resp.status_code == 429:
                    # Retry-After may be a non-numeric HTTP-date per RFC 9110, and
                    # a misbehaving/hostile server could send an arbitrarily large
                    # value - cap it so a single lookup can't stall the whole run
                    try:
                        retry_after = min(int(resp.headers.get("Retry-After", 2)), 10)
                    except ValueError:
                        retry_after = 2
                    time.sleep(retry_after)
                    continue
                resp.raise_for_status()
                return resp.json()
            except requests.RequestException:
                if attempt < max_retries:
                    time.sleep(1.0)
                    continue
                return None
        return None

    def _translate_gtx(self, text: str) -> Optional[str]:
        """Zero-cost translation using the Google Translate single API endpoint."""
        if not text or not text.strip():
            return None
        try:
            resp = self.session.get(
                "https://translate.googleapis.com/translate_a/single",
                params={"client": "gtx", "sl": "ja", "tl": "en", "dt": "t", "q": text.strip()},
                timeout=5,
            )
            if resp.status_code == 200:
                data = resp.json()
                if data and data[0]:
                    trans = "".join([part[0] for part in data[0] if part and part[0]]).strip()
                    return trans if trans else None
        except Exception:
            pass
        return None

    def _compose_subtitle(self, parent_en: str, tail_ja: str) -> str:
        """Composes a parent English title with a translated/formatted subtitle or edition tail."""
        tail_clean = unicodedata.normalize("NFKC", tail_ja).strip(" 　:：-—~〜・")
        if not tail_clean:
            return parent_en

        if all(ord(c) < 128 for c in tail_clean.replace(" ", "").replace("-", "").replace("★", "").replace("☆", "")):
            tail_latin = re.sub(r"\s+", " ", tail_clean).strip()
            return f"{parent_en}: {tail_latin}"

        tokens = [t.strip() for t in re.split(r"[ 　・]+", tail_clean) if t.strip()]
        translated_tokens = []
        for tok in tokens:
            if tok in EDITION_TERMS:
                translated_tokens.append(EDITION_TERMS[tok])
            elif all(ord(c) < 128 for c in tok):
                translated_tokens.append(tok)
            else:
                gtx = self._translate_gtx(tok)
                if gtx and gtx != tok:
                    translated_tokens.append(gtx.title() if len(gtx) < 30 else gtx)
                else:
                    translated_tokens.append(tok)

        tail_en = " ".join(translated_tokens)
        if "Bonds" in tail_en and "Hinata" in tail_en:
            tail_en = tail_en.replace("Bonds Hinata & Kageyama", "Bonds - Hinata & Kageyama")
            tail_en = tail_en.replace("Character Remix Bonds", "Character Remix: Bonds")

        if tail_en.startswith("Character Remix") or tail_en.startswith("Official Anthology"):
            return f"{parent_en} {tail_en}"
        return f"{parent_en}: {tail_en}"

    def _batch_resolve(
        self,
        titles: list[str],
        author_map: Optional[dict[str, str]] = None,
        slow_fallback: bool = True,
    ) -> dict[str, Optional[str]]:
        title_to_cands: dict[str, list[str]] = {}
        all_cands: list[str] = []

        for t in titles:
            cands = self._generate_variants(t)
            title_to_cands[t] = cands
            for c in cands:
                if c not in all_cands:
                    all_cands.append(c)

        page_results: dict[str, tuple[bool, Optional[str], str]] = {}
        network_failed = False

        for i in range(0, len(all_cands), 50):
            chunk = all_cands[i : i + 50]
            data = self._post_wiki(
                {
                    "action": "query",
                    "titles": "|".join(chunk),
                    "prop": "langlinks",
                    "lllang": "en",
                    "lllimit": 500,
                    "format": "json",
                    "redirects": 1,
                }
            )
            if not data:
                network_failed = True
                continue

            q = data.get("query", {})
            norm = {n["from"]: n["to"] for n in (q.get("normalized") or [])}
            redir = {r["from"]: r["to"] for r in (q.get("redirects") or [])}

            target_to_chunk: dict[str, list[str]] = {}
            for item in chunk:
                curr = norm.get(item, item)
                curr = redir.get(curr, curr)
                target_to_chunk.setdefault(curr, []).append(item)

            for p in q.get("pages", {}).values():
                title = p.get("title", "")
                missing = "missing" in p
                ll = p.get("langlinks", [{}])[0].get("*") if p.get("langlinks") else None
                for item in target_to_chunk.get(title, [title]):
                    page_results[item] = (missing, ll, title)

            if i + 50 < len(all_cands):
                time.sleep(self.delay)

        resolved: dict[str, Optional[str]] = {}
        unresolved: list[str] = []

        for t in titles:
            found_en = None
            for c in title_to_cands[t]:
                if c in page_results:
                    missing, ll, final_title = page_results[c]
                    if ll:
                        author = author_map.get(t, "") if author_map else ""
                        # Reject if the English page or final Japanese page is actually the author
                        if author and (
                            author in final_title
                            or ll.lower() == author.lower()
                            or final_title == author
                        ):
                            continue
                        # Reject video games, disambiguation or unrelated media qualifiers
                        if (
                            "(video game)" in ll.lower()
                            or "(game)" in ll.lower()
                            or "(disambiguation)" in ll.lower()
                        ):
                            continue
                        found_en = self._clean_title(ll)
                        break

            if found_en:
                resolved[t] = found_en
                self.cache[t] = found_en
            elif not network_failed:
                unresolved.append(t)

        if not slow_fallback:
            # remember these missed the fast tier so a future fast-only call
            # (e.g. another --search on the same ranking) can skip straight
            # past them instead of re-running the Wikipedia batch lookup
            for t in unresolved:
                self.cache[t] = _FAST_MISS
            return resolved

        # For remaining unresolved titles, try dedicated manga databases (MangaDex / AniList),
        # then subtitle composition, then search fallback, then free machine translation.
        for t in unresolved:
            ext_en = self._resolve_external(t)
            if ext_en:
                cleaned = self._clean_title(ext_en)
                resolved[t] = cleaned
                self.cache[t] = cleaned
                continue

            # Try parent franchise + subtitle composition
            composed = None
            for sep in ["　", " "]:
                if sep in t:
                    head = t.split(sep)[0].strip()
                    tail = t[len(head) :].strip(" 　")
                    if len(head) >= 2 and tail:
                        parent_en = self.cache.get(head) or KNOWN_TITLES.get(head)
                        if not parent_en:
                            parent_en = self.resolve(head)
                        if parent_en:
                            composed = self._compose_subtitle(parent_en, tail)
                            break
            if composed:
                resolved[t] = composed
                self.cache[t] = composed
                continue

            search_en = self._search_fallback(t, author=author_map.get(t) if author_map else None)
            if search_en:
                cleaned = self._clean_title(search_en)
                resolved[t] = cleaned
                self.cache[t] = cleaned
                continue

            # Universal zero-cost fallback
            gtx_en = self._translate_gtx(t)
            if gtx_en:
                cleaned = self._clean_title(gtx_en)
                resolved[t] = cleaned
                self.cache[t] = cleaned

        return resolved

    def _search_fallback(self, query: str, author: Optional[str] = None) -> Optional[str]:
        search_q = query.split("　")[0] if "　" in query else query
        search_q = re.sub(r"〜.*?〜", "", search_q).strip()
        if len(search_q) < 3:
            return None

        data = self._post_wiki(
            {
                "action": "query",
                "list": "search",
                "srsearch": search_q,
                "srlimit": 1,
                "format": "json",
            }
        )
        if not data:
            return None

        hits = data.get("query", {}).get("search", [])
        if not hits:
            return None

        cand_title = hits[0].get("title")
        if not cand_title:
            return None

        # Verify candidate title strictly contains query
        norm_q = unicodedata.normalize("NFKC", search_q)
        norm_cand = unicodedata.normalize("NFKC", cand_title)
        if norm_q not in norm_cand:
            return None

        if author and (author in cand_title or cand_title in author):
            return None

        data_ll = self._post_wiki(
            {
                "action": "query",
                "titles": cand_title,
                "prop": "langlinks",
                "lllang": "en",
                "format": "json",
                "redirects": 1,
            }
        )
        if not data_ll:
            return None

        pages = data_ll.get("query", {}).get("pages", {})
        for p in pages.values():
            if "missing" not in p and p.get("langlinks"):
                res_title = p["langlinks"][0]["*"]
                if (
                    "(video game)" in res_title.lower()
                    or "(game)" in res_title.lower()
                    or "(disambiguation)" in res_title.lower()
                ):
                    return None
                if author and res_title.lower() == author.lower():
                    return None
                return res_title

        return None

    def _clean_title(self, title: str) -> str:
        title = unicodedata.normalize("NFKC", title).strip()
        title = DISAMBIG_RE.sub("", title).strip()
        # light novel-derived manga titles often carry an unwieldy subtitle
        # after a colon; trim it once the whole title gets too long, but only
        # when what's left before the colon reads as a complete title on its
        # own (e.g. "...S-Rank Adventurer: I, a Sage..." -> keep the clause).
        # A short lead-in like "Drawing: The Greatest Mangaka..." is not a
        # title by itself, so it must be kept whole even if it's long.
        if len(title) > 80 and ": " in title:
            head, _, _ = title.partition(": ")
            if len(head) >= 20:
                title = head.strip()
        return title

    def _resolve_external(self, series_ja: str) -> Optional[str]:
        """Fall back to querying MangaDex and AniList APIs for titles not documented on English Wikipedia."""
        # strip dash-wrapped reading annotations, e.g. "工房主－アトリエマイスター－" -
        # these are the blog's own pronunciation glosses, not part of the
        # searchable title, and neither MangaDex nor AniList carry them.
        # Must happen before NFKC normalization, which would otherwise
        # collapse the full-width "－" this regex looks for into a plain "-"
        series_ja = re.sub(r"－.*?－", "", series_ja).strip()
        norm = unicodedata.normalize("NFKC", series_ja).strip()
        norm_nospace = norm.replace(" ", "").replace("　", "").replace("・", "")
        clean = re.sub(r"[★☆◆◇■□▲△▼▽〜～@＠·・!！【】（）\(\)]", " ", norm)
        clean = re.sub(r"\s+", " ", clean).strip()

        parts = clean.split(" ")
        cands = [norm_nospace, norm, clean]
        if len(parts) >= 2:
            cands.append(f"{parts[0]} {parts[-1]}")
            cands.append(f"{parts[0]} {parts[1]}")
            if len(parts) >= 3:
                cands.append(f"{parts[0]} {parts[1]} {parts[-1]}")

        best_match = None
        best_score = -1

        # 1. Try MangaDex API
        for cand in cands:
            if len(cand) < 2:
                continue
            try:
                resp = self.session.get(
                    "https://api.mangadex.org/manga",
                    params={"title": cand, "limit": 5},
                    timeout=5,
                )
                if resp.status_code == 200:
                    for item in resp.json().get("data", []):
                        attr = item.get("attributes", {})
                        title_obj = attr.get("title", {})
                        alt_titles = attr.get("altTitles", [])

                        all_names = list(title_obj.values())
                        for a in alt_titles:
                            all_names.extend(a.values())
                        all_names_norm = [unicodedata.normalize("NFKC", n).lower() for n in all_names]
                        all_names_nospace = [n.replace(" ", "").replace("・", "") for n in all_names_norm]

                        norm_lower = norm.lower()
                        norm_ns_lower = norm_nospace.lower()
                        clean_lower = clean.lower()

                        score = 0
                        if norm_ns_lower in all_names_nospace or any(
                            n == norm_lower or n == clean_lower for n in all_names_norm
                        ):
                            score = 100
                        elif any(
                            len(n) >= len(norm) * 0.7 and (n in norm_lower or norm_lower in n)
                            for n in all_names_norm
                        ):
                            score = 75
                        elif len(parts) >= 2 and all(
                            any(p.lower() in n for n in all_names_norm) for p in [parts[0], parts[-1]]
                        ):
                            score = 70

                        if score > best_score and score >= 70:
                            # collect every candidate "en" string - the primary
                            # title.en field is sometimes just a romaji string
                            # mistagged as English, while a real translation
                            # sits in altTitles, so score them all rather than
                            # trusting title.en blindly
                            en_candidates = []
                            if title_obj.get("en"):
                                en_candidates.append(title_obj["en"])
                            en_candidates.extend(a["en"] for a in alt_titles if a.get("en"))

                            title_res = None
                            if en_candidates:
                                title_res = max(en_candidates, key=_english_likeness)
                            elif title_obj.get("ja-ro"):
                                title_res = title_obj["ja-ro"]
                            elif any("ja-ro" in a and a["ja-ro"] for a in alt_titles):
                                title_res = next(a["ja-ro"] for a in alt_titles if "ja-ro" in a and a["ja-ro"])

                            if title_res:
                                best_score = score
                                best_match = title_res
                                if score == 100:
                                    return self._clean_title(best_match)
            except Exception:
                pass

        if best_match and best_score >= 70:
            return self._clean_title(best_match)

        # 2. Try AniList GraphQL API
        query = """
        query ($search: String) {
          Page(page: 1, perPage: 3) {
            media(search: $search, type: MANGA) {
              title { english romaji native }
              synonyms
            }
          }
        }
        """
        for cand in cands[:3]:
            try:
                resp = self.session.post(
                    "https://graphql.anilist.co",
                    json={"query": query, "variables": {"search": cand}},
                    timeout=5,
                )
                if resp.status_code == 200:
                    for m in resp.json().get("data", {}).get("Page", {}).get("media", []):
                        t = m.get("title", {})
                        native = unicodedata.normalize("NFKC", t.get("native") or "").lower()
                        norm_lower = norm.lower()
                        if (
                            native == norm_lower
                            or (len(native) >= len(norm) * 0.7 and (native in norm_lower or norm_lower in native))
                            or (len(parts) >= 2 and all(p.lower() in native for p in [parts[0], parts[-1]]))
                        ):
                            if t.get("english"):
                                return self._clean_title(t["english"])
                            for syn in m.get("synonyms", []):
                                if all(ord(c) < 128 for c in syn if c.isalnum()) and len(syn) > 3:
                                    return self._clean_title(syn)
                            if t.get("romaji"):
                                return self._clean_title(t["romaji"])
            except Exception:
                pass

        return None


def translate_post_title(title_ja: str, resolver: Optional[TitleResolver] = None) -> str:
    """Translates a Shoseki blog ranking post title into clear English at zero API cost."""
    # 1. Extract bracket featured title e.g. 【女の園の星5】
    bracket_text = ""
    bracket_match = re.search(r"【(.*?)】", title_ja)
    if bracket_match:
        raw_featured = bracket_match.group(1).strip()
        vol_m = re.search(r"(\d+)$", raw_featured)
        if vol_m:
            vol_num = vol_m.group(1)
            series_raw = raw_featured[: vol_m.start()].strip()
            en_series = resolver.resolve(series_raw) if resolver else None
            series_display = en_series or series_raw
            bracket_text = f" [{series_display} Vol. {vol_num}]"
        else:
            en_series = resolver.resolve(raw_featured) if resolver else None
            bracket_text = f" [{en_series or raw_featured}]"

    main_title = re.sub(r"【.*?】", "", title_ja).strip()

    # 2. Extract date/period
    date_str = ""
    # Weekly: 2026年9/7-9/13 or 2026年8/31-9/6
    m_weekly = re.match(r"^(\d{4})年(\d{1,2})/(\d{1,2})-(\d{1,2})/(\d{1,2})", main_title)
    if m_weekly:
        y, m1, d1, m2, d2 = m_weekly.groups()
        if m1 == m2:
            date_str = f"{MONTHS[int(m1)]} {d1}–{d2}, {y}"
        else:
            date_str = f"{MONTHS[int(m1)]} {d1}–{MONTHS[int(m2)]} {d2}, {y}"
        main_title = main_title[m_weekly.end() :].strip()
    else:
        # Half-yearly: 2026年上半期(1/1-6/30)
        m_half = re.match(r"^(\d{4})年(上半期|下半期)(?:\((.*?)\))?", main_title)
        if m_half:
            y, half, sub = m_half.groups()
            h_str = "First Half" if half == "上半期" else "Second Half"
            date_str = f"{y} {h_str}"
            if sub:
                date_str += f" ({sub})"
            main_title = main_title[m_half.end() :].strip()
        else:
            # Monthly: 2026年7月
            m_month = re.match(r"^(\d{4})年(\d{1,2})月", main_title)
            if m_month:
                y, m = m_month.groups()
                date_str = f"{MONTHS[int(m)]} {y}"
                main_title = main_title[m_month.end() :].strip()
            else:
                # Daily: 2026年9/17 or 9/17
                m_daily = re.match(r"^(?:(\d{4})年)?(\d{1,2})/(\d{1,2})", main_title)
                if m_daily:
                    y, m, d = m_daily.groups()
                    y_str = f", {y}" if y else ""
                    date_str = f"{MONTHS[int(m)]} {d}{y_str}"
                    main_title = main_title[m_daily.end() :].strip()
                else:
                    # Yearly: 2025年
                    m_year = re.match(r"^(\d{4})年", main_title)
                    if m_year:
                        date_str = f"{m_year.group(1)}"
                        main_title = main_title[m_year.end() :].strip()

    # 3. Handle fixed text: 漫画ランキング コミック売上BEST500
    m_best = re.search(r"(?:漫画ランキング\s*)?コミック売上\s*BEST(\d+)", main_title, re.I)
    if m_best:
        ranking_phrase = f"Manga Ranking: Top {m_best.group(1)} Comic Sales"
    elif "漫画ランキング" in main_title:
        ranking_phrase = "Manga Ranking"
    else:
        ranking_phrase = main_title

    parts = [p for p in [date_str, ranking_phrase] if p]
    return " ".join(parts) + bracket_text
