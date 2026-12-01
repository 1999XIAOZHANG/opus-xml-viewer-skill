# tests/test_opus_xml.py — opus-xml-viewer 的自测脚本（不需要 pytest）
"""自测脚本。

运行方式（在 skill 目录根下）：

    python tests/test_opus_xml.py

覆盖：两种数据写法的写出与读回、三个数据块的自洽性、带 DOCTYPE / 实体的文件被拒绝、
文件大小限制、各类错误文件、单文件页面、嵌入数据的转义、批量转换与索引页、
JSON 摘要、命令行默认行为、缺少 defusedxml 时的提示。
"""
import base64
import contextlib
import io
import json
import math
import os
import re
import shutil
import struct
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # skill 目录
sys.path.insert(0, str(ROOT / "scripts"))               # 脚本放在 scripts/ 下

import opus_to_html as H           # noqa: E402
import opus_xml as X               # noqa: E402
import opus_xml_writer as W        # noqa: E402

CASES = []


def case(func):
    CASES.append(func)
    return func


def temp_dir():
    return Path(tempfile.mkdtemp(prefix="opus_xml_skill_test_"))


def remove_tree(folder):
    """删除测试用的临时目录。目录里的文件路径都很短，直接删即可。"""
    shutil.rmtree(str(folder), ignore_errors=True)
    if folder.exists():
        print("      （临时目录没能删干净: {}）".format(folder))


def expect_error(func, word):
    try:
        func()
    except X.OpusXmlError as e:
        assert word in str(e), str(e)
        return
    raise AssertionError("应当抛出 OpusXmlError（含 " + word + "），但没有")


def write(folder, name, text):
    path = X.normalized_path(folder / name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return str(path)


def run_cli(args):
    """跑一遍命令行，返回 (退出码, 标准输出, 标准错误)。"""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = H.main(args)
    return rc, out.getvalue(), err.getvalue()


def payload_of(page):
    return json.loads(re.search(r'<script type="application/json" id="opus-data">(.*?)</script>', page, re.S).group(1))


@case
def test_base64_roundtrip():
    """Base64 写法：写出的文件能读回，和独立解码的结果逐点一致。"""
    folder = temp_dir()
    try:
        path = write(folder, "a.0.xml", W.document(1, "演示样品-A"))
        doc = X.parse_file(path)
        tags = [tag for tag, _ in doc.spectra]
        assert tags == ["AB", "ScSm", "ScRf"], tags
        ab = doc.spectra[0][1]
        assert len(ab.x) == 1659 and ab.encoding == "base64"
        assert ab.x[0] == 4000.0 and ab.x[-1] == 800.0
        assert abs(ab.x_step - (800.0 - 4000.0) / 1658) < 1e-9
        assert ab.x_unit == "波数 (cm⁻¹)" and ab.ylabel == "Absorbance Units"
        # 不经过解析器，直接按 Base64 解一遍，逐点对比
        text = Path(path).read_text(encoding="utf-8")
        body = re.search(r"<AB>.*?<values[^>]*>(.*?)</values>", text, re.S).group(1)
        raw = base64.b64decode(re.sub(r"\s+", "", body))
        values = struct.unpack("<%df" % (len(raw) // 4), raw)
        assert list(values) == ab.y
        assert len(doc.spectra[2][1].x) == 1665            # 背景两端各多 3 个点
        assert doc.params["Data_Parameters_AB"]["NPT"] == "1659"
        assert doc.key_params()["样品名"] == "演示样品-A"
        assert doc.others == ["History"] and not doc.warnings
        assert doc.labels["Sample_Parameters_"] == "样品信息"
    finally:
        remove_tree(folder)


@case
def test_text_encoding():
    """十进制文本写法：属性仍写 FLOAT32，按内容识别后读出的数值与 Base64 版一致。"""
    folder = temp_dir()
    try:
        base = X.parse_file(write(folder, "b.0.xml", W.document(2, "演示样品-C")))
        plain = X.parse_file(write(folder, "c.0.xml", W.document(2, "演示样品-C", encoding="text")))
        assert all(sp.encoding == "text" for _, sp in plain.spectra)
        assert "format=\"FLOAT32\"" in Path(plain.path).read_text(encoding="utf-8")
        for (_, a), (_, b) in zip(base.spectra, plain.spectra):
            assert a.x == b.x
            assert max(abs(p - q) for p, q in zip(a.y, b.y)) < 1e-6
    finally:
        remove_tree(folder)


@case
def test_blocks_are_consistent():
    """三个数据块自洽：吸光度 ≈ log10(背景单通道 / 样品单通道)。"""
    folder = temp_dir()
    try:
        doc = X.parse_file(write(folder, "d.0.xml", W.document(3, "演示样品")))
        ab, sm, rf = (sp for _, sp in doc.spectra)
        worst = 0.0
        for i in range(len(ab.x)):
            j = i + 3                                      # 背景网格比样品网格两端各多 3 个点，步长相同
            assert abs(rf.x[j] - ab.x[i]) < 1e-6
            worst = max(worst, abs(ab.y[i] - math.log10(rf.y[j] / sm.y[i])))
        assert worst < 0.01, worst
    finally:
        remove_tree(folder)


@case
def test_rejects_dtd():
    """带 DOCTYPE / 实体声明的文件被拒绝，批量转换时列为失败。"""
    folder = temp_dir()
    try:
        expect_error(lambda: X.parse_file(write(folder, "e.0.xml", W.doctype_document())), "DOCTYPE")
        external = W.doctype_document().replace('<!ENTITY a "aaaaaaaaaa">',
                                                '<!ENTITY a SYSTEM "file:///C:/Windows/win.ini">')
        expect_error(lambda: X.parse_file(write(folder, "f.0.xml", external)), "DOCTYPE")
        rc, text, _ = run_cli([str(folder), "--out-dir", str(folder / "out")])
        assert rc == 1, text
        pages = sorted(p.name for p in (folder / "out").glob("*.html"))
        assert pages == ["index.html"], pages
        index = (folder / "out" / "index.html").read_text(encoding="utf-8")
        assert index.count("<tr class=\"bad\">") == 2 and "win.ini" not in index
    finally:
        remove_tree(folder)


@case
def test_size_limit():
    """文件超过大小上限时不解析。"""
    folder = temp_dir()
    try:
        path = write(folder, "g.0.xml", W.document(4, "演示样品"))
        old = X.MAX_FILE_BYTES
        X.MAX_FILE_BYTES = 20000
        try:
            expect_error(lambda: X.parse_file(path), "大小上限")
        finally:
            X.MAX_FILE_BYTES = old
        assert len(X.parse_file(path).spectra) == 3
    finally:
        remove_tree(folder)


@case
def test_bad_files_and_warnings():
    """截断的文件、根元素不对的文件、含 .. 的路径、不存在的文件都会报错；参数对不上时给出警告。"""
    folder = temp_dir()
    try:
        full = W.document(5, "演示样品")
        expect_error(lambda: X.parse_file(write(folder, "h.0.xml", full[:3000])), "XML 解析失败")
        expect_error(lambda: X.parse_file(write(folder, "i.xml", '<?xml version="1.0"?><foo/>')), "不是 OPUS")
        expect_error(lambda: X.parse_file(str(folder / "h.0.xml") + os.sep + ".." + os.sep + "h.0.xml"), "不能包含")
        expect_error(lambda: X.parse_file(folder / "missing.xml"), "无法读取文件")

        doc = X.parse_file(write(folder, "j.0.xml", full.replace('numvalues="1659">', 'numvalues="1500">', 1)))
        assert any("numvalues 写的是 1500" in w for w in doc.warnings)

        doc = X.parse_file(write(folder, "k.0.xml", full.replace(
            '<parameter name="NPT">1659</parameter>', '<parameter name="NPT">1650</parameter>', 1)))
        ab = doc.spectra[0][1]
        assert len(ab.x) == 1650 and ab.note == "NPT=1650，数据块里有 1659 个值，取前 1650 个"

        doc = X.parse_file(write(folder, "l.0.xml", W.document(6, "演示样品", drop_scrf_params=True)))
        rf = doc.spectra[2][1]
        assert rf.x_unit == "点序号" and rf.x[0] == 0 and rf.x[-1] == 1664
        assert any("没有配对的数据参数块" in w for w in doc.warnings)
    finally:
        remove_tree(folder)


@case
def test_single_page():
    """单文件页面：自包含，数据块和参数齐全，嵌入的数据里没有裸露的 <。"""
    folder = temp_dir()
    try:
        path = write(folder, "m.0.xml", W.document(7, "演示样品"))
        out = folder / "page.html"
        rc, text, err = run_cli([path, "--out", str(out)])
        assert rc == 0, err
        assert "page.html" in text and "1659 点" in text
        page = out.read_text(encoding="utf-8")
        payload = re.search(r'<script type="application/json" id="opus-data">(.*?)</script>', page, re.S).group(1)
        data = json.loads(payload)
        assert [b["key"] for b in data["blocks"]] == ["AB", "ScSm", "ScRf"]
        assert len(data["blocks"][0]["y"]) == 1659 and data["blocks"][0]["encoding"] == "base64"
        assert len(data["params"]) == 12 and data["file"] == "m.0.xml"
        assert "<" not in payload and "&" not in payload
        assert not re.search(r"(src|href)=\"https?://", page)       # 不引用任何外部资源
        rc, _, err = run_cli([path, "--out", str(folder / "page.txt")])
        assert rc == 1 and ".html" in err
    finally:
        remove_tree(folder)


@case
def test_page_escaping():
    """样品名里带 </script> 之类的文字时，不会提前结束标签，读出来仍是原文。"""
    folder = temp_dir()
    try:
        evil = '</script><script>alert(1)</script>&<b>"\''
        path = write(folder, "n.0.xml", W.document(8, evil))
        out = folder / "n.html"
        rc, _, err = run_cli([path, "--out", str(out)])
        assert rc == 0, err
        page = out.read_text(encoding="utf-8")
        data = payload_of(page)
        assert dict(data["key_params"])["样品名"] == evil
        assert page.count("<script") == 2                # JSON 块 + 页面脚本，没有多出来的
        assert "<script>alert(1)" not in page and "<b>" not in page
        assert data["params"][0]["rows"][0][1] == "数据点格式"       # 参数带中文说明
    finally:
        remove_tree(folder)


@case
def test_batch_and_index():
    """批量转换：每个文件一个页面外加 index.html；读不了的文件列在索引页里；重名文件自动加后缀。"""
    folder = temp_dir()
    try:
        W.make_demo_dir(folder / "demo")
        rc, text, err = run_cli([str(folder / "demo" / "data"), "--out-dir", str(folder / "html")])
        assert rc == 0, err
        pages = sorted(p.name for p in (folder / "html").glob("*.html"))
        assert pages == ["demo_mir_01.0.html", "demo_mir_02.0.html", "demo_mir_03.0.html", "demo_mir_04.0.html",
                         "demo_mir_05.0.html", "demo_nir_01.0.html", "demo_warn.0.html", "index.html"], pages
        index = (folder / "html" / "index.html").read_text(encoding="utf-8")
        assert 'href="demo_mir_01.0.html"' in index and index.count("<tr class=\"bad\">") == 3
        assert "演示样品-A" in index and "DOCTYPE" in index

        write(folder / "demo" / "sub", "demo_mir_01.0.xml", W.document(1, "重名"))
        rc, _, err = run_cli([str(folder / "demo"), "--out-dir", str(folder / "html2")])
        assert rc == 0, err
        names = sorted(p.name for p in (folder / "html2").glob("*.html"))
        assert "demo_mir_01.0.html" in names and "demo_mir_01.0-2.html" in names, names
        assert len(names) == 10                              # 9 个页面（data 里 7 个 + 单文件 + 重名文件）+ index.html

        rc, _, err = run_cli([str(folder / "demo" / "data"), "--out", str(folder / "one.html")])
        assert rc == 1 and "--out-dir" in err
        rc, _, err = run_cli([str(folder / "demo" / "data"), "--out", str(folder / "a.html"),
                              "--out-dir", str(folder / "b")])
        assert rc == 1 and "只能指定一个" in err
    finally:
        remove_tree(folder)


@case
def test_json_summary_and_info():
    """--json 输出摘要并照常生成页面；--info 只输出摘要、不写文件。"""
    folder = temp_dir()
    cwd = os.getcwd()
    try:
        W.make_demo_dir(folder / "demo")
        path = write(folder / "in", "p.0.xml", W.document(9, "演示样品-A"))
        (folder / "out").mkdir()
        os.chdir(folder / "out")
        rc, text, err = run_cli([path, "--json"])
        assert rc == 0, err
        summary = json.loads(text)
        assert summary["ok"] == 1 and summary["failed"] == 0 and summary["index"] is None
        first = summary["files"][0]
        assert first["blocks"][0]["points"] == 1659 and first["blocks"][0]["x_unit"] == "波数 (cm⁻¹)"
        assert first["key_params"]["样品名"] == "演示样品-A" and first["parameters"] == 133
        assert Path(summary["html"][0]).name == "p.0.html" and Path(summary["html"][0]).exists()

        before = sorted(p.name for p in Path.cwd().glob("*.html"))
        rc, text, err = run_cli([path, "--info"])
        assert rc == 0, err
        summary = json.loads(text)
        assert summary["html"] == [] and summary["index"] is None and len(summary["files"]) == 1
        assert sorted(p.name for p in Path.cwd().glob("*.html")) == before

        # 批量目录也能只出摘要
        rc, text, err = run_cli([str(folder / "demo" / "data"), "--info"])
        assert rc == 0, err
        summary = json.loads(text)
        assert summary["ok"] == 7 and summary["failed"] == 3 and summary["html"] == []

        # 目录不存在、目录里没有 XML：都返回 JSON 形式的错误，退出码 1
        rc, text, _ = run_cli([str(folder / "nowhere"), "--json"])
        assert rc == 1 and "目录不存在" in json.loads(text)["error"]
        (folder / "empty").mkdir()
        rc, text, _ = run_cli([str(folder / "empty"), "--json"])
        assert rc == 1 and "没有找到 XML 文件" in json.loads(text)["error"]
    finally:
        os.chdir(cwd)
        remove_tree(folder)


@case
def test_missing_defusedxml():
    """没装 defusedxml 时给出安装提示，而不是一个 ImportError。"""
    folder = temp_dir()
    try:
        path = write(folder / "q", "q.0.xml", W.document(10, "演示样品"))
        old = X._xml_fromstring
        X._xml_fromstring = None
        try:
            expect_error(lambda: X.parse_file(path), "defusedxml")
        finally:
            X._xml_fromstring = old
        assert len(X.parse_file(path).spectra) == 3
    finally:
        remove_tree(folder)


def main():
    failed = 0
    for func in CASES:
        print(f"[运行] {func.__name__}: {func.__doc__}")
        try:
            func()
            print("      通过")
        except Exception:  # noqa: BLE001
            failed += 1
            print("      失败")
            traceback.print_exc()
    print(f"\n共 {len(CASES)} 项，失败 {failed} 项")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
