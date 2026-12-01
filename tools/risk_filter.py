# -*- coding: utf-8 -*-
"""九重风险过滤器 —— 对观察清单候选逐只做负面清单体检。

九道门(全部通过才标记"符合筛选条件"):
  1 资金形态符合技能框架(连进>=3天+明暗双正+近5日暗盘净额>0, 由观察清单保证)
  2 非 ST / *ST / 退市整理
  3 无立案调查
  4 无监管函 / 警示函 / 行政处罚 / 纪律处分
  5 无业绩预亏暴雷(预亏/首亏/续亏/预减/商誉减值/大额计提)
  6 无大额减持 / 解禁临近(60天窗口, 大额阈值)
  7 非纯蹭概念 / 传闻拉抬(无异动澄清/风险提示公告)
  8 流动性充足(近20日日均成交额 >= 1亿元)
  9 无高位放量滞涨 / 量价背离

数据源: 东方财富公告接口 + 业绩预告/解禁 datacenter 接口 + 新浪日K。
原则: 任一gate数据不可达 -> 该gate判为"数据不可得"并不通过(宁缺毋滥, 不误标)。
口径: 均为公开数据与关键词规则, 不构成投资建议; 通过筛选 != 必然上涨。
"""
from __future__ import annotations

import os
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

_here = Path(__file__).resolve().parent
SKILL = _here if (_here / "darkpool_scan.py").exists() else Path.home() / ".codebuddy/skills/暗盘资金-skill/scripts"
sys.path.insert(0, str(SKILL))
import darkpool_scan as d  # noqa: E402

UA = {"User-Agent": "Mozilla/5.0"}
UA_DC = {"User-Agent": "Mozilla/5.0", "Referer": "https://data.eastmoney.com/"}
ANN_API = "https://np-anotice-stock.eastmoney.com/api/security/ann"
DC_API = "https://datacenter-web.eastmoney.com/api/data/v1/get"

# 关键词库
KW_INVEST = ["立案调查", "立案告知", "被立案", "立案侦查", "涉嫌违法违规"]
KW_REGULATE = ["监管函", "警示函", "监管措施", "行政监管", "行政处罚",
               "纪律处分", "公开谴责", "监管关注"]
KW_LOSS = ["业绩预亏", "业绩预减", "业绩预告修正", "业绩变脸",
           "大额计提", "资产减值损失", "业绩由盈转亏", "净利润亏损"]
# "商誉减值测试报告"是年报常规审计附件, 不算暴雷, 故排除; 仅业绩预告content里的减值才算
# 减持: 只认明确减持方向; "权益变动"可能是增持, 不直接计入
KW_REDUCE = ["减持计划", "减持股份", "清仓式减持", "被动减持", "股东减持", "减持完毕", "减持时间届满"]
# 蹭概念/传闻: 只认明确利空信号; "股票交易异常波动"是活跃股普遍公告, 不等于蹭概念, 排除
KW_HYPE = ["澄清公告", "澄清说明", "传闻", "不存在应披露而未披露",
           "媒体传闻", "未经证实", "股价异动澄清"]
KW_DELIST = ["退市风险", "终止上市", "非标准审计意见", "无法表示意见", "否定意见"]

GATE_NAMES = [
    "资金形态", "非ST股", "无立案调查", "无监管函", "无业绩暴雷",
    "无减持解禁", "非蹭概念", "流动性充足", "无量价背离",
]


def _safe_get(url, params, headers=UA, timeout=12, retry=2):
    for _ in range(retry + 1):
        try:
            r = requests.get(url, params=params, headers=headers, timeout=timeout)
            return r.json()
        except Exception:
            time.sleep(0.5)
    return None


def fetch_announcements(code, days=400):
    """近 days 天公告标题列表 [(date_str, title)]。失败返回 None。"""
    data = _safe_get(ANN_API, {
        "sr": -1, "page_size": 100, "page_index": 1,
        "ann_type": "A", "client_source": "web", "stock_list": code,
    })
    if not data:
        return None
    try:
        rows = data.get("data", {}).get("list") or []
    except Exception:
        return None
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    out = []
    for x in rows:
        dt = str(x.get("notice_date", ""))[:10]
        title = str(x.get("title", ""))
        if dt >= cutoff and title:
            out.append((dt, title))
    return out


def fetch_forecast(code):
    """最新业绩预告 (FORECASTTYPE, FORECASTCONTENT, NOTICE_DATE)。失败 None。"""
    data = _safe_get(DC_API, {
        "reportName": "RPT_PUBLIC_OP_PREDICT", "columns": "ALL",
        "filter": f'(SECURITY_CODE="{code}")', "pageNumber": 1, "pageSize": 6,
        "sortColumns": "NOTICE_DATE", "sortTypes": -1, "source": "WEB", "client": "WEB",
    }, headers=UA_DC)
    if not data or not data.get("result"):
        return None
    rows = data["result"].get("data") or []
    if not rows:
        return []  # 无预告 = 空列表(非失败)
    out = []
    for x in rows:
        nd = str(x.get("NOTICE_DATE", ""))[:10]
        if nd >= (date.today() - timedelta(days=400)).isoformat():
            out.append({
                "type": str(x.get("FORECASTTYPE") or ""),
                "content": str(x.get("FORECASTCONTENT") or ""),
                "date": nd,
            })
    return out


def fetch_lift(code):
    """未来60天内解禁 [(date, cap_yi, ratio)]。失败 None。"""
    data = _safe_get(DC_API, {
        "reportName": "RPT_LIFT_STAGE", "columns": "ALL",
        "filter": f'(SECURITY_CODE="{code}")', "pageNumber": 1, "pageSize": 50,
        "source": "WEB", "client": "WEB",
    }, headers=UA_DC)
    if not data or not data.get("result"):
        return None
    rows = data["result"].get("data") or []
    today = date.today()
    end = today + timedelta(days=60)
    out = []
    for x in rows:
        fd = str(x.get("FREE_DATE", ""))[:10]
        try:
            fdt = datetime.strptime(fd, "%Y-%m-%d").date()
        except Exception:
            continue
        if today <= fdt <= end:
            cap_wan = float(x.get("LIFT_MARKET_CAP") or 0)  # 万元
            ratio = float(x.get("TOTALSHARES_RATIO") or x.get("FREE_RATIO") or 0)
            out.append({"date": fd, "cap_yi": cap_wan / 1e4, "ratio": ratio})
    return out


def kline_metrics(kl):
    """从新浪日K计算成交额与量价指标。kl: [{date,close,volume}] volume单位=股。"""
    if not kl or len(kl) < 6:
        return None
    closes = [k["close"] for k in kl]
    vols = [k["volume"] for k in kl]
    # 成交额估算 = volume(股) * close
    amt20 = sum(vols[i] * closes[i] for i in range(-20, 0)) / min(20, len(kl))
    v5 = sum(vols[-5:]) / 5
    v20 = sum(vols[-20:]) / min(20, len(kl))
    ret5 = closes[-1] / closes[-6] - 1 if len(closes) >= 6 else 0
    ret20 = closes[-1] / closes[-21] - 1 if len(closes) >= 21 else (
        closes[-1] / closes[0] - 1)
    today_vol_ratio = vols[-1] / v20 if v20 else 1
    return {
        "amt20_yi": amt20 / 1e8,
        "ret5": ret5, "ret20": ret20,
        "vol_ratio": today_vol_ratio,
        "v5_v20": v5 / v20 if v20 else 1,
    }


def _hit(title, keywords):
    return [k for k in keywords if k in title]


def audit(code, name, industry, kl):
    """返回 (gates, passed)。gates: [{name, ok, detail}]。"""
    gates = []

    def add(idx, ok, detail, data_bad=False):
        gates.append({
            "name": GATE_NAMES[idx], "ok": bool(ok), "detail": detail,
            "data_bad": data_bad,
        })

    # Gate 1 资金形态(由观察清单保证)
    add(0, True, "观察清单已核验: 暗盘连进≥3天+明暗双正+近5日暗盘净额>0")

    # Gate 2 ST / 退市
    nm = (name or "").upper()
    bad = [k for k in ("ST", "退", "PT") if k in nm]
    add(1, not bad, "非ST/*ST/退市整理" if not bad else f"名称命中风险标识: {bad}")

    # 拉取公告/预告/解禁(并行前置, 失败置None)
    anns = fetch_announcements(code)
    fc = fetch_forecast(code)
    lift = fetch_lift(code)
    km = kline_metrics(kl)

    # Gate 3 立案调查
    if anns is None:
        add(2, False, "公告数据不可得, 保守判不通过", True)
    else:
        hits = [(dt, _hit(t, KW_INVEST)) for dt, t in anns]
        hits = [(dt, h) for dt, h in hits if h]
        add(2, not hits, "近400天无立案调查公告" if not hits else
            f"立案调查: {hits[0][0]} {hits[0][1][0]}")

    # Gate 4 监管函 / 处罚
    if anns is None:
        add(3, False, "公告数据不可得, 保守判不通过", True)
    else:
        hits = [(dt, _hit(t, KW_REGULATE)) for dt, t in anns]
        hits = [(dt, h) for dt, h in hits if h]
        add(3, not hits, "近400天无监管函/处罚" if not hits else
            f"监管函/处罚: {hits[0][0]} {hits[0][1][0]}")

    # Gate 5 业绩暴雷
    if fc is None:
        add(4, False, "业绩预告数据不可得, 保守判不通过", True)
    else:
        loss_types = ["预亏", "首亏", "续亏", "预减"]
        bad_fc = [x for x in fc if any(k in x["type"] for k in loss_types)
                  or ("亏损" in x["content"] and "预计" in x["content"])]
        # 公告侧补充(商誉减值/大额计提)
        bad_ann = []
        if anns is not None:
            bad_ann = [(dt, _hit(t, KW_LOSS)) for dt, t in anns]
            bad_ann = [(dt, h) for dt, h in bad_ann if h]
        if not bad_fc and not bad_ann:
            add(4, True, "无预亏/减值类公告")
        else:
            if bad_fc:
                add(4, False, f"业绩预亏: {bad_fc[0]['date']} {bad_fc[0]['type']}")
            else:
                add(4, False, f"减值暴雷: {bad_ann[0][0]} {bad_ann[0][1][0]}")

    # Gate 6 减持 / 解禁临近
    if lift is None or anns is None:
        add(5, False, "减持/解禁数据不可得, 保守判不通过", True)
    else:
        big_lift = [x for x in lift if x["cap_yi"] >= 5 and x["ratio"] >= 0.03]
        reduce_hits = [(dt, _hit(t, KW_REDUCE)) for dt, t in anns]
        reduce_hits = [(dt, h) for dt, h in reduce_hits if h]
        if not big_lift and not reduce_hits:
            add(5, True, "60天内无大额解禁, 近400天无减持公告")
        else:
            if big_lift:
                x = big_lift[0]
                add(5, False, f"大额解禁临近: {x['date']} 市值{x['cap_yi']:.1f}亿 占比{x['ratio']*100:.1f}%")
            else:
                add(5, False, f"减持公告: {reduce_hits[0][0]} {reduce_hits[0][1][0]}")

    # Gate 7 蹭概念 / 传闻拉抬
    if anns is None:
        add(6, False, "公告数据不可得, 保守判不通过", True)
    else:
        hype_hits = [(dt, _hit(t, KW_HYPE)) for dt, t in anns]
        hype_hits = [(dt, h) for dt, h in hype_hits if h]
        delist_hits = [(dt, _hit(t, KW_DELIST)) for dt, t in anns]
        delist_hits = [(dt, h) for dt, h in delist_hits if h]
        if not hype_hits and not delist_hits:
            add(6, True, "无异动澄清/风险提示公告")
        else:
            src = delist_hits or hype_hits
            add(6, False, f"异动/风险提示: {src[0][0]} {src[0][1][0]}")

    # Gate 8 流动性
    if km is None:
        add(7, False, "K线数据不可得, 保守判不通过", True)
    else:
        ok = km["amt20_yi"] >= 1.0
        add(7, ok, f"近20日日均成交额 {km['amt20_yi']:.2f}亿"
            + (" (达标≥1亿)" if ok else " (不足1亿, 流动性差)"))

    # Gate 9 量价背离 / 高位放量滞涨
    if km is None:
        add(8, False, "K线数据不可得, 保守判不通过", True)
    else:
        stall = km["ret5"] >= 0.20 and km["vol_ratio"] >= 1.5 and False  # 需收盘涨幅, 用下条近似
        # 放量滞涨: 近5日涨幅大 + 当日量比高 + 近5日量能 < 近20日(价涨量缩)
        diverge = km["ret5"] >= 0.20 and km["v5_v20"] < 0.85
        high_stall = km["ret20"] >= 0.60 and km["vol_ratio"] >= 2.0
        bad = diverge or high_stall
        if not bad:
            add(8, True, f"近5日{km['ret5']*100:+.1f}% 近20日{km['ret20']*100:+.1f}% 量能正常")
        else:
            reason = "放量滞涨/量价背离" if diverge else "高位放巨量滞涨"
            add(8, False, f"{reason}: 近5日{km['ret5']*100:+.1f}% 近20日{km['ret20']*100:+.1f}%")

    passed = all(g["ok"] for g in gates)
    return gates, passed, km


if __name__ == "__main__":
    # 自测: 用双环传动
    import darkpool_scan as dd
    kl = dd.sina_klines("002472", 30)
    g, p, km = audit("002472", "双环传动", "汽车零部件", kl)
    print(f"双环传动 九重筛查: {'全通过' if p else '未通过'}")
    for x in g:
        print(f"  {'✓' if x['ok'] else '✗'} {x['name']}: {x['detail']}")
