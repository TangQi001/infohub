"""采集模块登记表：每个采集模块的抓取间隔在这里声明一次，其余都自动长出来。

InfoHub 是按模块抓取的（RSS、网页、GitHub Trending、Hacker News、Reddit、V2EX……）。
一个采集模块要有的三样东西——

  1. 设置项（设置中心里让主人改抓取间隔）：runtime_settings 按这张表生成；
  2. 定时任务（worker 里按间隔跑）：worker 按这张表补上还没排的任务，改了间隔一分钟内生效；
  3. 设置页里的一行（抓取与提取 → 抓取频率）：api/modules.py 的 /modules/collect 按这张表出数据，
     页面按它渲染，顺带显示该模块有几个源、上次抓取、有没有报错。

新增一个采集模块 = 写采集器（collectors/<名字>.py，登记到 worker.COLLECTORS）+ 在下面加一行。
不用再到 runtime_settings、worker、前端设置页各改一处。
"""
from __future__ import annotations

from dataclasses import dataclass

from ..config import settings


@dataclass(frozen=True, slots=True)
class CollectModule:
    #: 定时任务 id（worker 里 scheduler 的 job id）
    job: str
    #: 它抓的源类型（models.FeedKind 的值）
    kind: str
    label: str
    #: 间隔存在哪个设置项里
    key: str
    #: 默认间隔（分钟）
    default: int
    #: 谁来跑：worker（公开源）/ browser（要登录的平台，browser 容器里）
    runs_in: str = "worker"
    #: 设置页里显示在这个模块下面的说明
    help: str = ""
    #: worker 启动后多久跑第一轮（秒），错开各模块，别一起冲出去
    delay: int = 20


COLLECT_MODULES: tuple[CollectModule, ...] = (
    CollectModule("rss", "rss", "RSS 订阅", "rss_interval_minutes", settings.rss_interval_minutes, delay=10),
    CollectModule("website", "website", "网页订阅", "website_interval_minutes", 60, delay=15),
    CollectModule("hn", "hackernews", "Hacker News", "hackernews_interval_minutes", settings.hackernews_interval_minutes, delay=20),
    CollectModule("gh", "github_trending", "GitHub Trending", "github_interval_minutes", settings.github_interval_minutes, delay=30),
    CollectModule("telegram", "telegram", "Telegram", "telegram_interval_minutes", settings.telegram_interval_minutes, delay=45),
    CollectModule("twitter", "twitter", "X (Twitter) 账号时间线", "twitter_interval_minutes", 30, delay=60),
    CollectModule(
        "reddit", "reddit", "Reddit", "reddit_interval_minutes", 30, delay=90,
        help="实测这台机器出网的 IP 大约每分钟只能问 Reddit 一次，所以一轮里"
             "每个版块之间会强制等待，版块多的时候一轮会拉长。",
    ),
    CollectModule(
        "douyin_hot", "douyin_hot", "抖音热榜", "douyin_hot_interval_minutes", 60, delay=25,
        help="匿名网页接口，直连不走代理。返回空内容会记为失败。",
    ),
    CollectModule(
        "xhs_hot_60s", "xhs_hot_60s", "小红书热榜（第三方 60s 接口）", "xhs_hot_60s_interval_minutes", 120, delay=35,
        help="经第三方公开接口 60s.viki.moe 获取，随时可能失效；不想用就在侧栏停用这个源。",
    ),
    CollectModule("v2ex", "v2ex", "V2EX", "v2ex_interval_minutes", 180, delay=40),
    CollectModule(
        "epwk", "epwk", "一品威客", "epwk_interval_minutes", 1440, delay=50,
        help="任务大厅只能匿名看第一页，一天一轮足够。",
    ),
    CollectModule(
        "x_search", "x_search", "X 搜索", "x_search_interval_minutes", 1440, delay=70,
        help="默认一天一轮。每个搜索词一轮请求一次；调太密容易被 X 限流。",
    ),
    CollectModule(
        "social_search", "social_search", "国内平台搜索（抖音 / B 站 / 快手 / 小红书）", "social_search_interval_minutes", 1440,
        runs_in="browser",
        help="「平台:搜索词」源多久搜一轮。默认一天一轮：用的是登录的号，搜多了会被风控。",
    ),
    CollectModule(
        "xhs_search", "xhs_search", "小红书搜索", "xhs_search_interval_minutes", 1440, runs_in="browser",
        help="默认一天一轮。用小红书的搜索号（标识 radar 的号，在「发布 → 自媒体账号」里扫码）去搜；"
             "那个号每搜一次、每开一条详情都会被平台记账，别调太密。",
    ),
)

BY_JOB = {m.job: m for m in COLLECT_MODULES}


def interval_keys() -> dict[str, str]:
    """worker 定时任务 id → 间隔设置项。只含 worker 自己跑的模块。"""
    return {m.job: m.key for m in COLLECT_MODULES if m.runs_in == "worker"}
