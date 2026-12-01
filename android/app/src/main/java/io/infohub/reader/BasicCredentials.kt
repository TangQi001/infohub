package io.infohub.reader

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import androidx.core.content.edit
import java.security.KeyStore
import java.security.MessageDigest
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import org.json.JSONArray

internal data class AuthScope(val origin: Origin, val realm: String) {
    val binding: ByteArray get() = "${origin.address}\n$realm".toByteArray(Charsets.UTF_8)
}

internal class BasicCredentials(val username: String, val password: String) {
    fun authorizationHeader(): String {
        val bytes = "$username:$password".toByteArray(Charsets.UTF_8)
        return "Basic " + Base64.encodeToString(bytes, Base64.NO_WRAP)
    }
}

internal class CredentialStore(context: Context) {
    private val preferences = context.getSharedPreferences("http-auth", Context.MODE_PRIVATE)

    fun read(scope: AuthScope): BasicCredentials? {
        val stored = preferences.getString(preferenceKey(scope), null) ?: return null
        return try {
            val data = Base64.decode(stored, Base64.NO_WRAP)
            require(data.size > IV_BYTES)
            val cipher = Cipher.getInstance(TRANSFORMATION)
            val iv = data.copyOfRange(0, IV_BYTES)
            val key = encryptionKey(create = false) ?: error("Missing encryption key")
            cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(128, iv))
            cipher.updateAAD(scope.binding)
            val plaintext = cipher.doFinal(data, IV_BYTES, data.size - IV_BYTES)
            val account = JSONArray(plaintext.toString(Charsets.UTF_8))
            BasicCredentials(account.getString(0), account.getString(1))
        } catch (_: Exception) {
            remove(scope)
            null
        }
    }

    fun save(scope: AuthScope, credentials: BasicCredentials): Boolean = try {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, checkNotNull(encryptionKey(create = true)))
        check(cipher.iv.size == IV_BYTES)
        cipher.updateAAD(scope.binding)
        val plaintext = JSONArray().put(credentials.username).put(credentials.password)
            .toString().toByteArray(Charsets.UTF_8)
        val stored = Base64.encodeToString(cipher.iv + cipher.doFinal(plaintext), Base64.NO_WRAP)
        preferences.edit { putString(preferenceKey(scope), stored) }
        true
    } catch (_: Exception) {
        false
    }

    fun remove(scope: AuthScope) {
        preferences.edit { remove(preferenceKey(scope)) }
    }

    @android.annotation.SuppressLint("UseKtx") // The caller needs the synchronous write result.
    fun clear(): Boolean = preferences.edit().clear().commit()

    private fun preferenceKey(scope: AuthScope): String = Base64.encodeToString(
        MessageDigest.getInstance("SHA-256").digest(scope.binding),
        Base64.NO_WRAP or Base64.URL_SAFE
    )

    private fun encryptionKey(create: Boolean): SecretKey? {
        val keystore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val existing = keystore.getKey(KEY_ALIAS, null) as? SecretKey
        if (existing != null || !create) return existing

        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").apply {
            init(
                KeyGenParameterSpec.Builder(
                    KEY_ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
                )
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setKeySize(256)
                    .build()
            )
        }.generateKey()
    }

    private companion object {
        const val KEY_ALIAS = "io.infohub.reader.http-auth"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_BYTES = 12
    }
}
