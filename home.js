// 经典老剧首页源（FongMiTV / TVBox 的 QuickJS 爬虫）
// 剧名列表：home.json（可手动改，换一批剧）
// 采集站列表：home-cms.json（构建时自动生成，用盒子能看的源）
import {Spider} from 'catvod';

const HOME_JSON = 'https://zxlik.github.io/tvbox-config/home.json';
const HOME_CMS = 'https://zxlik.github.io/tvbox-config/home-cms.json';
const FALLBACK_CMS = ['https://360zy.com/api.php/provide/vod/'];

export default class ClassicSpider extends Spider {

    async homeContent(filter) {
        return {class: [{type_id: 'classic', type_name: '经典老剧'}]};
    }

    async homeVideoContent() {
        try {
            const cfg = await this.getConfig();
            const items = cfg.list || [];
            const list = await this.net.map(items, (it) => this.resolve(it, cfg), 8);
            // 取片失败也显示剧名，避免整片空白、方便定位问题
            return {list: list.map((v, i) => v || this.rawVod(items[i]))};
        } catch (e) {
            return {list: []};
        }
    }

    async categoryContent(tid, pg, filter, extend) {
        const res = await this.homeVideoContent();
        return {list: res.list || [], pagecount: 1};
    }

    async detailContent(ids) {
        try {
            const cfg = await this.getConfig();
            const parts = String(ids[0] || '').split('|');
            const ci = parseInt(parts[0], 10) || 0;
            const id = parts.slice(1).join('|');
            const cms = (cfg.cms || [])[ci];
            if (!cms || !id) return {list: []};
            const v = await this.fetchDetail(cms, id);
            return {list: v ? [v] : []};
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
            const list = (res.list || []).map((v) => this.toVod(v, 0, v.vod_id));
            return {list};
        } catch (e) {
            return {list: []};
        }
    }

    async playerContent(flag, id, vipFlags) {
        return {parse: 0, play: 0, url: id};
    }

    // ---------------- 内部 ----------------

    async getConfig() {
        // 加时间戳防止 CDN 缓存，保证改完文件、重开 App 就能看到
        const t = Date.now();
        const cfg = await this.net.json(HOME_JSON + '?t=' + t);
        let cms = Array.isArray(cfg.cms) ? cfg.cms : [];
        if (cms.length === 0) {
            try {
                const c = await this.net.json(HOME_CMS + '?t=' + t);
                if (Array.isArray(c.cms)) cms = c.cms;
            } catch (e) {}
        }
        if (cms.length === 0) cms = FALLBACK_CMS;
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
                if (v) return this.toVod(v, ci, v.vod_id);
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

    toVod(v, ci, id) {
        return {
            vod_id: ci + '|' + id,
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
