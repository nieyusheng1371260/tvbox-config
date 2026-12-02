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
    private val scope = MainScope()
    private var currentList: List<Item> = emptyList()

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View = inflater.inflate(R.layout.fragment_text, container, false)

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        status = view.findViewById(R.id.tStatus)
        results = view.findViewById(R.id.tResults)
        val input = view.findViewById<EditText>(R.id.tInput)

        view.findViewById<Button>(R.id.tBtn).setOnClickListener {
            val t = input.text.toString().trim()
            if (t.isEmpty()) { setStatus("先输入剧名"); return@setOnClickListener }
            setStatus("正在找《$t》…")
            scope.launch { showRows(Api.search(t), t) }
        }
    }

    private fun setStatus(t: String) { if (isAdded) status.text = t }

    private suspend fun showRows(list: List<Item>, name: String) {
        val ctx = context ?: return
        currentList = list
        val show = if (list.isEmpty()) listOf(Item(name, "", "", "", "")) else list
        if (list.isEmpty()) setStatus("没找到，直接加进去（电视端会自己找）")
        else setStatus("找到 ${show.size} 个，点一下就能上看")
        results.removeAllViews()
        for (item in show) {
            val v = LayoutInflater.from(ctx).inflate(R.layout.item_row, results, false)
            v.findViewById<TextView>(R.id.rowName).text = item.name
            v.findViewById<TextView>(R.id.rowRemarks).text = item.remarks
            val img = v.findViewById<ImageView>(R.id.rowImg)
            scope.launch {
                val url = item.pic.ifEmpty { Api.detailPic(item.cms, item.sid) }
                if (url.isNotEmpty() && isAdded) {
                    val bmp = Cfg.fetchBitmap(url)
                    if (bmp != null) img.setImageBitmap(bmp)
                }
            }
            v.setOnClickListener { onPick(item) }
            results.addView(v)
        }
    }

    private fun onPick(item: Item) {
        setStatus("正在解析《${item.name}》…")
        scope.launch {
            var pinned = Api.resolveBest(item.name, currentList)
            if (pinned == null) pinned = Api.resolveBest(item.name, Api.search(item.name))
            if (pinned == null) { setStatus("没找到能直接播的源，换个剧试试"); return@launch }
            setStatus("正在把《${pinned.name}》加入首页…")
            val err = Api.pushFast(pinned)
            val err2 = Api.push(
                Cfg.getToken(requireContext()),
                Cfg.getOwner(requireContext()),
                Cfg.getRepo(requireContext()),
                pinned
            )
            if (err == null) {
                setStatus("✅ 已加入！最多等 1 分钟，重开电视 App 就是《${pinned.name}》")
                results.removeAllViews()
            } else {
                setStatus("加入失败：$err${if (err2 != null) " / $err2" else ""}")
            }
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        scope.cancel()
    }
}
