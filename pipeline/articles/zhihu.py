"""知乎专栏。

流程（和网页编辑器一样）：建草稿 → 传图 → 写入标题和正文（HTML）→ [配话题 → 发布]。
接口来源见 common.py 的说明。发布那一步 `POST www.zhihu.com/api/v4/content/publish`
知乎要求文章至少有一个话题，所以发布模式下按 tags 去搜话题，一个都配不上就停在草稿并说明原因。
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import re
import time
import uuid
from email.utils import formatdate

from .common import Article, PublishError, Session, md_to_html, rehost_images

ID = "zhihu"
LABEL = "知乎"
LOGIN_URL = "https://www.zhihu.com/signin?next=%2F"
LOGIN_COOKIE = "z_c0"
ZH = "https://zhuanlan.zhihu.com"


def _headers(sess: Session, referer: str = ZH + "/write", **extra: str) -> dict[str, str]:
    h = {
        "x-requested-with": "fetch",
        "x-xsrftoken": sess.cookie("_xsrf", "zhihu.com"),
        "Referer": referer,
        "Origin": ZH,
    }
    h.update(extra)
    return h


async def check(sess: Session) -> dict:
    r = await sess.call("GET", "https://www.zhihu.com/api/v4/me", headers={"x-requested-with": "fetch"}, timeout=30)
    if r.status == 200:
        d = r.json()
        if d.get("id"):
            return {"ok": True, "user": d.get("name") or d["id"], "detail": f"知乎 {d.get('name', '')}"}
    return {"ok": False, "user": "", "detail": f"知乎没登录（HTTP {r.status}）"}


async def login_done(context) -> bool:
    """网页扫码登录用：浏览器里的 cookie 已经能调通 /me 就算登录好了。"""
    if not any(c["name"] == LOGIN_COOKIE for c in await context.cookies("https://www.zhihu.com")):
        return False
    r = await context.request.get("https://www.zhihu.com/api/v4/me", headers={"x-requested-with": "fetch"}, fail_on_status_code=False)
    if r.status != 200:
        return False
    try:
        return bool((await r.json()).get("id"))
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ 内容转换
def to_zhihu_html(md: str) -> str:
    html = md_to_html(md)
    # 知乎正文只有两级标题
    html = re.sub(r"<h[12]>", "<h2>", html)
    html = re.sub(r"</h[12]>", "</h2>", html)
    html = re.sub(r"<h[3-6]>", "<h3>", html)
    html = re.sub(r"</h[3-6]>", "</h3>", html)
    # 代码块：<pre><code class="language-x"> → <pre lang="x"><code>
    html = re.sub(r'<pre><code class="language-([\w+#-]+)">', r'<pre lang="\1"><code>', html)
    # 图片要 figure 包着，独占一段的图把外面那层 <p> 去掉
    html = re.sub(
        r'<p>\s*<img alt="([^"]*)" src="([^"]+)"\s*/?>\s*</p>',
        lambda m: f'<figure><img src="{m.group(2)}" data-caption="{m.group(1)}" data-size="normal"></figure>',
        html,
    )
    html = re.sub(
        r'(?<!<figure>)<img alt="([^"]*)" src="([^"]+)"\s*/?>',
        lambda m: f'<figure><img src="{m.group(2)}" data-caption="{m.group(1)}" data-size="normal"></figure>',
        html,
    )
    # 表格：知乎编辑器的块格式
    def table(m: re.Match) -> str:
        inner = m.group(1)
        head = re.search(r"<thead>(.*?)</thead>", inner, re.S)
        body = re.search(r"<tbody>(.*?)</tbody>", inner, re.S)
        rows = (head.group(1) if head else "") + (body.group(1) if body else inner)
        return ('<table data-draft-node="block" data-draft-type="table" data-size="normal" '
                f'data-row-style="normal"><tbody>{rows}</tbody></table>')

    html = re.sub(r"<table>(.*?)</table>", table, html, flags=re.S)
    return html


# ------------------------------------------------------------------ 图片
async def _upload_image(sess: Session, data: bytes, mime: str, _name: str) -> str:
    h = hashlib.md5(data).hexdigest()  # noqa: S324 -- 知乎的图床就按 md5 去重
    r = await sess.call("POST", "https://api.zhihu.com/images", headers=_headers(sess), json_body={"image_hash": h, "source": "article"})
    if r.status != 200:
        raise PublishError(f"知乎图床拒绝了（HTTP {r.status}）：{r.text[:160]}")
    d = r.json()
    f, tok = d["upload_file"], d.get("upload_token") or {}
    if f.get("state") == 1:  # 这张图知乎已经有了
        for _ in range(10):
            rr = await sess.call("GET", f"https://api.zhihu.com/images/{f['image_id']}", headers=_headers(sess))
            info = rr.json() if rr.status == 200 else {}
            if info.get("original_hash"):
                return f"https://pic4.zhimg.com/{info['original_hash']}"
            await asyncio.sleep(1)
        raise PublishError("知乎图片处理超时")
    key = f["object_key"]
    date = formatdate(usegmt=True)
    oss = {"x-oss-date": date, "x-oss-security-token": tok["access_token"], "x-oss-user-agent": "aliyun-sdk-js/6.8.0"}
    canon = "\n".join(f"{k}:{oss[k]}" for k in sorted(oss))
    to_sign = f"PUT\n\n{mime}\n{date}\n{canon}\n/zhihu-pics/{key}"
    sig = base64.b64encode(hmac.new(tok["access_key"].encode(), to_sign.encode(), hashlib.sha1).digest()).decode()
    up = await sess.call(
        "PUT", f"https://zhihu-pics-upload.zhimg.com/{key}",
        headers={"Content-Type": mime, "Authorization": f"OSS {tok['access_id']}:{sig}", "Origin": ZH, "Referer": ZH + "/", **oss},
        data=data,
    )
    if up.status not in (200, 204):
        raise PublishError(f"知乎图床上传失败（HTTP {up.status}）：{up.text[:160]}")
    return f"https://pic4.zhimg.com/{key}" + (".gif" if mime == "image/gif" else "")


# ------------------------------------------------------------------ 发布
async def _topics(sess: Session, draft_id: str, tags: list[str]) -> list[str]:
    """按 tags 搜话题、各取第一个配到草稿上。返回配上的话题名。"""
    got: list[str] = []
    ref = f"{ZH}/p/{draft_id}/edit"
    for tag in tags[:5]:
        r = await sess.call(
            "GET", f"{ZH}/api/autocomplete/topics?token={tag}&max_matches=5&use_similar=0&topic_filter=1",
            headers=_headers(sess, ref),
        )
        found = r.json() if r.status == 200 else []
        topic = next((t for t in found if isinstance(t, dict) and t.get("id")), None)
        if not topic:
            continue
        pr = await sess.call("POST", f"{ZH}/api/articles/{draft_id}/topics", headers=_headers(sess, ref), json_body=topic)
        if pr.status in (200, 201, 204):
            got.append(str(topic.get("name") or tag))
        if len(got) >= 3:
            break
    return got


async def publish(sess: Session, art: Article, mode: str) -> dict:
    r = await sess.call("POST", f"{ZH}/api/articles/drafts", headers=_headers(sess),
                        json_body={"title": art.title, "delta_time": 0, "can_reward": False})
    if r.status not in (200, 201):
        raise PublishError(f"知乎建草稿失败（HTTP {r.status}）：{r.text[:200]}")
    draft_id = str(r.json().get("id") or "")
    if not draft_id:
        raise PublishError(f"知乎建草稿没返回 id：{r.text[:200]}")
    edit_url = f"{ZH}/p/{draft_id}/edit"

    async def up(data: bytes, mime: str, name: str) -> str:
        return await _upload_image(sess, data, mime, name)

    md = await rehost_images(sess, art, art.markdown, up, ("zhimg.com",))
    ref = edit_url
    pr = await sess.call(
        "PATCH", f"{ZH}/api/articles/{draft_id}/draft", headers=_headers(sess, ref),
        json_body={"title": art.title, "content": to_zhihu_html(md), "table_of_contents": False, "delta_time": 30, "can_reward": False},
    )
    if pr.status not in (200, 201, 204):
        raise PublishError(f"知乎写入正文失败（HTTP {pr.status}）：{pr.text[:200]}")
    if art.cover:
        try:
            data, mime, name = await _cover(sess, art)
            cover_url = await up(data, mime, name)
            await sess.call("PATCH", f"{ZH}/api/articles/{draft_id}/draft", headers=_headers(sess, ref),
                            json_body={"titleImage": cover_url, "isTitleImageFullScreen": False, "delta_time": 30})
        except PublishError as exc:
            art.warnings.append(f"封面没传上去：{exc}")
    base = {"platform": ID, "post_id": draft_id, "warnings": art.warnings}
    if mode != "publish":
        return {**base, "status": "draft", "url": edit_url, "detail": "已存为知乎草稿"}

    topics = await _topics(sess, draft_id, art.tags)
    if not topics:
        return {**base, "status": "draft", "url": edit_url, "ok": False,
                "detail": f"知乎发布需要话题，按标签 {art.tags or '（没给标签）'} 没搜到能用的话题，已停在草稿"}
    # 创作声明：有 AI 参与就勾「包含 AI 辅助创作」（取值参考 zhihu_obsidian 的 disclaimer.ts，没在真实账号上验证过）。
    disclaimer = ("ai_creation", "open") if art.ai_generated else ("none", "closed")
    pub = await sess.call(
        "POST", "https://www.zhihu.com/api/v4/content/publish", headers=_headers(sess, ref),
        json_body={
            "action": "article",
            "data": {
                "publish": {"traceId": f"{int(time.time() * 1000)},{uuid.uuid4()}"},
                "extra_info": {
                    "publisher": "pc",
                    "pc_business_params": json.dumps({
                        "column": None, "commentPermission": "anyone", "disclaimer_type": disclaimer[0],
                        "disclaimer_status": disclaimer[1], "table_of_contents_enabled": False,
                        "commercial_report_info": {"commercial_types": []}, "commercial_zhitask_bind_info": None,
                        "canReward": False,
                    }, separators=(",", ":")),
                },
                "draft": {"disabled": 1, "id": draft_id, "isPublished": False},
                "commentsPermission": {"comment_permission": "anyone"},
                "creationStatement": {"disclaimer_type": disclaimer[0], "disclaimer_status": disclaimer[1]},
                "contentsTables": {"table_of_contents_enabled": False},
                "commercialReportInfo": {"isReport": 0},
                "appreciate": {"can_reward": False, "tagline": ""},
                "hybridInfo": {},
            },
        },
    )
    d = pub.json() if pub.status == 200 else {}
    if pub.status != 200 or d.get("message") != "success":
        msg = (d.get("message") if isinstance(d, dict) else "") or pub.text[:200]
        return {**base, "status": "draft", "url": edit_url, "ok": False, "detail": f"知乎发布没成功（HTTP {pub.status}）：{msg}，已停在草稿"}
    return {**base, "status": "published", "url": f"{ZH}/p/{draft_id}", "detail": f"已发布到知乎，话题：{'、'.join(topics)}"}


async def _cover(sess: Session, art: Article) -> tuple[bytes, str, str]:
    from .common import load_image

    return await load_image(sess, art.cover, art.assets_dir)
