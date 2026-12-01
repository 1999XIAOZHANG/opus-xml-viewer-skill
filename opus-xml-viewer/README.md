# opus-xml-viewer-skill

> Bruker OPUS 导出的 XML 光谱文件的 Agent 解析 Skill：生成可交互的单文件 HTML 页面，或只输出 JSON 摘要。
> 纯 Python，唯一的依赖是 defusedxml。

OPUS 导出的 XML 是纯文本，但里面有 Base64 编码的数据块和上百个三字母缩写的参数，直接读很费劲。
`opus-xml-viewer-skill` 把解析和画图封装成标准 Agent Skill：Agent 加载之后，可以直接回答
"这个文件的分辨率是多少""1735 附近有没有峰"，并把一个能点开的页面交给用户。

## 功能

1. 解析 OPUS 导出的 XML：数据块、参数块、带中文说明的参数缩写
2. 生成自包含的 HTML 页面，双击即开，不联网，不需要商业软件
3. 悬停读数、点击钉住数据点、滚轮缩放、拖动平移、寻峰、叠加对比、参数筛选、导出 CSV
4. 批量模式：每个文件一个页面，外加索引页；读不了的文件列明原因
5. `--info` / `--json` 输出结构化摘要，适合 Agent 读取
6. 解析前拒绝 DOCTYPE / ENTITY，限制文件大小；页面里嵌入的数据全部转义
7. 遵循 Agent Skill 规范（`SKILL.md`），脚本也可以当普通命令行工具用

## 快速开始

要求 Python 3.8 及以上。

```bash
git clone https://github.com/1999XIAOZHANG/opus-xml-viewer-skill.git
cd opus-xml-viewer-skill/opus-xml-viewer

# 唯一的依赖：防 XML 实体攻击的解析库
pip install -r requirements.txt

# 生成演示数据（全部是程序合成的）
python scripts/opus_xml_writer.py --demo-dir demo

# 1) 单个文件 -> demo/demo_mir.html
python scripts/opus_to_html.py demo/demo_mir.0.xml --out demo/demo_mir.html

# 2) 一个目录 -> demo/html/index.html 和每个文件的页面
python scripts/opus_to_html.py demo/data --out-dir demo/html

# 3) 只要参数，不要图
python scripts/opus_to_html.py demo/demo_mir.0.xml --info

# 自测
python tests/test_opus_xml.py
```

## 项目结构

```
opus-xml-viewer-skill
├── SKILL.md              # Skill 说明，Agent 读它来决定何时、如何调用
├── scripts/
│   ├── opus_xml.py        # 解析核心：两种数据写法、横轴生成、安全检查
│   ├── opus_to_html.py    # 生成 HTML 页面 / 批量索引页 / JSON 摘要
│   ├── opus_xml_writer.py # 生成合成的演示文件
│   └── viewer/            # 页面脚本和样式，生成时内嵌进 HTML
│       ├── viewer.js
│       └── viewer.css
├── tests/
│   └── test_opus_xml.py   # 自测脚本
├── requirements.txt
└── README.md
```

演示数据不在仓库里，用 `opus_xml_writer.py` 本地生成即可——光谱、样品名、人员、仪器信息全部由程序合成。
生成后 `demo/` 下是 `data/`（10 个文件，其中 3 个故意读不了）和 `demo_mir.0.xml` 一个单文件。
合成文件的三个数据块是自洽的：吸光度 = log10(背景单通道 / 样品单通道)。

## 页面操作

| 操作 | 效果 |
|---|---|
| 顶部标签 | 切换数据块（吸光度、样品单通道、背景单通道……） |
| 鼠标悬停 | 显示离它最近的点：序号、横坐标、纵坐标，以及同一横坐标处其他数据块的取值 |
| 单击 | 把点钉住，右侧列表可以复制、清空；再点一次取消 |
| ← / → | 逐点移动选中的点 |
| 滚轮 / 拖动 / 双击 | 缩放 / 平移 / 复位 |
| 寻峰 | 找局部极大（峰）或极小（谷），按高低排序，点一条就钉到图上 |
| 归一化叠加 | 所有数据块各自归一化后叠在一起，用来比较形状 |
| 导出 CSV | 当前数据块，带 BOM，Excel 直接打开不乱码 |
| 筛选框 | 按缩写、中文说明或值筛选参数，例如输入 `RES` |
| 地址栏 `#AB@1650` | 打开时直接选中吸光度块并钉住离 1650 最近的点 |

## 文件格式要点

OPUS 导出的 XML 根元素是 `<OPUSDataFile>`，下面挂着两类块：

| 部分 | 内容 |
|---|---|
| 数据块 | `<AB>`、`<ScSm>`、`<ScRf>` 等，里面是 `<Ydata><values>`，只有纵坐标 |
| 参数块 | `<Data_Parameters_AB>`、`<Sample_Parameters_>` 等，里面是 `<parameter name="…">值</parameter>` |
| 其他块 | `<History/>`、评估报告 `<…__ME>`，内容不解析，只在页面上列出名字 |

四个容易踩的坑：

1. **`<values>` 有两种写法。** 属性都写着 `format="FLOAT32" byteorder="INTEL"`，内容可能是 Base64
   编码的小端 float32，也可能是空格分隔的十进制文本。要按内容判断，不能只看属性。
2. **Base64 文本按固定宽度折行。** 解码前要先去掉空白。
3. **横轴是算出来的。** 用配对参数块里的 `FXV`（起始）、`LXV`（结束）、`NPT`（点数）等间隔生成。
4. **同一个文件里各数据块的点数可以不同。** 背景单通道通常比样品单通道多几个点，范围更宽。

详细的处理方式见 `SKILL.md`。

## 安全说明

- XML 来自仪器或他人的导出目录，属于不可信输入。解析前限制文件大小（64 MB），出现 `<!DOCTYPE`
  或 `<!ENTITY` 直接拒绝；解析交给 `defusedxml`，不展开实体、不读外部实体。
- 页面里嵌入了来自文件的文字。数据以 JSON 形式嵌入，`<`、`>`、`&` 一律转义；页面脚本只用
  `textContent` 写文字，不拼 HTML。自测里有一条专门检查样品名含 `</script>` 时的表现。
- 输出只允许写 `.html` 文件，路径里不能带 `..`。脚本不修改源文件。
- 生成的页面包含样品名、操作员、仪器编号等信息，对外分享前注意脱敏。

## 验证情况

- 在 OPUS 导出的一批真实文件上验证：全部解析成功，两种数据写法都覆盖到；每个数据块的实际最值
  都与参数块记录的 `MNY` / `MXY` 一致；整批生成页面没有一条警告。
- 自测脚本 11 项：两种数据写法的写出与读回、三个数据块的自洽性、带 DOCTYPE / 实体的文件被拒绝、
  文件大小限制、各类错误文件、单文件页面、嵌入数据的转义、批量转换与索引页、JSON 摘要、
  命令行默认行为、缺少 defusedxml 时的提示。
- 页面在 Edge（Chromium 内核）上用自动化脚本实测过悬停、点击、寻峰、缩放、叠加、筛选、深链接。

## 局限

- 只处理二维数据块（吸光度、单通道光谱等）。三维数据没有覆盖。
- 横轴按等间隔生成，不做单位换算。
- 寻峰是简单的局部极值法，不做基线校正，峰位和 OPUS 自带的寻峰结果可能有出入。
- 参数的中文说明按 OPUS 的参数命名整理，没有收录的参数只显示缩写。
- 没有在其他浏览器上逐一测试。
- 要读二进制的 `.0` 文件、批量体检、导出光谱矩阵，请用 [opus-reader-skill](https://github.com/1999XIAOZHANG/opus-reader-skill)。

## 适用场景

过程分析（PAT）、实验室光谱数据的快速查看、结果分享和归档检查。

## 许可

MIT

OPUS 是 Bruker Corporation 的商标，本项目与该公司无关。
