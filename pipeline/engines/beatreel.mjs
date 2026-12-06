#!/usr/bin/env node
// CreateHub → beatreel：把一条队列任务交给独立的出片引擎 beatreel，成片和文案交回 create_runner。
//
//   node pipeline/engines/beatreel.mjs --material m.json
//
// create_runner（ops/create_runner.py）的约定：
//   - 输入：create_runner 写的 material.json（slug、kind、title、source、url、extra、options）
//   - stdout 里以 `@@meta ` 开头的一行是 JSON：{script, meta:{title,title_short,desc,tags,engine_job,unsourced}}，
//     runner 原样交给 API，进稿件台（M6，2026-10-09 起稿件台在数据库里，不再写 factory 目录）
//   - stdout **最后一行**是成片绝对路径，其余说明走 stderr
//   - 退出码：0 成功；3 素材撑不起一条片子（没做）；其余失败
//
// beatreel 是单独的仓库（TangQi001/beatreel），在服务器上以 beatreel.service 常驻、
// 只听 127.0.0.1:7788。这里只是它的一个客户端：组素材 → POST /jobs → 等 → 收片。
// 不改它、不 import 它的代码——它换版本、换模板，这边不用跟着改。
//
// 四种素材怎么交给它：
//   material  原文网页抓下来的正文 + 队列里的摘要
//   daily     当天日报（从 InfoHub 取）
//   upload    网页上传的素材包：文字文件当正文，图片当自带图片
//   file      工作台「文件」页挑的一个文件或文件夹：md/txt 当正文（里面引用的图跟着走），散图当自带图片
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn, spawnSync } from 'node:child_process';
import { UPLOADS, FILE_ROOTS, STORE, show } from '../paths.mjs';

// 宿主机上的资产目录，和引擎容器里的 /store、/store/beatreel 对应（docker-compose 的 INFOHUB_STORE / BEATREEL_STORE）。
const HOST_STORE = path.resolve(STORE);
const HOST_BEATREEL = path.resolve(process.env.BEATREEL_STORE || path.join(path.dirname(HOST_STORE), 'beatreel'));

// beatreel 只收 png/jpg/webp。教程里有 GIF 动图（2026-10-03 第一次真跑就撞上：蓝皮书第 5 章的 005_*.gif，
// 任务在交图那一步直接失败）——取第一帧转成 PNG；别的格式、转不了的就不交，正文里那个图位也去掉。
const SHARED_TMP = process.env.INFOHUB_RENDER_TMP || os.tmpdir();
fs.mkdirSync(SHARED_TMP, { recursive: true, mode: 0o700 });
// 截图目录必须在**引擎容器也能看到**的路径上。
// 2026-10-22 踩到：截图写在宿主机 /tmp，POST /jobs 时引擎回
// `image not found: ~/tmp/.../shot01.png` —— 容器只挂了 Store 树，看不到宿主机 /tmp。
// 所以优先落在 INFOHUB_RENDER_TMP 的 store 位置；没有就退回 /tmp（单机部署仍然可用）。
const SHOT_ROOT = (() => {
  const cand = [
    process.env.SHOT_DIR,                                     // 显式指定
    process.env.INFOHUB_RENDER_TMP,
    path.join(HOST_STORE, 'createhub-shots'),                // 容器能看到（挂成 /store/createhub-shots）
    path.join(os.tmpdir(), 'createhub-shots'),
  ].filter(Boolean);
  for (const c of cand) {
    try { fs.mkdirSync(c, { recursive: true, mode: 0o700 }); return c; } catch { /* 下一个 */ }
  }
  return os.tmpdir();
})();
const SHOT_DIR = fs.mkdtempSync(path.join(SHOT_ROOT, 'createhub-beatreel-'));
// 截图留存开关：调试时把 SHOT_DIR 保住，出片后还能看真实网页截得对不对。
// 生产上默认清掉，免得 /tmp 里堆几百张图。
const KEEP_SHOTS = process.env.KEEP_SHOTS === '1';
if (!KEEP_SHOTS) process.on('exit', () => { try { fs.rmSync(SHOT_DIR, { recursive: true, force: true }); } catch { /* 下次再说 */ } });
function usable(file) {
  if (!file || !fs.existsSync(file)) return null;
  const ext = path.extname(file).toLowerCase();
  if (['.png', '.jpg', '.jpeg', '.webp'].includes(ext)) return file;
  if (ext === '.gif') {
    const out = path.join(SHOT_DIR, `${fs.readdirSync(SHOT_DIR).length + 1}-${path.basename(file, ext)}.png`);
    const r = spawnSync('ffmpeg', ['-v', 'error', '-y', '-i', file, '-frames:v', '1', out], { encoding: 'utf8' });
    if (r.status === 0 && fs.existsSync(out)) return out;
    log(`! GIF 转不了，不交：${path.basename(file)}（${(r.stderr || '').trim().slice(0, 120)}）`);
    return null;
  }
  log(`! 这个格式 beatreel 不收，不交：${path.basename(file)}`);
  return null;
}

const argv = process.argv.slice(2);
const arg = (n) => { const i = argv.indexOf(`--${n}`); return i === -1 ? null : argv[i + 1]; };
const matPath = arg('material');
if (!matPath || !fs.existsSync(matPath)) {
  console.error('用法: beatreel.mjs --material <材料.json>');
  process.exit(2);
}
const M = JSON.parse(fs.readFileSync(matPath, 'utf8'));
const OPT = M.options || {};
for (const k of ['slug', 'title']) {
  if (!M[k]) { console.error(`材料里缺 ${k}`); process.exit(2); }
}

const API = (process.env.BEATREEL_API || 'http://127.0.0.1:7788/api/v1').replace(/\/$/, '');
const INFOHUB = (process.env.INFOHUB_API || 'http://127.0.0.1:8100/api').replace(/\/$/, '');
// 一条片子从写分镜到渲染完，实测（合成素材、33 秒）6 分钟；真实素材要生图、配音，按 2 小时封顶。
const JOB_TIMEOUT_MIN = Number(process.env.BEATREEL_JOB_TIMEOUT_MIN || 120);
const log = (...a) => console.error('[createhub→beatreel]', ...a);

// 这条管线自己指定的模型（options.models，2026-10-08；留空的不在里面 = 跟「出片引擎」页的设置走）。
// beatreel 的三项随 POST /jobs 交过去（config），beatreel 只把它用在这一个任务上、不写回它的 config.json。
const MODELS = OPT.models && typeof OPT.models === 'object' ? OPT.models : {};
const pick = (k) => (typeof MODELS[k] === 'string' ? MODELS[k].trim() : '');
const jobConfig = {};
if (pick('beatreel_llm')) jobConfig.llm = { model: pick('beatreel_llm') };
if (pick('beatreel_image')) jobConfig.image = { model: pick('beatreel_image') };
if (pick('beatreel_voice')) jobConfig.tts = { voice: pick('beatreel_voice') };
{
  const said = Object.entries(jobConfig).map(([sec, o]) => `${sec}.${Object.keys(o)[0]}=${Object.values(o)[0]}`);
  if (said.length) log(`这条管线指定的模型：${said.join('，')}（其余跟设置走）`);
}

if (M.kind === 'tutorial') {
  // WorkBuddy 教程线 2026-10-09 删了（教程库、选题池、tuoken 写稿都没了）。老任务重做就停在这里说清楚。
  console.log('WorkBuddy 教程片这条线已经停了，这条任务做不了');
  process.exit(3);
}

// ---------- 1. 组素材 ----------

/** 网页 → 纯文本。不求完美，求「模型读得懂、不夹带脚本和导航」。 */
async function fetchText(url) {
  try {
    const ctl = AbortSignal.timeout(20000);
    const r = await fetch(url, { signal: ctl, headers: { 'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) InfoHub-CreateHub' } });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const html = await r.text();
    const text = html
      .replace(/<(script|style|nav|header|footer|aside|noscript|svg)[\s\S]*?<\/\1>/gi, ' ')
      .replace(/<br\s*\/?>|<\/(p|div|li|h[1-6]|tr)>/gi, '\n')
      .replace(/<[^>]+>/g, ' ')
      .replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'")
      .replace(/[ \t]+/g, ' ').replace(/\n\s*\n+/g, '\n\n').trim();
    return text.slice(0, 10000);
  } catch (e) {
    log(`! 原文抓不下来（${e.message}），只用队列里的摘要`);
    return '';
  }
}

/**
 * 真实网页截图：headless Chrome 打开原文，截 9:16 竖屏一张。
 *
 * 为什么要这个：出片引擎的截图源一直是空的（screenshots/ 目录建了但没人往里放图），
 * 于是全片 100% 是 AI 生成的图——观众一眼看得出，讲「某公司发了什么」时尤其空。
 * 引擎侧早就支持 visual:{source:"screenshot", id:"imgNN"}，缺的只是生产路径里没人去截图。
 *
 * 失败一律返回 null：截不到就退回 AI 图，不能让一条日报因为某个网站挂了而出不来。
 */
async function shotPage(url, out) {
  const chrome = process.env.SHOT_CHROME || path.join(os.homedir(), '.cache/ms-playwright/chromium-1208/chrome-linux64/chrome');
  if (!fs.existsSync(chrome)) { log(`! 没有 Chrome，跳过网页截图（${chrome}）`); return null; }
  try { fs.rmSync(out, { force: true }); } catch { /* 本来就没有 */ }
  const args = [
    '--headless=new', '--disable-gpu', '--no-sandbox', '--disable-dev-shm-usage',
    '--hide-scrollbars', '--force-device-scale-factor=1',
    '--window-size=1080,1920', `--screenshot=${out}`,
    // 这台机器整机走 TUN + 代理规则，但 headless Chrome 自己发起的是裸连接，
    // 直连外网会 ERR_TIMED_OUT（截出来是 Chrome 的错误页，看着"成功"其实是废图）。
    // 所以显式把代理塞给它；国内站点走 direct 规则，不受影响。
    ...(process.env.SHOT_PROXY || 'http://127.0.0.1:7890') === 'off'
      ? []
      : [`--proxy-server=${process.env.SHOT_PROXY || 'http://127.0.0.1:7890'}`],
    // 必须留 virtual-time-budget：不带它的 --timeout 会在页面还没画出来时就把白图存盘
    // （实测 1080x1920 纯白 PNG 正好 10220 字节）。
    '--virtual-time-budget=8000',
    '--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36',
    url,
  ];
  // headless Chrome 截完不会自己退出：实测**任何参数组合**都要 60 秒左右才写盘并结束
  // （这台机器整机走 TUN 代理，页面里总有请求挂着）。所以自己轮询文件，稳定了就杀进程。
  const child = spawn(chrome, args, { stdio: 'ignore' });
  const t0 = Date.now();
  let last = 0;
  let stable = 0;
  // 一张纯白图 10 KB；真有内容的网页图远大于此。拿它当"画出来了"的最低标准。
  const MIN_BYTES = 15000;
  while (Date.now() - t0 < 80000) {
    await new Promise((r) => setTimeout(r, 500));
    let size = 0;
    try { size = fs.statSync(out).size; } catch { continue; }
    if (size >= MIN_BYTES && size === last) { if (++stable >= 2) break; } else { stable = 0; }
    last = size;
  }
  try { child.kill('SIGKILL'); } catch { /* 已经没了 */ }
  let size = 0;
  try { size = fs.statSync(out).size; } catch { /* 没生成 */ }
  if (size < MIN_BYTES) {
    log(`! 截图是空的：${url}（${size} 字节）`);
    try { fs.rmSync(out, { force: true }); } catch { /* 无所谓 */ }
    return null;
  }
  return out;
}

/** 并发截几张。串行的话一张 60 秒，四张要四分钟。 */
async function shotPages(picks) {
  const out = new Array(picks.length).fill(null);
  await Promise.all(picks.map(async (it, i) => {
    const file = path.join(SHOT_DIR, `shot${String(i + 1).padStart(2, '0')}.png`);
    out[i] = await shotPage(it.url, file);
  }));
  return out;
}

/**
 * 宿主机路径 → 引擎容器里的路径。
 *
 * 引擎跑在容器里，挂的是资产目录（宿主 INFOHUB_STORE → 容器 /store，BEATREEL_STORE → /store/beatreel）。
 * 宿主机上截的图只有落在这棵树里，容器才看得见；其它路径原样传过去，
 * 引擎会回 `image not found`，整条任务被拒。
 */
function toEnginePath(p) {
  const s = String(p || '');
  // 顺序重要：先匹配更长的前缀（两个挂载可能嵌套）。
  const pairs = [
    [HOST_STORE + '/', '/store/'],
    [HOST_BEATREEL + '/', '/store/beatreel/'],
    [path.dirname(HOST_STORE) + '/', '/store/'],
  ].sort((a, b) => b[0].length - a[0].length);
  for (const [host, box] of pairs) {
    if (s.startsWith(host)) return box + s.slice(host.length);
  }
  return s;
}

/**
 * 引擎容器路径 → 宿主机路径。toEnginePath 的反向。
 * 容器把 /store 挂在宿主 INFOHUB_STORE，/store/beatreel 另挂 BEATREEL_STORE。
 */
function toHostPath(p) {
  const s = String(p || '');
  const pairs = [
    ['/store/beatreel/', HOST_BEATREEL + '/'],
    ['/store/', HOST_STORE + '/'],
  ];
  for (const [box, host] of pairs) {
    if (s.startsWith(box)) return host + s.slice(box.length);
  }
  return s;
}

/** 日报 JSON → 线索清单，和老引擎给 pi 的是同一个样子。 */
function digest(R) {
  const p = R.payload || {};
  const out = [`**${R.headline || p.headline || ''}**`, '', p.overview || '', ''];
  for (const s of p.sections || []) {
    out.push(`### ${s.category}`, '', s.summary || '', '');
    for (const it of s.items || []) {
      out.push(`- ${it.title}（${it.source || '来源未注明'}）`);
      if (it.note) out.push(`  ${it.note}`);
    }
    out.push('');
  }
  return out.join('\n');
}

/**
 * Markdown 里的图换成【图 imgNN】标记，图本身交给 beatreel 的 images。
 * 说明取图片 alt 和图前面那一句——教程截图的 alt 多半是空的或「image」，
 * 而「点右上角的设置」这种前文才说得清这张图是什么。
 */
function splitImages(markdown, resolve) {
  const images = [];
  const lines = markdown.split('\n');
  let lastText = '';
  const out = lines.map((line) => {
    // 路径里可能有空格，不能用 [^)\s]+；可选的 "标题" 单独剥掉。
    const replaced = line.replace(/!\[([^\]]*)\]\(([^)]+?)(?:\s+"[^"]*")?\)/g, (all, alt, src) => {
      const file = usable(resolve(src));
      if (!file) return '';
      const id = `img${String(images.length + 1).padStart(2, '0')}`;
      const label = alt && !/^(image|img|图片|截图)?\d*$/i.test(alt.trim()) ? alt.trim() : '';
      const caption = [label, lastText ? `前文：${lastText.slice(-60)}` : ''].filter(Boolean).join('；') || `原文第 ${images.length + 1} 张图`;
      images.push({ file, caption });
      return `【图 ${id}】`;
    });
    const plain = line.replace(/【图 img\d+】/g, '').replace(/[#>*_`-]/g, '').trim();
    if (plain) lastText = plain;
    return replaced;
  });
  return { text: out.join('\n'), images };
}

let topic = M.title;
let source = '';
let images = [];
const extraRules = [
  '第一句就点名讲的是什么（产品名、项目名直接念出来），不要用「你知道吗」「今天来聊聊」开头。',
  '讲成一个有前因后果的小故事：谁遇到了什么问题 → 用了什么 → 结果怎样。',
  '素材里没有的数字、引语、结论一律不写。',
];

if (M.kind === 'daily') {
  const m = String(M.slug).match(/(\d{4})(\d{2})(\d{2})$/);
  const day = M.report_date || (m ? `${m[1]}-${m[2]}-${m[3]}` : null);
  if (!day) { console.error('× 日报任务里没有日期'); process.exit(2); }
  let R;
  try {
    // InfoHub 要登录（2026-10-09 起）：runner 用 INFOHUB_AUTH_TOKEN 当机器口令。
    const tok = (process.env.INFOHUB_AUTH_TOKEN || '').trim();
    const r = await fetch(`${INFOHUB}/reports/${day}`, { headers: tok ? { Authorization: `Bearer ${tok}` } : {} });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    R = await r.json();
  } catch (e) { console.error(`× 取不到 ${day} 的日报：${e.message}`); process.exit(1); }
  if (!R.payload || !(R.payload.sections || []).length) { console.error(`× ${day} 的日报是空的`); process.exit(1); }
  topic = `${day} 科技日报：${R.headline || R.payload.headline || '今天值得知道的几件事'}`;
  source = digest(R);
  extraRules.push('这是一期日报：挑最重要的三到四件事讲，每件一两句说清「是什么、为什么值得关心」。');

  // 真实截图：日报里带原文链接的前几条，各截一张。观众看到真网页，比十七张 AI 图有说服力。
  // 开关是设置里的「新闻片自动截原网页」（options.screenshots，默认开）。
  if (OPT.screenshots !== false) {
    // 只挑「不需要登录、也不是纯视频」的页面：X / Twitter / 微博 / 小红书 的帖子页
    // 未登录时整页是登录墙（截出来 0 字节或一张空白），白花 60 秒。
    const SKIP = /^https?:\/\/(?:[a-z0-9-]+\.)*(?:x\.com|twitter\.com|weibo\.(?:com|cn)|xiaohongshu\.com|zhihu\.com|instagram\.com|facebook\.com|linkedin\.com|youtube\.com|bilibili\.com|tiktok\.com)\//i;
    const picks = [];
    for (const s of (R.payload.sections || [])) {
      for (const it of (s.items || [])) {
        if (it.url && /^https?:\/\//.test(it.url) && !SKIP.test(it.url)) picks.push(it);
      }
    }
    // 多取几个候选：截图可能失败（站点慢、要登录），取 6 个通常能落到 3–4 张。
    const chosen = picks.slice(0, 6);
    const shots = await shotPages(chosen);
    for (const [i, got] of shots.entries()) {
      if (got) images.push({ file: got, caption: `${chosen[i].title}（${chosen[i].source || '原文'}网页）` });
    }
    if (images.length > 4) images.length = 4;
    if (images.length) log(`日报截图：${images.length} 张真实网页`);
    else log('! 一条原文都没截到，全片会用 AI 图');
  }
} else if (M.kind === 'upload') {
  let id = '';
  try { id = JSON.parse(M.extra || '{}').upload_id || ''; } catch { /* 下面报 */ }
  const owner = Number.isInteger(M.owner_id) && M.owner_id > 0 ? String(M.owner_id) : 'system';
  const owned = id && /^[a-z0-9-]+$/.test(id) ? path.join(UPLOADS, 'users', owner, id) : null;
  const dir = owned && fs.existsSync(owned) ? owned : (id && /^[a-z0-9-]+$/.test(id) ? path.join(UPLOADS, id) : null);
  if (!dir || !fs.existsSync(dir)) { console.error(`× 上传的素材包不在：${id || '空'}`); process.exit(1); }
  let meta = {};
  try { meta = JSON.parse(fs.readFileSync(path.join(dir, 'meta.json'), 'utf8')); } catch { /* 没写就用默认 */ }
  const files = fs.readdirSync(path.join(dir, 'files')).sort();
  const texts = [];
  const loose = [];
  for (const f of files) {
    const full = path.join(dir, 'files', f);
    if (/\.(md|markdown|txt)$/i.test(f)) {
      const r = splitImages(fs.readFileSync(full, 'utf8'), (src) => {
        const candidate = path.resolve(path.dirname(full), decodeURIComponent(src));
        try {
          const real = fs.realpathSync(candidate);
          const base = fs.realpathSync(path.join(dir, 'files'));
          return real.startsWith(base + path.sep) ? real : null;
        } catch { return null; }
      });
      texts.push(`## ${f}\n\n${r.text}`);
      images.push(...r.images);
    } else if (/\.(png|jpe?g|webp)$/i.test(f)) {
      loose.push(full);
    }
  }
  // 正文里没引用到的图也带上，说明用文件名和上传时写的备注。
  const used = new Set(images.map((im) => im.file));
  for (const f of loose) if (!used.has(f)) images.push({ file: f, caption: (meta.captions || {})[path.basename(f)] || path.basename(f, path.extname(f)) });
  topic = meta.title || M.title;
  source = [meta.note ? `## 说明\n\n${meta.note}` : '', ...texts].filter(Boolean).join('\n\n');
  if (!source.trim() && !images.length) { console.log('素材包里既没有文字也没有图片'); process.exit(3); }
  if (meta.note) extraRules.push(`上传人的要求：${meta.note}`);
  log(`素材包 ${id}：${texts.length} 份文字、${images.length} 张图`);
} else if (M.kind === 'file') {
  let ref = {};
  try { ref = JSON.parse(M.extra || '{}'); } catch { /* 下面报 */ }
  // 一条任务可以是一个文件 / 文件夹（{root, path}），也可以是选中的几项（{items: [{root, path}…]}，可以跨根目录）。
  const refs = Array.isArray(ref.items) ? ref.items : [{ root: ref.root, path: ref.path }];
  const targets = [];
  for (const r of refs) {
    const base = FILE_ROOTS[r.root];
    const t = base && typeof r.path === 'string' ? path.resolve(base, r.path) : null;
    if (!t || (t !== path.resolve(base) && !t.startsWith(path.resolve(base) + path.sep)) || !fs.existsSync(t)) {
      console.error(`× 文件不在：${r.root || '?'}/${r.path || '?'}`);
      process.exit(1);
    }
    targets.push(t);
  }
  // 文件夹：往下走三层，文字最多 20 份、合计 3 万字，图片另算（后面统一截到 16 张）。
  // 视频、压缩包这些不读；「成片」这种大目录跳过，免得在 tuoken 的内容目录里一头扎进几十 G。
  const texts = [];
  const loose = [];
  // 正文里引用过的原图（转换前的路径）：散图里再碰到就不重复交。GIF 每交一次就转一张新 PNG，按转换后的路径认不出来。
  const referenced = new Set();
  let chars = 0;
  let target = targets[0];
  const take = (full) => {
    if (/\.(md|markdown|txt)$/i.test(full)) {
      if (texts.length >= 20 || chars >= 30000) return;
      const raw = fs.readFileSync(full, 'utf8').slice(0, 30000 - chars);
      const r = splitImages(raw, (src) => {
        const p = path.resolve(path.dirname(full), decodeURIComponent(src));
        referenced.add(p);
        return p;
      });
      chars += raw.length;
      texts.push(`## ${path.relative(path.dirname(target), full)}\n\n${r.text}`);
      images.push(...r.images);
    } else if (/\.(png|jpe?g|webp|gif)$/i.test(full)) {
      loose.push(full);
    }
  };
  const walk = (dir, depth) => {
    for (const name of fs.readdirSync(dir).sort()) {
      if (name.startsWith('.') || ['node_modules', '成片', '_旧版', '_历史'].includes(name)) continue;
      const full = path.join(dir, name);
      const st = fs.statSync(full);
      if (st.isDirectory()) { if (depth < 3) walk(full, depth + 1); } else take(full);
    }
  };
  for (const t of targets) {
    target = t;
    if (fs.statSync(t).isDirectory()) walk(t, 1); else take(t);
  }
  for (const f of loose) {
    if (referenced.has(f)) continue;
    const ok = usable(f);
    if (ok) images.push({ file: ok, caption: path.basename(f, path.extname(f)) });
  }
  topic = M.title;
  source = [ref.brief ? `## 要求\n\n${ref.brief}` : '', ...texts].filter(Boolean).join('\n\n');
  if (ref.brief) extraRules.push(`做这条片子的人的要求：${ref.brief}`);
  log(`文件 ${refs.map((r) => `${r.root}/${r.path}`).join('、').slice(0, 200)}：${texts.length} 份文字（${chars} 字）、${images.length} 张图`);
} else {
  const page = M.url ? await fetchText(M.url) : '';
  source = [M.extra ? `## 摘要\n\n${M.extra}` : '', page ? `## 原文（${M.url}）\n\n${page}` : ''].filter(Boolean).join('\n\n');
}
// 视频管线的「视频生成」节点里写的要求（options.brief）。文件任务的 extra 里已经带了同一句就不重复。
const brief = String(OPT.brief || '').trim();
if (brief && !extraRules.some((r) => r.includes(brief))) extraRules.push(`做这条片子的人的要求：${brief}`);
if (!source.trim() && !images.length) {
  // 退 3 时 create_runner 取 stdout 最后一行当原因。
  console.log('没有任何可用的素材（原文抓不到，队列里也没有摘要）');
  process.exit(3);
}
// beatreel 的 images 最多也就十几张有用；再多写分镜的模型也排不过来。
if (images.length > 16) { log(`! 图有 ${images.length} 张，只交前 16 张`); images = images.slice(0, 16); }

// --dry：只看组出来的素材（标题、正文多长、哪些图），不交给 beatreel、不花钱。
if (argv.includes('--dry')) {
  console.log(JSON.stringify({
    topic, chars: source.length, head: source.slice(0, 400), rules: extraRules.slice(-2),
    ...(Object.keys(jobConfig).length ? { config: jobConfig } : {}),
    images: images.map((im) => ({ file: show(im.file), caption: im.caption.slice(0, 60) })),
  }, null, 1));
  process.exit(0);
}

// ---------- 2. 交给 beatreel ----------

// beatreel 只在 127.0.0.1 上时不要口令；容器部署（compose 的 engine 服务）听 0.0.0.0，要带 BEATREEL_API_TOKEN。
const BR_TOKEN = (process.env.BEATREEL_API_TOKEN || '').trim();

async function bj(method, p, body) {
  const headers = { 'Content-Type': 'application/json' };
  if (BR_TOKEN) headers.Authorization = `Bearer ${BR_TOKEN}`;
  const r = await fetch(API + p, {
    method, headers, body: body ? JSON.stringify(body) : undefined,
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}

try { await bj('GET', '/health'); } catch (e) {
  console.error(`× 连不上 beatreel（${API}）：${e.message}。看一眼 systemctl --user status beatreel（容器部署：docker compose logs engine）`);
  process.exit(1);
}

// 不花钱的演练：BEATREEL_SYNTHETIC=1 让 beatreel 用模板自带的样例分镜、合成画面和提示音出片，
// 不调模型、不配音、不生图。用来验证这条接线（取素材和图、交任务、等、交回成片和文案）。
// 合成模式必须指定模板（auto 要模型来挑）。
const SYNTHETIC = process.env.BEATREEL_SYNTHETIC === '1';
const body = {
  template: SYNTHETIC && (!OPT.beatreel_template || OPT.beatreel_template === 'auto') ? 'booklist-ink' : OPT.beatreel_template || 'auto',
  ...(SYNTHETIC ? { synthetic: true } : {}),
  ...(OPT.beatreel_aspect ? { aspect: OPT.beatreel_aspect } : {}),
  topic: topic.slice(0, 480),
  source,
  extra: extraRules.join('\n'),
  // 宿主机路径 → 引擎容器路径。截图落在 Store 树里，容器看到的是 /store/...
  // 不翻译的话引擎只会回 `image not found`。
  ...(images.length ? { images: images.map((im) => ({ ...im, file: toEnginePath(im.file) })) } : {}),
  // 一个都没填就不带这个键。注意老版本的 beatreel（2026-10-08 之前）不认 config、**悄悄忽略**，
  // 照它自己的设置出片——要让管线指定的模型生效，beatreel 那边得先更新（它会在任务日志里写「config override」那一行）。
  ...(Object.keys(jobConfig).length ? { config: jobConfig } : {}),
};
if (!SYNTHETIC && OPT.writer === 'infohub') {
  if (!body.template || body.template === 'auto') {
    console.error('InfoHub 写分镜需要具体模板：在视频生成节点里选择模板');
    process.exit(2);
  }
  try {
    const detail = await bj('GET', '/templates/' + encodeURIComponent(body.template));
    const token = (process.env.INFOHUB_AUTH_TOKEN || '').trim();
    const result = await fetch(INFOHUB + '/createhub/tasks/' + M.task_id + '/storyboard', {
      method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
      signal: AbortSignal.timeout(950000),
      body: JSON.stringify({ attempt: M.attempt, topic: topic.slice(0, 600), source: source.slice(0, 40000),
        rules: extraRules.join('\n').slice(0, 4000), template: detail.template,
        images: images.map((im, i) => ({ id: 'img' + String(i + 1).padStart(2, '0'), caption: im.caption || '' })) }),
    });
    const written = await result.json();
    if (!result.ok) throw new Error(typeof written.detail === 'string' ? written.detail : '写分镜失败');
    body.storyboard = written.storyboard;
    log(written.cached ? '复用 InfoHub 已写好的分镜' : 'InfoHub 写好了分镜，交给 beatreel 出片');
  } catch (error) {
    console.error('InfoHub 写分镜失败：' + error.message);
    process.exit(1);
  }
}
let job;
try { job = await bj('POST', '/jobs', body); } catch (e) {
  console.error(`× beatreel 不收这条任务：${e.message}`);
  process.exit(1);
}
log(`beatreel 任务 ${job.id}（模板 ${body.template}${body.aspect ? `，${body.aspect}` : ''}${images.length ? `，${images.length} 张自带图` : ''}）`);

const deadline = Date.now() + JOB_TIMEOUT_MIN * 60000;
let seen = 0;
let last;
for (;;) {
  await new Promise((r) => setTimeout(r, 15000));
  try { last = await bj('GET', `/jobs/${job.id}`); } catch (e) { log(`! 查进度失败（${e.message}），继续等`); continue; }
  const lines = last.log || [];
  // 接口只回最近 300 行：行数比上次少，说明前面被截掉了，就只打最后几行。
  for (const l of lines.length >= seen ? lines.slice(seen) : lines.slice(-20)) console.error('  ' + l);
  seen = lines.length;
  if (['done', 'failed', 'cancelled'].includes(last.state)) break;
  if (Date.now() > deadline) {
    await bj('POST', `/jobs/${job.id}/cancel`).catch(() => {});
    console.error(`× beatreel 跑满 ${JOB_TIMEOUT_MIN} 分钟没出来，已取消`);
    process.exit(1);
  }
}
// 引擎回的是**容器里的**路径（/store/beatreel/jobs/...），宿主机上不存在。
// 原来这里直接 fs.existsSync(last.out) → 恒为 false，成片明明出来了却被判「没有成片」，
// create_runner 把这条任务记成失败（2026-10-22 实测：片子已渲染完，runner 仍报错）。
if (last.out) last.out = toHostPath(last.out);
if (last.dir) last.dir = toHostPath(last.dir);
if (last.state !== 'done' || !last.out || !fs.existsSync(last.out)) {
  console.error(`× beatreel 任务 ${job.id} 结束于 ${last.state}，没有成片。日志在 ${last.dir || 'beatreel 的 jobs 目录'}`);
  process.exit(1);
}

// ---------- 3. 交回 create_runner ----------
// 成片路径（最后一行）+ 文案和发布用的标题、简介、话题（@@meta 那一行）。稿件台在数据库里，这里不写任何目录。

let sb = {};
try { sb = JSON.parse(fs.readFileSync(path.join(last.dir, 'storyboard.json'), 'utf8')); } catch { /* 没有就用兜底 */ }
const title = (sb.title || topic).replace(/\n/g, ' ').slice(0, 120);
const meta = {
  title,
  title_short: sb.titleShort || '',
  desc: sb.desc || title,
  tags: Array.isArray(sb.tags) ? sb.tags : [],
  engine_job: String(job.id),
  unsourced: (sb.review && Array.isArray(sb.review.unsourced)) ? sb.review.unsourced : [],
};
const script = (sb.beats || []).map((b) => b.text).filter(Boolean).join('\n');
console.log('@@meta ' + JSON.stringify({ script, meta }));
log(`成片 ${show(last.out)}`);
console.log(last.out);
