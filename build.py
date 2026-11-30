#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TVBox / FongMiTV 配置聚合构建脚本（零依赖，仅需 Python 3.8+）。

流程：
  读取 upstreams.txt 里的上游配置地址
    -> 逐个抓取、校验、把相对地址解析成绝对地址
    -> 合并、去重
    -> 通用过滤（只留 http/https 直连源，丢掉 csp_/jar/js）
    -> 健康检查（并发探测，剔除失效源）
    -> 按 filter.json 里的 profiles 生成多份配置：
         config.lite.json   老人版（少量稳定源）
         config.self.json   自用版（电影/电视剧/动漫，不含成人）
         config.adult.json  成人版（只保留成人源）
    -> 生成 dist/summary.md 构建报告

可放在 GitHub Actions 里定时运行，产物直接发布到 GitHub Pages。
"""
from __future__ import annotations

import json
import re
import ssl
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
UPSTREAMS_FILE = ROOT / "upstreams.txt"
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
]

# 探测时不校验证书（模拟 App 的宽容策略，避免误杀自签/过期证书的源）
_PROBE_SSL = ssl.create_default_context()
_PROBE_SSL.check_hostname = False
_PROBE_SSL.verify_mode = ssl.CERT_NONE


def log(msg: str) -> None:
    print(msg, flush=True)


def fetch(url: str) -> bytes:
    """带重试的 GET，返回原始字节。"""
    last_exc = None
    for attempt in range(1, RETRIES + 1):
        try:
            req = Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urlopen(req, timeout=TIMEOUT) as resp:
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
    timeout = int(hc.get("timeout") or 10)
    concurrency = int(hc.get("concurrency") or 24)
    retries = int(hc.get("retries") or 1)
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


def load_upstreams() -> list:
    if not UPSTREAMS_FILE.exists():
        return []
    urls = []
    for raw in UPSTREAMS_FILE.read_text(encoding="utf-8").splitlines():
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


def collect(upstreams):
    """拉取并合并所有上游，返回未做 profile 过滤的原始数据。"""
    sites = []
    seen = set()
    parses = []
    parse_keys = set()
    rules = []
    rule_keys = set()
    flags = {}
    doh = {}
    ads = []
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

        if not isinstance(data, dict):
            report.append({"url": url, "ok": False, "error": "返回不是 JSON 对象"})
            log(f"[skip] 非 JSON 对象: {url}")
            continue

        before = len(sites)
        for site in data.get("sites") or []:
            if isinstance(site, dict):
                add_site(normalize_site(site, url))

        for parse in data.get("parses") or []:
            if not isinstance(parse, dict):
                continue
            k = (parse.get("name") or "") + "|" + (parse.get("url") or parse.get("api") or "")
            if k in parse_keys:
                continue
            parse_keys.add(k)
            parses.append(parse)

        for rule in data.get("rules") or []:
            if not isinstance(rule, dict):
                continue
            k = (rule.get("host") or "") + "|" + (rule.get("url") or "")
            if k in rule_keys:
                continue
            rule_keys.add(k)
            rules.append(rule)

        raw_flags = data.get("flags")
        if isinstance(raw_flags, dict):
            for k, v in raw_flags.items():
                flags.setdefault(k, v)

        raw_doh = data.get("doh")
        if isinstance(raw_doh, dict):
            for k, v in raw_doh.items():
                doh.setdefault(k, v)

        raw_ads = data.get("ads")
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

    raw = {
        "sites": sites,
        "parses": parses,
        "rules": rules,
        "flags": flags,
        "doh": doh,
        "ads": ads,
    }
    return raw, report


def apply_common(sites, common):
    """通用过滤：只留 http/https 直连源，丢掉 csp_/jar/js。"""
    api_require = common.get("api_require_regex")
    if api_require:
        rx = re.compile(api_require)
        before = len(sites)
        sites = [s for s in sites
                 if isinstance(s.get("api"), str) and rx.search(s["api"])]
        log(f"[common] 仅保留直连 API，过滤 {before - len(sites)}")

    api_block = [p for p in (common.get("api_block_prefixes") or []) if p]
    if api_block:
        before = len(sites)
        sites = [s for s in sites
                 if not any((s.get("api") or "").startswith(p) for p in api_block)]
        log(f"[common] 按 api 前缀过滤 {before - len(sites)}")

    api_kw = [k.lower() for k in (common.get("api_block_keywords") or []) if k]
    if api_kw:
        before = len(sites)
        sites = [s for s in sites
                 if not any(k in (s.get("api") or "").lower() for k in api_kw)]
        log(f"[common] 按 api 关键词过滤 {before - len(sites)}")
    return sites


def apply_profile(sites, profile):
    """按 profile 过滤：only_keywords / block_keywords / prefer / 数量限制。"""
    def text(s):
        return ((s.get("name") or "") + (s.get("key") or "")).lower()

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


def make_config(psites, raw):
    return {
        "sites": psites,
        "lives": [],
        "parses": raw["parses"],
        "rules": raw["rules"],
        "flags": raw["flags"],
        "doh": raw["doh"],
        "ads": raw["ads"],
    }


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    upstreams = load_upstreams()
    if not upstreams:
        log("[warn] upstreams.txt 没有可用地址，将生成空配置。请先添加上游源（见 README）。")

    common, profiles = load_config()
    raw, report = collect(upstreams)
    sites = apply_common(raw["sites"], common)
    sites, dropped = health_check(sites, common)

    DIST.mkdir(parents=True, exist_ok=True)

    results = {}
    for _fname, pname in OUTPUTS:
        profile = profiles.get(pname)
        if profile is None:
            log(f"[warn] filter.json 缺少 profile: {pname}")
            continue
        results[pname] = apply_profile(sites, profile)

    for fname, pname in OUTPUTS:
        if pname in results:
            write_json(DIST / fname, make_config(results[pname], raw))
            log(f"[done] {fname}={len(results[pname])} 站点")

    # 兼容旧地址：config.json = 自用版
    if "self" in results:
        write_json(DIST / "config.json", make_config(results["self"], raw))

    lines = [
        "# 构建结果",
        "",
        f"- 上游数量：{len(upstreams)}",
        f"- 通用过滤后站点：{len(sites)}",
        f"- 健康检查剔除：{len(dropped)}",
        "",
        "## 各版本站点数",
        "",
    ]
    for fname, pname in OUTPUTS:
        if pname in results:
            lines.append(f"- {fname}（{pname}）：{len(results[pname])} 个站")
    lines += ["", "## 上游明细", ""]
    for item in report:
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
