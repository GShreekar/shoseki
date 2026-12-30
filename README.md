# shoseki

Japan's manga sales rankings in your terminal, in English.

![The daily top 10, drawn as a table](https://raw.githubusercontent.com/GShreekar/shoseki/main/assets/screenshot.svg)

## Install

```bash
pipx install shoseki
```

Then type `shoseki`. There is nothing to set up, no account and no key.
(Python 3.10 or newer is needed. The install includes a Japanese dictionary: a 50 MB
download that takes about 260 MB of disk space.)

## Use

`shoseki` opens a menu. Press Enter for the latest daily top 50, or use the arrow
keys for weekly, monthly, half-yearly and yearly rankings, title search, older
rankings, saving to a file, and settings.

Rankings you've seen are kept on your computer, so they open instantly and work offline.

### In scripts

```bash
shoseki --period weekly --top 10
shoseki --period yearly --format csv -o yearly.csv
shoseki --period weekly --search "my hero"
shoseki --period monthly --list
```

`shoseki --help` lists every option.

## About the names

- A title is shown under its English name if it has one. Otherwise it is the Japanese
  title in English letters, such as *Kusuriya no Hitorigoto*. The two are never mixed.
- Some English titles are fan translations, because no official one exists.
- `shoseki` finds names by itself. When a book it hasn't seen appears, it looks the name up
  once and remembers it. That can add a few seconds the first time, or a minute or two when
  you search a whole ranking full of new books.
- A title without an English name is checked again after a month, in case it has one by then.
- A few titles in rankings before July 2023 were cut short by the blog and can't be
  completed. They end in "…".

Found a wrong name? Please [open an issue](https://github.com/GShreekar/shoseki/issues).

## About the sales figures

The blog doesn't publish exact sales. It gives a rough guide for a few ranks, and
`shoseki` estimates the ranks between them. The top ranks have no figure unless you turn on
rough guesses in the settings. Daily rankings have no sales guide at all.

## Credits

Rankings come from [shosekiranking.blog.fc2.com](http://shosekiranking.blog.fc2.com/).
Names come from [Wikipedia](https://ja.wikipedia.org/), [MangaDex](https://mangadex.org/),
[AniList](https://anilist.co/) and [openBD](https://openbd.jp/). This project isn't
affiliated with any of them.

## How it works

Everything happens on your computer: `shoseki` reads the blog, looks up new names and keeps
them in `~/.cache/shoseki`. There is no server and no list that somebody has to update.

To work on the code: `pip install -e .`, then `python -m unittest discover -b -s tests`.
