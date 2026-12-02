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
            doSearch(t)
        }
    }

    private fun setStatus(t: String) { if (isAdded) status.text = t }

    private fun doSearch(text: String) {
        setStatus("正在找《$text》…")
        scope.launch {
            val list = Api.search(text)
            val show = if (list.isEmpty()) listOf(Item(text, "", "", "", "")) else list
            if (list.isEmpty()) setStatus("没找到，直接加进去（电视端会自己找）")
            else setStatus("找到 ${show.size} 个，点一下就能上看")
            results.removeAllViews()
            val ctx = context ?: return@launch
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
                v.setOnClickListener { push(item) }
                results.addView(v)
            }
        }
    }

    private fun push(item: Item) {
        if (Cfg.getToken(requireContext()).isEmpty()) {
            setStatus("先去“设置”页填 GitHub Token"); return
        }
        setStatus("正在加入首页…")
        scope.launch {
            val err = Api.push(
                Cfg.getToken(requireContext()),
                Cfg.getOwner(requireContext()),
                Cfg.getRepo(requireContext()),
                item
            )
            if (err == null) {
                setStatus("✅ 已加入！到电视上重新打开 App，第一个就是它")
                results.removeAllViews()
            } else {
                setStatus("加入失败：$err")
            }
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        scope.cancel()
    }
}
