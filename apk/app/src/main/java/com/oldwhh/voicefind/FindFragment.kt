package com.oldwhh.voicefind

import android.Manifest
import android.content.pm.PackageManager
import android.os.Bundle
import android.view.LayoutInflater
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.Button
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
        setStatus("按住按钮说话")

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
        if (grant.isNotEmpty() && grant[0] == PackageManager.PERMISSION_GRANTED) setStatus("可以说话了")
        else setStatus("没有麦克风权限")
    }

    private fun setStatus(t: String) { if (isAdded) status.text = t }

    private fun startRec() {
        if (Cfg.getKey(requireContext()).isEmpty()) { setStatus("先去“设置”页填通义千问 key"); return }
        try { recorder.start(); setStatus("请说话…") } catch (e: Exception) {
            setStatus("打不开麦克风：" + e.message)
        }
    }

    private fun stopRec() {
        setStatus("识别中…")
        val wav = recorder.stop()
        if (wav.size < 1000) { setStatus("没录到声音，再试一次"); return }
        scope.launch {
            try {
                val (name, hint) = Api.qwenVoiceToName(Cfg.getKey(requireContext()), wav)
                if (name.isEmpty()) { setStatus("没听出来，再说一次吧"); return@launch }
                setStatus("正在找《$name》…")
                showRows(Api.search(name), name, hint)
            } catch (e: Exception) { setStatus("识别失败：" + e.message) }
        }
    }

    private fun searchAndShow(text: String) {
        setStatus("正在找《$text》…")
        scope.launch { showRows(Api.search(text), text, "") }
    }

    private suspend fun showRows(list: List<Item>, name: String, hint: String) {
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

    /** 点一下：先把剧解析好（详情/海报/直连播放源），再推到首页第一 */
    private fun onPick(item: Item) {
        setStatus("正在解析《${item.name}》…")
        scope.launch {
            var pinned = Api.resolveBest(item.name, currentList)
            if (pinned == null) pinned = Api.resolveBest(item.name, Api.search(item.name))
            if (pinned == null) {
                setStatus("没找到能直接播的源，换个说法或换部剧试试"); return@launch
            }
            setStatus("正在把《${pinned.name}》加入首页…")
            val err = Api.pushFast(pinned)          // 先写 OSS（秒级）
            val err2 = Api.push(
                Cfg.getToken(requireContext()),
                Cfg.getOwner(requireContext()),
                Cfg.getRepo(requireContext()),
                pinned
            )                                        // 再写 GitHub（备份/全量重建）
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
        try { recorder.stop() } catch (e: Exception) {}
    }
}
