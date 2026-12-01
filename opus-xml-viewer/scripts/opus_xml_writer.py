#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成合成的 OPUS XML 光谱文件，用于演示和自测。

    python scripts/opus_xml_writer.py --demo-dir demo

生成的文件全部由程序合成：光谱是按典型吸收峰位置叠出来的曲线，样品名、操作员、
仪器编号都是编的，不包含任何真实测量数据。文件的结构、参数名、两种数据写法
（Base64 和十进制文本）、折行方式都照着真实的 OPUS XML 导出格式来。

三个数据块是自洽的：吸光度 = log10(背景单通道 / 样品单通道)。
"""
import argparse
import base64
import math
import random
import struct
import sys
from pathlib import Path

from opus_xml import normalized_path

LINE_WIDTH = 76          # Base64 文本每行的字符数，和真实导出一致

# 中红外的典型吸收峰：(中心波数 cm⁻¹, 半高半宽, 吸光度)
MIR_PEAKS = [
    (3350, 130, 0.32), (3025, 28, 0.05), (2925, 20, 0.44), (2855, 20, 0.36),
    (1735, 22, 0.60), (1605, 16, 0.17), (1580, 12, 0.11), (1495, 14, 0.15),
    (1450, 18, 0.13), (1380, 15, 0.10), (1250, 22, 0.21), (1105, 26, 0.30),
    (1050, 22, 0.19), (820, 12, 0.11), (760, 10, 0.24), (700, 12, 0.31),
]
# 近红外的合频与倍频吸收带
NIR_PEAKS = [
    (8350, 160, 0.045), (6900, 150, 0.09), (5800, 120, 0.12),
    (5150, 90, 0.16), (4700, 80, 0.20), (4300, 70, 0.14),
]


# ---------------------------------------------------------------- 光谱模型

def linspace(fxv, lxv, npt):
    if npt == 1:
        return [fxv]
    step = (lxv - fxv) / (npt - 1)
    return [fxv + step * i for i in range(npt - 1)] + [lxv]


def _f32(v):
    """按 float32 存一遍再读回来，和仪器导出时的精度一致。"""
    return struct.unpack("<f", struct.pack("<f", v))[0]


def lorentz(x, center, width, amp):
    return amp * (width / 2) ** 2 / ((x - center) ** 2 + (width / 2) ** 2)


def absorbance(xs, rng, peaks, scale=1.0, noise=0.0012):
    """基线 + 若干洛伦兹峰 + 噪声。"""
    out = []
    for x in xs:
        y = 0.02 + 1.0e-5 * (xs[0] - x)
        for center, width, amp in peaks:
            y += scale * lorentz(x, center, width, amp)
        out.append(y + rng.gauss(0, noise))
    return out


def single_channel(xs, rng, center, width, level=1.0, atmosphere=True):
    """单通道光谱：光源强度曲线（中间高、两端低），低波数端截止，带大气吸收线。"""
    out = []
    for x in xs:
        s = 0.04 + 0.9 * math.exp(-((x - center) / width) ** 2)
        if atmosphere:
            s *= 1 / (1 + math.exp(-(x - 650) / 40))
            s *= 1 - 0.18 * lorentz(x, 2350, 10, 1) - 0.10 * lorentz(x, 667, 8, 1)
        out.append(level * s * (1 + rng.gauss(0, 0.0008)))
    return out


# ---------------------------------------------------------------- XML 文本

def _esc(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&apos;"))


def _b64_text(values):
    """小端 float32 -> Base64，每 76 个字符折一行。"""
    text = base64.b64encode(struct.pack("<%df" % len(values), *values)).decode("ascii")
    return "\n".join(text[i:i + LINE_WIDTH] for i in range(0, len(text), LINE_WIDTH))


def _plain_text(values):
    """空格分隔、7 位小数的十进制文本，按行宽折行。"""
    lines, cur = [], ""
    for v in values:
        token = "%.7f" % v
        if cur and len(cur) + 1 + len(token) > LINE_WIDTH:
            lines.append(cur)
            cur = token
        else:
            cur = token if not cur else cur + " " + token
    lines.append(cur)
    return "\n".join(lines)


def _data_block(spec):
    n = len(spec["values"])
    body = _plain_text(spec["values"]) if spec.get("encoding") == "text" else _b64_text(spec["values"])
    # 注意属性：十进制文本的写法下，属性里写的仍然是 FLOAT32 / INTEL
    return ('<{tag}><Ydata ylabel="{ylabel}"><values byteorder="INTEL" format="FLOAT32" numvalues="{n}">\n'
            '{body}</values></Ydata></{tag}>').format(tag=spec["tag"], ylabel=_esc(spec["ylabel"]), n=n, body=body)


def _param_block(name, rows):
    return "<{name}>{rows}</{name}>".format(
        name=name, rows="".join('<parameter name="{}">{}</parameter>'.format(_esc(k), _esc(v)) for k, v in rows))


def build_document(spectra, param_blocks):
    """拼出一个 OPUS XML 文件的内容。

    spectra      : [{tag, ylabel, values, encoding?}]，encoding 是 'base64'（默认）或 'text'
    param_blocks : [(块名, [(参数名, 值), ...])]，顺序就是文件里的顺序；
                   块名为 None 时，第二项直接当作已经拼好的 XML 片段插入
    """
    parts = ['<?xml version="1.0" encoding="UTF-8" ?>\n<OPUSDataFile>']
    parts.extend(_data_block(spec) for spec in spectra)
    for name, rows in param_blocks:
        parts.append(rows if name is None else _param_block(name, rows))
    parts.append("</OPUSDataFile>\n")
    return "".join(parts)


def _data_params(tag, xs, values, dat, tim, dxu):
    return ("Data_Parameters_" + tag, [
        ("DPF", "1"), ("NPT", str(len(xs))), ("FXV", repr(xs[0])), ("LXV", repr(xs[-1])), ("CSF", "1"),
        ("MXY", format(max(values), ".8g")), ("MNY", format(min(values), ".8g")),
        ("DAT", dat), ("TIM", tim), ("DXU", dxu)])


def _acq_params(scans, background=False):
    rows = [("ADT", "0"), ("AQM", "Single Sided"), ("COR", "0"), ("CSV", "0"), ("DEL", "0"), ("DLY", "0"),
            ("HFW", "5000"), ("LFW", "400"), ("NSR" if background else "NSS", str(scans)), ("PLF", "0"),
            ("RES", "4"), ("SGN", "1"), ("SOT", "0"), ("SPO", "0"), ("TCL", "0"), ("TDL", "37")]
    if background:
        rows += [("RGN", "1"), ("RPO", "0"), ("STR", "0")]
    return rows


def _ft_params():
    return [("APF", "Triangle"), ("HFQ", "5000"), ("LFQ", "400"), ("NLI", "0"),
            ("PHR", "32"), ("PHZ", "Mertz"), ("SPZ", "0"), ("ZFF", "2")]


def _optic_params(background=False):
    rows = [("APR", "6"), ("APT", "Fixed"), ("BMS", "KBr"), ("DTC", "DTGS"), ("HPF", "5000"),
            ("LPF", "400"), ("LPV", "0"), ("RDX", "1"), ("SON", "1"), ("SRC", "MIR"), ("VEL", "10")]
    return rows + ([("PGR", "1"), ("RCH", "0")] if background else [("CHN", "0"), ("CHX", "0"), ("PGN", "1")])


def _instrument_params(background=False):
    rows = [("DUR", "37"), ("ERT", "37"), ("HUM", "0"), ("INS", "DEMO-FTIR"), ("LFL", "400"), ("LFW", "400"),
            ("LWN", "15798.0"), ("RSN", "1"), ("SRT", "0")]
    return rows + [("ARS", "0"), ("RGN", "1")] if background else [("SRN", "DEMO0001")]


def _sample_params(sample):
    return [("BLD", "Lab"), ("CNM", "demo"), ("CPG", "1252"), ("CPY", "示例实验室"), ("DPM", "光谱组"),
            ("EXP", "演示实验"), ("IST", "实验室 1"), ("LCT", "一楼"), ("MID", "0"), ("SFM", "Liquid"),
            ("SNM", sample), ("UID", "0"), ("XPP", "C:\\Demo\\demo.0")]


def _standard_blocks(sample, ab, sm, rf, dat, tim, with_extras=False):
    """按真实导出的块顺序排列参数块。ab / sm / rf 是 (tag, xs, values) 三元组。"""
    blocks = [_data_params(*ab[:3], dat, tim, ab[3]), _data_params(*sm[:3], dat, tim, sm[3]),
              _data_params(*rf[:3], dat, tim, rf[3])]
    if with_extras:
        blocks.append((None, (
            '<AB__ME><MainReport name="演示评估报告"><Header>'
            '<Line><Legend>Method</Legend><Value>演示定量方法</Value></Line>'
            '<Line><Legend>Result</Legend><Value>OK</Value></Line>'
            '</Header></MainReport></AB__ME>')))
    blocks += [
        ("Optic_Parameters_Rf", _optic_params(True)), ("Acquisition_Parameters_Rf", _acq_params(16, True)),
        ("FT_-_Parameters_Rf", _ft_params()), ("FT_-_Parameters_", _ft_params()),
        ("Acquisition_Parameters_", _acq_params(16)), ("Sample_Parameters_", _sample_params(sample)),
        ("Instrument_Parameters_Rf", _instrument_params(True)),
    ]
    if with_extras:
        blocks.append(("Lab_and_Process_Parameters_", [("FA2", "DEMO-BATCH-01"), ("FC1", "反应釜 R-101"),
                                                         ("FC2", "DEMO-001&amp;DEMO-002")]))
    blocks += [("Optic_Parameters_", _optic_params()), ("Instrument_Parameters_", _instrument_params()),
               (None, "<History/>")]
    return blocks


def document(seed, sample, encoding="base64", dxu="Wavenumber cm-1", npt=1659, fxv=4000.0, lxv=800.0,
             peaks=MIR_PEAKS, scale=1.0, source=(2400, 2300), with_extras=False, drop_scrf_params=False,
             dat="25/11/2026", tim="14:32:08.115 (GMT+8)"):
    """一个合成的 OPUS XML 文件：AB、ScSm、ScRf 三个数据块，背景两端各多 3 个点。"""
    rng = random.Random(seed)
    xs_ab = linspace(fxv, lxv, npt)
    step = (lxv - fxv) / (npt - 1) if npt > 1 else 0.0
    xs_rf = linspace(fxv - 3 * step, lxv + 3 * step, npt + 6)
    atmosphere = dxu.lower().startswith("wavenumber") or dxu.upper() == "WN"
    ab = [_f32(v) for v in absorbance(xs_ab, rng, peaks, scale)]
    rf = [_f32(v) for v in single_channel(xs_rf, rng, source[0], source[1], 1.0, atmosphere)]
    sm = [_f32(s * 10 ** (-a)) for s, a in zip(single_channel(xs_ab, rng, source[0], source[1], 1.0, atmosphere), ab)]
    blocks = _standard_blocks(sample, ("AB", xs_ab, ab, dxu), ("ScSm", xs_ab, sm, dxu), ("ScRf", xs_rf, rf, dxu),
                              dat, tim, with_extras)
    if drop_scrf_params:
        blocks = [b for b in blocks if b[0] != "Data_Parameters_ScRf"]
    spectra = [{"tag": "AB", "ylabel": "Absorbance Units", "values": ab, "encoding": encoding},
               {"tag": "ScSm", "ylabel": "Single channel", "values": sm, "encoding": encoding},
               {"tag": "ScRf", "ylabel": "Single channel", "values": rf, "encoding": encoding}]
    return build_document(spectra, blocks)


def doctype_document():
    """带内部实体声明的文件，用来验证解析器会拒绝它（"十亿笑话"的缩小版）。"""
    return ('<?xml version="1.0" encoding="UTF-8" ?>\n'
            '<!DOCTYPE OPUSDataFile [\n'
            '  <!ENTITY a "aaaaaaaaaa">\n'
            '  <!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">\n'
            '  <!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;">\n'
            ']>\n'
            '<OPUSDataFile><AB><Ydata ylabel="Absorbance Units"><values byteorder="INTEL" format="FLOAT32" '
            'numvalues="1">&c;</values></Ydata></AB></OPUSDataFile>\n')


def demo_documents(seed=2026):
    """演示文件：(文件名, 内容)。前 7 个正常，后 3 个读不了。"""
    return [
        ("demo_mir_01.0.xml", document(seed + 1, "演示样品-A")),
        ("demo_mir_02.0.xml", document(seed + 2, "演示样品-B", scale=0.75)),
        ("demo_mir_03.0.xml", document(seed + 3, "演示样品-C", encoding="text")),
        ("demo_mir_04.0.xml", document(seed + 4, "演示样品-D", dxu="WN", npt=1600, fxv=3998.0, lxv=800.0)),
        ("demo_nir_01.0.xml", document(seed + 5, "演示样品-N", npt=1999, fxv=11992.0, lxv=4000.0,
                                       peaks=NIR_PEAKS, source=(7000, 5000))),
        ("demo_mir_05.0.xml", document(seed + 6, "演示样品-E", with_extras=True)),
        ("demo_warn.0.xml", document(seed + 7, "演示样品-F", drop_scrf_params=True)),
        ("demo_bad_doctype.0.xml", doctype_document()),
        ("demo_broken.0.xml", document(seed + 8, "演示样品-G")[:3000]),     # 被截断的文件
        ("demo_not_opus.xml", '<?xml version="1.0" encoding="UTF-8" ?>\n<SpectrumDataFile>\n</SpectrumDataFile>\n'),
    ]


def make_demo_dir(path, seed=2026):
    """写出演示文件并返回写出的路径：demo/data/ 下 10 个，外加 demo/demo_mir.0.xml 一个单文件。"""
    root = Path(path)
    written = []
    for name, text in demo_documents(seed):
        target = normalized_path(root / "data" / name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        written.append(str(target))
    single = normalized_path(root / "demo_mir.0.xml")
    single.write_text(document(11, "演示样品-A"), encoding="utf-8", newline="\n")
    written.append(str(single))
    return written


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(prog="opus_xml_writer.py", description="生成合成的 OPUS XML 光谱文件（演示和自测用）")
    ap.add_argument("--demo-dir", default="demo", help="输出目录（默认 demo）")
    ap.add_argument("--seed", type=int, default=2026, help="随机种子，同样的种子生成同样的文件")
    args = ap.parse_args(argv)
    written = make_demo_dir(args.demo_dir, args.seed)
    print("已生成 {} 个合成文件（全部由程序生成，不含真实测量数据）：".format(len(written)))
    for path in written:
        print("  " + path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
