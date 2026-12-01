#!/usr/bin/env python3
"""Year-agnostic WhatsApp Group Chat Analytics Engine.

Parses any WhatsApp .txt export, filters a target date window (via --year or --start/--end),
computes apples-to-apples Year-over-Year comparisons against the prior year, and writes
comprehensive group and per-member metrics to JSON.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import emoji

# Default output filename
DEFAULT_OUTPUT_JSON = "recap_data.json"


def ensure_utf8_stdio() -> None:
    """Prevent UnicodeEncodeError on Windows cp1252 terminals when printing emojis/arrows."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def find_default_chat_file() -> Path:
    """Locate a WhatsApp .txt export in the current directory if --input is omitted."""
    candidates = sorted(Path(".").glob("WhatsApp Chat*.txt"))
    if candidates:
        return candidates[0]
    txts = sorted(Path(".").glob("*.txt"))
    if len(txts) == 1:
        return txts[0]
    raise FileNotFoundError(
        "No WhatsApp .txt chat export found in current directory. Pass --input path/to/chat.txt"
    )


def infer_group_name(chat_path: Path) -> str:
    """Extract a clean group name from 'WhatsApp Chat with <Name>.txt'."""
    stem = chat_path.stem
    prefix = "WhatsApp Chat with "
    if stem.lower().startswith(prefix.lower()):
        return stem[len(prefix):].strip() or "Group Chat"
    return stem.replace("_", " ").strip() or "Group Chat"


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return slug or "group_chat"


def build_short_names(members: list[str]) -> dict[str, str]:
    """Generate compact, collision-free display names for tight chart axes."""
    firsts = Counter(m.split()[0] for m in members if m.split())
    result: dict[str, str] = {}
    used: set[str] = set()
    for m in members:
        parts = m.split()
        if not parts:
            short = m
        elif len(parts) == 1 or firsts[parts[0]] == 1:
            short = parts[0]
        else:
            # Disambiguate colliding first names (e.g., "Alex M." or "A. Smith")
            short = f"{parts[0][0]}. {parts[-1]}"
            if short in used:
                short = f"{parts[0]} {parts[-1][0]}."
        if len(short) > 12:
            short = short[:11] + "…"
        result[m] = short
        used.add(short)
    return result


# Universal WhatsApp export line patterns:
#  - Android: DD/MM/YYYY, HH:MM - Rest  (or 12-hour am/pm with optional \u202f)
#  - iOS:     [DD/MM/YYYY, HH:MM:SS] Rest  (or 12-hour AM/PM, 2- or 4-digit year)
ANDROID_LINE_RE = re.compile(
    r"^[\u200e\u200f]?(\d{1,2}/\d{1,2}/\d{2,4}),\s+(\d{1,2}:\d{2}(?::\d{2})?(?:[\s\u202f]?[apAP][mM])?)\s+-\s+(.*)$"
)
IOS_LINE_RE = re.compile(
    r"^[\u200e\u200f]?\[(\d{1,2}/\d{1,2}/\d{2,4}),\s+(\d{1,2}:\d{2}(?::\d{2})?(?:[\s\u202f]?[apAP][mM])?)\]\s+(.*)$"
)
URL_RE = re.compile(r"https?://\S+")
DOMAIN_RE = re.compile(r"https?://(?:www\.)?([^/\s<>\"']+)")
MENTION_RE = re.compile(r"@\u2068([^\u2069]+)\u2069")
WORD_RE = re.compile(r"[a-zA-Z0-9']+")

# Laugh / humor reaction detector
LAUGH_TEXT_RE = re.compile(
    r"\b(?:h+a+h+a+[ha]*|l+m+a+o+|l+m+f+a+o+|l+o+l+|r+o+f+l+|b+w+a+h+a+|h+e+h+e+|d+e+a+d+|d+e+d+|c+r+y+i+n+g+)\b",
    re.IGNORECASE,
)
LAUGH_EMOJIS = {"😂", "🤣", "💀", "☠️", "😭", "😆", "😹", "🪦"}

# Cinema, TV Shows, Pop Culture & Movie-Planning Matchers (year-agnostic across 2022-2026+)
CINEMA_CTX_RE = re.compile(
    r"\b(?:movie|movies|film|films|cinema|theatre|theater|theatres|theaters|imax|pcx|"
    r"prasads?|barco|4dx|pvr|inox|amb|aaa|dolby|atmos|epiq|screenx|bookmyshow|bms|"
    r"ticket|tickets|tix|showtime|screening|trailer|teaser|odyssey|nolan|spider[\s-]?man|"
    r"spidey|avengers|doomsday|dune|batman|superman|supergirl|marvel|mcu|dcu|netflix|"
    r"hotstar|prime|anime|episode|season|finale|review|reviews|rating|rated|box office|"
    r"letterboxd|imdb|rotten|spoiler|spoilers|re-?release|fdfs|matinee|recliner|seats|"
    r"booking|hotd|aemond|rhaenyra|targaryen|stranger things|sinners|wuthering|hail mary|"
    r"marty supreme|one battle|hamnet|avatar|deadpool|wolverine|oppenheimer|interstellar|"
    r"rajamouli|vanga|dhurandhar|varanasi|pushpa|kalki|salaar|devara|peddi|paradise)\b",
    re.IGNORECASE,
)
BOOKING_RE = re.compile(
    r"\b(?:book|booking|booked|ticket|tickets|tix|seat|seats|row|bms|bookmyshow|district|showtime|slot|fdfs|morning show|night show|matinee)\b",
    re.IGNORECASE,
)
SCREEN_SNOB_RE = re.compile(
    r"\b(?:pcx|prasads?|imax|barco|hdr|4dx|pvr|amb|aaa|inox|dolby|atmos|epiq|screenx|screen|theatre|theater|recliner|projection|aspect ratio)\b",
    re.IGNORECASE,
)
CRITIC_RE = re.compile(
    r"\b(?:review|reviews|rating|rated|letterboxd|imdb|rotten|masterpiece|mid|overrated|underrated|cinematography|soundtrack|score|cgi|ending|climax|spoiler|spoilers|plot|villain|acting|cast|director|trailer|teaser|rewatch|oscar|oscars)\b",
    re.IGNORECASE,
)
FLAKE_RE = re.compile(
    r"\b(?:cancel|postpone|reschedule|skip|ott|torrent|pirate|next week|can't make|cant make|not coming|plan drop|drop kr)\b",
    re.IGNORECASE,
)
MOVIE_POLL_RE = re.compile(
    r"movie|pcx|imax|4dx|barco|show|ticket|seat|watch|odyssey|dune|avatar|spider|sinners|superman|mi8|conjuring|re-?release|screen|amb|pvr|prasad|friday|saturday|sunday",
    re.IGNORECASE,
)
VN_STRICT_RE = re.compile(
    r"\b(?:vn|vns|voice\s*notes?|voice\s*messages?|voice\s*msgs?|voicenotes?)\b",
    re.IGNORECASE,
)
VIEW_ONCE_TEXT_RE = re.compile(
    r"\b(?:view[\s-]?once|one[\s-]?time\s+(?:pe|daal|bhej|diya|pic|vid|video|photo|snap|msg))\b",
    re.IGNORECASE,
)
MEDIA_CLUE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Photos / Pics / Screenshots", re.compile(r"\b(?:pic|pics|photo|photos|selfie|screenshot|ss|image|img|dp)\b", re.I)),
    ("Videos / Clips / Reels", re.compile(r"\b(?:vid|vids|video|videos|clip|clips|reel|reels|edit|edits)\b", re.I)),
    ("Stickers / GIFs / Memes", re.compile(r"\b(?:sticker|stickers|gif|gifs|meme|memes)\b", re.I)),
    ("Voice Notes (VN)", VN_STRICT_RE),
    ("View-Once ('One Time')", VIEW_ONCE_TEXT_RE),
]

POP_CULTURE_TITLES: list[tuple[str, str, re.Pattern[str]]] = [
    ("Westeros / HOTD", "TV", re.compile(r"\b(?:hotd|aemond|rhaenyra|daemon|house of the dragon|knight of the seven|targaryen|game of thrones|ser duncan|dunk|westeros)\b", re.I)),
    ("Dune", "Movie", re.compile(r"\b(?:dune|messiah|paul atreides|villeneuve)\b", re.I)),
    ("The Odyssey", "Movie", re.compile(r"\bodyssey\b", re.I)),
    ("Spider-Man", "Movie", re.compile(r"\b(?:spider[\s-]?man|brand new day|spidey)\b", re.I)),
    ("Nolan / Interstellar / Oppy", "Movie", re.compile(r"\b(?:nolan|interstellar|oppenheimer)\b", re.I)),
    ("Avengers / Doomsday", "Movie", re.compile(r"\b(?:avengers|doomsday|secret wars)\b", re.I)),
    ("Batman / Superman / DC", "Movie", re.compile(r"\b(?:batman|superman|supergirl|joker|penguin|dcu|james gunn|pattinson)\b", re.I)),
    ("Marvel / MCU", "Movie", re.compile(r"\b(?:marvel|mcu|fantastic four|thunderbolts|daredevil)\b", re.I)),
    ("Deadpool & Wolverine", "Movie", re.compile(r"\b(?:deadpool|wolverine)\b", re.I)),
    ("Avatar", "Movie", re.compile(r"\bavatar\b", re.I)),
    ("Anime (OP / JJK / AoT)", "Anime", re.compile(r"\b(?:anime|one piece|jjk|jujutsu|demon slayer|chainsaw|solo leveling|vinland|berserk|naruto|bleach)\b", re.I)),
    ("Marty Supreme", "Movie", re.compile(r"\b(?:marty supreme|marty)\b", re.I)),
    ("Project Hail Mary", "Movie", re.compile(r"\b(?:hail mary|project hail)\b", re.I)),
    ("Wuthering Heights", "Movie", re.compile(r"\bwuthering\b", re.I)),
    ("One Battle After Another", "Movie", re.compile(r"\b(?:one battle|obaa)\b", re.I)),
    ("Sinners", "Movie", re.compile(r"\bsinners\b", re.I)),
    ("Hamnet", "Movie", re.compile(r"\bhamnet\b", re.I)),
    ("Stranger Things", "TV", re.compile(r"\b(?:stranger things|vecna)\b", re.I)),
    ("The Boys / Invincible", "TV", re.compile(r"\b(?:the boys|homelander|invincible)\b", re.I)),
    ("Fallout / Severance / Prestige TV", "TV", re.compile(r"\b(?:fallout|severance|pluribus|white lotus|andor|squid game|euphoria)\b", re.I)),
    ("Tollywood / Rajamouli / Vanga", "Indian", re.compile(r"\b(?:varanasi|rajamouli|ssmb|spirit|vanga|pushpa|kalki|salaar|devara|peddi|paradise|dhurandhar)\b", re.I)),
    ("Horror (Conjuring / 28 Years)", "Movie", re.compile(r"\b(?:conjuring|28 years|weapons|nosferatu|final destination)\b", re.I)),
    ("Mission Impossible / F1", "Movie", re.compile(r"\b(?:mission impossible|mi8|final reckoning|f1 movie|brad pitt)\b", re.I)),
    ("Star Wars / Mandalorian", "TV", re.compile(r"\b(?:star wars|mandalorian)\b", re.I)),
]

THEATER_VENUES: list[tuple[str, re.Pattern[str]]] = [
    ("PCX (Prasads Large)", re.compile(r"\bpcx\b", re.I)),
    ("Prasads", re.compile(r"\bprasads?\b", re.I)),
    ("Barco HDR", re.compile(r"\bbarco\b", re.I)),
    ("4DX", re.compile(r"\b4dx\b", re.I)),
    ("IMAX", re.compile(r"\bimax\b", re.I)),
    ("PVR", re.compile(r"\bpvr\b", re.I)),
    ("AAA Cinemas", re.compile(r"\baaa\b", re.I)),
    ("AMB Cinemas", re.compile(r"\bamb\b", re.I)),
    ("INOX", re.compile(r"\binox\b", re.I)),
    ("Dolby / Atmos / Epiq", re.compile(r"\b(?:dolby|atmos|epiq|screenx)\b", re.I)),
]

# Comprehensive stopwords: English + WhatsApp boilerplate + Romanized Urdu/Hindi glue words
STOPWORDS = {
    # English glue
    "the", "be", "to", "of", "and", "a", "in", "that", "have", "i", "it", "for",
    "not", "on", "with", "he", "as", "you", "do", "at", "this", "but", "his", "by",
    "from", "they", "we", "say", "her", "she", "or", "an", "will", "my", "one",
    "all", "would", "there", "their", "what", "so", "up", "out", "if", "about",
    "who", "get", "which", "go", "me", "when", "make", "can", "like", "time", "no",
    "just", "him", "know", "take", "into", "year", "your", "good", "some", "could",
    "them", "see", "other", "than", "then", "now", "look", "only", "come", "its",
    "over", "think", "also", "back", "after", "use", "two", "how", "our", "work",
    "first", "well", "way", "even", "new", "want", "because", "any", "these", "give",
    "day", "most", "us", "is", "are", "was", "were", "been", "being", "has", "had",
    "did", "does", "doing", "done", "am", "im", "i'm", "it's", "that's", "dont",
    "don't", "cant", "can't", "wont", "won't", "didnt", "didn't", "doesnt", "doesn't",
    "isnt", "isn't", "arent", "aren't", "wasnt", "wasn't", "werent", "weren't",
    "ive", "i've", "you're", "youre", "they're", "theyre", "we're", "were", "he's",
    "she's", "hes", "shes", "ill", "i'll", "youll", "you'll", "id", "i'd", "thats",
    "whats", "what's", "theres", "there's", "heres", "here's", "lets", "let's",
    "too", "very", "much", "more", "still", "here", "where", "why", "much", "many",
    "got", "getting", "going", "gonna", "wanna", "gotta", "should", "might", "must",
    "need", "really", "actually", "maybe", "already", "always", "never", "ever",
    "yes", "yeah", "yea", "yep", "nah", "nope", "ok", "okay", "okk", "kk", "oh",
    "uh", "um", "hmm", "hm", "ah", "ahh", "ya", "u", "ur", "r", "n", "k", "y", "s",
    "t", "d", "m", "ll", "ve", "re", "rn", "idk", "tbh", "imo", "fr", "btw", "etc",
    "something", "anything", "nothing", "everything", "someone", "anyone", "everyone",
    "thing", "things", "stuff", "lot", "bit", "same", "right", "left", "down", "off",
    "own", "such", "both", "each", "few", "before", "while", "since", "until", "though",
    "through", "during", "between", "under", "again", "once", "then", "than", "without",
    "still", "around", "another", "those", "being", "having", "doing", "said", "says",
    "tell", "told", "put", "keep", "kept", "let", "made", "came", "went", "gone",
    "seen", "saw", "felt", "feel", "seems", "seem", "try", "tried", "trying",
    "will", "shall", "may", "else", "every", "almost", "enough", "pretty", "quite",
    "sure", "fine", "nice", "great", "best", "better", "bad", "worse", "least", "last",
    "next", "only", "just", "now", "today", "tomorrow", "yesterday", "tonight",
    # WhatsApp / URL boilerplate
    "media", "omitted", "message", "edited", "deleted", "null", "http", "https",
    "www", "com", "org", "net", "youtu", "youtube", "instagram", "reddit", "google",
    "share", "watch", "reel", "status", "poll", "option", "vote", "votes", "all",
    "meta", "ai",
    # Romanized Urdu / Hindi grammatical glue
    "hai", "hain", "he", "h", "ka", "ki", "ke", "ko", "se", "me", "mein", "mai",
    "main", "toh", "to", "hi", "bhi", "ne", "ho", "tha", "thi", "the", "kar", "kr",
    "karo", "karna", "karke", "kiya", "aur", "par", "pe", "ye", "yeh", "wo", "woh",
    "kya", "nahi", "nai", "na", "nhi", "han", "haan", "ha", "ek", "ab", "koi",
    "kuch", "sab", "hum", "tum", "aap", "tu", "tera", "teri", "tere", "mera", "meri",
    "mere", "apna", "apne", "apni", "us", "un", "is", "in", "yahan", "wahan", "kahan",
    "kab", "kaise", "kyu", "kyun", "kyunki", "lekin", "magar", "phir", "fir", "bas",
    "bohot", "bahut", "zyada", "kam", "abhi", "kal", "aaj", "log", "wala", "wali",
    "wale", "raha", "rahi", "rahe", "gaya", "gayi", "gaye", "diya", "liya", "de",
    "le", "ja", "aa", "hota", "hoti", "hote", "hua", "hui", "hue", "bola", "bol",
    "bolo", "bata", "batao", "dekh", "dekho", "sun", "suno", "chal", "chalo", "lag",
    "laga", "lagi", "lage", "baat", "din", "liye", "saath", "sath", "pass", "paas",
    "baad", "pehle", "tak", "jab", "tab", "agar", "jaise", "waise", "aisa", "waisa",
    "kitna", "itna", "utna", "sirf", "mat", "b", "wohi", "yahi", "unka", "uska",
    "iska", "ap", "rehta", "rehte", "aata", "jata", "karte", "karta", "karti", "rha",
    "rhi", "rhe", "gya", "gyi", "gye", "ni", "bht", "k", "v", "p", "c", "e", "o",
}

WEEKDAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def month_label(ym: str) -> str:
    """Format 'YYYY-MM' as e.g. \"Dec '24\"."""
    try:
        return datetime.strptime(ym, "%Y-%m").strftime("%b '%y")
    except ValueError:
        return ym

MEMBER_PALETTE = [
    "#1DB954",  # Spotify Green
    "#FF2E93",  # Hot Magenta
    "#00E5FF",  # Electric Cyan
    "#FFD60A",  # Solar Yellow
    "#9B5DE5",  # Neon Violet
    "#FF6B35",  # Tangerine Blaze
    "#00F5A0",  # Mint Neon
    "#FF4D6D",  # Coral Rose
    "#3A86FF",  # Cobalt Pop
    "#F15BB5",  # Neon Orchid
    "#FEE440",  # Lemon Spark
    "#00BBF9",  # Sky Laser
    "#FB5607",  # Molten Amber
    "#8338EC",  # Electric Indigo
]


@dataclass
class Message:
    dt: datetime
    sender: str | None  # None for WhatsApp system events
    text: str


def _detect_date_order(filepath: Path) -> bool:
    """Return True if dates are DD/MM/YYYY (international), False if MM/DD/YYYY (US)."""
    dmy_evidence = 0
    mdy_evidence = 0
    checked = 0
    with filepath.open("r", encoding="utf-8", errors="replace") as f:
        for raw_line in f:
            line = raw_line.rstrip("\r\n")
            m = ANDROID_LINE_RE.match(line) or IOS_LINE_RE.match(line)
            if not m:
                continue
            parts = m.group(1).split("/")
            a, b = int(parts[0]), int(parts[1])
            if a > 12:
                dmy_evidence += 1
            elif b > 12:
                mdy_evidence += 1
            checked += 1
            if checked >= 5000 and (dmy_evidence > 10 or mdy_evidence > 10):
                break
    return dmy_evidence >= mdy_evidence


def _parse_timestamp(date_str: str, time_str: str, is_dmy: bool) -> datetime:
    """Parse Android or iOS WhatsApp date + time (24h or 12h, 2- or 4-digit year, optional seconds)."""
    d_parts = date_str.split("/")
    y_part = d_parts[2]
    year_fmt = "%Y" if len(y_part) == 4 else "%y"
    date_fmt = f"%d/%m/{year_fmt}" if is_dmy else f"%m/%d/{year_fmt}"

    t_clean = time_str.replace("\u202f", " ").strip().upper()
    has_ampm = t_clean.endswith("AM") or t_clean.endswith("PM")
    has_sec = t_clean.count(":") == 2
    if has_ampm:
        # Ensure single space before AM/PM
        t_clean = re.sub(r"\s*(AM|PM)$", r" \1", t_clean)
        time_fmt = "%I:%M:%S %p" if has_sec else "%I:%M %p"
    else:
        time_fmt = "%H:%M:%S" if has_sec else "%H:%M"

    return datetime.strptime(f"{date_str} {t_clean}", f"{date_fmt} {time_fmt}")


def _normalize_ios_media(text: str) -> str:
    """Normalize iOS WhatsApp omitted-media markers to unified placeholders."""
    clean = text.lstrip("\u200e\u200f").strip()
    low = clean.lower()
    if low in ("image omitted", "video omitted", "audio omitted", "sticker omitted", "gif omitted", "document omitted", "contact card omitted"):
        return "<Media omitted>"
    if low == "video note omitted":
        return "<Video note omitted>"
    if low in ("view once voice message omitted", "audio omitted (view once)"):
        return "<View once voice message omitted>"
    return text.lstrip("\u200e\u200f")


def load_aliases(aliases_path: Path | None) -> dict[str, str]:
    """Load optional JSON mapping of raw WhatsApp sender names -> canonical display names."""
    if not aliases_path:
        return {}
    if not aliases_path.exists():
        raise FileNotFoundError(f"Aliases file not found: {aliases_path}")
    raw = json.loads(aliases_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Aliases JSON must be an object mapping raw names to display names.")
    return {str(k).strip(): str(v).strip() for k, v in raw.items()}


def parse_chat(filepath: Path, aliases: dict[str, str] | None = None) -> list[Message]:
    """Parse Android or iOS WhatsApp .txt export into structured Message objects."""
    is_dmy = _detect_date_order(filepath)
    alias_map = aliases or {}
    messages: list[Message] = []
    current: Message | None = None

    with filepath.open("r", encoding="utf-8", errors="replace") as f:
        for raw_line in f:
            line = raw_line.rstrip("\r\n")
            m = ANDROID_LINE_RE.match(line) or IOS_LINE_RE.match(line)
            if m:
                if current is not None:
                    current.text = _normalize_ios_media(current.text)
                    messages.append(current)
                dt = _parse_timestamp(m.group(1), m.group(2), is_dmy)
                rest = m.group(3).lstrip("\u200e\u200f")
                if ": " in rest:
                    sender, text = rest.split(": ", 1)
                    sender_clean = sender.strip().lstrip("\u200e\u200f")
                    sender_clean = alias_map.get(sender_clean, sender_clean)
                    current = Message(dt=dt, sender=sender_clean, text=text)
                else:
                    current = Message(dt=dt, sender=None, text=rest)
            elif current is not None:
                current.text += "\n" + line

    if current is not None:
        current.text = _normalize_ios_media(current.text)
        messages.append(current)
    return messages


def clean_text_for_words(text: str) -> str:
    """Strip WhatsApp system artifacts, mentions, and URLs before tokenizing words."""
    t = text.replace("<Media omitted>", " ")
    t = t.replace("<This message was edited>", " ")
    t = t.replace("This message was deleted", " ")
    t = t.replace("You deleted this message", " ")
    if t.startswith("POLL:"):
        # Keep only the poll question line, skip OPTION boilerplate
        lines = t.splitlines()
        t = lines[1] if len(lines) > 1 else ""
    t = MENTION_RE.sub(" ", t)
    t = URL_RE.sub(" ", t)
    return t


def tokenize_words(text: str) -> list[str]:
    """Extract lowercase word tokens from cleaned message text."""
    cleaned = clean_text_for_words(text)
    tokens = []
    for raw in WORD_RE.findall(cleaned.lower()):
        tok = raw.strip("'")
        if len(tok) >= 2 and not tok.isdigit():
            tokens.append(tok)
    return tokens


def extract_emojis(text: str) -> list[str]:
    """Extract complete Unicode emoji graphemes cleanly."""
    return [item["emoji"] for item in emoji.emoji_list(text)]


def is_laugh_message(text: str, msg_emojis: list[str]) -> bool:
    """Return True if a message expresses laughter / comedic reaction."""
    if any(e in LAUGH_EMOJIS for e in msg_emojis):
        return True
    return bool(LAUGH_TEXT_RE.search(text))


def classify_domain(domain: str) -> str:
    """Map raw link hostnames to clean platform buckets."""
    d = domain.lower()
    if "youtu.be" in d or "youtube.com" in d:
        return "YouTube"
    if "instagram.com" in d or "instagr.am" in d:
        return "Instagram"
    if "reddit.com" in d or "redd.it" in d:
        return "Reddit"
    if d in ("x.com", "twitter.com") or d.endswith(".x.com") or d.endswith(".twitter.com"):
        return "X / Twitter"
    if "maps.app.goo.gl" in d or "maps.google" in d:
        return "Google Maps"
    if "wikipedia.org" in d:
        return "Wikipedia"
    if "spotify.com" in d or "music.apple.com" in d:
        return "Music"
    if "share.google" in d or "google.com" in d or "forms.gle" in d:
        return "Google"
    return "Other"


def parse_poll(msg: Message) -> dict[str, Any] | None:
    """Parse a WhatsApp POLL message into question, options, and vote totals."""
    lines = [ln.strip() for ln in msg.text.splitlines() if ln.strip()]
    if not lines or not lines[0].startswith("POLL:"):
        return None
    question = lines[1] if len(lines) > 1 else "(Untitled poll)"
    options = []
    opt_re = re.compile(r"^OPTION:\s*(.+?)\s*\((\d+)\s+votes?\)$", re.IGNORECASE)
    for ln in lines[2:]:
        om = opt_re.match(ln)
        if om:
            options.append({"option": om.group(1), "votes": int(om.group(2))})
    total_votes = sum(o["votes"] for o in options)
    winner = max(options, key=lambda o: o["votes"]) if options else {"option": "-", "votes": 0}
    return {
        "date": msg.dt.strftime("%Y-%m-%d"),
        "date_pretty": msg.dt.strftime("%b %d, %Y"),
        "sender": msg.sender,
        "question": question,
        "options": options,
        "total_votes": total_votes,
        "winner": winner["option"],
        "winner_votes": winner["votes"],
    }


def compute_mattr(word_stream: list[str], window: int = 500) -> float:
    """Moving-Average Type-Token Ratio for volume-fair vocabulary richness."""
    n = len(word_stream)
    if n == 0:
        return 0.0
    if n <= window:
        return len(set(word_stream)) / n
    # Sliding window with stride for speed
    freq = Counter(word_stream[:window])
    unique = len(freq)
    ratios = [unique / window]
    for i in range(window, n):
        out_w = word_stream[i - window]
        in_w = word_stream[i]
        freq[out_w] -= 1
        if freq[out_w] == 0:
            del freq[out_w]
            unique -= 1
        if freq[in_w] == 0:
            unique += 1
        freq[in_w] += 1
        ratios.append(unique / window)
    return sum(ratios) / len(ratios)


def compute_streaks(active_dates: set[date], start_d: date, end_d: date) -> tuple[int, str, int, str]:
    """Return (longest_active_streak_days, streak_range, longest_gap_days, gap_range)."""
    if not active_dates:
        return 0, "", 0, ""
    sorted_days = sorted(active_dates)

    # Longest active streak
    best_streak = 1
    best_s_start = best_s_end = sorted_days[0]
    cur_streak = 1
    cur_start = sorted_days[0]
    for i in range(1, len(sorted_days)):
        if (sorted_days[i] - sorted_days[i - 1]).days == 1:
            cur_streak += 1
            if cur_streak > best_streak:
                best_streak = cur_streak
                best_s_start = cur_start
                best_s_end = sorted_days[i]
        else:
            cur_streak = 1
            cur_start = sorted_days[i]

    # Longest ghosting hiatus (gap between active days inside window)
    best_gap = 0
    best_g_start = best_g_end = sorted_days[0]
    for i in range(1, len(sorted_days)):
        gap = (sorted_days[i] - sorted_days[i - 1]).days - 1
        if gap > best_gap:
            best_gap = gap
            best_g_start = sorted_days[i - 1]
            best_g_end = sorted_days[i]

    s_label = f"{best_s_start.strftime('%b %d')} – {best_s_end.strftime('%b %d')}"
    g_label = (
        f"{best_g_start.strftime('%b %d')} – {best_g_end.strftime('%b %d')}"
        if best_gap > 0
        else "Never ghosted!"
    )
    return best_streak, s_label, best_gap, g_label


def format_hour(h: int) -> str:
    if h == 0:
        return "12 AM"
    if h < 12:
        return f"{h} AM"
    if h == 12:
        return "12 PM"
    return f"{h - 12} PM"


def compute_signature_words(
    user_word_counts: dict[str, Counter],
    members: list[str],
    top_n: int = 10,
) -> dict[str, list[dict[str, Any]]]:
    """Compute distinctive signature words per member using log-odds with Dirichlet prior."""
    total_counts = Counter()
    for m in members:
        total_counts.update(user_word_counts[m])

    # Keep candidate words used at least 8 times overall and at least 5 times by a member
    vocab = [w for w, c in total_counts.items() if c >= 8 and w not in STOPWORDS and len(w) >= 3]
    total_all = sum(total_counts[w] for w in vocab)
    alpha_scale = 200.0  # informative background prior

    result: dict[str, list[dict[str, Any]]] = {}
    for m in members:
        uc = user_word_counts[m]
        n_u = sum(uc[w] for w in vocab)
        n_other = total_all - n_u
        scored = []
        for w in vocab:
            c_u = uc[w]
            if c_u < 6:
                continue
            c_other = total_counts[w] - c_u
            prior = (total_counts[w] / total_all) * alpha_scale
            # Smoothed log-odds z-score (Monroe et al. "Fightin' Words")
            p_u = (c_u + prior) / (n_u + alpha_scale)
            p_o = (c_other + prior) / (n_other + alpha_scale)
            delta = math.log(p_u / (1.0 - p_u)) - math.log(p_o / (1.0 - p_o))
            var = 1.0 / (c_u + prior) + 1.0 / (c_other + prior)
            z = delta / math.sqrt(var)
            if z > 1.8:
                share = (c_u / total_counts[w]) * 100.0
                scored.append(
                    {
                        "word": w,
                        "count": c_u,
                        "share_pct": round(share, 1),
                        "score": round(z, 2),
                    }
                )
        scored.sort(key=lambda x: x["score"], reverse=True)
        result[m] = scored[:top_n]
    return result


def compute_period_topics(
    period_word_counts: dict[str, Counter],
    global_word_counts: Counter,
    min_count: int = 5,
    top_n: int = 5,
) -> dict[str, list[str]]:
    """Find distinctive words for a given day or month compared to the full year."""
    total_global = sum(global_word_counts.values()) or 1
    out: dict[str, list[str]] = {}
    for key, pcounts in period_word_counts.items():
        n_p = sum(pcounts.values()) or 1
        scored = []
        for w, c in pcounts.items():
            if c < min_count or w in STOPWORDS or len(w) < 3:
                continue
            p_period = c / n_p
            p_global = global_word_counts[w] / total_global
            lift = (p_period / max(p_global, 1e-6)) * math.log1p(c)
            scored.append((lift, w))
        scored.sort(reverse=True)
        out[key] = [w for _, w in scored[:top_n]]
    return out


def assign_archetypes(
    member_stats: dict[str, dict[str, Any]],
    members: list[str],
    wrap_year: int,
) -> dict[str, dict[str, str]]:
    """Assign each member a unique, data-grounded Wrapped Archetype and custom bio."""
    # Precompute rank #1 holders dynamically so this works cleanly for any date range
    def leader(key: str, reverse: bool = True) -> str:
        return sorted(members, key=lambda m: member_stats[m][key], reverse=reverse)[0]

    top_yapper = leader("messages")
    top_comedy = leader("laughs_per_100_msgs")
    top_night = leader("night_owl_pct")
    top_mono = leader("max_monologue")
    top_polls = leader("polls_created")
    top_yoy = leader("yoy_pct")
    bot_yoy = leader("yoy_pct", reverse=False)
    min_emoji = leader("emojis_total", reverse=False)
    top_kill = leader("thread_kill_rate")
    top_revive = leader("revivals")
    top_media = leader("media_count")
    top_edits = leader("edits_count")
    top_instant = leader("instant_reply_pct")

    archetype_defs = [
        (
            "The Undisputed Yapper",
            "👑",
            lambda m, s: 100.0 if m == top_yapper else s["share_pct"],
            lambda s: f"Claimed the #1 crown with {s['messages']:,} messages ({s['share_pct']}% of the entire chat) and {s['media_count']:,} media drops — peaking right at {s['peak_hour_label']}.",
        ),
        (
            "The Comedy Sniper",
            "🎯",
            lambda m, s: 98.0 if m == top_comedy else s["laughs_per_100_msgs"] * 4.0,
            lambda s: f"Triggered {s['laughs_triggered']:,} laughs ({s['laughs_per_100_msgs']}/100 msgs), dropped {s['edits_count']:,} edits, and summoned Meta AI {s['meta_ai_triggers']} times.",
        ),
        (
            "The Chat Revivalist",
            "⚡",
            lambda m, s: 96.0 if m == top_revive else s["revivals"] * 1.1,
            lambda s: f"Resuscitated dead chats {s['revivals']} times after 4+ hours of silence while dropping {s['messages']:,} messages across {s['active_days']} active days.",
        ),
        (
            "The 3 AM Night Owl",
            "🦉",
            lambda m, s: 95.0 if m == top_night else s["night_owl_pct"] * 1.5,
            lambda s: f"Sent {s['night_owl_pct']}% of all texts between midnight and 6 AM — peak chaos hits at {s['peak_hour_label']} with {s['emojis_total']:,} emojis dropped.",
        ),
        (
            "The Machine-Gun Monologuer",
            "💥",
            lambda m, s: 93.0 if m == top_mono else min(s["max_monologue"], 45),
            lambda s: f"Holds the solo monologue record ({s['max_monologue']} uninterrupted msgs in a row on {s['max_monologue_date']}) with {s['caps_count']}× ALL-CAPS energy.",
        ),
        (
            "The Emoji-Free Stoic",
            "🗿",
            lambda m, s: 91.0 if (m == min_emoji and s["emojis_total"] < 150) else max(0.0, 25.0 - s["emoji_msg_pct"]),
            lambda s: f"Only {s['emojis_total']:,} emojis across {s['messages']:,} messages all year ({s['emoji_msg_pct']}% emoji rate) — pure stoic composure.",
        ),
        (
            "The Poll Master & Planner",
            "🗳️",
            lambda m, s: 89.0 if m == top_polls else s["polls_created"] * 2.5,
            lambda s: f"Launched {s['polls_created']} polls to coordinate plans, sent {s['early_bird_pct']}% morning texts, and shared {s['links_count']:,} links.",
        ),
        (
            "The Biggest Glow-Up" if member_stats[top_yoy]["yoy_pct"] > 0 else "The Resilient Regular",
            "🚀",
            lambda m, s: 88.0 if m == top_yoy else max(s["yoy_pct"] + 50.0, 0.0) * 0.5,
            lambda s: f"Best YoY momentum in the group ({s['yoy_pct']:+.1f}%: {s['prev_year_messages']:,} → {s['messages']:,} msgs) with a {s['instant_reply_pct']}% instant-reply rate.",
        ),
        (
            "The Mystery Ghost",
            "👻",
            lambda m, s: 87.0 if m == bot_yoy else min(s["longest_ghost_days"], 45),
            lambda s: f"Shifted {s['yoy_pct']:+.1f}% YoY with a {s['longest_ghost_days']}-day vanishing act — yet still pulled {s['mentions_received']} @mentions and {s['laughs_per_100_msgs']} laughs/100.",
        ),
        (
            "The Meme & Media Lord",
            "🎞️",
            lambda m, s: 86.0 if m == top_media else s["media_pct"] * 2.0,
            lambda s: f"Dropped {s['media_count']:,} media items ({s['media_pct']}% of their texts) and {s['links_count']:,} links throughout {wrap_year}.",
        ),
        (
            "The Thread Killer",
            "🪦",
            lambda m, s: 84.0 if m == top_kill else s["thread_kill_rate"] * 5.0,
            lambda s: f"Ended conversations at a group-high {s['thread_kill_rate']}/1k rate ({s['thread_kills']} thread kills) while putting up {s['messages']:,} messages.",
        ),
        (
            "The Perfectionist",
            "✏️",
            lambda m, s: 82.0 if m == top_edits else s["edit_pct"] * 8.0,
            lambda s: f"Edited {s['edits_count']:,} messages ({s['edit_pct']}%) and averaged {s['avg_words_per_msg']} words per message — refuses to let a typo live.",
        ),
        (
            "Chronically Online",
            "⚡",
            lambda m, s: 80.0 if m == top_instant else s["instant_reply_pct"] * 0.8,
            lambda s: f"Clocked a blistering {s['instant_reply_pct']}% instant-reply rate ({s['avg_reply_min']}m avg) across {s['active_days']} active days.",
        ),
    ]

    assigned: dict[str, dict[str, str]] = {}
    used_titles: set[str] = set()

    pairs = []
    for m in members:
        s = member_stats[m]
        for title, icon, score_fn, bio_fn in archetype_defs:
            pairs.append((score_fn(m, s), m, title, icon, bio_fn))
    pairs.sort(key=lambda x: x[0], reverse=True)

    for score, m, title, icon, bio_fn in pairs:
        if m in assigned or title in used_titles:
            continue
        assigned[m] = {
            "title": title,
            "icon": icon,
            "bio": bio_fn(member_stats[m]),
        }
        used_titles.add(title)
        if len(assigned) == len(members):
            break

    return assigned


def analyze_cinema(
    human_msgs: list[Message],
    members: list[str],
    member_colors: dict[str, str],
    months_ordered: list[str],
    polls_list: list[dict[str, Any]],
) -> dict[str, Any]:
    """Analyze movies, TV shows, pop culture obsession, theaters, and movie-planning chaos."""
    total_cinema_msgs = 0
    u_cinema: Counter[str] = Counter()
    u_bookers: Counter[str] = Counter()
    u_screen_snobs: Counter[str] = Counter()
    u_critics: Counter[str] = Counter()
    u_flakers: Counter[str] = Counter()
    u_titles: dict[str, Counter[str]] = {m: Counter() for m in members}

    title_counts: Counter[str] = Counter()
    title_cat: dict[str, str] = {name: cat for name, cat, _ in POP_CULTURE_TITLES}
    title_by_sender: dict[str, Counter[str]] = defaultdict(Counter)
    title_by_month: dict[str, Counter[str]] = defaultdict(Counter)
    month_titles: dict[str, Counter[str]] = defaultdict(Counter)
    venue_counts: Counter[str] = Counter()
    monthly_cinema: Counter[str] = Counter()
    daily_cinema: Counter[str] = Counter()
    daily_cinema_senders: dict[str, Counter[str]] = defaultdict(Counter)
    daily_cinema_titles: dict[str, Counter[str]] = defaultdict(Counter)

    # Pre-flag cinema messages for +-3 message window checks
    is_cin = [bool(CINEMA_CTX_RE.search(m.text)) for m in human_msgs]
    notable_quotes: list[dict[str, Any]] = []

    for i, m in enumerate(human_msgs):
        s = m.sender
        assert s is not None
        txt = m.text
        ym = m.dt.strftime("%Y-%m")
        d_str = m.dt.strftime("%Y-%m-%d")

        matched_titles = []
        for tname, _, rx in POP_CULTURE_TITLES:
            if rx.search(txt):
                title_counts[tname] += 1
                title_by_sender[tname][s] += 1
                title_by_month[tname][ym] += 1
                month_titles[ym][tname] += 1
                u_titles[s][tname] += 1
                matched_titles.append(tname)

        for vname, rx in THEATER_VENUES:
            if rx.search(txt):
                venue_counts[vname] += 1

        if is_cin[i] or matched_titles:
            total_cinema_msgs += 1
            u_cinema[s] += 1
            monthly_cinema[ym] += 1
            daily_cinema[d_str] += 1
            daily_cinema_senders[d_str][s] += 1
            for tn in matched_titles:
                daily_cinema_titles[d_str][tn] += 1

            if BOOKING_RE.search(txt):
                u_bookers[s] += 1
            if SCREEN_SNOB_RE.search(txt):
                u_screen_snobs[s] += 1

            # Capture authentic movie-planning / hype quotes (short, clean, non-URL, non-poll)
            clean_q = clean_text_for_words(txt).replace("\n", " ").strip()
            if (
                not txt.startswith("POLL:")
                and "http" not in txt
                and 25 <= len(clean_q) <= 130
                and matched_titles
                and (BOOKING_RE.search(txt) or SCREEN_SNOB_RE.search(txt) or re.search(r"\b(?:plan|confirm|first day|watch|rewatch|can't wait|cannot wait|hype|fdfs|imax|pcx)\b", txt, re.I))
            ):
                notable_quotes.append(
                    {
                        "date": m.dt.strftime("%b %d"),
                        "sender": s,
                        "text": clean_q,
                        "title": matched_titles[0],
                        "score": len(matched_titles) * 3 + (2 if BOOKING_RE.search(txt) else 0) + (2 if SCREEN_SNOB_RE.search(txt) else 0),
                    }
                )

        if CRITIC_RE.search(txt):
            u_critics[s] += 1

        if FLAKE_RE.search(txt):
            lo = max(0, i - 3)
            hi = min(len(human_msgs), i + 4)
            if any(is_cin[j] for j in range(lo, hi)):
                u_flakers[s] += 1

    # Deduplicate & pick top 4 notable planning quotes across distinct titles/days
    notable_quotes.sort(key=lambda x: x["score"], reverse=True)
    picked_quotes = []
    seen_q_keys: set[str] = set()
    for q in notable_quotes:
        key = q["date"] + ":" + q["sender"]
        if key in seen_q_keys:
            continue
        seen_q_keys.add(key)
        picked_quotes.append(q)
        if len(picked_quotes) == 4:
            break

    # Movie / outing polls
    movie_polls = [p for p in polls_list if MOVIE_POLL_RE.search(p["question"])]
    movie_polls.sort(key=lambda p: p["total_votes"], reverse=True)

    # Top 5 Movie-Planning Chaos Days
    chaos_days = []
    for d_str, cnt in daily_cinema.most_common(5):
        dt_obj = datetime.strptime(d_str, "%Y-%m-%d")
        mvp_s, mvp_c = daily_cinema_senders[d_str].most_common(1)[0]
        top_t = [t for t, _ in daily_cinema_titles[d_str].most_common(3)]
        chaos_days.append(
            {
                "date": d_str,
                "date_pretty": dt_obj.strftime("%a, %b %d, %Y"),
                "cinema_msgs": cnt,
                "mvp": mvp_s,
                "mvp_msgs": mvp_c,
                "titles": top_t,
            }
        )

    # Top Titles Leaderboard
    top_titles = []
    for tname, cnt in title_counts.most_common(12):
        fan, fan_cnt = title_by_sender[tname].most_common(1)[0]
        pk_ym = title_by_month[tname].most_common(1)[0][0]
        top_titles.append(
            {
                "title": tname,
                "category": title_cat[tname],
                "count": cnt,
                "biggest_fan": fan,
                "fan_count": fan_cnt,
                "peak_month": month_label(pk_ym),
            }
        )

    # Monthly Cinema Timeline (with top movies/shows talked about in each month)
    monthly_series = [
        {
            "ym": ym,
            "label": month_label(ym),
            "count": monthly_cinema[ym],
            "top_titles": [t for t, _ in month_titles[ym].most_common(2)],
            "top_title_counts": [
                {"title": t, "count": c} for t, c in month_titles[ym].most_common(3)
            ],
        }
        for ym in months_ordered
    ]

    u_movie_polls = Counter(p["sender"] for p in movie_polls if p["sender"])

    def top_role(counter: Counter[str], label: str, icon: str, unit: str) -> dict[str, Any]:
        top2 = counter.most_common(2)
        if top2:
            w, c = top2[0]
            ru, ruc = top2[1] if len(top2) > 1 else ("—", 0)
        else:
            w, c, ru, ruc = members[0], 0, "—", 0
        return {
            "role": label,
            "icon": icon,
            "winner": w,
            "count": c,
            "runner_up": ru,
            "runner_up_count": ruc,
            "unit": unit,
            "color": member_colors.get(w, "#1DB954"),
        }

    # Booking intensity leader (highest % of cinema msgs dedicated to tickets/booking, min 80 cinema msgs)
    eligible_cin = [m for m in members if u_cinema[m] >= 80] or members
    book_rate_order = sorted(eligible_cin, key=lambda m: u_bookers[m] / max(u_cinema[m], 1), reverse=True)
    br_w = book_rate_order[0]
    br_pct = round(u_bookers[br_w] / max(u_cinema[br_w], 1) * 100.0, 1)
    br_ru = book_rate_order[1] if len(book_rate_order) > 1 else "—"
    br_ru_pct = round(u_bookers[br_ru] / max(u_cinema[br_ru], 1) * 100.0, 1) if br_ru != "—" else 0.0

    roles = [
        top_role(u_cinema, "Chief Cinephile", "🎬", "msgs"),
        {
            "role": "Ticket & Seat Logistics",
            "icon": "🎟️",
            "winner": br_w,
            "count": f"{br_pct}%",
            "runner_up": br_ru,
            "runner_up_count": f"{br_ru_pct}%",
            "unit": "of cinema msgs",
            "color": member_colors.get(br_w, "#00E5FF"),
        },
        top_role(u_screen_snobs, "Screen Snob (PCX/IMAX)", "📽️", "msgs"),
        top_role(u_critics, "Resident Film Critic", "🍿", "msgs"),
        top_role(u_movie_polls if u_movie_polls else u_flakers, "Movie Poll Host" if u_movie_polls else "OTT / Delay Crew", "🗳️" if u_movie_polls else "🛋️", "polls" if u_movie_polls else "msgs"),
    ]

    # Per-member cinema summary (attached to member cards)
    per_member = {}
    cine_rank_order = sorted(members, key=lambda m: u_cinema[m], reverse=True)
    cine_rank = {m: idx + 1 for idx, m in enumerate(cine_rank_order)}
    for m in members:
        fav_t = u_titles[m].most_common(1)[0][0] if u_titles[m] else "—"
        per_member[m] = {
            "cinema_msgs": u_cinema[m],
            "cinema_rank": cine_rank[m],
            "booking_msgs": u_bookers[m],
            "screen_snob_msgs": u_screen_snobs[m],
            "critic_msgs": u_critics[m],
            "fav_title": fav_t,
            "top_titles": [{"title": t, "count": c} for t, c in u_titles[m].most_common(4)],
        }

    return {
        "total_cinema_msgs": total_cinema_msgs,
        "cinema_share_pct": round(total_cinema_msgs / max(len(human_msgs), 1) * 100.0, 2),
        "movie_polls_count": len(movie_polls),
        "top_movie_polls": movie_polls[:4],
        "top_titles": top_titles,
        "venues": [{"venue": v, "count": c} for v, c in venue_counts.most_common(8)],
        "monthly": monthly_series,
        "chaos_days": chaos_days,
        "roles": roles,
        "leaderboard": [
            {
                "member": m,
                "color": member_colors[m],
                "cinema_msgs": u_cinema[m],
                "booking_msgs": u_bookers[m],
                "screen_snob_msgs": u_screen_snobs[m],
                "critic_msgs": u_critics[m],
                "fav_title": per_member[m]["fav_title"],
            }
            for m in cine_rank_order
        ],
        "quotes": picked_quotes,
        "per_member": per_member,
    }


def analyze_original_media(
    human_msgs: list[Message],
    members: list[str],
    member_colors: dict[str, str],
    months_ordered: list[str],
) -> dict[str, Any]:
    """Comprehensive Original Media Vault: Normal media, View-Once photos/videos, View-Once VNs,
    Circular Video Notes, and confirmed VN drops/discussions.

    In Android WhatsApp text-only exports:
      - '<Media omitted>'                  = Normal photos, videos, stickers, GIFs, regular VNs
      - Blank body ('Sender: ')            = View-Once photos & View-Once videos
      - '<View once voice message omitted>' = View-Once voice notes
      - '<Video note omitted>'             = Circular video notes
    """
    normal_by_sender: Counter[str] = Counter()
    normal_by_month: Counter[str] = Counter()
    normal_user_month: dict[str, Counter[str]] = {m: Counter() for m in members}
    normal_by_day: Counter[str] = Counter()

    vo_pv_by_sender: Counter[str] = Counter()
    vo_pv_by_month: Counter[str] = Counter()
    vo_pv_user_month: dict[str, Counter[str]] = {m: Counter() for m in members}
    vo_pv_by_day: Counter[str] = Counter()

    view_once_vns: list[dict[str, str]] = []
    video_notes: list[dict[str, str]] = []
    vn_mentions_by_month: Counter[str] = Counter()
    vn_mentions_by_sender: Counter[str] = Counter()
    confirmed_vn_by_sender: Counter[str] = Counter()
    confirmed_vn_by_month: Counter[str] = Counter()
    seen_media_idx: set[int] = set()
    vn_quotes: list[dict[str, Any]] = []
    vo_quotes: list[dict[str, Any]] = []
    clue_counts: Counter[str] = Counter()

    for i, m in enumerate(human_msgs):
        s = m.sender
        assert s is not None
        stripped = m.text.strip()
        ym = m.dt.strftime("%Y-%m")
        d_str = m.dt.strftime("%Y-%m-%d")

        if stripped == "<Media omitted>":
            normal_by_sender[s] += 1
            normal_by_month[ym] += 1
            normal_user_month[s][ym] += 1
            normal_by_day[d_str] += 1
            continue

        if stripped == "":
            vo_pv_by_sender[s] += 1
            vo_pv_by_month[ym] += 1
            vo_pv_user_month[s][ym] += 1
            vo_pv_by_day[d_str] += 1
            continue

        if stripped == "<View once voice message omitted>":
            view_once_vns.append(
                {"date": m.dt.strftime("%b %d, %Y"), "month": month_label(ym), "sender": s}
            )
            confirmed_vn_by_sender[s] += 1
            confirmed_vn_by_month[ym] += 1
            continue

        if stripped == "<Video note omitted>":
            video_notes.append(
                {"date": m.dt.strftime("%b %d, %Y"), "month": month_label(ym), "sender": s}
            )
            continue

        # Media context clues in normal text
        for cname, rx in MEDIA_CLUE_PATTERNS:
            if rx.search(m.text):
                clue_counts[cname] += 1

        if VIEW_ONCE_TEXT_RE.search(m.text):
            clean_q = clean_text_for_words(m.text).replace("\n", " ").strip()
            if "http" not in m.text and 14 <= len(clean_q) <= 115:
                vo_quotes.append({"date": m.dt.strftime("%b %d"), "sender": s, "text": clean_q})

        if VN_STRICT_RE.search(m.text):
            vn_mentions_by_month[ym] += 1
            vn_mentions_by_sender[s] += 1
            clean_q = clean_text_for_words(m.text).replace("\n", " ").strip()
            if "http" not in m.text and 18 <= len(clean_q) <= 115:
                vn_quotes.append({"date": m.dt.strftime("%b %d"), "sender": s, "text": clean_q})

            for back in range(1, min(8, i + 1)):
                idx = i - back
                prev = human_msgs[idx]
                if (
                    prev.text.strip() == "<Media omitted>"
                    and idx not in seen_media_idx
                    and 0 <= (m.dt - prev.dt).total_seconds() <= 900
                ):
                    seen_media_idx.add(idx)
                    assert prev.sender is not None
                    confirmed_vn_by_sender[prev.sender] += 1
                    confirmed_vn_by_month[prev.dt.strftime("%Y-%m")] += 1
                    break

    total_normal = sum(normal_by_sender.values())
    total_vo_pv = sum(vo_pv_by_sender.values())
    total_vo_vn = len(view_once_vns)
    total_vid_notes = len(video_notes)
    total_all_media = total_normal + total_vo_pv + total_vo_vn + total_vid_notes
    vo_total = total_vo_pv + total_vo_vn
    vo_ratio_pct = round(vo_total / max(total_all_media, 1) * 100.0, 2)

    vo_by_sender_vn = Counter(x["sender"] for x in view_once_vns)
    vid_by_sender = Counter(x["sender"] for x in video_notes)
    peak_vn_ym = vn_mentions_by_month.most_common(1)[0][0] if vn_mentions_by_month else None
    peak_vo_ym = vo_pv_by_month.most_common(1)[0][0] if vo_pv_by_month else None
    peak_norm_ym = normal_by_month.most_common(1)[0][0] if normal_by_month else None

    peak_vo_day_str, peak_vo_day_cnt = vo_pv_by_day.most_common(1)[0] if vo_pv_by_day else ("", 0)
    peak_vo_day_pretty = (
        datetime.strptime(peak_vo_day_str, "%Y-%m-%d").strftime("%b %d, %Y")
        if peak_vo_day_str
        else "—"
    )
    peak_norm_day_str, peak_norm_day_cnt = normal_by_day.most_common(1)[0] if normal_by_day else ("", 0)
    peak_norm_day_pretty = (
        datetime.strptime(peak_norm_day_str, "%Y-%m-%d").strftime("%b %d, %Y")
        if peak_norm_day_str
        else "—"
    )

    # Full per-member View-Once Photo/Video leaderboard + Secrecy Index (% of their media that is view-once)
    vo_ranked = sorted(members, key=lambda m: vo_pv_by_sender[m], reverse=True)
    vo_leaderboard = []
    for idx, m in enumerate(vo_ranked):
        vc = vo_pv_by_sender[m]
        nc = normal_by_sender[m]
        secrecy = round(vc / max(vc + nc, 1) * 100.0, 1)
        pk_m = vo_pv_user_month[m].most_common(1)[0][0] if vo_pv_user_month[m] else None
        vo_leaderboard.append(
            {
                "rank": idx + 1,
                "member": m,
                "color": member_colors[m],
                "count": vc,
                "normal_count": nc,
                "secrecy_pct": secrecy,
                "share_pct": round(vc / max(total_vo_pv, 1) * 100.0, 1),
                "peak_month": month_label(pk_m) if pk_m else "—",
            }
        )

    normal_ranked = sorted(members, key=lambda m: normal_by_sender[m], reverse=True)
    normal_leaderboard = [
        {
            "rank": idx + 1,
            "member": m,
            "color": member_colors[m],
            "count": normal_by_sender[m],
            "share_pct": round(normal_by_sender[m] / max(total_normal, 1) * 100.0, 1),
        }
        for idx, m in enumerate(normal_ranked)
    ]

    monthly_media = [
        {
            "ym": ym,
            "label": month_label(ym),
            "normal": normal_by_month[ym],
            "view_once_pv": vo_pv_by_month[ym],
            "vn_mentions": vn_mentions_by_month[ym],
            "confirmed_vn": confirmed_vn_by_month[ym],
        }
        for ym in months_ordered
    ]

    vo_rank_map = {m: idx + 1 for idx, m in enumerate(vo_ranked)}
    norm_rank_map = {m: idx + 1 for idx, m in enumerate(normal_ranked)}
    per_member = {}
    for m in members:
        pk_vo_m = vo_pv_user_month[m].most_common(1)[0][0] if vo_pv_user_month[m] else None
        pk_norm_m = normal_user_month[m].most_common(1)[0][0] if normal_user_month[m] else None
        m_vo_vn_dates = [e["date"] for e in view_once_vns if e["sender"] == m]
        m_vid_dates = [e["date"] for e in video_notes if e["sender"] == m]
        per_member[m] = {
            "normal_media": normal_by_sender[m],
            "normal_rank": norm_rank_map[m],
            "normal_share_pct": round(normal_by_sender[m] / max(total_normal, 1) * 100.0, 1),
            "peak_normal_month": month_label(pk_norm_m) if pk_norm_m else "—",
            "view_once_pv": vo_pv_by_sender[m],
            "view_once_rank": vo_rank_map[m],
            "view_once_share_pct": round(vo_pv_by_sender[m] / max(total_vo_pv, 1) * 100.0, 1),
            "peak_vo_month": month_label(pk_vo_m) if pk_vo_m else "—",
            "view_once_vn": vo_by_sender_vn[m],
            "view_once_vn_dates": m_vo_vn_dates,
            "video_notes": vid_by_sender[m],
            "video_note_dates": m_vid_dates,
            "confirmed_vn": confirmed_vn_by_sender[m],
            "vn_mentions": vn_mentions_by_sender[m],
            "secrecy_pct": round(vo_pv_by_sender[m] / max(vo_pv_by_sender[m] + normal_by_sender[m], 1) * 100.0, 1),
            "monthly": [
                {
                    "ym": ym,
                    "label": month_label(ym),
                    "normal": normal_user_month[m][ym],
                    "view_once_pv": vo_pv_user_month[m][ym],
                }
                for ym in months_ordered
            ],
        }

    return {
        "total_all_media": total_all_media,
        "total_normal": total_normal,
        "total_view_once_pv": total_vo_pv,
        "total_view_once_vn": total_vo_vn,
        "total_video_notes": total_vid_notes,
        "view_once_ratio_pct": vo_ratio_pct,
        "peak_vo_month": month_label(peak_vo_ym) if peak_vo_ym else "—",
        "peak_vo_month_count": vo_pv_by_month[peak_vo_ym] if peak_vo_ym else 0,
        "peak_normal_month": month_label(peak_norm_ym) if peak_norm_ym else "—",
        "peak_normal_month_count": normal_by_month[peak_norm_ym] if peak_norm_ym else 0,
        "peak_vo_day": peak_vo_day_pretty,
        "peak_vo_day_count": peak_vo_day_cnt,
        "peak_normal_day": peak_norm_day_pretty,
        "peak_normal_day_count": peak_norm_day_cnt,
        "monthly": monthly_media,
        "vo_leaderboard": vo_leaderboard,
        "normal_leaderboard": normal_leaderboard,
        "media_clues": [{"type": k, "count": v} for k, v in clue_counts.most_common()],
        "vo_quotes": vo_quotes[:3],
        # Voice & video note details (keeps backward compatibility)
        "view_once_count": total_vo_vn,
        "view_once_events": view_once_vns,
        "view_once_by_sender": [{"member": k, "count": v} for k, v in vo_by_sender_vn.most_common()],
        "video_note_count": total_vid_notes,
        "video_note_events": video_notes,
        "video_note_by_sender": [{"member": k, "count": v} for k, v in vid_by_sender.most_common()],
        "vn_mentions_total": sum(vn_mentions_by_month.values()),
        "confirmed_vn_total": sum(confirmed_vn_by_sender.values()),
        "peak_vn_month": month_label(peak_vn_ym) if peak_vn_ym else "—",
        "peak_vn_month_mentions": vn_mentions_by_month[peak_vn_ym] if peak_vn_ym else 0,
        "vn_by_month": [
            {
                "ym": ym,
                "label": month_label(ym),
                "mentions": vn_mentions_by_month[ym],
                "confirmed": confirmed_vn_by_month[ym],
            }
            for ym in months_ordered
            if vn_mentions_by_month[ym] > 0 or confirmed_vn_by_month[ym] > 0
        ],
        "vn_talkers": [{"member": k, "count": v, "color": member_colors.get(k, "#00E5FF")} for k, v in vn_mentions_by_sender.most_common(5)],
        "confirmed_senders": [{"member": k, "count": v, "color": member_colors.get(k, "#1DB954")} for k, v in confirmed_vn_by_sender.most_common(5)],
        "quotes": vn_quotes[:3],
        "per_member": per_member,
    }


def analyze(
    chat_path: Path,
    start_str: str = "2025-12-01",
    end_str: str | None = None,
    min_member_msgs: int = 50,
    group_name: str | None = None,
    aliases: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Run full group + individual analysis and return JSON-serializable payload."""
    all_messages = parse_chat(chat_path, aliases=aliases)
    start_dt = datetime.strptime(start_str, "%Y-%m-%d")

    if end_str:
        end_bound = datetime.strptime(end_str, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
    else:
        end_bound = max(m.dt for m in all_messages)

    in_window_all = [m for m in all_messages if start_dt <= m.dt <= end_bound]
    if not in_window_all:
        raise ValueError(f"No messages found between {start_str} and {end_str or 'latest'}")

    end_dt = max(m.dt for m in in_window_all)
    prev_start_dt = datetime(start_dt.year - 1, start_dt.month, start_dt.day, 0, 0)
    prev_end_dt = datetime(end_dt.year - 1, end_dt.month, end_dt.day, 23, 59, 59)

    cur_msgs: list[Message] = []
    cur_sys: list[Message] = []
    prev_msgs: list[Message] = []

    for m in all_messages:
        if start_dt <= m.dt <= end_bound:
            if m.sender is None:
                cur_sys.append(m)
            elif m.sender != "Unknown":
                cur_msgs.append(m)
        elif prev_start_dt <= m.dt <= prev_end_dt and m.sender not in (None, "Unknown"):
            prev_msgs.append(m)

    # Core human members (filter out tiny transient senders below min_member_msgs) vs Meta AI
    raw_human_counts = Counter(m.sender for m in cur_msgs if m.sender != "Meta AI")
    eligible_senders = {s for s, c in raw_human_counts.items() if c >= min_member_msgs}
    if not eligible_senders:
        eligible_senders = set(raw_human_counts.keys())

    human_msgs = [m for m in cur_msgs if m.sender in eligible_senders]
    meta_ai_msgs = [m for m in cur_msgs if m.sender == "Meta AI"]
    prev_human_msgs = [m for m in prev_msgs if m.sender != "Meta AI"]
    prev_meta_ai_count = sum(1 for m in prev_msgs if m.sender == "Meta AI")

    sender_counts = Counter(m.sender for m in human_msgs)
    members = [s for s, _ in sender_counts.most_common()]
    member_colors = {m: MEMBER_PALETTE[i % len(MEMBER_PALETTE)] for i, m in enumerate(members)}

    prev_counts = Counter(m.sender for m in prev_human_msgs)
    prev_ranks = {s: idx + 1 for idx, (s, _) in enumerate(prev_counts.most_common())}

    # Containers for group & per-member stats
    total_days_window = (end_dt.date() - start_dt.date()).days + 1
    group_hours = [0] * 24
    group_weekdays = [0] * 7
    heatmap_7x24 = [[0] * 24 for _ in range(7)]
    daily_counts: Counter[str] = Counter()
    daily_sender_counts: dict[str, Counter[str]] = defaultdict(Counter)
    daily_word_counts: dict[str, Counter[str]] = defaultdict(Counter)
    monthly_counts: Counter[str] = Counter()
    monthly_sender_counts: dict[str, Counter[str]] = defaultdict(Counter)
    monthly_word_counts: dict[str, Counter[str]] = defaultdict(Counter)

    group_word_counts: Counter[str] = Counter()
    group_emoji_counts: Counter[str] = Counter()
    group_link_platforms: Counter[str] = Counter()
    group_domains: Counter[str] = Counter()
    polls_list: list[dict[str, Any]] = []

    # Per-member accumulators
    u_hours: dict[str, list[int]] = {m: [0] * 24 for m in members}
    u_weekdays: dict[str, list[int]] = {m: [0] * 7 for m in members}
    u_active_dates: dict[str, set[date]] = {m: set() for m in members}
    u_monthly_counts: dict[str, Counter[str]] = {m: Counter() for m in members}
    u_monthly_words: dict[str, dict[str, Counter[str]]] = {m: defaultdict(Counter) for m in members}
    u_monthly_msgs: dict[str, dict[str, list[Message]]] = {m: defaultdict(list) for m in members}
    u_words: dict[str, Counter[str]] = {m: Counter() for m in members}
    u_word_stream: dict[str, list[str]] = {m: [] for m in members}
    u_total_words: Counter[str] = Counter()
    u_total_chars: Counter[str] = Counter()
    u_text_msg_count: Counter[str] = Counter()
    u_emojis: dict[str, Counter[str]] = {m: Counter() for m in members}
    u_emoji_msgs: Counter[str] = Counter()
    u_media: Counter[str] = Counter()
    u_deleted: Counter[str] = Counter()
    u_edited: Counter[str] = Counter()
    u_links: Counter[str] = Counter()
    u_link_platforms: dict[str, Counter[str]] = {m: Counter() for m in members}
    u_polls: Counter[str] = Counter()
    u_questions: Counter[str] = Counter()
    u_caps: Counter[str] = Counter()
    u_mentions_sent: Counter[str] = Counter()
    u_mentions_received: Counter[str] = Counter()
    u_mention_all: Counter[str] = Counter()
    u_mention_pairs: Counter[tuple[str, str]] = Counter()
    u_meta_triggers: Counter[str] = Counter()
    u_laugh_styles: dict[str, Counter[str]] = {m: Counter() for m in members}
    u_longest_msg: dict[str, dict[str, Any]] = {}

    # Conversation dynamics accumulators
    interaction_directed: Counter[tuple[str, str]] = Counter()
    interaction_undirected: Counter[tuple[str, str]] = Counter()
    u_revivals: Counter[str] = Counter()
    u_thread_killers: Counter[str] = Counter()
    u_reply_latencies: dict[str, list[float]] = defaultdict(list)
    u_burst_msgs: Counter[str] = Counter()
    u_max_monologue: dict[str, dict[str, Any]] = {
        m: {"count": 0, "date": ""} for m in members
    }
    u_laughs_triggered: Counter[str] = Counter()
    u_laugh_trigger_events: Counter[str] = Counter()
    silences: list[dict[str, Any]] = []

    # Pre-compute per-message flags for laugh-trigger & dynamics pass
    msg_meta: list[dict[str, Any]] = []

    for m in human_msgs:
        s = m.sender
        assert s is not None
        dt = m.dt
        text = m.text
        stripped = text.strip()
        d_str = dt.strftime("%Y-%m-%d")
        ym_str = dt.strftime("%Y-%m")

        # Time & activity
        group_hours[dt.hour] += 1
        group_weekdays[dt.weekday()] += 1
        heatmap_7x24[dt.weekday()][dt.hour] += 1
        daily_counts[d_str] += 1
        daily_sender_counts[d_str][s] += 1
        monthly_counts[ym_str] += 1
        monthly_sender_counts[ym_str][s] += 1

        u_hours[s][dt.hour] += 1
        u_weekdays[s][dt.weekday()] += 1
        u_active_dates[s].add(dt.date())
        u_monthly_counts[s][ym_str] += 1
        u_monthly_msgs[s][ym_str].append(m)

        # Special message types
        is_media = stripped == "<Media omitted>"
        is_deleted = (
            "This message was deleted" in text or "You deleted this message" in text
        )
        is_edited = "<This message was edited>" in text
        is_poll = text.startswith("POLL:")

        if is_media:
            u_media[s] += 1
        if is_deleted:
            u_deleted[s] += 1
        if is_edited:
            u_edited[s] += 1
        if is_poll:
            u_polls[s] += 1
            parsed_poll = parse_poll(m)
            if parsed_poll:
                polls_list.append(parsed_poll)

        # Links
        domains = DOMAIN_RE.findall(text)
        if domains:
            u_links[s] += len(domains)
            for dom in domains:
                dom_l = dom.lower()
                group_domains[dom_l] += 1
                plat = classify_domain(dom_l)
                group_link_platforms[plat] += 1
                u_link_platforms[s][plat] += 1

        # Mentions
        mentioned_names = MENTION_RE.findall(text)
        for mn in mentioned_names:
            mn_clean = mn.strip()
            if mn_clean.lower() == "all":
                u_mention_all[s] += 1
                u_mentions_sent[s] += 1
            elif mn_clean == "Meta AI":
                u_meta_triggers[s] += 1
            elif mn_clean in sender_counts:
                u_mentions_sent[s] += 1
                u_mentions_received[mn_clean] += 1
                if mn_clean != s:
                    u_mention_pairs[(s, mn_clean)] += 1

        if "meta ai" in text.lower() and "Meta AI" not in mentioned_names:
            u_meta_triggers[s] += 1

        # Text / words / emojis / slang
        msg_emojis = extract_emojis(text)
        if msg_emojis:
            u_emoji_msgs[s] += 1
            for em in msg_emojis:
                group_emoji_counts[em] += 1
                u_emojis[s][em] += 1

        # Laugh style breakdown
        tl = text.lower()
        if re.search(r"\bh+a+h+a+[ha]*\b", tl):
            u_laugh_styles[s]["haha"] += 1
        if re.search(r"\bl+m+f?a+o+\b", tl):
            u_laugh_styles[s]["lmao"] += 1
        if re.search(r"\bl+o+l+\b", tl):
            u_laugh_styles[s]["lol"] += 1
        if "😂" in msg_emojis or "🤣" in msg_emojis:
            u_laugh_styles[s]["😂/🤣"] += 1
        if "💀" in msg_emojis or "☠️" in msg_emojis:
            u_laugh_styles[s]["💀"] += 1
        if "😭" in msg_emojis:
            u_laugh_styles[s]["😭"] += 1

        # Content text metrics
        if not is_media and not is_deleted and not is_poll:
            cleaned = clean_text_for_words(text).strip()
            toks = tokenize_words(text)
            if toks:
                u_text_msg_count[s] += 1
                u_total_words[s] += len(toks)
                u_total_chars[s] += len(cleaned)
                u_word_stream[s].extend(toks)
                u_words[s].update(toks)
                u_monthly_words[s][ym_str].update(toks)
                group_word_counts.update(toks)
                daily_word_counts[d_str].update(toks)
                monthly_word_counts[ym_str].update(toks)

                # Longest single message (exclude pure link dumps)
                if not domains and len(toks) > u_longest_msg.get(s, {}).get("words", 0):
                    snippet = cleaned.replace("\n", " ")
                    if len(snippet) > 220:
                        snippet = snippet[:217].rstrip() + "..."
                    u_longest_msg[s] = {
                        "words": len(toks),
                        "chars": len(cleaned),
                        "date": dt.strftime("%b %d, %Y"),
                        "snippet": snippet,
                    }

            if "?" in cleaned:
                u_questions[s] += 1

            alpha_chars = [c for c in cleaned if c.isalpha()]
            if len(alpha_chars) >= 5:
                upper_ratio = sum(1 for c in alpha_chars if c.isupper()) / len(alpha_chars)
                if upper_ratio >= 0.8:
                    u_caps[s] += 1

        msg_meta.append(
            {
                "dt": dt,
                "sender": s,
                "is_laugh": is_laugh_message(text, msg_emojis),
                "is_substantive": (not is_deleted) and (len(stripped) > 0),
            }
        )

    # Pass 2: Conversation dynamics (streaks, silences, interactions, latency, comedy triggers)
    cur_mono_sender = None
    cur_mono_count = 0
    cur_mono_dt: datetime | None = None

    for i, cur in enumerate(msg_meta):
        s = cur["sender"]
        dt = cur["dt"]

        # Monologue streak
        if s == cur_mono_sender:
            cur_mono_count += 1
        else:
            if cur_mono_sender is not None and cur_mono_count > u_max_monologue[cur_mono_sender]["count"]:
                u_max_monologue[cur_mono_sender] = {
                    "count": cur_mono_count,
                    "date": cur_mono_dt.strftime("%b %d, %Y") if cur_mono_dt else "",
                }
            cur_mono_sender = s
            cur_mono_count = 1
            cur_mono_dt = dt

        if i > 0:
            prev = msg_meta[i - 1]
            gap_sec = (dt - prev["dt"]).total_seconds()

            # Burstiness: same sender within 2 minutes
            if prev["sender"] == s and 0 <= gap_sec <= 120:
                u_burst_msgs[s] += 1

            # Interaction & reply latency: different sender within 5 min (interaction) / 15 min (latency)
            if prev["sender"] != s:
                if 0 <= gap_sec <= 300:
                    interaction_directed[(prev["sender"], s)] += 1
                    pair = tuple(sorted((prev["sender"], s)))
                    interaction_undirected[pair] += 1
                if 0 <= gap_sec <= 900:
                    u_reply_latencies[s].append(gap_sec)

            # Silence gap >= 4 hours
            if gap_sec >= 4 * 3600:
                u_revivals[s] += 1
                u_thread_killers[prev["sender"]] += 1
                silences.append(
                    {
                        "hours": round(gap_sec / 3600.0, 1),
                        "from_date": prev["dt"].strftime("%b %d, %H:%M"),
                        "to_date": dt.strftime("%b %d, %H:%M"),
                        "killed_by": prev["sender"],
                        "revived_by": s,
                    }
                )

        # Comedy Sniper: if a laugh message occurs, credit the most recent OTHER speaker within 3 msgs & 3 mins
        if cur["is_laugh"] and i > 0:
            credited = False
            for back in range(1, min(4, i + 1)):
                cand = msg_meta[i - back]
                if cand["sender"] == s:
                    continue
                delta = (dt - cand["dt"]).total_seconds()
                if 0 <= delta <= 180 and cand["is_substantive"] and not cand["is_laugh"]:
                    u_laughs_triggered[cand["sender"]] += 1
                    credited = True
                    break
            if not credited:
                # Fallback if previous non-self message was itself a funny meme/reply
                for back in range(1, min(3, i + 1)):
                    cand = msg_meta[i - back]
                    if cand["sender"] != s and 0 <= (dt - cand["dt"]).total_seconds() <= 120:
                        u_laughs_triggered[cand["sender"]] += 1
                        break

    # Flush last monologue
    if cur_mono_sender is not None and cur_mono_count > u_max_monologue[cur_mono_sender]["count"]:
        u_max_monologue[cur_mono_sender] = {
            "count": cur_mono_count,
            "date": cur_mono_dt.strftime("%b %d, %Y") if cur_mono_dt else "",
        }

    # System events analysis (pins, group description changes, admin toggles)
    pins_by_user: Counter[str] = Counter()
    desc_changes_by_user: Counter[str] = Counter()
    admin_drama_events: list[dict[str, str]] = []
    for sm in cur_sys:
        t = sm.text
        if "pinned a message" in t:
            who = t.split(" pinned a message")[0].strip()
            pins_by_user[who] += 1
        elif "changed the group description" in t:
            who = t.split(" changed the group description")[0].strip()
            desc_changes_by_user[who] += 1
        elif "settings" in t or "admin" in t:
            admin_drama_events.append(
                {"date": sm.dt.strftime("%b %d, %Y"), "event": t}
            )

    # Signature words & monthly/daily topics
    sig_words = compute_signature_words(u_words, members, top_n=10)
    months_ordered = sorted(monthly_counts.keys())
    month_topics = compute_period_topics(monthly_word_counts, group_word_counts, min_count=10, top_n=4)

    # Top 5 busiest days
    top_days_raw = daily_counts.most_common(5)
    top_day_word_subset = {d: daily_word_counts[d] for d, _ in top_days_raw}
    top_day_topics = compute_period_topics(top_day_word_subset, group_word_counts, min_count=5, top_n=5)
    busiest_days = []
    for d_str, cnt in top_days_raw:
        dt_obj = datetime.strptime(d_str, "%Y-%m-%d")
        top_s, top_s_cnt = daily_sender_counts[d_str].most_common(1)[0]
        busiest_days.append(
            {
                "date": d_str,
                "date_pretty": dt_obj.strftime("%a, %b %d, %Y"),
                "messages": cnt,
                "mvp": top_s,
                "mvp_messages": top_s_cnt,
                "topics": top_day_topics.get(d_str, []),
            }
        )

    # Group active streaks & silences
    group_active_dates = {m.dt.date() for m in human_msgs}
    grp_streak, grp_streak_lbl, grp_gap, grp_gap_lbl = compute_streaks(
        group_active_dates, start_dt.date(), end_dt.date()
    )
    silences.sort(key=lambda x: x["hours"], reverse=True)

    # Group top content words (stopwords stripped)
    group_top_words = [
        {"word": w, "count": c}
        for w, c in group_word_counts.most_common(400)
        if w not in STOPWORDS and len(w) >= 3
    ][:30]

    # Signature emoji per member (lift over group rate)
    total_group_emojis = sum(group_emoji_counts.values()) or 1
    member_sig_emoji: dict[str, str] = {}
    for m in members:
        u_em_tot = sum(u_emojis[m].values())
        if u_em_tot == 0:
            member_sig_emoji[m] = "🫥"
            continue
        best_em = u_emojis[m].most_common(1)[0][0]
        best_score = -1.0
        for em, c in u_emojis[m].items():
            if c < 8:
                continue
            rate_u = c / u_em_tot
            rate_g = group_emoji_counts[em] / total_group_emojis
            score = (rate_u / max(rate_g, 1e-6)) * math.log1p(c)
            if score > best_score:
                best_score = score
                best_em = em
        member_sig_emoji[m] = best_em

    # Assemble rich per-member stats
    total_human_msgs = len(human_msgs)
    total_human_words = sum(u_total_words.values())
    total_human_chars = sum(u_total_chars.values())

    member_stats: dict[str, dict[str, Any]] = {}
    for idx, m in enumerate(members):
        cnt = sender_counts[m]
        prev_cnt = prev_counts.get(m, 0)
        yoy_pct = ((cnt - prev_cnt) / prev_cnt * 100.0) if prev_cnt > 0 else 0.0
        prev_rank = prev_ranks.get(m, len(members))

        hrs = u_hours[m]
        peak_h = max(range(24), key=lambda h: hrs[h])
        night_msgs = sum(hrs[0:6])
        early_msgs = sum(hrs[6:11])
        wknd_msgs = u_weekdays[m][5] + u_weekdays[m][6]
        peak_wd = max(range(7), key=lambda d: u_weekdays[m][d])

        streak, streak_lbl, ghost_days, ghost_lbl = compute_streaks(
            u_active_dates[m], start_dt.date(), end_dt.date()
        )

        # Bestie (highest undirected interaction)
        bestie_name = "-"
        bestie_cnt = 0
        for other in members:
            if other == m:
                continue
            pair = tuple(sorted((m, other)))
            ic = interaction_undirected[pair]
            if ic > bestie_cnt:
                bestie_cnt = ic
                bestie_name = other

        # Most tagged by
        tagged_by_name = "-"
        tagged_by_cnt = 0
        for other in members:
            if other == m:
                continue
            mc = u_mention_pairs[(other, m)]
            if mc > tagged_by_cnt:
                tagged_by_cnt = mc
                tagged_by_name = other

        # Top raw words (stopword-filtered)
        top_words = [
            {"word": w, "count": c}
            for w, c in u_words[m].most_common(250)
            if w not in STOPWORDS and len(w) >= 3
        ][:12]

        # Top emojis
        top_emojis = [
            {"emoji": em, "count": c} for em, c in u_emojis[m].most_common(6)
        ]

        # Laugh style
        ls = u_laugh_styles[m]
        top_laugh_style = ls.most_common(1)[0][0] if ls else "stoic"

        # Per-person monthly message counts, distinctive top topic words & fallback paragraph
        u_month_topics = compute_period_topics(
            u_monthly_words[m], u_words[m], min_count=3, top_n=4
        )
        # Load optional LLM editorial monthly stories if present (e.g. monthly_stories_2026.json)
        stories_file = Path(f"monthly_stories_{end_dt.year}.json")
        stories_map: dict[str, Any] = {}
        if stories_file.exists():
            try:
                stories_map = json.loads(stories_file.read_text(encoding="utf-8")).get(m, {})
            except Exception:
                stories_map = {}

        u_monthly_breakdown = []
        for ym in months_ordered:
            mc = u_monthly_counts[m][ym]
            tops = u_month_topics.get(ym, [])
            if not tops and u_monthly_words[m][ym]:
                tops = [
                    w
                    for w, _ in u_monthly_words[m][ym].most_common(30)
                    if w not in STOPWORDS and len(w) >= 3
                ][:4]
            # Pick a representative verbatim quote for pure-Python fallback
            rep_quote = ""
            top_set = set(tops[:4])
            best_q_sc = -1.0
            for mm in u_monthly_msgs[m][ym]:
                raw = mm.text.strip()
                if raw in ("", "<Media omitted>", "<Video note omitted>", "<View once voice message omitted>") or raw.startswith("POLL:") or "http" in raw or "message was deleted" in raw:
                    continue
                cq = clean_text_for_words(raw).replace("\n", " ").strip()
                if 24 <= len(cq) <= 115:
                    mtoks = set(tokenize_words(raw))
                    sc = sum(2.0 for t in mtoks if t in top_set) + min(len(mtoks), 14) * 0.15
                    if sc > best_q_sc:
                        best_q_sc = sc
                        rep_quote = cq

            story_override = stories_map.get(ym, {})
            if story_override and story_override.get("paragraph"):
                headline = story_override.get("headline", " · ".join(tops[:2]).title() or "Monthly Pulse")
                paragraph = story_override["paragraph"]
                hl_quote = story_override.get("highlight_quote", rep_quote)
            else:
                if mc == 0:
                    headline = "Total Ghost Mode"
                    paragraph = f"{m.split()[0]} went completely radio silent in {month_label(ym)} with 0 messages dropped all month."
                elif mc < 30:
                    headline = "Brief Cameo"
                    t_txt = ", ".join(tops[:3]) if tops else "quick check-ins"
                    paragraph = f"A quiet month with just {mc} messages, mostly popping in around {t_txt}."
                else:
                    headline = " & ".join(w.capitalize() for w in tops[:2]) if len(tops) >= 2 else (tops[0].capitalize() if tops else "Active Month")
                    t_txt = ", ".join(tops[:4]) if tops else "everyday group banter"
                    paragraph = f"Dropped {mc:,} messages across {month_label(ym)}, frequently steering conversations around {t_txt}."
                hl_quote = rep_quote

            u_monthly_breakdown.append(
                {
                    "ym": ym,
                    "label": month_label(ym),
                    "messages": mc,
                    "topics": tops[:2],
                    "headline": headline,
                    "paragraph": paragraph,
                    "highlight_quote": hl_quote,
                }
            )
        peak_u_month_obj = max(u_monthly_breakdown, key=lambda x: x["messages"]) if u_monthly_breakdown else {"label": "-", "messages": 0}

        # Reply latency (WhatsApp exports have minute precision)
        lats = u_reply_latencies[m]
        avg_lat_min = round(statistics.mean(lats) / 60.0, 2) if lats else 0.0
        instant_pct = round(sum(1 for x in lats if x == 0) / len(lats) * 100.0, 1) if lats else 0.0

        text_cnt = u_text_msg_count[m] or 1
        avg_words = round(u_total_words[m] / text_cnt, 1)
        mattr = round(compute_mattr(u_word_stream[m], window=500) * 100.0, 1)

        member_stats[m] = {
            "name": m,
            "color": member_colors[m],
            "rank": idx + 1,
            "prev_rank": prev_rank,
            "rank_delta": prev_rank - (idx + 1),  # positive = climbed up
            "messages": cnt,
            "share_pct": round(cnt / total_human_msgs * 100.0, 1),
            "prev_year_messages": prev_cnt,
            "yoy_pct": round(yoy_pct, 1),
            "total_words": u_total_words[m],
            "total_chars": u_total_chars[m],
            "unique_words": len(u_words[m]),
            "vocab_richness_mattr": mattr,
            "avg_words_per_msg": avg_words,
            "active_days": len(u_active_dates[m]),
            "active_days_pct": round(len(u_active_dates[m]) / total_days_window * 100.0, 1),
            "longest_streak_days": streak,
            "longest_streak_range": streak_lbl,
            "longest_ghost_days": ghost_days,
            "longest_ghost_range": ghost_lbl,
            "hours": hrs,
            "weekdays": u_weekdays[m],
            "peak_hour": peak_h,
            "peak_hour_label": format_hour(peak_h),
            "peak_weekday": WEEKDAY_NAMES[peak_wd],
            "night_owl_pct": round(night_msgs / cnt * 100.0, 1),
            "early_bird_pct": round(early_msgs / cnt * 100.0, 1),
            "weekend_pct": round(wknd_msgs / cnt * 100.0, 1),
            "media_count": u_media[m],
            "media_pct": round(u_media[m] / cnt * 100.0, 1),
            "links_count": u_links[m],
            "links_pct": round(u_links[m] / cnt * 100.0, 2),
            "link_platforms": dict(u_link_platforms[m]),
            "maps_links": u_link_platforms[m]["Google Maps"],
            "youtube_links": u_link_platforms[m]["YouTube"],
            "instagram_links": u_link_platforms[m]["Instagram"],
            "reddit_links": u_link_platforms[m]["Reddit"],
            "x_links": u_link_platforms[m]["X / Twitter"],
            "polls_created": u_polls[m],
            "edits_count": u_edited[m],
            "edit_pct": round(u_edited[m] / cnt * 100.0, 2),
            "deletes_count": u_deleted[m],
            "delete_pct": round(u_deleted[m] / cnt * 100.0, 2),
            "questions_count": u_questions[m],
            "questions_pct": round(u_questions[m] / text_cnt * 100.0, 1),
            "caps_count": u_caps[m],
            "caps_pct": round(u_caps[m] / text_cnt * 100.0, 2),
            "burst_msgs": u_burst_msgs[m],
            "burst_ratio_pct": round(u_burst_msgs[m] / cnt * 100.0, 1),
            "max_monologue": u_max_monologue[m]["count"],
            "max_monologue_date": u_max_monologue[m]["date"],
            "longest_msg": u_longest_msg.get(m, {"words": 0, "chars": 0, "date": "", "snippet": ""}),
            "revivals": u_revivals[m],
            "thread_kills": u_thread_killers[m],
            "thread_kill_rate": round(u_thread_killers[m] / cnt * 1000.0, 1),
            "avg_reply_min": avg_lat_min,
            "instant_reply_pct": instant_pct,
            "laughs_triggered": u_laughs_triggered[m],
            "laughs_per_100_msgs": round(u_laughs_triggered[m] / cnt * 100.0, 2),
            "laugh_styles": dict(ls),
            "top_laugh_style": top_laugh_style,
            "emojis_total": sum(u_emojis[m].values()),
            "emoji_msg_pct": round(u_emoji_msgs[m] / cnt * 100.0, 1),
            "top_emojis": top_emojis,
            "signature_emoji": member_sig_emoji[m],
            "top_words": top_words,
            "signature_words": sig_words[m],
            "mentions_sent": u_mentions_sent[m],
            "mentions_received": u_mentions_received[m],
            "mention_all_count": u_mention_all[m],
            "meta_ai_triggers": u_meta_triggers[m],
            "bestie": bestie_name,
            "bestie_interactions": bestie_cnt,
            "most_tagged_by": tagged_by_name,
            "most_tagged_by_count": tagged_by_cnt,
            "monthly": u_monthly_breakdown,
            "peak_month_label": peak_u_month_obj["label"],
            "peak_month_messages": peak_u_month_obj["messages"],
        }

    # Assign unique archetypes
    wrap_year = end_dt.year
    archetypes = assign_archetypes(member_stats, members, wrap_year=wrap_year)
    for m in members:
        member_stats[m]["archetype"] = archetypes[m]["title"]
        member_stats[m]["archetype_icon"] = archetypes[m]["icon"]
        member_stats[m]["bio"] = archetypes[m]["bio"]

    # Monthly timeline payload
    monthly_timeline = []
    for ym in months_ordered:
        mvp_s, mvp_c = monthly_sender_counts[ym].most_common(1)[0]
        monthly_timeline.append(
            {
                "ym": ym,
                "label": month_label(ym),
                "total": monthly_counts[ym],
                "mvp": mvp_s,
                "mvp_count": mvp_c,
                "mvp_color": member_colors.get(mvp_s, "#1DB954"),
                "topics": month_topics.get(ym, []),
                "by_member": {m: monthly_sender_counts[ym][m] for m in members},
            }
        )

    # Top Power Duos (undirected)
    power_duos = [
        {
            "pair": [a, b],
            "interactions": c,
            "a_to_b": interaction_directed[(a, b)],
            "b_to_a": interaction_directed[(b, a)],
        }
        for (a, b), c in interaction_undirected.most_common(10)
    ]

    # Interaction matrix (aligned to members list)
    interaction_matrix = [
        [interaction_directed[(a, b)] if a != b else 0 for b in members]
        for a in members
    ]

    # Superlative awards (group highlights)
    def top_by(key: str, reverse: bool = True) -> dict[str, Any]:
        best = sorted(members, key=lambda m: member_stats[m][key], reverse=reverse)[0]
        return {"member": best, "value": member_stats[best][key], "color": member_colors[best]}

    superlatives = [
        {
            "title": "Top Yapper",
            "icon": "👑",
            "winner": top_by("messages")["member"],
            "metric": f"{member_stats[top_by('messages')['member']]['messages']:,} msgs",
            "sub": f"{member_stats[top_by('messages')['member']]['share_pct']}% of the entire chat",
        },
        {
            "title": "Funniest (Comedy Sniper)",
            "icon": "😂",
            "winner": top_by("laughs_per_100_msgs")["member"],
            "metric": f"{member_stats[top_by('laughs_per_100_msgs')['member']]['laughs_per_100_msgs']} laughs/100",
            "sub": f"{member_stats[top_by('laughs_per_100_msgs')['member']]['laughs_triggered']:,} total laugh triggers",
        },
        {
            "title": "Most Laughs Triggered",
            "icon": "🤣",
            "winner": top_by("laughs_triggered")["member"],
            "metric": f"{member_stats[top_by('laughs_triggered')['member']]['laughs_triggered']:,} laughs",
            "sub": "Highest raw comedy volume in the group",
        },
        {
            "title": "Biggest Glow-Up (YoY)",
            "icon": "🚀",
            "winner": top_by("yoy_pct")["member"],
            "metric": f"{member_stats[top_by('yoy_pct')['member']]['yoy_pct']:+.1f}%",
            "sub": f"{member_stats[top_by('yoy_pct')['member']]['prev_year_messages']:,} → {member_stats[top_by('yoy_pct')['member']]['messages']:,} msgs",
        },
        {
            "title": "Biggest Fall-Off (YoY)",
            "icon": "📉",
            "winner": top_by("yoy_pct", reverse=False)["member"],
            "metric": f"{member_stats[top_by('yoy_pct', reverse=False)['member']]['yoy_pct']:+.1f}%",
            "sub": f"{member_stats[top_by('yoy_pct', reverse=False)['member']]['prev_year_messages']:,} → {member_stats[top_by('yoy_pct', reverse=False)['member']]['messages']:,} msgs",
        },
        {
            "title": "3 AM Night Owl",
            "icon": "🦉",
            "winner": top_by("night_owl_pct")["member"],
            "metric": f"{member_stats[top_by('night_owl_pct')['member']]['night_owl_pct']}%",
            "sub": "of texts sent between 12 AM – 6 AM",
        },
        {
            "title": "Early Bird",
            "icon": "🌅",
            "winner": top_by("early_bird_pct")["member"],
            "metric": f"{member_stats[top_by('early_bird_pct')['member']]['early_bird_pct']}%",
            "sub": "of texts sent between 6 AM – 11 AM",
        },
        {
            "title": "Essay Writer",
            "icon": "📜",
            "winner": top_by("avg_words_per_msg")["member"],
            "metric": f"{member_stats[top_by('avg_words_per_msg')['member']]['avg_words_per_msg']} words/msg",
            "sub": "Highest average message length",
        },
        {
            "title": "Widest Vocabulary",
            "icon": "🧠",
            "winner": top_by("vocab_richness_mattr")["member"],
            "metric": f"{member_stats[top_by('vocab_richness_mattr')['member']]['vocab_richness_mattr']}% MATTR",
            "sub": f"{member_stats[top_by('vocab_richness_mattr')['member']]['unique_words']:,} unique words used",
        },
        {
            "title": "The Perfectionist",
            "icon": "✏️",
            "winner": top_by("edits_count")["member"],
            "metric": f"{member_stats[top_by('edits_count')['member']]['edits_count']:,} edits",
            "sub": f"{member_stats[top_by('edits_count')['member']]['edit_pct']}% of their messages edited",
        },
        {
            "title": "FBI Redacted (Most Deleted)",
            "icon": "🕵️",
            "winner": top_by("deletes_count")["member"],
            "metric": f"{member_stats[top_by('deletes_count')['member']]['deletes_count']} deleted",
            "sub": "What were you hiding??",
        },
        {
            "title": "Meme & Media Lord",
            "icon": "🎞️",
            "winner": top_by("media_count")["member"],
            "metric": f"{member_stats[top_by('media_count')['member']]['media_count']:,} drops",
            "sub": f"{member_stats[top_by('media_count')['member']]['media_pct']}% of all their texts",
        },
        {
            "title": "The Chat Revivalist",
            "icon": "⚡",
            "winner": top_by("revivals")["member"],
            "metric": f"{member_stats[top_by('revivals')['member']]['revivals']} revivals",
            "sub": "Most restarts after 4+ hrs silence",
        },
        {
            "title": "The Thread Killer",
            "icon": "🪦",
            "winner": top_by("thread_kill_rate")["member"],
            "metric": f"{member_stats[top_by('thread_kill_rate')['member']]['thread_kill_rate']}/1k",
            "sub": f"Killed {member_stats[top_by('thread_kill_rate')['member']]['thread_kills']} conversations",
        },
        {
            "title": "Chronically Online (Fastest)",
            "icon": "⚡",
            "winner": top_by("instant_reply_pct")["member"],
            "metric": f"{member_stats[top_by('instant_reply_pct')['member']]['instant_reply_pct']}% instant",
            "sub": f"{member_stats[top_by('instant_reply_pct')['member']]['avg_reply_min']} min avg reply in active chats",
        },
        {
            "title": "Solo Monologue Record",
            "icon": "🎤",
            "winner": top_by("max_monologue")["member"],
            "metric": f"{member_stats[top_by('max_monologue')['member']]['max_monologue']} in a row",
            "sub": f"Uninterrupted streak on {member_stats[top_by('max_monologue')['member']]['max_monologue_date']}",
        },
        {
            "title": "ALL-CAPS Shouter",
            "icon": "📢",
            "winner": top_by("caps_count")["member"],
            "metric": f"{member_stats[top_by('caps_count')['member']]['caps_count']} msgs",
            "sub": "LOUDEST ENERGY IN THE GROUP",
        },
        {
            "title": "@all Abuser" if max(member_stats[m]["mention_all_count"] for m in members) > 0 else "Biggest @Tagger",
            "icon": "🔔",
            "winner": top_by("mention_all_count")["member"] if max(member_stats[m]["mention_all_count"] for m in members) > 0 else top_by("mentions_sent")["member"],
            "metric": (
                f"{member_stats[top_by('mention_all_count')['member']]['mention_all_count']}× @all"
                if max(member_stats[m]["mention_all_count"] for m in members) > 0
                else f"{member_stats[top_by('mentions_sent')['member']]['mentions_sent']:,} tags"
            ),
            "sub": (
                "Pinged everyone's phone"
                if max(member_stats[m]["mention_all_count"] for m in members) > 0
                else "Most @mentions sent all year"
            ),
        },
        {
            "title": "Most Summoned (@tagged)",
            "icon": "🧲",
            "winner": top_by("mentions_received")["member"],
            "metric": f"{member_stats[top_by('mentions_received')['member']]['mentions_received']} tags",
            "sub": "Everyone always looking for them",
        },
        {
            "title": "Meta AI Whisperer",
            "icon": "🤖",
            "winner": top_by("meta_ai_triggers")["member"],
            "metric": f"{member_stats[top_by('meta_ai_triggers')['member']]['meta_ai_triggers']} summons",
            "sub": "Best friends with the group bot",
        },
    ]

    # Link platform crowns
    link_crowns = [
        {"platform": "YouTube DJ", "icon": "▶️", "winner": top_by("youtube_links")["member"], "count": member_stats[top_by("youtube_links")["member"]]["youtube_links"]},
        {"platform": "Instagram Reels Addict", "icon": "📸", "winner": top_by("instagram_links")["member"], "count": member_stats[top_by("instagram_links")["member"]]["instagram_links"]},
        {"platform": "Reddit Lurker", "icon": "👽", "winner": top_by("reddit_links")["member"], "count": member_stats[top_by("reddit_links")["member"]]["reddit_links"]},
        {"platform": "X / Twitter Reporter", "icon": "🐦", "winner": top_by("x_links")["member"], "count": member_stats[top_by("x_links")["member"]]["x_links"]},
        {"platform": "Google Maps Planner", "icon": "📍", "winner": top_by("maps_links")["member"], "count": member_stats[top_by("maps_links")["member"]]["maps_links"]},
        {"platform": "Poll Master", "icon": "🗳️", "winner": top_by("polls_created")["member"], "count": member_stats[top_by("polls_created")["member"]]["polls_created"]},
    ]

    # Longest single message overall
    wall_of_text_winner = max(members, key=lambda m: member_stats[m]["longest_msg"]["words"])
    wall_of_text = {
        "member": wall_of_text_winner,
        **member_stats[wall_of_text_winner]["longest_msg"],
    }

    # Polls summary
    polls_sorted = sorted(polls_list, key=lambda p: p["total_votes"], reverse=True)

    # Meta AI Cameo stats
    meta_ai_words = sum(len(tokenize_words(m.text)) for m in meta_ai_msgs)
    meta_ai_yoy = (
        round(((len(meta_ai_msgs) - prev_meta_ai_count) / prev_meta_ai_count) * 100.0, 1)
        if prev_meta_ai_count > 0
        else None
    )
    meta_ai_payload = {
        "messages": len(meta_ai_msgs),
        "prev_year_messages": prev_meta_ai_count,
        "yoy_pct": meta_ai_yoy,
        "total_words": meta_ai_words,
        "avg_words": round(meta_ai_words / max(len(meta_ai_msgs), 1), 1),
        "top_summoners": [
            {"member": s, "count": c} for s, c in u_meta_triggers.most_common(5)
        ],
    }

    # Cinema, TV Shows, Pop Culture & Movie-Planning analysis
    cinema_data = analyze_cinema(
        human_msgs=human_msgs,
        members=members,
        member_colors=member_colors,
        months_ordered=months_ordered,
        polls_list=polls_list,
    )
    for m in members:
        member_stats[m]["cinema"] = cinema_data["per_member"][m]

    # Original Media Vault (Normal media + View-Once photos/videos + View-Once VNs + Video Notes)
    media_vault_data = analyze_original_media(
        human_msgs=human_msgs,
        members=members,
        member_colors=member_colors,
        months_ordered=months_ordered,
    )
    for m in members:
        member_stats[m]["media_vault"] = media_vault_data["per_member"][m]

    # Peak hour & weekday for group
    grp_peak_hour = max(range(24), key=lambda h: group_hours[h])
    grp_peak_wd = max(range(7), key=lambda d: group_weekdays[d])
    has_prev_year = len(prev_human_msgs) > 0
    grp_yoy_pct = (
        round(((total_human_msgs - len(prev_human_msgs)) / len(prev_human_msgs)) * 100.0, 1)
        if has_prev_year
        else 0.0
    )

    # Prev-year #1 champion for crown comparison
    prev_champ_name, prev_champ_msgs = prev_counts.most_common(1)[0] if prev_counts else (members[0], 0)
    resolved_group_name = group_name or infer_group_name(chat_path)
    short_names = build_short_names(members)

    payload = {
        "meta": {
            "group_name": resolved_group_name,
            "group_slug": slugify(resolved_group_name),
            "source_file": chat_path.name,
            "short_names": short_names,
            "has_prev_year": has_prev_year,
            "wrap_year": wrap_year,
            "prev_year": wrap_year - 1,
            "years_span": f"{start_dt.year} – {end_dt.year}",
            "period_start": start_dt.strftime("%Y-%m-%d"),
            "period_end": end_dt.strftime("%Y-%m-%d"),
            "period_label": f"{start_dt.strftime('%b %d, %Y')} – {end_dt.strftime('%b %d, %Y')}",
            "prev_period_label": f"{prev_start_dt.strftime('%b %Y')} – {prev_end_dt.strftime('%b %Y')}",
            "cur_months_label": f"{start_dt.strftime('%b %Y')} – {end_dt.strftime('%b %Y')}",
            "prev_champ_name": prev_champ_name,
            "prev_champ_msgs": prev_champ_msgs,
            "total_days_in_window": total_days_window,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        },
        "group": {
            "total_messages": total_human_msgs,
            "total_messages_incl_ai": len(cur_msgs),
            "prev_year_messages": len(prev_human_msgs),
            "yoy_pct": grp_yoy_pct,
            "total_words": total_human_words,
            "total_chars": total_human_chars,
            "novels_equivalent": round(total_human_words / 76944.0, 1),  # Harry Potter 1 = 76,944 words
            "avg_msgs_per_day": round(total_human_msgs / total_days_window, 1),
            "active_days": len(group_active_dates),
            "longest_streak_days": grp_streak,
            "longest_streak_range": grp_streak_lbl,
            "longest_silence_hours": silences[0]["hours"] if silences else 0,
            "top_silences": silences[:5],
            "total_media": sum(u_media.values()),
            "total_links": sum(u_links.values()),
            "total_edits": sum(u_edited.values()),
            "total_deletes": sum(u_deleted.values()),
            "total_polls": len(polls_list),
            "total_poll_votes": sum(p["total_votes"] for p in polls_list),
            "total_emojis": sum(group_emoji_counts.values()),
            "total_mentions": sum(u_mentions_sent.values()),
            "hours": group_hours,
            "weekdays": group_weekdays,
            "weekday_names": WEEKDAY_NAMES,
            "heatmap_7x24": heatmap_7x24,
            "peak_hour": grp_peak_hour,
            "peak_hour_label": format_hour(grp_peak_hour),
            "peak_weekday": WEEKDAY_NAMES[grp_peak_wd],
            "busiest_days": busiest_days,
            "monthly_timeline": monthly_timeline,
            "top_words": group_top_words,
            "top_emojis": [{"emoji": e, "count": c} for e, c in group_emoji_counts.most_common(16)],
            "link_platforms": [{"platform": p, "count": c} for p, c in group_link_platforms.most_common()],
            "link_crowns": link_crowns,
            "top_polls": polls_sorted[:6],
            "power_duos": power_duos,
            "interaction_matrix": interaction_matrix,
            "wall_of_text": wall_of_text,
            "pins_by_user": [{"member": k, "count": v} for k, v in pins_by_user.most_common()],
            "desc_changes_by_user": [{"member": k, "count": v} for k, v in desc_changes_by_user.most_common()],
            "admin_drama_count": len(admin_drama_events),
        },
        "members_order": members,
        "members": member_stats,
        "superlatives": superlatives,
        "cinema": cinema_data,
        "original_media": media_vault_data,
        "voice_notes": media_vault_data,
        "meta_ai": meta_ai_payload,
    }
    return payload


def resolve_date_window(
    year: int | None = None,
    start_str: str | None = None,
    end_str: str | None = None,
) -> tuple[str, str | None]:
    """Resolve (--year) or (--start/--end) into (start_str, end_str).

    When --year Y is given, the Wrapped window is Dec 1 of (Y-1) through Nov 30 of Y.
    """
    if year is not None:
        return f"{year - 1}-12-01", f"{year}-11-30"
    if start_str is None:
        today = date.today()
        # Default to most recent Dec 1 -> latest
        start_year = today.year if today.month == 12 else today.year - 1
        return f"{start_year}-12-01", end_str
    return start_str, end_str


def list_members(chat_path: Path, start_str: str, end_str: str | None, aliases: dict[str, str] | None = None) -> None:
    """Print all auto-extracted member names and message counts in the target window."""
    all_msgs = parse_chat(chat_path, aliases=aliases)
    start_dt = datetime.strptime(start_str, "%Y-%m-%d")
    end_bound = (
        datetime.strptime(end_str, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
        if end_str
        else max(m.dt for m in all_msgs)
    )
    counts = Counter(
        m.sender
        for m in all_msgs
        if start_dt <= m.dt <= end_bound and m.sender not in (None, "Unknown")
    )
    print(f"Auto-extracted members in {chat_path.name} ({start_str} → {end_str or 'latest'}):")
    for name, c in counts.most_common():
        print(f"  {c:7,d}  {name}")


def main() -> None:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Year-agnostic WhatsApp group chat Wrapped analyzer.")
    parser.add_argument("--input", "-i", default=None, help="Path to WhatsApp .txt export (auto-detected if omitted)")
    parser.add_argument("--name", default=None, help="Custom group display name (inferred from filename if omitted)")
    parser.add_argument("--aliases", default=None, help="Optional JSON file mapping raw sender names/numbers -> display names")
    parser.add_argument("--list-members", action="store_true", help="List auto-extracted members & counts and exit")
    parser.add_argument("--year", "-y", type=int, default=None, help="Wrapped year Y (auto-filters Dec 1 Y-1 → Nov 30 Y)")
    parser.add_argument("--start", default=None, help="Start date YYYY-MM-DD (inclusive)")
    parser.add_argument("--end", default=None, help="End date YYYY-MM-DD (inclusive; defaults to latest msg)")
    parser.add_argument("--min-msgs", type=int, default=50, help="Minimum messages for a member to appear in leaderboards")
    parser.add_argument("--output", "-o", default=None, help="Output JSON path (defaults to recap_data_<year>.json)")
    args = parser.parse_args()

    chat_path = Path(args.input) if args.input else find_default_chat_file()
    if not chat_path.exists():
        raise FileNotFoundError(f"Chat file not found: {chat_path}")

    aliases = load_aliases(Path(args.aliases)) if args.aliases else None
    start_str, end_str = resolve_date_window(args.year, args.start, args.end)
    if args.list_members:
        list_members(chat_path, start_str, end_str, aliases=aliases)
        return

    print(f"Parsing & analyzing {chat_path.name} ({start_str} → {end_str or 'latest'})...")
    data = analyze(
        chat_path,
        start_str=start_str,
        end_str=end_str,
        min_member_msgs=args.min_msgs,
        group_name=args.name,
        aliases=aliases,
    )

    out_name = args.output or (f"recap_data_{data['meta']['wrap_year']}.json" if args.year else DEFAULT_OUTPUT_JSON)
    out_path = Path(out_name)
    out_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {out_path} ({out_path.stat().st_size / 1024:.1f} KB)")
    print(
        f"Summary ({data['meta']['period_label']}): {data['group']['total_messages']:,} msgs | "
        f"{data['group']['total_words']:,} words (~{data['group']['novels_equivalent']} HP books) | "
        f"{len(data['members_order'])} members | "
        f"{data['group']['total_emojis']:,} emojis"
    )


if __name__ == "__main__":
    main()
