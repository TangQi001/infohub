"""视频上传器：平台 id → 模块（每个模块一个 async upload(state, job, *, headless)）。"""
from . import bilibili, douyin, kuaishou, xiaohongshu

UPLOADERS = {"douyin": douyin, "kuaishou": kuaishou, "xiaohongshu": xiaohongshu, "bilibili": bilibili}
