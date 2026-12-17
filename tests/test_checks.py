import json
import subprocess
from datetime import datetime, timedelta, timezone

from cc import checks, config, db
from cc.checks import Booked

AI = "Visuals and narration are AI-generated."
YT = "https://www.demo.ai/watch/mindset?ct=social-youtube-video&utm_source=youtube"
DOMAINS = ["demo.ai", "www.demo.ai"]
HARD = {"posts_per_platform_per_day": 3, "min_hours_between_posts": 3, "same_book_gap_days": 4}
ET = timezone(timedelta(hours=-5))


def make_video(path, secs=2.0, size="1080x1920", audio=True, color="blue"):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={color}:s={size}:r=24:d={secs}"]
    cmd += ["-f", "lavfi", "-i", f"sine=d={secs}"] if audio else []
    subprocess.run([*cmd, "-pix_fmt", "yuv420p", "-shortest", str(path)], check=True)
    return path


def make_png(path, color="blue"):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={color}:s=1080x1920", "-frames:v", "1", str(path)], check=True)
    return path


def cap(channel, text, title="A title"):
    return checks.caption_ok(channel, text, title, AI, DOMAINS, ["free forever"])


def test_caption_needs_the_ai_line_and_stays_inside_limits():
    assert cap("instagram", f"A story. {AI}") == []
    assert "lacks the AI line" in cap("instagram", "A story.")[0]
    assert any("limit 2200" in r for r in cap("tiktok", AI + " x" * 1200))
    assert any("limit 90" in r for r in cap("tiktok", AI, title="t" * 91))


def test_youtube_needs_the_tagged_watch_link_and_a_short_title():
    assert cap("youtube", f"{AI}\n{YT}") == []
    coded = "https://www.demo.ai/watch/mindset?ct=yt-abcdef&utm_source=youtube"
    assert cap("youtube", f"{AI}\n{coded}") == []
    assert any("tagged" in r for r in cap("youtube", f"{AI} https://www.demo.ai/?utm=1"))
    assert any("campaign token" in r for r in cap("youtube", f"{AI}\nhttps://www.demo.ai/?ct={'y' * 31}"))
    assert any("title" in r for r in cap("youtube", f"{AI}\n{YT}", title="t" * 61))


def test_links_only_to_demo_and_banned_wording_refused():
    assert any("example.com" in r for r in cap("instagram", f"{AI} see https://example.com/x"))
    assert cap("instagram", f"{AI} https://www.demo.ai/watch/x?ct=a") == []
    assert any("banned" in r for r in cap("instagram", f"Free forever. {AI}"))


def scanner(tmp_path, flag="SCANHIT"):
    """Stands in for claims_scan.py: same CLI and output line, flags any text holding `flag`."""
    p = tmp_path / "scan.py"
    p.write_text(f"""import sys, json
a = sys.argv; root = a[a.index('--root') + 1]; out = a[a.index('--out') + 1]
hits = [{{'id': 'TRI', 'sev': 'B', 'where': 'x', 'match': '$', 'excerpt': l}} for l in open(root) if '{flag}' in l]
f = out + '/r.json'; json.dump({{'hits': hits}}, open(f, 'w'))
print('reel: 1 files, %d blocker -> %s' % (len(hits), f))
""")
    return str(p)


def test_claims_pass_unless_flagged_and_allowed_phrases_excuse_a_hit(tmp_path):
    s = scanner(tmp_path)
    assert checks.claims_ok(["A quiet story."], [], s, tmp_path / "w") == []
    bad = checks.claims_ok(["A quiet story.", "Only SCANHIT $5 a month"], [], s, tmp_path / "w")
    assert len(bad) == 1 and "SCANHIT" in bad[0]
    assert checks.claims_ok(["Only SCANHIT $5 a month"], ["scanhit $5"], s, tmp_path / "w") == []


def test_claims_fail_closed_without_the_scanner(tmp_path):
    assert "not found" in checks.claims_ok(["x"], [], str(tmp_path / "missing.py"), tmp_path)[0]


def test_the_mock_scanner_runs_when_the_drive_is_there(tmp_path):
    """Committed mock scanner returns no hits so a fresh clone can exercise the pipe without the real drive tool."""
    real = str(config.ROOT / "mock/drive/store/product/releases/1.5.12/implementation/compliance/claims_scan.py")
    import os
    if not os.path.exists(real):
        return
    assert checks.claims_ok(["A father waits at the door."], [], real, tmp_path) == []
    assert checks.claims_ok(["Learn faster with 5 minutes a day"], [], real, tmp_path) == []


def test_music_only_from_the_allowlisted_library(tmp_path):
    lib = tmp_path / "sounds"
    lib.mkdir()
    idx = tmp_path / "INDEX.csv"
    idx.write_text("file,tags,kind\nsounds/bed.mp3,calm,music\nsounds/rain.mp3,rain,ambience\n")
    assert checks.music_ok(None, str(lib), str(idx)) == []
    assert checks.music_ok(str(lib / "bed.mp3"), str(lib), str(idx)) == []
    assert "not in the allowlisted folder" in checks.music_ok(str(tmp_path / "bed.mp3"), str(lib), str(idx))[0]
    assert "not listed as music" in checks.music_ok(str(lib / "rain.mp3"), str(lib), str(idx))[0]


def test_media_needs_size_audio_and_length(tmp_path):
    ok = make_video(tmp_path / "ok.mp4", 2)
    assert checks.media_ok(ok, 1, 5) == []
    assert "length" in checks.media_ok(ok, 10, 20)[0]
    assert any("size" in r for r in checks.media_ok(make_video(tmp_path / "small.mp4", 2, "640x360"), 1, 5))
    assert "no audio" in checks.media_ok(make_video(tmp_path / "mute.mp4", 2, audio=False), 1, 5)[0]
    assert "missing" in checks.media_ok(tmp_path / "nope.mp4", 1, 5)[0]


def test_poster_first_needs_the_poster_as_frame_zero_and_a_3x4_crop(tmp_path):
    poster, other = make_png(tmp_path / "p.png", "blue"), make_png(tmp_path / "o.png", "red")
    (tmp_path / "3x4").mkdir()
    crop = make_png(tmp_path / "3x4/p-3x4.png")
    assert checks.poster_first_ok(make_video(tmp_path / "v.mp4", 1, color="blue"), poster, crop) == []
    assert "not the book's poster" in checks.poster_first_ok(make_video(tmp_path / "w.mp4", 1, color="red"), poster, crop)[0]
    assert "no 3:4 poster" in checks.poster_first_ok(make_video(tmp_path / "v.mp4", 1, color="blue"), poster, other)[0]


def test_a_3x4_poster_is_compared_as_the_reel_shows_it_filled_and_cut_at_the_centre_not_stretched(tmp_path):
    # a 3:4 poster: red sides, blue middle. Filled into 9:16 and cut at the centre it is all blue, as a reel opens on it; stretched it keeps red sides.
    poster = tmp_path / "p.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=1152x1536", "-vf", "drawbox=x=144:y=0:w=864:h=1536:color=blue:t=fill",
                    "-frames:v", "1", str(poster)], check=True)
    (tmp_path / "3x4").mkdir()
    crop = make_png(tmp_path / "3x4/p-3x4.png")
    assert checks.poster_first_ok(make_video(tmp_path / "v.mp4", 1, color="blue"), poster, crop) == []


def at(day, hour, ch="instagram", book="014"):
    return Booked(datetime(2026, 12, day, hour, tzinfo=ET), ch, book)


def test_slots_three_a_day_three_hours_apart_same_book_four_days():
    when = datetime(2026, 12, 8, 13, tzinfo=ET)
    assert checks.slots_ok([], when, ["instagram"], "019", HARD) == []
    three = [at(8, 1), at(8, 5), at(8, 22)]
    assert any("already 3 posts" in r for r in checks.slots_ok(three, when, ["instagram"], "019", HARD))
    assert any("3 h" in r for r in checks.slots_ok([at(8, 11)], when, ["instagram"], "019", HARD))
    assert checks.slots_ok([at(8, 9)], when, ["instagram"], "019", HARD) == []
    assert any("014 posted within 4 days" in r for r in checks.slots_ok([at(5, 13)], when, ["instagram"], "014", HARD))
    assert checks.slots_ok([at(3, 13)], when, ["instagram"], "014", HARD) == []
    assert checks.slots_ok([at(8, 11, "tiktok")], when, ["instagram"], "019", HARD) == []  # another channel's post does not count


def add_asset(conn, aid, spec, status="booked", sha="s1"):
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,tags,status) VALUES(?,?,?,?,?,?)",
                 (aid, "demo", "reel", "m1", json.dumps({"spec": spec, "sha": sha}), status))


SPEC = {"book": "014-x", "chapter": 1, "format": "promo", "hook_text": "Work hard where people can see."}


def test_not_reupload_by_bytes_or_by_book_chapter_format_and_hook(conn):
    add_asset(conn, "old", SPEC, "booked", "same")
    add_asset(conn, "new-bytes", {**SPEC, "hook_text": "Another hook."}, "checked", "same")
    add_asset(conn, "new-hook", {**SPEC, "hook_text": "WORK  hard where people can see."}, "checked", "other")
    add_asset(conn, "fresh", {**SPEC, "hook_text": "A new opening."}, "checked", "third")
    add_asset(conn, "old-unbooked", {**SPEC, "hook_text": "A new opening."}, "held", "third")  # never posted: no clash
    assert "same cut as old" in checks.not_reupload(conn, "demo", "new-bytes")[0]
    assert "same cut as old" in checks.not_reupload(conn, "demo", "new-hook")[0]
    assert checks.not_reupload(conn, "demo", "fresh") == []
    conn.execute("INSERT INTO post(id,app,asset_id,channel,status) VALUES('p','demo','old-unbooked','instagram','posted')")
    assert "same cut as old-unbooked" in checks.not_reupload(conn, "demo", "fresh")[0]


def test_facts_allowed_reads_claim_rows(conn):
    db.set_fact(conn, "demo", "claim", "start free with a preview", True, db.iso(), "owner")
    assert checks.facts_allowed(conn, "demo") == ["start free with a preview"]
