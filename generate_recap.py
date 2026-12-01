#!/usr/bin/env python3
"""Generate Spotify Wrapped-style Interactive HTML & Multi-Page PDF Deck from recap_data.json."""

from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path
from typing import Any

DEFAULT_INPUT_JSON = "recap_data.json"
DEFAULT_OUTPUT_HTML = "chat_wrapped.html"
DEFAULT_OUTPUT_PDF = "chat_wrapped.pdf"

# Active short-name lookup populated dynamically per dataset in build_pdf_html
_ACTIVE_SHORT_NAMES: dict[str, str] = {}


def esc(val: Any) -> str:
    return html.escape(str(val), quote=True)


def short_name(name: str) -> str:
    """Compact first/recognizable name for tight chart axes."""
    if name in _ACTIVE_SHORT_NAMES:
        return _ACTIVE_SHORT_NAMES[name]
    parts = name.split()
    s = parts[0] if parts else name
    return s[:11] + "…" if len(s) > 12 else s


def format_cover_title(group_name: str) -> str:
    """Format an arbitrary group name cleanly into a bold multi-line cover headline."""
    words = group_name.split()
    if len(words) >= 2:
        mid = len(words) // 2
        line1 = esc(" ".join(words[:mid]))
        line2 = esc(" ".join(words[mid:]))
        return f'{line1}<br/><span class="cover-grad">{line2}</span><br/>Wrapped.'
    return f'<span class="cover-grad">{esc(group_name)}</span><br/>Wrapped.'


# ---------------------------------------------------------------------------
# Vector SVG Chart Generators (used in both Interactive HTML and WeasyPrint PDF)
# ---------------------------------------------------------------------------


def svg_hourly_chart(hours: list[int], color: str = "#1DB954", width: int = 640, height: int = 165) -> str:
    max_v = max(hours) or 1
    pad_l, pad_r, pad_t, pad_b = 46, 10, 16, 26
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    bar_w = plot_w / 24.0
    peak_h = max(range(24), key=lambda i: hours[i])

    bars = []
    labels = []
    for h, v in enumerate(hours):
        bh = (v / max_v) * plot_h
        x = pad_l + h * bar_w + 2
        y = pad_t + plot_h - bh
        w = max(bar_w - 4, 4)
        fill = "#FF2E93" if h == peak_h else color
        opacity = "1.0" if h == peak_h else f"{0.45 + 0.55 * (v / max_v):.2f}"
        bars.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{max(bh, 1):.1f}" '
            f'rx="3" fill="{fill}" fill-opacity="{opacity}" />'
        )
        if h % 3 == 0:
            lbl = "12a" if h == 0 else (f"{h}a" if h < 12 else ("12p" if h == 12 else f"{h-12}p"))
            labels.append(
                f'<text x="{x + w/2:.1f}" y="{height - 8}" text-anchor="middle" '
                f'fill="#9CA3AF" font-size="9.5" font-family="IBM Plex Mono, monospace">{lbl}</text>'
            )

    # Peak annotation
    px = pad_l + peak_h * bar_w + bar_w / 2
    peak_lbl = f"Peak {hours[peak_h]:,}"
    grid = [
        f'<line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{width - pad_r}" y2="{pad_t + plot_h}" stroke="#2A2F42" stroke-width="1"/>',
        f'<text x="{pad_l - 6}" y="{pad_t + 6}" text-anchor="end" fill="#6B7280" font-size="9" font-family="IBM Plex Mono, monospace">{max_v:,}</text>',
        f'<text x="{pad_l - 6}" y="{pad_t + plot_h}" text-anchor="end" fill="#6B7280" font-size="9" font-family="IBM Plex Mono, monospace">0</text>',
        f'<text x="{min(max(px, 60), width - 50):.1f}" y="{pad_t - 4}" text-anchor="middle" fill="#FF2E93" font-size="9.5" font-weight="700">{peak_lbl}</text>',
    ]
    return (
        f'<svg viewBox="0 0 {width} {height}" width="100%" height="auto" xmlns="http://www.w3.org/2000/svg">'
        + "".join(grid + bars + labels)
        + "</svg>"
    )


def svg_mini_sparkline(hours: list[int], color: str = "#1DB954", width: int = 320, height: int = 72) -> str:
    max_v = max(hours) or 1
    pad_l, pad_r, pad_t, pad_b = 4, 4, 8, 18
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    bar_w = plot_w / 24.0
    peak_h = max(range(24), key=lambda i: hours[i])

    els = []
    for h, v in enumerate(hours):
        bh = (v / max_v) * plot_h
        x = pad_l + h * bar_w + 1.5
        y = pad_t + plot_h - bh
        w = max(bar_w - 3, 3)
        fill = "#FFFFFF" if h == peak_h else color
        op = "1" if h == peak_h else f"{0.35 + 0.6 * (v / max_v):.2f}"
        els.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{max(bh, 1.5):.1f}" rx="2" fill="{fill}" fill-opacity="{op}"/>')
        if h in (0, 6, 12, 18, 23):
            lbl = {0: "12a", 6: "6a", 12: "12p", 18: "6p", 23: "11p"}[h]
            els.append(f'<text x="{x + w/2:.1f}" y="{height - 4}" text-anchor="middle" fill="#94A3B8" font-size="8.5" font-family="IBM Plex Mono, monospace">{lbl}</text>')
    return (
        f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" style="width:100%;height:auto;max-height:{height}px;display:block;" xmlns="http://www.w3.org/2000/svg">'
        + "".join(els)
        + "</svg>"
    )


def svg_heatmap_7x24(matrix: list[list[int]], weekdays: list[str], width: int = 660, height: int = 190) -> str:
    max_v = max(max(row) for row in matrix) or 1
    pad_l, pad_r, pad_t, pad_b = 38, 12, 18, 22
    cell_w = (width - pad_l - pad_r) / 24.0
    cell_h = (height - pad_t - pad_b) / 7.0

    els = []
    for h in range(0, 24, 3):
        lbl = "12a" if h == 0 else (f"{h}a" if h < 12 else ("12p" if h == 12 else f"{h-12}p"))
        els.append(
            f'<text x="{pad_l + h * cell_w + cell_w/2:.1f}" y="{pad_t - 5}" text-anchor="middle" '
            f'fill="#9CA3AF" font-size="9" font-family="IBM Plex Mono, monospace">{lbl}</text>'
        )

    for d_idx, row in enumerate(matrix):
        y = pad_t + d_idx * cell_h
        els.append(
            f'<text x="{pad_l - 7}" y="{y + cell_h * 0.68:.1f}" text-anchor="end" '
            f'fill="#CBD5E1" font-size="9.5" font-weight="600">{weekdays[d_idx]}</text>'
        )
        for h_idx, v in enumerate(row):
            x = pad_l + h_idx * cell_w
            ratio = v / max_v
            # Color ramp: deep slate -> emerald -> neon cyan -> hot magenta at peak
            if ratio < 0.08:
                fill = "#161B28"
            elif ratio < 0.25:
                fill = "#0D4D3D"
            elif ratio < 0.50:
                fill = "#168B55"
            elif ratio < 0.75:
                fill = "#1DB954"
            elif ratio < 0.90:
                fill = "#00E5FF"
            else:
                fill = "#FF2E93"
            els.append(
                f'<rect x="{x + 1.2:.1f}" y="{y + 1.2:.1f}" width="{cell_w - 2.4:.1f}" height="{cell_h - 2.4:.1f}" '
                f'rx="3" fill="{fill}"><title>{weekdays[d_idx]} {h_idx}:00 — {v:,} msgs</title></rect>'
            )

    # Legend
    legend_colors = [("#161B28", "Low"), ("#0D4D3D", ""), ("#1DB954", "Busy"), ("#00E5FF", ""), ("#FF2E93", "Peak")]
    lx = width - 255
    ly = height - 8
    cursor = lx
    for col, txt in legend_colors:
        els.append(f'<rect x="{cursor}" y="{ly - 8}" width="12" height="9" rx="2" fill="{col}"/>')
        cursor += 15
        if txt:
            els.append(f'<text x="{cursor}" y="{ly}" fill="#9CA3AF" font-size="8.8">{txt}</text>')
            cursor += len(txt) * 5.6 + 10
        else:
            cursor += 6

    return (
        f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" style="width:100%;height:auto;max-height:{height}px;display:block;" xmlns="http://www.w3.org/2000/svg">'
        + "".join(els)
        + "</svg>"
    )


def svg_weekday_bars(weekdays: list[int], names: list[str], peak_wd: str, width: int = 210, height: int = 132) -> str:
    max_v = max(weekdays) or 1
    pad_l, pad_r, pad_t, pad_b = 6, 6, 18, 22
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    slot_w = plot_w / 7.0
    els = []
    for i, v in enumerate(weekdays):
        bw = slot_w * 0.58
        x = pad_l + i * slot_w + (slot_w - bw) / 2
        bh = (v / max_v) * plot_h
        y = pad_t + plot_h - bh
        col = "#FF2E93" if names[i] == peak_wd else "#00E5FF"
        els.append(f'<rect x="{x:.1f}" y="{pad_t}" width="{bw:.1f}" height="{plot_h:.1f}" rx="4" fill="#141928"/>')
        els.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{max(bh, 2):.1f}" rx="4" fill="{col}"/>')
        els.append(f'<text x="{x + bw/2:.1f}" y="{pad_t - 5}" text-anchor="middle" fill="#94A3B8" font-size="7.8" font-family="IBM Plex Mono, monospace">{v/1000:.1f}k</text>')
        els.append(f'<text x="{x + bw/2:.1f}" y="{height - 6}" text-anchor="middle" fill="#CBD5E1" font-size="8.8" font-weight="700">{names[i]}</text>')
    return (
        f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" style="width:100%;height:auto;max-height:{height}px;display:block;" xmlns="http://www.w3.org/2000/svg">'
        + "".join(els)
        + "</svg>"
    )


def svg_monthly_timeline(monthly: list[dict[str, Any]], width: int = 660, height: int = 185) -> str:
    max_v = max(m["total"] for m in monthly) or 1
    n = len(monthly)
    pad_l, pad_r, pad_t, pad_b = 42, 12, 22, 34
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    slot_w = plot_w / max(n, 1)

    els = [
        f'<line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{width - pad_r}" y2="{pad_t + plot_h}" stroke="#2A2F42" stroke-width="1"/>',
        f'<line x1="{pad_l}" y1="{pad_t + plot_h/2:.1f}" x2="{width - pad_r}" y2="{pad_t + plot_h/2:.1f}" stroke="#1F2435" stroke-dasharray="3,3" stroke-width="1"/>',
        f'<text x="{pad_l - 6}" y="{pad_t + 6}" text-anchor="end" fill="#6B7280" font-size="9" font-family="IBM Plex Mono, monospace">{max_v:,}</text>',
        f'<text x="{pad_l - 6}" y="{pad_t + plot_h/2 + 3:.1f}" text-anchor="end" fill="#6B7280" font-size="9" font-family="IBM Plex Mono, monospace">{max_v//2:,}</text>',
    ]

    for i, m in enumerate(monthly):
        bh = (m["total"] / max_v) * plot_h
        bw = slot_w * 0.62
        x = pad_l + i * slot_w + (slot_w - bw) / 2
        y = pad_t + plot_h - bh
        col = m["mvp_color"]
        els.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{max(bh, 2):.1f}" rx="4" fill="{col}" fill-opacity="0.88"/>'
        )
        els.append(
            f'<text x="{x + bw/2:.1f}" y="{y - 5:.1f}" text-anchor="middle" fill="#E2E8F0" font-size="8.5" font-weight="700" font-family="IBM Plex Mono, monospace">{m["total"]/1000:.1f}k</text>'
        )
        els.append(
            f'<text x="{x + bw/2:.1f}" y="{height - 16}" text-anchor="middle" fill="#CBD5E1" font-size="9" font-weight="600">{esc(m["label"])}</text>'
        )
        els.append(
            f'<text x="{x + bw/2:.1f}" y="{height - 4}" text-anchor="middle" fill="{col}" font-size="7.8">{esc(short_name(m["mvp"]))}</text>'
        )

    return (
        f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" style="width:100%;height:auto;max-height:{height}px;display:block;" xmlns="http://www.w3.org/2000/svg">'
        + "".join(els)
        + "</svg>"
    )


def svg_cinema_monthly(monthly: list[dict[str, Any]], width: int = 660, height: int = 112) -> str:
    max_v = max((m["count"] for m in monthly), default=1) or 1
    n = len(monthly) or 1
    pad_l, pad_r, pad_t, pad_b = 26, 10, 18, 22
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    slot_w = plot_w / n
    peak_i = max(range(len(monthly)), key=lambda i: monthly[i]["count"]) if monthly else 0

    els = [
        f'<line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{width - pad_r}" y2="{pad_t + plot_h}" stroke="#2A2F42" stroke-width="1"/>',
    ]
    for i, m in enumerate(monthly):
        bw = slot_w * 0.56
        x = pad_l + i * slot_w + (slot_w - bw) / 2
        bh = (m["count"] / max_v) * plot_h
        y = pad_t + plot_h - bh
        col = "#FFD60A" if i == peak_i else "#9B5DE5"
        els.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{max(bh, 2):.1f}" rx="3.5" fill="{col}" fill-opacity="0.9"/>')
        els.append(f'<text x="{x + bw/2:.1f}" y="{y - 4:.1f}" text-anchor="middle" fill="{"#FFD60A" if i==peak_i else "#CBD5E1"}" font-size="8.2" font-weight="700" font-family="IBM Plex Mono, monospace">{m["count"]}</text>')
        els.append(f'<text x="{x + bw/2:.1f}" y="{height - 6}" text-anchor="middle" fill="#94A3B8" font-size="8.2">{esc(m["label"])}</text>')
    return (
        f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" style="width:100%;height:auto;max-height:{height}px;display:block;" xmlns="http://www.w3.org/2000/svg">'
        + "".join(els)
        + "</svg>"
    )


def svg_member_monthly(monthly: list[dict[str, Any]], color: str = "#1DB954", width: int = 660, height: int = 86) -> str:
    max_v = max((m["messages"] for m in monthly), default=1) or 1
    n = len(monthly) or 1
    pad_l, pad_r, pad_t, pad_b = 14, 14, 16, 18
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    slot_w = plot_w / n
    peak_i = max(range(len(monthly)), key=lambda i: monthly[i]["messages"]) if monthly else 0

    els = [
        f'<line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{width - pad_r}" y2="{pad_t + plot_h}" stroke="#232A40" stroke-width="1"/>',
    ]
    for i, m in enumerate(monthly):
        bw = slot_w * 0.54
        x = pad_l + i * slot_w + (slot_w - bw) / 2
        v = m["messages"]
        bh = (v / max_v) * plot_h if v > 0 else 0
        y = pad_t + plot_h - bh
        fill = "#FFD60A" if i == peak_i and v > 0 else color
        op = "1.0" if i == peak_i else f"{0.45 + 0.5 * (v / max_v):.2f}"
        els.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{max(bh, 1.5):.1f}" rx="3" fill="{fill}" fill-opacity="{op}"/>')
        v_lbl = f"{v/1000:.1f}k" if v >= 1000 else str(v)
        els.append(f'<text x="{x + bw/2:.1f}" y="{y - 3.5:.1f}" text-anchor="middle" fill="{"#FFD60A" if i==peak_i else "#CBD5E1"}" font-size="8" font-weight="700" font-family="IBM Plex Mono, monospace">{v_lbl}</text>')
        els.append(f'<text x="{x + bw/2:.1f}" y="{height - 4}" text-anchor="middle" fill="#94A3B8" font-size="8">{esc(m["label"])}</text>')
    return (
        f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" style="width:100%;height:auto;max-height:{height}px;display:block;" xmlns="http://www.w3.org/2000/svg">'
        + "".join(els)
        + "</svg>"
    )


def svg_vn_monthly(monthly_all: list[dict[str, Any]], vn_by_month: list[dict[str, Any]], width: int = 660, height: int = 128) -> str:
    by_ym = {x["ym"]: x for x in vn_by_month}
    series = [
        {
            "label": m["label"],
            "mentions": by_ym.get(m["ym"], {}).get("mentions", 0),
            "confirmed": by_ym.get(m["ym"], {}).get("confirmed", 0),
        }
        for m in monthly_all
    ]
    max_v = max((max(s["mentions"], s["confirmed"]) for s in series), default=1) or 1
    n = len(series) or 1
    pad_l, pad_r, pad_t, pad_b = 26, 10, 18, 24
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    slot_w = plot_w / n

    els = [
        f'<line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{width - pad_r}" y2="{pad_t + plot_h}" stroke="#2A2F42" stroke-width="1"/>',
    ]
    for i, s in enumerate(series):
        cx = pad_l + i * slot_w + slot_w / 2
        bw = slot_w * 0.30
        h1 = (s["mentions"] / max_v) * plot_h
        h2 = (s["confirmed"] / max_v) * plot_h
        y1 = pad_t + plot_h - h1
        y2 = pad_t + plot_h - h2
        els.append(f'<rect x="{cx - bw - 1:.1f}" y="{y1:.1f}" width="{bw:.1f}" height="{max(h1, 1):.1f}" rx="2.5" fill="#00E5FF" fill-opacity="0.88"/>')
        els.append(f'<rect x="{cx + 1:.1f}" y="{y2:.1f}" width="{bw:.1f}" height="{max(h2, 1):.1f}" rx="2.5" fill="#FF2E93" fill-opacity="0.92"/>')
        if s["mentions"] > 0:
            els.append(f'<text x="{cx - bw/2 - 1:.1f}" y="{y1 - 3.5:.1f}" text-anchor="middle" fill="#00E5FF" font-size="8" font-weight="700" font-family="IBM Plex Mono, monospace">{s["mentions"]}</text>')
        if s["confirmed"] > 0:
            els.append(f'<text x="{cx + bw/2 + 1:.1f}" y="{y2 - 3.5:.1f}" text-anchor="middle" fill="#FF2E93" font-size="8" font-weight="700" font-family="IBM Plex Mono, monospace">{s["confirmed"]}</text>')
        els.append(f'<text x="{cx:.1f}" y="{height - 7}" text-anchor="middle" fill="#94A3B8" font-size="8.2">{esc(s["label"])}</text>')

    # Legend
    els.append(f'<rect x="{width - 210}" y="4" width="9" height="7" rx="2" fill="#00E5FF"/>')
    els.append(f'<text x="{width - 197}" y="10.5" fill="#CBD5E1" font-size="8.2">VN Discussions</text>')
    els.append(f'<rect x="{width - 110}" y="4" width="9" height="7" rx="2" fill="#FF2E93"/>')
    els.append(f'<text x="{width - 97}" y="10.5" fill="#CBD5E1" font-size="8.2">Confirmed VNs</text>')

    return (
        f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" style="width:100%;height:auto;max-height:{height}px;display:block;" xmlns="http://www.w3.org/2000/svg">'
        + "".join(els)
        + "</svg>"
    )


def svg_original_media_monthly(monthly: list[dict[str, Any]], width: int = 660, height: int = 128) -> str:
    """Dual-scale monthly chart: bars for Normal Media, glowing line+dots for View-Once Photos/Videos."""
    max_norm = max((m["normal"] for m in monthly), default=1) or 1
    max_vo = max((m["view_once_pv"] for m in monthly), default=1) or 1
    n = len(monthly) or 1
    pad_l, pad_r, pad_t, pad_b = 32, 24, 22, 24
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    slot_w = plot_w / n

    els = [
        f'<line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{width - pad_r}" y2="{pad_t + plot_h}" stroke="#2A2F42" stroke-width="1"/>',
    ]
    vo_pts = []
    for i, m in enumerate(monthly):
        cx = pad_l + i * slot_w + slot_w / 2
        bw = slot_w * 0.50
        bh = (m["normal"] / max_norm) * plot_h
        y_bar = pad_t + plot_h - bh
        els.append(f'<rect x="{cx - bw/2:.1f}" y="{y_bar:.1f}" width="{bw:.1f}" height="{max(bh, 2):.1f}" rx="3" fill="#9B5DE5" fill-opacity="0.52"/>')
        nlbl = f"{m['normal']/1000:.1f}k" if m["normal"] >= 1000 else str(m["normal"])
        els.append(f'<text x="{cx:.1f}" y="{pad_t + plot_h - 4:.1f}" text-anchor="middle" fill="#CBD5E1" font-size="7.5" font-family="IBM Plex Mono, monospace">{nlbl}</text>')
        els.append(f'<text x="{cx:.1f}" y="{height - 7}" text-anchor="middle" fill="#94A3B8" font-size="8.2">{esc(m["label"])}</text>')

        cy_vo = pad_t + plot_h - (m["view_once_pv"] / max_vo) * (plot_h * 0.90) - 4
        vo_pts.append((cx, cy_vo, m["view_once_pv"]))

    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in vo_pts)
    els.append(f'<polyline points="{poly}" fill="none" stroke="#FF2E93" stroke-width="2.4" stroke-linejoin="round"/>')
    for x, y, v in vo_pts:
        els.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.4" fill="#FFD60A" stroke="#0B0D14" stroke-width="1.3"/>')
        els.append(f'<text x="{x:.1f}" y="{y - 6.5:.1f}" text-anchor="middle" fill="#FFD60A" font-size="8.2" font-weight="700" font-family="IBM Plex Mono, monospace">{v}</text>')

    # Legend
    els.append(f'<rect x="{width - 275}" y="4" width="10" height="7" rx="2" fill="#9B5DE5" fill-opacity="0.7"/>')
    els.append(f'<text x="{width - 261}" y="10.5" fill="#CBD5E1" font-size="8.2">Normal Media (bars)</text>')
    els.append(f'<circle cx="{width - 148}" cy="7.5" r="3.2" fill="#FFD60A" stroke="#FF2E93" stroke-width="1.5"/>')
    els.append(f'<text x="{width - 140}" y="10.5" fill="#FFD60A" font-size="8.2">View-Once Photos/Videos (line)</text>')

    return (
        f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" style="width:100%;height:auto;max-height:{height}px;display:block;" xmlns="http://www.w3.org/2000/svg">'
        + "".join(els)
        + "</svg>"
    )


def svg_interaction_matrix(matrix: list[list[int]], members: list[str], width: int = 380, height: int = 310) -> str:
    n = len(members)
    max_v = max(max(row) for row in matrix) or 1
    pad_l, pad_t, pad_r, pad_b = 78, 62, 10, 10
    cell_w = (width - pad_l - pad_r) / n
    cell_h = (height - pad_t - pad_b) / n

    els = []
    for j, m in enumerate(members):
        cx = pad_l + j * cell_w + cell_w / 2
        els.append(
            f'<text x="{cx:.1f}" y="{pad_t - 8}" text-anchor="start" '
            f'transform="rotate(-42 {cx:.1f} {pad_t - 8})" fill="#CBD5E1" font-size="8.8" font-weight="600">{esc(short_name(m))}</text>'
        )

    for i, m in enumerate(members):
        y = pad_t + i * cell_h
        els.append(
            f'<text x="{pad_l - 7}" y="{y + cell_h * 0.65:.1f}" text-anchor="end" fill="#CBD5E1" font-size="8.8" font-weight="600">{esc(short_name(m))}</text>'
        )
        for j, v in enumerate(matrix[i]):
            x = pad_l + j * cell_w
            if i == j:
                fill = "#111420"
                txt = "—"
                tcol = "#334155"
            else:
                r = v / max_v
                if r < 0.08:
                    fill, tcol = "#161B2B", "#64748B"
                elif r < 0.25:
                    fill, tcol = "#1E3A5F", "#CBD5E1"
                elif r < 0.50:
                    fill, tcol = "#6D28D9", "#F8FAFC"
                elif r < 0.78:
                    fill, tcol = "#DB2777", "#FFFFFF"
                else:
                    fill, tcol = "#1DB954", "#06120A"
                txt = f"{v/1000:.1f}k" if v >= 1000 else str(v)
            els.append(
                f'<rect x="{x+1:.1f}" y="{y+1:.1f}" width="{cell_w-2:.1f}" height="{cell_h-2:.1f}" rx="3" fill="{fill}"/>'
            )
            els.append(
                f'<text x="{x + cell_w/2:.1f}" y="{y + cell_h*0.64:.1f}" text-anchor="middle" fill="{tcol}" font-size="7.5" font-weight="700" font-family="IBM Plex Mono, monospace">{txt}</text>'
            )

    return (
        f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" style="width:100%;height:auto;max-height:{height}px;display:block;" xmlns="http://www.w3.org/2000/svg">'
        + "".join(els)
        + "</svg>"
    )


# ---------------------------------------------------------------------------
# PDF Deck HTML Builder (Dedicated A4 Portrait Spotify Wrapped Poster Deck)
# ---------------------------------------------------------------------------


def build_pdf_html(data: dict[str, Any]) -> str:
    global _ACTIVE_SHORT_NAMES
    meta = data["meta"]
    g = data["group"]
    members = data["members_order"]
    ms_map = data["members"]
    sups = data["superlatives"]
    meta_ai = data["meta_ai"]

    _ACTIVE_SHORT_NAMES = meta.get("short_names", {})
    group_name = meta.get("group_name", "Group Chat")
    source_file = meta.get("source_file", "WhatsApp Chat Export")
    wrap_year = meta.get("wrap_year", 2026)
    prev_year = meta.get("prev_year", wrap_year - 1)
    prev_yr_short = f"'{str(prev_year)[-2:]}"
    years_span = meta.get("years_span", f"{prev_year} – {wrap_year}")
    cur_months_lbl = meta.get("cur_months_label", meta["period_label"])
    prev_period_lbl = meta.get("prev_period_label", f"{prev_year}")
    total_days = meta["total_days_in_window"]
    total_pages = 13 + 4 * len(members)
    cinema = data.get("cinema", {})
    orig_media = data.get("original_media", data.get("voice_notes", {}))
    voice = orig_media
    prev_champ = meta.get("prev_champ_name", members[0])
    prev_champ_msgs = meta.get("prev_champ_msgs", 0)
    has_prev_year = meta.get("has_prev_year", prev_champ_msgs > 0)
    cur_champ = members[0]
    cur_champ_s = ms_map[cur_champ]
    if not has_prev_year:
        crown_heading = "👑 #1 Champion"
        crown_badge = f"{cur_champ_s['share_pct']}%"
        runner_txt = f", ahead of #{2} {short_name(members[1])} by {cur_champ_s['messages'] - ms_map[members[1]]['messages']:,} msgs" if len(members) > 1 else ""
        crown_desc = f"Led the chat with {cur_champ_s['messages']:,} messages{runner_txt}"
    elif cur_champ == prev_champ:
        crown_heading = "👑 Defending Champion"
        crown_badge = "#1 → #1"
        runner_txt = f", beating #{2} {short_name(members[1])} by {cur_champ_s['messages'] - ms_map[members[1]]['messages']:,} msgs" if len(members) > 1 else ""
        crown_desc = f"Retained the #1 crown ({prev_champ_msgs:,} in {prev_yr_short} → {cur_champ_s['messages']:,}){runner_txt}"
    else:
        crown_heading = "👑 Crown Change"
        crown_badge = f"#{cur_champ_s['prev_rank']} → #1"
        crown_desc = f"Dethroned {prev_champ} ({prev_champ_msgs:,} in {prev_yr_short}) with {cur_champ_s['yoy_pct']:+.1f}% YoY while the group shifted {g['yoy_pct']:+.1f}%"

    busiest_day = g["busiest_days"][0] if g["busiest_days"] else {"date_pretty": "-", "messages": 0, "topics": []}
    longest_sil_h = g["longest_silence_hours"]
    longest_sil_txt = f"{longest_sil_h / 24:.1f}-day" if longest_sil_h >= 48 else f"{longest_sil_h:.1f}-hour"
    month_range_short = (
        f"{g['monthly_timeline'][0]['label']} – {g['monthly_timeline'][-1]['label']}"
        if g["monthly_timeline"]
        else years_span
    )
    if meta_ai["yoy_pct"] is None:
        meta_ai_blurb = (
            f"Meta AI debuted in the group this year with <strong>{meta_ai['messages']}</strong> messages, "
            f"averaging <strong>{meta_ai['avg_words']} words</strong> per essay."
        )
    else:
        meta_ai_dir = "up" if meta_ai["yoy_pct"] >= 0 else "down"
        meta_ai_cls = "pos" if meta_ai["yoy_pct"] >= 0 else "neg"
        meta_ai_quip = "still getting summoned regularly!" if meta_ai["yoy_pct"] >= 0 else "the novelty wore off!"
        meta_ai_blurb = (
            f"Meta AI dropped <strong>{meta_ai['messages']}</strong> messages this year "
            f"({meta_ai_dir} <strong class=\"{meta_ai_cls}\">{meta_ai['yoy_pct']:+.1f}%</strong> from {meta_ai['prev_year_messages']} in {prev_year} — {meta_ai_quip}), "
            f"averaging <strong>{meta_ai['avg_words']} words</strong> per essay."
        )
    has_mention_all = any(ms_map[m]["mention_all_count"] > 0 for m in members)
    ment_sent = sorted(members, key=lambda m: ms_map[m]["mentions_sent"], reverse=True)
    yoy_top_title = "🚀 Biggest Glow-Up" if ms_map[sorted(members, key=lambda m: ms_map[m]["yoy_pct"], reverse=True)[0]]["yoy_pct"] >= 0 else "🛡️ Most Resilient"

    # Page 2: Yappers leaderboard rows
    max_msgs = max(ms_map[m]["messages"] for m in members) or 1
    yapper_rows = []
    for m in members:
        s = ms_map[m]
        pct_w = s["messages"] / max_msgs * 100.0
        yoy_cls = "pos" if s["yoy_pct"] >= 0 else "neg"
        rd = s["rank_delta"]
        rank_badge = f'<span class="pos">▲{rd}</span>' if rd > 0 else (f'<span class="neg">▼{abs(rd)}</span>' if rd < 0 else '<span class="muted">•</span>')
        yapper_rows.append(
            f"""
            <div class="bar-row">
              <div class="bar-rank">#{s['rank']} {rank_badge}</div>
              <div class="bar-main">
                <div class="bar-head">
                  <span class="bar-name">{esc(m)} <span class="arch-chip" style="border-color:{s['color']}55;color:{s['color']}">{s['archetype_icon']} {esc(s['archetype'])}</span></span>
                  <span class="bar-val">{s['messages']:,} <span class="muted">({s['share_pct']}%)</span> · <span class="{yoy_cls}">{s['yoy_pct']:+.1f}% YoY</span></span>
                </div>
                <div class="bar-track"><div class="bar-fill" style="width:{pct_w:.1f}%;background:{s['color']};"></div></div>
              </div>
            </div>
            """
        )

    # YoY movers callouts
    yoy_sorted = sorted(members, key=lambda m: ms_map[m]["yoy_pct"], reverse=True)
    yoy_top = ms_map[yoy_sorted[0]]
    yoy_bot = ms_map[yoy_sorted[-1]]

    # Page 3: Weekday SVG + Night Owl / Early Bird lists
    wd_svg = svg_weekday_bars(g["weekdays"], g["weekday_names"], g["peak_weekday"], width=210, height=136)

    night_sorted = sorted(members, key=lambda m: ms_map[m]["night_owl_pct"], reverse=True)
    early_sorted = sorted(members, key=lambda m: ms_map[m]["early_bird_pct"], reverse=True)
    night_rows = "".join(
        f'<div class="mini-row"><span>{i+1}. {esc(short_name(m))}</span><span class="mono" style="color:{ms_map[m]["color"]}">{ms_map[m]["night_owl_pct"]}% · peak {ms_map[m]["peak_hour_label"]}</span></div>'
        for i, m in enumerate(night_sorted[:5])
    )
    early_rows = "".join(
        f'<div class="mini-row"><span>{i+1}. {esc(short_name(m))}</span><span class="mono" style="color:{ms_map[m]["color"]}">{ms_map[m]["early_bird_pct"]}% · {ms_map[m]["weekend_pct"]}% wknd</span></div>'
        for i, m in enumerate(early_sorted[:5])
    )

    # Page 4: Monthly highlights + Busiest days + Silences
    busiest_cards = "".join(
        f"""
        <div class="day-card">
          <div class="day-top">
            <span class="day-date">#{i+1} {esc(b['date_pretty'])}</span>
            <span class="day-cnt">{b['messages']:,} msgs</span>
          </div>
          <div class="day-sub">MVP: <strong>{esc(b['mvp'])}</strong> ({b['mvp_messages']:,}) · Topics: <span class="topic-pill">{esc(' · '.join(b['topics'][:4]))}</span></div>
        </div>
        """
        for i, b in enumerate(g["busiest_days"])
    )

    silence_rows = "".join(
        f"""
        <div class="mini-row">
          <span><strong>{s['hours']}h</strong> ({esc(s['from_date'])} → {esc(s['to_date'])})</span>
          <span class="muted">Killed: <b style="color:#FF4D6D">{esc(short_name(s['killed_by']))}</b> · Revived: <b style="color:#1DB954">{esc(short_name(s['revived_by']))}</b></span>
        </div>
        """
        for s in g["top_silences"][:4]
    )

    month_chips = "".join(
        f'<div class="m-chip"><span class="m-lbl">{esc(mt["label"])}</span> <span class="m-mvp" style="color:{mt["mvp_color"]}">{esc(short_name(mt["mvp"]))}</span> <span class="m-top">{esc(", ".join(mt["topics"][:2]))}</span></div>'
        for mt in g["monthly_timeline"]
    )

    # Page 5: Top Words, Emojis, Vocab Richness, Wall of Text
    max_wc = g["top_words"][0]["count"] if g["top_words"] else 1
    word_pills = "".join(
        f'<span class="word-pill" style="font-size:{10.5 + 8.5 * (w["count"]/max_wc):.1f}px;border-color:{"#1DB954" if i<5 else ("#00E5FF" if i<12 else "#334155")}">{esc(w["word"])} <small>{w["count"]:,}</small></span>'
        for i, w in enumerate(g["top_words"][:26])
    )
    emoji_tiles = "".join(
        f'<div class="emoji-tile"><div class="em-glyph">{e["emoji"]}</div><div class="em-cnt">{e["count"]:,}</div></div>'
        for e in g["top_emojis"][:12]
    )
    vocab_sorted = sorted(members, key=lambda m: ms_map[m]["vocab_richness_mattr"], reverse=True)
    vocab_rows = "".join(
        f'<div class="mini-row"><span>{i+1}. {esc(short_name(m))}</span><span class="mono">{ms_map[m]["vocab_richness_mattr"]}% MATTR · {ms_map[m]["unique_words"]:,} unique · {ms_map[m]["avg_words_per_msg"]} w/msg</span></div>'
        for i, m in enumerate(vocab_sorted[:6])
    )
    wot = g["wall_of_text"]

    # Page 6: Social Graph, Power Duos, Revivalists, Thread Killers, Mentions
    duo_rows = "".join(
        f"""
        <div class="mini-row">
          <span><strong>#{i+1} {esc(short_name(d['pair'][0]))}</strong> ↔ <strong>{esc(short_name(d['pair'][1]))}</strong></span>
          <span class="mono" style="color:#00E5FF">{d['interactions']:,} replies</span>
        </div>
        """
        for i, d in enumerate(g["power_duos"][:6])
    )
    rev_sorted = sorted(members, key=lambda m: ms_map[m]["revivals"], reverse=True)
    kill_sorted = sorted(members, key=lambda m: ms_map[m]["thread_kill_rate"], reverse=True)
    fast_sorted = sorted(members, key=lambda m: ms_map[m]["instant_reply_pct"], reverse=True)
    ment_recv = sorted(members, key=lambda m: ms_map[m]["mentions_received"], reverse=True)
    ment_all = sorted(members, key=lambda m: ms_map[m]["mention_all_count"], reverse=True)

    # Page 8: Comedy, Chaos & Meta AI
    laugh_rate_sorted = sorted(members, key=lambda m: ms_map[m]["laughs_per_100_msgs"], reverse=True)
    laugh_rows = "".join(
        f"""
        <div class="mini-row">
          <span>{i+1}. <strong>{esc(short_name(m))}</strong> <span class="muted">({esc(ms_map[m]['top_laugh_style'])})</span></span>
          <span class="mono" style="color:#FFD60A">{ms_map[m]['laughs_per_100_msgs']}/100 <span class="muted">({ms_map[m]['laughs_triggered']:,} total)</span></span>
        </div>
        """
        for i, m in enumerate(laugh_rate_sorted)
    )
    edits_sorted = sorted(members, key=lambda m: ms_map[m]["edits_count"], reverse=True)
    dels_sorted = sorted(members, key=lambda m: ms_map[m]["deletes_count"], reverse=True)
    caps_sorted = sorted(members, key=lambda m: ms_map[m]["caps_count"], reverse=True)
    mono_sorted = sorted(members, key=lambda m: ms_map[m]["max_monologue"], reverse=True)

    # Page 9: Media, Links & Polls
    media_sorted = sorted(members, key=lambda m: ms_map[m]["media_count"], reverse=True)
    media_rows = "".join(
        f'<div class="mini-row"><span>{i+1}. {esc(short_name(m))}</span><span class="mono" style="color:{ms_map[m]["color"]}">{ms_map[m]["media_count"]:,} <span class="muted">({ms_map[m]["media_pct"]}%)</span></span></div>'
        for i, m in enumerate(media_sorted[:6])
    )
    link_plat_rows = "".join(
        f'<div class="mini-row"><span>{esc(p["platform"])}</span><span class="mono" style="color:#00E5FF">{p["count"]:,} links</span></div>'
        for p in g["link_platforms"][:7]
    )
    crown_cards = "".join(
        f'<div class="crown-card"><div class="crown-ic">{c["icon"]}</div><div><div class="crown-t">{esc(c["platform"])}</div><div class="crown-w">{esc(short_name(c["winner"]))} · <span class="mono">{c["count"]}</span></div></div></div>'
        for c in g["link_crowns"]
    )
    poll_cards = "".join(
        f"""
        <div class="poll-card">
          <div class="poll-q">“{esc(p['question'][:90])}”</div>
          <div class="poll-meta">By <strong>{esc(short_name(p['sender']))}</strong> ({esc(p['date_pretty'])}) · Winner: <span style="color:#1DB954">{esc(p['winner'][:48])}</span> · <b>{p['total_votes']} votes</b></div>
        </div>
        """
        for p in g["top_polls"][:5]
    ) or '<div class="muted" style="font-size:10px;padding:8px 0;">No WhatsApp polls were created in this period.</div>'

    # Page 10: Original Media Vault (Part 1: Normal Media & View-Once Photos/Videos) builders
    vo_lb = orig_media.get("vo_leaderboard", [])
    max_vo_cnt = max((r["count"] for r in vo_lb), default=1) or 1
    vo_lb_rows = "".join(
        f"""
        <div style="margin-bottom:5.5px;">
          <div style="display:flex;justify-content:space-between;font-size:9.2px;margin-bottom:2px;">
            <span><strong>#{r['rank']} {esc(short_name(r['member']))}</strong> {'<span class="clean-badge">0 VIEW-ONCE</span>' if r['count']==0 else ''}</span>
            <span class="mono" style="font-size:8.6px;"><b style="color:{r['color']}">{r['count']:,}</b> · {r['secrecy_pct']}% secrecy · <span class="muted">peak {esc(r['peak_month'])}</span></span>
          </div>
          <div style="height:6px;background:#141928;border-radius:99px;overflow:hidden;">
            <div style="height:100%;width:{(r['count']/max_vo_cnt*100) if r['count']>0 else 0:.1f}%;background:{r['color']};border-radius:99px;"></div>
          </div>
        </div>
        """
        for r in vo_lb[:12]
    )
    norm_lb = orig_media.get("normal_leaderboard", [])
    norm_lb_rows = "".join(
        f'<div class="mini-row" style="padding:3.5px 0;"><span>{r["rank"]}. <strong>{esc(short_name(r["member"]))}</strong></span><span class="mono" style="font-size:8.8px;"><b style="color:{r["color"]}">{r["count"]:,}</b> <span class="muted">({r["share_pct"]}%)</span></span></div>'
        for r in norm_lb[:8]
    )
    media_clue_rows = "".join(
        f'<div class="mini-row" style="padding:3.5px 0;"><span>{esc(c["type"])}</span><span class="mono" style="color:#00E5FF">{c["count"]:,} mentions</span></div>'
        for c in orig_media.get("media_clues", [])[:5]
    )
    vo_quote_cards = "".join(
        f'<div class="quote-box" style="margin-bottom:5px;padding:6px 9px;font-size:8.9px;border-left-color:#FF2E93;"><strong style="color:#F8FAFC">{esc(short_name(q["sender"]))}</strong> <span class="muted">({esc(q["date"])})</span>: “{esc(q["text"])}”</div>'
        for q in orig_media.get("vo_quotes", [])[:2]
    )

    # Page 11: Original Media Vault (Part 2: Voice Notes, View-Once VNs & Video Notes) builders
    vo_events_rows = "".join(
        f'<div class="mini-row"><span><strong>{esc(e["date"])}</strong> <span class="muted">({esc(e["month"])})</span></span><span class="mono" style="color:#FF2E93">{esc(e["sender"])}</span></div>'
        for e in voice.get("view_once_events", [])
    ) or '<div class="muted" style="font-size:9.5px;padding:6px 0;">No view-once voice messages logged this year.</div>'
    vid_events_rows = "".join(
        f'<div class="mini-row"><span><strong>{esc(e["date"])}</strong> <span class="muted">({esc(e["month"])})</span></span><span class="mono" style="color:#00E5FF">{esc(e["sender"])}</span></div>'
        for e in voice.get("video_note_events", [])
    ) or '<div class="muted" style="font-size:9.5px;padding:6px 0;">No circular video notes logged this year.</div>'
    vn_confirmed_rows = "".join(
        f'<div class="mini-row"><span>{i+1}. <strong>{esc(x["member"])}</strong></span><span class="mono" style="color:{x["color"]}">{x["count"]} confirmed VNs</span></div>'
        for i, x in enumerate(voice.get("confirmed_senders", [])[:5])
    ) or '<div class="muted" style="font-size:9.5px;">No confirmed VN drops detected.</div>'
    vn_talkers_rows = "".join(
        f'<div class="mini-row"><span>{i+1}. <strong>{esc(x["member"])}</strong></span><span class="mono" style="color:{x["color"]}">{x["count"]} VN mentions</span></div>'
        for i, x in enumerate(voice.get("vn_talkers", [])[:5])
    ) or '<div class="muted" style="font-size:9.5px;">No VN discussions detected.</div>'
    vn_quote_cards = "".join(
        f'<div class="quote-box" style="margin-bottom:6px;padding:7px 10px;font-size:9.2px;border-left-color:#00E5FF;"><strong style="color:#F8FAFC">{esc(short_name(q["sender"]))}</strong> <span class="muted">({esc(q["date"])})</span>: “{esc(q["text"])}”</div>'
        for q in voice.get("quotes", [])[:3]
    ) or '<div class="muted" style="font-size:9.5px;">No notable VN quotes captured.</div>'

    # Pages 11 & 12: Cinema, TV Shows & Movie Planning War Room builders
    cat_colors = {"Movie": "#FFD60A", "TV": "#00E5FF", "Anime": "#FF2E93", "Indian": "#FF6B35"}
    cine_month_cards = "".join(
        f"""
        <div class="m-chip" style="padding:6px 8px;">
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <span class="m-lbl">{esc(mt['label'])}</span>
            <span class="mono" style="color:#FFD60A;font-size:8.5px;font-weight:700;">{mt['count']} msgs</span>
          </div>
          <div style="margin-top:3px;font-size:8.3px;color:#CBD5E1;line-height:1.3;">
            {', '.join(f"<b>{esc(x['title'])}</b> ({x['count']})" for x in mt.get('top_title_counts', [])[:2]) or '<span class="muted">General movie talk</span>'}
          </div>
        </div>
        """
        for mt in cinema.get("monthly", [])
    )
    cine_titles_rows = "".join(
        f"""
        <div class="mini-row" style="padding:4.5px 0;">
          <span><strong>{i+1}. {esc(t['title'])}</strong> <span class="cat-tag" style="color:{cat_colors.get(t['category'],'#94A3B8')};border-color:{cat_colors.get(t['category'],'#334155')}66">{esc(t['category'])}</span></span>
          <span class="mono" style="font-size:9.3px;"><strong style="color:#FFD60A">{t['count']}</strong> · {esc(short_name(t['biggest_fan']))} ({t['fan_count']}) · <span class="muted">peak {esc(t['peak_month'])}</span></span>
        </div>
        """
        for i, t in enumerate(cinema.get("top_titles", [])[:12])
    )
    max_ven = max((v["count"] for v in cinema.get("venues", [])), default=1) or 1
    venue_bars = "".join(
        f"""
        <div style="margin-bottom:6px;">
          <div style="display:flex;justify-content:space-between;font-size:9.5px;margin-bottom:2px;">
            <span><strong>{esc(v['venue'])}</strong></span>
            <span class="mono" style="color:#00E5FF">{v['count']}</span>
          </div>
          <div style="height:7px;background:#141928;border-radius:99px;overflow:hidden;">
            <div style="height:100%;width:{v['count']/max_ven*100:.1f}%;background:linear-gradient(90deg,#9B5DE5,#00E5FF);border-radius:99px;"></div>
          </div>
        </div>
        """
        for v in cinema.get("venues", [])[:7]
    )
    cine_role_rows = "".join(
        f"""
        <div class="mini-row" style="padding:4px 0;">
          <span>{r['icon']} <strong>{esc(r['role'])}</strong></span>
          <span class="mono" style="font-size:9.2px;"><b style="color:{r['color']}">{esc(short_name(r['winner']))}</b> ({r['count']}) <span class="muted">· #2 {esc(short_name(r['runner_up']))}</span></span>
        </div>
        """
        for r in cinema.get("roles", [])[:5]
    )
    cine_lb_rows = "".join(
        f'<div class="mini-row" style="padding:3.5px 0;"><span>{i+1}. <strong>{esc(short_name(r["member"]))}</strong> <span class="muted">· {esc(r["fav_title"])}</span></span><span class="mono" style="font-size:8.8px;"><b style="color:{r["color"]}">{r["cinema_msgs"]}</b> · {r["booking_msgs"]} book · {r["critic_msgs"]} critic</span></div>'
        for i, r in enumerate(cinema.get("leaderboard", [])[:7])
    )
    chaos_day_cards = "".join(
        f"""
        <div class="day-card" style="padding:6px 9px;margin-bottom:6px;">
          <div class="day-top" style="font-size:10px;">
            <span>#{i+1} {esc(d['date_pretty'])}</span>
            <span class="day-cnt" style="color:#FFD60A">{d['cinema_msgs']} cinema msgs</span>
          </div>
          <div class="day-sub" style="font-size:8.8px;">MVP: <strong>{esc(short_name(d['mvp']))}</strong> ({d['mvp_msgs']}) · <span class="topic-pill">{esc(' · '.join(d['titles']) if d['titles'] else 'Showtimes & tickets')}</span></div>
        </div>
        """
        for i, d in enumerate(cinema.get("chaos_days", [])[:5])
    )
    cine_quote_cards = "".join(
        f"""
        <div class="quote-box" style="margin-bottom:6px;padding:7px 10px;font-size:9px;border-left-color:#FFD60A;">
          <strong style="color:#F8FAFC">{esc(short_name(q['sender']))}</strong> <span class="muted">({esc(q['date'])} · {esc(q['title'])})</span>: “{esc(q['text'])}”
        </div>
        """
        for q in cinema.get("quotes", [])[:4]
    )

    # Page 13: 20 Superlatives Wall
    sup_cards = "".join(
        f"""
        <div class="sup-card">
          <div class="sup-top"><span class="sup-ic">{s['icon']}</span><span class="sup-title">{esc(s['title'])}</span></div>
          <div class="sup-winner">{esc(s['winner'])}</div>
          <div class="sup-metric">{esc(s['metric'])}</div>
          <div class="sup-sub">{esc(s['sub'])}</div>
        </div>
        """
        for s in sups
    )

    # Individual Wrapped 2-Page Personal Dossiers (2 spacious pages per member)
    member_pages = []
    for idx, m in enumerate(members):
        s = ms_map[m]
        c = s["color"]
        yoy_cls = "pos" if s["yoy_pct"] >= 0 else "neg"
        sig_pills = "".join(
            f'<span class="sig-pill" style="border-color:{c}66"><strong>{esc(w["word"])}</strong> <small>{w["count"]} ({w["share_pct"]}%)</small></span>'
            for w in s["signature_words"][:10]
        )
        top_w_pills = "".join(
            f'<span class="raw-pill">{esc(w["word"])} <small>{w["count"]}</small></span>'
            for w in s["top_words"][:10]
        )
        em_strip = "".join(
            f'<div class="m-em"><span>{e["emoji"]}</span><small>{e["count"]:,}</small></div>'
            for e in s["top_emojis"][:5]
        ) or '<div class="muted">Barely touched the emoji keyboard</div>'

        spark = svg_mini_sparkline(s["hours"], color=c, width=330, height=74)
        m_monthly = s.get("monthly", [])
        m_monthly_svg = svg_member_monthly(m_monthly, color=c, width=660, height=104)
        m_month_chips = "".join(
            f'<div class="m-chip" style="padding:5px 7px;"><div style="display:flex;justify-content:space-between;"><span class="m-lbl">{esc(mt["label"])}</span><span class="mono" style="color:{c};font-size:8.4px;font-weight:700;">{mt["messages"]:,}</span></div><span class="m-top" style="font-size:8.2px;">{esc(", ".join(mt["topics"]) if mt["topics"] else "quiet month")}</span></div>'
            for mt in m_monthly
        )

        mv = s.get("media_vault", {})
        m_media_svg = svg_original_media_monthly(mv.get("monthly", []), width=660, height=118)
        vo_vn_dates_txt = ", ".join(mv.get("view_once_vn_dates", [])[:3]) or "None"
        vid_dates_txt = ", ".join(mv.get("video_note_dates", [])[:3]) or "None"

        mc = s.get("cinema", {})
        m_cine_pills = "".join(
            f'<span class="sig-pill" style="border-color:#FFD60A66"><strong>{esc(t["title"])}</strong> <small>{t["count"]}</small></span>'
            for t in mc.get("top_titles", [])[:4]
        ) or '<span class="muted" style="font-size:9.5px;">Quiet on the movie front</span>'

        p_num_1 = 14 + 4 * idx
        p_num_2 = 15 + 4 * idx
        p_num_3 = 16 + 4 * idx
        p_num_4 = 17 + 4 * idx

        def render_story_cards(chunk: list[dict[str, Any]]) -> str:
            cards = []
            for mt in chunk:
                hq = mt.get("highlight_quote", "")
                hq_html = (
                    f'<div class="story-quote" style="border-left-color:{c};">“{esc(hq)}”</div>'
                    if hq
                    else ""
                )
                is_peak = mt["label"] == s.get("peak_month_label") and mt["messages"] > 0
                peak_tag = ' <span class="clean-badge" style="color:#FFD60A;border-color:#FFD60A;background:rgba(255,214,10,0.12);">★ PEAK</span>' if is_peak else ""
                cards.append(
                    f"""
                    <div class="story-card" style="{'border-color:' + c + '88;' if is_peak else ''}">
                      <div>
                        <div class="story-head">
                          <span class="story-month" style="color:{c}">{esc(mt['label'])}{peak_tag}</span>
                          <span class="mono story-cnt">{mt['messages']:,} msgs</span>
                        </div>
                        <div class="story-title">{esc(mt.get('headline', 'Monthly Recap'))}</div>
                        <p class="story-body">{esc(mt.get('paragraph', ''))}</p>
                      </div>
                      {hq_html}
                    </div>
                    """
                )
            return "".join(cards)

        h1_months = m_monthly[:6]
        h2_months = m_monthly[6:12]
        h1_span = f"{h1_months[0]['label']} – {h1_months[-1]['label']}" if h1_months else "First Half"
        h2_span = f"{h2_months[0]['label']} – {h2_months[-1]['label']}" if h2_months else "Second Half"

        # Page A: Core Profile, Words, Clock & Social DNA
        member_pages.append(
            f"""
            <section class="page member-page" style="--accent:{c};">
              <div class="page-glow" style="background:radial-gradient(circle at 88% 12%, {c}38, transparent 52%), radial-gradient(circle at 12% 88%, {c}22, transparent 48%);"></div>
              <div class="page-inner">
                <div class="top-kicker">
                  <span>{esc(group_name.upper())} WRAPPED {wrap_year} · DOSSIER 1 OF 4</span>
                  <span>MEMBER #{s['rank']} OF {len(members)}</span>
                </div>

                <div class="m-hero">
                  <div class="m-hero-left">
                    <div class="m-badge" style="background:{c}22;border:1px solid {c};color:{c};">{s['archetype_icon']} {esc(s['archetype'])}</div>
                    <h1 class="m-name">{esc(m)}</h1>
                    <p class="m-bio">{esc(s['bio'])}</p>
                  </div>
                  <div class="m-sig-box" style="border-color:{c}66;">
                    <div class="m-sig-em">{s['signature_emoji']}</div>
                    <div class="m-sig-lbl">Signature Emoji</div>
                  </div>
                </div>

                <div class="kpi-grid-6">
                  <div class="kpi-box"><div class="kpi-v" style="color:{c}">{s['messages']:,}</div><div class="kpi-l">Messages ({s['share_pct']}%)</div></div>
                  <div class="kpi-box"><div class="kpi-v {yoy_cls}">{s['yoy_pct']:+.1f}%</div><div class="kpi-l">YoY (Prev: {s['prev_year_messages']:,})</div></div>
                  <div class="kpi-box"><div class="kpi-v">{s['total_words']:,}</div><div class="kpi-l">Words ({s['avg_words_per_msg']}/msg)</div></div>
                  <div class="kpi-box"><div class="kpi-v">{s['active_days']}/{total_days}</div><div class="kpi-l">Active Days ({s['active_days_pct']}%)</div></div>
                  <div class="kpi-box"><div class="kpi-v">{s['peak_hour_label']}</div><div class="kpi-l">Peak Hour ({s['night_owl_pct']}% Night)</div></div>
                  <div class="kpi-box"><div class="kpi-v" style="color:#FFD60A">{s['laughs_triggered']:,}</div><div class="kpi-l">Laughs ({s['laughs_per_100_msgs']}/100)</div></div>
                </div>

                <div class="two-col" style="margin-bottom:12px;">
                  <div class="card">
                    <div class="card-h">🎯 Signature Catchphrases <span class="muted">(Uniquely Theirs)</span></div>
                    <div class="pill-wrap">{sig_pills}</div>
                    <div class="card-h" style="margin-top:11px;">🗣️ Most Used Words</div>
                    <div class="pill-wrap">{top_w_pills}</div>
                  </div>
                  <div class="card">
                    <div class="card-h">⏰ 24-Hour Clock <span class="muted">({s['peak_weekday']} peak · {s['weekend_pct']}% wknd)</span></div>
                    {spark}
                    <div class="card-h" style="margin-top:10px;">😎 Top Emojis <span class="muted">({s['emojis_total']:,} total)</span></div>
                    <div class="m-em-row">{em_strip}</div>
                  </div>
                </div>

                <div class="two-col">
                  <div class="card">
                    <div class="card-h">🤝 Social &amp; Conversation DNA</div>
                    <div class="mini-row"><span>#1 Chat Bestie</span><strong style="color:{c}">{esc(s['bestie'])} ({s['bestie_interactions']:,})</strong></div>
                    <div class="mini-row"><span>Most Tagged By</span><strong>{esc(s['most_tagged_by'])} ({s['most_tagged_by_count']}×)</strong></div>
                    <div class="mini-row"><span>@Mentions (Recv / Sent / @all)</span><span class="mono">{s['mentions_received']} / {s['mentions_sent']} / {s['mention_all_count']}</span></div>
                    <div class="mini-row"><span>Chat Revivals / Thread Kills</span><span class="mono">{s['revivals']} / {s['thread_kills']} ({s['thread_kill_rate']}/1k)</span></div>
                    <div class="mini-row"><span>Instant Reply Rate / Avg</span><span class="mono">{s['instant_reply_pct']}% · {s['avg_reply_min']}m</span></div>
                    <div class="mini-row"><span>Longest Streak / Ghost Hiatus</span><span class="mono">{s['longest_streak_days']}d / {s['longest_ghost_days']}d</span></div>
                    <div class="mini-row"><span>Max Solo Monologue</span><span class="mono">{s['max_monologue']} in a row ({esc(s['max_monologue_date'])})</span></div>
                  </div>
                  <div class="card">
                    <div class="card-h">🔥 Chaos, Links &amp; Texting Ledger</div>
                    <div class="mini-row"><span>Rapid-Fire Burst Ratio</span><strong style="color:#FF2E93">{s['burst_ratio_pct']}% ({s['burst_msgs']:,} msgs)</strong></div>
                    <div class="mini-row"><span>Links Shared (YT / IG / Reddit)</span><span class="mono">{s['links_count']:,} ({s['youtube_links']}/{s['instagram_links']}/{s['reddit_links']})</span></div>
                    <div class="mini-row"><span>Polls Created / Meta AI Summons</span><span class="mono">{s['polls_created']} / {s['meta_ai_triggers']}</span></div>
                    <div class="mini-row"><span>Edits / Deleted Messages</span><span class="mono">{s['edits_count']:,} / {s['deletes_count']}</span></div>
                    <div class="mini-row"><span>ALL-CAPS / Questions Asked</span><span class="mono">{s['caps_count']} / {s['questions_count']:,}</span></div>
                    <div class="mini-row"><span>Vocab Richness / Laugh Style</span><span class="mono">{s['vocab_richness_mattr']}% MATTR · {esc(s['top_laugh_style'])}</span></div>
                    <div class="mini-row"><span>Longest Single Message</span><span class="mono">{s['longest_msg']['words']} words ({esc(s['longest_msg']['date'] or '—')})</span></div>
                  </div>
                </div>

                <div class="page-foot">
                  <span>{esc(m)} · Core Profile &amp; Social DNA · {esc(meta['period_label'])}</span>
                  <span>Page {p_num_1} / {total_pages}</span>
                </div>
              </div>
            </section>

            <!-- Page B: Monthly Topics, Personal Original Media Vault & Personal Cinema Profile -->
            <section class="page member-page" style="--accent:{c};">
              <div class="page-glow" style="background:radial-gradient(circle at 12% 15%, {c}30, transparent 48%), radial-gradient(circle at 88% 85%, rgba(255,46,147,0.18), transparent 46%);"></div>
              <div class="page-inner">
                <div class="top-kicker">
                  <span>{esc(m.upper())} · MONTHLY PULSE, MEDIA VAULT &amp; CINEMA (2 OF 4)</span>
                  <span>MEMBER #{s['rank']} OF {len(members)}</span>
                </div>

                <div class="card" style="margin-bottom:11px;padding:10px 12px;">
                  <div class="card-h" style="margin-bottom:5px;">📅 Month-by-Month Messages &amp; Top Topics <span class="muted">(Peak: {esc(s.get('peak_month_label','-'))} · {s.get('peak_month_messages',0):,} msgs)</span></div>
                  {m_monthly_svg}
                  <div class="m-chips-grid" style="margin-top:7px;">{m_month_chips}</div>
                </div>

                <div class="card" style="margin-bottom:11px;padding:10px 12px;">
                  <div class="card-h" style="margin-bottom:6px;">📸 Personal Original Media Vault <span class="muted">(Normal Media · View-Once Pics/Vids · Voice &amp; Video Notes)</span></div>
                  <div class="hero-stat-grid" style="grid-template-columns:repeat(4,1fr);gap:7px;margin-bottom:8px;">
                    <div class="hero-stat" style="padding:7px 9px;">
                      <div class="v" style="color:#9B5DE5;font-size:17px;">{mv.get('normal_media',0):,}</div>
                      <div class="l">Normal Media</div>
                      <div class="s">#{mv.get('normal_rank','-')} · {mv.get('normal_share_pct',0)}% · peak {esc(mv.get('peak_normal_month','—'))}</div>
                    </div>
                    <div class="hero-stat" style="padding:7px 9px;">
                      <div class="v" style="color:#FF2E93;font-size:17px;">{mv.get('view_once_pv',0):,}</div>
                      <div class="l">View-Once Pic/Vid</div>
                      <div class="s">#{mv.get('view_once_rank','-')} · {mv.get('secrecy_pct',0)}% secrecy · {esc(mv.get('peak_vo_month','—'))}</div>
                    </div>
                    <div class="hero-stat" style="padding:7px 9px;">
                      <div class="v" style="color:#FFD60A;font-size:17px;">{mv.get('view_once_vn',0)}</div>
                      <div class="l">View-Once VNs</div>
                      <div class="s">{esc(vo_vn_dates_txt[:28])}</div>
                    </div>
                    <div class="hero-stat" style="padding:7px 9px;">
                      <div class="v" style="color:#00E5FF;font-size:17px;">{mv.get('video_notes',0)} / {mv.get('confirmed_vn',0)}</div>
                      <div class="l">Vid Notes / VNs</div>
                      <div class="s">{mv.get('vn_mentions',0)} VN mentions · {esc(vid_dates_txt[:18])}</div>
                    </div>
                  </div>
                  {m_media_svg}
                </div>

                <div class="card" style="padding:10px 12px;">
                  <div class="card-h" style="margin-bottom:6px;">🎬 Personal Cinema &amp; Pop-Culture Profile <span class="muted">(Rank #{mc.get('cinema_rank','-')} Cinephile)</span></div>
                  <div class="two-col">
                    <div>
                      <div class="mini-row"><span>Total Cinema &amp; Show Msgs</span><strong style="color:#FFD60A">{mc.get('cinema_msgs',0):,} msgs</strong></div>
                      <div class="mini-row"><span>Ticket / Booking Logistics</span><span class="mono">{mc.get('booking_msgs',0)} msgs</span></div>
                      <div class="mini-row"><span>Screen Snob (PCX/IMAX/4DX)</span><span class="mono">{mc.get('screen_snob_msgs',0)} msgs</span></div>
                      <div class="mini-row"><span>Film Critic (Reviews/Trailers)</span><span class="mono">{mc.get('critic_msgs',0)} msgs</span></div>
                    </div>
                    <div>
                      <div class="muted" style="font-size:9px;font-weight:700;margin-bottom:6px;text-transform:uppercase;">Top Talked-About Franchises &amp; Titles</div>
                      <div class="pill-wrap">{m_cine_pills}</div>
                    </div>
                  </div>
                </div>

                <div class="page-foot">
                  <span>{esc(m)} · Monthly Topics, Media Vault &amp; Cinema · {esc(meta['period_label'])}</span>
                  <span>Page {p_num_2} / {total_pages}</span>
                </div>
              </div>
            </section>

            <!-- Page C: Monthly Stories Part 1 (Months 1-6) -->
            <section class="page member-page" style="--accent:{c};">
              <div class="page-glow" style="background:radial-gradient(circle at 85% 12%, {c}2C, transparent 48%), radial-gradient(circle at 15% 88%, rgba(0,229,255,0.16), transparent 46%);"></div>
              <div class="page-inner">
                <div class="top-kicker">
                  <span>{esc(m.upper())} · YEAR IN STORIES: {esc(h1_span)} (3 OF 4)</span>
                  <span>MEMBER #{s['rank']} OF {len(members)}</span>
                </div>
                <h2 class="page-title" style="font-size:22px;margin-bottom:3px;">📖 {esc(short_name(m))}’s Month-by-Month Deep Dive <span style="color:{c}">({esc(h1_span)})</span></h2>
                <p class="page-sub" style="margin-bottom:10px;">What {esc(short_name(m))} actually talked about, debated, planned, and lived through in the first half of the year.</p>

                <div class="story-grid-6">{render_story_cards(h1_months)}</div>

                <div class="page-foot">
                  <span>{esc(m)} · Monthly Stories Part 1 · {esc(meta['period_label'])}</span>
                  <span>Page {p_num_3} / {total_pages}</span>
                </div>
              </div>
            </section>

            <!-- Page D: Monthly Stories Part 2 (Months 7-12) -->
            <section class="page member-page" style="--accent:{c};">
              <div class="page-glow" style="background:radial-gradient(circle at 15% 15%, {c}2C, transparent 48%), radial-gradient(circle at 85% 85%, rgba(255,214,10,0.16), transparent 46%);"></div>
              <div class="page-inner">
                <div class="top-kicker">
                  <span>{esc(m.upper())} · YEAR IN STORIES: {esc(h2_span)} (4 OF 4)</span>
                  <span>MEMBER #{s['rank']} OF {len(members)}</span>
                </div>
                <h2 class="page-title" style="font-size:22px;margin-bottom:3px;">📖 {esc(short_name(m))}’s Month-by-Month Deep Dive <span style="color:{c}">({esc(h2_span)})</span></h2>
                <p class="page-sub" style="margin-bottom:10px;">The second half of the year — every highlight, obsession, and defining message from {esc(h2_span)}.</p>

                <div class="story-grid-6">{render_story_cards(h2_months)}</div>

                <div class="page-foot">
                  <span>{esc(m)} · Monthly Stories Part 2 · {esc(meta['period_label'])}</span>
                  <span>Page {p_num_4} / {total_pages}</span>
                </div>
              </div>
            </section>
            """
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<title>{esc(group_name)} Wrapped {wrap_year}</title>
<style>
  @page {{
    size: A4 portrait;
    margin: 0;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    background: #08090E;
    color: #F8FAFC;
    font-family: "IBM Plex Sans", "Segoe UI", "Noto Sans", "Apple Color Emoji", "Segoe UI Emoji", "Noto Color Emoji", sans-serif;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }}
  .mono {{ font-family: "IBM Plex Mono", "DM Mono", monospace; }}
  .muted {{ color: #94A3B8; }}
  .pos {{ color: #1DB954; font-weight: 700; }}
  .neg {{ color: #FF4D6D; font-weight: 700; }}

  .page {{
    width: 210mm;
    height: 297mm;
    position: relative;
    overflow: hidden;
    page-break-after: always;
    background: #090B12;
  }}
  .page:last-child {{ page-break-after: auto; }}
  .page-glow {{
    position: absolute;
    inset: 0;
    pointer-events: none;
  }}
  .page-inner {{
    position: relative;
    z-index: 2;
    height: 297mm;
    padding: 13mm 14mm 18mm 14mm;
    display: block;
  }}
  .top-kicker {{
    display: flex;
    justify-content: space-between;
    font-size: 8.5px;
    font-weight: 700;
    letter-spacing: 1.6px;
    color: #94A3B8;
    text-transform: uppercase;
    margin-bottom: 10px;
  }}
  .page-title {{
    font-size: 25px;
    font-weight: 800;
    letter-spacing: -0.6px;
    line-height: 1.1;
    margin-bottom: 4px;
  }}
  .page-sub {{
    font-size: 11px;
    color: #94A3B8;
    margin-bottom: 14px;
  }}
  .page-foot {{
    position: absolute;
    left: 14mm;
    right: 14mm;
    bottom: 9.5mm;
    padding-top: 7px;
    border-top: 1px solid #1E2436;
    display: flex;
    justify-content: space-between;
    font-size: 8.5px;
    color: #64748B;
  }}

  /* Cover */
  .cover-tag {{
    display: inline-block;
    padding: 5px 12px;
    border-radius: 99px;
    background: rgba(29,185,84,0.16);
    border: 1px solid #1DB954;
    color: #1DB954;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1.8px;
    margin-bottom: 16px;
  }}
  .cover-h1 {{
    font-size: 46px;
    font-weight: 900;
    line-height: 1.02;
    letter-spacing: -1.5px;
    margin-bottom: 10px;
  }}
  .cover-grad {{
    color: #1DB954;
  }}
  .cover-sub {{
    font-size: 13.5px;
    color: #CBD5E1;
    margin-bottom: 22px;
    max-width: 90%;
  }}
  .hero-stat-grid {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 10px;
    margin-bottom: 16px;
  }}
  .hero-stat {{
    background: rgba(20, 24, 38, 0.88);
    border: 1px solid #262E45;
    border-radius: 14px;
    padding: 14px 14px;
  }}
  .hero-stat .v {{
    font-size: 26px;
    font-weight: 800;
    letter-spacing: -0.8px;
    line-height: 1.1;
  }}
  .hero-stat .l {{
    font-size: 10px;
    color: #94A3B8;
    margin-top: 4px;
    text-transform: uppercase;
    letter-spacing: 0.7px;
  }}
  .hero-stat .s {{
    font-size: 9.5px;
    color: #CBD5E1;
    margin-top: 3px;
  }}
  .cast-strip {{
    background: rgba(18, 22, 35, 0.85);
    border: 1px solid #232A40;
    border-radius: 14px;
    padding: 13px 15px;
    margin-top: 6px;
  }}
  .cast-grid {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 8px;
    margin-top: 9px;
  }}
  .cast-pill {{
    background: #111522;
    border-left: 3px solid #1DB954;
    border-radius: 8px;
    padding: 7px 9px;
  }}
  .cast-pill .cn {{ font-size: 10.5px; font-weight: 700; }}
  .cast-pill .ca {{ font-size: 8.8px; color: #94A3B8; margin-top: 2px; }}

  /* Cards & Grids */
  .card {{
    background: rgba(18, 22, 35, 0.9);
    border: 1px solid #232A40;
    border-radius: 12px;
    padding: 11px 13px;
  }}
  .card-h {{
    font-size: 11.5px;
    font-weight: 700;
    color: #F1F5F9;
    margin-bottom: 8px;
    letter-spacing: -0.1px;
  }}
  .two-col {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 11px;
    align-items: stretch;
    flex-shrink: 0;
  }}
  .three-col {{
    display: grid;
    grid-template-columns: 1fr 1fr 1fr;
    gap: 10px;
    align-items: stretch;
    flex-shrink: 0;
  }}
  .page-social .two-col {{ align-items: start; }}
  .page-social .three-col {{ align-items: start; }}
  .page-social .card {{ padding: 9px 11px; }}
  .mini-row {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 10px;
    padding: 4.5px 0;
    border-bottom: 1px solid #1A2033;
    gap: 8px;
  }}
  .mini-row:last-child {{ border-bottom: none; }}

  /* Leaderboard bars */
  .bar-row {{
    display: flex;
    align-items: center;
    gap: 10px;
    margin-bottom: 9px;
  }}
  .bar-rank {{
    width: 44px;
    font-size: 11px;
    font-weight: 800;
    font-family: "IBM Plex Mono", monospace;
    color: #E2E8F0;
  }}
  .bar-main {{ flex: 1; }}
  .bar-head {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    font-size: 10.5px;
    margin-bottom: 4px;
  }}
  .bar-name {{ font-weight: 700; }}
  .arch-chip {{
    font-size: 8.3px;
    font-weight: 600;
    padding: 1.5px 6px;
    border: 1px solid #334155;
    border-radius: 99px;
    margin-left: 4px;
  }}
  .bar-val {{ font-size: 9.8px; font-family: "IBM Plex Mono", monospace; }}
  .bar-track {{
    height: 10px;
    background: #141928;
    border-radius: 99px;
    overflow: hidden;
  }}
  .bar-fill {{
    height: 100%;
    border-radius: 99px;
  }}

  /* Weekday vertical bars */
  .wd-wrap {{
    display: flex;
    justify-content: space-between;
    align-items: flex-end;
    height: 115px;
    padding-top: 8px;
    gap: 8px;
  }}
  .wd-col {{
    flex: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    height: 100%;
  }}
  .wd-num {{ font-size: 8.5px; color: #94A3B8; font-family: "IBM Plex Mono", monospace; margin-bottom: 4px; }}
  .wd-track {{
    flex: 1;
    width: 24px;
    background: #141928;
    border-radius: 6px;
    display: flex;
    align-items: flex-end;
    overflow: hidden;
  }}
  .wd-fill {{ width: 100%; border-radius: 6px; }}
  .wd-lbl {{ font-size: 9.5px; font-weight: 700; margin-top: 5px; color: #CBD5E1; }}

  /* Busiest days & months */
  .day-card {{
    background: #111524;
    border: 1px solid #22293F;
    border-radius: 9px;
    padding: 7px 10px;
    margin-bottom: 6px;
  }}
  .day-top {{ display: flex; justify-content: space-between; font-size: 10.5px; font-weight: 700; }}
  .day-cnt {{ color: #FF2E93; font-family: "IBM Plex Mono", monospace; }}
  .day-sub {{ font-size: 9.3px; color: #94A3B8; margin-top: 2px; }}
  .topic-pill {{ color: #00E5FF; font-family: "IBM Plex Mono", monospace; }}
  .m-chips-grid {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 5px;
  }}
  .m-chips-grid-4 {{
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 4.5px;
  }}
  .m-chip {{
    background: #111524;
    border: 1px solid #1F263B;
    border-radius: 7px;
    padding: 4.5px 7px;
    font-size: 8.5px;
  }}
  .m-lbl {{ font-weight: 700; color: #E2E8F0; }}
  .m-mvp {{ font-weight: 700; margin-left: 3px; }}
  .m-top {{ display: block; color: #94A3B8; font-size: 8px; margin-top: 1px; }}

  /* Words & Emojis */
  .word-cloud {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    align-items: center;
  }}
  .word-pill {{
    background: #121726;
    border: 1px solid #334155;
    border-radius: 99px;
    padding: 3px 9px;
    font-weight: 700;
    color: #F8FAFC;
  }}
  .word-pill small {{ font-size: 8.5px; color: #94A3B8; font-family: "IBM Plex Mono", monospace; margin-left: 2px; }}
  .emoji-grid {{
    display: grid;
    grid-template-columns: repeat(6, 1fr);
    gap: 7px;
  }}
  .emoji-tile {{
    background: #121726;
    border: 1px solid #232B42;
    border-radius: 10px;
    padding: 7px 4px;
    text-align: center;
  }}
  .em-glyph {{ font-size: 20px; line-height: 1.2; }}
  .em-cnt {{ font-size: 9px; color: #CBD5E1; font-family: "IBM Plex Mono", monospace; margin-top: 3px; }}
  .quote-box {{
    background: #101422;
    border-left: 3px solid #9B5DE5;
    padding: 9px 11px;
    border-radius: 8px;
    font-size: 9.5px;
    color: #CBD5E1;
    line-height: 1.45;
  }}

  .clean-badge {{
    display: inline-block;
    font-size: 7.5px;
    background: rgba(29,185,84,0.18);
    color: #1DB954;
    border: 1px solid #1DB954;
    border-radius: 99px;
    padding: 1px 5px;
    margin-left: 3px;
  }}

  /* Crowns & Polls */
  .crowns-grid {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 8px;
  }}
  .crown-card {{
    display: flex;
    align-items: center;
    gap: 8px;
    background: #111524;
    border: 1px solid #232A40;
    border-radius: 9px;
    padding: 8px 9px;
  }}
  .crown-ic {{ font-size: 17px; }}
  .crown-t {{ font-size: 8.8px; color: #94A3B8; text-transform: uppercase; letter-spacing: 0.5px; }}
  .crown-w {{ font-size: 10.5px; font-weight: 700; margin-top: 2px; }}
  .poll-card {{
    background: #111524;
    border: 1px solid #22293F;
    border-radius: 8px;
    padding: 7px 10px;
    margin-bottom: 6px;
  }}
  .poll-q {{ font-size: 10.3px; font-weight: 700; color: #F8FAFC; }}
  .poll-meta {{ font-size: 9px; color: #94A3B8; margin-top: 2px; }}

  .cat-tag {{
    display: inline-block;
    font-size: 7.5px;
    font-weight: 700;
    padding: 0.5px 5px;
    border-radius: 99px;
    border: 1px solid #334155;
    margin-left: 3px;
    text-transform: uppercase;
  }}
  /* Superlatives Grid */
  .sup-grid {{
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 9px;
  }}
  .sup-card {{
    background: rgba(18, 22, 35, 0.92);
    border: 1px solid #242C44;
    border-radius: 10px;
    padding: 11px 10px;
    min-height: 148px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
  }}
  .sup-top {{ display: flex; align-items: center; gap: 5px; }}
  .sup-ic {{ font-size: 14px; }}
  .sup-title {{ font-size: 8.5px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.4px; color: #94A3B8; line-height: 1.2; }}
  .sup-winner {{ font-size: 11.5px; font-weight: 800; color: #FFFFFF; margin-top: 5px; line-height: 1.15; }}
  .sup-metric {{ font-size: 11px; font-weight: 800; color: #1DB954; font-family: "IBM Plex Mono", monospace; margin-top: 3px; }}
  .sup-sub {{ font-size: 8px; color: #94A3B8; margin-top: 2px; line-height: 1.25; }}

  /* Individual Member Pages */
  .m-hero {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 14px;
    margin-bottom: 13px;
  }}
  .m-hero-left {{ flex: 1; }}
  .m-badge {{
    display: inline-block;
    padding: 4px 10px;
    border-radius: 99px;
    font-size: 10px;
    font-weight: 700;
    margin-bottom: 7px;
  }}
  .m-name {{
    font-size: 30px;
    font-weight: 900;
    letter-spacing: -0.9px;
    line-height: 1.05;
    margin-bottom: 6px;
  }}
  .m-bio {{ font-size: 10.5px; color: #CBD5E1; line-height: 1.4; }}
  .m-sig-box {{
    width: 92px;
    text-align: center;
    background: #121626;
    border: 1px solid #334155;
    border-radius: 14px;
    padding: 10px 8px;
  }}
  .m-sig-em {{ font-size: 32px; line-height: 1.15; }}
  .m-sig-lbl {{ font-size: 8px; color: #94A3B8; text-transform: uppercase; letter-spacing: 0.6px; margin-top: 4px; }}
  .kpi-grid-6 {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 8px;
    margin-bottom: 12px;
  }}
  .kpi-box {{
    background: #121626;
    border: 1px solid #242C44;
    border-radius: 10px;
    padding: 9px 11px;
  }}
  .kpi-v {{ font-size: 19px; font-weight: 800; font-family: "IBM Plex Mono", monospace; line-height: 1.1; }}
  .kpi-l {{ font-size: 8.8px; color: #94A3B8; margin-top: 3px; }}
  .pill-wrap {{ display: flex; flex-wrap: wrap; gap: 5px; }}
  .sig-pill {{
    background: #111524;
    border: 1px solid #334155;
    border-radius: 99px;
    padding: 3px 8px;
    font-size: 9.5px;
  }}
  .sig-pill small {{ color: #94A3B8; font-family: "IBM Plex Mono", monospace; font-size: 8.2px; }}
  .raw-pill {{
    background: #0F1320;
    border: 1px solid #22293E;
    border-radius: 99px;
    padding: 2.5px 7.5px;
    font-size: 9px;
    color: #CBD5E1;
  }}
  .raw-pill small {{ color: #64748B; font-family: "IBM Plex Mono", monospace; font-size: 8px; }}
  .m-em-row {{ display: flex; gap: 8px; }}
  .m-em {{
    flex: 1;
    background: #101422;
    border: 1px solid #22293F;
    border-radius: 9px;
    padding: 6px 4px;
    text-align: center;
  }}
  .m-em span {{ display: block; font-size: 18px; }}
  .m-em small {{ font-size: 8.5px; color: #94A3B8; font-family: "IBM Plex Mono", monospace; }}

  /* Monthly Stories 2x3 Magazine Spread */
  .story-grid-6 {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 10px;
  }}
  .story-card {{
    background: rgba(17, 21, 35, 0.94);
    border: 1px solid #252E47;
    border-radius: 12px;
    padding: 11px 12px;
    min-height: 248px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
  }}
  .story-head {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 5px;
  }}
  .story-month {{
    font-size: 10.5px;
    font-weight: 800;
    letter-spacing: 0.7px;
    text-transform: uppercase;
  }}
  .story-cnt {{
    font-size: 9px;
    color: #94A3B8;
  }}
  .story-title {{
    font-size: 12.2px;
    font-weight: 800;
    color: #FFFFFF;
    margin-bottom: 6px;
    line-height: 1.2;
  }}
  .story-body {{
    font-size: 9.7px;
    color: #CBD5E1;
    line-height: 1.48;
  }}
  .story-quote {{
    margin-top: 8px;
    padding: 5px 8px;
    background: #0F1320;
    border-left: 2.5px solid #1DB954;
    border-radius: 5px;
    font-size: 8.4px;
    color: #94A3B8;
    font-style: italic;
    line-height: 1.35;
  }}
</style>
</head>
<body>

<!-- PAGE 1: COVER -->
<section class="page">
  <div class="page-glow" style="background:radial-gradient(circle at 85% 15%, rgba(29,185,84,0.28), transparent 48%), radial-gradient(circle at 15% 82%, rgba(255,46,147,0.24), transparent 48%), radial-gradient(circle at 55% 50%, rgba(0,229,255,0.12), transparent 55%);"></div>
  <div class="page-inner">
    <div class="top-kicker">
      <span>WHATSAPP GROUP WRAPPED · UNFILTERED EDITION</span>
      <span>{esc(meta['period_label'])}</span>
    </div>

    <div style="margin-top:14px;">
      <div class="cover-tag">{esc(years_span)} ANNUAL RECAP</div>
      <h1 class="cover-h1">{format_cover_title(group_name)}</h1>
      <p class="cover-sub">{total_days} days of late-night debates, chaotic group polls, legendary hot takes, and unforgettable group chat moments — dissected down to the last emoji.</p>
    </div>

    <div class="hero-stat-grid">
      <div class="hero-stat">
        <div class="v" style="color:#1DB954">{g['total_messages']:,}</div>
        <div class="l">Total Messages</div>
        <div class="s">{g['avg_msgs_per_day']}/day · <span class="{'pos' if g['yoy_pct']>=0 else 'neg'}">{g['yoy_pct']:+.1f}% vs {prev_yr_short}</span></div>
      </div>
      <div class="hero-stat">
        <div class="v" style="color:#00E5FF">{g['total_words']:,}</div>
        <div class="l">Words Typed</div>
        <div class="s">≈ {g['novels_equivalent']} Harry Potter novels</div>
      </div>
      <div class="hero-stat">
        <div class="v" style="color:#FF2E93">{g['total_emojis']:,}</div>
        <div class="l">Emojis Dropped</div>
        <div class="s">Top: {g['top_emojis'][0]['emoji'] if g['top_emojis'] else '😂'} ({g['top_emojis'][0]['count'] if g['top_emojis'] else 0:,}×)</div>
      </div>
      <div class="hero-stat">
        <div class="v" style="color:#FFD60A">{g['longest_streak_days']} days</div>
        <div class="l">Longest Streak</div>
        <div class="s">{esc(g['longest_streak_range'])}</div>
      </div>
      <div class="hero-stat">
        <div class="v" style="color:#9B5DE5">{orig_media.get('total_all_media', g['total_media']):,}</div>
        <div class="l">Original Media</div>
        <div class="s">{orig_media.get('total_view_once_pv', 0):,} view-once · {g['total_links']:,} links</div>
      </div>
      <div class="hero-stat">
        <div class="v" style="color:#FF6B35">{g['peak_hour_label']}</div>
        <div class="l">Peak Chaos Hour</div>
        <div class="s">Busiest day: {g['peak_weekday']} · {g['total_polls']} polls</div>
      </div>
    </div>

    <div class="cast-strip">
      <div class="card-h" style="margin-bottom:2px;">🏆 The {wrap_year} Cast &amp; Their Archetypes</div>
      <div class="cast-grid">
        {''.join(f'<div class="cast-pill" style="border-left-color:{ms_map[m]["color"]}"><div class="cn">#{ms_map[m]["rank"]} {esc(m)}</div><div class="ca">{ms_map[m]["archetype_icon"]} {esc(ms_map[m]["archetype"])}</div></div>' for m in members)}
      </div>
    </div>

    <div class="page-foot">
      <span>Generated from {esc(source_file)} · Plus {meta_ai['messages']} Meta AI cameos</span>
      <span>Page 1 / {total_pages}</span>
    </div>
  </div>
</section>

<!-- PAGE 2: TOP YAPPERS & YOY -->
<section class="page">
  <div class="page-glow" style="background:radial-gradient(circle at 90% 10%, rgba(29,185,84,0.2), transparent 45%);"></div>
  <div class="page-inner">
    <div class="top-kicker"><span>VOLUME &amp; YEAR-OVER-YEAR SHAKEUP</span><span>CHAPTER 01</span></div>
    <h2 class="page-title">The Top Yappers Leaderboard</h2>
    <p class="page-sub">Ranked by message volume from {esc(cur_months_lbl)}, compared apples-to-apples against {esc(prev_period_lbl)} ({g['prev_year_messages']:,} → {g['total_messages']:,} msgs).</p>

    <div class="card" style="margin-bottom:13px;">
      {''.join(yapper_rows)}
    </div>

    <div class="three-col">
      <div class="card" style="border-color:#1DB95466;">
        <div class="card-h" style="color:#1DB954">{yoy_top_title}</div>
        <div style="font-size:16px;font-weight:800;">{esc(yoy_top['name'])}</div>
        <div class="mono {'pos' if yoy_top['yoy_pct']>=0 else 'neg'}" style="font-size:20px;margin:4px 0;">{yoy_top['yoy_pct']:+.1f}%</div>
        <div class="muted" style="font-size:9.5px;">{yoy_top['prev_year_messages']:,} → {yoy_top['messages']:,} msgs · Rank delta {yoy_top['rank_delta']:+d}</div>
      </div>
      <div class="card" style="border-color:#FF4D6D66;">
        <div class="card-h" style="color:#FF4D6D">📉 Biggest Fall-Off</div>
        <div style="font-size:16px;font-weight:800;">{esc(yoy_bot['name'])}</div>
        <div class="mono neg" style="font-size:20px;margin:4px 0;">{yoy_bot['yoy_pct']:+.1f}%</div>
        <div class="muted" style="font-size:9.5px;">{yoy_bot['prev_year_messages']:,} → {yoy_bot['messages']:,} msgs · Longest ghost: {yoy_bot['longest_ghost_days']}d</div>
      </div>
      <div class="card" style="border-color:#00E5FF66;">
        <div class="card-h" style="color:#00E5FF">{crown_heading}</div>
        <div style="font-size:16px;font-weight:800;">{esc(cur_champ)}</div>
        <div class="mono" style="font-size:20px;margin:4px 0;color:#00E5FF">{crown_badge}</div>
        <div class="muted" style="font-size:9.5px;">{esc(crown_desc)}</div>
      </div>
    </div>

    <div class="page-foot">
      <span>{esc(group_name)} Wrapped {wrap_year}</span>
      <span>Page 2 / {total_pages}</span>
    </div>
  </div>
</section>

<!-- PAGE 3: TIME & RHYTHM -->
<section class="page">
  <div class="page-glow" style="background:radial-gradient(circle at 85% 20%, rgba(0,229,255,0.2), transparent 45%);"></div>
  <div class="page-inner">
    <div class="top-kicker"><span>CLOCK &amp; ACTIVITY HEATMAP</span><span>CHAPTER 02</span></div>
    <h2 class="page-title">When The Group Comes Alive</h2>
    <p class="page-sub">The boys hit peak velocity at <strong style="color:#FF2E93">{g['peak_hour_label']}</strong> and dominate on <strong style="color:#00E5FF">{g['peak_weekday']}s</strong> — here is the full 24-hour pulse.</p>

    <div class="card" style="margin-bottom:11px;">
      <div class="card-h">⏰ 24-Hour Activity Curve (All {g['total_messages']:,} Messages)</div>
      {svg_hourly_chart(g['hours'], color="#1DB954", width=660, height=150)}
    </div>

    <div class="card" style="margin-bottom:11px;">
      <div class="card-h">🔥 7 × 24 Day-by-Hour Intensity Heatmap</div>
      {svg_heatmap_7x24(g['heatmap_7x24'], g['weekday_names'], width=660, height=175)}
    </div>

    <div class="three-col">
      <div class="card">
        <div class="card-h">📅 Messages by Weekday</div>
        {wd_svg}
      </div>
      <div class="card">
        <div class="card-h">🦉 Top Night Owls (12a–6a)</div>
        {night_rows}
      </div>
      <div class="card">
        <div class="card-h">🌅 Top Early Birds (6a–11a)</div>
        {early_rows}
      </div>
    </div>

    <div class="page-foot">
      <span>{esc(group_name)} Wrapped {wrap_year}</span>
      <span>Page 3 / {total_pages}</span>
    </div>
  </div>
</section>

<!-- PAGE 4: MONTHLY TIMELINE & BUSIEST DAYS -->
<section class="page">
  <div class="page-glow" style="background:radial-gradient(circle at 12% 18%, rgba(255,46,147,0.2), transparent 48%);"></div>
  <div class="page-inner">
    <div class="top-kicker"><span>TIMELINE, PEAKS &amp; GRAVEYARDS</span><span>CHAPTER 03</span></div>
    <h2 class="page-title">The Year in Motion &amp; Days It Exploded</h2>
    <p class="page-sub">Peaking at <strong>{busiest_day['messages']:,} messages</strong> on {esc(busiest_day['date_pretty'])} — balanced by a {longest_sil_txt} silence that briefly flatlined the chat.</p>

    <div class="card" style="margin-bottom:11px;">
      <div class="card-h">📈 Monthly Volume &amp; Monthly MVP ({esc(month_range_short)})</div>
      {svg_monthly_timeline(g['monthly_timeline'], width=660, height=172)}
      <div class="m-chips-grid" style="margin-top:8px;">{month_chips}</div>
    </div>

    <div class="two-col">
      <div class="card">
        <div class="card-h">💥 Top 5 Days The Chat Exploded</div>
        {busiest_cards}
      </div>
      <div class="card">
        <div class="card-h">🪦 Longest Chat Silences (≥4h Gaps)</div>
        {silence_rows}
        <div class="quote-box" style="margin-top:10px;border-left-color:#1DB954;">
          <strong>🔥 Active Streak Record:</strong> The group texted for <strong>{g['longest_streak_days']} consecutive days</strong> ({esc(g['longest_streak_range'])}) without missing a single day — active on <strong>{g['active_days']} / {total_days}</strong> days!
        </div>
      </div>
    </div>

    <div class="page-foot">
      <span>{esc(group_name)} Wrapped {wrap_year}</span>
      <span>Page 4 / {total_pages}</span>
    </div>
  </div>
</section>

<!-- PAGE 5: WORDS & EMOJIS -->
<section class="page">
  <div class="page-glow" style="background:radial-gradient(circle at 82% 85%, rgba(155,93,229,0.24), transparent 48%);"></div>
  <div class="page-inner">
    <div class="top-kicker"><span>VOCABULARY, SLANG &amp; EMOJI DNA</span><span>CHAPTER 04</span></div>
    <h2 class="page-title">How The Group Actually Talks</h2>
    <p class="page-sub">{g['total_words']:,} words ({g['novels_equivalent']} Harry Potter novels) and {g['total_emojis']:,} emojis — completely uncensored, boilerplate stripped.</p>

    <div class="card" style="margin-bottom:11px;">
      <div class="card-h">🗣️ Top 26 Most Used Group Words (Uncensored)</div>
      <div class="word-cloud">{word_pills}</div>
    </div>

    <div class="card" style="margin-bottom:11px;">
      <div class="card-h">😭 Top 12 Group Emojis ({g['total_emojis']:,} total)</div>
      <div class="emoji-grid">{emoji_tiles}</div>
    </div>

    <div class="two-col">
      <div class="card">
        <div class="card-h">🧠 Vocabulary Richness (Volume-Fair MATTR)</div>
        {vocab_rows}
      </div>
      <div class="card">
        <div class="card-h">📜 Longest Single Message ("Wall of Text")</div>
        <div style="font-size:11px;font-weight:800;color:#9B5DE5;margin-bottom:5px;">{esc(wot['member'])} · {wot['words']} words ({esc(wot['date'])})</div>
        <div class="quote-box">“{esc(wot['snippet'])}”</div>
      </div>
    </div>

    <div class="page-foot">
      <span>{esc(group_name)} Wrapped {wrap_year}</span>
      <span>Page 5 / {total_pages}</span>
    </div>
  </div>
</section>

<!-- PAGE 6: SOCIAL GRAPH & MENTIONS -->
<section class="page page-social">
  <div class="page-glow" style="background:radial-gradient(circle at 15% 20%, rgba(58,134,255,0.22), transparent 48%);"></div>
  <div class="page-inner">
    <div class="top-kicker"><span>SOCIAL GRAPH &amp; DYNAMICS</span><span>CHAPTER 05</span></div>
    <h2 class="page-title">Bestie Pairs, Reply Matrix &amp; @Mentions</h2>
    <p class="page-sub">Who talks to whom within 5-minute reply windows, who resurrects dead chats, who kills them, and who abuses @all.</p>

    <div class="two-col" style="margin-bottom:11px;">
      <div class="card">
        <div class="card-h">🕸️ {len(members)} × {len(members)} Reply Interaction Matrix (Row → Col)</div>
        {svg_interaction_matrix(g['interaction_matrix'], members, width=370, height=275)}
      </div>
      <div class="card">
        <div class="card-h">💞 Top 6 Power Duos</div>
        {duo_rows}
        <div class="card-h" style="margin-top:10px;">⚡ Fastest Instant Repliers</div>
        {''.join(f'<div class="mini-row" style="padding:3.8px 0;"><span>{i+1}. {esc(short_name(m))}</span><span class="mono" style="color:#1DB954">{ms_map[m]["instant_reply_pct"]}% instant · {ms_map[m]["avg_reply_min"]}m avg</span></div>' for i, m in enumerate(fast_sorted[:5]))}
      </div>
    </div>

    <div class="three-col" style="margin-bottom:11px;">
      <div class="card">
        <div class="card-h">⚡ Chat Revivalists (4h+)</div>
        {''.join(f'<div class="mini-row" style="padding:4px 0;"><span>{i+1}. {esc(short_name(m))}</span><span class="mono" style="color:#1DB954">{ms_map[m]["revivals"]}</span></div>' for i, m in enumerate(rev_sorted[:5]))}
      </div>
      <div class="card">
        <div class="card-h">🪦 Thread Killers (per 1k)</div>
        {''.join(f'<div class="mini-row" style="padding:4px 0;"><span>{i+1}. {esc(short_name(m))}</span><span class="mono" style="color:#FF4D6D">{ms_map[m]["thread_kill_rate"]}/1k ({ms_map[m]["thread_kills"]})</span></div>' for i, m in enumerate(kill_sorted[:5]))}
      </div>
      <div class="card">
        <div class="card-h">🧲 Most @Summoned / @all</div>
        {''.join(f'<div class="mini-row" style="padding:4px 0;"><span>{i+1}. {esc(short_name(m))}</span><span class="mono">{ms_map[m]["mentions_received"]} tags · {ms_map[m]["mention_all_count"]} @all</span></div>' for i, m in enumerate(ment_recv[:5]))}
      </div>
    </div>

    <div class="two-col">
      <div class="card">
        <div class="card-h">📌 Group Pins &amp; Description Edits</div>
        <div class="mini-row"><span>Total Pinned Messages</span><span class="mono" style="color:#FFD60A">{sum(x['count'] for x in g['pins_by_user'])} pins</span></div>
        <div class="mini-row"><span>Group Description Changes</span><span class="mono" style="color:#00E5FF">{sum(x['count'] for x in g['desc_changes_by_user'])} edits</span></div>
        <div class="mini-row"><span>Admin Settings / Power Plays</span><span class="mono" style="color:#FF2E93">{g['admin_drama_count']} events</span></div>
      </div>
      <div class="card">
        <div class="card-h">{'🔔 Top @all Abusers' if has_mention_all else '🔔 Top @Taggers (Sent)'}</div>
        {''.join(
            f'<div class="mini-row"><span>{i+1}. {esc(short_name(m))}</span><span class="mono" style="color:#FF6B35">{ms_map[m]["mention_all_count"]}× @all · {ms_map[m]["mentions_sent"]} total tags</span></div>'
            if has_mention_all
            else f'<div class="mini-row"><span>{i+1}. {esc(short_name(m))}</span><span class="mono" style="color:#FF6B35">{ms_map[m]["mentions_sent"]:,} tags sent</span></div>'
            for i, m in enumerate((ment_all if has_mention_all else ment_sent)[:3])
        )}
      </div>
    </div>

    <div class="page-foot">
      <span>{esc(group_name)} Wrapped {wrap_year}</span>
      <span>Page 6 / {total_pages}</span>
    </div>
  </div>
</section>

<!-- PAGE 7: COMEDY, CHAOS & META AI -->
<section class="page">
  <div class="page-glow" style="background:radial-gradient(circle at 85% 25%, rgba(255,214,10,0.2), transparent 46%);"></div>
  <div class="page-inner">
    <div class="top-kicker"><span>COMEDY, CHAOS &amp; BOT CAMEO</span><span>CHAPTER 06</span></div>
    <h2 class="page-title">Who's Funniest, Loudest &amp; Most Chaotic</h2>
    <p class="page-sub">Data-backed comedy sniper score (laughs triggered in the next 3 messages), edits, deletions, monologues, and Meta AI.</p>

    <div class="two-col" style="margin-bottom:11px;">
      <div class="card">
        <div class="card-h">😂 Comedy Sniper Leaderboard (Laughs Triggered / 100 Msgs)</div>
        {laugh_rows}
      </div>
      <div class="card">
        <div class="card-h">✏️ Perfectionists (Most Edits: {g['total_edits']:,})</div>
        {''.join(f'<div class="mini-row"><span>{i+1}. {esc(short_name(m))}</span><span class="mono" style="color:#00E5FF">{ms_map[m]["edits_count"]:,} ({ms_map[m]["edit_pct"]}%)</span></div>' for i, m in enumerate(edits_sorted[:5]))}
        <div class="card-h" style="margin-top:11px;">🕵️ FBI Redacted (Most Deleted: {g['total_deletes']})</div>
        {''.join(f'<div class="mini-row"><span>{i+1}. {esc(short_name(m))}</span><span class="mono" style="color:#FF4D6D">{ms_map[m]["deletes_count"]} deleted</span></div>' for i, m in enumerate(dels_sorted[:5]))}
      </div>
    </div>

    <div class="two-col" style="margin-bottom:11px;">
      <div class="card">
        <div class="card-h">📢 ALL-CAPS Shouters</div>
        {''.join(f'<div class="mini-row"><span>{i+1}. {esc(short_name(m))}</span><span class="mono" style="color:#FF6B35">{ms_map[m]["caps_count"]} loud msgs</span></div>' for i, m in enumerate(caps_sorted[:5]))}
      </div>
      <div class="card">
        <div class="card-h">🎤 Solo Monologue Records (Consecutive Msgs)</div>
        {''.join(f'<div class="mini-row"><span>{i+1}. {esc(short_name(m))}</span><span class="mono" style="color:#9B5DE5">{ms_map[m]["max_monologue"]} in a row ({esc(ms_map[m]["max_monologue_date"])})</span></div>' for i, m in enumerate(mono_sorted[:5]))}
      </div>
    </div>

    <div class="card" style="border-color:#00E5FF66;background:rgba(0,229,255,0.06);">
      <div class="card-h" style="color:#00E5FF">🤖 Special Guest Cameo: Meta AI</div>
      <div style="display:flex;justify-content:space-between;align-items:center;gap:14px;">
        <div style="font-size:10.3px;color:#CBD5E1;line-height:1.45;">
          {meta_ai_blurb}
        </div>
        <div style="min-width:210px;font-size:9.5px;">
          <div class="muted" style="margin-bottom:3px;font-weight:700;">Top Meta AI Summoners:</div>
          {''.join(f'<div class="mini-row" style="padding:2.5px 0;"><span>{esc(short_name(x["member"]))}</span><span class="mono" style="color:#00E5FF">{x["count"]}×</span></div>' for x in meta_ai['top_summoners'][:3])}
        </div>
      </div>
    </div>

    <div class="page-foot">
      <span>{esc(group_name)} Wrapped {wrap_year}</span>
      <span>Page 7 / {total_pages}</span>
    </div>
  </div>
</section>

<!-- PAGE 8: MEDIA, LINKS & POLLS -->
<section class="page">
  <div class="page-glow" style="background:radial-gradient(circle at 20% 80%, rgba(255,107,53,0.22), transparent 48%);"></div>
  <div class="page-inner">
    <div class="top-kicker"><span>MEDIA, LINKS &amp; DEMOCRACY</span><span>CHAPTER 07</span></div>
    <h2 class="page-title">Meme Lords, Link Dealers &amp; Polls</h2>
    <p class="page-sub">{g['total_media']:,} media drops, {g['total_links']:,} links across the internet, and {g['total_polls']} polls generating {g['total_poll_votes']} votes.</p>

    <div class="two-col" style="margin-bottom:11px;">
      <div class="card">
        <div class="card-h">🎞️ Media &amp; Meme Lords ({g['total_media']:,} drops)</div>
        {media_rows}
      </div>
      <div class="card">
        <div class="card-h">🔗 Top Link Platforms ({g['total_links']:,} links)</div>
        {link_plat_rows}
      </div>
    </div>

    <div class="card" style="margin-bottom:11px;">
      <div class="card-h">👑 Platform Crowns</div>
      <div class="crowns-grid">{crown_cards}</div>
    </div>

    <div class="card">
      <div class="card-h">🗳️ Hall of Fame: Highest-Turnout Polls ({g['total_polls']} polls · {g['total_poll_votes']} total votes)</div>
      {poll_cards}
    </div>

    <div class="page-foot">
      <span>{esc(group_name)} Wrapped {wrap_year}</span>
      <span>Page 8 / {total_pages}</span>
    </div>
  </div>
</section>

<!-- PAGE 9: ORIGINAL MEDIA VAULT (PART 1: IMAGES, VIDEOS & VIEW-ONCE) -->
<section class="page">
  <div class="page-glow" style="background:radial-gradient(circle at 85% 15%, rgba(255,46,147,0.24), transparent 46%), radial-gradient(circle at 15% 82%, rgba(155,93,229,0.22), transparent 46%);"></div>
  <div class="page-inner">
    <div class="top-kicker"><span>ORIGINAL MEDIA VAULT · PART 1</span><span>CHAPTER 08</span></div>
    <h2 class="page-title">Images, Videos &amp; View-Once Media</h2>
    <p class="page-sub">Dissecting all <strong>{orig_media.get('total_all_media',0):,}</strong> original media drops — separating normal photos/videos/stickers/VNs from disappearing <strong>View-Once photos &amp; videos</strong>.</p>

    <div class="hero-stat-grid" style="grid-template-columns:repeat(4,1fr);margin-bottom:10px;">
      <div class="hero-stat" style="padding:9px 11px;">
        <div class="v" style="color:#9B5DE5;font-size:21px;">{orig_media.get('total_normal',0):,}</div>
        <div class="l">Normal Media</div>
        <div class="s">Peak: {esc(orig_media.get('peak_normal_month','—'))} ({orig_media.get('peak_normal_month_count',0):,})</div>
      </div>
      <div class="hero-stat" style="padding:9px 11px;">
        <div class="v" style="color:#FF2E93;font-size:21px;">{orig_media.get('total_view_once_pv',0):,}</div>
        <div class="l">View-Once Pic/Vid</div>
        <div class="s">Peak: {esc(orig_media.get('peak_vo_month','—'))} ({orig_media.get('peak_vo_month_count',0)})</div>
      </div>
      <div class="hero-stat" style="padding:9px 11px;">
        <div class="v" style="color:#FFD60A;font-size:21px;">{orig_media.get('view_once_ratio_pct',0)}%</div>
        <div class="l">View-Once Rate</div>
        <div class="s">Disappearing share</div>
      </div>
      <div class="hero-stat" style="padding:9px 11px;">
        <div class="v" style="color:#00E5FF;font-size:21px;">{orig_media.get('peak_vo_day_count',0)}</div>
        <div class="l">Peak View-Once Day</div>
        <div class="s">{esc(orig_media.get('peak_vo_day','—'))}</div>
      </div>
    </div>

    <div class="card" style="margin-bottom:10px;padding:10px 12px;">
      <div class="card-h" style="margin-bottom:4px;">📈 Monthly Pulse: Normal Media (Bars) vs. View-Once Photos &amp; Videos (Line)</div>
      {svg_original_media_monthly(orig_media.get('monthly', []), width=660, height=122)}
    </div>

    <div class="two-col" style="margin-bottom:9px;">
      <div class="card" style="padding:10px 12px;">
        <div class="card-h" style="margin-bottom:6px;">👁️ View-Once Photos &amp; Videos Leaderboard <span class="muted">(Secrecy %)</span></div>
        {vo_lb_rows}
      </div>
      <div class="card" style="padding:10px 12px;">
        <div class="card-h" style="margin-bottom:5px;">📸 Normal Media Drops (Pics, Vids, Stickers, VNs)</div>
        {norm_lb_rows}
        <div class="card-h" style="margin-top:9px;margin-bottom:4px;">🔍 Media-Type Buzz in Chat</div>
        {media_clue_rows}
      </div>
    </div>

    {f'<div class="card" style="padding:8px 11px;"><div class="card-h" style="margin-bottom:4px;">🤫 Real “One-Time” / View-Once Chatter</div>{vo_quote_cards}</div>' if vo_quote_cards else ''}

    <div class="page-foot">
      <span>{esc(group_name)} Wrapped {wrap_year} · Peak Normal Media Day: {esc(orig_media.get('peak_normal_day','—'))} ({orig_media.get('peak_normal_day_count',0)} drops)</span>
      <span>Page 9 / {total_pages}</span>
    </div>
  </div>
</section>

<!-- PAGE 10: ORIGINAL MEDIA VAULT (PART 2: VOICE NOTES, VIEW-ONCE VNS & VIDEO NOTES) -->
<section class="page">
  <div class="page-glow" style="background:radial-gradient(circle at 80% 18%, rgba(0,229,255,0.22), transparent 46%), radial-gradient(circle at 20% 80%, rgba(255,46,147,0.20), transparent 46%);"></div>
  <div class="page-inner">
    <div class="top-kicker"><span>ORIGINAL MEDIA VAULT · PART 2</span><span>CHAPTER 09</span></div>
    <h2 class="page-title">Voice Notes, View-Once VNs &amp; Video Notes</h2>
    <p class="page-sub">Exact view-once voice messages, circular video notes, and confirmed voice-note discussions &amp; drops by month and sender.</p>

    <div class="hero-stat-grid" style="grid-template-columns:repeat(4,1fr);margin-bottom:11px;">
      <div class="hero-stat" style="padding:10px 11px;">
        <div class="v" style="color:#FF2E93;font-size:22px;">{voice.get('view_once_count',0)}</div>
        <div class="l">View-Once VNs</div>
        <div class="s">Exact WhatsApp tag</div>
      </div>
      <div class="hero-stat" style="padding:10px 11px;">
        <div class="v" style="color:#00E5FF;font-size:22px;">{voice.get('video_note_count',0)}</div>
        <div class="l">Video Notes</div>
        <div class="s">Circular cam notes</div>
      </div>
      <div class="hero-stat" style="padding:10px 11px;">
        <div class="v" style="color:#1DB954;font-size:22px;">{voice.get('confirmed_vn_total',0)}</div>
        <div class="l">Confirmed VNs</div>
        <div class="s">Direct + reacted drops</div>
      </div>
      <div class="hero-stat" style="padding:10px 11px;">
        <div class="v" style="color:#FFD60A;font-size:22px;">{esc(voice.get('peak_vn_month','—'))}</div>
        <div class="l">Peak VN Month</div>
        <div class="s">{voice.get('vn_mentions_total',0)} total VN mentions</div>
      </div>
    </div>

    <div class="card" style="margin-bottom:11px;">
      <div class="card-h">📈 Month-by-Month Voice Note Buzz &amp; Confirmed Drops</div>
      {svg_vn_monthly(g['monthly_timeline'], voice.get('vn_by_month', []), width=660, height=125)}
    </div>

    <div class="two-col" style="margin-bottom:11px;">
      <div class="card">
        <div class="card-h">🎙️ Confirmed VN Senders</div>
        {vn_confirmed_rows}
        <div class="card-h" style="margin-top:10px;">🗣️ Most Vocal About Voice Notes</div>
        {vn_talkers_rows}
      </div>
      <div class="card">
        <div class="card-h">🔒 Exact View-Once Voice Messages</div>
        {vo_events_rows}
        <div class="card-h" style="margin-top:10px;">🎥 Exact Circular Video Notes</div>
        {vid_events_rows}
      </div>
    </div>

    <div class="card" style="margin-bottom:9px;">
      <div class="card-h">💬 Real Voice-Note Lore From The Chat</div>
      {vn_quote_cards}
    </div>

    <div class="quote-box" style="border-left-color:#64748B;font-size:8.5px;color:#94A3B8;padding:6px 10px;">
      <strong>How WhatsApp exports media:</strong> In Android text-only exports, normal photos, videos, stickers &amp; normal VNs share <code>&lt;Media omitted&gt;</code>; <strong>View-Once photos &amp; videos</strong> export as an empty line (<code>Sender: </code>); <strong>View-Once VNs</strong> export as <code>&lt;View once voice message omitted&gt;</code>; and <strong>Circular Video Notes</strong> export as <code>&lt;Video note omitted&gt;</code>.
    </div>

    <div class="page-foot">
      <span>{esc(group_name)} Wrapped {wrap_year}</span>
      <span>Page 10 / {total_pages}</span>
    </div>
  </div>
</section>

<!-- PAGE 11: CINEMA & POP CULTURE (PART 1: MONTHLY MOVIE CALENDAR & TOP TITLES) -->
<section class="page">
  <div class="page-glow" style="background:radial-gradient(circle at 82% 15%, rgba(255,214,10,0.22), transparent 46%), radial-gradient(circle at 18% 82%, rgba(155,93,229,0.24), transparent 48%);"></div>
  <div class="page-inner">
    <div class="top-kicker"><span>MOVIES, SHOWS &amp; POP CULTURE · PART 1</span><span>CHAPTER 10</span></div>
    <h2 class="page-title">Cinema &amp; Monthly Movie Calendar</h2>
    <p class="page-sub"><strong>{cinema.get('total_cinema_msgs',0):,}</strong> cinema &amp; pop-culture messages ({cinema.get('cinema_share_pct',0)}% of the chat) — what the group was hyping, debating, and planning every single month.</p>

    <div class="card" style="margin-bottom:10px;padding:10px 12px;">
      <div class="card-h" style="margin-bottom:5px;">🎬 Monthly Cinema &amp; Pop-Culture Hype Curve</div>
      {svg_cinema_monthly(cinema.get('monthly', []), width=660, height=112)}
      <div class="card-h" style="margin-top:8px;margin-bottom:5px;">🗓️ What Movies &amp; Shows Dominated Each Month</div>
      <div class="m-chips-grid">{cine_month_cards}</div>
    </div>

    <div class="card" style="padding:10px 12px;">
      <div class="card-h" style="margin-bottom:5px;">🍿 Top 12 Most Talked-About Movies, Shows &amp; Franchises</div>
      {cine_titles_rows}
    </div>

    <div class="page-foot">
      <span>{esc(group_name)} Wrapped {wrap_year}</span>
      <span>Page 11 / {total_pages}</span>
    </div>
  </div>
</section>

<!-- PAGE 12: CINEMA & POP CULTURE (PART 2: THEATERS, PLANNING SQUAD & WAR ROOM) -->
<section class="page">
  <div class="page-glow" style="background:radial-gradient(circle at 15% 20%, rgba(0,229,255,0.20), transparent 46%), radial-gradient(circle at 85% 80%, rgba(255,214,10,0.20), transparent 46%);"></div>
  <div class="page-inner">
    <div class="top-kicker"><span>MOVIES, SHOWS &amp; POP CULTURE · PART 2</span><span>CHAPTER 11</span></div>
    <h2 class="page-title">The Movie Planning War Room</h2>
    <p class="page-sub">How the group plans outings — theater &amp; screen snobbery (IMAX, PCX, Barco HDR, 4DX), who handles logistics, chaos days, and real quotes.</p>

    <div class="two-col" style="margin-bottom:10px;">
      <div class="card">
        <div class="card-h">📽️ Theater &amp; Screen Snobbery Meter</div>
        {venue_bars}
        <div class="card-h" style="margin-top:10px;">🎟️ The Movie Planning Squad</div>
        {cine_role_rows}
      </div>
      <div class="card">
        <div class="card-h">🏆 Cinephile Leaderboard (Total · Booking · Critic)</div>
        {cine_lb_rows}
      </div>
    </div>

    <div class="two-col">
      <div class="card">
        <div class="card-h">🔥 Top 5 Movie-Planning Chaos Days</div>
        {chaos_day_cards}
      </div>
      <div class="card">
        <div class="card-h">💬 Real Dispatches From The War Room</div>
        {cine_quote_cards}
      </div>
    </div>

    <div class="page-foot">
      <span>{esc(group_name)} Wrapped {wrap_year}</span>
      <span>Page 12 / {total_pages}</span>
    </div>
  </div>
</section>

<!-- PAGE 13: SUPERLATIVES WALL -->
<section class="page">
  <div class="page-glow" style="background:radial-gradient(circle at 50% 50%, rgba(29,185,84,0.16), transparent 55%), radial-gradient(circle at 10% 10%, rgba(255,46,147,0.18), transparent 40%);"></div>
  <div class="page-inner">
    <div class="top-kicker"><span>THE {wrap_year} AWARDS CEREMONY</span><span>CHAPTER 12</span></div>
    <h2 class="page-title">The 20 Superlative Trophies</h2>
    <p class="page-sub">Every major group record immortalized in one trophy wall — flip ahead for all {len(members)} individual member Wrapped dossiers.</p>

    <div class="sup-grid">{sup_cards}</div>

    <div class="page-foot">
      <span>{esc(group_name)} Wrapped {wrap_year}</span>
      <span>Page 13 / {total_pages}</span>
    </div>
  </div>
</section>

<!-- PAGES 11-19: INDIVIDUAL WRAPPED CARDS -->
{''.join(member_pages)}

</body>
</html>
"""


# ---------------------------------------------------------------------------
# Interactive Spotify Wrapped Web Experience (Single Self-Contained HTML File)
# ---------------------------------------------------------------------------


def build_interactive_html(data: dict[str, Any]) -> str:
    """Build a standalone, zero-CDN interactive Spotify Wrapped web experience."""
    global _ACTIVE_SHORT_NAMES
    _ACTIVE_SHORT_NAMES = data["meta"].get("short_names", {})
    group_name = data["meta"].get("group_name", "Group Chat")
    wrap_year = data["meta"].get("wrap_year", 2026)
    data_json = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    hourly_svg = svg_hourly_chart(data["group"]["hours"], color="#1DB954", width=760, height=195)
    heatmap_svg = svg_heatmap_7x24(data["group"]["heatmap_7x24"], data["group"]["weekday_names"], width=760, height=220)
    monthly_svg = svg_monthly_timeline(data["group"]["monthly_timeline"], width=760, height=205)
    cinema_svg = svg_cinema_monthly(data.get("cinema", {}).get("monthly", []), width=760, height=145)
    orig_media_svg = svg_original_media_monthly(data.get("original_media", {}).get("monthly", []), width=760, height=155)
    vn_svg = svg_vn_monthly(data["group"]["monthly_timeline"], data.get("voice_notes", {}).get("vn_by_month", []), width=760, height=150)
    matrix_svg = svg_interaction_matrix(data["group"]["interaction_matrix"], data["members_order"], width=480, height=380)

    sparklines = {
        m: svg_mini_sparkline(data["members"][m]["hours"], color=data["members"][m]["color"], width=360, height=84)
        for m in data["members_order"]
    }
    member_monthly_svgs = {
        m: svg_member_monthly(data["members"][m].get("monthly", []), color=data["members"][m]["color"], width=760, height=105)
        for m in data["members_order"]
    }
    member_media_svgs = {
        m: svg_original_media_monthly(data["members"][m].get("media_vault", {}).get("monthly", []), width=760, height=130)
        for m in data["members_order"]
    }
    sparklines_json = json.dumps(sparklines, ensure_ascii=False).replace("</", "<\\/")
    member_monthly_json = json.dumps(member_monthly_svgs, ensure_ascii=False).replace("</", "<\\/")
    member_media_json = json.dumps(member_media_svgs, ensure_ascii=False).replace("</", "<\\/")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{esc(group_name)} Wrapped {wrap_year}</title>
<style>
  :root {{
    --bg: #07090F;
    --surface: #111522;
    --surface2: #171D30;
    --border: #252E47;
    --text: #F8FAFC;
    --muted: #94A3B8;
    --green: #1DB954;
    --pink: #FF2E93;
    --cyan: #00E5FF;
    --yellow: #FFD60A;
    --purple: #9B5DE5;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    background: var(--bg);
    color: var(--text);
    font-family: "IBM Plex Sans", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Apple Color Emoji", "Segoe UI Emoji", "Noto Color Emoji", sans-serif;
    min-height: 100vh;
    overflow-x: hidden;
  }}
  .mono {{ font-family: "IBM Plex Mono", ui-monospace, SFMono-Regular, Menlo, monospace; }}
  .pos {{ color: var(--green); font-weight: 700; }}
  .neg {{ color: #FF4D6D; font-weight: 700; }}

  /* Ambient glow backdrop */
  .ambient {{
    position: fixed;
    inset: 0;
    pointer-events: none;
    z-index: 0;
    background:
      radial-gradient(circle at 12% 15%, rgba(29,185,84,0.16), transparent 40%),
      radial-gradient(circle at 88% 12%, rgba(255,46,147,0.15), transparent 42%),
      radial-gradient(circle at 55% 88%, rgba(0,229,255,0.12), transparent 45%);
  }}

  /* Top Navigation Bar */
  header {{
    position: sticky;
    top: 0;
    z-index: 50;
    backdrop-filter: blur(14px);
    background: rgba(7, 9, 15, 0.82);
    border-bottom: 1px solid var(--border);
    padding: 12px 20px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }}
  .brand {{
    display: flex;
    align-items: center;
    gap: 10px;
    font-weight: 900;
    letter-spacing: -0.4px;
    font-size: 16px;
  }}
  .brand-dot {{
    width: 11px; height: 11px; border-radius: 50%;
    background: var(--green);
    box-shadow: 0 0 12px var(--green);
  }}
  .mode-switch {{
    display: flex;
    gap: 6px;
    background: var(--surface);
    padding: 4px;
    border-radius: 99px;
    border: 1px solid var(--border);
  }}
  .mode-btn {{
    background: transparent;
    border: none;
    color: var(--muted);
    padding: 7px 15px;
    border-radius: 99px;
    font-size: 13px;
    font-weight: 700;
    cursor: pointer;
    transition: all 0.2s;
  }}
  .mode-btn.active {{
    background: var(--green);
    color: #041309;
  }}

  main {{
    position: relative;
    z-index: 2;
    max-width: 1120px;
    margin: 0 auto;
    padding: 22px 18px 60px;
  }}

  /* ---------------- STORY MODE ---------------- */
  #story-view {{ display: block; }}
  #explorer-view {{ display: none; }}

  .story-shell {{
    max-width: 820px;
    margin: 0 auto;
  }}
  .progress-bar-row {{
    display: flex;
    gap: 5px;
    margin-bottom: 14px;
  }}
  .prog-seg {{
    flex: 1;
    height: 4px;
    border-radius: 99px;
    background: #232B42;
    cursor: pointer;
    transition: background 0.25s;
  }}
  .prog-seg.done {{ background: rgba(29,185,84,0.55); }}
  .prog-seg.active {{ background: var(--green); box-shadow: 0 0 8px var(--green); }}

  .story-stage {{
    background: linear-gradient(155deg, rgba(19,24,40,0.96), rgba(10,13,22,0.98));
    border: 1px solid var(--border);
    border-radius: 24px;
    padding: 32px 30px;
    min-height: 560px;
    position: relative;
    overflow: hidden;
    box-shadow: 0 24px 60px rgba(0,0,0,0.55);
    animation: fadeUp 0.35s ease;
  }}
  @keyframes fadeUp {{
    from {{ opacity: 0; transform: translateY(10px); }}
    to {{ opacity: 1; transform: translateY(0); }}
  }}
  .story-controls {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-top: 16px;
    gap: 12px;
  }}
  .nav-btn {{
    background: var(--surface2);
    border: 1px solid var(--border);
    color: var(--text);
    padding: 10px 20px;
    border-radius: 99px;
    font-size: 13.5px;
    font-weight: 700;
    cursor: pointer;
    transition: all 0.18s;
  }}
  .nav-btn:hover {{ border-color: var(--green); transform: translateY(-1px); }}
  .nav-btn.primary {{ background: var(--green); color: #041309; border-color: var(--green); }}
  .slide-counter {{ color: var(--muted); font-size: 13px; }}

  /* Quick jump pills */
  .jump-strip {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    justify-content: center;
    margin-top: 18px;
  }}
  .jump-pill {{
    background: var(--surface);
    border: 1px solid var(--border);
    color: var(--muted);
    padding: 5px 11px;
    border-radius: 99px;
    font-size: 12px;
    cursor: pointer;
    transition: all 0.15s;
  }}
  .jump-pill:hover, .jump-pill.active {{
    color: #fff;
    border-color: var(--green);
    background: rgba(29,185,84,0.14);
  }}

  /* ---------------- EXPLORER TABS ---------------- */
  .tabs {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 20px;
  }}
  .tab-btn {{
    background: var(--surface);
    border: 1px solid var(--border);
    color: var(--muted);
    padding: 9px 16px;
    border-radius: 12px;
    font-size: 13px;
    font-weight: 700;
    cursor: pointer;
    transition: all 0.18s;
  }}
  .tab-btn.active {{
    background: rgba(29,185,84,0.16);
    border-color: var(--green);
    color: var(--green);
  }}
  .tab-panel {{ display: none; animation: fadeUp 0.25s ease; }}
  .tab-panel.active {{ display: block; }}

  /* Shared visual components */
  .kicker {{
    font-size: 11px;
    font-weight: 800;
    letter-spacing: 1.8px;
    text-transform: uppercase;
    color: var(--green);
    margin-bottom: 8px;
  }}
  .h-xl {{ font-size: clamp(32px, 5vw, 52px); font-weight: 900; line-height: 1.04; letter-spacing: -1.4px; margin-bottom: 12px; }}
  .h-lg {{ font-size: clamp(22px, 3.2vw, 32px); font-weight: 800; letter-spacing: -0.7px; margin-bottom: 6px; }}
  .sub {{ color: var(--muted); font-size: 14px; line-height: 1.5; margin-bottom: 18px; }}

  .grid-2 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(310px, 1fr)); gap: 14px; }}
  .grid-3 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }}
  .grid-4 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 10px; }}

  .card {{
    background: rgba(17, 21, 34, 0.9);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 18px;
  }}
  .card-title {{ font-size: 14px; font-weight: 800; margin-bottom: 12px; color: #F1F5F9; }}

  .stat-card {{
    background: rgba(17,21,34,0.92);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 15px 16px;
  }}
  .stat-v {{ font-size: 26px; font-weight: 900; letter-spacing: -0.7px; }}
  .stat-l {{ font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.7px; margin-top: 4px; }}
  .stat-s {{ font-size: 12px; color: #CBD5E1; margin-top: 3px; }}

  .bar-item {{ margin-bottom: 11px; }}
  .bar-meta {{ display: flex; justify-content: space-between; font-size: 13px; margin-bottom: 5px; gap: 8px; flex-wrap: wrap; }}
  .bar-track {{ height: 10px; background: #192033; border-radius: 99px; overflow: hidden; }}
  .bar-fill {{ height: 100%; border-radius: 99px; transition: width 0.5s ease; }}

  .row-line {{
    display: flex; justify-content: space-between; align-items: center;
    padding: 7px 0; border-bottom: 1px solid #1C2338; font-size: 13px; gap: 10px;
  }}
  .row-line:last-child {{ border-bottom: none; }}

  .pill-wrap {{ display: flex; flex-wrap: wrap; gap: 7px; }}
  .pill {{
    background: #14192B;
    border: 1px solid #2C3654;
    border-radius: 99px;
    padding: 5px 11px;
    font-size: 12.5px;
    font-weight: 700;
  }}
  .pill small {{ color: var(--muted); font-weight: 500; margin-left: 3px; }}

  .emoji-box {{
    background: #131829;
    border: 1px solid #262F4A;
    border-radius: 12px;
    padding: 10px 6px;
    text-align: center;
  }}
  .emoji-box .g {{ font-size: 26px; }}
  .emoji-box .c {{ font-size: 11.5px; color: var(--muted); margin-top: 3px; }}

  .member-select-bar {{
    display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 16px;
  }}
  .m-sel-btn {{
    background: var(--surface);
    border: 1px solid var(--border);
    color: var(--text);
    padding: 8px 14px;
    border-radius: 99px;
    font-size: 13px;
    font-weight: 700;
    cursor: pointer;
  }}
  .m-sel-btn.active {{ box-shadow: 0 0 0 2px currentColor; }}

  .podium {{
    display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; align-items: end; margin-bottom: 16px;
  }}
  .pod {{ background: #14192A; border: 1px solid var(--border); border-radius: 14px; padding: 14px; text-align: center; }}
  .pod.gold {{ border-color: var(--yellow); background: rgba(255,214,10,0.09); padding: 18px 14px; }}

  @media (max-width: 640px) {{
    .story-stage {{ padding: 20px 16px; min-height: 480px; }}
    .podium {{ grid-template-columns: 1fr; }}
  }}
</style>
</head>
<body>
<div class="ambient"></div>

<header>
  <div class="brand">
    <span class="brand-dot"></span>
    <span>{esc(group_name)} Wrapped {wrap_year}</span>
  </div>
  <div class="mode-switch">
    <button class="mode-btn active" id="btn-story" onclick="setMode('story')">▶ Wrapped Story</button>
    <button class="mode-btn" id="btn-explorer" onclick="setMode('explorer')">📊 Full Dashboard</button>
  </div>
</header>

<main>
  <!-- ==================== STORY MODE ==================== -->
  <section id="story-view">
    <div class="story-shell">
      <div class="progress-bar-row" id="progress-row"></div>
      <div class="story-stage" id="story-stage"></div>
      <div class="story-controls">
        <button class="nav-btn" onclick="prevSlide()">← Previous</button>
        <span class="slide-counter mono" id="slide-counter">1 / 18</span>
        <button class="nav-btn primary" onclick="nextSlide()">Next →</button>
      </div>
      <div class="jump-strip" id="jump-strip"></div>
    </div>
  </section>

  <!-- ==================== FULL EXPLORER MODE ==================== -->
  <section id="explorer-view">
    <div class="tabs" id="explorer-tabs">
      <button class="tab-btn active" onclick="setTab('overview', this)">Overview &amp; YoY</button>
      <button class="tab-btn" onclick="setTab('time', this)">Clock &amp; Timeline</button>
      <button class="tab-btn" onclick="setTab('words', this)">Words &amp; Emojis</button>
      <button class="tab-btn" onclick="setTab('social', this)">Social &amp; Comedy</button>
      <button class="tab-btn" onclick="setTab('media', this)">Links &amp; Polls</button>
      <button class="tab-btn" onclick="setTab('voice', this)">📸 Original Media &amp; View-Once</button>
      <button class="tab-btn" onclick="setTab('cinema', this)">🎬 Cinema &amp; Movies</button>
      <button class="tab-btn" onclick="setTab('awards', this)">20 Trophies</button>
      <button class="tab-btn" onclick="setTab('members', this)">Individual Cards</button>
    </div>

    <div id="tab-overview" class="tab-panel active"></div>
    <div id="tab-time" class="tab-panel"></div>
    <div id="tab-words" class="tab-panel"></div>
    <div id="tab-social" class="tab-panel"></div>
    <div id="tab-media" class="tab-panel"></div>
    <div id="tab-voice" class="tab-panel"></div>
    <div id="tab-cinema" class="tab-panel"></div>
    <div id="tab-awards" class="tab-panel"></div>
    <div id="tab-members" class="tab-panel"></div>
  </section>
</main>

<script>
const DATA = {data_json};
const SVGS = {{
  hourly: {json.dumps(hourly_svg)},
  heatmap: {json.dumps(heatmap_svg)},
  monthly: {json.dumps(monthly_svg)},
  cinema: {json.dumps(cinema_svg)},
  origMedia: {json.dumps(orig_media_svg)},
  vn: {json.dumps(vn_svg)},
  matrix: {json.dumps(matrix_svg)},
  sparklines: {sparklines_json},
  memberMonthly: {member_monthly_json},
  memberMedia: {member_media_json}
}};

const esc = (s) => String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
const fmt = (n) => Number(n).toLocaleString();
const sname = (n) => (DATA.meta.short_names && DATA.meta.short_names[n]) || (String(n).split(" ")[0]);

function renderMemberCardHTML(name) {{
  const s = DATA.members[name];
  const c = s.color;
  const yoyCls = s.yoy_pct >= 0 ? "pos" : "neg";
  return `
    <div style="border-left:4px solid ${{c}};padding-left:14px;margin-bottom:16px;">
      <div style="display:inline-block;padding:4px 12px;border-radius:99px;background:${{c}}22;border:1px solid ${{c}};color:${{c}};font-size:12px;font-weight:800;margin-bottom:8px;">
        #${{s.rank}} · ${{s.archetype_icon}} ${{esc(s.archetype)}}
      </div>
      <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;">
        <div>
          <div class="h-lg" style="margin-bottom:4px;">${{esc(name)}}</div>
          <div class="sub" style="margin-bottom:0;max-width:600px;">${{esc(s.bio)}}</div>
        </div>
        <div style="background:#131829;border:1px solid ${{c}}66;border-radius:16px;padding:10px 16px;text-align:center;">
          <div style="font-size:34px;">${{s.signature_emoji}}</div>
          <div style="font-size:10px;color:#94A3B8;text-transform:uppercase;letter-spacing:0.6px;">Sig Emoji</div>
        </div>
      </div>
    </div>

    <div class="grid-3" style="margin-bottom:14px;">
      <div class="stat-card"><div class="stat-v mono" style="color:${{c}}">${{fmt(s.messages)}}</div><div class="stat-l">Messages (${{s.share_pct}}%)</div><div class="stat-s"><span class="${{yoyCls}}">${{s.yoy_pct>=0?"+":""}}${{s.yoy_pct}}% YoY</span> (prev ${{fmt(s.prev_year_messages)}})</div></div>
      <div class="stat-card"><div class="stat-v mono">${{fmt(s.total_words)}}</div><div class="stat-l">Words Typed</div><div class="stat-s">${{s.avg_words_per_msg}} w/msg · ${{s.vocab_richness_mattr}}% MATTR</div></div>
      <div class="stat-card"><div class="stat-v mono" style="color:#FFD60A">${{fmt(s.laughs_triggered)}}</div><div class="stat-l">Laughs Triggered</div><div class="stat-s">${{s.laughs_per_100_msgs}} per 100 msgs · ${{esc(s.top_laugh_style)}}</div></div>
      <div class="stat-card"><div class="stat-v mono" style="color:#FF2E93">${{fmt(s.media_vault?.view_once_pv || 0)}}</div><div class="stat-l">View-Once Pic/Vid</div><div class="stat-s">${{s.media_vault?.secrecy_pct || 0}}% secrecy · peak ${{esc(s.media_vault?.peak_vo_month || '—')}}</div></div>
      <div class="stat-card"><div class="stat-v mono">${{s.peak_hour_label}}</div><div class="stat-l">Peak Hour (${{s.peak_weekday}})</div><div class="stat-s">${{s.night_owl_pct}}% Night Owl · ${{s.active_days}}/${{DATA.meta.total_days_in_window}} days</div></div>
      <div class="stat-card"><div class="stat-v" style="font-size:18px;color:#00E5FF">${{esc(sname(s.bestie))}}</div><div class="stat-l">#1 Chat Bestie</div><div class="stat-s">${{fmt(s.bestie_interactions)}} mutual replies</div></div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-title">🎯 Signature Catchphrases (Uniquely Theirs)</div>
        <div class="pill-wrap" style="margin-bottom:14px;">
          ${{s.signature_words.slice(0,8).map(w => `<span class="pill" style="border-color:${{c}}66">${{esc(w.word)}} <small>${{w.count}} (${{w.share_pct}}%)</small></span>`).join("")}}
        </div>
        <div class="card-title">⏰ Personal 24-Hour Clock</div>
        ${{SVGS.sparklines[name]}}
      </div>
      <div class="card">
        <div class="card-title">📋 Complete Personal Ledger</div>
        <div class="row-line"><span>Top Emojis (${{fmt(s.emojis_total)}} total)</span><span style="font-size:18px;">${{s.top_emojis.slice(0,5).map(e=>e.emoji).join(" ") || "🫥"}}</span></div>
        <div class="row-line"><span>Original Media (Norm / View-Once)</span><span class="mono">${{fmt(s.media_count)}} / <b style="color:#FF2E93">${{fmt(s.media_vault?.view_once_pv || 0)}}</b> (${{s.media_vault?.secrecy_pct || 0}}%)</span></div>
        <div class="row-line"><span>Edits / Deleted / ALL-CAPS</span><span class="mono">${{fmt(s.edits_count)}} / ${{s.deletes_count}} / ${{s.caps_count}}</span></div>
        <div class="row-line"><span>Revivals / Thread Kills</span><span class="mono">${{s.revivals}} / ${{s.thread_kills}} (${{s.thread_kill_rate}}/1k)</span></div>
        <div class="row-line"><span>Instant Reply Rate / Avg</span><span class="mono">${{s.instant_reply_pct}}% · ${{s.avg_reply_min}}m</span></div>
        <div class="row-line"><span>Longest Streak / Ghost Hiatus</span><span class="mono">${{s.longest_streak_days}}d / ${{s.longest_ghost_days}}d</span></div>
        <div class="row-line"><span>Max Monologue Streak</span><span class="mono">${{s.max_monologue}} in a row (${{esc(s.max_monologue_date)}})</span></div>
        <div class="row-line"><span>@Mentions (Recv / Sent / @all)</span><span class="mono">${{s.mentions_received}} / ${{s.mentions_sent}} / ${{s.mention_all_count}}</span></div>
        <div class="row-line"><span>🎬 Cinema &amp; Pop Culture</span><span class="mono" style="color:#FFD60A">#${{s.cinema?.cinema_rank || '-'}} · ${{fmt(s.cinema?.cinema_msgs || 0)}} msgs · ${{esc(s.cinema?.fav_title || '—')}}</span></div>
      </div>
    </div>

    <div class="card" style="margin-top:14px;">
      <div class="card-title">📸 Personal Original Media Vault (Normal · View-Once Pics/Vids · Voice &amp; Video Notes)</div>
      <div class="grid-4" style="margin-bottom:10px;">
        <div class="stat-card" style="padding:10px 12px;"><div class="stat-v mono" style="font-size:20px;color:#9B5DE5">${{fmt(s.media_vault?.normal_media || 0)}}</div><div class="stat-l">Normal Media (#${{s.media_vault?.normal_rank || '-'}})</div><div class="stat-s">${{s.media_vault?.normal_share_pct || 0}}% · peak ${{esc(s.media_vault?.peak_normal_month || '—')}}</div></div>
        <div class="stat-card" style="padding:10px 12px;"><div class="stat-v mono" style="font-size:20px;color:#FF2E93">${{fmt(s.media_vault?.view_once_pv || 0)}}</div><div class="stat-l">View-Once Pic/Vid (#${{s.media_vault?.view_once_rank || '-'}})</div><div class="stat-s">${{s.media_vault?.secrecy_pct || 0}}% secrecy · peak ${{esc(s.media_vault?.peak_vo_month || '—')}}</div></div>
        <div class="stat-card" style="padding:10px 12px;"><div class="stat-v mono" style="font-size:20px;color:#FFD60A">${{s.media_vault?.view_once_vn || 0}}</div><div class="stat-l">View-Once VNs</div><div class="stat-s">${{esc((s.media_vault?.view_once_vn_dates||[]).join(", ") || "None")}}</div></div>
        <div class="stat-card" style="padding:10px 12px;"><div class="stat-v mono" style="font-size:20px;color:#00E5FF">${{s.media_vault?.video_notes || 0}} / ${{s.media_vault?.confirmed_vn || 0}}</div><div class="stat-l">Vid Notes / VNs</div><div class="stat-s">${{s.media_vault?.vn_mentions || 0}} VN mentions</div></div>
      </div>
      ${{SVGS.memberMedia[name]}}
    </div>

    <div class="card" style="margin-top:14px;">
      <div class="card-title">📅 Month-by-Month Stories &amp; Volume (Peak: ${{esc(s.peak_month_label || '-')}} · ${{fmt(s.peak_month_messages || 0)}} msgs)</div>
      ${{SVGS.memberMonthly[name]}}
      <div class="grid-2" style="margin-top:12px;">
        ${{(s.monthly || []).map(mt => `
          <div style="background:#131829;border:1px solid #242D47;border-radius:12px;padding:12px 14px;display:flex;flex-direction:column;justify-content:space-between;">
            <div>
              <div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:4px;"><strong style="color:${{c}}">${{esc(mt.label)}}</strong><span class="mono" style="color:#94A3B8">${{fmt(mt.messages)}} msgs</span></div>
              <div style="font-size:14px;font-weight:800;margin-bottom:6px;color:#fff;">${{esc(mt.headline || (mt.topics||[]).join(", "))}}</div>
              <div style="font-size:12.5px;color:#CBD5E1;line-height:1.5;">${{esc(mt.paragraph || (mt.topics||[]).join(", "))}}</div>
            </div>
            ${{mt.highlight_quote ? `<div style="margin-top:8px;padding:6px 9px;background:#0C101C;border-left:3px solid ${{c}};border-radius:6px;font-size:11.5px;color:#94A3B8;font-style:italic;">“${{esc(mt.highlight_quote)}}”</div>` : ''}}
          </div>
        `).join("")}}
      </div>
    </div>
  `;
}}

function buildSlides() {{
  const g = DATA.group;
  const members = DATA.members_order;
  const ms = DATA.members;
  const maxMsgs = ms[members[0]].messages;

  const slides = [
    {{
      label: "Cover",
      html: `
        <div class="kicker">WHATSAPP WRAPPED · ${{esc(DATA.meta.period_label)}}</div>
        <div class="h-xl">${{esc(DATA.meta.group_name)}}<br/><span style="color:#1DB954">Wrapped ${{DATA.meta.wrap_year}}.</span></div>
        <div class="sub">${{DATA.meta.total_days_in_window}} days of late-night debates, legendary polls, hot takes, and unforgettable group moments.</div>
        <div class="grid-3">
          <div class="stat-card"><div class="stat-v mono" style="color:#1DB954">${{fmt(g.total_messages)}}</div><div class="stat-l">Messages</div><div class="stat-s">${{g.avg_msgs_per_day}}/day · <span class="${{g.yoy_pct>=0?'pos':'neg'}}">${{g.yoy_pct>=0?'+':''}}${{g.yoy_pct}}% YoY</span></div></div>
          <div class="stat-card"><div class="stat-v mono" style="color:#00E5FF">${{fmt(g.total_words)}}</div><div class="stat-l">Words Typed</div><div class="stat-s">≈ ${{g.novels_equivalent}} Harry Potter novels</div></div>
          <div class="stat-card"><div class="stat-v mono" style="color:#FF2E93">${{fmt(g.total_emojis)}}</div><div class="stat-l">Emojis Dropped</div><div class="stat-s">Top: ${{g.top_emojis[0]?.emoji || '😂'}} (${{fmt(g.top_emojis[0]?.count || 0)}}×)</div></div>
          <div class="stat-card"><div class="stat-v mono" style="color:#FFD60A">${{g.longest_streak_days}}d</div><div class="stat-l">Longest Streak</div><div class="stat-s">${{esc(g.longest_streak_range)}}</div></div>
          <div class="stat-card"><div class="stat-v mono" style="color:#9B5DE5">${{fmt(g.total_media)}}</div><div class="stat-l">Media Drops</div><div class="stat-s">${{fmt(g.total_links)}} links · ${{g.total_polls}} polls</div></div>
          <div class="stat-card"><div class="stat-v mono" style="color:#FF6B35">${{g.peak_hour_label}}</div><div class="stat-l">Peak Chaos Hour</div><div class="stat-s">Busiest day: ${{g.peak_weekday}} · ${{fmt(g.total_emojis)}} emojis</div></div>
        </div>
      `
    }},
    {{
      label: "Top Yappers",
      html: `
        <div class="kicker">CHAPTER 01 · LEADERBOARD &amp; YOY</div>
        <div class="h-lg">The Top Yappers of ${{DATA.meta.wrap_year}}</div>
        <div class="sub">Message counts vs. previous year (${{fmt(g.prev_year_messages)}} → ${{fmt(g.total_messages)}}).</div>
        ${{members.map(m => {{
          const s = ms[m];
          const w = (s.messages / maxMsgs * 100).toFixed(1);
          const yc = s.yoy_pct >= 0 ? "pos" : "neg";
          return `
            <div class="bar-item">
              <div class="bar-meta">
                <span><strong>#${{s.rank}} ${{esc(m)}}</strong> <span style="color:${{s.color}};font-size:12px;">${{s.archetype_icon}} ${{esc(s.archetype)}}</span></span>
                <span class="mono">${{fmt(s.messages)}} (${{s.share_pct}}%) · <span class="${{yc}}">${{s.yoy_pct>=0?"+":""}}${{s.yoy_pct}}%</span></span>
              </div>
              <div class="bar-track"><div class="bar-fill" style="width:${{w}}%;background:${{s.color}};"></div></div>
            </div>
          `;
        }}).join("")}}
      `
    }},
    {{
      label: "Peak Clock",
      html: `
        <div class="kicker">CHAPTER 02 · CLOCK &amp; HEATMAP</div>
        <div class="h-lg">Peak Chaos Hits at ${{g.peak_hour_label}}</div>
        <div class="sub">Busiest day of the week is <strong>${{g.peak_weekday}}</strong>. Here is the group's 24-hour rhythm and 7×24 heatmap.</div>
        <div class="card" style="margin-bottom:12px;">${{SVGS.hourly}}</div>
        <div class="card">${{SVGS.heatmap}}</div>
      `
    }},
    {{
      label: "Year Timeline",
      html: `
        <div class="kicker">CHAPTER 03 · TIMELINE &amp; EXPLOSIONS</div>
        <div class="h-lg">Monthly MVPs &amp; The Days It Exploded</div>
        <div class="sub">Peak single day hit ${{fmt(g.busiest_days[0].messages)}} messages on ${{esc(g.busiest_days[0].date_pretty)}} — with a ${{g.longest_silence_hours}}h longest radio silence.</div>
        <div class="card" style="margin-bottom:12px;">${{SVGS.monthly}}</div>
        <div class="grid-2">
          <div class="card">
            <div class="card-title">💥 Top 5 Busiest Days</div>
            ${{g.busiest_days.map((b,i) => `<div class="row-line"><span><b>#${{i+1}} ${{esc(b.date_pretty)}}</b><br/><small style="color:#00E5FF">${{esc(b.topics.slice(0,4).join(" · "))}}</small></span><span class="mono" style="color:#FF2E93">${{fmt(b.messages)}}</span></div>`).join("")}}
          </div>
          <div class="card">
            <div class="card-title">🪦 Longest Radio Silences</div>
            ${{g.top_silences.slice(0,4).map(s => `<div class="row-line"><span><b>${{s.hours}}h</b> (${{esc(s.from_date)}})</span><span style="font-size:11.5px;color:#94A3B8">💀 ${{esc(sname(s.killed_by))}} → ⚡ ${{esc(sname(s.revived_by))}}</span></div>`).join("")}}
          </div>
        </div>
      `
    }},
    {{
      label: "Words & Emojis",
      html: `
        <div class="kicker">CHAPTER 04 · VOCABULARY &amp; EMOJI DNA</div>
        <div class="h-lg">How The Boys Talk (Uncensored)</div>
        <div class="sub">Top content words across ${{fmt(g.total_words)}} words &amp; top emojis across ${{fmt(g.total_emojis)}} drops.</div>
        <div class="card" style="margin-bottom:12px;">
          <div class="card-title">🗣️ Top 24 Group Words</div>
          <div class="pill-wrap">
            ${{g.top_words.slice(0,24).map((w,i) => `<span class="pill" style="border-color:${{i<5?'#1DB954':(i<12?'#00E5FF':'#2C3654')}}">${{esc(w.word)}} <small>${{fmt(w.count)}}</small></span>`).join("")}}
          </div>
        </div>
        <div class="grid-4" style="grid-template-columns:repeat(auto-fit,minmax(85px,1fr));">
          ${{g.top_emojis.slice(0,12).map(e => `<div class="emoji-box"><div class="g">${{e.emoji}}</div><div class="c mono">${{fmt(e.count)}}</div></div>`).join("")}}
        </div>
      `
    }},
    {{
      label: "Social & Comedy",
      html: `
        <div class="kicker" style="color:#00E5FF">CHAPTER 05 · SOCIAL GRAPH &amp; COMEDY</div>
        <div class="h-lg">Bestie Pairs &amp; Comedy Snipers</div>
        <div class="sub">Who replies to whom most, and whose messages trigger the most laughs in the next 3 replies.</div>
        <div class="grid-2">
          <div class="card">
            <div class="card-title">💞 Top Power Duos</div>
            ${{g.power_duos.slice(0,6).map((d,i) => `<div class="row-line"><span><b>#${{i+1}} ${{esc(sname(d.pair[0]))}}</b> ↔ <b>${{esc(sname(d.pair[1]))}}</b></span><span class="mono" style="color:#00E5FF">${{fmt(d.interactions)}}</span></div>`).join("")}}
          </div>
          <div class="card">
            <div class="card-title">😂 Funniest (Laughs / 100 Msgs)</div>
            ${{[...members].sort((a,b)=>ms[b].laughs_per_100_msgs - ms[a].laughs_per_100_msgs).slice(0,6).map((m,i) => `<div class="row-line"><span><b>${{i+1}}. ${{esc(sname(m))}}</b></span><span class="mono" style="color:#FFD60A">${{ms[m].laughs_per_100_msgs}}/100 (${{fmt(ms[m].laughs_triggered)}})</span></div>`).join("")}}
          </div>
        </div>
      `
    }},
    {{
      label: "Media & Polls",
      html: `
        <div class="kicker" style="color:#FF6B35">CHAPTER 07 · MEDIA, LINKS &amp; POLLS</div>
        <div class="h-lg">Platform Crowns &amp; Top Polls</div>
        <div class="sub">${{fmt(g.total_media)}} media drops, ${{fmt(g.total_links)}} links, and ${{g.total_polls}} polls (${{g.total_poll_votes}} votes) + ${{DATA.meta_ai.messages}} Meta AI cameos.</div>
        <div class="grid-3" style="margin-bottom:14px;">
          ${{g.link_crowns.map(c => `<div class="stat-card"><div style="font-size:20px;">${{c.icon}}</div><div style="font-weight:800;margin-top:4px;">${{esc(c.winner)}}</div><div class="stat-l">${{esc(c.platform)}} · ${{c.count}}</div></div>`).join("")}}
        </div>
        <div class="card">
          <div class="card-title">🗳️ Highest-Turnout Polls</div>
          ${{g.top_polls.slice(0,4).map(p => `<div class="row-line"><span><b>“${{esc(p.question)}}”</b><br/><small style="color:#94A3B8">By ${{esc(sname(p.sender))}} · Winner: <span style="color:#1DB954">${{esc(p.winner)}}</span></small></span><span class="mono">${{p.total_votes}} votes</span></div>`).join("")}}
        </div>
      `
    }},
    {{
      label: "📸 Media Vault",
      html: `
        <div class="kicker" style="color:#FF2E93">CHAPTER 08 · ORIGINAL MEDIA VAULT</div>
        <div class="h-lg">Images, Videos, View-Once &amp; Voice Notes</div>
        <div class="sub"><strong>${{fmt(DATA.original_media.total_normal)}}</strong> normal media drops, <strong>${{fmt(DATA.original_media.total_view_once_pv)}}</strong> View-Once photos/videos (${{DATA.original_media.view_once_ratio_pct}}% secrecy rate), <strong>${{DATA.original_media.view_once_count}}</strong> View-Once VNs &amp; <strong>${{DATA.original_media.video_note_count}}</strong> circular video notes.</div>
        <div class="card" style="margin-bottom:12px;"><div class="card-title">📈 Normal Media vs. View-Once Photos &amp; Videos by Month</div>${{SVGS.origMedia}}</div>
        <div class="grid-2" style="margin-bottom:12px;">
          <div class="card">
            <div class="card-title">👁️ View-Once Photos &amp; Videos Leaderboard</div>
            ${{DATA.original_media.vo_leaderboard.map(r=>`<div class="row-line"><span><b>#${{r.rank}} ${{esc(r.member)}}</b></span><span class="mono" style="color:${{r.color}}"><b>${{fmt(r.count)}}</b> · ${{r.secrecy_pct}}% secrecy · peak ${{esc(r.peak_month)}}</span></div>`).join("")}}
          </div>
          <div class="card">
            <div class="card-title">🔒 View-Once VNs, 🎥 Video Notes &amp; 🎙️ Confirmed VNs</div>
            ${{DATA.original_media.view_once_events.map(e=>`<div class="row-line"><span>🔒 View-Once VN · ${{esc(e.date)}}</span><span class="mono" style="color:#FF2E93">${{esc(e.sender)}}</span></div>`).join("")}}
            ${{DATA.original_media.video_note_events.map(e=>`<div class="row-line"><span>🎥 Video Note · ${{esc(e.date)}}</span><span class="mono" style="color:#00E5FF">${{esc(e.sender)}}</span></div>`).join("")}}
            <div class="card-title" style="margin-top:12px;">🎙️ Confirmed VN Senders</div>
            ${{DATA.original_media.confirmed_senders.map((x,i)=>`<div class="row-line"><span><b>${{i+1}}. ${{esc(x.member)}}</b></span><span class="mono" style="color:${{x.color}}">${{x.count}} confirmed VNs</span></div>`).join("")}}
          </div>
        </div>
        <div class="card" style="margin-bottom:12px;"><div class="card-title">🎙️ Voice Note Buzz &amp; Confirmed Drops by Month</div>${{SVGS.vn}}</div>
        <div class="card">
          <div class="card-title">💬 Real Voice-Note &amp; View-Once Lore</div>
          ${{[...(DATA.original_media.quotes||[]), ...(DATA.original_media.vo_quotes||[])].slice(0,4).map(q=>`<div class="row-line"><span><b>${{esc(sname(q.sender))}}</b> <small style="color:#94A3B8">(${{esc(q.date)}})</small>: “${{esc(q.text)}}”</span></div>`).join("")}}
        </div>
      `
    }},
    {{
      label: "🎬 Cinema",
      html: `
        <div class="kicker" style="color:#FFD60A">CHAPTER 09 · MOVIES, SHOWS &amp; POP CULTURE</div>
        <div class="h-lg">Cinema &amp; Movie Planning War Room</div>
        <div class="sub"><strong>${{fmt(DATA.cinema.total_cinema_msgs)}}</strong> cinema &amp; pop-culture messages (${{DATA.cinema.cinema_share_pct}}% of chat) · <strong>${{DATA.cinema.movie_polls_count}}</strong> movie polls.</div>
        <div class="card" style="margin-bottom:12px;">
          ${{SVGS.cinema}}
          <div class="grid-4" style="margin-top:10px;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));">
            ${{DATA.cinema.monthly.map(mt=>`<div style="background:#131829;border:1px solid #242D47;border-radius:10px;padding:7px 9px;"><div style="display:flex;justify-content:space-between;font-size:12px;"><strong>${{esc(mt.label)}}</strong><span class="mono" style="color:#FFD60A">${{mt.count}}</span></div><div style="font-size:11px;color:#CBD5E1;margin-top:2px;">${{(mt.top_title_counts||[]).slice(0,2).map(x=>`${{esc(x.title)}} (${{x.count}})`).join(", ") || "General movie talk"}}</div></div>`).join("")}}
          </div>
        </div>
        <div class="grid-2" style="margin-bottom:12px;">
          <div class="card">
            <div class="card-title">🍿 Top Movies, Shows &amp; Franchises</div>
            ${{DATA.cinema.top_titles.slice(0,10).map((t,i)=>`<div class="row-line"><span><b>${{i+1}}. ${{esc(t.title)}}</b> <small style="color:#94A3B8">(${{esc(t.category)}})</small></span><span class="mono" style="color:#FFD60A">${{t.count}} · ${{esc(sname(t.biggest_fan))}} · ${{esc(t.peak_month)}}</span></div>`).join("")}}
          </div>
          <div class="card">
            <div class="card-title">📽️ Screen Snobbery &amp; Planning Crew</div>
            ${{DATA.cinema.venues.slice(0,5).map(v=>`<div class="row-line"><span><b>${{esc(v.venue)}}</b></span><span class="mono" style="color:#00E5FF">${{v.count}} mentions</span></div>`).join("")}}
            <div class="card-title" style="margin-top:12px;">🔥 Peak Movie Chaos Days</div>
            ${{DATA.cinema.chaos_days.slice(0,4).map(d=>`<div class="row-line"><span><b>${{esc(d.date_pretty)}}</b><br/><small style="color:#00E5FF">${{esc(d.titles.join(" · "))}}</small></span><span class="mono" style="color:#FFD60A">${{d.cinema_msgs}}</span></div>`).join("")}}
          </div>
        </div>
        <div class="card">
          <div class="card-title">💬 Real Dispatches From The War Room</div>
          ${{DATA.cinema.quotes.slice(0,4).map(q=>`<div class="row-line"><span><b>${{esc(sname(q.sender))}}</b> <small style="color:#94A3B8">(${{esc(q.date)}} · ${{esc(q.title)}})</small>: “${{esc(q.text)}}”</span></div>`).join("")}}
        </div>
      `
    }},
    {{
      label: "20 Trophies",
      html: `
        <div class="kicker" style="color:#FFD60A">CHAPTER 08 · THE AWARDS WALL</div>
        <div class="h-lg">20 Superlative Trophies</div>
        <div class="sub">Every standout record of ${{esc(DATA.meta.years_span)}}. Click Next to flip through all ${{members.length}} individual member cards!</div>
        <div class="grid-4">
          ${{DATA.superlatives.map(s => `
            <div class="stat-card" style="padding:11px 12px;">
              <div style="font-size:11px;color:#94A3B8;font-weight:700;">${{s.icon}} ${{esc(s.title)}}</div>
              <div style="font-size:14.5px;font-weight:800;margin-top:4px;">${{esc(s.winner)}}</div>
              <div class="mono" style="font-size:13px;color:#1DB954;font-weight:800;margin-top:2px;">${{esc(s.metric)}}</div>
              <div style="font-size:11px;color:#94A3B8;margin-top:2px;">${{esc(s.sub)}}</div>
            </div>
          `).join("")}}
        </div>
      `
    }},
  ];

  // Add 1 dedicated story slide per member (9 slides)
  members.forEach(m => {{
    slides.push({{
      label: sname(m),
      html: renderMemberCardHTML(m)
    }});
  }});
  return slides;
}}

const SLIDES = buildSlides();
let curSlide = 0;

function renderStory() {{
  const stage = document.getElementById("story-stage");
  stage.style.animation = "none";
  void stage.offsetWidth;
  stage.style.animation = "fadeUp 0.3s ease";
  stage.innerHTML = SLIDES[curSlide].html;
  document.getElementById("slide-counter").textContent = `${{curSlide + 1}} / ${{SLIDES.length}} · ${{SLIDES[curSlide].label}}`;

  document.getElementById("progress-row").innerHTML = SLIDES.map((_, i) =>
    `<div class="prog-seg ${{i < curSlide ? 'done' : (i === curSlide ? 'active' : '')}}" onclick="goSlide(${{i}})" title="${{esc(SLIDES[i].label)}}"></div>`
  ).join("");

  document.getElementById("jump-strip").innerHTML = SLIDES.map((s, i) =>
    `<button class="jump-pill ${{i === curSlide ? 'active' : ''}}" onclick="goSlide(${{i}})">${{esc(s.label)}}</button>`
  ).join("");
}}
function goSlide(i) {{ curSlide = Math.max(0, Math.min(SLIDES.length - 1, i)); renderStory(); }}
function nextSlide() {{ goSlide((curSlide + 1) % SLIDES.length); }}
function prevSlide() {{ goSlide((curSlide - 1 + SLIDES.length) % SLIDES.length); }}

document.addEventListener("keydown", (e) => {{
  if (document.getElementById("story-view").style.display === "none") return;
  if (e.key === "ArrowRight") nextSlide();
  if (e.key === "ArrowLeft") prevSlide();
}});

function setMode(mode) {{
  document.getElementById("story-view").style.display = mode === "story" ? "block" : "none";
  document.getElementById("explorer-view").style.display = mode === "explorer" ? "block" : "none";
  document.getElementById("btn-story").classList.toggle("active", mode === "story");
  document.getElementById("btn-explorer").classList.toggle("active", mode === "explorer");
}}

function setTab(id, btn) {{
  document.querySelectorAll(".tab-panel").forEach(p => p.classList.remove("active"));
  document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
  document.getElementById("tab-" + id).classList.add("active");
  btn.classList.add("active");
}}

function renderExplorer() {{
  const g = DATA.group;
  const members = DATA.members_order;
  const ms = DATA.members;

  // Overview
  document.getElementById("tab-overview").innerHTML = SLIDES[0].html + '<div style="height:18px;"></div><div class="card">' + SLIDES[1].html + '</div>';

  // Time
  document.getElementById("tab-time").innerHTML = SLIDES[2].html + '<div style="height:18px;"></div>' + SLIDES[3].html;

  // Words
  const wot = g.wall_of_text;
  document.getElementById("tab-words").innerHTML = SLIDES[4].html + `
    <div class="grid-2" style="margin-top:16px;">
      <div class="card">
        <div class="card-title">🧠 Vocabulary Richness (MATTR)</div>
        ${{[...members].sort((a,b)=>ms[b].vocab_richness_mattr - ms[a].vocab_richness_mattr).map((m,i)=>`<div class="row-line"><span>${{i+1}}. ${{esc(m)}}</span><span class="mono">${{ms[m].vocab_richness_mattr}}% · ${{fmt(ms[m].unique_words)}} unique</span></div>`).join("")}}
      </div>
      <div class="card">
        <div class="card-title">📜 Wall of Text Record — ${{esc(wot.member)}} (${{wot.words}} words · ${{esc(wot.date)}})</div>
        <p style="color:#CBD5E1;font-size:13.5px;line-height:1.6;">“${{esc(wot.snippet)}}”</p>
      </div>
    </div>
  `;

  // Social
  document.getElementById("tab-social").innerHTML = `
    <div class="grid-2" style="margin-bottom:16px;">
      <div class="card">
        <div class="card-title">🕸️ ${{members.length}} × ${{members.length}} Reply Interaction Matrix (Row → Col)</div>
        ${{SVGS.matrix}}
      </div>
      <div class="card">
        <div class="card-title">💞 Top Power Duos</div>
        ${{g.power_duos.map((d,i)=>`<div class="row-line"><span><b>#${{i+1}} ${{esc(d.pair[0])}}</b> ↔ <b>${{esc(d.pair[1])}}</b></span><span class="mono" style="color:#00E5FF">${{fmt(d.interactions)}}</span></div>`).join("")}}
      </div>
    </div>
    <div class="grid-3">
      <div class="card"><div class="card-title">😂 Comedy Snipers (Laughs/100)</div>${{[...members].sort((a,b)=>ms[b].laughs_per_100_msgs-ms[a].laughs_per_100_msgs).map((m,i)=>`<div class="row-line"><span>${{i+1}}. ${{esc(sname(m))}}</span><span class="mono" style="color:#FFD60A">${{ms[m].laughs_per_100_msgs}}/100 (${{fmt(ms[m].laughs_triggered)}})</span></div>`).join("")}}</div>
      <div class="card"><div class="card-title">✏️ Edits &amp; 🕵️ Deletions</div>${{[...members].sort((a,b)=>ms[b].edits_count-ms[a].edits_count).map((m,i)=>`<div class="row-line"><span>${{i+1}}. ${{esc(sname(m))}}</span><span class="mono">${{fmt(ms[m].edits_count)}} edits · ${{ms[m].deletes_count}} del</span></div>`).join("")}}</div>
      <div class="card"><div class="card-title">⚡ Revivals &amp; 🪦 Thread Kills</div>${{[...members].sort((a,b)=>ms[b].revivals-ms[a].revivals).map((m,i)=>`<div class="row-line"><span>${{i+1}}. ${{esc(sname(m))}}</span><span class="mono">${{ms[m].revivals}} rev · ${{ms[m].thread_kills}} kills</span></div>`).join("")}}</div>
    </div>
  `;

  // Media
  document.getElementById("tab-media").innerHTML = SLIDES[6].html + `
    <div class="card" style="margin-top:16px;border-color:#00E5FF55;">
      <div class="card-title" style="color:#00E5FF">🤖 Meta AI Cameo</div>
      <p style="color:#CBD5E1;font-size:13.5px;">Meta AI sent <b>${{DATA.meta_ai.messages}}</b> messages ${{DATA.meta_ai.yoy_pct === null ? '(brand new debut this year!)' : `(<span class="${{DATA.meta_ai.yoy_pct>=0?'pos':'neg'}}">${{DATA.meta_ai.yoy_pct>=0?'+':''}}${{DATA.meta_ai.yoy_pct}}%</span> vs ${{DATA.meta_ai.prev_year_messages}} prior year)`}}. Top summoners: ${{DATA.meta_ai.top_summoners.map(x=>`${{esc(x.member)}} (${{x.count}}×)`).join(", ")}}.</p>
    </div>
  `;

  // Original Media Vault & Voice Notes
  document.getElementById("tab-voice").innerHTML = SLIDES[7].html;

  // Cinema
  document.getElementById("tab-cinema").innerHTML = SLIDES[8].html;

  // Awards
  document.getElementById("tab-awards").innerHTML = SLIDES[9].html;

  // Individual Member Selector
  const mBar = members.map((m, i) => `<button class="m-sel-btn ${{i===0?'active':''}}" style="color:${{ms[m].color}}" onclick="selectMember('${{m.replace(/'/g,"\\\\'")}}', this)">${{ms[m].archetype_icon}} ${{esc(m)}}</button>`).join("");
  document.getElementById("tab-members").innerHTML = `<div class="member-select-bar">${{mBar}}</div><div class="card" id="member-detail-box">${{renderMemberCardHTML(members[0])}}</div>`;
}}

function selectMember(name, btn) {{
  document.querySelectorAll(".m-sel-btn").forEach(b => b.classList.remove("active"));
  btn.classList.add("active");
  document.getElementById("member-detail-box").innerHTML = renderMemberCardHTML(name);
}}

renderStory();
renderExplorer();
</script>
</body>
</html>
"""


def _ensure_utf8_stdio() -> None:
    """Prevent UnicodeEncodeError on Windows cp1252 terminals."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def generate(
    input_json: Path,
    output_html: Path,
    output_pdf: Path,
    save_print_html: bool = False,
    skip_pdf: bool = False,
) -> Path | None:
    data = json.loads(input_json.read_text(encoding="utf-8"))

    # 1. Interactive HTML Web Experience
    interactive_html = build_interactive_html(data)
    output_html.write_text(interactive_html, encoding="utf-8")
    print(f"Wrote interactive HTML: {output_html} ({output_html.stat().st_size / 1024:.1f} KB)")

    # 2. Dedicated Print Poster HTML -> Multi-Page PDF via WeasyPrint
    pdf_html = build_pdf_html(data)
    print_html_path = output_pdf.with_name(f"{output_pdf.stem}_print.html")
    if save_print_html or skip_pdf:
        print_html_path.write_text(pdf_html, encoding="utf-8")
        print(f"Wrote print-ready HTML: {print_html_path} ({print_html_path.stat().st_size / 1024:.1f} KB)")

    if skip_pdf:
        print("Skipped WeasyPrint PDF rendering (--no-pdf). Open the print-ready HTML in Chrome/Edge → Ctrl+P → Save as PDF.")
        return None

    try:
        import weasyprint
    except (ImportError, OSError) as exc:
        if not print_html_path.exists():
            print_html_path.write_text(pdf_html, encoding="utf-8")
        print(
            f"\n[!] Could not load WeasyPrint PDF engine ({exc}).\n"
            f"    Interactive HTML is ready at: {output_html}\n"
            f"    Print-ready A4 deck saved to: {print_html_path}\n"
            f"    Tip: Open {print_html_path.name} in Chrome/Edge and press Ctrl+P → Save as PDF (enable Background Graphics),\n"
            f"         or install GTK3 / run via WSL2 for direct WeasyPrint PDF generation (see README.md).\n",
            file=sys.stderr,
        )
        return None

    print(f"Rendering high-res PDF deck to {output_pdf} via WeasyPrint...")
    weasyprint.HTML(string=pdf_html).write_pdf(str(output_pdf))
    print(f"Wrote PDF deck: {output_pdf} ({output_pdf.stat().st_size / 1024:.1f} KB)")
    return output_pdf


def main() -> None:
    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Generate interactive HTML & PDF Wrapped recap.")
    parser.add_argument("--input", "-i", default=DEFAULT_INPUT_JSON, help="Input recap_data.json")
    parser.add_argument("--html", default=DEFAULT_OUTPUT_HTML, help="Output interactive HTML file")
    parser.add_argument("--pdf", default=DEFAULT_OUTPUT_PDF, help="Output PDF deck file")
    parser.add_argument("--no-pdf", action="store_true", help="Skip WeasyPrint PDF rendering and write print-ready HTML instead")
    parser.add_argument("--debug-print-html", action="store_true", help="Also save <pdf_stem>_print.html")
    args = parser.parse_args()

    generate(
        input_json=Path(args.input),
        output_html=Path(args.html),
        output_pdf=Path(args.pdf),
        save_print_html=args.debug_print_html,
        skip_pdf=args.no_pdf,
    )


if __name__ == "__main__":
    main()
