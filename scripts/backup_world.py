from __future__ import annotations

import os
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import psutil

root = Path.home() / "minecraft-discord"
data_dir = Path(os.environ.get("MINECRAFT_DATA_DIR", str(root / "data/server"))).expanduser()
backup_dir = Path(os.environ.get("BACKUP_DIR", str(root / "backups"))).expanduser()
pid_path = data_dir / "server.pid"
if pid_path.exists():
    try:
        process = psutil.Process(int(pid_path.read_text(encoding="ascii").strip()))
        command = " ".join(process.cmdline())
        if process.is_running() and ("paper.jar" in command or "server.jar" in command):
            raise SystemExit("Stop Minecraft before using this offline backup script.")
    except (ValueError, psutil.Error):
        pass
if not (data_dir / "world").exists():
    raise SystemExit(f"No persistent world found at {data_dir}")

backup_dir.mkdir(parents=True, exist_ok=True)
stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
archive = backup_dir / f"minecraft-{stamp}.zip"
with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as output:
    for path in data_dir.rglob("*"):
        if not path.is_file() or path.is_symlink() or path.name == ".rcon-password":
            continue
        relative = path.relative_to(data_dir)
        if path.name == "server.properties":
            contents = path.read_text(encoding="utf-8").splitlines()
            safe_contents = "\n".join(
                "rcon.password=" if line.startswith("rcon.password=") else line for line in contents
            )
            output.writestr(str(relative), safe_contents + "\n")
        else:
            output.write(path, str(relative))
try:
    archive.chmod(0o600)
except OSError:
    print("Warning: could not restrict backup file permissions.")
print(f"Created protected backup: {archive}")
