package io.infohub.reader

import android.app.AlertDialog
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.os.Build
import android.provider.Settings
import android.webkit.CookieManager
import android.widget.Toast
import androidx.core.content.edit
import androidx.core.content.pm.PackageInfoCompat
import androidx.core.net.toUri
import org.json.JSONObject
import java.io.Closeable
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.HttpURLConnection
import java.net.URI
import java.security.MessageDigest
import java.util.concurrent.Executors
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.atomic.AtomicBoolean

/**
 * 自动更新：回到前台时（相隔 6 小时）问服务器有没有新版本，有就在后台下载、校验，
 * 然后交给系统的 PackageInstaller 覆盖安装。
 *
 * Android 不允许普通应用完全静默地安装自己，所以有两道系统关口：
 *  1. 第一次要在系统设置里允许「InfoHub」安装应用（引导对话框会带你过去，只需一次）；
 *  2. 系统可能弹「更新此应用？」确认。Android 12+ 上，安装来源是本应用自己时系统常会直接跳过确认。
 * 下载走和网页一致的登录态（Cookie + HTTP Basic），清单里的 SHA-256、包名、版本号都要对得上才安装；
 * 系统还会再核对签名，签名不同的包装不上。
 */
internal class AppUpdater(private val activity: MainActivity) : Closeable {
    private val worker = Executors.newSingleThreadExecutor()
    private val state = activity.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    private val running = AtomicBoolean(false)
    private var awaitingPermission = false // 只在主线程读写

    /** 主线程：回到前台。刚从「允许安装应用」设置页回来时马上继续，否则按间隔节流。 */
    fun onResume(origin: Origin, accounts: Map<String, BasicCredentials>) {
        if (awaitingPermission && activity.packageManager.canRequestPackageInstalls()) {
            awaitingPermission = false
            check(origin, accounts, manual = false)
            return
        }
        val now = System.currentTimeMillis()
        if (now - state.getLong(LAST_OK, 0) < CHECK_INTERVAL_MS || now - state.getLong(LAST_TRY, 0) < RETRY_INTERVAL_MS) return
        check(origin, accounts, manual = false)
    }

    /** 主线程。manual = 用户在设置里点了「检查更新」：每种结果都要有提示。 */
    fun check(origin: Origin, accounts: Map<String, BasicCredentials>, manual: Boolean) {
        if (!running.compareAndSet(false, true)) {
            if (manual) toast(activity.getString(R.string.update_checking))
            return
        }
        state.edit { putLong(LAST_TRY, System.currentTimeMillis()) }
        if (manual) toast(activity.getString(R.string.update_checking))
        try {
            worker.execute {
                try {
                    stage(origin, accounts, manual)
                } catch (_: Exception) {
                    // 网络、JSON、PackageManager 的任何失败：自动检查时静默，手动检查时提示。
                    if (manual) failed()
                } finally {
                    running.set(false)
                }
            }
        } catch (_: RejectedExecutionException) {
            running.set(false)
        }
    }

    // ---- 工作线程：查询、下载、校验 -------------------------------------------------

    private fun stage(origin: Origin, accounts: Map<String, BasicCredentials>, manual: Boolean) {
        val release = JSONObject(readText(origin, LATEST_PATH, accounts) ?: return run { if (manual) failed() })
        val code = release.getLong("version_code")
        val name = release.getString("version_name")
        val size = release.getLong("size")
        val sha = release.getString("sha256").lowercase()
        val installed = activity.packageManager.getPackageInfo(activity.packageName, 0)
        val dir = File(activity.cacheDir, "updates").apply { mkdirs() }
        val now = System.currentTimeMillis()

        if (code <= PackageInfoCompat.getLongVersionCode(installed)) {
            state.edit { putLong(LAST_OK, now) }
            clean(dir, keep = null)
            if (manual) toast(activity.getString(R.string.update_latest, installed.versionName ?: ""))
            return
        }
        if (size !in 1..MAX_APK_BYTES || !SHA_256.matches(sha)) return run { if (manual) failed() }

        val apk = File(dir, "infohub-$code.apk")
        clean(dir, keep = apk)
        if (!(apk.isFile && apk.length() == size && digestOf(apk) == sha) && !download(origin, accounts, size, sha, apk)) {
            if (manual) failed()
            return
        }
        // 必须真的是本应用的这个版本，别的包一律丢弃。
        val archive = activity.packageManager.getPackageArchiveInfo(apk.path, 0)
        if (archive == null || archive.packageName != activity.packageName || PackageInfoCompat.getLongVersionCode(archive) != code) {
            apk.delete()
            if (manual) failed()
            return
        }
        state.edit { putLong(LAST_OK, now) }
        activity.runOnUiThread { offerInstall(apk, name) }
    }

    private fun download(origin: Origin, accounts: Map<String, BasicCredentials>, size: Long, sha: String, target: File): Boolean {
        val part = File(target.parentFile, target.name + ".part")
        val connection = open(origin, DOWNLOAD_PATH, accounts) ?: return false
        try {
            val digest = MessageDigest.getInstance("SHA-256")
            val copied = connection.inputStream.use { input ->
                part.outputStream().use { output -> copyLimited(input, output, digest, size) }
            }
            if (copied != size || digest.digest().toHex() != sha) {
                part.delete()
                return false
            }
            target.delete()
            return part.renameTo(target)
        } catch (e: IOException) {
            part.delete()
            throw e
        } finally {
            connection.disconnect()
        }
    }

    /** 最多读 limit 字节：服务器多给的内容直接截断并让校验失败，不会写满存储。 */
    private fun copyLimited(input: InputStream, output: OutputStream, digest: MessageDigest, limit: Long): Long {
        val buffer = ByteArray(64 * 1024)
        var total = 0L
        while (total <= limit) {
            val read = input.read(buffer)
            if (read < 0) break
            total += read
            if (total > limit) break
            digest.update(buffer, 0, read)
            output.write(buffer, 0, read)
        }
        return total
    }

    private fun readText(origin: Origin, path: String, accounts: Map<String, BasicCredentials>): String? {
        val connection = open(origin, path, accounts) ?: return null
        try {
            return connection.inputStream.use { input ->
                val out = java.io.ByteArrayOutputStream()
                val buffer = ByteArray(4096)
                while (out.size() <= MAX_JSON_BYTES) {
                    val read = input.read(buffer)
                    if (read < 0) break
                    out.write(buffer, 0, read)
                }
                if (out.size() > MAX_JSON_BYTES) null else out.toString(Charsets.UTF_8.name())
            }
        } finally {
            connection.disconnect()
        }
    }

    /** GET；带网页登录的 Cookie，遇到 HTTP Basic 质询再用对应领域已记住的登录重试一次。不跟随重定向，免得把登录态带到别处。 */
    private fun open(origin: Origin, path: String, accounts: Map<String, BasicCredentials>): HttpURLConnection? {
        val url = origin.address + path
        var authorization: String? = null
        repeat(2) {
            val connection = URI.create(url).toURL().openConnection() as HttpURLConnection
            connection.instanceFollowRedirects = false
            connection.connectTimeout = 10_000
            connection.readTimeout = 30_000
            connection.setRequestProperty("User-Agent", "InfoHubAndroid")
            CookieManager.getInstance().getCookie(url)?.let { connection.setRequestProperty("Cookie", it) }
            authorization?.let { connection.setRequestProperty("Authorization", it) }
            val status = connection.responseCode
            if (status == HttpURLConnection.HTTP_OK) return connection
            val realms = connection.headerFields.entries
                .filter { (name, _) -> name.equals("WWW-Authenticate", ignoreCase = true) }
                .flatMap { (_, values) -> values }
                .flatMap { value -> BASIC_REALM.findAll(value).map { it.groupValues[1] }.toList() }
            connection.disconnect()
            if (status != HttpURLConnection.HTTP_UNAUTHORIZED || authorization != null) return null
            authorization = realms.firstNotNullOfOrNull { accounts[it] }?.authorizationHeader() ?: return null
        }
        return null
    }

    private fun clean(dir: File, keep: File?) {
        dir.listFiles()?.filter { it != keep && it.name.startsWith("infohub-") }?.forEach { it.delete() }
    }

    private fun digestOf(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buffer = ByteArray(64 * 1024)
            while (true) {
                val read = input.read(buffer)
                if (read < 0) break
                digest.update(buffer, 0, read)
            }
        }
        return digest.digest().toHex()
    }

    private fun ByteArray.toHex() = joinToString("") { "%02x".format(it) }

    // ---- 主线程：权限引导，安装 -------------------------------------------------------

    private fun offerInstall(apk: File, name: String) {
        if (activity.isFinishing || activity.isDestroyed) return
        if (!activity.packageManager.canRequestPackageInstalls()) {
            awaitingPermission = true
            AlertDialog.Builder(activity)
                .setTitle(R.string.update_permission_title)
                .setMessage(activity.getString(R.string.update_permission_message, name))
                .setNegativeButton(R.string.cancel) { _, _ -> awaitingPermission = false }
                .setPositiveButton(R.string.update_open_settings) { _, _ ->
                    try {
                        activity.startActivity(
                            Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, "package:${activity.packageName}".toUri())
                        )
                    } catch (_: RuntimeException) {
                        awaitingPermission = false
                        failed()
                    }
                }
                .show()
            return
        }
        toast(activity.getString(R.string.update_installing, name))
        try {
            worker.execute { install(apk) }
        } catch (_: RejectedExecutionException) {
            // 应用正在关闭，下次启动再装。
        }
    }

    private fun install(apk: File) {
        try {
            val installer = activity.packageManager.packageInstaller
            // 以前没装完被丢下的会话先清掉，免得越攒越多。
            installer.mySessions.forEach { installer.abandonSession(it.sessionId) }
            val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
                setAppPackageName(activity.packageName)
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                    setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
                }
            }
            val id = installer.createSession(params)
            installer.openSession(id).use { session ->
                apk.inputStream().use { input ->
                    session.openWrite("infohub.apk", 0, apk.length()).use { output ->
                        input.copyTo(output)
                        session.fsync(output)
                    }
                }
                val result = Intent(activity, UpdateResultReceiver::class.java).setPackage(activity.packageName)
                val pending = PendingIntent.getBroadcast(
                    activity, id, result, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE
                )
                session.commit(pending.intentSender)
            }
        } catch (_: IOException) {
            failed()
        } catch (_: RuntimeException) {
            failed()
        }
    }

    private fun failed() = toast(activity.getString(R.string.update_failed))

    private fun toast(text: String) = activity.runOnUiThread { Toast.makeText(activity, text, Toast.LENGTH_SHORT).show() }

    override fun close() {
        worker.shutdownNow()
    }

    internal companion object {
        const val PREFS = "updater"
        const val LAST_OK = "last_ok"
        const val LAST_TRY = "last_try"
        const val LATEST_PATH = "/api/app/android/latest"
        const val DOWNLOAD_PATH = "/api/app/android/download"
        const val CHECK_INTERVAL_MS = 6L * 60 * 60 * 1000
        const val RETRY_INTERVAL_MS = 10L * 60 * 1000
        const val MAX_APK_BYTES = 150L * 1024 * 1024
        const val MAX_JSON_BYTES = 64 * 1024
        val SHA_256 = Regex("^[0-9a-f]{64}$")
        val BASIC_REALM = Regex("""(?:^|,)\s*Basic\s+realm\s*=\s*"([^"]*)"""", RegexOption.IGNORE_CASE)
    }
}
