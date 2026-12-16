"""报告装配：固定壳 + 清洗后的片段 + 代码绘制的图表。

设计要点（移植 `c_build_html.py`，修掉它的两个坑）：
  - **不执行模型产出的脚本**：片段里只有 `<div data-chart="ch1">` 占位，
    绘制逻辑固定由本模块写入；
  - **库与运行时顺序固定**：Chart.js 内联在壳里，永远先于绘制逻辑，
    不会出现实验里「正文脚本早于库加载 → 图全白、无报错」；
  - CSP nonce + 沙箱 iframe 是主防线，清洗器只是第一层。
"""

from __future__ import annotations

import html
import json
import re
import secrets
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from app.web_agent.sanitize import SanitizeError, sanitize_fragment

ASSET_DIR = Path(__file__).resolve().parent / "assets"
CHART_JS = ASSET_DIR / "chart.umd.js"

PALETTE = [
    "#2b4c9b", "#eb6834", "#1baf7a", "#eda100",
    "#e87ba4", "#008300", "#6250d6", "#e34948",
]

CSS = """
:root{
  --bg:#f4f6fb; --card:#FFFFFF; --surface:#f8fafc; --sunken:#eef2f8;
  --line:#e3e8f0; --line-strong:#cfd8e6;
  --tx:#18202f; --tx2:#55627a; --tx3:#5f6b80;
  --brand:#2b4c9b; --brand-lt:#85B7EB; --gold:#c9a15a;
  --red:#b42f26; --green:#14794a; --amber:#946312; --gray:#5f6b80;
  --radius:12px; --radius-lg:16px; --radius-sm:8px;
  --shadow:0 1px 2px rgba(24,32,47,.04),0 2px 6px -2px rgba(24,32,47,.06);
  --shadow-md:0 2px 4px rgba(24,32,47,.04),0 10px 24px -8px rgba(24,32,47,.12);
  --focus-ring:0 0 0 3px rgba(43,76,155,.22);
}
*{box-sizing:border-box;}
body{margin:0;padding:32px 24px 48px;background:var(--bg);color:var(--tx);
  font-family:"Microsoft YaHei","PingFang SC","Helvetica Neue",Arial,sans-serif;
  font-size:14px;line-height:1.65;-webkit-font-smoothing:antialiased;
  font-variant-numeric:tabular-nums;}
.wrap{max-width:1120px;margin:0 auto;}
h1{font-size:28px;font-weight:600;margin:0 0 6px;letter-spacing:-.01em;line-height:1.3;}
h2{font-size:16px;font-weight:600;margin:0 0 4px;}
h3{font-size:14px;font-weight:600;margin:18px 0 8px;color:var(--tx2);}
h4{font-size:13px;font-weight:600;margin:14px 0 6px;color:var(--tx2);}
.sub{font-size:13px;color:var(--tx2);margin:0 0 4px;}
.meta{font-size:12px;color:var(--tx3);margin:0 0 22px;}

.alert{background:#eef3fd;border:1px solid rgba(43,76,155,.18);
  border-left:3px solid var(--brand);border-radius:var(--radius);padding:16px 20px;margin-bottom:22px;}
.alert b{color:var(--brand);}
.alert p{margin:0;}

.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(168px,1fr));gap:12px;margin-bottom:24px;}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);
  padding:16px 18px;box-shadow:var(--shadow);}
.card .lab{font-size:12px;color:var(--tx2);margin-bottom:6px;}
.card .val{font-size:28px;font-weight:600;line-height:1.2;letter-spacing:-.02em;
  font-variant-numeric:tabular-nums;}
.card .note{font-size:12px;color:var(--tx3);margin-top:4px;}
.up{color:var(--red);}
.down{color:var(--green);}
.flat{color:var(--gray);}

.panel{background:var(--card);border:1px solid var(--line);border-radius:var(--radius-lg);
  padding:22px 24px 18px;margin-bottom:22px;box-shadow:var(--shadow);}
.panel .cap{font-size:12.5px;color:var(--tx2);margin:0 0 16px;}
.legend{display:flex;flex-wrap:wrap;gap:16px;margin-bottom:12px;font-size:12px;color:var(--tx2);}
.legend span{display:flex;align-items:center;gap:6px;}
.swatch{width:14px;height:4px;border-radius:999px;display:inline-block;}
.swatch-1{background:#2b4c9b;}
.swatch-2{background:#eb6834;}
.swatch-3{background:#1baf7a;}
.swatch-4{background:#eda100;}
.swatch-5{background:#e87ba4;}
.swatch-6{background:#008300;}
.swatch-7{background:#6250d6;}
.swatch-8{background:#e34948;}
.dot{width:9px;height:9px;border-radius:50%;display:inline-block;background:var(--brand);}
.chartbox{position:relative;width:100%;height:320px;margin:10px 0 8px;}

table{width:100%;border-collapse:collapse;font-size:13px;margin:8px 0 14px;
  font-variant-numeric:tabular-nums;}
th,td{padding:9px 12px;text-align:right;border-bottom:1px solid var(--line);}
th:first-child,td:first-child{text-align:left;}
thead th{font-size:12px;font-weight:600;color:var(--tx2);background:var(--surface);
  letter-spacing:.02em;}
tbody tr:hover{background:#eef3fd;}
tbody tr:last-child td{border-bottom:none;}
tfoot td{font-weight:600;background:var(--surface);border-top:1px solid var(--line-strong);}
.tag{display:inline-block;font-size:11.5px;padding:1px 7px;border-radius:999px;
  background:var(--sunken);color:var(--tx2);}

/* 图表数据表：低对比色位的可读性兜底（不依赖颜色也能读数） */
.chart-data{margin:-2px 0 16px;font-size:12.5px;color:var(--tx2);}
.chart-data summary{cursor:pointer;color:var(--brand);font-weight:600;
  padding:4px 0;border-radius:6px;}
.chart-data summary:focus-visible{outline:none;box-shadow:var(--focus-ring);}
.chart-data table{margin-top:8px;}

.foot{font-size:12px;color:var(--tx3);line-height:1.75;margin-top:18px;
  padding-top:14px;border-top:1px solid var(--line);}
.foot b{color:var(--tx2);font-weight:600;}
.warnbox{background:#fdf4e3;border:1px solid rgba(148,99,18,.22);border-radius:var(--radius);
  padding:14px 18px;font-size:12.5px;color:var(--tx2);line-height:1.8;margin-top:16px;}
.warnbox b{color:var(--amber);}
code{background:var(--sunken);padding:1px 6px;border-radius:4px;
  font-family:Consolas,monospace;font-size:12.5px;}
@media (max-width:760px){
  body{padding:18px 12px 36px;}
  h1{font-size:22px;}
  .cards{grid-template-columns:minmax(0,1fr);}
  .chartbox{height:260px;}
  table{font-size:12px;}
  th,td{padding:6px 8px;}
}
@media (prefers-reduced-motion:reduce){
  *{animation-duration:.01ms !important;transition-duration:.01ms !important;}
}
"""

RUNTIME = """
(function(){
  var SPECS = __SPECS__;
  var PALETTE = __PALETTE__;
  var INK = '#55627a';
  var GRID = 'rgba(24,32,47,.08)';
  var FONT = '-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",Arial,sans-serif';
  var reduced = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  var nf = (typeof Intl !== 'undefined' && Intl.NumberFormat)
    ? new Intl.NumberFormat('zh-CN', {maximumFractionDigits:2}) : null;
  function num(v){
    if(v === null || v === undefined || v === '') return '—';
    var n = Number(v);
    if(!isFinite(n)) return String(v);
    return nf ? nf.format(n) : String(n);
  }
  function dataTable(spec){
    var details = document.createElement('details');
    details.className = 'chart-data';
    var summary = document.createElement('summary');
    summary.textContent = '查看图表数据';
    details.appendChild(summary);
    var table = document.createElement('table');
    var thead = document.createElement('thead');
    var head = document.createElement('tr');
    var corner = document.createElement('th');
    corner.scope = 'col';
    corner.textContent = '类别';
    head.appendChild(corner);
    var series = spec.series || [];
    var unit = spec.unit || '';
    for(var j = 0; j < series.length; j++){
      var th = document.createElement('th');
      th.scope = 'col';
      th.textContent = (series[j].name || ('系列 ' + (j + 1))) + (unit ? '（' + unit + '）' : '');
      head.appendChild(th);
    }
    thead.appendChild(head);
    table.appendChild(thead);
    var tbody = document.createElement('tbody');
    var labels = spec.labels || [];
    for(var i = 0; i < labels.length; i++){
      var tr = document.createElement('tr');
      var first = document.createElement('td');
      first.textContent = labels[i];
      tr.appendChild(first);
      for(var k = 0; k < series.length; k++){
        var td = document.createElement('td');
        td.textContent = num((series[k].values || [])[i]);
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    details.appendChild(table);
    return details;
  }
  function draw(el, spec){
    var canvas = document.createElement('canvas');
    el.appendChild(canvas);
    var ct = spec.type || 'bar';
    var labels = spec.labels || [];
    var series = spec.series || [];
    var unit = spec.unit || '';
    var jstype = (ct === 'hbar') ? 'bar' : ct;
    var showLegend = (ct === 'pie') || series.length > 1;
    var datasets = series.map(function(s, i){
      var col = PALETTE[i % PALETTE.length];
      if(ct === 'pie'){
        return {data:s.values,
          backgroundColor:s.values.map(function(_, k){return PALETTE[k % PALETTE.length];}),
          borderColor:'#FFFFFF', borderWidth:2, hoverOffset:6};
      }
      var base = {label:s.name || '', data:s.values,
        backgroundColor:col, borderColor:col, borderWidth:0, spanGaps:true};
      if(ct === 'line'){
        base.borderWidth = 2;
        base.tension = 0.3;
        base.pointRadius = 4;
        base.pointHoverRadius = 6;
        base.pointBackgroundColor = col;
        base.pointBorderColor = '#FFFFFF';
        base.pointBorderWidth = 2;
        base.fill = false;
      } else {
        base.borderRadius = (ct === 'hbar')
          ? {topRight:4, bottomRight:4} : {topLeft:4, topRight:4};
        base.maxBarThickness = 24;
      }
      return base;
    });
    var opts = {responsive:true, maintainAspectRatio:false,
      animation:(reduced ? false : {duration:450, easing:'easeOutQuart'}),
      layout:{padding:{top:4, right:6}},
      interaction:{mode:(ct === 'pie' ? 'nearest' : 'index'), intersect:false},
      plugins:{
        legend:{display:showLegend, position:'bottom',
          labels:{usePointStyle:true, pointStyle:'rectRounded',
            boxWidth:9, boxHeight:9, padding:16, color:INK,
            font:{size:12, family:FONT}}},
        tooltip:{backgroundColor:'#18202f', titleColor:'#FFFFFF', bodyColor:'#e6ebf5',
          borderColor:'rgba(255,255,255,.12)', borderWidth:1, padding:10, cornerRadius:8,
          boxWidth:8, boxHeight:8, usePointStyle:true,
          callbacks:{label:function(c){
            if(ct === 'pie'){
              return ' ' + c.label + '：' + num(c.parsed) + (unit ? ' ' + unit : '');
            }
            var v = (ct === 'hbar') ? c.parsed.x : c.parsed.y;
            return ' ' + (c.dataset.label || '数值') + '：' + num(v) + (unit ? ' ' + unit : '');
          }}}}};
    if(ct !== 'pie'){
      var valueAxis = {beginAtZero:true,
        ticks:{color:INK, font:{size:11, family:FONT}, maxTicksLimit:6,
          callback:function(v){return num(v);}},
        grid:{color:GRID, drawTicks:false}, border:{display:false}};
      var catAxis = {ticks:{color:INK, autoSkip:false,
          font:{size:(labels.length <= 12 ? 11 : 10), family:FONT},
          maxRotation:(labels.length <= 8 ? 0 : 45)},
        grid:{display:false}, border:{display:false}};
      opts.scales = (ct === 'hbar') ? {x:valueAxis, y:catAxis} : {x:catAxis, y:valueAxis};
      if(ct === 'hbar') opts.indexAxis = 'y';
    }
    new Chart(canvas, {type:jstype, data:{labels:labels, datasets:datasets}, options:opts});
    if(el.parentNode){
      el.parentNode.insertBefore(dataTable(spec), el.nextSibling);
    }
  }
  function drawAll(){
    var nodes = document.querySelectorAll('[data-chart]');
    for(var i = 0; i < nodes.length; i++){
      var id = nodes[i].getAttribute('data-chart');
      if(SPECS[id] && !nodes[i].getAttribute('data-drawn')){
        nodes[i].setAttribute('data-drawn', '1');
        draw(nodes[i], SPECS[id]);
      }
    }
    notifyHeight();
  }
  function notifyHeight(){
    try {
      var height = Math.ceil(document.documentElement.scrollHeight);
      if(window.parent !== window) window.parent.postMessage({type:'gx-height', height:height}, '*');
    } catch (e) {}
  }
  if(document.readyState === 'loading'){
    document.addEventListener('DOMContentLoaded', drawAll);
  } else {
    drawAll();
  }
  window.addEventListener('load', notifyHeight);
  if(window.ResizeObserver){ new ResizeObserver(notifyHeight).observe(document.body); }
})();
"""


class ReportError(Exception):
    """报告无法装配（资产缺失等）。"""


@lru_cache(maxsize=1)
def chart_js() -> str:
    try:
        return CHART_JS.read_text(encoding="utf-8")
    except OSError as exc:
        raise ReportError("图表运行时资产缺失，请联系管理员") from exc


def normalize_fragment(raw: str | None, charts: list[dict]) -> str:
    """清洗版式片段；不可用时返回空串（调用方走简化版式）。"""
    if not raw:
        return ""
    try:
        return sanitize_fragment(
            raw, chart_ids={str(chart.get("id")) for chart in charts}
        )
    except SanitizeError:
        return ""


def unreferenced_charts(fragment: str, charts: list[dict]) -> list[str]:
    """片段里没被用到的图表 id（写 warning「图未展示」，不阻断）。"""
    used = set()
    for chart in charts:
        marker = f'data-chart="{chart.get("id")}"'
        if marker in (fragment or ""):
            used.add(chart.get("id"))
    return [str(chart.get("id")) for chart in charts if chart.get("id") not in used]


_ORDERED_ITEM = re.compile(r"^\d+[.)]\s+")
_BULLET_ITEM = re.compile(r"^[-*+]\s+")
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_RULE = re.compile(r"^(-{3,}|\*{3,}|_{3,})$")


def _inline(text: str) -> str:
    """行内格式：先整体转义（原始 HTML 一律变成文字），再还原粗体/斜体/行内代码。"""
    escaped = html.escape(text, quote=False)
    spans: list[str] = []

    def _stash(match: re.Match) -> str:
        spans.append(f"<code>{match.group(1)}</code>")
        return f"\x00{len(spans) - 1}\x00"

    escaped = re.sub(r"`([^`\n]+)`", _stash, escaped)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*\n]+?)\*(?!\*)", r"<i>\1</i>", escaped)
    for index, span in enumerate(spans):
        escaped = escaped.replace(f"\x00{index}\x00", span)
    return escaped


def _cells(line: str) -> list[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    return [cell.strip() for cell in text.split("|")]


def _is_table_separator(line: str) -> bool:
    if "|" not in line:
        return False
    cells = _cells(line)
    return bool(cells) and all(re.fullmatch(r":?-{1,}:?", cell) for cell in cells)


def _markdown_to_html(text: str) -> str:
    """极简安全 Markdown → HTML（标题/列表/表格/引用/代码块/分隔线）。

    版式模型失败时的兜底排版：只认这些结构，所有原始 HTML 都按文本转义。
    """
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    paragraph: list[str] = []

    def flush_paragraph() -> None:
        if paragraph:
            out.append("<p>" + "<br>".join(paragraph) + "</p>")
            paragraph.clear()

    i, total = 0, len(lines)
    while i < total:
        stripped = lines[i].strip()
        if not stripped:
            flush_paragraph()
            i += 1
            continue

        if stripped.startswith("```"):
            flush_paragraph()
            i += 1
            code: list[str] = []
            while i < total and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1  # 跳过收尾围栏（缺失也照常结束）
            out.append(
                "<pre><code>"
                + html.escape("\n".join(code), quote=False)
                + "</code></pre>"
            )
            continue

        heading = _HEADING.match(stripped)
        if heading:
            flush_paragraph()
            level = min(len(heading.group(1)) + 1, 4)
            out.append(f"<h{level}>{_inline(heading.group(2).strip())}</h{level}>")
            i += 1
            continue

        if _RULE.match(stripped):
            flush_paragraph()
            out.append("<hr>")
            i += 1
            continue

        if stripped.startswith(">"):
            flush_paragraph()
            quote: list[str] = []
            while i < total and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip()[1:].lstrip())
                i += 1
            out.append(
                "<blockquote><p>"
                + "<br>".join(_inline(item) for item in quote)
                + "</p></blockquote>"
            )
            continue

        if (
            "|" in stripped
            and i + 1 < total
            and _is_table_separator(lines[i + 1])
        ):
            flush_paragraph()
            header = _cells(stripped)
            i += 2
            rows: list[list[str]] = []
            while i < total and "|" in lines[i] and lines[i].strip():
                rows.append(_cells(lines[i]))
                i += 1
            head_html = "".join(f"<th>{_inline(cell)}</th>" for cell in header)
            body_html = ""
            for row in rows:
                cells = row[: len(header)] + [""] * max(0, len(header) - len(row))
                body_html += (
                    "<tr>"
                    + "".join(f"<td>{_inline(cell)}</td>" for cell in cells)
                    + "</tr>"
                )
            out.append(
                f"<table><thead><tr>{head_html}</tr></thead>"
                f"<tbody>{body_html}</tbody></table>"
            )
            continue

        ordered = bool(_ORDERED_ITEM.match(stripped))
        if ordered or _BULLET_ITEM.match(stripped):
            flush_paragraph()
            tag = "ol" if ordered else "ul"
            items: list[str] = []
            while i < total:
                current = lines[i].strip()
                match = (
                    _ORDERED_ITEM.match(current) if ordered
                    else _BULLET_ITEM.match(current)
                )
                if not match:
                    break
                items.append(_inline(current[match.end():].strip()))
                i += 1
            out.append(
                f"<{tag}>" + "".join(f"<li>{item}</li>" for item in items) + f"</{tag}>"
            )
            continue

        paragraph.append(_inline(stripped))
        i += 1

    flush_paragraph()
    return "".join(out)


def fallback_fragment(answer_md: str, charts: list[dict]) -> str:
    """版式模型失败时的安全简化版：Markdown 转成结构化 HTML，图表仍由代码绘制。"""
    body = _markdown_to_html(answer_md) or "<p>（本次分析没有返回文字结论）</p>"
    panels = [f'<div class="panel">{body}</div>']
    for chart in charts:
        title = html.escape(str(chart.get("title") or "图表"), quote=False)
        caption = html.escape(str(chart.get("insight") or ""), quote=False)
        cap_html = f'<p class="cap">{caption}</p>' if caption else ""
        panels.append(
            f'<div class="panel"><h2>{title}</h2>{cap_html}'
            f'<div class="chartbox" data-chart="{chart.get("id")}" '
            f'role="img" aria-label="{title}"></div></div>'
        )
    return "".join(panels)


def _specs(charts: list[dict]) -> dict:
    specs = {}
    for chart in charts or []:
        specs[str(chart.get("id"))] = {
            "type": chart.get("type"),
            "labels": chart.get("labels") or [],
            "series": [
                {"name": item.get("name"), "values": item.get("values") or []}
                for item in chart.get("series") or []
            ],
            "unit": chart.get("unit") or "",
        }
    return specs


def _script_json(value) -> str:
    # 防止 </script> 提前闭合；数据来自查询结果，必须转义
    return json.dumps(value, ensure_ascii=False).replace("</", "<\\/")


def build_report(
    *,
    question: str,
    answer_md: str,
    charts: list[dict] | None = None,
    fragment: str | None = None,
    generated_at: datetime | None = None,
    data_period: str = "",
    permission_scope: str = "",
    nonce: str | None = None,
) -> str:
    """装配完整自包含 HTML 报告（无外部资源）。"""
    charts = charts or []
    inner = normalize_fragment(fragment, charts)
    used_fallback = not inner
    if used_fallback:
        inner = fallback_fragment(answer_md, charts)

    nonce = nonce or secrets.token_urlsafe(16)
    now = generated_at or datetime.now()
    title = html.escape(question or "观象问数报告", quote=False)

    footer_bits = [f"生成时间：{now.strftime('%Y-%m-%d %H:%M')}"]
    if data_period:
        footer_bits.append(f"数据期间：{html.escape(data_period, quote=False)}")
    if permission_scope:
        footer_bits.append(f"数据范围：{html.escape(permission_scope, quote=False)}")
    footer = " · ".join(footer_bits)

    runtime_tag = ""
    if charts:
        specs = _specs(charts)
        runtime = (
            RUNTIME.replace("__SPECS__", _script_json(specs))
            .replace("__PALETTE__", _script_json(PALETTE))
        )
        runtime_tag = (
            f'<script nonce="{nonce}">{chart_js()}</script>'
            f'<script nonce="{nonce}">{runtime}</script>'
        )

    fallback_note = ""
    if used_fallback:
        fallback_note = (
            '<div class="warnbox"><b>提示：</b>版式生成失败，已使用简化版式；'
            '结论与图表数据不受影响。</div>'
        )

    csp = (
        "default-src 'none'; script-src 'nonce-{n}'; style-src 'nonce-{n}'; "
        "img-src data:; connect-src 'none'; base-uri 'none'; form-action 'none'"
    ).format(n=nonce)

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{csp}">
<title>{title} · 观象问数</title>
<style nonce="{nonce}">{CSS}</style>
{runtime_tag}
</head>
<body>
<div class="wrap">
<h1>{title}</h1>
<p class="meta">观象问数 · 智能数据分析报告</p>
{fallback_note}
{inner}
<div class="foot">{footer} · <b>含数据，请勿外传</b></div>
</div>
</body>
</html>
"""
