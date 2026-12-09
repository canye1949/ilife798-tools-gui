# ilife798tools-actions-manager

账号管理 + GitHub Actions 管理，**有图形界面**，**不含本地跑批**。

这是从 `ilife798-tools` 里拆出来的单独程序：只留「管账号」和「管 Actions 侧账号快照」两件事，
本地跑批那一整套（任务执行、签到、到账核验、报告、自动关机）全部去掉。
任务要跑就继续用原程序或在 Actions 上跑。

## 入口

| 入口 | 需要什么 | 说明 |
|---|---|---|
| `run.bat` / `ILife798ActionsManager.exe` | 图形界面：Python + PySide6-Essentials（exe 包不需要装任何东西） | 账号页 + Actions 页 + 日志窗，所有操作都在这个窗口里 |

只有图形界面：原来的命令行菜单（`menu.bat` 与同名 `.py` 子命令脚本）和 tkinter 验证码小窗都已删除。
要在脚本里做批量的事，直接 `import` `src/` 下的库（`ilife798_store` / `ilife798_action` / `ilife798_sync`）。

## 界面

```
┌──────────┬────────────────────────────────────────────────────────────┐
│ ILife798 │ 账号                                                        │
│ 账号     │ 账号文件 [C:/ilife798/accounts.json      ] [选择…]          │
│ Actions  │ ┌账号总数┐┌双通道┐┌可用积分合计┐┌即将到期┐                  │
│          │ 搜手机号 [                ]                                │
│  日志    │ ┌────┬──────┬──────┬────┬────────┬──────┬────────┬──────┐ │
│  打开    │ │ #  │ 账号 │ uid  │通道│ 手机   │ 到期 │可用积分│ 钱包 │ │
│  数据目录│ ├────┼──────┼──────┼────┼────────┼──────┼────────┼──────┤ │
│          │ │ 1  │ 号A  │ 6526…│App │138****1│剩30天│  9565  │ 0.02 │ │
│          │ └────┴──────┴──────┴────┴────────┴──────┴────────┴──────┘ │
│          │ [登录选中账号] [登录新账号] [改配额] [改通道] [复制 uid] … │
└──────────┴────────────────────────────────────────────────────────────┘
```

- **账号页**：清单 / 搜手机号 / 联网查积分与钱包（只读 GET）/ 登录 / 改到期日 / 补删通道 / 删除 / 换账号文件
- **Actions 页**：本地 · 镜像 · 线上 secret 三边对数 / 同步并上传 / 镜像增删 / 触发查积分 / 看最近结果
- **日志窗**：每次操作的输出都在这里，可一键呼出、可导出

## 留下来的功能

| 分类 | 功能 |
|---|---|
| 账号管理 | 清单（名字 / 手机打码 / 通道 / 到期 / 剩余天数）、录入、手机号登录、删除、改到期日、补删通道、换账号文件、积分与钱包明细 |
| Actions 管理 | 三边对数、同步（本地 → 镜像 → 仓库 secret `ILIFE798_ACCOUNTS`）、镜像单条增删、只上传镜像、触发 `points.yml` 查积分并取回结果 |

## 去掉了什么（本程序做不到这些）

- **本地跑批**：没有跑批入口、没有 `ilife798_batch.py`、没有任务列表合并与 `score-send`
  （`Client` 里连 `execute_mission` / `sign_in` 都不存在，离线回归测试会断言这一点）。
- **命令行界面**：`menu.bat`、命令行菜单与 `selftest` 子命令、tkinter 验证码小窗全部删除，只剩 PySide6 图形界面。
- 触发 Actions 跑批：`action.py` 的 `batch` 子命令、`sync.py` 的 `run`、GUI 的「触发跑批」按钮都已删除。
- 配套跑批周边：报告输出、积分基线（`balance-state.json`）、跑完自动关机、GUI 跑批页与设置页。

## 环境

- Python 3.8+
- 图形界面：`pip install -r requirements.txt`（PySide6-Essentials）
- Actions 管理需要 [GitHub CLI](https://cli.github.com/)：`gh auth login` 一次

## 常见操作怎么点（都在图形界面里）

| 想做什么 | 点哪里 |
|---|---|
| 看账号清单 / 重读文件 | 账号页 → 「刷新清单」 |
| 按手机号找号 | 账号页 → 「搜手机号」（只过滤下表，不改文件） |
| 录入新账号 / 手机号登录 | 账号页 → 「登录新账号」（到期日必填） |
| 重新登录某个号 | 账号页 → 选中 → 「登录选中账号」 |
| 改到期日 | 账号页 → 选中 → 「改配额」 |
| 补 / 删通道（App 1,1 / 小程序 1,5） | 账号页 → 选中 → 「改通道」 |
| 查积分与钱包（联网只读） | 账号页 → 「联网查积分」 |
| 删除账号 | 账号页 → 选中 → 「删除选中账号」（写前留 `.bak`） |
| 换一份账号文件 | 账号页 → 「账号文件」右边「选择…」 |
| 本地 / 镜像 / 线上 secret 三边对数 | Actions 页 → 「刷新状态」 |
| 同步并上传 secret | Actions 页 → 「同步并上传」 |
| 镜像里单独加 / 移一条 | Actions 页 → 「加进镜像」/「移出镜像」（uid / 名字 / 手机号） |
| 触发 Actions 查积分并取回结果 | Actions 页 → 「触发查积分」（跑 `points.yml`） |
| 看上次取回的结果 | Actions 页 → 「看最近结果」 |
| 看输出 / 导出日志 | 左侧「日志」 |

图形界面的自检（离屏建窗 + 两页截图，CI 与打包验证用）：

```bash
QT_QPA_PLATFORM=offscreen python ilife798_gui.py --smoke shot.png --source accounts.json
type shot.png.txt        # status=OK 才算成功
```

## 数据放在哪

| 文件 | 默认路径 | 说明 |
|---|---|---|
| 账号库 | `C:/ilife798/accounts.json` | 账号管理的唯一写目标（写前留 `.bak`，原子替换） |
| Actions 镜像 | `C:/ilife798/action-accounts.json` | Actions 侧账号快照的本地副本（secret 只写不读） |
| 查积分结果 | `C:/ilife798/action-points/<run id>/points.json` | 「触发查积分」下载的 artifact |
| 启动错误日志 | `C:/ilife798/actions-manager-error.log` | 只有界面起不来时才写 |

换账号文件：界面里「账号文件」旁「选择…」，或启动时 `--source D:/某处/accounts.json`（启动默认先在程序目录 / 上两级 / 当前目录找 `accounts.json`）。
`ILIFE798_DATA_DIR` 只影响 Actions 镜像目录，`ILIFE798_ACTION_FILE` 可单独指定镜像文件。
网关 / 两把盐可用 `ILIFE798_API_GATEWAY`、`ILIFE798_SIGN_SALT`、`ILIFE798_MINI_SIGN_SALT` 覆盖；
`gh` 可执行文件用 `ILIFE798_GH` 覆盖。

## 测试

```bash
cd tests && python _actions_manager_test.py         # 71 项离线回归（gh 全部打桩，不需要 Qt）
cd tests && python _gui_actions_manager_test.py     # 图形界面：页面结构 / 表格 / 契约 / --smoke（离屏；没装 PySide6 自动 SKIP）
```

## 打包

```bash
python build.py v2026.12.01-1                         # → ilife798tools-actions-manager-<tag>.zip（源码 + 启动脚本）
pip install pyinstaller PySide6-Essentials
python -m PyInstaller --clean --noconfirm ilife798_actions_manager.spec   # → dist/ILife798ActionsManager/
```

源码包结构（解压即用）：

```
ilife798tools-actions-manager/
├── run.bat            双击 → 图形界面
├── requirements.txt   GUI 依赖（PySide6-Essentials）
├── README.md
├── 使用说明.txt
└── tools/             ilife798_*.py + accounts.example.json + VERSION
```

exe 包结构：`ILife798ActionsManager/ILife798ActionsManager.exe` + PySide6 运行库，双击即用。
