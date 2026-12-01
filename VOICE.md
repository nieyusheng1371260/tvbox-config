# 语音找剧（手机网页 + Cloudflare Worker）

老人在手机上说话 → 识别 → 大模型听懂 → 搜剧 → 显示**海报+剧名** → 老人点一下确认 →
自动写到电视盒子首页的**第一位**。

```
手机网页(语音) ──→ Cloudflare Worker ──→ 通义千问(解析剧名)
                                └──→ 采集站(搜海报+剧名)
                                └──→ GitHub(写 home.json 首位) → 自动构建
```

## 一、你需要准备 3 样

| 东西 | 用途 | 怎么拿 |
|---|---|---|
| Cloudflare 账号 | 部署 Worker | <https://dash.cloudflare.com> 免费注册 |
| 通义千问 API Key | 把老人的话解析成剧名 | 阿里云百炼 <https://bailian.console.aliyun.com/> → API-KEY |
| GitHub Token | 写 `home.json` | GitHub → Settings → Developer settings → Personal access tokens（勾选本仓库的 Contents 读写） |

> 密钥**直接配到 Worker 里**，不用发给我。

## 二、部署 Worker

**方式 A：命令行（推荐）**

```bash
npm i -g wrangler
npx wrangler login
npx wrangler deploy worker.js --name voice-find
npx wrangler secret put DASHSCOPE_KEY      # 粘贴通义 key
npx wrangler secret put GITHUB_TOKEN       # 粘贴 GitHub token
```

部署完会得到一个地址，例如 `https://voice-find.xxx.workers.dev`。

**方式 B：网页粘贴**

Cloudflare 控制台 → Workers & Pages → Create → 把 `worker.js` 内容粘进去 → Save and deploy；
然后在 Settings → Variables 里加 `DASHSCOPE_KEY`、`GITHUB_TOKEN`（加密）。

## 三、用手机

1. 手机浏览器打开：`https://zxlik.github.io/tvbox-config/voice.html`
2. 页面底部填一次 **Worker 地址**（会记住）
3. **添加到主屏幕**（像 App 一样）
4. 按住蓝色按钮说话，比如"我想看三国演义"
5. 出现海报+剧名 → **点一下** → 提示"已加入"
6. 到电视上**重新打开 App**，首页第一个就是它

> 点确认后要等构建（约 3~5 分钟）才生效。

## 四、常见问题

- **浏览器不支持语音**：请用 **Chrome** 打开（其他浏览器可能没有 Web Speech）。
- **听不清/识别差**：靠近手机、说慢一点；或换 Chrome。
- **搜不到**：可能是采集站暂时挂了，过会儿再试。
- **想撤下刚才那部**：在 `home.json` 里删掉对应项，保存即可（会自动重建）。

## 五、安全说明

- 网页只调你自己的 Worker，不收集任何信息。
- 密钥只存在 Worker 里，**不进手机、不进网页**。
- GitHub token 建议用 **fine-grained token**，只给这一个仓库的 Contents 权限。
