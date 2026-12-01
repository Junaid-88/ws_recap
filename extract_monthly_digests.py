#!/usr/bin/env python3
"""Extract compact, high-signal monthly message digests per member for LLM editorial summarization.

Usage:
    uv run python extract_monthly_digests.py --year 2026
"""

from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from analyze import (
    STOPWORDS,
    clean_text_for_words,
    ensure_utf8_stdio,
    find_default_chat_file,
    load_aliases,
    month_label,
    parse_chat,
    resolve_date_window,
    tokenize_words,
)

# Theme buckets for automatic theme tagging & pure-Python fallback summaries
THEME_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Movies & Shows", re.compile(r"\b(?:movie|movies|film|pcx|imax|barco|4dx|prasads?|odyssey|dune|spider[\s-]?man|hotd|aemond|avatar|marty|wuthering|batman|superman|marvel|mcu|anime|season|episode|trailer|theatre|theater|ticket|tickets)\b", re.I)),
    ("Football & Cricket", re.compile(r"\b(?:football|cricket|ipl|world cup|fifa|messi|ronaldo|spain|argentina|croatia|barca|madrid|chelsea|arsenal|liverpool|kohli|rohit|dhoni|jadeja|srh|rcb|csk|mi|goal|penalty|wicket|match|batting|bowling|pitch|referee|rigged|modric|yamal|lamal|pedri|rodri)\b", re.I)),
    ("Food & Hangouts", re.compile(r"\b(?:mandi|biryani|cafe|coffee|dinner|lunch|breakfast|iftar|sehri|farmhouse|trip|plan|meetup|outing|drive|shawarma|burger|pizza|jubilee|banjara|tolichowki|gachibowli|palm arabia|hills|restaurant)\b", re.I)),
    ("Sports & Fitness", re.compile(r"\b(?:pickleball|badminton|court|courts|gym|workout|running|cricket|turf|swimming|padel|tennis|match|slot|booking)\b", re.I)),
    ("Tech & Gaming", re.compile(r"\b(?:linux|windows|gpu|cpu|intel|amd|nvidia|rtx|laptop|phone|iphone|android|pixel|mouse|keyboard|monitor|code|coding|rust|python|ai|gpt|gemini|claude|game|gaming|ps5|steam|roblox|valorant|fifa|gta|wifi|airtel|jio|router)\b", re.I)),
    ("Work, Study & Life", re.compile(r"\b(?:office|work|job|interview|salary|resume|exam|exams|sem|college|uni|class|assignment|project|deadline|pgee|gate|gre|visa|flight|passport|family|home|ghar|health|sleep|rain|rains|weather|coldwave|cyclone)\b", re.I)),
]


def extract_bigrams(tokens_per_msg: list[list[str]], min_count: int = 3, top_n: int = 6) -> list[str]:
    bg: Counter[str] = Counter()
    for toks in tokens_per_msg:
        clean = [t for t in toks if t not in STOPWORDS and len(t) >= 3]
        for i in range(len(clean) - 1):
            if clean[i] != clean[i + 1]:
                bg[f"{clean[i]} {clean[i + 1]}"] += 1
    return [p for p, c in bg.most_common(top_n * 2) if c >= min_count][:top_n]


def build_digests(
    chat_path: Path,
    start_str: str,
    end_str: str | None,
    min_member_msgs: int = 50,
    aliases: dict[str, str] | None = None,
) -> dict[str, Any]:
    all_msgs = parse_chat(chat_path, aliases=aliases)
    start_dt = datetime.strptime(start_str, "%Y-%m-%d")
    end_bound = (
        datetime.strptime(end_str, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
        if end_str
        else max(m.dt for m in all_msgs)
    )

    cur = [
        m
        for m in all_msgs
        if start_dt <= m.dt <= end_bound and m.sender not in (None, "Unknown", "Meta AI")
    ]
    counts = Counter(m.sender for m in cur)
    members = [s for s, c in counts.most_common() if c >= min_member_msgs]
    months = sorted({m.dt.strftime("%Y-%m") for m in cur})

    # Group messages by (member, month)
    buckets: dict[str, dict[str, list[Any]]] = {m: defaultdict(list) for m in members}
    yearly_words: dict[str, Counter[str]] = {m: Counter() for m in members}

    for msg in cur:
        s = msg.sender
        if s not in buckets:
            continue
        ym = msg.dt.strftime("%Y-%m")
        buckets[s][ym].append(msg)
        toks = tokenize_words(msg.text)
        yearly_words[s].update(toks)

    digests: dict[str, Any] = {
        "period_start": start_str,
        "period_end": max(m.dt for m in cur).strftime("%Y-%m-%d"),
        "wrap_year": max(m.dt for m in cur).year,
        "members_order": members,
        "members": {},
    }

    for m in members:
        y_tot = sum(yearly_words[m].values()) or 1
        m_out: dict[str, Any] = {}
        for ym in months:
            mlist = buckets[m][ym]
            if not mlist:
                m_out[ym] = {
                    "label": month_label(ym),
                    "messages": 0,
                    "themes": [],
                    "top_words": [],
                    "bigrams": [],
                    "peak_day": None,
                    "sample_messages": [],
                }
                continue

            # Monthly word frequencies & distinctive words
            m_words: Counter[str] = Counter()
            toks_list: list[list[str]] = []
            theme_hits: Counter[str] = Counter()
            day_counts: Counter[str] = Counter()

            for msg in mlist:
                day_counts[msg.dt.strftime("%b %d")] += 1
                toks = tokenize_words(msg.text)
                toks_list.append(toks)
                m_words.update(toks)
                for th_name, rx in THEME_PATTERNS:
                    if rx.search(msg.text):
                        theme_hits[th_name] += 1

            m_tot = sum(m_words.values()) or 1
            scored_words = []
            for w, c in m_words.items():
                if c < 3 or w in STOPWORDS or len(w) < 3:
                    continue
                lift = ((c / m_tot) / max(yearly_words[m][w] / y_tot, 1e-6)) * math.log1p(c)
                scored_words.append((lift, w, c))
            scored_words.sort(reverse=True)
            top_distinctive = [f"{w} ({c})" for _, w, c in scored_words[:12]]
            top_word_set = {w for _, w, _ in scored_words[:15]}
            bigrams = extract_bigrams(toks_list, min_count=2, top_n=8)

            # Score messages to pick ~28 diverse, informative messages spanning the whole month
            scored_msgs = []
            for msg, toks in zip(mlist, toks_list):
                raw = msg.text.strip()
                if raw in ("", "<Media omitted>", "<Video note omitted>", "<View once voice message omitted>"):
                    continue
                if "This message was deleted" in raw or "You deleted this message" in raw:
                    continue
                clean = clean_text_for_words(raw).replace("\n", " ").strip()
                if len(clean) < 18 or len(toks) < 4:
                    continue
                # Score by distinctive keywords + theme matches + substantive length (capped)
                dist_hits = sum(1 for t in set(toks) if t in top_word_set)
                th_bonus = sum(1 for _, rx in THEME_PATTERNS if rx.search(raw))
                poll_bonus = 3 if raw.startswith("POLL:") else 0
                len_score = min(len(toks), 22) * 0.18
                score = dist_hits * 2.5 + th_bonus * 1.6 + poll_bonus + len_score
                snippet = clean[:190] + ("..." if len(clean) > 190 else "")
                scored_msgs.append((score, msg.dt.strftime("%b %d"), snippet))

            scored_msgs.sort(key=lambda x: x[0], reverse=True)
            # Keep diverse days (at most 3 msgs per day) so we capture the whole month's arc
            picked = []
            day_used: Counter[str] = Counter()
            seen_snips: set[str] = set()
            for sc, d_lbl, snip in scored_msgs:
                if day_used[d_lbl] >= 3 or snip[:50].lower() in seen_snips:
                    continue
                day_used[d_lbl] += 1
                seen_snips.add(snip[:50].lower())
                picked.append(f"[{d_lbl}] {snip}")
                if len(picked) >= 26:
                    break

            pk_day, pk_cnt = day_counts.most_common(1)[0]
            m_out[ym] = {
                "label": month_label(ym),
                "messages": len(mlist),
                "peak_day": f"{pk_day} ({pk_cnt} msgs)",
                "themes": [f"{k} ({v})" for k, v in theme_hits.most_common(4)],
                "top_words": top_distinctive,
                "bigrams": bigrams,
                "sample_messages": picked,
            }
        digests["members"][m] = m_out
    return digests


def main() -> None:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Extract compact monthly message digests per member.")
    parser.add_argument("--input", "-i", default=None, help="WhatsApp .txt export path (auto-detected if omitted)")
    parser.add_argument("--aliases", default=None, help="Optional JSON file mapping raw sender names/numbers -> display names")
    parser.add_argument("--year", "-y", type=int, default=None, help="Wrapped year Y (Dec 1 Y-1 → Nov 30 Y)")
    parser.add_argument("--start", default=None, help="Start date YYYY-MM-DD (inclusive)")
    parser.add_argument("--end", default=None, help="End date YYYY-MM-DD (inclusive)")
    parser.add_argument("--output", "-o", default=None, help="Output digest JSON path")
    args = parser.parse_args()

    chat_path = Path(args.input) if args.input else find_default_chat_file()
    aliases = load_aliases(Path(args.aliases)) if args.aliases else None
    start_str, end_str = resolve_date_window(args.year, args.start, args.end)
    digests = build_digests(chat_path, start_str=start_str, end_str=end_str, aliases=aliases)

    out_path = Path(args.output or f"monthly_digests_{digests['wrap_year']}.json")
    out_path.write_text(json.dumps(digests, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {out_path} ({out_path.stat().st_size / 1024:.1f} KB) for {len(digests['members_order'])} members")


if __name__ == "__main__":
    main()
