package com.oldwhh.voicefind

import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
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
