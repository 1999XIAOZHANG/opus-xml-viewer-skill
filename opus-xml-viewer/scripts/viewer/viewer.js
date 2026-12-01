/* OPUS XML 光谱查看器的页面脚本，由 opus_to_html.py 内嵌到生成的 HTML 里。
   数据放在 id 为 opus-data 的 JSON 脚本块里（application/json 类型，不会被执行）。
   来自 XML 文件的文字（样品名、操作员、路径……）一律用 textContent 写进页面，不拼接 HTML。 */
(function () {
  "use strict";

  var DATA = JSON.parse(document.getElementById("opus-data").textContent);
  var BLOCKS = DATA.blocks;
  var COLORS = ["#1f6feb", "#e07b00", "#2a9d5c", "#c23b84", "#7a5cc5", "#8a6d3b"];
  var PAD = { l: 72, r: 20, t: 18, b: 44 };
  var CHART_HEIGHT = 440;
  var MAX_MARKERS = 20;
  var FONT = "12px system-ui, 'Microsoft YaHei', sans-serif";

  var state = {
    active: 0,       // 当前数据块在 BLOCKS 里的序号
    overlay: false,  // true 时把所有数据块各自归一化后叠在一起
    view: null,      // 当前显示的横轴范围 [lo, hi]，null 表示全程
    hover: null,     // 鼠标下最近的点 {b, i}
    drag: null,      // 拖动平移的状态
    markers: [],     // 钉住的点 [{b, i}]
    selected: -1,    // 选中的钉住的点（方向键移动它）
    peaks: null      // 寻峰结果 [{b, i}]，null 表示当前数据块还没寻峰
  };
  var yScale = { lo: 0, hi: 1, norm: false, ranges: [] };

  BLOCKS.forEach(function (b, k) { b.idx = k; });

  // ---------------------------------------------------------------- 小工具

  function $(id) { return document.getElementById(id); }

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }

  // 数字显示：最多 7 位有效数字，去掉末尾多余的 0
  function fmt(v) {
    if (typeof v !== "number" || !isFinite(v)) return "—";
    return String(Number(v.toPrecision(7)));
  }

  function safeName(s) {
    return String(s).replace(/[\\\/:*?"<>|]/g, "_");
  }

  function flash(text) {
    $("status").textContent = text;
    clearTimeout(flash.timer);
    flash.timer = setTimeout(function () { $("status").textContent = ""; }, 2500);
  }

  // ---------------------------------------------------------------- 画布与坐标

  var canvas = $("chart");
  var ctx = canvas.getContext("2d");
  var W = 0, H = 0;

  function resize() {
    W = Math.max(320, canvas.parentNode.clientWidth - 12);
    H = CHART_HEIGHT;
    var dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    canvas.style.width = W + "px";
    canvas.style.height = H + "px";
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    draw();
  }

  function plotW() { return W - PAD.l - PAD.r; }
  function plotH() { return H - PAD.t - PAD.b; }

  // 红外光谱的习惯是高波数在左：横轴起始值大于结束值时，把图反过来画
  function reversed() {
    var b = BLOCKS[state.active];
    return b.n > 1 && b.x[0] > b.x[b.n - 1];
  }

  function visibleBlocks() { return state.overlay ? BLOCKS : [BLOCKS[state.active]]; }

  function fullRange() {
    var lo = Infinity, hi = -Infinity;
    visibleBlocks().forEach(function (b) {
      lo = Math.min(lo, b.x[0], b.x[b.n - 1]);
      hi = Math.max(hi, b.x[0], b.x[b.n - 1]);
    });
    if (!(hi > lo)) hi = lo + 1;
    return [lo, hi];
  }

  function viewRange() { return state.view || fullRange(); }

  function xToPx(x) {
    var v = viewRange(), t = (x - v[0]) / (v[1] - v[0]);
    if (reversed()) t = 1 - t;
    return PAD.l + t * plotW();
  }

  function pxToX(px) {
    var v = viewRange(), t = (px - PAD.l) / plotW();
    if (reversed()) t = 1 - t;
    return v[0] + t * (v[1] - v[0]);
  }

  function yToPx(y) { return PAD.t + (yScale.hi - y) / (yScale.hi - yScale.lo) * plotH(); }

  function valueAt(b, i) {
    var v = b.y[i];
    return typeof v === "number" && isFinite(v) ? v : null;
  }

  function nearestIndex(b, x) {
    if (b.n === 1 || b.dx === 0) return 0;
    return Math.max(0, Math.min(b.n - 1, Math.round((x - b.x0) / b.dx)));
  }

  // 数据块落在某个横轴范围内的点序号区间 [i0, i1]；一个点都没有时返回 [1, 0]
  function indexRange(b, range) {
    var v = range || viewRange();
    if (b.n === 1 || b.dx === 0) return (b.x[0] >= v[0] && b.x[0] <= v[1]) ? [0, 0] : [1, 0];
    var a = (v[0] - b.x0) / b.dx, c = (v[1] - b.x0) / b.dx;
    if (a > c) { var t = a; a = c; c = t; }
    var i0 = Math.max(0, Math.ceil(a - 1e-9)), i1 = Math.min(b.n - 1, Math.floor(c + 1e-9));
    return i1 < i0 ? [1, 0] : [i0, i1];
  }

  function computeY() {
    var vis = visibleBlocks(), lo = Infinity, hi = -Infinity, ranges = [];
    yScale.norm = state.overlay && vis.length > 1;
    vis.forEach(function (b) {
      var r = indexRange(b), blo = Infinity, bhi = -Infinity;
      for (var i = r[0]; i <= r[1]; i++) {
        var v = valueAt(b, i);
        if (v === null) continue;
        if (v < blo) blo = v;
        if (v > bhi) bhi = v;
      }
      if (blo === Infinity) { blo = 0; bhi = 1; }
      ranges.push([blo, bhi]);
      if (yScale.norm) { lo = Math.min(lo, 0); hi = Math.max(hi, 1); }
      else { lo = Math.min(lo, blo); hi = Math.max(hi, bhi); }
    });
    if (lo === Infinity) { lo = 0; hi = 1; }
    if (hi === lo) hi = lo + 1;
    var margin = (hi - lo) * 0.06;
    yScale.lo = lo - margin;
    yScale.hi = hi + margin;
    yScale.ranges = ranges;
  }

  function normalized(v, b) {
    var own = yScale.ranges[state.overlay ? b.idx : 0];
    return (v - own[0]) / ((own[1] - own[0]) || 1);
  }

  function setView(v) {
    var full = fullRange(), span = v[1] - v[0];
    var minSpan = Math.max(Math.abs(BLOCKS[state.active].dx) * 5, (full[1] - full[0]) / 2000);
    if (span >= full[1] - full[0]) { state.view = null; return; }
    if (span < minSpan) return;
    if (v[0] < full[0]) v = [full[0], full[0] + span];
    if (v[1] > full[1]) v = [full[1] - span, full[1]];
    state.view = v;
  }

  // ---------------------------------------------------------------- 绘图

  function draw() {
    ctx.clearRect(0, 0, W, H);
    ctx.font = FONT;
    if (!BLOCKS.length) {
      ctx.fillStyle = "#667085";
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      ctx.fillText("这个文件里没有可显示的数据块", PAD.l, H / 2);
      return;
    }
    computeY();
    drawAxes();
    var vis = visibleBlocks();
    for (var k = 0; k < vis.length; k++) drawSeries(vis[k], COLORS[k % COLORS.length]);
    drawPeaks();
    drawMarkers();
    drawHover();
  }

  function niceStep(range, target) {
    var raw = range / target, mag = Math.pow(10, Math.floor(Math.log(raw) / Math.LN10)), r = raw / mag;
    return (r < 1.5 ? 1 : r < 3.5 ? 2 : r < 7.5 ? 5 : 10) * mag;
  }

  function makeTicks(lo, hi, target) {
    var step = niceStep(hi - lo, target), out = [];
    for (var k = Math.ceil(lo / step - 1e-9); k * step <= hi + step * 1e-9 && out.length < 60; k++) out.push(k * step);
    return { vals: out, dec: Math.max(0, -Math.floor(Math.log(step) / Math.LN10 + 1e-9)) };
  }

  function drawAxes() {
    var v = viewRange(), x0 = PAD.l, y0 = PAD.t, w = plotW(), h = plotH();
    var tx = makeTicks(v[0], v[1], 8), ty = makeTicks(yScale.lo, yScale.hi, 5);
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(x0, y0, w, h);
    ctx.strokeStyle = "#e6e9ee";
    ctx.lineWidth = 1;
    tx.vals.forEach(function (t) {
      var px = Math.round(xToPx(t)) + 0.5;
      ctx.beginPath(); ctx.moveTo(px, y0); ctx.lineTo(px, y0 + h); ctx.stroke();
    });
    ty.vals.forEach(function (t) {
      var py = Math.round(yToPx(t)) + 0.5;
      ctx.beginPath(); ctx.moveTo(x0, py); ctx.lineTo(x0 + w, py); ctx.stroke();
    });
    ctx.strokeStyle = "#c9d0d8";
    ctx.strokeRect(x0 + 0.5, y0 + 0.5, w - 1, h - 1);
    ctx.fillStyle = "#444c56";
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    tx.vals.forEach(function (t) { ctx.fillText(t.toFixed(tx.dec), xToPx(t), y0 + h + 6); });
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    ty.vals.forEach(function (t) { ctx.fillText(t.toFixed(ty.dec), x0 - 8, yToPx(t)); });
    var b = BLOCKS[state.active];
    ctx.fillStyle = "#667085";
    ctx.textAlign = "center";
    ctx.textBaseline = "alphabetic";
    ctx.fillText(b.xunit || "", x0 + w / 2, H - 6);
    ctx.save();
    ctx.translate(14, y0 + h / 2);
    ctx.rotate(-Math.PI / 2);
    ctx.textBaseline = "middle";
    ctx.fillText(yScale.norm ? "归一化强度" : (b.ylabel || ""), 0, 0);
    ctx.restore();
  }

  function drawSeries(b, color) {
    var r = indexRange(b), count = r[1] - r[0] + 1;
    if (count <= 0) return;
    var stride = Math.max(1, Math.floor(count / (plotW() * 3)));
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.5;
    ctx.lineJoin = "round";
    ctx.beginPath();
    var open = false;
    function point(i) {
      var v = valueAt(b, i);
      if (v === null) {
        if (open) { ctx.stroke(); ctx.beginPath(); open = false; }
        return;
      }
      if (yScale.norm) v = normalized(v, b);
      var px = xToPx(b.x[i]), py = yToPx(v);
      if (open) ctx.lineTo(px, py); else { ctx.moveTo(px, py); open = true; }
    }
    for (var i = r[0]; i <= r[1]; i += stride) point(i);
    point(r[1]);
    if (open) ctx.stroke();
  }

  function drawPeaks() {
    if (!state.peaks || !state.peaks.length) return;
    ctx.fillStyle = "#b54708";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    var up = $("peak-mode").value === "peak";
    state.peaks.forEach(function (p) {
      var b = BLOCKS[p.b], v = valueAt(b, p.i);
      if (v === null) return;
      if (yScale.norm) v = normalized(v, b);
      ctx.fillText(up ? "▲" : "▼", xToPx(b.x[p.i]), yToPx(v) + (up ? -10 : 10));
    });
  }

  function markerVisible(m) { return state.overlay || m.b === state.active; }

  function drawMarkers() {
    ctx.font = "bold 12px " + FONT;
    state.markers.forEach(function (m, k) {
      if (!markerVisible(m)) return;
      var b = BLOCKS[m.b], v = valueAt(b, m.i);
      if (v === null) return;
      var px = xToPx(b.x[m.i]);
      if (px < PAD.l - 1 || px > PAD.l + plotW() + 1) return;
      if (yScale.norm) v = normalized(v, b);
      var py = yToPx(v);
      ctx.beginPath();
      ctx.arc(px, py, 5, 0, Math.PI * 2);
      ctx.fillStyle = COLORS[m.b % COLORS.length];
      ctx.fill();
      ctx.lineWidth = 2;
      ctx.strokeStyle = k === state.selected ? "#111111" : "#ffffff";
      ctx.stroke();
      ctx.fillStyle = "#111111";
      ctx.textAlign = "left";
      ctx.textBaseline = "bottom";
      ctx.fillText(String(k + 1), px + 7, py - 4);
    });
  }

  function drawHover() {
    var h = state.hover;
    if (!h || !markerVisible(h)) return;
    var b = BLOCKS[h.b], v = valueAt(b, h.i);
    if (v === null) return;
    var px = xToPx(b.x[h.i]);
    ctx.save();
    ctx.setLineDash([4, 4]);
    ctx.strokeStyle = "#98a2b3";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(px + 0.5, PAD.t);
    ctx.lineTo(px + 0.5, PAD.t + plotH());
    ctx.stroke();
    ctx.restore();
    if (yScale.norm) v = normalized(v, b);
    ctx.beginPath();
    ctx.arc(px, yToPx(v), 7, 0, Math.PI * 2);
    ctx.strokeStyle = COLORS[h.b % COLORS.length];
    ctx.lineWidth = 2;
    ctx.stroke();
  }

  // ---------------------------------------------------------------- 鼠标与键盘

  function posOf(e) {
    var r = canvas.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  }

  function insidePlot(p) {
    return p.x >= PAD.l && p.x <= PAD.l + plotW() && p.y >= PAD.t && p.y <= PAD.t + plotH();
  }

  // 离鼠标最近的点；叠加模式下在所有数据块里找，否则只看当前数据块
  function nearestPoint(p) {
    var best = null, bestD = Infinity, x = pxToX(p.x);
    visibleBlocks().forEach(function (b) {
      var i = nearestIndex(b, x), v = valueAt(b, i);
      if (v === null) return;
      if (yScale.norm) v = normalized(v, b);
      var dx = xToPx(b.x[i]) - p.x, dy = yToPx(v) - p.y, d = dx * dx + dy * dy;
      if (d < bestD) { bestD = d; best = { b: b.idx, i: i }; }
    });
    return best;
  }

  canvas.addEventListener("mousemove", function (e) {
    var p = posOf(e);
    if (state.drag) {
      var d = state.drag, span = d.view[1] - d.view[0];
      var shift = -(p.x - d.x0) / plotW() * span * (reversed() ? -1 : 1);
      setView([d.view[0] + shift, d.view[1] + shift]);
      d.moved = Math.max(d.moved, Math.abs(p.x - d.x0) + Math.abs(p.y - d.y0));
      draw();
      return;
    }
    if (!BLOCKS.length) return;
    state.hover = insidePlot(p) ? nearestPoint(p) : null;
    updateReadout();
    draw();
  });

  canvas.addEventListener("mouseleave", function () {
    if (state.drag) return;
    state.hover = null;
    updateReadout();
    draw();
  });

  canvas.addEventListener("mousedown", function (e) {
    if (!BLOCKS.length) return;
    var p = posOf(e);
    state.drag = { x0: p.x, y0: p.y, view: viewRange().slice(), moved: 0 };
    e.preventDefault();
  });

  window.addEventListener("mouseup", function (e) {
    var d = state.drag;
    if (!d) return;
    state.drag = null;
    if (d.moved < 4) {  // 没有拖动，当作点击：钉住最近的点（已经钉住的则取消）
      var p = posOf(e);
      if (insidePlot(p)) toggleMarker(nearestPoint(p));
    }
  });

  canvas.addEventListener("wheel", function (e) {
    if (!BLOCKS.length) return;
    e.preventDefault();
    var x = pxToX(posOf(e).x), v = viewRange(), f = e.deltaY > 0 ? 1.25 : 0.8;
    setView([x - (x - v[0]) * f, x + (v[1] - x) * f]);
    draw();
  }, { passive: false });

  canvas.addEventListener("dblclick", function () {
    state.view = null;
    draw();
  });

  document.addEventListener("keydown", function (e) {
    var t = e.target.tagName;
    if (t === "INPUT" || t === "SELECT" || t === "TEXTAREA") return;
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    if (!state.markers.length) return;
    e.preventDefault();
    var k = state.selected >= 0 && state.selected < state.markers.length ? state.selected : state.markers.length - 1;
    var m = state.markers[k], b = BLOCKS[m.b];
    // 序号增大的方向就是图上从左到右的方向，横轴反过来画时也是这样
    m.i = Math.max(0, Math.min(b.n - 1, m.i + (e.key === "ArrowRight" ? 1 : -1)));
    showPoint(m);
    renderMarkers();
    updateHash();
    draw();
  });

  // ---------------------------------------------------------------- 钉住的点

  function markerText(m) {
    var b = BLOCKS[m.b];
    return fmt(b.x[m.i]) + "  " + fmt(b.y[m.i]) + "  " + b.key;
  }

  function toggleMarker(pt) {
    if (!pt) return;
    for (var k = 0; k < state.markers.length; k++) {
      if (state.markers[k].b === pt.b && state.markers[k].i === pt.i) {
        state.markers.splice(k, 1);
        state.selected = state.markers.length ? Math.min(k, state.markers.length - 1) : -1;
        renderMarkers();
        updateHash();
        draw();
        return;
      }
    }
    addMarker(pt);
  }

  function addMarker(pt) {
    var exists = state.markers.some(function (m) { return m.b === pt.b && m.i === pt.i; });
    if (exists) {
      state.selected = state.markers.findIndex(function (m) { return m.b === pt.b && m.i === pt.i; });
    } else {
      if (state.markers.length >= MAX_MARKERS) state.markers.shift();
      state.markers.push(pt);
      state.selected = state.markers.length - 1;
    }
    renderMarkers();
    updateHash();
    draw();
  }

  // 让某个点出现在视野里：必要时切换当前数据块、恢复全程
  function showPoint(m) {
    if (!state.overlay && m.b !== state.active) setActive(m.b);
    var b = BLOCKS[m.b], x = b.x[m.i];
    if (state.view && (x < state.view[0] || x > state.view[1])) state.view = null;
  }

  function renderMarkers() {
    var list = $("markers");
    list.textContent = "";
    $("marker-count").textContent = state.markers.length ? state.markers.length + " 个" : "";
    if (!state.markers.length) {
      list.appendChild(el("li", "empty", "点击图上的点，它会出现在这里"));
      return;
    }
    state.markers.forEach(function (m, k) {
      var li = el("li", k === state.selected ? "sel" : null);
      li.appendChild(el("span", null, markerText(m)));
      var btn = el("button", "link", "×");
      btn.type = "button";
      btn.title = "移除";
      btn.addEventListener("click", function (e) {
        e.stopPropagation();
        state.markers.splice(k, 1);
        state.selected = -1;
        renderMarkers();
        updateHash();
        draw();
      });
      li.appendChild(btn);
      li.addEventListener("click", function () {
        state.selected = k;
        showPoint(m);
        renderMarkers();
        draw();
      });
      list.appendChild(li);
    });
  }

  function copyMarkers() {
    var text = state.markers.map(function (m, k) {
      var b = BLOCKS[m.b];
      return (k + 1) + "\t" + b.key + "\t" + b.x[m.i] + "\t" + b.y[m.i];
    }).join("\n");
    if (!text) return;
    var done = function () { flash("已复制 " + state.markers.length + " 个点"); };
    var fallback = function () {
      var ta = el("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      var ok = false;
      try { ok = document.execCommand("copy"); } catch (err) { ok = false; }
      ta.remove();
      flash(ok ? "已复制 " + state.markers.length + " 个点" : "复制失败，请手动选择文字");
    };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done, fallback);
    } else {
      fallback();
    }
  }

  // ---------------------------------------------------------------- 寻峰

  // 局部极大（或极小）值：左右各 window 个点都不比它更高（低）；相邻的结果只留最极端的一个
  function pickPeaks(b, mode, count, win) {
    var y = b.y, n = y.length, cand = [], i, k;
    for (i = 1; i < n - 1; i++) {
      var v = valueAt(b, i);
      if (v === null) continue;
      var ok = true;
      for (k = 1; k <= win && ok; k++) {
        var a = valueAt(b, i - k), c = valueAt(b, i + k);
        if (a === null || c === null) { ok = false; break; }
        ok = mode === "peak" ? v >= a && v >= c : v <= a && v <= c;
      }
      if (ok) cand.push(i);
    }
    cand.sort(function (p, q) { return mode === "peak" ? y[q] - y[p] : y[p] - y[q]; });
    var out = [];
    cand.forEach(function (i2) {
      if (out.length >= count) return;
      for (var j = 0; j < out.length; j++) if (Math.abs(out[j] - i2) <= win) return;
      out.push(i2);
    });
    return out.map(function (i3) { return { b: b.idx, i: i3 }; });
  }

  function runPeaks() {
    if (!BLOCKS.length) return;
    var count = Math.max(1, Math.min(200, parseInt($("peak-count").value, 10) || 10));
    var win = Math.max(1, Math.min(500, parseInt($("peak-win").value, 10) || 5));
    state.peaks = pickPeaks(BLOCKS[state.active], $("peak-mode").value, count, win);
    renderPeaks();
    draw();
  }

  function renderPeaks() {
    var list = $("peaks");
    list.textContent = "";
    var label = $("peak-count-label");
    if (!state.peaks) {
      label.textContent = "还没寻峰";
      list.appendChild(el("li", "empty", "点「寻峰」，结果按高低排序，点一条就钉到图上"));
      return;
    }
    label.textContent = state.peaks.length + " 个" + ($("peak-mode").value === "peak" ? "峰" : "谷");
    if (!state.peaks.length) {
      list.appendChild(el("li", "empty", "没有找到符合条件的点，把窗口调小再试"));
      return;
    }
    state.peaks.forEach(function (p) {
      var b = BLOCKS[p.b], li = el("li", null, fmt(b.x[p.i]) + "   " + fmt(b.y[p.i]));
      li.title = "点击钉到图上";
      li.addEventListener("click", function () {
        addMarker(p);
        showPoint(p);
      });
      list.appendChild(li);
    });
  }

  // ---------------------------------------------------------------- 导出 CSV

  function exportCsv() {
    var b = BLOCKS[state.active];
    if (!b) return;
    var lines = ["index,x,y"], i;
    for (i = 0; i < b.n; i++) lines.push(i + "," + b.x[i] + "," + (typeof b.y[i] === "number" ? b.y[i] : ""));
    var blob = new Blob(["\ufeff" + lines.join("\r\n")], { type: "text/csv;charset=utf-8" });
    var url = URL.createObjectURL(blob);
    var a = el("a");
    a.href = url;
    a.download = safeName(DATA.file.replace(/\.xml$/i, "")) + "_" + safeName(b.key) + ".csv";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
    flash("已导出 " + b.n + " 个点");
  }

  // ---------------------------------------------------------------- 侧栏读数

  function row(key, value) {
    var tr = el("tr");
    tr.appendChild(el("td", "k", key));
    tr.appendChild(el("td", "v", value));
    $("readout").appendChild(tr);
  }

  function updateReadout() {
    var box = $("readout");
    box.textContent = "";
    var b = BLOCKS[state.active];
    $("point-block").textContent = b ? b.label + " (" + b.key + ")" : "";
    var h = state.hover;
    if (!b || !h) {
      var tr = el("tr"), td = el("td", "hint", b ? "把鼠标移到图上，这里显示离它最近的点" : "没有数据块");
      td.colSpan = 2;
      tr.appendChild(td);
      box.appendChild(tr);
      return;
    }
    var hb = BLOCKS[h.b];
    row("数据块", hb.label + " (" + hb.key + ")");
    row("序号", h.i);
    row("横坐标", fmt(hb.x[h.i]) + (hb.xunit ? " " + hb.xunit : ""));
    row("纵坐标", fmt(hb.y[h.i]) + (hb.ylabel ? " " + hb.ylabel : ""));
    // 同一个横坐标处，其他数据块的取值
    BLOCKS.forEach(function (o) {
      if (o.idx === h.b) return;
      var i = nearestIndex(o, hb.x[h.i]);
      if (Math.abs(o.x[i] - hb.x[h.i]) > Math.abs(o.dx || 1) * 0.6) return;
      row(o.label, fmt(o.y[i]));
    });
  }

  function updateBlockMeta() {
    var b = BLOCKS[state.active], m = $("block-meta");
    if (!b) { m.textContent = ""; return; }
    var enc = b.encoding === "base64" ? "Base64" : b.encoding === "text" ? "十进制文本" : b.encoding;
    m.textContent = b.n + " 点 · " + fmt(b.x[0]) + " → " + fmt(b.x[b.n - 1]) + " " + (b.xunit || "") +
      " · 步长 " + fmt(b.dx) + " · " + enc + " 编码" + (b.note ? " · " + b.note : "");
  }

  // ---------------------------------------------------------------- 数据块切换

  function setActive(k) {
    state.active = k;
    state.view = null;
    state.hover = null;
    state.peaks = null;
    updateTabs();
    updateBlockMeta();
    renderPeaks();
    updateReadout();
    openGroup("Data_Parameters_" + BLOCKS[k].key);
    draw();
  }

  function renderTabs() {
    var box = $("tabs");
    box.textContent = "";
    BLOCKS.forEach(function (b) {
      var btn = el("button", "tab", b.label + " (" + b.key + ")");
      btn.type = "button";
      btn.addEventListener("click", function () { setActive(b.idx); });
      box.appendChild(btn);
    });
  }

  function updateTabs() {
    var tabs = $("tabs").children;
    for (var k = 0; k < tabs.length; k++) {
      tabs[k].className = "tab" + (k === state.active ? " active" : "");
      tabs[k].style.borderColor = state.overlay ? COLORS[k % COLORS.length] : "";
    }
    renderLegend();
  }

  // 叠加模式下的图例放在画布上方：每个数据块一段彩色短线加名字
  function renderLegend() {
    var box = $("legend");
    box.textContent = "";
    if (!state.overlay) return;
    BLOCKS.forEach(function (b, k) {
      var item = el("span", "item", b.label + " (" + b.key + ")");
      var swatch = el("i");
      swatch.style.background = COLORS[k % COLORS.length];
      item.insertBefore(swatch, item.firstChild);
      box.appendChild(item);
    });
  }

  // ---------------------------------------------------------------- 参数区

  function renderParams() {
    var box = $("groups");
    box.textContent = "";
    var total = 0;
    DATA.params.forEach(function (g) {
      var det = el("details", "pgroup");
      det.dataset.block = g.block;
      var openByDefault = g.block.indexOf("Data_Parameters_") === 0 || g.block === "Sample_Parameters_";
      det.open = openByDefault;
      if (openByDefault) det.dataset.def = "1";
      var sum = el("summary");
      sum.appendChild(el("span", "bk", g.block));
      sum.appendChild(el("span", "bl", g.label || ""));
      sum.appendChild(el("span", "cnt", g.rows.length + " 项"));
      det.appendChild(sum);
      var table = el("table", "ptable");
      g.rows.forEach(function (r) {
        var tr = el("tr");
        tr.appendChild(el("td", "k", r[0]));
        tr.appendChild(el("td", "l", r[1] || ""));
        tr.appendChild(el("td", "v", r[2] === "" ? "—" : r[2]));
        table.appendChild(tr);
      });
      det.appendChild(table);
      box.appendChild(det);
      total += g.rows.length;
    });
    $("param-count").textContent = DATA.params.length ? DATA.params.length + " 组，共 " + total + " 项" : "";
  }

  // 打开某个参数组，同类的其他组收起
  function openGroup(name) {
    var groups = document.querySelectorAll("#groups details");
    for (var g = 0; g < groups.length; g++) {
      if (groups[g].dataset.block.indexOf("Data_Parameters_") === 0) groups[g].open = groups[g].dataset.block === name;
    }
  }

  function renderInfo() {
    var box = $("file-info");
    box.textContent = "";
    if (!DATA.key_params.length) {
      box.appendChild(el("span", "muted", "这个文件里没有样品信息参数块"));
    } else {
      DATA.key_params.forEach(function (kv) {
        var s = el("span");
        s.appendChild(el("b", null, kv[0]));
        s.appendChild(document.createTextNode(kv[1]));
        box.appendChild(s);
      });
    }
    // 文件里既不是数据也不是参数的块：只列出名字，不显示内容
    var others = $("others");
    if (DATA.others && DATA.others.length) {
      var p = el("p", "muted");
      p.appendChild(document.createTextNode("文件里另有 " + DATA.others.length + " 个块，内容不解析，只列出名字："));
      DATA.others.forEach(function (o, k) {
        if (k) p.appendChild(document.createTextNode("、"));
        p.appendChild(el("span", "mono", o[0]));
        if (o[1]) p.appendChild(document.createTextNode("（" + o[1] + "）"));
      });
      others.appendChild(p);
    }
  }

  function renderWarnings() {
    var box = $("warnings");
    if (!DATA.warnings.length) return;
    box.hidden = false;
    box.appendChild(el("div", "wt", "解析时有 " + DATA.warnings.length + " 处需要留意："));
    var ul = el("ul");
    DATA.warnings.forEach(function (w) { ul.appendChild(el("li", null, w)); });
    box.appendChild(ul);
  }

  // ---------------------------------------------------------------- 地址栏联动

  // 页面地址后面带上 #块名@横坐标（例如 #AB@1650），打开时就直接钉住这个点，方便把某个峰发给别人
  function updateHash() {
    var m = state.markers[0];
    var h = m ? "#" + encodeURIComponent(BLOCKS[m.b].key) + "@" + BLOCKS[m.b].x[m.i] : "";
    try {
      history.replaceState(null, "", h || location.pathname + location.search);
    } catch (e) {  // 个别环境不允许改地址栏，不影响使用
    }
  }

  function applyHash() {
    var parts = location.hash.replace(/^#/, "").split("@");
    if (parts.length !== 2) return;
    var key = decodeURIComponent(parts[0]).toUpperCase(), x = parseFloat(parts[1]);
    for (var k = 0; k < BLOCKS.length; k++) {
      if (BLOCKS[k].key.toUpperCase() === key && isFinite(x)) {
        var pt = { b: k, i: nearestIndex(BLOCKS[k], x) };
        setActive(k);
        addMarker(pt);
        draw();
        return;
      }
    }
  }

  // ---------------------------------------------------------------- 启动

  function init() {
    $("file-name").textContent = DATA.file || "";
    $("file-sub").textContent = DATA.blocks.length ? DATA.blocks.length + " 个数据块 · " + DATA.params.length + " 个参数块" : "";
    renderTabs();
    updateTabs();
    updateBlockMeta();
    renderParams();
    renderInfo();
    renderWarnings();
    renderMarkers();
    renderPeaks();
    updateReadout();
    $("overlay").addEventListener("change", function () {
      state.overlay = this.checked;
      state.view = null;
      updateTabs();
      draw();
    });
    $("peaks-btn").addEventListener("click", runPeaks);
    $("csv-btn").addEventListener("click", exportCsv);
    $("marker-clear").addEventListener("click", function () {
      state.markers = [];
      state.selected = -1;
      renderMarkers();
      updateHash();
      draw();
    });
    $("marker-copy").addEventListener("click", copyMarkers);
    $("filter").addEventListener("input", function () {
      var q = this.value.trim().toLowerCase(), groups = document.querySelectorAll("#groups details");
      for (var g = 0; g < groups.length; g++) {
        var det = groups[g], rows = det.querySelectorAll("tr"), shown = 0;
        for (var r = 0; r < rows.length; r++) {
          var hit = !q || rows[r].textContent.toLowerCase().indexOf(q) >= 0;
          rows[r].style.display = hit ? "" : "none";
          if (hit) shown++;
        }
        det.open = q ? shown > 0 : det.dataset.def === "1";
      }
    });
    window.addEventListener("resize", resize);
    window.addEventListener("hashchange", applyHash);
    resize();
    applyHash();
  }

  init();
})();
