#!/usr/bin/env python3
"""Bound narration padding to the actual video duration (FFmpeg EOF compatibility)."""
import sys
import shutil
from pathlib import Path

def patch(root):
    source = Path(root) / "src/render/compose.mjs"
    text = source.read_text()
    mark = chr(96)
    duration = chr(36) + "{fmt(totalSec, 6)}"
    old = mark + "apad,atrim=0:" + duration + ",asetpts=PTS-STARTPTS[aout]" + mark
    new = mark + "apad=whole_dur=" + duration + ",atrim=0:" + duration + ",asetpts=PTS-STARTPTS[aout]" + mark
    if new in text:
        return
    if old not in text:
        raise RuntimeError("Unsupported beatreel narration expression; verify this engine version")
    source.write_text(text.replace(old, new, 1))

def patch_junli(root):
    root = Path(root)
    source = root / "src/materials/providers.mjs"
    text = source.read_text()
    marker = "  const c = cfg.image;\n"
    injection = marker + "  if (c.provider === 'junli') return junliImage(c, secret(c.apiKey), {prompt, negative, width, height, out});\n"
    if injection not in text:
        if text.count(marker) != 1:
            raise RuntimeError("Unsupported beatreel image adapter; verify this engine version")
        text = "import { junliImage } from './junli-images.mjs';\n" + text.replace(marker, injection, 1)
        source.write_text(text)
    shutil.copyfile(Path(__file__).with_name("junli-images.mjs"), root / "src/materials/junli-images.mjs")

if __name__ == "__main__":
    patch(sys.argv[1])
    patch_junli(sys.argv[1])
    print("beatreel narration padding and Junli image task adapter ready")
