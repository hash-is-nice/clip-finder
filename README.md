# clip-finder

Turns a long gaming video into vertical clips that are ready to post: facecam on top, gameplay below, a frame themed to the game, word-by-word captions, and a plaque with the platform logo and the creator's link. Built as a [Claude Code](https://claude.com/claude-code) skill: the script listens to the video on your computer, Claude picks the moments worth clipping, the script builds them.

![The four themes: Stone, Neon, Blocks and Plain](themes/gallery.jpg)

You get a folder of clips and a list:

| File | What it is |
|---|---|
| `01-the-title.mp4`, `02-...` | each clip at 1080 x 1920, framed and captioned |
| `clips.md` | the list: each clip's title, where it came from in the video, why it was picked, and a caption to post with it |

## Themes

The frame matches the game. clip-finder reads the video's title and details and picks a theme; one word overrides it.

| Theme | Look | Suits |
|---|---|---|
| `stone` | brick frame, rivets, parchment captions | RuneScape, Elden Ring, Skyrim and other fantasy games |
| `neon` | asphalt, sunset glow, a road down the join | GTA, Cyberpunk, racing and city games |
| `blocks` | pixel dirt and grass, a wooden sign for captions | Minecraft, Roblox, Terraria and other block-building games |
| `plain` | dark, rounded, bold white captions | anything else (the fallback) |

Every theme is drawn in code. None of them uses art from a game.

### Make your own theme

A theme is one folder with two files. Copy `themes/plain/`, rename it, and edit:

- `theme.css`: how the frame, the plaque and the captions look. It's ordinary CSS; the pieces you can style are listed at the top of `themes/base.html`.
- `theme.json`: its name, and `suits`, the words in a video's title that should pick it.

Check it without building a clip:

```
python3 clip_finder.py preview my-video.mp4 --creator theirname --theme mytheme
```

Themes for more games are welcome as pull requests. Draw them from scratch: no game art, logos or fonts you can't share.

## What stays private

The video never leaves your computer: transcribing runs locally with whisper.cpp, and the frame is drawn by your own copy of Chrome with no page loaded from the internet. Claude reads the transcript text and a few stills in your own Claude Code session, like anything else you show it. Nothing is uploaded or posted.

## Using it

As a skill: put this folder (or a link to it) in `~/.claude/skills/clip-finder/` and ask Claude "find clips in this video".

By hand:

```
python3 clip_finder.py listen my-video.mp4
python3 clip_finder.py frame my-video.mp4 --at 300 --grid
# write creators/theirname.json and my-video-clips.json (the shapes are in SKILL.md)
python3 clip_finder.py preview my-video.mp4 --creator theirname --at 300
python3 clip_finder.py sheet my-video-clips.json
python3 clip_finder.py build my-video-clips.json
```

`build` checks the file first. Mistakes (a clip that ends before it starts, or runs past the end, a layout outside the frame) stop it, with the clip number. Softer problems (very short, very long, two that overlap) are listed under **Check these** in `clips.md`.

### When the stream changes scene

Streams cut to a full-screen camera, a browser or another video. `sheet` makes one picture per clip, eight stills with their times, and lists where the picture cuts sharply. A clip can then switch layout part-way through:

```json
{"start": 781.7, "end": 805.8, "title": "That wasn't me",
 "layout": "full", "scenes": [{"at": 789.5, "layout": "default"}]}
```

`"full"` shows the whole screen in the top window and zooms into it in the bottom one.

## Setup

You need Python 3, ffmpeg, whisper.cpp and Chrome (Chromium, Brave or Edge also work). On a Mac with [Homebrew](https://brew.sh):

```
brew install ffmpeg whisper-cpp
```

Then download a speech model into a `models/` folder here:

```
mkdir -p models
curl -L -o models/ggml-large-v3-turbo-q5_0.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin
```

The script finds any `models/ggml-*.bin` by itself. Or use `--model PATH` or the `CLIP_FINDER_MODEL` environment variable. If Chrome lives somewhere unusual, set `CLIP_FINDER_CHROME` to its path.

To fetch a video from a link, also `brew install yt-dlp`.

## Options

| Command | Option | What it does |
|---|---|---|
| `fetch` | `--out DIR` | where the download goes |
| `listen` | `--out DIR` | where the listen and words files go (default: next to the video) |
| `listen` | `--title TEXT`, `--game TEXT` | tell it the title or game, for the theme guess |
| `listen` | `--model PATH` | which whisper.cpp model to use |
| `frame` | `--at SECONDS` | when to take the still (repeat for several) |
| `frame` | `--grid` | add the numbered grid |
| `preview` | `--creator NAME` | whose saved layout to use |
| `preview` | `--theme NAME`, `--platform NAME`, `--handle NAME` | try a theme or a plaque |
| `preview` | `--full` | show the full-screen layout |
| `sheet`, `build` | `--only N` | just that clip (repeat for several) |
| `build` | `--theme NAME` | override the theme |
| `build` | `--out DIR` | where the clips go (default: a new folder next to the clips file) |
| `build` | `--blocklist FILE` | see below |

The caption and clip-length settings are at the top of `clip_finder.py`.

### Words you never want in a clip

Put them in a `blocklist.txt` in this folder, one per line. `build` then refuses any clip in which one is said. The file stays on your computer. Separately, strong swear words are starred out in captions (`"mask": false` in the clips file turns that off); the sound isn't changed.

## Rights

Clip your own videos, or get the creator's OK first. The plaque credits them on every clip, but credit isn't permission. Downloading from a platform may be against its terms; `fetch` is there for videos you're allowed to have.

The Twitch, Kick and YouTube logos belong to their owners and are used only to point at the creator's channel. Swap the files in `platforms/` if you'd rather use your own.

## Limits

- English only for now.
- The video needs a facecam somewhere on screen, or the top window has nothing of its own to show (`"layout": "full"` is the workaround).
- A scene change inside a clip has to be marked by hand (Claude does this from the check pictures); it isn't followed automatically.
- Word timing is close, not frame-perfect. A caption can run a beat early or late.
- 720p sources look soft in the gameplay window, which zooms in. Use 1080p when you can.
- It builds the clips. It doesn't post them.

## Tests

```
python3 -m unittest discover -s tests -v
```

## More tools

- [content-cut](https://github.com/hash-is-nice/content-cut): takes the pauses, ums and stammers out of a talking video.
- [clip-cutaway](https://github.com/hash-is-nice/clip-cutaway): finds where B-roll would help in a talking video, and what to show.

## Credits and licence

MIT for the code and themes. The fonts in `fonts/` (Lilita One, Anton, Gelasio) are under the SIL Open Font License; their licence files sit next to them. Platform icons are from [Simple Icons](https://simpleicons.org).
