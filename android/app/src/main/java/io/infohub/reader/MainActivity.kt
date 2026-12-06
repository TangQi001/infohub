package io.infohub.reader

import android.annotation.SuppressLint
import android.app.AlertDialog
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.res.Configuration
import android.graphics.Color
import android.graphics.Typeface
import android.net.Uri
import android.net.http.SslError
import android.os.Build
import android.os.Bundle
import android.os.Process
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.webkit.ConsoleMessage
import android.webkit.CookieManager
import android.webkit.HttpAuthHandler
import android.webkit.ServiceWorkerClient
import android.webkit.ServiceWorkerController
import android.webkit.SslErrorHandler
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.webkit.WebViewDatabase
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.edit
import androidx.core.net.toUri
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import java.io.ByteArrayInputStream

class MainActivity : ComponentActivity() {
    private val preferences by lazy { getSharedPreferences("infohub", MODE_PRIVATE) }
    private val savedCredentials by lazy { CredentialStore(this) }
    private lateinit var server: ServerAddress
    /** 还没有服务器地址（没存过、构建里也没给默认值）：先让用户填，填之前什么都不加载。 */
    private var needsServer = false
    private lateinit var root: LinearLayout
    private lateinit var content: FrameLayout
    private lateinit var web: WebView
    private lateinit var downloads: Downloads
    private lateinit var updater: AppUpdater
    private lateinit var errorPanel: LinearLayout
    private lateinit var errorMessage: TextView
    private var loadingUrl: String? = null
    private var failedUrl: String? = null
    private var authDialog: AlertDialog? = null
    private val popups = mutableSetOf<WebView>()
    private var pendingFiles: ValueCallback<Array<Uri>>? = null
    private var clearingLogin = false

    private val filePicker = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        val callback = pendingFiles
        pendingFiles = null
        if (it.resultCode != RESULT_OK) {
            callback?.onReceiveValue(null)
            return@registerForActivityResult
        }
        val data = it.data
        val uris = data?.clipData?.let { clip ->
            List(clip.itemCount) { index -> clip.getItemAt(index).uri }
        } ?: listOfNotNull(data?.data)
        callback?.onReceiveValue(
            uris.filterNotNull().filter { uri -> uri.scheme == "content" }
                .toTypedArray().takeIf { selection -> selection.isNotEmpty() }
        )
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        server = ServerAddress.parse(preferences.getString("server_url", null).orEmpty())
            ?: ServerAddress.parse(DEFAULT_SERVER_URL)
            ?: checkNotNull(ServerAddress.parse(PLACEHOLDER_URL)).also { needsServer = true }
        allowedOrigin = server.origin
        downloads = Downloads(this)
        updater = AppUpdater(this)
        CookieManager.getInstance().setAcceptCookie(true)
        setContentView(createLayout())
        createWebView()
        configureServiceWorkers()

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (web.canGoBack()) {
                    hideError()
                    web.goBack()
                } else {
                    finish()
                }
            }
        })

        val state = savedInstanceState?.getBundle("web")
        val restored = savedInstanceState?.getString("server") == server.url &&
            state != null && web.restoreState(state) != null
        val previousFailure = savedInstanceState?.getString("failed")
        if (restored && previousFailure != null) {
            showError(previousFailure, savedInstanceState.getInt("error", R.string.check_network))
        } else if (!restored) {
            if (needsServer) showServerSettings() else load(server.url)
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putString("server", server.url)
        outState.putBundle("web", Bundle().also { web.saveState(it) })
        outState.putString("failed", failedUrl)
        outState.putInt("error", errorDescription)
        super.onSaveInstanceState(outState)
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        updateTextZoom()
        ViewCompat.requestApplyInsets(root)
    }

    override fun onResume() {
        super.onResume()
        if (!clearingLogin && !needsServer) updater.onResume(server.origin, updateAccounts())
    }

    /** 当前服务器领域下已输入的 HTTP Basic 登录，给更新下载用（和网页下载同一套）。 */
    private fun updateAccounts() = sessionCredentials.filterKeys { it.origin == server.origin }.mapKeys { it.key.realm }

    override fun onStop() {
        CookieManager.getInstance().flush()
        super.onStop()
    }

    override fun onDestroy() {
        authDialog?.dismiss()
        pendingFiles?.onReceiveValue(null)
        pendingFiles = null
        downloads.close()
        updater.close()
        popups.toList().forEach(::destroyPopup)
        (web.parent as? FrameLayout)?.removeView(web)
        web.destroy()
        super.onDestroy()
    }

    private fun createLayout(): LinearLayout {
        root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundResource(R.color.native_surface)
        }
        content = FrameLayout(this)
        root.addView(content, LinearLayout.LayoutParams(-1, 0, 1f))

        errorMessage = TextView(this).apply {
            gravity = Gravity.CENTER
            textSize = 16f
            setPadding(0, dp(12), 0, dp(16))
        }
        errorPanel = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(dp(24), dp(8), dp(24), dp(8))
            setBackgroundResource(R.color.native_surface)
            visibility = View.GONE
            addView(TextView(context).apply {
                setText(R.string.page_failed)
                textSize = 22f
                gravity = Gravity.CENTER
                setTypeface(typeface, Typeface.BOLD)
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) isAccessibilityHeading = true
            })
            addView(errorMessage)
            addView(Button(context).apply {
                setText(R.string.retry)
                setOnClickListener { load(failedUrl ?: server.url) }
            })
            addView(Button(context).apply {
                setText(R.string.settings)
                setOnClickListener { showServerSettings() }
            })
        }
        ViewCompat.setAccessibilityPaneTitle(errorPanel, getString(R.string.page_failed))
        content.addView(errorPanel, FrameLayout.LayoutParams(-1, -1))
        ViewCompat.setOnApplyWindowInsetsListener(root) { view, insets ->
            val safe = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout() or
                    WindowInsetsCompat.Type.ime()
            )
            view.setPadding(safe.left, safe.top, safe.right, safe.bottom)
            WindowInsetsCompat.CONSUMED
        }
        return root
    }

    private fun showServerSettings() {
        val fields = dialogFields()
        val address = EditText(this).apply {
            setSingleLine()
            hint = getString(R.string.server_url)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            if (!needsServer) setText(server.url)
            setSelectAllOnFocus(true)
        }
        if (needsServer) fields.addView(TextView(this).apply { setText(R.string.first_run_hint) })
        fields.addView(address)
        fields.addView(TextView(this).apply { setText(R.string.http_warning) })
        val firstRun = needsServer
        val dialog = AlertDialog.Builder(this)
            .setTitle(R.string.settings)
            .setView(fields)
            // 第一次打开、还没有地址：不能取消，只能填好或者退出。
            .setNegativeButton(if (firstRun) R.string.exit else R.string.cancel) { _, _ -> if (firstRun) finish() }
            .setPositiveButton(R.string.save, null)
            .setCancelable(!firstRun)
            .create()
        dialog.setOnShowListener {
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                val updated = ServerAddress.parse(address.text.toString())
                if (updated == null) {
                    address.error = getString(R.string.invalid_server)
                    return@setOnClickListener
                }
                dialog.dismiss()
                if (updated == server && !needsServer) return@setOnClickListener
                needsServer = false
                authDialog?.dismiss()
                server = updated
                allowedOrigin = updated.origin
                preferences.edit { putString("server_url", updated.url) }
                popups.toList().forEach(::destroyPopup)
                content.removeView(web)
                web.destroy()
                createWebView()
                load(updated.url)
            }
        }
        dialog.show()
    }

    private fun confirmClearLogin() {
        AlertDialog.Builder(this)
            .setTitle(R.string.clear_login)
            .setMessage(R.string.clear_login_message)
            .setNegativeButton(R.string.cancel, null)
            .setPositiveButton(R.string.clear) { _, _ ->
                if (!savedCredentials.clear()) {
                    toast(R.string.clear_login_failed)
                    return@setPositiveButton
                }
                clearingLogin = true
                authDialog?.dismiss()
                web.stopLoading()
                sessionCredentials.clear()
                WebViewDatabase.getInstance(this).clearHttpAuthUsernamePassword()
                CookieManager.getInstance().removeAllCookies {
                    CookieManager.getInstance().flush()
                    finishAndRemoveTask()
                    // Chromium keeps a separate HTTP-auth cache for the life of this process.
                    Process.killProcess(Process.myPid())
                }
            }
            .show()
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun createWebView() {
        val origin = server.origin
        loadingUrl = null
        web = WebView(this).apply {
            setBackgroundResource(R.color.native_surface)
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                allowFileAccess = false
                allowContentAccess = false
                mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
                setSupportMultipleWindows(true)
                // 网页靠这个标识知道自己在 App 里：显示「手机 App」设置、上报主题底色。
                userAgentString = "$userAgentString InfoHubAndroid/${BuildConfig.VERSION_NAME}"
            }
            CookieManager.getInstance().setAcceptThirdPartyCookies(this, false)
            webViewClient = ReaderClient(origin)
            webChromeClient = ReaderChromeClient()
            setDownloadListener { url, userAgent, disposition, mime, _ ->
                startDownload(url, userAgent, disposition, mime)
            }
            setOnLongClickListener {
                val hit = hitTestResult
                val url = hit.extra
                if (hit.type != WebView.HitTestResult.SRC_ANCHOR_TYPE || url == null ||
                    Origin.from(url) != origin || !VIDEO_PATH.containsMatchIn(url.toUri().path.orEmpty())
                ) return@setOnLongClickListener false

                AlertDialog.Builder(this@MainActivity)
                    .setTitle(R.string.download_video)
                    .setNegativeButton(R.string.cancel, null)
                    .setPositiveButton(R.string.download) { _, _ ->
                        startDownload(url, settings.userAgentString, null, "video/mp4")
                    }
                    .show()
                true
            }
        }
        content.addView(web, 0, FrameLayout.LayoutParams(-1, -1))
        updateTextZoom()
    }

    private fun updateTextZoom() {
        web.settings.textZoom = (resources.configuration.fontScale * 100).toInt().coerceIn(85, 140)
    }

    private fun configureServiceWorkers() {
        val controller = ServiceWorkerController.getInstance()
        controller.serviceWorkerWebSettings.apply {
            allowFileAccess = false
            allowContentAccess = false
        }
        controller.setServiceWorkerClient(object : ServiceWorkerClient() {
            override fun shouldInterceptRequest(request: WebResourceRequest): WebResourceResponse? =
                if (blocksHttp(request.url, allowedOrigin)) blockedResponse() else null
        })
    }

    private fun load(url: String) {
        hideError()
        loadingUrl = url.takeIf { Origin.from(it) == server.origin } ?: server.url
        web.loadUrl(checkNotNull(loadingUrl))
    }

    private var errorDescription = R.string.check_network

    private fun showError(url: String, description: Int) {
        failedUrl = url
        errorDescription = description
        errorMessage.setText(description)
        web.visibility = View.INVISIBLE
        errorPanel.visibility = View.VISIBLE
    }

    private fun hideError() {
        failedUrl = null
        errorPanel.visibility = View.GONE
        web.visibility = View.VISIBLE
    }

    private inner class ReaderClient(private val origin: Origin) : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            val url = request.url.toString()
            if (!request.isForMainFrame) return blocksHttp(request.url, origin)
            if (request.url.scheme == APP_SCHEME) {
                if (request.hasGesture()) when (request.url.host) {
                    "server-settings" -> showServerSettings()
                    "clear-login" -> confirmClearLogin()
                    "check-update" -> updater.check(server.origin, updateAccounts(), manual = true)
                }
                return true
            }
            if (Origin.from(url) != origin) {
                openExternal(url)
                return true
            }
            return false
        }

        override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
            val target = Origin.from(request.url.toString())
            // The manifest permits a user-selected HTTP server. The WebView limits cleartext to that origin.
            if (blocksHttp(request.url, origin) ||
                (target != null && target.host == origin.host && target != origin) ||
                (request.isForMainFrame && target != origin)
            ) return blockedResponse()
            return null
        }

        override fun onPageStarted(view: WebView, url: String, favicon: android.graphics.Bitmap?) {
            if (view !== web || clearingLogin) return
            if (Origin.from(url) != origin) {
                view.stopLoading()
                openExternal(url)
                return
            }
            loadingUrl = url
            hideError()
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (view !== web || clearingLogin || !request.isForMainFrame) return
            val url = request.url.toString()
            if (Origin.from(url) != origin) return
            val description = if (error.errorCode == ERROR_FAILED_SSL_HANDSHAKE || errorDescription == R.string.tls_failed &&
                failedUrl == url
            ) R.string.tls_failed else R.string.check_network
            showError(url, description)
        }

        override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) {
            handler.cancel()
            if (view === web && !clearingLogin && loadingUrl?.substringBefore('#') == error.url.substringBefore('#')) {
                showError(error.url, R.string.tls_failed)
            }
        }

        override fun onReceivedHttpAuthRequest(view: WebView, handler: HttpAuthHandler, host: String, realm: String) {
            if (view !== web || clearingLogin || !host.trim('[', ']').equals(origin.host.trim('[', ']'), ignoreCase = true)) {
                handler.cancel()
                return
            }
            handleHttpAuth(handler, AuthScope(origin, realm))
        }
    }

    private fun handleHttpAuth(handler: HttpAuthHandler, scope: AuthScope) {
        val firstAttempt = handler.useHttpAuthUsernamePassword()
        if (!firstAttempt) {
            sessionCredentials.remove(scope)
            savedCredentials.remove(scope)
        } else {
            val cached = sessionCredentials[scope] ?: savedCredentials.read(scope)
            if (cached != null) {
                sessionCredentials[scope] = cached
                handler.proceed(cached.username, cached.password)
                return
            }
        }
        if (authDialog != null) {
            handler.cancel()
            return
        }
        val fields = dialogFields().apply {
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
        }
        val username = EditText(this).apply {
            setSingleLine()
            hint = getString(R.string.username)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
        }
        val password = EditText(this).apply {
            setSingleLine()
            hint = getString(R.string.password)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
        }
        val remember = CheckBox(this).apply { setText(R.string.remember) }
        fields.addView(username)
        fields.addView(password)
        fields.addView(remember)
        val dialog = AlertDialog.Builder(this)
            .setTitle(R.string.auth_title)
            .setMessage(
                if (firstAttempt) getString(R.string.auth_prompt, scope.origin.host, scope.realm)
                else getString(R.string.auth_failed)
            )
            .setView(fields)
            .setNegativeButton(R.string.cancel) { _, _ ->
                showError(loadingUrl ?: server.url, R.string.auth_cancelled)
            }
            .setPositiveButton(R.string.sign_in, null)
            .create()
        var submitted = false
        dialog.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        dialog.setOnDismissListener {
            if (authDialog === dialog) authDialog = null
            if (!submitted) handler.cancel()
        }
        dialog.setOnCancelListener {
            showError(loadingUrl ?: server.url, R.string.auth_cancelled)
        }
        dialog.setOnShowListener {
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                val account = username.text.toString()
                if (account.isBlank() || ':' in account) {
                    username.error = getString(R.string.invalid_username)
                    return@setOnClickListener
                }
                val credentials = BasicCredentials(account, password.text.toString())
                sessionCredentials[scope] = credentials
                if (remember.isChecked && !savedCredentials.save(scope, credentials)) {
                    toast(R.string.auth_store_failed)
                }
                submitted = true
                authDialog = null
                dialog.dismiss()
                handler.proceed(credentials.username, credentials.password)
            }
        }
        authDialog = dialog
        dialog.show()
    }

    private inner class ReaderChromeClient : WebChromeClient() {
        override fun onConsoleMessage(message: ConsoleMessage): Boolean {
            val text = message.message()
            if (!text.startsWith(CHROME_PREFIX)) return false
            applyChrome(text.removePrefix(CHROME_PREFIX))
            return true
        }

        override fun onCreateWindow(view: WebView, isDialog: Boolean, isUserGesture: Boolean, resultMsg: android.os.Message): Boolean {
            if (view !== web || !isUserGesture || clearingLogin) return false
            val popup = WebView(this@MainActivity).apply {
                visibility = View.INVISIBLE
                settings.allowFileAccess = false
                settings.allowContentAccess = false
                webViewClient = object : WebViewClient() {
                    override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                        if (request.isForMainFrame) dispatchPopup(view, request.url.toString())
                        return true
                    }

                    override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse =
                        blockedResponse()

                    override fun onPageStarted(view: WebView, url: String, favicon: android.graphics.Bitmap?) {
                        if (url != "about:blank") dispatchPopup(view, url)
                    }
                }
            }
            popups.add(popup)
            content.addView(popup, 0, FrameLayout.LayoutParams(1, 1))
            (resultMsg.obj as WebView.WebViewTransport).webView = popup
            resultMsg.sendToTarget()
            root.postDelayed({ destroyPopup(popup) }, 10_000)
            return true
        }

        override fun onShowFileChooser(
            webView: WebView,
            filePathCallback: ValueCallback<Array<Uri>>,
            fileChooserParams: FileChooserParams
        ): Boolean {
            if (webView !== web || clearingLogin) {
                filePathCallback.onReceiveValue(null)
                return true
            }
            pendingFiles?.onReceiveValue(null)
            pendingFiles = filePathCallback
            try {
                filePicker.launch(fileChooserParams.createIntent())
            } catch (_: ActivityNotFoundException) {
                pendingFiles = null
                filePathCallback.onReceiveValue(null)
                toast(R.string.no_file_picker)
            }
            return true
        }
    }

    private fun dispatchPopup(popup: WebView, url: String) {
        if (popup !in popups || url == "about:blank") return
        popup.stopLoading()
        openExternal(url)
        // Leave the WebView callback before destroying its temporary WebContents.
        popup.webViewClient = WebViewClient()
        root.post { destroyPopup(popup) }
    }

    private fun destroyPopup(popup: WebView) {
        if (!popups.remove(popup)) return
        content.removeView(popup)
        popup.destroy()
    }

    internal fun openExternal(url: String) {
        val uri = url.toUri()
        if (Origin.from(url) == null && uri.scheme?.lowercase() !in setOf("mailto", "tel")) return
        try {
            startActivity(Intent(Intent.ACTION_VIEW, uri))
        } catch (_: ActivityNotFoundException) {
            toast(R.string.no_link_app)
        }
    }

    private fun startDownload(url: String, userAgent: String?, disposition: String?, mime: String?) {
        if (clearingLogin) return
        val origin = Origin.from(url)
        if (origin == null) {
            toast(R.string.unsupported_download)
        } else if (origin != server.origin) {
            openExternal(url)
        } else {
            val accounts = sessionCredentials.filterKeys { it.origin == origin }.mapKeys { it.key.realm }
            downloads.start(url, origin, userAgent, disposition, mime, accounts) {
                !clearingLogin && !isDestroyed && server.origin == origin
            }
        }
    }

    internal fun toast(message: Int) = Toast.makeText(this, message, Toast.LENGTH_SHORT).show()

    private fun dialogFields() = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(24), dp(8), dp(24), 0)
    }

    /** 网页上报「顶边底色|light 或 dark」，状态栏、导航栏区域和图标明暗跟着变，不再和网页主题打架。 */
    private fun applyChrome(payload: String) {
        val parts = payload.split("|")
        val color = runCatching { Color.parseColor(parts.getOrNull(0).orEmpty()) }.getOrNull() ?: return
        val light = parts.getOrNull(1) != "dark"
        root.setBackgroundColor(color)
        web.setBackgroundColor(color)
        WindowCompat.getInsetsController(window, root).apply {
            isAppearanceLightStatusBars = light
            isAppearanceLightNavigationBars = light
        }
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density + 0.5f).toInt()

    private companion object {
        const val APP_SCHEME = "infohub-app"
        /** 没有服务器地址时占位用，不会去加载它。 */
        const val PLACEHOLDER_URL = "http://localhost/"
        const val CHROME_PREFIX = "infohub-chrome:"
        val VIDEO_PATH = Regex("/api/createhub/tasks/[0-9]+/video$")
        val sessionCredentials = mutableMapOf<AuthScope, BasicCredentials>()
        @Volatile var allowedOrigin: Origin? = null

        fun blocksHttp(uri: Uri, server: Origin?): Boolean =
            uri.scheme.equals("http", ignoreCase = true) &&
                (server == null || Origin.from(uri.toString()) != server)

        fun blockedResponse() = WebResourceResponse(
            "text/plain", "UTF-8", 403, "Forbidden", emptyMap(), ByteArrayInputStream(ByteArray(0))
        )
    }
}
