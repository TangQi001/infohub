# InfoHub Android

InfoHub 的原生 Kotlin WebView 应用。包名 `io.infohub.reader`，版本 `1.1.0`，支持 Android 8.0 及以上，目标 API 36。

## 构建

在仓库根目录运行下面的命令。

```sh
./android/build.sh
```

脚本用 Docker 准备 JDK 17、Android SDK 36 和 Gradle，运行 release lint、签名并校验 APK。SDK 和 Gradle 缓存保存在 `/home/user/Project/Store/infohub/android-build-cache/`。如果直连下载失败，可以用下面的命令为构建容器启用指定代理。

```sh
./android/build.sh --proxy
```

校验通过的 APK 位于 `/home/user/Project/Store/infohub/apk/infohub-1.1.0.apk`。签名相关文件的路径如下。

- `/home/user/Project/Store/infohub/android-keystore/infohub-release.jks`
- `/home/user/Project/Store/infohub/android-keystore/keystore.properties`

## 服务器与登录

应用没有原生顶栏，网页占满整个屏幕。服务器地址在网页的「设置中心 → 我的偏好 → 手机 App」里修改；连接失败时的错误页上也有「设置」按钮。默认地址是 `https://infohub.203.0.113.10.sslip.io/`。重新打包时可在 [ServerAddress.kt](app/src/main/java/io/infohub/reader/ServerAddress.kt) 修改 `DEFAULT_SERVER_URL`。自己填写的 HTTP 地址适用于可信局域网，登录信息会明文传输。

首次使用公网地址时，先在原生对话框登录 nginx 的 HTTP Basic 认证（领域为 `owner Orca`），再在网页中登录 InfoHub。原生对话框里的「记住登录」使用 Android Keystore 加密保存当前服务器和领域的凭据。「设置中心 → 我的偏好 → 手机 App」里的「清除保存的登录」同时清除 Basic 凭据和网页登录会话，随后关闭应用。

同源网页留在应用内，外链和新窗口链接交给系统浏览器。日报 PDF 和工作台文件的「下载」使用系统下载。长按工作台的「观看成片」链接也可以下载视频。Android 10 及以上保存到公共「下载」目录，Android 8–9 保存到应用的外部下载目录，可通过系统下载完成通知打开。
