#!/usr/bin/env python3
"""Draw the profile README's cards from GitHub's own totals. Standard library only.

Private work counts, but only as totals: the queries never ask for a repo's name, so none can
reach the images or this public repo's workflow logs.

Usage: GITHUB_TOKEN=... python3 .github/scripts/profile_cards.py
"""

import json
import logging
import os
import sys
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from html import escape
from pathlib import Path
from typing import Any

logger = logging.getLogger("profile_cards")

LOGIN = "j1d2"
API_URL = "https://api.github.com/graphql"
ASSETS = Path(__file__).resolve().parents[2] / "assets"
#: Stored output makes notebooks look far bigger than the code in them.
SKIPPED_LANGUAGES = frozenset({"Jupyter Notebook"})
RECENT_DAYS = 90
HALF, FULL, HEIGHT = 420, 860, 200

BG, EDGE, GRID = "#0f172a", "#334155", "#1e293b"
TITLE, TEXT, MUTED = "#a78bfa", "#e2e8f0", "#94a3b8"
PALETTE = ("#7c3aed", "#3b82f6", "#22d3ee", "#34d399", "#fbbf24", "#f472b6", "#64748b")
FONT = "Segoe UI, Ubuntu, Helvetica, Arial, sans-serif"

REPOS_QUERY = """query($login: String!, $me: ID!, $cursor: String) { user(login: $login) {
  repositories(first: 100, after: $cursor, ownerAffiliations: OWNER, isFork: false) {
    pageInfo { hasNextPage endCursor }
    nodes {
      defaultBranchRef { target { ... on Commit { history(author: {id: $me}) { totalCount } } } }
      languages(first: 30) { edges { size node { name } } }
    } } } }"""
YEARS_QUERY = """query($login: String!) { user(login: $login) { id
  contributionsCollection { contributionYears } } }"""


@dataclass(frozen=True, slots=True)
class Day:
    """One day's contribution count."""

    date: date
    count: int


@dataclass(frozen=True, slots=True)
class Stats:
    """All-time totals, every day's count (oldest first) and language shares in percent.

    Commits are those on the main branches of LOGIN's own repos, counted from history: the token
    can't tell which private contributions are commits. Contributions cover every repo.
    """

    commits: int
    pulls: int
    issues: int
    contributions: int
    days: tuple[Day, ...]
    languages: tuple[tuple[str, float], ...]


def stats_query(years: Iterable[int]) -> str:
    """Build one query for the totals and calendars of the given years."""
    parts = " ".join(
        f'y{year}: contributionsCollection(from: "{year}-01-01T00:00:00Z",'
        f' to: "{year}-12-31T23:59:59Z") {{'
        " contributionCalendar { totalContributions"
        " weeks { contributionDays { date contributionCount } } } }"
        for year in years
    )
    return (
        "query($login: String!) { user(login: $login) {"
        f" pullRequests {{ totalCount }} issues {{ totalCount }} {parts} }} }}"
    )


def ask(token: str, query: str, **variables: str | None) -> dict[str, Any]:
    """Send a GraphQL query about the user.

    Args:
        token: The GitHub token.
        query: The query; it must select ``user``.
        **variables: Query variables besides the login.

    Returns:
        The ``user`` object.

    Raises:
        RuntimeError: GitHub reported an error. Its text is left out, since logs are public.
        OSError: The request failed.
    """
    body = json.dumps({"query": query, "variables": {"login": LOGIN, **variables}}).encode()
    headers = {"Authorization": f"Bearer {token}", "User-Agent": "profile-cards"}
    request = urllib.request.Request(API_URL, data=body, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        answer = json.load(response)
    if answer.get("errors") or not (answer.get("data") or {}).get("user"):
        kinds = sorted({str(e.get("type", "unknown")) for e in answer.get("errors") or []})
        raise RuntimeError(f"GitHub's answer had errors: {', '.join(kinds) or 'no user'}")
    user: dict[str, Any] = answer["data"]["user"]
    return user


def language_shares(sizes: Mapping[str, int], keep: int = 6) -> tuple[tuple[str, float], ...]:
    """Turn bytes per language into percentages, with the small ones grouped as Other."""
    code = Counter({k: v for k, v in sizes.items() if k not in SKIPPED_LANGUAGES})
    total = code.total()
    if not total:
        return ()
    top = code.most_common(keep)
    rest = total - sum(size for _, size in top)
    return tuple((n, 100 * s / total) for n, s in [*top, *([("Other", rest)] if rest else [])])


def parse_stats(
    user: Mapping[str, Any], commits: int, sizes: Mapping[str, int], today: date
) -> Stats:
    """Add up the per-year answers of ``stats_query``."""
    years = [user[key] for key in sorted(k for k in user if k.startswith("y"))]
    days = (
        Day(date.fromisoformat(d["date"]), d["contributionCount"])
        for year in years
        for week in year["contributionCalendar"]["weeks"]
        for d in week["contributionDays"]
    )
    return Stats(
        commits=commits,
        pulls=user["pullRequests"]["totalCount"],
        issues=user["issues"]["totalCount"],
        contributions=sum(y["contributionCalendar"]["totalContributions"] for y in years),
        days=tuple(sorted((d for d in days if d.date <= today), key=lambda d: d.date)),
        languages=language_shares(sizes),
    )


def fetch_stats(token: str, today: date) -> Stats:
    """Fetch everything the cards need."""
    me = ask(token, YEARS_QUERY)
    sizes: Counter[str] = Counter()
    commits = 0
    cursor: str | None = None
    while True:
        repos = ask(token, REPOS_QUERY, me=me["id"], cursor=cursor)["repositories"]
        for node in repos["nodes"]:
            if node["defaultBranchRef"]:  # an empty repo has none
                commits += node["defaultBranchRef"]["target"]["history"]["totalCount"]
            for edge in node["languages"]["edges"]:
                sizes[edge["node"]["name"]] += edge["size"]
        if not repos["pageInfo"]["hasNextPage"]:
            break
        cursor = repos["pageInfo"]["endCursor"]
    years = me["contributionsCollection"]["contributionYears"]
    return parse_stats(ask(token, stats_query(years)), commits, sizes, today)


def streaks(days: Iterable[Day]) -> tuple[int, int]:
    """Return the current and longest runs of days with a contribution.

    A quiet last day doesn't end the current run, because that day isn't over.
    """
    counts = [day.count for day in days]
    longest = run = 0
    for count in counts:
        run = run + 1 if count else 0
        longest = max(longest, run)
    if counts and not counts[-1]:
        counts.pop()
    current = next((i for i, count in enumerate(reversed(counts)) if not count), len(counts))
    return current, longest


def _text(x: float, y: float, value: str, size: int = 13, fill: str = TEXT, **more: str) -> str:
    """Draw text; ``more`` holds extra attributes, with _ for -."""
    extra = "".join(f' {k.replace("_", "-")}="{v}"' for k, v in more.items())
    where = f'x="{x:.1f}" y="{y:.1f}"'
    return f'<text {where} font-size="{size}" fill="{fill}"{extra}>{escape(value)}</text>'


def _card(width: int, title: str, note: str, label: str, body: str) -> str:
    """Wrap a card's drawing in the shared frame, title and background."""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{HEIGHT}"'
        f' viewBox="0 0 {width} {HEIGHT}" role="img" aria-label="{escape(label)}"'
        f' font-family="{FONT}">\n<defs><linearGradient id="g" x1="0" x2="1">'
        '<stop offset="0" stop-color="#7c3aed"/><stop offset="1" stop-color="#3b82f6"/>'
        '</linearGradient><linearGradient id="f" x1="0" x2="0" y1="0" y2="1">'
        '<stop offset="0" stop-color="#7c3aed" stop-opacity=".55"/>'
        '<stop offset="1" stop-color="#3b82f6" stop-opacity=".04"/></linearGradient></defs>\n'
        f'<rect x=".5" y=".5" width="{width - 1}" height="{HEIGHT - 1}" rx="10" fill="{BG}"'
        f' stroke="{EDGE}"/>\n'
        + _text(24, 34, title, 16, TITLE, font_weight="600")
        + _text(width - 24, 34, note, 11, MUTED, text_anchor="end")
        + f"\n{body}\n</svg>\n"
    )


def _totals(stats: Stats) -> str:
    items = (
        ("Commits", stats.commits),
        ("Pull requests", stats.pulls),
        ("Issues", stats.issues),
        ("Contributions", stats.contributions),
    )
    body = "".join(
        _text(24 + 196 * (i % 2), 88 + 66 * (i // 2), f"{n:,}", 28, TEXT, font_weight="700")
        + _text(24 + 196 * (i % 2), 108 + 66 * (i // 2), name, 13, MUTED)
        for i, (name, n) in enumerate(items)
    )
    label = "All-time totals: " + ", ".join(f"{n:,} {name.lower()}" for name, n in items)
    return _card(HALF, "GitHub Totals", "all time, public and private", label, body)


def _languages(stats: Stats) -> str:
    width, x, bar, legend = HALF - 48, 24.0, "", ""
    for i, (name, share) in enumerate(stats.languages):
        color = PALETTE[i % len(PALETTE)]
        part = width * share / 100
        bar += f'<rect x="{x:.1f}" y="54" width="{part:.1f}" height="14" fill="{color}"/>'
        x += part
        lx, ly = 24 + 196 * (i % 2), 98 + 26 * (i // 2)
        legend += f'<circle cx="{lx + 5}" cy="{ly - 4}" r="5" fill="{color}"/>'
        legend += _text(lx + 18, ly, name) + _text(
            lx + 168, ly, f"{share:.1f}%", 13, MUTED, text_anchor="end"
        )
    clip = f'<clipPath id="c"><rect x="24" y="54" width="{width}" height="14" rx="7"/></clipPath>'
    label = "Languages: " + ", ".join(f"{n} {s:.1f}%" for n, s in stats.languages)
    return _card(
        HALF, "Languages", "by code size", label, f'{clip}<g clip-path="url(#c)">{bar}</g>{legend}'
    )


def _streak(stats: Stats, today: date) -> str:
    current, longest = streaks(stats.days)
    this_year = sum(d.count for d in stats.days if d.date.year == today.year)
    items = (
        (f"{this_year:,}", f"in {today.year}"),
        (f"{current:,}", "day streak"),
        (f"{longest:,}", "longest streak"),
    )
    body = "".join(
        _text(
            82 + 128 * i,
            116,
            value,
            30,
            "url(#g)" if i == 1 else TEXT,
            font_weight="700",
            text_anchor="middle",
        )
        + _text(82 + 128 * i, 142, name, 13, MUTED, text_anchor="middle")
        for i, (value, name) in enumerate(items)
    )
    label = (
        f"{this_year:,} contributions in {today.year},"
        f" current streak {current} days, longest {longest}"
    )
    return _card(HALF, "Contribution Streak", "days in a row", label, body)


def monthly(days: Iterable[Day], today: date) -> tuple[tuple[str, int], ...]:
    """Add up the last 12 calendar months, this one included, oldest first."""
    this = today.year * 12 + today.month - 1
    totals: Counter[int] = Counter()
    for day in days:
        totals[day.date.year * 12 + day.date.month - 1] += day.count
    return tuple((f"{date(2000, m % 12 + 1, 1):%b}", totals[m]) for m in range(this - 11, this + 1))


def _months(stats: Stats, today: date) -> str:
    months = monthly(stats.days, today)
    peak, body = max(*(n for _, n in months), 1), ""
    for i, (name, n) in enumerate(months):
        height, x = 88 * n / peak, 24 + 31.4 * i
        short = f"{n / 1000:.1f}k" if n >= 1000 else str(n)
        size = f'width="24" height="{height:.1f}"'
        body += f'<rect x="{x:.1f}" y="{160 - height:.1f}" {size} rx="3" fill="url(#g)"/>'
        body += _text(x + 12, 154 - height, short, 10, TEXT, text_anchor="middle")
        body += _text(x + 12, 178, name, 11, MUTED, text_anchor="middle")
    label = "Contributions by month: " + ", ".join(f"{name} {n:,}" for name, n in months)
    return _card(HALF, "Contributions by Month", "last 12 months", label, body)


def _activity(stats: Stats, today: date) -> str:
    recent = stats.days[-RECENT_DAYS:]
    left, right, top, bottom = 56, FULL - 24, 56, 160
    peak = max(*(d.count for d in recent), 1)
    step = (right - left) / max(len(recent) - 1, 1)
    points = [
        (left + step * i, bottom - (bottom - top) * d.count / peak) for i, d in enumerate(recent)
    ]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
    body = "".join(
        f'<line x1="{left}" x2="{right}" y1="{y}" y2="{y}" stroke="{GRID}"/>'
        + _text(left - 8, y + 4, f"{value:,}", 11, MUTED, text_anchor="end")
        for y, value in ((top, peak), ((top + bottom) / 2, round(peak / 2)), (bottom, 0))
    )
    body += (
        f'<polygon points="{left},{bottom} {line} {points[-1][0]:.1f},{bottom}" fill="url(#f)"/>'
    )
    stroke = 'fill="none" stroke="url(#g)" stroke-width="2.5" stroke-linejoin="round"'
    body += f'<polyline points="{line}" {stroke}/>'
    for i in range(len(recent) - 1, -1, -14):
        day = recent[i].date
        anchor = "end" if i == len(recent) - 1 else "middle"
        body += _text(points[i][0], 182, f"{day:%b} {day.day}", 11, MUTED, text_anchor=anchor)
    label = f"{sum(d.count for d in recent):,} contributions in the last {len(recent)} days"
    return _card(FULL, "Recent Activity", f"{label}, updated {today}", label, body)


def draw_all(stats: Stats, today: date) -> dict[str, str]:
    """Draw every card.

    Args:
        stats: The totals to show.
        today: The date the cards are for.

    Returns:
        SVG text by file name.
    """
    return {
        "github-stats.svg": _totals(stats),
        "github-languages.svg": _languages(stats),
        "github-streak.svg": _streak(stats, today),
        "github-months.svg": _months(stats, today),
        "github-activity.svg": _activity(stats, today),
    }


def main() -> int:
    """Fetch the totals and write the cards; on any failure the old ones stay.

    Returns:
        The exit code: 0 on success, else 1.
    """
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        logger.error("GITHUB_TOKEN isn't set")
        return 1
    today = datetime.now(UTC).date()
    try:
        stats = fetch_stats(token, today)
    except (OSError, RuntimeError, KeyError, TypeError, ValueError) as error:
        code = f" {error.code}" if isinstance(error, urllib.error.HTTPError) else ""
        detail = f": {error}" if isinstance(error, RuntimeError) else ""
        logger.error("couldn't get the stats: %s%s%s", type(error).__name__, code, detail)
        return 1
    for name, svg in draw_all(stats, today).items():
        (ASSETS / name).write_text(svg, encoding="utf-8")
    logger.info(
        "commits %d, pull requests %d, issues %d, contributions %d, languages %d",
        stats.commits,
        stats.pulls,
        stats.issues,
        stats.contributions,
        len(stats.languages),
    )
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    sys.exit(main())
