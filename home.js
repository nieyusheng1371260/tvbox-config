// 经典老剧首页源（FongMiTV / TVBox 的 QuickJS 爬虫）
// 首选 home-data.json：构建期已把剧单解析好，盒子打开首页只需拉这一个文件，
// 不再依赖运行时访问采集站。失败时回退到 home.json + 运行时解析。
import {Spider} from 'catvod';

const BASE = 'https://zxlik.github.io/tvbox-config/';
//  OSS：构建同步，国内直连，优先读这里
const OSS_BASE = 'https://whhold.oss-cn-beijing.aliyuncs.com/';
const HOME_DATA = OSS_BASE + 'home-data.json';
const HOME_DATA_FB = BASE + 'home-data.json';
const HOME_JSON = BASE + 'home.json';
// 手机 App 直写的置顶列表（秒级生效）
const PINNED = OSS_BASE + 'pinned.json';
// 采集站列表：构建时生成并内嵌（仅回退路径使用）
const BUILTIN_CMS = /*__CMS__*/[];

export default class ClassicSpider extends Spider {

    async homeContent(filter) {
        return {class: [{type_id: 'classic', type_name: '经典老剧'}]};
    }

    async homeVideoContent() {
        const pinned = await this.getPinned();
        // 1) 优先用构建期解析好的静态数据（再拼上置顶）
        try {
            const data = await this.getHomeData();
            if (data && data.length) return {list: pinned.concat(data)};
        } catch (e) {}
        // 2) 回退：运行时解析
        try {
            const cfg = await this.getConfig();
            const items = cfg.list || [];
            const list = await this.net.map(items, (it) => this.resolve(it, cfg), 8);
            return {list: pinned.concat(list.map((v, i) => v || this.rawVod(items[i])))};
        } catch (e) {
            return {list: pinned};
        }
    }

    async categoryContent(tid, pg, filter, extend) {
        const res = await this.homeVideoContent();
        return {list: res.list || [], pagecount: 1};
    }

    async detailContent(ids) {
        try {
            const token = String(ids[0] || '');
            if (token.startsWith('raw:')) return {list: []};
            // 置顶列表里已带播放地址，直接回
            const pinned = await this.getPinned();
            const hitP = pinned.find((x) => x.vod_id === token);
            if (hitP) return {list: [hitP]};
            // 预解析数据里已带播放线路，直接回（不依赖运行时采集站）
            const data = await this.getHomeData();
            if (data) {
                const hit = data.find((x) => x.vod_id === token);
                if (hit) return {list: [hit]};
            }
            let cms = '', sid = '';
            const bar = token.indexOf('|');
            if (bar > 0 && token.slice(0, bar).startsWith('http')) {
                cms = token.slice(0, bar);
                sid = token.slice(bar + 1);
            } else {
                // 兼容旧格式 ci|id
                const cfg = await this.getConfig();
                const parts = token.split('|');
                const ci = parseInt(parts[0], 10) || 0;
                cms = (cfg.cms || [])[ci] || '';
                sid = parts.slice(1).join('|');
            }
            if (!cms || !sid) return {list: []};
            const v = await this.fetchDetail(cms, sid);
            return {list: v ? [this.toVod(v, cms, sid)] : []};
        } catch (e) {
            return {list: []};
        }
    }

    async searchContent(key, quick) {
        try {
            const cfg = await this.getConfig();
            const cms = (cfg.cms || [])[0];
            if (!cms) return {list: []};
            const res = await this.net.json(cms + '?wd=' + encodeURIComponent(key));
            const list = (res.list || []).map((v) => this.toVod(v, cms, v.vod_id));
            return {list};
        } catch (e) {
            return {list: []};
        }
    }

    async playerContent(flag, id, vipFlags) {
        return {parse: 0, play: 0, url: id};
    }

    // ---------------- 内部 ----------------

    async getPinned() {
        if (this._pinned !== undefined) return this._pinned;
        try {
            const d = await this.net.json(PINNED + '?t=' + Date.now());
            this._pinned = (d && Array.isArray(d.list)) ? d.list : [];
        } catch (e) {
            this._pinned = [];
        }
        return this._pinned;
    }

    async getHomeData() {
        if (this._data) return this._data;
        // 先 OSS，失败回退 Pages
        for (const url of [HOME_DATA, HOME_DATA_FB]) {
            try {
                const d = await this.net.json(url + '?t=' + Date.now());
                if (d && Array.isArray(d.list) && d.list.length) {
                    this._data = d.list;
                    break;
                }
            } catch (e) {}
        }
        if (!this._data) this._data = null;
        return this._data;
    }

    async getConfig() {
        const t = Date.now();
        const cfg = await this.net.json(HOME_JSON + '?t=' + t);
        let cms = Array.isArray(cfg.cms) && cfg.cms.length ? cfg.cms : BUILTIN_CMS;
        if (!cms || cms.length === 0) cms = ['https://360zy.com/api.php/provide/vod/'];
        cfg.cms = cms;
        return cfg;
    }

    rawVod(item) {
        return {
            vod_id: 'raw:' + (item.name || ''),
            vod_name: item.name || '',
            vod_pic: '',
            vod_remarks: '取片中失败，稍后再试',
            vod_play_from: '',
            vod_play_url: ''
        };
    }

    async resolve(item, cfg) {
        const cmsList = cfg.cms || [];
        for (let ci = 0; ci < cmsList.length; ci++) {
            const cms = cmsList[ci];
            try {
                let v = null;
                if (item.vod_id) {
                    v = await this.fetchDetail(cms, item.vod_id);
                } else {
                    v = await this.searchBest(cms, item);
                }
                if (v) return this.toVod(v, cms, v.vod_id);
            } catch (e) {}
        }
        return null;
    }

    async searchBest(cms, item) {
        const res = await this.net.json(cms + '?wd=' + encodeURIComponent(item.name));
        const list = (res.list || []).slice(0, 10);
        let best = null, bestScore = 0;
        for (const c of list) {
            const s = this.score(c, item);
            if (s > bestScore) { bestScore = s; best = c; }
        }
        if (!best) return null;
        return await this.fetchDetail(cms, best.vod_id);
    }

    score(c, item) {
        let s = 0;
        const name = c.vod_name || '';
        if (name === item.name) s += 10;
        else if (name.indexOf(item.name) >= 0) s += 5;
        const remarks = c.vod_remarks || '';
        if (item.hint) {
            if (remarks.indexOf(item.hint) >= 0) s += 8;
            if (name.indexOf(item.hint) >= 0) s += 4;
        }
        if (remarks.indexOf('集') >= 0) s += 1;
        return s;
    }

    async fetchDetail(cms, id) {
        const res = await this.net.json(cms + '?ac=detail&ids=' + encodeURIComponent(id));
        const v = (res.list || [])[0];
        return v || null;
    }

    toVod(v, cms, id) {
        return {
            vod_id: cms + '|' + id,
            vod_name: v.vod_name || '',
            vod_pic: v.vod_pic || '',
            vod_remarks: v.vod_remarks || '',
            vod_year: v.vod_year || '',
            vod_area: v.vod_area || '',
            vod_actor: v.vod_actor || '',
            vod_director: v.vod_director || '',
            vod_content: (v.vod_content || '').replace(/<[^>]+>/g, ''),
            vod_play_from: v.vod_play_from || '线路',
            vod_play_url: v.vod_play_url || ''
        };
    }
}

// v1.5

// trigger

// t

// t2

// t3

// t4

// pan

// pan2
