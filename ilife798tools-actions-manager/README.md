# ilife798tools-actions-manager

账号管理 + GitHub Actions 管理，**有图形界面**，**不含本地跑批**。

这是从 `ilife798-tools` 里拆出来的单独程序：只留「管账号」和「管 Actions 侧账号快照」两件事，
本地跑批那一整套（任务执行、签到、到账核验、报告、自动关机）全部去掉。
任务要跑就继续用原程序或在 Actions 上跑。

## 两个入口

| 入口 | 需要什么 | 说明 |
|---|---|---|
| `run.bat` / `ILife798ActionsManager.exe` | GUI：Python + PySide6-Essentials（exe 包不需要装任何东西） | 图形界面：账号页 + Actions 页 + 日志窗 |
| `menu.bat` / `python ilife798_actions.py` | 纯标准库 | 命令行菜单与子命令，脚本/批处理用 |

两个入口写的是同一份账号库，随便用哪个都行。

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

- **本地跑批**：没有 `run` 子命令、没有 `ilife798_batch.py`、没有任务列表合并与 `score-send`
  （`Client` 里连 `execute_mission` / `sign_in` 都不存在，自检会断言这一点）。
- 触发 Actions 跑批：`action.py` 的 `batch` 子命令、`sync.py` 的 `run`、GUI 的「触发跑批」按钮都已删除。
- 配套跑批周边：报告输出、积分基线（`balance-state.json`）、跑完自动关机、GUI 跑批页与设置页。

## 环境

- Python 3.8+
- 图形界面：`pip install -r requirements.txt`（PySide6-Essentials）
- 命令行版：纯标准库，不需要装任何东西
- Actions 管理需要 [GitHub CLI](https://cli.github.com/)：`gh auth login` 一次

## 命令行

```bash
python ilife798_actions.py                       # 交互菜单
python ilife798_actions.py list                  # 账号清单
python ilife798_actions.py info                  # 积分 + 钱包（联网只读，可 --names / --workers）
python ilife798_actions.py add --name 号A --uid 652663612 --app-token TOKEN --expires 2026-12-31
python ilife798_actions.py login --phone 13800000001 --both
python ilife798_actions.py delete --key 13800000001 --yes
python ilife798_actions.py quota --key 13800000001 --expires +30d
python ilife798_actions.py channel --key 13800000001 --add-mini TOKEN
python ilife798_actions.py status                # 本地 / 镜像 / 线上 三边对数
python ilife798_actions.py sync [--prune]        # 同步并上传 secret
python ilife798_actions.py push --dry-run        # 只看会执行什么
python ilife798_actions.py actions-add --uid 652663612
python ilife798_actions.py actions-remove --uid 652663612
python ilife798_actions.py points --names 号A    # 触发 Actions 查积分并取回结果
python ilife798_actions.py selftest              # 离线自检（不打网络、不碰 gh）
```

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

换目录：`ILIFE798_DATA_DIR`（账号库与镜像一起挪）、`ILIFE798_ACTION_FILE`（只换镜像）。
网关 / 两把盐可用 `ILIFE798_API_GATEWAY`、`ILIFE798_SIGN_SALT`、`ILIFE798_MINI_SIGN_SALT` 覆盖；
`gh` 可执行文件用 `ILIFE798_GH` 覆盖。

## 测试

```bash
cd src  && python ilife798_actions.py selftest      # 签名 / 账号读写 / 配额 / 合并 / 只读约束
cd tests && python _actions_manager_test.py         # 68 项离线回归（gh 全部打桩）
cd tests && python _gui_actions_manager_test.py     # 图形界面：页面结构 / 表格 / 契约 / --smoke（离屏）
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
├── menu.bat           双击 → 命令行菜单
├── requirements.txt   GUI 依赖（PySide6-Essentials）
├── README.md
├── 使用说明.txt
└── tools/             ilife798_*.py + accounts.example.json + VERSION
```

exe 包结构：`ILife798ActionsManager/ILife798ActionsManager.exe` + PySide6 运行库，双击即用。
