"""Per-user asset paths, retaining read compatibility with existing flat assets."""
import re
from pathlib import Path

def owner_root(base: Path, owner_id: int | None) -> Path:
    if owner_id is None:
        return base / "users" / "system"
    if not isinstance(owner_id, int) or owner_id <= 0:
        raise ValueError("Invalid owner id")
    return base / "users" / str(owner_id)

def pack_dirs(base: Path):
    if not base.is_dir():
        return []
    roots = [base]
    users = base / "users"
    if users.is_dir():
        roots.extend(p for p in users.iterdir() if p.is_dir() and not p.is_symlink())
    return [p for root in roots for p in root.iterdir()
            if p.is_dir() and not p.is_symlink() and re.fullmatch(r"[a-z0-9-]{6,40}", p.name)]

def video_path(base: Path, slug: str, owner_id: int | None) -> Path:
    if not re.fullmatch(r"[a-z0-9-]+", slug):
        raise ValueError("Invalid task slug")
    # oss:private-begin
    if slug.startswith("buddy-v-"):
        return base.parent / "buddy-videos" / slug / (slug + ".mp4")
    # oss:private-end
    new = owner_root(base, owner_id) / slug / (slug + ".mp4")
    return new if new.is_file() else base / slug / (slug + ".mp4")
