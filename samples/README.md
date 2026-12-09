# GUI 方案样板

给 ILife798 做「更美观的界面」时，这条路可选的东西不多，按「好看程度 / 依赖成本」排：

| 方案 | 视觉上限 | 依赖与体积 | 许可 | 适合本项目？ |
|---|---|---|---|---|
| **tkinter + ttk 自搓主题** | ★★☆ 扁平深色能看，但没圆角/阴影/动画 | 无，stdlib | PSF | ✅ 现在就在用，塞进 release 零成本 |
| **tkinter + sv-ttk** | ★★★ 直接变 Win11 观感 | 一个 .tcl + 一个 py（约 90 KB，可内嵌） | MIT | ✅ 最省事的「一眼新」 |
| **customtkinter** | ★★★ 圆角、暗色、现代控件齐全 | pip 1 个包，约 2 MB | MIT | ✅ 想写少量代码就好看 |
| **pywebview + HTML/CSS** | ★★★★★ 就是网页，想多好看都行 | pip 1 个包；Windows 用系统 WebView2（已装） | BSD | ✅✅ 推荐：美观/成本比最高 |
| **PySide6 / PyQt6** | ★★★★ 原生控件 + QSS | 60–100 MB | LGPL / GPL | ⚠️ 体积大；PyQt 是 GPL |
| **Flet** | ★★★★ 类 Flutter 观感 | 打包后 60 MB+ | Apache | ⚠️ 重，事件模型要重学 |
| **NiceGUI / FastAPI + 浏览器** | ★★★★★ 浏览器里随便玩 | 依赖较多，要起本地服务 | MIT | ⚠️ 适合局域网面板，不适合弹个验证码 |
| **Textual** | ★★★ 终端里的 TUI | pip 1 个包 | MIT | ⭕ 只在不想开窗口时有意义 |
| **Dear PyGui** | ★★★ 即时模式、跑得快 | pip 1 个包 | MIT | ⭕ 适合图表面板，不适合表单 |

## 本目录两个可直接跑的样板

```bash
python samples/gui_dark_ttk.py samples/_cap_demo.png     # 零依赖，纯 tkinter/ttk
pip install pywebview
python samples/gui_webview.py samples/_cap_demo.png      # HTML/CSS 界面
```

- `gui_dark_ttk.py`：深色扁平主题（`apply_theme` 集中配色）+ 卡片 + 聚焦描边输入框 + hover 按钮，
  把 `CaptchaCard` 直接塞进现有 PySide6 图形界面（`ilife798_gui_dialogs`）的验证码流程就能用。
- `gui_webview.py`：整页 HTML/CSS（圆角、阴影、过渡动画、居中大字输入），
  Python 只提供 `submit / cancel / refresh` 三个 API，验证码以 data-URI 传进 WebView。

## 如果让我选

1. **想保持零依赖、只把现有窗口做好看** → `sv-ttk`：把它的 `sv.tcl` + `sv_ttk.py` 塞进 `tools/`，
   `sv_ttk.set_theme("dark")` 一行搞定，体积百来 KB。
2. **想真做出「这不像 Python 程序」的效果** → `pywebview` + 本目录的 `gui_webview.py`，
   HTML/CSS 随便改，Windows 上不额外装浏览器（WebView2 系统自带）。
3. **不差体积、要原生控件和复杂表格** → `PySide6`（LGPL，可商用；别用 PyQt 的 GPL 版）。
