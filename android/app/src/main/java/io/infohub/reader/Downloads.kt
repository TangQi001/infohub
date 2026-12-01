package io.infohub.reader

import android.app.DownloadManager
import android.os.Build
import android.os.Environment
import android.webkit.CookieManager
import android.webkit.URLUtil
import androidx.core.net.toUri
import java.io.Closeable
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URI
import java.util.concurrent.Executors

internal class Downloads(private val activity: MainActivity) : Closeable {
    private val worker = Executors.newSingleThreadExecutor()
    private val reservedNames = mutableSetOf<String>()

    fun start(
        url: String,
        origin: Origin,
        userAgent: String?,
        disposition: String?,
        mime: String?,
        accounts: Map<String, BasicCredentials>,
        isCurrent: () -> Boolean
    ) {
        worker.execute {
            val target = try {
                resolve(url, origin, userAgent, accounts)
            } catch (_: IOException) {
                null
            } catch (_: IllegalArgumentException) {
                null
            }
            activity.runOnUiThread {
                if (!isCurrent()) return@runOnUiThread
                if (target == null) {
                    activity.toast(R.string.download_failed)
                } else if (Origin.from(target.url) != origin) {
                    activity.openExternal(target.url)
                } else {
                    enqueue(target, userAgent, target.disposition ?: disposition, mime ?: target.mime)
                }
            }
        }
    }

    // DownloadManager reuses custom headers during redirects. Resolve the server's
    // download URL and check its Basic realm before giving the system any session headers.
    private fun resolve(
        url: String,
        origin: Origin,
        userAgent: String?,
        accounts: Map<String, BasicCredentials>
    ): Target? {
        var current = url
        repeat(5) {
            if (Origin.from(current) != origin) return Target(current)
            val cookie = CookieManager.getInstance().getCookie(current)
            var headers = inspect(current, userAgent, cookie, null)
            val authorization = if (headers.status == HttpURLConnection.HTTP_UNAUTHORIZED) {
                headers.realms.firstNotNullOfOrNull { accounts[it] }?.authorizationHeader() ?: return null
            } else {
                null
            }
            if (authorization != null) headers = inspect(current, userAgent, cookie, authorization)

            if (headers.status in REDIRECT_CODES) {
                val location = headers.location ?: return null
                current = URI.create(current).resolve(location).toASCIIString()
            } else {
                // InfoHub serves some download routes as GET only.
                if (headers.status !in 200..299 && headers.status != HttpURLConnection.HTTP_BAD_METHOD &&
                    headers.status != HttpURLConnection.HTTP_NOT_IMPLEMENTED
                ) return null
                val metadataAvailable = headers.status in 200..299
                return Target(
                    current, cookie, authorization,
                    headers.disposition.takeIf { metadataAvailable },
                    headers.mime.takeIf { metadataAvailable }
                )
            }
        }
        return null
    }

    private fun inspect(url: String, agent: String?, cookie: String?, authorization: String?): Response {
        val connection = URI.create(url).toURL().openConnection() as HttpURLConnection
        try {
            connection.requestMethod = "HEAD"
            connection.instanceFollowRedirects = false
            connection.connectTimeout = 8_000
            connection.readTimeout = 8_000
            agent?.let { connection.setRequestProperty("User-Agent", it) }
            cookie?.let { connection.setRequestProperty("Cookie", it) }
            authorization?.let { connection.setRequestProperty("Authorization", it) }
            val status = connection.responseCode
            val realms = connection.headerFields.entries
                .filter { (name, _) -> name.equals("WWW-Authenticate", ignoreCase = true) }
                .flatMap { (_, values) -> values }
                .flatMap { value -> BASIC_REALM.findAll(value).map { it.groupValues[1] }.toList() }
            return Response(
                status, realms, connection.getHeaderField("Location"),
                connection.getHeaderField("Content-Disposition"),
                connection.contentType?.substringBefore(';')
            )
        } finally {
            connection.disconnect()
        }
    }

    @Suppress("DEPRECATION")
    private fun enqueue(target: Target, agent: String?, disposition: String?, mime: String?) {
        val proposed = URLUtil.guessFileName(target.url, disposition, mime)
            .replace(UNSAFE_FILE_CHARS, "_")
            .trim('.', ' ')
            .ifEmpty { "download" }
        val extension = proposed.substringAfterLast('.', "").take(16)
        val name = proposed.substringBeforeLast('.').take(64)
        val suffix = if (extension.isEmpty()) "" else ".$extension"

        try {
            val public = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q
            val directory = if (public) {
                Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS)
            } else {
                activity.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS)
            }
            var filename = name + suffix
            var copy = 2
            while (filename in reservedNames || directory?.resolve(filename)?.exists() == true) {
                filename = "$name-${copy++}$suffix"
            }
            val request = DownloadManager.Request(target.url.toUri())
                .setTitle(filename)
                .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
            if (public) {
                request.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, filename)
            } else {
                request.setDestinationInExternalFilesDir(activity, Environment.DIRECTORY_DOWNLOADS, filename)
            }
            mime?.let(request::setMimeType)
            agent?.let { request.addRequestHeader("User-Agent", it) }
            target.cookie?.let { request.addRequestHeader("Cookie", it) }
            target.authorization?.let { request.addRequestHeader("Authorization", it) }
            activity.getSystemService(DownloadManager::class.java).enqueue(request)
            reservedNames.add(filename)
            activity.toast(R.string.download_started)
        } catch (_: RuntimeException) {
            activity.toast(R.string.download_failed)
        }
    }

    override fun close() {
        worker.shutdownNow()
    }

    private class Target(
        val url: String,
        val cookie: String? = null,
        val authorization: String? = null,
        val disposition: String? = null,
        val mime: String? = null
    )

    private class Response(
        val status: Int,
        val realms: List<String>,
        val location: String?,
        val disposition: String?,
        val mime: String?
    )

    private companion object {
        val REDIRECT_CODES = setOf(301, 302, 303, 307, 308)
        val BASIC_REALM = Regex("""(?:^|,)\s*Basic\s+realm\s*=\s*"([^"]*)"""", RegexOption.IGNORE_CASE)
        val UNSAFE_FILE_CHARS = Regex("""[/\\\p{Cntrl}]""")
    }
}
