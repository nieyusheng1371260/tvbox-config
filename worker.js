// 语音找剧 Cloudflare Worker
// 部署：npx wrangler deploy （或把本文件粘进 dash.cloudflare.com → Workers → Quick Edit）
// 密钥（Secrets，用 `npx wrangler secret put <NAME>` 配，不要写进代码）：
//   DASHSCOPE_KEY  通义千问 API Key（sk-...）
//   GITHUB_TOKEN   GitHub Personal Access Token（有本仓库写权限）
//   GITHUB_OWNER   默认 zxlik
//   GITHUB_REPO    默认 tvbox-config

const CMS = [
  'https://suoniapi.com/api.php/provide/vod/',
  'https://cj.ffzyapi.com/api.php/provide/vod/',
  'https://cj.lziapi.com/api.php/provide/vod/',
  'https://www.hongniuzy2.com/api.php/provide/vod/',
  'https://bfzyapi.com/api.php/provide/vod/',
  'https://sdzyapi.com/api.php/provide/vod/',
  'https://api.guangsuapi.com/api.php/provide/vod/',
  'https://api.wujinapi.cc/api.php/provide/vod/',
  'https://api.apibdzy.com/api.php/provide/vod/',
  'https://360zy.com/api.php/provide/vod/',
  'https://hhzyapi.com/api.php/provide/vod/',
  'https://api.maoyanapi.top/api.php/provide/vod/',
];

const CORS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Headers': 'Content-Type',
  'Access-Control-Allow-Methods': 'GET,POST,OPTIONS',
};

const b64decode = (s) => new TextDecoder().decode(Uint8Array.from(atob(s), (c) => c.charCodeAt(0)));
const b64encode = (s) => btoa(String.fromCharCode.apply(null, Array.from(new TextEncoder().encode(s))));

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: Object.assign({ 'Content-Type': 'application/json; charset=utf-8' }, CORS),
  });
}

async function searchCms(cms, wd) {
  const url = cms + '?wd=' + encodeURIComponent(wd);
  const res = await fetch(url, { headers: { 'User-Agent': 'Mozilla/5.0' } });
  if (!res.ok) return [];
  const data = await res.json().catch(() => null);
  if (!data || !Array.isArray(data.list)) return [];
  return data.list.slice(0, 10).map((v) => ({
    name: v.vod_name,
    pic: v.vod_pic || '',
    remarks: v.vod_remarks || '',
    sid: String(v.vod_id),
    cms,
  }));
}

async function handleSearch(url) {
  const wd = (url.searchParams.get('wd') || '').trim();
  if (!wd) return json({ list: [] });
  const results = await Promise.all(CMS.slice(0, 8).map((c) => searchCms(c, wd).catch(() => [])));
  const seen = new Set();
  const out = [];
  for (const list of results) {
    for (const item of list) {
      const key = item.name + '|' + item.sid;
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(item);
      if (out.length >= 5) return json({ list: out });
    }
  }
  return json({ list: out });
}

async function handleParse(url, env) {
  const text = (url.searchParams.get('text') || '').trim();
  if (!text) return json({ name: '', hint: '' });
  const res = await fetch('https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions', {
    method: 'POST',
    headers: {
      'Authorization': 'Bearer ' + env.DASHSCOPE_KEY,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      model: 'qwen-turbo',
      response_format: { type: 'json_object' },
      messages: [
        { role: 'system', content: '你是电视点播助手。用户用语音说想看某部影视剧，可能说得含糊。请推断出最可能的“剧名”，并给一个可选的“版本提示”（年份或集数，用来挑对版本，没有就空字符串）。只返回 JSON：{"name":"剧名","hint":"版本提示"}。' },
        { role: 'user', content: text },
      ],
    }),
  });
  const data = await res.json().catch(() => null);
  const content = data && data.choices && data.choices[0] && data.choices[0].message
    ? data.choices[0].message.content : '{}';
  try {
    const obj = JSON.parse(content);
    return json({ name: obj.name || '', hint: obj.hint || '' });
  } catch (e) {
    return json({ name: '', hint: '' });
  }
}

async function handlePush(req, env) {
  const body = await req.json().catch(() => null);
  if (!body || !body.name) return json({ ok: false, error: '缺少剧名' }, 400);
  const owner = env.GITHUB_OWNER || 'zxlik';
  const repo = env.GITHUB_REPO || 'tvbox-config';
  const api = 'https://api.github.com/repos/' + owner + '/' + repo + '/contents/home.json';
  const headers = {
    'Authorization': 'Bearer ' + env.GITHUB_TOKEN,
    'Accept': 'application/vnd.github+json',
    'User-Agent': 'voice-push',
  };

  const curRes = await fetch(api, { headers });
  if (!curRes.ok) return json({ ok: false, error: '读取 home.json 失败 ' + curRes.status }, 500);
  const cur = await curRes.json();
  const content = JSON.parse(b64decode(cur.content));
  content.list = Array.isArray(content.list) ? content.list : [];

  const sid = body.sid ? String(body.sid) : '';
  content.list = content.list.filter((x) => String(x.vod_id || '') !== sid);
  const item = { name: body.name, hint: body.hint || '' };
  if (sid) { item.vod_id = sid; item.cms = body.cms || ''; }
  content.list.unshift(item);
  if (content.list.length > 30) content.list = content.list.slice(0, 30);

  const put = await fetch(api, {
    method: 'PUT',
    headers: Object.assign({}, headers, { 'Content-Type': 'application/json' }),
    body: JSON.stringify({
      message: 'voice push: ' + body.name,
      content: b64encode(JSON.stringify(content, null, 2)),
      sha: cur.sha,
    }),
  });
  if (!put.ok) {
    const err = await put.text().catch(() => '');
    return json({ ok: false, error: '写入失败 ' + put.status + ' ' + err }, 500);
  }
  return json({ ok: true });
}

function extractContent(out) {
  if (!out) return '';
  if (out.output && typeof out.output.text === 'string') return out.output.text;
  const ch = out.output && out.output.choices;
  if (ch && ch[0] && ch[0].message) return ch[0].message.content || '';
  return '';
}

function pickJson(text) {
  if (!text) return null;
  try { return JSON.parse(text); } catch (e) {}
  const m = text.match(/\{[\s\S]*\}/);
  if (m) { try { return JSON.parse(m[0]); } catch (e) {} }
  return null;
}

// 语音 → 千问 Omni → 剧名（一步到位）
async function handleAsr(req, env) {
  const body = await req.json().catch(() => null);
  if (!body || !body.audio) return json({ name: '', hint: '' }, 400);
  const fmt = body.format || 'wav';
  const dataUri = 'data:audio/' + fmt + ';base64,' + String(body.audio);
  const model = env.OMNI_MODEL || 'qwen3.8-omni-flash';
  const res = await fetch('https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation', {
    method: 'POST',
    headers: {
      'Authorization': 'Bearer ' + env.DASHSCOPE_KEY,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      model,
      input: {
        messages: [{
          role: 'user',
          content: [
            { type: 'input_audio', input_audio: { data: dataUri, format: fmt } },
            { type: 'text', text: '用户用语音说想看某部影视剧，可能说得含糊。请推断出最可能的“剧名”，并给一个可选的“版本提示”（年份或集数，没有就空字符串）。只返回 JSON：{"name":"剧名","hint":"版本提示"}。' },
          ],
        }],
      },
      parameters: { modalities: ['text'] },
    }),
  });
  const out = await res.json().catch(() => null);
  if (!res.ok) return json({ name: '', hint: '', error: JSON.stringify(out).slice(0, 200) }, 500);
  const obj = pickJson(extractContent(out));
  return json({ name: (obj && obj.name) || '', hint: (obj && obj.hint) || '' });
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (req.method === 'OPTIONS') return new Response(null, { status: 204, headers: CORS });
    if (url.pathname === '/asr' && req.method === 'POST') return handleAsr(req, env);
    if (url.pathname === '/search') return handleSearch(url);
    if (url.pathname === '/parse') return handleParse(url, env);
    if (url.pathname === '/push' && req.method === 'POST') return handlePush(req, env);
    return json({ ok: true, service: 'voice-find-worker' });
  },
};
