"""日报代理：一天的语料 → 结构化日报（2026-10-09 起替掉了宿主机上 pi 写日报那一步，pi 那条路 10-10 删了）。

提示词照搬原来 pi 写日报跑了一个多月的那份，只改了「@ 进来的 JSON」这种 pi 专用说法。
输出用 PromptedOutput（提示词里给 JSON Schema，模型回文字、这边解析），**不用工具调用**：
pi 那几家中转网关对 tool call 的支持没验证过，而纯文字 JSON 是实跑过的。

这里的 pydantic 模型只是给模型看的格式说明，宽进；业务校验（entry_id 必须真有、分类对得上……）
还是交给 services/reports.validate_payload，和原来 runner 回传时走同一道关。
"""
from __future__ import annotations

import json
from datetime import date

from pydantic import BaseModel, Field
from pydantic_ai import Agent, PromptedOutput
from sqlalchemy.orm import Session

from .registry import run_agent

INSTRUCTIONS = """你是这个人的私人情报官。用户消息里的 JSON 是他的信息源在某一天里抓到的全部内容。
请把它写成一份当日日报。

读者只有一个人：一个做 AI 产品、写技术内容、自己找选题的独立开发者。
他要的不是标题搬运，是「今天这堆东西里，什么值得我花时间，为什么」。

字段要求：
  headline   一句话概括这一天。不超过 30 字，要具体，不要「AI 领域持续发展」这种废话
  overview   当日概览。3-5 句连贯的中文，说清今天最重要的走向是什么、
             和昨天比有什么变化、有没有值得警惕的信号。不要罗列条目
  outline    大纲。每项 title 是分类名，hint 是一句话说明这个分类今天的要点。顺序按重要性从高到低
  sections   分类叙述。category 必须和 outline 里的 title 一一对应；
             summary 是这个分类今天发生了什么，2-3 句连贯的中文，要有判断，不是把下面的条目复述一遍；
             items 是该分类下的条目：entry_id 原样回填素材里的 id（必须是数字），
             title 是中文标题（可以润色得更说人话），source、url 照抄素材（没有 url 就给 null），
             note 写为什么值得看，1-2 句，写出信息增量，不要复述标题
  watchlist  值得继续跟的线索，2-5 条。没有就给空数组

分类要求：
- 按主题分，不要按来源分。「Hacker News」不是一个分类，「AI 编程工具的定价战」是
- 3-7 个分类。太碎不如合并，太粗不如拆开
- 每个分类下最多 8 条，只留值得看的。今天抓到 200 条不代表 200 条都要进日报
- 明显重复的同一件事（多个源报道同一新闻）合并成一条，source 写最主要的那个
- 如果素材里带了 pain_score，那是社区里被判定为「真痛点」的帖子，
  分数越高越值得单独成类讲

语言：全部用简体中文，包括英文来源的标题。人名、产品名、代码标识符保持原文。"""


class OutlineItem(BaseModel):
    title: str
    hint: str = ""


class ReportItem(BaseModel):
    entry_id: int
    title: str
    source: str | None = None
    url: str | None = None
    note: str = ""


class Section(BaseModel):
    category: str
    summary: str = ""
    items: list[ReportItem] = Field(default_factory=list)


class DailyReportOut(BaseModel):
    headline: str
    overview: str
    outline: list[OutlineItem]
    sections: list[Section]
    watchlist: list[str] = Field(default_factory=list)


# 解析失败给模型两次改正机会（PydanticAI 会把错误回给它）。每次重试都是一整份语料，别给太多。
agent = Agent(output_type=PromptedOutput(DailyReportOut), instructions=INSTRUCTIONS, output_retries=2)


def write_report(db: Session, day: date, corpus: dict, spec: str) -> dict:
    """写一天的日报，返回给 validate_payload 的原始 dict。失败抛 ModelUnavailable。"""
    prompt = f"日期：{day.isoformat()}\n\n" + json.dumps(corpus, ensure_ascii=False)
    result = run_agent(db, agent, prompt, spec=spec, purpose="report", timeout=900)
    return result.output.model_dump(mode="json")
