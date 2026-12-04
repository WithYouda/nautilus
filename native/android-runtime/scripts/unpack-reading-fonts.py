"""Expand the offline web fonts to formats supported by Android Typeface."""
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "frontend/public/reading-fonts"


def unpack(name, destination):
    try:
        from fontTools.ttLib.woff2 import decompress
        import brotli
    except ImportError:
        sys.path.insert(0, str(ROOT / "tmp/nautilus-v82/font-tools"))
        from fontTools.ttLib.woff2 import decompress

    temporary = destination / (name + ".sfnt")
    decompress(SOURCE / (name + ".woff2"), temporary)
    with temporary.open("rb") as font:
        suffix = ".otf" if font.read(4) == b"OTTO" else ".ttf"
    temporary.replace(destination / (name + suffix))


if __name__ == "__main__":
    destination = Path(sys.argv[1]) / "reading-fonts"
    destination.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(3) as pool:
        jobs = [pool.submit(unpack, name, destination) for name in ("serif", "wenkai", "fangsong")]
        for job in jobs:
            job.result()
    for name in ("Serif", "WenKai", "Fangsong"):
        shutil.copyfile(SOURCE / (name + "-LICENSE.txt"), destination / (name + "-LICENSE.txt"))
