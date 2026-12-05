"""browser 容器的主循环：`python -m app.modules.browser.worker`。

一秒一圈：
- 领 ops_requests 里归它的动作（services/ops.BROWSER_ACTIONS）：扫码登录（起一个后台协程，马上回话）、
  登录画面上的操作、取消、查登录、发图文；
- 每 PUBLISH_EVERY 秒跑一轮发布队列（app/modules/publish/queue.py），同一时间只发一条（发布要开有头浏览器，吃内存）；
- 每 HEALTH_EVERY 秒看一眼有没有超过 account_check_hours 小时没查的已登录账号，挑几个错开查（2026-12-05）。
远程登录同时最多 login_concurrency 个（LoginGate），多的排队。

启动时：起 Xvfb（有头上传用）、把老的 social-auto-upload cookie 目录导进保险箱（只导还没有登录态的号）、
把上次跑到一半的「发布中」放回队列。
"""
from __future__ import annotations

import asyncio
import logging
import os
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import or_, select

from ...db import init_db, session_scope
from ...models import CreateTask, OpsRequest, SocialAccount
from ...services import accounts as acc_svc
from ...services import heartbeat
from ...services import ops as ops_queue
from ...services import runtime_settings
from . import platforms, runtime, sessions
from .login import LoginGate, LoginSession, clear_images, publish_global_token, set_state

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
log = logging.getLogger("infohub.browser")
PUBLISH_EVERY = int(os.environ.get("INFOHUB_PUBLISH_EVERY", "60"))
LEGACY_COOKIES = Path(os.environ.get("INFOHUB_LEGACY_COOKIES", "/import/sau-cookies"))

_logins: dict[int, LoginSession] = {}
_checking: set[int] = set()  # 正在检查登录的号（同一个号不并发查）
_publishing: asyncio.Task | None = None
_collecting: asyncio.Task | None = None
COLLECT_EVERY = int(os.environ.get("INFOHUB_COLLECT_EVERY", "300"))
XHS_MCP_COOKIES = Path(os.environ.get("INFOHUB_XHS_MCP_COOKIES", "/import/xhs-mcp/cookies.json"))
_background: set[asyncio.Task] = set()
_gate = LoginGate()
_health: asyncio.Task | None = None
HEALTH_EVERY = int(os.environ.get("INFOHUB_HEALTH_EVERY", "600"))
HEALTH_BATCH = 4  # 一轮最多查几个号，号和号之间停 20~60 秒


def _spawn(coro) -> asyncio.Task:
    t = asyncio.create_task(coro)
    _background.add(t)
    t.add_done_callback(_background.discard)
    return t


def _account(p: dict) -> SocialAccount | None:
    aid = p.get("id")
    if not isinstance(aid, int):
        return None
    with session_scope() as db:
        acc = db.get(SocialAccount, aid)
        if acc is not None:
            db.expunge(acc)
        return acc


async def _check(acc: SocialAccount) -> tuple[bool | None, str]:
    plat = platforms.for_account(acc.platform, acc.key, acc.purpose)
    if plat is None:
        return None, f"不支持的平台：{acc.platform}"
    try:
        state = sessions.load_state(acc)
    except Exception as exc:  # noqa: BLE001 - 解不开（主密钥换过）
        good, detail, state = False, f"登录态解不开：{exc}", None
    else:
        try:
            good, detail = await plat.check(state)
        except Exception as exc:  # noqa: BLE001
            good, detail = None, f"检查出错：{type(exc).__name__}: {str(exc)[:200]}"
    with session_scope() as db:
        a = db.get(SocialAccount, acc.id)
        if a is not None:
            acc_svc.record_check(a, good, detail)
            # 导入的 Cookie / 定时检查通过的 X 采集号：令牌也同步进全站设置（只认管理员的号）。
            publish_global_token(db, a, state, good)
    return good, detail


def due_for_health(rows: list[SocialAccount], now: datetime, hours: float, busy: set[int]) -> list[SocialAccount]:
    """该定时检查的号（纯函数，测试用）：有登录态、不在登录 / 检查中、超过 hours 小时没查过；最久没查的排前面。"""
    if hours <= 0:
        return []
    cutoff = now - timedelta(hours=hours)
    out = []
    for a in rows:
        last = a.last_checked_at or a.checked_at
        if last is not None and last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        if a.session_enc and a.id not in busy and (last is None or last < cutoff):
            out.append((last or datetime.min.replace(tzinfo=timezone.utc), a))
    out.sort(key=lambda t: (t[0], t[1].id))
    return [a for _, a in out]


async def health_tick() -> None:
    """定时检查：挑几个最久没查的号，一个一个查，中间停一会儿（别同时开一堆浏览器，也别一齐打平台）。"""
    with session_scope() as db:
        hours = float(runtime_settings.load(db).get("account_check_hours") or 0)
        if hours <= 0:
            return
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        rows = list(db.execute(select(SocialAccount).where(
            SocialAccount.session_enc.is_not(None),
            or_(SocialAccount.last_checked_at.is_(None), SocialAccount.last_checked_at < cutoff),
        )).scalars())
        for a in rows:
            db.expunge(a)
    busy = set(_logins) | _checking
    for i, acc in enumerate(due_for_health(rows, datetime.now(timezone.utc), hours, busy)[:HEALTH_BATCH]):
        if i:
            await asyncio.sleep(random.uniform(20, 60))
        if acc.id in _logins or acc.id in _checking:
            continue
        _checking.add(acc.id)
        try:
            good, detail = await _check(acc)
            log.info("health check %s/%s#%s: %s %s", acc.platform, acc.key, acc.id, good, detail[:120])
        except Exception:  # noqa: BLE001 - 一个号查坏了不影响下一个
            log.exception("health check %s failed", acc.id)
        finally:
            _checking.discard(acc.id)


async def _run_check(op_id: int, acc: SocialAccount) -> None:
    good, detail = await _check(acc)
    with session_scope() as db:
        r = db.get(OpsRequest, op_id)
        if r is not None:
            word = "登录有效" if good else "没查到有效登录" if good is False else "没查出来"
            ops_queue.finish(db, r, True, f"{acc.platform}/{acc.key}：{word}（{detail[:120]}）")


async def _run_article(op_id: int, aid: int) -> None:
    from ..publish.articles.publish import publish_post

    try:
        with session_scope() as db:
            text = await publish_post(db, aid)
        ok = True
    except Exception as exc:  # noqa: BLE001
        log.exception("article %s failed", aid)
        text, ok = f"出错：{exc}", False
    with session_scope() as db:
        r = db.get(OpsRequest, op_id)
        if r is not None:
            ops_queue.finish(db, r, ok, text)


async def handle(op) -> tuple[bool, str] | None:
    """处理一条 ops 请求。返回 (ok, 结果) 就当场结束它；返回 None 表示交给后台协程，它自己结束。"""
    p = ops_queue.payload(op)
    action = op.action
    if action == "publish_now":
        tid, plat = int(p.get("task_id") or 0), str(p.get("platform") or "")

        async def run_now() -> None:
            from ..publish.queue import publish_now

            try:
                text, ok = await publish_now(tid, plat), True
                ok = "✓" in text
            except Exception as exc:  # noqa: BLE001
                log.exception("publish_now %s %s failed", tid, plat)
                text, ok = f"出错：{exc}", False
            with session_scope() as db:
                r = db.get(OpsRequest, op.id)
                if r is not None:
                    ops_queue.finish(db, r, ok, text)

        _spawn(run_now())
        return None
    if action == "article_publish":
        aid = int(p.get("id") or 0)
        if aid <= 0:
            return False, "没有文章 id"
        _spawn(_run_article(op.id, aid))
        return None
    acc = _account(p)
    if acc is None:
        return False, "没有这个账号"
    name = acc_svc.login_basename(acc.id, acc.platform, acc.key)
    if action == "account_check":
        if acc.id in _checking:
            return True, "这个号正在检查，等那一次的结果"
        _checking.add(acc.id)

        async def check() -> None:
            try:
                await _run_check(op.id, acc)
            finally:
                _checking.discard(acc.id)

        _spawn(check())
        return None
    if action == "account_login":
        if acc.id in _logins:
            return True, "这个号的扫码登录已经在进行了"
        sess = LoginSession(acc.id, acc.platform, acc.key, acc.purpose)
        _logins[acc.id] = sess

        async def run() -> None:
            try:
                # 并发上限：轮不到就写 queued + 第几位，网页弹窗里显示「排队中」。
                while not sess.cancelled:
                    with session_scope() as db:
                        cap = int(runtime_settings.load(db).get("login_concurrency") or 3)
                    pos = _gate.try_enter(acc.id, cap)
                    if pos == 0:
                        break
                    set_state(name, state="queued", position=pos, message=f"同时登录的人有点多，排在第 {pos} 位…",
                              started_at=datetime.now().astimezone().isoformat())
                    await asyncio.sleep(2)
                if sess.cancelled:
                    clear_images(name)
                    set_state(name, state="cancelled", message="已取消", position=None)
                    return
                set_state(name, position=None)
                await sess.run()
            finally:
                _gate.leave(acc.id)
                _logins.pop(acc.id, None)

        _spawn(run())
        return True, f"{acc.platform}/{acc.key} 扫码登录已开始"
    if action == "account_login_input":
        sess = _logins.get(acc.id)
        if sess is None:
            return False, "这个号现在没有在登录"
        cmd = p.get("input") or {}
        if cmd.get("type") not in {"click", "type", "key", "scroll", "reload"}:
            return False, "不认识的操作"
        sess.commands.put_nowait(cmd)
        return True, f"已发给浏览器：{cmd.get('type')}"
    if action == "account_login_cancel":
        sess = _logins.get(acc.id)
        if sess is None:
            set_state(name, state="cancelled", message="已取消")
            return True, "没有正在进行的登录"
        sess.cancelled = True
        return True, "已取消"
    return False, f"不认识的动作 {action}"


async def collect_tick() -> None:
    from .collect import collect_pass

    try:
        await collect_pass()
    except Exception:  # noqa: BLE001 - 一轮搜坏了等下一轮
        log.exception("search pass crashed")
    from .design import design_pass

    try:
        await design_pass()
    except Exception:  # noqa: BLE001 - 审美专栏抓坏了等下一轮
        log.exception("design pass crashed")


async def publish_tick() -> None:
    from ..publish.queue import run_pass

    try:
        msg = await run_pass()
        if msg:
            log.info("publish: %s", msg)
    except Exception:  # noqa: BLE001
        log.exception("publish pass failed")


def startup() -> None:
    init_db()
    log.info("chromium from %s", runtime.pick_browsers())
    runtime.ensure_display()
    with session_scope() as db:
        done = sessions.import_legacy_cookies(db, LEGACY_COOKIES)
        if done:
            log.info("imported legacy sau cookies into the vault: %s", ", ".join(done))
        if (xhs := sessions.import_xhs_mcp(db, XHS_MCP_COOKIES)):
            log.info("imported the xiaohongshu-mcp login as %s", xhs)
        from .collect import migrate_mediacrawler

        if (n := migrate_mediacrawler(db)):
            log.info("moved %d mediacrawler feed(s) to social_search", n)
        n = 0
        for t in db.execute(select(CreateTask).where(CreateTask.publish_status == "publishing")).scalars():
            t.publish_status = "queued"
            n += 1
        if n:
            log.warning("put %d interrupted publish job(s) back in the queue", n)


async def main() -> None:
    global _publishing, _collecting, _health
    # 和 api / worker 同时起来时，它们在加列（ALTER TABLE 要排它锁），这里读 feeds 会死锁
    # （2026-10-10 上线时碰到一次）。等几秒再试，别靠容器重启兜底。
    from sqlalchemy.exc import OperationalError

    for attempt in range(6):
        try:
            startup()
            break
        except OperationalError as exc:
            if attempt == 5:
                raise
            log.warning("startup hit a database lock (%s), retrying", str(exc).splitlines()[0][:120])
            await asyncio.sleep(5)
    log.info("browser worker started (DISPLAY=%s, publish every %ss)", os.environ.get("DISPLAY"), PUBLISH_EVERY)
    from ...services.webpages.worker import run_worker as run_page_worker
    _spawn(run_page_worker())
    last_publish = 0.0
    loop = asyncio.get_running_loop()
    last_collect = loop.time() - COLLECT_EVERY + 90  # 启动 90 秒后第一轮，别和导入、发布挤在一起
    last_health = loop.time() - HEALTH_EVERY + 300  # 启动 5 分钟后第一轮定时检查
    while True:
        heartbeat.beat("browser", display=os.environ.get("DISPLAY") or "", logins=len(_logins))
        try:
            with session_scope() as db:
                op = ops_queue.claim(db, only=ops_queue.BROWSER_ACTIONS)
                if op is not None:
                    # 先把 running 写进去再脱离会话：脱离后的改动不会再被提交，那样这条一直是 pending，
                    # 下一圈又被领一次（2026-10-10 测试栈里一条请求 10 毫秒领一次、开了上万个检查）。
                    db.flush()
                    db.expunge(op)
            if op is not None:
                try:
                    out = await handle(op)
                except Exception as exc:  # noqa: BLE001
                    log.exception("ops #%s %s failed", op.id, op.action)
                    out = (False, f"出错：{exc}")
                if out is not None:
                    with session_scope() as db:
                        r = db.get(OpsRequest, op.id)
                        if r is not None:
                            ops_queue.finish(db, r, *out)
                log.info("ops #%s %s → %s", op.id, op.action, "后台进行中" if out is None else out[1][:120])
                continue
        except Exception:  # noqa: BLE001 - 数据库断一下不该把整个服务弄死
            log.exception("ops claim failed")
            await asyncio.sleep(5)
        if (_publishing is None or _publishing.done()) and loop.time() - last_publish >= PUBLISH_EVERY:
            last_publish = loop.time()
            _publishing = _spawn(publish_tick())
        if (_collecting is None or _collecting.done()) and loop.time() - last_collect >= COLLECT_EVERY:
            last_collect = loop.time()
            _collecting = _spawn(collect_tick())
        if (_health is None or _health.done()) and loop.time() - last_health >= HEALTH_EVERY:
            last_health = loop.time()
            _health = _spawn(health_tick())
        await asyncio.sleep(0.5 if _logins else 1.0)


if __name__ == "__main__":
    asyncio.run(main())
