"""Mode NBA : repérage, recadrage, légendes et choix par Claude (client simulé, aucun appel réseau)."""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from backend.nba import detect, finish, select_ai, track
from backend.nba.detect import Candidate
from backend.nba.finish import ClipSpec
from backend.nba.pipeline import load_plan

# ------------------------------------------------------------------ légende

def test_caption_has_mandatory_mentions_and_at_most_5_instagram_hashtags():
    spec = ClipSpec(start=0, end=5, bubble=["Il monte", "au dunk"], hashtag="Celtics", caption="Quel dunk")
    cap = finish.build_caption(spec)
    for platform in ("tiktok", "youtube_shorts", "instagram"):
        text = cap[platform]
        assert "@primevideosportfr" in text and "@PrimeVideoSportFR" in text
        for tag in ("#NBA", "#PrimeVideo", "#PrimeVideoSport", "#ad"):
            assert tag in text.split()
        assert "Prime Video." in text  # phrase CTA
    assert sum(w.startswith("#") for w in cap["instagram"].split()) <= 5
    assert "#Celtics" in cap["instagram"]


@pytest.mark.parametrize("raw,expected", [
    ("#Celtics", "#Celtics"), ("Celtics!", "#Celtics"), ("#NBA", ""), ("#ad", ""), ("", ""),
    ("#défense", "#défense"),
])
def test_clean_hashtag(raw, expected):
    assert finish.clean_hashtag(raw) == expected


def test_caption_without_extra_hashtag_keeps_four():
    cap = finish.build_caption(ClipSpec(start=0, end=5, caption="Panier au buzzer"))
    assert sum(w.startswith("#") for w in cap["instagram"].split()) == 4


def test_slugify():
    assert finish.slugify("Victor Wembanyama — contre!") == "victor-wembanyama-contre"


# ------------------------------------------------------------------ repérage

def test_excitement_peaks_finds_crowd_roars_and_keeps_gap():
    step = 0.5
    db = [-30.0] * 200
    for i in range(60, 66):
        db[i] = -15.0   # cri à ~31 s
    for i in range(70, 72):
        db[i] = -18.0   # trop proche du premier, ignoré
    for i in range(150, 156):
        db[i] = -20.0   # second cri à ~76 s
    peaks = detect.excitement_peaks(db, step, min_gap=10.0)
    times = [round(t) for t, _ in peaks[:2]]
    assert 30 <= times[0] <= 33
    assert 74 <= times[1] <= 78
    assert all(abs(a - b) >= 10 for (a, _), (b, _) in zip(peaks, peaks[1:]))


def test_bug_flags_detects_frames_without_scorebug():
    bug = bytes([200] * 40 + [20] * 40)
    frames = [bug] * 30 + [bytes([90] * 80)] * 6 + [bug] * 30
    flags = detect.bug_flags(frames)
    assert all(flags[:30]) and not any(flags[30:36]) and all(flags[36:])
    assert detect.bug_runs(flags, 2.0) == [(15.0, 18.0)]


def test_build_candidates_snaps_to_cuts_and_appends_tv_replay():
    cands = detect.build_candidates(
        peaks=[(50.0, 6.0), (51.0, 5.0), (2.0, 9.0)],
        cuts=[44.0, 53.0, 61.0],
        no_bug=[(53.2, 59.0)],
        duration=300.0,
    )
    assert len(cands) == 1  # pic en double ignoré, pic collé au début écarté
    c = cands[0]
    assert c.start == 44.0
    assert c.replay == (53.2, 59.0)
    assert c.end == 59.0


def test_build_candidates_respects_length_limits():
    cands = detect.build_candidates([(100.0, 5.0)], cuts=[], no_bug=[], duration=300.0, min_len=5, max_len=20)
    assert 5.0 <= cands[0].duration <= 20.0


# ------------------------------------------------------------------ recadrage

def test_raw_targets_follow_motion_side():
    w, h = 40, 20
    blank = bytes([50] * (w * h))
    moving = bytearray(blank)
    for y in range(4, 12):
        for x in range(28, 34):
            moving[y * w + x] = 220
    targets = track.raw_targets([blank, bytes(moving)], w, h, bottom_cut=0.8)
    assert targets[0] == (None, True)
    center, cut = targets[1]
    assert not cut and center is not None and center > 0.6


def test_smooth_path_stays_in_frame_and_limits_speed():
    targets = [(None, True)] + [(0.05, False)] * 10 + [(0.95, False)] * 30
    path = track.smooth_path(targets, fps=10.0, half_width=0.13, max_speed=0.5)
    assert len(path) == len(targets)
    assert min(path) >= 0.13 - 1e-9 and max(path) <= 0.87 + 1e-9
    assert max(abs(a - b) for a, b in zip(path, path[1:])) <= 0.05 + 1e-9


def test_smooth_path_resets_on_scene_cut():
    targets = [(None, True)] + [(0.2, False)] * 10 + [(None, True)] + [(0.8, False)] * 10
    path = track.smooth_path(targets, fps=10.0, half_width=0.1)
    assert path[11] > 0.7  # pas de glissement d'un plan à l'autre


def test_sendcmd_script_is_clamped_and_monotonic_in_time():
    script = track.sendcmd_script([0.0, 0.5, 1.0], src_w=1920, crop_w=492, out_fps=30.0, track_fps=10.0)
    lines = [line for line in script.splitlines() if line]
    times = [float(line.split()[0]) for line in lines]
    xs = [int(line.split()[3].rstrip(";")) for line in lines]
    assert times == sorted(times)
    assert min(xs) >= 0 and max(xs) <= 1920 - 492
    assert all(line.split()[1:3] == ["crop", "x"] for line in lines)


# ------------------------------------------------------------------ plan / Claude

def test_load_plan_accepts_pipe_bubble(tmp_path: Path):
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"clips": [{"start": 1, "end": 9, "bulle": "Ligne 1|Ligne 2|trop", "hashtag": "#dunk"}]}))
    specs = load_plan(plan)
    assert specs[0].bubble == ["Ligne 1", "Ligne 2"]
    assert specs[0].hashtag == "#dunk"


def _cands():
    return [Candidate(id=1, start=10.0, end=20.0, peak=15.0, excitement=5.0),
            Candidate(id=2, start=40.0, end=52.0, peak=46.0, excitement=4.0)]


def test_parse_response_clamps_to_candidate_and_ignores_unknown_ids():
    payload = json.dumps({"clips": [
        {"candidate_id": 2, "start": 0.0, "end": 99.0, "type_action": "dunk", "joueur": "",
         "bulle": ["Il monte", "au dunk", "x"], "emoji": "feu", "hashtag": "#dunk", "legende": "Quel dunk"},
        {"candidate_id": 9, "start": 1, "end": 2, "type_action": "", "joueur": "", "bulle": [],
         "emoji": "", "hashtag": "", "legende": ""},
    ]})
    specs = select_ai.parse_response(payload, _cands())
    assert len(specs) == 1
    s = specs[0]
    assert s.start == 39.0 and s.end == 53.0
    assert s.bubble == ["Il monte", "au dunk"]


def test_choose_with_claude_uses_structured_output(monkeypatch, tmp_path):
    calls = {}

    class FakeMessages:
        def create(self, **kwargs):
            calls.update(kwargs)
            text = json.dumps({"clips": [{"candidate_id": 1, "start": 11.0, "end": 19.0, "type_action": "contre",
                                          "joueur": "", "bulle": ["Contre monstrueux"], "emoji": "",
                                          "hashtag": "#defense", "legende": "Il dit non"}]})
            return types.SimpleNamespace(stop_reason="end_turn",
                                         content=[types.SimpleNamespace(type="text", text=text)])

    class FakeClient:
        def __init__(self, *a, **k):
            self.beta = types.SimpleNamespace(messages=FakeMessages())

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=FakeClient))
    monkeypatch.setattr(select_ai, "contact_sheet", lambda src, cand, work: b"jpeg")
    specs = select_ai.choose_with_claude(tmp_path / "v.mp4", _cands(), 2, log=lambda *_: None)
    assert [s.bubble for s in specs] == [["Contre monstrueux"]]
    assert calls["model"] == select_ai.DEFAULT_MODEL
    assert calls["output_config"]["format"]["type"] == "json_schema"
    images = [b for b in calls["messages"][0]["content"] if b["type"] == "image"]
    assert len(images) == 2


def test_api_available_reads_env(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    assert not select_ai.api_available()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    assert select_ai.api_available()


def test_fallback_specs_rank_by_crowd_and_invent_no_text():
    specs = select_ai.fallback_specs(_cands(), 1)
    assert specs[0].start == 10.0 and specs[0].bubble == [] and specs[0].player == ""


def test_cli_registers_nba_command():
    from backend.cli_parts.parser import build_parser

    args = build_parser().parse_args(["nba", "video.mp4", "--clips", "2", "--cadre", "accroche"])
    assert args.cmd == "nba" and args.clips == 2 and args.cadre == "accroche"


# ------------------------------------------------------------------ rendu de bout en bout (vidéo synthétique)

@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="ffmpeg absent")
@pytest.mark.parametrize("layout", ["plein", "accroche"])
def test_finish_clip_outputs_vertical_1080p30_with_endcard(tmp_path, layout):
    import subprocess

    from backend.nba import media

    src = tmp_path / "src.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=4",
                    "-f", "lavfi", "-i", "sine=f=440:d=4", "-shortest", "-c:v", "libx264", "-c:a", "aac",
                    str(src)], check=True)
    info = media.probe(src)
    spec = ClipSpec(start=0.5, end=3.5, bubble=["Test"], hashtag="#Celtics", caption="Test")
    res = finish.finish_clip(src, spec, info, finish.FinishOptions(layout=layout), tmp_path / "out", 1)
    out = media.probe(res["video"])
    assert (out.width, out.height) == (1080, 1920)
    assert abs(out.fps - 30) < 0.01
    assert abs(out.duration - (3.0 + finish.ENDCARD_SECONDS)) < 0.3
    assert "#PrimeVideoSport" in Path(res["legende"]).read_text(encoding="utf-8")
