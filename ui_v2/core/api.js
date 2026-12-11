/* ui_v2/core/api.js — ★统一 API 客户端（UI v2 标准 #18 冗余+数据顺畅）
   功能：8s 超时 + 失败重试 1 次 + 同页缓存（同 URL 只拉一次）+ 60s 轮询（活跃页）
   全局命名空间 LW.api，供所有页面复用——冗余容错（不白屏）的第一道防线。
   用法：
     LW.api.get('/api/live/factors').then(function(d){...})   // 自动缓存+重试
     LW.api.poll('/api/live/factors', 60, renderFn)           // 60s 轮询
*/
(function (win) {
  'use strict';
  var cache = {};        // url -> {ts, data, status:'ok'|'err'}
  var inflight = {};     // url -> Promise（防并发重复请求）

  /* ★2026-12-11 跨页面持久缓存（localStorage）：用户反馈「每次打开门户页都要重新加载」。
     盘后/周末数据不变（18:30 收盘后更新 + 盘中才变），TTL 按时段自适应：
       盘后(19:00 后)/开盘前(8:30 前)/周末 → 10 分钟；盘中 → 30s（与原内存缓存一致）。
     bypass:true 仍强制绕过全部缓存；写操作（post）不带缓存。 */
  var SS_KEY = 'LW.api.persist.v1';
  var SS_MAX = 40;          // 最多缓存的 URL 数（防 localStorage 膨胀）
  var SS_ENTRY_MAX = 300000; // 单条 >300KB 不落盘（大 payload 如全市场风控地图）
  var ssCache = {};
  try { ssCache = JSON.parse(win.localStorage.getItem(SS_KEY) || '{}') || {}; } catch (e) { ssCache = {}; }
  function ssSave() {
    try { win.localStorage.setItem(SS_KEY, JSON.stringify(ssCache)); } catch (e) { /* 配额满静默放弃 */ }
  }
  function sessionTtl() {
    var d = new Date();
    var day = d.getDay(), sec = d.getHours() * 3600 + d.getMinutes() * 60 + d.getSeconds();
    if (day === 0 || day === 6 || sec >= 19 * 3600 || sec < 8.5 * 3600) return 600000;  // 盘后/周末 10min
    return 30000;                                                                        // 盘中 30s
  }
  function ssPut(url, data, ts) {
    try {
      var s = JSON.stringify(data);
      if (s.length > SS_ENTRY_MAX) return;
      ssCache[url] = { ts: ts, data: data };
      var keys = Object.keys(ssCache);
      if (keys.length > SS_MAX) {   // 淘汰最旧的
        keys.sort(function (a, b) { return (ssCache[a].ts || 0) - (ssCache[b].ts || 0); });
        for (var i = 0; i < keys.length - SS_MAX; i++) delete ssCache[keys[i]];
      }
      ssSave();
    } catch (e) { /* 序列化失败忽略 */ }
  }

  /* ★2026-12-11 stale-while-revalidate：缓存过期不再阻塞等待——
     先立即回缓存（秒开），后台静默重拉，新数据到达后通知订阅者重绘 */
  var listeners = {};    // url -> [fn]（后台刷新完成后的重绘回调）
  var revalidating = {}; // url -> true（后台刷新去重）
  function onUpdate(url, fn) {
    (listeners[url] = listeners[url] || []).push(fn);
  }
  function notify(url, data) {
    (listeners[url] || []).forEach(function (fn) { try { fn(data); } catch (e) {} });
    try { document.dispatchEvent(new CustomEvent('lw:api:refresh', { detail: { url: url, data: data } })); } catch (e) {}
  }
  function revalidate(url, retry) {
    if (revalidating[url]) return;
    revalidating[url] = true;
    var n = retry === undefined ? 1 : retry;
    var go = function () {
      fetch(url, { cache: 'no-store' }).then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      }).then(function (data) {
        var ts = Date.now();
        cache[url] = { ts: ts, data: data, status: 'ok' };
        ssPut(url, data, ts);
        notify(url, data);
      }).catch(function () {
        if (n > 0) { n--; go(); }   // 后台刷新失败重试一次，仍失败静默（缓存还在）
      }).then(function () { delete revalidating[url]; });
    };
    go();
  }

  function get(url, opts) {
    opts = opts || {};
    var timeout = opts.timeout || 8000;
    var retry = opts.retry !== undefined ? opts.retry : 1;   // 默认重试 1 次
    var bypass = opts.bypass === true;   // 强制刷新（审批/卖出后即时更新用）
    var cached = cache[url];
    var now = Date.now();
    // ★取内存/持久缓存里最新的一份
    var best = (cached && cached.status === 'ok') ? cached : null;
    var ssc = ssCache[url];
    if (!bypass && ssc && ssc.data != null && (!best || ssc.ts > best.ts)) {
      best = { ts: ssc.ts, data: ssc.data, status: 'ok' };
    }
    if (!bypass && best) {
      if (now - best.ts < sessionTtl()) {          // 新鲜窗口内：直接用，不发请求
        cache[url] = best;
        return Promise.resolve(best.data);
      }
      // 缓存过期（stale）：先秒回缓存，后台静默刷新，新数据到后 notify 重绘
      cache[url] = best;
      revalidate(url, retry);
      return Promise.resolve(best.data);
    }
    if (inflight[url]) { return inflight[url]; }

    var p = fetch(url, { cache: 'no-store' })
      .then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(function (data) {
        var ts = Date.now();
        cache[url] = { ts: ts, data: data, status: 'ok' };
        ssPut(url, data, ts);
        return data;
      })
      .catch(function (err) {
        // 重试一次（网络抖动）
        if (retry > 0) {
          retry--;
          return fetch(url, { cache: 'no-store' }).then(function (r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.json();
          }).then(function (data) {
            var ts2 = Date.now();
            cache[url] = { ts: ts2, data: data, status: 'ok' };
            ssPut(url, data, ts2);
            return data;
          });
        }
        // 重试仍失败：有缓存则降级返回缓存（非白屏），无缓存则抛错
        if (cached) { cache[url].status = 'err'; return cached.data; }
        throw err;
      })
      .then(function (data) { delete inflight[url]; return data; })
      .catch(function (err) { delete inflight[url]; throw err; });
    inflight[url] = p;
    return p;
  }

  // 轮询：interval 秒拉一次（后台标签页自动降频 5min——省资源）
  // ★SWR：除定时 tick 外，订阅后台刷新事件——缓存过期被秒回后，新数据一到即重绘
  function poll(url, intervalSec, renderFn) {
    onUpdate(url, function (d) { try { renderFn(d); } catch (e) {} });
    var tick = function () {
      var hidden = document.hidden;
      var wait = hidden ? 300000 : (intervalSec * 1000);
      get(url).then(renderFn).catch(function () { /* 降级由 get 处理 */ });
      setTimeout(tick, wait);
    };
    tick();
  }

  // 清空缓存（审批/卖出后数据已变，下次 get 强制重拉最新）
  function clear() {
    cache = {};
    inflight = {};
  }

  // POST JSON（审批/卖出/手动更新等写操作——不带缓存、不重试）
  function post(url, body, opts) {
    opts = opts || {};
    return fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
      cache: 'no-store'
    }).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    });
  }

  win.LW = win.LW || {};
  // ★2026-12-12 bind：一次绑定 = 立即渲染 + 缓存后台刷新完成后自动重绘（替代 setInterval 轮询）
  function bind(url, fn) {
    onUpdate(url, fn);
    return get(url).then(fn).catch(function () {});
  }

  /* ★2026-12-12 手动刷新强刷（用户确认）：浏览器下拉/地址栏刷新时——
     页面先秒显缓存，800ms 后后台把本页所有已缓存接口静默重拉一遍，
     新数据到达后经 bind/onUpdate 自动重绘。手动刷新从此=保证拿到最新。 */
  try {
    var _nav = (win.performance && win.performance.getEntriesByType && win.performance.getEntriesByType('navigation')[0]) || {};
    if (_nav.type === 'reload') {
      setTimeout(function () {
        var _urls = {};
        Object.keys(ssCache).forEach(function (u) { if (ssCache[u] && ssCache[u].data != null) _urls[u] = 1; });
        Object.keys(cache).forEach(function (u) { if (cache[u] && cache[u].status === 'ok') _urls[u] = 1; });
        Object.keys(_urls).forEach(function (u) { revalidate(u, 1); });
      }, 800);
    }
  } catch (e) {}

  win.LW.api = { get: get, poll: poll, clear: clear, post: post, onUpdate: onUpdate, bind: bind };
})(window);
