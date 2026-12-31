"""Own gameplay recordings -> vertical reels.

    python -m clipper.reels RECORDINGS... [--game cyberpunk] [--out out] [--max-reels N] [--dry-run]

RECORDINGS are video files or folders of them (OBS .mkv/.mp4, ShadowPlay .mp4). For each one we
score every second by game loudness (shots, explosions, crashes), on-screen motion and, when the
file has a second audio track, the player's voice on the mic. The strongest moments go to Claude
with three still frames each, which picks the reels and writes the on-screen caption; without
ANTHROPIC_API_KEY the strongest moments are cut with a stock caption. Each reel is rendered to
1080x1920 (layout `meme`: white card, black caption on top, gameplay below; or `full`).

Audio tracks (OBS Settings > Output > Recording > Audio track 1+2): track 1 = game, track 2 = mic.
Both are mixed into the reel. A file with one track is treated as game audio only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import yaml

from . import analysis, render
from .config import ROOT

GAMES = ROOT / "config" / "games.yaml"
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".flv", ".webm", ".avi"}
W, H = 1080, 1920
MEME_TOP = 560          # meme layout: white card above the gameplay
MEME_GAME_H = 960       # height of the gameplay band (1080x960, a centre crop of the 16:9 frame)


# ---------------------------------------------------------------- config

@dataclass
class Game:
    id: str
    name: str
    hashtags: list[str] = field(default_factory=list)
    cta: str = ""
    language: str = "pl"
    caption_language: str = "en"
    layout: str = "meme"
    reel_seconds: int = 15
    min_seconds: int = 10
    max_seconds: int = 25
    reels_per_file: int = 4
    notes: str = ""


def load_games(path: Path = GAMES) -> dict[str, Game]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    known = set(Game.__dataclass_fields__)
    games = {}
    for raw in data.get("games", []):
        kwargs = {k: v for k, v in raw.items() if k in known}
        kwargs["notes"] = " ".join(str(kwargs.get("notes", "")).split())
        game = Game(**kwargs)
        if game.layout not in {"meme", "meme-wide", "full"}:
            raise ValueError(f"{game.id}: unknown layout {game.layout!r}")
        games[game.id] = game
    return games


# ---------------------------------------------------------------- probing and signals

@dataclass
class Recording:
    path: Path
    duration: float
    width: int
    height: int
    audio_tracks: int
    crop: str = ""   # "w:h:x:y" when the recording has black borders (e.g. a screen capture of a window)

    @property
    def has_mic(self) -> bool:
        return self.audio_tracks >= 2


def probe(path: Path) -> Recording:
    info = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        check=True, capture_output=True, text=True).stdout)
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise ValueError(f"{path.name}: no video stream")
    duration = float(info.get("format", {}).get("duration") or video.get("duration") or 0)
    return Recording(path, duration, int(video["width"]), int(video["height"]),
                     sum(1 for s in streams if s.get("codec_type") == "audio"))


def detect_crop(rec: Recording, samples: int = 5) -> str:
    """Black borders around the picture (cropdetect at a few points); "" when there are none."""
    found = []
    for k in range(samples):
        t = rec.duration * (k + 1) / (samples + 1)
        err = subprocess.run(["ffmpeg", "-v", "info", "-ss", f"{t:.1f}", "-i", str(rec.path), "-t", "2", "-an",
                              "-vf", "cropdetect=24:2:0", "-f", "null", "-"], capture_output=True, text=True).stderr
        hits = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", err)
        if hits:
            found.append(tuple(int(v) for v in hits[-1]))
    if not found:
        return ""
    # the largest box seen, so a dark scene never crops real picture
    x, y = min(f[2] for f in found), min(f[3] for f in found)
    w = max(f[2] + f[0] for f in found) - x
    h = max(f[3] + f[1] for f in found) - y
    if w >= rec.width - 8 and h >= rec.height - 8:
        return ""
    return f"{w - w % 2}:{h - h % 2}:{x}:{y}"


def track_loudness(rec: Recording, track: int, work: Path) -> np.ndarray:
    """dB loudness per second of one audio track."""
    wav = work / f"track{track}.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(rec.path), "-map", f"0:a:{track}",
                    "-ac", "1", "-ar", str(analysis.SAMPLE_RATE), str(wav)], check=True)
    return analysis.loudness_per_second(wav)


def motion_per_second(rec: Recording, fps: int = 4) -> np.ndarray:
    """How much the picture changes, per second (mean absolute difference of tiny grey frames)."""
    w, h = 64, 36
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(rec.path), "-an",
         "-vf", f"fps={fps},scale={w}:{h},format=gray", "-f", "rawvideo", "-"],
        check=True, capture_output=True).stdout
    frames = np.frombuffer(raw, dtype=np.uint8)[: len(raw) // (w * h) * w * h].reshape(-1, w * h).astype(np.float32)
    if len(frames) < 2:
        return np.zeros(max(1, int(rec.duration)), dtype=np.float32)
    diff = np.abs(np.diff(frames, axis=0)).mean(axis=1)
    diff = np.concatenate([[diff[0]], diff])
    n = int(np.ceil(len(diff) / fps))
    diff = np.pad(diff, (0, n * fps - len(diff)), mode="edge")
    return diff.reshape(n, fps).mean(axis=1)


def _norm_excess(x: np.ndarray, window: int) -> np.ndarray:
    """How far each second is above its surroundings, scaled so the stream's top moments are ~1."""
    if len(x) == 0:
        return x
    clipped = np.maximum(x, -60.0)
    ex = np.maximum(clipped - analysis._rolling_median(clipped, min(window, max(10, len(x)))), 0)
    top = np.percentile(ex, 99.5) if len(ex) > 50 else ex.max()
    return np.minimum(ex / top, 1.5) if top > 0 else np.zeros_like(ex)


def _norm(x: np.ndarray) -> np.ndarray:
    if len(x) == 0:
        return x
    top = np.percentile(x, 99.5) if len(x) > 50 else x.max()
    return np.minimum(x / top, 1.5) if top > 0 else np.zeros_like(x)


def _fit(x: np.ndarray | None, n: int) -> np.ndarray:
    if x is None or len(x) == 0:
        return np.zeros(n)
    return np.pad(x[:n], (0, max(0, n - len(x))), mode="edge")


def action_score(game: np.ndarray | None, motion: np.ndarray | None, mic: np.ndarray | None,
                 window: int = 180) -> np.ndarray:
    """Per-second action score: loud game (shots, blasts, crashes), fast picture, player reacting."""
    n = max(len(a) for a in (game, motion, mic) if a is not None)
    score = (_fit(_norm_excess(game, window), n) if game is not None else np.zeros(n)) \
        + 0.7 * (_fit(_norm(motion), n) if motion is not None else np.zeros(n)) \
        + 1.3 * (_fit(_norm_excess(mic, window), n) if mic is not None else np.zeros(n))
    # a 3-second moving sum rewards sustained action over one gunshot
    return np.convolve(score, np.ones(3), mode="same")


def pick_moments(score: np.ndarray, count: int, length: float, before: float = 14.0,
                 after: float = 8.0, min_relative: float = 0.35) -> list[analysis.Candidate]:
    """Top peaks at least one reel apart; each comes with a window the picker may cut from."""
    n = len(score)
    if n == 0:
        return []
    if n <= length + after:
        # a short replay-buffer clip is one moment: the whole file
        peak = int(np.argmax(score))
        return [analysis.Candidate(peak=float(peak), start=0.0, end=float(n), score=float(score[peak]))]
    order = np.argsort(score)[::-1]
    floor = score[order[0]] * min_relative
    chosen: list[int] = []
    for idx in order:
        if score[idx] <= 0 or score[idx] < floor or len(chosen) >= count:
            break
        if all(abs(idx - c) >= length + 5 for c in chosen):
            chosen.append(int(idx))
    return sorted((analysis.Candidate(peak=float(c), start=max(0.0, c - before), end=min(float(n), c + after),
                                      score=float(score[c])) for c in chosen), key=lambda c: c.start)


def grab_frame(rec: Recording, t: float, dest: Path) -> Path | None:
    try:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{max(0.0, t):.2f}", "-i", str(rec.path),
                        "-frames:v", "1", "-vf", "scale=640:-2", "-q:v", "4", str(dest)], check=True)
    except subprocess.CalledProcessError:
        return None
    return dest if dest.exists() and dest.stat().st_size else None


def transcribe_mic(rec: Recording, cands: list[analysis.Candidate], game: Game, work: Path) -> list:
    """Words the player says on the mic track inside the candidate windows (needs faster-whisper)."""
    if not rec.has_mic:
        return []
    try:
        from . import transcribe
    except ImportError:
        return []
    words = []
    for i, c in enumerate(cands):
        wav = work / f"mic{i:02d}.wav"
        try:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{c.start:.2f}", "-t", f"{c.end - c.start:.2f}",
                            "-i", str(rec.path), "-map", "0:a:1", "-ac", "1", "-ar", "16000", str(wav)], check=True)
            words += transcribe.transcribe(wav, offset=c.start, language=game.language)
        except Exception as exc:  # whisper missing or failing must not stop the reels
            print(f"  no mic transcript: {exc}")
            return words
    return words


# ---------------------------------------------------------------- picking reels

@dataclass
class ReelPlan:
    start: float
    end: float
    caption: str   # meme text on the white card (whole reel)
    hook: str      # short text for the first seconds (layout full)
    title: str     # post text
    reason: str
    punch: float | None = None


SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["reels"],
    "properties": {"reels": {"type": "array", "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["candidate", "start", "end", "punch", "caption", "hook", "title", "reason"],
        "properties": {
            "candidate": {"type": "integer"},
            "start": {"type": "number"},
            "end": {"type": "number"},
            "punch": {"type": "number"},
            "caption": {"type": "string"},
            "hook": {"type": "string"},
            "title": {"type": "string"},
            "reason": {"type": "string"},
        },
    }}},
}

SYSTEM = """You edit short vertical reels (Facebook Reels first) from the channel owner's OWN gameplay recordings.
There is no streamer and no facecam: the game is the star. Sometimes the player comments on a second mic track.

You get the strongest moments of one recording (scored by loud game audio, fast on-screen motion and the player's
voice), each with three still frames (before, at and after its peak) and the player's words if any. Pick the moments
most likely to stop a scroller and get watched to the end.

What works, best first: a payoff the viewer gets in one second without context. Explosions, a perfect headshot or
blade kill chain, an enemy flying off in ragdoll physics, a car or bike crash, a police chase going wrong, a stunt,
a glitch, an NPC doing something absurd, a game detail that is weirdly realistic or silly. The frames must show the
game in motion. Skip menus, inventory, map, phone, dialogue choices, loading screens, long cutscenes, standing around,
and story spoilers. Return fewer reels rather than weak ones.

Reference: a GTA 6 reel with 1.8M views in a day. 14 s. White card on top with 2-3 lines of black text:
"Nice Work, Rockstar!!! You even made the tunnels untrustworthy....." The car drives toward a tunnel that turns out to
be a painted mural and crashes. Build-up, payoff at about 60% of the reel, then a short hold on the aftermath so it loops.
The caption is ironic praise or a relatable joke that frames what you are about to see, without spoiling it.

For each reel:
- start/end: absolute seconds inside the candidate window. Open 1-3 s before the action starts, put the payoff at
  roughly 50-70% of the reel, end 2-4 s after it. Aim for the target length given.
- punch: absolute second of the payoff; the edit zooms in there.
- caption: the meme text on the white card, in the caption language, 6-16 words, may use "POV:", "Nobody:",
  ironic praise of the developer, or a relatable gamer joke. Natural internet tone, no hashtags, max 2 emoji.
- hook: 2-6 words for the first two seconds when there is no white card (same language).
- title: post text, max 90 characters, same language, no hashtags.
- reason: one short sentence on why it will hold viewers.
Never describe events that are not visible in the frames or said on the mic."""

FALLBACK_CAPTIONS = {
    "en": ["Just another normal day in {name}...", "POV: you said you'd play \"just one mission\"",
           "The devs really thought of everything", "Nobody: ... Me in {name}:"],
    "pl": ["Zwykły dzień w {name}...", "POV: miała być tylko jedna misja",
           "Twórcy naprawdę pomyśleli o wszystkim", "Nikt: ... Ja w {name}:"],
}


def _prompt(game: Game, rec: Recording, cands: list[analysis.Candidate], words: list, count: int) -> str:
    parts = [
        f"Game: {game.name}",
        f"Recording: {rec.path.name}, {rec.duration:.0f} s, {'with' if rec.has_mic else 'no'} mic commentary"
        + (f" (player speaks {game.language})" if rec.has_mic else ""),
        f"Caption language: {game.caption_language}",
        f"Target length: about {game.reel_seconds} s (allowed {game.min_seconds}-{game.max_seconds} s).",
        f"Game notes: {game.notes or 'none'}",
        f"Choose up to {count} reels.",
        "",
    ]
    for i, c in enumerate(cands):
        said = " ".join(f"[{w.start:.1f}] {w.text}" for w in words if c.start <= w.start < c.end)
        parts.append(f"Candidate {i}: window {c.start:.1f}-{c.end:.1f}s, peak at {c.peak:.1f}s, score {c.score:.2f}"
                     + (f"\nMic: {said}" if said else "") + "\n")
    return "\n".join(parts)


def _clamp(start: float, end: float, punch: float | None, cand: analysis.Candidate, game: Game) -> tuple:
    start = max(cand.start, min(start, cand.end))
    end = max(start, min(end, cand.end))
    if end - start > game.max_seconds:
        end = start + game.max_seconds
    if end - start < game.min_seconds:
        mid, half = (start + end) / 2, game.min_seconds / 2
        start = max(0.0, min(mid - half, cand.end - game.min_seconds))
        end = start + game.min_seconds
    punch = punch if punch is not None and start < punch < end else (cand.peak if start < cand.peak < end else None)
    return start, end, punch


def fallback_plans(game: Game, cands: list[analysis.Candidate], count: int, offset: int = 0) -> list[ReelPlan]:
    captions = FALLBACK_CAPTIONS.get(game.caption_language, FALLBACK_CAPTIONS["en"])
    plans = []
    for i, c in enumerate(sorted(cands, key=lambda c: c.score, reverse=True)[:count]):
        # payoff at ~60% of the reel
        start = c.peak - game.reel_seconds * 0.6
        start, end, punch = _clamp(start, start + game.reel_seconds, c.peak, c, game)
        text = captions[(offset + i) % len(captions)].format(name=game.name)
        plans.append(ReelPlan(start, end, text, game.name, text, "strongest action moment (no AI selection)", punch))
    return sorted(plans, key=lambda p: p.start)


def select_reels(game: Game, rec: Recording, cands: list[analysis.Candidate], words: list, count: int,
                 frames: list, offset: int = 0) -> list[ReelPlan]:
    if not cands:
        return []
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("  ANTHROPIC_API_KEY not set: cutting the strongest moments with stock captions")
        return fallback_plans(game, cands, count, offset)
    import anthropic

    from .select import MODEL, _content
    try:
        response = anthropic.Anthropic().beta.messages.create(
            model=MODEL, max_tokens=16000, system=SYSTEM,
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": _content(_prompt(game, rec, cands, words, count), frames)}],
        )
        if response.stop_reason == "refusal":
            raise RuntimeError("refused")
        raw = json.loads("".join(b.text for b in response.content if b.type == "text"))["reels"]
    except Exception as exc:
        print(f"  Claude unavailable ({exc}); cutting the strongest moments")
        return fallback_plans(game, cands, count, offset)
    plans = []
    for item in raw[:count]:
        idx = item.get("candidate")
        if not isinstance(idx, int) or not 0 <= idx < len(cands):
            continue
        start, end, punch = _clamp(item["start"], item["end"], item.get("punch"), cands[idx], game)
        plans.append(ReelPlan(start, end, item["caption"].strip(), item["hook"].strip(), item["title"].strip(),
                              item["reason"], punch))
    return sorted(plans, key=lambda p: p.start)


# ---------------------------------------------------------------- rendering

ASS_HEADER = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Meme,DejaVu Sans,68,&H00000000,&H00000000,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,1,0,0,2,60,60,{H - MEME_TOP + 40},1
Style: Hook,DejaVu Sans,84,&H0000F0FF,&H00FFFFFF,&H00000000,&HA0000000,-1,0,0,0,100,100,0,0,3,22,0,8,60,60,300,1
Style: Caption,DejaVu Sans,70,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,6,2,2,80,80,{H - MEME_TOP - MEME_GAME_H + 60},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

# the caption pops in on the very first frame, so the opening frame is ours
POP = r"{\fscx85\fscy85\t(0,140,\fscx104\fscy104)\t(140,240,\fscx100\fscy100)}"


def build_ass(plan: ReelPlan, layout: str, words: list | None = None) -> str:
    from .captions import _escape, _ts, group_words

    duration = plan.end - plan.start
    lines = [ASS_HEADER]
    if layout.startswith("meme"):
        lines.append(f"Dialogue: 2,{_ts(0)},{_ts(duration)},Meme,,0,0,0,,{POP}{_escape(plan.caption)}")
    elif plan.hook:
        lines.append(f"Dialogue: 2,{_ts(0)},{_ts(min(2.5, duration))},Hook,,0,0,0,,{POP}{_escape(plan.hook.upper())}")
    inside = [w for w in words or [] if w.end > plan.start and w.start < plan.end]
    groups = group_words(inside)
    for i, g in enumerate(groups):
        a = g[0].start - plan.start
        nxt = groups[i + 1][0].start - plan.start if i + 1 < len(groups) else duration
        b = min(nxt, g[-1].end - plan.start + 0.5, duration)
        lines.append(f"Dialogue: 1,{_ts(a)},{_ts(b)},Caption,,0,0,0,,{_escape(' '.join(w.text for w in g).upper())}")
    return "\n".join(lines) + "\n"


def filter_graph(layout: str, ass: Path, duration: float, punch: float | None, has_audio: int,
                 crop: str = "") -> tuple[str, list[str]]:
    z = render.zoom_expr(duration, punch)
    pre = f"crop={crop}," if crop else ""
    subs = "subtitles=filename='{}'".format(str(ass).replace("\\", "/").replace("'", r"\'").replace(":", r"\:"))
    bar = render.progress_bar(duration)
    if layout == "meme-wide":
        # the whole 16:9 frame across the width, so corner HUD (race position, timer) stays visible
        top = MEME_TOP + 60
        video = (f"[0:v]{pre}scale=w='trunc({W}*({z})/2)*2':h=-2:eval=frame,crop={W}:'min(ih,{W * 9 // 16 // 2 * 2})',"
                 f"pad={W}:{H}:0:{top}:white,setsar=1,{subs}{bar}[v]")
    elif layout == "meme":
        video = (f"[0:v]{pre}scale=w=-2:h='trunc({MEME_GAME_H}*({z})/2)*2':eval=frame,crop={W}:{MEME_GAME_H},"
                 f"pad={W}:{H}:0:{MEME_TOP}:white,setsar=1,{subs}{bar}[v]")
    else:
        video = f"[0:v]{pre}scale=w=-2:h='trunc({H}*({z})/2)*2':eval=frame,crop={W}:{H},setsar=1,{subs}{bar}[v]"
    maps = ["-map", "[v]"]
    if has_audio >= 2:
        # game + mic (the voice a little louder), then one loudness target for every reel
        video += ";[0:a:0][0:a:1]amix=inputs=2:weights='1 1.6':normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11[a]"
        maps += ["-map", "[a]"]
    elif has_audio == 1:
        video += ";[0:a:0]loudnorm=I=-14:TP=-1.5:LRA=11[a]"
        maps += ["-map", "[a]"]
    return video, maps


def render_reel(rec: Recording, plan: ReelPlan, layout: str, ass: Path, dest: Path) -> Path:
    duration = plan.end - plan.start
    graph, maps = filter_graph(layout, ass, duration,
                               (plan.punch - plan.start) if plan.punch is not None else None, rec.audio_tracks,
                               rec.crop)
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        "ffmpeg", "-v", "error", "-y", "-ss", f"{plan.start:.2f}", "-t", f"{duration:.2f}", "-i", str(rec.path),
        "-filter_complex", graph, *maps,
        "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p", "-r", "30",
        "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-movflags", "+faststart", str(dest),
    ], check=True)
    return dest


# ---------------------------------------------------------------- driver

def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "reel"


def find_recordings(inputs: list[str]) -> list[Path]:
    files: list[Path] = []
    for item in inputs:
        p = Path(item)
        if p.is_dir():
            files += sorted(f for f in p.rglob("*") if f.suffix.lower() in VIDEO_EXT)
        elif p.suffix.lower() in VIDEO_EXT:
            files.append(p)
    return files


def post_caption(game: Game, plan: ReelPlan) -> str:
    return f"{plan.title}\n\n{' '.join(game.hashtags)}\n{game.cta}".strip()


def process(rec_path: Path, game: Game, out: Path, work: Path, number: int, limit: int, dry_run: bool) -> list[str]:
    rec = probe(rec_path)
    rec.crop = detect_crop(rec)
    print(f"{rec_path.name}: {rec.duration:.0f} s, {rec.width}x{rec.height}, {rec.audio_tracks} audio track(s)"
          + (f", black borders cropped to {rec.crop}" if rec.crop else ""))
    work.mkdir(parents=True, exist_ok=True)
    game_loud = track_loudness(rec, 0, work) if rec.audio_tracks else None
    mic_loud = track_loudness(rec, 1, work) if rec.has_mic else None
    motion = motion_per_second(rec)
    score = action_score(game_loud, motion, mic_loud)
    count = min(game.reels_per_file, limit)
    cands = pick_moments(score, max(3, count * 3), game.reel_seconds)
    print(f"  {len(cands)} candidate moments")
    words = transcribe_mic(rec, cands, game, work)
    frames = [[grab_frame(rec, min(max(c.peak + d, c.start), c.end - 0.5), work / f"f{i:02d}{k}.jpg")
               for k, d in enumerate((-4, 0, 3))] for i, c in enumerate(cands)]
    plans = select_reels(game, rec, cands, words, count, frames, offset=number)
    review = []
    burn_words = words if game.language == game.caption_language else None
    for k, plan in enumerate(plans):
        name = f"{dt.date.today():%Y%m%d}-{game.id}-{number + k + 1:02d}-{_slug(plan.title)}"
        print(f"  {plan.start:.1f}-{plan.end:.1f}s {name}: {plan.caption}")
        if dry_run:
            continue
        ass = work / f"{name}.ass"
        ass.write_text(build_ass(plan, game.layout, burn_words), encoding="utf-8")
        try:
            render_reel(rec, plan, game.layout, ass, out / f"{name}.mp4")
        except subprocess.CalledProcessError as exc:
            (out / f"{name}.mp4").unlink(missing_ok=True)
            print(f"  could not render {name}: {exc}", file=sys.stderr)
            continue
        (out / f"{name}.txt").write_text(post_caption(game, plan) + "\n", encoding="utf-8")
        review.append(
            f"## {name}.mp4\n\n- Source: {rec_path.name} at {plan.start:.1f}-{plan.end:.1f} s "
            f"({plan.end - plan.start:.0f} s)\n- On screen: {plan.caption}\n- Why: {plan.reason}\n\n"
            f"Post text:\n\n```\n{post_caption(game, plan)}\n```\n")
    return review


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+", help="recordings or folders of recordings")
    ap.add_argument("--game", default="cyberpunk")
    ap.add_argument("--out", default="out")
    ap.add_argument("--max-reels", type=int, default=12, help="most reels in total")
    ap.add_argument("--layout", choices=["meme", "meme-wide", "full"], help="override the game's layout")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    game = load_games()[args.game]
    if args.layout:
        game.layout = args.layout
    files = find_recordings(args.inputs)
    if not files:
        print("no recordings found")
        return 1
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(os.environ.get("REELS_WORK", "/tmp/reels-work"))
    review: list[str] = []
    made = 0
    for f in files:
        if made >= args.max_reels:
            break
        try:
            entries = process(f, game, out, work / _slug(f.stem), made, args.max_reels - made, args.dry_run)
        except Exception as exc:
            print(f"{f.name}: skipped ({exc})", file=sys.stderr)
            continue
        review += entries
        made += len(entries)
    if review:
        (out / "REVIEW.md").write_text(f"# {game.name}: reels to review\n\n" + "\n".join(review), encoding="utf-8")
    print(f"{made} reels written to {out}")
    return 0 if made or args.dry_run else 1


if __name__ == "__main__":
    raise SystemExit(main())
