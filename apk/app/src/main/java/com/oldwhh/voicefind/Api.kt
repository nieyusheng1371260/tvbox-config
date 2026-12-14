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

    /** nys v1.13：master 清单最多保留几档码率变体（按带宽从低到高取）。
     *  取“低的几档”而不是“高的几档”，是为了保证弱网也流畅；盒子上想更高清可改大这个数。 */
    private const val MAX_VARIANTS = 4

    // ===================== nys 去广告：采集源黑名单 =====================
    @Volatile private var adBlockEnabled: Boolean = true
    @Volatile private var adBlockDomains: List<String> = emptyList()

    /** 由 Cfg.syncAdBlock() 在搜索/选线路前写入 */
    fun setAdBlock(enabled: Boolean, domains: List<String>) {
        adBlockEnabled = enabled
        adBlockDomains = domains.map { it.trim().lowercase() }.filter { it.isNotEmpty() }
    }

    private fun isBlocked(cms: String): Boolean {
        if (!adBlockEnabled || adBlockDomains.isEmpty()) return false
        val u = cms.lowercase()
        return adBlockDomains.any { u.contains(it) }
    }

    /** 过滤掉会插广告的采集源后的可用源 */
    fun activeCms(): List<String> = CMS.filter { !isBlocked(it) }

    /* nys：判断一条「播放地址」是否落在广告域名 / 广告 CDN 上。
       之所以要做这一层：推到电视首页的是直连 m3u8 地址，广告分片就挂在
       该地址所在的 CDN 域名上，只按采集站域名过滤是挡不住的。 */
    private fun isAdUrl(url: String): Boolean {
        if (!adBlockEnabled || adBlockDomains.isEmpty()) return false
        val u = url.lowercase()
        return adBlockDomains.any { u.contains(it) }
    }

    // ===================== nys m3u8 分片去广告 =====================
    /* 只屏蔽“会插广告的采集源”是不够的：插播广告是夹在视频流里的分片，配置字段删不掉。
       这里改为——把播放地址推到电视首页之前，先取回 m3u8、把广告分片整块切除，
       再把干净清单托管到 OSS，首页放的就是不含广告的地址（不依赖播放器开关）。 */
    @Volatile private var adM3u8Enabled: Boolean = true
    @Volatile private var adM3u8Kw: List<String> = emptyList()
    @Volatile private var adSubsDrop: Boolean = false
    /** nys v1.13：是否保留多码率（自适应码率）。关掉则退化为“只挑带宽最低的一条”。 */
    @Volatile private var adAbr: Boolean = true

    /** 最近一次去广告的结果说明，给界面显示用 */
    @Volatile var lastAdFilterInfo: String = ""

    private val lastAdHosts = java.util.Collections.synchronizedSet(HashSet<String>())

    /** 由 Cfg.syncAdBlock() 在搜索/选线路前写入 */
    fun setAdM3u8(enabled: Boolean, keywords: List<String>, dropSubs: Boolean, abr: Boolean = true) {
        adM3u8Enabled = enabled
        adM3u8Kw = keywords.map { it.trim() }.filter { it.isNotEmpty() }
        adSubsDrop = dropSubs
        adAbr = abr
    }

    private fun sha1(s: String): String {
        val md = java.security.MessageDigest.getInstance("SHA-1")
        return md.digest(s.toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }
    }

    private suspend fun fetchText(url: String): String? = withContext(Dispatchers.IO) {
        try {
            val req = Request.Builder().url(url).addHeader("User-Agent", "Mozilla/5.0").build()
            client.newCall(req).execute().use { r ->
                if (!r.isSuccessful) return@use null
                r.body?.string()
            }
        } catch (e: Exception) {
            null
        }
    }

    /** 取变体的带宽（BANDWIDTH），用于按码率排序 */
    private fun bandwidthOf(v: AdFilter.Variant): Long =
        v.tags.firstOrNull { it.startsWith("#EXT-X-STREAM-INF") }
            ?.let { Regex("BANDWIDTH=(\\d+)").find(it)?.groupValues?.get(1)?.toLongOrNull() }
            ?: 0L

    /** 取回一条 m3u8 → 切广告 → 托管；任何一步失败都返回 null（调用方回退原地址，保证能播） */
    private suspend fun cleanOne(url: String, depth: Int = 0): String? {
        if (depth > 3) return null
        val text = fetchText(url) ?: return null
        if (!text.contains("#EXTM3U")) return null
        if (!Oss.ready()) return null
        // nys v1.13：master 清单不再“只挑一条变体再锁死码率”，改为逐变体清洗后重建。
        if (text.contains("#EXT-X-STREAM-INF")) return cleanMaster(text, url, depth)
        val cfg = AdFilter.Cfg(
            enabled = true,
            dropForeignHost = true,
            dropSubtitles = adSubsDrop,
            keywords = adM3u8Kw
        )
        val res = AdFilter.clean(text, url, cfg) ?: return null
        val key = "m3u8/" + sha1(url) + ".m3u8"
        if (Oss.putObject(key, res.text, "application/vnd.apple.mpegurl") != null) return null
        lastAdHosts.addAll(res.adHosts)
        return Oss.publicUrl(key)
    }

    /**
     * master 清单：把每一档码率变体分别清洗，再用原 STREAM-INF 重建 master。
     * 这样播放器仍能按网络自适应选码率，不会因为“只留最高码率”而一卡一卡。
     * adAbr=false 时退化为“只挑带宽最低的一条变体”（同样不会挑到高码率）。
     * 任一变体清洗失败 → 该变体保留原地址；全部失败 → 返回 null（回退原 master，保证能播）。
     */
    private suspend fun cleanMaster(text: String, base: String, depth: Int): String? {
        val (header, variants) = AdFilter.parseMaster(text, base)
        if (variants.isEmpty()) return null
        val sorted = variants.sortedBy { bandwidthOf(it) }
        val use = if (adAbr) sorted.take(MAX_VARIANTS) else sorted.take(1)
        val cleaned = coroutineScope {
            use.map { v -> async { cleanOne(v.url, depth + 1) } }.awaitAll()
        }
        var any = false
        val rebuilt = use.mapIndexed { i, v ->
            val nu = cleaned[i]
            if (nu != null) { any = true; v.copy(url = nu) } else v
        }
        if (!any) return null
        val body = AdFilter.buildMaster(header, rebuilt, base, adSubsDrop)
        val key = "m3u8/master-" + sha1(base) + ".m3u8"
        if (Oss.putObject(key, body, "application/vnd.apple.mpegurl") != null) return null
        return Oss.publicUrl(key)
    }

    /** 清洗一整组播放地址（"第1集$地址#第2集$地址#…"），返回 (新地址组, 成功切过的集数) */
    private suspend fun cleanGroup(group: String): Pair<String, Int> = coroutineScope {
        val parts = group.split("#")
        // nys v1.13：单组上限 60 → 150，长剧后段也能覆盖到（原来 60 集之后的集数完全没处理）
        val cap = 150
        val cleaned = java.util.concurrent.atomic.AtomicInteger(0)
        val out = ArrayList<String>(parts.size)
        var i = 0
        while (i < parts.size) {
            // nys v1.13：单集内部现在会对每个码率变体各发一次请求，故批次由 6 降到 4，避免把源站打爆
            val end = minOf(i + 4, parts.size)
            val batch = (i until end).map { j ->
                async {
                    val p = parts[j]
                    if (j >= cap) return@async p
                    val sep = p.lastIndexOf('$')
                    val pre = if (sep >= 0) p.substring(0, sep + 1) else ""
                    val u = if (sep >= 0) p.substring(sep + 1) else p
                    if (!(u.startsWith("http") && u.substringBefore('?').lowercase().endsWith(".m3u8"))) {
                        return@async p
                    }
                    val nu = cleanOne(u)
                    if (nu != null) { cleaned.incrementAndGet(); pre + nu } else p
                }
            }.awaitAll()
            out.addAll(batch)
            i = end
        }
        out.joinToString("#") to cleaned.get()
    }
    // ======================================================================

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

    /** 这个播放地址能不能直接播（直链/m3u8，而不是播放器网页） */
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
                ct.contains("mpegurl") || ct.contains("video") || String(bytes, Charsets.US_ASCII).startsWith("#EXTM3U")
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
            if (isAdUrl(first)) continue          // nys: 直连地址落在广告域名上，换下一条线路
            if (isDirectUrl(first)) return frm[i] to group
        }
        return null
    }

    /** 逐个候选找一部"名字对得上 + 有海报 + 有直连播放源"的剧；选中后再做分片去广告 */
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
        val best = cands.firstOrNull { it != null } ?: return@coroutineScope null
        if (!adM3u8Enabled) {
            lastAdFilterInfo = ""
            return@coroutineScope best
        }
        // nys: 只对最终选中的这条做去广告，避免对 6 个候选重复抓取
        lastAdHosts.clear()
        val pair = try { cleanGroup(best.playUrl) } catch (e: Exception) { best.playUrl to 0 }
        val hosts = lastAdHosts.toList()
        lastAdFilterInfo = when {
            pair.second > 0 -> "，已切掉 ${pair.second} 集里的广告分片" +
                    (if (adAbr) "（保留多码率，不锁高码率）" else "") +
                    if (hosts.isNotEmpty()) "（广告域名：${hosts.joinToString("，")}）" else ""
            !Oss.ready() -> "（去广告未生效：未配置 OSS）"
            else -> "（该源未检出可切的广告分片）"
        }
        best.copy(playUrl = pair.first)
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
        /* nys：原来写死 CMS.take(5)，黑名单（activeCms）压根没参与过滤，
           等于「去广告」是死代码；这里改为先按黑名单过滤再取。 */
        val results = activeCms().take(5).map { async { searchCms(it, wd) } }.awaitAll()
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
