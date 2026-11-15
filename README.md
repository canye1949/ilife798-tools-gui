# ilife798-tools

ILife798 积分任务的 PC 端工具集：纯 Python 标准库，无第三方依赖，Python 3.8+。

把 Android 端的「积分任务」链路搬到 PC：登录、签到、逐任务多轮执行、到账核验，
并加上多账号并发、配额管理、报告归档、交互式控制台。

## 目录

| 文件 | 作用 |
|---|---|
| `tools/ilife798_pc.py` | 协议层 + 单账号执行（签名、HTTP、任务列表解析、限流） |
| `tools/ilife798_batch.py` | 多账号并行/串行跑批内核；CLI 入口 |
| `tools/ilife798_quota.py` | 账号配额：可运行次数 `runs_left` 与到期日 `expires_at` |
| `tools/ilife798_reports.py` | 报告归档：固定目录 + 保留份数上限 |
| `tools/ilife798_menu.py` | 交互式控制台（选账号 / 调参 / 预览命令） |
| `tools/ilife798_launch.py` | 统一启动器：所有入口一张菜单 |
| `tools/accounts.example.json` | 账号配置模板 |
| `tools/extra.example.json` | 补充账号模板 |

## 快速开始

```bash
cd tools

# 1. 离线自检（不联网，26 项）
python ilife798_batch.py selftest

# 2. 准备账号（二选一）
cp accounts.example.json accounts.json     # 手工填 uid + token
python ilife798_menu.py login --phone 138... --both   # 手机号登录，token 自动落盘

# 3. dry-run 看计划
python ilife798_batch.py run --source accounts.json --workers 3 --dry-run

# 4. 真跑
python ilife798_batch.py run --source accounts.json --workers 3
```

或者用统一启动器：

```bash
python ilife798_launch.py
```

## 账号格式

```json
[
  {
    "name": "账号A",
    "uid": "652663612",
    "app_token": "ApplicationType 1,1 通道 token",
    "mini_token": "ApplicationType 1,5 通道 token，可留空",
    "runs_left": 30,
    "expires_at": "2026-12-31"
  }
]
```

- `uid` 必填（签名要用后 8 位）
- `app_token` / `mini_token` 至少一个，两个都填则双通道任务取并集
- `runs_left` 可选：还能跑几轮，每跑一次批量扣 1，扣完自动删账号
- `expires_at` 可选：到期当天 23:59:59 后自动删账号

也支持直接吃 App 导出的备份 JSON（`--import-backup`），或用 `--source` 让它自动识别。

## 常用参数

```bash
--source PATH,...        # 账号源，自动识别备份/数组，可逗号分隔多个
--workers N              # 账号级并发，默认 3
--mode sequential        # 串行执行（对齐 App 内按钮行为）
--dry-run                # 只读任务列表，不发 score-send
--max-rounds N           # 单任务最多执行轮次，0 不限
--reports-dir DIR        # 报告目录，默认 C:/ilife798/reports
--reports-keep N         # 报告保留份数，默认 30，0 不限
--stop-file PATH         # 出现该文件即停止
--names uid1,uid2        # 只跑指定账号（用 uid，别用重名的备注）
```

## 设计要点

- **并发单位只能是账号**：服务端 `-98` 频控、30 秒签名时间桶、`acc-score` 账号级累计积分，
  同一账号内并发会互相抢配额并把增量核验算错。不同账号 token 互不相干，按账号并发才安全。
- **每账号独立 Client**：限流器必须按 token 独立，共用会让并行账号互相排队并产生写竞争。
- **默认并发 3**：服务端对同一出口 IP 也做频控，开更高只会在 `-98` 上退化成串行。
- **配额与到期**：次数用完或到期后，启动器启动时 / 控制台加载时自动跳过并清理凭证。
- **App 备份永不改写**：只对顶层是数组的 `accounts.json` / `extra.json` 扣次数、写到到期日。

## 启动方式

仓库里有三个入口，Windows 用户可直接双击：

| 文件 | 作用 |
|---|---|
| `run.bat` | 统一启动器（所有功能一张菜单）—— 双击即用 |
| `run-menu.bat` | 直接进入批量任务控制台 |
| `tools/ilife798_launch.py` | 启动器的本体，跨平台 |

`run.bat` / `run-menu.bat` 用 `%~dp0` 定位自己旁边的 `tools/` 目录，
不含任何绝对路径，整个仓库放在哪里都能跑。

账号文件路径约定（可改 `tools/ilife798_reports.py` 与启动器里的常量）：

- 账号库：`C:/ilife798/accounts.json`
- 报告目录：`C:/ilife798/reports`

## 安全

**不要提交含真实 token 的文件。** 仓库已通过 `.gitignore` 排除 `accounts.json`、`extra.json`、
`*.bak`、`reports/`、`captcha-*.png`。只把 `*.example.json` 入库。

## 许可

仅供个人学习与自用。