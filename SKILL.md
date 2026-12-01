---
name: clip-finder
description: Use when someone wants short vertical clips made from a long gaming video or stream ("clip-finder", "find clips", "clip this stream", "make TikToks from this video", "clip this VOD", "find the best moments"). Transcribes the video locally with whisper.cpp and measures the loud moments, then Claude picks the clip-worthy bits and the script builds each one as a 1080 x 1920 video: facecam on top, gameplay below, a themed frame matched to the game, word-by-word captions, and a plaque with the platform logo and the creator's link. Never changes the source video and never uploads anything.
---

# clip-finder

Long gaming video in, ready-to-post vertical clips out. The script measures and builds; you pick the moments. The video stays on this computer; you read the transcript text and a few stills.

## Steps

1. **Check the tools.** `ffmpeg`, `ffprobe`, `whisper-cli`, a whisper.cpp model and Chrome (or Chromium, Brave, Edge) must be installed; `yt-dlp` only if they give a link (see README.md). If one is missing, say what it is and how to get it. Don't install anything without asking.
2. **Check whose video it is.** If it isn't their own and they haven't said they have the creator's OK, say so in one line and ask. The plaque credits the creator, but credit isn't permission.
3. **Say what will happen** in two lines: it listens to the video on this computer, you pick the moments, they confirm the layout on one preview picture, then the clips appear in a new folder.
4. **Get the video.** A file on disk, or:
   ```
   python3 "<this skill folder>/clip_finder.py" fetch "<link>" --out "<folder>"
   ```
5. **Listen:**
   ```
   python3 "<this skill folder>/clip_finder.py" listen "<video>" --out "<folder>"
   ```
   It prints the path of `<name>-listen.json`. A long video takes a few minutes.
6. **Set the layout** (where the facecam and the game are). Look in `creators/` in this skill folder for `<creator>.json`.
   - **None yet:** take a gridded still from a moment of normal gameplay and read it:
     ```
     python3 "<this skill folder>/clip_finder.py" frame "<video>" --at 300 --grid --out "<folder>"
     ```
     Then write `creators/<creator>.json` (the shape is below).
   - **Either way, show a preview and wait for a yes.** Streamers move their overlays, so a saved layout still gets one check:
     ```
     python3 "<this skill folder>/clip_finder.py" preview "<video>" --creator <creator> --at 300 --out "<folder>"
     ```
     Show them the picture (`open -R` on a Mac). If it's off, change the numbers and preview again.
7. **Read the listen file.** Tell them the theme it guessed and why (`theme`, `theme_why`), and that one word changes it. `lines` is what's said; `loud` is where the sound jumps (shouts, laughs, reactions).
8. **Pick the clips** and write `<name>-clips.json` next to the listen file, following the rules below.
9. **Check each clip's pictures:**
   ```
   python3 "<this skill folder>/clip_finder.py" sheet "<name>-clips.json" --out "<folder>"
   ```
   Read every check picture (eight stills with their times, plus where the picture cuts). Three things to look for:
   - **Is anything happening on screen?** If a clip is dull to look at, move it or drop it.
   - **Does the stream change scene?** A full-screen camera, a browser, another video. Give those moments their own layout with `scenes` (below), using the cut times.
   - **Is the action in the crop?** If it sits off to one side, set `focus` on that clip.
10. **Build:**
    ```
    python3 "<this skill folder>/clip_finder.py" build "<name>-clips.json"
    ```
    If it lists errors, fix the JSON and run it again. Warnings still build; fix them if they're fair.
11. **Report back** in plain words: how many clips, the theme, any warnings, anything you left out and why. Then `open -R` the `clips.md` it printed. Posting is theirs to do; never upload.

## A creator's layout: `creators/<creator>.json`

```json
{
  "platform": "twitch",
  "handle": "theirname",
  "face": [0.735, 0.0, 0.265, 0.285],
  "game": [0.0, 0.0, 0.675, 0.667],
  "focus": [0.35, 0.33]
}
```

Every box is `[x, y, width, height]` as fractions of the frame, 0 to 1, read off the gridded still.

- `face`: the box the camera sits in.
- `game`: the game view itself, without chat boxes, inventories or overlays. The script crops a tall slice out of it.
- `focus`: `[x, y]`, where the player or the action usually is. The slice is centred there.
- `platform`: `twitch`, `kick`, `youtube`, or `link` (then `handle` is shown as written). `handle` is their account name; the plaque shows `twitch.tv/theirname`.

## The clips file

```json
{
  "video": "<the absolute path from the listen file>",
  "words": "<words_file from the listen file>",
  "creator": "theirname",
  "theme": "stone",
  "clips": [
    {
      "start": 86.2, "end": 121.5,
      "title": "Friend or acquaintance",
      "why": "A chat question with a blunt answer. Opens on the question, ends on the punchline.",
      "caption": "Friends, or just neutral? #osrs"
    },
    {
      "start": 781.7, "end": 805.8,
      "title": "That wasn't me",
      "why": "Chat blames him for a clip and he denies it flat out.",
      "layout": "full",
      "scenes": [{"at": 789.5, "layout": "default"}],
      "focus": [0.5, 0.45]
    }
  ]
}
```

- `theme`: leave it out to use the guess, or name one (`python3 clip_finder.py themes` lists them).
- `title`: a few words. It names the file and heads the list.
- `caption`: optional, a line to post with the clip.
- `layout` (on a clip): `"full"` when the whole screen is one thing, or its own `{face, game, focus}`. Left out, it's the creator's layout.
- `scenes`: for a clip where the stream changes scene. Each is `{"at": <second in the video>, "layout": "full" | "default" | {face, game, focus}}` and lasts until the next one. `"focus"` works inside a scene too.
- `"plaque": false` hides the plaque. `"mask": false` stops swear words being starred out in captions.
- Instead of `creator`, a file can carry its own `"platform"`, `"handle"` and `"layout"`.

## Rules for good clips

- **Length:** 20 to 60 seconds. Shorter only if it's a complete joke.
- **Start on a hook.** Open on the first word of a question, a claim or a reaction, never mid-sentence. The first three seconds decide whether anyone stays.
- **End on the payoff.** Stop just after the punchline or the reaction lands, about half a second after the last word. Don't trail off.
- **It must stand alone.** Someone who has never seen the stream should follow it. If it needs the previous ten minutes, leave it.
- **Use the loud moments.** Each one is a lead: read the lines around it. If the words don't explain the noise, look at stills (`frame --at`) before deciding.
- **How many:** about 5 to 10 an hour of video. Fewer good ones beats padding.
- **No overlaps**, and spread them through the video.
- **Times:** take `start` from the line's start and `end` from the line's end plus about 0.3 seconds.

## What never gets clipped

- Slurs or hateful language, including sung, quoted or "joking". Don't pick a moment and hope the caption hides it: the sound is still there.
- Sexual talk about real people, or anything sexual involving anyone under 18.
- Someone's private details (address, phone number, a non-public person's full name).
- Harassment of a named person who isn't there to answer.
- Self-harm, or a real person being hurt.

Ordinary swearing is fine; captions star out the strong words. If in doubt, leave it out, and say what you left out.
