"""Tests for clip-finder. Run from the repo folder:  python3 -m unittest discover -s tests -v

Most tests check the sums (captions, crops, theme guess, file checks). The last one makes a tiny
test video with ffmpeg and builds a real clip from it; it's skipped if ffmpeg or Chrome is missing.
"""
import json, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import clip_finder as cf

THEMES = {"stone": {"suits": ["osrs", "runescape", "elden ring"]},
          "neon": {"suits": ["gta", "gta 6", "grand theft auto"]},
          "blocks": {"suits": ["minecraft", "smp"]},
          "plain": {"suits": []}}
LAYOUT = {"face": [0.7, 0.0, 0.3, 0.3], "game": [0.0, 0.0, 0.7, 0.7]}


def words(*texts, start=0.0, step=0.3):
    return [[round(start + i * step, 2), round(start + i * step + 0.25, 2), t] for i, t in enumerate(texts)]


class ThemeGuess(unittest.TestCase):
    def test_title_picks_the_theme(self):
        self.assertEqual(cf.guess_theme("Insane GTA 6 police chase", "", THEMES)[0], "neon")
        self.assertEqual(cf.guess_theme("my first week on the SMP", "", THEMES)[0], "blocks")
        self.assertEqual(cf.guess_theme("I have some bad news... #osrs", "", THEMES)[0], "stone")

    def test_nothing_matching_falls_back_to_plain(self):
        name, why = cf.guess_theme("cooking pasta with my nan", "", THEMES)
        self.assertEqual(name, "plain")
        self.assertIn("no game", why)

    def test_whole_words_only(self):
        self.assertEqual(cf.guess_theme("the megta show", "", THEMES)[0], "plain")

    def test_game_field_beats_a_passing_mention(self):
        text = "reacting to runescape and elden ring memes"
        self.assertEqual(cf.guess_theme(text, "Grand Theft Auto V", THEMES)[0], "neon")

    def test_the_real_themes_load(self):
        themes = cf.load_themes()
        for name in ("stone", "neon", "blocks", "plain"):
            self.assertIn(name, themes)
        self.assertEqual(cf.guess_theme("minecraft hardcore day 100", "", themes)[0], "blocks")


class Words(unittest.TestCase):
    def test_parse_whisper_words(self):
        data = {"transcription": [
            {"text": " Hello", "offsets": {"from": 500, "to": 800}, "tokens": [{"text": " Hello", "t_dtw": 65}]},
            {"text": "[BLANK_AUDIO]", "offsets": {"from": 800, "to": 900}, "tokens": []},
            {"text": " there.", "offsets": {"from": 900, "to": 1300}, "tokens": [{"text": " there", "t_dtw": 100}]}]}
        got = cf.parse_words(data)
        self.assertEqual([w[2] for w in got], ["Hello", "there."])
        self.assertAlmostEqual(got[0][0], 0.65 - cf.LAG, places=2)
        self.assertLessEqual(got[0][1], got[1][0])

    def test_lines_break_on_full_stops_and_pauses(self):
        ws = words("One", "two.", "Three") + words("four", start=5.0)
        lines = cf.lines_from(ws)
        self.assertEqual([l["text"] for l in lines], ["One two.", "Three", "four"])

    def test_swear_words_are_starred(self):
        self.assertEqual(cf.show_word("fucking"), "f******")
        self.assertEqual(cf.show_word("Shit!"), "S***!")
        self.assertEqual(cf.show_word("fucking", mask=False), "fucking")
        self.assertEqual(cf.show_word("shitake,"), "shitake")

    def test_punctuation_is_tidied(self):
        self.assertEqual(cf.show_word("damage,"), "damage")
        self.assertEqual(cf.show_word("right?"), "right?")
        self.assertEqual(cf.show_word("..."), "")


class Captions(unittest.TestCase):
    def test_the_timeline_covers_the_whole_clip(self):
        ws = words("most", "of", "the", "damage", "is", "done", "by", "me", start=10.0)
        states = cf.caption_states(ws, 10.0, 14.0)
        self.assertAlmostEqual(sum(d for d, _ in states), 4.0, places=2)

    def test_captions_stay_short(self):
        ws = words("one", "two", "three", "four", "five", "six", "extraordinarily", "long", "words", "here")
        for _, what in cf.caption_states(ws, 0.0, 5.0):
            if what:
                texts, on = what
                self.assertLessEqual(len(texts), cf.MAX_WORDS)
                self.assertTrue(len(" ".join(texts)) <= cf.MAX_CHARS or len(texts) == 1)
                self.assertTrue(0 <= on < len(texts))

    def test_each_word_gets_its_turn(self):
        ws = words("a", "b", "c")
        lit = [what[0][what[1]] for _, what in cf.caption_states(ws, 0.0, 3.0) if what]
        self.assertEqual(lit, ["a", "b", "c"])

    def test_a_pause_clears_the_caption(self):
        ws = words("before") + words("after", start=3.0)
        states = cf.caption_states(ws, 0.0, 5.0)
        kinds = [bool(what) for _, what in states]
        self.assertEqual(kinds, [True, False, True, False])

    def test_a_full_stop_starts_a_new_caption(self):
        ws = words("Done.", "Next", "one")
        shown = [what[0] for _, what in cf.caption_states(ws, 0.0, 3.0) if what]
        self.assertEqual(shown[0], ["Done."[:-1]])
        self.assertEqual(shown[-1], ["Next", "one"])

    def test_words_outside_the_clip_are_left_out(self):
        ws = words("early", start=1.0) + words("inside", start=11.0) + words("late", start=30.0)
        shown = {t for _, what in cf.caption_states(ws, 10.0, 20.0) if what for t in what[0]}
        self.assertEqual(shown, {"inside"})

    def test_rows_are_escaped(self):
        self.assertIn("&lt;b&gt;", cf.row_html(["<b>", "ok"], 1))
        self.assertIn('<span class="on">ok</span>', cf.row_html(["<b>", "ok"], 1))


class Crops(unittest.TestCase):
    def test_fits_the_window_shape_inside_the_bounds(self):
        x, y, w, h = cf.fit_rect(992 / 1140, [0.0, 0.0, 0.675, 0.667], [0.35, 0.33], 1280, 720)
        self.assertAlmostEqual(w / h, 992 / 1140, delta=0.01)
        self.assertGreaterEqual(x, 0)
        self.assertLessEqual(x + w, 0.675 * 1280 + 1)
        self.assertLessEqual(y + h, 0.667 * 720 + 1)
        self.assertEqual((w % 2, h % 2), (0, 0))

    def test_focus_is_kept_inside_the_bounds(self):
        x, _, w, _ = cf.fit_rect(0.87, [0.0, 0.0, 0.6, 1.0], [0.99, 0.5], 1920, 1080)
        self.assertLessEqual(x + w, 0.6 * 1920 + 1)

    def test_full_layout_stays_in_the_frame(self):
        for box, shape in ((cf.FULL["face"], 992 / 600), (cf.FULL["game"], 992 / 1140)):
            x, y, w, h = cf.fit_rect(shape, box, cf.FULL["focus"], 1920, 1080)
            self.assertTrue(x >= 0 and y >= 0 and x + w <= 1920 and y + h <= 1080)

    def test_layout_mistakes_are_named(self):
        self.assertEqual(cf.check_layout(LAYOUT), [])
        self.assertTrue(cf.check_layout({"face": [0.8, 0, 0.5, 0.3], "game": [0, 0, 1, 1]}))
        self.assertTrue(cf.check_layout({"face": [0, 0, 1, 1]}))
        self.assertTrue(cf.check_layout(dict(LAYOUT, focus=[2, 2])))


class Scenes(unittest.TestCase):
    def test_one_scene_by_default(self):
        self.assertEqual(cf.clip_segments({"start": 10.0, "end": 30.0}, LAYOUT), [(0.0, 20.0, LAYOUT)])

    def test_a_scene_change_splits_the_clip(self):
        clip = {"start": 10.0, "end": 30.0, "layout": "full", "scenes": [{"at": 16.0, "layout": "default"}]}
        segs = cf.clip_segments(clip, LAYOUT)
        self.assertEqual([(s, e) for s, e, _ in segs], [(0.0, 6.0), (6.0, 20.0)])
        self.assertEqual(segs[0][2], cf.FULL)
        self.assertEqual(segs[1][2], LAYOUT)

    def test_focus_moves_the_crop(self):
        segs = cf.clip_segments({"start": 0.0, "end": 5.0, "focus": [0.2, 0.2]}, LAYOUT)
        self.assertEqual(segs[0][2]["focus"], [0.2, 0.2])


class LoudMoments(unittest.TestCase):
    def test_a_shout_stands_out(self):
        levels = [-30.0] * 200
        levels[100:104] = [-12.0] * 4
        found = cf.loud_moments(levels, win=0.5)
        self.assertEqual(len(found), 1)
        self.assertAlmostEqual(found[0]["start"], 50.0)
        self.assertGreater(found[0]["over"], 10)

    def test_steady_talking_has_none(self):
        self.assertEqual(cf.loud_moments([-30.0, -29.0] * 100), [])

    def test_silence_is_ignored(self):
        self.assertEqual(cf.loud_moments([-90.0] * 50), [])


class Checks(unittest.TestCase):
    def data(self, **more):
        d = {"handle": "someone", "platform": "twitch", "layout": LAYOUT,
             "clips": [{"start": 10, "end": 40, "title": "A good one"}]}
        d.update(more)
        return d

    def test_a_good_file_passes(self):
        clips, errors, warnings = cf.check(self.data(), 600, [], THEMES)
        self.assertEqual((len(clips), errors, warnings), (1, [], []))

    def test_mistakes_stop_the_build(self):
        for bad in ({"clips": [{"start": 40, "end": 10}]}, {"clips": [{"start": 10, "end": 9999}]},
                    {"theme": "nope"}, {"platform": "myspace"}, {"handle": ""}, {"layout": {"face": [0, 0, 1, 1]}},
                    {"clips": [{"start": 1, "end": 30, "scenes": [{"layout": "full"}]}]},
                    {"clips": [{"start": 1, "end": 30, "layout": "sideways"}]}):
            _, errors, _ = cf.check(self.data(**bad), 600, [], THEMES)
            self.assertTrue(errors, bad)

    def test_no_plaque_needs_no_handle(self):
        _, errors, _ = cf.check(self.data(handle="", plaque=False), 600, [], THEMES)
        self.assertEqual(errors, [])

    def test_short_long_and_overlapping_are_warnings(self):
        d = self.data(clips=[{"start": 0, "end": 5}, {"start": 3, "end": 200}])
        clips, errors, warnings = cf.check(d, 600, [], THEMES)
        self.assertEqual((len(clips), errors), (2, []))
        self.assertEqual(len(warnings), 3)

    def test_the_blocklist_refuses_a_clip(self):
        ws = words("this", "has", "a", "badword", "in", "it", start=12.0)
        _, errors, _ = cf.check(self.data(), 600, ws, THEMES, blocklist=["badword"])
        self.assertTrue(errors)
        _, errors, _ = cf.check(self.data(), 600, ws, THEMES, blocklist=["otherword"])
        self.assertEqual(errors, [])

    def test_names(self):
        self.assertEqual(cf.slug("That wasn't me!"), "that-wasnt-me")
        self.assertEqual(cf.slug("???"), "clip")
        self.assertEqual(cf.plaque_parts("youtube", "someone")["handle"], "@someone")
        self.assertEqual(cf.plaque_parts("twitch", "someone")["prefix"], "twitch.tv/")
        self.assertIn("<path", cf.plaque_parts("kick", "someone")["badge"])


def chrome():
    try:
        return cf.find_chrome()
    except SystemExit:
        return None


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe") and chrome(), "needs ffmpeg and Chrome")
class EndToEnd(unittest.TestCase):
    def test_builds_a_real_clip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            video = tmp / "tiny.mp4"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=5",
                            "-f", "lavfi", "-i", "sine=f=440:d=5", "-c:v", "libx264", "-preset", "ultrafast",
                            "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(video)], check=True)
            (tmp / "tiny-words.json").write_text(json.dumps(
                {"words": words("this", "is", "a", "test", "clip", "okay?", start=1.2, step=0.4)}))
            clips = tmp / "tiny-clips.json"
            clips.write_text(json.dumps({
                "video": str(video), "platform": "twitch", "handle": "tester", "theme": "stone", "layout": LAYOUT,
                "clips": [{"start": 1.0, "end": 4.0, "title": "Tiny test",
                           "scenes": [{"at": 2.5, "layout": "full"}]}]}))
            r = subprocess.run([sys.executable, str(Path(cf.__file__)), "build", str(clips)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            out = tmp / "tiny-clips" / "01-tiny-test.mp4"
            self.assertTrue(out.exists())
            self.assertTrue((tmp / "tiny-clips" / "clips.md").exists())
            info = cf.probe(out)
            self.assertEqual((info["w"], info["h"]), (cf.W, cf.H))
            self.assertTrue(info["has_audio"])
            self.assertAlmostEqual(info["duration"], 3.0, delta=0.2)
            self.assertTrue(video.exists())


if __name__ == "__main__":
    unittest.main()
