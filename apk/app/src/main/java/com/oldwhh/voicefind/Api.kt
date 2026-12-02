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

/** 搜索结果（只有名字，没海报） */
data class Item(
    val name: String,
    val pic: String,
    val remarks: String,
    val sid: String,
    val cms: String
)

/** 已解析好的剧（App 端直接推这个，构建不再二次解析） */
data class Pinned(
    val name: String,
    val pic: String,
    val remarks: String,
    val playFrom: String,
    val playUrl: String,
    val sid: String,
    val cms: String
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
        .readTimeout(60, TimeUnit.SECONDS)
        .build()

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

    /** 取某部剧的详情（海报、播放地址在这里） */
    private suspend fun detail(cms: String, sid: String): JSONObject? = withContext(Dispatchers.IO) {
        try {
            val url = cms + "?ac=detail&ids=" + URLEncoder.encode(sid, "UTF-8")
            val req = Request.Builder().url(url).addHeader("User-Agent", "Mozilla/5.0").build()
            searchClient.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) return@use null
                val arr = JSONObject(resp.body?.string() ?: "{}").optJSONArray("list") ?: return@use null
                if (arr.length() == 0) null else arr.getJSONObject(0)
            }
        } catch (e: Exception) {
            null
        }
    }

    /** 这个播放地址能不能直接播（直链/龸8，而不是播放器网页） */
    private suspend fun isDirectUrl(url: String): Boolean {
        if (url.isEmpty()) return false
        if (!url.startsWith("http")) return false
        val p = url.substringBefore("?").lowercase()
        if (p.endsWith(".m3u8") || p.endsWith(".mp4") || p.endsWith(".mkv") || p.endsWith(".flv")
            || p.endsWith(".ts") || p.endsWith(".avi") || p.endsWith(".mov") || p.endsWith(".m4v")
        ) return true
        return try {
            val req = Request.Builder().url(url)
                .addHeader("User-Agent", "Mozilla/5.0")
                .addHeader("Range", "bytes=0-2048").build()
            client.newCall(req).execute().use { r ->
                val ct = (r.header("Content-Type") ?: "").lowercase()
                val bytes = r.body?.bytes() ?: byteArrayOf()
                ct.contains("mpegurl") || ct.contains("video") || String(bytes, Charsets.US_ASCII).startsWith("﻿#EXTM3U")
            }
        } catch (e: Exception) {
            false
        }
    }

    /** 只取海报地址（搜索结果不返回图） */
    suspend fun detailPic(cms: String, sid: String): String = withContext(Dispatchers.IO) {
        try {
            val d = detail(cms, sid) ?: return@withContext ""
            d.optString("vod_pic")
        } catch (e: Exception) {
            ""
        }
    }

    /** 从详情里挑一条能直接播的线路 */
    private suspend fun pickDirectLine(d: JSONObject): Pair<String, String>? {
        val frm = d.optString("vod_play_from").split("$$$")
        val urls = d.optString("vod_play_url").split("$$$")
        for (i in frm.indices) {
            val group = urls.getOrNull(i) ?: continue
            val eps = group.split("#").filter { it.isNotEmpty() }
            if (eps.isEmpty()) continue
            val first = eps[0].split("$").last()
            if (isDirectUrl(first)) return frm[i] to group
        }
        return null
    }

    /** 逐个候选找一部"名字对得上 + 有海报 + 有直连播放源"的剧 */
    suspend fun resolveBest(query: String, items: List<Item>): Pinned? = coroutineScope {
        val cands = items.take(6).map { item ->
            async {
                val d = detail(item.cms, item.sid) ?: return@async null
                val name = d.optString("vod_name")
                // 名字对不上（采集站数据错乱）就跳过
                if (!(name.contains(query) || query.contains(name))) return@async null
                val pic = d.optString("vod_pic")
                val line = pickDirectLine(d) ?: return@async null
                Pinned(name, pic, d.optString("vod_remarks"), line.first, line.second, item.sid, item.cms)
            }
        }.awaitAll()
        cands.firstOrNull { it != null }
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

    /** 把解析好的剧写到 home.json 首位（标记 pinned，构建直接采用） */
    suspend fun push(token: String, owner: String, repo: String, p: Pinned): String? =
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
                        if (x.optString("vod_id") != "${p.cms}|${p.sid}") kept.put(x)
                    }
                    // 成品条目：带 pic/play_url + pinned 标记，构建直接采用
                    val row = JSONObject()
                        .put("name", p.name)
                        .put("hint", "")
                        .put("pic", p.pic)
                        .put("remarks", p.remarks)
                        .put("play_from", p.playFrom)
                        .put("play_url", p.playUrl)
                        .put("vod_id", "${p.cms}|${p.sid}")
                        .put("cms", p.cms)
                        .put("pinned", true)
                    val newList = JSONArray().put(row)
                    for (i in 0 until kept.length()) newList.put(kept.get(i))
                    while (newList.length() > 30) newList.remove(newList.length() - 1)
                    content.put("list", newList)

                    val body = JSONObject()
                        .put("message", "voice push: " + p.name)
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

    /** 秒级：直接写 OSS（盒子读 OSS），GitHub 那份作备份 */
    suspend fun pushFast(p: Pinned): String? = Oss.pushFirst(p)
}
