#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 OPUS 导出的 XML 光谱文件转换成一个可交互的 HTML 页面。

用法：
    python scripts/opus_to_html.py <文件.xml 或 目录> [--out 页面.html | --out-dir 输出目录]

生成的 HTML 是自包含的：数据、脚本、样式都在这一个文件里，双击就能用浏览器打开，
不联网，也不用安装任何东西。

页面能做的事：
- 看光谱曲线：滚轮缩放、拖动平移、双击复位
- 鼠标悬停显示最近的点；点击把点钉住，右侧列出所有钉住的点，可复制
- 一键寻峰（峰或谷），点击结果钉到图上
- 几个数据块归一化后叠在一起对比
- 把当前数据块导出成 CSV
- 查看所有参数块：三字母缩写旁边有中文说明，可以筛选

安全：页面里嵌入了来自 XML 的文字（样品名、操作员、路径……），这些内容不可信。
所以数据以 JSON 形式放进 <script type="application/json">，< > & 一律写成 \\uXXXX，
页面脚本只用 textContent 写文字，不拼接 HTML。
"""
import argparse
import html as html_mod
import json
import os
import sys
import webbrowser
from pathlib import Path
from urllib.parse import quote

from opus_xml import PARAM_LABELS, OpusXml, OpusXmlError, find_xml_files, normalized_path, parse_file

GENERATOR = "opus-xml-viewer"
_VIEWER_DIR = Path(__file__).resolve().with_name("viewer")
_INF = float("inf")
ENCODING_LABELS = {"base64": "Base64", "text": "十进制文本", "empty": "空块"}


# ---------------------------------------------------------------- 写文件

def write_html_file(path, text):
    """把页面写到指定路径并返回绝对路径。只允许写 .html，路径不能包含 ..。"""
    target = normalized_path(path)
    if target.suffix.lower() != ".html":
        raise OpusXmlError("只能写出 .html 文件，收到的是: " + target.name)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return str(target)


# ---------------------------------------------------------------- 数据嵌页面

def _num(v):
    """数值写成简短的 JSON 数字（9 位有效数字足以无损表示 float32）。NaN / Inf 不是合法 JSON，写成 null。"""
    if v != v or v == _INF or v == -_INF:
        return "null"
    return repr(float(format(v, ".9g")))


def _array(values):
    return "[" + ",".join(_num(v) for v in values) + "]"


def _json_text(obj):
    return json.dumps(obj, ensure_ascii=False)


def _safe_for_script_tag(text):
    """把 JSON 文本安全地放进 <script> 标签：< > & 和两个行分隔符一律写成 \\uXXXX。

    这样文件里哪怕有 "</script>" 这样的文字，也不会提前结束标签。
    """
    return (text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def _finite(values):
    return [v for v in values if v == v and v != _INF and v != -_INF]


def _payload(doc):
    """解析结果 -> JSON 文本。数据块的 x、y 数组单独拼，用简短的数字写法。"""
    blocks = []
    for tag, sp in doc.spectra:
        finite = _finite(sp.y)
        meta = {"key": tag, "label": sp.label, "ylabel": sp.ylabel or "", "xunit": sp.x_unit,
                "encoding": sp.encoding, "n": len(sp.x), "x0": sp.x[0], "x1": sp.x[-1],
                "dx": sp.x_step if sp.x_step is not None else 0,
                "ymin": min(finite) if finite else None, "ymax": max(finite) if finite else None,
                "note": sp.note}
        head = _json_text(meta)
        blocks.append(head[:-1] + ',"x":' + _array(sp.x) + ',"y":' + _array(sp.y) + "}")
    params = [{"block": name, "label": doc.labels.get(name, ""),
               "rows": [[key, PARAM_LABELS.get(key, ""), value] for key, value in table.items()]}
              for name, table in doc.params.items()]
    return ('{"generator":' + _json_text(GENERATOR) +
            ',"file":' + _json_text(os.path.basename(doc.path)) +
            ',"blocks":[' + ",".join(blocks) + ']' +
            ',"params":' + _json_text(params) +
            ',"others":' + _json_text([[tag, doc.labels[tag]] for tag in doc.others]) +
            ',"key_params":' + _json_text(list(doc.key_params().items())) +
            ',"warnings":' + _json_text(doc.warnings) + '}')


_PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
/*__CSS__*/
</style>
</head>
<body>
<header>
  <div class="brand">OPUS XML 光谱查看器</div>
  <div class="fname" id="file-name"></div>
  <div class="sub" id="file-sub"></div>
</header>
<main>
  <section class="left">
    <div class="tabs" id="tabs"></div>
    <div class="block-meta" id="block-meta"></div>
    <div class="legend" id="legend"></div>
    <div class="chart-wrap"><canvas id="chart"></canvas></div>
    <div class="chart-foot">
      <label class="chk"><input type="checkbox" id="overlay"> 归一化叠加全部数据块</label>
      <span class="hint">滚轮缩放 · 拖动平移 · 双击复位 · 点击钉住数据点 · ← → 逐点移动</span>
    </div>
    <div class="tools">
      <button id="peaks-btn" type="button">寻峰</button>
      <select id="peak-mode" title="找极大值还是极小值"><option value="peak">峰</option><option value="valley">谷</option></select>
      <label>数量 <input id="peak-count" type="number" min="1" max="200" value="10"></label>
      <label>窗口 <input id="peak-win" type="number" min="1" max="500" value="5" title="左右各比较多少个点"></label>
      <button id="csv-btn" type="button">导出当前数据块 CSV</button>
      <span id="status" class="status"></span>
    </div>
  </section>
  <aside class="side">
    <div class="panel">
      <h3>数据点 <span class="muted" id="point-block"></span></h3>
      <table class="kv" id="readout"></table>
    </div>
    <div class="panel">
      <h3>钉住的点 <span class="muted" id="marker-count"></span>
        <button id="marker-copy" type="button" class="link">复制</button>
        <button id="marker-clear" type="button" class="link">清空</button></h3>
      <ol id="markers"></ol>
    </div>
    <div class="panel">
      <h3>寻峰结果 <span class="muted" id="peak-count-label"></span></h3>
      <ol id="peaks"></ol>
    </div>
  </aside>
</main>
<section class="params">
  <div class="params-head">
    <h3>参数 <span class="muted" id="param-count"></span></h3>
    <input id="filter" type="search" placeholder="筛选：缩写、中文说明或值，例如 RES、分辨率">
  </div>
  <div id="file-info"></div>
  <div id="others"></div>
  <div id="groups"></div>
</section>
<div class="warn" id="warnings" hidden></div>
<footer>由 opus-xml-viewer 生成 · 单文件、离线可用 · 日期按文件里的写法原样显示</footer>
<script type="application/json" id="opus-data">__PAYLOAD__</script>
<script>
/*__JS__*/
</script>
</body>
</html>
"""


def build_page(doc, title=None):
    """一个 XML 文件 -> 自包含的 HTML 页面文本。"""
    try:
        css = (_VIEWER_DIR / "viewer.css").read_text(encoding="utf-8")
        js = (_VIEWER_DIR / "viewer.js").read_text(encoding="utf-8")
    except OSError as e:
        raise OpusXmlError("读不到页面资源 viewer/viewer.css 或 viewer/viewer.js: " + str(e)) from None
    name = os.path.basename(doc.path)
    page_title = html_mod.escape(title or name + " · OPUS 光谱查看器")
    # 顺序有讲究：来自 XML 的数据最后放进去，它不会被再当作模板扫描
    return (_PAGE.replace("/*__CSS__*/", css).replace("/*__JS__*/", js)
            .replace("__TITLE__", page_title)
            .replace("__PAYLOAD__", _safe_for_script_tag(_payload(doc))))


# ---------------------------------------------------------------- 批量索引页

_INDEX_CSS = """body{margin:0;padding:24px;font:14px/1.5 system-ui,"Microsoft YaHei","Segoe UI",sans-serif;color:#1f2328;background:#f6f8fa}
h1{font-size:20px;margin:0 0 4px}
p{margin:0 0 16px;color:#667085}
table{border-collapse:collapse;background:#fff;width:100%}
th,td{border:1px solid #d9dee5;padding:6px 10px;text-align:left;vertical-align:top}
th{background:#eef1f5;white-space:nowrap}
td.n{font-family:Consolas,"Courier New",monospace;word-break:break-all}
td:first-child{white-space:nowrap}
a{color:#1f6feb}
tr.bad td{background:#fff8e6}
.mono{font-family:Consolas,"Courier New",monospace}
"""


def _fmt(v):
    return "—" if v is None else format(v, ".6g")


def build_index(entries, title=None):
    """批量模式的首页：一张表，每行一个 XML 文件，点文件名打开它的页面。"""
    esc = html_mod.escape
    good, bad = [], []
    for e in entries:
        if not e["ok"]:
            bad.append('<tr class="bad"><td class="n">{}</td><td colspan="6">{}</td></tr>'.format(
                esc(e["name"]), esc(e["error"])))
            continue
        f = e["first"]
        first = "—"
        if f:
            first = "{}：{} 点，{} → {} {}，{} ~ {}".format(
                esc(f["label"]), f["points"], _fmt(f["x0"]), _fmt(f["x1"]), esc(f["xunit"]),
                _fmt(f["ymin"]), _fmt(f["ymax"]))
        rows = ('<tr><td class="n"><a href="{}">{}</a></td><td>{}</td><td>{}</td><td>{}</td>'
                '<td>{}</td><td>{}</td><td>{}</td></tr>').format(
            esc(quote(e["html_name"], safe="")), esc(e["name"]), esc(e["sample"]), esc(e["date"]),
            esc(e["time"]), e["n_blocks"], first, esc("；".join(e["warnings"])))
        good.append(rows)
    ok_n = sum(1 for e in entries if e["ok"])
    head = "<tr><th>文件</th><th>样品名</th><th>测量日期</th><th>测量时间</th><th>数据块数</th><th>第一个数据块</th><th>备注</th></tr>"
    return """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>{css}</style>
</head>
<body>
<h1>OPUS XML 光谱索引</h1>
<p>共 {total} 个文件，成功 {ok} 个，失败 {bad_n} 个。点文件名打开单个光谱页面；日期按文件里的写法原样显示。</p>
<table>
{head}
{rows}
</table>
{bad_section}
<footer>由 opus-xml-viewer 生成</footer>
</body>
</html>
""".format(title=esc(title or "OPUS XML 光谱索引"), css=_INDEX_CSS, total=len(entries), ok=ok_n,
           bad_n=len(entries) - ok_n, head=head, rows="\n".join(good),
           bad_section='<h2>读不了的文件</h2><table>\n' + head + "\n" + "\n".join(bad) + "\n</table>" if bad else "")


# ---------------------------------------------------------------- 结果摘要

def _describe(doc, page):
    blocks = []
    for tag, sp in doc.spectra:
        finite = _finite(sp.y)
        blocks.append({"key": tag, "label": sp.label, "points": len(sp.x),
                       "x_start": sp.x[0], "x_end": sp.x[-1], "x_step": sp.x_step, "x_unit": sp.x_unit,
                       "y_label": sp.ylabel, "y_min": min(finite) if finite else None,
                       "y_max": max(finite) if finite else None, "encoding": sp.encoding, "note": sp.note})
    return {"source": doc.path, "ok": True, "html": page, "blocks": blocks,
            "parameter_blocks": len(doc.params), "parameters": sum(len(t) for t in doc.params.values()),
            "unparsed_blocks": list(doc.others),
            "key_params": doc.key_params(), "warnings": list(doc.warnings)}


def _index_entry(doc, page):
    key = doc.key_params()
    first = None
    if doc.spectra:
        tag, sp = doc.spectra[0]
        finite = _finite(sp.y)
        first = {"label": sp.label, "points": len(sp.x), "x0": sp.x[0], "x1": sp.x[-1], "xunit": sp.x_unit,
                 "ymin": min(finite) if finite else None, "ymax": max(finite) if finite else None}
    return {"name": os.path.basename(doc.path), "html_name": os.path.basename(page), "ok": True,
            "sample": key.get("样品名", ""), "date": key.get("测量日期", ""), "time": key.get("测量时间", ""),
            "n_blocks": len(doc.spectra), "first": first, "warnings": list(doc.warnings)}


def _unique_name(used, name):
    stem, suffix = os.path.splitext(name)
    k = used.get(name.lower(), 0)
    used[name.lower()] = k + 1
    return name if k == 0 else "{}-{}{}".format(stem, k + 1, suffix)


def _print_summary(summary):
    if summary["index"]:
        print("索引页：{}".format(summary["index"]))
    batch = summary["index"] is not None
    for r in summary["files"]:
        name = os.path.basename(r["source"])
        if not r["ok"]:
            print("✗ {}  {}".format(name, r["error"]))
            continue
        if batch:  # 批量模式每个文件一行，详细信息都在索引页和各页面上
            print("✓ {}  →  {}  （{} 个数据块，{} 项参数）".format(
                name, os.path.basename(r["html"]), len(r["blocks"]), r["parameters"]))
            continue
        if r["html"]:
            print("页面：{}".format(r["html"]))
        print("✓ {}".format(name))
        for b in r["blocks"]:
            print("  - {} {}：{} 点，{} → {} {}，步长 {}，{} ~ {}（{}）".format(
                b["label"], b["key"], b["points"], _fmt(b["x_start"]), _fmt(b["x_end"]), b["x_unit"],
                _fmt(b["x_step"]), _fmt(b["y_min"]), _fmt(b["y_max"]), ENCODING_LABELS.get(b["encoding"], b["encoding"])))
        print("  参数 {} 组，共 {} 项".format(r["parameter_blocks"], r["parameters"]))
    print("成功 {} 个，失败 {} 个".format(summary["ok"], summary["failed"]))


def _parse_exts(text):
    return tuple(e.strip() if e.strip().startswith(".") else "." + e.strip() for e in text.split(",") if e.strip()) or (".xml",)


# ---------------------------------------------------------------- 命令行

def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(
        prog="opus_to_html.py",
        description="把 OPUS 导出的 XML 光谱文件转换成可交互的单文件 HTML 页面")
    ap.add_argument("input", help="OPUS 导出的 XML 文件，或包含这类文件的目录")
    ap.add_argument("--out", help="单个文件的输出页面（.html）。不给的话写到当前目录的 <文件名>.html")
    ap.add_argument("--out-dir", help="批量模式的输出目录：每个 XML 一个页面，外加一个 index.html。目录输入时默认写到 ./opus_html")
    ap.add_argument("--ext", default=".xml", help="目录模式下认哪些扩展名，逗号分隔（默认 .xml）")
    ap.add_argument("--no-recursive", action="store_true", help="目录模式不递归子目录")
    ap.add_argument("--title", help="页面标题")
    ap.add_argument("--json", action="store_true", help="用 JSON 打印结果摘要（给 Agent 读）")
    ap.add_argument("--info", action="store_true", help="只打印 JSON 摘要，不生成 HTML")
    ap.add_argument("--open", action="store_true", help="生成后用默认浏览器打开")
    args = ap.parse_args(argv)
    try:
        sources, walk_errors = find_xml_files(args.input, extensions=_parse_exts(args.ext),
                                              recursive=not args.no_recursive)
        summary = _convert(args, sources, walk_errors)
    except OpusXmlError as e:
        if args.json or args.info:
            print(json.dumps({"tool": GENERATOR, "ok": False, "error": str(e)}, ensure_ascii=False))
        else:
            print("错误: " + str(e), file=sys.stderr)
        return 1
    if args.json or args.info:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        _print_summary(summary)
    if args.open and not args.info:
        target = Path(summary["index"] or summary["html"][0])
        webbrowser.open(target.resolve().as_uri())
    return 0 if summary["ok"] else 1


def _convert(args, sources, walk_errors):
    if not sources:
        raise OpusXmlError("在 {} 下没有找到 XML 文件".format(args.input))
    if not args.info:
        if args.out and args.out_dir:
            raise OpusXmlError("--out 和 --out-dir 只能指定一个")
        if args.out and len(sources) > 1:
            raise OpusXmlError("--out 只能转换单个文件；这里找到了 {} 个 XML，批量转换请用 --out-dir".format(len(sources)))
        if not args.out and not args.out_dir:
            if len(sources) == 1:
                args.out = Path(sources[0]).stem + ".html"
            else:
                args.out_dir = "opus_html"
    results, entries, used = [], [], {}
    index_path = None
    for src in sources:
        try:
            doc = parse_file(src)
        except OpusXmlError as e:
            results.append({"source": src, "ok": False, "error": str(e)})
            if not args.info:
                entries.append({"name": os.path.basename(src), "ok": False, "error": str(e)})
            continue
        page = None
        if not args.info:
            if args.out:
                page = args.out
            else:
                page = os.path.join(args.out_dir, _unique_name(used, Path(src).stem + ".html"))
            page = write_html_file(page, build_page(doc, args.title))
        results.append(_describe(doc, page))
        if not args.info:                      # --info 不生成页面，也就没有索引页
            entries.append(_index_entry(doc, page))
    if args.out_dir:
        index_path = write_html_file(os.path.join(args.out_dir, "index.html"), build_index(entries, args.title))
    return {"tool": GENERATOR, "input": os.path.abspath(os.fspath(args.input)),
            "html": [r["html"] for r in results if r.get("html")], "index": index_path,
            "ok": sum(1 for r in results if r["ok"]), "failed": sum(1 for r in results if not r["ok"]),
            "unreadable_dirs": walk_errors, "files": results}


if __name__ == "__main__":
    sys.exit(main())
