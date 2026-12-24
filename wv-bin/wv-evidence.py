#!/usr/bin/env python3
"""wv-evidence.py <ticket folder> [--dry]

One evidence file per check. A check that was photographed several times (E-5.png, E-5-about.png, E-5-about-390.png) becomes ONE labelled
sheet, E-5.png; its separate logs (E-9-build.log, E-9-lint.log) become ONE E-9.log with a heading per part. Links to the parts in results.json,
results.md and evidence/tester-results.json follow. A file that proves several checks (E-5-6-browser.log) is left alone.
The parts are kept in ~/.workov/history/evidence-parts/, so running it again after one screenshot was retaken rebuilds the whole sheet.
A sheet stays under 2 MB: land.cjs does not push bigger files. Needs Pillow for images; without it the images stay as they are (exit 3)."""
import hashlib
import io
import re
import shutil
import sys
from pathlib import Path

IMAGES = {".png", ".jpg", ".jpeg", ".webp"}
LOGS = {".log", ".txt"}
MAX_BYTES = 1_900_000
NAME = re.compile(r"^(E-\d+)(?:-(.+))?$")
SHARED = re.compile(r"^\d{1,2}(?:-|$)")  # E-5-6-browser: checks 5 and 6 (a width such as 390 has three digits)
SHEET = "wv-evidence-sheet"


def is_merged(f):
    """True for a file this tool wrote: it is rebuilt from its parts, never used as one."""
    try:
        if f.suffix.lower() in LOGS:
            return f.read_bytes().startswith(SHEET.encode())
        if f.suffix.lower() == ".png":
            from PIL import Image
            with Image.open(f) as im:
                return SHEET in im.info
    except Exception:
        pass
    return False


def groups(ev, store):
    """{(check id, 'image'|'log'): {part file name: path}}; what is in the evidence folder replaces the stored part of the same name."""
    out = {}
    for d in (store, ev):
        for f in sorted(d.iterdir()) if d.is_dir() else []:
            m = NAME.match(f.stem)
            kind = "image" if f.suffix.lower() in IMAGES else "log" if f.suffix.lower() in LOGS else None
            if not f.is_file() or not m or not kind or (m.group(2) and SHARED.match(m.group(2))) or (d == ev and is_merged(f)):
                continue
            out.setdefault((m.group(1), kind), {})[f.name] = f
    return out


def label(check, name):
    rest = Path(name).stem[len(check):].strip("-").replace("-", " ")
    return re.sub(r"\b(\d{3,4})$", r"\1 px", rest) or "main"


def sheet(check, parts):
    from PIL import Image, ImageDraw, ImageFont
    from PIL.PngImagePlugin import PngInfo
    shots = []
    for name, f in parts.items():
        with Image.open(f) as im:
            shots.append((label(check, name), im.convert("RGB")))
    shots.sort(key=lambda s: (s[1].width < 700, s[0] != "main", s[0]))  # wide screens first, then phones
    pad, head = 24, 44
    font = ImageFont.load_default(size=22)
    info = PngInfo()
    info.add_text(SHEET, "1")
    data = b""
    for zoom in (1.0, .85, .7, .6, .5, .42, .35, .28):
        tall = int(2600 * zoom)
        cells = []  # (label, "2/3", column image); a long page continues in the next column instead of being cut or shrunk away
        for text, im in shots:
            w = int(min(im.width, 760 if im.width >= 700 else 340) * zoom)
            im = im.resize((w, max(1, round(im.height * w / im.width))), Image.LANCZOS)
            n = -(-im.height // tall)
            for i in range(n):
                cells.append((text, f" {i + 1}/{n}" if n > 1 else "", im.crop((0, i * tall, w, min(im.height, (i + 1) * tall)))))
        limit = max(max(c.width for *_, c in cells) + 2 * pad, int(4200 * zoom))
        rows, x = [[]], pad
        for c in cells:
            if rows[-1] and x + c[2].width + pad > limit:
                rows.append([])
                x = pad
            rows[-1].append(c)
            x += c[2].width + pad
        width = max(sum(c.width + pad for *_, c in r) + pad for r in rows)
        height = sum(max(c.height for *_, c in r) + head + pad for r in rows) + pad
        page = Image.new("RGB", (width, height), "#d9dbe0")
        draw = ImageDraw.Draw(page)
        y = pad
        for r in rows:
            x = pad
            for text, part, c in r:
                t = check + "  " + text
                while len(t) > 4 and draw.textlength(t + part, font=font) > c.width:
                    t = t[:-2].rstrip(". ") + "."
                draw.text((x, y + 6), t + part, fill="#15171c", font=font)
                page.paste(c, (x, y + head))
                x += c.width + pad
            y += max(c.height for *_, c in r) + head + pad
        buf = io.BytesIO()
        page.quantize(256, dither=Image.Dither.NONE).save(buf, "PNG", optimize=True, pnginfo=info)
        data = buf.getvalue()
        if len(data) <= MAX_BYTES:
            return data
    raise ValueError(f"{check}: the sheet is still {len(data) // 1024} KB")


def joined(check, parts):
    out = [f"{SHEET}: {check}, {len(parts)} outputs in one file"]
    for name in sorted(parts, key=lambda n: (Path(n).stem != check, n)):
        out.append(f"\n===== {label(check, name)} =====\n" + parts[name].read_text(encoding="utf-8", errors="replace").rstrip())
    return ("\n".join(out) + "\n").encode("utf-8")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry" in sys.argv
    if len(args) != 1:
        print(__doc__)
        return 2
    t = Path(args[0]).resolve()
    ev = t / "evidence"
    if not ev.is_dir():
        print("no evidence folder in " + str(t))
        return 0
    # the same ticket has one store, whether the tool runs in the project's folder or in the ticket's worktree
    root = t.parents[2] if t.parent.name == "tickets" else t.parent
    project = re.sub(r"-tickets$", "", root.parent.name, flags=re.I) if root.parent.name.lower().endswith("-tickets") else root.name
    group = root.parents[1].name if root.parent.name.lower().endswith("-tickets") else root.parent.name
    store = Path.home() / ".workov" / "history" / "evidence-parts" / group.lower() / project.lower() / t.name
    moved, code = {}, 0
    for (check, kind), parts in sorted(groups(ev, store).items()):
        if len(parts) < 2 or not any(p.parent == ev for p in parts.values()):
            continue
        out = ev / (check + (".png" if kind == "image" else ".log"))
        try:
            data = sheet(check, parts) if kind == "image" else joined(check, parts)
        except ImportError:
            print("Pillow is not installed (python -m pip install pillow): the images of " + check + " stay separate", file=sys.stderr)
            code = 3
            continue
        except Exception as e:
            print(f"{check}: not merged, its files are unchanged ({e})", file=sys.stderr)
            code = 1
            continue
        print(f"{'would merge' if dry else 'merged'} {len(parts)} files into {out.name} ({len(data) // 1024} KB)")
        if dry:
            continue
        store.mkdir(parents=True, exist_ok=True)
        for name, f in parts.items():
            if f.parent == ev:
                shutil.copy2(f, store / name)
                if hashlib.sha256(f.read_bytes()).digest() != hashlib.sha256((store / name).read_bytes()).digest():
                    raise OSError("could not keep a copy of " + name)
            if name != out.name:
                moved["evidence/" + name] = "evidence/" + out.name
        out.write_bytes(data)
        for name, f in parts.items():
            if f.parent == ev and f != out:
                f.unlink()
    if moved:
        rx = re.compile("|".join(re.escape(k) + r"(?![\w.-])" for k in sorted(moved, key=len, reverse=True)))
        for f in (t / "results.json", t / "results.md", ev / "tester-results.json"):
            if f.is_file():
                old = f.read_bytes().decode("utf-8")
                new = rx.sub(lambda m: moved[m.group(0)], old)
                if new != old:
                    f.write_bytes(new.encode("utf-8"))
    return code


if __name__ == "__main__":
    sys.exit(main())
