from __future__ import annotations

import os
import shutil
import stat
import sys
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

import psutil

if len(sys.argv) != 2:
    raise SystemExit("Usage: restore_world.py <backup.zip>")
archive = Path(sys.argv[1]).expanduser().resolve()
if not archive.is_file():
    raise SystemExit(f"Backup not found: {archive}")
root = Path.home() / "minecraft-discord"
data_dir = Path(os.environ.get("MINECRAFT_DATA_DIR", str(root / "data/server"))).expanduser()
if data_dir.exists() and (data_dir / "server.pid").exists():
    try:
        process = psutil.Process(int((data_dir / "server.pid").read_text(encoding="ascii").strip()))
        command = " ".join(process.cmdline())
        if process.is_running() and ("paper.jar" in command or "server.jar" in command):
            raise SystemExit("Stop Minecraft before restoring a world.")
    except (ValueError, psutil.Error):
        pass

data_dir.parent.mkdir(parents=True, exist_ok=True)
staging = Path(tempfile.mkdtemp(prefix="minecraft-restore-", dir=data_dir.parent))
old_data = data_dir.with_name(
    f"{data_dir.name}.before-restore-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
)
try:
    total_size = 0
    with zipfile.ZipFile(archive) as source:
        members = source.infolist()
        if len(members) > 100_000:
            raise ValueError("Archive contains too many files.")
        for member in members:
            relative = PurePosixPath(member.filename)
            mode = member.external_attr >> 16
            if (
                relative.is_absolute()
                or ".." in relative.parts
                or "\\" in member.filename
                or stat.S_ISLNK(mode)
            ):
                raise ValueError("Archive contains an unsafe path or link.")
            total_size += member.file_size
            if total_size > 50 * 1024**3:
                raise ValueError("Archive exceeds the 50 GB restore safety limit.")
            target = staging.joinpath(*relative.parts)
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with source.open(member) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
    if not (staging / "world" / "level.dat").is_file():
        raise ValueError("Archive does not contain a valid Minecraft world/level.dat.")
    secret = data_dir / ".rcon-password"
    if secret.is_file():
        shutil.copy2(secret, staging / ".rcon-password")
    if old_data.exists():
        raise FileExistsError(f"Refusing to overwrite existing safety copy: {old_data}")
    if data_dir.exists():
        os.replace(data_dir, old_data)
    try:
        os.replace(staging, data_dir)
    except Exception:
        if old_data.exists() and not data_dir.exists():
            os.replace(old_data, data_dir)
        raise
except Exception:
    if staging.exists():
        shutil.rmtree(staging)
    raise

print(f"Restored world. Previous server data was preserved at: {old_data}")
