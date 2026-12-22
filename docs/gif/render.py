#!/usr/bin/env python3
"""Render docs/architecture.gif from docs/gif/architecture.html.

Needs Playwright (Chromium) and ffmpeg. Deterministic: each frame calls render(t) in the page, then screenshots it.
    pip install playwright && playwright install chromium
    CHROME=/path/to/chrome (optional)
    python docs/gif/render.py            # writes docs/architecture.gif
    python docs/gif/render.py --frames 2.0 7.5 12   # only PNGs of those moments, into /tmp/caagif-frames
"""
import argparse, os, pathlib, shutil, subprocess, tempfile

HERE = pathlib.Path(__file__).resolve().parent
HTML = HERE / "architecture.html"
OUT = HERE.parent / "architecture.gif"
STEP = 0.08  # seconds per frame (80 ms)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", nargs="*", type=float, help="only render PNGs at these times (s)")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    from playwright.sync_api import sync_playwright
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="caagif-"))
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get("CHROME") or None)  # CHROME=/usr/bin/google-chrome to use a system browser
        pg = b.new_page(viewport={"width": 1280, "height": 600}, device_scale_factor=1)
        pg.add_init_script("window.__RENDER__ = true")
        pg.goto(HTML.as_uri())
        pg.wait_for_function("window.render && document.fonts.status === 'loaded'")
        total = pg.evaluate("window.TOTAL")
        times = a.frames if a.frames is not None else [i * STEP for i in range(int(round(total / STEP)))]
        for n, t in enumerate(times):
            pg.evaluate(f"render({t})")
            pg.screenshot(path=str(tmp / f"f{n:04d}.png"))
        b.close()
    if a.frames is not None:
        dst = pathlib.Path("/tmp/caagif-frames"); dst.mkdir(exist_ok=True)
        for f in sorted(tmp.glob("*.png")): shutil.move(str(f), dst / f.name)
        print("frames in", dst); return
    pal = tmp / "pal.png"
    fps = f"{1/STEP:g}"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-framerate", fps, "-i", str(tmp / "f%04d.png"),
                    "-vf", "palettegen=max_colors=128:stats_mode=full", str(pal)], check=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-framerate", fps, "-i", str(tmp / "f%04d.png"), "-i", str(pal),
                    "-lavfi", "paletteuse=dither=none:diff_mode=rectangle", "-loop", "0", a.out], check=True)
    shutil.rmtree(tmp)
    print(a.out, pathlib.Path(a.out).stat().st_size, "bytes,", len(times), "frames")


if __name__ == "__main__":
    main()
