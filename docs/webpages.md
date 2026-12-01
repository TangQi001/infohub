# 网页抓取与网站订阅

`backend/app/services/webpages/` 是阅读器、网页订阅和网址识别共用的抓取框架。
它针对公开网页，无法保证读取要求登录、付费或人机验证的网站；这些情况显示明确原因，保留已有订阅内容。

## 数据流

1. 添加订阅源弹窗接受普通网址或 RSS 地址，调用 `POST /api/feeds/discover`。
2. 直接识别 RSS / Atom，或查找网页的 alternate 链接、已知网站 RSS 和常见地址。
3. 没有 RSS 时可建立 `website` 类型：从列表收集同站文章链接；单页以正文哈希记录变化。
4. 阅读器调用 `POST /api/entries/{id}/fetch-content`，立即返回排队状态。
5. browser 容器中两个消费者领取任务：HTTP 获取 → 提取正文 → 必要时用独立 Chromium 上下文渲染。
6. 文章接口返回缓存全文；阅读器轮询并自动更新。普通轮询不会重复抓取。

RSS 原始 `content_html/content_text` 保留。抓取结果在 `page_content_html/page_content_text`，
`effective_content()` 统一选择缓存或订阅内容。新正文使旧摘要失效，并将已有译文标成待补全。
刷新失败不会覆盖缓存或改变已读、收藏状态。

## 分层与扩展

| 文件 | 职责 |
| --- | --- |
| `network.py` | 代理、超时、逐跳重定向检查、公开地址校验、8 MB 下载上限 |
| `adapters.py` | 按域名选择站点正文、排除区块、RSS 地址和列表链接规则 |
| `extract.py` | CSS / 语义正文、JSON-LD articleBody、通用 DOM 评分、HTML 清理和相对链接修正 |
| `queue.py` | 排队、优先级、独占领取、重试和结果缓存 |
| `worker.py` | HTTP 与浏览器后备、并发控制和后台预取 |
| `discovery.py` | 网站网址转订阅地址，找不到 RSS 时提供网页订阅 |
| `collectors/website.py` | 无 RSS 网站的列表与单页采集 |

增加网站只需在 `ADAPTERS` 注册一个 `SiteAdapter`，指定域名和正文选择器。
域名按完整主机或子域匹配，未知网站继续走通用提取，不需要逐个登记。
多区块文章应选择共同父容器，避免只抓取第一块；Google 有相应回归测试。
可通过 `remove` 去掉站点特有的推荐区，通过 `feeds` 提供官方 RSS 路径，
通过 `links` 指定列表页的文章链接。无需改动 API、阅读器或任务队列。

浏览器读取使用空白上下文，不共用发布或搜索账号的 Cookie；不自动处理登录、验证码和付费墙。
HTTP 与浏览器请求使用已配置代理，抓取失败不自动改成第三方正文转发服务。

## 队列与设置

任务状态是 `pending/running/ready/failed`。打开文章的任务优先于后台预取，
PostgreSQL `FOR UPDATE SKIP LOCKED` 避免两个消费者领取同一条；网络请求在事务外执行。
超过 3 分钟的租约可重新领取。临时失败按 5 / 10 分钟退避，总计最多尝试 3 次；
失败原因持久保存，手动「更新全文 / 重新抓取」可以重新排队。

「信息采集」中的设置：

- `webpage_fetch_enabled`：网页补全总开关，默认启用。
- `webpage_browser_fallback`：浏览器渲染后备，默认启用。
- `webpage_prefetch_enabled`：后台预取，默认启用。
- `webpage_prefetch_per_feed`：每个启用来源预取最新几篇，默认 2，范围 1–10。
- `website_interval_minutes`：无 RSS 网页订阅更新间隔，默认 60 分钟。

旧文章在打开时抓取，不会一次性扫描全部历史链接。遇到永久错误保留失败状态；
临时网络错误保留重试时间。原文和缓存都存在时，较长的完整订阅正文优先，防止提取截断。

## 验证

离线回归覆盖通用与站点提取、Google 多段正文、结构化数据、相对地址、脚本清理、
下载上限、内网重定向拦截、浏览器后备、订阅识别、网页更新、缓存、翻译和队列状态。
`tests/test_webpages.py` 使用内存数据库和模拟网络，不改动生产数据。

实站验证覆盖 Hugging Face、Google DeepMind、Gemini、GitHub、Sam Altman、
Simon Willison、宝玉、阮一峰、The Rundown AI 和 OpenAI。OpenAI 的 Cloudflare
验证页使用 Chrome TLS 指纹请求后提取公开正文；若站点再次返回验证页，仍会保留明确失败原因。

阅读器的「双语对照」按空行分段，将原文段落与译文段落成对显示；长文章仍通过翻译接口完整处理，
译文不足正文长度时会标记为部分译文并提供补全按钮。
