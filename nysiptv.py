import re
import json
import os
import time
import sys
import hashlib
import subprocess
import requests
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Dict, Optional

# ================= 配置区域 =================

# 1. 基础路径设置 (模拟 build.ROOT)
# 在实际项目中，这通常指向项目根目录
ROOT_DIR = Path(__file__).parent
UPSTREAM_FILE = ROOT_DIR / "iptv-upstreams.txt"
OUTPUT_FILE = ROOT_DIR / "iptv-nys.m3u8"

# 2. 频道分类规则 (关键词匹配)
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
              "中超", "国足", "足协杯", "国少","国青","国奥","世界杯","世预","苏超","粤超","村超","亚洲杯",
              "亚运","竞赛","CCTV-5","CCTV-16","CCTV-5+","五星体育","北京体育", "山东体育","文体","劲爆",
              "搏击", "台球", "围棋", "网球", "排球", "乒乓"]),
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
             "bs朝日", "bs-tbs", "bs富士", "bsプレミアム", "時代劇", "ドラマ", "忍者",
             "日本"]),
    ("韩国", ["kbs", "mbc", "sbs", "tvn", "jtbc", "ocn", "tooniverse", "韩国",
             "朝鲜", "한국", "채널"]),
    ("动画", ["animax", "at-x", "bs11", "tooniverse", "cartoon", "nickelodeon",
             "disney", "少儿", "动画", "卡酷", "金鹰", "哈哈", "炫动"]),
    ("付费", ["hbo", "showtime", "starz", "cinemax", "sky cinema", "amc", "fox movie",
             "tvn movies", "卫视卡式", "chc", "电影"]),
    ("广播音乐", ["音乐", "广播", "电台", "之声", "fm", "am", "radio", "kpop", "mtv"]),
    ("4K", ["4k", "8k", "超高清"]),
    ("其他", []),
]

# 3. 频道名别名映射 (核心去重依据)
ALIAS_MAP = {
    "cctv1": "cctv1","cctv1 4k": "cctv1","cctv-1 4k": "cctv1","cctv-1综合": "cctv1", "央视一套": "cctv1", "中央一套": "cctv1", "cctv-1": "cctv1", "cctv1com": "cctv1",
    "cctv2": "cctv2", "cctv2 4k": "cctv2","cctv-2 4k": "cctv2","央视二套": "cctv2", "财经": "cctv2",
    "cctv5": "cctv5", "cctv5 4k": "cctv5","cctv-5 4k": "cctv5","cctv5体育": "cctv5","央视五套": "cctv5", "体育": "cctv5",
    "cctv5+": "cctv5+","cctv5+ 4k": "cctv5+","cctv-5+ 4k": "cctv5+", "cctv5+体育": "cctv5+","cctv5+体育赛事": "cctv5+","央视五套": "cctv5+", "体育": "cctv5+",
    "cctv3": "cctv3","cctv3 4k": "cctv3","cctv-3 4k": "cctv3","cctv-3综艺": "cctv3", "央视三套": "cctv3", "综艺": "cctv3",
    "cctv4": "cctv4","cctv4 4k": "cctv4","cctv-4 4k": "cctv4","cctv-4中文国际": "cctv4","cctv-4k超高清": "cctv4", "cctv-4欧洲": "cctv4","cctv-4美洲": "cctv4","央视四套": "cctv4", "中文国际": "cctv4",
    "cctv6": "cctv6","cctv6 4k": "cctv6","cctv-6 4k": "cctv6","cctv-6电影": "cctv6", "央视六套": "cctv6", "电影": "cctv6",
    "cctv7": "cctv7","cctv7 4k": "cctv7","cctv-7 4k": "cctv7","cctv-7国防军事": "cctv7", "央视七套": "cctv7", "国防军事": "cctv7",
    "cctv8": "cctv8","cctv8 4k": "cctv8","cctv-8 4k": "cctv8","cctv-8电视剧": "cctv8", "央视八套": "cctv8", "电视剧": "cctv8",
    "cctv9": "cctv9","cctv9 4k": "cctv9","cctv-9 4k": "cctv9","cctv-9纪录": "cctv9", "央视九套": "cctv9", "纪录": "cctv9",
    "cctv10": "cctv10","cctv10 4k": "cctv10","cctv-10 4k": "cctv10","cctv-10科教": "cctv10", "央视十套": "cctv10", "科教": "cctv10",
    "cctv11": "cctv11","cctv11 4k": "cctv11","cctv-11 4k": "cctv11","cctv-11生活": "cctv11", "央视十一套": "cctv11", "生活": "cctv11",
    "cctv12": "cctv12","cctv12 4k": "cctv12","cctv-12 4k": "cctv12","cctv-12社会与法": "cctv12", "央视十二套": "cctv12", "社会与法": "cctv12",
    "cctv13": "cctv13","cctv13 4k": "cctv13","cctv-13 4k": "cctv13","cctv-13新闻": "cctv13", "央视十三套": "cctv13", "新闻": "cctv13",
    "cctv14": "cctv14","cctv14 4k": "cctv14","cctv-14 4k": "cctv14","cctv-14农村": "cctv14", "央视十四套": "cctv14", "农村": "cctv14",
    "cctv15": "cctv15","cctv15 4k": "cctv15","cctv-15 4k": "cctv15","cctv-15音乐": "cctv15", "央视十五套": "cctv15", "音乐": "cctv15",
    "cctv16": "cctv16","cctv16 4k": "cctv16","cctv-16 4k": "cctv16","cctv-16奥林匹克": "cctv16", "央视十六套": "cctv16", "奥林匹克": "cctv16",
    "cctv17": "cctv17","cctv17 4k": "cctv17","cctv-17 4k": "cctv17","cctv-17农业农村": "cctv17", "央视十七套": "cctv17", "农业农村": "cctv17",
    "cctv世界地理": "cctv世界地理","cctv世界地理 4k": "cctv世界地理","cctv-世界地理 4k": "cctv世界地理","cctv世界地理": "cctv世界地理", "世界地理": "cctv世界地理", "世界地理": "cctv世界地理",
    "cctv怀旧剧场": "cctv怀旧剧场","cctv怀旧剧场 4k": "cctv怀旧剧场","cctv-怀旧剧场 4k": "cctv怀旧剧场","cctv怀旧剧场": "cctv怀旧剧场", "怀旧剧场": "cctv怀旧剧场", "怀旧剧场": "cctv怀旧剧场",
    "cctv第一剧场": "cctv第一剧场","cctv第一剧场 4k": "cctv第一剧场","cctv-第一剧场 4k": "cctv第一剧场","cctv第一剧场": "cctv第一剧场", "第一剧场": "cctv第一剧场", "第一剧场": "cctv第一剧场",
    "cctv风云剧场": "cctv风云剧场","cctv风云剧场 4k": "cctv风云剧场","cctv-风云剧场 4k": "cctv风云剧场","cctv风云剧场": "cctv风云剧场", "风云剧场": "cctv风云剧场", "风云剧场": "cctv风云剧场",
    "cctv5plus": "cctv5p", "央视五+": "cctv5p",
    "hunan": "湖南卫视", "湖南卫视": "湖南卫视", "芒果tv": "湖南卫视",
    "zhejiang": "浙江卫视", "浙江卫视": "浙江卫视",
    "jiangsu": "江苏卫视", "江苏卫视": "江苏卫视",
    "dongfang": "东方卫视", "东方卫视": "东方卫视", "dragon": "东方卫视",  
}

# 4. 需要移除的干扰词
NOISE_WORDS = [
    "高清", "hd", "1080p", "4k", "标清", "流畅", "备用", "线路", "test", 
    "【", "】", "[", "]", "(", ")", " ", "-", "_", "."
]

# ================= 工具函数 =================

def normalize_name(name: str) -> str:
    if not name:
        return ""
    n = name.lower().strip()
    for word in NOISE_WORDS:
        n = n.replace(word, "")
    n = re.sub(r'[^\w\u4e00-\u9fff]', '', n)
    if n in ALIAS_MAP:
        return ALIAS_MAP[n]
    return n if n else "unknown"

def normalize_url(url: str) -> str:
    if not url:
        return ""
    if '?' in url:
        base_url = url.split('?')[0]
    else:
        base_url = url
    return base_url.lower().rstrip('/')

def generate_fingerprint(name: str, url: str) -> str:
    std_name = normalize_name(name)
    std_url = normalize_url(url)
    key_str = f"{std_name}|{std_url}"
    return hashlib.md5(key_str.encode('utf-8')).hexdigest()

def classify_channel(name: str, group: str = "") -> str:
    text = (name + " " + group).lower()
    for cat, keywords in CAT_RULES:
        if any(kw in text for kw in keywords):
            return cat
    return "其他"

# ================= 解析引擎 =================

def parse_m3u_content(text: str) -> List[Dict]:
    channels = []
    lines = text.splitlines()
    current_ch = None
    
    for line in lines:
        line = line.strip()
        if not line: continue
            
        if line.startswith("#EXTINF"):
            info = {"name": "", "group": "", "logo": "", "tvg_id": ""}
            if "," in line:
                info["name"] = line.split(",", 1)[1].strip()
            attrs = dict(re.findall(r'([a-zA-Z0-9\-]+)="([^"]*)"', line))
            info["group"] = attrs.get("group-title", "")
            info["logo"] = attrs.get("tvg-logo", "")
            info["tvg_id"] = attrs.get("tvg-id", "")
            current_ch = info
        elif line and not line.startswith("#") and current_ch:
            current_ch["url"] = line
            channels.append(current_ch)
            current_ch = None
    return channels

def parse_txt_content(text: str) -> List[Dict]:
    channels = []
    lines = text.splitlines()
    current_group = "未分类"
    
    for line in lines:
        line = line.strip()
        if not line: continue
        
        if line.endswith("#") and "," not in line:
            current_group = line.replace("#", "").strip()
            continue
            
        if "," in line:
            parts = line.split(",", 1)
            if len(parts) == 2:
                name_part = parts[0].strip()
                url_part = parts[1].strip()
                if url_part.startswith(("http", "rtmp", "udp", "rtp", "rtsp")):
                    channels.append({
                        "name": name_part,
                        "url": url_part,
                        "group": current_group,
                        "logo": "",
                        "tvg_id": ""
                    })
    return channels

def auto_detect_and_parse(text: str) -> List[Dict]:
    if "#EXTM3U" in text or "#EXTINF" in text:
        return parse_m3u_content(text)
    else:
        return parse_txt_content(text)

# ================= 核心业务逻辑 =================

def load_upstreams() -> List[str]:
    """
    从 iptv-upstreams.txt 加载上游源地址列表
    如果文件不存在，则创建一个包含默认公开源的示例文件
    """
    if not UPSTREAM_FILE.exists():
        print(f"未找到 {UPSTREAM_FILE.name}，正在创建示例文件...")
        default_upstreams = [
            "# 在此处添加你的 IPTV 源地址，每行一个",
            "# 支持 M3U 和 TXT 格式",
            "https://live.zbds.top/tv/iptv4.txt",
            "https://iptv-org.github.io/iptv/index.m3u",
            "https://gh-proxy.com/raw.githubusercontent.com/vbskycn/iptv/refs/heads/master/tv/iptv4.txt"
            "https://nieyusheng1371260.github.io/tvbox-config/iptv-self.m3u"
            "https://zxlik.github.io/tvbox-config/iptv-self.m3u"
        ]
        with open(UPSTREAM_FILE, 'w', encoding='utf-8') as f:
            f.write('\n'.join(default_upstreams))
        print(f"示例文件已创建: {UPSTREAM_FILE}")
        
    urls = []
    try:
        with open(UPSTREAM_FILE, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                # 过滤空行和注释行
                if line and not line.startswith("#"):
                    urls.append(line)
    except Exception as e:
        print(f"读取上游文件失败: {e}")
        
    return urls

def fetch_url(url: str, timeout: int = 10) -> Optional[str]:
    """
    单个 URL 抓取函数
    """
    try:
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        }
        resp = requests.get(url, headers=headers, timeout=timeout)
        resp.raise_for_status()
        # 尝试检测编码，默认 utf-8
        resp.encoding = resp.apparent_encoding or 'utf-8'
        return resp.text
    except Exception as e:
        print(f"  [错误] 抓取失败 {url}: {str(e)[:50]}")
        return None

def collect_sources(urls: List[str]) -> List[str]:
    """
    并发抓取所有上游源内容
    """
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
    """
    主处理流程：解析 -> 去重 -> 分类 -> 排序 -> 渲染
    """
    all_channels = []
    
    # 1. 解析
    for i, text in enumerate(raw_texts):
        if text:
            try:
                chans = auto_detect_and_parse(text)
                all_channels.extend(chans)
            except Exception as e:
                print(f"  [解析错误] 源 {i+1}: {e}")
                
    print(f"解析完成，共获取原始频道: {len(all_channels)}")

    # 2. 去重
    seen_fingerprints = {} 
    unique_channels = []
    duplicate_count = 0
    
    for ch in all_channels:
        fp = generate_fingerprint(ch["name"], ch["url"])
        if fp not in seen_fingerprints:
            seen_fingerprints[fp] = True
            ch["cat"] = classify_channel(ch["name"], ch["group"])
            if not ch["group"] or ch["group"] == "未分类":
                ch["group"] = ch["cat"]
            unique_channels.append(ch)
        else:
            duplicate_count += 1
            
    print(f"去重完成: 移除重复项 {duplicate_count} 个, 保留唯一频道: {len(unique_channels)}")

    # 3. 排序
    cat_order = [c[0] for c in CAT_RULES] + ["其他"]
    
    def sort_key(ch):
        cat_idx = cat_order.index(ch["cat"]) if ch["cat"] in cat_order else 99
        return (cat_idx, ch["name"])
        
    unique_channels.sort(key=sort_key)
    
    # 4. 渲染 M3U8
    output_lines = ['#EXTM3U url-tvg="https://epg.112114.xyz/"']
    
    for ch in unique_channels:
        logo_attr = f' tvg-logo="{ch["logo"]}"' if ch["logo"] else ''
        id_attr = f' tvg-id="{ch["tvg_id"]}"' if ch["tvg_id"] else ''
        header = f'#EXTINF:-1{id_attr}{logo_attr} group-title="{ch["cat"]}",{ch["name"]}'
        output_lines.append(header)
        output_lines.append(ch["url"])
        
    return "\n".join(output_lines)

# ================= 主入口 =================

def main():
    print("="*30 + " IPTV 源整理工具启动 " + "="*30)
    
    # 1. 加载上游地址
    urls = load_upstreams()
    if not urls:
        print("错误: 没有可用的上游源地址。")
        return

    # 2. 抓取内容
    raw_texts = collect_sources(urls)
    if not raw_texts:
        print("错误: 未能从任何上游源获取内容。")
        return

    # 3. 处理与生成
    final_m3u = process_iptv_sources(raw_texts)
    
    # 4. 保存文件
    try:
        with open(OUTPUT_FILE, 'w', encoding='utf-8') as f:
            f.write(final_m3u)
        print(f"\n成功！整理后的直播源已保存至: {OUTPUT_FILE}")
        print(f"文件大小: {os.path.getsize(OUTPUT_FILE) / 1024:.2f} KB")
   # 5. 提交到 Git
        os.chdir(os.path.dirname(os.path.abspath(__file__)))
        commit_and_push_file("iptv-nys.m3u8", "chore: auto-update iptv-nys.m3u8")
        
    except Exception as e:
        print(f"保存文件失败: {e}")


def commit_and_push_file(filename, commit_message="chore: auto-update iptv source"):
    """
    执行 git add, commit, push 操作
    :param filename: 要提交的文件名
    :param commit_message: 提交信息
    """
    try:
        # 获取当前脚本所在目录，确保在正确的路径下执行 git 命令
        repo_dir = os.path.dirname(os.path.abspath(__file__))
        original_cwd = os.getcwd()
        os.chdir(repo_dir)
        
        # 1. 检查文件是否存在
        if not os.path.exists(filename):
            print(f"⚠️ 警告: 文件 {filename} 不存在，跳过提交。")
            return

        # 2. git add <filename>
        subprocess.run(["git", "add", filename], check=True)
        print(f"✅ 已暂存文件: {filename}")

        # 3. git commit -m "message"
        # 注意：在 GitHub Actions 中，必须先在 YAML 中配置 git user.name 和 user.email
        subprocess.run(["git", "commit", "-m", commit_message], check=True)
        print(f"✅ 已提交更改: {commit_message}")

        # 4. git push
        subprocess.run(["git", "push"], check=True)
        print("✅ 已推送到远程仓库")
        
        # 恢复原始工作目录（可选）
        os.chdir(original_cwd)
        
    except subprocess.CalledProcessError as e:
        print(f"❌ Git 操作失败: {e}")
        # 如果推送失败，可以选择退出或继续，视需求而定
        # sys.exit(1) 
    except Exception as e:
        print(f"❌ 发生未知错误: {e}")


 
if __name__ == "__main__":
    
    # ... 前面的生成逻辑 ...
    
    # 假设 OUTPUT_FILE 是你生成的文件路径字符串，例如 "iptv-nys.m3u8"
    # 确保这里传入的是相对于 git 根目录的路径
    commit_and_push_file("iptv-nys.m3u8")
 
    # 确保安装了 requests 库
    try:
        import requests
    except ImportError:
        print("正在安装 requests 库...")
        os.system(f"{sys.executable} -m pip install requests")
        import requests
        
    main()
