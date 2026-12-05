"""Process, key generation and backup verification regressions; no production state."""
import importlib.util
import json
import multiprocessing
import os
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from app.services import vault
from app import run_history

# 整个仓库挂在哪（测试容器里习惯挂到 /repo）；只挂了 backend 时，用到仓库其它目录的测试跳过。
REPO = Path(os.environ.get("INFOHUB_REPO", "/repo"))

def load(name, path):
    if not Path(path).is_file():
        raise unittest.SkipTest(f"{path} 不在（没挂整个仓库，或这是不带该模块的版本）")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module

def key_writer(path, queue):
    os.environ.pop("INFOHUB_SECRET_KEY", None)
    vault.KEY_FILE = Path(path)
    vault._fernet.cache_clear()
    queue.put(vault.encrypt_json({"test": True}))

class RuntimeTests(unittest.TestCase):
    def test_concurrent_vault_first_boot_uses_one_key(self):
        with tempfile.TemporaryDirectory() as d:
            ctx = multiprocessing.get_context("spawn")
            q = ctx.Queue(); keyfile = Path(d) / "secret.key"
            children = [ctx.Process(target=key_writer, args=(keyfile, q)) for _ in range(8)]
            for child in children: child.start()
            tokens = [q.get(timeout=10) for _ in children]
            for child in children:
                child.join(10); self.assertEqual(child.exitcode, 0)
            original = vault.KEY_FILE
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("INFOHUB_SECRET_KEY", None)
                vault.KEY_FILE = keyfile; vault._fernet.cache_clear()
                try:
                    self.assertTrue(all(vault.decrypt_json(t) == {"test": True} for t in tokens))
                    self.assertEqual(keyfile.stat().st_mode & 0o777, 0o600)
                finally:
                    vault.KEY_FILE = original; vault._fernet.cache_clear()

    def test_maker_shutdown_stops_render_and_its_child(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); ops = root / "ops"; ops.mkdir()
            # Both children wait indefinitely; the renderer also starts a grandchild.
            sleeper = "import os,time,pathlib; pathlib.Path(os.environ['TEST_MARKERS'], 'ops.pid').write_text(str(os.getpid())); time.sleep(300)"
            (ops / "ops_runner.py").write_text(sleeper)
            child = "import os,time,pathlib; pathlib.Path(os.environ['TEST_MARKERS'], 'child.pid').write_text(str(os.getpid())); time.sleep(300)"
            render = "import os,time,pathlib,subprocess,sys; pathlib.Path(os.environ['TEST_MARKERS'], 'render.pid').write_text(str(os.getpid())); subprocess.Popen([sys.executable,'-c'," + repr(child) + "]); time.sleep(300)"
            (ops / "create_runner.py").write_text(render)
            maker = REPO / "ops/engine/maker.py"
            if not maker.is_file():
                self.skipTest(f"{maker} 不在")
            launcher = "import importlib.util,pathlib; s=importlib.util.spec_from_file_location('maker'," + repr(str(maker)) + "); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); m.HERE=pathlib.Path(" + repr(str(ops)) + "); m.main()"
            env = {**os.environ, "INFOHUB_CREATE_START_DELAY": "0", "INFOHUB_STORE": str(root),
                   "INFOHUB_SCRIPT_HUB": str(root / "hub"), "TEST_MARKERS": str(root)}
            proc = subprocess.Popen([sys.executable, "-c", launcher], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                for _ in range(100):
                    if all((root / name).is_file() for name in ("ops.pid", "render.pid", "child.pid")): break
                    time.sleep(0.1)
                self.assertTrue((root / "child.pid").is_file())
                pids = [int((root / name).read_text()) for name in ("ops.pid", "render.pid", "child.pid")]
                proc.send_signal(signal.SIGTERM)
                out, err = proc.communicate(timeout=8)
                self.assertEqual(proc.returncode, 0, err.decode())
                for pid in pids:
                    stat = Path("/proc") / str(pid) / "stat"
                    self.assertTrue(not stat.exists() or stat.read_text().split()[2] == "Z")
            finally:
                if proc.poll() is None:
                    proc.kill(); proc.wait()

    def test_all_failed_render_batch_exits_nonzero(self):
        runner = load("create_test", REPO / "ops/create_runner.py")
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {"INFOHUB_SCRIPT_HUB": str(Path(d) / "hub")}):
            runner.STORE = Path(d); runner.LOCK_PATH = Path(d) / "lock"
            claims = iter([{"job": {"id": 1, "slug": "test-task", "kind": "upload", "attempt": 1}}, {"job": None}])
            def api(path, **kwargs):
                return next(claims) if "/jobs/next" in path else {}
            with patch.object(runner, "api_request", side_effect=api), patch.object(runner, "produce", return_value={"error": "test failure"}), patch.object(sys, "argv", ["create_runner"]):
                self.assertEqual(runner.main(), 1)
            rows = [json.loads(line) for line in (Path(d) / "hub/runs/infohub-create.jsonl").read_text().splitlines()]
            self.assertEqual(rows[-1]["status"], "fail")

    def test_script_hub_records_partial_separately(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {"INFOHUB_SCRIPT_HUB": d}):
            run_history.record("test", "test", "test", ok=1, failed=2, duration=1)
            row = json.loads((Path(d) / "runs/test.jsonl").read_text())
            self.assertEqual(row["status"], "partial")

    def test_engine_narration_padding_finishes_at_video_duration(self):
        import shutil
        if not shutil.which("ffmpeg"):
            self.skipTest("Run this regression in the engine image")
        patcher = load("audio_patch_test", REPO / "ops/engine/patch-runtime.py")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); code = root / "src/render/compose.mjs"; code.parent.mkdir(parents=True)
            duration = chr(36) + "{fmt(totalSec, 6)}"
            code.write_text(chr(96) + "apad,atrim=0:" + duration + ",asetpts=PTS-STARTPTS[aout]" + chr(96))
            patcher.patch(root); patcher.patch(root)
            self.assertIn("apad=whole_dur=", code.read_text())
            tone = root / "tone.wav"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                            "sine=frequency=440:sample_rate=48000:duration=0.1", str(tone)],
                            capture_output=True, check=True, timeout=5)
            parts = ["[" + str(i) + ":a]aformat=sample_fmts=fltp:channel_layouts=mono,adelay=" + str(i*75) + ":all=1[a" + str(i) + "]" for i in range(11)]
            ending = code.read_text().strip(chr(96)).replace(duration, "1")
            graph = ";".join(parts) + ";" + "".join("[a" + str(i) + "]" for i in range(11)) + "amix=inputs=11:normalize=0:dropout_transition=0," + ending
            target = root / "mixed.wav"
            args = ["ffmpeg", "-y", "-loglevel", "error"]
            for _ in range(11): args.extend(["-i", str(tone)])
            args.extend(["-filter_complex", graph, "-map", "[aout]", str(target)])
            subprocess.run(args, capture_output=True, check=True, timeout=5)
            duration = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(target)], capture_output=True, text=True, check=True).stdout
            self.assertAlmostEqual(float(duration), 1, places=2)

    def test_backup_rejects_corruption_and_escaping_paths(self):
        backup = load("backup_test", REPO / "scripts/backup.py")
        with tempfile.TemporaryDirectory() as d:
            base = Path(d); payload = base / "file"; payload.write_bytes(b"test")
            archive = base / "app.tar.gz"
            with tarfile.open(archive, "w:gz") as tar: tar.add(payload, arcname="file")
            (base / "manifest.json").write_text(json.dumps({"format": 1, "assets": ["app"],
                "sha256": {"app.tar.gz": backup.checksum(archive)}}))
            backup.verify(base)
            with archive.open("ab") as f: f.write(b"corrupted")
            with self.assertRaises(ValueError): backup.verify(base)
            with tarfile.open(archive, "w:gz") as tar: tar.add(payload, arcname="../escape")
            (base / "manifest.json").write_text(json.dumps({"format": 1, "assets": ["app"],
                "sha256": {"app.tar.gz": backup.checksum(archive)}}))
            with self.assertRaises(ValueError): backup.verify(base)

if __name__ == "__main__":
    unittest.main()
