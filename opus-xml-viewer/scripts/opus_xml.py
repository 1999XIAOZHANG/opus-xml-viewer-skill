#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OPUS XML 导出文件的解析核心。

OPUS 把光谱导出成 XML 时，根元素是 <OPUSDataFile>，下面挂着若干块：
- 数据块（AB、ScSm、ScRf …）：里面是 <Ydata><values>，纵坐标放在这里
- 参数块（Data_Parameters_AB、Sample_Parameters_ …）：里面是 <parameter name="…">值</parameter>

必须知道的三件事：
1. <values> 里的内容有两种写法，但属性写的是同一种：
   - Base64 编码的小端二进制（属性 format="FLOAT32" byteorder="INTEL"）
   - 空格分隔的十进制文本（属性仍然写着 FLOAT32 / INTEL，和内容对不上）
   所以不能只看属性，要看内容本身。
2. Base64 文本是按固定宽度折行的，解码前要去掉空白。
3. 横轴不在数据块里，要用配对参数块里的 FXV（起始）、LXV（结束）、NPT（点数）等间隔生成。

安全：这些 XML 来自仪器或他人的导出目录，属于不可信输入。解析前做三道检查：
1. 限制文件大小（MAX_FILE_BYTES），超限不读
2. 文本里出现 <!DOCTYPE 或 <!ENTITY 就直接拒绝，不让解析器碰实体
3. 解析交给 defusedxml（它封装了标准库解析器，但禁止实体扩展、不读外部实体）
"""
import base64
import codecs
import os
import re
import struct
from pathlib import Path

try:
    from defusedxml.ElementTree import fromstring as _xml_fromstring
except ImportError:  # 没装 defusedxml 时 parse_file 会给出安装提示
    _xml_fromstring = None

__all__ = ["OpusXmlError", "Spectrum", "OpusXml", "parse_file", "find_xml_files", "normalized_path",
           "x_axis_label", "BLOCK_LABELS", "PARAM_LABELS"]

ROOT_TAG = "OPUSDataFile"
MAX_FILE_BYTES = 64 * 1024 * 1024               # 单个 XML 文件的大小上限
MAX_VALUES = 5_000_000                           # 单个数据块的点数上限
_KEY_RE = re.compile(r"[A-Za-z0-9_]{3}")          # OPUS 的参数名是 3 个字母或数字
_STRUCT_CODES = {"FLOAT32": "f", "FLOAT64": "d", "INT32": "i", "INT16": "h", "UINT16": "H"}
_FORBIDDEN = re.compile(r"<!\s*(DOCTYPE|ENTITY)", re.I)

# 块名 -> 中文说明。带 _Rf 后缀的是背景（参考）测量的参数
BLOCK_LABELS = {
    "AB": "吸光度", "TR": "透过率", "RF": "反射率", "KM": "库贝卡-蒙克", "ATR": "ATR",
    "ScSm": "样品单通道光谱", "ScRf": "背景单通道光谱",
    "IgSm": "样品干涉图", "IgRf": "背景干涉图", "PhSm": "样品相位", "PhRf": "背景相位",
    "Data_Parameters_AB": "吸光度的数据参数", "Data_Parameters_ScSm": "样品单通道的数据参数",
    "Data_Parameters_ScRf": "背景单通道的数据参数",
    "Acquisition_Parameters_": "采集参数（样品）", "Acquisition_Parameters_Rf": "采集参数（背景）",
    "FT_-_Parameters_": "傅里叶变换参数（样品）", "FT_-_Parameters_Rf": "傅里叶变换参数（背景）",
    "Instrument_Parameters_": "仪器参数（样品）", "Instrument_Parameters_Rf": "仪器参数（背景）",
    "Optic_Parameters_": "光学参数（样品）", "Optic_Parameters_Rf": "光学参数（背景）",
    "Sample_Parameters_": "样品信息", "Lab_and_Process_Parameters_": "实验室与过程参数",
    "History": "历史记录",
}

# 参数名的中文说明（取自 OPUS 的参数命名）。没收录的参数原样显示缩写
PARAM_LABELS = {
    "NPT": "点数", "FXV": "横轴起始值", "LXV": "横轴结束值", "CSF": "纵轴缩放系数",
    "DPF": "数据点格式", "DXU": "横轴单位", "MNY": "纵轴最小值", "MXY": "纵轴最大值",
    "DAT": "测量日期", "TIM": "测量时间",
    "SNM": "样品名", "CNM": "操作员", "CPY": "公司", "DPM": "部门", "EXP": "实验名",
    "SFM": "样品形态", "BLD": "楼", "LCT": "地点", "IST": "仪器位置", "CPG": "字符编码页",
    "XPP": "实验文件路径", "UID": "唯一标识", "MID": "测量标识",
    "NSS": "样品扫描次数", "NSR": "背景扫描次数", "RES": "分辨率", "AQM": "采集模式",
    "DLY": "测量前延时", "DEL": "延迟", "HFW": "想要的高频上限", "LFW": "想要的低频上限",
    "APF": "变迹函数", "PHZ": "相位校正模式", "PHR": "相位分辨率", "ZFF": "零填充因子",
    "HFQ": "文件高频上限", "LFQ": "文件低频上限", "SPZ": "对称化方式", "NLI": "非线性校正",
    "SRC": "光源设置", "BMS": "分束器设置", "DTC": "探测器设置", "APT": "孔径设置",
    "APR": "孔径", "VEL": "扫描速度", "HPF": "高通滤波", "LPF": "低通滤波", "LPV": "可变低通滤波",
    "CHN": "测量通道", "CHX": "通道扩展", "PGN": "前置放大增益", "PGR": "背景前置放大增益",
    "RDX": "探测器 X 方向读出", "RCH": "参考通道", "SON": "光源", "HFL": "高频折叠限", "LFL": "低频折叠限",
    "INS": "仪器类型", "SRN": "仪器序列号", "RSN": "运行样品号", "LWN": "激光波数",
    "SRT": "开始时间（秒）", "ERT": "结束时间（秒）", "DUR": "扫描用时（秒）",
    "HUM": "干涉仪湿度", "RGN": "运行样品号（背景）", "RPO": "运行样品位置",
    "FA1": "场景名", "FA2": "测量点名称", "FA3": "配方", "FA4": "批号",
    "PCB": "过程批号", "PCN": "过程通道名",
}

# 横轴单位的各种写法 -> 统一后的显示文字
X_AXIS_ALIASES = {
    "WN": "波数 (cm⁻¹)", "WAVENUMBER": "波数 (cm⁻¹)", "WAVENUMBER CM-1": "波数 (cm⁻¹)",
    "WL": "波长 (nm)", "WAVELENGTH": "波长 (nm)", "1/CM": "波数 (cm⁻¹)", "CM-1": "波数 (cm⁻¹)",
}


class OpusXmlError(Exception):
    """文件无法读取、不是 OPUS 导出的 XML，或内容有安全问题。"""


def normalized_path(path):
    """规范化路径：拒绝含 .. 的路径，返回解析后的绝对路径。"""
    p = Path(os.fspath(path))
    if ".." in p.parts:
        raise OpusXmlError("路径里不能包含 ..，请改用规范化后的路径: " + str(p))
    return p.resolve()


def find_xml_files(root, extensions=(".xml",), recursive=True):
    """找出目录下指定扩展名的文件，返回 (按路径排序的文件列表, 无法访问的目录说明列表)。"""
    root = os.path.abspath(os.fspath(root))
    if os.path.isfile(root):
        return [root], []
    if not os.path.isdir(root):
        raise OpusXmlError(f"目录不存在: {root}")
    exts = {e.lower() if e.startswith(".") else "." + e.lower() for e in extensions}
    found, errors = [], []

    def on_error(err):
        errors.append("{}: {}".format(getattr(err, "filename", ""), getattr(err, "strerror", err)))

    if recursive:
        for dirpath, dirnames, filenames in os.walk(root, onerror=on_error):
            dirnames.sort()
            for name in filenames:
                if os.path.splitext(name)[1].lower() in exts:
                    found.append(os.path.join(dirpath, name))
    else:
        for name in os.listdir(root):
            if os.path.splitext(name)[1].lower() in exts:
                found.append(os.path.join(root, name))
    found.sort()
    return found, errors


def x_axis_label(raw_unit):
    """把 OPUS 里横轴单位的各种写法统一成显示文字；不认识的写法原样返回。"""
    text = (raw_unit or "").strip()
    return X_AXIS_ALIASES.get(text.upper(), text)


def _decode(raw):
    """按 BOM 判断编码；没有 BOM 按 UTF-8 读，坏字节替换成 U+FFFD 而不是让整个文件读不出来。"""
    if raw.startswith(codecs.BOM_UTF32_LE) or raw.startswith(codecs.BOM_UTF32_BE):
        return raw.decode("utf-32")
    if raw.startswith(codecs.BOM_UTF16_LE) or raw.startswith(codecs.BOM_UTF16_BE):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig", errors="replace")


def decode_values(element):
    """解码一个 <values> 元素，返回 (数值列表, 实际使用的编码方式)。

    编码方式是 'base64'（二进制）、'text'（空格分隔的十进制）或 'empty'（空块）。
    属性声明的格式只对 Base64 写法有意义；文本写法下属性和内容是对不上的，
    所以这里先试着按文本读，读不成再按 Base64 解码。
    """
    text = "".join(element.itertext())
    declared = (element.get("format") or "").upper()
    if declared not in _STRUCT_CODES:
        raise OpusXmlError(f"<values> 声明了不支持的 format={element.get('format')!r}")
    if not text.strip():
        return [], "empty"
    tokens = text.split()
    if len(tokens) > MAX_VALUES:
        raise OpusXmlError(f"<values> 有 {len(tokens)} 个值，超过上限 {MAX_VALUES}")
    try:
        return [float(token) for token in tokens], "text"
    except ValueError:
        pass  # 不是十进制文本，按 Base64 处理
    compact = re.sub(r"\s+", "", text)           # Base64 按固定宽度折行了，先去掉空白
    try:
        raw = base64.b64decode(compact, validate=True)
    except Exception:  # noqa: BLE001  b64decode 对非法输入抛的不止一种异常
        raise OpusXmlError("<values> 的内容既不是空格分隔的数值，也不是合法的 Base64") from None
    code = _STRUCT_CODES[declared]
    size = struct.calcsize(code)
    if len(raw) % size:
        raise OpusXmlError(f"Base64 解码后是 {len(raw)} 字节，不是 {declared} 的整数倍")
    if len(raw) // size > MAX_VALUES:
        raise OpusXmlError(f"<values> 解码后有 {len(raw) // size} 个值，超过上限 {MAX_VALUES}")
    order = (element.get("byteorder") or "INTEL").upper()
    prefix = "<" if order in ("INTEL", "LITTLE", "LSB") else ">"
    return list(struct.unpack(prefix + code * (len(raw) // size), raw)), "base64"


class Spectrum:
    """一个数据块：横轴、纵轴，以及配对参数块里的信息。"""
    __slots__ = ("key", "label", "x", "y", "params", "encoding", "ylabel", "note")

    def __init__(self, key, label, x, y, params, encoding, ylabel, note=""):
        self.key, self.label, self.x, self.y = key, label, x, y
        self.params, self.encoding, self.ylabel, self.note = params, encoding, ylabel, note

    @property
    def x_unit(self):
        return "点序号" if self.note.startswith("没有配对") else x_axis_label(self.params.get("DXU"))

    @property
    def x_step(self):
        return (self.x[-1] - self.x[0]) / (len(self.x) - 1) if len(self.x) > 1 else None


def _params_of(block):
    """把参数块读成 {参数名: 原始文本}。"""
    params = {}
    for par in block.iter("parameter"):
        name = (par.get("name") or "").strip()
        if _KEY_RE.fullmatch(name):
            params[name] = (par.text or "").strip()
    return params


def parse_file(path):
    """解析一个 OPUS 导出的 XML 文件，返回 OpusXml 对象。"""
    target = normalized_path(path)
    try:
        with target.open("rb") as fh:
            raw = fh.read(MAX_FILE_BYTES + 1)       # 最多多读 1 字节，用来判断是否超限
    except OSError as e:
        raise OpusXmlError(f"无法读取文件: {getattr(e, 'strerror', e)}") from None
    if len(raw) > MAX_FILE_BYTES:
        raise OpusXmlError(f"文件超过大小上限 {MAX_FILE_BYTES} 字节，已拒绝解析")
    text = _decode(raw)
    # 解析前的检查：DOCTYPE / ENTITY 一律拒绝，解析器不需要也不会展开任何实体
    if _FORBIDDEN.search(text):
        raise OpusXmlError("文件里含有 DOCTYPE 或 ENTITY 声明，已拒绝解析")
    if _xml_fromstring is None:
        raise OpusXmlError("缺少依赖 defusedxml，请先运行: pip install defusedxml")
    try:
        root = _xml_fromstring(text)
    except Exception as e:  # noqa: BLE001  defusedxml 对实体、外部实体和格式错误抛的异常类型不同
        raise OpusXmlError(f"XML 解析失败，已拒绝: {_first_line(e)}") from None
    if root.tag != ROOT_TAG:
        raise OpusXmlError(f"不是 OPUS 导出的 XML（根元素是 <{root.tag}>，应为 <{ROOT_TAG}>）")
    return OpusXml(os.fspath(path), root)


def _first_line(exc):
    return str(exc).strip().splitlines()[0] if str(exc).strip() else exc.__class__.__name__


class OpusXml:
    """一个 OPUS 导出的 XML 文件。

    path       : 文件路径
    spectra    : [(块名, Spectrum)]，按文件里的顺序
    params     : {块名: {参数名: 原始文本}}，所有参数块
    labels     : {块名: 中文说明}
    others     : 既不是数据也不是参数的块名（历史记录、评估报告……），内容不解析
    warnings   : 解析过程中发现的问题（不影响其余内容）
    """
    def __init__(self, path, root):
        self.path = os.fspath(path)
        self.spectra, self.params, self.labels, self.warnings = [], {}, {}, []
        # 先读完所有参数块，数据块要用配对参数块里的信息生成横轴
        for block in root:
            # 块名以 __ME 结尾的是评估报告，里面是报告表格，这里不解析
            self.labels[block.tag] = BLOCK_LABELS.get(block.tag) or ("评估报告" if block.tag.endswith("__ME") else "")
            if block.find(".//values") is None:
                params = _params_of(block)
                if params:
                    self.params[block.tag] = params
        for block in root:
            if block.find(".//values") is None:
                continue
            for ydata in block.iter("Ydata"):
                values = ydata.find("values")
                if values is None:
                    self.warnings.append(f"{block.tag}: <Ydata> 里没有 <values>，已跳过")
                    continue
                self._add_spectrum(block.tag, ydata, values)
        data_tags = {tag for tag, _ in self.spectra}
        self.others = [tag for tag in self.labels if tag not in self.params and tag not in data_tags]

    def _add_spectrum(self, tag, ydata, values):
        y, encoding = decode_values(values)
        label = BLOCK_LABELS.get(tag, tag)
        ylabel = ydata.get("ylabel")
        declared_n = values.get("numvalues")
        if declared_n is not None:
            try:
                declared_n = int(declared_n)
            except ValueError:
                declared_n = None
        if declared_n is not None and declared_n != len(y):
            self.warnings.append(f"{tag}: numvalues 写的是 {declared_n}，实际有 {len(y)} 个值")
        status = self.params.get("Data_Parameters_" + tag, {})
        try:
            npt = int(float(status.get("NPT", len(y))))
            fxv, lxv = float(status["FXV"]), float(status["LXV"])
        except (KeyError, ValueError):
            # 没有配对的数据参数块：数据照常显示，横轴只能用点序号
            note = "没有配对的数据参数块，横轴是点序号"
            self.warnings.append(f"{tag}: {note}")
            self.spectra.append((tag, Spectrum(tag, label, list(range(len(y))), y, status, encoding, ylabel, note)))
            return
        if npt < 1 or npt > len(y):
            self.warnings.append(f"{tag}: NPT={npt}，但数据块里只有 {len(y)} 个值，已跳过")
            return
        note = ""
        if npt != len(y):
            note = f"NPT={npt}，数据块里有 {len(y)} 个值，取前 {npt} 个"
            self.warnings.append(f"{tag}: {note}")
            y = y[:npt]
        csf = float(status.get("CSF") or 1)
        if csf != 1:
            y = [v * csf for v in y]
        step = (lxv - fxv) / (npt - 1) if npt > 1 else 0.0
        x = [fxv + step * i for i in range(npt)]
        if npt > 1:
            x[-1] = lxv
        self.spectra.append((tag, Spectrum(tag, label, x, y, status, encoding, ylabel, note)))

    def key_params(self):
        """整理出最常用的几个字段，用于文件信息面板。"""
        out = {}
        for name, block, key in (
                ("样品名", "Sample_Parameters_", "SNM"), ("操作员", "Sample_Parameters_", "CNM"),
                ("公司", "Sample_Parameters_", "CPY"), ("部门", "Sample_Parameters_", "DPM"),
                ("实验名", "Sample_Parameters_", "EXP"), ("样品形态", "Sample_Parameters_", "SFM"),
                ("仪器类型", "Instrument_Parameters_", "INS"), ("仪器序列号", "Instrument_Parameters_", "SRN"),
                ("分辨率", "Acquisition_Parameters_", "RES"), ("样品扫描次数", "Acquisition_Parameters_", "NSS"),
                ("背景扫描次数", "Acquisition_Parameters_Rf", "NSR"), ("变迹函数", "FT_-_Parameters_", "APF"),
                ("扫描速度", "Optic_Parameters_", "VEL"), ("光源", "Optic_Parameters_", "SRC"),
                ("分束器", "Optic_Parameters_", "BMS"), ("探测器", "Optic_Parameters_", "DTC")):
            value = self.params.get(block, {}).get(key)
            if value:
                out[name] = value
        for tag, sp in self.spectra:
            if sp.params.get("DAT"):
                out["测量日期"] = sp.params["DAT"]
            if sp.params.get("TIM"):
                out["测量时间"] = sp.params["TIM"]
            break
        return out
