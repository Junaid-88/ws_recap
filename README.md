# WhatsApp Group Wrapped

Turn any WhatsApp group chat `.txt` export into a **Spotify Wrapped–style recap**: a high-resolution multi-page **PDF poster deck** (ready to drop straight into the group chat) and an **offline interactive HTML web experience** (Story Mode + Full Dashboard).

Everything runs **100% locally and offline**—your private chat history never leaves your machine.

---

## What It Generates

### Group Chapters (13 A4 Poster Pages)
1. **Cover Poster** — Total messages, words (in Harry Potter novel equivalents), emojis, longest active streak, original media, peak chaos hour, and the full cast of auto-assigned archetypes.
2. **Top Yappers & Year-over-Year (YoY) Shakeup** — Ranked leaderboard with apples-to-apples YoY % change, rank deltas, Biggest Glow-Up, Biggest Fall-Off, and Crown Change / Defending Champion.
3. **Clock & Rhythm** — 24-hour curve, 7×24 day-by-hour intensity heatmap, weekday bars, Night Owls vs. Early Birds.
4. **Year in Motion & Days It Exploded** — Monthly volume & MVPs, monthly themes, Top 5 highest-volume days, active streaks, and longest radio silences.
5. **Vocabulary & Emoji DNA** — Top 26 group words, Top 12 emojis, volume-fair Vocabulary Richness (MATTR), and longest single "Wall of Text" message.
6. **Social Graph & Dynamics** — N×N reply interaction matrix, Top 6 Power Duos, Fastest Instant Repliers, Chat Revivalists (4h+ gaps), Thread Killers, `@mentions`, `@all` abusers, and admin/pin lore.
7. **Comedy, Chaos & Meta AI Cameo** — Data-backed *Comedy Sniper* score (laughs triggered in the next 3 messages), Perfectionists (edits), FBI Redacted (deleted messages), ALL-CAPS shouters, Solo Monologue records, and Meta AI stats.
8. **Media, Links & Polls** — Media Lords, link platform breakdown & crowns (YouTube, Instagram, Reddit, X, Google Maps, Poll Master), and highest-turnout polls.
9. **Original Media Vault (Part 1)** — Separates normal media (`<Media omitted>`) from Android WhatsApp's disappearing **View-Once Photos & Videos**, with monthly dual charts, View-Once Leaderboard, and Secrecy %.
10. **Original Media Vault (Part 2)** — Exact `<View once voice message omitted>` logs, exact `<Video note omitted>` logs, monthly voice-note buzz & confirmed drops, and chat lore quotes.
11. **Cinema & Monthly Movie Calendar** — Monthly movie/show hype curve, a 12-month calendar of what movies/shows dominated each month, and Top 12 franchises.
12. **The Movie Planning War Room** — Theater & screen snobbery leaderboard (IMAX, 4DX, Dolby, etc.), Movie Planning Squad, Cinephile Leaderboard, Top 5 movie-planning chaos days, and real war-room quotes.
13. **The 20 Superlative Trophies** — Full 4×5 awards poster wall.

### Individual Member Dossiers (4 A4 Poster Pages per Member)
- **Page 1 of 4:** Unique auto-assigned archetype, bio, signature emoji, 6 core KPIs, TF-IDF signature catchphrases, top words, 24-hour sparkline, top emojis, Social DNA, and Chaos/Links ledger.
- **Page 2 of 4:** 12-month volume chart, **Personal Original Media Vault** (Normal vs. View-Once photos/videos monthly chart + View-Once VNs & Video Notes), and **Personal Cinema Profile**.
- **Pages 3 & 4 of 4 (`Year in Stories`):** 12-month magazine spread (6 cards per page) with each month's headline, paragraph summary, and verbatim highlight quote.

---

## Prerequisites

- **Python 3.11+** and **[uv](https://docs.astral.sh/uv/)**
- **WeasyPrint system libraries** (for direct PDF rendering):
  - **Ubuntu / Debian / Windows WSL2 (Recommended on Windows):**
    ```bash
    sudo apt install libpango-1.0-0 libpangocairo-1.0-0 libcairo2 libgdk-pixbuf-2.0-0 fonts-noto-color-emoji
    ```
  - **macOS (Homebrew):**
    ```bash
    brew install pango cairo gdk-pixbuf
    ```
  - **Arch Linux:**
    ```bash
    sudo pacman -S pango cairo gdk-pixbuf2 noto-fonts-emoji
    ```
  - **Windows (Native PowerShell — no WSL):**
    - Install `uv`: `winget install astral-sh.uv` (or see [uv install docs](https://docs.astral.sh/uv/getting-started/installation/)).
    - **Option A (Zero native DLL setup — easiest):** Run with `--no-pdf` (or run normally and let it fall back automatically). It generates the full **interactive HTML** plus a **print-ready A4 HTML deck** (`*_print.html`) that you can open in Edge/Chrome and press `Ctrl+P` → **Save as PDF** (with *Background graphics* enabled).
    - **Option B (Direct WeasyPrint PDF):** Install GTK3 via [MSYS2](https://www.msys2.org/) (`pacman -S mingw-w64-x86_64-pango`) and add `C:\msys64\mingw64\bin` to your `PATH` (see [WeasyPrint Windows docs](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html#windows)).
    - **Option C (WSL2 — Recommended):** Install Ubuntu on WSL2, run the Ubuntu `apt` command above, pass your Windows path like `--input "/mnt/c/Users/<You>/Downloads/WhatsApp Chat with My Group.txt"`, and run `explorer.exe .` to open the generated PDF & HTML straight in Windows.

---

## Step 1: Export Your WhatsApp Chat

1. Open any group chat (or 1-on-1 chat) in WhatsApp.
2. Tap **Menu (⋮) → More → Export chat → Without media** (on iOS: tap the group name → **Export Chat → Without Media**).
3. Drop the exported `WhatsApp Chat with <Your Group>.txt` file into this folder.

**Plug-and-play auto-detection:**
- **Members & Group Name:** All member names, collision-free short names, and the group title are **automatically extracted** from your `.txt` file—no configuration needed.
- **Android & iOS Formats:** Automatically parses Android (`DD/MM/YYYY, HH:MM - ...`), iOS (`[DD/MM/YYYY, HH:MM:SS] ...`), 12-hour `AM/PM` or 24-hour clocks, 2- or 4-digit years, and auto-detects `DD/MM` vs. US `MM/DD` date ordering.

---

## Step 2: Install & Run

```bash
# 1. Install Python dependencies into .venv
uv sync

# 2. Run for a specific Wrapped year (Dec 1 of Y-1 through Nov 30 of Y)
uv run python main.py --input "WhatsApp Chat with My Group.txt" --year 2026
```

If there is only one `WhatsApp Chat*.txt` file in the directory, `--input` is auto-detected:

```bash
uv run python main.py --year 2026
```

### Optional: Preview & Rename / Merge Members (`--list-members` & `--aliases`)

Want to turn raw phone numbers into names, add nicknames, or merge someone's old and new numbers?

```bash
# Preview every auto-extracted sender & message count
uv run python main.py --year 2026 --list-members
```

Create an `aliases.json` (gitignored by default):

```json
{
  "+1 555-0192": "Alex",
  "Alex Work": "Alex",
  "Samuel J": "Sam"
}
```

Then pass `--aliases aliases.json`:

```bash
uv run python main.py --year 2026 --aliases aliases.json
```

### CLI Options

| Flag | Description | Example |
| :--- | :--- | :--- |
| `--input`, `-i` | Path to WhatsApp `.txt` export (auto-detected if omitted) | `--input "WhatsApp Chat with Friends.txt"` |
| `--year`, `-y` | Wrapped year `Y` (filters `Dec 1 (Y-1)` → `Nov 30 Y`) | `--year 2026` |
| `--start` | Custom start date `YYYY-MM-DD` (inclusive) | `--start 2025-01-01` |
| `--end` | Custom end date `YYYY-MM-DD` (inclusive; defaults to latest msg) | `--end 2025-12-31` |
| `--name` | Override group display name (inferred from filename otherwise) | `--name "The Crew"` |
| `--aliases` | Optional JSON file mapping raw sender names/numbers to nicknames (also merges duplicates) | `--aliases aliases.json` |
| `--list-members` | Print all auto-extracted member names & message counts and exit | `--list-members` |
| `--min-msgs` | Minimum messages for a member to appear in leaderboards (default `50`) | `--min-msgs 100` |
| `--json` / `--html` / `--pdf` | Custom output file paths | `--pdf wrapped.pdf` |
| `--no-pdf` | Skip WeasyPrint PDF rendering; writes interactive HTML + print-ready `*_print.html` (handy on native Windows without GTK3) | `--no-pdf` |

Running `main.py` produces:
- `recap_data_<year>.json` — Full structured analytics payload
- `<group_slug>_wrapped_<year>.html` — Standalone offline interactive web app
- `<group_slug>_wrapped_<year>.pdf` — Multi-page A4 Spotify Wrapped PDF deck

---

## Optional: Rich Editorial Monthly Stories (LLM-Assisted)

By default, `analyze.py` runs **100% offline** and generates pure-Python monthly topic summaries + top verbatim quotes for Pages 3 & 4 of each member's dossier.

To upgrade those to rich, multi-sentence editorial paragraphs (without sending your entire raw chat to an LLM):

1. **Extract a compact high-signal monthly digest** (~3 KB per person-month, scoring distinctive lift words, bigrams, themes, and up to 26 diverse messages/month):
   ```bash
   uv run python extract_monthly_digests.py --input "WhatsApp Chat with My Group.txt" --year 2026
   ```
   This creates `monthly_digests_2026.json`.

2. **Generate `monthly_stories_2026.json`** using your preferred local LLM (e.g., Ollama), coding agent, or API with this exact schema:
   ```json
   {
     "Member Full Name": {
       "2025-12": {
         "headline": "3-6 Word Chapter Title",
         "paragraph": "A 3-4 sentence (45-65 word) summary grounded strictly in that month's digest.",
         "highlight_quote": "A short verbatim quote (<= 110 chars) from that month's messages."
       }
     }
   }
   ```

3. **Re-run the build**—`analyze.py` automatically detects `monthly_stories_<year>.json` and renders all chapters into both the PDF and interactive HTML:
   ```bash
   uv run python main.py --year 2026
   ```

---

## Project Structure

```text
.
├── main.py                     # One-command pipeline runner (analyze + render)
├── analyze.py                  # WhatsApp parser & full analytics engine
├── generate_recap.py           # Vector SVG charts, interactive HTML & WeasyPrint PDF builder
├── extract_monthly_digests.py  # High-signal monthly digest extractor for optional LLM stories
├── pyproject.toml              # uv dependencies (emoji, weasyprint)
└── uv.lock                     # Locked dependency versions
```

---

## Customization

- **Movies, Shows & Theaters:** Edit `POP_CULTURE_TITLES` and `THEATER_VENUES` near the top of `analyze.py` to match your group's favorite franchises and local cinemas.
- **Stopwords:** Add your group's language/dialect filler words to `STOPWORDS` in `analyze.py` so signature catchphrases and content words shine.

---

## Privacy Note

`.gitignore` excludes all `*.txt`, `recap_data*.json`, `monthly_digests_*.json`, `monthly_stories_*.json`, `*.html`, and `*.pdf` files by default so you never accidentally commit private chats or generated recaps.

## License

[MIT](LICENSE)
