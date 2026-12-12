# Ahead Times

*Indian markets, minus the yawns.* A personal daily finance e-newspaper that builds itself
twice every weekday and lives at a shareable link. 100% free: GitHub Actions + GitHub Pages.

| File | What it does |
|---|---|
| `build_paper.py` | Fetches prices and news, optionally rewrites stories with Gemini, writes `index.html` |
| `requirements.txt` | Python packages |
| `.github/workflows/daily_paper.yml` | Runs the build at 7:30 AM and 4:15 PM IST, Mon-Fri, and publishes it |

## Setup (about 5 minutes)

1. **Create a repository.** On GitHub click **+ → New repository**, name it (e.g. `ahead-times`),
   set it to **Public** (free GitHub Pages needs a public repo) and create it.
2. **Add the files.** Click **Add file → Upload files** and upload `build_paper.py`,
   `requirements.txt` and `README.md`. For the workflow, click **Add file → Create new file**,
   type `.github/workflows/daily_paper.yml` as the file name (the slashes create the folders),
   paste the file's contents and commit.
3. **Turn on GitHub Pages.** Go to **Settings → Pages → Build and deployment → Source** and
   choose **GitHub Actions**.
4. **Print the first edition.** Go to the **Actions** tab → **Daily Paper** → **Run workflow**.
   It takes about a minute.
5. **Open your paper** at `https://<your-username>.github.io/<repo-name>/` (the link also
   appears in the finished workflow run). Share that link anywhere.

From now on it refreshes by itself every weekday. Use **Run workflow** any time for a manual refresh.

## Optional: the AI Gen-Z rewrite (free)

Without a key the paper shows the publishers' own headlines and summaries. With one, the top
16 stories get a punchier headline, a 2-line summary and a "Why care:" line.

1. Get a free key at [Google AI Studio](https://aistudio.google.com/) → **Get API key**.
2. In your repo: **Settings → Secrets and variables → Actions → New repository secret**.
3. Name: `GEMINI_API_KEY`, Secret: paste the key, **Add secret**.

If the key is missing, over quota or the API is down, the build falls back to the original
text automatically. Google renames models from time to time: the list is `GEMINI_MODELS`
near the top of `build_paper.py`.

## Make it yours

Everything editable sits in the **SETTINGS** block at the top of `build_paper.py`:

- `PAPER_NAME`, `TAGLINE` - the name and tagline shown on the masthead and in share previews
- `WATCHLIST` - names for **My Radar**
- `STOCKS` - shares scanned for **Today's Winners & L's** (Yahoo Finance symbols, `.NS` = NSE)
- `MARKET_TICKERS` - the scrolling ticker strip
- `FEEDS` - RSS sources; add or remove lines freely
- `SECTION_KEYWORDS`, `LOW_VALUE_WORDS` - how stories are sorted and which get pushed down
- Run times: the two `cron` lines in `daily_paper.yml` (they are in UTC; IST = UTC + 5:30)

## Run it on your own computer

```bash
pip install -r requirements.txt
python build_paper.py        # then open index.html
```

To test the AI rewrite locally, set `GEMINI_API_KEY` in your terminal first.

## Good to know

- The 7:30 AM edition shows the previous session's closing prices (markets open at 9:15 AM).
- GitHub can start scheduled runs a few minutes late when it is busy.
- A feed that blocks or times out is skipped and listed as `SKIPPED` in the Actions log; the
  rest of the paper still builds. If nothing at all can be fetched, the last edition stays up.
- Prices come from Yahoo Finance and can be delayed. Nothing in the paper is investment advice.
