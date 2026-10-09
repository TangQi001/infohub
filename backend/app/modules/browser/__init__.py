"""浏览器会话模块（M2，2026-10-10，docs/modules.md）。

替掉 social-auto-upload 管登录态的那一半：每个用户每个平台账号一份登录态（Playwright storage_state，
加密存进 social_accounts.session_enc），网页上扫码登录（服务器上的浏览器画面一帧帧推给网页，
网页上的点击、输入照着做到页面上），定期查登录还在不在。

跑在单独的 browser 容器里（compose 的 browser 服务：带 Chromium、Xvfb、patchright），
入口 `python -m app.modules.browser.worker`。和别的部分只通过数据库交互（ops_requests 队列、
social_accounts、create_tasks、article_posts），所以可以单独拆出去部署。

- runtime.py   开浏览器（patchright + 反检测脚本）
- sessions.py  登录态的读写（加密）、从老 sau cookie 目录导入
- platforms.py 每个平台：登录页、「登录好了没」、查登录
- login.py     网页扫码登录（远程画面）
- search.py    国内平台搜索页的适配器（小红书 / 抖音 / B 站 / 快手）
- collect.py   需求雷达里要开浏览器搜的源（xhs_search、social_search）
- worker.py    主循环：领 ops 队列里归它的动作、跑发布队列（app/modules/publish）、跑搜索源
"""
