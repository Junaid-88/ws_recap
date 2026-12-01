#!/usr/bin/env python3
"""Year-agnostic one-command runner for WhatsApp Wrapped analytics, interactive HTML & PDF.

Examples:
    uv run python main.py --input "WhatsApp Chat with My Group.txt" --year 2026
    uv run python main.py --year 2025
    uv run python main.py --start 2024-12-01 --end 2025-11-30 --name "The Squad"
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from analyze import (
    analyze,
    ensure_utf8_stdio,
    find_default_chat_file,
    list_members,
    load_aliases,
    resolve_date_window,
)
from generate_recap import generate


def main() -> None:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Run year-agnostic WhatsApp Wrapped analysis & recap build.")
    parser.add_argument("--input", "-i", default=None, help="WhatsApp .txt export path (auto-detected if omitted)")
    parser.add_argument("--name", default=None, help="Custom group display name (inferred from filename if omitted)")
    parser.add_argument("--aliases", default=None, help="Optional JSON file mapping raw sender names/numbers -> display names")
    parser.add_argument("--list-members", action="store_true", help="List auto-extracted members & counts and exit")
    parser.add_argument("--year", "-y", type=int, default=None, help="Wrapped year Y (Dec 1 Y-1 → Nov 30 Y)")
    parser.add_argument("--start", default=None, help="Start date YYYY-MM-DD (inclusive)")
    parser.add_argument("--end", default=None, help="End date YYYY-MM-DD (inclusive; defaults to latest msg)")
    parser.add_argument("--min-msgs", type=int, default=50, help="Minimum messages for a member to appear in leaderboards")
    parser.add_argument("--json", default=None, help="Output JSON data path")
    parser.add_argument("--html", default=None, help="Output interactive HTML path")
    parser.add_argument("--pdf", default=None, help="Output PDF deck path")
    parser.add_argument("--no-pdf", action="store_true", help="Skip WeasyPrint PDF rendering (writes interactive + print-ready HTML only)")
    args = parser.parse_args()

    chat_path = Path(args.input) if args.input else find_default_chat_file()
    if not chat_path.exists():
        raise FileNotFoundError(f"Chat file not found: {chat_path}")

    aliases = load_aliases(Path(args.aliases)) if args.aliases else None
    start_str, end_str = resolve_date_window(args.year, args.start, args.end)

    if args.list_members:
        list_members(chat_path, start_str, end_str, aliases=aliases)
        return

    print(f"[1/2] Analyzing {chat_path.name} ({start_str} → {end_str or 'latest'})...")
    data = analyze(
        chat_path,
        start_str=start_str,
        end_str=end_str,
        min_member_msgs=args.min_msgs,
        group_name=args.name,
        aliases=aliases,
    )

    wrap_year = data["meta"]["wrap_year"]
    slug = data["meta"]["group_slug"]
    json_path = Path(args.json or f"recap_data_{wrap_year}.json")
    html_path = Path(args.html or f"{slug}_wrapped_{wrap_year}.html")
    pdf_path = Path(args.pdf or f"{slug}_wrapped_{wrap_year}.pdf")

    json_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"      Saved {json_path} ({json_path.stat().st_size / 1024:.1f} KB)")

    print("[2/2] Generating interactive HTML & multi-page PDF deck...")
    pdf_result = generate(
        input_json=json_path,
        output_html=html_path,
        output_pdf=pdf_path,
        skip_pdf=args.no_pdf,
    )
    print("Done! Outputs ready:")
    print(f"  - Group:  {data['meta']['group_name']}")
    print(f"  - Period: {data['meta']['period_label']}")
    print(f"  - Data:   {json_path}")
    print(f"  - HTML:   {html_path}")
    if pdf_result is not None:
        print(f"  - PDF:    {pdf_result}")
    else:
        print(f"  - Print:  {pdf_path.with_name(f'{pdf_path.stem}_print.html')} (open in browser → Ctrl+P → Save as PDF)")


if __name__ == "__main__":
    main()
