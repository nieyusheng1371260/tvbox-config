package com.oldwhh.voicefind

import android.Manifest
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import android.os.Bundle
import android.view.LayoutInflater
import android.view.MotionEvent
import android.view.View
import android.widget.*
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.Dispatchers
import okhttp3.Request

class MainActivity : AppCompatActivity() {

    private lateinit var status: TextView
    private lateinit var mic: Button
    private lateinit var results: LinearLayout
    private lateinit var settingsBox: View
    private lateinit var qkey: EditText
    private lateinit var gtoken: EditText
    private lateinit var owner: EditText
    private lateinit var repo: EditText

    private val recorder = WavRecorder()
    private val scope = MainScope()
    private var pressing = false

    private val prefs by lazy { getSharedPreferences("voice", MODE_PRIVATE) }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        status = findViewById(R.id.status)
        mic = findViewById(R.id.mic)
        results = findViewById(R.id.results)
        settingsBox = findViewById(R.id.settingsBox)
        qkey = findViewById(R.id.qkey)
        gtoken = findViewById(R.id.gtoken)
        owner = findViewById(R.id.owner)
        repo = findViewById(R.id.repo)

        qkey.setText(prefs.getString("qkey", ""))
        gtoken.setText(prefs.getString("gtoken", ""))
        owner.setText(prefs.getString("owner", "zxlik"))
        repo.setText(prefs.getString("repo", "tvbox-config"))

        qkey.setOnFocusChangeListener { _, _ -> prefs.edit().putString("qkey", qkey.text.toString()).apply() }
        gtoken.setOnFocusChangeListener { _, _ -> prefs.edit().putString("gtoken", gtoken.text.toString()).apply() }
        owner.setOnFocusChangeListener { _, _ -> prefs.edit().putString("owner", owner.text.toString()).apply() }
        repo.setOnFocusChangeListener { _, _ -> prefs.edit().putString("repo", repo.text.toString()).apply() }

        findViewById<Button>(R.id.settingsBtn).setOnClickListener {
            settingsBox.visibility = if (settingsBox.visibility == View.VISIBLE) View.GONE else View.VISIBLE
        }

        checkPermission()
        loadRemoteConfig()

        mic.setOnTouchListener { _, e ->
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> { pressing = true; startRec(); true }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> { if (pressing) { pressing = false; stopRec() }; true }
                else -> false
            }
        }

        findViewById<Button>(R.id.textBtn).setOnClickListener {
            val t = findViewById<EditText>(R.id.textInput).text.toString().trim()
            if (t.isNotEmpty()) searchAndShow(t)
        }
    }

    private fun deobfuscate(s: String): String {
        if (!s.startsWith("ENC:")) return s
        return try {
            val salt = "vf-salt-7f3a9c1e5b2d48a6c3e1".toByteArray(Charsets.UTF_8)
            val data = android.util.Base64.decode(s.substring(4), android.util.Base64.DEFAULT)
            val out = ByteArray(data.size)
            for (i in data.indices) {
                out[i] = ((data[i].toInt() and 0xff) xor (salt[i % salt.size].toInt() and 0xff)).toByte()
            }
            String(out, Charsets.UTF_8)
        } catch (e: Exception) { s }
    }

    /**
     * 从仓库拉取最新配置（远程为准）。换 key 时只需在 GitHub 改 voice-config.json（填明文），
     * 构建发布时会自动加密，App 自动解密。老人不用做任何事。
     */
    private fun loadRemoteConfig() {
        scope.launch {
            try {
                val txt = withContext(Dispatchers.IO) {
                    val req = Request.Builder()
                        .url("https://zxlik.github.io/tvbox-config/cfg-x7k9m2q8.json?t=" + System.currentTimeMillis())
                        .addHeader("User-Agent", "Mozilla/5.0")
                        .build()
                    okhttp3.OkHttpClient().newCall(req).execute().use { it.body?.string() }
                }
                val o = org.json.JSONObject(txt ?: "{}")
                val e = prefs.edit()
                if (o.optString("qkey").isNotEmpty()) {
                    val v = deobfuscate(o.getString("qkey"))
                    qkey.setText(v); e.putString("qkey", v)
                }
                if (o.optString("gtoken").isNotEmpty()) {
                    val v = deobfuscate(o.getString("gtoken"))
                    gtoken.setText(v); e.putString("gtoken", v)
                }
                if (o.optString("owner").isNotEmpty()) {
                    owner.setText(o.getString("owner")); e.putString("owner", o.getString("owner"))
                }
                if (o.optString("repo").isNotEmpty()) {
                    repo.setText(o.getString("repo")); e.putString("repo", o.getString("repo"))
                }
                e.apply()
                setStatus("配置已更新，点按钮说话")
            } catch (e: Exception) {
                setStatus("用本机配置（远程没拉到）")
            }
        }
    }

    private fun checkPermission() {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO)
            != PackageManager.PERMISSION_GRANTED
        ) {
            ActivityCompat.requestPermissions(this, arrayOf(Manifest.permission.RECORD_AUDIO), 1)
        }
    }

    override fun onRequestPermissionsResult(code: Int, perms: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(code, perms, results)
        if (results.isNotEmpty() && results[0] == PackageManager.PERMISSION_GRANTED) {
            setStatus("可以说话了")
        } else {
            setStatus("没有麦克风权限，可以在下面打剧名")
        }
    }

    private fun setStatus(t: String) { runOnUiThread { status.text = t } }

    private fun getKey(): String = qkey.text.toString().trim()
    private fun getToken(): String = gtoken.text.toString().trim()
    private fun getOwner(): String = owner.text.toString().trim().ifEmpty { "zxlik" }
    private fun getRepo(): String = repo.text.toString().trim().ifEmpty { "tvbox-config" }

    private fun startRec() {
        if (getKey().isEmpty()) { setStatus("先在“设置”里填通义千问 key"); return }
        try { recorder.start(); setStatus("请说话…") } catch (e: Exception) { setStatus("打不开麦克风：" + e.message) }
    }

    private fun stopRec() {
        setStatus("识别中…")
        val wav = recorder.stop()
        if (wav.size < 1000) { setStatus("没录到声音，再试一次"); return }
        scope.launch {
            try {
                val (name, hint) = Api.qwenVoiceToName(getKey(), wav)
                if (name.isEmpty()) { setStatus("没听出来，再说一次吧"); return@launch }
                setStatus("正在找《$name》…")
                val list = Api.search(name)
                showItems(list, name, hint)
            } catch (e: Exception) {
                setStatus("识别失败：" + e.message)
            }
        }
    }

    private fun searchAndShow(text: String) {
        if (getToken().isEmpty() && getKey().isEmpty()) { setStatus("先填一下设置里的 key"); return }
        setStatus("正在找《$text》…")
        scope.launch {
            try {
                val list = Api.search(text)
                showItems(list, text, "")
            } catch (e: Exception) { setStatus("搜索失败：" + e.message) }
        }
    }

    private suspend fun showItems(list: List<Item>, name: String, hint: String) = withContext(Dispatchers.Main) {
        results.removeAllViews()
        val show = if (list.isEmpty()) listOf(Item(name, "", "", "", "")) else list
        if (list.isEmpty()) setStatus("没找到海报，直接加进去（电视端会自己找）")
        else setStatus("找到 ${show.size} 个，点一下就能上看")
        for (item in show) {
            val v = LayoutInflater.from(this@MainActivity).inflate(R.layout.item_card, results, false)
            v.findViewById<TextView>(R.id.cardName).text = item.name
            v.findViewById<TextView>(R.id.cardRemarks).text = item.remarks
            val img = v.findViewById<ImageView>(R.id.cardImg)
            if (item.pic.isNotEmpty()) loadImage(img, item.pic)
            v.setOnClickListener { push(item) }
            results.addView(v)
        }
    }

    private fun loadImage(img: ImageView, url: String) {
        scope.launch {
            try {
                val bytes = withContext(Dispatchers.IO) {
                    val req = Request.Builder().url(url).addHeader("User-Agent", "Mozilla/5.0").build()
                    okhttp3.OkHttpClient().newCall(req).execute().use { it.body?.bytes() }
                }
                if (bytes != null) {
                    val bmp = BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
                    if (bmp != null) runOnUiThread { img.setImageBitmap(bmp) }
                }
            } catch (e: Exception) { }
        }
    }

    private fun push(item: Item) {
        val token = getToken()
        if (token.isEmpty()) { setStatus("先在“设置”里填 GitHub Token"); return }
        setStatus("正在加入首页…")
        scope.launch {
            val ok = Api.push(token, getOwner(), getRepo(), item)
            setStatus(if (ok) "✅ 已加入！到电视上重新打开 App，第一个就是它"
            else "加入失败：检查 GitHub Token / 网络")
            if (ok) results.removeAllViews()
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        scope.cancel()
        try { recorder.stop() } catch (e: Exception) {}
    }
}
