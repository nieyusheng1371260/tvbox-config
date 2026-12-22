
import re
import os
import sys
import time
import hashlib
import subprocess
import statistics
import requests
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Dict, Optional, Tuple
from urllib.parse import urlparse, urljoin

# ================= 配置区域 =================

ROOT_DIR = Path(__file__).parent
UPSTREAM_FILE = ROOT_DIR / "iptv-upstreams.txt"
DIST_DIR = ROOT_DIR / "dist"
OUTPUT_FILE = DIST_DIR / "iptv-zy.m3u8"

# 门槛松紧：STRICT_MAX_LATENCY_MS（2000）、STRICT_MAX_JITTER_MS（600）、STRICT_REQUIRE_ALL_OK、STRICT_REVERIFY
# 去重力度：QUALITY_RETAIN_RATIO（0.9）、STABILITY_RETAIN_RATIO（1.0）、LATENCY_SLOW_FACTOR（1.5）、JITTER_TOLERANCE_MS（400）、MAX_PER_CHANNEL（6）、MIN_PER_CHANNEL（1）
# 探测开销：PROBE_ATTEMPTS（3）、PROBE_TIMEOUT（3s）、PROBE_WORKERS（48）、BREAK_ON_PROBE_FAIL（True）体积保护：MAX_TOTAL_LINES（3000）、MAX_URL_LENGTH（900）
# 每个归一化频道最多保留几条线路

MAX_PER_CHANNEL = 6

# 可用性探测并发数

# [调整] 20 -> 48：放宽过滤后待探测线路可能上万条，提高并发以压缩总耗时

PROBE_WORKERS = 48

# 探测超时(秒)

# [调整] 5 -> 3：待探测源里死链占比高，缩短超时可显著降低总耗时；真能播的源首字节远低于 3 秒

PROBE_TIMEOUT = 3

# 是否开启可用性探测（调试时可关，关闭则仅做格式清洗）

ENABLE_PROBE = True

# [新增] 每条线路的探测次数：用于评估播放稳定性（1 次最快，2~3 次更准）
# [调整] 2 -> 3：为「一定要能稳定快速播放」提供更可靠的稳定性样本

PROBE_ATTEMPTS = 3

# [新增] 任一次探测失败即中止该线路的后续尝试：死链只花 1 次探测成本，大幅省时；
#        成功者仍按 PROBE_ATTEMPTS 完整探测，稳定性样本不受影响

BREAK_ON_PROBE_FAIL = True

# [新增] 读到 master playlist（含 #EXT-X-STREAM-INF）时，继续拉取第一个码率变体确认真能取到媒体列表：
#        剔除「播放列表能拉到、变体却全是死链」的假活源（这类源在壳子里正表现为空频道）

RECHECK_VARIANT = True

# [新增] 质量分权重：稳定性（探测成功率）权重

QUALITY_STABILITY_WEIGHT = 1000.0

# [新增] 质量分权重：速度分上限（延迟越低得分越高）

QUALITY_SPEED_MAX = 100.0

# [新增] 延迟不超过该值(毫秒)视为速度满分

QUALITY_SPEED_FLOOR_MS = 50.0

# [新增] 延迟每超出 1 分该值(毫秒)扣 1 分

QUALITY_SPEED_SLOPE_MS = 20.0

# [调整] 同频道内质量分低于「本频道最优源」该比例的差源，去重时剔除（0 表示不启用）
#        原默认 0.5 几乎不触发（质量分大多集中在 1000~1100），改为 0.9 才真正能筛掉明显更差的源

QUALITY_RETAIN_RATIO = 0.9

# [调整] 同频道内探测成功率低于「本频道最优源」该比例的不稳定源，去重时剔除（0 表示不启用）
#        设为 1.0 表示：只要本频道还有更稳定的源，成功率更低的源就判为不稳定、去重掉

STABILITY_RETAIN_RATIO = 1.0

# [调整] 同频道内平均延迟高于「本频道最优源」该倍数 + 毫秒余量的慢源，去重时剔除（倍数设 0 表示不启用）

LATENCY_SLOW_FACTOR = 1.05

LATENCY_SLOW_MARGIN_MS = 300.0

# [新增] 同频道内多次探测的延迟抖动高于「本频道最优源」该余量(毫秒)的源，判为「抖动大」剔除（0 表示不启用）

JITTER_TOLERANCE_MS = 400.0

# [新增] 每个频道去重后至少保留的线路条数（保底），避免频道被剔到一条不剩而丢失；
#        设为 1 表示最差也会保留该频道质量最高的那条线路

MIN_PER_CHANNEL = 1

# [新增] 质量分低于该值的源视为劣质源直接去重掉（0 表示不启用绝对阈值）

MIN_QUALITY_SCORE = 0.0

# [新增] 「严格可播门槛」：专门作用于本轮要保留、但必须真能稳定快速播放的两类频道
#        ——「赛事回放 / 直播场次」类瞬时频道 与「纯外文名」境外频道（含境外体育源）。
#        这两类不像国内常青频道那样有大量可替代线路，必须逐条验证
#        「探测全成功 + 平均延迟够低 + 延迟抖动够小」，达不到就剔除，避免重新变成空频道。
#        国内常青频道不受此门槛约束，仍按原有「每频道 ≤6 条 + 相对优劣取舍」的去重规则处理。

STRICT_GATE_ENABLED = True

# 多轮探测是否必须全部成功（True = 成功率必须为 1.0，最严）

STRICT_REQUIRE_ALL_OK = True

# 未开启 STRICT_REQUIRE_ALL_OK 时的成功率下限

STRICT_MIN_SUCCESS_RATE = 0.67

# 平均延迟上限(毫秒)：高于该值视为「不够快」，剔除

STRICT_MAX_LATENCY_MS = 2000.0

# 延迟抖动上限(毫秒)：高于该值视为「忽快忽慢、不够稳」，剔除

STRICT_MAX_JITTER_MS = 600.0

# [新增] 对通过严格门槛的频道再做一轮独立复检（复检同样要求全部成功）：
#        排除「某一轮刚好通、实际播放会断」的侥幸源，保证留下的是真能稳定播放的

STRICT_REVERIFY = True

# [新增] 输出总线路上限（软上限）：防止车机 / 老旧壳子解析超大 m3u8 时闪退。
#        超出部分从排序结果的尾部裁掉（尾部依次是「其他 / 4K / 广播音乐」等次要大类），
#        0 表示不限制。实测线上旧版文件达 11469 条 / 2.3MB，远超车机承受范围，故收紧到 3000。
MAX_TOTAL_LINES = 5000

# [新增] 探测存活是否必须真正读到播放列表头（#EXTM3U）。
#        开启后，返回网页 / JSON / 空 Content-Type 的地址一律判为死链，
#        能明显减少「接口里看着有、点开却是空频道」的情况（此类假活率约 5%）。
REQUIRE_PLAYLIST_HEAD = True

# [调整] 是否剔除「纯外文名」的境外频道：默认 True -> False。
#        整类剔除会把境外体育源里能播的频道一并丢掉。改为 False 后不再整类剔除，
#        转由后面的「严格可播门槛」逐条验证「真能稳定快速播放」：能播的保留，打不开 / 慢的剔除。
#        想彻底恢复旧行为（凡纯外文名一律不留），把它设回 True 即可。
FILTER_FOREIGN_CHANNELS = False

# [调整] 是否剔除「赛事回放 / 直播场次」类瞬时频道：默认 True -> False（按你的要求保留）。
#        保留后这些频道同样要过「严格可播门槛」：打不开、慢、忽快忽慢的一律剔除，
#        比赛一过已失效的链接会被探测自然筛掉，不会变成空频道。
DROP_EVENT_CHANNELS = False

# [新增] 判定「境外纯外文名」时，命中这些华语特征词则保留
FOREIGN_NAME_SAFE_HINTS = ("cctv", "cgtn", "china", "chinese", "sino", "taiwan",
                          "hong kong", "hongkong", "hktv", "tvb", "macau")
# [本轮修复] 上面这组「华语安全词」里原本含 "asia"，这是错的：asia 是英文词、不是华语特征，
#            会把「HBO Asia」「AXN Asia」这类真正的境外台误判成「非境外」，从而绕过严格可播门槛；
#            于是哪怕该源慢到 9 秒、抖到几百毫秒，也照样被写进接口，点开就是空频道或长时间卡住。
#            去掉 "asia" 后，这类频道同样必须过严格门槛，真慢真不稳的会被剔除。

# [新增] 赛事事件型频道特征：名字里带精确时间（如 19:25）或回放类关键词即判为瞬时频道
EVENT_TIME_RE = re.compile(r"\d{1,2}:\d{2}")
EVENT_KEYWORDS = ("回放", "全场", "集锦", "重播", "录播", "伪直播", "直播中")

# [调整] 是否剔除「上游已标注不可靠」的频道：默认 True -> False（按你的要求保留能播的源）。
#        上游标记（[Geo-blocked] / [Not 24/7] / [Offline] 等）只能说明「某些地区或时段不可用」，
#        在境内网络未必真打不开，直接剔除会误杀能播的源。改为 False 后标记只从名字里清理掉、
#        不再据此剔除，可否播放交给探测与「严格可播门槛」判定。
DROP_UNRELIABLE_MARKERS = False

# [新增] 「上游已标注不可靠」的标记（不区分大小写，在频道名里做子串匹配）
UNRELIABLE_MARKERS = ("[geo-blocked]", "[not 24/7]", "[offline]", "[possibly offline]",
                      "[timeout]", "[dead]", "[not 24/7;geo-blocked]")

# [新增] 是否从地址里删掉广告 / 跟踪参数（如 ads.*、utm_* 等）。
#        这类参数会把地址撑到 1000+ 字符，老旧车机壳子按定长缓冲解析时容易崩溃闪退。
STRIP_TRACKING_PARAMS = True

# [新增] 单条地址最大长度（字符）：超过即判为不可靠并剔除（0 表示不限制）。
#        实测线上文件里出现 1184 字符的超长地址，是车机闪退的主要诱因之一。
MAX_URL_LENGTH = 900

# [新增] 是否在输出前对成品做一次 m3u8 格式自检（默认开）。
#        自检不过的异常行会被丢弃，并打印结果，避免把脏行写进接口导致空频道 / 闪退。
ENABLE_OUTPUT_VALIDATE = True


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
    ("体育", ["体育", "足球", "f1", "nba", "cba", "欧冠", "英超", "西甲", "意甲", "德甲", "法甲","青岛电视台体育频道", "青岛体育", 
              "中超", "国足", "足协杯", "国少", "国青", "国奥", "世界杯", "世预", "苏超", "粤超", "村超","咪咕体育","咪咕篮球","咪咕足球",
              "亚洲杯", "亚运", "竞赛", "cctv-5", "cctv-16", "cctv-5+", "五星体育", "北京体育","陕西七套体育频道","陕西体育","咪咕CBA",
              "山东体育", "文体", "劲爆", "搏击", "台球", "围棋", "网球","天津体育频道", "辽宁体育","兰州综艺体育频道","兰州体育",
              "上海五星体育","江苏体育休闲频道","劲爆体育","湖北体育","辽宁体育","内蒙古体育","直播吧","ESPN","太原5套文体频道", "太原文体", 
              "beIN SPORTS","SPORTS","上海五星体育‌","辽宁体育休闲频道","新浪体育", "搜狐体育", "新华网体育","武汉五套文体频道", "武汉文体", 
              "腾讯体育","凤凰体育","网易体育","央视体育","人民网体育","焦点体育","体育中国","东方体育","国际在线体育","咪咕中超",
              "中体网","界面体育","中国体育新闻网","国家体育总局","中国足协","大众网体育","头条体育","懂球帝","Goal中国",
              "虎扑体育","PP体育", "爱奇艺体育", "K7体育", "体坛网", "球天下", "全速体育", "篮球", "北京广播电视台体育频道",
              "BTV-6", "TJTV-5‌", "天视体育", "浙江体育", "浙江广播电视台体育休闲", "湖北经视", "吉林广播电视台文体频道", 
              "吉林篮球频道", "重庆广播电视台时尚频道", "重庆时尚", "四川广播电视台体育频道", "四川体育", "黑龙江广播电视台体育频道", "大连文体频道", 
              "山东体育休闲频道", "江苏体育", "福建文体", "广东体育", "深圳体育·健康", "陕西体育", 
              "新疆体育", "山东体育休闲频道", "上海五星体育频道", "北京体育休闲频道", "排球", "乒乓"]),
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
             "tvn movies", "卫视卡式", "chc", "电影", "剧场", "世界地理"]),
    ("广播音乐", ["音乐", "广播", "电台", "之声", "fm", "am", "radio", "kpop", "mtv"]),
    ("4K", ["4k", "8k", "超高清"]),
    ("其他", []),
]

# [新增] 是否继承上游已归好的大类（m3u 的 group-title、txt 的 #genre#、#EXTGRP 分组，
#        以及 iptv-upstreams.txt 中源地址上方注释里的大类），用于显著减少「其他」大类。
#        设为 False 则完全按原有关键词规则分类。

ENABLE_UPSTREAM_GROUP = True

# [本轮新增] 说明性注释的关键词：iptv-upstreams.txt 里以 # 开头、含这些词的注释只当普通说明，
#            不作为紧随其后那个源地址的「大类提示」（否则文件头说明会被误当成第一个源的大类）。
HINT_IGNORE_KEYWORDS = ("添加", "支持", "格式", "说明", "示例", "此处", "以下", "注意", "备注")

# [新增] 上游大类映射表：把上游分组名归到本工具的 14 个大类。
#        列表按顺序匹配，只采纳「唯一命中」的分组；命中多个大类（如「地方体育」）时交回频道名判断。

UPSTREAM_GROUP_RULES = [
    ("央视", ["央视", "中央电视", "中央台", "cctv", "cgtn"]),
    ("卫视", ["卫视频道", "卫视", "省级卫视"]),
    ("地方", ["地方频道", "地方", "本地", "省内", "城市", "直播中国", "教育"]),
    ("港台", ["港澳台", "港台", "香港", "台湾", "澳门"]),
    ("体育", ["体育", "赛事", "运动", "sports"]),
    ("海外", ["海外", "国际", "国外", "境外", "overseas"]),
    ("戏曲", ["戏曲", "梨园"]),
    ("日本", ["日本", "japan"]),
    ("韩国", ["韩国", "korea"]),
    ("动画", ["少儿", "动画", "卡通", "动漫", "kids", "cartoon"]),
    ("付费", ["付费", "电影", "movie", "cinema", "vip", "hbo", "showtime"]),
    ("广播音乐", ["音乐", "广播", "电台", "music", "radio"]),
    ("4K", ["4k", "8k", "超高清", "uhd"]),
    ("其他", ["其他", "未分类", "默认", "misc", "general"]),
]

# [新增] 频道名明确是央视/CCTV 系列时，是否始终归「央视」大类（保持原有分类行为）。
#        例如「CCTV5」即使上游把它分在「体育频道」组，也仍归央视。

FORCE_CCTV_NAME_TO_CCTV = False

CCTV_NAME_PATTERN = re.compile(r"(cctv|中央电视台|中央[一二三四五六七八九十0-9]+台)", re.IGNORECASE)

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
    """频道名归一化：先查别名，再删噪声词和符号。

    归一化后若仍为空，用「unknown+名称指纹」兜底，避免多个毫不相干的频道被并成同一个
    去重 key 从而互相吞并、只剩 6 条线路。
    """
    def _fallback(raw: str) -> str:
        return "unknown_" + hashlib.md5(str(raw).encode("utf-8")).hexdigest()[:8]

    if not name:
        return _fallback("")
    n = name.lower().strip()
    # 先查别名（用原始小写，保留 + - 等）
    if n in ALIAS_MAP:
        return ALIAS_MAP[n]
    # [新增] CCTV / 央视 系列自动归一：把「CCTV-2」「CCTV2财经」「CCTV13新闻」统一成
    #        「cctv2」「cctv13」，让同一频道的不同写法聚在一起（别名排序与去重都受益）；
    #        同时保留「+」写成 cctvNplus，避免「CCTV-5+」被噪声词清洗成「cctv5」而与 CCTV-5 错误合并。
    m = re.match(r"(?:cctv|中央电视台|中国中央电视台|央视|中央)[\-\s]*(\d+)(?:\s*(\+|plus))?", n)
    if m:
        return f"cctv{m.group(1)}{'plus' if m.group(2) else ''}"
    # 去掉噪声词
    for word in NOISE_WORDS:
        n = n.replace(word, "")
    # 只保留字母数字和中文
    n = re.sub(r'[^\w\u4e00-\u9fff]', '', n)
    if n in ALIAS_MAP:
        return ALIAS_MAP[n]
    return n if n else _fallback(name)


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


# [新增] 上游畸形数据的特征：User-Agent 片段、残缺属性片段

UA_NOISE_RE = re.compile(r"(?i)\b(?:mozilla|applewebkit|webkit|chrome|safari|firefox|gecko|like\s+gecko|edg|opr)\b")

UA_STRIP_RE = re.compile(r"(?i)\b(?:mozilla|applewebkit|webkit|chrome|safari|firefox|edg|opr)/[^\s,;]*")

ATTR_FRAGMENT_RE = re.compile(r'[a-zA-Z][a-zA-Z0-9\-]*\s*=\s*"')


def sanitize_text(text: str) -> str:
    """清掉会破坏 m3u8 结构或来自上游畸形数据的垃圾内容。

    - 英文双引号：频道名里出现 " 会把 m3u8 的属性引号截断，壳子解析直接失败（空频道 / 闪退）；
    - UA 指纹 / 残缺属性片段：部分上游把 User-Agent、group-title= 误插进了名字位置；
    - 控制字符：换行、制表符等。
    """
    if text is None:
        return ""
    t = str(text)
    t = UA_STRIP_RE.sub(" ", t)
    t = re.sub(r"(?i)\blike\s+gecko\b", " ", t)
    t = re.sub(r'[a-zA-Z][a-zA-Z0-9\-]*\s*=\s*', " ", t)
    t = t.replace('"', " ").replace("'", " ")
    t = re.sub(r"[\u200b-\u200f\u202a-\u202e\ufeff]", "", t)
    t = re.sub(r"[\x00-\x1f\x7f]", " ", t)
    t = re.sub(r"[ \t\u3000]+", " ", t)
    return t.strip(" ,;|/-").strip()


def sanitize_url(url: str) -> str:
    """清洗源地址：去掉首尾引号 / 尖括号 / 逗号分号等脏字符，删掉控制符。

    上游偶尔把 UA 或引号粘在地址行末尾（如 ``...live.m3u8?zjiangsd"``），
    直接写进 m3u8 会变成非法地址，这里统一修掉。
    """
    if url is None:
        return ""
    u = str(url).strip()
    u = u.strip('"\'<>`').strip()
    u = u.rstrip(",;")
    u = re.sub(r"[\x00-\x1f\x7f\"<>]", "", u)
    return u.strip()


# [新增] 广告 / 跟踪类 query 参数（前缀匹配），删掉它们能显著缩短地址、避免壳子闪退
TRACKING_PARAM_PREFIXES = ("ads.", "utm_", "_fw_", "afid=", "gclid=", "fbclid=")


def strip_tracking_params(url: str) -> str:
    """[新增] 去掉地址里的广告 / 跟踪参数。

    部分源（如 Xumo 的 SSAI 地址）会把几十个 ``ads._fw_*`` 参数塞进地址，把单行撑到
    1000+ 字符；老旧车机壳子按定长缓冲解析时容易崩溃闪退。删掉这些参数后地址仍可正常
    拉流（它们是广告统计用，不影响播放），同时行长大减。
    """
    if not url or "?" not in url or not STRIP_TRACKING_PARAMS:
        return url
    head, _, query = url.partition("?")
    if not query:
        return url
    kept = []
    for pair in query.split("&"):
        if not pair:
            continue
        low = pair.lower()
        if any(low.startswith(pref) for pref in TRACKING_PARAM_PREFIXES):
            continue
        kept.append(pair)
    return head + ("?" + "&".join(kept) if kept else "")


def parse_extinf_name(line: str) -> str:
    """从 #EXTINF 行里安全提取频道名。

    正常情况下频道名是第一个逗号之后的内容；但部分上游把 User-Agent 或残缺属性片段
    插进了名字位置，形如
    ``... group-title="体育",like Gecko) Chrome/120.0.0.0 Safari/537.36" group-title="Sports",M4 Sport (1080p)``，
    这时真正的频道名只落在最后一个逗号之后。这里据此取出真名，避免把带英文引号的
    垃圾写进 m3u8（那会让壳子解析失败、显示空频道甚至闪退）。
    """
    tail = line.split(",", 1)[1] if "," in line else ""
    if not tail:
        return ""
    if ('"' in tail) or ATTR_FRAGMENT_RE.search(tail) or UA_NOISE_RE.search(tail):
        tail = tail.split(",")[-1]
    return sanitize_text(tail)


def is_foreign_name(name: str) -> bool:
    """[新增] 判断是否为「纯外文名」的境外频道。

    名字里没有任何中文 / 日文 / 韩文，也不带 cctv、港澳台等华语特征时，
    视为境外频道（境内用户打开基本是空频道）。
    """
    if not name:
        return False
    if re.search(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]", name):
        return False
    low = name.lower()
    return not any(h in low for h in FOREIGN_NAME_SAFE_HINTS)


def is_event_channel(name: str) -> bool:
    """[新增] 判断是否为「赛事回放 / 直播场次」类瞬时频道。"""
    if not name:
        return False
    if EVENT_TIME_RE.search(name):
        return True
    return any(kw in name for kw in EVENT_KEYWORDS)


# [新增] 上游「已知不可靠」标记的匹配正则（成对中括号标记）
MARKER_RE = re.compile(r"\[[^\]]*\]")


def is_unreliable_channel(name: str) -> bool:
    """[新增] 判断频道是否为上游已标注「不可靠 / 不可常态化访问」的源。

    iptv-org 等上游会给源打 [Geo-blocked]（地区封锁）、[Not 24/7]（非全天播出）、
    [Offline] 等标记；这类源在境内点开基本是空频道，是「接口里一堆空频道」的直接来源。
    """
    if not name:
        return False
    low = name.lower()
    return any(mk in low for mk in UNRELIABLE_MARKERS)


def strip_unreliable_markers(name: str) -> str:
    """[新增] 把频道名里的 [Not 24/7] / [Geo-blocked] / [10.0M 1080P] 等标记去掉。

    只清理上游的状态标记与画质标记，避免名字里堆方括号影响车机显示。
    """
    if not name:
        return name

    def _repl(m):
        token = m.group(0)
        if token.lower() in UNRELIABLE_MARKERS or re.match(r"\[[0-9.]+\s*M\s*[0-9a-zA-Z]*\]", token):
            return " "
        return token

    cleaned = MARKER_RE.sub(_repl, name)
    return re.sub(r"[ \t\u3000]+", " ", cleaned).strip()


def map_upstream_group(group: str) -> Optional[str]:
    """[新增] 把上游分组名映射到本工具大类；无法唯一判定时返回 None（交回频道名判断）。

    - 央视 / CCTV 系列（含「央视付费频道」「央视国际频道」等）统一归「央视」，
      与频道名里带 cctv 的判定保持一致；
    - 「央视卫视」这类把两个大类拼在一起的分组不强行归类，避免把纯卫视台塞进央视；
    - 其余分组只在「唯一命中一个大类」时才采纳。
    """
    if not group:
        return None
    g = str(group).strip().lower()
    if not g or g in ("未分类", "未知", "unknown", "none", "null"):
        return None

    # 央视 / CCTV 系列：只要分组名里出现这些特征，就继承为「央视」
    is_cctv = any(k in g for k in ("央视", "中央电视", "中央台", "cctv", "cgtn"))
    # 但要排除「央视卫视」这种央视与卫视合并的混合分组
    if is_cctv and "卫视" in g:
        return None
    if is_cctv:
        return "央视"

    hits: List[str] = []
    for cat, keywords in UPSTREAM_GROUP_RULES:
        if any(kw in g for kw in keywords):
            if cat not in hits:
                hits.append(cat)
    # 只采纳唯一命中；映射结果为「其他」时不要直接采纳，交回频道名判断，
    # 让本可识别的频道不因上游标了「其他/未分类」而落入「其他」大类
    if len(hits) == 1 and hits[0] != "其他":
        return hits[0]
    return None


def classify_channel(name: str, group: str = "", source_hint: str = "") -> str:
    """频道归类：先继承上游已归好的大类，再按频道名关键词，最后用源地址注释兜底"""
    # [新增] 0) 频道名明确是 CCTV/央视系列时保持归「央视」（与原分类行为一致）
    if FORCE_CCTV_NAME_TO_CCTV and CCTV_NAME_PATTERN.search(name or ""):
        return "央视"
    # [新增] 1) 优先继承上游已归好的大类（m3u 的 group-title / txt 的 #genre# / #EXTGRP）
    if ENABLE_UPSTREAM_GROUP:
        cat = map_upstream_group(group)
        if cat:
            return cat
    # 2) 原有逻辑：频道名 + 组名关键词匹配
    text = (name + " " + group).lower()
    for cat, keywords in CAT_RULES:
        if any(kw in text for kw in keywords):
            return cat
    # [新增] 3) 上游源地址上方注释里给出的大类（如 iptv-upstreams.txt 里的「# 日本台」）
    if ENABLE_UPSTREAM_GROUP and source_hint:
        cat = map_upstream_group(source_hint)
        if not cat:
            hint_text = str(source_hint).lower()
            for c, keywords in CAT_RULES:
                if any(kw in hint_text for kw in keywords):
                    cat = c
                    break
        if cat:
            return cat
    # [新增] 频道名含日文假名（平假名 / 片假名）的，判为「日本」频道，
    #        用于收纳各类日本 FAST 频道（如「アニマックス FREE (FAST)」），避免落入「其他」
    if re.search(r"[\u3040-\u309f\u30a0-\u30ff]", name or ""):
        return "日本"
    return "其他"


def is_valid_url(url: str) -> bool:
    """协议白名单 + 基础合法性检查"""
    if not url:
        return False
    url = sanitize_url(url)
    if not url:
        return False
    # [新增] 含空白 / 引号 / 尖括号 / 反斜杠 / 非 ASCII 的地址一律丢弃：
    #        写进 m3u8 会破坏解析，壳子会把它当成空频道
    if any(ch.isspace() for ch in url) or any(ch in url for ch in '"\'<>`\\'):
        return False
    try:
        if hasattr(url, "isascii") and not url.isascii():
            return False
    except Exception:
        pass
    try:
        parsed = urlparse(url)
        # 严格限制协议为 http/https
        if parsed.scheme.lower() not in ALLOWED_SCHEMES:
            return False
        if not parsed.hostname:
            return False
        # 过滤本地/无效地址
        if any(bad in parsed.hostname for bad in ["127.0.0.1", "localhost", "0.0.0.0", "example.com"]):
            return False
        return True
    except Exception:
        return False


# [新增] 自然序排序键：把文本切成 (类型, 值) 片段，让 cctv2 排在 cctv10 之前

def _text_sort_bytes(s: str) -> bytes:
    """把文本转成可比较的排序字节：中文按 GBK 编码。

    GB2312/GBK 的一级汉字区本身就是按拼音排列的，因此用 GBK 字节比较即可得到
    近似拼音序，避免「浙江卫视」排在「湖南卫视」前面这种按 Unicode 码位排出来的乱序；
    非中文字符仍按 UTF-8 编码。
    """
    out = bytearray()
    for ch in s:
        try:
            out += ch.encode("gbk")
        except UnicodeEncodeError:
            out += ch.encode("utf-8")
    return bytes(out) if out else b""


def natural_key(text: str):
    """自然排序键：中文字符按拼音序、数字按数值比较。

    这样 cctv2 会排在 cctv10 之前，湖南卫视会排在浙江卫视之前。
    """
    if not text:
        return ((2, 0, b""),)
    parts = re.split(r"([0-9]+)", text)
    key = []
    for part in parts:
        if not part:
            continue
        if part.isdigit():
            key.append((0, int(part), b""))
        else:
            key.append((1, 0, _text_sort_bytes(part.lower())))
    return tuple(key) if key else ((2, 0, b""),)


# [新增] 抽取频道名中的数字（第一段连续数字），用于「数字排序」

def name_number(name: str) -> int:
    """频道名里的序号数字；没有数字的排在有数字的前面"""
    m = re.search("[0-9]+", name or "")
    return int(m.group()) if m else -1


# ================= 可用性探测 =================

PROBE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Accept": "*/*",
}

VALID_CT_KEYWORDS = ("mpegurl", "vnd.apple", "octet-stream", "video", "text/plain", "application/x-mpegurl")

# [新增] 明确是「播放列表」的 Content-Type；以及网页 / JSON 等「不是播放流」的特征
PLAYLIST_CT_KEYWORDS = ("mpegurl", "vnd.apple", "x-mpegurl")
VIDEO_CT_KEYWORDS = ("octet-stream", "video/", "mp2t", "mp4")
NON_STREAM_MARKERS = (b"<html", b"<!doctype", b"<head", b"<body", b"<?xml", b"{")


def _extract_first_variant(chunk: bytes, base_url: str) -> str:
    """从 master playlist 的前若干字节里找出第一个码率变体的绝对地址。

    #EXT-X-STREAM-INF 的下一行（跳过空行与注释行）就是变体地址，可能是相对路径，
    用 urljoin 补全。找不到可用变体时返回空串。
    """
    text = chunk.decode("utf-8", "ignore")
    lines = [ln.strip() for ln in text.splitlines()]
    for i, ln in enumerate(lines):
        if ln.startswith("#EXT-X-STREAM-INF"):
            for nxt in lines[i + 1:]:
                if not nxt or nxt.startswith("#"):
                    continue
                return urljoin(base_url, nxt)
            return ""
    return ""


def _variant_is_playable(variant_url: str) -> bool:
    """拉取码率变体，读到 #EXTM3U 才算真能取到媒体列表（只读前 1KB，读完立即断开）。"""
    try:
        v = requests.get(variant_url, headers=PROBE_HEADERS, timeout=PROBE_TIMEOUT,
                         stream=True, allow_redirects=True)
        try:
            if v.status_code != 200:
                return False
            data = next(v.iter_content(1024), b"")
            return bool(data) and b"#EXTM3U" in data
        finally:
            v.close()
    except Exception:
        return False


def _probe_once(url: str) -> Tuple[bool, float]:
    """单次可用性探测，返回 (是否可播, 本次耗时毫秒)。

    [本轮加严] 判活的充分必要条件：
      1) 真读到播放列表头（#EXTM3U）；返回网页 / JSON / 空响应的，一律判死
         （这类「假活」正是接口里显示空频道的主要来源）；
      2) 若是 master playlist（含 #EXT-X-STREAM-INF），还要能拉取第一个码率变体并读到
         #EXTM3U，否则判死（播放列表能拉到、变体全是死链的源，在壳子里同样表现为空频道）。
    只做 GET 读前若干字节，不再 HEAD 试探（服务器不支持 HEAD 时会白等一轮）；
    异常与失败一律立刻返回，死链只花一次请求成本。
    """
    t0 = time.perf_counter()

    def _cost() -> float:
        return (time.perf_counter() - t0) * 1000.0

    try:
        low_url = url.lower().split("?")[0].split("#")[0]
        is_m3u = low_url.endswith(".m3u8") or low_url.endswith(".m3u")

        r = requests.get(url, headers=PROBE_HEADERS, timeout=PROBE_TIMEOUT,
                         stream=True, allow_redirects=True)
        try:
            if r.status_code != 200:
                return False, _cost()
            ct = (r.headers.get("Content-Type") or "").lower()
            chunk = next(r.iter_content(2048), b"")
        finally:
            r.close()

        if not chunk:
            return False, _cost()

        # 真·播放列表：先认列表头，避免把列表内容里的花括号误判成 JSON 而误杀好源
        if b"#EXTM3U" not in chunk:
            head = chunk[:512].lower()
            if any(m in head for m in NON_STREAM_MARKERS):
                return False, _cost()
            if REQUIRE_PLAYLIST_HEAD:
                # 没读到列表头时，只放行「.m3u8/.m3u 且明确播放类 Content-Type」
                if is_m3u and any(k in ct for k in PLAYLIST_CT_KEYWORDS + VIDEO_CT_KEYWORDS):
                    return True, _cost()
                return False, _cost()
            # 兼容旧行为（REQUIRE_PLAYLIST_HEAD=False）
            if any(k in ct for k in VALID_CT_KEYWORDS):
                return True, _cost()
            return False, _cost()

        # 到这里已确认是播放列表；若是 master，继续验证第一个码率变体真能取到媒体列表
        if RECHECK_VARIANT and b"#EXT-X-STREAM-INF" in chunk:
            variant = _extract_first_variant(chunk, url)
            if not variant or not _variant_is_playable(variant):
                return False, _cost()
        return True, _cost()
    except Exception:
        return False, _cost()


def probe_url_quality(url: str) -> Dict:
    """[新增] 单条线路的完整探测：可用性 + 播放速度 + 稳定性 + 综合质量分

    质量分 = 稳定性(探测成功率) * QUALITY_STABILITY_WEIGHT + 速度分
    分数越高代表这条线路播放越快、越稳定，用于后续按质量排序与去重。
    """
    attempts = max(1, int(PROBE_ATTEMPTS))
    ok_count = 0
    used = 0
    latencies = []
    for _ in range(attempts):
        used += 1
        ok, cost_ms = _probe_once(url)
        if ok:
            ok_count += 1
            latencies.append(cost_ms)
        elif BREAK_ON_PROBE_FAIL:
            # [本轮修复] 真正落实 BREAK_ON_PROBE_FAIL：任一次探测失败即中止后续尝试。
            #            之前这个开关只写进配置、代码里从未实现，死链要白白跑满 3 次超时
            #            （每条 3 秒），上万条源时总耗时被拖垮；现在死链 1 次就结束。
            break
    # 稳定性以「实际尝试次数」为分母：第一次就失败的源成功率记 0、成功一次后失败的记 0.5，
    # 比旧实现里的 1/3、2/3 更能干脆地被稳定性判据识别出来
    success_rate = ok_count / float(used) if used else 0.0
    ok = ok_count > 0
    avg_latency_ms = sum(latencies) / float(len(latencies)) if latencies else PROBE_TIMEOUT * 1000.0
    # [新增] 延迟抖动：同一条线路多次探测的耗时波动，越小越稳定
    jitter_ms = float(statistics.pstdev(latencies)) if len(latencies) >= 2 else 0.0
    speed_score = max(0.0, QUALITY_SPEED_MAX - max(0.0, avg_latency_ms - QUALITY_SPEED_FLOOR_MS) / QUALITY_SPEED_SLOPE_MS)
    quality = success_rate * QUALITY_STABILITY_WEIGHT + speed_score if ok else 0.0
    return {
        "ok": ok,
        "success_rate": success_rate,
        "avg_latency_ms": avg_latency_ms,
        "jitter_ms": jitter_ms,
        "quality": quality,
    }


def probe_url(url: str) -> Tuple[str, bool]:
    """探测单个 URL 是否可播。返回 (url, ok)（保留原有签名，内部复用带质量分的探测）"""
    return url, probe_url_quality(url)["ok"]


def probe_all(channels: List[Dict]) -> List[Dict]:
    """[优化] 并发探测所有频道，返回可播的；同时为每条线路写入速度/稳定性/质量分"""
    if not ENABLE_PROBE or not channels:
        return channels
    unique_urls = list({ch["url"] for ch in channels})
    print(f"开始可用性探测 {len(unique_urls)} 条唯一线路 / 共 {len(channels)} 条 "
          f"(并发 {PROBE_WORKERS}, 每条尝试 {PROBE_ATTEMPTS} 次)...")
    detail_by_url: Dict[str, Dict] = {}
    with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as ex:
        futures = {ex.submit(probe_url_quality, url): url for url in unique_urls}
        done = 0
        for fut in as_completed(futures):
            url = futures[fut]
            done += 1
            try:
                detail_by_url[url] = fut.result()
            except Exception:
                detail_by_url[url] = {"ok": False, "quality": 0.0, "success_rate": 0.0, "avg_latency_ms": 0.0, "jitter_ms": 0.0}
            if done % 50 == 0:
                alive_now = sum(1 for d in detail_by_url.values() if d.get("ok"))
                print(f"  探测进度 {done}/{len(unique_urls)}, 可用 {alive_now}")
    alive = []
    for ch in channels:
        d = detail_by_url.get(ch["url"]) or {"ok": False, "quality": 0.0, "success_rate": 0.0, "avg_latency_ms": 0.0, "jitter_ms": 0.0}
        ch["probe_ok"] = d.get("ok", False)
        ch["quality"] = d.get("quality", 0.0)
        ch["success_rate"] = d.get("success_rate", 0.0)
        ch["avg_latency_ms"] = d.get("avg_latency_ms", 0.0)
        ch["jitter_ms"] = d.get("jitter_ms", 0.0)
        if ch["probe_ok"]:
            alive.append(ch)
    print(f"探测完成: 可用 {len(alive)} / {len(channels)}")
    return alive


# ================= 严格可播门槛（本轮新增） =================

def needs_strict_gate(ch: Dict) -> bool:
    """判断该频道是否需要过「严格可播门槛」。

    本轮按你的要求放宽了两类过滤：赛事回放 / 直播场次类瞬时频道、纯外文名境外频道
    （含境外体育源）。这两类没有大量可替代线路，必须逐条验证「真能稳定快速播放」，
    因此单独适用严格门槛；国内常青频道不受影响，仍按原有去重规则处理。
    """
    name = ch.get("name", "") or ""
    if not FILTER_FOREIGN_CHANNELS and is_foreign_name(name):
        return True
    if not DROP_EVENT_CHANNELS and is_event_channel(name):
        return True
    # [本轮新增] 上游标了 [Geo-blocked] / [Not 24/7] 等「已知不可靠」标记、但本轮选择保留的源，
    #            同样必须过严格门槛：标记源可以留，但必须真能稳定快速播放，否则点开仍是空频道 / 卡顿
    if not DROP_UNRELIABLE_MARKERS and ch.get("_unreliable_marked"):
        return True
    return False


def _recompute_quality(ch: Dict) -> None:
    """按当前的 成功率 / 平均延迟 重算综合质量分，供排序与去重使用。"""
    rate = float(ch.get("success_rate", 0.0) or 0.0)
    lat = float(ch.get("avg_latency_ms", 0.0) or 0.0)
    speed = max(0.0, QUALITY_SPEED_MAX - max(0.0, lat - QUALITY_SPEED_FLOOR_MS) / QUALITY_SPEED_SLOPE_MS)
    ch["quality"] = rate * QUALITY_STABILITY_WEIGHT + speed


def apply_strict_gate(channels: List[Dict]) -> List[Dict]:
    """[新增] 严格可播门槛：对本轮放宽保留的两类频道逐条验证「真能稳定快速播放」。

    三条必须同时满足：稳定性（多轮探测全成功，或成功率 ≥ STRICT_MIN_SUCCESS_RATE）、
    速度（平均延迟 ≤ STRICT_MAX_LATENCY_MS）、平稳（延迟抖动 ≤ STRICT_MAX_JITTER_MS）。
    通过初筛的再按 STRICT_REVERIFY 做一轮独立复检（复检同样要求全部成功），
    排除「某一轮刚好通、实际播放会断」的侥幸源；达不到门槛的一律剔除。
    初筛复用已有探测数据（不再发请求），复检用线程池并发，避免逐条串行拖慢整体。
    两轮探测取更保守的指标回写该线路，供后续排序与去重使用。
    """
    if not STRICT_GATE_ENABLED or not ENABLE_PROBE or not channels:
        return channels
    strict_items = [ch for ch in channels if needs_strict_gate(ch)]
    if not strict_items:
        return channels

    rate_floor = 1.0 if STRICT_REQUIRE_ALL_OK else float(STRICT_MIN_SUCCESS_RATE)
    fail_count = 0
    fail_examples: List[str] = []

    # 第一层：三道初筛（纯计算，无网络请求）
    candidates: List[Dict] = []
    for ch in strict_items:
        rate = float(ch.get("success_rate", 0.0) or 0.0)
        lat = float(ch.get("avg_latency_ms", 0.0) or 0.0)
        jit = float(ch.get("jitter_ms", 0.0) or 0.0)
        reason = ""
        if rate < rate_floor:
            reason = f"成功率 {rate:.2f}"
        elif STRICT_MAX_LATENCY_MS > 0 and lat > STRICT_MAX_LATENCY_MS:
            reason = f"延迟 {lat:.0f}ms"
        elif STRICT_MAX_JITTER_MS > 0 and jit > STRICT_MAX_JITTER_MS:
            reason = f"抖动 {jit:.0f}ms"
        if reason:
            fail_count += 1
            if len(fail_examples) < 10:
                fail_examples.append(f'{ch["name"]} [{reason}]')
            continue
        candidates.append(ch)

    print(f"严格可播门槛: 校验 {len(strict_items)} 条（赛事回放 / 境外源），"
          f"初筛通过 {len(candidates)} 条"
          + ("，开始并发复检..." if (STRICT_REVERIFY and candidates) else ""))

    # 第二层：独立复检（并发请求），排除「某一轮刚好通」的侥幸源
    reverify_fail = 0
    passed_ids = set()
    if STRICT_REVERIFY and candidates:
        with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as ex:
            futures = {ex.submit(probe_url_quality, ch["url"]): ch for ch in candidates}
            done = 0
            for fut in as_completed(futures):
                ch = futures[fut]
                done += 1
                try:
                    again = fut.result()
                except Exception:
                    again = {"success_rate": 0.0, "avg_latency_ms": 0.0, "jitter_ms": 0.0}
                r_rate = float(again.get("success_rate", 0.0) or 0.0)
                r_lat = float(again.get("avg_latency_ms", 0.0) or 0.0)
                r_jit = float(again.get("jitter_ms", 0.0) or 0.0)
                reason = ""
                if r_rate < rate_floor:
                    reason = f"复检成功率 {r_rate:.2f}"
                elif STRICT_MAX_LATENCY_MS > 0 and r_lat > STRICT_MAX_LATENCY_MS:
                    reason = f"复检延迟 {r_lat:.0f}ms"
                elif STRICT_MAX_JITTER_MS > 0 and r_jit > STRICT_MAX_JITTER_MS:
                    reason = f"复检抖动 {r_jit:.0f}ms"
                if reason:
                    reverify_fail += 1
                    fail_count += 1
                    if len(fail_examples) < 10:
                        fail_examples.append(f'{ch["name"]} [{reason}]')
                    continue
                ch["success_rate"] = min(float(ch.get("success_rate", 0.0) or 0.0), r_rate)
                ch["avg_latency_ms"] = max(float(ch.get("avg_latency_ms", 0.0) or 0.0), r_lat)
                ch["jitter_ms"] = max(float(ch.get("jitter_ms", 0.0) or 0.0), r_jit)
                _recompute_quality(ch)
                passed_ids.add(id(ch))
                if done % 100 == 0:
                    print(f"  复检进度 {done}/{len(candidates)}，通过 {len(passed_ids)}")
    else:
        for ch in candidates:
            passed_ids.add(id(ch))

    result: List[Dict] = []
    for ch in channels:
        if needs_strict_gate(ch):
            if id(ch) in passed_ids:
                result.append(ch)
        else:
            result.append(ch)
    print(f"严格可播门槛: 通过 {len(passed_ids)} / {len(strict_items)}，"
          f"剔除 {fail_count} 条（其中复检未通过 {reverify_fail} 条）")
    for s in fail_examples:
        print(f"    - 剔除: {s}")
    return result


# ================= 解析引擎 =================

def parse_m3u_content(text: str) -> List[Dict]:
    channels = []
    current_ch = None
    pending_group = ""  # [新增] #EXTGRP:分组名 指定的分组，供其后缺 group-title 的频道继承
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        # [新增] 兼容「#EXTGRP:分组名」写法（与 group-title 等效的上游大类）
        #        按位置区分：#EXTINF 之后 = 当前频道的分组（不外溢）；
        #                     #EXTINF 之前 = 其后频道的默认分组
        if line.startswith("#EXTGRP:"):
            grp = sanitize_text(line.split(":", 1)[1])
            if current_ch is not None:
                if not current_ch.get("group"):
                    current_ch["group"] = grp
            else:
                pending_group = grp
            continue
        if line.startswith("#EXTINF"):
            info = {"name": "", "group": "", "logo": "", "tvg_id": ""}
            # [修复] 用真名提取：上游把 UA / 属性片段插进名字位置时取最后一个逗号之后的名字，
            #        避免把带英文引号的垃圾写进 m3u8（会让壳子解析失败、显示空频道甚至闪退）
            raw_tail = line.split(",", 1)[1] if "," in line else ""
            info["name"] = parse_extinf_name(line)
            info["_dirty_name"] = bool('"' in raw_tail) or bool(ATTR_FRAGMENT_RE.search(raw_tail)) \
                or bool(UA_NOISE_RE.search(raw_tail))
            attrs = dict(re.findall(r'([a-zA-Z0-9\-]+)="([^"]*)"', line))
            info["group"] = sanitize_text(attrs.get("group-title", "") or pending_group)
            info["logo"] = sanitize_url(attrs.get("tvg-logo", ""))
            info["tvg_id"] = sanitize_text(attrs.get("tvg-id", ""))
            # [新增] 兜底：没有逗号后的名字时，退回 tvg-name / tvg-id，避免出现无名空频道
            if not info["name"]:
                info["name"] = sanitize_text(attrs.get("tvg-name", "")) or info["tvg_id"]
            current_ch = info
        elif not line.startswith("#") and current_ch:
            current_ch["url"] = sanitize_url(line)
            current_ch["_dirty_url"] = (sanitize_url(line) != line)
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
        # [新增] 兼容 TVBox 标准 txt 分组行「组名,#genre#」
        if line.lower().endswith("#genre#"):
            g = sanitize_text(line[:-len("#genre#")].rstrip(",， \t"))
            if g:
                current_group = g
            continue
        # 分组行：以 # 结尾且不含逗号
        if line.endswith("#") and "," not in line:
            g = sanitize_text(line.replace("#", ""))
            if g:
                current_group = g
            continue
        if "," in line:
            parts = line.split(",", 1)
            if len(parts) == 2:
                name_part = sanitize_text(parts[0])
                url_part = sanitize_url(parts[1])
                # 这里不限制协议，交给后续 is_valid_url 统一过滤
                if url_part.startswith(("http", "rtmp", "udp", "rtp", "rtsp")):
                    channels.append({
                        "name": name_part, "url": url_part,
                        "group": current_group, "logo": "", "tvg_id": "",
                        "_dirty_url": (url_part != parts[1].strip()),
                    })
    return channels


def auto_detect_and_parse(text: str) -> List[Dict]:
    if "#EXTM3U" in text or "#EXTINF" in text:
        return parse_m3u_content(text)
    return parse_txt_content(text)


# ================= 核心业务逻辑 =================

def load_upstreams() -> List[Tuple[str, str]]:
    """[调整] 读取上游源地址，同时把每个地址上方最近的注释作为它的「大类提示」返回。

    返回 [(源地址, 大类提示), ...]；注释为空则提示为空串。
    """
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

    entries: List[Tuple[str, str]] = []
    pending_hint = ""
    try:
        with open(UPSTREAM_FILE, 'r', encoding='utf-8') as f:
            for line in f:
                raw = line.strip()
                if not raw:
                    continue
                if raw.startswith("#"):
                    # [新增] 注释行：作为紧随其后那条源地址的大类提示（如「# 日本台（NHK…）」）
                    hint_text = raw.lstrip("#").strip()
                    # [本轮修复] 说明性注释（如文件头的「# 在此处添加你的 IPTV 源地址」
                    #            「# 支持 M3U 和 TXT 格式」）不当成大类提示，
                    #            避免把文件头说明误当成第一个源的大类
                    if hint_text and not any(k in hint_text for k in HINT_IGNORE_KEYWORDS):
                        pending_hint = hint_text
                    continue
                entries.append((raw, pending_hint))
                pending_hint = ""
    except Exception as e:
        print(f"读取上游文件失败: {e}")
    return entries


def fetch_url(url: str, timeout: int = 10) -> Optional[str]:
    try:
        resp = requests.get(url, headers=PROBE_HEADERS, timeout=timeout)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or 'utf-8'
        return resp.text
    except Exception as e:
        print(f"  [错误] 抓取失败 {url}: {str(e)[:50]}")
        return None


def collect_sources(entries: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """[调整] 并发抓取上游，返回 [(内容, 大类提示), ...]"""
    texts: List[Tuple[str, str]] = []
    if not entries:
        print("上游源列表为空，请检查 iptv-upstreams.txt")
        return texts
    print(f"开始并发抓取 {len(entries)} 个上游源...")
    with ThreadPoolExecutor(max_workers=5) as executor:
        future_to_item = {executor.submit(fetch_url, url): (url, hint) for url, hint in entries}
        for future in as_completed(future_to_item):
            url, hint = future_to_item[future]
            try:
                content = future.result()
                if content:
                    texts.append((content, hint))
                    print(f"  [成功] {url}")
                else:
                    print(f"  [跳过] {url} (内容为空)")
            except Exception as e:
                print(f"  [异常] {url}: {e}")
    return texts


# [新增] m3u8 成品格式自检：逐行校验，防止脏行写进接口导致空频道 / 闪退

def validate_m3u8(content: str) -> List[str]:
    """[新增] 对生成的 m3u8 做格式自检，返回问题描述列表（空列表表示全部通过）。

    校验项：是否有 #EXTM3U 头、频道名是否为空或含英文引号、地址是否合法且不过长、
    结构是否成对（#EXTINF 后紧跟地址）。
    """
    issues: List[str] = []
    lines = content.splitlines()
    if not lines or not lines[0].startswith("#EXTM3U"):
        issues.append("缺少 #EXTM3U 头")
    i = 1
    while i < len(lines):
        line = lines[i]
        if line.startswith("#EXTINF"):
            tail = line.split(",", 1)[1] if "," in line else ""
            if not tail.strip():
                issues.append(f"第{i + 1}行频道名为空")
            if '"' in tail:
                issues.append(f"第{i + 1}行频道名含英文引号")
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            if not nxt.startswith("http"):
                issues.append(f"第{i + 2}行不是合法地址")
            elif any(c.isspace() for c in nxt) or (MAX_URL_LENGTH > 0 and len(nxt) > MAX_URL_LENGTH):
                issues.append(f"第{i + 2}行地址异常(空白/超长)")
            i += 2
            continue
        if line.startswith("#"):
            i += 1
            continue
        if line and not line.startswith("http"):
            issues.append(f"第{i + 1}行结构异常: {line[:40]}")
        i += 1
    return issues


def process_iptv_sources(raw_texts) -> str:
    all_channels = []
    for i, item in enumerate(raw_texts):
        # [新增] 兼容 (文本, 大类提示) 与纯文本两种入参
        if isinstance(item, (tuple, list)) and len(item) == 2:
            text, hint = item
        else:
            text, hint = item, ""
        if not text:
            continue
        try:
            parsed = auto_detect_and_parse(text)
            for ch in parsed:
                ch["source_hint"] = hint
            all_channels.extend(parsed)
        except Exception as e:
            print(f"  [解析错误] 源 {i+1}: {e}")
    print(f"解析完成，共获取原始频道: {len(all_channels)}")
    dirty_names = sum(1 for ch in all_channels if ch.get("_dirty_name"))
    dirty_urls = sum(1 for ch in all_channels if ch.get("_dirty_url"))
    if dirty_names or dirty_urls:
        print(f"上游畸形数据清理: 含 UA/属性残留的脏频道名 {dirty_names} 个, 脏地址 {dirty_urls} 个")

    # 1) 地址瘦身 + 协议/合法性过滤 (关键步骤：丢弃 udp/rtp/rtsp/rtmp)
    #    [新增] 先删广告 / 跟踪参数（超长地址是车机闪退的主要诱因），再判超长与合法性
    too_long = 0
    for ch in all_channels:
        ch["url"] = strip_tracking_params(sanitize_url(ch.get("url", "")))
        if MAX_URL_LENGTH and len(ch["url"]) > MAX_URL_LENGTH:
            too_long += 1
    valid_channels = [ch for ch in all_channels
                      if ch.get("url")
                      and (not MAX_URL_LENGTH or len(ch["url"]) <= MAX_URL_LENGTH)
                      and is_valid_url(ch["url"])]
    discarded_count = len(all_channels) - len(valid_channels)
    if STRIP_TRACKING_PARAMS:
        print("地址瘦身: 已清理广告 / 跟踪参数 (ads.* / utm_* 等)")
    print(f"地址长度过滤: 丢弃超长地址(>{MAX_URL_LENGTH}) {too_long} 个")
    print(f"协议过滤: 丢弃非法/超长/非HTTP- HTTPS源 {discarded_count} 个, 保留 {len(valid_channels)}")
    all_channels = valid_channels

    # 1.5) [本轮新增] 清理频道名里的上游状态 / 画质标记（[Not 24/7] / [Geo-blocked] / [10.0M 1080P] 等）。
    #      这类标记会把名字与分类都带偏、在壳子里显示也很难看；本版已不再依据标记剔除频道，
    #      但标记本身仍要清掉，且必须在归类与去重之前完成。
    marked_cleaned = 0
    for ch in all_channels:
        new_name = strip_unreliable_markers(ch.get("name", ""))
        if new_name != ch.get("name", ""):
            marked_cleaned += 1
            ch["name"] = new_name
    if marked_cleaned:
        print(f"频道名标记清理: 清除上游状态 / 画质标记 {marked_cleaned} 个")

    # 2) 指纹去重
    seen = set()
    unique = []
    for ch in all_channels:
        fp = generate_fingerprint(ch["name"], ch["url"])
        if fp in seen:
            continue
        seen.add(fp)
        # [优化] 归类时带上该源地址注释给出的大类提示，减少「其他」
        ch["cat"] = classify_channel(ch["name"], ch["group"], ch.get("source_hint", ""))
        if not ch["group"] or ch["group"] == "未分类":
            ch["group"] = ch["cat"]
        unique.append(ch)
    print(f"指纹去重后: {len(unique)}")

    # 2.5) [新增] 剔除「纯外文名」境外频道、「赛事回放型」瞬时频道、以及
    #      「上游已标注不可靠」的频道（[Geo-blocked] / [Not 24/7] 等）。
    #      这三类正是「接口里一堆空频道」的主要来源，同时能大幅压缩文件体积、避免壳子闪退。
    #      放在探测之前做，可省掉成千上万条无意义的探测。
    foreign_removed = 0
    event_removed = 0
    unreliable_removed = 0
    if FILTER_FOREIGN_CHANNELS or DROP_EVENT_CHANNELS or DROP_UNRELIABLE_MARKERS:
        filtered = []
        for ch in unique:
            # [新增] 先把 [Not 24/7] / [10.0M 1080P] 这类上游标记从名字里清掉
            ch["name"] = strip_unreliable_markers(ch["name"])
            if FILTER_FOREIGN_CHANNELS and is_foreign_name(ch["name"]):
                foreign_removed += 1
                continue
            if DROP_EVENT_CHANNELS and is_event_channel(ch["name"]):
                event_removed += 1
                continue
            if DROP_UNRELIABLE_MARKERS and is_unreliable_channel(ch["name"]):
                unreliable_removed += 1
                continue
            filtered.append(ch)
        unique = filtered
        if FILTER_FOREIGN_CHANNELS:
            print(f"境外纯外文频道过滤: 剔除 {foreign_removed} 个")
        if DROP_EVENT_CHANNELS:
            print(f"赛事回放型瞬时频道过滤: 剔除 {event_removed} 个")
        if DROP_UNRELIABLE_MARKERS:
            print(f"上游「已知不可靠」标记频道过滤: 剔除 {unreliable_removed} 个")
        print(f"过滤后待探测: {len(unique)} 条")
    else:
        print("整类过滤均已关闭（按你的要求保留赛事回放 / 境外源），"
              "这两类频道改由后续「严格可播门槛」逐条验证能否稳定快速播放")

    # 3) 可用性探测
    unique = probe_all(unique)

    # 3.5) [本轮新增] 严格可播门槛：对「赛事回放 / 境外外文名」这两类本轮放宽保留的频道，
    #      逐条验证「真能稳定快速播放」，达不到门槛的一律剔除（避免重新变成空频道）
    unique = apply_strict_gate(unique)

    # 4) 同频道收敛：同一频道内保留「播放更快、更稳定」的高质量源，去重掉重复源与劣质源
    grouped: Dict[str, List[Dict]] = {}
    for ch in unique:
        key = normalize_name(ch["name"])
        grouped.setdefault(key, []).append(ch)

    final_channels = []
    dup_url_removed = 0
    low_quality_removed = 0
    dropped_examples: List[str] = []
    for key, items in grouped.items():
        # 4.1 同一路源的完全重复（归一 URL 相同）只保留质量最高的那一条
        best_of_url: Dict[str, Dict] = {}
        for ch in items:
            url_fp = normalize_url_for_fp(ch["url"]) or ch["url"]
            old = best_of_url.get(url_fp)
            if old is None:
                best_of_url[url_fp] = ch
            elif float(ch.get("quality", 0.0) or 0.0) > float(old.get("quality", 0.0) or 0.0):
                best_of_url[url_fp] = ch
                dup_url_removed += 1
            else:
                dup_url_removed += 1
        items = list(best_of_url.values())

        # 4.2 按播放质量降序：越快越稳的源越靠前；质量相同时优先带 logo、名字短的
        items.sort(key=lambda x: (-float(x.get("quality", 0.0) or 0.0),
                                  0 if x.get("logo") else 1,
                                  len(x["name"]), x["url"]))

        # 4.3 去重掉明显劣质的源：三道判断互相独立，任一条命中即剔除
        #     a) 稳定性差：探测成功率低于本频道最优源 * STABILITY_RETAIN_RATIO
        #     b) 播放慢：平均延迟高于本频道最优源 * LATENCY_SLOW_FACTOR + LATENCY_SLOW_MARGIN_MS
        #     c) 综合质量差：质量分低于本频道最优源 * QUALITY_RETAIN_RATIO（或不达绝对阈值）
        #     d) 抖动大：多次探测的延迟抖动高于 本频道最优源 + JITTER_TOLERANCE_MS
        #     最后用 MIN_PER_CHANNEL 保底，保证频道不会被剔到一条不剩
        if len(items) > 1:
            best_quality = float(items[0].get("quality", 0.0) or 0.0)  # items 已按质量降序
            best_rate = max(float(x.get("success_rate", 0.0) or 0.0) for x in items)
            best_latency = min(float(x.get("avg_latency_ms", 0.0) or 0.0) for x in items)
            best_jitter = min(float(x.get("jitter_ms", 0.0) or 0.0) for x in items)
            quality_floor = float(MIN_QUALITY_SCORE or 0.0)
            if QUALITY_RETAIN_RATIO > 0 and best_quality > 0:
                quality_floor = max(quality_floor, best_quality * QUALITY_RETAIN_RATIO)
            stability_floor = best_rate * STABILITY_RETAIN_RATIO if STABILITY_RETAIN_RATIO > 0 else 0.0
            latency_ceiling = 0.0
            if LATENCY_SLOW_FACTOR > 0 and best_latency > 0:
                latency_ceiling = best_latency * LATENCY_SLOW_FACTOR + LATENCY_SLOW_MARGIN_MS

            def _drop_reason(ch: Dict) -> str:
                """返回该源被判为差源的原因；空串表示保留"""
                rate = float(ch.get("success_rate", 0.0) or 0.0)
                lat = float(ch.get("avg_latency_ms", 0.0) or 0.0)
                q = float(ch.get("quality", 0.0) or 0.0)
                jit = float(ch.get("jitter_ms", 0.0) or 0.0)
                if stability_floor > 0 and rate < stability_floor:
                    return "稳定性低"
                if latency_ceiling > 0 and lat > latency_ceiling:
                    return "延迟高"
                if JITTER_TOLERANCE_MS > 0 and jit > best_jitter + JITTER_TOLERANCE_MS:
                    return "抖动大"
                if quality_floor > 0 and q < quality_floor:
                    return "质量低"
                return ""

            kept = [ch for ch in items if not _drop_reason(ch)]
            # 保底：至少保留 MIN_PER_CHANNEL 条质量最高的线路，避免频道被剔空
            if len(kept) < MIN_PER_CHANNEL:
                kept_ids = {id(x) for x in kept}
                for ch in items:
                    if id(ch) not in kept_ids:
                        kept.append(ch)
                        kept_ids.add(id(ch))
                    if len(kept) >= MIN_PER_CHANNEL:
                        break
                kept.sort(key=lambda x: (-float(x.get("quality", 0.0) or 0.0),
                                         0 if x.get("logo") else 1,
                                         len(x["name"]), x["url"]))
            if len(kept) < len(items):
                kept_ids = {id(x) for x in kept}
                removed_now = [ch for ch in items if id(ch) not in kept_ids]
                low_quality_removed += len(removed_now)
                for ch in removed_now:
                    if len(dropped_examples) < 12:
                        dropped_examples.append(
                            f'{ch["name"]} [{_drop_reason(ch) or "保底外"}] {ch["url"][:64]}')
                items = kept

        # 4.4 每个归一化频道最多保留 MAX_PER_CHANNEL 条（原有上限不变）
        final_channels.extend(items[:MAX_PER_CHANNEL])
    print(f"同频道收敛后 (每频道≤{MAX_PER_CHANNEL}): {len(final_channels)} "
          f"(去重重复线路 {dup_url_removed}, 去重劣质源 {low_quality_removed})")
    if dropped_examples:
        print("  去重掉的差源示例:")
        for s in dropped_examples:
            print(f"    - {s}")

    # 5) 排序：大类顺序保持不变（仅「体育」提到第一位）→ 别名 → 频道名 → 数字 → 源质量
    base_cat_order = [c[0] for c in CAT_RULES]
    if "其他" not in base_cat_order:
        base_cat_order.append("其他")
    cat_order = ["体育"] + [c for c in base_cat_order if c != "体育"]

    # [修复] 预计算每个归一化频道的「频道代表名」：取该频道质量最高那条线路的原始名。
    #        同一频道的所有线路共享同一「频道级」排序键，避免「高清 / 备用 / 线路1」这类
    #        源后缀参与频道名排序、把第 4 项的质量排序打断（例如「高清」与「备用」按拼音
    #        比较，会让慢源排到快源前面）。这样同一频道的线路才能真正按播放质量降序排列。
    channel_rep: Dict[str, Tuple[str, float]] = {}
    for ch in final_channels:
        key = normalize_name(ch["name"])
        q = float(ch.get("quality", 0.0) or 0.0)
        cur = channel_rep.get(key)
        if cur is None or q > cur[1]:
            channel_rep[key] = (ch["name"], q)

    def sort_key(ch):
        idx = cat_order.index(ch["cat"]) if ch["cat"] in cat_order else len(cat_order)
        key = normalize_name(ch["name"])
        rep = channel_rep.get(key, (ch["name"], 0.0))[0]
        return (
            idx,                                          # 大类：体育第一，其余大类保持原有先后
            natural_key(key),                              # 1) 别名排序（同一频道的各种写法聚在一起）
            natural_key(rep),                              # 2) 频道名排序（频道级代表名，不受源后缀影响）
            name_number(rep),                              # 3) 数字排序（频道名里的序号）
            -float(ch.get("quality", 0.0) or 0.0),         # 4) 源质量排序（同一频道内越快越稳越靠前）
            ch.get("url", ""),                             # 同质量下按 url 稳定排序
        )

    final_channels.sort(key=sort_key)

    # 5.5) [新增] 总线路上限：防止车机 / 老旧壳子解析超大 m3u8 时闪退。
    #      超出部分从排序结果尾部裁掉，尾部依次是「其他 / 4K / 广播音乐」等次要大类。
    if MAX_TOTAL_LINES and len(final_channels) > MAX_TOTAL_LINES:
        trimmed = len(final_channels) - MAX_TOTAL_LINES
        final_channels = final_channels[:MAX_TOTAL_LINES]
        print(f"总线路上限 {MAX_TOTAL_LINES}: 从尾部裁剪 {trimmed} 条")

    # 5.6) [新增] 打印各大类条数，便于核对「体育是否置顶」「某大类是否被剔空」
    cat_counts: Dict[str, int] = {}
    for ch in final_channels:
        cat_counts[ch["cat"]] = cat_counts.get(ch["cat"], 0) + 1
    ordered_cats = sorted(cat_counts.items(),
                          key=lambda kv: cat_order.index(kv[0]) if kv[0] in cat_order else 99)
    print("大类分布(按输出顺序): " + ", ".join(f"{k}({v})" for k, v in ordered_cats))

    # 6) 渲染
    # 渲染前最后一道消毒：确保写出的每一行都是合法 m3u8
    # [本轮修复] 这里就是「异常条目会被丢弃」真正落地的地方：渲染前对每条线路做最后一道校验，
    #            名字为空 / 含英文引号 / 地址不合法 / 带空白 / 超长的条目整条丢弃，
    #            不再把脏行写进接口（脏行正是空频道与车机闪退的直接来源），并打印丢弃数量。
    safe_channels = []
    render_dropped = 0
    for ch in final_channels:
        ch["name"] = sanitize_text(ch.get("name", ""))
        ch["url"] = sanitize_url(ch.get("url", ""))
        ch["logo"] = sanitize_url(ch.get("logo", ""))
        ch["tvg_id"] = sanitize_text(ch.get("tvg_id", ""))
        ch["cat"] = sanitize_text(ch.get("cat", "")) or "其他"
        if (not ch["name"] or '"' in ch["name"] or not is_valid_url(ch["url"])
                or any(c.isspace() for c in ch["url"])
                or (MAX_URL_LENGTH and len(ch["url"]) > MAX_URL_LENGTH)):
            render_dropped += 1
            continue
        safe_channels.append(ch)
    if render_dropped:
        print(f"渲染前最后校验: 丢弃不合格条目 {render_dropped} 条")

    lines = ['#EXTM3U url-tvg="https://epg.112114.xyz/"',
             f"# 由 zyiptv.py 生成于 {time.strftime('%Y-%m-%d %H:%M:%S')}，"
             f"共 {len(safe_channels)} 条线路"]
    for ch in safe_channels:
        name = ch["name"].replace(",", " ").strip()
        logo = f' tvg-logo="{ch["logo"]}"' if ch["logo"] else ''
        tid = f' tvg-id="{ch["tvg_id"]}"' if ch["tvg_id"] else ''
        lines.append(f'#EXTINF:-1{tid}{logo} group-title="{ch["cat"]}",{name}')
        lines.append(ch["url"])
    content = "\n".join(lines)

    # 7) [新增] 成品 m3u8 格式自检：确认写出去的就是一份干净、壳子能稳定解析的文件
    if ENABLE_OUTPUT_VALIDATE:
        issues = validate_m3u8(content)
        if issues:
            print(f"⚠️ m3u8 自检发现问题 {len(issues)} 处（仅列前 5 条）:")
            for s in issues[:5]:
                print(f"    - {s}")
        else:
            print(f"✅ m3u8 自检通过: {len(safe_channels)} 条线路全部合法（无空名 / 无脏地址 / 无超长行）")
    return content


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
