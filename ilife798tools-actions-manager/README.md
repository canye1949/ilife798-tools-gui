# ilife798tools-actions-manager

账号管理 + GitHub Actions 管理。**不含本地跑批**。

这是从 `ilife798-tools`（原 `publish/ilife798-pc`）里拆出来的一个单独程序：只留「管账号」和
「管 Actions 侧账号快照」两件事，把本地跑批那一整套（任务执行、签到、到账核验、报告、自动关机）
全部去掉了。任务要跑就继续用原程序或在 Actions 上跑。

## 留下来的功能

| 分类 | 功能 | 说明 |
|---|---|---|
| 账号管理 | 账号清单 | 名字 / 手机（打码）/ 通道 / 到期日 / 剩余天数 |
| | 录入账号 | 同 uid 只补空 token；新号必须给到期日 |
| | 手机号登录 | 图形码 + 短信码，token 直接写进账号库（覆盖旧 token） |
| | 删除账号 | 按 uid / 名字 / 手机号匹配，删前预览确认 |
| | 修改到期日 | `2026-12-31` / `30`（30 天）/ `+30d`，可改回不过期 |
| | 补 / 删通道 | App（1,1）与小程序（1,5）两条通道单独增删 |
| | 换账号源 | 菜单里临时切到另一个 accounts.json |
| | 积分与余额明细 | 联网只读：`acc-score`（可用/累计）+ `wallet/owner`（现金/赠送） |
| Actions 管理 | 三边对数 | 本地账号库 / 本地镜像 / 线上 secret 的条数与差异 |
| | 同步 | 本地 → 镜像 → 仓库 secret `ILIFE798_ACCOUNTS`（`--prune` 才删镜像独有号） |
| | 镜像增删 | 把某个号单独加进 / 移出镜像（不动本地账号库） |
| | 触发查积分 | 跑 `points.yml` workflow，等结果并下载 points.json 出表 |

## 去掉了什么（本程序做不到这些）

- **本地跑批**：没有 `run` 子命令、没有 `ilife798_batch.py`、没有任务列表合并与 `score-send`
  （客户端里连 `execute_mission` / `sign_in` 都不存在，自检会断言这一点）。
- 触发 Actions 跑批：原来的 `action.py` 里那个 `batch` 子命令已删，`sync.py` 的 `run` 也删了。
- 配套的跑批周边：报告输出、积分基线（`balance-state.json`）、跑完自动关机、GUI 跑批页。

## 环境

- Python 3.8+，纯标准库，不需要 `pip install`
- 只有「Actions 管理」需要 [GitHub CLI](https://cli.github.com/)：`gh auth login` 一次

## 用法

双击 `run.bat` 进菜单；也可以直接跑子命令：

```bash
python ilife798_actions.py                       # 交互菜单
python ilife798_actions.py list                  # 账号清单
python ilife798_actions.py info                  # 积分 + 钱包（联网只读，可 --names / --workers）
python ilife798_actions.py add --name 号A --uid 652663612 --app-token TOKEN --expires 2026-12-31
python ilife798_actions.py login --phone 13800000001 --both          # 两个通道各登一次
python ilife798_actions.py delete --key 13800000001 --yes
python ilife798_actions.py quota --key 13800000001 --expires +30d
python ilife798_actions.py channel --key 13800000001 --add-mini TOKEN
python ilife798_actions.py channel --key 13800000001 --clear app
python ilife798_actions.py status                # 本地 / 镜像 / 线上 三边对数
python ilife798_actions.py sync                  # 同步并上传 secret
python ilife798_actions.py sync --prune          # 本地已删的号也从镜像去掉
python ilife798_actions.py push --dry-run        # 只看会执行什么
python ilife798_actions.py actions-add --uid 652663612
python ilife798_actions.py actions-remove --uid 652663612
python ilife798_actions.py points --names 号A    # 触发 Actions 查积分并取回结果
python ilife798_actions.py selftest              # 离线自检（不打网络、不碰 gh）
```

## 数据放在哪

| 文件 | 默认路径 | 说明 |
|---|---|---|
| 账号库 | `C:/ilife798/accounts.json` | 账号管理的唯一写目标（写前留 `.bak`，原子替换） |
| Actions 镜像 | `C:/ilife798/action-accounts.json` | Actions 侧账号快照的本地副本（secret 只写不读） |
| 查积分结果 | `C:/ilife798/action-points/<run id>/points.json` | `points` 子命令下载的 artifact |

换目录：`ILIFE798_DATA_DIR`（账号库与镜像一起挪）、`ILIFE798_ACTION_FILE`（只换镜像）。
两个通道的盐 / 网关可以用 `ILIFE798_API_GATEWAY`、`ILIFE798_SIGN_SALT`、`ILIFE798_MINI_SIGN_SALT` 覆盖；
`gh` 可执行文件用 `ILIFE798_GH` 覆盖。

## 测试

```bash
cd src && python ilife798_actions.py selftest     # 签名 / 账号读写 / 配额 / 合并 / 只读约束
cd tests && python _actions_manager_test.py       # 56 项离线回归（gh 全部打桩）
```

## 打包

```bash
python build.py v2026.12.01-1     # → ilife798tools-actions-manager-v2026.12.01-1.zip
```

压缩包结构（解压即用）：

```
ilife798tools-actions-manager/
├── run.bat            双击 → 菜单
├── README.md
├── 使用说明.txt
└── tools/             ilife798_*.py + accounts.example.json + VERSION
```
