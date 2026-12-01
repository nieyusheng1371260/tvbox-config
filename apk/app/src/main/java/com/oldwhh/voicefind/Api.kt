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

    private val client = OkHttpClient.Builder()
        .connectTimeout(20, TimeUnit.SECONDS)
        .readTimeout(40, TimeUnit.SECONDS)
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
                        .put(JSONObject().put("type", "input_audio")
                            .put("input_audio", JSONObject().put("data", dataUri).put("format", "wav")))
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
                val content = when {
                    out == null -> ""
                    out.has("text") -> out.optString("text")
                    else -> out.optJSONArray("choices")?.optJSONObject(0)
                        ?.optJSONObject("message")?.optString("content") ?: ""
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
            client.newCall(req).execute().use { resp ->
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

    /** 搜剧，返回最多 5 个候选 */
    suspend fun search(wd: String): List<Item> = coroutineScope {
        val results = CMS.take(8).map { async { searchCms(it, wd) } }.awaitAll()
        val seen = HashSet<String>()
        val out = ArrayList<Item>()
        for (list in results) {
            for (it in list) {
                val k = it.name + "|" + it.sid
                if (seen.add(k)) {
                    out.add(it)
                    if (out.size >= 5) return@coroutineScope out
                }
            }
        }
        out
    }

    /** 把剧写到 home.json 首位 */
    suspend fun push(token: String, owner: String, repo: String, item: Item): Boolean =
        withContext(Dispatchers.IO) {
            try {
                val api = "https://api.github.com/repos/$owner/$repo/contents/home.json"
                val get = Request.Builder().url(api)
                    .addHeader("Authorization", "Bearer $token")
                    .addHeader("Accept", "application/vnd.github+json")
                    .build()
                client.newCall(get).execute().use { resp ->
                    if (!resp.isSuccessful) return@use false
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
                    client.newCall(put).execute().use { it.isSuccessful }
                }
            } catch (e: Exception) {
                false
            }
        }
}
