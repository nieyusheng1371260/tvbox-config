package com.oldwhh.voicefind

import java.net.URL

/**
 * m3u8 分片级去广告（纯文本处理，不依赖播放器开关）。
 *
 * 为什么放在 App 里做：插播广告是上游把广告 TS 分片夹在正片分片之间下发的，
 * 电视端配置字段删不掉；只有在“推到首页之前”把播放清单里的广告段整块切掉、
 * 再把切好的清单托管出去，电视端播到的才是干净流。
 *
 * nys v1.13 关键修正：
 *  1) 新增 parseMaster / buildMaster —— master 清单不再是“只挑一条变体”，
 *     而是逐个变体清洗后重建 master，保住播放器的自适应码率（ABR）。
 *     v1.12 之前挑的是“码率最高的一条”，等于锁死高码率，弱网必然缓冲卡顿。
 *  2) 删掉头部分片后，MEDIA-SEQUENCE / DISCONTINUITY-SEQUENCE 同步前移，
 *     否则播放器按旧序号找分片，会出现起播位置不对、播放中反复缓冲。
 */
object AdFilter {

    /** 去广告配置（来自设置页 / 远程配置） */
    data class Cfg(
        val enabled: Boolean = true,
        /** 丢掉与正片不同域名的分片（广告常挂在另一台 CDN 上） */
        val dropForeignHost: Boolean = true,
        /** 是否连字幕轨一起去掉（外挂广告字幕） */
        val dropSubtitles: Boolean = false,
        /** 用户自定义广告关键词（按子串匹配分片名） */
        val keywords: List<String> = emptyList(),
        /** 额外要当作广告的域名 */
        val extraHosts: List<String> = emptyList()
    )

    data class Result(
        val text: String,
        val kept: Int,
        val removed: Int,
        val adHosts: Set<String>
    )

    /** master 清单里的一个码率变体：它的标签行（#EXT-X-STREAM-INF 等）+ 变体地址 */
    data class Variant(val tags: List<String>, val url: String)

    private data class Chunk(val tags: MutableList<String>, val uri: String)

    /** 播放级标签：出现于首个分片之前时归到头部，避免首个分片是广告时被一起丢掉 */
    private val PLAYLIST_TAGS = listOf(
        "#EXTM3U", "#EXT-X-VERSION", "#EXT-X-TARGETDURATION", "#EXT-X-MEDIA-SEQUENCE",
        "#EXT-X-DISCONTINUITY-SEQUENCE", "#EXT-X-PLAYLIST-TYPE", "#EXT-X-INDEPENDENT-SEGMENTS",
        "#EXT-X-START", "#EXT-X-I-FRAMES-ONLY", "#EXT-X-ALLOW-CACHE"
    )

    /** 广告分片特征。用字母边界界定，避免把 download.ts / load.ts 这类正常分片误伤 */
    private val KW_REGEX = listOf(
        Regex("(^|[^a-z])ads?([^a-z]|$)"),
        Regex("(^|[^a-z])advert([^a-z]|$)"),
        Regex("(^|[^a-z])gg([^a-z]|$)"),
        Regex("guanggao"),
        Regex("promo"),
        Regex("banner"),
        Regex("sponsor"),
        Regex("preroll"),
        Regex("midroll")
    )

    private val URI_ATTR = Regex("URI=\"([^\"]+)\"")
    private val METHOD_ATTR = Regex("METHOD=([A-Za-z0-9-]+)")

    /** 独立广告区不超过这个时长才当广告（正片区一般长得多） */
    private const val MAX_AD_REGION_SEC = 240.0

    fun host(url: String): String = try {
        val u = if (url.startsWith("//")) "http:$url" else url
        URL(u).host?.lowercase() ?: ""
    } catch (e: Exception) {
        ""
    }

    /** 取“主域”（末两段），adb.cdn1.xx.com 与 adc.cdn2.xx.com 视为同一家 */
    fun rootDomain(h: String): String {
        if (h.isEmpty()) return ""
        val p = h.split('.')
        return if (p.size >= 2) p.takeLast(2).joinToString(".") else h
    }

    /** 把相对地址补成绝对地址（托管后清单换了域名，相对地址会失效） */
    fun abs(base: String, u: String): String {
        if (u.isEmpty()) return u
        if (u.startsWith("http://") || u.startsWith("https://")) return u
        return try {
            URL(URL(base), u).toString()
        } catch (e: Exception) {
            u
        }
    }

    /** 把标签里的 URI="..." 补成绝对地址（#EXT-X-KEY / #EXT-X-MAP 等） */
    fun absAttr(tag: String, base: String): String {
        if (!tag.contains("URI=\"")) return tag
        return URI_ATTR.replace(tag) { m -> "URI=\"" + abs(base, m.groupValues[1]) + "\"" }
    }

    private fun keyMethod(key: String?): String {
        if (key == null) return "NONE"
        return METHOD_ATTR.find(key)?.groupValues?.get(1)?.uppercase() ?: "NONE"
    }

    private fun uriIsAd(uri: String, extra: List<String>): Boolean {
        val u = uri.lowercase()
        val name = u.substringBefore('?').substringAfterLast('/')
        for (r in KW_REGEX) if (r.containsMatchIn(name)) return true
        for (k in extra) {
            val kk = k.trim().lowercase()
            if (kk.isNotEmpty() && name.contains(kk)) return true
        }
        return false
    }

    private fun dur(tags: List<String>): Double {
        for (t in tags) {
            if (t.startsWith("#EXTINF:")) {
                return t.substring(8).substringBefore(',').trim().toDoubleOrNull() ?: 0.0
            }
        }
        return 0.0
    }

    private fun startsRegion(tags: List<String>) = tags.any { it.startsWith("#EXT-X-DISCONTINUITY") }

    /**
     * 清洗一条媒体清单。
     * 返回 null 表示：不是媒体清单（如 master）、解析失败、或无需改动 / 改动过大（安全起见不碰）。
     */
    fun clean(raw: String, baseUrl: String, cfg: Cfg): Result? {
        if (!raw.contains("#EXTM3U")) return null
        if (raw.contains("#EXT-X-STREAM-INF")) return null // master 由 Api 走 parseMaster / buildMaster

        val lines = raw.replace("\r\n", "\n").replace('\r', '\n').split('\n')
        val header = ArrayList<String>()
        val chunks = ArrayList<Chunk>()
        var pending = ArrayList<String>()

        for (ln0 in lines) {
            val ln = ln0.trim()
            if (ln.isEmpty()) continue
            if (ln.startsWith("#")) {
                if (chunks.isEmpty() && pending.isEmpty() && PLAYLIST_TAGS.any { ln.startsWith(it) }) {
                    header.add(ln)
                } else {
                    pending.add(ln)
                }
            } else {
                chunks.add(Chunk(ArrayList(pending), ln))
                pending = ArrayList()
            }
        }
        val tail = ArrayList(pending)
        if (chunks.isEmpty()) return null

        // 每个分片“生效”的加密方式（KEY 声明后一直有效，直到下一个 KEY）
        val keyState = arrayOfNulls<String>(chunks.size)
        var curKey: String? = null
        for (i in chunks.indices) {
            for (t in chunks[i].tags) if (t.startsWith("#EXT-X-KEY")) curKey = t
            keyState[i] = curKey
        }

        // 正片的主 key：优先取“显式声明过的非明文 KEY”里出现次数最多的那条。
        // 广告块常把 KEY 改成 METHOD=NONE，若后面的正片没有重新声明，会错误地继承 NONE，
        // 这条主 key 就是用来兜底的。
        val declared = ArrayList<String>()
        for (c in chunks) for (t in c.tags) if (t.startsWith("#EXT-X-KEY")) declared.add(t)
        val nonNone = declared.filter { keyMethod(it) != "NONE" }
        val contentKey = (if (nonNone.isNotEmpty()) nonNone else declared)
            .groupingBy { it }.eachCount().maxByOrNull { it.value }?.key

        val hosts = chunks.map { rootDomain(host(abs(baseUrl, it.uri))) }
        val mainHost = hosts.filter { it.isNotEmpty() }.groupingBy { it }.eachCount()
            .maxByOrNull { it.value }?.key ?: ""
        val foreignCount = chunks.indices.count { hosts[it].isNotEmpty() && hosts[it] != mainHost }
        // 一半以上分片都在别的域名 → 是正常的多 CDN 分发，不做“异域即广告”处理
        val foreignHeavy = foreignCount * 2 >= chunks.size

        // 按 #EXT-X-DISCONTINUITY 切成“区域”，插播广告通常就是一个被夹住的独立区域
        val regionOf = IntArray(chunks.size)
        var rid = 0
        for (i in chunks.indices) {
            if (i > 0 && startsRegion(chunks[i].tags)) rid++
            regionOf[i] = rid
        }
        val regionDur = HashMap<Int, Double>()
        val regionHost = HashMap<Int, String>()
        val regionOwnKey = HashMap<Int, String>()
        for (i in chunks.indices) {
            val r = regionOf[i]
            regionDur[r] = (regionDur[r] ?: 0.0) + dur(chunks[i].tags)
            if (!regionHost.containsKey(r)) regionHost[r] = hosts[i]
            if (!regionOwnKey.containsKey(r)) {
                val own = chunks[i].tags.lastOrNull { it.startsWith("#EXT-X-KEY") }
                if (own != null) regionOwnKey[r] = own
            }
        }
        val mainRegion = regionDur.maxByOrNull { it.value }?.key ?: 0

        val drop = BooleanArray(chunks.size)
        val adHosts = LinkedHashSet<String>()
        val extra = cfg.extraHosts + cfg.keywords
        var inCue = false

        for (i in chunks.indices) {
            val tags = chunks[i].tags
            // 插播标记：#EXT-X-CUE-OUT 起、#EXT-X-CUE-IN 止，这中间的分片整段是广告；
            // CUE-IN 是“结束”标记，它所在的那一片是正片，不能连它一起删。
            val hasIn = tags.any {
                it.startsWith("#EXT-X-CUE-IN") ||
                    (it.startsWith("#EXT-X-DATERANGE") && it.contains("IN"))
            }
            if (hasIn) inCue = false
            val hasOut = tags.any {
                it.startsWith("#EXT-X-CUE-OUT") ||
                    (it.startsWith("#EXT-X-DATERANGE") && it.contains("OUT"))
            }
            if (hasOut) inCue = true

            var d = inCue
            if (uriIsAd(chunks[i].uri, extra)) d = true
            if (cfg.dropForeignHost && !foreignHeavy &&
                hosts[i].isNotEmpty() && hosts[i] != mainHost
            ) d = true
            if (d) {
                drop[i] = true
                if (hosts[i].isNotEmpty()) adHosts.add(hosts[i])
            }
        }

        // 区域级判定：独立的小区域，且与正片“域名不同”或“自己声明了不同的加密方式” → 判定为插播广告块。
        // 只在区域**自己声明过 KEY** 时才用“加密方式不同”这条，避免把继承来的 key 当成广告证据。
        if (!foreignHeavy) {
            for (r in regionDur.keys) {
                if (r == mainRegion) continue
                if ((regionDur[r] ?: 0.0) > MAX_AD_REGION_SEC) continue
                val hDiff = (regionHost[r] ?: "") != (regionHost[mainRegion] ?: "")
                val ownK = regionOwnKey[r]
                val kDiff = ownK != null && keyMethod(ownK) != keyMethod(contentKey)
                if (hDiff || kDiff) {
                    for (i in chunks.indices) {
                        if (regionOf[i] == r) {
                            drop[i] = true
                            if (hosts[i].isNotEmpty()) adHosts.add(hosts[i])
                        }
                    }
                }
            }
        }

        val kept = chunks.indices.count { !drop[it] }
        val removed = chunks.size - kept
        // 没有可删的、全删光了、或删掉一半以上 → 宁可不动，避免把能播的搞坏
        if (removed <= 0 || kept <= 0 || kept * 2 < chunks.size) return null

        // nys v1.13：删掉头部分片后，MEDIA-SEQUENCE / DISCONTINUITY-SEQUENCE 必须同步前移。
        // 否则清单里第一个分片的序号与实际不符，播放器会去按旧序号找分片——
        // 表现为起播位置不对、或播着播着提前结束 / 反复缓冲。
        val lead = chunks.indices.firstOrNull { !drop[it] } ?: chunks.size
        val seqOld = header.firstOrNull { it.startsWith("#EXT-X-MEDIA-SEQUENCE") }
            ?.substringAfter(':')?.trim()?.toIntOrNull()
        val dseqOld = header.firstOrNull { it.startsWith("#EXT-X-DISCONTINUITY-SEQUENCE") }
            ?.substringAfter(':')?.trim()?.toIntOrNull()
        val dDropped = chunks.indices.count { drop[it] && chunks[it].tags.any { t -> t.startsWith("#EXT-X-DISCONTINUITY") } }

        val out = StringBuilder()
        out.append("#EXTM3U\n")
        for (t in header) {
            if (t.startsWith("#EXTM3U")) continue
            if (t.startsWith("#EXT-X-MEDIA-SEQUENCE") && seqOld != null) {
                out.append("#EXT-X-MEDIA-SEQUENCE:").append(seqOld + lead).append('\n')
                continue
            }
            if (t.startsWith("#EXT-X-DISCONTINUITY-SEQUENCE") && dseqOld != null) {
                out.append("#EXT-X-DISCONTINUITY-SEQUENCE:").append(dseqOld + dDropped).append('\n')
                continue
            }
            out.append(t).append('\n')
        }

        var lastKey: String? = null
        for (i in chunks.indices) {
            if (drop[i]) continue
            // 分片自己声明的 KEY 优先；继承来的明文 KEY 用正片主 key 兜底
            var k: String? = chunks[i].tags.lastOrNull { it.startsWith("#EXT-X-KEY") }
            if (k == null) {
                val inh = keyState[i]
                k = if (inh != null && keyMethod(inh) == "NONE" &&
                    contentKey != null && keyMethod(contentKey) != "NONE"
                ) contentKey else inh
            }
            if (k != null) {
                val ka = absAttr(k, baseUrl)
                if (ka != lastKey) {
                    out.append(ka).append('\n')
                    lastKey = ka
                }
            }
            for (t in chunks[i].tags) {
                if (t.startsWith("#EXT-X-KEY")) continue
                if (cfg.dropSubtitles && t.startsWith("#EXT-X-MEDIA:TYPE=SUBTITLES")) continue
                out.append(absAttr(t, baseUrl)).append('\n')
            }
            out.append(abs(baseUrl, chunks[i].uri)).append('\n')
        }
        for (t in tail) {
            if (t.startsWith("#EXT-X-KEY")) continue
            if (cfg.dropSubtitles && t.startsWith("#EXT-X-MEDIA:TYPE=SUBTITLES")) continue
            out.append(absAttr(t, baseUrl)).append('\n')
        }
        return Result(out.toString(), kept, removed, adHosts)
    }

    // ===================== nys v1.13 新增：master 清单解析 / 重建 =====================
    /* 为什么必须做这件事：
       一条 master 清单里通常挂着好几档码率（BANDWIDTH 不同）。v1.12 的做法是
       只挑“码率最高的一条变体”去清洗，最后交给盒子的是一个固定的高码率清单，
       播放器再也无法按网络自动降档 —— 网络一抖就缓冲、卡顿。
       这里改为：把每一档变体分别清洗，再用原来的 STREAM-INF 属性重建 master，
       播放器的自适应码率照常工作。 */

    /** 解析 master：返回（头部标签行, 变体列表）。变体地址一律补成绝对地址。 */
    fun parseMaster(text: String, base: String): Pair<List<String>, List<Variant>> {
        val lines = text.replace("\r\n", "\n").replace('\r', '\n').split('\n')
        val header = ArrayList<String>()
        val variants = ArrayList<Variant>()
        var pending = ArrayList<String>()
        for (ln0 in lines) {
            val ln = ln0.trim()
            if (ln.isEmpty()) continue
            if (ln.startsWith("#")) {
                pending.add(ln)
                continue
            }
            val si = pending.indexOfFirst { it.startsWith("#EXT-X-STREAM-INF") }
            if (si >= 0) {
                // STREAM-INF 之前的标签（#EXTM3U / #EXT-X-VERSION / #EXT-X-MEDIA 等）归头部
                for (k in 0 until si) {
                    val t = pending[k]
                    if (t !in header) header.add(t)
                }
                variants.add(Variant(pending.subList(si, pending.size).toList(), abs(base, ln)))
            } else {
                // 没有 STREAM-INF 的裸行（少见）：标签仍归头部，避免丢掉头部信息
                for (t in pending) if (t !in header) header.add(t)
            }
            pending = ArrayList()
        }
        for (t in pending) if (t !in header) header.add(t)
        return header to variants
    }

    /** 用（可能已改写的）变体重建 master；header 与标签里的 URI= 一并补成绝对地址。 */
    fun buildMaster(
        header: List<String>, variants: List<Variant>, base: String, dropSubtitles: Boolean
    ): String {
        val sb = StringBuilder("#EXTM3U\n")
        for (t in header) {
            if (t.startsWith("#EXTM3U")) continue
            if (dropSubtitles && t.startsWith("#EXT-X-MEDIA") && t.contains("TYPE=SUBTITLES")) continue
            sb.append(absAttr(t, base)).append('\n')
        }
        for (v in variants) {
            for (t in v.tags) sb.append(absAttr(t, base)).append('\n')
            sb.append(v.url).append('\n')
        }
        return sb.toString()
    }
    // ==================================================================================
}
