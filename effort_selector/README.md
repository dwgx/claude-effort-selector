# effort_selector — Claude Code `/effort` 选择器复刻(可独立运行)

从 SmartCLI 拉出的自包含副本。`effort_selector.py` + 它依赖的整个 `ui/` 引擎包都在这个文件夹里,不需要原仓库就能跑。

## 运行

先设置 UTF-8(Windows 上必须,否则紫色方块/框线字符会崩):

PowerShell:
```powershell
$env:PYTHONIOENCODING="utf-8"
cd "$env:USERPROFILE\OneDrive\Desktop\effort_selector"
python effort_selector.py                 # 交互模式:← / → 切换,Enter 确认,Esc 退出
python effort_selector.py --once --stage ultracode --frame 1   # 单帧(确定性)
```

- 交互模式:方向键在 low / medium / high / xhigh / max / ultracode 之间移动。
- `--once --stage <S> --frame <N>`:渲染某个阶段的第 N 帧后退出,方便逐帧对比。
- ultracode 阶段有紫色涟漪(cosine 波、8 级 violet 调色板、白字叠加),从标记处向外扩展;其它阶段是干净的灰字 + 各自强调色(max=彩虹、xhigh=微光扫过)。

## 说明

- 涟漪真正由引擎的 `ui/field.py::Ripple` 逐格采样生成(不是内联数学)。
- 需要 Python 3.x。纯标准库,无第三方依赖。
- 依据 claude.exe 反编译源码 1:1 移植;布局常量、阶段配色、涟漪数学都是真实实现的值。
