"""文章存档（2026-10-03）：把每天收进来的文章长期存进数据库，占地方越少越好。

两批东西：

* **InfoHub 条目**（entries）：条目到 retention_days 会被 prune() 删掉，存档要比它活得久，
  所以存档表不挂 entries 的外键，存的是一份独立的快照。条目是只插不改的（collectors/base.py
  遇到已有的 external_id 直接跳过），所以第一次存下来的就是它的最终样子。
* **网络教程**（/data/library/网络教程/<文件夹>/index.md + assets/ 里的图）：Markdown 原样存，
  图按 sha256 去重单独存，文档里留一张「Markdown 里写的路径 → sha256」的表给阅读页换图。

怎么压（数字都是 2026-10-03 拿服务器上的真实数据量的，14032 条条目、21 篇教程、156 张图）：

* 正文用 zstd 22 级 + 每类一本训练出来的字典。条目中位数只有 251 字节，单篇压缩没东西可借，
  zstd-22 单压只有 1.72 倍（和 deflate-9 的 1.74 倍差不多）；带 256 KB 字典是 2.81 倍
  （连字典本身的体积都算进去）。Postgres 自己的 TOAST 对 2 KB 以下的值根本不压，
  而 95% 的条目都在 2 KB 以下——不自己压，这些就是原样躺着。
* 19 级和 22 级在这批数据上压出来逐字节一样大，22 级还更快（小输入时参数按输入大小缩），所以用 22。
* 图：PNG 无损转 WebP，变小了才换（实测 151 张 PNG 张张都变小，合计 1.75 倍）；JPEG/GIF/WebP 原样。
  不做任何有损压缩。
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote

import zstandard as zstd
from sqlalchemy import String, cast, exists, func, or_, select, text
from sqlalchemy.orm import Session

from ..config import settings
from ..models import ArchiveBlob, ArchiveDict, ArchiveDoc, Entry, Feed

logger = logging.getLogger(__name__)

KIND_ENTRY = "entry"
KIND_WEB = "web"
KINDS = (KIND_ENTRY, KIND_WEB)

WEB_ROOT = Path(settings.data_dir) / "library" / "网络教程"

LEVEL = 22


@dataclass(frozen=True)
class DictPlan:
    size: int
    # 样本少于这个数就不训：字典是从样本里摘出来的常见片段，样本太少时它基本就是把那几篇
    # 原文抄了一遍，字典自己的体积比它省下来的还多。
    min_docs: int
    # 训练最多拿多少篇：够覆盖常见片段就行，多了只是训练变慢、占内存。
    max_samples: int


DICT_PLANS: dict[str, DictPlan] = {
    # 条目：32/64/112/256 KB 都试过，算上字典本身的体积分别是 2.60/2.70/2.77/2.82 倍，
    # 留出一半不参与训练的条目上也是 256 KB 最好（1.73 倍于不带字典）。存档只增不减，
    # 字典的 256 KB 是一次性的，摊到越来越多的文章上越来越便宜，所以取 256 KB。
    # 2000 篇起训：低于这个数，样本总共才几百 KB，训不出 256 KB 有意义的东西。
    KIND_ENTRY: DictPlan(size=256 * 1024, min_docs=2000, max_samples=6000),
    # 网络教程：一篇几 KB 到 30 KB，现在才 21 篇。留一法实测 16 KB 字典总共省 14 KB——
    # 还不够字典自己的 16 KB。攒到 100 篇（约 1 MB 原文）再训，那时省的就明显多于字典了。
    KIND_WEB: DictPlan(size=16 * 1024, min_docs=100, max_samples=2000),
}

# 训练参数写死，不让 zstd 自己搜：自动搜参（k=0, d=0）256 KB 字典要 71 秒、压出来 2.82 倍；
# k=512, d=6 只要 9 秒、2.81 倍。差 0.4%，换来可预期的耗时。线程只给 4 个：
# 服务器 8 核还跑着二十来个容器。
TRAIN_K = 512
TRAIN_D = 6
TRAIN_THREADS = 4

# 图：单张超过这个大小不收（正常截图都在 2 MB 以内，超大的多半是下错了东西）。
MAX_IMAGE_BYTES = 25 * 1024 * 1024
# WebP 无损的「费劲程度」（无损模式下 quality 是压缩力度，不是画质）。152 张 PNG（49.9 MB）实测：
# method 0/q0 → 1.16 倍 8 秒；2/q50 → 1.75 倍 33 秒；4/q75 → 1.76 倍 42 秒；4/q100 → 1.77 倍 394 秒。
# 取 4/q75：再往上多压 1% 要多花近十倍时间，一轮有时间预算，慢了图就要拖到下一轮。
WEBP_METHOD = 4
WEBP_QUALITY = 75

_PG_LOCK_KEY = 8_310_2027

# ------------------------------------------------------------------ zstd 基础


_dict_cache: dict[int, zstd.ZstdCompressionDict] = {}


def _zdict(row: ArchiveDict | None) -> zstd.ZstdCompressionDict | None:
    """字典行 → zstd 字典对象。字典不可变，按 id 缓存安全。"""
    if row is None:
        return None
    d = _dict_cache.get(row.id)
    if d is None:
        d = zstd.ZstdCompressionDict(bytes(row.data))
        _dict_cache[row.id] = d
    return d


def compressor(zdict: zstd.ZstdCompressionDict | None) -> zstd.ZstdCompressor:
    # 帧里不写校验和、不写字典 id：字典 id 已经在 dict_id 列里，校验和每篇多 4 字节，
    # 数据库自己有页校验。内容长度要写，解压时靠它一次分配好缓冲区。
    return zstd.ZstdCompressor(
        level=LEVEL,
        dict_data=zdict,
        write_checksum=False,
        write_dict_id=False,
        write_content_size=True,
    )


def compress(data: bytes, zdict: zstd.ZstdCompressionDict | None = None) -> bytes:
    return compressor(zdict).compress(data)


def decompress(blob: bytes, zdict: zstd.ZstdCompressionDict | None = None) -> bytes:
    if zdict is None:
        return zstd.ZstdDecompressor().decompress(blob)
    return zstd.ZstdDecompressor(dict_data=zdict).decompress(blob)


def train(samples: list[bytes], size: int) -> bytes:
    """从样本训练一本字典，返回字典的原始字节。"""
    d = zstd.train_dictionary(size, samples, k=TRAIN_K, d=TRAIN_D, level=LEVEL, threads=TRAIN_THREADS)
    return d.as_bytes()


def latest_dict(db: Session, kind: str) -> ArchiveDict | None:
    return db.execute(
        select(ArchiveDict).where(ArchiveDict.kind == kind).order_by(ArchiveDict.id.desc()).limit(1)
    ).scalar_one_or_none()


def doc_body(db: Session, doc: ArchiveDoc) -> bytes:
    """解压一篇存档的正文（原始字节）。"""
    row = db.get(ArchiveDict, doc.dict_id) if doc.dict_id is not None else None
    return decompress(bytes(doc.body), _zdict(row))


# ------------------------------------------------------------------ 并发与表存储


@contextmanager
def _pass_lock(db: Session):
    """worker 的定时轮和网页上的「现在存一轮」可能撞在一起，同一篇插两次会撞唯一约束。

    用 Postgres 的会话级 advisory lock，而且单开一条 autocommit 连接拿锁：Session 每次 commit
    都可能把连接还回连接池，锁要是挂在 Session 的连接上，解锁时可能已经换了一条连接，
    锁就永远留在池里那条连接上了。SQLite（单元测试）没有这个东西，直接放行。
    """
    bind = db.get_bind()
    if bind.dialect.name != "postgresql":
        yield True
        return
    conn = bind.connect().execution_options(isolation_level="AUTOCOMMIT")
    try:
        got = bool(conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": _PG_LOCK_KEY}).scalar())
        try:
            yield got
        finally:
            if got:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _PG_LOCK_KEY})
    finally:
        conn.close()


_storage_done = False


def _ensure_storage(db: Session) -> None:
    """压过的字节再让 TOAST 用 pglz 试压一遍是白费 CPU（压不动的），改成 EXTERNAL：大值照样挪到
    TOAST 表里存，但不再试压。create_all 不管列的存储方式，db.py 又不是存档的地盘，就在这里做，
    每个进程做一次；ALTER ... SET STORAGE 本身是幂等的。"""
    global _storage_done
    if _storage_done or db.get_bind().dialect.name != "postgresql":
        return
    for table, column in (("archive_docs", "body"), ("archive_blobs", "data"), ("archive_dicts", "data")):
        db.execute(text(f'ALTER TABLE {table} ALTER COLUMN "{column}" SET STORAGE EXTERNAL'))
    db.commit()
    _storage_done = True


# ------------------------------------------------------------------ InfoHub 条目


def entry_body(content_html: str | None, content_text: str | None) -> tuple[str, str]:
    """条目只存一份正文：有 HTML 用 HTML，没有才用纯文本。返回 (fmt, 正文)。

    entries 里同一篇文章存了两遍（content_html 8.3 MB + content_text 6.5 MB）。纯文本是从 HTML
    剥出来的，链接、图片、段落全丢了；HTML 是它的超集——逐条比过 12150 条两样都有的条目，
    纯文本里有而 HTML 里没有的词只出现在两处：HN 的 content_text 本身就是一段 HTML（同一份东西），
    V2EX 的纯文本多了「[V2EX · 节点] 标题」前缀和「(回复 N)」——标题本来就在 title 列，
    只丢了一个回复数。没有 HTML 的（X 搜、小红书搜、一品威客、推送）只有纯文本，就存纯文本。

    翻译（translation 4.7 MB、title_translated 0.7 MB）不存：用条目字典单压也要 1.86 MB，
    等于正文之外再加 67%，而它是机器从原文生成的，随时能再翻一遍；存档要保的是原文。
    """
    if content_html and content_html.strip():
        return "html", content_html
    return "text", content_text or ""


def _has_body():
    return or_(func.length(Entry.content_html) > 0, func.length(Entry.content_text) > 0)


def _entry_samples(db: Session, limit: int) -> list[bytes]:
    rows = db.execute(
        select(Entry.content_html, Entry.content_text).where(_has_body()).order_by(func.random()).limit(limit)
    ).all()
    out = []
    for h, t in rows:
        _, body = entry_body(h, t)
        if body:
            out.append(body.encode("utf-8"))
    return out


def archive_entries(db: Session, zrow: ArchiveDict | None, batch: int) -> int:
    """存一批还没存过的条目，返回这批存了几条。没有正文的条目不算文章，查询里就筛掉——
    不筛的话它们永远「没存过」，每一批都会被它们先占满。"""
    archived = exists().where(ArchiveDoc.kind == KIND_ENTRY, ArchiveDoc.ref == cast(Entry.id, String))
    rows = db.execute(
        select(
            Entry.id, Entry.title, Entry.url, Entry.author, Entry.published_at,
            Entry.content_html, Entry.content_text, Feed.title,
        )
        .join(Feed, Feed.id == Entry.feed_id)
        .where(_has_body(), ~archived)
        .order_by(Entry.id)
        .limit(batch)
    ).all()
    if not rows:
        return 0
    zc = compressor(_zdict(zrow))
    for eid, title, url, author, published_at, h, t, feed_title in rows:
        fmt, body = entry_body(h, t)
        raw = body.encode("utf-8")
        packed = zc.compress(raw)
        db.add(
            ArchiveDoc(
                kind=KIND_ENTRY,
                ref=str(eid),
                title=(title or "")[:600],
                url=url,
                source=(feed_title or "")[:300] or None,
                author=(author or "")[:300] or None,
                published_at=published_at,
                fmt=fmt,
                raw_size=len(raw),
                stored_size=len(packed),
                dict_id=zrow.id if zrow is not None else None,
                body=packed,
                content_hash=hashlib.sha256(raw).hexdigest(),
            )
        )
    db.commit()
    return len(rows)


# ------------------------------------------------------------------ 网络教程

_FRONT_KEYS = {"标题": "title", "来源": "source", "原文": "url", "作者": "author", "收录": "date"}
_MD_IMG = re.compile(r"!\[[^\]]*\]\(\s*<?([^)>]+?)>?(?:\s+\"[^\"]*\")?\s*\)")
_HTML_IMG = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)
# 北京时间没有夏令时，固定 +8 就够，不必依赖 tzdata。
_SHANGHAI = timezone(timedelta(hours=8))


def parse_frontmatter(md: str) -> dict[str, str]:
    """index.md 开头 --- 之间的「键: 值」（标题 / 来源 / 原文 / 作者 / 收录）。"""
    out: dict[str, str] = {}
    lines = md.splitlines()
    if not lines or lines[0].strip() != "---":
        return out
    for line in lines[1:]:
        if line.strip() == "---":
            break
        key, sep, value = line.partition(":")
        if sep and key.strip() in _FRONT_KEYS:
            out[_FRONT_KEYS[key.strip()]] = value.strip()
    return out


def image_refs(md: str) -> list[str]:
    """Markdown 里引用的图，原样的写法（键就用它，阅读页换图时直接查表）。网上的图不管。"""
    seen: dict[str, None] = {}
    for m in [*_MD_IMG.finditer(md), *_HTML_IMG.finditer(md)]:
        ref = m.group(1).strip()
        if ref and not re.match(r"^([a-z][a-z0-9+.-]*:|//)", ref, re.I):
            seen.setdefault(ref, None)
    return list(seen)


def _resolve_image(folder: Path, ref: str) -> Path | None:
    """文档里的相对路径 → 磁盘上的文件；出了文件夹（../、绝对路径）一律不认。"""
    base = folder.resolve()
    for cand in (ref, unquote(ref)):
        cand = cand.split("#", 1)[0].split("?", 1)[0]
        if not cand or cand.startswith(("/", "\\")):
            continue
        p = (base / cand).resolve()
        if base in p.parents and p.is_file():
            return p
    return None


def sniff_mime(data: bytes, name: str = "") -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if name.lower().endswith(".svg"):
        return "image/svg+xml"
    if data[:2] == b"BM":
        return "image/bmp"
    return "application/octet-stream"


def png_to_webp(data: bytes) -> bytes | None:
    """PNG 无损转 WebP；转不了、不是逐像素一致、或者没变小，都返回 None（原样存 PNG）。

    「无损」要自己核：WebP 每通道只有 8 位，16 位深的 PNG 转过去就丢精度（而 Pillow 读 16 位 RGB
    时会悄悄降成 8 位，转完再比也比不出来），所以先看 IHDR 里的位深；动图也不转。转完解回来
    和原图逐像素比一遍，对不上就不用。
    """
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover - 镜像里有（weasyprint 也要它），没有就退回存原图
        return None
    if len(data) < 33 or data[12:16] != b"IHDR" or data[24] > 8:
        return None
    try:
        with Image.open(io.BytesIO(data)) as im:
            if getattr(im, "n_frames", 1) > 1 or im.mode not in ("1", "L", "LA", "P", "RGB", "RGBA"):
                return None
            im.load()
            buf = io.BytesIO()
            kw = {"lossless": True, "quality": WEBP_QUALITY, "method": WEBP_METHOD, "exact": True}
            if im.info.get("icc_profile"):
                kw["icc_profile"] = im.info["icc_profile"]
            src = im if im.mode in ("RGB", "RGBA") else im.convert("RGBA")
            src.save(buf, "WEBP", **kw)
            out = buf.getvalue()
            if len(out) >= len(data):
                return None
            mode = "RGBA" if src.mode == "RGBA" else "RGB"
            with Image.open(io.BytesIO(out)) as back:
                if back.convert(mode).tobytes() != src.convert(mode).tobytes():
                    logger.warning("webp round trip mismatch, keeping png")
                    return None
            return out
    except Exception:
        logger.exception("png → webp failed, keeping png")
        return None


def store_blob(db: Session, data: bytes, name: str = "") -> tuple[str, bool]:
    """按原文件的 sha256 存一张图，已经有了就不再存。返回 (sha256, 这次是不是新存的)。"""
    sha = hashlib.sha256(data).hexdigest()
    if db.get(ArchiveBlob, sha) is not None:
        return sha, False
    mime = sniff_mime(data, name)
    stored = data
    if mime == "image/png":
        webp = png_to_webp(data)
        if webp is not None:
            stored, mime = webp, "image/webp"
    db.add(ArchiveBlob(sha256=sha, mime=mime, raw_size=len(data), stored_size=len(stored), data=stored))
    db.flush()
    return sha, True


def web_folders(root: Path) -> list[Path]:
    """网络教程的每一篇：有 index.md 的子文件夹。顶上的 README.md、_已收.json 不算。"""
    if not root.is_dir():
        return []
    return sorted(
        p for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "_")) and (p / "index.md").is_file()
    )


def _web_samples(root: Path, limit: int) -> list[bytes]:
    return [(f / "index.md").read_bytes() for f in web_folders(root)[:limit]]


def _web_published(front: dict[str, str], folder: Path) -> datetime:
    try:
        d = datetime.strptime(front.get("date", "")[:10], "%Y-%m-%d")
        return d.replace(tzinfo=_SHANGHAI)
    except ValueError:
        return datetime.fromtimestamp((folder / "index.md").stat().st_mtime, tz=timezone.utc)


def archive_web_doc(db: Session, folder: Path, zrow: ArchiveDict | None) -> str:
    """存（或更新）一篇网络教程。返回 "new" / "updated" / "same"。

    图全部存完才提交文档，不会留下一篇图对不上的存档。index.md 没改就什么都不做：
    文件夹里的东西是机器写的，同一篇隔几天被重写一遍很正常，内容一样就不重压。
    """
    raw = (folder / "index.md").read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    doc = db.execute(
        select(ArchiveDoc).where(ArchiveDoc.kind == KIND_WEB, ArchiveDoc.ref == folder.name)
    ).scalar_one_or_none()
    if doc is not None and doc.content_hash == digest:
        return "same"

    md = raw.decode("utf-8", errors="replace")
    front = parse_frontmatter(md)
    images: dict[str, str] = {}
    for ref in image_refs(md):
        p = _resolve_image(folder, ref)
        if p is None or p.stat().st_size > MAX_IMAGE_BYTES:
            continue
        sha, _ = store_blob(db, p.read_bytes(), p.name)
        images[ref] = sha

    title = front.get("title") or next(
        (ln[2:].strip() for ln in md.splitlines() if ln.startswith("# ")), folder.name
    )
    packed = compress(raw, _zdict(zrow))
    values = dict(
        title=title[:600],
        url=(front.get("url") or None),
        source=(front.get("source") or "")[:300] or None,
        author=(front.get("author") or "")[:300] or None,
        published_at=_web_published(front, folder),
        fmt="md",
        raw_size=len(raw),
        stored_size=len(packed),
        dict_id=zrow.id if zrow is not None else None,
        body=packed,
        content_hash=digest,
        images=json.dumps(images, ensure_ascii=False, separators=(",", ":")),
    )
    if doc is None:
        db.add(ArchiveDoc(kind=KIND_WEB, ref=folder.name[:500], **values))
        state = "new"
    else:
        for k, v in values.items():
            setattr(doc, k, v)
        state = "updated"
    db.commit()
    return state


# ------------------------------------------------------------------ 字典


def train_dict(db: Session, kind: str, samples: list[bytes]) -> ArchiveDict | None:
    plan = DICT_PLANS[kind]
    samples = [s for s in samples if s]
    if not samples:
        return None
    t0 = time.monotonic()
    try:
        data = train(samples, plan.size)
    except zstd.ZstdError:
        logger.exception("archive: dictionary training failed kind=%s samples=%d", kind, len(samples))
        return None
    row = ArchiveDict(
        kind=kind, size=len(data), samples=len(samples), sample_bytes=sum(map(len, samples)), data=data
    )
    db.add(row)
    db.commit()
    logger.info(
        "archive: trained %s dictionary #%d (%d bytes from %d samples) in %.1fs",
        kind, row.id, len(data), len(samples), time.monotonic() - t0,
    )
    return row


def recompress(db: Session, kind: str, zrow: ArchiveDict, batch: int = 500) -> int:
    """把这一类里不是用 zrow 压的文章用 zrow 重压一遍，变小了才换。返回换了几篇。

    只在刚训出字典之后跑一次：字典出现之前存进来的（dict_id 为 NULL）和旧字典压的都过一遍。
    不变小的就留着原样，不会每一轮都再试——这一步不在每轮的例行流程里。
    """
    zc = compressor(_zdict(zrow))
    changed = 0
    last_id = 0
    while True:
        docs = db.execute(
            select(ArchiveDoc)
            .where(
                ArchiveDoc.kind == kind,
                ArchiveDoc.id > last_id,
                or_(ArchiveDoc.dict_id.is_(None), ArchiveDoc.dict_id != zrow.id),
            )
            .order_by(ArchiveDoc.id)
            .limit(batch)
        ).scalars().all()
        if not docs:
            break
        for doc in docs:
            last_id = doc.id
            packed = zc.compress(doc_body(db, doc))
            if len(packed) < doc.stored_size:
                doc.body, doc.stored_size, doc.dict_id = packed, len(packed), zrow.id
                changed += 1
        db.commit()
    # 没人再用的旧字典删掉（最新的那本留着给以后的文章用）。
    used = select(ArchiveDoc.id).where(ArchiveDoc.dict_id == ArchiveDict.id).exists()
    for old in db.execute(
        select(ArchiveDict).where(ArchiveDict.kind == kind, ArchiveDict.id != zrow.id, ~used)
    ).scalars():
        _dict_cache.pop(old.id, None)
        db.delete(old)
    db.commit()
    return changed


def _maybe_train(db: Session, kind: str, candidates: int, samples: Callable[[], list[bytes]]) -> ArchiveDict | None:
    """这一类还没有字典、而且样本够了，就训一本，并把之前没字典压的重压一遍。"""
    zrow = latest_dict(db, kind)
    if zrow is not None or candidates < DICT_PLANS[kind].min_docs:
        return zrow
    zrow = train_dict(db, kind, samples())
    if zrow is not None:
        n = recompress(db, kind, zrow)
        if n:
            logger.info("archive: recompressed %d %s doc(s) with the new dictionary", n, kind)
    return zrow


def retrain(scope: Callable[[], AbstractContextManager[Session]], kind: str, web_root: Path | None = None) -> dict:
    """手动重训一本字典（不管门槛），然后把这一类全部用新字典重压一遍（变小才换）。"""
    if kind not in KINDS:
        raise ValueError(kind)
    with scope() as db, _pass_lock(db) as got:
        if not got:
            return {"busy": True}
        plan = DICT_PLANS[kind]
        samples = (
            _entry_samples(db, plan.max_samples)
            if kind == KIND_ENTRY
            else _web_samples(web_root or WEB_ROOT, plan.max_samples)
        )
        if len(samples) < 20:
            return {"busy": False, "trained": False, "reason": f"样本只有 {len(samples)} 篇，太少了训不出字典"}
        zrow = train_dict(db, kind, samples)
        if zrow is None:
            return {"busy": False, "trained": False, "reason": "训练失败，看 api 日志"}
        n = recompress(db, kind, zrow)
        return {"busy": False, "trained": True, "dict_id": zrow.id, "dict_size": zrow.size, "recompressed": n}


# ------------------------------------------------------------------ 一轮


@dataclass
class PassResult:
    busy: bool = False
    entries: int = 0
    entries_left: int = 0
    web_new: int = 0
    web_updated: int = 0
    web_left: int = 0
    blobs_new: int = 0
    trained: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    seconds: float = 0.0

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def run_pass(
    scope: Callable[[], AbstractContextManager[Session]],
    *,
    entry_batch: int = 2000,
    budget_seconds: float = 90.0,
    web_root: Path | None = None,
) -> PassResult:
    """存一轮：先条目、后网络教程，都有时间预算，到点就停，剩下的下一轮接着存。

    条目一批 2000 条、一批一提交，预算内能存几批存几批（实测压一条不到 1 毫秒，第一次补存一万多条
    也就几秒）；网络教程一篇一提交，一篇开始前看预算，不会在一篇的半中间停。
    """
    res = PassResult()
    t0 = time.monotonic()
    deadline = t0 + budget_seconds
    root = web_root or WEB_ROOT
    with scope() as db, _pass_lock(db) as got:
        if not got:
            res.busy = True
            return res
        _ensure_storage(db)

        # ---- 条目
        try:
            had = latest_dict(db, KIND_ENTRY)
            candidates = db.execute(select(func.count()).select_from(Entry).where(_has_body())).scalar_one()
            zrow = _maybe_train(
                db, KIND_ENTRY, candidates, lambda: _entry_samples(db, DICT_PLANS[KIND_ENTRY].max_samples)
            )
            if zrow is not None and had is None:
                res.trained.append(KIND_ENTRY)
            # 第一批不看预算：第一次点按钮时训字典就可能把 20 秒用掉大半，那也至少存一批，
            # 不然用户看到的是「没有新条目」，而一万多条明明还没存。
            while True:
                n = archive_entries(db, zrow, entry_batch)
                res.entries += n
                if n < entry_batch or time.monotonic() >= deadline:
                    break
            archived = exists().where(ArchiveDoc.kind == KIND_ENTRY, ArchiveDoc.ref == cast(Entry.id, String))
            res.entries_left = db.execute(
                select(func.count()).select_from(Entry).where(_has_body(), ~archived)
            ).scalar_one()
        except Exception as exc:
            db.rollback()
            logger.exception("archive: entries failed")
            res.errors.append(f"条目：{exc}")

        # ---- 网络教程
        try:
            folders = web_folders(root)
            had = latest_dict(db, KIND_WEB)
            zrow = _maybe_train(
                db, KIND_WEB, len(folders), lambda: _web_samples(root, DICT_PLANS[KIND_WEB].max_samples)
            )
            if zrow is not None and had is None:
                res.trained.append(KIND_WEB)
            blobs_before = db.execute(select(func.count()).select_from(ArchiveBlob)).scalar_one()
            for i, folder in enumerate(folders):
                if time.monotonic() >= deadline:
                    res.web_left = _web_pending(db, folders[i:])
                    break
                try:
                    state = archive_web_doc(db, folder, zrow)
                except Exception as exc:
                    db.rollback()
                    logger.exception("archive: web tutorial %s failed", folder.name)
                    res.errors.append(f"{folder.name}：{exc}")
                    continue
                if state == "new":
                    res.web_new += 1
                elif state == "updated":
                    res.web_updated += 1
            res.blobs_new = db.execute(select(func.count()).select_from(ArchiveBlob)).scalar_one() - blobs_before
        except Exception as exc:
            db.rollback()
            logger.exception("archive: web tutorials failed")
            res.errors.append(f"网络教程：{exc}")

    res.seconds = round(time.monotonic() - t0, 1)
    return res


def _web_pending(db: Session, folders: list[Path]) -> int:
    """预算用完时，后面还有几篇是新的或改过的（只读文件算哈希，不压）。"""
    known = dict(
        db.execute(select(ArchiveDoc.ref, ArchiveDoc.content_hash).where(ArchiveDoc.kind == KIND_WEB)).all()
    )
    n = 0
    for f in folders:
        try:
            if known.get(f.name) != hashlib.sha256((f / "index.md").read_bytes()).hexdigest():
                n += 1
        except OSError:
            continue
    return n


# ------------------------------------------------------------------ 统计


def stats(db: Session) -> dict:
    kinds = {}
    for kind in KINDS:
        count, raw, stored, oldest, newest, no_dict = db.execute(
            select(
                func.count(ArchiveDoc.id),
                func.coalesce(func.sum(ArchiveDoc.raw_size), 0),
                func.coalesce(func.sum(ArchiveDoc.stored_size), 0),
                func.min(ArchiveDoc.published_at),
                func.max(ArchiveDoc.published_at),
                func.count(ArchiveDoc.id).filter(ArchiveDoc.dict_id.is_(None)),
            ).where(ArchiveDoc.kind == kind)
        ).one()
        dicts = db.execute(
            select(ArchiveDict.id, ArchiveDict.size, ArchiveDict.samples, ArchiveDict.created_at)
            .where(ArchiveDict.kind == kind)
            .order_by(ArchiveDict.id)
        ).all()
        dict_bytes = sum(d.size for d in dicts)
        latest = dicts[-1] if dicts else None
        plan = DICT_PLANS[kind]
        kinds[kind] = {
            "count": count,
            "raw_bytes": int(raw),
            "stored_bytes": int(stored),
            "dict_bytes": dict_bytes,
            # 压缩比把字典本身的体积也算进去，不然字典越大比例越好看。
            "ratio": round(raw / (stored + dict_bytes), 2) if stored + dict_bytes else None,
            "oldest": oldest.isoformat() if oldest else None,
            "newest": newest.isoformat() if newest else None,
            "without_dict": no_dict,
            "dict": {
                "id": latest.id,
                "size": latest.size,
                "samples": latest.samples,
                "created_at": latest.created_at.isoformat() if latest.created_at else None,
            }
            if latest
            else None,
            "dict_plan": {"size": plan.size, "min_docs": plan.min_docs},
        }
    bcount, braw, bstored = db.execute(
        select(
            func.count(ArchiveBlob.sha256),
            func.coalesce(func.sum(ArchiveBlob.raw_size), 0),
            func.coalesce(func.sum(ArchiveBlob.stored_size), 0),
        )
    ).one()
    by_mime = {
        m: {"count": c, "raw_bytes": int(r), "stored_bytes": int(s)}
        for m, c, r, s in db.execute(
            select(
                ArchiveBlob.mime, func.count(), func.sum(ArchiveBlob.raw_size), func.sum(ArchiveBlob.stored_size)
            ).group_by(ArchiveBlob.mime)
        ).all()
    }
    out = {
        "kinds": kinds,
        "blobs": {
            "count": bcount,
            "raw_bytes": int(braw),
            "stored_bytes": int(bstored),
            "ratio": round(braw / bstored, 2) if bstored else None,
            "by_mime": by_mime,
        },
        "total": {
            "raw_bytes": sum(k["raw_bytes"] for k in kinds.values()) + int(braw),
            "stored_bytes": sum(k["stored_bytes"] + k["dict_bytes"] for k in kinds.values()) + int(bstored),
        },
        # 数据库里这三张表实际占的磁盘（含索引、TOAST、行头），只有 Postgres 有。
        "table_bytes": None,
    }
    if db.get_bind().dialect.name == "postgresql":
        out["table_bytes"] = {
            t: db.execute(text("SELECT pg_total_relation_size(CAST(:t AS regclass))"), {"t": t}).scalar()
            for t in ("archive_docs", "archive_blobs", "archive_dicts")
        }
    return out

