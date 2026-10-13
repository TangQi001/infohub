#!/usr/bin/env python3
"""Portable InfoHub backup/restore. No database password is printed or passed on the command line."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import posixpath
import shutil
import subprocess
import sys
import tarfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
TOOL_IMAGE = os.environ.get("INFOHUB_BACKUP_TOOL_IMAGE", "postgres:16-alpine")

def compose(*args, **kwargs):
    return subprocess.run(["docker", "compose", "--profile", "*", *args],
                          cwd=ROOT, check=True, **kwargs)

def config():
    return json.loads(compose("config", "--format", "json", capture_output=True, text=True).stdout)

def roots(cfg):
    volumes = cfg["services"]["api"]["volumes"]
    names = {"/data": "app", "/data/createhub": "createhub", "/data/uploads": "uploads",
             "/data/factory": "factory", "/data/library": "library"}
    found = {names[v["target"]]: Path(v["source"]).resolve()
             for v in volumes if v.get("type") == "bind" and v["target"] in names}
    # Include the engine's persistent state when configured; no code or PostgreSQL files.
    engine = cfg["services"].get("engine") or {}
    home = engine.get("environment", {}).get("BEATREEL_HOME", "/store/beatreel")
    mounts = sorted(engine.get("volumes", []), key=lambda v: len(v.get("target", "")), reverse=True)
    for v in mounts:
        target = v.get("target", "")
        if v.get("type") == "bind" and (home == target or home.startswith(target + "/")):
            found["beatreel"] = Path(v["source"]).resolve() / home[len(target):].lstrip("/")
            break
    for name, path in found.items():
        if not path.is_absolute() or path in (Path("/"), Path.home(), ROOT):
            raise ValueError(f"Unsafe asset root: {name}")
    return found

def checksum(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def running():
    lines = compose("ps", "--format", "json", capture_output=True, text=True).stdout.strip()
    if not lines:
        return []
    rows = json.loads(lines) if lines.startswith("[") else [json.loads(line) for line in lines.splitlines()]
    return [row["Service"] for row in rows if row.get("State") == "running" and row["Service"] != "db"]

def db_args(cfg):
    e = cfg["services"]["db"]["environment"]
    return ["-U", str(e.get("POSTGRES_USER", "infohub")), "-d", str(e.get("POSTGRES_DB", "infohub"))]

def verify(directory):
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest.get("format") != 1:
        raise ValueError("Unsupported backup format")
    for name, digest in manifest["sha256"].items():
        if Path(name).name != name or checksum(directory / name) != digest:
            raise ValueError(f"Backup is incomplete or corrupted: {name}")
    for name in manifest["assets"]:
        if not name.isidentifier():
            raise ValueError("Invalid asset name")
        archive = directory / (name + ".tar.gz")
        with tarfile.open(archive) as tar:
            for member in tar:
                path = posixpath.normpath(member.name)
                if path.startswith("/") or path == ".." or path.startswith("../") or member.isdev():
                    raise ValueError("Unsafe path in backup")
                if member.issym() or member.islnk():
                    parent = posixpath.dirname(path) if member.issym() else ""
                    dest = posixpath.normpath(posixpath.join(parent, member.linkname))
                    if member.linkname.startswith("/") or dest == ".." or dest.startswith("../"):
                        raise ValueError("Unsafe link in backup")
    return manifest

def backup(output, live=False):
    cfg = config()
    locations = roots(cfg)
    output = output.resolve()
    if output.exists():
        raise ValueError("Choose a new backup directory")
    for source in locations.values():
        if output == source or source in output.parents:
            raise ValueError("Backup directory cannot be inside the assets being backed up")
    output.mkdir(parents=True, mode=0o700)
    resume = [] if live else running()
    try:
        if resume:
            compose("stop", *resume, stdout=subprocess.DEVNULL)
        with (output / "database.dump").open("wb") as stream:
            compose("exec", "-T", "db", "pg_dump", *db_args(cfg), "--no-owner", "--no-privileges",
                    "--format=custom", stdout=stream)
        key = cfg["services"]["api"].get("environment", {}).get("INFOHUB_SECRET_KEY") or ""
        if key:
            (output / "vault-key").write_text(str(key))
            (output / "vault-key").chmod(0o600)
        maker = cfg["services"].get("maker") or {}
        for mount in maker.get("volumes", []):
            if mount.get("target") == "/run/beatreel-keys.env" and Path(mount["source"]).is_file():
                with (output / "engine-keys.env").open("wb") as stream:
                    subprocess.run(["docker", "run", "--rm", "-v", mount["source"] + ":/source:ro",
                                    TOOL_IMAGE, "cat", "/source"], stdout=stream, check=True)
        included = []
        for name, source in locations.items():
            if not source.is_dir():
                continue
            with (output / (name + ".tar.gz")).open("wb") as stream:
                tar = subprocess.Popen(["docker", "run", "--rm", "-v", f"{source}:/source:ro", TOOL_IMAGE,
                                        "tar", "-cf", "-", "-C", "/source", "."], stdout=subprocess.PIPE)
                try:
                    zipped = subprocess.run(["gzip", "-1"], stdin=tar.stdout, stdout=stream)
                    tar.stdout.close()
                    code = tar.wait()
                    if zipped.returncode or code:
                        raise RuntimeError("Asset archive failed: " + name)
                finally:
                    if tar.poll() is None:
                        tar.terminate()
                        tar.wait()
            included.append(name)
        if (ROOT / ".env").is_file():
            shutil.copyfile(ROOT / ".env", output / "config.env")
        files = [p for p in output.iterdir() if p.is_file()]
        manifest = {"format": 1, "created_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
                    "assets": included, "live": live,
                    "sha256": {p.name: checksum(p) for p in files}}
        (output / "manifest.json").write_text(json.dumps(manifest, indent=2))
        for p in output.iterdir():
            p.chmod(0o600)
        verify(output)
        print(f"Verified backup: {output}")
    finally:
        if resume:
            compose("start", *resume, stdout=subprocess.DEVNULL)

def restore(directory, replace=False, restore_config=False):
    directory = directory.resolve()
    manifest = verify(directory)  # Validate everything before stopping any service.
    cfg = config()
    locations = roots(cfg)
    for name in manifest["assets"]:
        if name not in locations:
            raise ValueError(f"Target compose is missing the {name} asset mount")
        target = locations[name]
        if target.exists() and any(target.iterdir()) and not replace:
            raise ValueError(f"Target assets are not empty: {name}; use --confirm-replace after backing them up")
    if (directory / "engine-keys.env").is_file() and not replace:
        for mount in (cfg["services"].get("maker") or {}).get("volumes", []):
            if mount.get("target") == "/run/beatreel-keys.env":
                target = Path(mount["source"])
                if target.is_file() and target.stat().st_size:
                    raise ValueError("Target engine keys are not empty; use --confirm-replace")
    tables = compose("exec", "-T", "db", "psql", *db_args(cfg), "-tAc",
                     "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'",
                     capture_output=True, text=True).stdout.strip()
    if int(tables or "0") and not replace:
        raise ValueError("Target database is not empty; use --confirm-replace after backing it up")
    if restore_config and not replace and (ROOT / ".env").exists():
        raise ValueError("Existing .env requires --confirm-replace")
    active = running()
    if active:
        compose("stop", *active, stdout=subprocess.DEVNULL)
    stamp = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d-%H%M%S")
    stages = {}
    try:
        for name in manifest["assets"]:
            target = locations[name]
            target.parent.mkdir(parents=True, exist_ok=True)
            stage = target.with_name(target.name + ".restore-" + stamp)
            stage.mkdir(mode=0o700)
            stages[name] = stage
            subprocess.run(["docker", "run", "--rm", "-v", f"{directory}:/backup:ro",
                            "-v", f"{stage}:/dest", TOOL_IMAGE, "tar", "-xzf",
                            f"/backup/{name}.tar.gz", "-C", "/dest"], check=True)
        with (directory / "database.dump").open("rb") as stream:
            compose("exec", "-T", "db", "pg_restore", *db_args(cfg), "--clean", "--if-exists",
                    "--no-owner", "--no-privileges", "--exit-on-error", stdin=stream)
        for name, stage in stages.items():
            target = locations[name]
            if target.exists():
                target.rename(target.with_name(target.name + ".pre-restore-" + stamp))
            stage.rename(target)
        if restore_config:
            if (ROOT / ".env").exists():
                shutil.copyfile(ROOT / ".env", ROOT / (".env.pre-restore-" + stamp))
            shutil.copyfile(directory / "config.env", ROOT / ".env")
            (ROOT / ".env").chmod(0o600)
        # The restored database must use the source vault key, even on a fresh machine
        # whose installer generated a different INFOHUB_SECRET_KEY.
        envpath = ROOT / ".env"
        rawkey = (directory / "vault-key").read_text() if (directory / "vault-key").is_file() else ""
        previous = envpath.read_text() if envpath.exists() else ""
        if envpath.exists():
            shutil.copyfile(envpath, ROOT / (".env.pre-restore-" + stamp))
        lines = [line for line in previous.splitlines() if not line.startswith("INFOHUB_SECRET_KEY=")]
        lines.append("INFOHUB_SECRET_KEY=" + rawkey)
        envpath.write_text("\n".join(lines) + "\n")
        envpath.chmod(0o600)
        if (directory / "engine-keys.env").is_file():
            for mount in (cfg["services"].get("maker") or {}).get("volumes", []):
                if mount.get("target") != "/run/beatreel-keys.env":
                    continue
                target = Path(mount["source"])
                if target.is_file() and target.stat().st_size and not replace:
                    raise ValueError("Target engine keys are not empty; copy engine-keys.env explicitly")
                target.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run(["docker", "run", "--rm", "-v", f"{directory}:/backup:ro",
                                "-v", f"{target.parent}:/target", TOOL_IMAGE, "cp",
                                "/backup/engine-keys.env", "/target/" + target.name], check=True)
        print("Restore completed. Services remain stopped; review configuration, then start them.")
    except Exception:
        print("Restore failed. Services remain stopped. Existing asset directories were preserved.", file=sys.stderr)
        raise

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    b = sub.add_parser("backup")
    b.add_argument("directory", type=Path)
    b.add_argument("--live", action="store_true", help="Do not pause containers; prefer the default for consistent assets")
    v = sub.add_parser("verify")
    v.add_argument("directory", type=Path)
    r = sub.add_parser("restore")
    r.add_argument("directory", type=Path)
    r.add_argument("--confirm-replace", action="store_true")
    r.add_argument("--restore-config", action="store_true", help="Only for restoring the original installation")
    args = parser.parse_args()
    if args.action == "backup":
        backup(args.directory, args.live)
    elif args.action == "verify":
        verify(args.directory)
        print("Backup verified")
    else:
        restore(args.directory, args.confirm_replace, args.restore_config)

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Failed: {exc}", file=sys.stderr)
        sys.exit(1)
