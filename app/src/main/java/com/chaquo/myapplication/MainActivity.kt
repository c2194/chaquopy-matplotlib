package com.chaquo.myapplication

import android.Manifest
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.provider.Settings
import android.util.Log
import android.view.WindowManager
import android.view.inputmethod.InputMethodManager
import android.widget.Button
import android.widget.EditText
import android.widget.ImageView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import com.chaquo.python.PyException
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.net.Inet4Address
import java.net.Inet6Address
import java.net.NetworkInterface

class MainActivity : AppCompatActivity() {
    private val mediaPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { /* no-op; listing handles permission errors */ }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        // Keep screen on while the app is in foreground.
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        requestMediaPermissions()
        requestManageStoragePermission()

        if (!Python.isStarted()) {
            Python.start(AndroidPlatform(this))
        }
        val py = Python.getInstance()
        val module = py.getModule("plot")
        val serverOutput = findViewById<TextView>(R.id.tvServerOutput)
        val serverInfo = findViewById<TextView>(R.id.tvServerInfo)
        val port = 8090

        fun getLocalIpAddresses(): Pair<List<String>, List<String>> {
            val ipv4 = linkedSetOf<String>()
            val ipv6 = linkedSetOf<String>()
            val interfaces = NetworkInterface.getNetworkInterfaces()
            while (interfaces.hasMoreElements()) {
                val intf = interfaces.nextElement()
                if (!intf.isUp || intf.isLoopback) continue
                val addresses = intf.inetAddresses
                while (addresses.hasMoreElements()) {
                    val addr = addresses.nextElement()
                    if (addr.isLoopbackAddress || addr.isAnyLocalAddress) continue
                    when (addr) {
                        is Inet4Address -> {
                            val host = addr.hostAddress ?: continue
                            ipv4.add(host)
                        }
                        is Inet6Address -> {
                            val host = addr.hostAddress ?: continue
                            ipv6.add(host)
                        }
                    }
                }
            }
            return ipv4.toList() to ipv6.toList()
        }

        fun updateServerInfo() {
            val (ipv4, ipv6) = getLocalIpAddresses()
            val ipv4Text = if (ipv4.isEmpty()) "unknown" else ipv4.joinToString(" , ")
            val ipv6Text = if (ipv6.isEmpty()) "unknown" else ipv6.joinToString(" , ")
            serverInfo.text = "Port: $port\nIPv4: $ipv4Text\nIPv6: $ipv6Text"
        }

        fun getPreferredIpv6Address(): String? {
            val (_, ipv6) = getLocalIpAddresses()
            return ipv6.firstOrNull { !it.startsWith("fe80:", ignoreCase = true) }
                ?: ipv6.firstOrNull()
        }

        fun buildIpv6BrowserUrl(host: String): String {
            val encodedHost = host.replace("%", "%25")
            return "http://[$encodedHost]:$port/"
        }

        updateServerInfo()

        fun appendServerOutput(message: String) {
            val current = serverOutput.text.toString()
            val next = if (current.isBlank()) message else "$current\n$message"
            serverOutput.text = next
        }

        fun startFlaskService() {
            val serviceIntent = Intent(this, FlaskForegroundService::class.java)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                ContextCompat.startForegroundService(this, serviceIntent)
            } else {
                startService(serviceIntent)
            }
        }

        // Auto-request service start so Flask can keep running in background.
        startFlaskService()
        appendServerOutput("Flask foreground service start requested")

        findViewById<Button>(R.id.btnOpenWeb).setOnClickListener {
            val intent = Intent(this, WebViewActivity::class.java)
            intent.putExtra(WebViewActivity.EXTRA_URL, "http://127.0.0.1:$port/")
            startActivity(intent)
        }

        findViewById<Button>(R.id.btnDevConsole).setOnClickListener {
            val intent = Intent(this, WebViewActivity::class.java)
            intent.putExtra(WebViewActivity.EXTRA_URL, "http://127.0.0.1:$port/dev")
            startActivity(intent)
        }

        findViewById<Button>(R.id.btnCopyIpv6Url).setOnClickListener {
            val ipv6Host = getPreferredIpv6Address()
            if (ipv6Host == null) {
                Toast.makeText(this, "未找到可用的 IPv6 地址", Toast.LENGTH_LONG).show()
                return@setOnClickListener
            }

            val browserUrl = buildIpv6BrowserUrl(ipv6Host)
            val clipboard = getSystemService(ClipboardManager::class.java)
            clipboard.setPrimaryClip(ClipData.newPlainText("IPv6 URL", browserUrl))
            appendServerOutput("Copied IPv6 URL: $browserUrl")
            Toast.makeText(this, "已复制 IPv6 地址到剪贴板", Toast.LENGTH_SHORT).show()
        }

        findViewById<Button>(R.id.btnStartServer).setOnClickListener {
            try {
                startFlaskService()
                updateServerInfo()
                appendServerOutput("Flask foreground service start requested")
            } catch (e: Exception) {
                Log.e("FlaskServer", "Failed to request foreground service", e)
                appendServerOutput("error: ${e.message}")
            }
        }

        findViewById<Button>(R.id.button).setOnClickListener {
            try {
                val bytes = module.callAttr(
                    "plot",
                    findViewById<EditText>(R.id.etX).text.toString(),
                    findViewById<EditText>(R.id.etY).text.toString()
                ).toJava(ByteArray::class.java)
                val bitmap = BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
                findViewById<ImageView>(R.id.imageView).setImageBitmap(bitmap)

                currentFocus?.let {
                    (getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager)
                        .hideSoftInputFromWindow(it.windowToken, 0)
                }
            } catch (e: PyException) {
                Toast.makeText(this, e.message, Toast.LENGTH_LONG).show()
            }
        }
    }

    private fun requestMediaPermissions() {
        val permissions = if (Build.VERSION.SDK_INT >= 33) {
            arrayOf(
                Manifest.permission.READ_MEDIA_IMAGES,
                Manifest.permission.READ_MEDIA_VIDEO,
                Manifest.permission.READ_MEDIA_AUDIO,
            )
        } else {
            arrayOf(Manifest.permission.READ_EXTERNAL_STORAGE)
        }
        val toRequest = permissions.filter {
            ContextCompat.checkSelfPermission(this, it) != PackageManager.PERMISSION_GRANTED
        }
        if (toRequest.isNotEmpty()) {
            mediaPermissionLauncher.launch(toRequest.toTypedArray())
        }
    }

    /** Android 11+: 申请「所有文件访问」权限，用于删除任意媒体文件 */
    private fun requestManageStoragePermission() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            if (!Environment.isExternalStorageManager()) {
                try {
                    val intent = Intent(
                        Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                        Uri.parse("package:$packageName")
                    )
                    startActivity(intent)
                } catch (e: Exception) {
                    // 部分设备不支持精确跳转，回退到通用设置页
                    startActivity(Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION))
                }
            }
        }
    }
}