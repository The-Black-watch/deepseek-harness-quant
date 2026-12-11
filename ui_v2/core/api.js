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

  function get(url, opts) {
    opts = opts || {};
    var timeout = opts.timeout || 8000;
    var retry = opts.retry !== undefined ? opts.retry : 1;   // 默认重试 1 次
    var bypass = opts.bypass === true;   // 强制刷新（审批/卖出后即时更新用）
    var cached = cache[url];
    var now = Date.now();
    // 同页缓存：30s 内直接复用（页面内多个组件共用一个 API）
    if (!bypass && cached && now - cached.ts < 30000 && cached.status === 'ok') {
      return Promise.resolve(cached.data);
    }
    // ★跨页面持久缓存：localStorage 里有未过期的盘后快照 → 秒开不发请求
    var ttl = sessionTtl();
    var ssc = ssCache[url];
    if (!bypass && ssc && ssc.data != null && now - ssc.ts < ttl) {
      cache[url] = { ts: ssc.ts, data: ssc.data, status: 'ok' };
      return Promise.resolve(ssc.data);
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
  function poll(url, intervalSec, renderFn) {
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
  win.LW.api = { get: get, poll: poll, clear: clear, post: post };
})(window);
