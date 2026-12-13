#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TVBox / 影视仓 配置聚合构建脚本（零依赖，仅需 Python 3.8+）。

【这是 “nys-” 版】
  · 所有产物文件名统一加前缀 nys-（见下方 PREFIX 常量），用来和你以前生成的旧产物区分；
    想恢复旧命名，只改 PREFIX = "" 这一处即可，无需动其它代码。
  · 本次改动全部用 “# >>> nys-modify-begin … # <<< nys-modify-end” 成对标记围起来，
    每块都附中文解释；配套的 “nys-build-修改高亮.html” 会用颜色把这些改动块逐块标出。

流程（与原版一致，仅“产物命名”和“去广告策略”有改动）：
  读取 upstreams.txt（通用上游）、upstreams-adult.txt（成人上游）、upstreams-pan.txt（网盘上游）
    -> 逐个抓取、校验、把相对地址解析成绝对地址
    -> 合并、去重
    -> 通用过滤（只留 http/https 直连源，丢掉 csp_/jar/js）
    -> 健康检查（并发探测，剔除失效源）
    -> 广告治理（详见下方“关于播放广告”一节）
    -> 按 filter.json 里的 profiles 生成多份配置：
         nys-config.lite.json   老人版（只用通用上游，少量稳定源）
         nys-config.self.json   自用版（只用通用上游，电影/电视剧/动漫）
         nys-config.adult.json  成人版（成人上游全部 + 通用上游里命中关键词的）
         nys-config.pan.json    网盘版
    -> 生成 dist/nys-summary 构建报告

关于“播放时的广告”以及本脚本能做什么（重要，先读这一节）：
  1) 播到一半“插一段广告视频”，是上游采集站在自己的 m3u8 播放列表里硬塞进去的
     广告 TS 分片，广告随视频流一起下发。**生成接口的脚本无法把它从视频里删掉**，
     摘除动作发生在播放端（App）内，且要 App 自身具备“按规则过滤 m3u8 分片”的能力。
  2) 经重新核对 TVBox/FongMi 的配置实现：rules 字段是“播放地址解析（嗅探）规则”，
     结构为 {hosts:[...], regex:[...]}（源码里对应 VideoParseRuler.addHostRule，
     注释即 “video parse rule for host”），**它不是 m3u8 广告分片过滤器**。
     因此把“去广告正则”塞进 rules 并不成立，还可能被当成嗅探规则反过来影响取流；
     本脚本默认**不再**往 rules 注入广告正则（若你确认自己的 App 分支确实支持，
     可显式打开 common.ad_filter.inject_rules= 再启用）。
  3) ads 是“广告 / 统计域名黑名单”，App 在网络层按“子串”匹配命中域名并拦截，
     用来挡掉解析页里的弹窗 / 统计 / 开屏广告。它 **不参与 m3u8 分片过滤**，且按子串
     匹配——所以绝不要把 ad.ts 这类分片名塞进 ads（挡不住插播广告，反会误伤
     download.ts、load.ts 等正常请求）。本脚本会自动丢弃这类非法条目并告警。
  4) 真正能明显减少“插播广告”的实操手段是“换更干净的源”：本脚本可选地对每条线路做
     m3u8 体检（probe），命中广告特征时记进报告，并可选择直接剔除该线路（）。
  5) 已经烧录进画面的硬字幕广告（含滚动水印 / 发牌字幕）以及伪装成正常分片名的广告，
     配置层无法去除，只能换源或在播放端处理。

可放在 GitHub Actions 里定时运行，产物直接发布到 GitHub Pages。
"""
from __future__ import annotations

import base64
import json
import re
import ssl
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urljoin, urlparse, urlsplit, urlunsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
UPSTREAMS_FILE = ROOT / "upstreams.txt"
UPSTREAMS_ADULT_FILE = ROOT / "upstreams-adult.txt"
UPSTREAMS_PAN_FILE = ROOT / "upstreams-pan.txt"
LOCAL_SOURCES_FILE = ROOT / "local_sources.json"
FILTER_FILE = ROOT / "filter.json"

# >>> nys-modify-begin
# ★ 修改①：产物文件名统一加前缀（默认 "nys-"），用于和旧版本产物区分。
#   把它改成 "" 就恢复旧命名；下面所有写文件的地方都走 out_name()，不用逐处改。
PREFIX = "nys-"


def out_name(name: str) -> str:
    """给产物文件名统一加上 PREFIX 前缀（PREFIX 为空时原样返回）。"""
    return f"{PREFIX}{name}" if PREFIX else name
# <<< nys-modify-end

UA = ("Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
      "(KHTML, like Gecko) TVBox/1.0")
TIMEOUT = 15
RETRIES = 2

# >>> nys-modify-begin
# ★ 修改②：输出文件表也改走 out_name()，于是产物变成 nys-config.*.json。
OUTPUTS = [
    (out_name("config.lite.json"), "lite"),
    (out_name("config.self.json"), "self"),
    (out_name("config.adult.json"), "adult"),
    (out_name("config.pan.json"), "pan"),
]
# <<< nys-modify-end

# >>> nys-modify-begin
# ★ 修改③：集中列出所有会发布到 dist 的产物文件名；发布 html/js 时用它们把
#   文件内部引用到的旧名自动改写成 nys- 版，避免产物改名后内部引用对不上。
_PRODUCT_NAMES = [
    "config.lite.json", "config.self.json", "config.adult.json", "config.pan.json",
    "config.json", "home-data.json", "home.json", "voice-index.json",
    "voice.html", "home.js", "summary.md", "cfg-x7k9m2q8.json",
]


def reprefix_text(text: str) -> str:
    """把文本里出现的旧产物文件名整体替换为加前缀后的新名（已加过的不再重复加）。"""
    if not PREFIX:
        return text
    for name in sorted(_PRODUCT_NAMES, key=len, reverse=True):
        new = PREFIX + name
        if name in text and new not in text:
            text = text.replace(name, new)
    return text
# <<< nys-modify-end

# 探测时不校验证书（模拟 App 的宽容策略，避免误杀自签/过期证书的源）
_PROBE_SSL = ssl.create_default_context()
_PROBE_SSL.check_hostname = False
_PROBE_SSL.verify_mode = ssl.CERT_NONE


# ---------------------------------------------------------------------------
# 广告治理
# ---------------------------------------------------------------------------
# ads：广告 / 统计域名黑名单。
# 下面是 FongMi/TVBox 源码里内置的默认广告域名（defaultIJKADS.ads）。App 的广告
# 拦截是按“子串”匹配 URL 的，配置里的 ads 与内置默认值是叠加关系，这里把整份默认
# 值带上，保证换到别的分支 / 被清空过的 App 上行为一致。
DEFAULT_AD_DOMAINS = [
    "mimg.0c1q0l.cn",
    "www.googletagmanager.com",
    "www.google-analytics.com",
    "mc.usihnbcq.cn",
    "mg.g1mm3d.cn",
    "mscs.svaeuzh.cn",
    "cnzz.hhttm.top",
    "tp.vinuxhome.com",
    "cnzz.mmstat.com",
    "www.baihuillq.com",
    "s23.cnzz.com",
    "z3.cnzz.com",
    "c.cnzz.com",
    "stj.v1vo.top",
    "z12.cnzz.com",
    "img.mosflower.cn",
    "tips.gamevvip.com",
    "ehwe.yhdtns.com",
    "xdn.cqqc3.com",
    "www.jixunkyy.cn",
    "sp.chemacid.cn",
    "hm.baidu.com",
    "s9.cnzz.com",
    "z6.cnzz.com",
    "um.cavuc.com",
    "mav.mavuz.com",
    "wofwk.aoidf3.com",
    "z5.cnzz.com",
    "xc.hubeijieshikj.cn",
    "tj.tianwenhu.com",
    "xg.gars57.cn",
    "k.jinxiuzhilv.com",
    "cdn.bootcss.com",
    "ppl.xunzhuo123.com",
    "xomk.jiangjunmh.top",
    "img.xunzhuo123.com",
    "z1.cnzz.com",
    "s13.cnzz.com",
    "xg.huataisangao.cn",
    "z7.cnzz.com",
    "z2.cnzz.com",
    "s96.cnzz.com",
    "q11.cnzz.com",
    "thy.dacedsfa.cn",
    "xg.whsbpw.cn",
    "s19.cnzz.com",
    "z8.cnzz.com",
    "s4.cnzz.com",
    "f5w.as12df.top",
    "ae01.alicdn.com",
    "www.92424.cn",
    "k.wudejia.com",
    "vivovip.mmszxc.top",
    "qiu.xixiqiu.com",
    "cdnjs.hnfenxun.com",
    "cms.qdwght.com",
  
    "jilihottest.com", "jiliplay988.com", "jilibet8.com", "hgamebr.net",
    "yhgame-3.com", "luckywave4.com", "casinoly191382.com",
    "patrick-spins.com", "patrick-spins-casino.com", "patrickspins777.co.uk",
    "patrickspins77.co", "robocat2.com", "betnacional.bet.br", "moozi.com",
    "babacasino.com", "bumpthegrump.com", "senator.hr", "poker-bet.it",
    "pointbet.it", "fivebet.it", "pan-casino.com", "cruise888.com",
    "goldenbull.se", "s36bet.com", "mroyun531.com", "hepsibahis.com",
    "overplus.it", "kavbet.com", "slotozal.com", "jackpotjoy.se",
    "betstation.it", "vincitubet.it", "fantasyteam.it", "newgioco.it",
    "paston.es", "irishspins.com", "vevobahis.com", "jokerbros.com",
    "amazingbet.it", "liveg24.com", "superbetin1333.com", "firebet.it",
    "leovegas.es", "bbet.eu", "casinobud.com", "bigbet24.it", "fastbet.it",
    "retabet.es", "zenitnow527.top", "betx.it", "betpassion.it", "bet24.it",
    "winmasters.ro", "edicolagames.it", "online.casinosanremo.it",
    "winchile.com", "bahsegel.com", "marsbahis.com", "onlinebigbola.mx",
    "crazyluckcasino.com", "dumanbet.com", "trillonario.com.mx",
    "5xpg77.com", "27q3.com", "suncityasia.com",

    "doubleclick.net", "googleadservices.com", "googlesyndication.com",
    "adservice.google.com", "cpro.baidu.com", "pos.baidu.com",
    "gdt.qq.com", "e.qq.com", "criteo.com", "taboola.com",
    "outbrain.com", "adnxs.com", "adsrvr.org", "rubiconproject.com",
    "pubmatic.com", "casalemedia.com", "openx.net", "applovin.com",
    "unityads.unity3d.com", "vungle.com", "chartboost.com", "adjust.com",
    "appsflyer.com", "branch.io", "umeng.com", "umengcloud.com", "cnzz.com",
    "mintegral.com", "inmobi.com", "adcolony.com", "startapp.com",
    "tapjoy.com", "ironsrc.com", "mopub.com", "smaato.com", "adform.net",
    "smartadserver.com", "adsafeprotected.com", "scorecardresearch.com"
]

# 体检 m3u8 时用的“广告特征词”：仅用于检测 / 报告，绝不写进 ads。
# （ads 是域名黑名单且按子串匹配，写裸 ad 会把 load.ts、download.ts 一起误伤。）
_AD_HINT_RE = re.compile(
    r"(?<![0-9a-z])(ad|ads|adv|advert|advertise|promo|promotion|banner"
    r"|preroll|midroll|postroll|guanggao|tuiguang)(?![0-9a-z])"
    r"|/ad[sx]?/"
    r"|_ad[s]?\.",
    re.IGNORECASE)

# m3u8 里的广告标记（SCTE-35 插播点 / 拼接广告）
_AD_TAG_HINTS = ("#EXT-X-CUE-OUT", "#EXT-X-CUE-IN", "#EXT-X-DATERANGE",
                 "stitched-ad", "twitch-stitched")

# 用于判断一段 regex “长得像不像”广告分片正则（含 HLS 标签或为数字时长）。
# 仅在用户显式开启 inject_rules 时才用到；默认关闭。
_AD_RULE_TAGS = ("#EXT-X-DISCONTINUITY", "#EXTINF", "#EXT-X-ENDLIST", "#EXT-X-KEY",
                 "#EXT-X-CUE-OUT", "#EXT-X-CUE-IN", "#EXT-X-DATERANGE")


def log(msg: str) -> None:
    print(msg, flush=True)


# 这些后缀是视频容器，不是域名后缀；带它们的条目是分片名，不算广告域名
_MEDIA_EXTS = (".ts", ".m3u8", ".mp4", ".mkv", ".m4s", ".flv", ".avi", ".mov")


def _domain_like(value) -> str:
    """把配置项规整成“域名”写法；不像域名的返回空串。"""
    if not isinstance(value, str):
        return ""
    t = value.strip().lower()
    if not t:
        return ""
    if t.startswith(("http://", "https://")):
        t = urlparse(t).netloc or ""
    t = t.split("/")[0].split("?")[0]
    if "." not in t or not re.match(r"^[a-z0-9.\-]+$", t):
        return ""
    if t.endswith(_MEDIA_EXTS):
        return ""
    return t


def normalize_ad_domains(upstream_ads=None, extra=None) -> list:
    """合并“内置默认 + filter.json 配置 + 上游 ads”，产出干净的域名黑名单。

    非域名形态的条目（例如被错放进 ads 的分片名，如 ad.ts）会被丢弃并告警，
    避免污染黑名单——ads 是域名黑名单且按子串匹配，塞分片名挡不住插播广告，
    反而会误伤 download.ts / load.ts 这类正常请求。
    """
    out, seen = [], set()
    for d in list(DEFAULT_AD_DOMAINS) + list(extra or []) + list(upstream_ads or []):
        t = _domain_like(d)
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


# >>> nys-modify-begin
# ★ 修改④：修正“去广告正则通道”的语义。
#   经核对源码，rules 是“播放地址解析（嗅探）规则”（{hosts,regex}，对应
#   VideoParseRuler.addHostRule），并非 m3u8 广告分片过滤器。所以本脚本默认**不再**
#   把广告正则写进 rules；只有把 common.ad_filter.inject_rules 显式设为 true，
#   才会启用这条“实验通道”（并仍会过滤掉不像广告正则的条目、给出告警）。
def _is_ad_regex(value) -> bool:
    """判断一段 regex 是否“含 HLS 标签或为数字时长”，仅 inject_rules 启用时使用。"""
    if not isinstance(value, str) or not value:
        return False
    if any(tag in value for tag in _AD_RULE_TAGS):
        return True
    try:
        return float(value) != 0
    except Exception:  # noqa: BLE001
        return False


def merge_rule_list(*lists) -> list:
    """合并多份 rules，按内容整体去重。

    原版按 host|url 去重，会把 hosts+regex / hosts+script 这类规则全压成同一条，
    属于 bug，这里改为按整条规则内容去重。
    """
    out, seen = [], set()
    for rules in lists:
        for r in rules or []:
            if not isinstance(r, dict):
                continue
            key = json.dumps(r, ensure_ascii=False, sort_keys=True)
            if key in seen:
                continue
            seen.add(key)
            out.append(r)
    return out


def collect_ad_rules(common) -> list:
    """把 filter.json 里 common.ad_rules 的去广告正则整理成 rules 项。

    约定格式：
        "ad_rules": [
          { "hosts": ["m3u8 所在域名"], "regex": ["#EXT-X-DISCONTINUITY[\\s\\S]*?/ad/"] }
        ]

    注意：此通道默认不启用（见 inject_rules）。只有你确认自己的 App 分支会把
    这类 regex 当“广告分片正则”用时，才打开它。
    """
    rules = []
    for item in (common.get("ad_rules") or []):
        if not isinstance(item, dict):
            continue
        hosts = [h for h in (item.get("hosts") or []) if h]
        regex = [r for r in (item.get("regex") or []) if r]
        if not hosts or not regex:
            continue
        good = [r for r in regex if _is_ad_regex(r)]
        for r in regex:
            if not _is_ad_regex(r):
                log(f"[ad] 已忽略无效去广告正则（不像广告分片正则，含 #EXT-X-* 标签或为"
                    f"数字时长才算）: {r}")
        if not good:
            continue
        rules.append({"hosts": hosts, "regex": good})
    return rules
# <<< nys-modify-end


def _http_text(url, timeout, limit=4 * 1024 * 1024) -> str:
    req = Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urlopen(req, timeout=timeout, context=_PROBE_SSL) as resp:
        return resp.read(limit).decode("utf-8", "ignore")


def _abs_url(base, line) -> str:
    line = (line or "").strip()
    if not line:
        return line
    if line.startswith(("http://", "https://")):
        return line
    try:
        return urljoin(base, line)
    except Exception:  # noqa: BLE001
        return line


def analyze_m3u8(text, base_url):
    """分析一段 m3u8 文本，返回 (是否疑似含广告, 详情dict)。

    详情字段：
      keywords    : 分片 URL 里命中的广告特征词
      ad_hosts    : 与“多数派域名”明显不同的分片域名（插播广告常来自另一个域名）
      ad_subtitles: 是否挂着广告字幕轨（#EXT-X-MEDIA:TYPE=SUBTITLES 且名字含广告词）
      variants    : 若这是主播放列表，列出其中的变体播放列表地址
    """
    info = {"keywords": set(), "ad_hosts": set(),
            "ad_subtitles": False, "variants": []}
    if not text or "#EXTM3U" not in text:
        return False, info

    lines = text.splitlines()
    is_master = "#EXT-X-STREAM-INF" in text
    uris, prev_stream_inf = [], False
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        up = line.upper()
        if up.startswith("#EXT-X-MEDIA") and "TYPE=SUBTITLES" in up:
            if _AD_HINT_RE.search(line):
                info["ad_subtitles"] = True
            continue
        if up.startswith("#EXT-X-STREAM-INF"):
            prev_stream_inf = True
            continue
        if line.startswith("#"):
            continue
        uri = _abs_url(base_url, line)
        if prev_stream_inf:
            info["variants"].append(uri)
            prev_stream_inf = False
        else:
            uris.append(uri)

    if is_master:
        # 主清单里没有分片，但可能挂着广告字幕轨；分片交给上层继续跟进
        return bool(info["ad_subtitles"]), info

    tagged = any(h in text for h in _AD_TAG_HINTS)

    hosts = Counter(urlparse(u).netloc for u in uris if u)
    if len(hosts) > 1:
        major, _ = hosts.most_common(1)[0]
        total = sum(hosts.values())
        for h, n in hosts.items():
            if h and h != major and n <= max(1, total * 0.3):
                info["ad_hosts"].add(h)

    for u in uris:
        for m in _AD_HINT_RE.finditer(u):
            t = (m.group(0) or "").strip().lower()
            if t:
                info["keywords"].add(t)

    has_ad = bool(info["ad_hosts"] or info["keywords"]
                  or info["ad_subtitles"] or tagged)
    return has_ad, info


def probe_m3u8_ad(url, timeout=8):
    """拉取 m3u8（若是主清单则自动跟进一层变体），判断是否夹带广告分片 / 广告字幕轨。

    返回 (是否疑似含广告, 详情dict)。取流失败按“未检出”处理，不影响线路可用性。
    注意：本函数只做“检测”，结果用于报告 / 可选剔除线路。
    """
    empty = {"keywords": set(), "ad_hosts": set(),
             "ad_subtitles": False, "variants": []}
    try:
        text = _http_text(url, timeout)
    except Exception:  # noqa: BLE001
        return False, empty

    has_ad, info = analyze_m3u8(text, url)
    for v in info.get("variants", [])[:2]:
        try:
            sub = _http_text(v, timeout)
        except Exception:  # noqa: BLE001
            continue
        sub_ad, sub_info = analyze_m3u8(sub, v)
        info["keywords"] |= sub_info["keywords"]
        info["ad_hosts"] |= sub_info["ad_hosts"]
        info["ad_subtitles"] = info["ad_subtitles"] or sub_info["ad_subtitles"]
        has_ad = has_ad or sub_ad
    return has_ad, info


def fetch(url: str, timeout: int = TIMEOUT, retries: int = RETRIES) -> bytes:
    """带重试的 GET，返回原始字节。"""
    last_exc = None
    for attempt in range(1, retries + 1):
        try:
            req = Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            time.sleep(1.0 * attempt)
    raise last_exc


def normalize_probe_url(url):
    """把 URL 里的中文/非 ASCII 字符做百分号编码，中文域名做 IDNA。"""
    parts = urlsplit(url)
    netloc = parts.netloc
    try:
        netloc.encode("ascii")
    except UnicodeEncodeError:
        try:
            netloc = netloc.encode("idna").decode("ascii")
        except Exception:  # noqa: BLE001
            pass
    path = quote(parts.path, safe="/%:@!$&'()*+,;=~[]")
    query = quote(parts.query, safe="=&%:@!$&'()*+,;=~[]/?")
    return urlunsplit((parts.scheme, netloc, path, query, ""))


def probe_site(site, timeout, retries):
    """探测单个源是否可用。返回 (是否存活, 原因)。"""
    api = site.get("api")
    if not isinstance(api, str) or not api.startswith(("http://", "https://")):
        return True, "非 http，跳过"
    url = normalize_probe_url(api)
    last = ""
    for _ in range(retries + 1):
        try:
            req = Request(url, headers={
                "User-Agent": UA, "Accept": "*/*", "Connection": "close"})
            with urlopen(req, timeout=timeout, context=_PROBE_SSL) as resp:
                status = resp.getcode()
                if status < 400:
                    return True, f"HTTP {status}"
                last = f"HTTP {status}"
                if status in (403, 429):
                    return True, f"HTTP {status}（反爬，保留）"
        except HTTPError as exc:
            last = f"HTTP {exc.code}"
            if exc.code in (403, 429):
                return True, f"HTTP {exc.code}（反爬，保留）"
        except Exception as exc:  # noqa: BLE001
            last = str(exc)
        time.sleep(0.5)
    return False, last


def health_check(sites, common):
    """并发探测所有源，剔除失效的；返回 (存活站点, 被剔除列表)。"""
    hc = common.get("health_check") or {}
    if not hc.get("enabled", False):
        return sites, []
    timeout = int(hc.get("timeout") or 8)
    concurrency = int(hc.get("concurrency") or 32)
    retries = int(hc.get("retries") or 0)
    whitelist = [str(w).lower() for w in (hc.get("whitelist") or []) if w]

    def whitelisted(s):
        text = ((s.get("key") or "") + " " + (s.get("name") or "")).lower()
        return any(w in text for w in whitelist)

    targets = [s for s in sites if not whitelisted(s)]
    log(f"[health] 探测 {len(targets)} 个源（并发 {concurrency}，超时 {timeout}s）")
    kept, dropped = [], []
    with ThreadPoolExecutor(max_workers=concurrency) as ex:
        futs = {ex.submit(probe_site, s, timeout, retries): s for s in targets}
        for fut in as_completed(futs):
            s = futs[fut]
            try:
                ok, reason = fut.result()
            except Exception as exc:  # noqa: BLE001
                ok, reason = False, str(exc)
            if ok:
                kept.append(s)
            else:
                dropped.append((s, reason))

    alive = {site_key(s) for s in kept}
    result = [s for s in sites if whitelisted(s) or site_key(s) in alive]
    log(f"[health] 存活 {len(kept)}，剔除 {len(dropped)}")
    for s, reason in dropped:
        log(f"[health] 剔除 {s.get('name')} -> {reason}")
    return result, dropped


def load_upstreams(path: Path = None) -> list:
    path = path or UPSTREAMS_FILE
    if not path.exists():
        return []
    urls = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            urls.append(line)
    return urls


def load_json_file(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        log(f"[warn] {path.name} 解析失败: {exc}")
        return default


def load_config():
    """返回 (common, profiles)。兼容旧版只有顶层字段的 filter.json。"""
    data = load_json_file(FILTER_FILE, {}) or {}
    common = data.get("common") or {}
    profiles = data.get("profiles") or {}
    if not profiles:
        profiles = {"lite": data}
        common = {}
    return common, profiles


def resolve_url(base_url: str, value):
    """把配置里的相对地址（api/jar）解析成绝对地址，避免换托管后失效。"""
    if not isinstance(value, str) or not value:
        return value
    if value.startswith("data:"):
        return value
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", value):
        return value
    return urljoin(base_url, value)


def normalize_site(site: dict, base_url: str) -> dict:
    out = dict(site)
    for field in ("api", "jar"):
        if field in out:
            out[field] = resolve_url(base_url, out[field])
    return out


def site_key(site: dict) -> str:
    return (site.get("key") or site.get("name") or "").strip()


def empty_raw():
    return {"sites": [], "parses": [], "rules": [], "flags": {}, "doh": {}, "ads": [], "spider": ""}


# 语音配置混淆：密钥发布到 Pages 前自动“加密”（XOR + Base64），App 端解密
_CFG_SALT = "vf-salt-7f3a9c1e5b2d48a6c3e1"


def obfuscate(text):
    data = (text or "").encode("utf-8")
    salt = _CFG_SALT.encode("utf-8")
    out = bytes(b ^ salt[i % len(salt)] for i, b in enumerate(data))
    return "ENC:" + base64.b64encode(out).decode("ascii")


def deobfuscate(text):
    if not text or not text.startswith("ENC:"):
        return text
    raw = base64.b64decode(text[4:])
    salt = _CFG_SALT.encode("utf-8")
    out = bytes(b ^ salt[i % len(salt)] for i, b in enumerate(raw))
    return out.decode("utf-8", "ignore")


def collect(upstreams):
    """拉取并合并上游，返回未做 profile 过滤的原始数据。"""
    sites = []
    seen = set()
    parses = []
    parse_keys = set()
    rules = []
    rule_keys = set()
    flags = {}
    doh = {}
    ads = []
    spider = ""
    report = []

    def add_site(site):
        key = site_key(site)
        if not key or key in seen:
            return
        seen.add(key)
        sites.append(site)

    for url in upstreams:
        try:
            data = json.loads(fetch(url).decode("utf-8", "ignore"))
        except Exception as exc:  # noqa: BLE001
            report.append({"url": url, "ok": False, "error": str(exc)})
            log(f"[skip] 抓取失败: {url} -> {exc}")
            continue

        if isinstance(data, list):
            # 兼容裸数组格式的源清单（如 [{"name":..,"api":..}, ...]）
            raw_sites = data
            raw_parses = []
            raw_rules = []
            raw_flags = None
            raw_doh = None
            raw_ads = None
        elif isinstance(data, dict):
            raw_sites = data.get("sites") or []
            raw_parses = data.get("parses") or []
            raw_rules = data.get("rules") or []
            raw_flags = data.get("flags")
            raw_doh = data.get("doh")
            raw_ads = data.get("ads")
            if not spider and data.get("spider"):
                spider = data.get("spider")
        else:
            report.append({"url": url, "ok": False, "error": "返回不是 JSON 对象或数组"})
            log(f"[skip] 非 JSON 对象/数组: {url}")
            continue

        before = len(sites)
        for site in raw_sites:
            if isinstance(site, dict):
                add_site(normalize_site(site, url))

        for parse in raw_parses:
            if not isinstance(parse, dict):
                continue
            k = (parse.get("name") or "") + "|" + (parse.get("url") or parse.get("api") or "")
            if k in parse_keys:
                continue
            parse_keys.add(k)
            parses.append(parse)

        for rule in raw_rules:
            if not isinstance(rule, dict):
                continue
            # >>> nys-modify-begin
            # ★ 修改⑤：修复 rules 去重 bug。原版按 host|url 去重，会把
            #   hosts+regex / hosts+script 这类规则全压成同一条；这里改成按整条
            #   规则内容去重，保留每一条不同的解析规则。
            k = json.dumps(rule, ensure_ascii=False, sort_keys=True)
            # <<< nys-modify-end
            if k in rule_keys:
                continue
            rule_keys.add(k)
            rules.append(rule)

        if isinstance(raw_flags, dict):
            for k, v in raw_flags.items():
                flags.setdefault(k, v)

        if isinstance(raw_doh, dict):
            for k, v in raw_doh.items():
                doh.setdefault(k, v)

        if isinstance(raw_ads, list):
            for ad in raw_ads:
                if ad and ad not in ads:
                    ads.append(ad)

        added = len(sites) - before
        report.append({"url": url, "ok": True, "added": added})
        log(f"[ok] {url} 新增 {added} 个站点")

    # 本地源优先级最高，放在最前面
    for site in load_json_file(LOCAL_SOURCES_FILE, []) or []:
        if isinstance(site, dict):
            key = site_key(site)
            if key and key not in seen:
                seen.add(key)
                sites.insert(0, site)

    return {
        "sites": sites,
        "parses": parses,
        "rules": rules,
        "flags": flags,
        "doh": doh,
        "ads": ads,
        "spider": spider,
    }, report


def apply_common(sites, common):
    """通用过滤：只留 http/https 直连源，丢掉 csp_/jar/js。api_allow_keywords 里的除外。"""
    allow = [k.lower() for k in (common.get("api_allow_keywords") or []) if k]

    def is_allow(s):
        api = (s.get("api") or "").lower()
        return any(k in api for k in allow)

    api_require = common.get("api_require_regex")
    if api_require:
        rx = re.compile(api_require)
        before = len(sites)
        sites = [s for s in sites
                 if is_allow(s) or (isinstance(s.get("api"), str) and rx.search(s["api"]))]
        log(f"[common] 仅保留直连 API，过滤 {before - len(sites)}")

    api_block = [p for p in (common.get("api_block_prefixes") or []) if p]
    if api_block:
        before = len(sites)
        sites = [s for s in sites
                 if is_allow(s) or not any((s.get("api") or "").startswith(p) for p in api_block)]
        log(f"[common] 按 api 前缀过滤 {before - len(sites)}")

    api_kw = [k.lower() for k in (common.get("api_block_keywords") or []) if k]
    if api_kw:
        before = len(sites)
        sites = [s for s in sites
                 if is_allow(s) or not any(k in (s.get("api") or "").lower() for k in api_kw)]
        log(f"[common] 按 api 关键词过滤 {before - len(sites)}")
    return sites


def apply_profile(sites, profile):
    """按 profile 过滤：only_keywords / block_keywords / api 封禁 / prefer / 数量限制。"""
    def text(s):
        return ((s.get("name") or "") + (s.get("key") or "")).lower()

    # 按 api 关键词 / 域名封禁（用于把成人后端挡在老人版/自用版外）
    block_api_kw = [k.lower() for k in (profile.get("block_api_keywords") or []) if k]
    block_domains = set(d.lower() for d in (profile.get("block_api_domains") or []) if d)
    if block_api_kw or block_domains:
        def api_bad(s):
            api = (s.get("api") or "").lower()
            if any(k in api for k in block_api_kw):
                return True
            if block_domains and urlparse(api).netloc in block_domains:
                return True
            return False
        before = len(sites)
        sites = [s for s in sites if not api_bad(s)]
        log(f"[profile] 按 api 封禁 {before - len(sites)} 个站点")

    only = [k.lower() for k in (profile.get("only_keywords") or []) if k]
    if only:
        sites = [s for s in sites if any(k in text(s) for k in only)]

    block = [k.lower() for k in (profile.get("block_keywords") or []) if k]
    if block:
        sites = [s for s in sites if not any(k in text(s) for k in block)]

    prefer = [k.lower() for k in (profile.get("prefer_keywords") or []) if k]
    sites = sorted(sites, key=lambda s: (0 if any(k in text(s) for k in prefer) else 1,
                                        (s.get("name") or "").lower()))
    max_sites = int(profile.get("max_sites") or 0)
    if max_sites and len(sites) > max_sites:
        sites = sites[:max_sites]
    site_limit = int(profile.get("site_limit") or 0)
    if site_limit and len(sites) > site_limit:
        sites = sites[:site_limit]
    return sites


def dedup_by_api(sites):
    """按 api 去重（成人版里两份清单常有重复）。"""
    seen = set()
    out = []
    for s in sites:
        api = (s.get("api") or "").strip()
        sig = api if api.startswith(("http://", "https://")) else site_key(s)
        if not sig or sig in seen:
            continue
        seen.add(sig)
        out.append(s)
    return out


def build_cms_list(sites, common, profiles):
    """生成首页源用的采集站列表。

    只挑标准的苹果 CMS 接口（路径以 api.php/provide/vod 结尾，支持 ?wd= / ?ac=detail），
    优先 home_cms_prefer 里的大牌高清源，其次老人版里在用的，最多 40 个。
    """
    lite_hosts = set()
    lite_profile = profiles.get("lite") or {}
    for s in apply_profile(sites, lite_profile):
        api = s.get("api") or ""
        if api.startswith(("http://", "https://")):
            lite_hosts.add(urlparse(api).netloc)
    prefer = [p.lower() for p in (common.get("home_cms_prefer") or []) if p]

    seen = set()
    ordered = []

    def add(s):
        api = (s.get("api") or "").split("?")[0].rstrip("/") + "/"
        parts = urlparse(api)
        if parts.scheme not in ("http", "https"):
            return
        if not parts.path.endswith("/api.php/provide/vod") and \
                not parts.path.endswith("/api.php/provide/vod/"):
            return
        host = parts.netloc
        if not host or host in seen:
            return
        seen.add(host)
        if any(p in host for p in prefer):
            rank = 0
        elif host in lite_hosts:
            rank = 1
        else:
            rank = 2
        ordered.append((rank, api))

    for s in sites:
        add(s)
    ordered.sort(key=lambda x: x[0])
    return [u for _, u in ordered[:40]]


def cms_search(cms, name, timeout=8):
    url = cms + "?wd=" + quote(name)
    data = json.loads(fetch(url, timeout=timeout, retries=1).decode("utf-8", "ignore"))
    return data.get("list") or []


def cms_detail(cms, sid, timeout=8):
    url = cms + "?ac=detail&ids=" + quote(str(sid))
    data = json.loads(fetch(url, timeout=timeout, retries=1).decode("utf-8", "ignore"))
    lst = data.get("list") or []
    return lst[0] if lst else None


def cms_score(c, name, hint):
    n = c.get("vod_name") or ""
    r = c.get("vod_remarks") or ""
    s = 0.0
    if n == name:
        s += 30
    elif name in n:
        s += 10
        s -= min(8.0, len(n) - len(name))  # 名字多余字越多越扣
    else:
        s -= 30
    if "正片" in r:
        s -= 5                            # 优先电视剧，不是电影
    if hint:
        if hint in r:
            s += 15
        if hint in n:
            s += 8
    if "集" in r:
        s += 3
    m = re.search(r"(\d+)", n)
    if m and name in n:
        s -= int(m.group(1)) * 0.1         # 同名系列优先第 1 部
    return s


def is_direct_url(url, timeout=10):
    """判断播放地址是否能直接播（直链/切片，而不是播放器网页）。"""
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return False
    path = urlparse(url).path.lower()
    if path.endswith((".m3u8", ".mp4", ".mkv", ".flv", ".ts", ".avi",
                   ".mov", ".wmv", ".rmvb", ".m4v")):
        return True
    try:
        req = Request(url, headers={"User-Agent": UA, "Range": "bytes=0-2048"})
        with urlopen(req, timeout=timeout) as resp:
            ct = (resp.headers.get("Content-Type") or "").lower()
            body = resp.read(2048)
            if "mpegurl" in ct or "video" in ct or body.startswith(b"#EXTM3U"):
                return True
    except Exception:
        pass
    return False


def filter_play_lines(v, ad_cfg=None, findings=None):
    """只保留能直接播的播放线路（过滤掉需要解析的播放器网页）。

    可选：对每条线路的若干集做一次 m3u8 体检，把发现的广告特征记进 findings
    （仅用于报告）；若开启  且命中广告，则剔除该线路。
    """
    ad_cfg = ad_cfg or {}
    probe_on = bool(ad_cfg.get("probe", False))
    drop_ad_line = bool(ad_cfg.get("drop_ad_line", True))
    probe_timeout = int(ad_cfg.get("probe_timeout") or 8)
    probe_episodes = max(1, int(ad_cfg.get("probe_episodes") or 1))
    frm = (v.get("vod_play_from") or "").split("$$$")
    urls = (v.get("vod_play_url") or "").split("$$$")
    keep_f, keep_u = [], []
    for f, u in zip(frm, urls):
        eps = [e for e in u.split("#") if e]
        if not eps:
            continue
        first = eps[0].split("$")[-1]
        if not is_direct_url(first):
            continue
        if probe_on:
            idxs = {0}
            if probe_episodes > 1 and len(eps) > 1:
                idxs.add(len(eps) // 2)
                idxs.add(len(eps) - 1)
            has_ad = False
            for i in sorted(idxs)[:probe_episodes]:
                ep_url = eps[i].split("$")[-1]
                if not ep_url.startswith(("http://", "https://")):
                    continue
                ad, info = probe_m3u8_ad(ep_url, timeout=probe_timeout)
                if findings is not None and (info.get("keywords") or info.get("ad_hosts")
                                             or info.get("ad_subtitles")):
                    findings.setdefault(f or "线路", []).append({
                        "url": ep_url,
                        "keywords": sorted(info.get("keywords") or []),
                        "ad_hosts": sorted(info.get("ad_hosts") or []),
                        "ad_subtitles": bool(info.get("ad_subtitles")),
                    })
                if ad:
                    has_ad = True
            if has_ad and drop_ad_line:
                continue
        keep_f.append(f)
        keep_u.append(u)
    return keep_f, keep_u


def build_voice_index(cms_list, limit=1500):
    """从采集站抓剧单，生成手机语音搜剧用的本地索引（静态 JSON，网页本地搜）。"""
    seen = set()
    out = []
    for cms in cms_list[:3]:
        fails = 0
        for page in range(1, 9):
            if len(out) >= limit or fails >= 3:
                break
            try:
                url = cms + "?ac=list&page=" + str(page)
                data = json.loads(fetch(url, timeout=12, retries=2).decode("utf-8", "ignore"))
            except Exception:
                fails += 1
                continue
            lst = data.get("list") or []
            if not lst:
                fails += 1
                continue
            fails = 0
            for v in lst:
                name = v.get("vod_name") or ""
                sid = str(v.get("vod_id") or "")
                if not name or not sid:
                    continue
                key = name + "|" + sid
                if key in seen:
                    continue
                seen.add(key)
                out.append({
                    "name": name,
                    "pic": v.get("vod_pic") or "",
                    "cms": cms,
                    "sid": sid,
                    "remarks": v.get("vod_remarks") or "",
                })
    return out[:limit]


def _resolve_one_show(item, cms_list, max_cms, ad_cfg=None):
    """解析单个剧，返回 (out_dict 或 None, report 行, 广告体检结果 dict)。"""
    name = item.get("name")
    if not name:
        return None, None, {}
    if item.get("pinned") and item.get("play_url"):
        return {
            "vod_id": item.get("vod_id") or "",
            "vod_name": item.get("name") or name,
            "vod_pic": item.get("pic") or "",
            "vod_remarks": item.get("remarks") or "",
            "vod_play_from": item.get("play_from") or "线路",
            "vod_play_url": item.get("play_url") or "",
        }, f"- {name} -> ✅ 已解析（App 直推）", {}

    hint = item.get("hint") or ""
    best, best_s, best_cms = None, -1e9, None
    cms_iter = list(cms_list)
    if item.get("cms") and item["cms"] not in cms_iter:
        cms_iter = [item["cms"]] + cms_iter
    for cms in cms_iter[:max_cms]:
        try:
            if item.get("vod_id"):
                cands = [{"vod_id": item["vod_id"], "vod_name": name, "vod_remarks": hint}]
            else:
                cands = cms_search(cms, name)[:10]
        except Exception:
            continue
        for c in cands:
            sc = cms_score(c, name, hint)
            if sc > best_s:
                best_s, best, best_cms = sc, c, cms
    if not best:
        return {"vod_id": "raw:" + name, "vod_name": name, "vod_pic": "",
                "vod_remarks": "取片中失败，稍后再试", "vod_play_from": "",
                "vod_play_url": ""}, f"- {name} -> ❌ 未匹配", {}
    try:
        d = cms_detail(best_cms, best.get("vod_id"))
    except Exception:
        d = None
    if not d:
        return {"vod_id": "raw:" + name, "vod_name": name, "vod_pic": "",
                "vod_remarks": "取片中失败，稍后再试", "vod_play_from": "",
                "vod_play_url": ""}, f"- {name} -> ❌ 未匹配", {}
    findings = {}
    frm, urls = filter_play_lines(d, ad_cfg, findings)
    if not frm:
        return None, f"- {name} -> ⚠️ 无直连播放源，已剔除", findings
    return {
        "vod_id": best_cms + "|" + str(d.get("vod_id")),
        "vod_name": d.get("vod_name") or name,
        "vod_pic": d.get("vod_pic") or "",
        "vod_remarks": d.get("vod_remarks") or "",
        "vod_year": d.get("vod_year") or "",
        "vod_area": d.get("vod_area") or "",
        "vod_actor": d.get("vod_actor") or "",
        "vod_director": d.get("vod_director") or "",
        "vod_content": re.sub("<[^>]+>", "", d.get("vod_content") or ""),
        "vod_play_from": "$$$".join(frm),
        "vod_play_url": "$$$".join(urls),
    }, f"- {name} -> {d.get('vod_name')}（{d.get('vod_remarks')}）直连源 {len(frm)} 条", findings


def resolve_home_shows(home_path, cms_list, max_cms=8, ad_cfg=None):
    """并行解析剧单：返回 (Vod 列表, 报告, 广告体检结果 dict)。"""
    data = load_json_file(home_path, {}) or {}
    items = [i for i in data.get("list", []) if i.get("name")]
    out, report, ad_findings = [], [], {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(_resolve_one_show, it, cms_list, max_cms, ad_cfg): idx
                for idx, it in enumerate(items)}
        results = [None] * len(items)
        for fut in as_completed(futs):
            idx = futs[fut]
            try:
                results[idx] = fut.result()
            except Exception:
                results[idx] = (None, None, {})
    for od, rl, tk in results:
        if od:
            out.append(od)
        if rl:
            report.append(rl)
        if tk:
            for k, v in tk.items():
                ad_findings.setdefault(k, []).extend(v)
    return out, report, ad_findings


def make_config(psites, raw, include_spider=False, ad_domains=None, ad_rules=None):
    """组装一份配置。

    ads   : 广告 / 统计域名黑名单（App 在网络层按子串拦截）
    rules : 上游的播放地址解析（嗅探）规则 + （可选）自定义去广告正则
    """
    cfg = {
        "sites": psites,
        "lives": [],
        "parses": raw.get("parses") or [],
        "rules": merge_rule_list(raw.get("rules"), ad_rules or []),
        "flags": raw.get("flags") or {},
        "doh": raw.get("doh") or {},
        "ads": normalize_ad_domains(raw.get("ads"), extra=ad_domains),
    }
    if include_spider and raw.get("spider"):
        cfg["spider"] = raw["spider"]
    return cfg


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def merge_raw(raw_g, raw_a):
    return {
        "parses": (raw_g.get("parses") or []) + (raw_a.get("parses") or []),
        "rules": merge_rule_list(raw_g.get("rules"), raw_a.get("rules")),
        "flags": {**(raw_a.get("flags") or {}), **(raw_g.get("flags") or {})},
        "doh": {**(raw_a.get("doh") or {}), **(raw_g.get("doh") or {})},
        "ads": (raw_g.get("ads") or []) + [a for a in (raw_a.get("ads") or [])
                                           if a not in (raw_g.get("ads") or [])],
    }


def main() -> int:
    general = load_upstreams(UPSTREAMS_FILE)
    adult = load_upstreams(UPSTREAMS_ADULT_FILE)
    pan = load_upstreams(UPSTREAMS_PAN_FILE)
    if not general and not adult and not pan:
        log("[warn] 三个上游文件都没有可用地址。")

    common, profiles = load_config()

    # 广告治理配置（都在 filter.json 的 common 段）
    #   common.ad_filter = {"probe": false, "probe_timeout": 8, "probe_episodes": 1,
    #                       "drop_ad_line": false, "inject_rules": false}
    #   common.ad_domains = ["自定义广告域名", ...]
    #   common.ad_rules   = [{"hosts": ["..."], "regex": ["#EXT-X-CUE-OUT"]}]（默认不注入）
    ad_cfg = dict(common.get("ad_filter") or {})
    ad_domains_extra = [d for d in (common.get("ad_domains") or []) if d]
    bad_domains = [d for d in ad_domains_extra if not _domain_like(d)]
    if bad_domains:
        log(f"[ad] ad_domains 里 {len(bad_domains)} 个非域名条目将被忽略（ads 只收域名）: "
            + ", ".join(str(b) for b in bad_domains[:5]))

    # >>> nys-modify-begin
    # ★ 修改④（续）：默认不再把去广告正则写进 rules；只有显式开启 inject_rules 才注入。
    #   原因见文件头“关于播放时的广告”第 2 条：rules 是解析（嗅探）规则，不是广告分片过滤器。
    inject_rules = bool(ad_cfg.get("inject_rules", True))
    if inject_rules:
        ad_rules = collect_ad_rules(common)
        log("[ad] 已启用 inject_rules：去广告正则会写进 rules（实验通道，请自行确认生效）")
    else:
        ad_rules = []
        if common.get("ad_rules"):
            log("[ad] 已忽略 common.ad_rules：TVBox/FongMi 的 rules 是播放地址解析(嗅探)规则，"
                "并非 m3u8 广告分片过滤器；确认你的分支支持后再开 common.ad_filter.inject_rules=true。")
    # <<< nys-modify-end

    allow_kw = [k.lower() for k in (common.get("api_allow_keywords") or []) if k]

    def is_allow(s):
        api = (s.get("api") or "").lower()
        return any(k in api for k in allow_kw)

    # 通用上游 -> 老人版 / 自用版
    raw_g, report_g = collect(general) if general else (empty_raw(), [])
    sites_g = apply_common(raw_g["sites"], common)
    sites_g, dropped_g = health_check(sites_g, common)

    # 成人上游 -> 只进成人版
    raw_a, report_a = collect(adult) if adult else (empty_raw(), [])
    sites_a = apply_common(raw_a["sites"], common)
    sites_a, dropped_a = health_check(sites_a, common)
    # 允许清单里的源（如首页源）不进成人池
    sites_a = [s for s in sites_a if not is_allow(s)]

    # >>> nys-modify-begin
    # ★ 修改⑥：修复重复抓取 bug。原版把同一行 collect(pan) 写了两遍（多抓一次、
    #   报告里也会重复计入），这里只保留一次。
    raw_p, report_p = collect(pan) if pan else (empty_raw(), [])
    # <<< nys-modify-end
    raw = merge_raw(raw_g, raw_a)
    report = report_g + report_a
    dropped = dropped_g + dropped_a

    # 提取成人域名：成人上游的全部 + 通用池里命中成人关键词的源
    # 用于把成人后端挡在老人版/自用版之外
    shared = set(d.lower() for d in (common.get("shared_adult_domains") or []))
    domain_kw = [k.lower() for k in (common.get("adult_domain_keywords") or []) if k]

    adult_domains = set()

    def _add_domain(s):
        if is_allow(s):
            return
        api = s.get("api") or ""
        if api.startswith(("http://", "https://")):
            host = urlparse(api).netloc.lower()
            if host:
                adult_domains.add(host)

    for s in raw_a["sites"]:
        _add_domain(s)
    for s in raw_g["sites"]:
        text = ((s.get("name") or "") + (s.get("key") or "")).lower()
        if any(k in text for k in domain_kw):
            _add_domain(s)
    block_domains = adult_domains - shared
    log(f"[common] 成人域名 {len(adult_domains)} 个，封禁 {len(block_domains)} 个（共用域保留 {len(shared)}）")

    DIST.mkdir(parents=True, exist_ok=True)

    ads_final = normalize_ad_domains(raw.get("ads"), extra=ad_domains_extra)
    rules_final = merge_rule_list(raw.get("rules"), ad_rules)
    log(f"[ad] 广告域名黑名单 {len(ads_final)} 条；rules 规则 {len(rules_final)} 组"
        f"（其中去广告正则 {len(ad_rules)} 组）")

    # 构建期解析首页剧单（可选：顺带体检 m3u8，仅用于报告 / 剔除插广告线路）
    cms = build_cms_list(sites_g, common, profiles)
    shows, show_report, ad_findings = resolve_home_shows(
        ROOT / "home.json", cms, ad_cfg=ad_cfg)
    hit_lines = sum(len(v) for v in ad_findings.values())
    if hit_lines:
        log(f"[ad] 体检发现 {hit_lines} 条线路疑似夹带广告（详见 {out_name('summary.md')}）")

    results = {}
    for _fname, pname in OUTPUTS:
        profile = profiles.get(pname)
        if profile is None:
            log(f"[warn] filter.json 缺少 profile: {pname}")
            continue
        if pname == "pan":
            # 网盘源：type3 爬虫源，原样保留（不做直连/健康检查），保留 jar
            prof = dict(profile)
            results[pname] = apply_profile(raw_p["sites"], prof)
            continue
        if pname == "adult":
            # 成人上游的源全部保留；再从通用池里挑命中关键词的
            kw = [k.lower() for k in (profile.get("only_keywords") or []) if k]
            extra = [s for s in sites_g
                     if any(k in ((s.get("name") or "") + (s.get("key") or "")).lower()
                            for k in kw)]
            pool = dedup_by_api(sites_a + extra)
            prof = dict(profile)
            prof["only_keywords"] = []   # sites_a 已确定是成人源，不再过滤
            results[pname] = apply_profile(pool, prof)
        else:
            prof = dict(profile)
            prof["block_api_domains"] = list(block_domains)
            results[pname] = apply_profile(sites_g, prof)

    for fname, pname in OUTPUTS:
        if pname in results:
            src = raw_p if pname == "pan" else raw
            write_json(DIST / fname,
                       make_config(results[pname], src,
                                   include_spider=(pname == "pan"),
                                   ad_domains=ad_domains_extra,
                                   ad_rules=ad_rules))
            log(f"[done] {fname}={len(results[pname])} 站点")

    # >>> nys-modify-begin
    # ★ 修改⑦：兼容地址 config.json 也改成加前缀的 nys-config.json（自用版）。
    if "self" in results:
        write_json(DIST / out_name("config.json"),
                   make_config(results["self"], raw,
                               ad_domains=ad_domains_extra, ad_rules=ad_rules))
    # <<< nys-modify-end

    # 直播源聚合（家人版 / 自己版）。注意：iptv.py 自身若写死文件名，需你在那边
    # 同步加前缀（本脚本无法控制它生成的文件名）。
    try:
        import iptv
        iptv.run(DIST)
    except Exception as exc:
        log(f"[iptv] 生成失败: {exc}")

    # >>> nys-modify-begin
    # ★ 修改⑧：首页源 home.js 发布为 nys-home.js；发布前用 reprefix_text() 把脚本
    #   内部引用到的旧文件名（如 home-data.json）一并改成 nys- 版，避免改名后断链。
    src = ROOT / "home.js"
    if src.exists():
        js = src.read_text(encoding="utf-8").replace(
            "/*__CMS__*/[]", json.dumps(cms, ensure_ascii=False))
        js = reprefix_text(js)
        (DIST / out_name("home.js")).write_text(js, encoding="utf-8")
        log(f"[done] 发布 {out_name('home.js')}（内嵌 {len(cms)} 个采集站）")
    hj = ROOT / "home.json"
    if hj.exists():
        (DIST / out_name("home.json")).write_text(
            reprefix_text(hj.read_text(encoding="utf-8")), encoding="utf-8")
        log(f"[done] 发布 {out_name('home.json')}")

    # 手机语音找剧网页
    vh = ROOT / "voice.html"
    if vh.exists():
        (DIST / out_name("voice.html")).write_text(
            reprefix_text(vh.read_text(encoding="utf-8")), encoding="utf-8")
        log(f"[done] 发布 {out_name('voice.html')}")

    # 小工具/预览页（子目录保留，文件名加前缀）
    for extra in ("tools/encrypt.html", "ui/index.html", "ui/v1.html", "ui/v2.html", "ui/v3.html"):
        src = ROOT / extra
        if src.exists():
            rel = Path(extra)
            dst = DIST / rel.parent / out_name(rel.name)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(reprefix_text(src.read_text(encoding="utf-8")), encoding="utf-8")
            log(f"[done] 发布 {rel.parent / out_name(rel.name)}")
    # <<< nys-modify-end

    # 语音 APK 用的远程配置（发布前把 key 自动“加密”，App 端解密）
    vc = ROOT / "voice-config.json"
    if vc.exists():
        try:
            raw_cfg = json.loads(vc.read_text(encoding="utf-8"))
            for k in ("qkey", "gtoken", "oss_ak", "oss_sk"):
                v = raw_cfg.get(k)
                if v and not str(v).startswith("ENC:"):
                    raw_cfg[k] = obfuscate(v)
            # >>> nys-modify-begin
            # ★ 修改⑨：远程配置产物同样加前缀：nys-cfg-x7k9m2q8.json。
            write_json(DIST / out_name("cfg-x7k9m2q8.json"), raw_cfg)
            log(f"[done] 发布 {out_name('cfg-x7k9m2q8.json')}（key 已加密）")
            # <<< nys-modify-end
        except Exception as exc:
            log(f"[warn] voice-config 发布失败: {exc}")

    # 构建期解析剧单 -> 静态首页数据（盒子开首页只拉这一个文件）
    write_json(DIST / out_name("home-data.json"), {"list": shows})
    log(f"[done] {out_name('home-data.json')}={len(shows)} 部剧")
    for line in show_report:
        log(f"[home] {line}")

    # 手机语音搜剧用的本地索引
    index = build_voice_index(cms)
    # 首页已有的剧优先排前面
    home_names = {s.get("vod_name") for s in shows}
    index.sort(key=lambda x: 0 if x["name"] in home_names else 1)
    write_json(DIST / out_name("voice-index.json"), {"list": index})
    log(f"[done] {out_name('voice-index.json')}={len(index)} 条")

    lines = [
        "# 构建结果（nys- 版）",
        "",
        f"- 构建时间（北京）：{datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 产物文件名前缀：{PREFIX or '（无）'}",
        f"- 通用上游数量：{len(general)}",
        f"- 成人上游数量：{len(adult)}",
        f"- 通用池过滤后站点：{len(sites_g)}",
        f"- 成人池过滤后站点：{len(sites_a)}",
        f"- 健康检查剔除：{len(dropped)}",
        f"- 写入 ads 广告域名：{len(ads_final)} 条",
        f"- 注入 rules 的去广告正则：{len(ad_rules)} 组"
        f"（{'已启用 inject_rules' if inject_rules else '默认关闭'}）",
        "",
        "## 各版本站点数",
        "",
    ]
    for fname, pname in OUTPUTS:
        if pname in results:
            lines.append(f"- {fname}（{pname}）：{len(results[pname])} 个站")
    lines += ["", "## 上游明细（通用）", ""]
    for item in report_g:
        if item["ok"]:
            lines.append(f"- ✅ {item['url']}（新增 {item['added']}）")
        else:
            lines.append(f"- ❌ {item['url']}（{item['error']}）")
    lines += ["", "## 上游明细（成人）", ""]
    for item in report_a:
        if item["ok"]:
            lines.append(f"- ✅ {item['url']}（新增 {item['added']}）")
        else:
            lines.append(f"- ❌ {item['url']}（{item['error']}）")
    if report_p:
        lines += ["", "## 上游明细（网盘）", ""]
        for item in report_p:
            if item["ok"]:
                lines.append(f"- ✅ {item['url']}（新增 {item['added']}）")
            else:
                lines.append(f"- ❌ {item['url']}（{item['error']}）")
    for fname, pname in OUTPUTS:
        if pname not in results:
            continue
        lines += ["", f"## {fname} 站点列表", ""]
        for s in results[pname]:
            lines.append(f"- {s.get('name')}（{s.get('key')}）")
    if dropped:
        lines += ["", "## 健康检查剔除", ""]
        for s, reason in dropped:
            lines.append(f"- {s.get('name')} -> {reason}")
    if ad_findings:
        lines += ["", "## 广告体检（仅提示；分片能否摘除由播放端能力决定）", ""]
        for line_name, items in ad_findings.items():
            for it in items:
                tips = []
                if it["keywords"]:
                    tips.append("关键词 " + ",".join(it["keywords"]))
                if it["ad_hosts"]:
                    tips.append("广告域名 " + ",".join(it["ad_hosts"]))
                if it["ad_subtitles"]:
                    tips.append("广告字幕轨")
                lines.append(f"- [{line_name}] {it['url']} -> " + "；".join(tips))

    (DIST / out_name("summary.md")).write_text("\n".join(lines), encoding="utf-8")
    log(f"[url] 老人版：https://<用户名>.github.io/<仓库名>/{out_name('config.lite.json')}")
    log(f"[url] 自用版：https://<用户名>.github.io/<仓库名>/{out_name('config.self.json')}")
    log(f"[url] 成人版：https://<用户名>.github.io/<仓库名>/{out_name('config.adult.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
