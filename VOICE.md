# 语音找剧（手机网页 + Cloudflare Worker + 通义千问）

老人在手机上**按住说话** → 录音上传 → **通义千问**直接听懂（语音 → 剧名）→
搜剧拿**海报+剧名** → 老人点一下确认 → 写到电视盒子首页**第一位**。

```
手机网页(录音) ──→ Cloudflare Worker ──→ 通义千问(语音直接出剧名)
                                └──→ 采集站(搜海报+剧名)
                                └──→ GitHub(写 home.json 首位) → 自动构建
```

## 一、你需要准备 3 样

| 东西 | 用途 | 怎么拿 |
|---|---|---|
| Cloudflare 账号 | 部署 Worker | <https://dash.cloudflare.com> 免费注册 |
| 通义千问 API Key | 语音识别 + 理解（一步到位） | 阿里云百炼 → API-KEY |
| GitHub Token | 写 `home.json` | GitHub → Settings → Developer settings → Personal access tokens（勾选本仓库 Contents 读写） |

> 密钥**直接配到 Worker 里**，不用发给我。

## 二、部署 Worker

```bash
npm i -g wrangler
npx wrangler login
npx wrangler deploy worker.js --name voice-find
npx wrangler secret put DASHSCOPE_KEY      # 通义千问 key
npx wrangler secret put GITHUB_TOKEN       # GitHub token
```

（可选）换模型：`npx wrangler secret put OMNI_MODEL` 填 `qwen-omni-turbo`（默认）。

部署完得到地址，例如 `https://voice-find.xxx.workers.dev`。

## 三、用手机

1. 手机浏览器打开：`https://zxlik.github.io/tvbox-config/voice.html`（**任意浏览器都行**，不再依赖 Chrome）
2. 页面底部填一次 **Worker 地址**（会记住）
3. **添加到主屏幕**（像 App 一样）
4. 按住蓝色按钮说话，比如"我想看三国演义"
5. 出现海报+剧名 → **点一下** → 提示"已加入"
6. 到电视上**重新打开 App**，首页第一个就是它

> 点确认后等构建（约 3~5 分钟）生效。

## 四、常见问题

- **没录音权限**：浏览器会弹"允许使用麦克风"，点允许。
- **识别不准**：靠近手机、说慢一点；说完可以看点出来的对不对，不对就重说。
- **也可以打字**：页面下方有输入框，直接打剧名也行。
- **搜不到**：采集站临时挂了，过会儿再试。

## 五、费用

- 通义千问音频模型按**秒**计费（`qwen-omni-turbo` / `qwen-audio-3.0-asr-flash` 都是低价档）。
- 老人每次说 3~5 秒、一天几次，**每月预计几元以内**。精确单价见百炼控制台。

## 六、安全

- 密钥只在 Worker，不进手机/网页。
- GitHub token 建议 fine-grained、只给这一个仓库的 Contents 权限。
