#!/usr/bin/env python3
"""
AHEAD TIMES - daily Indian finance e-newspaper.

Fetches market data (yfinance) + news (free RSS feeds), optionally rewrites the
top stories in a witty Gen-Z finance voice with Google's free Gemini API, and
writes a single self-contained index.html that GitHub Pages can serve.

Run locally:   pip install -r requirements.txt && python build_paper.py
"""

from __future__ import annotations

import html
import json
import os
import re
import sys
import time
import warnings
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path

import feedparser
import requests
from bs4 import BeautifulSoup

try:  # a broken/missing yfinance must never stop the paper from printing
    import yfinance as yf
except Exception:  # pragma: no cover
    yf = None

warnings.filterwarnings("ignore")

# ════════════════════════════════════════════════════════════════════════════
#  1. SETTINGS - everything you are likely to tweak lives here
# ════════════════════════════════════════════════════════════════════════════

# The paper's name: masthead, browser tab, share previews and the AI prompt all use it.
PAPER_NAME = "Ahead Times"
TAGLINE = "Indian markets, minus the yawns."

# Companies / groups you personally track. Matching is case-insensitive.
WATCHLIST = ["Reliance", "TCS", "HDFC Bank", "Infosys", "Tata", "ICICI", "Varun Beverages"]

# Scrolling ticker strip: (label, Yahoo Finance symbol, price prefix)
MARKET_TICKERS = [
    ("Nifty 50", "^NSEI", ""),
    ("Sensex", "^BSESN", ""),
    ("Nifty Bank", "^NSEBANK", ""),
    ("India VIX", "^INDIAVIX", ""),
    ("USD/INR", "INR=X", "₹"),
    ("Brent Crude", "BZ=F", "$"),
    ("Gold", "GC=F", "$"),
    ("S&P 500", "^GSPC", ""),
]
NIFTY_SYMBOL = "^NSEI"

# Stocks scanned for the "Winners & L's" box: Yahoo symbol -> display name.
# Note: Tata Motors was renamed on NSE in Oct 2025; TATAMOTORS is now TMPV.
STOCKS = {
    "RELIANCE.NS": "Reliance",
    "TCS.NS": "TCS",
    "HDFCBANK.NS": "HDFC Bank",
    "ICICIBANK.NS": "ICICI Bank",
    "INFY.NS": "Infosys",
    "ITC.NS": "ITC",
    "SBIN.NS": "SBI",
    "BHARTIARTL.NS": "Bharti Airtel",
    "LT.NS": "L&T",
    "TMPV.NS": "Tata Motors PV",
    "HINDUNILVR.NS": "HUL",
    "BAJFINANCE.NS": "Bajaj Finance",
    "MARUTI.NS": "Maruti Suzuki",
    "SUNPHARMA.NS": "Sun Pharma",
    "AXISBANK.NS": "Axis Bank",
    "KOTAKBANK.NS": "Kotak Bank",
    "HCLTECH.NS": "HCL Tech",
    "TITAN.NS": "Titan",
}

# RSS feeds: (source name, url, default section, region)
#   default section is used when keyword matching finds nothing.
#   region "global" feeds always land in Global Plot Twists.
FEEDS = [
    ("Economic Times", "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms", "markets", "india"),
    ("Economic Times", "https://economictimes.indiatimes.com/news/company/rssfeeds/2143429.cms", "corporate", "india"),
    ("Economic Times", "https://economictimes.indiatimes.com/news/economy/rssfeeds/1373380680.cms", "global", "india"),
    ("Mint", "https://www.livemint.com/rss/markets", "markets", "india"),
    ("Mint", "https://www.livemint.com/rss/companies", "corporate", "india"),
    ("Mint", "https://www.livemint.com/rss/economy", "global", "india"),
    ("Business Standard", "https://www.business-standard.com/rss/markets-106.rss", "markets", "india"),
    ("Business Standard", "https://www.business-standard.com/rss/companies-101.rss", "corporate", "india"),
    ("Business Standard", "https://www.business-standard.com/rss/economy-102.rss", "global", "india"),
    ("CNBC", "https://www.cnbc.com/id/100727362/device/rss/rss.html", "global", "global"),
    ("CNBC", "https://www.cnbc.com/id/20910258/device/rss/rss.html", "global", "global"),
    ("Yahoo Finance", "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%5EGSPC,%5EDJI,%5EIXIC,BZ=F,GC=F&region=US&lang=en-US", "global", "global"),
    ("BBC Business", "https://feeds.bbci.co.uk/news/business/rss.xml", "global", "global"),
]

WINDOW_HOURS = 30          # how far back "today's news" reaches
MIN_PER_SECTION = 3        # top up with older stories below this, so Mondays never look empty
MAX_PER_SECTION = 5        # 1 lead + 3 x 5 = 16 stories go to the AI rewrite
MAX_PER_SOURCE = 3         # per section, so one publisher cannot hog it
MAX_RADAR = 8
MAX_ENTRIES_PER_FEED = 30
SUMMARY_CHARS = 260

# Free-tier Gemini Flash models, tried in order. Override with env GEMINI_MODEL.
GEMINI_MODELS = ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

OUTPUT_FILE = Path(__file__).resolve().parent / "index.html"
IST = timezone(timedelta(hours=5, minutes=30), "IST")
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Section ids, titles and one-line descriptions (shown on the page)
SECTIONS = [
    ("markets", "Dalal Street Vibe Check", "Indices, sector moves, FII/DII flows, IPOs and SEBI."),
    ("corporate", "Boardroom Tea & Big Moves", "Deals, leadership changes, launches, capex and earnings."),
    ("global", "Global Plot Twists", "Fed, RBI, rates, inflation, crude, the rupee and geopolitics."),
]

# Keywords that pull a story into a section (title hits count double)
SECTION_KEYWORDS = {
    "markets": [
        "nifty", "sensex", "dalal street", "stock market", "stocks", "shares", "rally", "selloff",
        "sell-off", "fii", "fiis", "dii", "diis", "fpi", "fpis", "ipo", "ipos", "sebi", "midcap",
        "smallcap", "bank nifty", "nse", "bse", "listing", "gmp", "market cap", "mutual fund",
        "bulls", "bears", "52-week", "f&o", "block deal", "bulk deal", "sectoral", "market wrap",
        "closing bell", "investors",
    ],
    "corporate": [
        "ceo", "cfo", "chairman", "board", "appoints", "appointed", "resigns", "steps down",
        "acquire", "acquires", "acquisition", "merger", "demerger", "stake", "buyout",
        "launch", "launches", "capex", "expansion", "q1", "q2", "q3", "q4", "quarterly",
        "results", "earnings", "net profit", "revenue", "order win", "fundraise", "funding",
        "layoffs", "subsidiary", "joint venture", "partnership", "managing director",
    ],
    "global": [
        "fed", "federal reserve", "powell", "rbi", "repo rate", "interest rate", "interest rates",
        "rate cut", "rate hike", "inflation", "cpi", "wpi", "gdp", "crude", "brent", "oil prices",
        "opec", "rupee", "dollar", "treasury", "yields", "tariff", "tariffs", "trade deal",
        "wall street", "china", "recession", "ecb", "geopolitical",
        "war", "sanctions", "imf", "world bank", "fiscal deficit", "monetary policy", "bond",
        "bonds", "exports", "imports", "bilateral", "trade", "free trade", "global", "trump",
        "europe", "japan", "oil",
    ],
}
INDIA_WORDS = ["india", "indian", "rupee", "rbi", "nifty", "sensex", "sebi", "dalal street"]
# Listicles, stock tips and promos get pushed down the page
LOW_VALUE_WORDS = [
    "stocks to buy", "stock to buy", "to buy now", "to watch", "recommends", "stock picks",
    "multibagger", "should you", "target price", "advertorial", "sponsored", "horoscope",
    "crypto", "bitcoin", "etf", "etfs", "dividend", "dividends", "your portfolio", "retire",
    "social security", "millionaire", "here's what", "here are",
]
# A title mentioning any of these is a world-markets story, whichever feed it came from
GLOBAL_ANCHORS = [
    "wall street", "fed", "federal reserve", "powell", "treasury", "opec", "brent", "crude",
    "tariff", "tariffs", "china", "trump", "ecb", "us economy",
]
GLOBAL_WORLD_SLOTS = 2     # places kept in Global Plot Twists for non-Indian outlets
BIG_STORY_WORDS = [
    "nifty", "sensex", "rbi", "record", "crash", "plunge", "surge", "merger", "acquisition",
    "budget", "gdp", "inflation", "results", "ipo", "sebi", "rate cut", "rate hike",
]


def log(msg: str) -> None:
    print(msg, flush=True)


# ════════════════════════════════════════════════════════════════════════════
#  2. MARKET DATA (yfinance) - every call is wrapped; missing data shows "N/A"
# ════════════════════════════════════════════════════════════════════════════

def _quote_from_closes(closes):
    """(last price, % change vs previous close) from a series of daily closes."""
    values = [float(v) for v in list(closes) if v == v]  # v == v drops NaN
    if not values:
        return None
    last = values[-1]
    if len(values) < 2 or values[-2] == 0:
        return (last, None)
    return (last, (last - values[-2]) / values[-2] * 100.0)


def fetch_quotes(symbols: list[str]) -> dict:
    """Return {symbol: (price, pct_change)}. Symbols with no data are simply absent."""
    quotes: dict = {}
    if yf is None:
        log("  yfinance unavailable - market data will show N/A")
        return quotes

    # One batched request for everything (kind to Yahoo's rate limits)...
    try:
        data = yf.download(
            symbols, period="10d", interval="1d", group_by="ticker",
            auto_adjust=False, progress=False, threads=True,
        )
        for sym in symbols:
            try:
                quote = _quote_from_closes(data[sym]["Close"].dropna())
                if quote:
                    quotes[sym] = quote
            except Exception:
                pass
    except Exception as exc:
        log(f"  batch download failed: {exc}")

    # ...then retry the stragglers one by one. Give up after 3 misses in a row.
    misses = 0
    for sym in symbols:
        if sym in quotes or misses >= 3:
            continue
        try:
            hist = yf.Ticker(sym).history(period="10d", interval="1d")
            quote = _quote_from_closes(hist["Close"].dropna())
            if quote:
                quotes[sym] = quote
                misses = 0
            else:
                misses += 1
        except Exception as exc:
            misses += 1
            log(f"  {sym}: {exc}")
    return quotes


def market_mood(pct) -> tuple[str, str]:
    """(badge text, css class) from Nifty 50's daily % change."""
    if pct is None:
        return ("Mood check unavailable, the data is ghosting us", "flat")
    if pct > 0.7:
        return ("Nifty is cooking today 🔥", "up")
    if pct >= 0:
        return ("Green vibes, chill session", "up")
    if pct >= -0.7:
        return ("Slight dip, nothing wild", "down")
    return ("Market's taking an L today 📉", "down")


def top_movers(quotes: dict) -> tuple[list, list]:
    """Top 3 gainers and top 3 losers as [(name, pct), ...]."""
    rows = [(STOCKS[s], quotes[s][1]) for s in STOCKS if s in quotes and quotes[s][1] is not None]
    if len(rows) < 2:
        return [], []
    rows.sort(key=lambda r: r[1], reverse=True)
    return rows[:3], rows[::-1][:3]


# ════════════════════════════════════════════════════════════════════════════
#  3. NEWS (RSS) - fetch, clean, de-duplicate, categorise
# ════════════════════════════════════════════════════════════════════════════

@dataclass
class Article:
    title: str
    link: str
    summary: str
    source: str
    published: datetime | None
    hint: str                 # default section from the feed
    region: str               # "india" or "global"
    section: str = ""
    score: float = 0.0        # keyword score in its section
    coverage: int = 1         # how many outlets carried the same story
    why: str = ""             # "Why care:" line (AI only)
    watch: list = field(default_factory=list)
    tokens: set = field(default_factory=set)
    norm: str = ""


STOPWORDS = set(
    "a an the of to in on for and or as at by from with is are was were be been its it this "
    "that after over amid says say said new will may up down vs how why what".split()
)


def clean_text(raw) -> str:
    """Strip HTML, images and messy spacing from an RSS field."""
    if not raw:
        return ""
    soup = BeautifulSoup(str(raw), "html.parser")
    for tag in soup(["img", "script", "style", "figure", "iframe", "video"]):
        tag.decompose()
    text = html.unescape(soup.get_text(" "))
    text = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", text)  # zero-width junk some feeds add
    return re.sub(r"\s+", " ", text).strip()


def shorten(text: str, limit: int = SUMMARY_CHARS) -> str:
    """Trim to ~2-3 lines, ending on a sentence where possible."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    stop = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    if stop > limit * 0.5:
        return cut[: stop + 1]
    return cut[: cut.rfind(" ")].rstrip(",;:- ") + "…"


def fetch_feed(source: str, url: str, hint: str, region: str, now: datetime) -> list[Article]:
    """Download and parse one feed. Any failure returns [] - never raises."""
    try:
        resp = requests.get(
            url, timeout=20,
            headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/xml, text/xml, */*"},
        )
        resp.raise_for_status()
        parsed = feedparser.parse(resp.content)
    except Exception as exc:
        log(f"  SKIPPED {source:<18} {url}  ({exc.__class__.__name__}: {str(exc)[:80]})")
        return []

    articles = []
    for entry in parsed.entries[:MAX_ENTRIES_PER_FEED]:
        try:
            title = clean_text(entry.get("title"))
            link = (entry.get("link") or "").strip()
            if not title or not link.startswith(("http://", "https://")):
                continue
            summary = clean_text(entry.get("summary") or entry.get("description"))
            if summary.lower().startswith(title.lower()):
                summary = summary[len(title):].lstrip(" .:-")
            stamp = entry.get("published_parsed") or entry.get("updated_parsed")
            published = datetime(*stamp[:6], tzinfo=timezone.utc) if stamp else None
            if published and published > now:
                published = now
            art = Article(title, link, shorten(summary), source, published, hint, region)
            art.norm = re.sub(r"[^a-z0-9 ]+", " ", title.lower())
            art.tokens = {w for w in art.norm.split() if w not in STOPWORDS and len(w) > 1}
            articles.append(art)
        except Exception:
            continue
    log(f"  ok      {source:<18} {len(articles):>3} stories  {url}")
    return articles


def same_story(a: Article, b: Article) -> bool:
    """Title similarity: word overlap first (fast), fuzzy match for the in-betweens."""
    if a.tokens and b.tokens:
        overlap = len(a.tokens & b.tokens) / len(a.tokens | b.tokens)
        if overlap >= 0.6:
            return True
        if overlap < 0.25:
            return False
    return SequenceMatcher(None, a.norm, b.norm).ratio() >= 0.75


def dedupe(articles: list[Article]) -> list[Article]:
    """Keep the newest copy of each story; remember how many outlets ran it."""
    floor = datetime.min.replace(tzinfo=timezone.utc)
    articles.sort(key=lambda a: a.published or floor, reverse=True)
    unique: list[Article] = []
    for art in articles:
        twin = next((u for u in unique if same_story(art, u)), None)
        if twin:
            if art.source != twin.source:
                twin.coverage += 1
            if not twin.summary and art.summary:
                twin.summary = art.summary
        else:
            unique.append(art)
    return unique


def _pattern(words: list[str]) -> re.Pattern:
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(re.escape(w) for w in words) + r")(?![a-z0-9])")


KEYWORD_PATTERNS = {sec: _pattern(words) for sec, words in SECTION_KEYWORDS.items()}
INDIA_PATTERN = _pattern(INDIA_WORDS)
BIG_PATTERN = _pattern(BIG_STORY_WORDS)
LOW_VALUE_PATTERN = _pattern(LOW_VALUE_WORDS)
ANCHOR_PATTERN = _pattern(GLOBAL_ANCHORS)


def keyword_score(art: Article, section: str) -> float:
    pat = KEYWORD_PATTERNS[section]
    return 2 * len(set(pat.findall(art.title.lower()))) + len(set(pat.findall(art.summary.lower())))


def categorise(art: Article) -> None:
    """Keyword matching with fallbacks: best-scoring section, else the feed's own section."""
    scores = {sec: keyword_score(art, sec) for sec in SECTION_KEYWORDS}
    if art.region == "global" or ANCHOR_PATTERN.search(art.title.lower()):
        art.section = "global"
    else:
        best = max(scores, key=lambda s: (scores[s], s == art.hint))
        art.section = best if scores[best] > 0 else art.hint
    art.score = scores[art.section]


def rank(art: Article, now: datetime) -> float:
    """Higher = more prominent: keyword relevance + multi-outlet coverage + freshness."""
    age_h = (now - art.published).total_seconds() / 3600 if art.published else WINDOW_HOURS
    freshness = max(0.0, 1 - age_h / WINDOW_HOURS) * 3
    text = f"{art.title} {art.summary}".lower()
    india_bonus = 2 if art.section == "global" and INDIA_PATTERN.search(text) else 0
    penalty = 4 if LOW_VALUE_PATTERN.search(text) else 0
    return min(art.score, 8) * 0.6 + (art.coverage - 1) * 2 + freshness + india_bonus - penalty


def pick_stories(articles: list[Article], now: datetime):
    """Choose the lead story and fill each section. Returns (lead, {section: [articles]})."""
    cutoff = now - timedelta(hours=WINDOW_HOURS)
    fresh = [a for a in articles if a.published and a.published >= cutoff]

    # The Main Character: biggest fresh Indian story (falls back to anything we have)
    pool = [a for a in fresh if a.region == "india"] or fresh or articles
    lead = None
    if pool:
        def lead_score(a):
            big = len(set(BIG_PATTERN.findall(a.title.lower())))
            return rank(a, now) + big * 1.5 + (1 if a.summary else -2)
        lead = max(pool, key=lead_score)

    floor = datetime.min.replace(tzinfo=timezone.utc)
    sections = {}
    for sec, _, _ in SECTIONS:
        ranked = sorted((a for a in fresh if a.section == sec and a is not lead),
                        key=lambda a: rank(a, now), reverse=True)
        chosen, per_source = [], {}
        if sec == "global":  # macro stories from world outlets get first dibs on a few slots
            chosen = [a for a in ranked if a.region == "global" and a.score >= 2
                      and not LOW_VALUE_PATTERN.search(a.title.lower())][:GLOBAL_WORLD_SLOTS]
            for art in chosen:
                per_source[art.source] = per_source.get(art.source, 0) + 1
        for art in ranked:
            if len(chosen) >= MAX_PER_SECTION:
                break
            if art in chosen or per_source.get(art.source, 0) >= MAX_PER_SOURCE:
                continue
            chosen.append(art)
            per_source[art.source] = per_source.get(art.source, 0) + 1
        chosen.sort(key=lambda a: rank(a, now), reverse=True)
        if len(chosen) < MIN_PER_SECTION:  # quiet day / weekend: top up with the latest available
            older = sorted((a for a in articles if a.section == sec and a is not lead and a not in chosen),
                           key=lambda a: a.published or floor, reverse=True)
            chosen += older[: MIN_PER_SECTION - len(chosen)]
        sections[sec] = chosen
    return lead, sections


def find_radar(articles: list[Article], now: datetime) -> list[Article]:
    """Fresh stories that mention anything on the WATCHLIST."""
    cutoff = now - timedelta(hours=WINDOW_HOURS)
    patterns = [(w, re.compile(r"(?<![A-Za-z0-9])" + re.escape(w) + r"(?![A-Za-z0-9])", re.I)) for w in WATCHLIST]
    hits = []
    for art in articles:  # already newest-first
        if not art.published or art.published < cutoff:
            continue
        text = f"{art.title} {art.summary}"
        art.watch = [w for w, pat in patterns if pat.search(text)]
        if art.watch:
            hits.append(art)
    return hits[:MAX_RADAR]


# ════════════════════════════════════════════════════════════════════════════
#  4. OPTIONAL AI REWRITE (free Gemini) - one batched call, safe fallback
# ════════════════════════════════════════════════════════════════════════════

AI_PROMPT = f'You are the editor of "{PAPER_NAME}", a daily Indian finance newsletter.\n' + """\
Voice: smart, witty, lightly Gen-Z - Morning Brew meets Finshots. Light natural slang is fine
("cooking", "big W", "taking an L", "plot twist", "priced in", "lowkey", "the tea") but use it
sparingly: at most one slang phrase per story, many stories need none. No emojis, no hashtags,
no cringe. Strictly English.

Rewrite each story below. Rules:
- headline: punchier than the original, max 90 characters, still accurate.
- summary: exactly 2 crisp sentences, max 45 words total.
- why: one sentence on why an Indian investor should care, max 22 words. Do not start with "Why care".
- Use ONLY facts and numbers present in the input. Never invent figures, names or quotes.
- Not investment advice: no buy/sell calls.

Return ONLY a JSON array, no markdown, one object per story, in this exact shape:
[{"id": 1, "headline": "...", "summary": "...", "why": "..."}]

STORIES:
"""


def _parse_json_array(text: str) -> list:
    """Tolerant parser: handles ```json fences and stray text around the array."""
    text = text.strip()
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end <= start:
        raise ValueError("no JSON array in AI response")
    data = json.loads(text[start: end + 1])
    if not isinstance(data, list):
        raise ValueError("AI response is not a list")
    return data


def _tidy(value, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).replace("*", "").strip().strip('"')
    return text if len(text) <= limit else ""


def ai_rewrite(stories: list[Article]) -> bool:
    """Rewrite headlines/summaries in place. Returns True if the AI version was applied."""
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        log("  no GEMINI_API_KEY - using original RSS headlines and summaries")
        return False
    if not stories:
        return False

    listing = "\n".join(
        f'{i}. [{a.source}] {a.title}\n   {a.summary or "(no summary provided)"}'
        for i, a in enumerate(stories, 1)
    )
    body = {"contents": [{"parts": [{"text": AI_PROMPT + listing}]}]}
    models = [os.getenv("GEMINI_MODEL", "").strip()] if os.getenv("GEMINI_MODEL", "").strip() else GEMINI_MODELS

    for model in models:
        for attempt in (1, 2):
            try:
                resp = requests.post(
                    GEMINI_URL.format(model=model), json=body, timeout=120,
                    headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                )
                if resp.status_code == 429 and attempt == 1:  # rate limited: wait once, retry
                    log(f"  {model}: rate limited, retrying in 30s")
                    time.sleep(30)
                    continue
                if resp.status_code != 200:
                    log(f"  {model}: HTTP {resp.status_code} {resp.text[:160]!r}")
                    break
                parts = resp.json()["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                rewrites = {}
                for item in _parse_json_array(text):
                    headline = _tidy(item.get("headline"), 140)
                    summary = _tidy(item.get("summary"), 420)
                    if len(headline) >= 12 and len(summary) >= 30:
                        rewrites[int(item["id"])] = (headline, summary, _tidy(item.get("why"), 220))
                if len(rewrites) < len(stories) / 2:
                    log(f"  {model}: only {len(rewrites)}/{len(stories)} usable rewrites - skipping")
                    break
                for i, art in enumerate(stories, 1):  # apply only once the whole batch checks out
                    if i in rewrites:
                        art.title, art.summary, why = rewrites[i]
                        art.why = re.sub(r"^why care:?\s*", "", why, flags=re.I)
                log(f"  {model}: rewrote {len(rewrites)}/{len(stories)} stories")
                return True
            except Exception as exc:
                log(f"  {model}: {exc.__class__.__name__}: {str(exc)[:120]}")
                break
    log("  AI rewrite unavailable - falling back to original RSS text")
    return False


# ════════════════════════════════════════════════════════════════════════════
#  5. HTML - small render helpers, then one page template
# ════════════════════════════════════════════════════════════════════════════

def esc(text) -> str:
    return html.escape(str(text or ""), quote=True)


def fmt_price(value, prefix: str = "") -> str:
    return "N/A" if value is None else f"{prefix}{value:,.2f}"


def fmt_pct(pct) -> str:
    return "N/A" if pct is None else f"{pct:+.2f}%"


def trend(pct) -> str:
    return "flat" if pct is None else ("up" if pct >= 0 else "down")


def rel_time(published: datetime | None, now: datetime) -> str:
    """'2h ago' style stamp (the page's JS keeps it fresh after load)."""
    if not published:
        return ""
    secs = max(0, int((now - published).total_seconds()))
    if secs < 90:
        label = "just now"
    elif secs < 3600:
        label = f"{secs // 60}m ago"
    elif secs < 48 * 3600:
        label = f"{secs // 3600}h ago"
    else:
        label = f"{secs // 86400}d ago"
    return (f'<time class="when" datetime="{published.isoformat()}" '
            f'data-ts="{int(published.timestamp())}">{label}</time>')


def render_ticker(quotes: dict) -> str:
    items = []
    for label, sym, prefix in MARKET_TICKERS:
        price, pct = quotes.get(sym, (None, None))
        arrow = {"up": "▲", "down": "▼", "flat": ""}[trend(pct)]
        items.append(
            f'<span class="tick"><b>{esc(label)}</b> {esc(fmt_price(price, prefix))} '
            f'<i class="{trend(pct)}">{arrow} {esc(fmt_pct(pct))}</i></span>'
        )
    group = "".join(items)
    return (f'<div class="ticker" role="region" aria-label="Market ticker"><div class="ticker-track">'
            f'<div class="ticker-group">{group}</div>'
            f'<div class="ticker-group" aria-hidden="true">{group}</div></div></div>')


def render_meta(art: Article, now: datetime) -> str:
    return f'<div class="meta"><span class="pill">{esc(art.source)}</span>{rel_time(art.published, now)}</div>'


def render_why(art: Article) -> str:
    return f'<p class="why"><b>Why care:</b> {esc(art.why)}</p>' if art.why else ""


def render_hero(lead: Article | None, now: datetime) -> str:
    if not lead:
        return ('<section id="lead" class="hero"><p class="hero-tag">The Main Character</p>'
                '<h2>No lead story could be fetched this edition.</h2>'
                '<p class="summary">The news feeds did not respond. The next scheduled run will try again.</p></section>')
    summary = f'<p class="summary">{esc(lead.summary)}</p>' if lead.summary else ""
    solo = "" if (lead.summary or lead.why) else " solo"   # headline-only: single column
    return f"""<section id="lead" class="hero">
  <p class="hero-tag">The Main Character</p>
  <div class="hero-body{solo}">
    <div class="hero-head">
      <h2><a href="{esc(lead.link)}" target="_blank" rel="noopener noreferrer">{esc(lead.title)}</a></h2>
      {render_meta(lead, now)}
    </div>
    <div class="hero-text">
      {summary}
      {render_why(lead)}
      <a class="read" href="{esc(lead.link)}" target="_blank" rel="noopener noreferrer">Read the full story</a>
    </div>
  </div>
</section>"""


def render_card(art: Article, now: datetime, span: str = "") -> str:
    summary = f'<p class="summary">{esc(art.summary)}</p>' if art.summary else ""
    return f"""<article class="card {span}">
  {render_meta(art, now)}
  <h3><a href="{esc(art.link)}" target="_blank" rel="noopener noreferrer">{esc(art.title)}</a></h3>
  {summary}
  {render_why(art)}
</article>"""


def render_section(sec_id: str, title: str, blurb: str, stories: list[Article], now: datetime) -> str:
    if not stories:
        cards = '<p class="empty">Nothing landed here this edition. Check back after the next run.</p>'
    else:
        # Bento layout on a 3-column grid: first card is double-width, last card fills any gap.
        n, parts = len(stories), []
        gap = (n + 1) % 3
        for i, art in enumerate(stories):
            span = ""
            if n == 1:
                span = "span-3"
            elif i == 0:
                span = "span-2 feature"
            elif i == n - 1 and gap == 1:
                span = "span-3"
            elif i == n - 1 and gap == 2:
                span = "span-2"
            parts.append(render_card(art, now, span))
        cards = "\n".join(parts)
    return f"""<section id="{sec_id}" class="sec">
  <header class="sec-head"><h2>{esc(title)}</h2><p>{esc(blurb)}</p></header>
  <div class="cards">{cards}</div>
</section>"""


def render_movers(gainers: list, losers: list) -> str:
    def rows(items):
        return "".join(
            f'<li><span>{esc(name)}</span><span class="chip {trend(pct)}">{esc(fmt_pct(pct))}</span></li>'
            for name, pct in items
        )
    if not gainers:
        body = '<p class="empty">Stock prices could not be fetched this edition (N/A).</p>'
    else:
        body = (f'<div class="mv-cols"><div><h3>Winners</h3><ol>{rows(gainers)}</ol></div>'
                f'<div><h3>L\'s</h3><ol>{rows(losers)}</ol></div></div>')
    return f"""<section id="movers" class="panel movers">
  <h2>Today's Winners &amp; L's</h2>
  <p class="panel-note">Biggest daily moves among {len(STOCKS)} Nifty heavyweights, latest close vs the one before.</p>
  {body}
</section>"""


def render_radar(hits: list[Article], now: datetime) -> str:
    if not hits:
        body = '<p class="empty">All quiet on your watchlist today.</p>'
    else:
        rows = []
        for art in hits:
            tags = "".join(f'<span class="tag">{esc(w)}</span>' for w in art.watch)
            rows.append(
                f'<li><span class="tags">{tags}</span>'
                f'<a href="{esc(art.link)}" target="_blank" rel="noopener noreferrer">{esc(art.title)}</a>'
                f'{render_meta(art, now)}</li>'
            )
        body = f'<ul class="radar-list">{"".join(rows)}</ul>'
    return f"""<section id="radar" class="panel radar">
  <h2>My Radar 👀</h2>
  <p class="panel-note">Tracking: {esc(", ".join(WATCHLIST))}</p>
  {body}
</section>"""


CSS = """
:root{
  --paper:#FAF6EE; --ink:#111111; --card:#FFFDF8; --muted:#5A564E;
  --green:#00C853; --lime:#D4FF00; --red:#FF3B30; --shadow:#111111;
  --display:"Space Grotesk","Syne",system-ui,sans-serif;
  --head:"Playfair Display",Georgia,"Times New Roman",serif;
  --body:"Inter",system-ui,-apple-system,"Segoe UI",sans-serif;
}
[data-theme="dark"]{ --paper:#111111; --ink:#FAF6EE; --card:#1D1D1B; --muted:#B5B0A5; --shadow:#D4FF00; }
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--paper);color:var(--ink);font-family:var(--body);font-size:16px;line-height:1.55;-webkit-font-smoothing:antialiased}
a{color:inherit}
a:focus-visible,button:focus-visible{outline:3px solid var(--red);outline-offset:3px}
.wrap{max-width:1240px;margin:0 auto;padding:0 20px}

/* masthead */
.masthead{padding:18px 0 22px;border-bottom:6px solid var(--ink)}
.mast-top{display:flex;flex-wrap:wrap;align-items:center;gap:10px 14px;font-family:var(--display);font-size:.9rem;font-weight:500}
.mast-top .date{margin-right:auto}
.edition{background:var(--ink);color:var(--paper);padding:4px 12px;font-weight:700}
.btn{font:700 .88rem var(--display);color:var(--ink);background:var(--card);border:3px solid var(--ink);padding:7px 14px;cursor:pointer;box-shadow:3px 3px 0 var(--shadow)}
.btn:hover{transform:translate(-1px,-1px);box-shadow:4px 4px 0 var(--shadow)}
.btn:active{transform:translate(2px,2px);box-shadow:1px 1px 0 var(--shadow)}
.btn.share{background:var(--lime);color:#111}
.masthead h1{font-family:var(--head);font-weight:900;font-size:clamp(2.7rem,9.4vw,7.6rem);line-height:.94;letter-spacing:-.025em;margin:16px 0 10px;text-transform:uppercase}
.mast-bottom{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:baseline;gap:6px 20px;border-top:3px solid var(--ink);padding-top:10px}
.tagline{font-family:var(--head);font-style:italic;font-size:clamp(1.05rem,2.2vw,1.45rem);margin:0}
.updated{font-family:var(--display);font-size:.88rem;color:var(--muted)}
.mood{display:inline-block;margin-top:16px;font:700 1.02rem var(--display);padding:8px 18px;border:3px solid var(--ink);border-radius:999px;box-shadow:4px 4px 0 var(--shadow);color:#111}
.mood.up{background:var(--lime)} .mood.down{background:var(--red)} .mood.flat{background:var(--card);color:var(--ink)}

/* ticker */
.ticker{background:#111;color:#FAF6EE;overflow:hidden;border-bottom:3px solid var(--ink);font-family:var(--display);font-size:.93rem}
[data-theme="dark"] .ticker{background:#000;border-top:3px solid var(--ink)}
.ticker-track{display:flex;width:max-content;animation:slide 48s linear infinite}
.ticker:hover .ticker-track{animation-play-state:paused}
.ticker-group{display:flex}
.tick{padding:10px 22px;white-space:nowrap;border-right:1px solid #444}
.tick b{font-weight:700;margin-right:6px}
.tick i{font-style:normal;font-weight:700;margin-left:6px}
.tick .up{color:var(--green)} .tick .down{color:var(--red)} .tick .flat{color:#aaa}
@keyframes slide{to{transform:translateX(-50%)}}

/* sticky nav */
.nav{position:sticky;top:0;z-index:20;background:var(--paper);border-bottom:3px solid var(--ink)}
.nav .wrap{display:flex;gap:8px;overflow-x:auto;padding-top:10px;padding-bottom:10px;scrollbar-width:none}
.nav .wrap::-webkit-scrollbar{display:none}
.nav a{flex:none;font:700 .85rem var(--display);text-decoration:none;padding:6px 14px;border:2px solid var(--ink);border-radius:999px;background:var(--card)}
.nav a:hover{background:var(--ink);color:var(--paper)}

/* layout */
main{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:24px;padding-top:28px;padding-bottom:48px}
main>section{scroll-margin-top:72px}
.hero,.sec{grid-column:1/-1}
.radar{grid-column:span 2}

/* hero */
.hero{background:var(--lime);color:#111;border:4px solid var(--ink);box-shadow:8px 8px 0 var(--shadow);padding:26px 28px 30px}
.hero-tag{display:inline-block;margin:0 0 16px;background:#111;color:var(--lime);font:700 .95rem var(--display);padding:5px 14px}
.hero-body{display:grid;grid-template-columns:1.25fr 1fr;gap:20px 40px;align-items:start}
.hero-body.solo{grid-template-columns:1fr}
.hero h2{font-family:var(--head);font-weight:900;font-size:clamp(1.8rem,4.1vw,3.3rem);line-height:1.06;letter-spacing:-.015em;margin:0 0 16px}
.hero h2 a{text-decoration:none}
.hero h2 a:hover{text-decoration:underline;text-decoration-thickness:4px;text-underline-offset:5px}
.hero .summary{font-size:1.12rem;line-height:1.6;margin:0 0 14px}
.hero .why{background:#111;color:#FAF6EE;border:0;padding:12px 14px}
.hero .pill{border-color:#111;background:#FAF6EE;color:#111}
.hero .when{color:#333}
.read{display:inline-block;font:700 .95rem var(--display);border-bottom:3px solid #111;text-decoration:none;margin-top:4px}
.read:hover{background:#111;color:var(--lime)}

/* panels: movers + radar */
.panel{background:var(--card);border:3px solid var(--ink);box-shadow:6px 6px 0 var(--shadow);padding:20px 22px}
.panel h2{font:700 1.45rem var(--display);margin:0 0 4px;letter-spacing:-.01em}
.panel-note{color:var(--muted);font-size:.86rem;margin:0 0 14px}
.mv-cols{display:grid;grid-template-columns:1fr 1fr;gap:18px}
.mv-cols h3{font:700 .95rem var(--display);margin:0 0 8px;padding-bottom:6px;border-bottom:3px solid var(--ink)}
.mv-cols ol{list-style:none;margin:0;padding:0}
.mv-cols li{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:8px 0;border-bottom:1px dashed var(--muted);font-weight:600;font-size:.92rem;line-height:1.25}
.mv-cols li:last-child{border-bottom:0}
.chip{font:700 .85rem var(--display);padding:2px 8px;border:2px solid var(--ink);color:#111;white-space:nowrap}
.chip.up{background:var(--green)} .chip.down{background:var(--red)} .chip.flat{background:var(--card);color:var(--ink)}
.radar-list{list-style:none;margin:0;padding:0}
.radar-list li{display:grid;grid-template-columns:auto 1fr auto;gap:6px 12px;align-items:center;padding:10px 0;border-bottom:1px dashed var(--muted)}
.radar-list li:last-child{border-bottom:0}
.radar-list a{font-weight:600;text-decoration:none;line-height:1.35}
.radar-list a:hover{text-decoration:underline;text-decoration-thickness:2px}
.radar-list .meta{margin:0}
.tags{display:flex;flex-wrap:wrap;gap:4px}
.tag{font:700 .75rem var(--display);background:var(--lime);color:#111;border:2px solid var(--ink);padding:1px 7px;white-space:nowrap}

/* sections + cards */
.sec-head{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 18px;border-top:6px solid var(--ink);padding-top:12px;margin:8px 0 18px}
.sec-head h2{font:700 clamp(1.5rem,3vw,2.1rem) var(--display);letter-spacing:-.02em;margin:0}
.sec-head p{margin:0;color:var(--muted);font-size:.95rem}
.cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:24px}
.card{background:var(--card);border:3px solid var(--ink);box-shadow:6px 6px 0 var(--shadow);padding:18px 20px 20px;display:flex;flex-direction:column}
.card:hover{transform:translate(-2px,-2px);box-shadow:8px 8px 0 var(--shadow)}
.span-2{grid-column:span 2} .span-3{grid-column:1/-1}
.card h3{font-family:var(--head);font-weight:800;font-size:1.3rem;line-height:1.2;margin:10px 0 10px}
.card.feature h3,.card.span-3 h3{font-size:clamp(1.45rem,2.4vw,1.95rem);line-height:1.14}
.card h3 a{text-decoration:none}
.card h3 a:hover{text-decoration:underline;text-decoration-thickness:3px;text-underline-offset:4px}
.summary{margin:0 0 12px;max-width:70ch}
.why{margin:auto 0 0;padding:9px 12px;border-left:6px solid var(--green);background:rgba(0,200,83,.12);font-size:.93rem;max-width:70ch}
.meta{display:flex;align-items:center;gap:10px;font-family:var(--display);font-size:.8rem}
.pill{font-weight:700;border:2px solid var(--ink);border-radius:999px;padding:1px 10px;background:var(--paper);white-space:nowrap}
.when{color:var(--muted);white-space:nowrap}
.empty{font-family:var(--display);font-weight:500;padding:14px 16px;border:3px dashed var(--ink);margin:0}
.cards .empty{grid-column:1/-1}

footer{border-top:6px solid var(--ink);padding:20px 0 40px;color:var(--muted);font-size:.86rem}
footer p{margin:0 0 6px;max-width:80ch}
.toast{position:fixed;left:50%;bottom:26px;transform:translate(-50%,16px);opacity:0;visibility:hidden;background:var(--ink);color:var(--paper);font:700 .95rem var(--display);padding:10px 20px;border:3px solid var(--lime);transition:transform .2s,opacity .2s;z-index:50}
.toast.show{transform:translate(-50%,0);opacity:1;visibility:visible}

@media (max-width:1000px){
  main,.cards{grid-template-columns:repeat(2,minmax(0,1fr))}
  .radar,.movers,.span-2,.span-3{grid-column:1/-1}
  .hero-body{grid-template-columns:1fr}
}
@media (max-width:640px){
  .wrap{padding:0 14px}
  main,.cards{grid-template-columns:1fr;gap:18px}
  .hero{padding:20px 18px 24px;box-shadow:5px 5px 0 var(--shadow)}
  .card,.panel{box-shadow:4px 4px 0 var(--shadow)}
  .mast-top .date{flex-basis:100%}
  .radar-list li{grid-template-columns:1fr}
}
@media (prefers-reduced-motion:reduce){
  html{scroll-behavior:auto}
  .ticker{overflow-x:auto}
  .ticker-track{animation:none}
  .ticker-group[aria-hidden]{display:none}
  .card:hover,.btn:hover{transform:none}
  .toast{transition:none}
}
"""

# Runs before first paint so the saved theme never flashes
THEME_BOOT_JS = """(function(){try{var t=localStorage.getItem('aheadTheme');
if(!t&&window.matchMedia&&matchMedia('(prefers-color-scheme: dark)').matches)t='dark';
if(t)document.documentElement.setAttribute('data-theme',t);}catch(e){}})();"""

PAGE_JS = """(function(){
  var root=document.documentElement, themeBtn=document.getElementById('themeBtn');
  function label(){var dark=root.getAttribute('data-theme')==='dark';
    themeBtn.textContent=dark?'Light mode':'Dark mode';themeBtn.setAttribute('aria-pressed',dark);}
  themeBtn.addEventListener('click',function(){
    var next=root.getAttribute('data-theme')==='dark'?'light':'dark';
    root.setAttribute('data-theme',next);
    try{localStorage.setItem('aheadTheme',next);}catch(e){}
    label();});
  label();

  var toast=document.getElementById('toast'), timer;
  function say(msg){toast.textContent=msg;toast.classList.add('show');
    clearTimeout(timer);timer=setTimeout(function(){toast.classList.remove('show');},2200);}
  function copyLink(){
    var url=location.href;
    function legacy(){var ta=document.createElement('textarea');ta.value=url;ta.style.position='fixed';ta.style.opacity='0';
      document.body.appendChild(ta);ta.select();
      try{document.execCommand('copy');say('Link copied!');}catch(e){window.prompt('Copy this link:',url);}
      document.body.removeChild(ta);}
    if(navigator.clipboard&&window.isSecureContext){navigator.clipboard.writeText(url).then(function(){say('Link copied!');},legacy);}
    else legacy();}
  var isMobile=/Android|iPhone|iPad|iPod/i.test(navigator.userAgent)||(navigator.maxTouchPoints>1&&/Mac/.test(navigator.platform));
  document.getElementById('shareBtn').addEventListener('click',function(){
    if(isMobile&&navigator.share){
      var d=document.querySelector('meta[name="description"]');
      navigator.share({title:document.title,text:d?d.content:'',url:location.href})
        .catch(function(err){if(!err||err.name!=='AbortError')copyLink();});
    }else copyLink();});

  function ago(ts){var s=Math.max(0,Math.floor(Date.now()/1000-ts));
    if(s<90)return 'just now';if(s<3600)return Math.floor(s/60)+'m ago';
    if(s<172800)return Math.floor(s/3600)+'h ago';return Math.floor(s/86400)+'d ago';}
  document.querySelectorAll('time[data-ts]').forEach(function(el){el.textContent=ago(+el.getAttribute('data-ts'));});
})();"""

FAVICON = ("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E"
           "%3Crect width='64' height='64' fill='%23111'/%3E%3Ctext x='32' y='47' font-size='44' "
           "font-family='Georgia,serif' font-weight='700' text-anchor='middle' fill='%23D4FF00'%3EA%3C/text%3E%3C/svg%3E")


def site_url() -> str:
    """Public URL for og:url. Set SITE_URL yourself, or it is derived on GitHub Actions."""
    url = os.getenv("SITE_URL", "").strip()
    repo = os.getenv("GITHUB_REPOSITORY", "")
    if not url and "/" in repo:
        owner, name = repo.split("/", 1)
        url = f"https://{owner.lower()}.github.io/" + ("" if name.lower() == f"{owner.lower()}.github.io" else f"{name}/")
    return url


def build_html(now, quotes, lead, sections, radar, ai_used) -> str:
    now_ist = now.astimezone(IST)
    date_str = f"{now_ist:%A}, {now_ist.day} {now_ist:%B %Y}"
    edition = "AM Edition" if now_ist.hour < 12 else "PM Closing Edition"
    updated = f"{now_ist:%I:%M %p} IST"
    nifty_pct = quotes.get(NIFTY_SYMBOL, (None, None))[1]
    mood_text, mood_class = market_mood(nifty_pct)
    gainers, losers = top_movers(quotes)

    og_title = f"{PAPER_NAME} | {date_str} | {edition}"
    og_desc = f"{mood_text}. " + (f"Top story: {lead.title}" if lead else TAGLINE)

    # Size the masthead so the name fills the page width on one line, whatever its length
    letters, spaces = len(PAPER_NAME.replace(" ", "")), PAPER_NAME.count(" ")
    name_em = max(1.0, 0.66 * letters + 0.28 * spaces)          # approx. width in em, uppercase Playfair 900
    title_size = f"clamp(2.2rem,{86 / name_em:.1f}vw,{min(9.5, 1150 / name_em / 16):.1f}rem)"
    url = site_url()
    og_url = f'<meta property="og:url" content="{esc(url)}">\n<link rel="canonical" href="{esc(url)}">' if url else ""

    nav = "".join(f'<a href="#{sid}">{esc(label)}</a>' for sid, label in
                  [("lead", "The Main Character"), ("movers", "Top Movers"), ("radar", "My Radar")]
                  + [(sid, title) for sid, title, _ in SECTIONS])
    section_html = "\n".join(render_section(sid, title, blurb, sections.get(sid, []), now)
                             for sid, title, blurb in SECTIONS)
    voice = "Summaries rewritten by Gemini from the publishers' RSS text." if ai_used \
        else "Headlines and summaries are the publishers' own RSS text."
    sources = ", ".join(dict.fromkeys(name for name, *_ in FEEDS))

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(og_title)}</title>
<meta name="description" content="{esc(og_desc)}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{esc(PAPER_NAME)}">
<meta property="og:title" content="{esc(og_title)}">
<meta property="og:description" content="{esc(og_desc)}">
{og_url}
<meta name="twitter:card" content="summary">
<meta name="twitter:title" content="{esc(og_title)}">
<meta name="twitter:description" content="{esc(og_desc)}">
<meta name="theme-color" content="#FAF6EE">
<link rel="icon" href="{FAVICON}">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Playfair+Display:ital,wght@0,800;0,900;1,500&family=Space+Grotesk:wght@500;700&display=swap" rel="stylesheet">
<script>{THEME_BOOT_JS}</script>
<style>{CSS}</style>
</head>
<body>
<header class="masthead"><div class="wrap">
  <div class="mast-top">
    <span class="date">{esc(date_str)}</span>
    <span class="edition">{esc(edition)}</span>
    <button class="btn" id="themeBtn" type="button" aria-pressed="false">Dark mode</button>
    <button class="btn share" id="shareBtn" type="button">Share this drop</button>
  </div>
  <h1 style="font-size:{title_size}">{esc(PAPER_NAME)}</h1>
  <div class="mast-bottom">
    <p class="tagline">{esc(TAGLINE)}</p>
    <span class="updated">Last updated: {esc(updated)}</span>
  </div>
  <div class="mood {mood_class}">{esc(mood_text)}</div>
</div></header>
{render_ticker(quotes)}
<nav class="nav" aria-label="Sections"><div class="wrap">{nav}</div></nav>
<main class="wrap">
{render_hero(lead, now)}
{render_movers(gainers, losers)}
{render_radar(radar, now)}
{section_html}
</main>
<footer><div class="wrap">
  <p>Built automatically from public RSS feeds ({esc(sources)}) and Yahoo Finance prices. {voice}</p>
  <p>Prices can be delayed and are shown as latest close vs previous close. Nothing here is investment advice.</p>
</div></footer>
<div class="toast" id="toast" role="status" aria-live="polite"></div>
<script>{PAGE_JS}</script>
</body>
</html>
"""


# ════════════════════════════════════════════════════════════════════════════
#  6. MAIN
# ════════════════════════════════════════════════════════════════════════════

def main() -> int:
    now = datetime.now(timezone.utc)
    log(f"Building {PAPER_NAME} - {now.astimezone(IST):%d %b %Y %I:%M %p} IST")

    log("\n[1/4] Market data")
    symbols = [sym for _, sym, _ in MARKET_TICKERS] + list(STOCKS)
    quotes = fetch_quotes(symbols)
    log(f"  got {len(quotes)}/{len(symbols)} quotes")

    log("\n[2/4] News feeds")
    articles: list[Article] = []
    for source, url, hint, region in FEEDS:
        articles += fetch_feed(source, url, hint, region, now)
    articles = dedupe(articles)
    for art in articles:
        categorise(art)
    log(f"  {len(articles)} unique stories after de-duplication")

    if not articles and not quotes and OUTPUT_FILE.exists():
        log("\nNothing could be fetched at all - keeping the previous edition untouched.")
        return 0

    log("\n[3/4] Picking stories")
    lead, sections = pick_stories(articles, now)
    radar = find_radar(articles, now)
    for sec, _, _ in SECTIONS:
        log(f"  {sec:<10} {len(sections[sec])} stories")
    log(f"  radar      {len(radar)} matches")

    log("\n[4/4] AI rewrite")
    chosen = ([lead] if lead else []) + [a for sec, _, _ in SECTIONS for a in sections[sec]]
    ai_used = ai_rewrite(chosen)

    OUTPUT_FILE.write_text(build_html(now, quotes, lead, sections, radar, ai_used), encoding="utf-8")
    log(f"\nWrote {OUTPUT_FILE.name} ({OUTPUT_FILE.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
