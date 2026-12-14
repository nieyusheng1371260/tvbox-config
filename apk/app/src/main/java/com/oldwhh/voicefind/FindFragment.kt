package com.oldwhh.voicefind

import android.Manifest
import android.content.pm.PackageManager
import android.os.Bundle
import android.view.LayoutInflater
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.fragment.app.Fragment
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

class FindFragment : Fragment() {

    private lateinit var status: TextView
    private lateinit var results: LinearLayout
    private lateinit var wave: WaveView
    private lateinit var searching: View
    private lateinit var searchingText: TextView
    private val recorder = WavRecorder()
    private val scope = MainScope()
    private var pressing = false
    private var currentList: List<Item> = emptyList()

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View = inflater.inflate(R.layout.fragment_find, container, false)

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        status = view.findViewById(R.id.status)
        results = view.findViewById(R.id.results)
        wave = view.findViewById(R.id.wave)
        searching = view.findViewById(R.id.searching)
        searchingText = view.findViewById(R.id.searchingText)

        setStatusAnim("按住按钮说话")

        if (ContextCompat.checkSelfPermission(requireContext(), Manifest.permission.RECORD_AUDIO)
            != PackageManager.PERMISSION_GRANTED
        ) {
            ActivityCompat.requestPermissions(
                requireActivity(), arrayOf(Manifest.permission.RECORD_AUDIO), 1
            )
        }

        view.findViewById<Button>(R.id.mic).setOnTouchListener { _, e ->
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> { pressing = true; startRec(); true }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    if (pressing) { pressing = false; stopRec() }
                    true
                }
                else -> false
            }
        }
    }

    override fun onRequestPermissionsResult(
        code: Int, perms: Array<out String>, grant: IntArray
    ) {
        if (grant.isNotEmpty() && grant[0] == PackageManager.PERMISSION_GRANTED) setStatusAnim("可以说话了")
        else setStatusAnim("没有麦克风权限")
    }

    private fun setStatusAnim(t: String) {
        if (!isAdded) return
        status.text = t
        status.alpha = 0f
        status.scaleX = 0.6f
        status.scaleY = 0.6f
        status.animate().alpha(1f).scaleX(1f).scaleY(1f).setDuration(280).start()
    }

    private fun showSearching(t: String) {
        searchingText.text = t
        if (searching.visibility != View.VISIBLE) {
            searching.visibility = View.VISIBLE
            searching.alpha = 0f
            searching.animate().alpha(1f).setDuration(200).start()
        }
    }

    private fun hideSearching() {
        searching.animate().alpha(0f).setDuration(180).withEndAction {
            searching.visibility = View.GONE
        }.start()
    }

    private fun startRec() {
        if (Cfg.getKey(requireContext()).isEmpty()) { setStatusAnim("先去“设置”页填通义千问 key"); return }
        try {
            wave.visibility = View.VISIBLE
            wave.alpha = 0f
            wave.animate().alpha(1f).setDuration(200).start()
            wave.start()
            recorder.start()
            setStatusAnim("请说话…")
        } catch (e: Exception) {
            setStatusAnim("打不开麦克风：" + e.message)
        }
    }

    private fun stopRec() {
        wave.stop()
        wave.animate().alpha(0f).setDuration(200).withEndAction { wave.visibility = View.GONE }.start()
        showSearching("正在听懂…")
        val wav = recorder.stop()
        if (wav.size < 1000) { hideSearching(); setStatusAnim("没录到声音，再试一次"); return }
        scope.launch {
            try {
                Cfg.syncAdBlock(requireContext())   // nys: 搜索前套用最新去广告黑名单
                val (name, hint) = Api.qwenVoiceToName(Cfg.getKey(requireContext()), wav)
                if (name.isEmpty()) { hideSearching(); setStatusAnim("没听出来，再说一次吧"); return@launch }
                showSearching("正在找《$name》…")
                val list = Api.search(name)
                currentList = list
                hideSearching()
                setStatusAnim(if (list.isEmpty()) "没找到，换个说法" else "找到了！点一张就能上看")
                showRows(list, name, hint)
            } catch (e: Exception) {
                hideSearching(); setStatusAnim("识别失败：" + e.message)
            }
        }
    }

    private fun searchAndShow(text: String) { /* 打字页用，这里留空 */ }

    private suspend fun showRows(list: List<Item>, name: String, hint: String) {
        val ctx = context ?: return
        results.removeAllViews()
        val show = if (list.isEmpty()) listOf(Item(name, "", "", "", "")) else list
        for ((i, item) in show.withIndex()) {
            val v = LayoutInflater.from(ctx).inflate(R.layout.item_row, results, false)
            v.findViewById<TextView>(R.id.rowName).text = item.name
            v.findViewById<TextView>(R.id.rowRemarks).text = item.remarks
            val img = v.findViewById<ImageView>(R.id.rowImg)
            scope.launch {
                val url = item.pic.ifEmpty { Api.detailPic(item.cms, item.sid) }
                var bmp = if (url.isNotEmpty() && isAdded) Cfg.poster(ctx, url, item.sid.ifEmpty { item.name }, item.cms, item.sid) else null
                // 这张图床挂了 → 同一部剧换个源要张海报
                if (bmp == null && isAdded) {
                    for (alt in show.filter { it.sid.isNotEmpty() && it.sid != item.sid }.take(4)) {
                        val b = Cfg.poster(ctx, "", item.sid.ifEmpty { item.name }, alt.cms, alt.sid)
                        if (b != null) { bmp = b; break }
                    }
                }
                if (bmp != null) img.setImageBitmap(bmp)
            }
            v.alpha = 0f
            v.translationY = 90f
            v.setOnClickListener { onPick(item) }
            results.addView(v)
            v.animate().alpha(1f).translationY(0f).setDuration(380)
                .setStartDelay(i * 90L).start()
        }
        autoPushFirst(show)
    }

    /** 自动把第一个能直接播的结果推到电视首页（老人不用选） */
    private fun autoPushFirst(list: List<Item>) {
        val first = list.firstOrNull { it.sid.isNotEmpty() } ?: return
        setStatusAnim("正在把《${first.name}》放到首页…")
        scope.launch {
            var pinned = Api.resolveBest(first.name, currentList)
            if (pinned == null) pinned = Api.resolveBest(first.name, Api.search(first.name))
            if (pinned == null) { setStatusAnim("《${first.name}》没找到能直接播的源"); return@launch }
            showSearching("正在放入首页…")
            val err = Api.pushFast(pinned)
            hideSearching()
            setStatusAnim(if (err == null) "✅ 已放到首页：《${pinned.name}》" + Api.lastAdFilterInfo
            else "加入失败：$err")
        }
    }

    /** 点一下：先把剧解析好（详情/海报/直连播放源），再推到首页第一 */
    private fun onPick(item: Item) {
        setStatusAnim("正在解析《${item.name}》…")
        scope.launch {
            var pinned = Api.resolveBest(item.name, currentList)
            if (pinned == null) pinned = Api.resolveBest(item.name, Api.search(item.name))
            if (pinned == null) { setStatusAnim("没找到能直接播的源，换个剧试试"); return@launch }
            showSearching("正在把《${pinned.name}》加入首页…")
            val err = Api.pushFast(pinned)
            val err2 = Api.push(
                Cfg.getToken(requireContext()),
                Cfg.getOwner(requireContext()),
                Cfg.getRepo(requireContext()),
                pinned
            )
            hideSearching()
            if (err == null) {
                setStatusAnim("✅ 已加入！重开电视 App 就是《${pinned.name}》" + Api.lastAdFilterInfo)
                results.removeAllViews()
            } else {
                setStatusAnim("加入失败：$err${if (err2 != null) " / $err2" else ""}")
            }
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        scope.cancel()
        try { recorder.stop() } catch (e: Exception) {}
    }
}
