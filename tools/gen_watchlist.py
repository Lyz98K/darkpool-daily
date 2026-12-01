# -*- coding: utf-8 -*-
"""次日观察清单生成器 + 九重风险筛查: 基于暗盘资金扫描结果, 生成带风险体检的观察板块。

定位: 数据呈现与研究参考。全通过九重负面清单才标"符合筛选条件"徽章,
不写买卖点/目标价, 不构成投资建议。
"""
import os
import sys
import time
from pathlib import Path

_here = Path(__file__).resolve().parent
SKILL = _here if (_here / "darkpool_scan.py").exists() else Path.home() / ".codebuddy/skills/暗盘资金-skill/scripts"
sys.path.insert(0, str(SKILL))
import darkpool_scan as d  # noqa: E402
import risk_filter as rf  # noqa: E402


def yi(v):
    return d.yi(v)


def pick_candidates(snap, klines_of, max_n=6):
    """筛选规则(全部为数据条件, 非推荐)"""
    snap_dt = {}
    for r in snap:
        code = r["code"] or ""
        name = r["name"] or ""
        if code.startswith(("688", "689")):
            continue
        if "ST" in name.upper() or "退" in name:
            continue
        if r["dark_net"] > 3e7 and r["bright_net"] > 0 and r["pct_chg"] < 8:
            snap_dt[code] = r
    pool = sorted(snap_dt.values(), key=lambda r: -r["dark_net"])[:25]
    cands = []
    for r in pool:
        code = r["code"]
        try:
            h = d.fetch_stock_history(code, 22)
        except Exception:
            continue
        time.sleep(0.15)
        if len(h) < 6:
            continue
        streak = 0
        for x in reversed(h):
            if x["dark_net"] > 0:
                streak += 1
            else:
                break
        d5 = sum(x["dark_net"] for x in h[-5:])
        b5 = sum(x["bright_net"] for x in h[-5:])
        if streak < 3 or d5 <= 0 or b5 <= 0:
            continue
        kl = klines_of(code)
        ma5 = sum(k["close"] for k in kl[-5:]) / 5 if len(kl) >= 5 else None
        ma10 = sum(k["close"] for k in kl[-10:]) / 10 if len(kl) >= 10 else None
        cands.append({
            **r, "streak": streak, "d5": d5, "b5": b5,
            "ma5": ma5, "ma10": ma10, "close": r["price"],
            "score": streak * (d5 / 1e8),
        })
        if len(cands) >= 40:
            break
    cands.sort(key=lambda x: -x["score"])
    return cands[:max_n]


def kl_fetcher():
    cache = {}

    def get(code):
        if code not in cache:
            cache[code] = d.sina_klines(code, 30)
        return cache[code]
    return get


def gate_badges(gates, passed):
    """九重筛查的紧凑展示: 9个小徽章 + 未通过原因。"""
    chips = []
    for g in gates:
        css = ("background:#1ebd8c22;color:#2ee0a8;border:1px solid #1ebd8c66"
               if g["ok"] else "background:#f04a6222;color:#f08a9c;border:1px solid #f04a6255")
        mark = "✓" if g["ok"] else "✗"
        title = g["name"] + ": " + g["detail"]
        chips.append(f'<span title="{title}" style="{css};font-size:10.5px;'
                     f'padding:1px 7px;border-radius:5px;white-space:nowrap">'
                     f'{mark} {g["name"]}</span>')
    fails = [g for g in gates if not g["ok"]]
    if passed:
        verdict = ('<div style="margin-top:8px;padding:7px 11px;border-radius:7px;'
                   'background:linear-gradient(90deg,#ffb02033,#1ebd8c22);'
                   'border:1px solid #ffb02088;color:#ffd75e;font-size:12.5px">'
                   '<b>✅ 九重负面清单全部通过 · 符合筛选条件</b>'
                   '（客观条件筛查结果，非买入建议、不预示上涨）</div>')
    else:
        reasons = "；".join(f"{g['name']}({g['detail']})" for g in fails)
        verdict = ('<div style="margin-top:8px;padding:7px 11px;border-radius:7px;'
                   'background:#f04a6218;border:1px solid #f04a6244;color:#f08a9c;font-size:12px">'
                   f'<b>⚠ {len(fails)} 项未通过</b>：{reasons}</div>')
    return ('<div style="display:flex;flex-wrap:wrap;gap:5px;margin-top:8px">' +
            "".join(chips) + "</div>") + verdict


def render_section(cands, date_str):
    cards = []
    for i, c in enumerate(cands, 1):
        ma5s = f"{c['ma5']:.2f}" if c["ma5"] else "—"
        ma10s = f"{c['ma10']:.2f}" if c["ma10"] else "—"
        ref = f"回踩 {ma10s}(10日线) 附近观察承接" if c["ma10"] else "暂无均线参考"
        passed = c.get("gate_pass", False)
        gates = c.get("gates", [])
        # 头条徽章: 全通过才给"符合条件"绿标, 否则只给头条标
        if i == 1:
            head_badge = ('<span style="background:linear-gradient(90deg,#1ebd8c,#0e7a5a);color:#fff;'
                          'font-weight:800;font-size:11px;padding:2px 9px;border-radius:6px">✅ 九重全通过</span>'
                          if passed else
                          '<span style="background:#6d798755;color:#c3ccd7;font-weight:700;font-size:11px;'
                          'padding:2px 9px;border-radius:6px">筛查未全过</span>')
            cards.append(f"""
<div class="brow" style="display:block;background:linear-gradient(135deg,#ffb0202e,#151c26 60%);border:1.5px solid #ffb020;box-shadow:inset 4px 0 0 #ffb020, 0 0 28px #ffb02033">
  <div style="display:flex;align-items:center;gap:10px;margin-bottom:10px;flex-wrap:wrap">
    <span style="background:linear-gradient(90deg,#ff4d2e,#ffb020);color:#fff;font-weight:900;font-size:13px;padding:3px 14px;border-radius:8px;letter-spacing:2px">🔥 今日头条</span>
    {head_badge}
    <b style="color:#ffd75e;font-size:19px">{c['name']}({c['code']})</b>
    <span style="color:#c3ccd7;font-size:13px">{c.get('industry') or '—'} · 收盘 <b style="color:#f04a62">{c['close']:.2f}</b> · 今日 <b style="color:#f04a62">{c['pct_chg']:+.2f}%</b></span>
  </div>
  <div style="font-size:13px;line-height:2;color:#dbe3ec">
    <b style="color:#e3b341">头条依据(全部为数据事实):</b> 暗盘连进 <b style="color:#f04a62">{c['streak']}</b> 天 ·
    近5日暗盘净额 <b style="color:#f04a62">{yi(c['d5'])}</b> / 明盘 {yi(c['b5'])} ·
    今日暗盘 {yi(c['dark_net'])} 活跃度 {c['dark_active']*100:.0f}%<br>
    <b style="color:#e3b341">观察参考位(数据位,非买入指令):</b> 5日线 {ma5s} / 10日线 {ma10s} → {ref}
  </div>
  {gate_badges(gates, passed)}
  <div style="font-size:11px;color:#9aa5b1;margin-top:8px;border-top:1px dashed #e3b34144;padding-top:6px">
    ⚠ 头条=数据强度综合得分第1名(连进天数×近5日暗盘净额)。"符合筛选条件"仅表示通过九重客观负面清单, 不代表上涨、不构成买入建议。暗盘为平台估算口径。
  </div>
</div>""")
            continue
        ok_badge = ('<span style="background:linear-gradient(90deg,#1ebd8c,#0e7a5a);color:#fff;'
                    'font-weight:800;font-size:10.5px;padding:2px 9px;border-radius:6px">✅ 九重全通过</span>'
                    if passed else '')
        cards.append(f"""
<div class="brow" style="display:block;background:linear-gradient(90deg,#ffb0201f,#151c26);border:1px solid #ffb02077;box-shadow:inset 3px 0 0 #ffb020, 0 0 18px #ffb0201a">
  <div style="display:flex;align-items:baseline;gap:9px;margin-bottom:6px;flex-wrap:wrap">
    <span style="background:linear-gradient(90deg,#ffd75e,#ffb020);color:#1a1205;font-weight:800;font-size:11px;padding:2px 9px;border-radius:6px;letter-spacing:.5px">★ 持续吸筹</span>
    {ok_badge}
    <b style="color:#eef2f7;font-size:15px">{i}. {c['name']}({c['code']})</b>
    <span style="color:#6d7987;font-size:12px">{c.get('industry') or '—'} · 收盘 {c['close']:.2f} · 今日 {c['pct_chg']:+.2f}%</span>
  </div>
  <div style="font-size:12.5px;line-height:1.9;color:#c3ccd7">
    <b style="color:#e3b341">数据理由:</b> 暗盘连进 <b style="color:#f04a62">{c['streak']}</b> 天 ·
    近5日暗盘净额 <b style="color:#f04a62">{yi(c['d5'])}</b> / 明盘 {yi(c['b5'])} · 今日暗盘 {yi(c['dark_net'])}<br>
    <b style="color:#e3b341">观察参考位(数据位,非买入指令):</b> 5日线 {ma5s} / 10日线 {ma10s} → {ref}
  </div>
  {gate_badges(gates, passed)}
</div>""")
    n_pass = sum(1 for c in cands if c.get("gate_pass"))
    return f"""
<div class="mod"><span class="mno">00</span><h2>今日头条 · 次日观察清单(自动生成)</h2>
<span class="tag">九重风险筛查</span></div>
<div class="warn" style="border-color:#e3b34140;color:#e8c56a">
◆ 入选个股先满足「<b>暗盘连进≥3天 + 明暗双正 + 近5日暗盘净额&gt;0 + 涨幅&lt;8%</b>」的资金形态，再逐只过<b>九重负面清单</b>（非ST、无立案调查、无监管函、无业绩暴雷、无大额减持/解禁、非蹭概念、流动性≥1亿、无量价背离）。<b>✅ 九重全通过</b>表示通过全部客观条件筛查，<b>不代表上涨、不是买入指令、不构成投资建议</b>。数据为公开公告/行情与平台估算口径，据此操作风险自负。</div>
<div style="color:#c3ccd7;font-size:12px;margin:6px 0 10px">本期候选 <b>{len(cands)}</b> 只，其中九重筛查全通过 <b style="color:#2ee0a8">{n_pass}</b> 只。</div>
{''.join(cards) or "<div class='dim'>今日无满足筛选条件的样本</div>"}
"""


def main():
    out_html = Path(os.environ.get("REPORT_PATH", "/workspace/darkpool_daily.html"))
    if not out_html.exists():
        print("报告文件不存在, 退出")
        sys.exit(1)
    date, snap = d.fetch_full_snapshot("")
    getkl = kl_fetcher()
    cands = pick_candidates(snap, getkl)
    # 快照不带名称/行业, 用个股接口补全
    for c in cands:
        try:
            one = d.fetch_stock_one(c["code"], "")
            if one:
                c["name"] = one["name"] or c["name"]
                c["industry"] = one.get("industry") or c.get("industry", "")
                if one.get("price"):
                    c["close"], c["pct_chg"] = one["price"], one["pct_chg"]
        except Exception:
            pass
        time.sleep(0.15)
    # 二次过滤 ST/退市
    cands = [c for c in cands
             if "ST" not in (c.get("name") or "").upper() and "退" not in (c.get("name") or "")]

    # 九重风险筛查(逐只)
    print(f"开始九重风险筛查, 共 {len(cands)} 只...")
    for c in cands:
        try:
            gates, passed, km = rf.audit(c["code"], c["name"], c.get("industry"), getkl(c["code"]))
            c["gates"], c["gate_pass"] = gates, passed
        except Exception as e:
            print(f"  筛查异常 {c['code']}: {e}, 保守判不通过")
            c["gates"], c["gate_pass"] = [], False
        time.sleep(0.3)

    html = out_html.read_text(encoding="utf-8")
    # 防重复注入: 按模块编号00/07定位, 兼容旧标题
    for old_no in ("00", "07"):
        while True:
            marker = f'<div class="mod"><span class="mno">{old_no}</span>'
            start = html.find(marker)
            if start == -1:
                break
            end = html.find('<div class="mod"><span class="mno">01</span>', start)
            if end == -1:
                end = html.find('<div class="foot"', start)
            if end == -1:
                end = html.find("</div></body></html>", start)
            if end == -1 or end <= start:
                break
            html = html[:start] + html[end:]
    section = render_section(cands, date)
    anchor = '<div class="mod"><span class="mno">01</span>'
    if anchor in html:
        html = html.replace(anchor, section + anchor, 1)
    else:
        html = html.replace("</div></body></html>", section + "</div></body></html>")
    out_html.write_text(html, encoding="utf-8")
    print(f"观察清单已注入 {len(cands)} 只候选:")
    for c in cands:
        flag = "✅全通过" if c.get("gate_pass") else "⚠未通过"
        print(f"  {flag} {c['name']}({c['code']}) 连进{c['streak']}天 近5日暗盘{yi(c['d5'])}")


if __name__ == "__main__":
    main()
