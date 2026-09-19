# shoseki

CLI tool that fetches manga sales rankings from
[shosekiranking.blog.fc2.com](http://shosekiranking.blog.fc2.com/), a blog
that publishes daily/weekly/monthly/half-yearly/yearly Japanese manga sales
charts (rank, ISBN, title, publisher, author, release date).

## Install

```bash
pip install -e .
# or, without installing:
pip install -r requirements.txt
```

## Usage

Run `shoseki` with no arguments for an interactive wizard - it walks you
through period, action (browse / search / list), and output options with
arrow-key menus, then runs the equivalent command:

```bash
shoseki
```

For scripting or exports, the flags work directly without the wizard:

```bash
shoseki --period weekly --top 10
shoseki --period yearly --top 20 --format json -o yearly.json
shoseki --period monthly --list --count 12
shoseki --period daily --entry-id 5827 --top 5
shoseki --period yearly --search "my hero"        # fuzzy title search, see below
python -m shoseki --period half-yearly --top 10   # also works without installing
```

Options:

- `--period {daily,weekly,monthly,half-yearly,yearly}` (required)
- `--top N` — number of entries to show (default 10); with `--search`, caps the number of results
- `--entry-id ID` — fetch a specific post instead of the latest one for the period
- `--list --count N` — list N recent post ids/titles for the period, to pick an `--entry-id`
- `--search QUERY`, `-s` — fuzzy-search all 500 entries by title instead of taking the top N by rank
- `--min-score N` — minimum fuzzy match score 0-100 for `--search` results (default 60)
- `--format {table,json,csv}` — output format (default table)
- `--output FILE` — write to a file instead of stdout
- `--detailed`, `-d` — show detailed columns (Author, Publisher, Released) in table output
- `--no-english` — skip English title lookups (faster)
- `--extrapolate`, `-e` — extrapolate sales for ranks 1–29 using power-law / Zipf regression (optional, default off)

## How it works

- **Rankings**: the blog groups its posts into 4 categories (daily, weekly,
  monthly, year/half-year). Yearly and half-yearly share one category and
  are told apart by title pattern. The tool reads the latest (or a chosen)
  post and parses its ranking table.
- **English titles**: the source only publishes Japanese titles. For each
  series, the tool cleans volume numbers (including converting `上`/`下` to `Part 1`/`Part 2`),
  edition notes (`<特装版>`, `小冊子付き`), and disambiguation suffixes (`(manga)`, `(novel)`).
  It uses a multi-tier resolution pipeline:
  1. Local persistent cache (`cache/title_cache.json`)
  2. Curated known titles dictionary
  3. Batch query to Japanese Wikipedia interlanguage links (`lllang=en`)
  4. Fallback search via MangaDex API and AniList GraphQL API
- **Title Translation**: blog post headers (e.g. `2026年9/7-9/13 漫画ランキング コミック売上BEST500【女の園の星5】`)
  are automatically parsed and translated to natural English (e.g.
  `Sep 7–13, 2026 Manga Ranking: Top 500 Comic Sales [Onna no Sono no Hoshi Vol. 5]`) at $0.00 cost
  without third-party translation APIs.
- **Search**: `--search` scores every one of a post's 500 entries against
  the query with [RapidFuzz](https://github.com/rapidfuzz/RapidFuzz)
  (`fuzz.WRatio`), matching on English title, cleaned series name, and raw
  Japanese title - so `--search "my hero"` finds "My Hero Academia" even
  though the query is only a fragment and in a different script than the
  source data. Because a fuzzy search can match anything in the ranking,
  not just the top N, it must resolve English titles for the whole post
  first rather than only the entries that would otherwise be shown. To
  keep that fast, the first pass only uses the cache, curated titles, and
  the batched Wikipedia lookup - skipping the much slower per-title
  MangaDex/AniList/translation fallback chain for the full scan and running
  it only on the handful of entries actually returned as results. A cold
  run over an unfetched post's 500 entries takes well under a minute; the
  same post is cached afterwards, so repeat searches on it are near-instant.
- **Sale estimates**: the source never publishes exact sales figures. Each
  weekly/monthly/half-yearly/yearly post instead ends with its own rough
  guide, e.g. `30位10350/50位7200/100位3950/200位1950/300位1400/400位1050/500位850`
  — i.e. "at rank 30, ~10,350 copies; at rank 50, ~7,200 copies", etc. The
  tool linearly interpolates between checkpoints for ranks 30 to 500.
  For ranks 1–29 (which the source does not disclose), the tool can optionally fit an
  anchored power-law / Zipf regression ($S(r) = S_0 \cdot r^{-\alpha}$)
  when `--extrapolate` / `-e` is passed (marked with `~*`).
  Daily posts publish no guide, so daily rankings never show sales estimates.

## Layout

```
shoseki/
  scraper.py   # HTTP fetching + category/post listing
  parser.py    # HTML -> RankingPost/RankingEntry
  sales.py     # checkpoint interpolation + optional Zipf extrapolation
  titles.py    # Multi-tier English title resolver + post title translator + cache
  search.py    # fuzzy title search over a post's entries
  wizard.py    # interactive prompt flow, builds the same args the flags would
  cli.py       # argparse CLI, output rendering
```

## Limitations

- Author/publisher fields are split on the blog's plain-text formatting;
  a name that itself contains a space could split incorrectly (rare).
- Sales figures are the source's own rough, interpolated estimates, not
  audited sales data.
