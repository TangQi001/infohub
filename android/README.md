# InfoHub Android

InfoHub 的原生 Kotlin WebView 应用。包名 `io.infohub.reader`，版本 `1.1.0`，支持 Android 8.0 及以上，目标 API 36。

## 构建

在仓库根目录运行下面的命令。

```sh
INFOHUB_SERVER_URL=https://infohub.example.com/ ./android/build.sh
```

脚本用 Docker 准备 JDK 17、Android SDK 36 和 Gradle，运行 release lint、签名并校验 APK。所有产物都放在资产目录 `$INFOHUB_STORE`（默认仓库里的 `./store`，和 `docker-compose.yml` 一致）：

| 路径 | 内容 |
| --- | --- |
| `$INFOHUB_STORE/android-build-cache/` | SDK 和 Gradle 缓存 |
| `$INFOHUB_STORE/android-keystore/infohub-release.jks` | 签名密钥（第一次构建时自动生成，务必备份） |
| `$INFOHUB_STORE/android-keystore/keystore.properties` | 签名密码 |
| `$INFOHUB_STORE/apk/infohub-1.1.0.apk`、`latest.json` | 校验通过的 APK 和自动更新清单 |

如果直连下载失败，可以为构建容器启用代理：`./android/build.sh --proxy` 使用宿主机的 `7890` 端口，或者设 `INFOHUB_BUILD_PROXY=http://host.docker.internal:端口`。

不用脚本、直接跑 Gradle 时，签名文件默认找 `android/keystore.properties`（旁边放 `infohub-release.jks`），也可以用环境变量 `INFOHUB_SIGNING_PROPERTIES` 指定。这两个文件都被 `.gitignore` 排除。

## 默认服务器地址

App 内置的默认地址在构建时决定，按下面的顺序取第一个非空值：

1. Gradle 属性 `-PINFOHUB_SERVER_URL=...`；
2. 环境变量 `INFOHUB_SERVER_URL`（`build.sh` 会传进构建容器）；
3. `android/local.properties` 里的 `infohub.serverUrl=https://...`（这个文件不进仓库，适合放自己的地址）。

都没有时默认地址为空：第一次打开 App 会弹出「服务器设置」，填好地址才开始加载，取消则退出。

## 服务器与登录

应用没有原生顶栏，网页占满整个屏幕。服务器地址在网页的「设置中心 → 我的偏好 → 手机 App」里修改；连接失败时的错误页上也有「设置」按钮。自己填写的 HTTP 地址适用于可信局域网，登录信息会明文传输。

如果服务器前面还有一层 HTTP Basic 认证（例如 nginx），App 会先弹出原生登录对话框，再在网页中登录 InfoHub。对话框里的「记住登录」使用 Android Keystore 加密保存当前服务器和领域的凭据。「设置中心 → 我的偏好 → 手机 App」里的「清除保存的登录」同时清除 Basic 凭据和网页登录会话，随后关闭应用。

同源网页留在应用内，外链和新窗口链接交给系统浏览器。日报 PDF 和工作台文件的「下载」使用系统下载。长按工作台的「观看成片」链接也可以下载视频。Android 10 及以上保存到公共「下载」目录，Android 8–9 保存到应用的外部下载目录，可通过系统下载完成通知打开。

## 自动更新

`build.sh` 把 APK 和 `latest.json` 写到 `$INFOHUB_STORE/apk/`，API 容器只读挂载这个目录（`/api/app/android/latest`），手机打开时检查并提示安装新版本。更新说明取自 `android/release-notes.txt`。
