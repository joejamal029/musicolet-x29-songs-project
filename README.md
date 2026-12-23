# X:29 Companion

**X:29 Companion** is a locally-hosted OCR pipeline and web application that turns timestamped Android screenshots into perfectly formatted M3U playlists.

## The Story Behind "X:29"

The number **29** has followed me through life in ways that stopped feeling like coincidence a long time ago. My national ID ends in 29. I entered high school ranked 29th—and left ranked 29th. Six years ago, when I first got a phone, I noticed I kept catching the clock at **X:29**—12:29, 17:29, 03:29—at random, unplanned moments throughout the day.

I decided to lean into it. Every time I saw X:29, I'd take a screenshot—a random snapshot of that exact moment of my existence. What was on-screen, what I was doing, what was playing.

In late 2023, I intentionally focused this ritual on **music**. Whatever was playing on my phone at X:29, I'd capture it in a playlist. No curation, no choosing favorites—just whatever happened to be on at that exact moment. Over three months, I compiled a raw, unfiltered musical diary. A document of my listening life at the mercy of a clock.

The result was ~20,000 screenshots spanning years of this ritual, with roughly 60% containing active music playback. I envisioned a way to automate the extraction of those songs into playlists. I didn't know how at the time, but I knew it was possible. **X:29 Companion** is that vision realized.

## ✨ Key Features

- **Automated Timeframe Scanning**: Recursively scans screenshot folders and groups images by Year → Month → ISO Week. Keeps minutes 28–31 of each hour by default (the X:29 ritual); set it to `all` for everything. It always tells you how many images were left out and why.
- **Advanced OCR Engine**: 
  - Dynamically extracts artist and title from Android notification-area text using a configurable player keyword anchor.
  - Features **Dark Mode Binarization**—automatically detects and inverts dark-background images for high OCR accuracy regardless of OS theme.
  - Robust text handling: supports ALL-CAPS artists, short names (IU, BTS, 10cm), title-casing with apostrophes, and international Unicode characters (CJK, Hangul, accented Latin).
- **Universal Player Support**: Not limited to any single music player. Type any player name (Spotify, Poweramp, Musicolet) and the engine adapts. Defaults to Musicolet.
- **Careful Matching**: Fills in a song only when both its title and artist fit the text on the player card, allowing for cut-off titles, lost spaces and misread playback buttons. Anything less certain is marked **Needs checking**, with suggestions when there are good ones.
- **Area Marker**: Drag a box over one of your own screenshots to choose and measure the area to read.
- **Visual Validation UI**: A modern, glassmorphism-styled web interface for reviewing OCR "vision previews", verifying match confidence scores, manually correcting matches, and removing false positives.
- **Confidence Score Sorting**: Instantly sort results by lowest confidence to surface weak matches for correction, or revert to chronological order—without losing any manual edits.
- **Bulk M3U Export**: Generates `.m3u` playlists grouped by capture timeframe, using the paths from your library file. Warns you about screenshots without a song before exporting.
- **Headless CLI Mode**: Process thousands of images from the terminal.

## 🖥️ UI Showcase

<table width="100%">
  <tr>
    <td width="50%" align="center">
      <b>Home Page & Folder Scanner</b><br/>
      <img src="docs/screenshots/X-29%20Homepage.png" alt="Home Page" width="100%"/>
    </td>
    <td width="50%" align="center">
      <b>OCR & Binarization Processing</b><br/>
      <img src="docs/screenshots/X-29%20Backend%20Processing.png" alt="Backend Processing" width="100%"/>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <b>Visual Verification UI & Match Cards</b><br/>
      <img src="docs/screenshots/X-29%20Frontend%20Result.png" alt="Frontend Result" width="100%"/>
    </td>
    <td width="50%" align="center">
      <b>Interactive Search & Match Correction</b><br/>
      <img src="docs/screenshots/X-29%20Option%20to%20Correct%20Wrong%20Results%20by%20Search.png" alt="Option to Correct" width="100%"/>
    </td>
  </tr>
</table>

## 🛠️ Technology Stack

- **Backend**: Python 3.10+, FastAPI, Uvicorn
- **Image Processing & OCR**: Pillow (PIL), PyTesseract (`--oem 1 --psm 6`)
- **Text Matching**: RapidFuzz
- **Frontend**: Vanilla JavaScript, HTML5, CSS3 (Custom Glass-Morphism Design System)

## 📋 Prerequisites

1. **Python 3.10+**
2. **Tesseract OCR Engine**:
   - Must be installed on your system.
   - For Windows, download from [UB-Mannheim](https://github.com/UB-Mannheim/tesseract/wiki).
   - The pipeline auto-detects Tesseract via `PATH`. If not found, it falls back to the standard Windows install location.

## 🚀 Installation & Setup

1. **Clone or download the repository.**
2. **Install Python dependencies**:
   ```bash
   pip install -r requirements.txt
   ```
3. **Prepare your Library**:
   You need an M3U backup of your music library. Export one from your music player app and place the `.m3u` file in the project root folder.
4. **Start the Web Server**:
   ```bash
   python app.py
   ```
5. **Access the UI**: Open `http://localhost:8080` in your browser.

## 🎮 Usage Guide

### Phase 1: Initial Library Setup
1. **Export from Phone**: In your music player app, export a full backup M3U playlist of your entire library and place that file in the project root.
2. **Start the Web Server**: `python app.py`
3. **Import to Pipeline**: At `http://localhost:8080`, select your `.m3u` file from the dropdown and click **Import M3U**. The previous library is kept as a dated `.bak` file in the project folder.

### Phase 2: Processing Screenshots

#### Choosing the area to read
**Crop Mode** sets which part of each screenshot is read:

| Mode | Use it when |
|---|---|
| **Default** | The player is in the notification shade. The area scales with the screenshot's width. |
| **1080p / 1440p** | You want the older fixed areas for those screens. |
| **Scan Full Image** | The player can be anywhere on the screen. Slower. |
| **Custom Dimensions** | You know the exact pixels: Left, Top, Right, Bottom. |
| **My Marked Area** | You marked it yourself. Stored in percent, so it also fits other screen sizes. |

To mark an area, click **Mark area**, open one of your screenshots and drag a box around the player's name, the song and the artist. The measurements update as you drag. **Use this area** applies it to the app; **Copy** gives you the matching `--region` option for the command line. The screenshot stays in your browser.

#### Processing Steps
1. Set **Minutes of the hour**: `28-31` (default), a single minute such as `29`, a list such as `0,29`, or `all`.
2. Set **Text language** if your songs use other scripts, for example `eng+jpn`. Each language needs its Tesseract data installed.
3. Enter the full path to your screenshots folder and click **Scan Folder**. The line below shows what was found and what was left out.
4. Select years, months or weeks, then click **Process Selected**.
5. Go through the cards marked **Needs checking**: click a suggestion, search your library, leave the song empty, or remove the card.
6. Click **Export to M3U**. Playlists go to the `output/` folder. An existing playlist with the same name is replaced.

If your library file uses relative paths, copy the playlists to the same folder on your phone as that file.

#### Screenshot names
The date and time are read from the file name, for example `Screenshot_20260105-142930.png` or `Screenshot_2026-01-05-14-29-30.png`. Images without them are included only when minutes is set to `all`, and are grouped by the file's own date, which may be the day it was copied.

### CLI Mode (Headless)
```bash
# First run: import your library, then process
python pipeline.py --no-ui --library "my_library.m3u" --input "path/to/Screenshots"

# Every screenshot, another player, a marked area
python pipeline.py --no-ui --minutes all --anchor "Poweramp" --region 0,10,100,35 --input "path/to/Screenshots"
```
Only confident matches are exported; the rest are listed so you can check them in the web app. `python pipeline.py --help` shows every option.

## 🎯 Accuracy and limits
On two samples of 120 real screenshots from one phone (Infinix Hot 20, Musicolet), about 30% were matched, 10% needed checking and 60% showed no match. Comparing matches with the text read from the card turned up one wrong match in the first sample, since fixed, and none in the second. Other phones and players may do better or worse.

- A song that isn't in your library can't be matched. If you own a different version of it, that version may be chosen.
- "No match" can also mean the text couldn't be read.
- Songs without an artist in the library always need checking.

## 🔐 Security & Constraints
- **This computer only**: The app listens on `127.0.0.1` and answers only to `localhost`, so other devices on your network can't reach it.
- **Your images stay local**: Screenshots are read on your computer. The page loads its font from Google Fonts; nothing else is requested from the internet.
- **File access**: `/api/image` only opens image files, and imports must be in the project folder.
- **XSS Protection**: Text from screenshots and playlists is escaped before it is shown.

---
*Built to bring order to spontaneous musical discoveries.*
