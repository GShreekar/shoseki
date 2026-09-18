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

```bash
shoseki --period weekly --top 10
shoseki --period yearly --top 20 --format json -o yearly.json
shoseki --period monthly --list --count 12
shoseki --period daily --entry-id 5827 --top 5
python -m shoseki --period half-yearly --top 10   # also works without installing
```

Options:

- `--period {daily,weekly,monthly,half-yearly,yearly}` (required)
- `--top N` — number of entries to show (default 10)
- `--entry-id ID` — fetch a specific post instead of the latest one for the period
- `--list --count N` — list N recent post ids/titles for the period, to pick an `--entry-id`
- `--format {table,json,csv}` — output format (default table)
- `--output FILE` — write to a file instead of stdout
- `--no-english` — skip English title lookups (faster)

## How it works

- **Rankings**: the blog groups its posts into 4 categories (daily, weekly,
  monthly, year/half-year). Yearly and half-yearly share one category and
  are told apart by title pattern. The tool reads the latest (or a chosen)
  post and parses its ranking table.
- **English titles**: the source only publishes Japanese titles. For each
  series, the tool strips the volume number and looks it up on Japanese
  Wikipedia, then follows that article's interlanguage link to English
  Wikipedia — the same title used by official English-language licensors
  in most cases. Lookups are cached in `cache/title_cache.json` so repeat
  runs are fast and don't hammer Wikipedia. If no English Wikipedia article
  exists, the field is left blank rather than guessed.
- **Sale estimates**: the source never publishes exact sales figures. Each
  weekly/monthly/half-yearly/yearly post instead ends with its own rough
  guide, e.g. `30位10350/50位7200/100位3950/200位1950/300位1400/400位1050/500位850`
  — i.e. "at rank 30, ~10,350 copies; at rank 50, ~7,200 copies", etc. The
  tool linearly interpolates between these checkpoints to estimate sales
  for any rank from 30 to 500. Ranks 1–29 have no published checkpoint, so
  their estimate is left blank rather than fabricated. Daily posts publish
  no guide at all, so daily rankings never show a sales estimate.

## Layout

```
shoseki/
  scraper.py   # HTTP fetching + category/post listing
  parser.py    # HTML -> RankingPost/RankingEntry
  sales.py     # checkpoint interpolation
  titles.py    # Wikipedia-based English title resolver + cache
  cli.py        # argparse CLI, output rendering
```

## Limitations

- Author/publisher fields are split on the blog's plain-text formatting;
  a name that itself contains a space could split incorrectly (rare).
- English titles depend on the series having a Japanese Wikipedia article
  with an English interlanguage link; obscure titles may come back blank.
- Sales figures are the source's own rough, interpolated estimates, not
  audited sales data.
