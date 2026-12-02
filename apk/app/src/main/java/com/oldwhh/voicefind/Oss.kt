package com.oldwhh.voicefind

import android.util.Base64
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.security.MessageDigest
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/** 阿里云 OSS 直写（V1 签名，手动实现，不引 SDK） */
object Oss {

    private const val HOST = "https://whhold.oss-cn-beijing.aliyuncs.com"
    private const val BUCKET = "whhold"
    private const val KEY = "pinned.json"

    // AK/SK 从 APK 内的 assets/oss.txt 读（不入公开仓库）
    private var ak = ""
    private var sk = ""

    fun init(ctx: android.content.Context) {
        if (ak.isNotEmpty()) return
        try {
            val lines = ctx.assets.open("oss.txt").bufferedReader().use { r ->
                r.readLines().map { it.trim() }.filter { it.isNotEmpty() }
            }
            if (lines.size >= 2) { ak = lines[0]; sk = lines[1] }
        } catch (e: Exception) {
        }
    }

    private val JSON = "application/json".toMediaType()
    private val client = OkHttpClient()

    private fun gmt(): String {
        val f = SimpleDateFormat("EEE, dd MMM yyyy HH:mm:ss 'GMT'", Locale.US)
        f.timeZone = TimeZone.getTimeZone("GMT")
        return f.format(Date())
    }

    private fun md5(s: String): String = ""  // 不再使用（保留签名兼容）

    private fun sign(method: String, key: String, ctype: String, date: String): String {
        // OSS 允许不签 Content-MD5（签了就必须真发 Content-MD5 头，否则 403）
        if (sk.isEmpty()) return ""
        val sts = method + "\n" + "\n" + ctype + "\n" + date + "\n" + "/" + BUCKET + "/" + key
        val mac = Mac.getInstance("HmacSHA1")
        mac.init(SecretKeySpec(sk.toByteArray(Charsets.UTF_8), "HmacSHA1"))
        return Base64.encodeToString(mac.doFinal(sts.toByteArray(Charsets.UTF_8)), Base64.NO_WRAP)
    }

    private suspend fun raw(method: String, body: String?): String? = withContext(Dispatchers.IO) {
        if (ak.isEmpty()) return@withContext null
        try {
            val date = gmt()
            val auth = if (ak.isEmpty()) "" else "OSS " + ak + ":" + sign(method, KEY, "application/json", date)
            val rb = if (body == null) null else body.toRequestBody(JSON)
            val builder = Request.Builder().url("$HOST/$KEY")
                .addHeader("Date", date)
                .addHeader("Authorization", auth)
                .addHeader("Content-Type", "application/json")
            builder.method(method, rb)
            client.newCall(builder.build()).execute().use { it.body?.string() }
        } catch (e: Exception) {
            null
        }
    }

    suspend fun get(): String? = raw("GET", null)
    suspend fun put(json: String): Boolean = raw("PUT", json) != null

    /** 读取现有 pinned 列表 */
    suspend fun getPinned(): JSONArray {
        val txt = get() ?: return JSONArray()
        return try {
            JSONObject(txt).optJSONArray("list") ?: JSONArray()
        } catch (e: Exception) {
            JSONArray()
        }
    }

    /** 把新剧放到第一位，写回 OSS */
    suspend fun pushFirst(p: com.oldwhh.voicefind.Pinned): String? {
        return try {
            val arr = getPinned()
            val id = "${p.cms}|${p.sid}"
            val kept = JSONArray()
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                if (o.optString("vod_id") != id) kept.put(o)
            }
            val row = JSONObject()
                .put("vod_id", id)
                .put("vod_name", p.name)
                .put("vod_pic", p.pic)
                .put("vod_remarks", p.remarks)
                .put("vod_play_from", p.playFrom)
                .put("vod_play_url", p.playUrl)
            val out = JSONObject().put("list", JSONArray().put(row).let { first ->
                for (i in 0 until kept.length()) first.put(kept.get(i))
                first
            })
            if (put(out.toString())) null else "OSS 写入失败"
        } catch (e: Exception) {
            "OSS 出错：" + (e.message ?: "")
        }
    }
}
