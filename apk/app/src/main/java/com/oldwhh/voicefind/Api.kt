package com.oldwhh.voicefind

import android.util.Base64
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

data class Item(
    val name: String,
    val pic: String,
    val remarks: String,
    val sid: String,
    val cms: String,
    val hint: String = ""
)

object Api {

    val CMS = listOf(
        "https://suoniapi.com/api.php/provide/vod/",
        "https://cj.ffzyapi.com/api.php/provide/vod/",
        "https://cj.lziapi.com/api.php/provide/vod/",
        "https://www.hongniuzy2.com/api.php/provide/vod/",
        "https://bfzyapi.com/api.php/provide/vod/",
        "https://sdzyapi.com/api.php/provide/vod/",
        "https://api.guangsuapi.com/api.php/provide/vod/",
        "https://api.wujinapi.cc/api.php/provide/vod/",
        "https://api.apibdzy.com/api.php/provide/vod/",
        "https://360zy.com/api.php/provide/vod/",
        "https://hhzyapi.com/api.php/provide/vod/"
    )

    private val jsonMedia = "application/json; charset=utf-8".toMediaType()

    // 通用客户端（写库/千问）
    private val client = OkHttpClient.Builder()
        .connectTimeout(20, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .build()

    // 搜索专用：短超时，避免卡太久
    private val searchClient = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(8, TimeUnit.SECONDS)
        .build()

    /** 语音 → 千问 Omni → (剧名, 版本提示) */
    suspend fun qwenVoiceToName(key: String, wav: ByteArray): Pair<String, String> =
        withContext(Dispatchers.IO) {
            val dataUri = "data:audio/wav;base64," + Base64.encodeToString(wav, Base64.NO_WRAP)
            val prompt = "用户用语音说想看某部影视剧，可能说得含糊。请推断最可能的“剧名”，并给可选“版本提示”（年份或集数）。只返回 JSON：{\"name\":\"剧名\",\"hint\":\"版本提示\"}。"
            val body = JSONObject()
                .put("model", "qwen3.8-omni-flash")
                .put("input", JSONObject().put("messages", JSONArray().put(
                    JSONObject().put("role", "user").put("content", JSONArray()
                        .put(JSONObject().put("type", "audio").put("audio", dataUri))
                        .put(JSONObject().put("type", "text").put("text", prompt))
                    )
                )))
                .put("parameters", JSONObject().put("modalities", JSONArray().put("text")))

            val req = Request.Builder()
                .url("https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation")
                .addHeader("Authorization", "Bearer $key")
                .post(body.toString().toRequestBody(jsonMedia))
                .build()

            client.newCall(req).execute().use { resp ->
                val text = resp.body?.string() ?: ""
                val out = JSONObject(text).optJSONObject("output")
                val msg = out?.optJSONArray("choices")?.optJSONObject(0)?.optJSONObject("message")
                val content = when {
                    msg == null -> ""
                    msg.opt("content") is JSONArray ->
                        msg.optJSONArray("content")?.optJSONObject(0)?.optString("text") ?: ""
                    else -> msg.optString("content")
                }
                val m = Regex("\\{[\\s\\S]*\\}").find(content)
                val obj = if (m != null) JSONObject(m.value) else JSONObject(content)
                Pair(obj.optString("name"), obj.optString("hint"))
            }
        }

    private suspend fun searchCms(cms: String, wd: String): List<Item> = withContext(Dispatchers.IO) {
        try {
            val url = cms + "?wd=" + URLEncoder.encode(wd, "UTF-8")
            val req = Request.Builder().url(url).addHeader("User-Agent", "Mozilla/5.0").build()
            searchClient.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) return@use emptyList()
                val arr = JSONObject(resp.body?.string() ?: "{}").optJSONArray("list")
                    ?: return@use emptyList()
                (0 until arr.length()).map { i ->
                    val v = arr.getJSONObject(i)
                    Item(
                        v.optString("vod_name"),
                        v.optString("vod_pic"),
                        v.optString("vod_remarks"),
                        v.optString("vod_id"),
                        cms
                    )
                }
            }
        } catch (e: Exception) {
            emptyList()
        }
    }

    /** 取某部剧的海报（搜索接口不返回图，要拉详情） */
    suspend fun detailPic(cms: String, sid: String): String = withContext(Dispatchers.IO) {
        try {
            val url = cms + "?ac=detail&ids=" + URLEncoder.encode(sid, "UTF-8")
            val req = Request.Builder().url(url).addHeader("User-Agent", "Mozilla/5.0").build()
            searchClient.newCall(req).execute().use { r ->
                if (!r.isSuccessful) return@use ""
                val arr = JSONObject(r.body?.string() ?: "{}").optJSONArray("list") ?: return@use ""
                if (arr.length() == 0) "" else arr.getJSONObject(0).optString("vod_pic")
            }
        } catch (e: Exception) {
            ""
        }
    }

    /** 给结果打分：精确同名 > 前缀 > 包含；电视剧(带“集”)优先于电影(正片) */
    private fun score(it: Item, q: String): Int {
        val n = it.name
        var s = when {
            n == q -> 100
            n.startsWith(q) -> 60
            n.contains(q) -> 30
            else -> -50
        }
        val r = it.remarks
        if (r.contains("集")) s += 10
        if (r.contains("全")) s += 5
        if (r.contains("正片")) s -= 8
        return s
    }

    /** 搜剧，最多 5 个，按评分排序（老剧/电视剧优先） */
    suspend fun search(wd: String): List<Item> = coroutineScope {
        val results = CMS.take(5).map { async { searchCms(it, wd) } }.awaitAll()
        val seen = HashSet<String>()
        val scored = ArrayList<Pair<Int, Item>>()
        for (list in results) {
            for (it in list) {
                val k = it.name + "|" + it.sid
                if (seen.add(k)) scored.add(score(it, wd) to it)
            }
        }
        scored.sortByDescending { it.first }
        scored.take(5).map { it.second }
    }

    /** 把剧写到 home.json 首位；返回 null 表示成功，否则返回错误信息 */
    suspend fun push(token: String, owner: String, repo: String, item: Item): String? =
        withContext(Dispatchers.IO) {
            try {
                val api = "https://api.github.com/repos/$owner/$repo/contents/home.json"
                val get = Request.Builder().url(api)
                    .addHeader("Authorization", "Bearer $token")
                    .addHeader("Accept", "application/vnd.github+json")
                    .build()
                client.newCall(get).execute().use { resp ->
                    if (!resp.isSuccessful) return@use "读取 home.json 失败：HTTP ${resp.code}"
                    val cur = JSONObject(resp.body?.string() ?: "{}")
                    val content = JSONObject(
                        String(Base64.decode(cur.getString("content"), Base64.DEFAULT), Charsets.UTF_8)
                    )
                    val old = content.optJSONArray("list") ?: JSONArray()
                    val kept = JSONArray()
                    for (i in 0 until old.length()) {
                        val x = old.getJSONObject(i)
                        if (x.optString("vod_id") != item.sid) kept.put(x)
                    }
                    val row = JSONObject().put("name", item.name).put("hint", item.hint)
                    if (item.sid.isNotEmpty()) {
                        row.put("vod_id", item.sid)
                        row.put("cms", item.cms)
                    }
                    val newList = JSONArray().put(row as Any)
                    for (i in 0 until kept.length()) newList.put(kept.get(i) as Any)
                    while (newList.length() > 30) newList.remove(newList.length() - 1)
                    content.put("list", newList as Any)

                    val body = JSONObject()
                        .put("message", "voice push: " + item.name)
                        .put("content", Base64.encodeToString(content.toString().toByteArray(Charsets.UTF_8), Base64.NO_WRAP))
                        .put("sha", cur.getString("sha"))
                    val put = Request.Builder().url(api)
                        .addHeader("Authorization", "Bearer $token")
                        .addHeader("Accept", "application/vnd.github+json")
                        .put(body.toString().toRequestBody(jsonMedia))
                        .build()
                    client.newCall(put).execute().use { r ->
                        if (r.isSuccessful) null else "写入失败：HTTP ${r.code} ${r.body?.string()?.take(120)}"
                    }
                }
            } catch (e: Exception) {
                "出错：" + (e.message ?: e.toString())
            }
        }
}
