"""发布模块（M7，2026-10-10，docs/modules.md）。

替掉 tuoken 的分发器和 social-auto-upload 的上传器：稿件台上「通过 + 排进发布队列」的内容
（create_tasks.review_status=approved、publish_status=queued），按发布目标逐个平台发出去，结果写回 publish_results。

- queue.py      发布队列：开关、时间窗、同号间隔、每日上限、过期保护、选号（只用内容主人的号）、写结果
- video/        视频上传器：抖音、快手、小红书（浏览器）、B站（biliup）
- articles/     图文发布：知乎、CSDN（带 cookie 调编辑器接口）

跑在 browser 容器里（要浏览器和登录态），由 app.modules.browser.worker 驱动。
"""
