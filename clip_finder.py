#!/usr/bin/env python3
"""clip-finder: turn a long gaming video into vertical clips with a themed frame and captions.

The script measures and builds; Claude (or you) picks the moments in between:

  python3 clip_finder.py fetch URL [--out DIR]
      Optional. Downloads a video (up to 1080p) and its details with yt-dlp.

  python3 clip_finder.py listen VIDEO [--out DIR] [--title TEXT] [--game TEXT] [--model PATH]
      Writes <name>-listen.json (what's said line by line, the loud moments, a theme guess)
      and <name>-words.json (word-by-word times, used for the captions).

  python3 clip_finder.py frame VIDEO --at SECONDS [--at ...] [--grid] [--out DIR]
      Saves stills. --grid adds a numbered grid, for working out where the facecam and game are.

  python3 clip_finder.py preview VIDEO --creator NAME [--at SECONDS] [--theme NAME] [--out DIR]
      One still of the finished layout, to check the crops before building.

  (Claude reads the listen file and writes <name>-clips.json. See SKILL.md for the rules.)

  python3 clip_finder.py sheet CLIPS.json [--out DIR] [--only N]
      One picture per clip: eight stills with their times, plus where the picture cuts sharply.
      For checking each clip looks right, and spotting a stream that changes scene mid-clip.

  python3 clip_finder.py build CLIPS.json [--out DIR] [--theme NAME] [--only N]
      Checks the file, then renders every clip to 1080 x 1920 with the frame, the plaque and
      the captions, and writes clips.md, a list of what was made.

  python3 clip_finder.py themes
      Lists the themes and the games each one suits.

The source video is only read: it's never changed, moved or deleted, and nothing is overwritten.
Everything runs on your own computer with ffmpeg, whisper.cpp and Chrome.
"""
import argparse, html, json, math, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
THEMES = HERE / "themes"

# The frame (pixels). These match themes/base.css: change both or neither.
W, H = 1080, 1920
FACE = (44, 44, 992, 600)        # x, y, width, height of the facecam window
GAME = (44, 736, 992, 1140)      # and of the gameplay window
ROW_H = 300                      # each caption is drawn in a strip this tall
ROW_PAD = 40                     # and sits this far down its strip
ROWS_PER_SHEET = 40              # captions are drawn in sheets of this many
CAP_FIT = 940                    # a caption wider than this gets a smaller font

# Captions
MAX_CHARS = 18                   # letters on screen at once
MAX_WORDS = 4
GAP = 0.6                        # a pause this long starts a new caption
HOLD = 0.35                      # a caption stays this long after its last word
LAG = 0.15                       # whisper's word times run about this late
MASK = {"fuck", "fucks", "fucked", "fucking", "fucker", "motherfucker", "motherfucking", "shit", "shits",
        "shitty", "bullshit", "bitch", "bitches", "cunt", "cunts", "asshole", "arsehole", "dick", "dickhead",
        "pussy", "wanker", "twat", "bastard"}

# Clips (seconds). Outside these the build still runs, with a warning.
SHORT, LONG = 12.0, 75.0

# Loud moments
LOUD_WIN = 0.5                   # loudness is measured in windows this long
LOUD_OVER = 6.0                  # a moment is loud when it's this many dB over the usual level
LOUD_PER_HOUR = 40               # the list is capped at this many per hour of video

PLATFORMS = {
    "twitch": {"prefix": "twitch.tv/", "brand": "#9146FF", "glyph": "#FFFFFF", "at": False},
    "kick": {"prefix": "kick.com/", "brand": "#53FC18", "glyph": "#000000", "at": False},
    "youtube": {"prefix": "youtube.com/", "brand": "#FF0000", "glyph": "#FFFFFF", "at": True},
    "link": {"prefix": "", "brand": "#444444", "glyph": "#FFFFFF", "at": False},
}
CHROMES = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
           "/Applications/Chromium.app/Contents/MacOS/Chromium",
           "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
           "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
           "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "brave-browser", "microsoft-edge"]
SAMPLE = ["captions", "look", "like", "this"]


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def need(*tools):
    for tool in tools:
        if not shutil.which(tool):
            sys.exit(f"clip-finder needs {tool}. See README.md for how to get it.")


def find_model(arg):
    if arg:
        return Path(arg).expanduser()
    if os.environ.get("CLIP_FINDER_MODEL"):
        return Path(os.environ["CLIP_FINDER_MODEL"]).expanduser()
    found = sorted((HERE / "models").glob("ggml-*.bin"))
    if not found:
        sys.exit("No speech model found. Put a whisper.cpp model in models/, set CLIP_FINDER_MODEL, "
                 "or pass --model. See README.md.")
    return found[-1]


def find_chrome():
    env = os.environ.get("CLIP_FINDER_CHROME")
    for c in ([env] if env else []) + CHROMES:
        if Path(c).is_file():
            return c
        if shutil.which(c):
            return shutil.which(c)
    sys.exit("clip-finder draws the frame with Chrome (or Chromium, Brave or Edge) and couldn't find one. "
             "Install one, or set CLIP_FINDER_CHROME to its path.")


def probe(path):
    out = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    d = json.loads(out.stdout or "{}")
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in d.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not v:
        sys.exit(f"No video stream found in {Path(path).name}.")
    num, _, den = (v.get("avg_frame_rate") or "30/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 30.0
    return {"duration": float(d.get("format", {}).get("duration", 0) or 0), "w": int(v.get("width", 0)),
            "h": int(v.get("height", 0)), "fps": fps or 30.0, "has_audio": a is not None}


def free_name(path):
    if not path.exists():
        return path
    n = 2
    while True:
        p = path.with_name(f"{path.stem}-{n}{path.suffix}")
        if not p.exists():
            return p
        n += 1


def ts(t):
    m, s = divmod(max(t, 0), 60)
    return f"{int(m)}:{s:04.1f}"


def slug(text, fallback="clip"):
    s = re.sub(r"[^a-z0-9]+", "-", re.sub(r"['’]", "", str(text).lower())).strip("-")
    return s[:50].strip("-") or fallback


def out_dir_for(arg, default):
    d = Path(arg).expanduser() if arg else default
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------- themes ----------

def load_themes():
    """{name: settings} for every folder in themes/ that has a theme.css."""
    found = {}
    for css in sorted(THEMES.glob("*/theme.css")):
        info = {}
        js = css.with_name("theme.json")
        if js.exists():
            try:
                info = json.loads(js.read_text(encoding="utf-8"))
            except ValueError:
                sys.exit(f"themes/{css.parent.name}/theme.json isn't valid JSON.")
        found[css.parent.name] = info
    return found


def guess_theme(text, game, themes):
    """Pick the theme whose games turn up in the video's details. Returns (name, why).
    A match in the game field counts three times; nothing matching means the plain theme."""
    text, game = (text or "").lower(), (game or "").lower()
    best, best_score, best_hits = None, 0, []
    for name in sorted(themes):
        hits, score = [], 0
        for kw in themes[name].get("suits", []):
            pat = r"(?<![a-z0-9])" + re.escape(kw.lower()) + r"(?![a-z0-9])"
            in_game, in_text = re.search(pat, game), re.search(pat, text)
            if in_game or in_text:
                hits.append(kw)
                score += 3 if in_game else 1
        if score > best_score:
            best, best_score, best_hits = name, score, hits
    if not best:
        fallback = "plain" if "plain" in themes else sorted(themes)[0]
        return fallback, "no game in the title or details matched a theme"
    return best, "matched " + ", ".join(f'"{h}"' for h in best_hits[:3])


# ---------- the video's details ----------

def read_meta(video, title=None, game=None):
    """Title, channel, platform and handle, from the .info.json yt-dlp leaves next to a download."""
    meta = {"title": title or video.stem, "game": game or "", "channel": "", "platform": "", "handle": "", "text": ""}
    info = {}
    side = video.with_suffix(".info.json")
    if side.exists():
        try:
            info = json.loads(side.read_text(encoding="utf-8", errors="replace"))
        except ValueError:
            info = {}
    if info:
        meta["title"] = title or info.get("title") or meta["title"]
        meta["game"] = game or info.get("game") or ""
        meta["channel"] = info.get("channel") or info.get("uploader") or ""
        url = (info.get("webpage_url") or "").lower()
        uid = str(info.get("uploader_id") or info.get("channel_id") or "")
        if "twitch.tv" in url:
            meta["platform"], meta["handle"] = "twitch", uid or meta["channel"]
        elif "kick.com" in url:
            meta["platform"], meta["handle"] = "kick", uid or meta["channel"]
        elif "youtube.com" in url or "youtu.be" in url:
            meta["platform"] = "youtube"
            meta["handle"] = uid if uid.startswith("@") else meta["channel"].replace(" ", "")
    chapters = " ".join(c.get("title", "") for c in info.get("chapters") or [])
    meta["text"] = " ".join(str(x) for x in [meta["title"], meta["game"], " ".join(info.get("categories") or []),
                                             " ".join(info.get("tags") or []), chapters,
                                             (info.get("description") or "")[:600]])
    return meta


# ---------- listening: words, lines, loud moments ----------

def dtw_preset(model):
    """whisper.cpp's accurate word timing (DTW) needs to know which model family it's using."""
    m = re.search(r"(tiny|base|small|medium|large-v[123](?:-turbo)?)(\.en)?", model.name)
    return m.group(0).replace("-", ".") if m else None


def parse_words(data):
    """whisper.cpp's word-by-word JSON to [[start, end, word]] in seconds."""
    raw = []
    for seg in data.get("transcription", []):
        t = seg.get("text", "").strip()
        if not t or re.fullmatch(r"\[.*\]|\(.*\)", t):     # [BLANK_AUDIO], (music) and so on
            continue
        o = seg.get("offsets", {})
        start = o.get("from", 0) / 1000
        dtw = [k.get("t_dtw", -1) for k in seg.get("tokens", [])
               if not k.get("text", "").startswith("[") and re.search(r"\w", k.get("text", ""))]
        if dtw and dtw[0] >= 0:
            start = dtw[0] / 100 - LAG
        raw.append([start, t])
    words, prev = [], -1.0
    for i, (s, t) in enumerate(raw):
        s = max(s, prev + 0.03, 0.0)
        nxt = raw[i + 1][0] if i + 1 < len(raw) else s + 1.0
        said = 0.2 + 0.07 * len(t)                         # roughly how long the word takes to say
        e = max(min(nxt, s + said), s + 0.05)
        words.append([round(s, 2), round(e, 2), t])
        prev = s
    return words


def transcribe(video, model):
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "a.wav"
        r = run(["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-i", str(video), "-vn", "-ar", "16000",
                 "-ac", "1", "-c:a", "pcm_s16le", str(wav)])
        if r.returncode:
            sys.exit("Couldn't read the sound from that video.")
        base = Path(tmp) / "t"
        preset = dtw_preset(model)
        extra = ["-nfa", "-dtw", preset] if preset else []      # DTW doesn't work with flash attention
        r = run(["whisper-cli", "-m", str(model), "-l", "en", "-ml", "1", "-sow", "-ojf", *extra,
                 "-of", str(base), "-f", str(wav)])
        js = base.with_suffix(".json")
        if r.returncode or not js.exists():
            sys.exit("Transcription failed:\n" + r.stderr[-800:])
        return parse_words(json.loads(js.read_text(errors="replace")))


def lines_from(words):
    """Words to readable lines: a new line after a full stop, a long pause, or 18 words."""
    lines, cur = [], []
    for i, (s, e, t) in enumerate(words):
        cur.append((s, e, t))
        nxt = words[i + 1][0] if i + 1 < len(words) else None
        if re.search(r"[.?!][\"')]*$", t) or len(cur) >= 18 or nxt is None or nxt - e > 0.9:
            lines.append({"start": cur[0][0], "end": cur[-1][1], "text": " ".join(w[2] for w in cur)})
            cur = []
    return lines


def loudness(video):
    """How loud the video is, one number (dB) for every LOUD_WIN seconds."""
    n = int(16000 * LOUD_WIN)
    r = run(["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-i", str(video), "-vn",
             "-af", f"aformat=channel_layouts=mono,aresample=16000,asetnsamples=n={n},astats=metadata=1:reset=1,"
                    "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-",
             "-f", "null", "-"])
    levels = []
    for v in re.findall(r"RMS_level=(\S+)", r.stdout):
        try:
            levels.append(max(float(v), -90.0))
        except ValueError:
            levels.append(-90.0)
    return levels


def loud_moments(levels, win=LOUD_WIN):
    """The stretches that stand out from the usual level: shouts, laughs, sudden reactions.
    Returns [{start, end, over}] in time order, 'over' being dB above the usual level."""
    heard = sorted(v for v in levels if v > -70)
    if len(heard) < 10:
        return []
    usual = heard[len(heard) // 2]
    line = max(usual + LOUD_OVER, heard[int(len(heard) * 0.95)])
    runs = []
    for i, v in enumerate(levels):
        if v < line:
            continue
        t = i * win
        if runs and t - runs[-1]["end"] <= 1.5:
            runs[-1]["end"] = t + win
            runs[-1]["peak"] = max(runs[-1]["peak"], v)
        else:
            runs.append({"start": t, "end": t + win, "peak": v})
    cap = max(10, math.ceil(len(levels) * win / 3600 * LOUD_PER_HOUR))
    keep = sorted(sorted(runs, key=lambda r: -r["peak"])[:cap], key=lambda r: r["start"])
    return [{"start": round(r["start"], 1), "end": round(r["end"], 1), "over": round(r["peak"] - usual, 1)}
            for r in keep]


# ---------- layout: where the facecam and the game are ----------

def check_layout(layout):
    """Returns a list of what's wrong with a layout ({face, game, focus} as fractions of the frame)."""
    bad = []
    if not isinstance(layout, dict):
        return ["the layout must be an object with face and game"]
    for key in ("face", "game"):
        r = layout.get(key)
        if not (isinstance(r, list) and len(r) == 4 and all(isinstance(n, (int, float)) for n in r)):
            bad.append(f"{key} must be four numbers: x, y, width, height, each from 0 to 1")
            continue
        x, y, w, h = r
        if min(x, y) < 0 or w <= 0 or h <= 0 or x + w > 1.001 or y + h > 1.001:
            bad.append(f"{key} runs outside the frame (numbers are fractions, 0 to 1)")
    f = layout.get("focus")
    if f is not None and not (isinstance(f, list) and len(f) == 2 and all(0 <= n <= 1 for n in f)):
        bad.append("focus must be two numbers, x and y, each from 0 to 1")
    return bad


def fit_rect(aspect, bounds, centre, sw, sh):
    """The biggest box of the given shape (width / height) that fits inside 'bounds', as near to
    'centre' as it can sit. bounds and centre are fractions of the frame; the answer is pixels."""
    bx, by, bw, bh = bounds[0] * sw, bounds[1] * sh, bounds[2] * sw, bounds[3] * sh
    if bw / bh > aspect:
        h, w = bh, bh * aspect
    else:
        w, h = bw, bw / aspect
    cx = centre[0] * sw if centre else bx + bw / 2
    cy = centre[1] * sh if centre else by + bh / 2
    x = min(max(cx - w / 2, bx), bx + bw - w)
    y = min(max(cy - h / 2, by), by + bh - h)
    w, h = max(2, int(w) // 2 * 2), max(2, int(h) // 2 * 2)
    x, y = min(max(0, int(round(x))), sw - w), min(max(0, int(round(y))), sh - h)
    return x, y, w, h


# For moments when the whole screen is one thing (a full-screen camera, a browser, another video):
# the top window shows the whole picture, the bottom one zooms in on its middle (or on 'focus').
FULL = {"face": [0, 0, 1, 1], "game": [0, 0, 1, 1], "focus": [0.5, 0.5]}


def resolve_layout(spec, default):
    """A layout given as "full", "default" (or nothing), or its own {face, game, focus}."""
    if spec in (None, "default"):
        return default
    if spec == "full":
        return FULL
    return spec


def clip_segments(clip, default):
    """[(from, to, layout)] in seconds from the clip's start: one piece per scene."""
    def with_focus(layout, focus):
        return dict(layout, focus=focus) if focus else layout
    marks = [(clip["start"], with_focus(resolve_layout(clip.get("layout"), default), clip.get("focus")))]
    for sc in sorted(clip.get("scenes") or [], key=lambda x: float(x["at"])):
        layout = with_focus(resolve_layout(sc.get("layout"), default), sc.get("focus"))
        at = min(max(float(sc["at"]), clip["start"]), clip["end"])
        if at <= clip["start"] + 0.01:
            marks[0] = (clip["start"], layout)
        else:
            marks.append((at, layout))
    out = []
    for i, (at, layout) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else clip["end"]
        if end - at > 0.01:
            out.append((round(at - clip["start"], 3), round(end - clip["start"], 3), layout))
    return out


def creator_file(name):
    return HERE / "creators" / f"{slug(name, 'creator')}.json"


def load_creator(name):
    f = creator_file(name)
    if not f.exists():
        return {}
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        sys.exit(f"{f} isn't valid JSON.")


# ---------- captions ----------

def show_word(text, mask=True):
    """A word as it appears in a caption: no trailing commas or full stops, swear words starred."""
    t = text.strip().strip("\"“”").rstrip(",.;:")
    if not re.search(r"\w", t):
        return ""
    core = re.sub(r"[^\w']", "", t.lower())
    if mask and core in MASK:
        m = re.search(r"\w", t)
        tail = re.search(r"[?!]+$", t)
        t = t[: m.start() + 1] + "*" * (len(core) - 1) + (tail.group(0) if tail else "")
    return t


def caption_states(words, t0, t1, mask=True, max_chars=MAX_CHARS, max_words=MAX_WORDS):
    """What the caption shows and when, for the clip from t0 to t1.
    Returns [(seconds, None or (words, index of the word being said))] covering the whole clip."""
    said = []
    for s, e, t in words:
        if s < t0 - 0.05 or s >= t1:
            continue
        shown = show_word(t, mask)
        if shown:
            end = re.search(r"([.?!,;:])[\"')]*$", t.strip())
            said.append((max(s - t0, 0.0), min(e, t1) - t0, shown, bool(end), bool(end and end.group(1) in ".?!")))
    phrases, cur = [], []
    for w in said:
        if cur:
            length = len(" ".join(x[2] for x in cur)) + 1 + len(w[2])
            ended = cur[-1][4] or (cur[-1][3] and len(cur) >= 2)      # a full stop, or a comma after two words
            if length > max_chars or len(cur) >= max_words or w[0] - cur[-1][1] > GAP or ended:
                phrases.append(cur)
                cur = []
        cur.append(w)
    if cur:
        phrases.append(cur)
    out, clock, total = [], 0.0, t1 - t0

    def add(until, what):
        nonlocal clock
        until = min(until, total)
        if until - clock >= 0.03:
            out.append((round(until - clock, 3), what))
            clock = until

    for p, phrase in enumerate(phrases):
        texts = [w[2] for w in phrase]
        nxt = phrases[p + 1][0][0] if p + 1 < len(phrases) else total
        add(phrase[0][0], None)
        for i, w in enumerate(phrase):
            until = phrase[i + 1][0] if i + 1 < len(phrase) else min(max(w[1], w[0] + 0.15) + HOLD, nxt)
            add(until, (texts, i))
    add(total, None)
    return out


def row_html(texts, on):
    parts = [f'<span class="on">{html.escape(t)}</span>' if i == on else html.escape(t) for i, t in enumerate(texts)]
    return f'<div class="row"><div class="cap">{" ".join(parts)}</div></div>'


# ---------- drawing: Chrome takes pictures of themes/base.html ----------

def badge_svg(platform):
    f = HERE / "platforms" / f"{platform}.svg"
    m = re.search(r'<path[^>]*\sd="([^"]+)"', f.read_text(encoding="utf-8")) if f.exists() else None
    return f'<svg viewBox="0 0 24 24"><path d="{m.group(1)}"/></svg>' if m else ""


def plaque_parts(platform, handle):
    p = PLATFORMS.get(platform, PLATFORMS["link"])
    handle = str(handle or "").strip().lstrip("/")
    if p["at"] and handle and not handle.startswith("@"):
        handle = "@" + handle
    return {"brand": p["brand"], "glyph": p["glyph"], "prefix": html.escape(p["prefix"]),
            "handle": html.escape(handle), "badge": badge_svg(platform if platform in PLATFORMS else "link")}


def page(theme, layer, plaque, rows=""):
    fill = {"base_css": (THEMES / "base.css").as_uri(), "theme_css": (THEMES / theme / "theme.css").as_uri(),
            "theme": theme, "layer": layer, "classes": "" if plaque else "no-plaque", "rows": rows,
            "cap_fit": str(CAP_FIT), "brand": "#444", "glyph": "#fff", "prefix": "", "handle": "", "badge": ""}
    fill.update(plaque or {})
    text = (THEMES / "base.html").read_text(encoding="utf-8")
    return re.sub(r"\{\{(\w+)\}\}", lambda m: fill.get(m.group(1), ""), text)


def shot(chrome, page_html, png, width, height):
    """Chrome, with no window, takes a see-through picture of the page."""
    src = png.with_suffix(".html")
    src.write_text(page_html, encoding="utf-8")
    r = run([chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--default-background-color=00000000",
             "--virtual-time-budget=4000", f"--window-size={width},{height}", f"--screenshot={png}", src.as_uri()])
    if not png.exists():
        sys.exit("Chrome couldn't draw the frame:\n" + (r.stderr or r.stdout)[-600:])
    return png


def draw_frame(chrome, theme, plaque, tmp):
    back = shot(chrome, page(theme, "back", plaque), tmp / "back.png", W, H)
    front = shot(chrome, page(theme, "front", plaque), tmp / "front.png", W, H)
    return back, front


def draw_captions(chrome, theme, states, tmp):
    """Draws every caption state and writes the list that tells ffmpeg when to show each.
    Returns the list's path, or None when there's nothing to show."""
    shown = [what for _, what in states if what]
    if not shown:
        return None
    blank = tmp / "blank.png"
    run(["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
         f"color=c=black@0.0:s={W}x{ROW_H},format=rgba", "-frames:v", "1", str(blank)])
    for n in range(0, len(shown), ROWS_PER_SHEET):
        chunk = shown[n:n + ROWS_PER_SHEET]
        sheet = shot(chrome, page(theme, "captions", None, "".join(row_html(t, on) for t, on in chunk)),
                     tmp / f"sheet{n:04d}.png", W, ROW_H * len(chunk))
        r = run(["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-i", str(sheet), "-vf",
                 f"untile=1x{len(chunk)}", "-start_number", str(n), str(tmp / "cap%04d.png")])
        if r.returncode:
            sys.exit("Couldn't cut up the captions:\n" + r.stderr[-600:])
    lines, k, last = ["ffconcat version 1.0"], 0, blank
    for dur, what in states:
        last = blank
        if what:
            last = tmp / f"cap{k:04d}.png"
            k += 1
        lines += [f"file '{last}'", f"duration {dur:.3f}"]
    lines.append(f"file '{last}'")                           # ffmpeg wants the last picture named twice
    out = tmp / "captions.txt"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def render(video, info, segments, back, front, captions, cap_top, start, dur, out, still=False):
    """One ffmpeg pass: texture, facecam, gameplay, the frame's front layer, then captions.
    'segments' is [(from, to, layout)]: usually one, more when the stream changes scene mid-clip."""
    fps = f"{min(info['fps'], 60.0):.5g}"
    layouts = []                                             # each different layout once, with its times
    for s, e, layout in segments:
        key = json.dumps(layout, sort_keys=True)
        hit = next((l for l in layouts if l[0] == key), None)
        if not hit:
            layouts.append(hit := (key, layout, []))
        hit[2].append((s, e if e < dur - 0.01 else 1e9))
    n = len(layouts)
    graph = [f"[0:v]fps={fps},split={2 * n}" + "".join(f"[a{i}][b{i}]" for i in range(n))]
    under = "[1:v]"
    for i, (_, layout, spans) in enumerate(layouts):
        fx, fy, fw, fh = fit_rect(FACE[2] / FACE[3], layout["face"], None, info["w"], info["h"])
        gx, gy, gw, gh = fit_rect(GAME[2] / GAME[3], layout["game"], layout.get("focus"), info["w"], info["h"])
        when = "" if n == 1 else ":enable='" + "+".join(f"gte(t,{s:.3f})*lt(t,{e:.3f})" for s, e in spans) + "'"
        graph += [f"[a{i}]crop={fw}:{fh}:{fx}:{fy},scale={FACE[2]}:{FACE[3]}:flags=lanczos,setsar=1[face{i}]",
                  f"[b{i}]crop={gw}:{gh}:{gx}:{gy},scale={GAME[2]}:{GAME[3]}:flags=lanczos,setsar=1[game{i}]",
                  f"{under}[face{i}]overlay={FACE[0]}:{FACE[1]}{':shortest=1' if i == 0 else ''}{when}[f{i}]",
                  f"[f{i}][game{i}]overlay={GAME[0]}:{GAME[1]}{when}[g{i}]"]
        under = f"[g{i}]"
    graph.append(f"{under}[2:v]overlay=0:0:format=auto[v3]")
    cmd = ["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(video),
           "-loop", "1", "-framerate", fps, "-i", str(back), "-i", str(front)]
    if captions:
        cmd += ["-f", "concat", "-safe", "0", "-i", str(captions)]
        graph += [f"[3:v]fps={fps}[cap]", f"[v3][cap]overlay=0:{cap_top - ROW_PAD}:format=auto,format=yuv420p[v]"]
    else:
        graph += ["[v3]format=yuv420p[v]"]
    cmd += ["-filter_complex", ";".join(graph), "-map", "[v]"]
    if still:
        cmd += ["-frames:v", "1", "-update", "1", str(out)]
    else:
        fade = max(dur - 0.06, 0)
        cmd += ["-map", "0:a?", "-af", f"loudnorm=I=-14:TP=-1.5:LRA=11,afade=t=in:d=0.03,afade=t=out:st={fade:.3f}:d=0.05",
                "-c:v", "libx264", "-preset", "fast", "-crf", "19", "-r", fps, "-c:a", "aac", "-b:a", "160k",
                "-ar", "48000", "-movflags", "+faststart", "-t", f"{dur:.3f}", str(out)]
    r = run(cmd)
    if r.returncode or not Path(out).exists():
        sys.exit(f"Couldn't render {Path(out).name}:\n" + r.stderr[-800:])
    return out


# ---------- checking what Claude (or you) picked ----------

def load_blocklist(arg=None):
    f = Path(arg).expanduser() if arg else HERE / "blocklist.txt"
    if not f.exists():
        return []
    return [l.strip().lower() for l in f.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]


def check(data, duration, words, themes, blocklist=()):
    """Returns (clips sorted by start, errors, warnings). Errors stop the build; warnings don't."""
    errors, warnings, good = [], [], []
    rows = data.get("clips")
    if not isinstance(rows, list) or not rows:
        return [], ['No "clips" list in that file.'], []
    if data.get("theme") and data["theme"] not in themes:
        errors.append(f'no theme called "{data["theme"]}" (there\'s {", ".join(sorted(themes))})')
    if data.get("platform") and data["platform"] not in PLATFORMS:
        errors.append(f'platform must be one of {", ".join(PLATFORMS)}, not "{data["platform"]}"')
    if data.get("plaque", True) and not str(data.get("handle") or "").strip():
        errors.append('the plaque needs a "handle" (the creator\'s account name), or set "plaque": false')
    errors += [f"layout: {b}" for b in check_layout(data.get("layout"))]
    for n, r in enumerate(rows, 1):
        try:
            s, e = float(r.get("start")), float(r.get("end"))
        except (TypeError, ValueError, AttributeError):
            errors.append(f"clip {n}: start and end must be numbers of seconds")
            continue
        bad = []
        if e <= s:
            bad.append(f"ends ({e}) before it starts ({s})")
        if s < 0 or e > duration + 0.05:
            bad.append(f"runs outside the video (0 to {duration:.1f}s)")
        f = r.get("focus")
        if f is not None and not (isinstance(f, list) and len(f) == 2 and all(0 <= x <= 1 for x in f)):
            bad.append("focus must be two numbers from 0 to 1")
        for where, spec in [("layout", r.get("layout"))] + [(f"scene {k}", sc.get("layout") if isinstance(sc, dict) else 0)
                                                           for k, sc in enumerate(r.get("scenes") or [], 1)]:
            if spec == 0:
                bad.append(f'{where} must look like {{"at": seconds, "layout": "full"}}')
            elif isinstance(spec, dict):
                bad += [f"{where}: {b}" for b in check_layout(spec)]
            elif spec not in (None, "full", "default"):
                bad.append(f'{where}: layout must be "full", "default" or its own face and game')
        for k, sc in enumerate(r.get("scenes") or [], 1):
            if isinstance(sc, dict) and not isinstance(sc.get("at"), (int, float)):
                bad.append(f"scene {k} needs \"at\", the second in the video where it starts")
        if blocklist and not bad:
            said = " " + " ".join(re.sub(r"[^\w']", "", w[2].lower()) for w in words if s <= w[0] < e) + " "
            hits = [b for b in blocklist if f" {b} " in said]
            if hits:
                bad.append(f"contains {len(hits)} word(s) from your blocklist")
        if bad:
            errors.append(f"clip {n}: " + "; ".join(bad))
            continue
        good.append(dict(r, start=s, end=e, n=n, title=str(r.get("title") or f"clip {n}").strip()))
    good.sort(key=lambda r: r["start"])
    for i, r in enumerate(good):
        length, where = r["end"] - r["start"], f'clip {r["n"]} ({r["title"][:40]})'
        if length < SHORT:
            warnings.append(f"{where}: only {length:.0f}s long")
        if length > LONG:
            warnings.append(f"{where}: {length:.0f}s long, long for a short-form clip")
        if i and r["start"] < good[i - 1]["end"]:
            warnings.append(f"{where}: overlaps the one before")
    return good, errors, warnings


def write_list(out, video, theme, why, link, clips, files, warnings):
    lines = [f"# Clips from {video.name}", "", f"Theme: **{theme}** ({why})." + (f" Credit on every clip: {link}." if link else ""), ""]
    if warnings:
        lines += ["## Check these", ""] + [f"- {w}" for w in warnings] + [""]
    for r, f in zip(clips, files):
        lines += [f"## {r['n']}. {r['title']}", "",
                  f"- File: `{f.name}`",
                  f"- From the video: {ts(r['start'])} to {ts(r['end'])} ({r['end'] - r['start']:.0f}s)"]
        if r.get("why"):
            lines.append(f"- Why: {r['why']}")
        if r.get("caption"):
            lines.append(f"- Caption to post with: {r['caption']}")
        lines.append("")
    out.write_text("\n".join(lines), encoding="utf-8")


# ---------- the commands ----------

def cmd_fetch(a):
    need("yt-dlp", "ffmpeg")
    out = out_dir_for(a.out, Path.cwd())
    r = run(["yt-dlp", "--no-playlist", "--restrict-filenames", "--write-info-json", "-S", "res:1080,vcodec:h264",
             "--merge-output-format", "mp4", "-o", str(out / "%(title).60B-%(id)s.%(ext)s"),
             "--print", "after_move:filepath", a.url])
    path = (r.stdout.strip().splitlines() or [""])[-1]
    if r.returncode or not path or not Path(path).exists():
        sys.exit("Couldn't fetch that video:\n" + r.stderr[-800:])
    print(path)


def cmd_listen(a):
    need("ffmpeg", "ffprobe", "whisper-cli")
    video = Path(a.video).expanduser().resolve()
    if not video.exists():
        sys.exit(f"Can't find {video}")
    model = find_model(a.model)
    if not model.exists():
        sys.exit(f"Speech model not found: {model}")
    info = probe(video)
    if not info["has_audio"]:
        sys.exit("That video has no sound, so there's nothing to listen to.")
    out = out_dir_for(a.out, video.parent)
    print("Listening to the video. A long one takes a few minutes...", file=sys.stderr)
    words = transcribe(video, model)
    if not words:
        sys.exit("No speech heard in that video.")
    meta = read_meta(video, a.title, a.game)
    theme, why = guess_theme(meta["text"], meta["game"], load_themes())
    words_file = free_name(out / f"{video.stem}-words.json")
    words_file.write_text(json.dumps({"video": str(video), "words": words}, ensure_ascii=False), encoding="utf-8")
    listen_file = free_name(out / f"{video.stem}-listen.json")
    listen_file.write_text(json.dumps({
        "video": str(video), "duration": round(info["duration"], 2), "width": info["w"], "height": info["h"],
        "title": meta["title"], "channel": meta["channel"], "platform": meta["platform"], "handle": meta["handle"],
        "theme": theme, "theme_why": why, "words_file": str(words_file),
        "loud": loud_moments(loudness(video)), "lines": lines_from(words)}, indent=1, ensure_ascii=False), encoding="utf-8")
    print(listen_file)


def cmd_frame(a):
    need("ffmpeg", "ffprobe")
    video = Path(a.video).expanduser().resolve()
    info = probe(video)
    out = out_dir_for(a.out, video.parent)
    for t in a.at or [info["duration"] * 0.1]:
        jpg = free_name(out / f"{video.stem}-frame-{int(t)}s.jpg")
        r = run(["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
                 "-vf", "scale='min(1280,iw)':-2", "-q:v", "3", "-update", "1", str(jpg)])
        if r.returncode or not jpg.exists():
            sys.exit(f"Couldn't take a still at {t}s:\n" + r.stderr[-400:])
        if not a.grid:
            print(jpg)
            continue
        w = min(1280, info["w"])
        h = round(info["h"] * w / info["w"] / 2) * 2
        marks = "".join(
            f'<i style="left:{n * 10}%;top:0;width:2px;height:100%"></i><b style="left:{n * 10}%;top:0">{n / 10:.1f}</b>'
            f'<i style="top:{n * 10}%;left:0;height:2px;width:100%"></i><b style="top:{n * 10}%;left:0">{n / 10:.1f}</b>'
            for n in range(1, 10))
        doc = (f'<!doctype html><html><head><style>*{{margin:0}}body{{width:{w}px;height:{h}px;position:relative;'
               f'background:url("{jpg.as_uri()}") 0 0/100% 100%;overflow:hidden}}'
               'i{position:absolute;background:#ffe600;opacity:.75}b{position:absolute;font:700 15px Helvetica,Arial;'
               f'color:#000;background:#ffe600;padding:1px 4px}}</style></head><body>{marks}</body></html>')
        with tempfile.TemporaryDirectory() as tmp:
            png = shot(find_chrome(), doc, Path(tmp) / "grid.png", w, h)
            grid = free_name(out / f"{video.stem}-grid-{int(t)}s.png")
            shutil.copy(png, grid)
        print(grid)


def cmd_preview(a):
    need("ffmpeg", "ffprobe")
    video = Path(a.video).expanduser().resolve()
    info = probe(video)
    themes = load_themes()
    who = load_creator(a.creator)
    layout = {k: who.get(k) for k in ("face", "game", "focus")}
    bad = check_layout(layout)
    if bad:
        sys.exit(f"{creator_file(a.creator)}: " + "; ".join(bad))
    theme = a.theme or guess_theme(read_meta(video)["text"], "", themes)[0]
    if theme not in themes:
        sys.exit(f'No theme called "{theme}" (there\'s {", ".join(sorted(themes))}).')
    plaque = plaque_parts(a.platform or who.get("platform") or "link", a.handle or who.get("handle") or a.creator)
    out = out_dir_for(a.out, video.parent)
    at = a.at if a.at is not None else info["duration"] * 0.1
    with tempfile.TemporaryDirectory() as tmp:
        tmp, chrome = Path(tmp), find_chrome()
        back, front = draw_frame(chrome, theme, plaque, tmp)
        caps = draw_captions(chrome, theme, [(1.0, (SAMPLE, 0))], tmp)
        png = free_name(out / f"{video.stem}-preview-{theme}.png")
        render(video, info, [(0, 1.0, FULL if a.full else layout)], back, front, caps,
               themes[theme].get("caption_top", 790), at, 1.0, png, still=True)
    print(png)


def cmd_build(a):
    need("ffmpeg", "ffprobe")
    src = Path(a.clips).expanduser().resolve()
    try:
        data = json.loads(src.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        sys.exit(f"Couldn't read {src.name}: {e}")
    video = Path(str(data.get("video") or "")).expanduser()
    if not video.exists():
        sys.exit(f'Can\'t find the video named in that file: "{video}"')
    info, themes = probe(video), load_themes()
    who = load_creator(data["creator"]) if data.get("creator") else {}
    for k in ("platform", "handle"):
        data.setdefault(k, who.get(k))
    if not data.get("layout"):
        data["layout"] = {k: who.get(k) for k in ("face", "game", "focus")} if who else None
    if data.get("layout") is None:
        sys.exit('No layout. Add "layout" to the file, or "creator" with a saved creators/<name>.json. See SKILL.md.')
    if a.theme:
        data["theme"] = a.theme
    words = []
    wf = Path(str(data.get("words") or src.with_name(video.stem + "-words.json"))).expanduser()
    if wf.exists():
        words = json.loads(wf.read_text(encoding="utf-8")).get("words", [])
    clips, errors, warnings = check(data, info["duration"], words, themes, load_blocklist(a.blocklist))
    if errors:
        sys.exit("Fix these and build again:\n" + "\n".join(f"  - {e}" for e in errors))
    if not words:
        warnings.insert(0, f"no word times found ({wf.name}), so the clips have no captions")
    theme, why = data.get("theme"), "chosen by hand"
    if not theme:
        theme, why = guess_theme(read_meta(video)["text"], "", themes)
    plaque = plaque_parts(data.get("platform") or "link", data.get("handle")) if data.get("plaque", True) else None
    link = (PLATFORMS.get(data.get("platform") or "link", PLATFORMS["link"])["prefix"] + str(data.get("handle") or "")) if plaque else ""
    if a.only:
        clips = [c for c in clips if c["n"] in a.only]
        if not clips:
            sys.exit("--only didn't match any clip number.")
    out = Path(a.out).expanduser() if a.out else src.with_name(video.stem + "-clips")
    if not a.out and out.exists() and any(out.iterdir()):
        out = free_name(out)
    out.mkdir(parents=True, exist_ok=True)
    files, chrome = [], find_chrome()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        back, front = draw_frame(chrome, theme, plaque, tmp)
        for c in clips:
            work = tmp / f"c{c['n']}"
            work.mkdir()
            states = caption_states(words, c["start"], c["end"], mask=data.get("mask", True)) if words else []
            caps = draw_captions(chrome, theme, states, work)
            f = free_name(out / f"{c['n']:02d}-{slug(c['title'])}.mp4")
            print(f"Rendering {f.name} ({c['end'] - c['start']:.0f}s)...", file=sys.stderr)
            render(video, info, clip_segments(c, data["layout"]), back, front, caps,
                   themes[theme].get("caption_top", 790), c["start"], c["end"] - c["start"], f)
            files.append(f)
    listing = free_name(out / "clips.md")
    write_list(listing, video, theme, why, link, clips, files, warnings)
    for w in warnings:
        print(f"Check: {w}", file=sys.stderr)
    print(listing)


CUT = 0.2                        # how big a jump in the picture counts as a cut (0 to 1). Hints, not facts.


def find_cuts(video, start, length):
    """Seconds (in the video) where the picture changes sharply: usually a change of scene."""
    r = run(["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(video),
             "-an", "-vf", f"scale=320:-2,select='gt(scene,{CUT})',metadata=print:file=-", "-f", "null", "-"])
    cuts = []
    for t in re.findall(r"pts_time:([\d.]+)", r.stdout):
        t = round(start + float(t), 1)
        if not cuts or t - cuts[-1] > 0.5:
            cuts.append(t)
    return cuts


def cmd_sheet(a):
    need("ffmpeg", "ffprobe")
    src = Path(a.clips).expanduser().resolve()
    try:
        data = json.loads(src.read_text(encoding="utf-8"))
        video = Path(str(data.get("video") or "")).expanduser()
        rows = [(n, float(c["start"]), float(c["end"]), str(c.get("title") or f"clip {n}"))
                for n, c in enumerate(data["clips"], 1)]
    except (OSError, ValueError, KeyError, TypeError) as e:
        sys.exit(f"Couldn't read the clips in {src.name}: {e}")
    if not video.exists():
        sys.exit(f'Can\'t find the video named in that file: "{video}"')
    out, chrome = out_dir_for(a.out, src.parent), find_chrome()
    for n, start, end, title in rows:
        if a.only and n not in a.only:
            continue
        with tempfile.TemporaryDirectory() as tmp:
            tmp, cells = Path(tmp), ""
            for i in range(8):
                t = min(start + (end - start) * i / 7, end - 0.1)
                jpg = tmp / f"{i}.jpg"
                run(["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
                     "-vf", "scale=400:-2", "-q:v", "4", "-update", "1", str(jpg)])
                cells += f'<div><img src="{jpg.as_uri()}"><b>{t:.1f}s</b></div>'
            doc = ('<!doctype html><html><head><style>*{margin:0}body{width:1600px;background:#111;display:grid;'
                   'grid-template-columns:repeat(4,400px)}div{position:relative;height:225px;overflow:hidden}'
                   'img{width:400px;display:block}b{position:absolute;left:0;top:0;font:700 20px Helvetica,Arial;'
                   f'color:#000;background:#ffe600;padding:2px 8px}}</style></head><body>{cells}</body></html>')
            png = free_name(out / f"{video.stem}-check-{n:02d}.png")
            shutil.copy(shot(chrome, doc, tmp / "sheet.png", 1600, 450), png)
        cuts = find_cuts(video, start, end - start)
        print(f"{png}\n    clip {n} ({title}), {start:.1f}s to {end:.1f}s. Sharp cuts at: "
              + (", ".join(f"{c}s" for c in cuts) or "none"))


def cmd_themes(_):
    for name, t in load_themes().items():
        suits = ", ".join(t.get("suits", [])[:8]) or "anything (the fallback)"
        print(f"{name}: {t.get('look', '')}\n    suits: {suits}")


def main():
    p = argparse.ArgumentParser(description="Find and build vertical clips from a long gaming video.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("fetch", help="download a video and its details with yt-dlp")
    s.add_argument("url"); s.add_argument("--out")
    s = sub.add_parser("listen", help="transcribe, find the loud moments, guess the theme")
    s.add_argument("video"); s.add_argument("--out"); s.add_argument("--model")
    s.add_argument("--title"); s.add_argument("--game")
    s = sub.add_parser("frame", help="save stills from the video")
    s.add_argument("video"); s.add_argument("--at", type=float, action="append"); s.add_argument("--grid", action="store_true")
    s.add_argument("--out")
    s = sub.add_parser("preview", help="one still of the finished layout")
    s.add_argument("video"); s.add_argument("--creator", required=True); s.add_argument("--at", type=float)
    s.add_argument("--theme"); s.add_argument("--platform"); s.add_argument("--handle"); s.add_argument("--out")
    s.add_argument("--full", action="store_true", help="show the full-screen layout instead of the creator's")
    s = sub.add_parser("sheet", help="a picture of stills per clip, to check before building")
    s.add_argument("clips"); s.add_argument("--out"); s.add_argument("--only", type=int, action="append")
    s = sub.add_parser("build", help="render the clips")
    s.add_argument("clips"); s.add_argument("--out"); s.add_argument("--theme")
    s.add_argument("--only", type=int, action="append"); s.add_argument("--blocklist")
    sub.add_parser("themes", help="list the themes")
    a = p.parse_args()
    {"fetch": cmd_fetch, "listen": cmd_listen, "frame": cmd_frame, "preview": cmd_preview,
     "build": cmd_build, "sheet": cmd_sheet, "themes": cmd_themes}[a.cmd](a)


if __name__ == "__main__":
    main()
