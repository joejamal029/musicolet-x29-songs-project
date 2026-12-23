"""Tests for the web app and its command line. Run: python -m unittest discover tests  (needs httpx)"""
import csv
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fastapi.testclient import TestClient  # noqa: E402

import app as webapp  # noqa: E402
import matcher  # noqa: E402
import pipeline  # noqa: E402

LIBRARY = """#EXTM3U
#EXTINF:1,Vaundy - Mabataki
m/mabataki.mp3
#EXTINF:1,Dua Lipa - Love Again
m/love again.mp3
#EXTINF:1,John Newman - Love Me Again
m/love me again.mp3
#EXTINF:1,Twenty One Pilots - House of Gold
m/house.mp3
#EXTINF:1,Weezer - Weezer
m/weezer.mp3
#EXTINF:1,Weezer - Island in the Sun
m/island.mp3
#EXTINF:1,Vaundy - mabataki
m/duplicate.mp3
#EXTINF:1,Sato - 3%
m/3.mp3
#EXTINF:1,Messages
m/messages.mp3
"""


def font(size):
    for name in ("arial.ttf", "DejaVuSans.ttf", "Arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size)


def shot(path, lines, width=720):
    img = Image.new("RGB", (width, width * 2), "white")
    for i, line in enumerate(lines):
        ImageDraw.Draw(img).text((width // 15, width * 0.28 + i * width * 0.1), line, font=font(width // 21), fill="black")
    img.save(path)


class AppTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.shots = self.dir / "shots"
        self.shots.mkdir()
        # Never touch the real library while testing.
        for name, value in (("DB_CSV_PATH", "songs_full_info.csv"), ("M3U_TEMPLATE_PATH", "m3u_info.m3u"),
                            ("OUTPUT_DIR", "output")):
            self.addCleanup(setattr, pipeline, name, getattr(pipeline, name))
            setattr(pipeline, name, str(self.dir / value))
        self.addCleanup(setattr, pipeline, "_library_cache", [])
        pipeline._library_cache = []
        (self.dir / "lib.m3u").write_text(LIBRARY, encoding="utf-8")
        self.web = TestClient(webapp.app, base_url="http://localhost:8080")

    def post(self, url, code=200, **body):
        answer = self.web.post(url, json=body)
        self.assertEqual(answer.status_code, code, answer.text)
        return answer.json()

    def test_scan_match_export(self):
        pipeline.build_library_from_m3u(str(self.dir / "lib.m3u"))
        shot(self.shots / "Screenshot_20260105-142930.png", ["Musicolet", "Mabataki", "Vaundy"])
        shot(self.shots / "Screenshot_20260106-092900.png", ["Musicolet", "Unowned Tune", "Dua Lipa"], 1080)
        shot(self.shots / "Screenshot_20260106-101200.png", ["Musicolet", "Love Again", "Dua Lipa"])
        shot(self.shots / "holiday.png", ["Hello"])

        scan = self.post("/api/scan_folder", input_folder=str(self.shots))
        self.assertEqual({k: scan["stats"][k] for k in ("images", "kept", "outside_minutes", "no_timestamp")},
                         {"images": 4, "kept": 2, "outside_minutes": 1, "no_timestamp": 1})
        everything = self.post("/api/scan_folder", input_folder=str(self.shots), minutes="all")
        self.assertEqual(everything["stats"]["kept"], 4)
        self.post("/api/scan_folder", 400, input_folder=str(self.shots), minutes="banana")

        files = [f["filepath"] for months in scan["tree"].values() for weeks in months.values()
                 for week in weeks.values() for f in week]
        sure, unsure = self.post("/api/run_pipeline", groups={"2026": files})["results"]["2026"]
        self.assertEqual((sure["status"], sure["best_match"], sure["date_object"]),
                         ("matched", "Vaundy - Mabataki", "2026-01-05"))
        # A song that isn't owned must never be filled in automatically.
        self.assertEqual((unsure["status"], unsure["best_match"]), ("review", None))

        out = self.post("/api/generate_m3u", grouped_matches={"2026": [sure["best_match"]]})["output_paths"]
        self.assertEqual(Path(out[0]).read_text(encoding="utf-8"),
                         "#EXTM3U\n#EXTINF:1,Vaundy - Mabataki\nm/mabataki.mp3\n")
        marked = self.post("/api/run_pipeline", groups={"g": files[:1]}, crop_mode="percent", custom_crop=[0, 10, 100, 40])
        self.assertEqual(marked["results"]["g"][0]["best_match"], "Vaundy - Mabataki")
        preview = {"path": files[0], "processed": True, "crop_mode": "percent", "l": 0, "t": 10, "r": 100, "b": 40.5}
        self.assertEqual(self.web.get("/api/image", params=preview).headers["content-type"], "image/png")

    def test_empty_library_is_an_error(self):
        self.assertIn("library is empty", self.post("/api/run_pipeline", 400, groups={"g": ["x.png"]})["detail"])

    def test_import_is_safe(self):
        with open(pipeline.DB_CSV_PATH, "w", encoding="utf-8", newline="") as f:
            csv.writer(f).writerows([["id", "Title", "Artist"], ["1", "Original", "Rich Data"]])
        original = Path(pipeline.DB_CSV_PATH).read_bytes()
        (self.dir / "empty.m3u").write_text("#EXTM3U\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            pipeline.build_library_from_m3u(str(self.dir / "empty.m3u"))
        self.assertEqual(Path(pipeline.DB_CSV_PATH).read_bytes(), original)
        for _ in range(2):
            pipeline.build_library_from_m3u(str(self.dir / "lib.m3u"))
        self.assertIn(original, [p.read_bytes() for p in self.dir.glob("songs_full_info.*.csv.bak")])

    def test_crop_scales_and_validates(self):
        self.assertEqual(pipeline.get_crop_box(720, 1612), (0, 174, 720, 528))  # unchanged for 720p
        self.assertEqual(pipeline.get_crop_box(1080, 2400), (0, 261, 1080, 792))
        self.assertEqual(pipeline.get_crop_box(1000, 2000, "percent", [0, 10, 100, 40]), (0, 200, 1000, 800))
        self.assertIsNone(pipeline.get_crop_box(720, 1612, "full"))
        with self.assertRaises(ValueError):
            pipeline.get_crop_box(720, 1612, "custom", [0, 5000, 720, 6000])

    def test_only_local_and_safe_paths(self):
        self.assertEqual(self.web.get("/", headers={"host": "evil.example"}).status_code, 400)
        for page in ("/", "/static/script.js", "/static/area.js", "/static/style.css"):
            self.assertEqual(self.web.get(page).status_code, 200)
        self.assertEqual(self.web.get("/api/image", params={"path": str(self.dir / "lib.m3u")}).status_code, 400)
        self.post("/api/import_m3u", 400, m3u_path=str(self.dir / "lib.m3u"))
        self.assertIn('host="127.0.0.1"', (ROOT / "app.py").read_text(encoding="utf-8"))

    def test_matching_real_card_text(self):
        songs = [matcher.make_song(f"{a} - {t}", a, t) for a, t in (
            ("Vaundy", "Mabataki"), ("Vaundy", "mabataki"), ("Queen", "Bohemian Rhapsody"), ("Sato", "3%"),
            ("John Newman", "Love Me Again"), ("Weezer", "Weezer"))]

        def match(*lines):
            ranked = matcher.rank(lines, songs)
            status, _ = matcher.judge(ranked, matcher.saw_player("Musicolet", lines), True)
            return ranked[0]["song"] if status == "matched" else status

        self.assertEqual(match("Musicolet", "@ Mabataki |q II pl", "Vaundy"), "Vaundy - Mabataki")
        self.assertEqual(match("Musicolet", "(i) Bohemian Rha... |q I, pl", "Queen"), "Queen - Bohemian Rhapsody")
        self.assertEqual(match("Musicolet", "Love Again", "John Newman"), "review")
        self.assertEqual(match("Musicolet", "Island in the Sun", "Weezer"), "review")
        self.assertEqual(match("29 3", "Sat, Jan 31"), "no_match")

    def test_command_line(self):
        copy = self.dir / "copy"  # the CLI writes next to pipeline.py, so run a copy
        copy.mkdir()
        for name in ("pipeline.py", "matcher.py"):
            shutil.copy(ROOT / name, copy)
        shot(self.shots / "Screenshot_20260106-101200.png", ["Musicolet", "Love Again", "Dua Lipa"])
        done = subprocess.run([sys.executable, str(copy / "pipeline.py"), "--no-ui", "--input", str(self.shots),
                               "--library", str(self.dir / "lib.m3u"), "--minutes", "all", "--output", str(self.dir / "out")],
                              cwd=self.dir, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        text = next((self.dir / "out").glob("*.m3u")).read_text(encoding="utf-8")
        self.assertIn("m/love again.mp3", text)


if __name__ == "__main__":
    unittest.main()
