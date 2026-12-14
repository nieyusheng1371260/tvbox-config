package com.oldwhh.voicefind

import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.CheckBox
import android.widget.EditText
import android.widget.Toast
import androidx.fragment.app.Fragment
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

class SettingsFragment : Fragment() {

    private val scope = MainScope()

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View = inflater.inflate(R.layout.fragment_settings, container, false)

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        val ctx = requireContext()
        val qkey = view.findViewById<EditText>(R.id.qkey)
        val gtoken = view.findViewById<EditText>(R.id.gtoken)
        val owner = view.findViewById<EditText>(R.id.owner)
        val repo = view.findViewById<EditText>(R.id.repo)

        qkey.setText(Cfg.getKey(ctx))
        gtoken.setText(Cfg.getToken(ctx).takeIf { it != defaultToken(ctx) } ?: "")
        owner.setText(Cfg.getOwner(ctx))
        repo.setText(Cfg.getRepo(ctx))

        qkey.setOnFocusChangeListener { _, _ -> Cfg.save(ctx, "qkey", qkey.text.toString()) }
        gtoken.setOnFocusChangeListener { _, _ -> Cfg.save(ctx, "gtoken", gtoken.text.toString().trim()) }
        owner.setOnFocusChangeListener { _, _ -> Cfg.save(ctx, "owner", owner.text.toString()) }
        repo.setOnFocusChangeListener { _, _ -> Cfg.save(ctx, "repo", repo.text.toString()) }

        // ===== nys 去广告配置字段（新增） =====
        val adEnable = view.findViewById<CheckBox>(R.id.adEnable)
        val adBlock = view.findViewById<EditText>(R.id.adBlock)
        adEnable.isChecked = Cfg.isAdBlockEnabled(ctx)
        adBlock.setText(Cfg.adBlockRaw(ctx))
        adEnable.setOnCheckedChangeListener { _, on ->
            Cfg.setAdBlockEnabled(ctx, on)
            Cfg.syncAdBlock(ctx)
        }
        adBlock.setOnFocusChangeListener { _, _ ->
            Cfg.saveAdBlock(ctx, adBlock.text.toString())
            Cfg.syncAdBlock(ctx)
        }

        // nys: m3u8 分片去广告（推到电视首页前，先把广告分片切掉）
        val adM3u8 = view.findViewById<CheckBox>(R.id.adM3u8)
        val adSubs = view.findViewById<CheckBox>(R.id.adSubs)
        val adAbr = view.findViewById<CheckBox>(R.id.adAbr)
        val adKw = view.findViewById<EditText>(R.id.adKw)
        adM3u8.isChecked = Cfg.isAdM3u8Enabled(ctx)
        adSubs.isChecked = Cfg.isAdSubsDrop(ctx)
        adAbr.isChecked = Cfg.isAdAbr(ctx)
        adKw.setText(Cfg.adM3u8Raw(ctx))
        adM3u8.setOnCheckedChangeListener { _, on ->
            Cfg.setAdM3u8Enabled(ctx, on)
            Cfg.syncAdBlock(ctx)
        }
        adSubs.setOnCheckedChangeListener { _, on ->
            Cfg.setAdSubsDrop(ctx, on)
            Cfg.syncAdBlock(ctx)
        }
        // nys v1.13：保留多码率开关（治“播放缓冲、卡顿”的主开关）
        adAbr.setOnCheckedChangeListener { _, on ->
            Cfg.setAdAbr(ctx, on)
            Cfg.syncAdBlock(ctx)
        }
        adKw.setOnFocusChangeListener { _, _ ->
            Cfg.saveAdM3u8Kw(ctx, adKw.text.toString())
            Cfg.syncAdBlock(ctx)
        }
        // =====================================

        view.findViewById<View>(R.id.resetBtn).setOnClickListener {
            ctx.getSharedPreferences("voice", android.content.Context.MODE_PRIVATE)
                .edit().clear().commit()
            Toast.makeText(ctx, "已恢复默认，正在从云端拉取…", Toast.LENGTH_SHORT).show()
            scope.launch {
                Cfg.loadRemote(ctx, force = true)   // 强制重新拉两个 key
                if (isAdded) {
                    qkey.setText(Cfg.getKey(ctx))
                    gtoken.setText("")
                    owner.setText(Cfg.getOwner(ctx))
                    repo.setText(Cfg.getRepo(ctx))
                    // nys: 恢复默认后，去广告字段也要跟着回到默认值并同步
                    adEnable.isChecked = Cfg.isAdBlockEnabled(ctx)
                    adBlock.setText(Cfg.adBlockRaw(ctx))
                    adM3u8.isChecked = Cfg.isAdM3u8Enabled(ctx)
                    adSubs.isChecked = Cfg.isAdSubsDrop(ctx)
                    adAbr.isChecked = Cfg.isAdAbr(ctx)
                    adKw.setText(Cfg.adM3u8Raw(ctx))
                    Cfg.syncAdBlock(ctx)
                    Toast.makeText(ctx, "已恢复默认配置", Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    /** 判断当前 token 是否就是打包进去的默认值 */
    private fun defaultToken(ctx: android.content.Context): String = try {
        ctx.assets.open("token.txt").bufferedReader().use { it.readText().trim() }
    } catch (e: Exception) {
        ""
    }

    override fun onDestroy() {
        super.onDestroy()
        scope.cancel()
    }
}
