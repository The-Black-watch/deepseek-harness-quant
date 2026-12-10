# -*- coding: utf-8 -*-
"""validation/theme_contrast_audit.py — 浅色主题可读性审计（Playwright + 真实浏览器）

用途：换肤/改配色后，自动找出「文字与背景几乎同色」的元素（白字压白底等），
      并按页截图存档，避免靠肉眼逐个页面看。

判据（只抓"几乎看不见"，不追求 WCAG 全绿）：
    ratio < 2.2（大字/小字统一放宽）→ 记为问题
    渐变/图案背景（backgroundImage != none）跳过：由设计保证对比

用法：
    python validation/theme_contrast_audit.py [--base URL] [--shot-dir DIR] [--json out.json]
依赖：pip install playwright && playwright install chromium
"""
import argparse
import json
import sys
from pathlib import Path

PAGES = ["/", "/pitch.html", "/holdings", "/factors", "/etf", "/pitchtrack",
         "/subj_quant", "/report", "/data", "/backtest", "/help", "/control"]

AUDIT_JS = r"""
() => {
  function rgb(s){ var m = s.match(/rgba?\(([^)]+)\)/); if(!m) return null;
    var p = m[1].split(',').map(x=>parseFloat(x)); return {r:p[0],g:p[1],b:p[2],a:p.length>3?p[3]:1}; }
  function lum(c){ var f=v=>{v/=255; return v<=0.03928? v/12.92 : Math.pow((v+0.055)/1.055,2.4);};
    return 0.2126*f(c.r)+0.7152*f(c.g)+0.0722*f(c.b); }
  // 渐变/图案底：取第一个颜色停止点作为近似底色（★旧实现直接跳过 → 品牌渐变面上的
  // 深色文字漏检，用户实测「市场拥挤度 2.8%」旁的说明文字压在蓝色渐变上看不见）
  function bgFromImage(cs){
    var bi = cs.backgroundImage;
    if (!bi || bi === 'none') return null;
    var m = bi.match(/rgba?\([^)]+\)/);
    return m ? rgb(m[0]) : null;
  }
  function blend(fg, bg){
    if (fg.a >= 0.999) return fg;
    return {r: fg.r*fg.a + bg.r*(1-fg.a), g: fg.g*fg.a + bg.g*(1-fg.a),
            b: fg.b*fg.a + bg.b*(1-fg.a), a: 1};
  }
  function bgOf(el){
    var n = el;
    while (n && n !== document.documentElement) {
      var cs = getComputedStyle(n);
      // 渐变文字（background-clip:text）不是真实底色，跳过这一层继续往上找
      if (cs.webkitBackgroundClip === 'text' || cs.backgroundClip === 'text') { n = n.parentElement; continue; }
      var gi = bgFromImage(cs);
      if (gi) {
        var self = rgb(cs.backgroundColor);
        return (self && self.a > 0.55) ? blend(self, gi) : gi;   // 半透明白/黑叠在渐变上
      }
      var c = rgb(cs.backgroundColor);
      if (c && c.a > 0.55) return c;
      n = n.parentElement;
    }
    return {r:255,g:255,b:255,a:1};
  }
  var bad = [];
  document.querySelectorAll('*').forEach(function(el){
    if (!el.offsetParent) return;
    var t = (el.textContent || '').trim();
    if (!t || el.children.length > 0) return;
    var cs = getComputedStyle(el);
    if (cs.visibility === 'hidden' || cs.display === 'none') return;
    var fg = rgb(cs.color); if (!fg) return;
    if (fg.a === 0) return;                                   // 透明字（渐变文字/图标）跳过
    if (cs.webkitBackgroundClip === 'text' || cs.backgroundClip === 'text') return;
    var bg = bgOf(el); if (!bg) return;
    fg = blend(fg, bg);
    var L1 = lum(fg), L2 = lum(bg);
    var ratio = (Math.max(L1,L2)+0.05) / (Math.min(L1,L2)+0.05);
    if (ratio < 2.2) bad.push({
      tag: el.tagName, cls: (el.className || '').toString().slice(0, 44),
      txt: t.slice(0, 26), color: cs.color,
      bg: 'rgb(' + bg.r + ',' + bg.g + ',' + bg.b + ')',
      ratio: +ratio.toFixed(2), fs: parseFloat(cs.fontSize) || 14
    });
  });
  var darkBlocks = [];
  document.querySelectorAll('*').forEach(function(el){
    var r = el.getBoundingClientRect();
    if (r.width * r.height < 5000) return;
    var cs = getComputedStyle(el);
    var c = rgb(cs.backgroundColor);
    if (!c || c.a < 0.5) return;
    if ((c.r*0.299 + c.g*0.587 + c.b*0.114) < 110) {
      darkBlocks.push({tag: el.tagName, cls: (el.className||'').toString().slice(0,40),
                       bg: 'rgb('+c.r+','+c.g+','+c.b+')', w: Math.round(r.width), h: Math.round(r.height)});
    }
  });
  return {body_bg: getComputedStyle(document.body).backgroundColor,
          dark_blocks: darkBlocks.slice(0, 8), n_dark_blocks: darkBlocks.length,
          theme_dark: (function(){ var c = rgb(getComputedStyle(document.body).backgroundColor) || {r:255,g:255,b:255};
                        return (c.r*0.299 + c.g*0.587 + c.b*0.114) < 110; })(),
          issues: bad.slice(0, 15), total: bad.length};
}
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8787")
    ap.add_argument("--shot-dir", default="")
    ap.add_argument("--json", default="")
    a = ap.parse_args()
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print(f"[跳过] 未安装 playwright：{e}")
        return 0

    shot_dir = Path(a.shot_dir) if a.shot_dir else None
    if shot_dir:
        shot_dir.mkdir(parents=True, exist_ok=True)

    report, total_issues, dark_pages = [], 0, []
    with sync_playwright() as pw:
        br = pw.chromium.launch(args=["--no-sandbox"])
        pg = br.new_page(viewport={"width": 1280, "height": 900})
        for path in PAGES:
            try:
                pg.goto(a.base.rstrip("/") + path, wait_until="networkidle", timeout=45000)
                pg.wait_for_timeout(1000)
                r = pg.evaluate(AUDIT_JS)
            except Exception as e:
                print(f"{path:16s} 失败: {str(e)[:80]}")
                continue
            name = (path.strip("/").replace("/", "_").replace(".html", "") or "portal")
            if shot_dir:
                try:
                    pg.screenshot(path=str(shot_dir / f"{name}.png"))
                except Exception:
                    pass
            total_issues += r["total"]
            if r["theme_dark"]:
                dark_pages.append(path)
            _bad = r["total"] or r.get("n_dark_blocks")
            flag = "⚠" if _bad else "✅"
            print(f"{flag} {path:16s} body_bg={r['body_bg']:<20s} 低对比={r['total']:<3} 深色块={r.get('n_dark_blocks', 0)}")
            for db in (r.get("dark_blocks") or [])[:3]:
                print(f"      深色块 {db['tag']}.{db['cls'][:22]:24s} {db['bg']:<18} {db['w']}x{db['h']}")
            for it in r["issues"][:5]:
                print(f"      {it['tag']}.{it['cls'][:22]:24s} ratio={it['ratio']:<5} fg={it['color']:<20} bg={it['bg']:<18}「{it['txt']}」")
            report.append({"path": path, "body_bg": r["body_bg"], "dark": r["theme_dark"],
                           "issues": r["total"], "detail": r["issues"],
                           "n_dark_blocks": r.get("n_dark_blocks", 0),
                           "dark_blocks": r.get("dark_blocks")})
        br.close()

    print(f"\n合计低对比元素 {total_issues} 个；仍是深色底的页面：{dark_pages or '无'}")
    if a.json:
        Path(a.json).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"明细写入 {a.json}")
    return 0 if (total_issues == 0 and not dark_pages) else 1


if __name__ == "__main__":
    sys.exit(main())
