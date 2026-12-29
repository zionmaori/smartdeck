"""First-time setup of a panel: puts the public firmware on it over USB, with a pairing key that only this PC knows."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
FW = HERE / "firmware"                  # info.json, <model>/*.bin (package/build.py)
SLOT = b"SMARTDECK-KEY["
NVS, NVS_SIZE = 0xF90000, 0x70000       # saved settings (Wi-Fi, brightness...)
_job = {"state": "idle", "pct": 0, "text": ""}
_lock = threading.Lock()


def make_key() -> str:
    import secrets
    return secrets.token_urlsafe(32)    # 43 characters, the size of the slot


def with_key(image: bytes, key: str) -> bytes:
    """The firmware file with the key in its slot, and the checksum and SHA-256 at its end made right again."""
    if len(key) != 43 or not re.fullmatch(r"[A-Za-z0-9_-]+", key):
        raise ValueError("This PC's key has the wrong form. Reinstall SmartDeck.")
    if image.count(SLOT + b"." * 43 + b"]") != 1 or image[0] != 0xE9 or image[23] != 1:
        raise ValueError("The firmware file is damaged. Reinstall SmartDeck.")
    if hashlib.sha256(image[:-32]).digest() != image[-32:]:
        raise ValueError("The firmware file is damaged. Reinstall SmartDeck.")
    at = image.index(SLOT) + len(SLOT)
    out = bytearray(image[:-32])
    check = out[-1]
    for i, c in enumerate(key.encode()):
        check ^= out[at + i] ^ c
        out[at + i] = c
    out[-1] = check
    return bytes(out) + hashlib.sha256(out).digest()


def ports() -> list:
    from serial.tools import list_ports
    out = [{"port": p.device, "name": re.sub(r"\s*\(COM\d+\)$", "", p.description or p.device), "usb": p.vid is not None}
           for p in list_ports.comports()]
    return sorted((p for p in out if p["usb"]), key=lambda p: p["port"])


def info() -> dict:
    try:
        return json.loads((FW / "info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def status() -> dict:
    with _lock:
        return dict(_job)


def _set(**kw):
    with _lock:
        _job.update(kw)


def start(port: str, model: str, fresh: bool, key: str):
    if model not in info().get("models", []):
        raise ValueError("Choose which panel you have.")
    if port not in [p["port"] for p in ports()]:
        raise ValueError("That USB port is gone. Plug the panel in again.")
    with _lock:
        if _job["state"] == "busy":
            raise ValueError("It is already installing.")
        _job.update(state="busy", pct=0, text="Connecting to the panel")
    threading.Thread(target=_run, args=(port, model, fresh, key), name="setup", daemon=True).start()


def _python() -> str:
    exe = Path(sys.executable)
    con = exe.with_name("python.exe")
    return str(con if exe.stem.lower() == "pythonw" and con.exists() else exe)


def _run(port, model, fresh, key):
    try:
        src = FW / model
        with tempfile.TemporaryDirectory(prefix="smartdeck_") as d:     # the file with the key in it is gone right after
            app = Path(d) / "app.bin"
            app.write_bytes(with_key((src / "app.bin").read_bytes(), key))
            parts = [(0x2000, src / "bootloader.bin"), (0x8000, src / "partitions.bin"), (0x9000, src / "ota_data.bin"), (0x10000, app)]
            if fresh:
                blank = Path(d) / "blank.bin"
                blank.write_bytes(b"\xff" * NVS_SIZE)
                parts.append((NVS, blank))
            sizes = [f.stat().st_size for _, f in parts]
            args = [_python(), "-u", "-m", "esptool", "--chip", "esp32p4", "--port", port, "--baud", "460800", "--before", "default-reset",
                    "--after", "hard-reset", "write-flash", "-z", "--flash-mode", "keep", "--flash-freq", "keep", "--flash-size", "keep"]
            args += [x for at, f in parts for x in (hex(at), str(f))]
            p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=d,
                                 creationflags=0x08000000 if sys.platform == "win32" else 0)
            log, buf, part, last = [], b"", -1, 101.0
            while True:
                c = p.stdout.read(1)
                if c and c not in b"\r\n":
                    buf += c
                    continue
                line, buf = buf.decode("utf-8", "replace").strip(), b""
                if line:
                    log = (log + [line])[-60:]
                    m = re.search(r"(\d+(?:\.\d+)?) ?%", line)
                    if m and "riting" in line:
                        v = float(m[1])
                        if v < last:
                            part += 1
                        last = v
                        k = min(part, len(sizes) - 1)
                        _set(pct=min(99, round((sum(sizes[:k]) + sizes[k] * v / 100) / sum(sizes) * 100)), text="Installing")
                if not c:
                    break
            if p.wait() == 0:
                return _set(state="done", pct=100, text="Installed")
            _set(state="error", text=_why("\n".join(log)))
            with (HERE / "agent.log").open("a", encoding="utf-8") as f:
                f.write("setup: " + " | ".join(log[-8:]) + "\n")
    except Exception as e:  # noqa: BLE001 - always say why on the page
        _set(state="error", text=str(e) if isinstance(e, ValueError) else f"It didn't work ({type(e).__name__}).")


def _why(log: str) -> str:
    low = log.lower()
    if "could not open" in low or "permissionerror" in low or "access is denied" in low:
        return "Another program is using this USB port. Close it (Arduino, a serial monitor) and try again."
    if "chip revision" in low or "revision" in low and "requires" in low:
        return "This panel has a chip version that SmartDeck doesn't support yet. Nothing was changed."
    if "wrong chip" in low or "this chip is" in low:
        return "This isn't the right panel. SmartDeck needs a Guition JC8012P4A1. Nothing was changed."
    if "failed to connect" in low or "no serial data" in low:
        return "The panel doesn't answer. Hold its BOOT button, press RST once, let go of BOOT, and try again."
    return "The connection broke off. Use a different USB cable or port and try again."
