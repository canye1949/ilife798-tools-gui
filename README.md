# ilife798-pc

ILife798 App「积分任务」链路的 PC 移植版：纯 Python 标准库，无第三方依赖，跑在 Python 3.8+（CI 用 3.11）。
不包含设备控制，只保留 **登录 → 拉任务 → 每日签到 → 逐轮执行 → 到账核验**。

配套的 GitHub Actions 工作流已经把「每天定时跑一遍」「离线测试」和「每次推送自动发 release」都接好了。

第一次用先双击 `setup.bat` 做环境自检与自动补全，再双击 `run.bat` 进菜单。

## 致敬

本项目的一切都建立在原项目之上：

**[ilife798/ilife798](https://github.com/ilife798/ilife798)** —— 慧生活 798 三方端。
接口路径、签名算法（`md5(adId + bucket + token[-8:] + uid[-8:] + salt)`）、双通道的
`ApplicationType` 与版本号配对、任务列表结构、签到与到账核验的语义，全部来自它；
这里的 Python 只是把同一套协议换了个运行时重写，**没有它就没有这份代码**。
原项目本身也标注了它感谢 [Jursin](https://github.com/Jursin) 的工作 —— 这条链路上的贡献都值得被记住。

如果你在找功能完整、带设备控制的原版客户端，请直接去用原项目；
这份仓库只做一件事：把「登录 → 拉任务 → 签到 → 逐轮执行 → 到账核验」搬到 PC 上跑批。

> 协议与接口的著作权归原作者；本仓库仅做学习与自用层面的移植，不含任何破解或绕过授权的内容。

## 图形界面（PySide6）

命令行那套是「能干活」，这一套是「看着像产品」：深色扁平主题、侧边栏三页、底部常驻日志。
**界面只是壳子**，登录、跑批、到账核验、账号读写全部复用 `ilife798_*.py`，CLI 与 Actions 用法一点没变。

![跑批页](samples/shots/live-batch.png)

| 页面 | 干什么 |
|---|---|
| **跑批** | 账号源 / 并发 / 串并模式 / dry-run / 轮次上限 / 跑完关机 → 开始·停止 → 结果表（本轮结果与积分增量合并）+ 四块汇总指标 |
| **账号** | 账号文件可单独选（只管本页）+ 清单（uid·通道·手机·配额·到期）+ 联网查可用积分与钱包 + 登录 / 改配额 / 改通道 / 删除 / **Actions 管理**（三边对数 · 同步上传 · 触发跑批 · 触发查积分，后台线程不冻界面） |
| **设置** | 默认账号源、报告目录与保留份数、probe 与 selftest 入口、版本与致敬 |

![账号页](samples/shots/live-accounts.png)

### 装与跑

```bash
pip install -r requirements.txt      # 只有 PySide6-Essentials，约 70 MB（CLI 不需要）
python src/ilife798_gui.py           # 自动找 C:/ilife798/accounts.json → extra.json → backup.json
python src/ilife798_gui.py --source C:/ilife798/accounts.json

# 免命令行：双击 gui.bat（找不到 PySide6 会提示装依赖并让你退回 run.bat）
```

![设置页](samples/shots/live-settings.png)

### 打包成 exe（目标机器不需要装 Python）

release 里除源码包外还有一个 `ilife798-exe-<tag>-win64.zip`：解压双击 `ILife798.exe` 就能用。

```bash
pip install -r requirements-dev.txt
python -m PyInstaller --clean --noconfirm ilife798_gui.spec
# 产物：dist/ILife798/ILife798.exe（one-folder，约 92 MB）

# 打包后自证能跑：离屏建窗 + 三页截图 + 账号行数，写 <目标>.txt 与三张 png
.\dist\ILife798\ILife798.exe --smoke build/exe-smoke.png --source samples/demo-accounts.json
```

| 项 | 值 |
|---|---|
| 形态 | PyInstaller one-folder（比 one-file 少被杀软误报，启动也快） |
| 体积 | 约 92 MB（已排除 QtWebEngine / QtQuick / QtQml / QtCharts / QtMultimedia / tkinter） |
| 隔离 | `console=False` 不弹黑框；启动失败写 `C:/ilife798/gui-error.log` 并弹提示框，不会闪一下就没 |
| 字体 | 冻结后 `PySide6/lib/fonts` 为空会画成豆腐块，入口把 `QT_QPA_FONTDIR` 指回 `C:/Windows/Fonts` |
| 数据 | 账号与基线仍在 `C:/ilife798/`，exe 目录只放程序，升级替换整个文件夹即可 |

CI 同一条流程：推 main → 装依赖 → PyInstaller 打包 → 跑 `--smoke` 自检（非 OK 就中止发版）→ 两个 zip 一起传 release。

### 设计要点（想改皮肤看这里）

| 文件 | 职责 |
|---|---|
| `src/ilife798_gui_theme.py` | 调色板 + QSS 模板 + 字体挑选（`string.Template` 的 `$bg` 占位，改色只动 `PALETTE`） |
| `src/ilife798_gui_widgets.py` | 卡片、指标块、日志面板、表格工厂 |
| `src/ilife798_gui_workers.py` | 全部 `QThread`：跑批、查积分、拉验证码、发短信、登录、跑 CLI 子命令 |
| `src/ilife798_gui_pages.py` | 跑批 / 账号 / 设置三页 |
| `src/ilife798_gui_dialogs.py` | 登录（图形码 + 短信码）与改配额 |
| `src/ilife798_gui_main.py` | 主窗：侧边栏 + 页面栈 + 日志分栏 + 状态栏 |

几条刻意的约定：

- **线程不碰控件**：业务函数只 emit 信号，界面在主线程更新；跑批的停止走 `StopToken`，和 CLI 同一条取消路径。
- **表格用 `QTableWidget` 够用**：账号几十到几百行、结果每轮一行，没必要上 Model/View；刷新整表时先 `setUpdatesEnabled(False)`。
- **日志是唯一的输出口**：`print` 的 CLI 输出被 `ScriptWorker` 逐行接管，颜色按 `ok / warn / err` 分。
- **配额列直接读原始 JSON**：`load_accounts()` 只保留 uid/token，`expires_at` / `last_run` 会被丢掉，所以页面另外读一份原始条目按 uid 合并。

### 已知取舍

- 登录窗一次处理一个通道；「两个都要」就登录两次（App 1,1 与 小程序 1,5 各一条短信）。
- 主题只有深色一套：亮色要另配一套 `PALETTE` 并给 `apply_theme` 加参数。
## 目录

| 路径 | 说明 |
|---|---|
| `src/ilife798_pc.py` | 主程序：签名协议、登录、任务合并、签到、跑任务、到账核验 |
| `src/ilife798_batch.py` | 多账号批量：账号级并发 / 串行、停止、限额、报告 |
| `src/ilife798_quota.py` | 账号配额：只有到期日 `expires_at` + 每天一次 `last_run`；老次数配额走 `migrate-runs` 折算 |
| `src/ilife798_store.py` | 账号文件读写：按 uid 合并 / 覆盖 token、原子落盘、写前留 `.bak` |
| `src/ilife798_reports.py` | 报告落盘与保留份数 |
| `src/ilife798_balance.py` | 积分基线：跑批结束自动对比上次 `totalScore` 算增量（UP / SAME / DOWN / NEW / ERROR） |
| `src/ilife798_power.py` | 跑完自动关机：按平台造关机命令、执行、dry-run 预览（CLI / 启动器 / GUI 共用） |
| `src/ilife798_menu.py` | 交互式控制台（本机用） |
| `src/ilife798_launch.py` | 统一启动器（本机用，Windows 友好） |
| `src/accounts.example.json` | 账号配置模板 |
| `tests/` | 离线测试：单元、mock 端到端、多账号并发、配额、登录轮次、积分增量、跑完关机 |
| `src/ilife798_captcha_gui.py` | 验证码小窗（tkinter）：放大显示 + 输入框 + 换一张，默认方式 |
| `src/ilife798_captcha.py` | 验证码终端渲染：纯标准库解 PNG + Otsu 二值化，无窗口时兜底 |
| `src/ilife798_gui.py` | 图形界面入口（PySide6） |
| `src/ilife798_gui_theme.py` / `_widgets` / `_workers` / `_pages` / `_dialogs` / `_main` | 界面主题、零件、后台线程、三页、对话框、主窗 |
| `run.bat` / `gui.bat` | 命令行菜单 / 图形界面 启动脚本 |
| `requirements.txt` | GUI 依赖（PySide6-Essentials；CLI 不需要） |
| `src/ilife798_env.py` | 运行环境自检 + 自动补全（Python 版本 / 编码 / 标准库 / 目录 / 账号文件 / 网关） |
| `src/ilife798_sync.py` | 把账号库推成仓库 secret：加完号跑一下，新号才会在 Actions 上跑（push / status / run） |
| `setup.bat` | 双击做环境自检，能补的自动补 |
| `src/ilife798_exe.py` / `update-exe.bat` | 更新本机 exe：取最新 release（或本地打包）→ 备份 → 部署 → `--smoke` 自检 |
| `.github/workflows/ilife798.yml` | GitHub Actions：push/PR 跑测试，定时/手动跑任务 |
| `.github/workflows/points.yml` | 查积分（只读）：手动触发，查每个号的可用积分 + 钱包并出表 |
| `.github/workflows/release.yml` | 发版：每次推 main 自动打包带启动脚本的 release |
| `src/ilife798_action.py` | Actions 侧账号快照管理：三边对数 / 同步 / 单条增删 / 触发跑批 / 触发查积分（GUI 账号页「Actions 管理」按钮也是它） |
| `ilife798tools-actions-manager/` | **单独程序（有 GUI）**：只保留账号管理 + Actions 管理，删掉本地跑批；`build.py` 打源码 zip，`ilife798_actions_manager.spec` 打 exe |
| `.githooks/post-commit` + `install-hooks.bat` | 每次 commit 后自动把账号快照同步到 Actions（失败不影响提交） |
| `run.bat` / `run-menu.bat` | 便携启动脚本（放进 release 压缩包，双击即用） |
| `RELEASE-NOTE.txt` | 压缩包里的使用说明，发版时改名成 `使用说明.txt` |

## 验证码显示（默认弹小窗，终端可兜底）

登录要输图形验证码，以前是把 PNG 甩给系统图片查看器（大窗口、抢焦点、看完还得手动关）；
现在分三层，按可用性自动降级：

| 层级 | 长什么样 | 触发条件 |
|---|---|---|
| **1. 小窗（默认）** | 深色小窗口，验证码放大 3 倍居中，下面一个输入框 + `换一张` / `取消` / `确定`，回车提交、Esc 取消、输完自己关 | 有 tkinter 且有桌面显示 |
| 2. 终端字符画 | 3×3 模糊 + Otsu 二值化的 `#` 字符画，直接画在控制台里 | 没 tkinter / 纯 SSH / 设了 `file` 以外但窗开不出来 |
| 3. 系统查看器 | 老行为：PNG 交给图片查看器 | 显式 `set ILIFE798_CAPTCHA_VIEW=file` |

小窗长这样（真实截图）：验证码放 3 倍，窗口标题写着通道名，`captcha-key` 以小字显示，
输入框居中加粗等宽字体，下面一行提示「看图输入验证码，回车提交（Esc 取消）」。

```
┌─ App 1,1 图形验证码 — ILife798 ──────────┐
│          App 1,1 图形验证码               │
│   [ 6 8 8 9 ]  ← 放大 3 倍的验证码        │
│        captcha-key=F4yCYNKARV8            │
│        ┌──────────────┐                   │
│        │  ▊           │                   │
│        └──────────────┘                   │
│   看图输入验证码，回车提交（Esc 取消）    │
│          [换一张]        [取消] [确定]    │
└───────────────────────────────────────────┘
```

短信验证码用的是同一个风格的小窗（`ask_text`），输完回车就走。

实现：`src/ilife798_captcha_gui.py`（tkinter，标准库自带），图片用 `tk.PhotoImage(data=b64)` 直接从内存加载，
不落临时文件；窗口 `-topmost` 但只有 400×450 左右，开关都在你自己手里。

切换方式（命令行 > 环境变量 > 默认 `gui`）：

```bat
set ILIFE798_CAPTCHA_VIEW=gui      :: 默认：小窗
set ILIFE798_CAPTCHA_VIEW=sharp    :: 终端 # 字符画
set ILIFE798_CAPTCHA_VIEW=color    :: 终端 ANSI 彩色块
set ILIFE798_CAPTCHA_VIEW=file     :: 系统图片查看器
set ILIFE798_CAPTCHA_VIEW=off      :: 只提示图片路径
```

单独试一下小窗：`python src/ilife798_captcha_gui.py captcha-app.png`。
窗口关掉 / 按 Esc / 超时 5 分钟没输入，都会**自动退回终端输入**，不会卡住登录流程。
## 验证码终端字符画（无窗口时的兜底）

登录要输图形验证码，以前是把 PNG 甩给系统图片查看器（还弹个窗口、抢焦点）；现在默认直接画在控制台里：

```
图形验证码：C:/ilife798/captcha-app.png（994 字节，captcha-key=dkjRYyg7YA）
图形验证码（26 行，直接看下面这块）
           #######                                      #############           ######
        ###########                                    ###############          ##############
       ############                                   #################         ##############
             ######                                                ######    ##########    ##
App 1,1 看图输入图形码> 
```

实现：`src/ilife798_captcha.py` 用纯标准库（`zlib` + `struct`）解 PNG，3×3 均值模糊后用
**Otsu 自动阈值**二值化，1 像素 1 字符画成 `#`/空格 —— 干扰线糊掉、笔画留下，120×40 的图正好 120 列。

| 模式 | 效果 | 什么时候用 |
|---|---|---|
| `sharp`（默认） | 二值化的 `#` 字符画，笔画最清楚，任何终端都能显示 | 绝大多数情况 |
| `color` | ANSI 真彩色半方块（`▀` 前景=上半像素、背景=下半像素），保留原图颜色 | 想看得更接近原图、终端支持真彩色 |
| `ascii` | 灰度字符 `.:-=+*#%@` | 极简终端 |
| `file` | 回到老行为：系统图片查看器打开 | 真需要放大看 |
| `off` | 只在终端报一句图片路径 | 脚本里跑 |

切换方式（命令行 > 环境变量 > 默认 `sharp`）：

```bash
set ILIFE798_CAPTCHA_VIEW=color      # 想换回彩色块
set ILIFE798_CAPTCHA_VIEW=file       # 想用图片查看器
set ILIFE798_CAPTCHA_WIDTH=100       # 限制宽度（终端窄了会自动缩，这个强制）

python src/ilife798_captcha.py captcha-app.png --mode ascii   # 单独看一张图
```

终端画不出来（不是 PNG、交错格式、图太平没对比度）会退回文字提示并给出图片路径，不影响登录流程；
图片本身照旧落盘（`captcha-app.png` / `captcha-mini.png`），方便事后核对。
## 环境自检 / 自动补全

第一次用（或者换了台机器）先跑 `setup.bat`：它会把能自动修的都修掉，修不了的写成待办告诉你。

```bash
python src/ilife798_env.py            # 检查 + 自动补全（默认联网探一下网关）
python src/ilife798_env.py --offline  # 不探网关，纯本地检查
python src/ilife798_env.py --quiet    # 只靠退出码（0 正常 / 1 已修复 / 2 有阻塞）
```

| 检查项 | 查什么 | 能自动补吗 |
|---|---|---|
| `python` | 解释器 ≥ 3.8（唯一硬门槛，不满足退出码 2） | 不行，会给下载地址 |
| `encoding` | 控制台编码 / `PYTHONUTF8`，决定中文会不会乱码 | 会，生成 `env.bat` |
| `stdlib` | `urllib` / `json` / `hashlib` / `ssl` / `threading` … 是否齐全 | 不行，说明该重装 Python |
| `modules` | 同目录 9 个 `ilife798_*.py` 在不在（压缩包解没解全） | 不行，提示重新解压 |
| `data dir` / `reports` | `C:/ilife798` 与报告目录能建能写 | 会，直接建出来 |
| `accounts.json` | 存在且是合法 JSON；空数组算合法但会提示 | 会，建一个空模板 |
| `balance-state.json` | 积分基线完好 | 会，损坏的挪成 `.broken` 再重建 |
| `env.bat` | UTF-8 三件套启动脚本 | 会，每次覆盖写 |
| `network` | 网关 `i.ilife798.com:443` TLS 握手 | 不需要修，连不上只算提示 |

检查结果同时落到 `C:/ilife798/env-report.json`（含 Python 版本、可执行路径、逐项明细），
排查「为什么这台机器跑不起来」时先看这个文件。

`setup.bat` 就是包着它的一层：设好 UTF-8、找不到 `tools/` 就退回 `src/`、跑完 `pause` 不闪退。
## 本地跑

```bash
python src/ilife798_pc.py selftest     # 签名/限流离线校验
python src/ilife798_batch.py selftest  # 批量逻辑离线校验

python src/ilife798_batch.py run --source accounts.json --workers 3 --dry-run
bash tests/run_tests.sh                # 与 CI 完全一致的测试入口（自己设 PYTHONPATH=src）
```

`accounts.json` 形如：

```json
[
  {"name": "账号A", "uid": "652663612", "app_token": "…", "mini_token": "…", "expires_at": "2026-12-31"},
  {"name": "账号B", "uid": "652663613", "app_token": "", "mini_token": "…", "expires_at": "2026-11-26", "last_run": "2026-11-24"}
]
```

`expires_at` 到期当天 23:59:59 之后，该账号连同凭证一起删除；
`last_run` 记录「最后一次跑批是哪天」，同一账号**每天最多跑一次**，第二天自动恢复。

**配额规则（2026-11-24 起：只按日期算，次数制已废弃）**

| 场景 | 行为 |
|---|---|
| 配额维度 | 只有到期日 `expires_at`；`runs_left` 字段不再写入，读到时迁移 |
| 跑批频率 | 一天一次：`last_run == 今天` 的账号本轮直接跳过（dry-run 不写 `last_run`） |
| 录入 / 登录**新账号** | 必须给到期日（`2026-12-31` / `30`=30 天 / `+30d`）；不给就拒写 |
| 老账号重登 / 补另一通道 | 沿用文件里原有的 `expires_at`，不用重填，也不会被抹掉 |
| 确实要建一条不过期的号 | 显式加 `--allow-unlimited`（GUI 是老号留空那一路） |
| 存量 `runs_left` 老数据 | `migrate-runs` 一次性折算：N 次 = 今天起 N 天，折完删字段；`runs_left <= 0` 的号直接删 |

**把次数配额折算成到期日**

```bash
python src/ilife798_menu.py migrate-runs --dry-run   # 先看折算表
python src/ilife798_menu.py migrate-runs             # 落盘（写前留 .bak）
# 启动器每次启动也会自动跑一遍迁移 + 到期清理
```

折算规则：`runs_left = N` ⇒ 到期日 = 今天 + (N-1)，即「今天起还能跑 N 天」；
原本已有更晚的 `expires_at` 时保留更晚的那个。

## 手机号登录（自动保存 token）

```bash
# App 通道 1,1
python src/ilife798_pc.py login --phone 13800000000

# 小程序通道 1,5
python src/ilife798_pc.py login --phone 13800000000 --mini

# 新号必须给到期日（不给会被拒，退出码 1）；30 = 30 天
python src/ilife798_pc.py login --phone 13800000000 --expires 30

# 显式建一条不过期的号
python src/ilife798_pc.py login --phone 13800000000 --allow-unlimited

# 只打印、不写文件
python src/ilife798_pc.py login --phone 13800000000 --no-save
```

第一次不带 `--sms-code` 会先把图形验证码存成 `captcha.png` 并打印 `captcha-key`，看图后带上
`--captcha-key`/`--graph-code`/`--sms-code` 再跑一次。

**登录成功后 token 会直接写进账号库**（默认 `C:/ilife798/accounts.json`，可用 `--file` 改）：

- 新 uid 追加一条；同 uid 用新 token **覆盖旧的**（重新登录通常就是因为旧 token 过期了），
  日志里会显示「覆盖旧 token」，另一通道的 token 保持不变；
- 写文件前把旧文件复制成 `.bak`，写入用 `.tmp` + `os.replace`，中途被杀不会留下半个 JSON；
- 账号文件不是合法 JSON 时报错退出（退出码 1）并保留原文件，不会静默丢掉 token；
- 交互式菜单 `[3] 账号管理 → [6] 登录账号` 走的是同一套写入规则（`ilife798_store.py`），两边行为一致；
  登录完会回读文件确认 token 真的落盘，并自动刷新账号源。

### 启动器（本机一键入口）

`C:\ilife798\run.bat` 双击进菜单；也可以在 release 里下载 `ilife798-tools-*.zip`，解压后直接双击里面的 `run.bat`。
一级菜单只留跑批和少量独立工具，
**所有跟账号有关的操作都收进 `[3] 账号管理`**：

| 一级菜单 | 说明 |
|---|---|
| `[1] 批量任务控制台` | 交互调参、选账号、跑批 |
| `[2] 快速跑批` | 问 3 个问题直接跑，跑完直接打印各账号积分增量 |
| `[3] 账号管理` | **二级菜单**（见下表）：看余额 / 配额 / 录入 / 登录 / 删除 / 换源 |
| `[4] 单账号检查` | probe：网关 / 盐 / token 是否可用 |
| `[5] 自检` | selftest，离线不联网 |
| `[6] 打开账号目录` | 打开 `C:\ilife798` |

`[3] 账号管理` 二级菜单，八个入口共用同一批账号：

| 二级选项 | 说明 |
|---|---|
| `[1] 清单` | 不联网，只列 uid / 通道 / 手机，秒开 |
| `[2] 清单 + 余额` | 联网查**可用积分**和**钱包合计**（每号两个只读 GET，先打 `查询中 n/总` 进度），默认项 |
| `[3] 配额与到期` | 到期日 + 今天跑没跑，可清理到期账号 |
| `[4] 积分与余额明细` | 可用/累计积分 + 钱包明细，能只查指定号、落 JSON / 报告 |
| `[5] 录入账号` | 手工填 token → `accounts.json`（同 uid 只补空字段），**必须填到期日** |
| `[6] 登录账号` | 手机号登录，token **自动写进 `accounts.json`**（同 uid 覆盖旧值）；新号必填到期日，老号留空沿用原值 |
| `[7] 通道管理` | 给某个号补 App / 小程序 token，或只删掉指定的一条通道（另一条不动） |
| `[8] 删除账号` | 按序号删掉一个号（token 一起删，删前确认，旧文件留 `.bak`） |
| `[9] 换账号源` | 多个文件用逗号分隔；换完一级菜单顶部显示的源同步更新 |

登录/录入都直接写账号库 `accounts.json`，它本身就是跑批的账号源，所以登录完不用再改配置。
`detect_source()` 还会把老版本的 `extra.json` 当历史数据并入，升级前登录的号不会丢。

查询失败不影响看号：那一行备注列写原因，整批都失败就退化成纯清单。
老的快捷键 `[e]` / `[q]` / `[l]` / `[d]` / `[s]` 已并入这里，按了会提示改按 `[3]`，不会静默执行也不会退出。

### 单独程序：ilife798tools-actions-manager

只留「管账号」和「管 Actions」，本地跑批整套去掉；**有图形界面**（账号页 + Actions 页 + 日志窗），
命令行菜单保留作脚本入口。

```bash
cd ilife798tools-actions-manager
run.bat                                   # 图形界面（需要 pip install -r requirements.txt）
menu.bat                                  # 命令行菜单（纯标准库）
python src/ilife798_gui.py                # 不经 bat 直接跑 GUI

cd src && python ilife798_actions.py selftest      # 离线自检（命令行）
cd tests && python _actions_manager_test.py        # 68 项离线回归（gh 全打桩）
cd tests && python _gui_actions_manager_test.py    # GUI 离屏回归 + --smoke 端到端

cd .. && python build.py v2026.12.01-1              # → ilife798tools-actions-manager-<tag>.zip
python -m PyInstaller --clean --noconfirm ilife798_actions_manager.spec   # → exe
```

| 留下 | 去掉 |
|---|---|
| 清单 / 录入 / 手机号登录 / 删除 / 改到期日 / 补删通道 / 换账号源 | 本地跑批（`ilife798_batch.py`、签任务、`score-send`） |
| 积分与余额明细（只读 GET：acc-score + wallet） | 触发 Actions 跑批（`action.py` 的 `batch` / `sync.py` 的 `run`） |
| Actions 三边对数 / 同步 / 镜像增删 / 触发查积分 | 报告、积分基线、跑完自动关机、GUI 跑批页 |

关键点：调 API 的那层是重新写过的只读客户端（`src/ilife798_api.py`），只有登录 + 积分 + 钱包 +
验证码四个动作，**没有** `execute_mission` / `sign_in` / `score-send`；自检里会断言这些入口不存在，
所以「顺手在里面跑一跑任务」这条路在代码层面就是断的。

## 本地构建与发版

```bash
cd publish/ilife798-pc
bash tests/run_tests.sh                                    # 23 项离线测试
python -m PyInstaller --clean --noconfirm ilife798_gui.spec  # 出 dist/ILife798/ILife798.exe
./dist/ILife798/ILife798.exe --smoke smoke.png             # status=OK 才算打包成功
git push origin main                                       # push 触发 release.yml 自动发版
```

`release.yml` 每次 push 到 `main` 都会：跑 selftest（含 actions-manager 自检 + 回归）→ 打 `ilife798-tools-<tag>.zip`（启动脚本 + 源码）→
打 `ilife798tools-actions-manager-<tag>.zip`（单独程序源码）→ PyInstaller 打 `ilife798tools-actions-manager-exe-<tag>-win64.zip`（GUI exe，`--smoke` 自检）→
PyInstaller 打 `ilife798-exe-<tag>-win64.zip` → `--smoke` 自检 → `gh release create`。
本地手动发版：

```bash
gh release create v2026.11.24-20 ilife798-tools-*.zip ilife798-exe-*-win64.zip \
  --title v2026.11.24-20 --notes "改动摘要"
```

### 更新本机在用的 exe

CI 打好的 exe 只挂到 release，**本机 `C:/ilife798/exe/ILife798` 不会自动更新**（以前靠手工解压覆盖，容易忘）。一条命令：

```bash
update-exe.bat             # 取最新 release → 备份旧目录 → 部署 → --smoke 自检
update-exe.bat --build     # 不想等 release，用当前源码 PyInstaller 打包再部署
update-exe.bat --dry-run   # 只看会做什么，不动文件
```

- 旧目录改名成 `ILife798.bak-<时间戳>` 保留，默认只留 3 份（`--keep` 调）；
- 自检不是 `status=OK` 会报错并保留备份；要回滚就把备份目录改回 `ILife798`；
- 临时解压目录跑完自动删，不会在 `%TEMP%` 里攒 42 MB 的包。

> 建议节奏：每次 `git push` 等 release 跑完，顺手跑一次 `update-exe.bat`，本机 exe 就和线上 tag 保持一致。

## 界面布局（2026-11-23 起）

| 变化 | 以前 | 现在 |
|---|---|---|
| 日志 | 底部常驻一块，吃掉约 200px | **独立窗口**，侧边栏「日志」按钮呼出/收起，带未读计数与置顶 |
| 跑批结果 | 「本轮结果」+「积分增量」两张表各占一半 | **合并成一张表**：账号 / 通道 / 状态 / 获得 / 累计 / 上次 / 增量 / 说明 |
| 表格高度 | 与配置卡、两张表互相挤 | 配置卡固定高度，表格吃掉剩余全部高度 |

- 日志窗关掉只是隐藏，内容不丢；位置和大小用 `QSettings` 记住（`log_geometry`）。
- 未读数只统计「窗没打开时」新增的行，打开即清零。
- 增量列在跑批过程中显示 `-`，结束后按 uid 回填「上次 / 增量」两列，行序不变。
- 导出日志仍在日志窗标题栏（写进报告目录的 `gui-log.txt`）。

## 配额（2026-11-24 起：只按日期，一天一次）

配额只有一个维度：**到期日**。次数（`runs_left`）已经删掉，从代码到界面都不再出现。

| 字段 | 含义 | 谁写 |
|---|---|---|
| `expires_at` | 到期日 `YYYY-MM-DD`，当天 23:59:59 后账号连同凭证一起删除；空/缺省 = 不过期 | 登录、录入、改配额、`migrate-runs` |
| `last_run` | 最后一次真正跑批的日期 `YYYY-MM-DD`；等于今天时本轮跳过 | 跑批结束（dry-run 不写） |

一天一次的判定点在跑批入口（CLI `ilife798_batch.py run`、控制台 `[r]`、GUI「开始跑批」）：
先按 `last_run` 摘掉今天跑过的号，全部跑过就直接返回「明天再来」；真实跑完后把这批 uid 的
`last_run` 写成今天。第二天 `last_run` 不等于今天，账号自动恢复可跑。

**折算老数据**

```bash
python src/ilife798_menu.py migrate-runs --dry-run   # 先看折算表（次数 → 到期日）
python src/ilife798_menu.py migrate-runs             # 落盘，写前留 .bak
```

| 老数据 | 折算 |
|---|---|
| `runs_left = 21` | 到期日 = 今天 + 20 天（今天算第 1 天，共 21 天） |
| `runs_left = 0`（老语义「已用完」） | 直接删掉该账号 |
| 同时有 `runs_left` 与 `expires_at` | 取更晚的那个日期 |
| 只有 `expires_at` | 原样保留 |

启动器 `purge_on_start` 每次启动也会先跑一遍迁移再清到期账号，所以老文件不用手动处理。

## 查询与跑批共用一份账号文件（2026-11-28 起）

「查账号」和「跑批」读的是同一份 `accounts.json`，不需要、也不该配两份：

| 入口 | 账号源 | 会不会写这个文件 |
|---|---|---|
| GUI | 全窗口一个 `source`（`--source` → exe 同目录 → 上次记住的 → 自动探测），账号页与跑批页共用 | 登录 / 改配额 / 改通道 / 删除会写 |
| 启动器 | `accounts.json` + `extra.json`，都没有才退回 `backup.json` | 同上 |
| CLI | `run` / `accounts` 都认 `--source`，两条命令给同一个路径就是同一份 | 跑批结束写 `last_run` |

**同时运行时的保证**：

- 账号文件一律 **`.tmp` + `os.replace` 原子替换**（写前留 `.bak`）：读的一侧只会看到「旧文件」或「新文件」，
  永远看不到半个 JSON；进程被杀也不会留下被截断的账号库（以前是原地截断写，属于会丢数据的写法）。
- Windows 上 `os.replace` 与「别人正在读」会短暂互斥（读的一侧不共享删除权限），所以两侧都带退避重试：
  写侧最多重试约 1.8 秒，读侧（`quota.load_json`）重试几十毫秒。实测 80 次替换 + 紧循环读取：读取零失败。
- `tests/_quota_test.py` 锁住了这条：并发替换期间读到的永远是完整的 200 条数组。

**仍然要注意的两点**（是行为差异，不是文件问题）：

1. CLI `accounts` 查完会把积分写回 `balance-state.json`；先查再跑，跑批的「积分增量」就会变成 0（基线已被刷成当前值）。
   要么先跑批再查，要么查询时加 `--no-state`（GUI 的「联网查积分」不写基线，没这个问题）。
2. 同一个账号被两个进程同时打服务端（一边查一边跑），各自的限流器互不共享，容易撞 -98 频控。别在同一分钟里两件事都做。

### 只想换「查积分」用的那份文件

GUI 账号页表头上方有一行 **账号文件**：点「选择…」挑一份 `accounts.json`，或直接在框里改路径按回车。
它只影响本页（清单 / 联网查积分 / 登录 / 改配额 / 改通道 / 删除），**跑批页的账号源一点不变**；
选过之后记进 QSettings（键 `accounts_source`），下次打开还是它；文件被删/挪走了会自动退回默认源。

命令行本来就分得开：

```bash
python ilife798_batch.py accounts --source D:/别的/accounts.json   # 只查这份
python ilife798_batch.py run --source C:/ilife798/accounts.json    # 跑那份
```

## 通道配置（App 1,1 / 小程序 1,5）

一个账号最多两条通道，各存一个 token：`app_token`（App 1,1）与 `mini_token`（小程序 1,5）。
跑批按「有哪个用哪个」，所以补一条、删一条都是对单个字段的操作，互不影响。

```bash
# 只看每个号现在有哪几条通道（不写文件）
python src/ilife798_menu.py channel --list

# 只补小程序通道（App 通道的 token 原样保留）
python src/ilife798_menu.py channel --uid 1573e2fceec06000 --set mini=TOKEN

# 两条都要：重复给 --set
python src/ilife798_menu.py channel --uid 1573e2fceec06000 --set app=TOKEN_A --set mini=TOKEN_M

# 只删小程序通道（App 通道留着）
python src/ilife798_menu.py channel --uid 1573e2fceec06000 --clear mini --yes

# 两条都删（这个号暂时停用；跑批会跳过无 token 的号）
python src/ilife798_menu.py channel --uid 1573e2fceec06000 --clear both --yes

# 手机号登录补通道（token 自动写进这条通道，另一条不动）
python src/ilife798_menu.py channel --uid 1573e2fceec06000 --login mini
python src/ilife798_menu.py channel --uid 1573e2fceec06000 --login both      # 两条各登一次

# 账号里没存手机号时
python src/ilife798_menu.py channel --uid 1573e2fceec06000 --login app --login-phone 13800000001

# 先预览
python src/ilife798_menu.py channel --name 13800000001 --clear app --dry-run
```

`--login` 走的是和「登录账号」同一条链路：图形码 → 短信 → 短信码 → 换 token → 落盘。
区别只有两点：**只写指定的那个通道字段**，以及登录完会核对返回的 uid 是否还是这条账号
（对不上会提示，不会悄悄写成另一条）。

| `--login` 相关参数 | 说明 |
|---|---|
| `--login app\|mini\|both` | 要登录哪条通道，可重复 |
| `--login-phone 138...` | 登录手机号；不给就用账号里存的（都没有就交互问） |
| `--login-name 名字` | 登录后写入的备注名，默认沿用原条目 |
| `--captcha-key` / `--graph-code` / `--sms-code` | 和 `login` 子命令同名同义，脚本里可预先给 |

| 入口 | 位置 | 能做什么 |
|---|---|---|
| 命令行 | `ilife798_menu.py channel` | `--list` / `--set 通道=TOKEN` / `--clear 通道` / `--dry-run` |
| 启动器 | `[3] 账号管理 → [7] 通道管理` | 选号 → 补 App / 补小程序 / **手机号登录 App** / **手机号登录小程序** / 删 App / 删小程序 / 两条都删 |
| GUI | 账号页「改通道」 | 两条通道各一个输入框 + 每行一个「手机号登录」按钮，点「删除这条」清掉该通道，保存时一起落盘 |

通道名可以写 `app` / `mini` / `1,1` / `1,5` / `小程序` / `both`，大小写不敏感。
删除只清那一个字段，配额（`expires_at` / `last_run`）、备注、手机号都不动；写前照例留 `.bak`。

## 查积分与钱包余额

跑批告诉你「任务跑成了没」，余额基线告诉你「比上次多了多少」，这个功能直接告诉你
**这个号现在到底有多少分、钱包里还有多少钱**。两个都是只读 GET，不发 score-send。

**永远是实时数**：每次运行都真的联网查一遍，不读本地缓存冒充结果 —— 所以不会出现
「上次的数」或「基线里的旧值」。查不到就报错写进备注列，不拿旧数据顶上。

```bash
# 全部账号：积分 + 钱包现金/赠送/合计
python src/ilife798_batch.py accounts --source accounts.json

# 只看几个号（名字或 uid，逗号分隔）
python src/ilife798_batch.py accounts --source accounts.json --names 27.1.13,26.12.14

# 结果落 JSON（方便脚本消费）
python src/ilife798_batch.py accounts --source accounts.json --json out.json
```

输出长这样：

```
账号     通道  可用积分  累计积分  现金  赠送  钱包合计  钱包            备注
-------  ----  --------  --------  ----  ----  --------  --------------  ----
26.12.9  app   9565      43235     0.02  0     0.02      云南外事外语…
27.1.13  app   820       10510     0     0     0         山西传媒学院
共 3 个账号：积分查到 3 · 钱包查到 3 · 失败 0，可用积分合计 11825 分，钱包合计 0.05
```

### 两个积分数字不是一回事

`acc/score/acc-score` 一次返回两个数，含义完全不同：

| 列 | 接口字段 | 说明 |
|---|---|---|
| **可用积分** | `validScore` | 现在能用的余额，就是 App「积分明细」页显示的那个「可用积分」，可拿去兑换 |
| 累计积分 | `totalScore` | 历史累计（**含已花掉的**），App 只拿它算增量 |

实测同一个号 `validScore=9565` / `totalScore=43235` —— 两者差 4 倍多。
**表格主列、汇总、报告一律用可用积分**；累计积分单独一列，不做「累计 − 已用」之类的减法猜测。
到账核验（跑批增量）仍然用 `totalScore`，因为算「这一轮涨了多少」必须看累计值的差。

钱包字段（对齐 `IlifeApi.kt` 的 `getWalletOwner` / `parseWallet`）：

| 列 | 接口字段 | 说明 |
|---|---|---|
| 现金 | `aw.olCash` | 线上现金余额 |
| 赠送 | `aw.olGift` | 线上赠送余额 |
| 钱包合计 | `aw.total` | 现金+赠送（缺失时按四项相加） |
| 钱包 | `aw.ep.name` | 当前钱包（端点）名 |

另外：

- 钱包端点只认 App 通道头（`ApplicationType: 1,1`），所以优先用 `app_token`；
  只有 `mini_token` 的号会退回用它，查不到就在备注里写原因；
- 积分和钱包分开容错：一个挂了另一个照样出数，失败原因写在备注列；
- 查到的积分会顺手写回 `balance-state.json`（存的是 `totalScore`，跟跑批增量同口径），
  所以「查一次 → 下次跑批」天然接上；不想要这个副作用就加 `--no-state`；
- 启动器里走 `[3] 账号管理 → [4] 积分与余额明细` 是同一功能的交互入口（查全部 / 只查指定账号 / 存 JSON）。

## 账号页搜手机号（2026-11-29 起）

账号页快照块下面多了一行 **搜手机号**，输入即过滤：

- 手机号**任意几位**都能命中：`1380`（前段）、`1234`（中间/后段）、`139 1234`（带空格也认）；
- 匹配的是文件里的完整手机号，跟列里打码的 `138****8000` 无关；
- 清空输入框（或点框里的 ⊗）恢复全部；右侧提示写「匹配 N / 共 M」，没命中写「没有匹配（共 M 个账号）」；
- 回车 = 选中第一个命中行并滚到可见，接着「登录 / 改配额 / 改通道 / 删除」就作用在它身上；
- 搜索词带字母时顺带认 uid 和备注列（`cccc3333`、`小号丁`）；
- **只过滤表格**：账号文件不动，四个快照数字仍按全部账号统计，刷新清单也保留搜索词。

## 删除账号

三种删法共用一套规则（`ilife798_store.delete_entries`）：命中的条目连同 `app_token` / `mini_token`
一起消失，写文件前自动把旧文件复制成 `.bak`，删错了直接把 `.bak` 改回原名即可。

```bash
# 交互：启动器菜单按 [d]，列出所有号 → 选序号 → 确认
# 命令行：按 uid / 名字 / 手机号删（名字和手机号支持包含匹配）
python src/ilife798_menu.py delete --uid 1573e2fceec06000 --yes
python src/ilife798_menu.py delete --name 17386691470 --yes
python src/ilife798_menu.py delete --phone 1380000 --dry-run   # 先预览，不写文件
```

- 不带 `--yes` 时先打印命中的账号再问一次；非交互（管道/脚本）缺 `--yes` 会拒绝执行，防止误删；
- `--dry-run` 只算不写，适合先看清楚会删哪几条；
- 启动器 `[d]` 只处理普通数组格式的账号文件，App 备份 `backup.json`（对象格式）永远不改写。

## 积分增量（跑批结束自动显示）

跑批自己的「到账核验」只看「本轮开始 → 本轮结束」，进程一退就没了；而「昨天跑的那轮到底有没有真的到账」
要跨轮才看得出来。所以每个账号的 `totalScore` 会落成基线文件（默认 `C:/ilife798/balance-state.json`）：
**跑批结束自动拿本轮结果和基线比一遍，打印每个账号、每个通道的增量，再把新基线写回去**，不用另外执行检查命令。

```
===== 汇总 =====
甲：获得 30 分
合计：30 分，耗时 41.2 秒

===== 积分增量（对比上次基线） =====
账号  通道  当前积分  上次  增量  状态      备注
----  ----  --------  ----  ----  --------  ------------------
甲    app   1030      1000  +30   增长
乙    mini  500       500   +0    未变
丙    app   5         -     -     首次基线
丁    -     -         -     -     查询失败  本轮没拿到累计积分
共 4 个账号：增长 1 · 未变 1 · 下降 0 · 首次基线 1 · 失败 1，合计 +30 分
```

状态含义：

| 状态 | 含义 |
|---|---|
| `UP` | 比上次增长，给出增量 |
| `SAME` | 没变：任务没跑成，或服务端还没结算 |
| `DOWN` | 下降：被扣分，或换了通道导致口径不同 |
| `NEW` | 首次记录 / 上次通道与本次不同（两条通道的 total 不能互相减） |
| `ERROR` | 本轮没拿到累计积分（token 过期、网关不通），**保留上次基线**不被一次抖动冲掉 |

另外：

- 只在真跑（非 `--dry-run`）且确实有账号跑完时才算增量；`--no-balance-state` 连基线都不读写，只打印「汇总」；
- 基线按 uid 索引，没拿到数的账号保留旧基线；基线文件路径可用 `--balance-state` 指定；
- 基线写入是原子替换（`.tmp` + `os.replace`），中途被杀不会留下半个 JSON。

## 跑完自动关机（2026-11-28 起）

「点一下、跑完自己关」：跑批**全部收尾之后**（报告、积分增量、基线都写完）再安排关机。
Windows 走 `shutdown /s /t 60 /c "…"`，倒计时默认 60 秒，反悔就 `shutdown /a`。

```bash
# 跑完关机（默认倒计时 60 秒）
python src/ilife798_batch.py run --source C:/ilife798/accounts.json --shutdown-after

# 自定义倒计时（秒，0 = 立刻关）
python src/ilife798_batch.py run --source C:/ilife798/accounts.json --shutdown-after --shutdown-delay 300

# 只想看会执行什么命令：dry-run 不真关
python src/ilife798_batch.py run --source C:/ilife798/accounts.json --shutdown-after --dry-run
```

三个入口：

| 入口 | 怎么开 |
|---|---|
| 图形界面 | 跑批页「运行设置」里的 **跑完自动关机** 勾选框（记在 QSettings，下次打开还在） |
| 启动器 | 菜单 [2] 快速跑批时会问「跑完自动关机？y/n」 |
| 命令行 / Actions | `--shutdown-after`，配 `--shutdown-delay` 改倒计时 |

只在这些条件下才关：**真跑完了，而且至少跑了一个号**。下面这些一律不关（日志会写明原因）：

- 点了「停止」/ 出现 STOP 文件 —— 人还在机器前，别关；
- `--dry-run` —— 没发写请求，不该关；
- 跑批报错 / 会话过期；
- 本轮一个号都没跑（比如今天都跑过了，账号全被过滤掉）；
- 图形界面里跑批中**取消勾选**了（中途才勾上不会追加，下一轮生效）。

平台差异：Windows `shutdown /s /t <秒>`（安排倒计时，`/a` 撤销）；Linux `systemctl poweroff`；
macOS 走 System Events 关机；其它平台直接报「不支持」，不猜命令。

## 发版（每次更新自动 release）

每次推送到 `main`，`.github/workflows/release.yml` 都会自动打一个带启动脚本的 release，
不需要手动改版本号、也不需要手动传附件：

| 步骤 | 做什么 |
|---|---|
| 1 | 算出 tag：`v<日期>-<构建号>`（例如 `v2026.11.18-12`）；手动触发可以填自己的版本号 |
| 2 | 打包前先跑 `ilife798_pc.py selftest` + `ilife798_batch.py selftest`，离线自检不过就不发版 |
| 3 | 组装 `ilife798-tools/`：`run.bat`、`run-menu.bat`、`README.md`、`使用说明.txt`、`tools/`（全部 `src/*.py` + 示例账号 + `VERSION`） |
| 4 | 压成 `ilife798-tools-<tag>.zip`，用 `gh release create` 发布并附上自动生成的变更列表 |

下载 release 压缩包解压后双击 `run.bat` 就能用（需要 Python 3.8+）：

```
ilife798-tools/
├── run.bat            双击 → 主菜单
├── run-menu.bat       双击 → 批量任务控制台
├── README.md
├── 使用说明.txt
└── tools/             ilife798_*.py + accounts.example.json + VERSION
```

账号库和积分基线始终在 `C:/ilife798/`，升级只覆盖代码，不会动账号和基线。
想发一个指定版本号：Actions 页面手动 Run workflow，在 `tag` 里填 `v1.0.0` 即可。
## 部署到 GitHub Actions

### 1. 建一个私有仓库并推送

```bash
cd <这个目录>
git init -b main
git add .
git commit -m "ilife798 PC 积分任务脚本 + Actions"
gh auth login                                  # 首次需要
gh repo create ilife798-pc --private --source=. --remote=origin --push
```

已经有仓库的话：

```bash
git remote add origin git@github.com:<你>/ilife798-pc.git
git push -u origin main
```

### 2. 配置 Secrets

仓库 **Settings → Secrets and variables → Actions → New repository secret**：

| Secret | 必填 | 说明 |
|---|---|---|
| `ILIFE798_ACCOUNTS` | ✅ | `accounts.json` 的**完整内容**（账号数组 JSON）。工作流会写到 runner 的临时文件里再跑，不落仓库 |
| `ILIFE798_API_GATEWAY` | ❌ | 覆盖内置网关 |
| `ILIFE798_SIGN_SALT` | ❌ | 覆盖 App 通道盐（1,1） |
| `ILIFE798_MINI_SIGN_SALT` | ❌ | 覆盖小程序通道盐（1,5） |

命令行等价：

```bash
gh secret set ILIFE798_ACCOUNTS < accounts.json    # 手工一次性

# 推荐：加完号（录入 / 登录 / 改通道）后跑一条命令就同步，不用背 gh 参数
python src/ilife798_sync.py push     # 上传当前 accounts.json → ILIFE798_ACCOUNTS
python src/ilife798_sync.py status   # 对比本地条数/体积与线上更新时间
python src/ilife798_sync.py run      # 上传后立刻触发一轮（默认 dry-run，--live 才真跑）
```

启动器里有两个入口，走的是同一份实现（`ilife798_action.sync`）：
`run.bat` → `[7] Actions 管理`（完整菜单：三边对数 / 同步 / 单号增删 / 查积分），
或 `[3] 账号管理` → `[a] 同步到 Actions`（快捷版：先摆差异再问 y/N，传完可顺手 dry-run 一轮）。

**Actions 读的是 secret 的静态快照**：加了号不跑 `push`，新号只在本地跑，定时任务还是老名单。
单个 secret 上限 48 KB，号多了超限 `push` 会拦下并提示加 `--prune`（上传前去掉过期/停用的号）。

### 3. 提交即同步（post-commit）

每次 `git commit` 之后自动把账号快照推到 Actions，不用记得手动同步：

```bash
install-hooks.bat                    # 一次性启用（等价 git config core.hooksPath .githooks）
```

- 钩子 `.githooks/post-commit` 干的事就是 `python src/ilife798_action.py sync --quiet`；
- **同步失败绝不影响提交**（gh 没装 / 没登录只写日志），日志在 `.git/ilife798-sync.log`；
- 默认只同步账号，不 push 代码；想连代码一起推到远端：`set ILIFE798_HOOK_GIT_PUSH=1`；
- 不想用时 `git config --unset core.hooksPath` 一条命令退回。

### 4. Actions 侧账号管理（`src/ilife798_action.py`）

GitHub secret **只写不读**——没有任何 API 能把 `ILIFE798_ACCOUNTS` 读回来，所以本程序在本地维护一份
**镜像** `C:/ilife798/action-accounts.json`（Actions 上账号数据的本地副本），清单 / 差异 / 删号都基于它算。

```bash
python src/ilife798_action.py status           # 本地 / 镜像 / 线上 三边对数
python src/ilife798_action.py sync             # 本地 → 镜像 → secret（--prune 同步删除，--dry-run 只看）
python src/ilife798_action.py add --uid 6526…  # 把本地某个号加进 Actions（名字 / 手机号也能定位）
python src/ilife798_action.py remove --uid …   # 从 Actions 删掉某个号
python src/ilife798_action.py push             # 只上传镜像
python src/ilife798_action.py                  # 交互菜单
```

启动器一级菜单 `[7] Actions 管理` 直接进这套菜单（子进程方式接入，和 `run.bat` 各入口同一套实现）。

镜像默认**保留 Actions 独有的号**（本地换源不会顺手把它们删掉），真要删用 `--prune` 或 `remove`。
本地登录拿到 uid 后，`add --uid <uid>` 一步就进 Actions 名单，不必手工编辑 JSON。

### 5. 触发

- **定时**：默认每天 UTC 15:30（**北京时间 23:30 / 晚上 11 点半**）跑一次，见 `.github/workflows/ilife798.yml` 里的 `cron`。改时间就改这一行（UTC = 北京 - 8 小时）。
- **跑完通知**：跑批结束（成功/失败都算）会在仓库里写一条「ILife798 跑批通知」issue/评论并 @canye1949，GitHub 会把这封通知邮件发到账号绑定邮箱；没有 issue 时自动新建。
  之所以不用 SMTP：Outlook 个人账号的基础认证已被微软关闭（535 `basic authentication is disabled`），应用密码也发不出去；换 QQ/163 或 Microsoft Graph OAuth 才走直发邮件。
- **并发**：默认取**最大** —— `workers: 0` 时按「有 token 的账号数」算，上限 32（同一出口 IP 有频控，再高只会多吃退避）。
- **手动**：Actions → `ilife798-pc` → Run workflow，可填 `dry_run` / `workers`（留 0 = 最大） / `names` / `max_rounds`。
- **测试**：push 或 PR 改动 `*.py`、`tests/**`、workflow 时只跑离线测试，不发任何写请求。

每次运行结束会：

- 在 job summary 里贴出每个账号的结果与合计得分；
- 把 `reports/*.json` 作为 artifact 上传（保留 30 天）。

### 6. 查积分（只读 workflow）

`.github/workflows/points.yml`：每个号两次只读 GET（积分 + 钱包），**不发任何写请求**，可随时跑。

```bash
python src/ilife798_action.py points                # 触发 + 等结果 + 本地出表
python src/ilife798_action.py points --names 甲,乙   # 只查指定账号
python src/ilife798_action.py points --no-wait      # 只触发，回头在 Actions 看

python src/ilife798_action.py batch                 # 触发跑批（默认 dry-run，并发=最大）
python src/ilife798_action.py batch --live          # 真跑（会发 score-send，消耗配额）
python src/ilife798_action.py batch --workers 8 --names 甲   # 指定并发 / 账号
```

Actions 页面也能手动 Run workflow（`查积分` → Run workflow，可填 `names` / `workers`）。
跑完 job summary 里有一张表，`points.json` 作为 artifact 上传（保留 14 天），
本地下载到 `C:/ilife798/action-points/<run id>/points.json`，并用 `ilife798_account_info` 的排版打印。

## 注意事项

- **私有仓库的定时任务会消耗 Actions 分钟数**，时长主要取决于任务条数与 30 秒节奏（`MISSION_INTERVAL_MS`），一次完整跑批可能几十分钟；job 设了 `timeout-minutes: 120`。
- GitHub 的 `schedule` 在高峰期可能延迟几分钟到几十分钟，且**仓库连续 60 天无提交会被自动停用**定时任务，需要在 Actions 页面点一下重新启用。
- 账号凭证只放 Secret，**不要**把 `accounts.json` / `backup.json`（以及老版本的 `extra.json`）提交进仓库（`.gitignore` 已挡住）。
- 脚本里内置了网关地址和签名盐（从官方 release 产物还原）。若要公开仓库，请自行决定是否接受这些值被公开，或用 Secrets 覆盖。
- 中国大陆到网关的网络在 GitHub 托管 runner 上可能较慢或偶发失败，脚本对 `-98` 限流有退避、对查询有重试；连续失败请先本地 `python src/ilife798_pc.py probe` 验证网关连通。

## 免责声明

仅供个人学习与自用，请遵守目标服务的使用条款；因使用本脚本产生的任何后果由使用者自行承担。

## License

MIT
