# Junli 生图接入

文档索引：https://img.junliai.org/llms.txt 。完整模型模块：https://img.junliai.org/docs.md 。

InfoHub 的 engine 镜像在构建时通过 `ops/engine/patch-runtime.py` 装入 `junli-images.mjs`，独立 beatreel 检出不需要改动。服务商仍在设置中心选择 junli；当前模型为 `gpt-image-2.5-sunburst`，地址 `https://img.junliai.org/v1`。密钥只使用 `env:JUNLI_INFOHUB_API_KEY` 引用，值保存在服务器已有的 beatreel 密钥文件中，权限 0600；不进仓库、前端和日志。修改密钥文件后需要重建 engine 容器以刷新环境变量。

每次调用通过带 Bearer 密钥的 `/models` 确认访问权限与能力；目录缓存五分钟。自动尺寸采用 720x1280、1280x720 或 1024x1024，并验证模型比例。API 服务端按实时档位检查分辨率与计费；不要把其他模型的尺寸表当作通用规则。接入验证时模型状态 operational、1K 每张 1 积分，实时价格以模型状态及账号价格保护规则为准。

图像使用 `POST /responses`，传 `background: true`、提示词、尺寸和 `response_format: url`。每个输出文件旁保存权限 0600 的 `.junli-task.json`，记录幂等标识和任务编号，不记录密钥或下载凭证。只有 completed 才取 output[0].result；failed/cancelled/incomplete/expired 明确报错。queued/in_progress 只轮询原任务；查询临时故障允许重试，提交不自动重试。提交结果未知时阻止再次扣费，需人工检查；已有编号可继续查询、下载。超时请求取消并保留任务编号。失败退款由接口服务执行，不把 HTTP 200 当作业务成功。

临时结果立即保存进任务资产目录，下载时保留完整查询参数；公开图片不带 API 密钥，只有本站受保护 content 路径才携带鉴权。旧任务不是自动重排的，修复后可在审核/视频队列里明确重做。

验证：8 项离线测试覆盖状态转换、恢复、不重复提交、失败识别、临时错误重试、尺寸验证、超时取消和下载鉴权边界；一张真实竖版图生成成功并经 ffprobe 确认 PNG，实测花费 1 积分。命令：`node --test ops/engine/junli-images.test.mjs`。
