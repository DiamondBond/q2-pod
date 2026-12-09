"""Host-side decoder/encoder and atomic selection smoke test (requires Pillow and clang)."""
from pathlib import Path
import subprocess
import tempfile
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]

with tempfile.TemporaryDirectory(prefix="q2-animation-") as directory:
    work = Path(directory)
    data = work / "data"
    data.mkdir()
    preview = work / "preview"
    tool = work / "animprep"
    subprocess.run([
        "clang", "-std=c11", "-O2", "-ffreestanding", "-fno-builtin",
        f'-DQ2_ANIM_TMP="{preview}"', f'-DQ2_ANIM_DATA="{data}"',
        str(ROOT / "patch/animprep.c"), "-o", str(tool)
    ], check=True)
    def run(*args, ok=True):
        r = subprocess.run([str(tool), *map(str, args)])
        assert (r.returncode == 0) == ok, (args, r.returncode)

    frames = []
    for x in (12, 70, 120):
        img = Image.new("RGB", (375, 320), "black")
        ImageDraw.Draw(img).rectangle((x, 25, x+50, 75), fill="white")
        frames.append(img)
    gif = work / "animation.gif"
    frames[0].save(gif, save_all=True, append_images=frames[1:], duration=100, loop=0)
    thumb = work / "thumb.jpg"
    run("--thumbnail", gif, thumb)
    with Image.open(thumb) as img:
        assert img.size == (114,98) and img.mode == "RGB"
        img.load()
    run("--preview", gif)
    assert (preview / "count").read_text() == "03"
    for i in range(3):
        with Image.open(preview / f"preview-{i:03}.jpg") as img:
            assert img.size == (224, 192) and img.mode == "RGB"
            img.load()
    assert not list(preview.glob("boot-*.jpg"))
    assert not (data / "startup-choice").exists()
    run("--select", gif)
    choice = (data / "startup-choice").read_text()
    assert choice == f"a\n{gif}"
    assert (data / "startup-a/boot-002.jpg").exists()
    with Image.open(data / "startup-a/boot-000.jpg") as img:
        assert img.size == (320, 375) and img.mode == "RGB"
        assert img.getpixel((270, 30))[0] > 180
        assert img.getpixel((30, 270))[0] < 70
    invalid = work / "invalid.gif"
    invalid.write_bytes(b"GIF89a")
    run("--preview", invalid, ok=False)
    run("--select", invalid, ok=False)
    assert (data / "startup-choice").read_text() == choice
    run("--preview", gif)
    run("--select", gif)
    assert (data / "startup-choice").read_text() == f"b\n{gif}"
    assert (data / "startup-b/fps").read_text() == "10\n"
    long_gif = work / "long.gif"
    frames[0].save(long_gif, save_all=True, append_images=frames[1:], duration=1000, loop=0)
    run("--preview", long_gif)
    assert (preview / "count").read_text() == "30"
    assert not list(preview.glob("boot-*.jpg"))
    run("--select", long_gif)
    assert (data / "startup-a/boot-029.jpg").exists()
    run("--default")
    assert (data / "startup-choice").read_text() == "default\n"
print("Native animation preview, JPEG dimensions, rotation, selection and fallback passed.")
