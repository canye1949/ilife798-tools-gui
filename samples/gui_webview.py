# -*- coding: utf-8 -*-
"""pywebview 方案样板：界面用 HTML/CSS 写，窗口用系统 WebView2（Win10/11 自带）。

相比 tkinter，这条路能做出真正的圆角、阴影、渐变、动画，代价是多一个 pip 包：

    pip install pywebview

跑法：python samples/gui_webview.py [验证码.png]
"""

from __future__ import annotations

import base64
import sys

PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<style>
:root{--bg:#141417;--card:#1d1d22;--line:#2c2c34;--fg:#ececf1;--dim:#8f8f9a;--acc:#5aa9ff;--ok:#4cc38a}
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:var(--bg);color:var(--fg);
  font:14px/1.5 'Microsoft YaHei UI','Segoe UI',sans-serif;user-select:none}
.wrap{display:flex;flex-direction:column;gap:14px;padding:22px}
h1{margin:0;font-size:17px;letter-spacing:.3px}
.sub{margin:0;color:var(--dim);font-size:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px;
  box-shadow:0 8px 28px rgba(0,0,0,.35)}
.cap{display:block;width:100%;border-radius:10px;background:#101013;image-rendering:pixelated}
.key{margin:10px 0 0;color:var(--dim);font:11px/1.4 'Cascadia Mono',monospace}
input{margin-top:12px;width:100%;padding:12px;border-radius:10px;border:1px solid var(--line);
  background:#101013;color:var(--fg);text-align:center;letter-spacing:.35em;
  font:20px 'Cascadia Mono',monospace;outline:none;transition:border-color .15s,box-shadow .15s}
input:focus{border-color:var(--acc);box-shadow:0 0 0 3px rgba(90,169,255,.18)}
.hint{margin:8px 0 0;color:var(--dim);font-size:11px;text-align:center}
.row{display:flex;gap:10px;margin-top:14px}
button{flex:1;padding:11px;border:0;border-radius:10px;font-size:13px;cursor:pointer;
  transition:transform .08s,background .15s}
button:active{transform:scale(.98)}
.ghost{background:#26262d;color:var(--fg)}
.ghost:hover{background:#313139}
.primary{background:var(--acc);color:#0b1219;font-weight:700}
.primary:hover{background:#79bbff}
</style></head><body>
<div class="wrap">
  <div>
    <h1>ILife798 · 图形验证码</h1>
    <p class="sub">看完图直接输入，回车提交</p>
  </div>
  <div class="card">
    <img id="cap" class="cap" alt="captcha">
    <p class="key" id="key">captcha-key = -</p>
    <input id="code" maxlength="6" autofocus placeholder="····">
    <p class="hint" id="hint">回车提交 · Esc 取消</p>
    <div class="row">
      <button class="ghost" onclick="pywebview.api.refresh()">换一张</button>
      <button class="ghost" onclick="pywebview.api.cancel()">取消</button>
      <button class="primary" onclick="submitCode()">确定</button>
    </div>
  </div>
</div>
<script>
const input = document.getElementById('code');
function submitCode(){
  const v = input.value.trim();
  if(!v){ document.getElementById('hint').textContent = '先看图输入'; return; }
  pywebview.api.submit(v);
}
input.addEventListener('keydown', e => {
  if(e.key === 'Enter') submitCode();
  if(e.key === 'Escape') pywebview.api.cancel();
});
</script></body></html>"""


class Api:
    """JS 侧 pywebview.api.* 调到这里，返回值会回给 JS。"""

    def __init__(self, window_ref, png_path: str = "", key: str = "") -> None:
        self._win = window_ref
        self.png_path = png_path
        self.key = key
        self.result = None

    def submit(self, code: str) -> bool:
        self.result = (code or "").strip()
        if self._win:
            self._win.destroy()
        return True

    def cancel(self) -> bool:
        self.result = None
        if self._win:
            self._win.destroy()
        return True

    def refresh(self) -> dict:
        """真项目里这里重新拉码；样板只回当前图，方便看交互。"""
        return {"ok": True}


def data_uri(path: str) -> str:
    with open(path, "rb") as handle:
        raw = handle.read()
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        import webview
    except Exception:
        print("没装 pywebview：pip install pywebview（Windows 用系统自带的 WebView2，不再额外装浏览器）")
        return 2
    png_path = args[0] if args else ""
    window = webview.create_window("ILife798 · 验证码", html=PAGE, width=460, height=560,
                                   resizable=False, background_color="#141417")
    api = Api(window, png_path=png_path)
    window.expose(api.submit, api.cancel, api.refresh)

    def on_loaded() -> None:
        if png_path:
            window.evaluate_js("document.getElementById('cap').src = %r" % data_uri(png_path))
        window.evaluate_js("document.getElementById('code').focus()")

    window.events.loaded += on_loaded
    webview.start()
    print("输入：%s" % (api.result or "（取消）"))
    return 0 if api.result else 1


if __name__ == "__main__":
    sys.exit(main())
