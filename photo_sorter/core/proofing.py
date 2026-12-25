"""
Client proofing: a self-contained web gallery your client opens in any browser
(from a USB stick, a zip, or any web host) to heart the photos they want, and
the way back in - paste or open the list they send you and those photos get
marked as picks, a colour label or stars.

The gallery is plain HTML + JS with no server: hearts are remembered in the
client's browser, and "Send my selection" copies, downloads or e-mails the
list of file names.
"""

from __future__ import annotations

import html
import json
import re
import secrets
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image

from .library import FLAG_PICK, Library, Photo
from .web_export import WebExportOptions, export_web

THUMB_EDGE = 480
SELECTION_HEADER = "Photo selection"


@dataclass
class GalleryOptions:
    destination: Path
    title: str = "Photos"
    long_edge: int = 1600
    quality: int = 85
    watermark: str = ""
    email: str = ""  # where "E-mail my selection" sends the list (optional)
    message: str = ""  # a line shown under the title
    apply_edits: bool = True
    make_zip: bool = False
    artist: str = ""
    copyright: str = ""


def make_gallery(lib: Library, photos: Sequence[Photo], opts: GalleryOptions,
                 progress_cb: Optional[Callable[[int, int, str], None]] = None,
                 should_stop: Callable[[], bool] = lambda: False) -> Tuple[Path, int, List[str]]:
    """Write the gallery into ``opts.destination``. Returns (index.html path, photos written, errors)."""
    dest = Path(opts.destination)
    img_dir = dest / "images"
    thumb_dir = dest / "thumbs"
    img_dir.mkdir(parents=True, exist_ok=True)
    thumb_dir.mkdir(parents=True, exist_ok=True)
    total = len(photos)

    def prog(i, n, name):
        if progress_cb:
            progress_cb(i, n + max(1, n // 10), name)

    wopts = WebExportOptions(destination=img_dir, long_edge=opts.long_edge, quality=opts.quality, sharpen=True,
                             keep_exif=False, watermark=opts.watermark, apply_edits=opts.apply_edits,
                             artist=opts.artist, copyright=opts.copyright)
    n, journal, errors = export_web(lib, photos, wopts, prog, should_stop)
    written = [Path(e.dst) for e in journal.entries if e.status == "done"]
    items = []
    for i, out in enumerate(written, start=1):
        try:
            with Image.open(out) as im:
                w, h = im.size
                im.thumbnail((THUMB_EDGE, THUMB_EDGE))
                im.save(thumb_dir / out.name, "JPEG", quality=80)
        except OSError as e:
            errors.append(f"{out.name}: {e}")
            continue
        items.append({"f": out.name, "w": w, "h": h})
        if progress_cb:
            progress_cb(total + i * max(1, total // 10) // max(1, len(written)), total + max(1, total // 10), out.name)
    gid = secrets.token_hex(4)
    index = dest / "index.html"
    index.write_text(_html(opts, items, gid), encoding="utf-8")
    (dest / "README.txt").write_text(
        f"{opts.title}\n\nOpen index.html in a web browser. Tap the heart on the photos you'd like, then use "
        "'Send my selection'.\n", encoding="utf-8")
    if opts.make_zip and items:
        shutil.make_archive(str(dest), "zip", root_dir=str(dest.parent), base_dir=dest.name)
    return index, len(items), errors


# ---------------------------------------------------------------- reading the client's selection

_EXT = r"\.(?:jpe?g|png|tiff?|heic|webp|cr2|cr3|nef|arw|dng|raf|orf|rw2)"
_NAME_RE = re.compile(r"[^\s/\\:*?\"<>|,;]+" + _EXT, re.IGNORECASE)
_LINE_NAME_RE = re.compile(r"[\w\-. ()]+" + _EXT, re.IGNORECASE)  # a whole line that is one name (may have spaces)
_CAMERA_NAME_RE = re.compile(r"(?<![\w.])(?:[A-Za-z]{1,6}_?|_[A-Za-z]{2,4}_?)\d{3,6}(?![\w.])")  # IMG_0123, DSC01234
_NUMBER_RE = re.compile(r"(?<![\w.#])\d{3,6}(?![\w.])")  # "I love 0234 and 245"


def parse_selection(text: str) -> List[str]:
    """File stems found in whatever the client sent (the gallery's list, an e-mail, a Lightroom export...).

    Lines without an extension are accepted too when they look like a file name (e.g. 'IMG_0123').
    """
    stems: List[str] = []
    seen = set()
    for line in (text or "").splitlines():
        line = line.strip().strip("•-*·").strip()
        if not line or line.lower().startswith(SELECTION_HEADER.lower()):
            continue
        found = [line] if _LINE_NAME_RE.fullmatch(line) else _NAME_RE.findall(line)
        if not found and re.fullmatch(r"[\w\-. ()]{3,80}", line) and re.search(r"\d", line) and " " not in line:
            found = [line]
        if not found:
            # Free text ("loved IMG_0234 and 0245!"): camera-style names, then bare frame numbers.
            found = _CAMERA_NAME_RE.findall(line)
            rest = _CAMERA_NAME_RE.sub(" ", line)
            # (four-digit numbers that look like a year are left out: "our 2026 wedding")
            found += ["#" + n for n in _NUMBER_RE.findall(rest) if not (len(n) == 4 and 1950 <= int(n) <= 2100)]
        for name in found:
            stem = Path(name).stem if "." in name and not name.startswith("#") else name
            key = stem.lower()
            if key not in seen:
                seen.add(key)
                stems.append(stem)
    return stems


def match_selection(lib: Library, stems: Sequence[str]) -> Tuple[List[Photo], List[str]]:
    """Photos in ``lib`` whose file name matches each stem (exported names may have ' (1)' suffixes)."""
    by_stem: Dict[str, List[Photo]] = {}
    by_number: Dict[int, List[Photo]] = {}
    for p in lib.photos:
        by_stem.setdefault(p.stem.lower(), []).append(p)
        m = re.search(r"(\d+)\D*$", p.stem)
        if m:
            by_number.setdefault(int(m.group(1)), []).append(p)
    matched: List[Photo] = []
    missing: List[str] = []
    for stem in stems:
        key = stem.lower()
        if key.startswith("#"):
            hits = by_number.get(int(key[1:]))
            if hits and len(hits) > 1:
                hits = None  # a bare number that fits several photos is ambiguous
        else:
            hits = by_stem.get(key) or by_stem.get(re.sub(r"\s*\(\d+\)$", "", key))
        if hits:
            for p in hits:
                if p not in matched:
                    matched.append(p)
        else:
            missing.append(stem)
    return matched, missing


def apply_selection(lib: Library, photos: Sequence[Photo], action: str) -> None:
    """``action``: 'pick', 'label:<Colour>' or 'rating:<1-5>'."""
    if action == "pick":
        lib.set_flag(photos, FLAG_PICK)
    elif action.startswith("label:"):
        label = action.split(":", 1)[1]
        for p in photos:
            p.label = label
            p.touched = True
        lib.mark_dirty()
    elif action.startswith("rating:"):
        lib.set_rating(photos, int(action.split(":", 1)[1]))


# ---------------------------------------------------------------- the page

def _html(opts: GalleryOptions, items: List[dict], gid: str) -> str:
    data = json.dumps(items)
    title = html.escape(opts.title or "Photos")
    message = html.escape(opts.message)
    email = json.dumps(opts.email.strip())
    return (_TEMPLATE.replace("__TITLE__", title).replace("__MESSAGE__", message)
            .replace("__DATA__", data).replace("__GID__", gid).replace("__EMAIL__", email)
            .replace("__HEADER__", SELECTION_HEADER))


_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root { --bg:#111214; --panel:#1a1b1f; --text:#ececef; --mute:#9a9ca6; --acc:#e2a03f; --heart:#ff5a6e; }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--text); font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif; }
header { position:sticky; top:0; z-index:5; background:rgba(17,18,20,.92); backdrop-filter:blur(8px);
         display:flex; flex-wrap:wrap; gap:12px; align-items:center; padding:14px 20px; border-bottom:1px solid #26282e; }
h1 { font-size:20px; margin:0; font-weight:650; }
.sub { color:var(--mute); font-size:13px; }
.grow { flex:1; }
button { background:#26282e; color:var(--text); border:0; border-radius:8px; padding:9px 14px; font:inherit;
         cursor:pointer; }
button:hover { background:#30333a; }
button.acc { background:var(--acc); color:#16130d; font-weight:650; }
button.on { outline:2px solid var(--acc); }
.count { color:var(--heart); font-weight:650; }
main { padding:16px; display:grid; grid-template-columns:repeat(auto-fill, minmax(260px, 1fr)); gap:12px; }
.card { position:relative; border-radius:8px; overflow:hidden; background:var(--panel); aspect-ratio:3/2; }
.card img { display:block; width:100%; height:100%; object-fit:contain; cursor:zoom-in; }
.card .name { position:absolute; left:8px; bottom:8px; font-size:12px; color:#fff; text-shadow:0 1px 3px #000; opacity:.85; }
.heart { position:absolute; right:8px; bottom:8px; width:40px; height:40px; border-radius:50%; border:0;
         background:rgba(0,0,0,.45); display:grid; place-items:center; padding:0; }
.heart svg { width:22px; height:22px; fill:none; stroke:#fff; stroke-width:2; }
.liked .heart svg { fill:var(--heart); stroke:var(--heart); }
.liked { outline:3px solid var(--heart); }
.hidden { display:none; }
#box { position:fixed; inset:0; background:rgba(0,0,0,.94); z-index:10; display:none; align-items:center; justify-content:center; }
#box.open { display:flex; }
#box img { max-width:94vw; max-height:86vh; object-fit:contain; }
#box .bar { position:fixed; bottom:18px; left:0; right:0; display:flex; gap:12px; justify-content:center; align-items:center; }
#box .nav { position:fixed; top:50%; transform:translateY(-50%); font-size:28px; background:rgba(255,255,255,.08); }
#prev { left:16px; } #next { right:16px; } #close { position:fixed; top:14px; right:16px; }
#bigheart.on svg { fill:var(--heart); stroke:var(--heart); }
#send { position:fixed; inset:0; background:rgba(0,0,0,.7); z-index:20; display:none; align-items:center; justify-content:center; }
#send.open { display:flex; }
.sheet { background:var(--panel); border-radius:12px; padding:22px; width:min(560px,92vw); }
textarea { width:100%; height:180px; background:#111214; color:var(--text); border:1px solid #30333a; border-radius:8px; padding:10px; font:13px ui-monospace,Consolas,monospace; }
.row { display:flex; gap:8px; flex-wrap:wrap; margin-top:12px; }
.empty { color:var(--mute); padding:40px 20px; text-align:center; grid-column:1 / -1; }
</style>
</head>
<body>
<header>
  <div><h1>__TITLE__</h1><div class="sub">__MESSAGE__</div></div>
  <div class="grow"></div>
  <span class="sub"><span class="count" id="count">0</span> chosen of <span id="total"></span></span>
  <button id="filter">Show chosen</button>
  <button class="acc" id="sendbtn">Send my selection</button>
</header>
<main id="grid"></main>
<div id="box">
  <button class="nav" id="prev" aria-label="Previous">&#8249;</button>
  <img id="big" alt="">
  <button class="nav" id="next" aria-label="Next">&#8250;</button>
  <button id="close">Close &#10005;</button>
  <div class="bar"><span class="sub" id="bigname"></span>
    <button id="bigheart" class="heart" style="position:static" aria-label="Choose"><svg viewBox="0 0 24 24"><path d="M12 21s-7.5-4.6-9.6-9.2C.9 8.4 3 4.5 6.8 4.5c2.2 0 3.6 1.2 5.2 3 1.6-1.8 3-3 5.2-3 3.8 0 5.9 3.9 4.4 7.3C19.5 16.4 12 21 12 21z"/></svg></button>
    <span class="sub">&larr; &rarr; to browse &middot; H or Space to choose</span></div>
</div>
<div id="send"><div class="sheet">
  <h1 style="font-size:18px">Your selection</h1>
  <p class="sub" id="sendinfo"></p>
  <textarea id="list" readonly></textarea>
  <div class="row">
    <button class="acc" id="copy">Copy list</button>
    <button id="download">Download as file</button>
    <button id="mail" class="hidden">E-mail it</button>
    <div class="grow"></div>
    <button id="sendclose">Close</button>
  </div>
</div></div>
<script>
const PHOTOS = __DATA__, GID = "__GID__", EMAIL = __EMAIL__, HEADER = "__HEADER__";
const KEY = "proof-" + GID;
let liked = new Set();
try { liked = new Set(JSON.parse(localStorage.getItem(KEY) || "[]")); } catch (e) {}
let onlyLiked = false, cur = -1;
const grid = document.getElementById("grid");
const heartSvg = '<svg viewBox="0 0 24 24"><path d="M12 21s-7.5-4.6-9.6-9.2C.9 8.4 3 4.5 6.8 4.5c2.2 0 3.6 1.2 5.2 3 1.6-1.8 3-3 5.2-3 3.8 0 5.9 3.9 4.4 7.3C19.5 16.4 12 21 12 21z"/></svg>';
function save() { try { localStorage.setItem(KEY, JSON.stringify([...liked])); } catch (e) {} }
function render() {
  grid.innerHTML = "";
  let shown = 0;
  PHOTOS.forEach((p, i) => {
    const on = liked.has(p.f);
    if (onlyLiked && !on) return;
    shown++;
    const c = document.createElement("div");
    c.className = "card" + (on ? " liked" : "");
    c.innerHTML = '<img loading="lazy" src="thumbs/' + encodeURIComponent(p.f) + '" width="' + p.w + '" height="' + p.h +
      '" alt=""><span class="name">' + p.f.replace(/\.jpg$/i, "") + '</span><button class="heart" aria-label="Choose">' + heartSvg + '</button>';
    c.querySelector("img").onclick = () => openBox(i);
    c.querySelector(".heart").onclick = (e) => { e.stopPropagation(); toggle(p.f); };
    grid.appendChild(c);
  });
  if (!shown) grid.innerHTML = '<div class="empty">' + (onlyLiked ? "Nothing chosen yet - tap the heart on the photos you like." : "No photos.") + "</div>";
  document.getElementById("count").textContent = liked.size;
  document.getElementById("total").textContent = PHOTOS.length;
  document.getElementById("filter").classList.toggle("on", onlyLiked);
}
function toggle(f) { liked.has(f) ? liked.delete(f) : liked.add(f); save(); render(); if (cur >= 0) syncBox(); }
function openBox(i) { cur = i; syncBox(); document.getElementById("box").classList.add("open"); }
function syncBox() {
  const p = PHOTOS[cur];
  document.getElementById("big").src = "images/" + encodeURIComponent(p.f);
  document.getElementById("bigname").textContent = p.f.replace(/\.jpg$/i, "") + "  (" + (cur + 1) + " of " + PHOTOS.length + ")";
  document.getElementById("bigheart").classList.toggle("on", liked.has(p.f));
}
function step(d) { if (cur < 0) return; cur = (cur + d + PHOTOS.length) % PHOTOS.length; syncBox(); }
function closeBox() { cur = -1; document.getElementById("box").classList.remove("open"); }
function listText() { return HEADER + " - " + document.title + "\n" + PHOTOS.filter(p => liked.has(p.f)).map(p => p.f).join("\n"); }
document.getElementById("prev").onclick = () => step(-1);
document.getElementById("next").onclick = () => step(1);
document.getElementById("close").onclick = closeBox;
document.getElementById("bigheart").onclick = () => toggle(PHOTOS[cur].f);
document.getElementById("filter").onclick = () => { onlyLiked = !onlyLiked; render(); };
document.getElementById("sendbtn").onclick = () => {
  document.getElementById("list").value = listText();
  document.getElementById("sendinfo").textContent = liked.size + " photo" + (liked.size === 1 ? "" : "s") +
    " chosen. Copy this list and send it to your photographer, or download it as a file.";
  document.getElementById("send").classList.add("open");
};
document.getElementById("sendclose").onclick = () => document.getElementById("send").classList.remove("open");
document.getElementById("copy").onclick = async () => {
  const t = document.getElementById("list");
  try { await navigator.clipboard.writeText(t.value); } catch (e) { t.select(); document.execCommand("copy"); }
  document.getElementById("copy").textContent = "Copied";
};
document.getElementById("download").onclick = () => {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([listText()], {type: "text/plain"}));
  a.download = document.title.replace(/[^\w\- ]+/g, "") + " - selection.txt";
  a.click();
};
if (EMAIL) {
  const m = document.getElementById("mail");
  m.classList.remove("hidden");
  m.onclick = () => { location.href = "mailto:" + EMAIL + "?subject=" + encodeURIComponent(document.title + " - my selection") + "&body=" + encodeURIComponent(listText()); };
}
document.addEventListener("keydown", (e) => {
  if (cur < 0) return;
  if (e.key === "ArrowLeft") step(-1);
  else if (e.key === "ArrowRight") step(1);
  else if (e.key === "Escape") closeBox();
  else if (e.key === "h" || e.key === "H" || e.key === " ") { e.preventDefault(); toggle(PHOTOS[cur].f); }
});
render();
</script>
</body>
</html>
"""
