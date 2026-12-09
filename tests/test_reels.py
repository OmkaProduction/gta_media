import subprocess

import numpy as np

from clipper import reels


def test_games_config_has_cyberpunk():
    games = reels.load_games()
    cp = games["cyberpunk"]
    assert cp.layout == "meme" and cp.min_seconds <= cp.reel_seconds <= cp.max_seconds
    assert "#Cyberpunk2077" in cp.hashtags


def test_pick_moments_finds_action_and_keeps_reels_apart():
    rng = np.random.default_rng(0)
    game = -30 + rng.normal(0, 1, 600)
    game[200:204] = -5          # explosion
    game[205:208] = -6          # same moment, must not become a second reel
    game[450:453] = -8          # shootout
    motion = np.full(600, 3.0)
    score = reels.action_score(game, motion, None, window=120)
    cands = reels.pick_moments(score, count=5, length=15)
    peaks = [round(c.peak) for c in cands]
    assert sum(1 for p in peaks if 190 < p < 215) == 1
    assert any(445 < p < 460 for p in peaks)
    for c in cands:
        assert c.start <= c.peak <= c.end


def test_short_replay_clip_is_one_moment():
    score = np.zeros(20)
    score[12] = 3
    (c,) = reels.pick_moments(score, count=4, length=15)
    assert (c.start, c.end, c.peak) == (0.0, 20.0, 12.0)


def test_fallback_puts_payoff_mid_reel_and_respects_length():
    game = reels.load_games()["cyberpunk"]
    cand = reels.analysis.Candidate(peak=100, start=86, end=108, score=1)
    (plan,) = reels.fallback_plans(game, [cand], 1)
    assert game.min_seconds <= plan.end - plan.start <= game.max_seconds
    assert plan.start < plan.punch < plan.end
    assert 0.4 < (plan.punch - plan.start) / (plan.end - plan.start) < 0.8


def test_render_meme_reel_end_to_end(tmp_path):
    src = tmp_path / "rec.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=40",
                    "-f", "lavfi", "-i", "aevalsrc='if(between(t,25,27),0.9,0.02)*sin(2*PI*300*t)':s=48000:d=40",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(src)], check=True)
    out = tmp_path / "out"
    assert reels.main([str(src), "--out", str(out), "--max-reels", "1"]) == 0
    mp4 = next(out.glob("*-cyberpunk-01-*.mp4"))
    dims = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                           "stream=width,height", "-of", "csv=p=0", str(mp4)],
                          capture_output=True, text=True, check=True).stdout.strip()
    assert dims == "1080,1920"
    assert (out / "REVIEW.md").exists() and mp4.with_suffix(".txt").read_text().strip()
