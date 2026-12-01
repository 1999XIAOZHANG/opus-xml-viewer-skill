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

```bash
git clone https://github.com/1999XIAOZHANG/opus-xml-viewer-skill.git
cd opus-xml-viewer-skill

# 唯一的依赖
pip install -r opus-xml-viewer/requirements.txt

# 生成演示数据（全部是程序合成的）
python opus-xml-viewer/scripts/opus_xml_writer.py --demo-dir demo

# 单个文件 -> demo/demo_mir.html
python opus-xml-viewer/scripts/opus_to_html.py demo/demo_mir.0.xml --out demo/demo_mir.html

# 一个目录 -> demo/html/index.html 和每个文件的页面
python opus-xml-viewer/scripts/opus_to_html.py demo/data --out-dir demo/html

# 只要参数
python opus-xml-viewer/scripts/opus_to_html.py demo/demo_mir.0.xml --info

# 自测
cd opus-xml-viewer && python tests/test_opus_xml.py
```

要求 Python 3.8 及以上。

## 仓库结构

```
opus-xml-viewer-skill/
├── README.md                 # 本文件
├── LICENSE
├── .gitignore
└── opus-xml-viewer/          # ← 上传到 SkillHub 的就是这个文件夹
    ├── SKILL.md               # Skill 说明：何时用、怎么调、输出怎么读
    ├── README.md
    ├── requirements.txt
    ├── scripts/
    │   ├── opus_xml.py        # 解析核心：两种数据写法、横轴生成、安全检查
    │   ├── opus_to_html.py    # 生成 HTML 页面 / 批量索引页 / JSON 摘要
    │   ├── opus_xml_writer.py # 生成合成的演示文件
    │   └── viewer/            # 页面脚本和样式，生成时内嵌进 HTML
    └── tests/
        └── test_opus_xml.py   # 自测脚本
```

演示数据不在仓库里，用 `opus_xml_writer.py` 本地生成即可——光谱、样品名、人员、仪器信息全部由程序合成。
生成后 `demo/` 下是 `data/`（10 个文件，其中 3 个故意读不了）和 `demo_mir.0.xml` 一个单文件。

## 在 Agent 里使用

把 `opus-xml-viewer/` 文件夹路径配置给 Agent 即可。`SKILL.md` 里说明了何时调用、怎么调用、输出怎么读。
典型用法：

```
用户：帮我看一下这个 OPUS 导出的 XML，1735 附近是不是有个峰
Agent：调用 opus_to_html.py 生成页面
       → 汇报：页面路径；吸光度 1659 点，范围 4000 → 800 cm⁻¹
       → 告诉用户在页面里点「寻峰」，或直接发 #AB@1735 的链接
```

## 文档

- 使用说明、页面操作与安全约束：[opus-xml-viewer/SKILL.md](opus-xml-viewer/SKILL.md)
- 文件格式要点与验证情况：[opus-xml-viewer/README.md](opus-xml-viewer/README.md)

## 相关项目

- [opus-reader-skill](https://github.com/1999XIAOZHANG/opus-reader-skill)：读 OPUS 的二进制 `.0` 文件，批量体检、导出光谱矩阵

## 许可

MIT

OPUS 是 Bruker Corporation 的商标，本项目与该公司无关。
