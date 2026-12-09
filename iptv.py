# -*- coding: utf-8 -*-
"""直播源聚合：抓公开源 → 分类 → 出两份成品 m3u（家人版 / 自己版）。"""

import json
import re
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import build

# 分类关键词（顺序即优先级）
CAT_RULES = [
    ("戏曲", ["戏曲", "梨园", "越剧", "豫剧", "曲剧", "黄梅戏", "评剧", "秦腔", "川剧",
             "粤剧", "沪剧", "锡剧", "梆子", "晋剧", "二人台", "秧歌戏", "茶戏", "庐剧",
             "歌仔戏", "高甲戏", "莆仙戏", "潮剧", "滇剧", "黔剧", "淮剧", "扬剧", "越调",
             "河南台戏曲", "梨园春"]),
    ("日本", ["nhk", "ntv", "日テレ", "テレビ", "tbs", "フジ", "富士", "朝日",
             "東京", "tokyo mx", "放送", "読売", "animax", "at-x", "bs11", "bs日",
             "bs朝日", "bs-tbs", "bs富士", "bsプレミアム", "時代劇", "ドラマ", "忍者",
             "日本"]),
    ("韩国", ["kbs", "mbc", "sbs", "tvn", "jtbc", "ocn", "tooniverse", "韩国",
             "朝鲜", "한국", "채널"]),
    ("动画", ["animax", "at-x", "bs11", "tooniverse", "cartoon", "nickelodeon",
             "disney", "少儿", "动画", "卡酷", "金鹰", "哈哈", "炫动"]),
    ("央视", ["cctv", "央视频", "中国中央电视台", "cgtn", "4k央视"]),
    ("卫视", ["卫视", "湖南", "东方", "浙江卫视", "江苏", "北京卫视", "广东卫视", "深圳卫视",
             "山东卫视", "天津卫视", "安徽卫视", "江西卫视", "四川卫视", "重庆卫视", "云南卫视",
             "贵州卫视", "广西卫视", "海南卫视", "湖北卫视", "河南卫视", "河北卫视", "山西卫视",
             "陕西卫视", "甘肃卫视", "宁夏卫视", "青海卫视", "新疆卫视", "西藏卫视", "内蒙古卫视",
             "辽宁卫视", "吉林卫视", "黑龙江卫视", "福建卫视", "东南卫视", "旅游卫视", "三沙卫视"]),
    ("地方", ["地方", "都市", "生活", "公共", "影视", "文艺", "娱乐", "新农村",
             "教育", "少儿", "市民", "民生"]),
    ("港台", ["凤凰", "翡翠", "tvb", "中天", "东森", "三立", "民视", "八大", "华视", "台视",
             "中视", "公视", "年代", "星空", "嘉禾", "卫视中文", "有线", "now", "香港", "台湾",
             "澳门", "澳亚", "华语", "东风", "纬来", "靖天", "爱尔达", "非凡"]),
    ("体育", ["体育", "足球", "f1", "nba", "cba", "欧冠", "英超", "西甲", "意甲", "德甲", "法甲",
              "中超", "国足", "足协杯", "国少","国青","国奥","世界杯","世预","苏超","粤超","村超","亚洲杯",
              "亚运","竞赛","CCTV-5","CCTV-16","CCTV-5+","五星体育","北京体育", "山东体育","文体","劲爆",
              "搏击", "台球", "围棋", "网球", "排球", "乒乓"]),
    ("海外", ["cnn", "bbc", "nhk", "半岛", "al jazeera", "fox", "nbc", "cbs", "abc", "sky",
             "dw", "france", "rtl", "tv5", "rai", "tve", "ktv", "arirang", "jtbc", "mbc", "sbs",
             "国家地理", "探索", "discovery", "动物星球", "tvn", "ocn", "hbo asia", "axn",
             "animax", "nick", "disney", "bbc earth", "cnbc", "bloomberg", "euronews"]),
    ("付费", ["hbo", "showtime", "starz", "cinemax", "sky cinema", "amc", "fox movie",
             "tvn movies", "卫视卡式", "chc", "电影"]),
    ("广播音乐", ["音乐", "广播", "电台", "之声", "fm", "am", "radio", "kpop", "mtv"]),
    ("4K", ["4k", "8k", "超高清"]),
    ("其他", []),
]

def parse_extinf(ln):
    attrs = dict(re.findall(r'([a-zA-Z-]+)="([^"]*)"', ln))
    name = ln.split(",", 1)[1].strip() if "," in ln else ""
    return {"name": name, "group": attrs.get("group-title", ""),
            "tvg": attrs.get("tvg-id", ""), "logo": attrs.get("tvg-logo", "")}


def parse_m3u(text):
    out, cur = [], None
    for ln in text.splitlines():
        ln = ln.strip()
        if ln.startswith("#EXTINF"):
            cur = parse_extinf(ln)
        elif ln and not ln.startswith("#") and cur:
            cur["url"] = ln
            out.append(cur)
            cur = None
    return out


def parse_txt(text):
    out, group = [], ""
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        if "#" in ln and ln.endswith("#") and "," not in ln:
            group = ln.replace("#", "").strip()
            continue
        if "," in ln and ln.split(",", 1)[1].startswith(("http://", "https://", "rtmp://")):
            name, url = ln.split(",", 1)
            out.append({"name": name.strip(), "group": group, "tvg": "", "logo": "",
                        "url": url.strip()})
    return out


def fetch(url):
    try:
        return build.fetch(url, timeout=20, retries=1).decode("utf-8", "ignore")
    except Exception:
        return ""


def load_upstreams():
    p = build.ROOT / "iptv-upstreams.txt"
    if not p.exists():
        return []
    return [l.strip() for l in p.read_text(encoding="utf-8").splitlines()
            if l.strip() and not l.strip().startswith("#")]


def classify(name, group=""):
    t = (name + " " + group).lower()
    for cat, kws in CAT_RULES:
        if cat == "其他":
            continue
        if any(k.lower() in t for k in kws):
            return cat
    return "其他"


def collect():
    urls = load_upstreams()
    texts = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for r in ex.map(fetch, urls):
            if r:
                texts.append(r)
    chans, seen = [], set()
    for t in texts:
        items = parse_m3u(t) if "#EXTM3U" in t or "#EXTINF" in t else parse_txt(t)
        for it in items:
            n = re.sub(r"\s+", "", it["name"])
            if not n or n in seen:
                continue
            seen.add(n)
            it["cat"] = classify(it["name"], it["group"])
            chans.append(it)
    order = [c for c, _ in CAT_RULES]
    chans.sort(key=lambda c: (order.index(c["cat"]) if c["cat"] in order else 99,
                              c["name"]))
    return chans, len(urls), len(texts)


def render(chans, cats=None):
    out = ['#EXTM3U url-tvg="https://epg.112114.xyz/,%s"' % "直播"]
    for c in chans:
        if cats and c["cat"] not in cats:
            continue
        attrs = f'tvg-id="{c["tvg"]}"' if c["tvg"] else 'tvg-id=""'
        logo = f'tvg-logo="{c["logo"]}"' if c["logo"] else 'tvg-logo=""'
        out.append(f'#EXTINF:-1 {attrs} {logo} group-title="{c["cat"]}",{c["name"]}')
        out.append(c["url"])
    return "\n".join(out)


# 固定生成文件到项目根目录，和你的tvbox-config仓库根目录完全匹配
# 修改函数定义，增加 outdir 参数，并设置默认值为当前目录
def run(outdir=None):
    # 如果未传入目录，则默认使用脚本所在目录
    if outdir is None:
        outdir = Path(__file__).parent.resolve()
    else:
        # 确保传入的是 Path 对象
        outdir = Path(outdir)
    
    # 确保目录存在
    outdir.mkdir(parents=True, exist_ok=True)
    
    try:
        chans, n_url, n_ok = collect()
        me = render(chans)
        
        # 在指定目录下生成文件
        target_file = outdir / "iptv-self.m3u"
        target_file.write_text(me, encoding="utf-8")
        
        print(f"[iptv] 文件已生成: {target_file.resolve()}")
        print(f"[iptv] 源 {n_url} 个（成功 {n_ok}）→ 频道 {len(chans)}；"
              f"自己版 {me.count('#EXTINF')}")
              
    except Exception as e:
        print(f"[iptv] 生成失败: {e}")
        raise


if __name__ == "__main__":
    run(build.DIST)
