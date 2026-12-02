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
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/** 阿里云 OSS 直写（V1 签名，手动实现） */
object Oss {

    private const val HOST = "https://whhold.oss-cn-beijing.aliyuncs.com"
    private const val BUCKET = "whhold"
    private const val KEY = "pinned.json"

    // AK/SK 从 APK 内的 assets/oss.txt 读（不入公开仓库）
    private var ak = ""
    private var sk = ""

    private val JSON = "application/json".toMediaType()
    private val client = OkHttpClient()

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

    /** 由云端配置覆盖凭据（留空则保留原值） */
    fun setCreds(a: String, s: String) {
        if (a.isNotEmpty()) ak = a
        if (s.isNotEmpty()) sk = s
    }

    private fun gmt(): String {
        val f = SimpleDateFormat("EEE, dd MMM yyyy HH:mm:ss 'GMT'", Locale.US)
        f.timeZone = TimeZone.getTimeZone("GMT")
        return f.format(Date())
    }

    private fun sign(method: String, key: String, ctype: String, date: String): String {
        if (sk.isEmpty()) return ""
        val sts = method + "\n" + "\n" + ctype + "\n" + date + "\n" + "/" + BUCKET + "/" + key
        val mac = Mac.getInstance("HmacSHA1")
        mac.init(SecretKeySpec(sk.toByteArray(Charsets.UTF_8), "HmacSHA1"))
        return Base64.encodeToString(mac.doFinal(sts.toByteArray(Charsets.UTF_8)), Base64.NO_WRAP)
    }

    /** 返回 (HTTP 码, 响应体)；网络异常返回 null */
    private suspend fun raw(method: String, body: String?): Pair<Int, String>? =
        withContext(Dispatchers.IO) {
            if (ak.isEmpty()) return@withContext null
            try {
                val date = gmt()
                val rb = if (body == null) null else body.toRequestBody(JSON)
                val builder = Request.Builder().url("$HOST/$KEY").addHeader("Date", date)
                builder.method(method, rb)
                val probe = builder.build()
                // 实际发出去的 Content-Type（okhttp 对 String body 会加 charset），签名必须一致
                val ctype = probe.body?.contentType()?.toString() ?: ""
                val auth = "OSS " + ak + ":" + sign(method, KEY, ctype, date)
                val req = probe.newBuilder().addHeader("Authorization", auth).build()
                client.newCall(req).execute().use { r ->
                    r.code to (r.body?.string() ?: "")
                }
            } catch (e: Exception) {
                null
            }
        }

    /** null=成功；否则返回错误信息 */
    suspend fun put(json: String): String? {
        val res = raw("PUT", json) ?: return "网络异常或未配置 AK/SK"
        return if (res.first in 200..299) null else "HTTP ${res.first} ${res.second.take(120)}"
    }

    suspend fun getPinned(): JSONArray {
        val res = raw("GET", null) ?: return JSONArray()
        if (res.first != 200) return JSONArray()
        return try {
            JSONObject(res.second).optJSONArray("list") ?: JSONArray()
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
            val first = JSONArray().put(row)
            for (i in 0 until kept.length()) first.put(kept.get(i))
            val out = JSONObject().put("list", first)
            put(out.toString())
        } catch (e: Exception) {
            "OSS 出错：" + (e.message ?: "")
        }
    }
}
