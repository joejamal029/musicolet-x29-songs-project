"""Reads the song on a music player card and finds it in the library. Used by pipeline.py."""
import os
import re
import unicodedata
from datetime import datetime
from pathlib import Path

import pytesseract
from PIL import Image, ImageOps
from rapidfuzz import fuzz, process

os.environ.setdefault("OMP_THREAD_LIMIT", "1")  # screenshots are read in parallel instead

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp"}
TITLE_OK, ARTIST_OK = 92, 80   # both are needed to accept a match without review
ARTIST_MAYBE = 60              # enough to ask about, not enough to accept
TIE_MARGIN = 3                 # two different songs this close means "ask"

# A player card is read as e.g. "@ Bohemian Rha... |q II pl": album art on the left,
# the (often shortened) title, then playback buttons misread as short tokens. Spaces
# also get lost, so titles are compared without them.
REAL_WORDS = set("a i am an and as at be by do go he if im in is it its me my no of oh ok on or so to up us we "
                 "all are bad big boy but can day for get god her him his how joy let man new not now off old one "
                 "our out own run say see she sun the too try two war way who why yes you".split())


def norm(text):
    text = unicodedata.normalize("NFKC", text).casefold().replace("'", "").replace("’", "")
    return " ".join(re.sub(r"[^\w]+", " ", text).replace("_", " ").split())


def without_extras(text):
    """'Song (feat. X) [Live]' -> 'Song'"""
    return re.sub(r"[\(\[].*?[\)\]]", " ", text)


def read_text(path):
    data = Path(path).read_bytes()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def read_m3u(path):
    """Every (name, path, extinf line) in an M3U, in order. Names come from the path if not given."""
    entries, info = [], None
    for line in map(str.strip, read_text(path).splitlines()):
        if line.startswith("#EXTINF"):
            info = line
        elif line and not line.startswith("#"):
            name = info.split(",", 1)[1].strip() if info and "," in info else ""
            name = name or re.split(r"[\\/]", line)[-1].rsplit(".", 1)[0]
            entries.append((name, line, info or f"#EXTINF:-1,{name}"))
            info = None
    return entries


def make_song(name, artist, title, path="", extinf=""):
    title_key = norm(title).replace(" ", "")
    return {"name": name, "path": path, "extinf": extinf, "title_key": title_key,
            "core_key": norm(without_extras(title)).replace(" ", "") or title_key, "artist": norm(artist),
            "lead": norm(re.split(r",|&|;|/|\bfeat\b|\bft\b", artist, flags=re.I)[0])}


def capture_time(path):
    """Filename timestamp first; file modification time is a weak fallback."""
    m = re.search(r"(20\d\d)[-_.]?(\d\d)[-_.]?(\d\d)(?:[-_. ]|at)*(\d\d)[-_.:]?(\d\d)(?:[-_.:]?(\d\d))?", path.name)
    if m:
        try:
            return datetime(*(int(g or 0) for g in m.groups())), "filename"
        except ValueError:
            pass
    return datetime.fromtimestamp(path.stat().st_mtime), "file date"


def parse_minutes(text):
    if not text:
        return None
    wanted = set()
    for part in text.split(","):
        low, _, high = part.partition("-")
        low, high = int(low), int(high or low)
        if not 0 <= low <= high <= 59:
            raise ValueError
        wanted.update(range(low, high + 1))
    return wanted


def enhance(gray):
    """Bigger if small, and always dark text on a light background."""
    if gray.width < 1000:
        gray = gray.resize((gray.width * 2, gray.height * 2), Image.LANCZOS)
    hist, half, total = gray.histogram(), gray.width * gray.height / 2, 0
    for median, count in enumerate(hist):
        total += count
        if total >= half:
            break
    return ImageOps.invert(gray) if median < 128 else gray


def ocr(image, lang):
    text = pytesseract.image_to_string(image, lang=lang, config="--oem 1 --psm 6", timeout=60)
    return [line.strip() for line in text.splitlines() if norm(line)]


def is_noise(token):
    word = norm(token)
    if len(word) == 1 and token.casefold() != word:
        return True  # "(i)" is misread album art, unlike the word "I"
    return len(word) <= 3 and word not in REAL_WORDS and not re.search(r"[^\x00-\u024f]", word)


def readings(text):
    """The text as read, plus versions with noise trimmed from its ends."""
    tokens, found = text.split(), set()
    for left in range(4):
        if left and not (left <= len(tokens) and is_noise(tokens[left - 1])):
            break
        for right in range(5):
            end = len(tokens) - right
            if right and not (end >= left and is_noise(tokens[end])):
                break
            found.add(norm(" ".join(tokens[left:end])).replace(" ", ""))
    return {r for r in found if r}


def split_segments(lines):
    """(line number, readings, was it cut short, plain text) for each piece of text."""
    out = []
    for number, line in enumerate(lines):
        cut = re.match(r"(.*?\w.*?)\s*(?:…|\.\.+)", line)
        pieces = [(cut.group(1), True)] if cut else [(line, False)]
        # Some players show "Title - Artist" on one line.
        parts = [p for p in re.split(r"\s[-–—|]\s|[•·]", line) if norm(p)]
        if len(parts) > 1:
            pieces += [(p, False) for p in parts]
        out += [(number, readings(p), c, norm(p)) for p, c in pieces]
    return [seg for seg in out if seg[1]]


def text_score(wanted, reads, cut):
    if not wanted:
        return 0
    if len(wanted) <= 4:
        # One wrong letter in a short name is a different word: "Sat" (the day) is not "Sato".
        return 100 if not cut and wanted in reads else 0
    if cut:
        # One extra character of the title, in case OCR dropped one.
        return max((max(fuzz.ratio(wanted[:len(r)], r), fuzz.ratio(wanted[:len(r) + 1], r)) * 0.97
                    for r in reads if len(r) >= 5), default=0)
    return max(fuzz.ratio(wanted, r) for r in reads)


def title_score(song, reads, cut):
    best = text_score(song["title_key"], reads, cut)
    if not cut and song["core_key"] != song["title_key"]:
        best = max(best, text_score(song["core_key"], reads, cut) * 0.95)
    return best


def artist_score(song, reads, cut, plain):
    artist = song["artist"]
    best = max(text_score(artist.replace(" ", ""), reads, cut),
               text_score(song["lead"].replace(" ", ""), reads, cut) * 0.95)
    if len(artist) >= 4 and f" {artist} " in f" {plain} ":
        best = max(best, 92)
    return best


def rank(lines, songs):
    """Songs from the library that could be on these lines, best first."""
    segments = split_segments(lines)
    titles, cores = [s["title_key"] for s in songs], [s["core_key"] for s in songs]
    picks = set()
    for _, reads, cut, _ in segments:
        for read in reads:
            for pool in (titles, cores):
                picks.update(i for _, _, i in process.extract(read, pool, scorer=fuzz.ratio, limit=8, score_cutoff=55))
            if cut and len(read) >= 5:
                picks.update(i for i, t in enumerate(titles) if fuzz.ratio(t[:len(read)], read, score_cutoff=80))
    ranked = []
    for i in picks:
        song = songs[i]
        by_title = [title_score(song, reads, cut) for _, reads, cut, _ in segments]
        by_artist = [artist_score(song, reads, cut, plain) for _, reads, cut, plain in segments]
        # Title and artist must be different pieces of text close together. Otherwise a
        # self-titled song would match on its artist alone, or an unrelated line elsewhere
        # on the screen could confirm the wrong song.
        t, a, line = max(((ts, max((x for k, x in enumerate(by_artist)
                              if k != j and abs(segments[k][0] - segments[j][0]) <= 2), default=0), segments[j][0])
                    for j, ts in enumerate(by_title)), key=lambda x: x[0] + x[1])
        ranked.append({"song": song["name"], "title": round(t, 1), "artist": round(a, 1),
                       "total": (t + a) / 2, "no_artist": not song["artist"], "line": line, "index": i})
    # Libraries often list one song twice with different capitals; keep the best of each.
    unique = {}
    for r in sorted(ranked, key=lambda r: (-r["total"], r["index"])):
        unique.setdefault((songs[r["index"]]["title_key"], songs[r["index"]]["artist"]), r)
    return list(unique.values())


def judge(ranked, player_seen, player_given):
    good = [r for r in ranked if r["title"] >= TITLE_OK and r["artist"] >= ARTIST_OK]
    if good:
        tie = len(good) > 1 and good[0]["total"] - good[1]["total"] < TIE_MARGIN
        return ("review", "two songs fit equally well") if tie else ("matched", "")
    if player_seen:
        return "review", "music was playing, but no confident match"
    # Without the player's name on screen, ordinary words often resemble a short title,
    # so the artist has to look plausible too.
    if any(r["title"] >= TITLE_OK and r["artist"] >= ARTIST_MAYBE for r in ranked):
        return "review", "title looks right, artist not confirmed"
    if not player_given and any(r["title"] >= TITLE_OK and r["no_artist"] for r in ranked):
        return "review", "title looks right, but the library lists no artist"
    return "no_match", ""


def suggestions(ranked, limit=5):
    """Only songs worth a person's time; a poor guess is worse than none."""
    return [{k: r[k] for k in ("song", "title", "artist")} for r in ranked
            if r["title"] >= 60 and (r["artist"] >= ARTIST_MAYBE or r["no_artist"])][:limit]


def saw_player(player, lines):
    player = norm(player or "")
    return bool(player) and any(fuzz.partial_ratio(player, norm(x)) >= 80
                                for x in lines if len(norm(x)) >= len(player) - 1)


def best_reading(attempts, songs, player):
    """Try each OCR attempt until one gives a confident match; keep the most useful one."""
    best = None
    for read in attempts:
        lines = read()
        ranked = rank(lines, songs)
        status, reason = judge(ranked, saw_player(player, lines), bool(norm(player or "")))
        value = ({"matched": 2, "review": 1, "no_match": 0}[status], ranked[0]["total"] if ranked else 0)
        if best is None or value > best[0]:
            best = (value, status, reason, lines, ranked)
        if status == "matched":
            break
    return best[1:]
