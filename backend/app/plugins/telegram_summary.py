"""Telegram · AI 汇总：群消息的 AI 汇总作为订阅放进「Telegram」分组（services/telegram_summary.py）。

汇总由 WorkBuddy 推进数据插件 telegram-intelligence，本模块把每一轮变成分组里的一篇文章。
"""
from . import Plugin

PLUGIN = Plugin(
    id="telegram_summary", name="Telegram 汇总订阅", icon="✈️",
    description="WorkBuddy 汇总的 Telegram 群消息（中转站倍率、低价卡网、AI 新动态），每一轮作为「Telegram」分组里的一篇文章。",
    requires=("host",),
    usage="写入走数据插件 telegram-intelligence 的 latest 条目，模块自动同步成文章；"
          "手动补：docker exec -i infohub-api-1 python -m app.services.telegram_summary sync。",
)
