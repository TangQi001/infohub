# 视频管线（节点式）——数据格式和接口约定

2026-10-05 起，自动出片全部用「视频管线」表达：产线流程图上画出来的就是管线本身，
加节点、连线、改设置都在流程图上做。原来写死的五条自动线（日报片、日报里自动挑选题、
收藏自动出片、每日教程片、文件夹管线）迁移成五条默认管线，旧开关关掉。

**执行不另起一套**：管线跑一次 = 按节点挑出素材 → 排进现有的 CreateHub 视频队列（create_tasks），
每条任务带一份「这条管线这一刻的设置快照」（options）。队列以下（出片调度 → 出片引擎 → 稿件台 →
watch.mjs → 分发器）不变，只是多认几个 options。

## 图（video_pipelines.graph，JSON）

```json
{
  "nodes": [
    {"id": "n1", "type": "trigger.report", "label": "", "config": {}},
    {"id": "n2", "type": "source.report_items", "label": "", "config": {}},
    {"id": "n3", "type": "filter.limit", "label": "每份日报挑 2 条", "config": {"count": 2}}
  ],
  "edges": [{"from": "n1", "to": "n2"}, {"from": "n2", "to": "n3"}]
}
```

- 节点 id：`[a-z0-9]{1,12}`，管线内唯一。label 可空（空就显示节点类型的名字）。
- 每个节点一个入口、一个出口；一个出口可以连好几个下游（分叉），一个入口可以接好几个上游（汇合，素材取并集）。
- 位置不存：流程图按连线自动排版。

## 节点类型（GET /api/pipelines/node-types 返回这张表）

每种节点：`{type, category, label, icon, desc, accepts: [流], emits: 流|null, fields: [字段]}`。
流有三种：`run`（触发信号）、`items`（素材）、`videos`（排好的视频任务）。
连线规则：上游的 emits 必须在下游的 accepts 里。

| type | 分类 | 收 → 出 | 字段 | 做什么 |
| --- | --- | --- | --- | --- |
| trigger.schedule | trigger | – → run | time(时间 HH:MM，北京时间), days(choice: 每天/工作日/周末) | 每天到点跑一次 |
| trigger.report | trigger | – → run | – | 日报生成完时跑（带着那份日报） |
| trigger.star | trigger | – → run | – | 阅读器里收藏一篇时跑（带着那篇） |
| trigger.manual | trigger | – → run | – | 只在点「现在跑一次」时跑 |
| source.report_daily | source | run → items | – | 日报本身做一条「今天发生了什么」（触发带来的日报，没有就用最新一份） |
| source.report_items | source | run → items | – | 日报里列出的文章，按日报里的顺序 |
| source.starred | source | run → items | lookback_days(int, 默认 3) | 触发带来的那篇收藏；没有就取最近几天收藏了、还没做过的 |
| source.tutorial_library | source | run → items | – | 教程库（WorkBuddy 蓝皮书、社区案例、网络教程）里还没做过的小节，按顺序 |
| source.tutorial_topics | source | run → items | use_drafts(bool, 默认开) | WorkBuddy 教程写作：先出已经写好、还没做成视频的教程稿（~/tuoken/content/教程/ 里 drafted 的），再出选题池（topics.md）里没写的题；没写的题不够 9 个时请工作台助手补一批（ops 动作 tutorial_topics_refill） |
| source.folder | source | run → items | folder(folder: {root, path}) | 「文件」里一个文件夹的子项（子文件夹或 md/txt），按名字顺序，做过的跳过 |
| filter.keywords | filter | items → items | include(str, 逗号分隔), exclude(str) | 标题/来源/摘要里含或不含这些词 |
| filter.limit | filter | items → items | count(int) | 只留前 N 条（每次运行） |
| filter.daily_quota | filter | items → items | per_day(int) | 这条管线今天最多排 N 条（已排的算进去） |
| filter.ai_pick | filter | items → items | instruction(text), count(int) | 让 AI 按要求从候选里挑 N 条 |
| generate.video | generate | items → videos | engine(choice: follow/legacy/beatreel), template(template), aspect(choice: ""/9:16/16:9), brief(text), screenshots(bool) | 排进视频队列出片 |
| review.gate | review | videos → videos | mode(choice: auto/manual，默认 auto) | auto：出完直接发；manual：停在稿件台「待确认」 |
| publish.accounts | publish | videos → – | targets(platform_accounts) | 发到哪些平台、哪个号 |

字段（fields 里每项）：`{key, kind, label, help, default, choices?}`，kind 是：
`str` `text` `int` `bool` `choice` `time` `folder` `template` `platform_accounts`。

- `folder` 的值：`{"root": "wb", "path": "2026年09月01日"}`（root 是 services/file_roots.py 的键）。
- `platform_accounts` 的值：`{"douyin": "a1", "kuaishou": "ai", "bilibili": "default"}`——
  键是要发的平台（不在里面就不发），值是账号 key、`"default"`（这个平台的默认号）或 `"ai"`（AI 按定位挑）。
- `generate.video` 的 engine=`follow` 表示跟设置里的出片引擎走。

校验（PUT 图时服务端做，前端也可以先做一遍）：至少一个 trigger；连线两端都存在、类型对得上；
没有环；每个 generate 都能从某个 trigger 走到；publish 必须在某个 generate 下游。

## 一次运行

1. 触发：定时（worker 每分钟看一次，过了点、今天这个触发还没跑过就跑）、事件（日报生成完、收藏一篇——
   接口里记一条 pending 运行，worker 一分钟内执行，不拖慢那个请求）、手动（「现在跑一次」）。
2. 从触发节点沿连线往下走：source 出素材，filter 筛，generate 把每条素材排成一个视频任务。
   排之前按素材自己的 slug 去重（同一篇文章、同一个教程小节、同一个文件只会有一条任务），已有的跳过、不算数。
3. generate 往下能走到的 review / publish 决定这条任务的 options 快照：
   `{"pipeline_id": 3, "engine": "beatreel", "beatreel_template": "auto", "beatreel_aspect": "",
     "screenshots": true, "brief": "…", "auto_upload": true,
     "upload_platforms": ["douyin","kuaishou"], "accounts": {"douyin": "a1", "kuaishou": "ai"}}`
   - 没有 publish：auto_upload=false、upload_platforms=[]。review 为 manual：auto_upload=false（但平台和号照样记着，稿件台点「通过」时预选）。
4. 任务 origin = `pipe:<管线 id>`，create_tasks.pipeline_id = 管线 id。
5. 每次运行记一条 pipeline_runs：触发、每个节点进/出多少条、排了哪些任务、出错信息。

## 队列以下多认的东西

- `/createhub/tasks/jobs/next` 发给 runner 的 options：任务自己有 options 就用它盖在全局 job_options 上。
- 两个出片引擎（pipeline/content-factory/from-createhub.mjs、pipeline/engines/beatreel.mjs）
  写 frontmatter 时：`上传平台` 照旧；options.accounts 里是具体账号 key 的写进 `上传账号: douyin=a1;bilibili=main`；
  值是 `ai` 的写 `挑号: ai`（watch.mjs 交给分发器前按这个用 AI 挑）；`default` 不写（watch.mjs 用默认号）。
  options.brief 加进写稿要求。
- watch.mjs：`挑号: ai` 时调 /api/accounts/route 带 mode=ai。

## 接口（都在 /api/pipelines 下）

- `GET /node-types` → 上面那张表
- `GET ""` → `[{id, name, enabled, graph, created_at, updated_at, last_run: {id, at, status, summary} | null, legacy: bool}]`
  （legacy = 还没有 graph 的老文件夹管线，迁移后应该没有）
- `POST ""` `{name, graph?, enabled?}` → 新管线。不给 graph 就给一个起手图：手动触发 → 文件夹（没选）→ 视频生成 → 确认(auto) → 发布(空)。默认关着。
- `PATCH /{id}` `{name?, enabled?}`
- `PUT /{id}/graph` `{graph}` → 校验通过才存；不通过 400，detail = `{"message": "...", "errors": [{"node": "n3", "message": "..."}]}`
- `POST /validate` `{graph}` → `{ok, errors}`
- `DELETE /{id}` → 删管线（任务留着）
- `POST /{id}/run` → 手动跑一次（从每个 trigger 节点出发，没有事件上下文），返回运行记录
- `GET /{id}/runs?limit=` → 最近的运行
- `POST /draft` `{description}` → `{name, graph, reason}`：AI 用上面的节点拼一条管线（不存）

## 流程图（/api/system）

每条管线一行（line id `pipe-<id>`，`pipeline: {id, enabled}`），每个节点一个模块：
`id = flow-<管线id>-<节点id>`，`kind = "flow"`，`line = pipe-<id>`，
`flow = {pipeline_id, node_id, type, config, label}`，status 按最近一次运行（这个节点出了几条、出错没有）。
连线：图里的边；外加每个 generate 节点 → `createhub-queue`（排进队列），每个 publish 节点 → `dispatcher`（交给分发器）。

## 实现时定下的细节（2026-10-05）

- 快照里 engine=follow、模板和画面方向留空时不写：认领那一刻按设置走。
- 发布节点里剩下的平台全是 `default` 时写 `挑号: default`（不然 /accounts/route 跟着全局设置走，生产上是 ai）；有 ai 有 default 混着写 `ai`。
- 管线任务在「待确认」时也写 `上传平台`，稿件台「通过」时预选；教程片只发抖音快手的老规矩不再管管线任务，发布节点说了算。
- source.report_items 跳过已被清理、没有链接的条目；source.starred 的回看按发布时间（没有收藏时间）。
- filter.limit 在去重之前：日报重新生成时不会多排；已经排过的占一个名额。
- 收藏一篇不再当场排任务（接口返回的 create_task 为 null），worker 一分钟内按「收藏出片」管线排；重新收藏一篇失败过的不重试，手动「做成视频」照旧会。
- 有 AI 挑选节点的管线，「现在跑一次」交给 worker 跑（不在请求里等 AI）；没有的当场跑完。

## 教程写作并进管线（2026-10-08）

- 原来 tuoken-write.timer 每天 06:00 写 3 篇纯文字教程，停在教程看板「待编辑」等人改，一个多月 28 篇没人动，一条视频都没出。
  定时器已关（disable --now），也从 modules.json 撤掉了登记（网页开关不了它）；模块 tuoken-write 改成「教程选题池」，挪到 ① 素材从哪来。
- 「教程选题池」排的是 kind=tutorial 的任务，key 前缀 `d`（写好的稿，extra.draft = "<日期>/<目录>"）或 `t`（选题，extra.topic / topic_text / doc）。
- 写稿在出片时做：两个引擎拿教程单元都走 pipeline/content-factory/tutorial-write.mjs 的 resolveUnit()——
  topic 先跑 tuoken writer.mjs --topic（体裁红线、出口检查、每题最多两次都在 writer 里，模型 = 模型设置里的 tuoken-pi），
  写完按原行给选题池打勾；拿到稿子后在它的 status.json 记「交给: CreateHub <slug>」，选题池不会再排它第二次（试稿 / --dry 不记）。
  重试时已经写过的题直接用，不再花一次钱。
- 自己写的稿没有出处，frontmatter 不写「署名」。
- 流程图：「视频生成」后面那根线画成点线，标「经 ③ 出片」——视频生成只是排进出片队列，片子在 ③ 出片里做好再回到管线的确认、发布。
