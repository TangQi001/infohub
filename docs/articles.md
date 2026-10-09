# 图文发布（知乎 / CSDN …）

2026-10-09 起，InfoHub 除了发视频，还能把文章发到图文平台。现在接了知乎、CSDN；一个平台一个文件，
加平台见文末。

## 怎么发的

不开浏览器、不走 social-auto-upload 的上传器（sau 只有视频和图文笔记）。登录态还是 sau 那套：
网页扫码登录（`ops/remote_login.py`）把 Playwright 的 storage_state 存进
`~/tools/social-auto-upload/cookies/<平台>_<账号>.json`；发文章时 `pipeline/articles/` 里各平台的模块用
Playwright 的 `APIRequestContext` 带着这份 cookie，直接调平台**自己的网页编辑器用的接口**（几秒一篇）。

```
网页「📝 图文发布」 ─┐                                    ┌─ zhihu.py  建草稿 → 传图 → 写正文 → [配话题 → 发布]
管线「图文发布」节点 ─┴→ article_posts + ops 动作 ─→ 助手 ─┤
                       (article_publish)          article_cli.py └─ csdn.py   签名头 → 传图 → saveArticle
```

- 数据：表 `article_posts`（标题、Markdown、标签、发布方式、目标 [{platform, account}]、每个平台的结果）。
- 接口：`/api/articles`（列表、建、详情、重发、删、助手回写 `/{id}/result`）。
- 助手：`ops/ops_runner.py` 的 `article_publish`，把文章写成 job.json，用 sau 的 venv 跑
  `pipeline/articles/article_cli.py publish --job …`，最后一行 `RESULT {json}`。
- 检查登录：`article_cli.py check`（账号页的「检查登录」走它）。
- 扫码登录：`remote_login.py` 的 `platform_hooks` 认图文平台，登录页 / 「登录好了没」由平台模块给。

## 草稿还是直接发布

- 设置中心 → 日报与出片 → 图文发布 → **图文发布方式**（`article_publish_mode`，默认 `draft`）。
- 网页手发、管线节点都可以单次覆盖（节点的 `mode`：follow / draft / publish）。
- 草稿：知乎存进专栏草稿、CSDN `status=2 / pubStatus=draft`，要你自己登录平台点发布。
- 直接发布：知乎要至少一个话题（按标签搜话题，一个都配不上就停在草稿并说明）；CSDN 要至少一个标签。
- 没标签的文章用设置里的默认标签（`article_default_tags`）。

## 管线里的「图文发布」节点（publish.article）

接在**素材 / 筛选**节点后面（收 items），不经过视频队列。

| 字段 | 含义 |
| --- | --- |
| targets（article_accounts） | `{平台: 账号 key / default / ai}`，只有知乎、CSDN |
| write | `ai`：让 AI 按素材写一篇原创文章（pain_model；结尾带来源、标注 AI 辅助创作；知乎勾「包含 AI 辅助创作」声明）；`as_is`：素材本身就是成文的 Markdown（文件夹里的稿子、日报）原样发 |
| instruction | 写作要求（write=ai 时） |
| mode | follow / draft / publish |
| tags | 逗号分隔；AI 写的留空就用 AI 给的标签 |

素材来源：`source.report_daily`（日报，转成 Markdown）、`source.report_items` / `source.starred`（文章条目，取正文；
太短的跳过）、`source.folder`（文件夹里的 .md / .txt，相对路径图片按文件所在目录找）。教程小节没有正文，暂不支持。
去重：slug = `pipe<管线>-<节点>-<素材 key>`，同一份素材同一个节点只写一次；写失败的下次运行会重来。
有 AI 写作的管线，手动「现在跑一次」交给 worker 跑（和 AI 挑选一样）。

## 图片

Markdown 里的图（网址、或文件夹素材里的相对路径）会下载后传到平台自己的图床再换成平台地址
（知乎：`api.zhihu.com/images` → 阿里云 OSS；CSDN：`resource-api` 签名 → 华为云 OBS）。传不上的保留原地址并在结果里记一条警告。
本地路径只许在文章的素材目录里（`assets_dir` = `<根>:<相对路径>`，助手换成宿主机真实目录），不许 `../` 跑出去。

## 没在真实账号上验证过的地方（第一次用先走草稿）

接口形状来自开源项目的公开源码，**登录后需要实测**：

- 知乎：`POST www.zhihu.com/api/v4/content/publish` 的整段 body（含创作声明的取值 `ai_creation/open`、`none/closed`）；
  话题自动补全返回的第一个对象原样 POST 到 `/api/articles/{id}/topics`。
- CSDN：发布用 `status=0 / pubStatus=publish`（Wechatsync 只做草稿，发布字段未验证）；`description`、分类字段是否必填。
- 反爬：CSDN 单账号每天发文有限额、知乎有风控；批量发之前先小量试。

## 参考与许可

接口调用方式参考了 Wechatsync（github.com/wechatsync/Wechatsync，GPL-3.0）的平台适配器和
zhihu_obsidian（github.com/dongguaguaguagua/zhihu_obsidian）的发布流程。这里只借「调哪个接口、带哪些字段」，
代码是重写的，没有复制。CSDN 的 `x-ca-*` 签名密钥是它网页脚本里的公开常量。

## 加一个平台

1. `pipeline/articles/<平台>.py`：`ID` `LABEL` `LOGIN_URL` `LOGIN_COOKIE`，`async check(sess)`、`async login_done(context)`、
   `async publish(sess, art, mode)`（返回 `{platform, post_id, status: draft|published, url, detail}`，失败抛 `PublishError`
   或返回 `ok: False`）；在 `pipeline/articles/__init__.py` 的 `PLATFORMS` 里登记。
2. `backend/app/services/accounts.py` 的 `ARTICLE_PLATFORMS` 加一行；`ops/ops_runner.py` 的 `ARTICLE_PLATFORMS` 加上平台 id。
3. 前端 `Accounts.tsx` 的 `PLATFORM_ICON / PLATFORM_TINT` 加图标和颜色（可选）。
下一批候选：掘金、博客园、思否（Wechatsync 里都有现成适配器可参考）。
