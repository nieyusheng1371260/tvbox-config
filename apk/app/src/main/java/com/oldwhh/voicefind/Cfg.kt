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

    // ===================== nys 去广告配置字段（新增） =====================
    /** 内置广告源黑名单：这些采集站会在 m3u8 里夹插播广告分片，默认不参与搜索与选线 */
    val DEFAULT_AD_BLOCK = listOf(
        "360zy.com",     // 用户反馈：360 采集，播放中插入其它广告视频与广告字幕
        "360zyx.vip",    // 该源广告分片所在域名
        "maowushi.com"   // 该源广告分片所在域名
    )

    /** 是否启用去广告（关掉则完全不过滤） */
    fun isAdBlockEnabled(ctx: Context) = prefs(ctx).getBoolean("ad_enable", true)
    fun setAdBlockEnabled(ctx: Context, on: Boolean) =
        prefs(ctx).edit().putBoolean("ad_enable", on).apply()

    /** 设置页要显示的文本；用户没改过就显示内置默认 */
    fun adBlockRaw(ctx: Context): String {
        val p = prefs(ctx)
        if (!p.contains("ad_block")) return DEFAULT_AD_BLOCK.joinToString("\n")
        return p.getString("ad_block", "") ?: ""
    }

    fun saveAdBlock(ctx: Context, s: String) =
        prefs(ctx).edit().putString("ad_block", s).apply()

    /** 解析成域名列表（支持换行/逗号/分号分隔） */
    fun getAdBlock(ctx: Context): List<String> =
        adBlockRaw(ctx).split('\n', ',', ';', '，', '、')
            .map { it.trim() }.filter { it.isNotEmpty() }

    /** 搜索、选线路之前必须把黑名单同步给网络层 */
    fun syncAdBlock(ctx: Context) {
        Api.setAdBlock(isAdBlockEnabled(ctx), getAdBlock(ctx))
        Api.setAdM3u8(isAdM3u8Enabled(ctx), getAdM3u8Kw(ctx), isAdSubsDrop(ctx), isAdAbr(ctx))
    }

    // ----- nys m3u8 分片去广告的配置项（新增） -----
    /** 推到电视首页前，先把 m3u8 里的广告分片切掉（默认开） */
    fun isAdM3u8Enabled(ctx: Context) = prefs(ctx).getBoolean("ad_m3u8", true)
    fun setAdM3u8Enabled(ctx: Context, on: Boolean) =
        prefs(ctx).edit().putBoolean("ad_m3u8", on).apply()

    /** 是否连字幕轨一起去掉（外挂广告字幕） */
    fun isAdSubsDrop(ctx: Context) = prefs(ctx).getBoolean("ad_subtitles", false)
    fun setAdSubsDrop(ctx: Context, on: Boolean) =
        prefs(ctx).edit().putBoolean("ad_subtitles", on).apply()

    /* nys v1.13：是否保留多码率（自适应码率）。开着时 master 清单的每一档码率都会
       分别清洗后重建，播放器就能按网络自动选档；关掉则只留带宽最低的一档。
       默认开——这个开关就是用来治“播放老是缓冲、卡顿”的。 */
    fun isAdAbr(ctx: Context) = prefs(ctx).getBoolean("ad_abr", true)
    fun setAdAbr(ctx: Context, on: Boolean) =
        prefs(ctx).edit().putBoolean("ad_abr", on).apply()

    /** 自定义广告分片关键词（每行一个，按分片名子串匹配） */
    fun adM3u8Raw(ctx: Context) = prefs(ctx).getString("ad_m3u8_kw", "") ?: ""
    fun saveAdM3u8Kw(ctx: Context, s: String) =
        prefs(ctx).edit().putString("ad_m3u8_kw", s).apply()

    fun getAdM3u8Kw(ctx: Context): List<String> =
        adM3u8Raw(ctx).split('\n', ',', ';', '，', '、')
            .map { it.trim() }.filter { it.isNotEmpty() }
    // ---------------------------------------------
    // ====================================================================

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
    /* nys: 补上 cms/sid 兜底取图参数——原源码调用处是按 5 个参数调的，定义只有 3 个，照原样编译不过 */
    suspend fun poster(
        ctx: Context, url: String, key: String,
        cms: String = "", sid: String = ""
    ): Bitmap? {
        val dir = java.io.File(ctx.filesDir, "posters")
        val f = java.io.File(dir, "$key.jpg")
        if (f.exists()) {
            BitmapFactory.decodeFile(f.absolutePath)?.let { return it }
        }
        val realUrl = if (url.isNotEmpty()) url else Api.detailPic(cms, sid)
        val bmp = fetchBitmap(realUrl) ?: return null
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
                // nys: 远程也能下发去广告配置（ad_enable 开关 + ad_block 黑名单，数组或换行字符串均可）
                if (o.has("ad_enable")) e.putBoolean("ad_enable", o.optBoolean("ad_enable", true))
                if (o.has("ad_block")) {
                    val v = when (val ab = o.opt("ad_block")) {
                        is org.json.JSONArray -> (0 until ab.length()).joinToString("\n") { ab.optString(it) }
                        else -> o.optString("ad_block")
                    }
                    e.putString("ad_block", v)
                }
                // nys: m3u8 分片去广告也能远程下发（ad_m3u8 开关 / ad_subtitles 字幕 / ad_m3u8_kw 关键词）
                if (o.has("ad_m3u8")) e.putBoolean("ad_m3u8", o.optBoolean("ad_m3u8", true))
                if (o.has("ad_subtitles")) e.putBoolean("ad_subtitles", o.optBoolean("ad_subtitles", false))
                // nys: 保留多码率也能远程下发（ad_abr，默认 true）
                if (o.has("ad_abr")) e.putBoolean("ad_abr", o.optBoolean("ad_abr", true))
                if (o.has("ad_m3u8_kw")) {
                    val v = when (val ak = o.opt("ad_m3u8_kw")) {
                        is org.json.JSONArray -> (0 until ak.length()).joinToString("\n") { ak.optString(it) }
                        else -> o.optString("ad_m3u8_kw")
                    }
                    e.putString("ad_m3u8_kw", v)
                }
                e.putLong("cfg_time", System.currentTimeMillis())
                e.apply()
                syncAdBlock(ctx)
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
