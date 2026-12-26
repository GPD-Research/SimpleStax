import json
import sys
from pathlib import Path

import numpy as np

from simplestax.engines import planetary, pss
from simplestax.finish import auto_settings, finish, measure
from simplestax.frames import FrameInfo, read_info
from simplestax.output import read_fits
from simplestax.stacking import FrameGroup, StackJob
from simplestax.ui.frame_picker import raw_files


def fits16(rgb: np.ndarray) -> bytes:
    """A 16-bit FITS laid out the way PSS writes it: signed with BZERO, bottom row first."""
    n, h, w = rgb.shape
    cards = [
        "SIMPLE  =                    T",
        "BITPIX  =                   16",
        "NAXIS   =                    3",
        f"NAXIS1  = {w:>20}",
        f"NAXIS2  = {h:>20}",
        f"NAXIS3  = {n:>20}",
        "BSCALE  =                    1",
        "BZERO   =                32768",
        "END",
    ]
    header = "".join(c.ljust(80) for c in cards).ljust(2880).encode()
    data = (rgb[:, ::-1, :].astype(np.int32) - 32768).astype(">i2").tobytes()
    return header + data + b"\0" * (-len(data) % 2880)


def disc(h: int = 60, w: int = 80) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w]
    planet = np.hypot(yy - h / 2, xx - w / 2) < 20
    rgb = np.stack([planet * 50000.0, planet * 45000.0, planet * 35000.0]) + 600
    rgb[:, :10, :10] = 2000  # a marker in the top-left corner
    return rgb


def fake_pss(tmp_path: Path, monkeypatch, fail: bool = False) -> Path:
    stack = tmp_path / "stack16.fits"
    stack.write_bytes(fits16(disc()))
    script = tmp_path / "PlanetarySystemStacker"
    script.write_text(
        f"#!{sys.executable}\n"
        "import shutil, sys\n"
        "from pathlib import Path\n"
        f"stages = {list(pss.STAGES)!r}\n"
        "for s in stages: print('+++ Start ' + s + ' +++', flush=True)\n"
        + ("sys.exit(3)\n" if fail else "")
        + "src = Path(sys.argv[1])\n"
        f"shutil.copy({str(stack)!r}, src.with_name(src.stem + '_pss.fits'))\n"
    )
    script.chmod(0o755)
    monkeypatch.setenv(pss.ENV_OVERRIDE, str(script))
    return script


def job(tmp_path: Path, *videos: str) -> StackJob:
    for name in videos:
        (tmp_path / name).write_bytes(b"video")
    lights = [str(tmp_path / name) for name in videos]
    return StackJob([FrameGroup("2026-10-21", lights)], str(tmp_path / "out"), subject="jupiter")


def test_read_fits_reads_pss_16_bit_the_right_way_up(tmp_path):
    path = tmp_path / "p.fits"
    path.write_bytes(fits16(disc()))
    rgb = read_fits(path)
    assert rgb.shape == (3, 60, 80)
    assert np.allclose(rgb[:, 5, 5], 2000) and np.allclose(rgb[0, 30, 40], 50600)


def test_engine_stacks_each_video_and_saves_it_for_finish(tmp_path, monkeypatch):
    fake_pss(tmp_path, monkeypatch)
    extracted: list[str] = []

    def fake_extract(src: Path, folder: Path, progress) -> list[list[str]]:
        extracted.append(src.name)
        folder.mkdir(parents=True, exist_ok=True)
        progress(0.5, f"{src.name}: extracting frame 1/2")
        return []

    messages: list[dict] = []
    result = planetary.run(
        job(tmp_path, "jup1.ser", "jup2.mp4"), messages.append, extract_video=fake_extract
    )
    assert extracted == ["jup2.mp4"]  # .ser goes straight to PSS; .mp4 is pre-extracted
    assert result["engine"] == "planetary" and result["stacked"] == 2
    assert [Path(s["fits"]).name for s in result["stacks"]] == ["stack.fits", "stack_2.fits"]
    for name in ("stack.fits", "stack.tif", "stack_preview.png", "jup1_pss.fits", "jup2_pss.fits"):
        assert (tmp_path / "out" / name).exists()
    assert not (tmp_path / "jup1_pss.fits").exists()  # moved out of the library
    assert not any(p.name.startswith("pss-frames-") for p in (tmp_path / "out").iterdir())
    rgb = read_fits(Path(result["fits"]))
    assert np.isclose(float(rgb[0, 30, 40]), 50600 / 65535)
    progress = [m["progress"] for m in messages]
    assert progress == sorted(progress) and progress[-1] == 1.0
    assert any("extracting frame 1/2" in m["message"] for m in messages)
    assert any("aligning all frames" in m["message"] for m in messages)


def test_engine_reports_failed_videos(tmp_path, monkeypatch):
    fake_pss(tmp_path, monkeypatch, fail=True)
    try:
        planetary.run(job(tmp_path, "bad.ser"), lambda m: None)
    except planetary.EngineError as error:
        assert "bad" in str(error) or "PSS" in str(error)
    else:
        raise AssertionError("expected an EngineError")


def test_prepare_video_decodes_and_centres_drifting_frames_with_ffmpeg(tmp_path):
    import shutil
    import subprocess

    import pytest
    import tifffile

    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("ffmpeg/ffprobe not installed")

    # Build a 4-frame 320x240 MP4 with a bright crescent drifting across the frame.
    h, w = 240, 320
    yy, xx = np.mgrid[0:h, 0:w]
    frames = bytearray()
    for i in range(4):
        cy, cx = 110 + 8 * i, 130 + 12 * i
        disc_mask = np.hypot(yy - cy, xx - cx) < 22
        crescent = disc_mask & (xx >= cx)
        frame = np.full((h, w, 3), 8, np.uint8)
        frame[crescent] = (210, 205, 195)
        frames.extend(frame.tobytes())

    video = tmp_path / "moon.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{w}x{h}",
            "-r",
            "24",
            "-i",
            "-",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ],
        input=bytes(frames),
        check=True,
    )

    seen: list[tuple[float, str]] = []
    skipped = planetary.prepare_video(video, tmp_path / "frames", lambda f, m: seen.append((f, m)))
    assert skipped == []
    written = sorted((tmp_path / "frames").iterdir())
    assert len(written) == 4
    assert [f for f, _ in seen] == sorted(f for f, _ in seen)
    assert any("extracting frame 1/4" in m for _, m in seen)
    for path in written:
        img = tifffile.imread(path)
        assert img.shape == (128, 128, 3) and img.dtype == np.uint8
        assert img[64, 64].mean() > 150 and img[2, 2].mean() < 30  # centred, dark sky


def test_prepare_video_without_ffmpeg_explains_how_to_install(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda _name: None)
    video = tmp_path / "moon.mp4"
    video.write_bytes(b"video")
    try:
        planetary.prepare_video(video, tmp_path / "frames", lambda f, m: None)
    except planetary.EngineError as error:
        assert "ffmpeg" in str(error)
    else:
        raise AssertionError("expected an EngineError")


def test_pick_video_stream_prefers_default_non_thumbnail_track():
    streams = [
        {"index": 0, "disposition": {"default": 0, "attached_pic": 1}},
        {"index": 1, "disposition": {"default": 0, "attached_pic": 0}},
        {"index": 2, "disposition": {"default": 1, "attached_pic": 0}},
    ]
    assert planetary._pick_video_stream(streams)["index"] == 2


def test_engine_without_pss_says_how_to_get_it(tmp_path, monkeypatch):
    monkeypatch.setenv(pss.ENV_OVERRIDE, str(tmp_path / "missing"))
    lines: list[str] = []
    monkeypatch.setattr("builtins.print", lambda text, **kw: lines.append(text))
    path = tmp_path / "job.json"
    path.write_text(job(tmp_path, "j.avi").to_json())
    assert planetary.main([str(path)]) == 1
    assert "Install PSS" in json.loads(lines[-1])["error"]


def test_only_video_or_image_flats_go_to_pss(tmp_path):
    j = job(tmp_path, "j.avi")
    j.groups[0].flats = ["/n/f1.ARW", "/n/flat.ser"]
    assert planetary.flat_for(j) == Path("/n/flat.ser")
    j.groups[0].flats = ["/n/f1.ARW"]
    assert planetary.flat_for(j) is None


def test_install_steps_keep_pss_in_its_own_venv(tmp_path):
    steps = planetary.install_steps("/usr/bin/python3", tmp_path / "venv")
    assert steps[0][1] == ["/usr/bin/python3", "-m", "venv", "--clear", str(tmp_path / "venv")]
    assert "--no-deps" in steps[1][1] and "planetary-system-stacker" in steps[1][1]
    assert all(cmd[0] == str(tmp_path / "venv" / "bin" / "python") for _, cmd in steps[1:])


def test_videos_are_listed_and_have_no_exif(tmp_path):
    for name in ("a.ARW", "b.mp4", "c.SER", "notes.txt"):
        (tmp_path / name).write_bytes(b"x")
    assert [p.name for p in raw_files(tmp_path)] == ["a.ARW", "b.mp4", "c.SER"]
    assert read_info(tmp_path / "b.mp4", tags=lambda p: 1 / 0) == FrameInfo()


def test_planetary_finish_keeps_tones_and_colour_and_sharpens():
    rng = np.random.default_rng(0)
    rgb = disc().astype(np.float32) / 65535 + rng.normal(0, 0.002, (3, 60, 80)).astype(np.float32)
    m = measure(rgb)
    s = auto_settings(rgb, m, "planetary")
    assert s.colour_balance == 0 and s.sharpen > 0 and s.scnr == 0
    out = finish(rgb, s, m)
    r, g, b = out[:, 30, 40]
    assert r > g > b  # the planet's own colour survives
    assert float(np.median(out)) < 0.1  # the sky stays dark


PATTERN = np.array([[0, 1], [1, 2]], np.int8)  # RGGB


def raw_planet(dy: float = 0, dx: float = 0, radius: float = 18, h: int = 240, w: int = 320):
    from simplestax.cfa import CfaFrame

    yy, xx = np.mgrid[0:h, 0:w]
    planet = np.hypot(yy - h / 2 - dy, xx - w / 2 - dx) < radius
    img = 600 + planet * 8000.0
    img[::2, ::2] += planet[::2, ::2] * 2000.0  # red sites: a warm planet
    frame = CfaFrame(
        img.astype(np.float32),
        PATTERN,
        np.full((2, 2), 512, np.float32),
        16383.0,
        np.ones(3, np.float32),
    )
    return frame


def test_bright_object_finds_the_planet():
    from simplestax.cfa import demosaic

    rgb = demosaic(raw_planet(dy=20, dx=-30).data - 512, PATTERN)
    cy, cx, size = planetary.bright_object(rgb)
    assert abs(cy - 140) < 1.5 and abs(cx - 130) < 1.5 and 34 <= size <= 40


def test_bright_object_finds_a_tiny_planet_in_4k():
    # A ~12 px Saturn in a 4K frame is <0.01% of pixels and would fall below the 99.99th percentile.
    # A saturated hot pixel must not hide a fainter planet.
    rgb = np.full((3, 2160, 3840), 500.0, np.float32)
    rgb[:, 900:912, 1700:1712] = 650.0
    rgb[:, 0, 0] = 16383.0
    found = planetary.bright_object(rgb)
    assert found is not None
    cy, cx, size = found
    assert abs(cy - 906) < 6 and abs(cx - 1706) < 6 and size >= 6


def test_bright_object_finds_a_thin_crescent_in_4k():
    rgb = np.full((3, 2160, 3840), 8, np.uint8)
    rgb[:, 600:645:3, 1200:1203] = 200
    found = planetary.bright_object(rgb)
    assert found is not None
    cy, cx, _size = found
    assert abs(cy - 621) < 6 and abs(cx - 1201) < 6


def test_burst_frames_are_calibrated_cropped_and_centred(tmp_path):
    import tifffile

    from simplestax.engines.deepsky import Masters

    frames = {f"b{i}.ARW": raw_planet(dy=3 * i, dx=-2 * i) for i in range(4)}
    frames["blank.ARW"] = raw_planet(radius=0)
    paths = [Path(name) for name in frames]
    colour, skipped = planetary.prepare_burst(
        paths, Masters(None, None), lambda p: frames[p.name], tmp_path / "f", lambda f, m: None
    )
    assert np.allclose(colour, np.eye(3)) and [s[0] for s in skipped] == ["blank.ARW"]
    written = sorted((tmp_path / "f").iterdir())
    assert len(written) == 4
    for path in written:
        image = tifffile.imread(path)
        assert image.shape == (128, 128, 3) and image.dtype == np.uint16
        assert (
            image[64, 64, 0] > image[64, 64, 1] > 0 and image[2, 2, 1] < 1000
        )  # centred, dark sky


def test_engine_stacks_a_raw_burst_through_pss(tmp_path, monkeypatch):
    fake_pss(tmp_path, monkeypatch)
    frames = {f"b{i}.ARW": raw_planet(dx=i) for i in range(3)}
    j = StackJob(
        [FrameGroup("2026-10-21", [str(tmp_path / n) for n in frames])], str(tmp_path / "out")
    )
    messages: list[dict] = []
    result = planetary.run(j, messages.append, reader=lambda p: frames[p.name])
    assert result["stacked"] == 1 and result["stacks"][0]["video"] == "RAW burst 2026-10-21"
    assert not (tmp_path / "out" / "pss-frames-2026-10-21").exists()  # big TIFFs cleaned up
    assert (tmp_path / "out" / "pss-frames-2026-10-21_pss.fits").exists()
    progress = [m["progress"] for m in messages]
    assert progress == sorted(progress) and progress[-1] == 1.0
    assert any("calibrating b0.ARW" in m["message"] for m in messages)


def test_lunar_aligns_on_surface_detail_and_planets_on_the_disc():
    assert planetary.stabilisation(StackJob([], "", workflow="lunar")) == "Surface"
    assert planetary.stabilisation(StackJob([], "", workflow="planetary")) == "Planet"
    assert StackJob.from_json(StackJob([], "o", workflow="lunar").to_json()).workflow == "lunar"


def test_a_moon_bigger_than_the_frame_keeps_the_whole_frame():
    assert planetary.crop_size(40, (240, 320)) == (128, 128)
    assert planetary.crop_size(150, (240, 320)) == (240, 240)
    assert planetary.crop_size(400, (240, 320)) == (240, 320)
    rgb = np.zeros((3, 240, 320), np.float32)
    assert planetary.crop(rgb, (10, 300), (128, 128)).shape == (3, 128, 128)


def test_lunar_finish_neutralises_the_grey_disc():
    rgb = disc().astype(np.float32) / 65535
    m = measure(rgb)
    lunar, planet = auto_settings(rgb, m, "lunar"), auto_settings(rgb, m, "planetary")
    assert lunar.colour_balance == 1.0 and planet.colour_balance == 0.0
    assert lunar.sharpen > planet.sharpen and lunar.saturation == 1.0


def test_a_moon_filling_most_of_the_frame_is_found_whole():
    yy, xx = np.mgrid[0:240, 0:320]
    moon = np.hypot(yy - 120, xx - 300) < 260
    texture = 0.6 + 0.3 * np.sin(xx / 7.0) * np.sin(yy / 5.0)
    rgb = np.repeat((moon * texture * 5000.0)[None], 3, axis=0).astype(np.float32)
    cy, cx, size = planetary.bright_object(rgb)
    assert size >= 230 and planetary.crop_size(size, (240, 320)) == (240, 320)


def test_mts_m2ts_mkv_are_recognised_and_pre_extracted():
    from simplestax.frames import FRAME_SUFFIXES, VIDEO_SUFFIXES

    for ext in (".mts", ".m2ts", ".mkv"):
        assert ext in VIDEO_SUFFIXES
        assert ext in FRAME_SUFFIXES
        assert ext in planetary.EXTRACT_VIDEO_SUFFIXES
    assert ".ser" not in planetary.EXTRACT_VIDEO_SUFFIXES


def test_system_env_strips_pyinstaller_ld_library_path(monkeypatch):
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/simplestax/_internal")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "")
    env = planetary._system_env()
    assert "LD_LIBRARY_PATH" not in env and "LD_LIBRARY_PATH_ORIG" not in env

    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/custom/lib")
    env2 = planetary._system_env()
    assert env2["LD_LIBRARY_PATH"] == "/custom/lib" and "LD_LIBRARY_PATH_ORIG" not in env2


def test_frame_sharpness_ranks_sharp_above_blurred():
    from scipy import ndimage

    yy, xx = np.mgrid[0:128, 0:128]
    sharp = np.repeat((((xx // 8 + yy // 8) % 2) * 200).astype(np.uint8)[..., None], 3, axis=2)
    blurred = ndimage.gaussian_filter(sharp, sigma=(4.0, 4.0, 0.0))
    assert planetary.frame_sharpness(sharp) > planetary.frame_sharpness(blurred) * 5


def test_extract_preview_ranks_frames_and_writes_thumbnails(tmp_path, monkeypatch):
    import tifffile

    clip = tmp_path / "moon.mts"
    clip.write_bytes(b"mts")
    out = tmp_path / "out"

    def fake_prepare(video, folder, progress, ffmpeg=None, ffprobe=None):
        folder.mkdir(parents=True, exist_ok=True)
        # Frame 1: flat grey (blurry), Frame 2: crisp checkerboard (sharpest)
        flat = np.full((64, 64, 3), 120, dtype=np.uint8)
        yy, xx = np.mgrid[0:64, 0:64]
        crisp = np.repeat((((xx // 4 + yy // 4) % 2) * 220).astype(np.uint8)[..., None], 3, axis=2)
        tifffile.imwrite(folder / "frame_00001.tif", flat)
        tifffile.imwrite(folder / "frame_00002.tif", crisp)
        progress(1.0, "done")
        return []

    monkeypatch.setattr(planetary, "prepare_video", fake_prepare)
    events = []
    result = planetary.extract_preview(clip, out, events.append, top_n=2)
    assert result["extracted"] == 2 and not result["direct"]
    assert result["thumbnails"][0]["frame"] == "frame_00002.tif"
    assert Path(result["thumbnails"][0]["path"]).exists()

    ser = tmp_path / "saturn.ser"
    ser.write_bytes(b"ser")
    ser_res = planetary.extract_preview(ser, out, events.append)
    assert ser_res["direct"] is True and ser_res["frames_dir"] == str(ser)


def test_planetary_run_accepts_pre_extracted_folder_and_stack_percent(tmp_path):
    frames_dir = tmp_path / "extracted"
    frames_dir.mkdir()
    (frames_dir / "frame_00001.tif").write_bytes(b"tif")
    template = tmp_path / "stack16.fits"
    template.write_bytes(fits16(disc()))
    args_log = tmp_path / "pss_args.txt"
    fake = tmp_path / "fake-pss"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import shutil, sys\n"
        "from pathlib import Path\n"
        f"Path({str(args_log)!r}).write_text(' '.join(sys.argv[1:]))\n"
        "src = Path(sys.argv[1])\n"
        f"shutil.copyfile({str(template)!r}, src.parent / f'{{src.name}}_pss.fits')\n"
    )
    fake.chmod(0o755)
    job = StackJob(
        groups=[FrameGroup("video", [str(frames_dir)])],
        output=str(tmp_path / "out"),
        subject="Moon",
        workflow="lunar",
        stack_percent=25,
    )
    result = planetary.run(job, lambda _m: None, executable=str(fake))
    assert result["stack_percent"] == 25
    assert "-s 25" in args_log.read_text()
    assert frames_dir.exists()  # pre-extracted preview folder is preserved for re-stacking
