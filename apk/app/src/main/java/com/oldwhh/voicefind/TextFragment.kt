package com.oldwhh.voicefind

import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import androidx.fragment.app.Fragment
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/** 打字找剧 */
class TextFragment : Fragment() {

    private lateinit var status: TextView
    private lateinit var results: LinearLayout
    private lateinit var searching: View
    private val scope = MainScope()
    private var currentList: List<Item> = emptyList()

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View = inflater.inflate(R.layout.fragment_text, container, false)

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        status = view.findViewById(R.id.tStatus)
        results = view.findViewById(R.id.tResults)
        searching = view.findViewById(R.id.tSearching)
        val input = view.findViewById<EditText>(R.id.tInput)

        setStatusAnim("输入剧名，点下面按钮")
        view.findViewById<Button>(R.id.tBtn).setOnClickListener {
            val t = input.text.toString().trim()
            if (t.isEmpty()) { setStatusAnim("先输入剧名"); return@setOnClickListener }
            doSearch(t)
        }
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
        (searching.findViewById<TextView>(R.id.tSearchingText)).text = t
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

    private fun doSearch(text: String) {
        showSearching("正在找《$text》…")
        scope.launch {
            Cfg.syncAdBlock(requireContext())   // nys: 搜索前套用最新去广告黑名单
            val list = Api.search(text)
            currentList = list
            hideSearching()
            setStatusAnim(if (list.isEmpty()) "没找到，换个说法" else "找到了！点一张就能上看")
            showRows(list, text)
        }
    }

    private suspend fun showRows(list: List<Item>, name: String) {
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
            setStatusAnim(if (err == null) "✅ 已放到首页：《${pinned.name}》" + Api.lastAdFilterInfo else "加入失败：$err")
        }
    }

    private fun onPick(item: Item) {
        setStatusAnim("正在解析《${item.name}…")
        scope.launch {
            var pinned = Api.resolveBest(item.name, currentList)
            if (pinned == null) pinned = Api.resolveBest(item.name, Api.search(item.name))
            if (pinned == null) { setStatusAnim("没找到能直接播的源，换个剧试试"); return@launch }
            showSearching("正在把《${pinned.name}》放到首页…")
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
    }
}
