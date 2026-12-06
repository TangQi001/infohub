"""痛点雷达：社区帖子（Reddit / HN / V2EX …）由 AI 判断是不是真痛点、打 0–100 分（services/pain.py）。"""
from . import Plugin

PLUGIN = Plugin(
    id="pain_radar", name="痛点雷达", icon="🎯",
    description="订阅源里开了「痛点扫描」的社区帖子，由 AI 判断是不是真痛点并打分，按分数排。",
    requires=("ai",),
    worker_jobs=("pain",),
    page="pain",
    settings=("process", "pain"),
    read_path="/api/entries?pain_only=true&limit=30",
    usage="plugin_read 返回最近被判为痛点的帖子（含 pain_score 和理由）。",
)
