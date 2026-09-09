# 国内平台采集（MediaCrawler 边车）

小红书、抖音、快手、B站、微博、贴吧、知乎都没有公开 feed，签名也一直在变。
MediaCrawler 换了条路：用 Playwright 开一个真实的、已登录的浏览器，所以不需要签名。

代价是它需要**你本人登录一次**。这一步我不能替你做，也不应该替你做。

## 一、起边车

```bash
cd ~/Project/infohub
docker compose --profile mediacrawler up -d --build
```

服务器直连 GitHub 不稳（实测 clone 到一半 GnuTLS 断流）。构建走的是 `.env` 里的
`INFOHUB_HTTP_PROXY`；如果还是拉不动，换 gitee 镜像：

```bash
MEDIACRAWLER_REPO=https://gitee.com/nanmicoder/MediaCrawler.git \
  docker compose --profile mediacrawler build
```

镜像里带 Chromium，大约 1.5 GB，第一次构建要十几分钟。

## 二、每个平台登录一次

边车自带 WebUI，默认只监听 `127.0.0.1:8101`。从你的机器上开隧道过去：

```bash
ssh -N -L 8101:127.0.0.1:8101 owner-server
```

然后浏览器打开 <http://127.0.0.1:8101>，对**每一个**你要用的平台跑一次：

1. 平台选 `xhs`（或 `dy` / `bili` …）
2. 登录方式选 **二维码**，`headless` 关掉
3. 类型选 `search`，关键词随便填一个，点开始
4. 日志区会出现二维码，用手机 App 扫

登录态会落在 `browser_data/<platform>_user_data_dir`（`SAVE_LOGIN_STATE = True`），
挂在宿主机的 `$INFOHUB_STORE/mediacrawler/browser_data` 上。**这个目录别删** ——
删了每个平台都要重新扫码。

之后 InfoHub 的采集器一律用 `login_type=cookie` + `headless=true` 跑，
直接复用这份 profile，不会再弹登录。

## 三、告诉 InfoHub 它在哪

设置 → 抓取 → **MediaCrawler 服务地址** 填：

```
http://mediacrawler:8080
```

用服务名而不是 `127.0.0.1`：两个容器在同一个 compose 网络里，
而且这个地址会被判定为内网，**不走出网代理**——这一点是必须的，
实测系统代理访问国内站全部失败（baidu / bilibili / 小红书都是直连才通）。

## 四、加源

侧栏 `+` → 类型选「国内社区」，填 `平台:类型:参数`：

| 例子 | 含义 |
| --- | --- |
| `xhs:search:AI 工具` | 小红书搜「AI 工具」 |
| `dy:search:副业` | 抖音搜「副业」 |
| `bili:creator:123456` | B站某个 UP 主 |
| `zhihu:search:自动化` | 知乎搜「自动化」 |

平台可填 `xhs` / `dy` / `ks` / `bili` / `wb` / `tieba` / `zhihu`，
类型可填 `search` / `creator` / `detail`。

这类源默认**开着痛点扫描**，抓到的内容会进痛点雷达。

## 需要知道的两件事

**一个源要两轮才出内容。** 边车同时只能跑一个爬虫任务，而一次爬取要几分钟。
如果采集器站在那儿等，就会有一个数据库事务被挂住好几分钟。所以它不等：
这一轮发起任务就返回，下一轮再来收结果（发起时间记在 `Feed.cursor` 里）。
多个国内源会排队，一轮起一个。这对以小时计的源是划算的，对分钟级的不是。

**它会被平台风控。** 频率调高、关键词太宽、同一账号跑太多平台，都会导致登录态失效。
失效的表现是任务起来了但抓不到东西，边车日志里能看到。重新扫码即可。
用小号，别用主账号。
