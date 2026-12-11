
import re
import os
import sys
import time
import hashlib
import subprocess
import requests
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Dict, Optional, Tuple
from urllib.parse import urlparse

# ================= 配置区域 =================

ROOT_DIR = Path(__file__).parent
UPSTREAM_FILE = ROOT_DIR / "iptv-upstreams.txt"
DIST_DIR = ROOT_DIR / "dist"
OUTPUT_FILE = DIST_DIR / "iptv-zy.m3u8"

# 每个归一化频道最多保留几条线路

MAX_PER_CHANNEL = 6

# 可用性探测并发数

PROBE_WORKERS = 20

# 探测超时(秒)

PROBE_TIMEOUT = 5

# 是否开启可用性探测（调试时可关，关闭则仅做格式清洗）

ENABLE_PROBE = True

# 允许的协议（TVBox/影视仓最佳实践：仅保留 HTTP/HTTPS）

ALLOWED_SCHEMES = ("http", "https")

CAT_RULES = [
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
              "中超", "国足", "足协杯", "国少", "国青", "国奥", "世界杯", "世预", "苏超", "粤超", "村超",
              "亚洲杯", "亚运", "竞赛", "cctv-5", "cctv-16", "cctv-5+", "五星体育", "北京体育",
              "山东体育", "文体", "劲爆", "搏击", "台球", "围棋", "网球", "排球", "乒乓"]),
    ("海外", ["cnn", "bbc", "nhk", "半岛", "al jazeera", "fox", "nbc", "cbs", "abc", "sky",
             "dw", "france", "rtl", "tv5", "rai", "tve", "ktv", "arirang", "jtbc", "mbc", "sbs",
             "国家地理", "探索", "discovery", "动物星球", "tvn", "ocn", "hbo asia", "axn",
             "animax", "nick", "disney", "bbc earth", "cnbc", "bloomberg", "euronews"]),
    ("戏曲", ["戏曲", "梨园", "越剧", "豫剧", "曲剧", "黄梅戏", "评剧", "秦腔", "川剧",
             "粤剧", "沪剧", "锡剧", "梆子", "晋剧", "二人台", "秧歌戏", "茶戏", "庐剧",
             "歌仔戏", "高甲戏", "莆仙戏", "潮剧", "滇剧", "黔剧", "淮剧", "扬剧", "越调",
             "河南台戏曲", "梨园春"]),
    ("日本", ["nhk", "ntv", "日テレ", "テレビ", "tbs", "フジ", "富士", "朝日",
             "東京", "tokyo mx", "放送", "読売", "animax", "at-x", "bs11", "bs日",
             "bs朝日", "bs-tbs", "bs富士", "bsプレミアム", "時代劇", "ドラマ", "忍者", "日本"]),
    ("韩国", ["kbs", "mbc", "sbs", "tvn", "jtbc", "ocn", "tooniverse", "韩国", "朝鲜", "한국", "채널"]),
    ("动画", ["animax", "at-x", "bs11", "tooniverse", "cartoon", "nickelodeon",
             "disney", "少儿", "动画", "卡酷", "金鹰", "哈哈", "炫动"]),
    ("付费", ["hbo", "showtime", "starz", "cinemax", "sky cinema", "amc", "fox movie",
             "tvn movies", "卫视卡式", "chc", "电影"]),
    ("广播音乐", ["音乐", "广播", "电台", "之声", "fm", "am", "radio", "kpop", "mtv"]),
    ("4K", ["4k", "8k", "超高清"]),
    ("其他", []),
]

# 别名映射（去重 key 统一，不再重复写）

ALIAS_MAP = {
    # 央视
    "cctv1": "cctv1", "cctv1综合": "cctv1", "央视一套": "cctv1", "中央一套": "cctv1",
    "cctv2": "cctv2", "央视二套": "cctv2", "财经": "cctv2",
    "cctv3": "cctv3", "央视三套": "cctv3", "综艺": "cctv3",
    "cctv4": "cctv4", "央视四套": "cctv4", "中文国际": "cctv4",
    "cctv5": "cctv5", "央视五套": "cctv5", "体育": "cctv5",
    "cctv5plus": "cctv5plus", "cctv5+": "cctv5plus", "央视五+": "cctv5plus", "体育赛事": "cctv5plus",
    "cctv6": "cctv6", "央视六套": "cctv6", "电影": "cctv6",
    "cctv7": "cctv7", "央视七套": "cctv7", "国防军事": "cctv7",
    "cctv8": "cctv8", "央视八套": "cctv8", "电视剧": "cctv8",
    "cctv9": "cctv9", "央视九套": "cctv9", "纪录": "cctv9",
    "cctv10": "cctv10", "央视十套": "cctv10", "科教": "cctv10",
    "cctv11": "cctv11", "央视十一套": "cctv11",
    "cctv12": "cctv12", "央视十二套": "cctv12", "社会与法": "cctv12",
    "cctv13": "cctv13", "央视十三套": "cctv13", "新闻": "cctv13",
    "cctv14": "cctv14", "央视十四套": "cctv14", "农村": "cctv14",
    "cctv15": "cctv15", "央视十五套": "cctv15", "音乐": "cctv15",
    "cctv16": "cctv16", "央视十六套": "cctv16", "奥林匹克": "cctv16",
    "cctv17": "cctv17", "央视十七套": "cctv17", "农业农村": "cctv17",
    "cctv世界地理": "cctv世界地理", "世界地理": "cctv世界地理",
    "cctv怀旧剧场": "cctv怀旧剧场", "怀旧剧场": "cctv怀旧剧场",
    "cctv第一剧场": "cctv第一剧场", "第一剧场": "cctv第一剧场",
    "cctv风云剧场": "cctv风云剧场", "风云剧场": "cctv风云剧场",
    # 卫视
    "hunan": "湖南卫视", "湖南卫视": "湖南卫视", "芒果tv": "湖南卫视",
    "zhejiang": "浙江卫视", "浙江卫视": "浙江卫视",
    "jiangsu": "江苏卫视", "江苏卫视": "江苏卫视",
    "dongfang": "东方卫视", "东方卫视": "东方卫视", "dragon": "东方卫视",
}

NOISE_WORDS = [
    "高清", "hd", "1080p", "4k", "标清", "流畅", "备用", "线路", "test",
    "【", "】", "[", "]", "(", ")", " ", "-", "_", ".",
]


# ================= 工具函数 =================

def normalize_name(name: str) -> str:
    """频道名归一化：先查别名，再删噪声词和符号"""
    if not name:
        return "unknown"
    n = name.lower().strip()
    # 先查别名（用原始小写，保留 + - 等）
    if n in ALIAS_MAP:
        return ALIAS_MAP[n]
    # 去掉噪声词
    for word in NOISE_WORDS:
        n = n.replace(word, "")
    # 只保留字母数字和中文
    n = re.sub(r'[^\w\u4e00-\u9fff]', '', n)
    if n in ALIAS_MAP:
        return ALIAS_MAP[n]
    return n if n else "unknown"


def normalize_url_for_fp(url: str) -> str:
    """用于指纹的 URL 归一：只保留 scheme+host+path，去 query/端口/末尾斜杠"""
    if not url:
        return ""
    u = url.strip().lower()
    # 去 query 和 fragment
    u = u.split('?')[0].split('#')[0]
    # 去端口
    u = re.sub(r'(https?://[^/:]+):\d+', r'\1', u)
    return u.rstrip('/')


def generate_fingerprint(name: str, url: str) -> str:
    """指纹 = 归一频道名 + 归一URL"""
    key = f"{normalize_name(name)}|{normalize_url_for_fp(url)}"
    return hashlib.md5(key.encode('utf-8')).hexdigest()


def classify_channel(name: str, group: str = "") -> str:
    text = (name + " " + group).lower()
    for cat, keywords in CAT_RULES:
        if any(kw in text for kw in keywords):
            return cat
    return "其他"


def is_valid_url(url: str) -> bool:
    """协议白名单 + 基础合法性检查"""
    if not url:
        return False
    try:
        parsed = urlparse(url.strip())
        # 严格限制协议为 http/https
        if parsed.scheme.lower() not in ALLOWED_SCHEMES:
            return False
        # 过滤本地/无效地址
        if any(bad in parsed.hostname for bad in ["127.0.0.1", "localhost", "0.0.0.0", "example.com"] if parsed.hostname):
            return False
        return True
    except Exception:
        return False


# ================= 可用性探测 =================

PROBE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Accept": "*/*",
}

VALID_CT_KEYWORDS = ("mpegurl", "vnd.apple", "octet-stream", "video", "text/plain", "application/x-mpegurl")


def probe_url(url: str) -> Tuple[str, bool]:
    """探测单个 URL 是否可播。返回 (url, ok)"""
    try:
        # 先 HEAD
        try:
            r = requests.head(url, headers=PROBE_HEADERS, timeout=PROBE_TIMEOUT, allow_redirects=True)
            if r.status_code == 200:
                ct = (r.headers.get("Content-Type") or "").lower()
                if not ct or any(k in ct for k in VALID_CT_KEYWORDS):
                    return url, True
        except Exception:
            pass

        # HEAD 不行再 GET 读前 1KB
        r = requests.get(url, headers=PROBE_HEADERS, timeout=PROBE_TIMEOUT,
                         stream=True, allow_redirects=True)
        if r.status_code != 200:
            return url, False
        ct = (r.headers.get("Content-Type") or "").lower()
        chunk = next(r.iter_content(1024), b"")
        r.close()
        # m3u8 特征
        if b"#EXTM3U" in chunk:
            return url, True
        if any(k in ct for k in VALID_CT_KEYWORDS):
            return url, True
        return url, False
    except Exception:
        return url, False


def probe_all(channels: List[Dict]) -> List[Dict]:
    """并发探测所有频道，返回可播的"""
    if not ENABLE_PROBE or not channels:
        return channels
    print(f"开始可用性探测 {len(channels)} 条线路 (并发 {PROBE_WORKERS})...")
    ok_set = set()
    with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as ex:
        futures = {ex.submit(probe_url, ch["url"]): ch["url"] for ch in channels}
        done = 0
        for fut in as_completed(futures):
            done += 1
            try:
                url, ok = fut.result()
                if ok:
                    ok_set.add(url)
            except Exception:
                pass
            if done % 50 == 0:
                print(f"  探测进度 {done}/{len(channels)}, 可用 {len(ok_set)}")
    alive = [ch for ch in channels if ch["url"] in ok_set]
    print(f"探测完成: 可用 {len(alive)} / {len(channels)}")
    return alive


# ================= 解析引擎 =================

def parse_m3u_content(text: str) -> List[Dict]:
    channels = []
    current_ch = None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            info = {"name": "", "group": "", "logo": "", "tvg_id": ""}
            if "," in line:
                info["name"] = line.split(",", 1)[1].strip()
            attrs = dict(re.findall(r'([a-zA-Z0-9\-]+)="([^"]*)"', line))
            info["group"] = attrs.get("group-title", "")
            info["logo"] = attrs.get("tvg-logo", "")
            info["tvg_id"] = attrs.get("tvg-id", "")
            current_ch = info
        elif not line.startswith("#") and current_ch:
            current_ch["url"] = line
            channels.append(current_ch)
            current_ch = None
    return channels


def parse_txt_content(text: str) -> List[Dict]:
    channels = []
    current_group = "未分类"
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        # 分组行：以 # 结尾且不含逗号
        if line.endswith("#") and "," not in line:
            current_group = line.replace("#", "").strip()
            continue
        if "," in line:
            parts = line.split(",", 1)
            if len(parts) == 2:
                name_part = parts[0].strip()
                url_part = parts[1].strip()
                # 这里不限制协议，交给后续 is_valid_url 统一过滤
                if url_part.startswith(("http", "rtmp", "udp", "rtp", "rtsp")):
                    channels.append({
                        "name": name_part, "url": url_part,
                        "group": current_group, "logo": "", "tvg_id": ""
                    })
    return channels


def auto_detect_and_parse(text: str) -> List[Dict]:
    if "#EXTM3U" in text or "#EXTINF" in text:
        return parse_m3u_content(text)
    return parse_txt_content(text)


# ================= 核心业务逻辑 =================

def load_upstreams() -> List[str]:
    if not UPSTREAM_FILE.exists():
        print(f"未找到 {UPSTREAM_FILE.name}，正在创建示例文件...")
        default_upstreams = [
            "# 在此处添加你的 IPTV 源地址，每行一个",
            "# 支持 M3U 和 TXT 格式",
            "https://live.zbds.top/tv/iptv4.txt",
            "https://iptv-org.github.io/iptv/index.m3u",
            "https://gh-proxy.com/raw.githubusercontent.com/vbskycn/iptv/refs/heads/master/tv/iptv4.txt",
            "https://nieyusheng1371260.github.io/tvbox-config/iptv-self.m3u",
            "https://zxlik.github.io/tvbox-config/iptv-self.m3u",
        ]
        with open(UPSTREAM_FILE, 'w', encoding='utf-8') as f:
            f.write('\n'.join(default_upstreams))
        print(f"示例文件已创建: {UPSTREAM_FILE}")

    urls = []
    try:
        with open(UPSTREAM_FILE, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    urls.append(line)
    except Exception as e:
        print(f"读取上游文件失败: {e}")
    return urls


def fetch_url(url: str, timeout: int = 10) -> Optional[str]:
    try:
        resp = requests.get(url, headers=PROBE_HEADERS, timeout=timeout)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or 'utf-8'
        return resp.text
    except Exception as e:
        print(f"  [错误] 抓取失败 {url}: {str(e)[:50]}")
        return None


def collect_sources(urls: List[str]) -> List[str]:
    texts = []
    if not urls:
        print("上游源列表为空，请检查 iptv-upstreams.txt")
        return texts
    print(f"开始并发抓取 {len(urls)} 个上游源...")
    with ThreadPoolExecutor(max_workers=5) as executor:
        future_to_url = {executor.submit(fetch_url, url): url for url in urls}
        for future in as_completed(future_to_url):
            url = future_to_url[future]
            try:
                content = future.result()
                if content:
                    texts.append(content)
                    print(f"  [成功] {url}")
                else:
                    print(f"  [跳过] {url} (内容为空)")
            except Exception as e:
                print(f"  [异常] {url}: {e}")
    return texts


def process_iptv_sources(raw_texts: List[str]) -> str:
    all_channels = []
    for i, text in enumerate(raw_texts):
        if text:
            try:
                all_channels.extend(auto_detect_and_parse(text))
            except Exception as e:
                print(f"  [解析错误] 源 {i+1}: {e}")
    print(f"解析完成，共获取原始频道: {len(all_channels)}")

    # 1) 协议/合法性过滤 (关键步骤：丢弃 udp/rtp/rtsp/rtmp)
    valid_channels = [ch for ch in all_channels if is_valid_url(ch.get("url", ""))]
    discarded_count = len(all_channels) - len(valid_channels)
    print(f"协议过滤: 丢弃非HTTP/HTTPS源 {discarded_count} 个, 保留 {len(valid_channels)}")
    all_channels = valid_channels

    # 2) 指纹去重
    seen = set()
    unique = []
    for ch in all_channels:
        fp = generate_fingerprint(ch["name"], ch["url"])
        if fp in seen:
            continue
        seen.add(fp)
        ch["cat"] = classify_channel(ch["name"], ch["group"])
        if not ch["group"] or ch["group"] == "未分类":
            ch["group"] = ch["cat"]
        unique.append(ch)
    print(f"指纹去重后: {len(unique)}")

    # 3) 可用性探测
    unique = probe_all(unique)

    # 4) 同频道收敛：每个归一化频道名最多保留 MAX_PER_CHANNEL 条
    grouped: Dict[str, List[Dict]] = {}
    for ch in unique:
        key = normalize_name(ch["name"])
        grouped.setdefault(key, []).append(ch)

    final_channels = []
    for key, items in grouped.items():
        # 优先保留带 logo 的、名字短的
        items.sort(key=lambda x: (0 if x.get("logo") else 1, len(x["name"])))
        final_channels.extend(items[:MAX_PER_CHANNEL])
    print(f"同频道收敛后 (每频道≤{MAX_PER_CHANNEL}): {len(final_channels)}")

    # 5) 排序
    cat_order = [c[0] for c in CAT_RULES] + ["其他"]

    def sort_key(ch):
        idx = cat_order.index(ch["cat"]) if ch["cat"] in cat_order else 99
        return (idx, ch["name"])

    final_channels.sort(key=sort_key)

    # 6) 渲染
    lines = ['#EXTM3U url-tvg="https://epg.112114.xyz/"']
    for ch in final_channels:
        logo = f' tvg-logo="{ch["logo"]}"' if ch["logo"] else ''
        tid = f' tvg-id="{ch["tvg_id"]}"' if ch["tvg_id"] else ''
        lines.append(f'#EXTINF:-1{tid}{logo} group-title="{ch["cat"]}",{ch["name"]}')
        lines.append(ch["url"])
    return "\n".join(lines)


# ================= Git 提交 =================

def commit_and_push_file(filename: str, commit_message: str = "chore: auto-update iptv source"):
    try:
        repo_dir = os.path.dirname(os.path.abspath(__file__))
        os.chdir(repo_dir)
        if not os.path.exists(filename):
            print(f"⚠️ 警告: 文件 {filename} 不存在，跳过提交。")
            return
        subprocess.run(["git", "add", filename], check=True)
        print(f"✅ 已暂存: {filename}")
        # 无变更时 commit 会失败，用 returncode 判断
        r = subprocess.run(["git", "commit", "-m", commit_message])
        if r.returncode != 0:
            print("ℹ️ 无变更可提交，跳过 push")
            return
        print(f"✅ 已提交: {commit_message}")
        subprocess.run(["git", "push"], check=True)
        print("✅ 已推送到远程仓库")
    except subprocess.CalledProcessError as e:
        print(f"❌ Git 操作失败: {e}")
    except Exception as e:
        print(f"❌ 发生未知错误: {e}")


# ================= 主入口 =================

def main():
    print("=" * 30 + " IPTV 源整理工具启动 " + "=" * 30)

    # 确保 dist 目录存在
    DIST_DIR.mkdir(parents=True, exist_ok=True)

    urls = load_upstreams()
    if not urls:
        print("错误: 没有可用的上游源地址。")
        return

    raw_texts = collect_sources(urls)
    if not raw_texts:
        print("错误: 未能从任何上游源获取内容。")
        return

    final_m3u = process_iptv_sources(raw_texts)

    try:
        with open(OUTPUT_FILE, 'w', encoding='utf-8') as f:
            f.write(final_m3u)
        print(f"\n成功！整理后的直播源已保存至: {OUTPUT_FILE}")
        print(f"文件大小: {os.path.getsize(OUTPUT_FILE) / 1024:.2f} KB")
        # 提交到 git（相对仓库根目录的路径）
        rel_path = os.path.relpath(OUTPUT_FILE, ROOT_DIR)
        commit_and_push_file(rel_path, "chore: auto-update iptv-zy.m3u8")
    except Exception as e:
        print(f"保存文件失败: {e}")


if __name__ == "__main__":
    try:
        import requests  # noqa
    except ImportError:
        print("正在安装 requests 库...")
        os.system(f"{sys.executable} -m pip install requests")
    main()
