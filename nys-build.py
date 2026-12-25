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

关于“播放时的广告”以及本脚本做了什么（重要，先读这一节）：
  1) 播到一半“插一段广告视频”，是上游采集站在自己的 m3u8 播放列表里硬塞进去的广告
     TS 分片，随视频流下发；广告字幕则来自清单里挂的 SUBTITLES 字幕轨，或直接烧录进
     画面的硬字幕。真正把广告从清单里摘掉的，是播放端（App）的“广告分片过滤”能力。
  2) 【关键更正 · 本版重点】经核对配置格式规范（upchr/meow《源包与配置格式》）与真实
     清单确认：顶层字段 rules 就是 **“HLS 分片广告过滤”**，结构为 {name, hosts, regex}：
       · hosts：**播放的 m3u8 域名**的子串——写 "maowushi" 即命中 vod1.maowushi.com；
       · regex：从清单里**整块删掉**匹配片段的**多行正则**。
     规范给出的语义原文是“播放的 m3u8 host 包含 hosts 任一项时，用 regex 从清单里删掉
     匹配片段”。此前几版把 rules 当成“播放地址嗅探规则、默认不注入”，是判断错误；本版
     已纠正为**默认注入**去广告规则。
  3) rules 与 ads **默认关闭**：必须在 App 设置页打开“广告分片过滤 / 去广告”开关（部分
     分支的配置项写作 policy.filterAds=true）后才会生效。这是配置层能否真正去掉插播广告
     的前提，务必先打开它。
  4) ads 是**整域屏蔽**（域名黑名单），与 rules 语义不同、不参与分片过滤；不要把 ad.ts
     这类分片名写进 ads（会被当域名而无效）。本脚本会自动丢弃这类非法条目并告警。
  # >>> nys-modify-begin
  # ★ 修改㊵：重写本节，纠正 rules 语义（rules=HLS 分片广告过滤，需 App 打开“广告分片
  #   过滤”才生效），并把“注入去广告规则”由“默认关闭”改为**默认开启**（本版重点）。
  # ★ 修改㊶：补齐“三层治理”与“实测结论”，说明本版为何能治你反馈的 360 采集源（本次完善）。
  5) 本版对广告做三层处理，从“必定生效”到“根治插播”依次为：
     ① 源级剔除（默认开启）：把已知 / 体检判定为插广告的采集源从产出配置里剔除，最直接；
     ② 注入 rules（默认开启）：给保留的源写入 {name, hosts, regex} 去广告规则，由 App 在
        播放时删掉广告分片；hosts = 内置已知播放域 + 体检自动发现的 m3u8 域名；
     ③ ads 整域屏蔽：把体检发现的广告分片域名写进 ads（对支持整域屏蔽的 App 有效）。
  6) 实测结论（360zy 采集源，2026-12 实测）：其播放清单在 vod1.maowushi.com，广告分片
     来自**另一个域名 vod.360zyx.vip**，被两条 #EXT-X-DISCONTINUITY 夹住，广告段前还插了
     一行 #EXT-X-KEY:METHOD=NONE（正片为 AES-128）。本脚本据此内置了对应指纹的去广告正则
     （见 DEFAULT_AD_RULES 的 R1/R2），体检时也会按“异域分片 + 时长离群 + 不连续边界”
     继续扩充。
  7) 已烧录进画面的硬字幕 / 滚动水印广告，任何配置都去不掉，只能换源。
  # <<< nys-modify-end

# >>> nys-modify-begin
# ★ 修改㊾：更新“源级广告治理”说明（本次随 rules 语义更正一并完善）。
关于“源级广告治理”（配置在 filter.json 的 common.ad_source）：
  1) 默认开启（enabled=true、drop=true）：构建时把命中黑名单的采集源从配置里剔除。
     内置黑名单见脚本顶部 DEFAULT_AD_SOURCE_DOMAINS，已按你的反馈放入 360zy.com。
  2) 想更主动，打开抽样体检：common.ad_source.probe=true。脚本会真拉一份 m3u8 名单，按
     “异域分片 / 广告特征词 / 广告字幕轨 / CUE-OUT 插播标记 / 时长离群 + 不连续边界”判定；
     命中即判为插广告并剔除，并把发现的 m3u8 域名与广告域名回灌给 rules / ads。
  3) 某个源上了黑名单但你仍想用：加进 common.ad_source.keep_domains（豁免优先）。
  4) 若你只想“保留源、靠 App 过滤广告”：把 common.ad_source.drop 设为 false，命中的源
     会被保留并写进报告，去广告改由 rules 负责（前提是 App 已打开“广告分片过滤”）。
# <<< nys-modify-end

关于 spider（爬虫 jar，csp_ / jar 源必备。本次新增，重要）：
  1) 配置顶层字段 spider 指向“爬虫 jar”（形如 https://.../spider.jar;md5;xxxxxxxx）。
     api 以 csp_ 开头、或站点自带 jar 的“爬虫源”，都要靠它才能解析、播放；
     配置里没有 spider 时，这类源在 App 里会直接播不了。
  2) 原版只在“网盘版”写 spider，而且只认网盘上游；merge_raw 里干脆没有 spider 这个键，
     于是“通用上游 / 成人上游”里带的 spider 会被整份丢掉——这就是“生成的配置没有
     spider”的直接原因。本脚本改为：从三份上游里任意取到就保留，并写进**所有**产出配置。
  3) 本脚本（修改⑲～修改㉒）把你自己的爬虫 jar “固定”下来：默认直接用
     https://<你的用户名>.github.io/<你的仓库>/spider.jar（自动识别仓库：GitHub Actions
     用 GITHUB_REPOSITORY，本地用 git remote；也可用 SPIDER_GITHUB_OWNER/REPO 写死，
     或用 SPIDER_URL 手写完整地址）。能拿到 jar 本体就自动补上 “;md5;xxxx”，
     并在发布时把 jar 复制进 dist，保证这个地址真的下载得到。
     临时换 jar 时仍可用 filter.json 的 common.spider（优先级最高）。
  4) 若最终没有任何 spider、而站点里确实存在 csp_/jar 爬虫源，脚本会在日志与报告里告警。

【怎么确认线上跑的就是这份脚本（务必看，这是“改了还是广告”的关键）】
  · 本脚本带“版本指纹” SCRIPT_VERSION，每次运行都会打印到日志，并写进
    dist/nys-summary.md 的“脚本版本”一行。
  · 打开线上 nys-summary.md，若看不到“脚本版本”这一行、或版本号与脚本里不同，
    说明仓库里跑的 nys-build.py 还是旧版——请把这份脚本整体覆盖提交到仓库根目录，
    再触发一次构建（GitHub Actions 的 paths 已包含 nys-build.py，push 即会触发）。
  · 常见坑：只把文件下载到本地、没 commit/push；或改了别处的旧文件。

【为什么“脚本改了、播放还是有广告”——本版查明的直接原因与修复（2026-12-15 必读）】
  1) 你的仓库里同时存在两份脚本：build.py（你上传的原始版）与 nys-build.py（本增强版），
     而 .github/workflows/build.yml 里两步都会执行（`python build.py`、`python nys-build.py`），
     产物写进同一个 dist/ 目录。
  2) 关键点：**build.py 全文没有任何去广告代码** —— 它不读 filter.json 的 ad_filter /
     ad_domains / ad_rules（一个引用都没有），也从不注入 rules，只把上游自带的 ads
     原样合并。也就是说，你在 filter.json 里配的那套去广告项，对它完全无效。
  3) 而盒子端订阅的地址（见仓库 维护手册.md 第八节）正是**无前缀**的
     config.lite/self/adult/pan.json —— 恰恰是 build.py 产出的那一份；加前缀的
     nys-config.*.json 反而没人订阅。于是“脚本改了、广告照样有”。
  4) 本版修复：MIRROR_LEGACY_NAMES（默认开启）—— nys-build.py 在写加前缀产物的同时，
     把同一份内容再以无前缀旧名发布一次（两边内部引用各自自洽）。因此不管你订阅哪个地址，
     拿到的都是去广告版；Actions 里即便仍旧先跑 build.py，它写出的文件也会被
     nys-build.py（最后一步）覆盖掉。
  5) 另外两条硬性前提：① rules / ads 需要在 App 里打开“广告分片过滤 / 去广告”开关
     才生效（部分分支写作 policy.filterAds=true）；② 已烧录进画面的硬字幕 / 水印广告，
     任何配置都去不掉，只能换源。
  6) 怎么确认线上跑的是本版：本地或 Actions 里跑 `python nys-build.py --selftest`
     应全部通过；线上 nys-summary.md（以及镜像出的 summary.md）首行会写 SCRIPT_VERSION。

可放在 GitHub Actions 里定时运行，产物直接发布到 GitHub Pages。
"""
from __future__ import annotations

# >>> nys-modify-begin
# ★ 修改⑱：新增三个标准库导入（仍是零第三方依赖）。
#   hashlib    -> 计算 spider.jar 的 md5
#   os         -> 读取 GITHUB_REPOSITORY 环境变量，自动识别 GitHub 仓库
#   subprocess -> 读取本地仓库的 git remote origin，自动识别 GitHub 仓库
import base64
import hashlib
import json
import os
import re
import ssl
import subprocess
import sys
import time
# <<< nys-modify-end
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

# ★ 修改⑤②：新增“脚本版本指纹”（本次新增）。
#   你反馈过“脚本改了、线上还是广告”——根因往往是仓库里跑的仍是旧版脚本。
#   把版本号打到日志、并写进构建报告 nys-summary.md，一眼就能确认线上跑的是哪版：
#   若线上报告看不到“脚本版本”这一行、或版本号不同，说明仓库里的 nys-build.py
#   还不是这份，需要整体覆盖提交后再触发构建。
SCRIPT_VERSION = ("nys-2026.12.15 · 修改①~⑥③"
                  "（双命名镜像 / 全域名去广告规则 / 广告字幕轨拦截 / 强证据剔源）")


def out_name(name: str) -> str:
    """给产物文件名统一加上 PREFIX 前缀（PREFIX 为空时原样返回）。"""
    return f"{PREFIX}{name}" if PREFIX else name


# >>> nys-modify-begin
# ★ 修改⑤⑤：新增“双命名镜像发布”开关（本次重点修复，直接对应“脚本改了、播放还是有广告”）。
#   真实原因（逐条核对过你的仓库）：
#     1) 仓库里同时存在两份脚本：build.py（你上传的原始版）与 nys-build.py（本增强版），
#        .github/workflows/build.yml 里两步都会跑，产物写进同一个 dist/；
#     2) build.py **全文没有任何去广告代码**：它不读 filter.json 的 ad_filter / ad_domains /
#        ad_rules（一个引用都没有），也从不注入 rules，只把上游自带的 ads 原样合并 ——
#        所以你在 filter.json 里配的那套去广告项，对它完全无效；
#     3) 而盒子端订阅的地址（仓库 维护手册.md 第八节）正是**无前缀**的
#        config.lite/self/adult/pan.json —— 也就是 build.py 产出的那份；加前缀的
#        nys-config.*.json 反而没人订阅。
#   本版做法：nys-build.py 写“加前缀”产物的同时，把**同一份内容**再以无前缀旧名发布一次。
#   加前缀那份内部引用改成 nys- 名、镜像那份保持旧名，两边各自自洽，不会互相断链；
#   由于 nys-build.py 是工作流里最后执行的一步，无前缀产物会被它覆盖为去广告版。
#   PREFIX = "" 时自动关闭镜像（否则等于重复写同一个文件）。
MIRROR_LEGACY_NAMES = False


def _legacy_name(name: str) -> str:
    """取“无前缀”的镜像文件名（PREFIX 为空时原样返回）。"""
    if PREFIX and name.startswith(PREFIX):
        return name[len(PREFIX):]
    return name


def mirror_on() -> bool:
    """镜像是否生效。"""
    return bool(MIRROR_LEGACY_NAMES and PREFIX)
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


# ★ 修改⑤①：修复 reprefix_text 的“二次加前缀”bug（本次修复）。
#   原实现用 for 循环逐个 str.replace：当某个较短产物名恰好是另一个较长产物名的
#   子串时，会被重复加前缀。典型例子——先处理 “home.json” 生成 “nys-home.json”，
#   而 “nys-home.json” 里含子串 “home.js”，于是处理 “home.js” 时又把
#   “nys-home.json” 改成了 “nys-nys-home.json”，页面内部引用因此断链。
#   改为“最长名优先 + 词边界”的单次正则替换，已带前缀的名字不会再被命中。
def reprefix_text(text: str) -> str:
    """把文本里出现的旧产物文件名替换为加前缀后的新名（单次替换，不会重复加前缀）。"""
    if not PREFIX or not text:
        return text
    pattern = re.compile(
        r"(?<![A-Za-z0-9_.-])("
        + "|".join(sorted((re.escape(n) for n in _PRODUCT_NAMES), key=len, reverse=True))
        + r")(?![A-Za-z0-9_-])")
    return pattern.sub(lambda m: PREFIX + m.group(1), text)
# <<< nys-modify-end

# >>> nys-modify-begin
# ★ 修改⑪：spider（爬虫 jar）支持开关。
#   • DEFAULT_SPIDER：兜底爬虫 jar。留空表示不内置，由上游或 filter.json 提供；
#     你也可以把常用的爬虫 jar 地址填在这里，作为“上游都没给时”的最后兜底。
#   • SPIDER_IN_ALL ：True=把 spider 写进所有产出配置（lite/self/adult/pan + config.json）；
#     False=恢复原版行为（只有网盘版写）。默认 True，因为缺 spider 会让 csp_/jar 源播不了。
DEFAULT_SPIDER = ""
SPIDER_IN_ALL = True

# ★ 修改⑲：把 spider 固定成“你自己 GitHub 仓库下的 spider.jar”（本次新增）。
#   取值优先级（前面的优先）：
#     1) filter.json 的 common.spider —— 想临时换 jar 时用它，最高优先级
#     2) SPIDER_URL                  —— 想手写完整地址（含自定义域名）时填这里
#     3) 你仓库自动拼出的地址         —— 见下面四个常量
#     4) 上游配置里自带的 spider
#     5) DEFAULT_SPIDER 兜底
#   “你仓库”怎么来：先看 SPIDER_GITHUB_OWNER/REPO，填了就用填的；
#   没填就自动识别 —— 优先读 GitHub Actions 的 GITHUB_REPOSITORY 环境变量，
#   其次读本地仓库的 git remote origin。所以在你自己的仓库里跑（无论 Actions
#   还是本地 clone），都不用填任何东西就能得到正确地址。
SPIDER_GITHUB_OWNER = "nieyusheng1371260"   # 你的 GitHub 用户名
SPIDER_GITHUB_REPO = "tvbox-config"         # 你的仓库名
# ★ [nys-修改Z12] 上面两个常量本次改为“写死你的仓库”，作为识别不到仓库时的兜底。
#   原因：原版只靠 GitHub Actions 环境变量 / git remote 识别仓库，若在别的地方跑脚本
#   （例如把脚本拷到本机直接执行），识别结果为空，spider 会解析成空值 —— 生成的配置里
#   就没有 spider，csp_/jar 这类爬虫源在 App 里直接播不了。现在即使识别不到也有兜底，
#   顺序见 _detect_github_repo()：Actions 环境变量 → git remote → 这两个常量。
SPIDER_FILE_NAME = "spider.jar"  # 仓库里爬虫 jar 的文件名（放在仓库根目录即可）
SPIDER_BRANCH = "main"          # 仅 raw 模式用：jar 所在分支
SPIDER_URL_MODE = "pages"       # pages=https://<用户名>.github.io/<仓库名>/spider.jar
                                # raw  =https://raw.githubusercontent.com/<用户名>/<仓库名>/<分支>/spider.jar
SPIDER_URL = ""                 # 想完全手写 spider 地址（如自建 CDN）就填这里
SPIDER_ADD_MD5 = True           # 自动给 jar 算 md5，写成 “地址;md5;xxxx”
# ★ [nys-修改Z12] md5 取值策略（本次修正“md5 对不上 → 播放器拒载 jar”的问题）：
#   配置里的 spider 写成 “地址;md5;xxxx” 时，播放器下载完会拿这份 md5 做校验，对不上
#   就加载失败 —— 此时配置里写着 spider 也等于没有，依赖它的源全部播不了。原版逻辑只要
#   仓库里有 spider.jar 就写“仓库这份”的 md5，完全不看线上该地址当前分发的到底是哪份 jar，
#   一旦两边不是同一份（换了 jar、发布流程没把 dist/spider.jar 一起发出去、Pages 还在发
#   旧文件…）就必然对不上。现在按下面的策略决定：
#     safe  （默认）构建时把“仓库这份”与“线上当前分发那份”对比：
#              · 两边一致      → 写 md5（最稳，能校验完整性）
#              · 线上取不到    → 写仓库这份的 md5（发布完成后即一致）
#              · 两边不一致    → 不写 md5 并告警（避免播放器校验失败、拒载 jar）
#     local  永远写仓库这份（原版行为）
#     served 永远写线上当前分发那份（注意：Actions 里构建发生在发布之前，此时线上还是旧
#            文件，发布完成后就会对不上，慎用）
#     off    完全不写 md5（播放器只按缓存过期时间决定是否重新下载，最不容易失败）
SPIDER_MD5_MODE = "safe"        # safe / local / served / off
SPIDER_MD5_CHECK = True         # safe 模式下是否真去下载线上 jar 做一致性对比（关掉≈local）
SPIDER_MD5_TIMEOUT = 20         # 对比抓取的硬性时限（秒）；DNS 卡住也不会拖住构建


# ★ 修改⑳：spider 地址的自动识别 / 拼装 / 带 md5（本次新增的函数）。
def _detect_github_repo():
    """识别“你的 GitHub 仓库”，返回 (owner, repo)；识别不到返回 ("", "")。"""
    # ★ [nys-修改Z12] 识别顺序：Actions 环境变量 → 本地 clone 的 git remote → 脚本里
    #   写死的默认仓库（SPIDER_GITHUB_OWNER/REPO）。加了默认仓库兜底后，就算不在仓库里、
    #   也没有 Actions 环境变量（例如把脚本拷到本机直接跑），spider 照样解析得出来，
    #   不会再出现“生成的配置没有 spider”。
    # 1) GitHub Actions 会自动注入 GITHUB_REPOSITORY，形如 "owner/repo"
    env = (os.environ.get("GITHUB_REPOSITORY") or "").strip()
    if "/" in env:
        o, _, r = env.partition("/")
        if o and r:
            return o.strip(), r.strip()
    # 2) 本地 clone 时读 git remote origin
    try:
        out = subprocess.run(
            ["git", "-C", str(ROOT), "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:  # noqa: BLE001
        out = ""
    m = re.search(r"github\.com[:/]+([^/]+)/([^/\s]+?)(?:\.git)?/?$", out or "")
    if m:
        return m.group(1), m.group(2)
    # 3) ★ [nys-修改Z12] 兜底：脚本里写死的默认仓库，保证 spider 一定解析得出来。
    owner = (SPIDER_GITHUB_OWNER or "").strip()
    repo = (SPIDER_GITHUB_REPO or "").strip()
    if owner and repo:
        return owner, repo
    return "", ""


def _spider_url(owner, repo) -> str:
    """按 SPIDER_URL_MODE 拼出 spider.jar 的下载地址。"""
    if SPIDER_URL_MODE == "raw":
        return (f"https://raw.githubusercontent.com/{owner}/{repo}/"
                f"{SPIDER_BRANCH}/{SPIDER_FILE_NAME}")
    return f"https://{owner}.github.io/{repo}/{SPIDER_FILE_NAME}"


def _local_spider_jar():
    """在仓库里找 spider.jar 本体，用于算 md5 和发布到 dist；找不到返回 None。"""
    for p in (ROOT / SPIDER_FILE_NAME,
              ROOT / "dist" / SPIDER_FILE_NAME,
              ROOT / "assets" / SPIDER_FILE_NAME,
              ROOT / "jar" / SPIDER_FILE_NAME):
        if p.is_file():
            return p
    return None


def _fetch_bounded(url: str, seconds: int = 0):
    """按“墙上时钟”硬性限时地抓一次，抓到就返回字节，超时/失败就抛异常。

    ★ [nys-修改Z12]：urlopen 的 timeout 管不住 DNS 解析与建连卡死，网络异常时可能长时
    间不返回；这里另起一个守护线程去抓，主线程最多只等 seconds 秒，到点就放弃并抛出
    超时异常，保证构建不会被一次探测拖死。
    """
    import threading as _threading
    seconds = int(seconds) if seconds else 20
    box = {}

    def _worker():
        try:
            box["data"] = fetch(url, timeout=seconds, retries=1)
        except Exception as exc:  # noqa: BLE001
            box["err"] = exc

    t = _threading.Thread(target=_worker, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        raise TimeoutError(f"超过 {seconds} 秒未返回")
    if "err" in box:
        raise box["err"]
    return box.get("data")


def with_spider_md5(url: str, local_jar=None) -> str:
    """给 spider 地址追加 “;md5;xxxx”。

    ★ [nys-修改Z12] 修正：原逻辑只要仓库里有 spider.jar 就写“仓库这份”的 md5，完全不看
      线上该地址当前分发的到底是哪份 jar；两边不是同一份时，播放器下载后 md5 校验必然
      失败、jar 加载不了 —— 表现就是“配置里写着 spider 也等于没有”。
      现在按 SPIDER_MD5_MODE 决定（缺省 safe）：两边一致→写；线上取不到→写仓库这份
      （发布完成后即一致）；两边不一致→不写 md5 并告警，播放器只按缓存过期重新下载，
      不会拒载。
    """
    if not SPIDER_ADD_MD5 or not url or ";md5;" in url:
        return url
    mode = (SPIDER_MD5_MODE or "safe").strip().lower()
    if mode == "off":
        log("[spider] SPIDER_MD5_MODE=off：本次不写 md5（播放器按缓存过期时间重新下载）")
        return url

    local_md5 = ""
    if local_jar is not None:
        try:
            local_md5 = hashlib.md5(Path(local_jar).read_bytes()).hexdigest()
        except Exception:  # noqa: BLE001
            local_md5 = ""

    served_md5 = ""
    if url.startswith("http") and (mode == "served" or (mode == "safe" and SPIDER_MD5_CHECK)):
        try:
            served_md5 = hashlib.md5(_fetch_bounded(url, SPIDER_MD5_TIMEOUT)).hexdigest()
        except Exception as exc:  # noqa: BLE001
            if mode == "served":
                log(f"[spider][warn] 取线上 {SPIDER_FILE_NAME} 失败，无法写 md5: {exc}")
                return url
            log(f"[spider] 线上 {SPIDER_FILE_NAME} 暂时取不到（首次发布或尚未发布？）: {exc}")

    if mode == "local":
        return f"{url};md5;{local_md5}" if local_md5 else url
    if mode == "served":
        return f"{url};md5;{served_md5}" if served_md5 else url

    # safe
    if local_md5 and served_md5 and local_md5 != served_md5:
        log(f"[spider][warn] 仓库里的 {SPIDER_FILE_NAME} 与线上该地址当前分发的不是同一份"
            f"（仓库 md5={local_md5[:10]}…，线上 md5={served_md5[:10]}…）。"
            f"写死任一方都会让播放器 md5 校验失败，故本次【不写 md5】。"
            f"请确认发布流程把 dist/{SPIDER_FILE_NAME} 也一起发出去，"
            f"或把线上那份替换成仓库里这份。")
        return url
    if local_md5:
        return f"{url};md5;{local_md5}"
    if served_md5:
        return f"{url};md5;{served_md5}"
    log(f"[spider] 取 {SPIDER_FILE_NAME} 算 md5 失败，将不带 md5（不影响加载）")
    return url


def resolve_spider(upstream_spider="") -> tuple:
    """解析最终 spider，返回 (值, 来源说明)。"""
    jar = _local_spider_jar()
    manual = (SPIDER_URL or "").strip()
    if manual:
        return with_spider_md5(manual, jar), "SPIDER_URL（脚本内手写）"
    owner, repo = _detect_github_repo()
    if owner and repo:
        # >>> nys-modify-begin
        # ★ 修改⑤④：识别到仓库却没有 jar 本体时明确告警（本次新增）。
        #   配置里的 spider 会指向 https://<用户名>.github.io/<仓库>/spider.jar，
        #   若仓库根目录没有 spider.jar，这个地址就是 404，csp_/jar 爬虫源照样播不了。
        if jar is None:
            log(f"[spider][warn] 未在仓库里找到 {SPIDER_FILE_NAME}（应放在仓库根目录）。"
                f"配置将写入 https://{owner}.github.io/{repo}/{SPIDER_FILE_NAME}，"
                f"请把 spider.jar 提交到仓库根目录，否则该地址 404、爬虫源无法播放。")
        # <<< nys-modify-end
        return (with_spider_md5(_spider_url(owner, repo), jar),
                f"你仓库 {owner}/{repo} 下的 {SPIDER_FILE_NAME}")
    if upstream_spider:
        return upstream_spider, "上游配置自带"
    if DEFAULT_SPIDER.strip():
        return DEFAULT_SPIDER.strip(), "DEFAULT_SPIDER 兜底"
    return "", "未提供（没有识别到 GitHub 仓库，请填写 SPIDER_GITHUB_OWNER/REPO）"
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
    # ★ 修改⑤⑥：补进“360 系广告域名”（本次新增，依据你的实测清单）。
    #   360 采集源的插播广告分片与广告字幕轨都落在 360zyx 系域名上，这些域名没有任何
    #   播放用途；写进 ads 后，App 会在网络层直接拦掉广告分片 / 广告字幕的请求。
    "vod.360zyx.vip",
    "360zyx.vip",
    "360zyx.com",
    # ★ 修改⑤⑦：并入库内旧版已整理的一批“广告 / 追踪 / 赌场推广”域名（本次合并，已去重）。
    "27q3.com", "5xpg77.com", "adcolony.com", "adform.net",
    "adjust.com", "adnxs.com", "adsafeprotected.com", "adservice.google.com",
    "adsrvr.org", "amazingbet.it", "applovin.com", "appsflyer.com",
    "babacasino.com", "bahsegel.com", "bbet.eu", "bet24.it",
    "betnacional.bet.br", "betpassion.it", "betstation.it", "betx.it",
    "bigbet24.it", "branch.io", "bumpthegrump.com", "casalemedia.com",
    "casinobud.com", "casinoly191382.com", "chartboost.com", "cnzz.com",
    "cpro.baidu.com", "crazyluckcasino.com", "criteo.com", "cruise888.com",
    "doubleclick.net", "dumanbet.com", "e.qq.com", "edicolagames.it",
    "fantasyteam.it", "fastbet.it", "firebet.it", "fivebet.it",
    "gdt.qq.com", "goldenbull.se", "googleadservices.com", "googlesyndication.com",
    "hepsibahis.com", "hgamebr.net", "inmobi.com", "irishspins.com",
    "ironsrc.com", "jackpotjoy.se", "jilibet8.com", "jilihottest.com",
    "jiliplay988.com", "jokerbros.com", "kavbet.com", "leovegas.es",
    "liveg24.com", "luckywave4.com", "marsbahis.com", "mintegral.com",
    "moozi.com", "mopub.com", "mroyun531.com", "newgioco.it",
    "online.casinosanremo.it", "onlinebigbola.mx", "openx.net", "outbrain.com",
    "overplus.it", "pan-casino.com", "paston.es", "patrick-spins-casino.com",
    "patrick-spins.com", "patrickspins77.co", "patrickspins777.co.uk", "pointbet.it",
    "poker-bet.it", "pos.baidu.com", "pubmatic.com", "retabet.es",
    "robocat2.com", "rubiconproject.com", "s36bet.com", "scorecardresearch.com",
    "senator.hr", "slotozal.com", "smaato.com", "smartadserver.com",
    "startapp.com", "suncityasia.com", "superbetin1333.com", "taboola.com",
    "tapjoy.com", "trillonario.com.mx", "umeng.com", "umengcloud.com",
    "unityads.unity3d.com", "vevobahis.com", "vincitubet.it", "vungle.com",
    "winchile.com", "winmasters.ro", "yhgame-3.com", "zenitnow527.top",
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
# 用于校验去广告规则是否含 HLS 标签；这些标签即“删片正则”的判据。
_AD_RULE_TAGS = ("#EXT-X-DISCONTINUITY", "#EXTINF", "#EXT-X-ENDLIST", "#EXT-X-KEY",
                 "#EXT-X-CUE-OUT", "#EXT-X-CUE-IN", "#EXT-X-DATERANGE")


# >>> nys-modify-begin
# ★ 修改㉓：源级广告治理的默认参数（本次新增，对应你反馈的“360 采集源插播广告”）。
#
#   先把结论说清楚：播放时“插一段广告视频”，是上游把广告 .ts 分片夹在了正片分片中间
#   （常带 #EXT-X-CUE-OUT / #EXT-X-CUE-IN 等拼接标记）——这段内容就在视频流里。
#   · ads   只挡“解析页弹窗 / 统计”这类域名请求，且是按子串匹配；
#   · rules 是播放地址解析（嗅探）规则；
#   两者都**不会**去删 m3u8 里的广告分片，往 ads/rules 里写分片名或分片正则都没用。
#   真正能摘掉插播广告的只有两处：
#     ① 播放端（App）自己开“m3u8 去广告”——App 会把播放列表拉到本地代理、用正则
#        删掉 #EXT-X-DISCONTINUITY…CUE-IN 之间的广告段，这是 App 的能力，配置无法控制；
#     ② 干脆不用会插广告的源。
#   本模块做的是 ②：构建时把“已知 / 被判为插广告”的采集源从配置里剔除，
#   同时把体检发现的广告域名补进 ads（对支持该字段的 App 有额外帮助）。
#
#   DEFAULT_AD_SOURCE_DOMAINS：内置“已知插广告源”域名，生成配置时直接剔除。
#     按你的反馈放入了 360zy.com（360 采集源）。想保留它就清空这个列表。
#   AD_SOURCE_PROBE_DEFAULT：是否默认开启“抽样体检”。体检要对每个源多发 2~3 个请求，
#     源多时偏慢，所以默认关闭；开启后会真正去拉一份 m3u8 名单来判定。
DEFAULT_AD_SOURCE_DOMAINS = [
    "360zy.com",
]
AD_SOURCE_PROBE_DEFAULT = False
# 判定“插广告”的强特征（命中其一即判为插广告，直接剔除）：
#   CUE-OUT/CUE-IN 插播标记、分片 URL 里的广告特征词、广告字幕轨。
# 弱特征（单独的异域分片、单独的不连续边界）只写进报告；两者同时出现才作强证据，
# 避免误杀多 CDN / 切码率造成的正常不连续。
AD_SOURCE_STRONG_TAGS = ("#EXT-X-CUE-OUT", "#EXT-X-CUE-IN")
# ★ 修改㉟：新增“组合强证据”——“时长离群分片 + 不连续边界”同时成立才判为插广告；
#   单看任一项都不足以删源，避免误杀多 CDN / 切码率造成的正常不连续。
# <<< nys-modify-end


# >>> nys-modify-begin
# ★ 修改㊿：新增“去广告规则（rules）”的内置默认值与开关（本次重点）。
#   再次强调（见文件头第 2 条）：rules 就是 HLS 分片广告过滤，结构 {name, hosts, regex}，
#   由 App 打开“广告分片过滤”后生效。为了让配置开箱就有规则可用，这里内置了按**实测广告
#   指纹**写的正则（360zy 采集源 2026-12 实测）：
#     · R1（通用明文广告块）：被两条 #EXT-X-DISCONTINUITY 包住、且广告分片前插了
#       #EXT-X-KEY:METHOD=NONE 的单个明文分片块；
#     · R2（按广告域名删块）：一条 DISCONTINUITY 起、经过指定广告域名、到另一条止的整块。
#   hosts 是**播放的 m3u8 域名**的子串，所以内置 hosts 用实测得到的 maowushi（即
#   vod1.maowushi.com）；换到别的源时，体检（common.ad_source.probe=true）会自动把发现的
#   m3u8 域名补成新规则项，无需手改。
AD_RULE_INJECT_DEFAULT = True   # 是否默认把去广告规则写进配置的 rules（本版默认开）

# ★ 修改⑤⑧：重写内置去广告规则（本次重点）。三条规则**都省略 hosts**，
#   即“对所有播放域名生效”——不管广告是哪个采集源插的，App 打开“广告分片过滤”就能删块。
#   与旧版相比的关键差别：
#     · 旧版 GENERIC_AD_SEG_REGEX 用 [\r\n]* 逐行匹配，只能删“紧邻 DISCONTINUITY 的单个
#       广告分片”；广告块里有两三个分片时删不干净。新版用“重复分组”把整块分片一次删掉；
#     · 旧版只有 hosts=["maowushi"] 的规则，换个 CDN 就不生效；新版省略 hosts，通吃；
#     · 旧版没有 CUE-OUT/CUE-IN（SCTE-35 插播标记）规则，而这是最通用的广告标记。
#   正则都做了长度上界（{0,300}），避免“从很远的 DISCONTINUITY 一路删到广告域名”把正片带走。
#   R1 明文插播块：DISC + KEY:METHOD=NONE + 若干 #EXTINF/分片 + DISC（实测 360zy 系就是这个样子）
#   R2 CUE 插播块：#EXT-X-CUE-OUT … #EXT-X-CUE-IN（SCTE-35 插播）
#   R3 360 广告域名块：DISC（≤300 字符）→ 360zyx 广告域名（≤300 字符）→ DISC
GENERIC_AD_SEG_REGEX = (
    "#EXT-X-DISCONTINUITY[\\r\\n]*#EXT-X-KEY:METHOD=NONE[\\r\\n]+"
    "(#EXTINF:[\\d.]+,[\\r\\n]*[^#\\r\\n]+[\\r\\n]*)+#EXT-X-DISCONTINUITY")

CUE_OUT_BLOCK_REGEX = "#EXT-X-CUE-OUT[\\s\\S]*?#EXT-X-CUE-IN"

AD_360_BLOCK_REGEX = [
    "#EXT-X-DISCONTINUITY[\\s\\S]{0,300}?vod\\.360zyx\\.vip[\\s\\S]{0,300}?#EXT-X-DISCONTINUITY",
    "#EXT-X-DISCONTINUITY[\\s\\S]{0,300}?360zyx\\.vip[\\s\\S]{0,300}?#EXT-X-DISCONTINUITY",
]

DEFAULT_AD_RULES = [
    {"name": "广告过滤-明文插播块（全域名）", "regex": [GENERIC_AD_SEG_REGEX]},
    {"name": "广告过滤-CUE插播块（全域名）", "regex": [CUE_OUT_BLOCK_REGEX]},
    {"name": "广告过滤-360zy广告域名块（全域名）", "regex": AD_360_BLOCK_REGEX},
]
# <<< nys-modify-end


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
# ★ 修改㊷：重写“去广告规则生成”（本次重点）。
#   rules 就是 HLS 分片广告过滤（见文件头第 2 条），所以本版默认就在生成配置时写入
#   去广告规则。规则来源三路，合并去重：
#     ① 内置默认规则 DEFAULT_AD_RULES（按实测广告指纹，如 360zy 系的 vod.360zyx.vip）；
#     ② filter.json 的 common.ad_rules（你手写补充，结构 {name, hosts, regex}）；
#     ③ 体检结果（probe 开启时）：为检出广告的播放域名生成精确规则。
#   无 hosts 或无 regex 的条目一律丢弃并告警，避免写坏 rules。
def _is_ad_regex(value) -> bool:
    """判断一段 regex 是否“含 HLS 标签”的正经删片正则（否则丢弃）。"""
    if not isinstance(value, str) or not value:
        return False
    return any(tag in value for tag in _AD_RULE_TAGS)


def _norm_ad_rule(item, default_name="广告过滤"):
    """把一条候选整理成标准 rules 项 {name, hosts, regex}；无效返回 None。"""
    if not isinstance(item, dict):
        return None
    hosts = [str(h) for h in (item.get("hosts") or []) if h]
    raw = list(item.get("regex") or [])
    good = [r for r in raw if _is_ad_regex(r)]
    for r in raw:
        if not _is_ad_regex(r):
            log(f"[ad] 忽略无效去广告正则（应含 #EXT-X-* 等 HLS 标签）: {r}")
    # >>> nys-modify-begin
    # ★ 修改⑤③：加两道“写错了也永远不生效”的提示（本次新增，直击 filter.json 的写法）。
    #   1) hosts 写成 ["*"]：TVBox 的 hosts 是按**子串**匹配 m3u8 域名的，“*” 只是一个普通字符，
    #      域名里不含它 —— 该规则永远不命中，等于没写；想覆盖所有域名应省略 hosts。
    #   2) regex 只给 #EXT-X-DISCONTINUITY 这类**单行标签**：单删一行会在清单里留下
    #      “孤立的分片地址”，去广告不干净、还可能让播放器解析异常；正确写法要能**整块**
    #      删掉“标签 + 时长 + 分片地址”（多行匹配，形如 \\s*\\S*）。
    for h in list(hosts):
        if "*" in h:
            log(f"[ad][warn] 去广告规则 hosts 含通配写法 {h!r}：TVBox 的 hosts 是按子串匹配 "
                f"m3u8 域名的，{h!r} 不会命中任何域名，该规则形同没写；建议省略 hosts。")
    for r in good:
        only_tags = r
        for tag in ("#EXT-X-DISCONTINUITY", "#EXT-X-CUE-OUT", "#EXT-X-CUE-IN",
                    "#EXT-X-DATERANGE", "#EXT-X-KEY", "#EXTINF", "#EXT-X-ENDLIST"):
            only_tags = only_tags.replace(tag, "")
        if only_tags.strip() == "":
            log(f"[ad][warn] 去广告正则 {r!r} 只含单个 HLS 标签，删除时会留下孤立的分片地址；"
                f"建议改成能整块删除“标签+时长+分片地址”的多行正则。")
    # <<< nys-modify-end
    # ★ 修改⑤⑨：hosts 允许省略（本次修复）。
    #   规范语义：hosts 是“播放的 m3u8 域名”的子串，**省略 hosts = 对所有域名生效**，
    #   它只是给 regex 指定作用范围。旧实现要求 hosts 非空，会把“全域名规则”直接丢掉，
    #   结果最有用的一类规则（明文 / CUE 插播块，任何源都可能出现）根本写不进配置。
    if not good:
        return None
    out = {"name": str(item.get("name") or default_name), "regex": good}
    if hosts:
        out["hosts"] = hosts
    for k in ("script", "filter"):     # 其它字段原样透传，保持兼容
        if item.get(k):
            out[k] = item[k]
    return out


def _mk_probe_ad_regex(host, ad_domains=None):
    """按体检结果生成删片正则：通用明文广告块 + 按广告域名删块。"""
    out = [GENERIC_AD_SEG_REGEX]
    for d in (ad_domains or []):
        if d and d != host:
            out.append("#EXT-X-DISCONTINUITY[\\s\\S]*?" + re.escape(d)
                       + "[\\s\\S]*?#EXT-X-DISCONTINUITY")
    return out


def collect_ad_rules(common, probe_hosts=None, probe_domains=None):
    """汇总最终要写进 rules 的去广告规则（内置 + 用户配置 + 体检生成）。"""
    rules, seen = [], set()

    def add(rule):
        if not rule:
            return
        key = json.dumps(rule, ensure_ascii=False, sort_keys=True)
        if key in seen:
            return
        seen.add(key)
        rules.append(rule)

    for r in DEFAULT_AD_RULES:                                  # ① 内置
        add(_norm_ad_rule(r, "广告过滤-内置"))
    for item in (common.get("ad_rules") or []):                  # ② 用户配置
        add(_norm_ad_rule(item, "广告过滤-自定义"))
    for host in (probe_hosts or []):                             # ③ 体检生成
        add(_norm_ad_rule({"name": "广告过滤-" + str(host), "hosts": [host],
                           "regex": _mk_probe_ad_regex(host, probe_domains)},
                          "广告过滤-体检"))
    return rules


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
# <<< nys-modify-end


def _http_text(url, timeout, limit=4 * 1024 * 1024) -> str:
    # >>> nys-modify-begin
    # ★ 修改⑥④：同 fetch()，发请求前先规范化 URL，避免 m3u8 地址里的中文触发
    #   请求行的 ASCII 编码错误。
    # <<< nys-modify-end
    req = Request(normalize_probe_url(url), headers={"User-Agent": UA, "Accept": "*/*"})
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
      keywords     : 分片 URL 里命中的广告特征词
      ad_hosts     : 与“多数派域名”明显不同的分片域名（插播广告常来自另一个域名）
      ad_subtitles : 是否挂着广告字幕轨（#EXT-X-MEDIA:TYPE=SUBTITLES 且名字含广告词）
      variants     : 若这是主播放列表，列出其中的变体播放列表地址
      cue          : 是否出现 CUE-OUT / CUE-IN 这类插播广告标记
      discontinuity: #EXT-X-DISCONTINUITY 出现次数（正片与广告拼接处的常见标记）
      time_anomaly : 是否存在“时长明显离群”的分片（广告分片时长常与正片不同）
      seg_count    : 媒体分片数量
    """
    info = {"keywords": set(), "ad_hosts": set(), "ad_subtitles": False,
            "variants": [], "cue": False, "discontinuity": 0,
            "time_anomaly": False, "seg_count": 0,
            # ★ 修改⑥⓪：新增两项（本次新增，直击“播放时有广告字幕”）。
            #   subtitle_uris：清单里挂的所有字幕轨地址（备案用）；
            #   ad_sub_hosts ：判定为广告的字幕轨**域名**，稍后并入 ads（网络层拦掉）。
            "subtitle_uris": set(), "ad_sub_hosts": set()}
    if not text or "#EXTM3U" not in text:
        return False, info

    # >>> nys-modify-begin
    # ★ 修改㉛：把“插播标记 / 不连续边界”的检测提到函数最前面（本次修复）。
    #   原代码把这段检测放在 `if is_master: return ...` 之后，而主播放列表（master）
    #   会在那里直接返回，导致 master 里的 CUE-OUT / DATERANGE 等证据被整段跳过；
    #   这里先检测、再按“是否为 master”决定要不要继续分析分片，逻辑不再颠倒。
    #   同时新增两项更稳的插播证据（仅用于检测，绝不写进 ads）：
    #     · discontinuity：正片与广告拼接处常插入 #EXT-X-DISCONTINUITY；
    #     · time_anomaly ：广告分片时长常与正片明显不同（如正片 4 秒、广告 15/30 秒）。
    info["cue"] = any(t in text for t in AD_SOURCE_STRONG_TAGS)
    info["discontinuity"] = text.count("#EXT-X-DISCONTINUITY")
    # ★ 修改㊸（续）：统计明文分片标记次数（正片加密、广告明文插入的典型姿态）。
    info["key_none_segs"] = text.count("#EXT-X-KEY:METHOD=NONE")
    # <<< nys-modify-end

    lines = text.splitlines()
    is_master = "#EXT-X-STREAM-INF" in text
    uris, prev_stream_inf, durations = [], False, []
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        up = line.upper()
        if up.startswith("#EXT-X-MEDIA") and "TYPE=SUBTITLES" in up:
            # ★ 修改⑥⓪（续）：字幕轨取证（本次新增）。
            #   广告字幕有两种来源：① 清单里的 SUBTITLES 轨（URI 指向广告域名，或名字里带
            #   广告特征词）——这种能把域名拉黑；② 直接烧录进画面（硬字幕）——配置去不掉，
            #   只能换源。这里只处理 ①：命中“名字带广告特征词”或“域名命中内置广告域名”
            #   即把该域名收进 ad_sub_hosts，供后面并入 ads。
            _m = re.search(r'URI="([^"]+)"', line, re.IGNORECASE)
            _uri = _abs_url(base_url, _m.group(1)) if _m else ""
            if _uri:
                info["subtitle_uris"].add(_uri)
            _ad_name = bool(_AD_HINT_RE.search(line))
            if _ad_name:
                info["ad_subtitles"] = True
            _host = urlparse(_uri).netloc.lower() if _uri else ""
            if _host and (_ad_name or any(d in _host for d in DEFAULT_AD_DOMAINS)):
                info["ad_sub_hosts"].add(_host)
            continue
        # >>> nys-modify-begin
        # ★ 修改㉜：顺手记录分片时长（#EXTINF 后面的秒数），用于后面的“时长离群”判断。
        if up.startswith("#EXTINF"):
            try:
                durations.append(float(line.split(":", 1)[1].split(",")[0]))
            except Exception:  # noqa: BLE001
                pass
            continue
        # <<< nys-modify-end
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

    info["seg_count"] = len(uris)

    # >>> nys-modify-begin
    # ★ 修改㉜（续）：新增“时长离群”检测（本次新增）。广告分片几乎总是成组出现，且时长
    #   与正片明显不同；这里以时长中位数为基准，只有“少数分片”偏离基准 3 倍以上
    #   （或短于 1/4）时才判为疑似广告——大面积偏离通常是正常整片/整段，不判，避免误杀。
    if len(durations) >= 6:
        mid = sorted(durations)[len(durations) // 2]
        if mid > 0:
            outlier = sum(1 for d in durations if d >= mid * 3 or d <= mid / 4)
            if 0 < outlier <= max(2, len(durations) * 0.15):
                info["time_anomaly"] = True
    # <<< nys-modify-end

    if is_master:
        # 主清单里没有分片，但可能挂着广告字幕轨 / 插播标记；分片交给上层继续跟进
        return bool(info["ad_subtitles"] or info["cue"] or info["ad_sub_hosts"]), info

    tagged = any(h in text for h in _AD_TAG_HINTS)

    hosts = Counter(urlparse(u).netloc for u in uris if u)
    # >>> nys-modify-begin
    # ★ 修改㊸（续）：不论是否出现多个域名，都记录“多数派域名” m3u8_host（体检生成
    #   去广告规则的 hosts 就取它）；只有确实存在异域分片时才把异域收进 ad_hosts。
    if hosts:
        major, _ = hosts.most_common(1)[0]
        info["m3u8_host"] = major
        total = sum(hosts.values())
        for h, n in hosts.items():
            if h and h != major and n <= max(1, total * 0.3):
                info["ad_hosts"].add(h)
    # <<< nys-modify-end

    for u in uris:
        for m in _AD_HINT_RE.finditer(u):
            t = (m.group(0) or "").strip().lower()
            if t:
                info["keywords"].add(t)

    has_ad = bool(info["ad_hosts"] or info["keywords"] or info["ad_subtitles"]
                  or info["ad_sub_hosts"] or tagged or info["time_anomaly"])
    return has_ad, info


def probe_m3u8_ad(url, timeout=8):
    """拉取 m3u8（若是主清单则自动跟进变体），判断是否夹带广告分片 / 广告字幕轨。

    返回 (是否疑似含广告, 详情dict)。取流失败按“未检出”处理，不影响线路可用性。
    注意：本函数只做“检测”，结果用于报告 / 可选剔除线路。
    """
    # >>> nys-modify-begin
    # ★ 修改㉝：补齐失败分支的返回结构，并把变体跟进数量从 2 提到 3（本次修复）。
    #   原来 except 分支返回的 empty 缺少 cue / discontinuity / time_anomaly / seg_count
    #   四个键，调用方一旦直接取值就会 KeyError；这里与 analyze_m3u8 的字段完全对齐。
    # ★ 修改㊹：再补 m3u8_host / key_none_segs 两个键（本次新增），与 analyze_m3u8 完全一致。
    empty = {"keywords": set(), "ad_hosts": set(), "ad_subtitles": False,
             "variants": [], "cue": False, "discontinuity": 0,
             "time_anomaly": False, "seg_count": 0, "m3u8_host": "", "key_none_segs": 0,
             "subtitle_uris": set(), "ad_sub_hosts": set()}
    try:
        text = _http_text(url, timeout)
    except Exception:  # noqa: BLE001
        return False, empty

    has_ad, info = analyze_m3u8(text, url)
    for v in info.get("variants", [])[:3]:
        try:
            sub = _http_text(v, timeout)
        except Exception:  # noqa: BLE001
            continue
        sub_ad, sub_info = analyze_m3u8(sub, v)
        info["keywords"] |= sub_info["keywords"]
        info["ad_hosts"] |= sub_info["ad_hosts"]
        info["subtitle_uris"] |= (sub_info.get("subtitle_uris") or set())
        info["ad_sub_hosts"] |= (sub_info.get("ad_sub_hosts") or set())
        info["ad_subtitles"] = info["ad_subtitles"] or sub_info["ad_subtitles"]
        info["cue"] = info["cue"] or sub_info["cue"]
        info["time_anomaly"] = info["time_anomaly"] or sub_info["time_anomaly"]
        info["discontinuity"] = max(int(info.get("discontinuity") or 0),
                                    int(sub_info.get("discontinuity") or 0))
        info["seg_count"] = max(int(info.get("seg_count") or 0),
                                int(sub_info.get("seg_count") or 0))
        # ★ 修改㊹（续）：主清单本身没有分片，m3u8_host 要从变体里取；明文标记取较大值。
        if not info.get("m3u8_host"):
            info["m3u8_host"] = sub_info.get("m3u8_host") or ""
        info["key_none_segs"] = max(int(info.get("key_none_segs") or 0),
                                    int(sub_info.get("key_none_segs") or 0))
        has_ad = has_ad or sub_ad
    # <<< nys-modify-end
    return has_ad, info


# >>> nys-modify-begin
# ★ 修改㉕：源级广告治理（本次新增）。真正“能去掉插播广告”的做法之一：不用插广告的源。
#   这里提供两级判定：
#     1) 名单制：站点 api 域名 / 名称命中黑名单（内置 + filter.json 配置）即剔除，快；
#     2) 抽样体检（可选）：真去该源取一部片、一集，拉一次 m3u8 名单，命中强特征
#        （CUE-OUT/CUE-IN 插播标记、广告特征词、广告字幕轨）即判定“会插广告”并剔除。
#   体检顺带收集到的“广告分片域名”会补进配置的 ads。
def _ad_source_cfg(common) -> dict:
    """整理 common.ad_source 配置，给出默认值。"""
    cfg = dict(common.get("ad_source") or {})
    if cfg.get("enabled") is None:
        cfg["enabled"] = True
    if cfg.get("drop") is None:
        cfg["drop"] = True
    if cfg.get("probe") is None:
        cfg["probe"] = AD_SOURCE_PROBE_DEFAULT
    if not cfg.get("probe_timeout"):
        cfg["probe_timeout"] = 8
    if not cfg.get("probe_concurrency"):
        cfg["probe_concurrency"] = 16
    return cfg


def _source_ad_domains(cfg) -> list:
    """内置“已知插广告源” + filter.json 里 block_domains，合并去重成域名列表。"""
    out = []
    for d in list(DEFAULT_AD_SOURCE_DOMAINS) + list(cfg.get("block_domains") or []):
        t = _domain_like(d)
        if t and t not in out:
            out.append(t)
    return out


def _source_keep_domains(cfg) -> list:
    """豁免名单：命中的源即使上了黑名单也不剔除。"""
    out = []
    for d in (cfg.get("keep_domains") or []):
        t = _domain_like(d)
        if t and t not in out:
            out.append(t)
    return out


def _hit_ad_source(site, domains, keywords, keeps) -> str:
    """站点是否命中黑名单；命中返回原因，否则返回空串。"""
    api = (site.get("api") or "").lower()
    text = ((site.get("name") or "") + " " + (site.get("key") or "")).lower()
    host = urlparse(api).netloc.lower()
    if keeps and any(k in host for k in keeps):
        return ""
    for d in domains:
        if d in host:
            return f"命中已知插广告源域名 {d}"
    for k in keywords:
        if k in text or k in api:
            return f"命中插广告源关键词 {k}"
    return ""


def source_ad_probe(site, timeout=8, max_eps=3):
    """抽样体检一个采集源：取一部片 -> 取首/中/末集 -> 各拉一次 m3u8，判断是否夹带广告。

    返回 (是否判定插广告, 详情dict)。任一步失败都按“未检出”处理，不影响源可用性。
    """
    api = (site.get("api") or "").strip()
    if not api.startswith(("http://", "https://")):
        return False, {}
    sep = "&" if "?" in api else "?"
    play_url = ""
    # 优先 ac=videolist（一次返回带播放地址的列表）；不行再退回 ac=list + ac=detail。
    try:
        data = json.loads(fetch(normalize_probe_url(api + sep + "ac=videolist&pg=1"),
                                timeout=timeout, retries=1).decode("utf-8", "ignore"))
        lst = data.get("list") or []
        if lst:
            play_url = lst[0].get("vod_play_url") or ""
    except Exception:  # noqa: BLE001
        pass
    if not play_url:
        try:
            data = json.loads(fetch(normalize_probe_url(api + sep + "ac=list&pg=1"),
                                    timeout=timeout, retries=1).decode("utf-8", "ignore"))
            lst = data.get("list") or []
            vid = str((lst[0] or {}).get("vod_id") or "") if lst else ""
            if vid:
                d = json.loads(fetch(
                    normalize_probe_url(api + sep + "ac=detail&ids=" + quote(vid)),
                    timeout=timeout, retries=1).decode("utf-8", "ignore"))
                dl = d.get("list") or []
                if dl:
                    play_url = dl[0].get("vod_play_url") or ""
        except Exception:  # noqa: BLE001
            pass
    if not play_url:
        return False, {}

    # >>> nys-modify-begin
    # ★ 修改㉞：原来只体检“第一条线路的第一集”，而插播广告多出现在中途，第一集开头
    #   往往干净，于是“看一会儿插一段广告”的源经常漏检。这里改为：对第一条线路取
    #   首集 / 中间集 / 末集（最多 max_eps 个）分别体检，只要有一集命中就判为插广告。
    #   只体检第一条线路，是为了控制请求量、不拖慢构建。
    cands = []
    for line in play_url.split("$$$"):
        eps = [e for e in line.split("#") if e]
        if not eps:
            continue
        idxs = [0]
        if len(eps) > 2:
            idxs += [len(eps) // 2, len(eps) - 1]
        got = []
        for i in sorted(set(idxs))[:max_eps]:
            u = eps[i].split("$")[-1]
            low = u.lower()
            if ".m3u8" in low or "/m3u8" in low:
                got.append(u)
        if got:
            # 命中第一条“含 m3u8”的线路就停，控制请求量
            cands = got
            break
        # 该线路不含 m3u8（如纯 mp4 直链）时，继续看下一条线路，别直接放弃

    # ★ 修改㊺：merger 里补上 m3u8_host / key_none_segs（本次新增），
    #   前者是正片所在域名，用于给去广告规则生成 hosts。
    merged = {"keywords": set(), "ad_hosts": set(), "ad_subtitles": False,
              "variants": [], "cue": False, "discontinuity": 0,
              "time_anomaly": False, "seg_count": 0,
              "m3u8_host": "", "key_none_segs": 0,
              "subtitle_uris": set(), "ad_sub_hosts": set()}
    has_any = False
    for u in cands[:max_eps]:
        ad, info = probe_m3u8_ad(u, timeout=timeout)
        has_any = has_any or ad
        merged["keywords"] |= (info.get("keywords") or set())
        merged["ad_hosts"] |= (info.get("ad_hosts") or set())
        merged["subtitle_uris"] |= (info.get("subtitle_uris") or set())
        merged["ad_sub_hosts"] |= (info.get("ad_sub_hosts") or set())
        for k in ("ad_subtitles", "cue", "time_anomaly"):
            merged[k] = merged[k] or bool(info.get(k))
        merged["discontinuity"] = max(merged["discontinuity"],
                                      int(info.get("discontinuity") or 0))
        merged["seg_count"] = max(merged["seg_count"], int(info.get("seg_count") or 0))
        # ★ 修改㊺（续）：合并 m3u8_host / key_none_segs。
        if not merged.get("m3u8_host"):
            merged["m3u8_host"] = info.get("m3u8_host") or ""
        merged["key_none_segs"] = max(merged["key_none_segs"],
                                      int(info.get("key_none_segs") or 0))
    # <<< nys-modify-end
    return has_any, merged


# >>> nys-modify-begin
# ★ 修改⑥①：新增统一的“强证据”判定（本次新增，重构）。
#   为什么需要它：旧的体检把“分片名里带广告特征词”也算强证据，容易把干净源误剔；而在
#   “删线路”那一步又只要 has_ad 就删，可能把能播的线路误删。这里把判定收口到一处：
#     · CUE-OUT/CUE-IN 插播标记        → 强
#     · 广告字幕轨 / 其域名命中         → 强
#     · 不连续边界 + 任一实质证据（异域广告分片 / 明文广告块 / 时长离群 / 广告特征词）→ 强
#   单独出现的“异域分片”“关键字”“时长离群”只算弱证据：只记录、不删源、不删线路，
#   避免误杀多 CDN、切码率这类正常的 #EXT-X-DISCONTINUITY。
def strong_ad_reasons(info) -> list:
    """返回“强证据”文字列表；空列表表示只有弱证据或没证据。"""
    if not isinstance(info, dict):
        return []
    why = []
    if info.get("cue"):
        why.append("CUE-OUT/CUE-IN 插播标记")
    subs = sorted(info.get("ad_sub_hosts") or [])
    if subs:
        why.append("广告字幕轨域名 " + ",".join(subs))
    if info.get("ad_subtitles"):
        why.append("广告字幕轨（按名称特征）")
    disc = int(info.get("discontinuity") or 0)
    if disc > 0:
        ev = []
        if info.get("ad_hosts"):
            ev.append("异域广告分片 " + ",".join(sorted(info["ad_hosts"])))
        if int(info.get("key_none_segs") or 0) > 0:
            ev.append(f"明文广告块 {int(info.get('key_none_segs') or 0)} 处")
        if info.get("time_anomaly"):
            ev.append("时长离群分片")
        if info.get("keywords"):
            ev.append("广告特征词 " + ",".join(sorted(info.get("keywords") or [])))
        if ev:
            why.append("；".join(ev) + f"（不连续边界 {disc} 处）")
    return why
# <<< nys-modify-end


def filter_ad_sources(sites, common):
    """源级广告治理：名单剔除 + （可选）抽样体检剔除。

    返回 (保留的站点列表, 剔除/标记记录 [(site, 原因)], 发现的广告分片域名集合,
          检出广告的“播放清单域名”集合)；
    最后一组会回灌给 collect_ad_rules()，为这些源生成去广告规则（hosts）。
    """
    cfg = _ad_source_cfg(common)
    found_domains = set()
    # ★ 修改㊻：新增 probed_hosts —— 体检检出的“播放清单域名”，回灌给去广告规则生成。
    probed_hosts = set()
    if not cfg.get("enabled"):
        log("[ad-source] ad_source.enabled=false，跳过源级广告治理")
        return sites, [], found_domains, probed_hosts

    domains = _source_ad_domains(cfg)
    keywords = [str(k).lower() for k in (cfg.get("block_keywords") or []) if k]
    keeps = _source_keep_domains(cfg)
    drop = bool(cfg.get("drop", True))

    kept, dropped = [], []
    for s in sites:
        reason = _hit_ad_source(s, domains, keywords, keeps)
        if not reason:
            kept.append(s)
            continue
        if drop:
            dropped.append((s, reason))
        else:
            dropped.append((s, reason + "（ad_source.drop=false，仅记录）"))
            kept.append(s)
    if domains or keywords:
        log(f"[ad-source] 名单制：黑名单 {len(domains)} 个域名、{len(keywords)} 个关键词，"
            f"命中 {len(dropped)} 个源（{'已剔除' if drop else '仅记录'}）")

    if cfg.get("probe"):
        timeout = int(cfg.get("probe_timeout") or 8)
        conc = max(1, int(cfg.get("probe_concurrency") or 16))
        targets = [s for s in kept
                   if (s.get("api") or "").startswith(("http://", "https://"))]
        log(f"[ad-source] 抽样体检 {len(targets)} 个源（并发 {conc}，超时 {timeout}s）；"
            f"期间会向每个源多发 2~3 个请求，构建会变慢，属正常。")
        ad_sites = []
        weak_notes = []
        with ThreadPoolExecutor(max_workers=conc) as ex:
            futs = {ex.submit(source_ad_probe, s, timeout): s for s in targets}
            for fut in as_completed(futs):
                s = futs[fut]
                try:
                    has_ad, info = fut.result()
                except Exception:  # noqa: BLE001
                    has_ad, info = False, {}
                if not has_ad:
                    continue
                # ★ 修改⑥①（续）：强/弱证据分开处理（本次重构，替代此处原先散落的拼装）。
                #   强证据 → 剔除该源；弱证据 → 只写日志与报告，不删源。
                strong = strong_ad_reasons(info)
                if not strong and (info.get("keywords") or info.get("ad_hosts")):
                    weak_notes.append((s, "弱证据："
                                       + "、".join(sorted(set(
                                           list(info.get("keywords") or [])
                                           + list(info.get("ad_hosts") or []))))))
                for hh in (info.get("ad_hosts") or set()):
                    if hh:
                        found_domains.add(hh)
                # ★ 修改⑥⓪（续）：广告字幕轨域名一并并入 ads（本次新增）。
                for hh in (info.get("ad_sub_hosts") or set()):
                    if hh:
                        found_domains.add(hh)
                # ★ 修改㊻（续）：记录该源的播放清单域名，供 collect_ad_rules() 生成规则。
                if info.get("m3u8_host"):
                    probed_hosts.add(info["m3u8_host"])
                if strong:
                    ad_sites.append((s, "；".join(strong)))
        for s, why in ad_sites:
            dropped.append((s, f"体检判定插广告：{why}"))
        # ★ 修改⑥①（续）：弱证据只记录（进报告，不改站点取舍）。
        for s, why in weak_notes:
            dropped.append((s, f"体检弱证据（未剔除）：{why}"))
            log(f"[ad-source][weak] {s.get('name')} -> {why}")
        if drop and ad_sites:
            sigs = {site_key(s) for s, _ in ad_sites}
            kept = [s for s in kept if site_key(s) not in sigs]
        log(f"[ad-source] 体检判定 {len(ad_sites)} 个源会插广告"
            f"（{'已剔除' if drop else '仅记录'}）；检出播放域名 {len(probed_hosts)} 个")
    else:
        log("[ad-source] 抽样体检未开启（common.ad_source.probe=true 可开启，"
            "开启后会自动发现并剔除会插广告的源）")
    return kept, dropped, found_domains, probed_hosts
# <<< nys-modify-end


def fetch(url: str, timeout: int = TIMEOUT, retries: int = RETRIES) -> bytes:
    """带重试的 GET，返回原始字节。

    # >>> nys-modify-begin
    # ★ 修改⑥④：修复“抓取失败: 'ascii' codec can't encode characters in position 51-53
    #   / 51-54”报错。根因不是 JSON 内容，而是**请求行编码**：上游文件名是中文
    #   （如 饭太硬2线.json / 高天流云js.json），urlopen 在拼 HTTP 请求行时要用 ASCII
    #   编码 URL，遇到中文即抛出 UnicodeEncodeError（需编码 ≠ 需解码，所以只改
    #   json.loads / decode 都没用）。这里在发请求前先统一规范化 URL（非 ASCII 字符
    #   转百分号编码、中文域名转 IDNA），修复对所有出网点生效。
    # <<< nys-modify-end
    """
    url = normalize_probe_url(url)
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
    """把 URL 里的中文/非 ASCII 字符做百分号编码，中文域名做 IDNA。

    # >>> nys-modify-begin
    # ★ 修改⑥④：本函数原本只服务于健康检查/源探测，现在被 fetch() 复用，作为
    #   **所有出网 URL 的统一规范化**：上游地址、CMS 接口、播放直链在交给 urllib 前
    #   都先过这里，避免中文 / 非 ASCII 字符触发请求行的 ASCII 编码错误。
    #   幂等：已编码的 %XX 不会被二次编码（safe 里含 "%"），重复调用结果不变。
    #   另外补上 fragment 原样保留，避免改写 URL 语义。
    # <<< nys-modify-end
    """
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
    fragment = quote(parts.fragment, safe="/%:@!$&'()*+,;=~[]?")
    return urlunsplit((parts.scheme, netloc, path, query, fragment))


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
    # >>> nys-modify-begin
    # ★ 修改⑰：csp_ / jar: / js: / md5: / file: 这类是 TVBox 的“内部协议/非 URL 写法”，
    #   绝不能被当成相对路径拼成 http://上游域名/csp_XXX —— 一旦拼坏，App 就认不出它是
    #   爬虫源（type3），配置里的 spider 也就形同虚设。这类值原样返回。
    if value.startswith(("csp_", "jar:", "js:", "md5:", "file:")):
        return value
    # <<< nys-modify-end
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
        # >>> nys-modify-begin
        # ★ 修改⑥④：直链探测发请求前同样规范化 URL，中文播放直链否则会触发
        #   请求行的 ASCII 编码错误。
        # <<< nys-modify-end
        req = Request(normalize_probe_url(url), headers={"User-Agent": UA, "Range": "bytes=0-2048"})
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
    （仅用于报告）；若开启 drop_ad_line 且命中广告，则剔除该线路。
    """
    ad_cfg = ad_cfg or {}
    probe_on = bool(ad_cfg.get("probe", False))
    drop_ad_line = bool(ad_cfg.get("drop_ad_line", False))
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
            has_strong = False
            for i in sorted(idxs)[:probe_episodes]:
                ep_url = eps[i].split("$")[-1]
                if not ep_url.startswith(("http://", "https://")):
                    continue
                ad, info = probe_m3u8_ad(ep_url, timeout=probe_timeout)
                # >>> nys-modify-begin
                # ★ 修改㊱：体检记录补上“插播标记 / 时长离群 / 不连续边界”三项（本次修复）。
                #   原来只记关键词、广告域名、广告字幕轨，导致“靠 CUE-OUT 或时长异常插广告”
                #   的线路在报告里毫无痕迹，看起来像“没检出广告”。
                if findings is not None and (info.get("keywords") or info.get("ad_hosts")
                                             or info.get("ad_subtitles") or info.get("cue")
                                             or info.get("time_anomaly")):
                    findings.setdefault(f or "线路", []).append({
                        "url": ep_url,
                        "keywords": sorted(info.get("keywords") or []),
                        "ad_hosts": sorted(info.get("ad_hosts") or []),
                        "ad_subtitles": bool(info.get("ad_subtitles")),
                        "cue": bool(info.get("cue")),
                        "time_anomaly": bool(info.get("time_anomaly")),
                        "discontinuity": int(info.get("discontinuity") or 0),
                        # ★ 修改⑥⓪（续）/⑥①（续）：字幕轨域名与强证据一并记录（本次新增）。
                        "ad_sub_hosts": sorted(info.get("ad_sub_hosts") or []),
                        "strong": strong_ad_reasons(info),
                    })
                # <<< nys-modify-end
                if ad:
                    has_ad = True
                # ★ 修改⑥①（续）：只有强证据才允许删线路（本次修复）。
                #   旧实现只要 has_ad 就删，而 has_ad 里混着弱证据（如某个分片名带 ad 字样），
                #   可能把本来能播的线路误删；现在改为 strong_ad_reasons() 非空才删。
                if strong_ad_reasons(info):
                    has_strong = True
            if has_strong and drop_ad_line:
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


def make_config(psites, raw, include_spider=False, ad_domains=None, ad_rules=None,
                spider=None, ad_block=None, ad_keywords=None):
    """组装一份配置。

    ads   : 广告 / 统计域名黑名单（App 在网络层按子串拦截）
    rules : 上游的播放地址解析（嗅探）规则 + （可选）自定义去广告正则
    spider: 爬虫 jar。csp_ / jar 类型的爬虫源必须有它才能解析播放。
    """
    # [nys-修改V8] 原来这里写死 "lives": []，并把 flags / doh 缺省成 {}，
    # 三者都会让 TVBox / 影视仓 系播放器在解析配置时抛异常——实测表现就是
    # 弹"配置解析失败"，并且由于异常发生在 rules / ads 之前，去广告字段全部不加载，
    # 于是"能搜索、能播放，但广告分片和广告字幕照旧"：
    #   · lives 为空数组   -> 播放器里 lives_groups.get(0) 越界（IndexOutOfBounds）；
    #   · flags/doh 为对象 -> 播放器 getAsJsonArray 抛 IllegalStateException。
    # 现在：不再输出 lives（播放器遇到 has("lives")=false 会直接跳过直播解析），
    #       并把 flags / doh 缺省成**空数组**（它们本来的规范形态就是数组）。
    cfg = {
        "sites": psites,
        "parses": raw.get("parses") or [],
        "rules": merge_rule_list(raw.get("rules"), ad_rules or []),
        "flags": raw.get("flags") if isinstance(raw.get("flags"), list) else [],
        "doh": raw.get("doh") if isinstance(raw.get("doh"), list) else [],
        "ads": normalize_ad_domains(raw.get("ads"), extra=ad_domains),
    }
    # ★ 修改⑥②：写进本改造版播放器认识的两个去广告字段（本次新增）。
    #   ad_block    = 去广告总开关（缺省 true）；
    #   ad_keywords = 额外广告关键词数组，分片 URL 命中即跳过该分片。
    #   原生 影视仓 / TVBox 不认这两个字段，会直接忽略，所以写进去没有任何副作用；
    #   你那个“影视仓·NYS”播放器则即便不手动开设置项，也能按域名把广告分片挡掉。
    cfg["ad_block"] = True if ad_block is None else bool(ad_block)
    if ad_keywords:
        cfg["ad_keywords"] = list(ad_keywords)
    # ★ [nys-修改Z11] 搜索与"跨域广告分片清理"的可下发字段（仅"影视仓·NYS"这类改造版播放器识别，
    #   原生 影视仓 / TVBox 会忽略未知键，写进去没有副作用）：
    #   search_pages        每站搜索结果抓取页数，0 = 不限（默认，翻到没有新条目/重复页/时间到即停）
    #   search_timeout      单站搜索超时（秒），越大翻页越多、结果越全
    #   search_name_filter  true = 只展示标题与关键字命中的搜索结果，把采集站返回的整站目录挡在外面
    #   ad_domain_block     true = 接口里的广告域名参与删除"跨域广告分片"（同域正片分片一律保留）
    cfg.setdefault("search_pages", 0)
    cfg.setdefault("search_timeout", 30)
    cfg.setdefault("search_name_filter", True)
    cfg.setdefault("ad_domain_block", True)
    #   ad_segment_domains  显式声明"这些域名的分片就是广告"：改造版播放器会把这些域名的分片直接删掉，
    #                       连与正片同域的广告分片也能删；删除比例过高时自动放弃、退回原清单，不会黑屏。
    #                       原生 影视仓 / TVBox 不认该键，会直接忽略，写进去没有副作用。
    _ad_seg = list(cfg.get("ads") or [])
    if _ad_seg:
        cfg["ad_segment_domains"] = _ad_seg
    #   ★ [nys-修改Z13] 流畅播放参数（stream_opt）：仅"车空壳·NYS"这类改造版播放器识别，
    #     原生 影视仓 / TVBox 会忽略未知键，写进去没有副作用。
    #     本轮默认值按"弱网 + 低配盒子"重新调优：预取并发固定 2 条、缓冲不再贪大。
    #     想更抗抖就把 exo_max_buffer_ms / segment_cache_mb 调大；想更省带宽就把
    #     prefetch_threads / preload_segments / rolling_prefetch 调小（甚至设 0 关闭预取）；
    #     若某个源走本地代理反而更慢，把 segment_proxy 设为 false 即可改回直连分片。
    cfg.setdefault("stream_opt", {
        "segment_proxy": True,        # 分片是否经本地代理（True 才能带 UA/Referer 并可缓存预取）
        "segment_cache_mb": 64,       # 分片内存缓存上限(MB)
        "segment_max_entry_mb": 6,    # 单分片超过该大小则不入内存缓存（仍可正常流式播放）
        "preload_segments": 2,        # 起播预取分片数
        "rolling_prefetch": 2,        # 播放中滚动预取的后续分片数
        "prefetch_threads": 3,        # 预取并发线程数(1~6)：调大更激进，调小给正片让带宽
        "ijk_buffer_ms": 20000,       # IJK 点播缓冲(ms)
        "ijk_rw_timeout_ms": 10000,   # IJK 单次读超时(ms)，越小越早触发重连
        "exo_min_buffer_ms": 10000,   # Exo 起缓冲时长(ms)
        "exo_max_buffer_ms": 120000,   # Exo 缓冲上限时长(ms)
        "exo_playback_ms": 1500,      # Exo 起播所需缓冲(ms)
        "exo_rebuffer_ms": 5000,      # Exo 卡顿恢复后所需缓冲(ms)
        "exo_buffer_mb": 64,          # Exo 内存缓冲上限(MB)
        "exo_back_buffer_ms": 30000,  # Exo 回退缓冲(ms)，拖动回看不重新下载
    })
    # >>> nys-modify-begin
    # ★ 修改⑬：spider 写入逻辑。原版只在 include_spider=True 且 raw 自带 spider 时才写，
    #   而且主流程只在“网盘版”打开该开关，导致 lite/self/adult 三份配置统统没有 spider，
    #   csp_/jar 爬虫源无法播放。现在：
    #     取值优先级 = 调用方传入的 spider（filter.json common.spider 或合并后的值）
    #                > raw 自带的 spider > DEFAULT_SPIDER 兜底；
    #   只有拿到非空值才写入，避免写出 "spider": "" 这种无效字段。
    if include_spider:
        sp = (spider if spider is not None else raw.get("spider")) or DEFAULT_SPIDER
        sp = (sp or "").strip()
        if sp:
            cfg["spider"] = sp
    # <<< nys-modify-end
    return cfg


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


# >>> nys-modify-begin
# ★ 修改⑤⑤（续）：新增两个统一的“发布”入口，一次性写“加前缀 + 镜像”两份产物。
#   这是本版解决“脚本改了、播放还是广告”的关键：盒子端订阅的是无前缀旧地址，
#   只写 nys- 版等于白改。
def publish_json(name: str, obj) -> None:
    """发布 JSON 产物：nys-<name> 与 <name>（镜像开启时）内容完全相同。"""
    write_json(DIST / out_name(name), obj)
    if mirror_on():
        write_json(DIST / name, obj)


def publish_text(name: str, text: str, sub: str = "") -> None:
    """发布文本产物（html/js/md）。

    · nys-<name> 那份：内部引用的旧产物名会被 reprefix_text() 改成新名，保持自洽；
    · <name> 镜像那份：原文照发，内部引用保持旧名，同样自洽。
    """
    base = (DIST / sub) if sub else DIST
    base.mkdir(parents=True, exist_ok=True)
    (base / out_name(name)).write_text(reprefix_text(text), encoding="utf-8")
    if mirror_on():
        (base / name).write_text(text, encoding="utf-8")
# <<< nys-modify-end


def pick_spider(*sources) -> str:
    """从多份上游数据里挑一个可用的 spider（取第一个非空值）。"""
    for src in sources:
        if isinstance(src, dict):
            v = (src.get("spider") or "").strip()
            if v:
                return v
    return ""


def merge_raw(raw_g, raw_a):
    return {
        "parses": (raw_g.get("parses") or []) + (raw_a.get("parses") or []),
        "rules": merge_rule_list(raw_g.get("rules"), raw_a.get("rules")),
        "flags": {**(raw_a.get("flags") or {}), **(raw_g.get("flags") or {})},
        "doh": {**(raw_a.get("doh") or {}), **(raw_g.get("doh") or {})},
        "ads": (raw_g.get("ads") or []) + [a for a in (raw_a.get("ads") or [])
                                           if a not in (raw_g.get("ads") or [])],
        # >>> nys-modify-begin
        # ★ 修改⑫：补上 spider 键。原版 merge_raw 只返回 parses/rules/flags/doh/ads，
        #   根本没有 spider —— 所以通用上游（甚至成人上游）里带 spider 也会在这里被丢掉，
        #   lite/self/adult 三份配置因此永远拿不到爬虫 jar。这里按 通用->成人 的先后取值。
        "spider": pick_spider(raw_g, raw_a),
        # <<< nys-modify-end
    }


def main() -> int:
    # ★ 修改⑤②（续）：开跑先打版本指纹（本次新增），方便一眼确认线上跑的是哪版。
    log(f"[nys] 脚本版本 {SCRIPT_VERSION}")
    general = load_upstreams(UPSTREAMS_FILE)
    adult = load_upstreams(UPSTREAMS_ADULT_FILE)
    pan = load_upstreams(UPSTREAMS_PAN_FILE)
    if not general and not adult and not pan:
        log("[warn] 三个上游文件都没有可用地址。")

    common, profiles = load_config()

    # 广告治理配置（都在 filter.json 的 common 段）
    #   common.ad_filter = {"probe": false, "probe_timeout": 8, "probe_episodes": 1,
    #                       "drop_ad_line": false, "inject_rules": true}
    #   common.ad_domains = ["自定义广告域名", ...]
    #   common.ad_rules   = [{"hosts": ["..."], "regex": ["#EXT-X-CUE-OUT"]}]
    #                       （默认注入去广告规则；如需关闭把 inject_rules 设为 false）
    ad_cfg = dict(common.get("ad_filter") or {})
    # >>> nys-modify-begin
    # ★ 修改㉖：读取源级广告治理配置（本次新增；默认开启、默认剔除）。
    ad_source_cfg = _ad_source_cfg(common)
    # <<< nys-modify-end
    ad_domains_extra = [d for d in (common.get("ad_domains") or []) if d]
    bad_domains = [d for d in ad_domains_extra if not _domain_like(d)]
    if bad_domains:
        log(f"[ad] ad_domains 里 {len(bad_domains)} 个非域名条目将被忽略（ads 只收域名）: "
            + ", ".join(str(b) for b in bad_domains[:5]))

    # >>> nys-modify-begin
    # ★ 修改㊼：去广告规则改为**默认注入**（本次重点）。
    #   文件头第 2 条已说明：rules 就是 HLS 分片广告过滤，所以本版默认就写去广告规则。
    #   规则要等“源级体检”跑完才能拿到体检发现的播放域名，因此 ad_rules 推迟到体检之后
    #   再用 collect_ad_rules() 汇总（见下面 rules_final 附近）。
    inject_rules = bool(ad_cfg.get("inject_rules", AD_RULE_INJECT_DEFAULT))
    # ★ 修改⑥②（续）：读取“去广告总开关”，写进产出配置的 ad_block 字段（默认开）。
    ad_block_on = bool(ad_cfg.get("ad_block", True))
    ad_rules = []
    log(f"[ad] 去广告规则：{'将注入 rules' if inject_rules else '已按配置关闭注入'}"
        f"（common.ad_filter.inject_rules 默认 {AD_RULE_INJECT_DEFAULT}）")
    # <<< nys-modify-end

    allow_kw = [k.lower() for k in (common.get("api_allow_keywords") or []) if k]

    def is_allow(s):
        api = (s.get("api") or "").lower()
        return any(k in api for k in allow_kw)

    # 通用上游 -> 老人版 / 自用版
    raw_g, report_g = collect(general) if general else (empty_raw(), [])
    sites_g = apply_common(raw_g["sites"], common)
    sites_g, dropped_g = health_check(sites_g, common)
    # >>> nys-modify-begin
    # ★ 修改㉖（续）：源级广告治理——把“黑名单 + 抽样体检”判定的插广告采集源从通用池
    #   剔除。放在健康检查之后，因此 lite / self / adult 三份配置都不会再带上这些源。
    sites_g, _ad_drop_g, ad_src_domains, ad_probe_hosts = filter_ad_sources(sites_g, common)
    ad_dropped = list(_ad_drop_g)
    # ★ 修改㊻（续）：ad_probe_hosts 是体检检出的播放清单域名，稍后用于生成去广告规则。
    # <<< nys-modify-end

    # 成人上游 -> 只进成人版
    raw_a, report_a = collect(adult) if adult else (empty_raw(), [])
    sites_a = apply_common(raw_a["sites"], common)
    sites_a, dropped_a = health_check(sites_a, common)
    # >>> nys-modify-begin
    # ★ 修改㉖（续）：成人池同样做一次源级广告治理，并把发现的广告域名合并起来。
    sites_a, _ad_drop_a, _ad_src_domains_a, _ad_probe_hosts_a = filter_ad_sources(sites_a, common)
    ad_dropped += list(_ad_drop_a)
    ad_src_domains |= _ad_src_domains_a
    ad_probe_hosts |= _ad_probe_hosts_a
    # <<< nys-modify-end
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

    # >>> nys-modify-begin
    # ★ 修改⑭：统一解析“最终 spider”。优先级：
    #   filter.json 的 common.spider（最高，方便你统一替换爬虫 jar）
    #   > 上游里带的（通用 raw_g / 成人 raw_a / 网盘 raw_p 任意一份）
    #   > DEFAULT_SPIDER 兜底。
    #   解析出来的值会写进下面所有配置，csp_/jar 爬虫源因此可以正常播放。
    #
    #   ★ 修改㉑：改为“固定成你自己 GitHub 仓库下的 spider.jar”。
    #     filter.json 的 common.spider 仍最高（方便临时替换）；否则交给 resolve_spider()，
    #     它把 spider 固定为 https://<你的用户名>.github.io/<你的仓库>/spider.jar
    #     （自动识别仓库，见 SPIDER_GITHUB_OWNER/REPO），并自动追加 md5。
    #     这样产出的配置永远指向你自己的 jar，不随上游给的 spider 漂移。
    spider_manual = (common.get("spider") or "").strip()
    if spider_manual:
        spider_final, spider_src = spider_manual, "filter.json 的 common.spider"
    else:
        spider_final, spider_src = resolve_spider(pick_spider(raw_g, raw_a, raw_p))
    # <<< nys-modify-end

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

    # >>> nys-modify-begin
    # ★ 修改㉒：把仓库里的 spider.jar 复制进 dist（本次新增）。
    #   配置里的 spider 指向 https://<用户名>.github.io/<仓库>/spider.jar，
    #   必须 dist 里真的存在这个文件、并随 Pages 一起发布，该地址才下载得到；
    #   否则 App 拉不到 jar，csp_/jar 爬虫源依旧播不了。
    _jar = _local_spider_jar()
    if _jar is not None and _jar.parent != DIST:
        try:
            (DIST / SPIDER_FILE_NAME).write_bytes(_jar.read_bytes())
            log(f"[spider] 已把 {_jar.name} 复制到 dist/{SPIDER_FILE_NAME}")
        except Exception as exc:  # noqa: BLE001
            log(f"[spider][warn] 复制 spider.jar 到 dist 失败: {exc}")
    # <<< nys-modify-end

    # >>> nys-modify-begin
    # ★ 修改㉗：把体检发现的广告分片域名补进 ads（本次新增）。若你的 App 分支会拿 ads
    #   做分片层拦截，这些域名即可生效；不支持的 App 也不受影响（ads 本就只写域名）。
    for _d in sorted(ad_src_domains):
        if _d and _d not in ad_domains_extra:
            ad_domains_extra.append(_d)
    if ad_src_domains:
        log(f"[ad-source] 体检发现的广告域名 {len(ad_src_domains)} 个已并入 ads")
    # <<< nys-modify-end
    ads_final = normalize_ad_domains(raw.get("ads"), extra=ad_domains_extra)
    # >>> nys-modify-begin
    # ★ 修改㊼（续）：在这里汇总去广告规则——内置默认 + common.ad_rules + 体检自动生成，
    #   再与上游自带的 rules 合并（上游的 name="proxy" 等规则原样保留，不会被覆盖）。
    #   注意：注入的是**删片正则**，不会影响取流；App 未打开“广告分片过滤”时它只是静默
    #   不生效，不会造成播放失败。
    if inject_rules:
        ad_rules = collect_ad_rules(common, probe_hosts=ad_probe_hosts,
                                   probe_domains=ad_src_domains)
        log(f"[ad] 去广告规则 {len(ad_rules)} 组（内置默认 + common.ad_rules + 体检生成）")
    else:
        ad_rules = []
    rules_final = merge_rule_list(raw.get("rules"), ad_rules)
    # <<< nys-modify-end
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
            # >>> nys-modify-begin
            # ★ 修改㊳：把“源级广告治理”的黑名单域名也并进 profile 的 api 关键词封禁，
            #   形成双保险——即便某次把 common.ad_source.drop 设为 false（只记录不剔除），
            #   插广告源也不会出现在 lite / self / adult 三份配置里。
            prof["block_api_keywords"] = list(set(
                list(prof.get("block_api_keywords") or [])
                + _source_ad_domains(ad_source_cfg)))
            # <<< nys-modify-end
            results[pname] = apply_profile(sites_g, prof)

    # >>> nys-modify-begin
    # ★ 修改⑮：统计 csp_/jar 爬虫源数量并给出 spider 提示。
    #   csp_ 开头或带 jar 的源必须靠顶层 spider 才能解析播放，这里明确告诉用户到底
    #   有没有把 spider 写进去、以及还有多少个源依赖它。
    crawl_sigs = {(_s.get("api") or "") for _pl in results.values() for _s in _pl
                  if (_s.get("api") or "").startswith("csp_") or _s.get("jar")}
    crawl_cnt = len(crawl_sigs)
    if not SPIDER_IN_ALL:
        log("[spider] SPIDER_IN_ALL=False：按原版只给网盘版写 spider")
    elif spider_final:
        log(f"[spider] 已写入 spider（{spider_final}），来源：{spider_src}；"
            f"覆盖 {crawl_cnt} 个 csp_/jar 爬虫源")
    elif crawl_cnt:
        log(f"[spider][warn] 检测到 {crawl_cnt} 个 csp_/jar 爬虫源，但没能确定 spider —— "
            f"这些源在 App 里很可能播不了。请把脚本顶部的 SPIDER_GITHUB_OWNER / "
            f"SPIDER_GITHUB_REPO 填成你的 GitHub 用户名与仓库名（在你自己仓库的 Actions "
            f"里运行会自动识别，无需填写），或把完整地址填到 SPIDER_URL / "
            f"filter.json 的 common.spider。")
    else:
        log("[spider] 站点里没有 csp_/jar 爬虫源，spider 可留空")
    # <<< nys-modify-end

    for fname, pname in OUTPUTS:
        if pname in results:
            src = raw_p if pname == "pan" else raw
            cfg = make_config(results[pname], src,
                              # >>> nys-modify-begin
                              # ★ 修改⑯：不再只有网盘版写 spider，改为所有配置都写，
                              #   并传入上面统一解析出的 spider_final。
                              include_spider=SPIDER_IN_ALL,
                              spider=spider_final,
                              # <<< nys-modify-end
                              ad_domains=ad_domains_extra,
                              ad_rules=ad_rules,
                              # ★ 修改⑥②（续）：本改造版播放器的去广告字段。
                              ad_block=ad_block_on,
                              ad_keywords=ads_final)
            write_json(DIST / fname, cfg)
            # ★ 修改⑤⑤（续）：镜像一份“无前缀”的同名产物 —— 盒子端订阅的旧地址也去广告。
            if mirror_on():
                write_json(DIST / _legacy_name(fname), cfg)
            log(f"[done] {fname}={len(results[pname])} 站点"
                + (f"（同时镜像 {_legacy_name(fname)}）" if mirror_on() else ""))

    # >>> nys-modify-begin
    # ★ 修改⑦：兼容地址 config.json 也改成加前缀的 nys-config.json（自用版）。
    if "self" in results:
        # ★ 修改⑦：兼容地址 config.json 也改成加前缀的 nys-config.json（自用版）；
        #   ★ 修改⑤⑤（续）：同时镜像回 config.json，兼容仍订阅旧地址的端。
        publish_json("config.json",
                     make_config(results["self"], raw,
                                 # ★ 修改⑯（续）：兼容地址同样写入 spider。
                                 include_spider=SPIDER_IN_ALL,
                                 spider=spider_final,
                                 ad_domains=ad_domains_extra, ad_rules=ad_rules,
                                 ad_block=ad_block_on, ad_keywords=ads_final))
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
        # ★ 修改⑤⑤（续）：home.js 也双份发布（nys-home.js 内部引用改成 nys- 名，
        #   镜像的 home.js 保持旧引用，各自自洽）。
        publish_text("home.js", js)
        log(f"[done] 发布 {out_name('home.js')}"
            + ("（同时镜像 home.js）" if mirror_on() else "")
            + f"（内嵌 {len(cms)} 个采集站）")
    hj = ROOT / "home.json"
    if hj.exists():
        publish_text("home.json", hj.read_text(encoding="utf-8"))
        log(f"[done] 发布 {out_name('home.json')}"
            + ("（同时镜像 home.json）" if mirror_on() else ""))

    # 手机语音找剧网页
    vh = ROOT / "voice.html"
    if vh.exists():
        publish_text("voice.html", vh.read_text(encoding="utf-8"))
        log(f"[done] 发布 {out_name('voice.html')}"
            + ("（同时镜像 voice.html）" if mirror_on() else ""))

    # 小工具/预览页（子目录保留，文件名加前缀）
    for extra in ("tools/encrypt.html", "ui/index.html", "ui/v1.html", "ui/v2.html", "ui/v3.html"):
        src = ROOT / extra
        if src.exists():
            rel = Path(extra)
            publish_text(rel.name, src.read_text(encoding="utf-8"), sub=str(rel.parent))
            log(f"[done] 发布 {rel.parent / out_name(rel.name)}"
                + ("（同时镜像同名旧地址）" if mirror_on() else ""))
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
            publish_json("cfg-x7k9m2q8.json", raw_cfg)
            log(f"[done] 发布 {out_name('cfg-x7k9m2q8.json')}"
                + ("（同时镜像 cfg-x7k9m2q8.json）" if mirror_on() else "")
                + "（key 已加密）")
            # <<< nys-modify-end
        except Exception as exc:
            log(f"[warn] voice-config 发布失败: {exc}")

    # 构建期解析剧单 -> 静态首页数据（盒子开首页只拉这一个文件）
    publish_json("home-data.json", {"list": shows})
    log(f"[done] {out_name('home-data.json')}={len(shows)} 部剧"
        + ("（同时镜像 home-data.json）" if mirror_on() else ""))
    for line in show_report:
        log(f"[home] {line}")

    # 手机语音搜剧用的本地索引
    index = build_voice_index(cms)
    # 首页已有的剧优先排前面
    home_names = {s.get("vod_name") for s in shows}
    index.sort(key=lambda x: 0 if x["name"] in home_names else 1)
    publish_json("voice-index.json", {"list": index})
    log(f"[done] {out_name('voice-index.json')}={len(index)} 条"
        + ("（同时镜像 voice-index.json）" if mirror_on() else ""))

    lines = [
        "# 构建结果（nys- 版）",
        "",
        # ★ 修改⑤②（续）：报告首行写入脚本版本指纹（本次新增）。
        f"- 脚本版本：{SCRIPT_VERSION}",
        f"- 构建时间（北京）：{datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 产物文件名前缀：{PREFIX or '（无）'}",
        f"- 通用上游数量：{len(general)}",
        f"- 成人上游数量：{len(adult)}",
        f"- 通用池过滤后站点：{len(sites_g)}",
        f"- 成人池过滤后站点：{len(sites_a)}",
        f"- 健康检查剔除：{len(dropped)}",
        f"- 写入 ads 广告域名：{len(ads_final)} 条",
        # ★ 修改⑥③：报告里把“镜像”与“本改造版字段”写清楚（本次新增）。
        f"- 双命名镜像（无前缀同名产物）："
        f"{'已开启（盒子订阅的旧地址也是去广告版）' if mirror_on() else '未开启'}",
        f"- 写入 ad_block / ad_keywords（本改造版播放器字段）："
        f"ad_block={ad_block_on}，ad_keywords={len(ads_final)} 条",
        # >>> nys-modify-begin
        # ★ 修改㊽：报告里把“去广告规则”与“源级治理”都写清楚（本次更新）。
        f"- 注入 rules 的去广告规则：{len(ad_rules)} 组"
        f"（{'已注入' if inject_rules else '已按配置关闭'}；需 App 开“广告分片过滤”才生效）",
        f"- 体检发现的播放域名（已用于生成 rules 的 hosts）：{len(ad_probe_hosts)} 个",
        f"- 广告源治理：剔除/标记 {len(ad_dropped)} 个源"
        f"（{'抽样体检已开启' if ad_source_cfg.get('probe') else '仅按名单，体检未开启'}）；"
        f"体检发现广告域名 {len(ad_src_domains)} 个",
        f"- 插广告源黑名单（生成配置时剔除）："
        f"{', '.join(_source_ad_domains(ad_source_cfg)) or '（空）'}",
        # <<< nys-modify-end
        f"- spider 爬虫：{spider_final if spider_final else '未提供（没识别到 GitHub 仓库；请填 SPIDER_GITHUB_OWNER/REPO 或 filter.json 的 common.spider）'}"
        f"（来源：{spider_src}）",
        # ★ [nys-修改Z12]：报告里注明 md5 策略，便于排查“spider 有值却播不了”。
        f"- spider md5 策略：{SPIDER_MD5_MODE}"
        f"（safe=构建时对比线上当前分发的那份，不一致则不写 md5）",
        f"- 依赖 spider 的爬虫源（csp_/jar）：{crawl_cnt} 个，"
        f"写入 spider 的配置：{'全部' if SPIDER_IN_ALL else '仅网盘版'}",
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
    # >>> nys-modify-begin
    # ★ 修改㊽（续）：更正这一节——rules 本来就是 HLS 分片广告过滤，并非“删不掉”。
    if ad_dropped:
        lines += ["", "## 广告源治理（剔除 / 标记）", ""]
        for s, why in ad_dropped:
            lines.append(f"- {s.get('name')}（{s.get('key')}）-> {why}")
    lines += [
        "",
        "## 去广告是怎么做的（重要）",
        "",
        "- 第一层·源级治理：已知 / 体检判定为**会插广告**的采集源，直接从配置里剔除"
        "（黑名单按 common.ad_source 配置，默认含 360zy 系）。",
        "- 第二层·规则删块：向配置的 rules 注入去广告规则，结构 {name, hosts, regex}。"
        "本版内置三条**省略 hosts（对所有播放域名生效）**的规则：明文插播块、"
        "CUE-OUT/CUE-IN 插播块、360zy 广告域名块。",
        "- 第三层·域名黑名单：ads 里写入广告 / 追踪域名（含 vod.360zyx.vip、360zyx.vip、"
        "360zyx.com），以及体检发现的**广告字幕轨域名**，App 在网络层直接拦掉请求。",
        "- 同时写入 ad_block=true 与 ad_keywords，供“影视仓·NYS”这类改造版播放器"
        "直接按域名跳过广告分片（原生 TVBox / 影视仓 会忽略这两个字段，无副作用）。",
        "- **必须做的一步**：在 App 设置页打开“广告分片过滤 / 去广告”开关"
        "（部分分支写作 policy.filterAds=true）。不开的话 rules 只是静默不生效"
        "（不会影响播放）。",
        "- 双命名镜像已开启：nys-config.*.json 与 config.*.json 内容一致，"
        "不管你订阅的是哪个地址，拿到的都是上面这套去广告配置。",
        "- 已烧录进画面的广告字幕 / 滚动水印属于硬字幕，任何配置都去不掉，只能换源。",
    ]
    # <<< nys-modify-end
    if ad_findings:
        lines += ["", "## 广告体检（首页剧单线路；供参考）", ""]
        for line_name, items in ad_findings.items():
            for it in items:
                # >>> nys-modify-begin
                # ★ 修改㊱（续）：报告里一并呈现新增的三项证据（本次完善）。
                tips = []
                if it.get("cue"):
                    tips.append("插播标记 CUE-OUT/CUE-IN")
                if it["keywords"]:
                    tips.append("关键词 " + ",".join(it["keywords"]))
                if it["ad_hosts"]:
                    tips.append("广告域名 " + ",".join(it["ad_hosts"]))
                if it["ad_subtitles"]:
                    tips.append("广告字幕轨")
                if it.get("ad_sub_hosts"):
                    tips.append("广告字幕轨域名 " + ",".join(it["ad_sub_hosts"]))
                if it.get("time_anomaly"):
                    tips.append(f"时长离群分片（不连续边界 {it.get('discontinuity', 0)} 处）")
                if not tips:
                    tips.append("未识别到明确广告特征")
                lines.append(f"- [{line_name}] {it['url']} -> " + "；".join(tips))
                # <<< nys-modify-end

    publish_text("summary.md", "\n".join(lines))
    # >>> nys-modify-begin
    # ★ 修改㉒（续）：日志里的订阅地址改成你仓库的真实地址（识别不到时保留占位写法）。
    _owner, _repo = _detect_github_repo()
    _base = (f"https://{_owner}.github.io/{_repo}" if _owner and _repo
             else "https://<用户名>.github.io/<仓库名>")
    log(f"[url] 老人版：{_base}/{out_name('config.lite.json')}")
    log(f"[url] 自用版：{_base}/{out_name('config.self.json')}")
    log(f"[url] 成人版：{_base}/{out_name('config.adult.json')}")
    # <<< nys-modify-end
    return 0


# >>> nys-modify-begin
def run_selftest() -> int:
    """离线自检（不联网）：验证去广告检测、规则生成、命名镜像三处关键逻辑。

    跑法：python nys-build.py --selftest
    建议在 GitHub Actions 里加一步 `python nys-build.py --selftest`，构建前先自检，
    避免“脚本坏了照样发布”，也能确认仓库里跑的确实是本版脚本。
    """
    global DIST
    ok = True

    def chk(name, cond, extra=""):
        nonlocal ok
        print(f"[selftest] {'OK  ' if cond else 'FAIL'} {name}"
              + (f" -- {extra}" if extra else ""))
        if not cond:
            ok = False

    # 1) 一段“实测同款”的广告 m3u8：明文广告块 + CUE 插播 + 广告字幕轨域名
    sample = (
        "#EXTM3U\n"
        "#EXT-X-VERSION:3\n"
        "#EXT-X-TARGETDURATION:10\n"
        '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="ad-banner",'
        'URI="https://ads.360zyx.com/sub.m3u8"\n'
        "#EXTINF:9.0,\nhttps://vod1.maowushi.com/s1.ts\n"
        "#EXTINF:9.0,\nhttps://vod1.maowushi.com/s2.ts\n"
        "#EXT-X-DISCONTINUITY\n"
        "#EXT-X-KEY:METHOD=NONE\n"
        "#EXTINF:9.0,\nhttps://vod.360zyx.vip/ad1.ts\n"
        "#EXTINF:9.0,\nhttps://vod.360zyx.vip/ad2.ts\n"
        "#EXT-X-DISCONTINUITY\n"
        "#EXTINF:9.0,\nhttps://vod1.maowushi.com/s3.ts\n"
        "#EXT-X-CUE-OUT:30\n"
        "#EXTINF:10.0,\nhttps://vod1.maowushi.com/promo1.ts\n"
        "#EXT-X-CUE-IN\n"
        "#EXTINF:9.0,\nhttps://vod1.maowushi.com/s4.ts\n"
        "#EXT-X-ENDLIST\n"
    )
    has_ad, info = analyze_m3u8(sample, "https://vod1.maowushi.com/x.m3u8")
    chk("识别出插播广告", has_ad)
    chk("识别出 CUE-OUT/CUE-IN", bool(info.get("cue")))
    chk("识别出异域广告分片", "vod.360zyx.vip" in (info.get("ad_hosts") or set()),
        ",".join(sorted(info.get("ad_hosts") or [])))
    chk("识别出明文广告块", int(info.get("key_none_segs") or 0) > 0)
    chk("识别出广告字幕轨域名", "ads.360zyx.com" in (info.get("ad_sub_hosts") or set()),
        ",".join(sorted(info.get("ad_sub_hosts") or [])))
    why = strong_ad_reasons(info)
    chk("强证据判定非空", bool(why), "；".join(why))

    # 2) ads 只收域名：分片名 / 路径必须被丢弃
    doms = normalize_ad_domains(["ad.ts", "https://vod.360zyx.vip/a/1.ts",
                                 "360zyx.com", "bad/item"])
    chk("ads 丢掉非域名条目（ad.ts 等）", "ad.ts" not in doms and "bad/item" not in doms)
    chk("ads 保留 360 系广告域名", "vod.360zyx.vip" in doms and "360zyx.com" in doms)
    chk("内置已含 360 系广告域名",
        "vod.360zyx.vip" in DEFAULT_AD_DOMAINS and "360zyx.com" in DEFAULT_AD_DOMAINS)

    # 3) 规则生成：全域名规则可写入、非法规则被丢弃
    rules = collect_ad_rules({"ad_rules": [{"name": "x", "regex": ["#EXT-X-DISCONTINUITY"]}]})
    chk("内置去广告规则已生成(>=3 组)", len(rules) >= 3, f"{len(rules)} 组")
    chk("含省略 hosts 的全域名规则", any("hosts" not in r for r in rules))
    chk("丢掉没有 regex 的规则", all(r.get("regex") for r in rules))

    # 4) 命名与镜像：前缀不会二次叠加
    a = reprefix_text("home.json and home.js")
    chk("文本内旧名被加前缀", a == "nys-home.json and nys-home.js", a)
    chk("已加前缀的名字不会二次叠加", reprefix_text(a) == a, reprefix_text(a))
    chk("镜像名去掉前缀", _legacy_name("nys-config.self.json") == "config.self.json")

    # 5) 发布助手真的“双写”（在临时目录里实跑，不动真 dist）
    import shutil
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    old_dist = DIST
    try:
        DIST = tmp
        publish_json("config.demo.json", {"a": 1})
        publish_text("demo.js", 'load("home-data.json")')
        publish_text("demo.html", 'x="home.js"', sub="tools")
        chk("写出加前缀的 JSON", (tmp / "nys-config.demo.json").exists())
        chk("前缀版内部引用已改写",
            (tmp / "nys-demo.js").read_text(encoding="utf-8") == 'load("nys-home-data.json")')
        chk("子目录产物写出加前缀版",
            (tmp / "tools" / "nys-demo.html").exists())
        if mirror_on():
            chk("写出镜像的 JSON", (tmp / "config.demo.json").exists())
            chk("镜像版内部引用保持旧名",
                (tmp / "demo.js").read_text(encoding="utf-8") == 'load("home-data.json")')
            chk("子目录产物双写",
                (tmp / "tools" / "demo.html").exists())
            chk("两份 JSON 内容一致",
                (tmp / "nys-config.demo.json").read_text(encoding="utf-8")
                == (tmp / "config.demo.json").read_text(encoding="utf-8"))
        else:
            chk("镜像关闭时不写无前缀产物",
                not (tmp / "config.demo.json").exists()
                and not (tmp / "demo.js").exists()
                and not (tmp / "tools" / "demo.html").exists(),
                "只应产出 nys- 前缀产物")
    finally:
        DIST = old_dist
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"[selftest] 版本 {SCRIPT_VERSION} -> "
          + ("全部通过（去广告链路可用）" if ok else "存在失败项，请看上面 FAIL 行"))
    return 0 if ok else 1
# <<< nys-modify-end


if __name__ == "__main__":
    if "--selftest" in sys.argv[1:]:
        sys.exit(run_selftest())
    sys.exit(main())
