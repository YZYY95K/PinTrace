"""Offline, self-contained PinTrace report. No network, templates or runtime packages."""

from __future__ import annotations

import base64
import hashlib
import json
from html import escape


# Copy only public report fields. Extra CLI metadata, especially local input paths,
# must not end up in either the visible document or its embedded JSON.
def _fields(keys: str, **children) -> dict:
    return {**dict.fromkeys(keys.split()), **children}


_STEP = _fields("from to kind via from_physical to_physical via_physical")
_PROOF = _fields("state code reason", path=[_STEP],
                 islands=[_fields("pin count pins nets physical_pins")])
_PUBLIC = _fields(
    "schema title source target identity empty_net",
    bridges=[_fields("ref pins part")],
    summary=_fields("first_fail first_break first_is_exact last_pass restored",
                    gaps=[_fields("first last before after")]),
    metrics=_fields("snapshots exports cache_hits elapsed_ms pass fail unknown"),
    snapshots=[_fields(
        "id note event input_type fingerprint cache elapsed_ms",
        **_PROOF,
        endpoints=[_fields("pin physical net")],
        stats=_fields("components pins nets floating bridges"),
        change=_fields("added removed replaced rewired equivalent", renamed=[_fields("from to count")]),
    )],
    replay=_fields(
        "state from to reason kept trials",
        groups=[_fields("id kind title detail pins")],
        checks=[_fields("omit", **_PROOF)],
        breaks=[_STEP],
        trace=[_fields("applied state code reason")],
    ),
)


def _select(value, shape):
    if value is None:
        return None
    if isinstance(shape, list):
        if not isinstance(value, list):
            return []
        return [_select(item, shape[0]) for item in value if isinstance(item, dict)]
    if isinstance(shape, dict):
        if not isinstance(value, dict):
            return {}
        return {k: _select(value[k], child) for k, child in shape.items() if k in value}
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str)]
    return value if isinstance(value, (str, int, float)) else None


def _digest(text: str) -> str:
    return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()


def _static_proof(row: dict) -> str:
    """Compact, escaped text for readers that disable scripting."""
    endpoints = row.get("endpoints") or []
    names = {e["pin"]: e["physical"] for e in endpoints if e.get("physical") and e.get("pin")}
    lines = []
    if endpoints:
        pins = [f"{e.get('physical') or e.get('pin') or '无'} · {e.get('net') or '无'}"
                for e in endpoints]
        lines.append("原始引脚　" + "　/　".join(pins))
    steps = row.get("path") or []
    if steps:
        start = steps[0].get("from")
        route = [steps[0].get("from_physical") or names.get(start, start) or "无"]
        for step in steps:
            end = step.get("to")
            via = step.get("via_physical") or step.get("via") or "无"
            route.append(f"[{via}]" if step.get("kind") == "bridge" else via)
            route.append(step.get("to_physical") or names.get(end, end) or "无")
        lines.append("路径　" + " ─ ".join(route))
    replaced = (row.get("change") or {}).get("replaced")
    if replaced:
        lines.append("器件替换　" + "、".join(replaced))
    return "".join("<div class=\"meta\">" + escape(line) + "</div>" for line in lines)


def _fallback(data: dict) -> str:
    states = {"pass": "通过", "fail": "断开", "unknown": "未知"}
    summary = data.get("summary") or {}
    lines = [
        "<noscript><div class=\"static\"><h2>版本摘要</h2>",
        "<p>" + escape(f"{data.get('source') or '无'} ↔ {data.get('target') or '无'}") + "</p>",
        "<p>首次观察失败　" + escape(str(summary.get("first_fail") or "无"))
        + "　　首次相邻确认断开　" + escape(str(summary.get("first_break") or "无"))
        + "　　确认恢复　" + escape("、".join(summary.get("restored") or []) or "无") + "</p>",
    ]
    if summary.get("gaps"):
        lines.append("<p>未知版本缺少可靠证据，跨越缺口不确认断开或恢复。</p>")
    if summary.get("first_fail") and summary.get("first_is_exact") is False:
        lines.append("<p>无法确定最早的断开发生在哪一版。</p>")
    if summary.get("last_pass"):
        lines.append("<p>首次失败前最近通过　" + escape(str(summary["last_pass"])) + "</p>")
    lines.append("<ol>")
    for row in data.get("snapshots") or []:
        state = states.get(row.get("state"), "未知")
        event = row.get("event") or row.get("reason") or ""
        lines.append("<li>" + escape(f"{row.get('id') or '无'}　{state}　{event}　{row.get('note') or ''}")
                     + _static_proof(row) + "</li>")
    lines.append("</ol>")
    replay = data.get("replay") or {}
    if replay:
        groups = {g.get("id"): g.get("title") for g in replay.get("groups") or []}
        lines.append("<h2>组合重放　" + escape(f"{replay.get('from') or '无'} → {replay.get('to') or '无'}")
                     + "</h2><p>" + escape(str(replay.get("reason") or "无")) + "</p><ol>")
        for item in replay.get("checks") or []:
            omitted = item.get("omit")
            label = "应用保留改动" if omitted is None else "撤回「" + str(groups.get(omitted) or omitted) + "」"
            lines.append("<li>" + escape(label) + "　" + states.get(item.get("state"), "未知")
                         + _static_proof(item) + "</li>")
        lines.append("</ol>")
    lines.append("<p>方括号标出许可桥接的位号。启用 JavaScript 可在本地查看拓扑与明细。</p></div></noscript>")
    return "".join(lines)


def render_html(report: dict) -> str:
    """Render a UTF-8 HTML document, retaining PinTrace's exact pin and net strings."""
    data = _select(report, _PUBLIC)
    # Even an application/json script ends at a literal </script> in HTML.
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    payload = payload.translate({ord(c): f"\\u{ord(c):04x}" for c in "<>&\u2028\u2029"})
    title = escape(str(data.get("title") or "原理图连通复核"))
    policy = (f"default-src 'none'; script-src 'sha256-{_digest(_SCRIPT)}'; "
              f"style-src 'sha256-{_digest(_STYLE)}'; base-uri 'none'; form-action 'none'")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{policy}">
<meta name="referrer" content="no-referrer">
<title>{title} · PinTrace</title>
<style>{_STYLE}</style>
</head>
<body>
<div class="paper">
<header>
  <div class="brand">
    <svg viewBox="0 0 36 32" aria-hidden="true" width="36" height="32"
       fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round">
      <path d="M7 16h3l6-10h12M7 16h3l6 10h12"/>
      <circle cx="5" cy="16" r="3.3"/><circle cx="30" cy="6" r="3.3"/><circle cx="30" cy="26" r="3.3"/>
    </svg>
    <strong>PinTrace</strong><span>原理图连通复核</span>
  </div>
  <div id="totals" class="totals"></div>
</header>
<div class="headline"><h1>{title}</h1><div id="pair"></div></div>
{_fallback(data)}
<main id="app" hidden>
  <section aria-label="跨版本结论">
    <dl id="summary"></dl>
    <p id="limits" hidden></p>
    <div id="timeline" role="group" aria-label="选取快照，可用方向键切换"></div>
  </section>
  <div class="workspace">
    <article aria-labelledby="proofTitle">
      <div id="focus" role="status" aria-live="polite" aria-atomic="true"></div>
      <div id="proof"></div>
    </article>
    <aside id="replay" aria-label="改动重放"></aside>
  </div>
  <section id="records" aria-label="核对记录"></section>
</main>
<footer>PinTrace　·　仅核验给定网表与桥接规则下的连通性。拓扑图不表示实物走线，硬件状态需另行验证。</footer>
</div>
<script id="data" type="application/json">{payload}</script>
<script>{_SCRIPT}</script>
</body>
</html>"""


_STYLE = r"""
:root{
  --ink:#132e3b;--muted:#526776;--line:#d6e0e1;--faint:#f1f5f5;--accent:#00685c;
  --ok:#00735d;--bad:#b23b20;--uncertain:#885609;--paper:#fff;
  --mono:"Cascadia Mono",Consolas,"SFMono-Regular",monospace;
}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;color:var(--ink);background:#f6f8f8;font:14px/1.55 system-ui,"Microsoft YaHei",sans-serif;
  overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
button,summary{cursor:pointer;color:inherit;font:inherit}
button{border:0;padding:0;background:none}
button:focus-visible,summary:focus-visible,[tabindex]:focus-visible{outline:3px solid #1766a6;outline-offset:2px}
h1,h2,h3,p,dl,dd{margin:0}
h1{font-size:clamp(22px,2.5vw,30px);letter-spacing:-.025em;line-height:1.35}
h2{font-size:18px;line-height:1.45}
h3{font-size:14px}
code,.mono{font-family:var(--mono);unicode-bidi:isolate;white-space:pre-wrap}
small,.meta,dt,footer{color:var(--muted);font-size:12px}
.paper{margin:auto;width:min(1200px,100%);padding:0 32px}
.static li{padding:7px 0;border-top:1px solid var(--line)}
.static ol{padding-left:24px}
.static .meta{font-size:13px}
header,.brand,.headline,#pair,.totals,.line,.status,.check,.pin,.replay-head,.flight,.paths{display:flex;align-items:center}
header,.headline,.replay-head,.line,.check,.flight{justify-content:space-between;gap:12px}
header{min-height:64px;border-bottom:1px solid var(--line);padding:10px 0;flex-wrap:wrap}
.brand{gap:8px;line-height:1.2;white-space:nowrap}
.brand svg{color:var(--accent)}
.brand strong{font-size:21px;letter-spacing:-.04em}
.brand span{margin-left:8px;padding-left:16px;border-left:1px solid #b8c6ca;font-size:13px;color:var(--muted)}
.totals{gap:16px;flex-wrap:wrap;font-size:13px}
.pass{--tone:var(--ok);--soft:#e2f4ec}
.fail{--tone:var(--bad);--soft:#fce9e3}
.unknown{--tone:var(--uncertain);--soft:#fff0ce}
.status{color:var(--tone);font-weight:650;gap:6px;white-space:nowrap;font-size:13px}
.sign{display:inline-grid;place-items:center;width:17px;height:17px;border-radius:50%;
  font:700 13px/1 system-ui;color:white;background:var(--tone)}
.headline{padding:22px 0 16px;flex-wrap:wrap}
#pair{gap:12px;font-weight:650;font-size:18px}
#pair span{font-size:16px;color:var(--muted)}
#summary{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));margin:0 0 18px}
#summary div+div{border-left:1px solid #cbd6d9;padding-left:20px}
#summary div{padding-right:12px}
dd{font:650 21px/1.5 var(--mono);color:var(--tone,var(--ink))}
dd.none{font:500 15px/2.1 system-ui;color:var(--muted)}
#limits{background:#fcf0d7;color:#654005;padding:7px 12px;margin:-5px 0 16px;border-left:3px solid #bf852e;font-size:13px}
#timeline{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(105px,100%),1fr));gap:6px}
.revision{display:flex;align-items:center;justify-content:center;gap:8px;background:var(--paper);
  min-height:52px;padding:7px;border-radius:6px;border:1px solid var(--line);border-bottom:3px solid var(--tone)}
.revision code{font-size:15px;font-weight:700}
.revision:hover,.check:hover{background:var(--soft)}
.revision[aria-pressed=true],.check[aria-pressed=true]{border-color:var(--tone);background:var(--soft);
  box-shadow:inset 0 0 0 1px var(--tone)}
.workspace{margin:18px 0 14px;background:var(--paper);border:1px solid var(--line);
  display:grid;grid-template-columns:minmax(0,1.95fr) minmax(310px,1fr);border-radius:10px}
.workspace.solo{grid-template-columns:minmax(0,1fr)}
article,aside{padding:22px;min-width:0}
aside{border-left:1px solid var(--line)}
#focus h2{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
#focus{scroll-margin-top:14px}
#focus p{margin-top:4px;color:var(--muted);font-size:13px}
#focus .gap-note,aside .gap-note{color:var(--uncertain)}
.compare{border-radius:5px;background:#e8f4f1;color:var(--accent);font-weight:650;font-size:13px;
  padding:7px 11px;text-align:left}
.compare:hover{background:#d3ebe5}
#proof:not(:empty){margin-top:12px}
.line{flex-wrap:wrap}
.link{font-weight:600;color:var(--accent);font-size:13px;padding:4px 0;text-decoration:underline;text-underline-offset:3px}
.link:hover{color:var(--ink)}
.info{display:flex;gap:8px 16px;flex-wrap:wrap;font-size:13px;margin:10px 0}
.info span{min-width:0}
.info code{font-weight:600}
.originals span{display:flex;align-items:baseline;gap:5px;max-width:100%}
.originals .ellipsis{font-weight:400;max-width:20ch}
.diagram{position:relative;background-color:#f5f9f9;border:1px solid #e0e9e9;border-radius:7px;
  background-image:radial-gradient(#cedede .75px,transparent .85px);background-size:13px 13px}
.diagram figcaption{font-size:12px;color:var(--muted);padding:9px 13px 0}
figure{margin:0}
.route{display:flex;align-items:center;padding:42px 16px 50px;min-width:max-content}
.track{overflow:auto}
.pin{background:white;border:1.5px solid var(--tone);border-radius:6px;box-shadow:0 2px 0 #1339430a;
  gap:6px;padding:7px 9px;color:var(--ink);font-weight:700;width:max-content;max-width:115px;justify-content:center}
.pin:before{content:"";width:7px;height:7px;border:2px solid var(--tone);border-radius:50%;flex:none}
.edge{position:relative;flex:1 0 80px;text-align:center;min-width:80px;color:var(--ok)}
.edge svg{display:block;width:100%;height:18px}
.edge code,.edge small{position:absolute;left:3px;right:3px}
.edge code{bottom:24px;font-weight:650;font-size:13px}
.edge small{top:25px}
.ellipsis{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}
.split{display:grid;grid-template-columns:minmax(0,1fr) minmax(94px,22%) minmax(0,1fr);
  align-items:start;text-align:center;padding:16px 12px 19px}
.bank{position:relative;min-width:0}
.bank:before{content:"";position:absolute;height:2px;top:18px;left:0;right:50%;background:var(--bad)}
.bank:first-child:before{left:50%;right:0}
.bank .pin{position:relative;margin:auto;max-width:100%;--tone:var(--ink)}
.bank>code{font-size:13px;font-weight:600;margin-top:6px}
.gap{color:var(--bad);font-size:12px;font-weight:600}
.gap svg{width:100%;height:38px;display:block;margin-bottom:6px}
.unsure{padding:22px 14px;color:var(--tone);background:var(--soft);border-radius:6px}
.broken{display:flex;gap:6px 12px;align-items:baseline;flex-wrap:wrap;font-size:13px;margin-top:10px}
.broken code{color:var(--bad);font-weight:650;max-width:100%}
.flight{font-size:12px;color:var(--muted);flex-wrap:wrap;margin-top:5px}
aside p{font-size:13px;color:var(--muted);margin:9px 0}
#checks{display:grid;gap:7px;margin:13px 0}
.check{border:1px solid var(--line);border-radius:6px;min-height:48px;padding:9px 12px;text-align:left;width:100%}
.check>span:first-child{display:block;min-width:0}
.check small{display:block}
.check strong{font-weight:600;font-size:13px}
.check .status{flex:none}
.groups{font:600 13px/1.5 var(--mono);color:var(--ink);margin:8px 0}
details{border-top:1px solid var(--line)}
summary{padding:11px 0;font-size:14px;font-weight:600}
summary:hover{color:var(--accent)}
summary::marker{color:var(--muted);font-size:12px}
#proof details{margin-top:11px}
details p{font-size:13px;margin:2px 0 10px}
#records details:last-child{border-bottom:1px solid var(--line)}
#records summary{padding:13px 4px}
#records summary small{margin-left:10px;font-weight:400}
table{width:100%;border-collapse:collapse;text-align:left;font-size:13px;margin:5px 0 14px;table-layout:fixed}
caption{text-align:left;font-weight:650;margin:4px 0 7px}
th,td{padding:8px 9px;vertical-align:top;border-bottom:1px solid #e0e8e8;white-space:pre-wrap}
th{background:var(--faint);color:var(--muted);font-size:12px}
tr:last-child td{border:0}
tbody tr:hover{background:#f6f9f9}
footer{padding:18px 0 24px}
@media(max-width:980px){
  .paper{padding:0 20px}
  #timeline{grid-template-columns:repeat(4,minmax(0,1fr))}
  .workspace{grid-template-columns:minmax(0,1fr) minmax(270px,.65fr)}
  article,aside{padding:16px}
}
@media(max-width:800px){
  .workspace{grid-template-columns:minmax(0,1fr)}
  aside{border:0;border-top:1px solid var(--line)}
  .headline{padding:16px 0}
  #summary div+div{padding-left:12px}
}
@media(max-width:600px){
  .paper{padding:0 12px}
  .brand strong{font-size:19px}
  .headline{gap:6px;display:grid;grid-template-columns:minmax(0,1fr)}
  #focus .line{gap:6px}
  .compare{min-height:36px}
  #pair{font-size:16px}
  #summary{grid-template-columns:repeat(2,minmax(0,1fr));row-gap:10px;margin-bottom:12px}
  #summary div:nth-child(3){padding-left:0;border-left:0}
  dd{font-size:18px}
  .totals{gap:10px;font-size:12px}
  .revision{flex-direction:column;gap:3px;padding:5px;min-height:56px}
  .status{font-size:12px}
  .workspace{margin-top:12px}
  article,aside{padding:14px}
  .route{flex-direction:column;align-items:start;padding:12px 16px 16px;min-width:0}
  .route .pin{max-width:100%}
  .edge{display:grid;grid-template-columns:39px minmax(0,1fr) auto;gap:5px;align-items:center;
    width:100%;flex:0 0 44px;text-align:left}
  .edge svg{width:44px;transform:rotate(90deg);margin-left:-7px}
  .edge code,.edge small{position:static}
  .split{grid-template-columns:minmax(0,1fr) 52px minmax(0,1fr);padding:12px 6px 16px}
  .bank .pin{padding:8px 5px;font-size:12px;gap:4px}
  .bank small{font-size:11px}
  .broken{display:grid;grid-template-columns:minmax(0,1fr)}
  table,tbody,tr,td{display:block;width:100%}
  thead{position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden}
  tr{border-top:1px solid var(--line);padding:5px 0}
  td{display:grid;grid-template-columns:30% minmax(0,1fr);gap:8px;border:0;padding:3px 0}
  td::before{content:attr(data-key);color:var(--muted);font-size:12px;white-space:normal}
}
@media print{
  body{background:white}
  .paper{padding:0}
  .workspace{display:block}
  aside{border:0}
  .diagram,.check,tr{break-inside:avoid}
  .link{display:none}
  .sign{border:1px solid var(--tone);color:var(--tone)}
  .track{overflow:visible}
  .route{min-width:0;flex-wrap:wrap}
}
"""


_SCRIPT = r"""
(() => {
  "use strict";
  const byId = id => document.getElementById(id);
  const data = JSON.parse(byId("data").textContent);
  const summary = data.summary || {}, metrics = data.metrics || {}, replay = data.replay;
  const snapshots = data.snapshots || [], checks = replay?.checks || [];
  const groups = replay?.groups || [], kept = replay?.kept || [];
  const states = {pass:"通过",fail:"断开",unknown:"未知"};
  const signs = {pass:"✓",fail:"×",unknown:"?"};
  const list = value => Array.isArray(value) ? value : [];
  const text = value => value == null || value === "" ? "无" : String(value);
  const joined = values => text(list(values).join("、"));
  const label = (map,key,other="无") => Object.prototype.hasOwnProperty.call(map,key) ? map[key] : other;
  const state = obj => ["pass","fail","unknown"].includes(obj?.state) ? obj.state : "unknown";
  const groupName = id => groups.find(row => row.id === id)?.title || text(id);
  const version = id => snapshots.findIndex(row => row.id === id);
  const first = version(summary.first_fail);
  const cacheLabel = row => label({hit:"命中",miss:"未命中",off:"关闭",none:"无"},row.cache);
  const kind = step => label({net:"同网",bridge:"许可桥接"},step.kind);
  function node(tag,cls,...children){
    const el = document.createElement(tag);
    if(cls) el.className = cls;
    for(const child of children) if(child != null && child !== false) el.append(child);
    return el;
  }
  function code(value,clip=false){
    const el = node("code",clip?"ellipsis":"",text(value));
    if(clip) el.title = text(value);
    return el;
  }
  function status(obj,count){
    const key = state(obj), sign = node("span","sign",signs[key]);
    sign.setAttribute("aria-hidden","true");
    return node("span","status "+key,sign,states[key]+(count == null ? "" : " "+count));
  }
  function action(title,fn,cls="link"){
    const el = node("button",cls,title);
    el.type = "button";
    el.addEventListener("click",fn);
    return el;
  }
  function table(title,keys,rows){
    if(!rows.length) return null;
    const result = node("table","",node("caption","",title));
    const head = node("tr");
    for(const key of keys){
      const cell = node("th","",key);
      cell.scope = "col";
      head.append(cell);
    }
    const body = node("tbody");
    for(const values of rows){
      const tr = node("tr");
      values.forEach((value,i)=>{
        const td = node("td","",value instanceof Node ? value : text(value));
        td.dataset.key = keys[i];
        tr.append(td);
      });
      body.append(tr);
    }
    result.append(node("thead","",head),body);
    return result;
  }
  function fold(title,...contents){
    return node("details","",node("summary","",title),...contents);
  }
  function fields(pairs){
    return node("div","info",...pairs.map(([key,value])=>node("span","",key+" ",code(value))));
  }
  function gapLabel(g){
    return g.first === g.last ? text(g.first) : text(g.first)+" – "+text(g.last);
  }
  function overview(){
    byId("pair").append(code(data.source),node("span","","↔"),code(data.target));
    const totals = byId("totals");
    totals.append(snapshots.length+" 版");
    for(const key of Object.keys(states)){
      const n = metrics[key] ?? snapshots.filter(row=>state(row)===key).length;
      totals.append(status({state:key},n));
    }
    const gaps = list(summary.gaps);
    const items = [
      ["首次观察失败",summary.first_fail,"fail"],
      ["首次确认断开 · 相邻两版",summary.first_break,"fail"],
      ["确认恢复",joined(summary.restored),"pass"],
      ["未知区间",joined(gaps.map(gapLabel)),"unknown"]
    ];
    for(const [key,value,tone] of items){
      byId("summary").append(node("div","",node("dt","",key),
        node("dd",text(value)==="无"?"none":tone,text(value))));
    }
    const caveats=[];
    if(summary.first_fail && summary.first_is_exact===false)
      caveats.push("无法确定最早的断开发生在哪一版。");
    if(gaps.length) caveats.push("未知版本缺少可靠证据，跨越缺口不确认断开或恢复。");
    if(caveats.length){
      byId("limits").textContent = caveats.join("");
      byId("limits").hidden = false;
    }
  }
  // Construct every drawing from the supplied ordered path or reachable sets.
  // The SVG strokes indicate relationships, never physical positions.
  function svg(tag,attrs){
    const el = document.createElementNS("http://www.w3.org/2000/svg",tag);
    for(const [key,value] of Object.entries(attrs)) el.setAttribute(key,value);
    return el;
  }
  function wire(type){
    const gap = type === "gap";
    const result = svg("svg",{viewBox:"0 0 100 20",preserveAspectRatio:"none","aria-hidden":"true",
      fill:"none",stroke:"currentColor","stroke-width":2,"stroke-linecap":"round"});
    const path = d=>result.append(svg("path",{d,"vector-effect":"non-scaling-stroke"}));
    if(gap){
      path("M0 10H35 M65 10H100 M45 15l5-10 M52 15l5-10");
    }else if(type==="bridge"){
      path("M0 10H35V5H65V15H35V10 M65 10H100");
    }else path("M0 10H100");
    return result;
  }
  function terminal(pin){
    return node("div","pin",code(pin,true));
  }
  // Some v1 reports carry physical names only for endpoints. Resolve within
  // this snapshot, never borrow an alias from another revision or a replay.
  function original(obj,pin){
    return list(obj?.endpoints).find(e=>e.pin===pin)?.physical || pin;
  }
  function rowPin(obj,step,key){
    return step[key+"_physical"] || original(obj,step[key]);
  }
  function islandPins(obj,side){
    const pins=list(side.pins), mapped=list(side.physical_pins);
    return pins.map((pin,i)=> (mapped.length===pins.length && mapped[i]) || original(obj,pin));
  }
  function islandStart(obj,side){
    const i=list(side.pins).indexOf(side.pin);
    return islandPins(obj,side)[i] || original(obj,side.pin);
  }
  function paired(physical,canonical){
    return physical===canonical ? code(canonical) :
      node("span","",code(physical),node("small","","（规范 "+text(canonical)+"）"));
  }
  function diagram(obj){
    const path = list(obj.path), islands = list(obj.islands);
    const figure = node("figure","diagram "+state(obj));
    const caption = title=>node("figcaption","",title+"　·　网表拓扑示意，非实物走线");
    if(state(obj)==="pass" && path.length){
      figure.append(caption("可达路径"));
      const route = node("div","route",terminal(rowPin(obj,path[0],"from")));
      for(const step of path){
        route.append(node("div","edge",code(step.via_physical || step.via,true),wire(step.kind),
          node("small","",kind(step))),terminal(rowPin(obj,step,"to")));
      }
      const track = node("div","track",route);
      track.tabIndex=0;
      track.setAttribute("role","group");
      track.setAttribute("aria-label","连接路径，完整网名见下方明细");
      figure.append(track);
    }else if(state(obj)==="fail" && islands.length===2){
      figure.append(caption("两侧可达范围"));
      const bank = side=>node("div","bank",terminal(islandStart(obj,side)),code(joined(side.nets),true),
        node("small","","可达 "+text(side.count)+" 个引脚"));
      figure.append(node("div","split",bank(islands[0]),node("div","gap",wire("gap"),"不连通"),bank(islands[1])));
    }else{
      const note = state(obj)==="unknown" ? "证据不足，无法判定连通性。" : "无可绘制的路径或两侧可达记录。";
      return node("p","unsure "+state(obj),note);
    }
    return figure;
  }
  function stepTable(title,steps,obj){
    return table(title,["起点","关系","网络或位号","终点"],
      list(steps).map(step=>[paired(rowPin(obj,step,"from"),step.from),kind(step),
        paired(step.via_physical || step.via,step.via),paired(rowPin(obj,step,"to"),step.to)]));
  }
  function proofDetails(obj){
    const path = list(obj.path), islands = list(obj.islands);
    if(!path.length && !islands.length) return null;
    return fold(path.length ? "逐步路径与完整网名" : "两侧可达引脚与网络",
      stepTable("路径明细",path,obj),
      table("从各端点可达的集合",["端点","数量","可达引脚","网络"],
        islands.map(side=>[paired(islandStart(obj,side),side.pin),side.count,
          paired(joined(islandPins(obj,side)),joined(side.pins)),code(joined(side.nets))])));
  }
  function interrupted(){
    const steps = list(replay?.breaks);
    if(!steps.length) return null;
    const firstStep = steps.find(s=>s.kind==="bridge") || steps[0];
    const baseline=snapshots[version(replay.from)];
    const link=[rowPin(baseline,firstStep,"from"),firstStep.via_physical || firstStep.via,
                rowPin(baseline,firstStep,"to")];
    return node("div","broken",node("strong","","重放基准路径中断 "+steps.length+" 步"),
      code(link.map(text).join(" ─ "),true),
      node("small","",kind(firstStep)+" · "+text(replay.from)+" → "+text(replay.to)));
  }
  function changes(change){
    if(!change) return node("p","meta","无可比的上一版记录。");
    const summary = change.equivalent===true ? "连接分区相同" :
      change.equivalent===false ? "连接分区有变化" : "连接分区无法比较";
    return node("div","",node("p","",summary),
      fields([["新增",joined(change.added)],["移除",joined(change.removed)],
              ["器件替换",joined(change.replaced)],["改接引脚",joined(change.rewired)]]),
      table("网络更名",["原名","新名","引脚数"],
        list(change.renamed).map(it=>[code(it.from),code(it.to),it.count])));
  }
  function changeHint(change){
    if(!change) return null;
    const notes=[];
    if(change.equivalent===true) notes.push("连接分区相同");
    for(const [label,rows] of [["替换",change.replaced],["新增",change.added],
                              ["移除",change.removed],["改接",change.rewired]]){
      if(list(rows).length) notes.push(label+" "+(rows.length<=2 ? joined(rows) : rows.length+" 项"));
    }
    const names=list(change.renamed);
    if(names.length===1) notes.push(text(names[0].from)+" → "+text(names[0].to));
    if(names.length>1) notes.push(names.length+" 个网络更名");
    if(!notes.length && change.equivalent===false) notes.push("连接分区有变化");
    if(!notes.length) return null;
    const line=node("small","ellipsis",notes.join(" · "));
    line.title=line.textContent;
    return line;
  }
  function snapshotDetails(row){
    const stats = row.stats || {};
    return fold(node("span","","本版端点、差异与输入记录",changeHint(row.change)),
      table("端点映射",["规范引脚","原始引脚","完整网名"],
        list(row.endpoints).map(e=>[code(e.pin),code(e.physical),code(e.net)])),
      changes(row.change),
      fields([["器件",stats.components],["引脚",stats.pins],["网络",stats.nets],
              ["空网络引脚",stats.floating],["桥接",stats.bridges]]),
      fields([["输入",row.input_type],["缓存",cacheLabel(row)],["耗时（毫秒）",row.elapsed_ms],
              ["判定码",row.code],["SHA-256",row.fingerprint]]));
  }
  const revisionButtons=[],checkButtons=[];
  function select(buttons,idx){
    buttons.forEach((btn,i)=>{
      btn.setAttribute("aria-pressed",String(i===idx));
      btn.tabIndex = i===(idx<0 ? 0 : idx) ? 0 : -1;
    });
  }
  function describe(obj,title,remarks,alternate){
    const heading = node("h2","",title,status(obj));
    heading.id = "proofTitle";
    const focus = byId("focus");
    focus.replaceChildren(node("div","line",heading,alternate));
    const notes = [...new Set(remarks.filter(Boolean))];
    if(notes.length) focus.append(node("p","",notes.join("　·　")));
  }
  function gapBetween(from,to){
    if(from<0 || to<=from) return "";
    const unknown=snapshots.slice(from+1,to).filter(row=>state(row)==="unknown");
    if(!unknown.length) return "";
    return unknown.length<=2 ? joined(unknown.map(row=>row.id)) : unknown.length+" 个版本";
  }
  function toVersion(idx,back=-1){
    showSnapshot(idx,back);
    const target=byId("focus").querySelector("button") || revisionButtons[idx];
    target?.focus();
  }
  function showSnapshot(idx,back=-1){
    const row = snapshots[idx];
    select(revisionButtons,idx);
    select(checkButtons,-1);
    const proof = byId("proof");
    if(!row){
      byId("focus").replaceChildren(node("h2","","无快照记录"));
      return;
    }
    let prev=idx-1;
    while(prev>=0 && state(snapshots[prev])!=="pass") prev--;
    const gap=state(row)==="fail" ? gapBetween(prev,idx) : "";
    let other;
    if(back>=0){
      other=action("回看 "+text(snapshots[back].id)+" "+states[state(snapshots[back])],
        ()=>toVersion(back),"compare");
    }else if(state(row)!=="pass" && prev>=0){
      const label=gap ? "查看缺口前路径" : "查看最后通过路径";
      other=action(label+" · "+text(snapshots[prev].id),()=>toVersion(prev,idx),"compare");
    }else if(idx!==first && first>=0){
      other=action("回看首次失败 · "+text(summary.first_fail),()=>toVersion(first),"compare");
    }
    describe(row,"快照 "+text(row.id),[row.event,row.note,row.reason],other);
    if(gap) byId("focus").append(node("p","gap-note",gap+" 未知，无法确认断开发生在哪一版。"));
    const pins = list(row.endpoints);
    const originals = pins.map(e=>{
      const alias=e.physical && e.physical!==e.pin ? "（对应 "+text(e.pin)+"）" : "";
      return node("span","",code(e.physical || e.pin),alias," · ",code(e.net,true));
    });
    proof.replaceChildren(diagram(row));
    if(pins.length) proof.append(node("div","info originals",node("strong","","原始引脚"),...originals));
    if(replay && row.id===replay.to && list(replay.breaks).length) proof.append(interrupted());
    const detail=proofDetails(row);
    if(detail) proof.append(detail);
    proof.append(snapshotDetails(row));
  }
  function checkName(ch){
    if(ch.omit!=null) return "撤回「"+groupName(ch.omit)+"」";
    if(!kept.length) return "基准组合";
    return kept.length>1 ? "同时应用 "+kept.length+" 项" : "应用保留改动";
  }
  function checkLabel(ch){
    const title = node("span","",node("strong","",checkName(ch)));
    if(state(ch)==="pass" && list(ch.path).length){
      const bridges=ch.path.filter(step=>step.kind==="bridge").map(step=>step.via_physical || step.via);
      const hint=bridges.length ? "经 "+bridges.join(" → ")+" 桥接" : "同网 "+text(ch.path[0].via);
      const line=node("small","ellipsis",hint);
      line.title=hint;
      title.append(line);
    }
    return title;
  }
  function showCheck(idx){
    const ch=checks[idx], target=version(replay.to), retained=kept.filter(id=>id!==ch.omit);
    select(revisionButtons,-1);
    select(checkButtons,idx);
    describe(ch,"重放 · "+checkName(ch),[ch.reason],
      target<0 ? null : action("查看目标快照 "+text(replay.to),()=>toVersion(target)));
    const proof=byId("proof");
    proof.replaceChildren(diagram(ch),
      fields([["基准",replay.from],["实际应用",retained.length ? joined(retained.map(groupName)) : "无"]]));
    if(ch.omit==null && list(replay.breaks).length) proof.append(interrupted());
    const detail=proofDetails(ch);
    if(detail) proof.append(detail);
  }
  function keyboard(el,buttons){
    el.addEventListener("keydown",ev=>{
      const i=buttons.indexOf(ev.target);
      if(i<0 || ev.ctrlKey || ev.altKey || ev.metaKey) return;
      const keys={ArrowRight:i+1,ArrowDown:i+1,ArrowLeft:i-1,ArrowUp:i-1,Home:0,End:buttons.length-1};
      const next=label(keys,ev.key,null);
      if(next==null) return;
      ev.preventDefault();
      const target=buttons[(next+buttons.length)%buttons.length];
      target.focus();
      target.click();
    });
  }
  function timeline(){
    const bar=byId("timeline");
    for(const [idx,row] of snapshots.entries()){
      const btn=action(code(row.id),()=>showSnapshot(idx),"revision "+state(row));
      btn.append(status(row));
      btn.setAttribute("aria-controls","proof");
      btn.title = [row.event,row.note,row.reason].filter(Boolean).join(" · ");
      revisionButtons.push(btn);
      bar.append(btn);
    }
    keyboard(bar,revisionButtons);
  }
  function replayControls(){
    const side=byId("replay");
    if(!replay){
      side.hidden=true;
      side.parentElement.classList.add("solo");
      return;
    }
    const verdict=label({verified:"已验证",inconclusive:"结论未定",unavailable:"无法重放"},replay.state,"无结论");
    side.append(node("div","replay-head",node("h2","","组合重放"),node("strong","",verdict)),
      node("div","flight",code(text(replay.from)+" → "+text(replay.to)),
        node("span","","计算 "+text(replay.trials)+" 种组合")));
    const gap=gapBetween(version(replay.from),version(replay.to));
    if(gap) side.append(node("p","gap-note",gap+" 未知。重放只比较两端，无法推断中间版本的状态。"));
    const verified=replay.state==="verified";
    if(kept.length){
      side.append(node("p","groups",(verified?"保留改动　":"候选改动　")+joined(kept.map(groupName))));
    }
    if(checks.length){
      const controls=node("div");
      controls.id="checks";
      controls.setAttribute("role","group");
      controls.setAttribute("aria-label","选取重放证据，可用方向键切换");
      for(const [idx,ch] of checks.entries()){
        const btn=action(checkLabel(ch),ev=>{
          showCheck(idx);
          if(ev.detail>0 && window.matchMedia?.("(max-width:800px)").matches)
            byId("focus").scrollIntoView?.({block:"start"});
        },"check "+state(ch));
        btn.append(status(ch));
        btn.setAttribute("aria-controls","proof");
        checkButtons.push(btn);
        controls.append(btn);
      }
      keyboard(controls,checkButtons);
      side.append(controls);
    }
    const restores=verified && kept.length>0 && checks.some(ch=>ch.omit==null && state(ch)==="fail")
      && kept.every(id=>checks.some(ch=>ch.omit===id && state(ch)==="pass"));
    if(restores){
      side.append(node("p","",kept.length===1 ? "应用这项改动后断开，撤回后连通。" :
        "这些改动共同使两端断开，单独撤回其中任一项均恢复连通。"));
    }else if(replay.reason) side.append(node("p","",replay.reason));
    if(verified) side.append(node("small","","最小性只适用于所选两版、分组与规则。其他组合也可能导致断开，未证明全局最小。"));
  }
  function records(){
    const log=byId("records");
    if(snapshots.length){
      const versions=table("按清单顺序核验",["版本","结果","事件","版本说明","判定依据","缓存","耗时（毫秒）"],
        snapshots.map(row=>[code(row.id),status(row),row.event,row.note,row.reason,cacheLabel(row),row.elapsed_ms]));
      const gaps=table("未知区间的相邻版本",["前一版","首个未知","最后未知","后一版"],
        list(summary.gaps).map(g=>[g.before,g.first,g.last,g.after]));
      log.append(fold("逐版记录与未知区间",fields([["首次失败前最近通过",summary.last_pass]]),versions,gaps));
    }
    if(replay){
      const steps=stepTable("基准通过路径中，在目标版中断的连接",replay.breaks,snapshots[version(replay.from)]);
      const detail=table("改动分组",["编号","是否保留","改动","明细","引脚"],
        groups.map(g=>[g.id,kept.includes(g.id)?"保留":"未保留",g.title,g.detail,code(joined(g.pins))]));
      const trace=table("实际计算的组合",["应用组","结果","判定码","依据"],
        list(replay.trace).map(ch=>[code(joined(ch.applied)),status(ch),ch.code,ch.reason]));
      log.append(fold("中断位置、改动分组与重放记录",
        node("p","",text(replay.reason)),steps,detail,trace));
    }
    const bridges=table("允许作为导线的器件",["位号","原始脚号","限定料号"],
      list(data.bridges).map(b=>[code(b.ref),code(joined(b.pins)),code(b.part)]));
    const rule=label({strict:"严格核对",reviewed_refs:"已复核位号"},data.identity);
    const empty=label({unknown:"无法判定",isolated:"独立孤点"},data.empty_net);
    const run=metrics.elapsed_ms==null ? "" : "导出尝试 "+text(metrics.exports)+" 次 · 缓存命中 "+
      text(metrics.cache_hits)+" 次 · "+metrics.elapsed_ms+" 毫秒";
    log.append(fold(node("span","","判定规则与运行统计",node("small","",run)),
      fields([["端点身份",rule],["空网络",empty],["快照",metrics.snapshots ?? snapshots.length],
              ["实际导出尝试",metrics.exports],["缓存命中",metrics.cache_hits],["总耗时（毫秒）",metrics.elapsed_ms]]),
      bridges || node("p","","无获准桥接的器件。"),
      replay ? null : node("p","","本次未请求组合重放。")));
  }
  overview();
  timeline();
  replayControls();
  records();
  // Open an exact version selected in the showcase. Unlinked reports
  // and unknown fragments keep the first-failure default.
  const requested = location.hash.startsWith("#snapshot=")
    ? snapshots.findIndex(r => "#snapshot=" + encodeURIComponent(r.id) === location.hash)
    : -1;
  showSnapshot(requested >= 0 ? requested : first >= 0 ? first : 0);
  byId("app").hidden=false;
})();
"""
