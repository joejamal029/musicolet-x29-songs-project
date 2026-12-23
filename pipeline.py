import os
import re
import csv
import sys
import shutil
import argparse
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from PIL import Image
import pytesseract
from rapidfuzz import fuzz

import matcher

PROJECT_DIR = Path(__file__).resolve().parent

# Global Cache for library matching
_library_lock = threading.Lock()
_library_cache = []   # "Artist - Title" strings
_library_songs = []   # the same songs, prepared for matching

# Musicolet Notification Area Default (720p base)
# (left, top, right, bottom)
CROP_BOX_DEFAULT = (0, 174, 720, 528)

# Preset Resolution Mappings (L, T, R, B)
# These are the standard bands for different device DPIs
CROP_PRESETS = {
    "default": (0, 174, 720, 528),      # 720p Original
    "1080p": (0, 261, 1080, 792),      # 1080p Scaled
    "1440p": (0, 413, 1440, 1254),     # 1440p / QuadHD
    "full": None                       # No crop
}

def _image_median_brightness(gray_image) -> float:
    """
    Compute median pixel brightness via histogram in O(256) time.
    Replaces statistics.median(list(gray.getdata())) which allocates ~55 MB
    and runs O(n log n) per 1080p image.
    """
    hist = gray_image.histogram()  # PIL C-level: list of 256 counts
    total = sum(hist)
    if total == 0:
        return 128.0
    half = total / 2.0
    cumulative = 0
    for brightness, count in enumerate(hist):
        cumulative += count
        if cumulative >= half:
            return float(brightness)
    return 128.0

_CROP_REF = (0, 174, 720, 528)   # 720p baseline for proportional scaling

def get_crop_box(img_width: int, img_height: int, mode: str = "default", custom=None):
    """
    The area to read, in pixels, or None for the whole image.
      default  the 720p notification area, scaled to the screenshot's width
      1080p / 1440p  fixed presets
      custom   [left, top, right, bottom] in pixels
      percent  [left, top, right, bottom] in percent, so it fits any size
      full     no crop
    """
    if mode == "full":
        return None
    if mode in ("custom", "percent"):
        if not custom or len(custom) != 4:
            raise ValueError("A custom area needs four numbers: left, top, right, bottom.")
        box = [float(v) for v in custom]
        if mode == "percent":
            box = [box[0] * img_width / 100, box[1] * img_height / 100,
                   box[2] * img_width / 100, box[3] * img_height / 100]
    elif mode == "default":
        # Notifications scale with screen width, not height: tall phones just show more of them.
        scale = img_width / 720.0
        box = [0, _CROP_REF[1] * scale, img_width, _CROP_REF[3] * scale]
    elif mode in CROP_PRESETS:
        box = CROP_PRESETS[mode]
    else:
        raise ValueError(f"Unknown crop mode: {mode}")
    left, top = max(0, round(box[0])), max(0, round(box[1]))
    right, bottom = min(img_width, round(box[2])), min(img_height, round(box[3]))
    if right - left < 10 or bottom - top < 10:
        raise ValueError(f"The area to read is empty or outside this {img_width}x{img_height} screenshot.")
    return (left, top, right, bottom)


def crop_image(img, mode: str = "default", custom=None):
    box = get_crop_box(*img.size, mode, custom)
    return (img.crop(box) if box else img).convert("L")


def binarize(gray):
    """Black text on white, whether the screenshot was light or dark."""
    if _image_median_brightness(gray) < 128:
        return gray.point(lambda p: 0 if p > 128 else 255)
    return gray.point(lambda p: 255 if p > 128 else 0)


# Tesseract Configuration
OCR_CONFIG = r'--oem 1 --psm 6'

# C1 Fix: Auto-detect Tesseract securely, with a Windows fallback
tesseract_path = shutil.which("tesseract")
if tesseract_path:
    pytesseract.pytesseract.tesseract_cmd = tesseract_path
else:
    # Common Windows fallback
    pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

# Fixed to the project folder so the app works no matter where it is started from.
DB_CSV_PATH = str(PROJECT_DIR / "songs_full_info.csv")
M3U_TEMPLATE_PATH = str(PROJECT_DIR / "m3u_info.m3u")
OUTPUT_DIR = str(PROJECT_DIR / "output")

DEFAULT_MINUTES = "28-31"   # the X:29 ritual, with a little slack

def get_full_library() -> list:
    global _library_cache, _library_songs
    if _library_cache:
        return _library_cache
    with _library_lock:
        # Double-checked locking: re-check after acquiring lock
        if _library_cache:
            return _library_cache
        if not os.path.exists(DB_CSV_PATH):
            return []
        temp, songs = [], {}
        with open(DB_CSV_PATH, "r", encoding="utf-8") as f:
            reader = csv.reader(f)
            next(reader, None)  # Skip header
            for row in reader:
                if len(row) >= 3:
                    title = row[1].strip()
                    artist = row[2].strip()
                    combined = f"{artist} - {title}" if artist else title
                    if combined:
                        temp.append(combined)
                        songs.setdefault(combined, matcher.make_song(combined, artist, title))
        _library_songs = list(songs.values())
        _library_cache = temp
        print(f"[Library] Successfully loaded {len(_library_cache)} songs into memory.")
        if _library_cache:
            print(f"[Library] Sample (First 3): {', '.join(_library_cache[:3])}")
        else:
            print(f"[Library] WARNING: Library is empty! Please import an M3U file.")
    return _library_cache

def build_library_from_m3u(m3u_file_path: str):
    """
    Generate the database CSV and template M3U entirely from a user-provided M3U.
    Ensures backward compatibility with the 14-column songs_full_info.csv format
    so future analytics pivots still parse correctly.
    """
    if not os.path.exists(m3u_file_path):
        raise FileNotFoundError(f"Provided M3U file not found: {m3u_file_path}")

    # Read everything before touching existing files, so a bad file can't wipe the library.
    entries = matcher.read_m3u(m3u_file_path)
    if not entries:
        raise ValueError("No songs found in that M3U file. Your existing library was not changed.")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    is_template = os.path.abspath(m3u_file_path) == os.path.abspath(M3U_TEMPLATE_PATH)
    for existing in ([DB_CSV_PATH] if is_template else [DB_CSV_PATH, M3U_TEMPLATE_PATH]):
        if os.path.exists(existing):
            # Dated names: a second import must not overwrite the backup of the original.
            root, ext = os.path.splitext(existing)
            backup = f"{root}.{stamp}{ext}.bak"
            shutil.copy2(existing, backup)
            print(f"[Library] Backed up {os.path.basename(existing)} to {os.path.basename(backup)}")
    if not is_template:
        shutil.copy2(m3u_file_path, M3U_TEMPLATE_PATH)

    # Standard 14 columns from original Musicolet export
    headers = [
        "System Path (ID)", "Title", "Artist", "Album", "Genre", 
        "Year", "Duration (ms)", "Date Added", "Total Plays", 
        "Last Played Time", "Week Plays", "Month Plays", 
        "Year Plays", "Phone Path"
    ]
    
    songs = []
    for name, path, extinf in entries:
        artist, title = name.split(" - ", 1) if " - " in name else ("", name)
        # Duration is the first token: "#EXTINF:180,Title" or "#EXTINF:-1 tvg-id=...,Title"
        token = (extinf.split(",", 1)[0].replace("#EXTINF:", "").split() or ["0"])[0]
        try:
            float(token)
        except ValueError:
            token = "0"
        # Same 14 columns as `headers`; an M3U only knows title, artist, duration and path.
        songs.append(["", title, artist, "", "", "0", token, "0", "0", "0", "0", "0", "0", path])

    # Write the CSV
    with open(DB_CSV_PATH, "w", encoding="utf-8", newline='') as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(songs)
        
    print(f"[Library] Successfully rebuilt CSV from M3U with {len(songs)} rows.")
    
    # Force reload cache
    global _library_cache
    with _library_lock:
        _library_cache = []
    get_full_library()

MONTH_ORDER = ["January", "February", "March", "April", "May", "June",
               "July", "August", "September", "October", "November", "December"]

# === FILE PARSING ===
def extract_time_from_filename(filename):
    """
    Extracts time from Android screenshot format: Screenshot_YYYYMMDD-HHMMSS.png
    """
    match = re.search(r'Screenshot_\d{8}-(\d{2})(\d{2})(\d{2})', filename)
    if match:
        h, m, s = match.groups()
        return f"{h}:{m}:{s}"
    return None

def extract_date_from_filename(filename):
    """
    Extracts date (YYYY, MM, DD) from Android screenshot format: Screenshot_YYYYMMDD-HHMMSS.png
    """
    match = re.search(r'Screenshot_(\d{4})(\d{2})(\d{2})-\d{6}', filename)
    if match:
        y, m, d = match.groups()
        return int(y), int(m), int(d)
    return None

def scan_folder_for_timeframes(root_folder, minutes: str = DEFAULT_MINUTES, stats: dict = None):
    """
    Groups screenshots into Year -> Month -> Week -> files.
    minutes: minutes of the hour to keep, e.g. "28-31" or "0,29"; "" or "all" keeps every screenshot.
    stats: pass a dict to receive how many images were found, kept and left out, and why.
    """
    minutes = (minutes or "").strip().lower()
    try:
        wanted = None if minutes in ("", "all") else matcher.parse_minutes(minutes)
    except ValueError:
        raise ValueError(f"Can't read minutes '{minutes}'. Use e.g. 29, 28-31 or all.")
    stats = {} if stats is None else stats
    stats.update(images=0, kept=0, outside_minutes=0, no_timestamp=0, dated_by_file=0, truncated=False)
    tree = {}
    MAX_FILES_SCANNED = 150_000
    total_scanned = 0

    for dirpath, _, filenames in os.walk(root_folder):
        total_scanned += len(filenames)
        if total_scanned > MAX_FILES_SCANNED:
            print(f"[Scanner] WARNING: Exceeded {MAX_FILES_SCANNED} files. Stopping scan.")
            stats["truncated"] = True
            break

        for f in filenames:
            if Path(f).suffix.lower() not in matcher.IMAGE_TYPES:
                continue
            stats["images"] += 1
            absolute_path = os.path.join(dirpath, f)
            date_obj, source = matcher.capture_time(Path(absolute_path))
            if source != "filename":
                # The file's own date is good enough to group by, but its minute means nothing.
                if wanted is not None:
                    stats["no_timestamp"] += 1
                    continue
                stats["dated_by_file"] += 1
            if wanted is not None and date_obj.minute not in wanted:
                stats["outside_minutes"] += 1
                continue
            stats["kept"] += 1

            year = date_obj.year
            iso_year, iso_week, _ = date_obj.isocalendar()
            month_name = MONTH_ORDER[date_obj.month - 1]
            # F11: Disambiguate ISO weeks crossing year boundaries
            week_name = f"Week {iso_week}" + (f" (ISO {iso_year})" if iso_year != year else "")

            tree.setdefault(year, {}).setdefault(month_name, {}).setdefault(week_name, []).append({
                "filepath": absolute_path,
                "filename": f,
                "capture_time": date_obj.strftime("%H:%M:%S"),
                "date_object": date_obj.strftime("%Y-%m-%d")
            })

    # F14: Sort: years ascending, months in calendar order, weeks ascending
    sorted_tree = {}
    for year in sorted(tree.keys()):
        sorted_tree[year] = {}
        # Sort months according to MONTH_ORDER
        sorted_months = sorted(tree[year].keys(), key=lambda m: MONTH_ORDER.index(m) if m in MONTH_ORDER else 99)
        for month in sorted_months:
            sorted_tree[year][month] = {}
            # Sort weeks by the numeric week number inside the label
            sorted_weeks = sorted(tree[year][month].keys(), 
                                 key=lambda w: int(re.search(r'\d+', w).group()) if re.search(r'\d+', w) else 0)
            for week in sorted_weeks:
                # Sort files within each week chronologically by filename
                sorted_tree[year][month][week] = sorted(
                    tree[year][month][week],
                    key=lambda f: (f['date_object'], f['capture_time'], f['filename'])
                )

    print(f"[Scanner] Hierarchy complete.")
    return sorted_tree

# === OCR CLEANER ===
def clean_ocr_string(s: str) -> str:
    """Clean OCR noise while preserving short artist names (IU, BTS, RM, DJ, etc.)"""
    # Strip known OCR garbage tokens (2-char combos that are never valid music tokens)
    s = re.sub(r'(?i)\b(ld|dl|hl|iq|jq|pl|ul|bl|hd|md|rd|id)\b', '', s)
    # Strip standalone digits (track numbers, timestamps)
    s = re.sub(r'\b\d{1,2}\b', '', s)
    # Strip repeated dots (ellipsis OCR noise)
    s = re.sub(r'\.\.+', '', s)
    # Collapse whitespace
    s = re.sub(r'\s{2,}', ' ', s).strip(' -_.,')
    # Title-case with apostrophe fix (str.title() breaks "don't" -> "Don'T")
    s = re.sub(r"[A-Za-z]+('[A-Za-z]+)?", lambda m: m.group(0).capitalize(), s)
    return s.strip()

def extract_song_info(ocr_text: str, anchor_keyword: str = "musicolet"):
    """
    Extracts the relevant text block below the provided anchor keyword from the OCR output.
    Returns a single concatenated string containing all potential song/artist tokens
    to be fed into the robust rapidfuzz token_set_ratio matcher.
    """
    lines = [l.strip() for l in ocr_text.splitlines() if l.strip()]
    anchor_lower = anchor_keyword.lower()
    
    for i, line in enumerate(lines):
        line_lower = line.lower()
        if anchor_lower in line_lower or fuzz.partial_ratio(anchor_lower, line_lower) >= 58:
            # We found the anchor! Song info is typically BELOW the anchor.
            window = lines[i+1:i+6]
            
            clean = []
            for w in window:
                # F12: Keep ASCII music chars AND Unicode letters (CJK, Hangul, etc.), plus smart quotes
                w = re.sub(r"[^\w&'’.,?!()\- ]", "", w, flags=re.UNICODE)
                # Remove standalone digit-only tokens (track numbers)
                w = re.sub(r'^\d+$', '', w.strip())
                if w:
                    clean.append(w)
                    
            if not clean:
                return None
            
            # Since our entire library is now pre-loaded in memory, we no longer need 
            # to rely on brittle regex logic (like Title Case or ALL CAPS) to guess 
            # which line is the Artist and which is the Title.
            # We simply grab the top 3 relevant lines (typically Title, Artist, Album)
            # and join them. `rapidfuzz.token_set_ratio` does not care about word order 
            # or extra noise words, so it will perfectly intersect the tokens against the DB.
            target_lines = clean[:3]
            result = " ".join(target_lines)
            
            # Remove known OCR UI artifact headers
            result = re.sub(r'\b(Ld|Dl|Hd|Id|Rd|Md|ld|dl|hd|id)\b\s*-?\s*', '', result, flags=re.IGNORECASE)
            result = result.strip(" -")
            
            return result
    return None

# === MAIN PROCESSING PIPELINE ===
def check_languages(lang: str):
    """Fail clearly up front instead of returning thousands of unread screenshots."""
    if not re.fullmatch(r"\w+(\+\w+)*", lang):
        raise ValueError("Languages look like eng or eng+jpn.")
    missing = set(lang.split("+")) - set(pytesseract.get_languages(config=""))
    if missing:
        raise ValueError(f"Tesseract language data not installed: {', '.join(sorted(missing))}")


def process_screenshot(filepath, anchor_keyword, mode, custom, lang):
    """One result card, or None when there is no sign of music. Errors become cards too."""
    captured, _ = matcher.capture_time(Path(filepath))
    entry = {
        "filepath": filepath, "filename": os.path.basename(filepath),
        "capture_time": captured.strftime("%H:%M:%S"), "date_object": captured.strftime("%Y-%m-%d"),
        "extracted_text": "", "best_match": None, "score": 0,
        "status": "review", "reason": "", "candidates": [],
    }
    try:
        with Image.open(filepath) as img:
            gray = crop_image(img, mode, custom)
        bw = binarize(gray)
        big = matcher.enhance(gray)
        first = lang.split("+")[0]
        attempts = [lambda: matcher.ocr(bw, first), lambda: matcher.ocr(big, first)]
        if lang != first:
            attempts.append(lambda: matcher.ocr(big, lang))
        status, reason, lines, ranked = matcher.best_reading(attempts, _library_songs, anchor_keyword)
    except Exception as exc:
        entry["reason"] = f"Could not read this screenshot: {exc}"
        return entry
    if status == "no_match":
        return None
    entry.update(
        status=status, reason=reason,
        # For a match, show the text it was based on, wherever that was on the screen.
        extracted_text=" ".join(lines[ranked[0]["line"]:ranked[0]["line"] + 2]) if status == "matched"
        else extract_song_info("\n".join(lines), anchor_keyword) or " ".join(lines[:3]),
        score=round(ranked[0]["total"], 1) if ranked else 0,
        best_match=ranked[0]["song"] if status == "matched" else None,
        candidates=[c["song"] for c in matcher.suggestions(ranked, 3)] if status == "review" else [])
    return entry


def process_groups(groups_dict: dict, anchor_keyword: str = "Musicolet", crop_mode: str = "default",
                   custom_crop=None, lang: str = "eng"):
    """
    Groups: { 'Year_Month_Week': [filepaths] } -> { group: [result cards] }
    best_match is only set when both title and artist fit. Everything else is returned
    with status "review" and suggestions, so a guess never reaches a playlist by itself.
    """
    if not get_full_library():
        raise ValueError("Your library is empty. Import an M3U of your music library first.")
    check_languages(lang)
    print(f"\n[Pipeline] Player: '{anchor_keyword}' | Library: {len(_library_songs)} songs | Area: {crop_mode}")

    all_results = {}
    with ThreadPoolExecutor(max_workers=max(1, (os.cpu_count() or 2) - 1)) as pool:
        for group_name, file_paths in groups_dict.items():
            present = [p for p in file_paths if os.path.exists(p)]
            if len(present) < len(file_paths):
                print(f"[Pipeline] Warning: {len(file_paths) - len(present)} selected files no longer exist.")
            cards = [c for c in pool.map(
                lambda p: process_screenshot(p, anchor_keyword, crop_mode, custom_crop, lang), present) if c]
            cards.sort(key=lambda c: (c["date_object"], c["capture_time"], c["filename"]))
            all_results[group_name] = cards
            sure = sum(c["status"] == "matched" for c in cards)
            print(f"[Pipeline] {group_name}: {len(present)} read, {sure} matched, "
                  f"{len(cards) - sure} need checking, {len(present) - len(cards)} without music.")
    return all_results

# === M3U GENERATION ===
def get_m3u_mapping():
    """Reads the template M3U to map 'Artist - Title' -> 'Filepath' using correct notation."""
    mapping = {}
    if not os.path.exists(M3U_TEMPLATE_PATH):
        return mapping
        
    for name, path, extinf in matcher.read_m3u(M3U_TEMPLATE_PATH):
        mapping[name] = (extinf, path)
    return mapping

def generate_m3u_groups(grouped_matches, output_dir: str = None):

    """
    Accepts a dictionary: {"Group Name": ["Match 1", "Match 2"]}
    Generates multiple M3U files in the output directory.
    Returns a list of created files.
    """
    target_dir = output_dir if output_dir else OUTPUT_DIR
    mapping = get_m3u_mapping()
    os.makedirs(target_dir, exist_ok=True)
    output_paths = []

    
    for group_name, matches in grouped_matches.items():
        if not matches:
            continue
            
        # Clean group name for Windows filesystem
        safe_name = re.sub(r'[^a-zA-Z0-9_\- ]', '_', group_name)
        out_path = os.path.join(target_dir, f"{safe_name}.m3u")

        
        content = ["#EXTM3U\n"]
        
        # F16: Add case-insensitive lookup and unresolved summary
        unresolved = []
        for match in matches:
            if match in mapping:
                extinf, path = mapping[match]
                content.append(f"{extinf}\n")
                content.append(f"{path}\n")
            else:
                # Try case-insensitive lookup
                match_lower = match.lower()
                fallback = next((v for k, v in mapping.items() if k.lower() == match_lower), None)
                if fallback:
                    extinf, path = fallback
                    content.append(f"{extinf}\n")
                    content.append(f"{path}\n")
                else:
                    unresolved.append(match)
                    content.append(f"# UNRESOLVED (not in m3u template): {match}\n")

        if unresolved:
            print(f"[Export] WARNING: {len(unresolved)} songs not found in M3U template for group '{group_name}':")
            for u in unresolved:
                print(f"  - {u}")
        
        with open(out_path, "w", encoding="utf-8") as out:
            out.writelines(content)
        
        output_paths.append(os.path.abspath(out_path))
        print(f"[Export] Created M3U: {out_path}")
    
    return output_paths

def main():
    parser = argparse.ArgumentParser(description="X:29 Pipeline CLI")
    parser.add_argument("--input", type=str, help="Path to the screenshots folder")
    parser.add_argument("--library", type=str, help="M3U of your music library; imported before processing")
    parser.add_argument("--output", type=str, default=OUTPUT_DIR, help="Folder for the playlists")
    parser.add_argument("--anchor", type=str, default="Musicolet", help="Name of the music player shown in the screenshots")
    parser.add_argument("--minutes", type=str, default=DEFAULT_MINUTES,
                        help=f"Minutes of the hour to keep, or 'all' (default: {DEFAULT_MINUTES})")
    parser.add_argument("--region", type=str, help="Area to read as left,top,right,bottom in percent, e.g. 0,10,100,35")
    parser.add_argument("--full-image", action="store_true", help="Read the full screenshot")
    parser.add_argument("--lang", type=str, default="eng", help="Tesseract languages, e.g. eng+jpn")
    parser.add_argument("--no-ui", action="store_true", help="Run without the web UI")
    args = parser.parse_args()

    if args.no_ui and args.input:
        if not os.path.isdir(args.input):
            sys.exit(f"[CLI] Not a folder: {args.input}")
        mode, custom = ("full", None) if args.full_image else ("default", None)
        try:
            if args.region:
                mode, custom = "percent", [float(v) for v in args.region.split(",")]
                get_crop_box(1000, 1000, mode, custom)
            if args.library:
                build_library_from_m3u(args.library)
            stats = {}
            tree = scan_folder_for_timeframes(args.input, args.minutes, stats)
            print(f"[CLI] {stats['images']} images: {stats['kept']} to process, "
                  f"{stats['outside_minutes']} outside minutes {args.minutes}, "
                  f"{stats['no_timestamp']} without a time in their name.")
            groups = {f"{year}_{month}_{week}": [s["filepath"] for s in shots]
                      for year, months in tree.items() for month, weeks in months.items()
                      for week, shots in weeks.items()}
            if not groups:
                print("[CLI] Nothing to process. Use --minutes all to include every screenshot.")
                return
            results = process_groups(groups, args.anchor, mode, custom, args.lang)
        except (ValueError, OSError) as exc:
            sys.exit(f"[CLI] {exc}")

        matches = {g: [c["best_match"] for c in cards if c["best_match"]] for g, cards in results.items()}
        for path in generate_m3u_groups(matches, output_dir=args.output):
            print(f"[CLI] Playlist: {path}")
        unsure = [c for cards in results.values() for c in cards if not c["best_match"]]
        if unsure:
            print(f"[CLI] {len(unsure)} left out because the song wasn't certain. Check them in the web UI:")
            for c in unsure:
                print(f"  {c['filename']}  {c['reason']}")
    else:
        print("Please run 'python app.py' to start the Web UI, or use '--no-ui --input <path>' for CLI mode.")


if __name__ == "__main__":
    main()
