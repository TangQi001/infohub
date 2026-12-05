package io.infohub.reader

import java.net.URI
import java.net.URISyntaxException
import java.util.Locale

/** 构建时给的默认服务器（app/build.gradle.kts 的 INFOHUB_SERVER_URL）；空串表示首次打开时让用户填。 */
internal val DEFAULT_SERVER_URL: String = BuildConfig.DEFAULT_SERVER_URL

internal data class Origin(val scheme: String, val host: String, val port: Int) {
    val address: String get() = "$scheme://$host:$port"

    companion object {
        fun from(url: String): Origin? = parseWebUri(url)?.toOrigin()
    }
}

internal data class ServerAddress(val url: String, val origin: Origin) {
    companion object {
        fun parse(input: String): ServerAddress? {
            val uri = parseWebUri(input.trim()) ?: return null
            val normalized = URI(
                uri.toOrigin().scheme + "://" + uri.rawAuthority +
                    uri.rawPath.ifEmpty { "/" } +
                    (uri.rawQuery?.let { "?$it" } ?: "") +
                    (uri.rawFragment?.let { "#$it" } ?: "")
            )
            return ServerAddress(normalized.toASCIIString(), uri.toOrigin())
        }
    }
}

private fun parseWebUri(value: String): URI? {
    val uri = try {
        URI(value)
    } catch (_: URISyntaxException) {
        return null
    }
    if (!uri.scheme.equals("https", ignoreCase = true) &&
        !uri.scheme.equals("http", ignoreCase = true)
    ) return null
    if (uri.host.isNullOrEmpty() || uri.rawUserInfo != null ||
        (uri.port != -1 && uri.port !in 1..65535)
    ) return null
    return uri
}

private fun URI.toOrigin(): Origin {
    val protocol = scheme.lowercase(Locale.ROOT)
    val effectivePort = if (port != -1) port else if (protocol == "https") 443 else 80
    return Origin(protocol, host.lowercase(Locale.ROOT), effectivePort)
}
