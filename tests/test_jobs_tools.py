"""The job tools end to end with the real pinned ffmpeg, driven through the MCP handler."""
from __future__ import annotations

import json
import os
import time

import pytest
from conftest import make_media
from test_paths import call, refused

from audio_video_tools_app import ffmpeg, jobs, paths


@pytest.fixture(autouse=True)
def jobs_home(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "jobs_root", lambda: tmp_path / "jobs")


def ok(name, args, wait_s=60):
    res = call(name, {**args, "wait_s": wait_s})
    assert res["isError"] is False, res["content"][0]["text"]
    return json.loads(res["content"][0]["text"])


def streams(path):
    doc = ffmpeg.probe(str(path))
    return [s["codec_type"] for s in doc["streams"]], float(doc["format"].get("duration") or 0), doc


def test_transcode_to_webm_and_mp3(ws, clip):
    out = ws["tmp"] / "o.webm"
    res = ok("av_transcode", {"input": str(clip), "output": str(out)})
    assert res["status"] == "succeeded", res
    assert out.is_file()
    assert [s["type"] for s in res["probe"]["streams"]] == ["video", "audio"]
    mp3 = ws["tmp"] / "o.mp3"
    ok("av_transcode", {"input": str(clip), "output": str(mp3)})
    assert streams(mp3)[0] == ["audio"]


def test_extract_audio_range(ws, clip):
    out = ws["tmp"] / "a.wav"
    res = ok("av_extract_audio", {"input": str(clip), "output": str(out), "start": 0.2, "duration": 0.5,
                                  "sample_rate": 16000, "channels": 1})
    assert 0.45 < res["probe"]["duration_s"] < 0.55
    assert res["probe"]["streams"][0]["sample_rate"] == "16000"


def test_mux_replace_on_a_silent_video_and_second_probe(ws):
    silent = make_media(ws["tmp"] / "silent.mp4", audio=False, seconds=2)
    music = make_media(ws["tmp"] / "music.m4a", video=False, seconds=5)
    out = ws["tmp"] / "muxed.mp4"
    res = ok("av_mux", {"video": str(silent), "audio": str(music), "output": str(out)})
    kinds, dur, _ = streams(out)
    assert sorted(kinds) == ["audio", "video"] and 1.8 < dur < 2.3
    assert res["probe"]["duration_s"] == pytest.approx(dur, abs=0.05)


def test_mux_fit_video_pads_short_audio_and_loop(ws, clip):
    short = make_media(ws["tmp"] / "short.m4a", video=False, seconds=0.3)
    out = ws["tmp"] / "padded.mp4"
    ok("av_mux", {"video": str(clip), "audio": str(short), "output": str(out), "fit": "video"})
    assert 0.9 < streams(out)[1] < 1.2
    looped = ws["tmp"] / "looped.mp4"
    ok("av_mux", {"video": str(clip), "audio": str(short), "output": str(looped), "loop_audio": True})
    assert 0.9 < streams(looped)[1] < 1.2


def test_mux_mix_and_add_need_audio(ws, clip):
    silent = make_media(ws["tmp"] / "silent.mp4", audio=False)
    music = make_media(ws["tmp"] / "m.m4a", video=False)
    res = call("av_mux", {"video": str(silent), "audio": str(music), "output": str(ws["tmp"] / "x.mp4"),
                          "mode": "mix"})
    assert res["isError"] and "silent" in res["content"][0]["text"]
    out = ws["tmp"] / "mixed.mp4"
    ok("av_mux", {"video": str(clip), "audio": str(music), "output": str(out), "mode": "mix"})
    assert streams(out)[0].count("audio") == 1
    added = ws["tmp"] / "added.mp4"
    ok("av_mux", {"video": str(clip), "audio": str(music), "output": str(added), "mode": "add"})
    assert streams(added)[0].count("audio") == 2


def test_trim_precise_and_copy(ws):
    src = make_media(ws["tmp"] / "long.mp4", seconds=3)
    out = ws["tmp"] / "t.mp4"
    ok("av_trim", {"input": str(src), "output": str(out), "start": 1, "end": 2})
    assert 0.8 < streams(out)[1] < 1.2
    cp = ws["tmp"] / "tc.mp4"
    ok("av_trim", {"input": str(src), "output": str(cp), "start": 0, "duration": 1, "precise": False})
    assert streams(cp)[1] < 1.6
    bad = call("av_trim", {"input": str(src), "output": str(ws["tmp"] / "b.mp4"), "start": 2, "end": 1})
    assert bad["isError"]


def test_concat_copy_and_reencode(ws):
    a = make_media(ws["tmp"] / "a.mp4", seconds=1)
    b = make_media(ws["tmp"] / "b.mp4", seconds=1)
    out = ws["tmp"] / "ab.mp4"
    res = ok("av_concat", {"inputs": [str(a), str(b)], "output": str(out)})
    assert res["concat_mode"] == "copy" and 1.8 < streams(out)[1] < 2.3
    c = make_media(ws["tmp"] / "c.mp4", seconds=1, size="96x48")
    silent = make_media(ws["tmp"] / "s.mp4", seconds=1, audio=False)
    mixed = ws["tmp"] / "abc.mp4"
    res = ok("av_concat", {"inputs": [str(a), str(c), str(silent)], "output": str(mixed)})
    assert res["concat_mode"] == "reencode"
    kinds, dur, doc = streams(mixed)
    assert sorted(kinds) == ["audio", "video"] and 2.7 < dur < 3.4
    assert (doc["streams"][0]["width"], doc["streams"][0]["height"]) == (64, 64)
    assert call("av_concat", {"inputs": [str(a)], "output": str(ws["tmp"] / "x.mp4")})["isError"]


def test_scale_crop_cover_contain_and_odd_sizes(ws, clip):
    out = ws["tmp"] / "cover.mp4"
    ok("av_scale_crop", {"input": str(clip), "output": str(out), "width": 101, "height": 51, "fit": "cover"})
    v = streams(out)[2]["streams"][0]
    assert (v["width"], v["height"]) == (100, 50)
    box = ws["tmp"] / "box.mp4"
    ok("av_scale_crop", {"input": str(clip), "output": str(box), "width": 120, "height": 60,
                         "fit": "contain", "pad_color": "#ff0000"})
    v = streams(box)[2]["streams"][0]
    assert (v["width"], v["height"]) == (120, 60)
    png = ws["tmp"] / "f.png"
    ok("av_scale_crop", {"input": str(clip), "output": str(png), "crop": {"x": 0, "y": 0, "w": 32, "h": 32}})
    assert streams(png)[2]["streams"][0]["width"] == 32
    inj = call("av_scale_crop", {"input": str(clip), "output": str(ws["tmp"] / "i.mp4"), "width": 64,
                                 "height": 64, "pad_color": "red,movie=/etc/passwd"})
    assert inj["isError"] and "pad_color" in inj["content"][0]["text"]


def test_overlay_colorkey_on_a_green_screen(ws, clip):
    green = ws["tmp"] / "green.mp4"
    import subprocess
    subprocess.run([ffmpeg.binary("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i",
                    "color=c=0x00ff00:s=32x32:d=1:r=24", "-vf", "drawbox=x=8:y=8:w=16:h=16:color=red:t=fill",
                    "-pix_fmt", "yuv420p", str(green)], check=True)
    out = ws["tmp"] / "keyed.mp4"
    res = ok("av_overlay", {"background": str(clip), "foreground": str(green), "output": str(out),
                            "mode": "colorkey", "key_color": "#00ff00", "x": "center", "y": 4})
    assert res["status"] == "succeeded" and [s["type"] for s in res["probe"]["streams"]] == ["video", "audio"]
    frame = ws["tmp"] / "frame.png"
    ok("av_scale_crop", {"input": str(out), "output": str(frame), "crop": {"x": 0, "y": 0, "w": 64, "h": 64}})
    chroma = ws["tmp"] / "chroma.mp4"
    ok("av_overlay", {"background": str(clip), "foreground": str(green), "output": str(chroma),
                      "mode": "chromakey", "start": 0.2, "end": 0.8, "audio": "none"})
    assert streams(chroma)[0] == ["video"]
    blend = ws["tmp"] / "blend.mp4"
    ok("av_overlay", {"background": str(clip), "foreground": str(clip), "output": str(blend),
                      "mode": "blend", "blend_mode": "screen", "opacity": 0.5})
    assert streams(blend)[1] > 0.9


def test_overlay_image_alpha_logo(ws, clip):
    import subprocess
    logo = ws["tmp"] / "logo.png"
    subprocess.run([ffmpeg.binary("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=16x16",
                    "-vf", "format=rgba,colorchannelmixer=aa=0.5", "-frames:v", "1", str(logo)], check=True)
    out = ws["tmp"] / "logo.mp4"
    res = ok("av_overlay", {"background": str(clip), "foreground": str(logo), "output": str(out),
                            "x": 2, "y": 2})
    assert res["probe"]["duration_s"] > 0.9


def test_job_lifecycle_wait_zero_status_list_cancel(ws):
    src = make_media(ws["tmp"] / "big.mp4", seconds=20, size="320x240")
    out = ws["tmp"] / "slow.mp4"
    res = ok("av_transcode", {"input": str(src), "output": str(out), "preset": "veryslow", "crf": 10}, wait_s=0)
    assert res["status"] == "running" and len(res["job_id"]) == 12
    st = json.loads(call("av_job_status", {"job_id": res["job_id"], "wait_s": 120})["content"][0]["text"])
    assert st["status"] == "succeeded" and out.is_file()
    assert not [p for p in os.listdir(ws["tmp"]) if "partial" in p]
    listed = json.loads(call("av_job_list", {})["content"][0]["text"])["jobs"]
    assert listed[0]["job_id"] == res["job_id"]

    out2 = ws["tmp"] / "cancelled.mp4"
    run = ok("av_transcode", {"input": str(src), "output": str(out2), "preset": "veryslow", "crf": 5}, wait_s=0)
    gone = json.loads(call("av_job_cancel", {"job_id": run["job_id"]})["content"][0]["text"])
    assert gone["status"] == "cancelled" and not out2.exists()
    assert not [p for p in os.listdir(ws["tmp"]) if "partial" in p]
    assert call("av_job_status", {"job_id": "../etc"})["isError"]
    assert call("av_job_status", {"job_id": "0" * 12})["isError"]


def test_failed_job_reports_stderr_and_leaves_no_output(ws, tmp_path):
    bad = ws["tmp"] / "garbage.mp4"
    bad.write_bytes(b"not a media file at all" * 10)
    res = call("av_transcode", {"input": str(bad), "output": str(ws["tmp"] / "x.mp4")})
    assert res["isError"] and not (ws["tmp"] / "x.mp4").exists()


def test_busy_when_the_concurrency_cap_is_reached(ws, monkeypatch):
    from audio_video_tools_app.mcp import tools
    monkeypatch.setattr(tools, "limits", lambda: {**tools.settings.DEFAULTS, "max_concurrent_jobs": 1})
    src = make_media(ws["tmp"] / "big.mp4", seconds=20, size="320x240")
    first = ok("av_transcode", {"input": str(src), "output": str(ws["tmp"] / "one.mp4"),
                                "preset": "veryslow", "crf": 5}, wait_s=0)
    second = call("av_transcode", {"input": str(src), "output": str(ws["tmp"] / "two.mp4")})
    assert refused(second, "busy")
    call("av_job_cancel", {"job_id": first["job_id"]})


def test_output_rules_apply_to_job_tools(ws, clip):
    assert refused(call("av_transcode", {"input": "/etc/passwd", "output": str(ws["tmp"] / "a.mp4")}),
                   "path_not_allowed")
    assert refused(call("av_transcode", {"input": str(clip), "output": "/tmp/a.mp4"}), "path_not_allowed")
    assert refused(call("av_transcode", {"input": str(clip), "output": str(ws["ro"] / "a.mp4")}),
                   "path_read_only")
    assert refused(call("av_transcode", {"input": str(clip), "output": str(clip)}), "output_exists")
    assert refused(call("av_mux", {"video": str(clip), "audio": "../x.m4a", "output": str(ws["tmp"] / "m.mp4")}),
                   "path_not_allowed")
    assert refused(call("av_concat", {"inputs": [str(clip), "/etc/passwd"], "output": str(ws["tmp"] / "c.mp4")}),
                   "path_not_allowed")


def test_interrupted_job_is_reported_and_partial_removed(ws, tmp_path):
    d = jobs.jobs_root() / "abcdef012345"
    d.mkdir(parents=True)
    partial = ws["tmp"] / ".x.abcdef012345.partial.mp4"
    partial.write_bytes(b"half")
    (d / "job.json").write_text(json.dumps({"tool": "av_transcode", "final": str(ws["tmp"] / "x.mp4"),
                                            "partial": str(partial), "started_at": time.time() - 100}))
    (d / "pid").write_text("999999")
    st = jobs.state("abcdef012345")
    assert st["status"] == "interrupted" and not partial.exists()


def test_timeout_fails_the_job(ws, monkeypatch):
    from audio_video_tools_app.mcp import tools
    monkeypatch.setattr(tools, "limits", lambda: {**tools.settings.DEFAULTS, "job_timeout_s": 1})
    src = make_media(ws["tmp"] / "big.mp4", seconds=20, size="320x240")
    res = call("av_transcode", {"input": str(src), "output": str(ws["tmp"] / "t.mp4"),
                                "preset": "veryslow", "crf": 5, "wait_s": 30})
    body = json.loads(res["content"][0]["text"])
    assert body["status"] == "failed" and "timeout" in body["error"]
    assert not (ws["tmp"] / "t.mp4").exists()


def test_tool_names_and_count():
    from audio_video_tools_app.mcp import tools
    assert len(tools.TOOLS) == 15 and set(tools.HANDLERS) == {t["name"] for t in tools.TOOLS}
    assert all(t["name"].startswith("av_") for t in tools.TOOLS)
    assert paths.OUTPUT_EXTENSIONS


def test_frames_roundtrip_and_alpha(ws, clip):
    frames = ws["tmp"] / "frames"
    res = ok("av_frames_extract", {"input": str(clip), "output_dir": str(frames), "fps": 5})
    assert res["status"] == "succeeded" and res["count"] == 5
    assert res["first"].endswith("frame_000001.png") and os.path.isfile(res["last"])
    assert not [n for n in os.listdir(frames) if n.startswith(".")]
    again = call("av_frames_extract", {"input": str(clip), "output_dir": str(frames), "fps": 5, "wait_s": 30})
    assert json.loads(again["content"][0]["text"])["status"] == "failed"
    ok("av_frames_extract", {"input": str(clip), "output_dir": str(frames), "fps": 5, "overwrite": True})
    nth = ws["tmp"] / "nth"
    assert ok("av_frames_extract", {"input": str(clip), "output_dir": str(nth), "every_nth": 4,
                                    "format": "jpg", "max_frames": 3})["count"] == 3
    video = ws["tmp"] / "from_frames.mp4"
    res = ok("av_frames_to_video", {"input_dir": str(frames), "fps": 5, "output": str(video)})
    assert 0.9 < res["probe"]["duration_s"] < 1.3
    music = make_media(ws["tmp"] / "m.m4a", video=False, seconds=3)
    with_audio = ws["tmp"] / "fa.mp4"
    res = ok("av_frames_to_video", {"input_dir": str(frames), "fps": 5, "output": str(with_audio), "audio": str(music)})
    assert [s["type"] for s in res["probe"]["streams"]] == ["video", "audio"]
    alpha = ws["tmp"] / "alpha.webm"
    res = ok("av_frames_to_video", {"input_dir": str(frames), "fps": 5, "output": str(alpha), "keep_alpha": True})
    assert res["status"] == "succeeded"
    assert call("av_frames_to_video", {"input_dir": str(frames), "fps": 5, "output": str(ws["tmp"] / "x.mp4"),
                                       "keep_alpha": True})["isError"]
    assert call("av_frames_to_video", {"input_dir": str(frames), "fps": 5, "output": str(ws["tmp"] / "y.mp4"),
                                       "pattern": "../x_%06d.png"})["isError"]
    assert refused(call("av_frames_extract", {"input": str(clip), "output_dir": "/tmp/f", "fps": 1}),
                   "path_not_allowed")


def test_background_replace_matte_and_difference(ws, clip):
    import subprocess
    ff = ffmpeg.binary("ffmpeg")
    matte = ws["tmp"] / "matte.png"
    subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64", "-vf",
                    "drawbox=x=16:y=16:w=32:h=32:color=white:t=fill", "-frames:v", "1", str(matte)], check=True)
    out = ws["tmp"] / "bg1.mp4"
    res = ok("av_background_replace", {"foreground": str(clip), "background": "color:#0000ff",
                                       "output": str(out), "matte": str(matte)})
    assert res["status"] == "succeeded" and [s["type"] for s in res["probe"]["streams"]] == ["video", "audio"]
    bgimg = ws["tmp"] / "bg.png"
    subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=100x40", "-frames:v", "1",
                    str(bgimg)], check=True)
    clean = ws["tmp"] / "clean.png"
    subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=64x64", "-frames:v", "1",
                    str(clean)], check=True)
    out2 = ws["tmp"] / "bg2.mp4"
    res = ok("av_background_replace", {"foreground": str(clip), "background": str(bgimg), "output": str(out2),
                                       "method": "difference", "clean_frame": str(clean), "audio": "none"})
    assert res["status"] == "succeeded" and [s["type"] for s in res["probe"]["streams"]] == ["video"]
    assert call("av_background_replace", {"foreground": str(clip), "background": "color:#00ff00,x",
                                          "output": str(ws["tmp"] / "z.mp4"), "matte": str(matte)})["isError"]
    assert call("av_background_replace", {"foreground": str(clip), "background": "color:#00ff00",
                                          "output": str(ws["tmp"] / "z.mp4")})["isError"]


def test_rejected_frames_job_leaves_nothing_in_output_dir(ws, clip, monkeypatch):
    from audio_video_tools_app.mcp import tools
    monkeypatch.setattr(tools, "limits", lambda: {**tools.settings.DEFAULTS, "min_free_disk_mb": 10**9})
    target = ws["tmp"] / "fr"
    res = call("av_frames_extract", {"input": str(clip), "output_dir": str(target), "fps": 2})
    assert refused(res, "disk_low")
    assert list(target.iterdir()) == []


def test_background_replace_needs_a_foreground_with_a_duration(ws, clip):
    still = ws["tmp"] / "still.png"
    ok("av_scale_crop", {"input": str(clip), "output": str(still), "width": 32, "height": 32})
    res = call("av_background_replace", {"foreground": str(still), "background": "color:#000000",
                                         "output": str(ws["tmp"] / "o.mp4"), "matte": str(still)})
    assert res["isError"] and "duration" in res["content"][0]["text"]
