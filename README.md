# TVBox 配置聚合（GitHub Pages 版）

给家里电视用的 TVBox/FongMiTV 配置：自动抓取多个上游源 → 过滤 → 健康检查 → 生成**多个版本** → 发布到 GitHub Pages。
一个仓库、一套更新逻辑，产出三份配置，各自独立 URL。

| 版本 | 文件 | 用途 |
|---|---|---|
| 老人版 | `config.lite.json` | 少量稳定源（12 个），纯点播，桌面越简单越好 |
| 自用版 | `config.self.json` | 电影 / 电视剧 / 动漫，不含成人 |
| 成人版 | `config.adult.json` | 只保留成人源 |

- 零依赖：只需 Python 3.8+，不需要装任何包。
- 不需要服务器：GitHub Pages 只做静态托管，视频源由盒子端 App 直连。
- 自动更新：GitHub Actions 每天定时重建并发布，三份配置一起更新。

---

## 一、仓库准备

1. GitHub 新建仓库，例如 `tvbox-config`，把本目录全部推上去。
2. 仓库 `Settings → Pages`：
   - **Build and deployment → Source** 选 **GitHub Actions**（不是 branch）。
3. 等第一次 Actions 跑完，得到地址：
   `https://<你的用户名>.github.io/tvbox-config/`

---

## 二、上游源

分两个文件：

**`upstreams.txt`（通用，给老人版/自用版）** 已预填 3 个「每日自动更新」的聚合仓库：

```
https://raw.githubusercontent.com/qiuzhu682003/tvbox/main/tvbox.json
https://raw.githubusercontent.com/Inliang/tvbox/main/zijian.json
https://raw.githubusercontent.com/jovian-zhibai/tvbox-sync-config/main/output/单仓聚合.json
```

**`upstreams-adult.txt`（成人，只给成人版）**：

```
https://raw.githubusercontent.com/fangkuia/XPTV/main/CMS/AV.json
https://raw.githubusercontent.com/zyscdx/tvbox/main/10.txt
```

- 通用上游建议放 **2~5 个**；公开配置可在 GitHub 搜 `tvbox 配置` / `catvod json`。
- 成人上游单独放，**不会污染老人版/自用版**（脚本会自动把这些域名从 lite/self 里封掉）。
- 优先选托管在 GitHub（`raw.githubusercontent.com`）的，比个人域名稳定。
- 也可以把常用源直接写进 `local_sources.json`，聚合时**优先级最高、排最前**。
- 注意：上游地址只要能从 GitHub Actions 访问即可（构建在云端跑），不要求盒子能直连。

---

## 三、本地测试

```bash
python build.py
```

产物在 `dist/`：

| 文件 | 用途 |
|---|---|
| `config.lite.json` | 老人版 |
| `config.self.json` | 自用版 |
| `config.adult.json` | 成人版 |
| `config.json` | 兼容旧地址，等于自用版 |
| `summary.md` | 构建报告（各版本站点数、上游成败、剔除列表） |

---

## 四、各版本用法

1. 盒子装 **FongMiTV（TV 版）**，别装成手机版。
2. 首次打开填对应版本的地址：
   - 老人：`https://<用户名>.github.io/tvbox-config/config.lite.json`
   - 自用：`https://<用户名>.github.io/tvbox-config/config.self.json`
   - 成人：`https://<用户名>.github.io/tvbox-config/config.adult.json`
3. 进设置：**记住播放进度**、**开机自启**、默认清晰度（高清/自动）。
4. 搜到常看的剧，**加进收藏**。
5. 桌面首屏只留 FongMiTV 一个大图标。

> 三份配置都是**纯点播，不含直播源**。

---

## 五、`filter.json` 结构

分两层：`common`（所有版本共用）和 `profiles`（每个版本一套）。

```json
{
  "common": {
    "api_require_regex": "^https?://",
    "api_block_prefixes": ["csp_"],
    "api_block_keywords": ["raw.githubusercontent.com", ".jar", ".js"],
    "shared_adult_domains": ["hhzyapi.com"],
    "adult_domain_keywords": ["av", "成人", "美少女", "香奶儿", "黑料", "jkun", "老色逼", "色逼", "越南", "狐妖", "白嫖", "麻豆", "无码", "番号", "三级", "伦理", "女优"],
    "health_check": {
      "enabled": true,
      "timeout": 10,
      "concurrency": 24,
      "retries": 1,
      "whitelist": []
    }
  },
  "profiles": {
    "lite": {
      "block_keywords": ["..."],   // 丢弃名称含这些词的源
      "prefer_keywords": [],       // 名称含这些词的排前面
      "max_sites": 0,              // 0 = 不限
      "site_limit": 12             // 该版本最多保留多少个站
    },
    "self": {
      "block_keywords": ["..."],
      "site_limit": 0
    },
    "adult": {
      "only_keywords": ["..."],    // 只保留名称含这些词的源
      "block_keywords": [],
      "site_limit": 0
    }
  }
}
```

要点：

- **通用过滤**（`common`）：只留 http/https 直连采集源，丢弃 `csp_`/GitHub raw 的 jar/js 源。
- **shared_adult_domains**：成人上游里、但同时提供正常源的域名（如 `hhzyapi.com` 火狐），
  这些域名**不封**，避免误伤老人版；其余成人域名会自动从 lite/self 里封掉。
- **adult_domain_keywords**：除了成人上游，通用池里名字命中这些词的源也被认为是成人，
  它们的域名同样会被从 lite/self 里封掉（如 `成人24/26`、`jkun`、`老色逼` 等）。
- **block_keywords**：名称含这些词的源直接丢弃（如 游戏 / 网盘 / 成人）。
- **only_keywords**：只保留名称含这些词的源（成人版用它做白名单）。
- **site_limit**：该版本最多保留多少个站；`lite` 设 12，其余设 0（不限）。

---

## 六、自动更新与健康检查

`.github/workflows/build.yml` 每天北京时间 **03:17** 自动重建并发布。
每次重建都会：拉取上游 → 通用过滤 → **健康检查剔除失效源** → 按 profile 生成三份配置 → 发布。

健康检查规则：

- 并发探测每个源的 `api`，**连接失败/超时/HTTP 4xx-5xx 就剔除**；
- `403/429`（反爬）视为存活，不误杀；
- 探测在 GitHub 云端进行，**个别国内源可能因跨境网络被误判**，
  把对应源名/关键词加进 `common.health_check.whitelist` 即可保留；
- 被剔除的源会列在 `summary.md` 的「健康检查剔除」里。

---

## 七、迁移到 OSS（可选）

如果 `github.io` 在老人家偶尔加载慢：

1. 阿里云 OSS 建桶，开启**静态网站托管**（或挂 CDN）；
2. 把 `dist/` 下三个 config 上传（也可让 Actions 自动上传）；
3. FongMiTV 里把 URL 换成 OSS 地址即可，其他不动。

---

## 八、常见问题

- **构建出来是空的**：`upstreams.txt` 没填地址，或上游全挂了。看 `dist/summary.md`。
- **怎么看每天剔了哪些源**：打开 `https://<用户名>.github.io/<仓库名>/summary.md`，看「健康检查剔除」段落。
- **误杀了还能用的源**：在 `filter.json` 的 `common.health_check.whitelist` 加上该源的名字关键词。
- **老人说某部剧没有**：换/加一个上游源，重新构建。
- **想调整某个版本包含哪些源**：改 `profiles` 里对应的 `block_keywords` / `only_keywords`。
- **成人版源太少**：往 `profiles.adult.only_keywords` 里加成入关键词，或换一个成人源更多的上游。
- **接口加载慢**：见第七节迁 OSS。
- **FongMiTV 闪退/黑屏**：确认装的是 TV 版，不是手机版。

## 九、首页老剧（可远程更新）

配置里内置了一个名叫 **「经典老剧」** 的首页源（`home.js` + `home.json`）。
把它设成 App 的“点播首页”后，**打开 App 首页就是这些老剧**，老人点一下就能看。

### 怎么用

1. 打开 FongMiTV → `设置` → `点播首页` → 选 **经典老剧**。
2. 首页“更新推荐”那一行就会显示 `home.json` 里的老剧。

### 怎么换一批（老人看够了）

编辑仓库里的 `home.json`（GitHub 网页上直接改、保存即可）：

- `list` 每一项：`name`（剧名，必填）、`hint`（版本提示，如“全84集”“1998”，用来挑对版本，可留空）、`vod_id`（可选，填了最直接）。
- 采集站列表不用管：每天构建时会自动生成 `home-cms.json`，**优先用老人版里在用的源**（盒子已证明能看的），按顺序回退。
- 保存后，等构建跑完（约 3~5 分钟，GitHub 网页上能看到 Actions 进度），老人**重新打开 App** 就能看到新列表。
  （改 `home.json` 会触发自动构建；脚本也带了防缓存参数。）
- 降级：万一采集站全都拉不到，首页仍会显示剧名（标记“取片中失败”），不会整片空白。
- **只保留能直接播的播放线路**：构建时逐条探测，去掉需要“切换源”才能播的播放器网页线路；整部剧没有任何直连源的，直接从首页剔除。

> `home.js` 是首页源脚本，一般不用动；播放地址自动从采集站取（直链 m3u8/mp4）。
> 该源已加进健康检查白名单，不会被剔除。

---

> 提示：本工具只做配置聚合，视频版权归原平台所有，请自行遵守当地法规。
