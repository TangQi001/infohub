"""工作台「文件」页和视频管线共用的根目录表。

容器里全是挂载点：uploads 可写，其余只读（外部同步目录尤其不能让容器写）。宿主机上的同一张表在
pipeline/paths.mjs 的 FILE_ROOTS，出片时 beatreel 引擎按它读原文件。
api 和 worker 两个容器都要挂这几个目录（docker-compose.yml）。
"""
from __future__ import annotations

from pathlib import Path

from ..config import settings

DATA = Path(settings.data_dir)

FILE_ROOTS: dict[str, tuple[str, Path, str]] = {
    "uploads": ("我的素材包", DATA / "uploads", "网页上传的素材包，一包一个文件夹。"),
    "library": ("教程素材库", DATA / "library", "机器维护的教程素材：上游仓库的检出、每天搜来的网络教程。"),
}
# oss:private-begin
FILE_ROOTS["factory"] = ("老稿件存档", DATA / "factory", "2026-10-09 之前内容工厂的稿子和片子（只读存档；现在的稿件在「稿件台」里）。")
FILE_ROOTS["wb"] = ("WorkBuddy 教程（同步树）", DATA / "wb-docs",
                    "Transfer_home/WorkBuddy教程：官方资料库、2026年09月01日 那 32 篇教程稿、外界教程。")
# oss:private-end
# 列目录时不显示的：同步标记、版本库、依赖目录。
FILE_SKIP = {"node_modules", "__pycache__"}
