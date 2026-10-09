#!/usr/bin/env python3
"""InfoHub 工作台助手 -- the host side of the CreateHub workbench buttons.

The API container mounts the factory and the tutorial library read-only and
cannot run the Node pipeline, so a workbench button records an ops_request
and this long-running service does the work on the host:

    every 5 s    GET  /api/workbench/ops/next          -> one request, or nothing
                 run it (fixed list of actions, below)
                 POST /api/workbench/ops/<id>/result
    every 10 min refresh the tutorial index + per-unit previews, and the
                 beatreel status/template list/model config, so the pages are
                 never stale even when nobody clicks anything
    every 60 s   copy the models chosen on the web page into models.yaml /
                 models.env (apply.mjs --set) when they differ

Nothing here spends money: no model calls, no rendering. (Listing a
gateway's models and editing beatreel's config are free.) The paid work stays
behind infohub-create (the video runner), which the user switches on and off.
Standard library only, same as report_runner.py / create_runner.py.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

API = os.environ.get("INFOHUB_API", "http://127.0.0.1:8100/api").rstrip("/")
TOKEN = os.environ.get("INFOHUB_AUTH_TOKEN", "").strip()
BEATREEL = os.environ.get("BEATREEL_API", "http://127.0.0.1:7788/api/v1").rstrip("/")
BEATREEL_KEYS = Path(os.environ.get("BEATREEL_KEYS", str(Path.home() / ".config/beatreel/keys.env")))
# 网页能改的 beatreel 配置：只有选模型用得到的这几项。和 api/workbench.py 的
# BEATREEL_EDITABLE 是同一张表 —— API 收请求时验过一次，这里交给 beatreel 前再验一次。
BEATREEL_MODEL_KEYS = {
    "llm": ("provider", "baseUrl", "model"),
    "image": ("provider", "baseUrl", "model", "size"),
    "tts": ("provider", "baseUrl", "model", "voice", "rate"),
    "video": ("provider", "baseUrl", "model", "resolution"),
}
STORE = Path(os.environ.get("INFOHUB_STORE", str(Path.home() / "Project/Store/infohub")))
FACTORY = Path(os.environ.get("CF_FACTORY", str(STORE / "factory")))
STATUS = STORE / "createhub" / "_status"
PIPELINE = Path(__file__).resolve().parent.parent / "pipeline"
LIBRARY_TOOL = PIPELINE / "content-factory" / "tutorial-library.mjs"
WEB_TUTORIALS = PIPELINE / "content-factory" / "web-tutorials.mjs"
POLL = 5
REFRESH_EVERY = 600
STAGES = ("1-稿件", "2-出片中", "3-待确认", "4-待发布", "5-已发布")
# 和 api/workbench.py 的 FACTORY_TRANSITIONS 是同一张表。API 收请求时验过一次，
# 这里落盘前对着**磁盘上现在的状态**再验一次：排队这几秒里状态机可能已经把它搬走或改了。
TRANSITIONS = {
    ("1-稿件", "draft"): {"done"},
    ("1-稿件", "done"): {"draft"},
    ("2-出片中", "failed"): {"rendering"},
    ("3-待确认", "review"): {"approved", "done"},
    ("3-待确认", "approved"): {"review"},
}


def log(msg: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} ops-runner: {msg}", flush=True)


def api(path: str, *, method: str = "GET", body: dict | None = None, base: str = API, timeout: int = 30) -> dict:
    req = urllib.request.Request(
        base + path,
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    if TOKEN and base == API:
        req.add_header("Authorization", f"Bearer {TOKEN}")
    # 本机接口，不走系统代理。
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as res:
        return json.loads(res.read().decode() or "{}")


def run(cmd: list[str], *, timeout: int, env: dict | None = None, cwd: Path | None = None) -> tuple[bool, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd)
    except subprocess.TimeoutExpired:
        return False, f"超过 {timeout // 60} 分钟没跑完，已中止"
    except OSError as exc:
        return False, f"起不来：{exc}"
    out = ((p.stdout or "") + (p.stderr or "")).strip()
    return p.returncode == 0, out[-4000:] or f"退出码 {p.returncode}"


# ------------------------------------------------------------------ actions
def library_refresh() -> tuple[bool, str]:
    STATUS.mkdir(parents=True, exist_ok=True)
    return run(
        ["node", str(LIBRARY_TOOL), "--write", str(STATUS / "tutorials.json"),
         "--units", str(STATUS / "tutorial-units")],
        timeout=300,
    )


def web_tutorials() -> tuple[bool, str]:
    # 和 wb-web-tutorials.service 一样的环境：国内站直连（系统代理到不了国内站），
    # 拉上游教程仓库时脚本自己临时挂代理。
    env = dict(os.environ)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        env[k] = ""
    env["NO_PROXY"] = env["no_proxy"] = "*"
    ok, out = run(["node", str(WEB_TUTORIALS)], timeout=30 * 60, env=env)
    if ok:
        library_refresh()
    return ok, out



def tutorial_topics_refill() -> tuple[bool, str]:
    """视频管线「教程选题池」不够 9 个题时请求的：tuoken 的 topics.mjs 从 WorkBuddy教程/ 的资料里补一批。

    要调 pi（约一分钟），环境和原来的 tuoken-write.service 一样：先 source env.sh 拿 models.env。
    topics.mjs 自己有「一天最多补一次」的闸门。
    """
    tool = Path.home() / "tuoken/current/tools/topics.mjs"
    if not tool.exists():
        return False, f"找不到 {tool}"
    return run(["bash", "-lc", f"source ~/tuoken/env.sh && exec node {tool} --min 9"],
               timeout=15 * 60, cwd=Path.home() / "tuoken")


def _key_env_names() -> list[str]:
    """beatreel 的 keys.env 里配了哪些密钥变量 —— **只要名字**，值永远不出这台机器。

    网页的模型设置里，密钥只能选成 `env:NAME` 引用：换生图服务商时，
    跟着换成那家的变量名，而不是把密钥本身经过 InfoHub 传一遍。
    """
    names: list[str] = []
    try:
        for line in BEATREEL_KEYS.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)", line)
            if m and m.group(2).strip().strip("'\""):
                names.append(m.group(1))
    except OSError:
        pass
    return names


def _model_config(cfg: dict) -> dict:
    """beatreel 配置里和模型有关的四段。密钥只留 env: 引用，内联的密钥只说「已填」。"""
    out: dict = {}
    for section, keys in BEATREEL_MODEL_KEYS.items():
        cur = cfg.get(section) or {}
        sec = {k: cur.get(k) for k in keys if k in cur}
        key = str(cur.get("apiKey") or "")
        sec["apiKey"] = key if key.startswith("env:") or not key else "(已填，写在 beatreel 配置里)"
        out[section] = sec
    return out


def beatreel_status() -> tuple[bool, str]:
    """beatreel 活着没有、什么版本、有哪些模板、模型怎么配的，写成 _status/beatreel.json 给网页读。"""
    data: dict = {"checked_at": datetime.now().astimezone().isoformat()}
    try:
        data["health"] = api("/health", base=BEATREEL, timeout=8)
        data["templates"] = [
            {k: t.get(k) for k in ("id", "name", "tagline", "category", "aspect")}
            for t in api("/templates", base=BEATREEL, timeout=20)
        ]
        jobs = api("/jobs", base=BEATREEL, timeout=20)
        data["jobs"] = [
            {k: j.get(k) for k in ("id", "state", "title", "topic", "template", "createdAt", "endedAt")}
            for j in (jobs if isinstance(jobs, list) else [])[:10]
        ]
        ok = True
    except (urllib.error.URLError, OSError, ValueError) as exc:
        data["error"] = f"连不上 beatreel（{BEATREEL}）：{exc}"
        ok = False
    if ok:
        # 模型设置是后加的：老版本的 beatreel 没有这两个接口，不能因此把整份状态判成失败。
        try:
            data["config"] = _model_config(api("/config", base=BEATREEL, timeout=10))
            presets = api("/presets", base=BEATREEL, timeout=10)
            data["presets"] = {k: presets.get(k) for k in ("llm", "tts", "image", "imageDefaults", "video")}
            data["key_envs"] = _key_env_names()
        except (urllib.error.URLError, OSError, ValueError) as exc:
            data["config_error"] = f"读不到 beatreel 的模型配置：{exc}"
    STATUS.mkdir(parents=True, exist_ok=True)
    tmp = STATUS / "beatreel.json.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATUS / "beatreel.json")
    return ok, data.get("error") or f"beatreel {data['health'].get('version', '?')}，{len(data['templates'])} 个模板"


def _clean_sections(p: dict) -> dict:
    """请求里的配置只留白名单里的段和键；密钥只收 env:NAME 引用或空。"""
    out: dict = {}
    for section, keys in BEATREEL_MODEL_KEYS.items():
        sec = p.get(section)
        if not isinstance(sec, dict):
            continue
        clean = {k: sec[k] for k in keys if k in sec}
        if "apiKey" in sec:
            key = str(sec["apiKey"] or "")
            if key and not re.fullmatch(r"env:[A-Za-z_][A-Za-z0-9_]*", key):
                raise ValueError(f"{section}.apiKey 只能写成 env:变量名")
            clean["apiKey"] = key
        if clean:
            out[section] = clean
    return out


def beatreel_config(p: dict) -> tuple[bool, str]:
    """把网页上改的模型写进 beatreel 的配置（PUT /config 按段合并，没提到的键原样保留）。"""
    body = _clean_sections(p)
    if not body:
        return False, "没有要改的项"
    api("/config", method="PUT", body=body, base=BEATREEL, timeout=20)
    beatreel_status()
    changed = "，".join(f"{s}.{k} = {v if v != '' else '（空）'}" for s, sec in body.items() for k, v in sec.items())
    return True, f"已改 beatreel：{changed}。下一条 beatreel 任务开始用。"


def beatreel_models(p: dict) -> tuple[bool, str]:
    """问 beatreel：按这一段的配置（服务商、地址、密钥），能选哪些模型。结果是一段 JSON。"""
    section = p.get("section")
    if section not in ("llm", "image"):
        return False, "只有 llm 和 image 能列模型"
    body: dict = {"section": section}
    body.update(_clean_sections({section: p.get(section) or {}}))
    res = api("/models", method="POST", body=body, base=BEATREEL, timeout=40)
    if not res.get("ok"):
        return False, json.dumps({"error": res.get("error") or "beatreel 没说原因"}, ensure_ascii=False)
    ids = [m.get("id") for m in res.get("models") or [] if m.get("id")]
    # 结果栏最多存 8000 字；网关上几百个模型时截一截，够挑了。
    out = {"models": ids, "total": res.get("total"), "filtered": res.get("filtered")}
    while len(json.dumps(out, ensure_ascii=False)) > 7800 and out["models"]:
        out["models"] = out["models"][:-20]
        out["truncated"] = True
    return True, json.dumps(out, ensure_ascii=False)


def _item(stage: str, slug: str) -> Path:
    if stage not in STAGES or not slug or "/" in slug or slug.startswith("."):
        raise ValueError("阶段或稿件名不合法")
    d = FACTORY / stage / slug
    if not (d / "index.md").is_file():
        raise ValueError(f"{stage}/{slug} 不在了（多半是状态机已经把它搬走了），什么都没改")
    return d


def _status_of(text: str) -> str:
    m = re.search(r"^status:\s*(\S+)", text.split("\n---", 1)[0], re.M)
    return m.group(1) if m else ""


def _keep_history(d: Path, text: str) -> None:
    """改之前留一份：网页上一个误点不该把人写了半天的稿子弄没。"""
    hist = d / "_历史"
    hist.mkdir(exist_ok=True)
    (hist / f"index-{datetime.now():%Y%m%d-%H%M%S-%f}.md").write_text(text, encoding="utf-8")


def factory_status(p: dict) -> tuple[bool, str]:
    d = _item(p.get("stage", ""), p.get("slug", ""))
    text = (d / "index.md").read_text(encoding="utf-8")
    now = _status_of(text)
    want = p.get("status", "")
    if want not in TRANSITIONS.get((p["stage"], now), set()):
        return False, f"现在的状态是 {now or '空'}，不能改成 {want}（网页上看到的可能已经过时）"
    head, sep, rest = text.partition("\n---")
    if re.search(r"^status:.*$", head, re.M):
        head = re.sub(r"^status:.*$", f"status: {want}", head, count=1, flags=re.M)
    else:
        head = head.rstrip() + f"\nstatus: {want}"
    # 「通过」时一起写的发布目标：上传平台、上传账号（watch.mjs 交给分发器时读）。只认这两个键。
    for key, val in (p.get("fm") or {}).items():
        if key not in ("上传平台", "上传账号") or "\n" in str(val):
            continue
        line = f"{key}: {val}"
        if re.search(rf"^{key}:.*$", head, re.M):
            head = re.sub(rf"^{key}:.*$", lambda _m: line, head, count=1, flags=re.M)
        else:
            head = head.rstrip() + f"\n{line}"
    _keep_history(d, text)
    (d / "index.md").write_text(head + sep + rest, encoding="utf-8")
    return True, f"{p['stage']}/{p['slug']}：{now} → {want}"


def factory_write(p: dict) -> tuple[bool, str]:
    d = _item(p.get("stage", ""), p.get("slug", ""))
    new = str(p.get("text") or "")
    if not new.startswith("---"):
        return False, "开头的 --- 属性块不能删"
    old = (d / "index.md").read_text(encoding="utf-8")
    if _status_of(old) not in ("draft", "review", "done"):
        return False, f"状态已经是 {_status_of(old)}，不能再改正文"
    if _status_of(new) != _status_of(old):
        return False, "正文里的 status 和磁盘上的不一样：改状态请用按钮，别在正文里改"
    _keep_history(d, old)
    tmp = d / ".index.md.tmp"
    tmp.write_text(new, encoding="utf-8")
    tmp.replace(d / "index.md")
    return True, f"{p['stage']}/{p['slug']} 已保存（旧版在 _历史/）"


# 模型（2026-09-16 加）：网页上选的模型存在设置里，键名 = model_ 加 models.yaml 的渠道名
# （横杠换下划线）。这里每轮比一次，值不一样才调 apply.mjs 改那一行、重新渲染 models.env。
#
# 为什么放在工作台助手里：容器写不了宿主机上的文件，而助手常驻、不花钱、本来就在跟 API 说话。
# 2026-10-03 之前放在 create_runner 里，可出片定时器 09-27 起整个停着，网页上换的模型一直没同步。
# 渲染出来的 env 由各个 systemd 单元**下次启动时**读——所以在网页上换完模型，
# 是之后才开始跑的那条任务用新模型，正在跑的那条不受影响。
MODELS_TOOL = PIPELINE / "content-pipeline" / "apply.mjs"
# 生效的那份在 ~/.config 下（apply.mjs --set 改的就是它），仓库里的只是默认值。
MODELS_YAML = next(
    (p for p in (Path.home() / ".config/content-pipeline/models.yaml",
                 PIPELINE / "content-pipeline" / "models.yaml") if p.exists()),
    Path.home() / ".config/content-pipeline/models.yaml",
)
MODEL_CHANNELS = ("infohub-report", "content-factory-daily", "tuoken-pi", "explain-image")
MODEL_SYNC_EVERY = 60


def _yaml_models() -> dict[str, str]:
    """models.yaml 里每个渠道现在写的是什么。只有「键: 值」一种行，不引 yaml 库（理由见 models.mjs）。"""
    out: dict[str, str] = {}
    try:
        for line in MODELS_YAML.read_text(encoding="utf-8").splitlines():
            body = line.split("#", 1)[0].rstrip()
            if not body.startswith(" ") or ":" not in body:
                continue
            key, _, val = body.partition(":")
            if val.strip():
                out[key.strip()] = val.strip()
    except OSError:
        pass
    return out


def sync_models() -> None:
    if not MODELS_TOOL.exists():
        return
    try:
        raw = api("/settings")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        log(f"模型同步：读设置失败 {exc}")
        return
    fields = raw if isinstance(raw, list) else (raw.get("fields") or [])
    chosen = {f["key"]: f.get("value") for f in fields if isinstance(f, dict) and f.get("key")}
    current = _yaml_models()
    args: list[str] = []
    for channel in MODEL_CHANNELS:
        want = str(chosen.get("model_" + channel.replace("-", "_")) or "").strip()
        # 设置里没有、或者写得不像 provider/model 的一律不动文件：宁可保持现状，
        # 也不要把一个跑不通的模型写进产线。
        if want and "/" in want and want != current.get(channel):
            args += ["--set", f"{channel}={want}"]
    if not args:
        return
    try:
        proc = subprocess.run(["node", str(MODELS_TOOL), *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log(f"模型同步失败：{exc}")
        return
    if proc.returncode:
        log(f"模型同步失败（退出码 {proc.returncode}）：{(proc.stderr or proc.stdout).strip()[:300]}")
    else:
        log("模型已按网页上的设置更新：" + "、".join(a for a in args if a != "--set"))



MODULES_JSON = PIPELINE / "system" / "modules.json"
COLLECT = PIPELINE / "system" / "collect.py"


def _registered_timers() -> set[str]:
    """modules.json 里登记过的定时器：网页上能开关的只有这些。"""
    try:
        reg = json.loads(MODULES_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {
        str(p.get("unit"))
        for m in reg.get("modules") or []
        for p in m.get("probes") or []
        if str(p.get("unit", "")).endswith(".timer")
    }


def unit_set(p: dict) -> tuple[bool, str]:
    """开 = enable --now（现在开、开机也开），关 = disable --now（现在停、开机也不起）。

    只 stop 不 disable 的话，机器一重启定时器又自己起来——2026-09-27 停掉的那 7 个就是这样：
    停着，但一直是 enabled。改完立刻跑一次采集器，流程图上的状态马上对得上。
    """
    name = str(p.get("unit") or "")
    if name not in _registered_timers():
        return False, f"{name} 不在 modules.json 登记的定时器里，不能从网页开关"
    on = bool(p.get("on"))
    ok, out = run(["systemctl", "--user", "enable" if on else "disable", "--now", name], timeout=30)
    if not ok:
        return False, f"systemctl 失败：{out[-300:]}"
    run(["python3", str(COLLECT)], timeout=120)
    state = subprocess.run(["systemctl", "--user", "is-active", name], capture_output=True, text=True).stdout.strip()
    return True, f"{name} 已{'打开' if on else '关掉'}（现在 {state}）"


# ------------------------------------------------------------------ 自媒体账号：检查登录、扫码登录
# 和分发器（tuoken tools/dispatcher.mjs）用的是同一份 social-auto-upload、同一种调用方式，
# 所以这里检查出来「登录有效」，分发器发的时候也认。cookie 在 <sau>/cookies/<平台>_<账号>.json。
SAU = Path(os.environ.get("TUOKEN_SAU", str(Path.home() / "tools/social-auto-upload")))
LOGINS = STATUS / "logins"
ACCOUNT_KEY = re.compile(r"[a-z0-9_-]{1,32}")
# 图文平台（2026-10-09）：不走 sau，由 pipeline/articles 里各平台的模块发文章；登录态照样是 <sau>/cookies/ 里同一种文件。
ARTICLE_PLATFORMS = {"zhihu", "csdn"}
ACCOUNT_PLATFORMS = {"douyin", "xiaohongshu", "kuaishou", "bilibili"} | ARTICLE_PLATFORMS
ARTICLE_CLI = PIPELINE / "articles" / "article_cli.py"
REMOTE_LOGIN = Path(__file__).resolve().parent / "remote_login.py"
LOGIN_HARD_LIMIT = 16 * 60   # 秒：远程登录脚本自己 15 分钟收，这里再兜一层
LOGIN_INPUT_TYPES = {"click", "type", "key", "scroll", "reload"}
_logins: dict[str, dict] = {}  # "<平台>_<key>" → {"proc", "cancel"}


def _account_ref(p: dict) -> tuple[str, str, int]:
    plat, key, aid = str(p.get("platform") or ""), str(p.get("key") or ""), int(p.get("id") or 0)
    if plat not in ACCOUNT_PLATFORMS or not ACCOUNT_KEY.fullmatch(key) or aid <= 0:
        raise ValueError(f"账号参数不对：{plat}/{key}")
    return plat, key, aid


def _article_cli(args: list[str], *, timeout: int) -> tuple[dict | None, str]:
    """跑 article_cli.py（在 sau 的 venv 里），取最后一行 `RESULT {json}`。"""
    ok, out = run(
        [str(SAU / ".venv/bin/python"), str(ARTICLE_CLI), *args], timeout=timeout, cwd=SAU,
        env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1"),
    )
    for line in reversed(out.splitlines()):
        if line.startswith("RESULT "):
            try:
                return json.loads(line[7:]), out
            except ValueError:
                break
    return None, out


def _check_login(plat: str, key: str) -> tuple[bool | None, str]:
    if plat in ARTICLE_PLATFORMS:
        res, out = _article_cli(["check", "--platform", plat, "--account", key], timeout=90)
        if res is None:
            return None, (out.strip().splitlines() or ["检查没跑出结果"])[-1][:300]
        return bool(res.get("ok")), str(res.get("detail") or "")
    ok, out = run(
        ["xvfb-run", "-a", "-s", "-screen 0 1440x2560x24", "uv", "run", "sau", plat, "check", "--account", key],
        timeout=240, cwd=SAU, env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1"),
    )
    text = out.strip()[-600:]
    if not ok and "超过" in out and "分钟没跑完" in out:
        return None, "检查超时，没查出结果"
    good = ok and re.search(r"valid|有效", out) and not re.search(r"invalid|无效|失效|过期|expired", out, re.I)
    return bool(good), text.splitlines()[-1] if text else ""


def account_check(p: dict) -> tuple[bool, str]:
    plat, key, aid = _account_ref(p)
    good, detail = _check_login(plat, key)
    api(f"/accounts/{aid}/login-status", method="POST", body={"ok": good, "detail": detail[:2000]})
    return True, f"{plat}/{key}：{'登录有效' if good else '没查到有效登录' if good is False else '没查出来'}（{detail[:120]}）"


def _login_state(name: str, **fields: object) -> None:
    LOGINS.mkdir(parents=True, exist_ok=True)
    path = LOGINS / f"{name}.json"
    try:
        cur = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cur = {}
    cur.update(fields, updated_at=datetime.now().astimezone().isoformat())
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cur, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _free_display() -> int:
    for n in range(120, 160):
        if not Path(f"/tmp/.X11-unix/X{n}").exists() and not Path(f"/tmp/.X{n}-lock").exists():
            return n
    raise RuntimeError("找不到空闲的虚拟屏号")


def _login_worker(plat: str, key: str, aid: int) -> None:
    """在一块虚拟屏上跑 remote_login.py：浏览器画面一帧帧给网页看，网页上的点击、输入照着做到页面上。

    2026-10-05 之前直接跑 `sau <平台> login`、只给网页看二维码：抖音扫码确认后还要一步身份验证，
    网页那头的人看不见也点不了，sau 两分钟一到判超时。现在整个登录页都在网页上，要输验证码就输。
    """
    name = f"{plat}_{key}"
    slot = _logins[name]
    xvfb = proc = None
    log_path = LOGINS / f"{name}.log"
    log_fh = None
    try:
        disp = _free_display()
        xvfb = subprocess.Popen(["Xvfb", f":{disp}", "-screen", "0", "1600x1000x24", "-nolisten", "tcp"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(2)
        env = dict(os.environ, DISPLAY=f":{disp}", PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        log_fh = log_path.open("w", encoding="utf-8")
        proc = subprocess.Popen(
            [str(SAU / ".venv/bin/python"), str(REMOTE_LOGIN), "--platform", plat, "--account", key,
             "--dir", str(LOGINS), "--name", name],
            cwd=SAU, env=env, stdout=log_fh, stderr=subprocess.STDOUT,
        )
        slot["proc"] = proc
        frame = LOGINS / f"{name}.jpg"
        started = time.monotonic()
        shown = False
        while proc.poll() is None:
            if slot.get("cancel"):
                (LOGINS / f"{name}.stop").touch()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                break
            if time.monotonic() - started > LOGIN_HARD_LIMIT:
                proc.terminate()
                break
            if not shown and frame.exists():
                shown = True
                _login_state(name, state="waiting",
                             message="下面就是服务器上那个浏览器的画面：用手机扫二维码；要输验证码、点按钮，就在画面上操作")
            time.sleep(1)
        try:
            code = proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            code = -1
        log_fh.close()
        log_fh = None
        tail = " ".join(log_path.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-2:])
        if slot.get("cancel") or code == 3:
            _login_state(name, state="cancelled", message="已取消")
        elif code == 2:
            _login_state(name, state="failed", message="好几分钟没登录上（也没人操作），二维码多半过期了，点重试")
        elif code != 0:
            _login_state(name, state="failed", message=f"登录脚本出错了：{tail[:200]}")
        else:
            _login_state(name, state="checking", message="页面显示已经登录，正在检查…")
            good, detail = _check_login(plat, key)
            api(f"/accounts/{aid}/login-status", method="POST", body={"ok": good, "detail": detail[:2000]})
            if good:
                _login_state(name, state="done", message="登录成功")
            else:
                _login_state(name, state="failed", message=f"页面像是登录了，但检查没通过：{detail[:200]}")
        log(f"account login {name}: exit {code}, {json.loads((LOGINS / f'{name}.json').read_text(encoding='utf-8')).get('state')}")
    except Exception as exc:  # noqa: BLE001 -- 后台线程里的错必须写到状态文件，不然网页一直转圈
        _login_state(name, state="failed", message=f"出错：{exc}")
        log(f"account login {name} crashed: {exc}")
    finally:
        if log_fh:
            log_fh.close()
        if proc and proc.poll() is None:
            proc.kill()
        if xvfb:
            xvfb.terminate()
        for ext in ("cmd", "stop"):
            (LOGINS / f"{name}.{ext}").unlink(missing_ok=True)
        _logins.pop(name, None)


def account_login_input(p: dict) -> tuple[bool, str]:
    """网页上对登录画面的一次操作（点一下、输入、按键），追加给正在跑的 remote_login.py。"""
    plat, key, _aid = _account_ref(p)
    name = f"{plat}_{key}"
    if name not in _logins:
        return False, "这个号现在没有在登录"
    cmd = p.get("input") or {}
    if cmd.get("type") not in LOGIN_INPUT_TYPES:
        return False, "不认识的操作"
    with (LOGINS / f"{name}.cmd").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(cmd, ensure_ascii=False) + "\n")
    return True, f"已发给浏览器：{cmd.get('type')}"


def account_login(p: dict) -> tuple[bool, str]:
    """开始扫码登录：起一个后台线程就回话，不占着助手的队列（一次登录要等人好几分钟）。"""
    plat, key, aid = _account_ref(p)
    name = f"{plat}_{key}"
    if plat == "bilibili":
        # sau 的 B 站登录走 biliup 的交互式终端菜单（没有终端就直接拒绝），后台跑不了。
        msg = (f"B 站扫码要在服务器终端里做一次：ssh owner-server，然后 "
               f"cd ~/tools/social-auto-upload && uv run sau bilibili login --account {key}，"
               "选扫码登录、用 B 站 App 扫；做完回来点「检查登录」。")
        _login_state(name, state="failed", message=msg, started_at=datetime.now().astimezone().isoformat())
        return True, msg
    if name in _logins:
        return True, "这个号的扫码登录已经在进行了"
    _logins[name] = {}
    # 上一次的画面不能留着：网页会把旧二维码当成新的给人扫。
    for ext in ("png", "jpg", "page.json"):
        (LOGINS / f"{name}.{ext}").unlink(missing_ok=True)
    _login_state(name, state="starting", message="正在打开登录页…", started_at=datetime.now().astimezone().isoformat())
    threading.Thread(target=_login_worker, args=(plat, key, aid), daemon=True).start()
    return True, f"{plat}/{key} 扫码登录已开始"


def account_login_cancel(p: dict) -> tuple[bool, str]:
    plat, key, _aid = _account_ref(p)
    slot = _logins.get(f"{plat}_{key}")
    if not slot:
        return True, "没有正在进行的登录"
    slot["cancel"] = True
    return True, "已取消"


def _assets_dir(ref: str) -> str:
    """文章记的素材目录是「<根>:<相对路径>」（api 容器里的挂载点是另一套路径，只有根名通用），
    这里换成宿主机上的真实目录。和 pipeline/paths.mjs 的 FILE_ROOTS 是同一张表。"""
    if not ref:
        return ""
    root, _, rel = ref.partition(":")
    roots = {
        "uploads": STORE / "uploads",
        "library": STORE / "library",
        "factory": FACTORY,
        "wb": Path.home() / "Backups/Transfer_home/WorkBuddy教程",
        "tuoken": Path.home() / "tuoken/content",
    }
    base = roots.get(root)
    if base is None:
        raise ValueError(f"文章的素材目录根不认识：{root}")
    target = (base / rel).resolve()
    if base.resolve() != target and base.resolve() not in target.parents:
        raise ValueError("文章的素材目录跑出了根目录")
    return str(target)


def article_publish(p: dict) -> tuple[bool, str]:
    """把 article_posts 里的一篇文章发到它选的各个平台（草稿或直接发布，建文章时定好的）。

    结果每个平台一条，回写给 /api/articles/<id>/result；这里返回的 ok 只表示「助手把活干完了」，
    某个平台没发成功不算助手失败（失败原因在文章的结果里，网页上看）。
    """
    aid = int(p.get("id") or 0)
    if aid <= 0:
        return False, "没有文章 id"
    art = api(f"/articles/{aid}")
    api(f"/articles/{aid}/result", method="POST", body={"running": True})
    try:
        assets = _assets_dir(art.get("assets_dir") or "")
    except ValueError as exc:
        api(f"/articles/{aid}/result", method="POST", body={"results": [], "detail": str(exc)})
        return False, str(exc)
    job = {
        "title": art["title"], "markdown": art["markdown"], "tags": art.get("tags") or [], "summary": art.get("summary") or "",
        "cover": art.get("cover") or "", "assets_dir": assets, "mode": art.get("mode") or "draft",
        "ai_generated": bool(art.get("ai_generated")),
        "targets": [{"platform": t["platform"], "account": t["account"]} for t in art.get("targets") or []],
    }
    jobs = STATUS / "articles"
    jobs.mkdir(parents=True, exist_ok=True)
    job_file = jobs / f"{aid}.json"
    job_file.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    try:
        res, out = _article_cli(["publish", "--job", str(job_file)], timeout=15 * 60)
    finally:
        job_file.unlink(missing_ok=True)
    if res is None:
        api(f"/articles/{aid}/result", method="POST",
            body={"results": [], "detail": f"发布脚本没跑出结果：{out.strip()[-400:]}"})
        return False, f"发布脚本没跑出结果：{out.strip()[-200:]}"
    rows = [{k: v for k, v in r.items() if k != "warnings" or v} for r in res.get("results") or []]
    api(f"/articles/{aid}/result", method="POST", body={"results": rows, "detail": "" if rows else str(res.get("detail") or "")})
    return True, f"文章 {aid}：" + "；".join(f"{r.get('platform')} {'✓' if r.get('ok') else '✗'} {r.get('detail', '')[:60]}" for r in rows)


ACTIONS = {
    "article_publish": article_publish,
    "library_refresh": lambda p: library_refresh(),
    "web_tutorials": lambda p: web_tutorials(),
    "tutorial_topics_refill": lambda p: tutorial_topics_refill(),
    "beatreel_status": lambda p: beatreel_status(),
    "beatreel_config": beatreel_config,
    "beatreel_models": beatreel_models,
    "unit_set": unit_set,
    "account_check": account_check,
    "account_login": account_login,
    "account_login_cancel": account_login_cancel,
    "account_login_input": account_login_input,
    "factory_status": factory_status,
    "factory_write": factory_write,
}


def handle(job: dict) -> None:
    fn = ACTIONS.get(job["action"])
    started = time.monotonic()
    try:
        ok, out = fn(job.get("payload") or {}) if fn else (False, f"不认识的动作 {job['action']}")
    except Exception as exc:  # noqa: BLE001 -- the request must hear about it
        ok, out = False, f"出错：{exc}"
    log(f"#{job['id']} {job['action']} {'ok' if ok else 'FAILED'} in {time.monotonic() - started:.1f}s: {out[:200]}")
    api(f"/workbench/ops/{job['id']}/result", method="POST", body={"ok": ok, "result": out})


def main() -> int:
    log(f"started (api {API}, beatreel {BEATREEL}, store {STORE})")
    last_refresh = last_models = 0.0
    while True:
        if time.monotonic() - last_models > MODEL_SYNC_EVERY:
            last_models = time.monotonic()
            sync_models()
        if time.monotonic() - last_refresh > REFRESH_EVERY:
            last_refresh = time.monotonic()
            for name, fn in (("library", library_refresh), ("beatreel", beatreel_status)):
                ok, out = fn()
                if not ok:
                    log(f"periodic {name} refresh failed: {out[:300]}")
        try:
            job = api("/workbench/ops/next").get("job")
        except (urllib.error.URLError, OSError, ValueError) as exc:
            log(f"claim failed: {exc}")
            time.sleep(30)
            continue
        if job:
            try:
                handle(job)
            except (urllib.error.URLError, OSError, ValueError) as exc:
                log(f"result submit failed for #{job['id']}: {exc}")
            continue
        # 有人在网页上操作登录画面时一秒领一次活，不然点一下要等五秒才有反应。
        time.sleep(1 if _logins else POLL)


if __name__ == "__main__":
    sys.exit(main())
