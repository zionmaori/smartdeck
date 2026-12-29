#!/usr/bin/env python3
"""Makes package/out/SmartDeckSetup.exe: the PC agent, its own Python and the public panel firmware in one file (Windows).

  python deckgen.py build --deck package/deck.public.yaml --model JC8012P4A1-V2
  esphome compile smartdeck-panel.yaml          (PowerShell)
  python package/build.py firmware JC8012P4A1-V2      and the same three steps for JC8012P4A1
  python package/build.py app                   package/out/app
  python package/build.py exe                   package/out/SmartDeckSetup.exe
"""
import argparse
import hashlib
import importlib.metadata as md
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = HERE / "out"
APP = OUT / "app"
FW = HERE / "firmware"
VERSION = "1.0.0"
sys.path.insert(0, str(ROOT))
MODELS = ("JC8012P4A1-V2", "JC8012P4A1")
AGENT = ["pc_agent.py", "deck_features.py", "deck_setup.py", "deck_features.html", "deck_editor.html", "signalrgb_sync.py",
         "device/signalrgb/SmartDeck.js", "fonts/materialdesignicons-webfont.ttf", "fonts/SimpleIcons.ttf", "fonts/SimpleIcons-LICENSE.md"]
NEEDS = ["numpy", "sounddevice", "miniaudio", "psutil", "pycaw", "comtypes", "edge-tts", "websockets", "pyyaml", "esptool", "pyserial"]
SKIP = {"test", "tests", "idlelib", "ensurepip", "turtledemo", "site-packages", "__pycache__", "lib2to3", "venv", "pydoc_data"}
STARTER = [("Browser", "web", "#60A5FA", {"browser": ""}), ("Files", "folder", "#FBBF24", {"open": "explorer"}),
           ("Downloads", "folder-download", "#2DD4BF", {"open": "shell:Downloads"}), ("Screenshot", "monitor-screenshot", "#A78BFA", {"keys": "win+shift+s"}),
           ("Mute mic", "microphone-off", "#F87171", {"mic": "toggle"}), ("Show desktop", "monitor-dashboard", "#38BDF8", {"keys": "win+d"}),
           ("Task Manager", "chart-box-outline", "#34D399", {"keys": "ctrl+shift+esc"}), ("Lock PC", "monitor-lock", "#94A3B8", {"run": "rundll32.exe user32.dll,LockWorkStation"}),
           ("Previous", "skip-previous", "#F472B6", {"keys": "prev"}), ("Play / Pause", "play-pause", "#F472B6", {"keys": "play_pause"}),
           ("Next", "skip-next", "#F472B6", {"keys": "next"}), ("Volume", "volume-high", "#FB923C", {"volume": "popup"})]


def firmware(model):
    import deck_setup
    b = ROOT / ".esphome/build/smartdeck-panel/build"
    used = (ROOT / "smartdeck-panel.yaml").read_text(encoding="utf-8")
    if f"panel_model: {model}\n" not in used:
        sys.exit(f"smartdeck-panel.yaml is not for {model}")
    if (b / "smartdeck-panel.bin").stat().st_mtime < (ROOT / "smartdeck-panel.yaml").stat().st_mtime:
        sys.exit("Compile smartdeck-panel.yaml first.")
    d = FW / model
    d.mkdir(parents=True, exist_ok=True)
    for src, dst in (("bootloader/bootloader.bin", "bootloader.bin"), ("partition_table/partition-table.bin", "partitions.bin"),
                     ("ota_data_initial.bin", "ota_data.bin"), ("smartdeck-panel.bin", "app.bin")):
        shutil.copyfile(b / src, d / dst)
    deck_setup.with_key((d / "app.bin").read_bytes(), deck_setup.make_key())      # fails when the key's slot isn't right
    table = (d / "partitions.bin").read_bytes()
    parts = {table[i + 12:i + 28].rstrip(b"\0").decode(): (int.from_bytes(table[i + 4:i + 8], "little"), int.from_bytes(table[i + 8:i + 12], "little"))
             for i in range(0, len(table), 32) if table[i:i + 2] == b"\xaa\x50"}
    if parts["nvs"] != (deck_setup.NVS, deck_setup.NVS_SIZE) or parts["app0"][0] != 0x10000 or parts["otadata"][0] != 0x9000:
        sys.exit(f"The flash layout changed: {parts}")
    print(f"{model}: {(d / 'app.bin').stat().st_size / 1e6:.2f} MB")


def packages():
    norm = lambda n: re.sub(r"[-_.]+", "-", n).lower()
    have = {norm(d.metadata["Name"]): d for d in md.distributions()}
    todo, seen = NEEDS + [n for n in have if n.startswith("winrt")], {}
    while todo:
        n = norm(todo.pop())
        if n in seen:
            continue
        if n not in have:
            print(f"  not installed, skipped: {n}")
            continue
        seen[n] = have[n]
        for r in have[n].requires or []:
            spec, _, marker = r.partition(";")
            if "extra" in marker or re.search(r"python_version\s*<|platform_system\s*[!=]=\s*[\"'](?!Windows)|sys_platform\s*==\s*[\"'](?!win32)", marker):
                continue
            todo.append(re.match(r"[A-Za-z0-9._-]+", spec.strip())[0])
    return seen


def app():
    import deck_public
    import deckgen
    if APP.exists():
        shutil.rmtree(APP)
    py, site = APP / "python", APP / "python/Lib/site-packages"
    base = Path(sys.base_prefix)
    py.mkdir(parents=True)
    for f in base.iterdir():
        if f.is_file() and f.suffix in (".exe", ".dll", ".txt") and f.name != "NEWS.txt":
            shutil.copy2(f, py / f.name)
    for d in ("DLLs", "Lib", "tcl"):
        shutil.copytree(base / d, py / d, ignore=lambda _, names: [n for n in names if n in SKIP or n.endswith((".pdb", ".lib", ".sh"))])
    (py / f"python{sys.version_info[0]}{sys.version_info[1]}._pth").write_text("Lib\nDLLs\nLib\\site-packages\n..\nimport site\n")
    site.mkdir(parents=True)
    lic = ["SmartDeck uses these packages. Their license files are in python\\Lib\\site-packages\\<package>.dist-info.\n"]
    for n, d in sorted(packages().items()):
        for f in d.files or []:
            src = Path(f.locate())
            if ".." in f.parts or "__pycache__" in f.parts or not src.is_file() or f.suffix in (".pyc", ".pyi") or "tests" in f.parts:
                continue
            if f.name in ("direct_url.json", "RECORD", "INSTALLER"):          # where it came from on this computer
                continue
            (site / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, site / f)
        name = d.metadata.get("License-Expression") or next((c.split("::")[-1].strip() for c in d.metadata.get_all("Classifier") or [] if c.startswith("License")), "") \
            or (d.metadata.get("License") or "see its files").splitlines()[0][:60]
        lic.append(f"{d.metadata['Name']} {d.version}: {name}")
    for f in AGENT:
        (APP / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / f, APP / f)
    icons = json.loads((ROOT / "pc_icons.json").read_text(encoding="utf-8"))
    icons.update({n: f"{ord(deckgen.glyph(n)):04X}" for n in deck_public.ICONS})
    missing = [i for _, i, _, _ in STARTER if i not in icons]
    if missing:
        sys.exit(f"no such icons: {missing}")
    (APP / "pc_icons.json").write_text(json.dumps(icons, indent=0), encoding="utf-8")
    shutil.copyfile(ROOT / "pc_brand_colors.json", APP / "pc_brand_colors.json")
    tiles = [{"name": n, "sub": "", "icon": i, "color": c, "action": a} for n, i, c, a in STARTER]
    (APP / "pc_layout.default.json").write_text(json.dumps({"version": 1, "tiles": tiles}, indent=1), encoding="utf-8")
    shutil.copytree(ROOT / "sounds/generated", APP / "sounds")
    models = [m for m in MODELS if (FW / m / "app.bin").exists()]
    for m in models:
        shutil.copytree(FW / m, APP / "firmware" / m)
    (APP / "firmware").mkdir(exist_ok=True)
    (APP / "firmware/info.json").write_text(json.dumps({"version": VERSION, "models": models}))
    shutil.copyfile(HERE / "LICENSES.txt", APP / "LICENSES.txt")
    with (APP / "LICENSES.txt").open("a", encoding="utf-8") as f:
        f.write("\n" + "\n".join(lic) + "\n")
    size = sum(f.stat().st_size for f in APP.rglob("*") if f.is_file())
    print(f"app: {size / 1e6:.0f} MB, firmware: {', '.join(models) or 'NONE'}")


def exe():
    z = OUT / "app.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as f:
        for p in sorted(APP.rglob("*")):
            rel = p.relative_to(APP)
            if p.is_file() and "__pycache__" not in rel.parts:
                f.write(p, rel.as_posix())
    csc = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")
    out = OUT / "SmartDeckSetup.exe"
    r = subprocess.run([str(csc), "/nologo", "/target:winexe", "/optimize+", f"/out:{out}", f"/resource:{z},app.zip", f"/win32manifest:{HERE / 'setup.manifest'}",
                        "/r:System.IO.Compression.dll", "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll", str(HERE / "Setup.cs")],
                       capture_output=True, text=True)
    if r.returncode:
        sys.exit(r.stdout + r.stderr)
    print(f"{out.name}: {out.stat().st_size / 1e6:.0f} MB  sha256 {hashlib.sha256(out.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("firmware", "app", "exe"))
    ap.add_argument("model", nargs="?", choices=MODELS)
    a = ap.parse_args()
    if a.what == "firmware":
        firmware(a.model or sys.exit("Which model?"))
    else:
        {"app": app, "exe": exe}[a.what]()
