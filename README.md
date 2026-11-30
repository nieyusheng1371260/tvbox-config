# TVBox 配置聚合（GitHub Pages 版）

给老人看电视用的 TVBox/FongMiTV 配置：自动抓取多个上游源 → 去重过滤 → 生成静态配置 → 发布到 GitHub Pages。
老人端只填一个固定 URL；接口失效时改配置即可，**老人无感**。

- 零依赖：只需 Python 3.8+，不需要装任何包。
- 不需要服务器：GitHub Pages 只做静态托管，视频源由盒子端 App 直连。
- 自动更新：GitHub Actions 每天定时重建并发布。

---

## 一、仓库准备

1. GitHub 新建仓库，例如 `tvbox-config`，把本目录全部推上去。
2. 仓库 `Settings → Pages`：
   - **Build and deployment → Source** 选 **GitHub Actions**（不是 branch）。
3. 等第一次 Actions 跑完，得到地址：
   `https://<你的用户名>.github.io/tvbox-config/`

---

## 二、添加上游源

`upstreams.txt` 已预填 3 个「每日自动更新」的聚合仓库，可直接用：

```
https://raw.githubusercontent.com/qiuzhu682003/tvbox/main/tvbox.json
https://raw.githubusercontent.com/Inliang/tvbox/main/zijian.json
https://raw.githubusercontent.com/jovian-zhibai/tvbox-sync-config/main/output/单仓聚合.json
```

- 建议放 **2~5 个**。
- 公开配置可在 GitHub 搜 `tvbox 配置` / `catvod json` / `tvbox 接口`。
- 优先选托管在 GitHub（`raw.githubusercontent.com`）的，比个人域名稳定。
- 也可以把常用源直接写进 `local_sources.json`，聚合时**优先级最高、排最前**。
- 注意：上游地址只要能从 GitHub Actions 访问即可（构建在云端跑），不要求老人盒子能直连。

---

## 三、本地测试

```bash
python build.py
```

产物在 `dist/`：

| 文件 | 用途 |
|---|---|
| `config.json` | 全量配置 |
| `config.lite.json` | 精简版，**给老人用这个** |
| `summary.md` | 构建报告（上游成败、站点列表） |

---

## 四、老人端设置

1. 盒子装 **FongMiTV（TV 版）**，别装成手机版。
2. 首次打开填配置地址：
   `https://<你的用户名>.github.io/tvbox-config/config.lite.json`
3. 进设置：**记住播放进度**、**开机自启**、默认清晰度（高清/自动）。
4. 搜到《三国演义》《水浒传》，**加进收藏**。
5. 桌面首屏只留 FongMiTV 一个大图标；老人路径：开机 → 点一下 → 点一下 → 播。

> 本配置**只做点播，不含直播源**（老人不看直播，配置更小更快）。

---

## 五、过滤规则 `filter.json`

```json
{
  "block_keywords": [],      // 名称含这些词的源直接丢弃（成人/游戏/网盘等）
  "prefer_keywords": [],     // 名称含这些词的源排前面
  "lite_keywords": [],       // 名称含这些词的源进精简版；留空则取前 lite_max_sites 个
  "max_sites": 0,            // 0 = 不限
  "api_require_regex": "^https?://",  // 只保留匹配的 api（默认只留 http/https 直连）
  "api_block_prefixes": ["csp_"],     // 丢弃 api 以这些前缀开头的源
  "api_block_keywords": ["raw.githubusercontent.com", ".jar", ".js"],
  "lite_max_sites": 12,      // 精简版保留的站点数
  "health_check": {          // 源健康检查：构建时并发探测，剔除失效源
    "enabled": true,
    "timeout": 10,         // 单源超时（秒）
    "concurrency": 24,      // 并发数
    "retries": 1,           // 失败重试次数
    "whitelist": []         // 关键词白名单，命中的源不检查、一定保留
  }
}
```

已内置的过滤：只留 http/https 直连采集源，丢弃 `csp_`/GitHub raw 的 jar/js 源，
并按关键词剔除成人、游戏、网盘、豆瓣等非影视条目。

### 源健康检查说明

- 构建时并发探测每个源的 `api`，**连接失败/超时/HTTP 4xx-5xx 就剔除**；
- `403/429`（反爬）视为存活，不误杀；
- 探测在 GitHub 云端进行，**个别国内源可能因跨境网络被误判**，
  把对应源名/关键词加进 `whitelist` 即可保留；
- 被剔除的源会列在 `summary.md` 的「健康检查剔除」里。

---

## 六、自动更新

`.github/workflows/build.yml` 每天北京时间 **03:17** 自动重建并发布。
每次重建都会：拉取上游 → 过滤 → **健康检查剔除失效源** → 发布。
接口失效时，通常只需更新 `upstreams.txt`（换成可用地址），Actions 会替你重新构建。

---

## 七、迁移到 OSS（可选）

如果 `github.io` 在老人家偶尔加载慢：

1. 阿里云 OSS 建桶，开启**静态网站托管**（或挂 CDN）；
2. 把 `dist/config.json` 上传（也可让 Actions 自动上传）；
3. FongMiTV 里把 URL 换成 OSS 地址即可，其他不动。

---

## 八、常见问题

- **构建出来是空的**：`upstreams.txt` 没填地址，或上游全挂了。看 `dist/summary.md`。
- **怎么看每天剔了哪些源**：打开 `https://<用户名>.github.io/<仓库名>/summary.md`，看「健康检查剔除」段落。
- **误杀了还能用的源**：在 `filter.json` 的 `health_check.whitelist` 加上该源的名字关键词，保存后等自动重建（或去 Actions 手动触发）。
- **某个源一定想保留**：同上，加白名单；命中的源不探测、必定保留。
- **提示 `No address associated with hostname` / `Name or service not known`**：域名解析失败，基本是该源域名真的失效了，建议换上游。
- **关闭健康检查**：把 `filter.json` 里 `health_check.enabled` 改为 `false`。
- **老人说某部剧没有**：换/加一个上游源，重新构建。
- **接口加载慢**：见第七节迁 OSS。
- **FongMiTV 闪退/黑屏**：确认装的是 TV 版，不是手机版。

> 提示：本工具只做配置聚合，视频版权归原平台所有，请自行遵守当地法规。
