"""Generate a static Freedoom player with a local disc picker."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from snes_build import snes_script

def build(out):
    names = ("cpu", "r3000", "r3000-bus", "cd-audio", "machine", "pts2-host", "sample-voice")
    licenses = "\n".join((ROOT / f).read_text(encoding="utf-8") for f in ("LICENSE-N32", "LICENSE-FS32"))
    parts = ["/*\n" + licenses.replace("*/", "* /") + "\n*/", snes_script()]
    parts.extend((ROOT / (name + ".js")).read_text(encoding="utf-8") for name in names)
    parts.append((HERE / "player-audio.js").read_text(encoding="utf-8"))
    parts.append((HERE / "player-controller.js").read_text(encoding="utf-8"))
    parts.append("const discs = [null];")
    js = (HERE / "player.js").read_text(encoding="utf-8")
    start = js.index("  const encoded=discs[")
    end = js.index("  const candidate=", start)
    js = js[:start] + """  const file=$('file').files[0];
  if(!file){fault='Choose the Freedoom disc to begin.';paint();return;}
  const raw=new Uint8Array(await file.arrayBuffer());
""" + js[end:]
    js += "\n$('file').addEventListener('change',boot);\n"
    parts.append(js)
    html = (HERE / "screen.html").read_text(encoding="utf-8").replace("Relay Service", "Freedoom")
    html = html.replace("<nav>", '<nav><button id="sound">Enable audio</button><label>Freedoom disc <input id="file" type="file" accept=".ptscd"></label>')
    html = html.replace('<select aria-label="Disc image" id="disc">', '<select hidden aria-label="Disc image" id="disc">')
    html = html.replace("Clear the two rooms. Open the doors and use the relay switch on the far wall.",
                        "Open the Freedoom disc from the release, then enable audio.")
    html = html.replace("<dt>Enter on gameplay</dt>",
                        "<dt>1–7</dt><dd>Select weapon</dd><dt>Enter on gameplay</dt>")
    html = html.replace('<div id="meter">', '<p>Controller: move with the left stick or D-pad, '
                        'turn with the right stick or D-pad. On a standard layout, use the east button '
                        'to interact, west or right trigger to fire, and north to cycle weapons.</p>\n<div id="meter">')
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html.replace("/*scripts*/", "\n".join(parts)), encoding="utf-8")

if __name__ == "__main__":
    build(Path(sys.argv[1] if len(sys.argv) > 1 else "out/Freedoom.html"))
