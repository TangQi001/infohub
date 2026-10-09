"""CSDN 博客（Markdown 编辑器）。

接口在 bizapi.csdn.net，请求要带 CSDN 前端自己的 HMAC-SHA256 签名头（x-ca-*，密钥是它网页脚本里的常量）。
草稿：saveArticle 的 status=2 / pubStatus=draft；发布：status=0 / pubStatus=publish，且必须有标签。
**发布这一步的字段没有在真实账号上验证过**（开源项目 Wechatsync 只做草稿），第一次发布前先用草稿模式试通。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import uuid

from .common import Article, PublishError, Session, md_to_html, rehost_images

ID = "csdn"
LABEL = "CSDN"
LOGIN_URL = "https://passport.csdn.net/login"
LOGIN_COOKIE = "UserName"
API_KEY = "203803574"
API_SECRET = "9znpamsyl2c7cdrr9sas0le9vbc3r6ba"
BIZ = "https://bizapi.csdn.net"
EDITOR = "https://editor.csdn.net"


def _sign(path: str, method: str) -> dict[str, str]:
    nonce = str(uuid.uuid4())
    if method == "GET":
        s = f"GET\n*/*\n\n\n\nx-ca-key:{API_KEY}\nx-ca-nonce:{nonce}\n{path}"
    else:
        s = f"POST\n*/*\n\napplication/json\n\nx-ca-key:{API_KEY}\nx-ca-nonce:{nonce}\n{path}"
    sig = base64.b64encode(hmac.new(API_SECRET.encode(), s.encode(), hashlib.sha256).digest()).decode()
    h = {
        "accept": "*/*", "x-ca-key": API_KEY, "x-ca-nonce": nonce, "x-ca-signature": sig,
        "x-ca-signature-headers": "x-ca-key,x-ca-nonce", "Origin": EDITOR, "Referer": EDITOR + "/",
    }
    if method != "GET":
        h["content-type"] = "application/json"
    return h


async def check(sess: Session) -> dict:
    path = "/blog-console-api/v3/editor/getBaseInfo"
    r = await sess.call("GET", BIZ + path, headers=_sign(path, "GET"), timeout=30)
    if r.status == 200:
        d = r.json()
        if d.get("code") == 200 and (d.get("data") or {}).get("name"):
            name = d["data"].get("nickname") or d["data"]["name"]
            return {"ok": True, "user": d["data"]["name"], "detail": f"CSDN {name}"}
    return {"ok": False, "user": "", "detail": f"CSDN 没登录（HTTP {r.status}）"}


async def login_done(context) -> bool:
    if not any(c["name"] == LOGIN_COOKIE for c in await context.cookies("https://www.csdn.net")):
        return False
    path = "/blog-console-api/v3/editor/getBaseInfo"
    r = await context.request.get(BIZ + path, headers=_sign(path, "GET"), fail_on_status_code=False)
    if r.status != 200:
        return False
    try:
        d = await r.json()
    except Exception:  # noqa: BLE001
        return False
    return d.get("code") == 200 and bool((d.get("data") or {}).get("name"))


async def _upload_image(sess: Session, data: bytes, mime: str, name: str) -> str:
    ext = {"image/png": "png", "image/gif": "gif", "image/webp": "webp"}.get(mime, "jpg")
    path = "/resource-api/v1/image/direct/upload/signature"
    r = await sess.call("POST", BIZ + path, headers=_sign(path, "POST"),
                        json_body={"imageTemplate": "", "appName": "direct_blog_markdown", "imageSuffix": ext})
    d = r.json() if r.status == 200 else {}
    if d.get("code") != 200 or not d.get("data"):
        raise PublishError(f"CSDN 图床没给上传签名（HTTP {r.status}）：{r.text[:160]}")
    u = d["data"]
    c = u["customParam"]
    form = {
        "key": u["filePath"], "policy": u["policy"], "signature": u["signature"],
        "callbackBody": u["callbackBody"], "callbackBodyType": u["callbackBodyType"], "callbackUrl": u["callbackUrl"],
        "AccessKeyId": u["accessId"], "x:rtype": c["rtype"], "x:filePath": c["filePath"], "x:isAudit": str(c["isAudit"]),
        "x:x-image-app": c["x-image-app"], "x:type": c["type"], "x:x-image-suffix": c["x-image-suffix"], "x:username": c["username"],
        "file": {"name": f"image.{ext}", "mimeType": mime, "buffer": data},
    }
    up = await sess.call("POST", u["host"], headers={"Origin": EDITOR, "Referer": EDITOR + "/"}, multipart=form)
    j = up.json() if up.status == 200 else {}
    url = (j.get("data") or {}).get("imageUrl")
    if j.get("code") != 200 or not url:
        raise PublishError(f"CSDN 图床上传失败（HTTP {up.status}）：{up.text[:160]}")
    return url


async def publish(sess: Session, art: Article, mode: str) -> dict:
    if mode == "publish" and not art.tags:
        raise PublishError("CSDN 发布必须有标签（最多 5 个）")

    async def up(data: bytes, mime: str, name: str) -> str:
        return await _upload_image(sess, data, mime, name)

    md = await rehost_images(sess, art, art.markdown, up, ("csdnimg.cn", "csdn.net"))
    publishing = mode == "publish"
    path = "/blog-console-api/v3/mdeditor/saveArticle"
    body = {
        "title": art.title, "markdowncontent": md, "content": md_to_html(md),
        "readType": "public", "level": 0, "tags": ",".join(art.tags[:5]),
        "status": 0 if publishing else 2, "categories": "", "type": "original" if art.original else "repost",
        "original_link": "", "authorized_status": False, "not_auto_saved": "1", "source": "pc_mdeditor",
        "cover_images": [], "cover_type": 1, "is_new": 1, "vote_id": 0, "resource_id": "",
        "pubStatus": "publish" if publishing else "draft", "creator_activity_id": "",
        "description": art.summary[:256],
    }
    r = await sess.call("POST", BIZ + path, headers=_sign(path, "POST"), json_body=body)
    d = r.json() if r.status == 200 else {}
    base = {"platform": ID, "warnings": art.warnings}
    if d.get("code") != 200 or not (d.get("data") or {}).get("id"):
        raise PublishError(f"CSDN 保存失败（HTTP {r.status}）：{d.get('msg') or d.get('message') or r.text[:200]}")
    pid = str(d["data"]["id"])
    if publishing:
        url = (d["data"].get("url")) or f"https://blog.csdn.net/{await _user(sess)}/article/details/{pid}"
        return {**base, "post_id": pid, "status": "published", "url": url, "detail": "已发布到 CSDN"}
    return {**base, "post_id": pid, "status": "draft", "url": f"{EDITOR}/md?articleId={pid}", "detail": "已存为 CSDN 草稿"}


async def _user(sess: Session) -> str:
    return (await check(sess)).get("user") or ""
