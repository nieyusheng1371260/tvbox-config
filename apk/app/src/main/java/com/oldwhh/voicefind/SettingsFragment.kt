package com.oldwhh.voicefind

import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import androidx.fragment.app.Fragment

class SettingsFragment : Fragment() {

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
        gtoken.setText(Cfg.getToken(ctx))
        owner.setText(Cfg.getOwner(ctx))
        repo.setText(Cfg.getRepo(ctx))

        qkey.setOnFocusChangeListener { _, _ -> Cfg.save(ctx, "qkey", qkey.text.toString()) }
        gtoken.setOnFocusChangeListener { _, _ -> Cfg.save(ctx, "gtoken", gtoken.text.toString()) }
        owner.setOnFocusChangeListener { _, _ -> Cfg.save(ctx, "owner", owner.text.toString()) }
        repo.setOnFocusChangeListener { _, _ -> Cfg.save(ctx, "repo", repo.text.toString()) }
    }
}
