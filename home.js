// 经典老剧首页源（FongMiTV / TVBox 的 QuickJS 爬虫）
// 首页内容来自 home.json，改 home.json 即可换一批剧，盒子重新打开 App 就会更新。
import {Spider} from 'catvod';

const HOME_JSON = 'https://zxlik.github.io/tvbox-config/home.json';

export default class ClassicSpider extends Spider {

    async homeContent(filter) {
        return {class: [{type_id: 'classic', type_name: '经典老剧'}]};
    }

    async homeVideoContent() {
        try {
            const cfg = await this.getConfig();
            const items = cfg.list || [];
            // 并发解析，保留顺序
            const list = await this.net.map(items, (it) => this.resolve(it, cfg), 8);
            return {list: list.filter(Boolean)};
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
        // 加时间戳防止 CDN 缓存，保证改完 home.json 重开 App 就能看到
        return await this.net.json(HOME_JSON + '?t=' + Date.now());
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
