package com.oldwhh.voicefind

import android.os.Bundle
import androidx.appcompat.app.AppCompatActivity
import androidx.fragment.app.Fragment
import androidx.viewpager2.adapter.FragmentStateAdapter
import androidx.viewpager2.widget.ViewPager2
import com.google.android.material.tabs.TabLayout
import com.google.android.material.tabs.TabLayoutMediator
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

class MainActivity : AppCompatActivity() {

    private val scope = MainScope()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        com.oldwhh.voicefind.Oss.init(this)

        val pager = findViewById<ViewPager2>(R.id.pager)
        pager.adapter = object : FragmentStateAdapter(this) {
            override fun getItemCount() = 3
            override fun createFragment(position: Int): Fragment = when (position) {
                0 -> FindFragment()
                1 -> TextFragment()
                else -> SettingsFragment()
            }
        }
        val tabs = findViewById<TabLayout>(R.id.tabs)
        TabLayoutMediator(tabs, pager) { tab, pos ->
            tab.text = when (pos) {
                0 -> "找剧"
                1 -> "打字"
                else -> "设置"
            }
        }.attach()

        // 启动时静默拉取远程配置（换 key 只改仓库文件即可）
        Cfg.syncAdBlock(this)   // nys: 先套用本机已存的去广告黑名单
        scope.launch { Cfg.loadRemote(this@MainActivity) }
    }

    override fun onDestroy() {
        super.onDestroy()
        scope.cancel()
    }
}
