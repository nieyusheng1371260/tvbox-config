package com.oldwhh.voicefind

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.Base64
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.Request
import org.json.JSONObject

/** 配置读写（手机本地）+ 远程配置拉取/解密 */
object Cfg {

    private fun prefs(ctx: Context) = ctx.getSharedPreferences("voice", Context.MODE_PRIVATE)

    private var cachedDefaultToken: String? = null

    fun getKey(ctx: Context) = prefs(ctx).getString("qkey", "") ?: ""

    /** 手机上填的优先；没填就用打包进 APK 的默认 token（assets/token.txt） */
    fun getToken(ctx: Context): String {
        val v = prefs(ctx).getString("gtoken", "") ?: ""
        if (!v.isBlank()) return v
        if (cachedDefaultToken == null) {
            cachedDefaultToken = try {
                ctx.assets.open("token.txt").bufferedReader().use { it.readText().trim() }
            } catch (e: Exception) {
                ""
            }
        }
        return cachedDefaultToken ?: ""
    }
    fun getOwner(ctx: Context) = (prefs(ctx).getString("owner", "") ?: "").ifEmpty { "zxlik" }
    fun getRepo(ctx: Context) = (prefs(ctx).getString("repo", "") ?: "").ifEmpty { "tvbox-config" }

    fun save(ctx: Context, k: String, v: String) {
        prefs(ctx).edit().putString(k, v).apply()
    }

    /** 下载海报图（搜索结果展示用） */
    suspend fun fetchBitmap(url: String): Bitmap? = withContext(Dispatchers.IO) {
        if (url.isEmpty()) return@withContext null
        try {
            val req = Request.Builder().url(url).addHeader("User-Agent", "Mozilla/5.0").build()
            okhttp3.OkHttpClient.Builder().connectTimeout(10, java.util.concurrent.TimeUnit.SECONDS)
                .readTimeout(15, java.util.concurrent.TimeUnit.SECONDS).build()
                .newCall(req).execute().use { r ->
                val bytes = r.body?.bytes() ?: return@use null
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
            }
        } catch (e: Exception) {
            null
        }
    }

    /** 海报缓存：先看本地，没有再下载并存起来（成功过一次就永远能显） */
    suspend fun poster(ctx: Context, url: String, key: String): Bitmap? {
        val dir = java.io.File(ctx.filesDir, "posters")
        val f = java.io.File(dir, "$key.jpg")
        if (f.exists()) {
            BitmapFactory.decodeFile(f.absolutePath)?.let { return it }
        }
        val bmp = fetchBitmap(url) ?: return null
        try {
            if (!dir.exists()) dir.mkdirs()
            f.outputStream().use { bmp.compress(Bitmap.CompressFormat.JPEG, 85, it) }
        } catch (e: Exception) {
        }
        return bmp
    }

    /** XOR + Base64，和构建脚本里的算法一致 */
    fun deobfuscate(s: String): String {
        if (!s.startsWith("ENC:")) return s
        return try {
            val salt = "vf-salt-7f3a9c1e5b2d48a6c3e1".toByteArray(Charsets.UTF_8)
            val data = Base64.decode(s.substring(4), Base64.DEFAULT)
            val out = ByteArray(data.size)
            for (i in data.indices) {
                out[i] = ((data[i].toInt() and 0xff) xor (salt[i % salt.size].toInt() and 0xff)).toByte()
            }
            String(out, Charsets.UTF_8)
        } catch (e: Exception) {
            s
        }
    }

    /** 从仓库拉最新配置（远程为准）。换 key 只需改仓库里的 voice-config.json。
     *  带缓存：本地已有且未超过 6 小时，就不重复拉，开 App 秒开。 */
    suspend fun loadRemote(ctx: Context, force: Boolean = false): Boolean = withContext(Dispatchers.IO) {
        try {
            val now = System.currentTimeMillis()
            val last = prefs(ctx).getLong("cfg_time", 0L)
            if (!force && last > 0 && now - last < 6 * 3600 * 1000L) {
                return@withContext true   // 缓存还新，直接用本地
            }
            val req = Request.Builder()
                .url("https://zxlik.github.io/tvbox-config/cfg-x7k9m2q8.json?t=" + now)
                .addHeader("User-Agent", "Mozilla/5.0")
                .build()
            okhttp3.OkHttpClient().newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) return@withContext false
                val o = JSONObject(resp.body?.string() ?: "{}")
                val e = prefs(ctx).edit()
                // 千问 key 可以远程（不会被自动吊销）
                if (o.optString("qkey").isNotEmpty()) {
                    val v = deobfuscate(o.getString("qkey")); e.putString("qkey", v)
                }
                if (o.optString("gtoken").isNotEmpty()) {
                    val v = deobfuscate(o.getString("gtoken")); e.putString("gtoken", v)
                }
                if (o.optString("oss_ak").isNotEmpty()) {
                    e.putString("oss_ak", deobfuscate(o.getString("oss_ak")))
                }
                if (o.optString("oss_sk").isNotEmpty()) {
                    e.putString("oss_sk", deobfuscate(o.getString("oss_sk")))
                }
                if (o.optString("owner").isNotEmpty()) e.putString("owner", o.getString("owner"))
                if (o.optString("repo").isNotEmpty()) e.putString("repo", o.getString("repo"))
                e.putLong("cfg_time", System.currentTimeMillis())
                e.apply()
                com.oldwhh.voicefind.Oss.setCreds(
                    prefs(ctx).getString("oss_ak", "") ?: "",
                    prefs(ctx).getString("oss_sk", "") ?: ""
                )
                true
            }
        } catch (e: Exception) {
            false
        }
    }
}
