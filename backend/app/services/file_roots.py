"""工作台「文件」页和视频管线共用的根目录表。

容器里全是挂载点：uploads 可写，其余只读（同步树那个必须只读——Syncthing 双向同步，
容器里一个误写会传回 Windows，见 AGENTS.md §2.8）。宿主机上的同一张表在
pipeline/paths.mjs 的 FILE_ROOTS，出片时 beatreel 引擎按它读原文件。
api 和 worker 两个容器都要挂这几个目录（docker-compose.yml）。
"""
from __future__ import annotations

from pathlib import Path

from ..config import settings

DATA = Path(settings.data_dir)

FILE_ROOTS: dict[str, tuple[str, Path, str]] = {
    "uploads": ("我的素材包", DATA / "uploads", "网页上传的素材包，一包一个文件夹。"),
    "library": ("教程素材库", DATA / "library", "机器维护的教程素材：WorkBuddyGuide 上游检出、每天搜来的网络教程。"),
    "factory": ("稿件（内容工厂）", DATA / "factory", "写好的稿子和出好的片子，按 1-稿件 … 5-已发布 分阶段。"),
    "wb": ("WorkBuddy 教程（同步树）", DATA / "wb-docs",
           "Transfer_home/WorkBuddy教程：官方资料库、2026年09月01日 那 32 篇教程稿、外界教程。"),
    "tuoken": ("tuoken 教程稿与成片", DATA / "tuoken",
               "老引擎的内容目录：教程/ 是看板上的教程稿，成片/ 是出好的片子（很大，按需点开）。"),
}
# 列目录时不显示的：同步标记、版本库、依赖目录。
FILE_SKIP = {"node_modules", "__pycache__"}
