"""Typed, attributable storyboard writing for beatreel's prewritten-input mode."""
import json
from typing import Literal
from pydantic import BaseModel, Field, field_validator
from pydantic_ai import Agent, PromptedOutput
from .registry import run_agent, ModelUnavailable

class Visual(BaseModel):
    source: Literal["auto", "screenshot"] = "auto"
    id: str | None = None
    query: str = ""
    prompt: str = ""

class Beat(BaseModel):
    role: str
    text: str = Field(min_length=1, max_length=90)
    visual: Visual = Field(default_factory=Visual)
    @field_validator("text")
    @classmethod
    def one_caption(cls, value):
        if sum(c.isalnum() for c in value) > 28:
            raise ValueError("Split narration into beats of at most 28 letters or digits")
        return value

class Storyboard(BaseModel):
    title: str
    titleShort: str = Field(max_length=16)
    desc: str
    tags: list[str] = Field(default_factory=list)
    beats: list[Beat] = Field(min_length=1, max_length=60)

RULES = """把提供的素材写成短视频分镜。第一句说清讲的是什么，随后讲前因、做法和结果。
只用素材中存在的事实，不能编数字、实验结论和引语。不要开场套话和总结套话。
每拍一句完整口语，最多 26 个字（硬上限 28，不算标点），role 必须沿用模板样例里的角色。
画面描述用英文，说清主体、动作和环境，不含文字、标语和风格词。
提供了截图时，讲到对应内容就使用 source=screenshot 和真实图片 id；未提供的 id 不许编。
titleShort 最多 16 个字，简介和标签用于稿件台发布。"""

_agent = Agent(instructions=RULES, output_type=PromptedOutput(Storyboard), retries=2)

def write(db, *, spec, owner_id, topic, source, rules, template, images):
    sample = template.get("sample") or {}
    roles = {b.get("role") for b in sample.get("beats", []) if b.get("role")}
    if not roles:
        raise ModelUnavailable("模板缺少角色样例，不能写分镜")
    prompt = json.dumps({"topic": topic, "source": source[:16000], "requirements": rules,
                         "template": {"name": template.get("name"), "guidance": template.get("guidance"),
                                      "roles": sorted(roles), "sample": sample}, "images": images}, ensure_ascii=False)
    result = run_agent(db, _agent, prompt, spec=spec, purpose="video", owner_id=owner_id, timeout=900)
    storyboard = result.output.model_dump(exclude_none=True)
    ids = {im["id"] for im in images}
    for beat in storyboard["beats"]:
        if beat["role"] not in roles:
            raise ModelUnavailable("分镜包含模板不认识的角色")
        visual = beat.get("visual") or {}
        if visual.get("source") == "screenshot" and visual.get("id") not in ids:
            raise ModelUnavailable("分镜引用了未提供的截图")
    return storyboard
