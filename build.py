#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TVBox / FongMiTV 配置聚合构建脚本（零依赖，仅需 Python 3.8+）。

流程：
  读取 upstreams.txt（通用上游）和 upstreams-adult.txt（成人上游）
    -> 逐个抓取、校验、把相对地址解析成绝对地址
    -> 合并、去重
    -> 通用过滤（只留 http/https 直连源，丢掉 csp_/jar/js）
    -> 健康检查（并发探测，剔除失效源）
    -> 按 filter.json 里的 profiles 生成多份配置：
         config.lite.json   老人版（只用通用上游，少量稳定源）
         config.self.json   自用版（只用通用上游，电影/电视剧/动漫）
         config.adult.json  成人版（成人上游全部 + 通用上游里命中关键词的）
    -> 生成 dist/summary.md 构建报告

可放在 GitHub Actions 里定时运行，产物直接发布到 GitHub Pages。
"""
from __future__ import annotations

import base64
import json
import re
import ssl
import sys
import time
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

UA = ("Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
      "(KHTML, like Gecko) TVBox/1.0")
TIMEOUT = 15
RETRIES = 2

# 输出文件 -> profile 名
OUTPUTS = [
    ("config.lite.json", "lite"),
    ("config.self.json", "self"),
    ("config.adult.json", "adult"),
    ("config.pan.json", "pan"),
]

# 探测时不校验证书（模拟 App 的宽容策略，避免误杀自签/过期证书的源）
_PROBE_SSL = ssl.create_default_context()
_PROBE_SSL.check_hostname = False
_PROBE_SSL.verify_mode = ssl.CERT_NONE


def log(msg: str) -> None:
    print(msg, flush=True)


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
            k = (rule.get("host") or "") + "|" + (rule.get("url") or "")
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
    """判断播放地址是否能直接播（直链/龾8，而不是播放器网页）。"""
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


def filter_play_lines(v):
    """只保留能直接播的播放线路（过滤掉需要解析的播放器网页）。"""
    frm = (v.get("vod_play_from") or "").split("$$$")
    urls = (v.get("vod_play_url") or "").split("$$$")
    keep_f, keep_u = [], []
    for f, u in zip(frm, urls):
        eps = [e for e in u.split("#") if e]
        if not eps:
            continue
        first = eps[0].split("$")[-1]
        if is_direct_url(first):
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


def _resolve_one_show(item, cms_list, max_cms):
    """解析单个剧，返回 (out_dict 或 None, report 行)。"""
    name = item.get("name")
    if not name:
        return None, None
    if item.get("pinned") and item.get("play_url"):
        return {
            "vod_id": item.get("vod_id") or "",
            "vod_name": item.get("name") or name,
            "vod_pic": item.get("pic") or "",
            "vod_remarks": item.get("remarks") or "",
            "vod_play_from": item.get("play_from") or "线路",
            "vod_play_url": item.get("play_url") or "",
        }, f"- {name} -> ✅ 已解析（App 直推）"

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
                "vod_play_url": ""}, f"- {name} -> ❌ 未匹配"
    try:
        d = cms_detail(best_cms, best.get("vod_id"))
    except Exception:
        d = None
    if not d:
        return {"vod_id": "raw:" + name, "vod_name": name, "vod_pic": "",
                "vod_remarks": "取片中失败，稍后再试", "vod_play_from": "",
                "vod_play_url": ""}, f"- {name} -> ❌ 未匹配"
    frm, urls = filter_play_lines(d)
    if not frm:
        return None, f"- {name} -> ⚠️ 无直连播放源，已剔除"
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
    }, f"- {name} -> {d.get('vod_name')}（{d.get('vod_remarks')}）直连源 {len(frm)} 条"


def resolve_home_shows(home_path, cms_list, budget=240, max_cms=8):
    """并行解析剧单：返回 (Vod 列表, 报告)。"""
    data = load_json_file(home_path, {}) or {}
    items = [i for i in data.get("list", []) if i.get("name")]
    out, report = [], []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(_resolve_one_show, it, cms_list, max_cms): idx
                for idx, it in enumerate(items)}
        results = [None] * len(items)
        for fut in as_completed(futs):
            idx = futs[fut]
            try:
                results[idx] = fut.result()
            except Exception:
                results[idx] = (None, None)
    for od, rl in results:
        if od:
            out.append(od)
        if rl:
            report.append(rl)
    return out, report


def make_config(psites, raw, include_spider=False):
    cfg = {
        "sites": psites,
        "lives": [],
        "parses": raw["parses"],
        "rules": raw["rules"],
        "flags": raw["flags"],
        "doh": raw["doh"],
        "ads": raw["ads"],
    }
    if include_spider and raw.get("spider"):
        cfg["spider"] = raw["spider"]
    return cfg


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def merge_raw(raw_g, raw_a):
    return {
        "parses": raw_g["parses"] + raw_a["parses"],
        "rules": raw_g["rules"] + raw_a["rules"],
        "flags": {**raw_a["flags"], **raw_g["flags"]},
        "doh": {**raw_a["doh"], **raw_g["doh"]},
        "ads": raw_g["ads"] + [a for a in raw_a["ads"] if a not in raw_g["ads"]],
    }


def main() -> int:
    general = load_upstreams(UPSTREAMS_FILE)
    adult = load_upstreams(UPSTREAMS_ADULT_FILE)
    pan = load_upstreams(UPSTREAMS_PAN_FILE)
    if not general and not adult and not pan:
        log("[warn] 三个上游文件都没有可用地址。")

    common, profiles = load_config()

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

    raw_p, report_p = collect(pan) if pan else (empty_raw(), [])
    raw_p, report_p = collect(pan) if pan else (empty_raw(), [])
    raw = merge_raw(raw_g, raw_a)
    report = report_g + report_a
    dropped = dropped_g + dropped_a

    # 提取成人域名：成人上游的全部 + 通用池里命中成人关键词的源
    # 用于把成人后端挡在老人版/自用版之外
    shared = set(d.lower() for d in (common.get("shared_adult_domains") or []))
    domain_kw = [k.lower() for k in (common.get("adult_domain_keywords") or []) if k]

    def _add_domain(s):
        if is_allow(s):
            return
        api = s.get("api") or ""
        if api.startswith(("http://", "https://")):
            host = urlparse(api).netloc.lower()
            if host:
                adult_domains.add(host)

    adult_domains = set()
    for s in raw_a["sites"]:
        _add_domain(s)
    for s in raw_g["sites"]:
        text = ((s.get("name") or "") + (s.get("key") or "")).lower()
        if any(k in text for k in domain_kw):
            _add_domain(s)
    block_domains = adult_domains - shared
    log(f"[common] 成人域名 {len(adult_domains)} 个，封禁 {len(block_domains)} 个（共用域保留 {len(shared)}）")

    DIST.mkdir(parents=True, exist_ok=True)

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
                       make_config(results[pname], src, include_spider=(pname == "pan")))
            log(f"[done] {fname}={len(results[pname])} 站点")

    # 兼容旧地址：config.json = 自用版
    if "self" in results:
        write_json(DIST / "config.json", make_config(results["self"], raw))
    # 直播源聚合（家人版 / 自己版）
    try:
        import iptv
        success=iptv.run(DIST)
        if success:
            log("[url] TV版：https://<用户名>.github.io/<仓库名>/iptv-self.m3u")
    except Exception as exc:
        log(f"[iptv] 生成失败: {exc}")

    # 首页源：把采集站列表内嵌进 home.js 再发布（减少 App 运行时的网络请求）
    cms = build_cms_list(sites_g, common, profiles)
    src = ROOT / "home.js"
    if src.exists():
        js = src.read_text(encoding="utf-8").replace(
            "/*__CMS__*/[]", json.dumps(cms, ensure_ascii=False))
        (DIST / "home.js").write_text(js, encoding="utf-8")
        log(f"[done] 发布 home.js（内嵌 {len(cms)} 个采集站）")
    hj = ROOT / "home.json"
    if hj.exists():
        (DIST / "home.json").write_text(hj.read_text(encoding="utf-8"), encoding="utf-8")
        log("[done] 发布 home.json")

    # 手机语音找剧网页
    vh = ROOT / "voice.html"
    if vh.exists():
        (DIST / "voice.html").write_text(vh.read_text(encoding="utf-8"), encoding="utf-8")
        log("[done] 发布 voice.html")

    # 小工具/预览页
    for extra in ("tools/encrypt.html", "ui/index.html", "ui/v1.html", "ui/v2.html", "ui/v3.html"):
        src = ROOT / extra
        if src.exists():
            dst = DIST / extra
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
            log(f"[done] 发布 {extra}")

    # 语音 APK 用的远程配置（发布前把 key 自动“加密”，App 端解密）
    vc = ROOT / "voice-config.json"
    if vc.exists():
        try:
            raw_cfg = json.loads(vc.read_text(encoding="utf-8"))
            for k in ("qkey", "gtoken", "oss_ak", "oss_sk"):
                v = raw_cfg.get(k)
                if v and not str(v).startswith("ENC:"):
                    raw_cfg[k] = obfuscate(v)
            write_json(DIST / "cfg-x7k9m2q8.json", raw_cfg)
            log("[done] 发布 cfg-x7k9m2q8.json（key 已加密）")
        except Exception as exc:
            log(f"[warn] voice-config 发布失败: {exc}")

    # 构建期解析剧单 -> 静态 home-data.json（盒子开首页只拉这一个文件）
    shows, show_report = resolve_home_shows(ROOT / "home.json", cms)
    write_json(DIST / "home-data.json", {"list": shows})
    log(f"[done] home-data.json={len(shows)} 部剧")
    for line in show_report:
        log(f"[home] {line}")

    # 手机语音搜剧用的本地索引
    index = build_voice_index(cms)
    # 首页已有的剧优先排前面
    home_names = {s.get("vod_name") for s in shows}
    index.sort(key=lambda x: 0 if x["name"] in home_names else 1)
    write_json(DIST / "voice-index.json", {"list": index})
    log(f"[done] voice-index.json={len(index)} 条")

    lines = [
        "# 构建结果",
        "",
        f"- 构建时间（北京）：{datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 通用上游数量：{len(general)}",
        f"- 成人上游数量：{len(adult)}",
        f"- 通用池过滤后站点：{len(sites_g)}",
        f"- 成人池过滤后站点：{len(sites_a)}",
        f"- 健康检查剔除：{len(dropped)}",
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

    (DIST / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    log("[url] 老人版：https://<用户名>.github.io/<仓库名>/config.lite.json")
    log("[url] 自用版：https://<用户名>.github.io/<仓库名>/config.self.json")
    log("[url] 成人版：https://<用户名>.github.io/<仓库名>/config.adult.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
