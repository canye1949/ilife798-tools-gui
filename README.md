# ilife798-pc（GUI-only 分支）

> ⚠️ **本项目已停止更新与维护**
>
> - 最后一次更新停在 `v2026.12.20-3`（2026-12-20），之后不再有功能更新与问题修复。
> - 不再接受 Issue / PR，也不再跟进上游 App 与接口的任何变化。
> - 服务端协议随时可能失效，本仓库仅作**留档、参考与学习**之用，不保证仍能跑通。
> - 有需要请自行 Fork 继续维护。

ILife798 App「积分任务」链路的 PC 移植版：PySide6 图形界面 + 纯标准库核心，
只做 **登录 → 拉任务 → 每日签到 → 逐轮执行 → 到账核验**，不含设备控制。
核心库只依赖 Python 标准库（3.8+），界面另需 PySide6。

历史入口均已移除：终端交互菜单（`ilife798_menu.py` / `run.bat` 等）、
tkinter 验证码小窗、以及 Actions 自动跑批与自动查积分的整套管理。
现在仓库里只剩「本机图形界面跑批 + 账号管理」，`python src/*.py <子命令>` 仅服务 CI、发版与维护。

## 致敬

**[ilife798/ilife798](https://github.com/ilife798/ilife798)** —— 慧生活 798 三方端。
接口路径、签名算法（小程序通道 `md5(adId + bucket + token[-8:] + uid[-8:] + salt)`；
App 3.1.11+ 通道 BLAKE3 keyed，含 `/api/v1/acc/login` 登录）、双通道版本号配对、任务列表结构、签到与到账核验的语义，全部来自它。
这里的 Python 只是把同一套协议换了个运行时重写，**没有它就没有这份代码**。
原项目本身也向 [Jursin](https://github.com/Jursin) 致谢。

需要功能完整、带设备控制的原版客户端，请直接用原项目。

> 协议与接口的著作权归原作者；本仓库仅做学习与自用层面的移植，不含破解或绕过授权的内容。

## 图形界面

深色扁平主题、侧边栏三页 + 独立日志窗：

| 页面 | 干什么 |
|---|---|
| **跑批** | 账号源 / 并发 / 串并模式 / dry-run / 轮次上限 / 跑完关机 → 开始·停止 → 结果表（本轮结果与积分增量合并）+ 汇总指标 |
| **账号** | 账号文件选择 + 清单（uid·通道·手机·配额·到期）+ 联网查积分与钱包 + 登录 / 改配额 / 改通道 / 删除 |
| **设置** | 默认账号源、报告目录与保留份数、probe 与 selftest 入口、版本信息 |

界面只是壳子，登录、跑批、到账核验、账号读写全部复用 `ilife798_*.py`，行为与原来的命令行一致。

### 装与跑

```bash
pip install -r requirements.txt      # 只有 PySide6-Essentials
python src/ilife798_gui.py           # 自动找 C:/ilife798/accounts.json → extra.json → backup.json
```

不想敲命令就双击 `setup.bat`（环境自检）→ `gui.bat`（进界面）；
也可以直接用 release 里的免安装版，解压双击 `ILife798.exe`。

打包成 exe：

```bash
pip install -r requirements-dev.txt
python -m PyInstaller --clean --noconfirm ilife798_gui.spec
# 产物：dist/ILife798/ILife798.exe（one-folder，约 92 MB，不含 QtWebEngine 等大件）
```

### 账号文件

```json
[{"name": "账号A", "uid": "652663612", "app_token": "…", "mini_token": "…", "expires_at": "2026-12-31"}]
```

- 两条通道各一个 token：`app_token`（App 1,1）与 `mini_token`（小程序 1,5），跑批「有哪个用哪个」。
- `expires_at` 只是到期日记账：过期后清单整行标红、不会自动删号；`last_run` 记录最后跑批日期。
- 配额只按日期算，一天一次，并按当天积分增量目标（小程序 100 / App 200 / 双通道 300）判断是否重复执行。
- 账号与积分基线始终在 `C:/ilife798/`，升级只覆盖代码，不动数据。

## 目录

| 路径 | 说明 |
|---|---|
| `src/ilife798_pc.py` | 主程序：签名协议、登录、任务合并、签到、跑任务、到账核验 |
| `src/ilife798_batch.py` | 多账号批量：账号级并发 / 串行、停止、限额、报告 |
| `src/ilife798_gui.py` | 图形界面入口（PySide6） |
| `src/ilife798_gui_theme.py` / `_widgets` / `_workers` / `_pages` / `_dialogs` / `_main` | 主题、零件、后台线程、三页、对话框、主窗 |
| `src/ilife798_quota.py` / `_store` / `_reports` / `_balance` / `_power` | 配额、账号读写、报告、积分基线、跑完关机 |
| `src/ilife798_captcha.py` | 验证码 PNG 解码与终端字符渲染（纯标准库） |
| `src/ilife798_env.py` | 运行环境自检 + 自动补全；`setup.bat` 包着它 |
| `tests/` | 离线测试：单元、mock 端到端、并发、配额、登录轮次、积分增量、关机 |
| `.github/workflows/release.yml` | 只负责构建与发版：离线自检 → 源码 zip → GUI exe（`--smoke`）→ release |

维护 / CI 用命令（不是普通用户入口）：

```bash
python src/ilife798_pc.py selftest          # 签名与限流离线校验
python src/ilife798_batch.py selftest       # 批量逻辑离线校验
bash tests/run_tests.sh                     # 与 CI 同一入口（自行设 PYTHONPATH=src）
python src/ilife798_batch.py accounts --source accounts.json   # 查积分与钱包
```

## 注意事项

- 账号凭证只留在本机：**不要**把 `accounts.json` / `backup.json` / `extra.json` 提交进仓库（`.gitignore` 已挡住）。
- 脚本内置网关地址与签名盐（从官方 release 产物还原），可用 `--gateway` / `--app-salt` / `--mini-salt`
  或 `ILIFE798_API_GATEWAY` / `ILIFE798_SIGN_SALT` / `ILIFE798_MINI_SIGN_SALT` 覆盖。
- 网络偶发失败与 `-98` 限流已有退避和重试；连续失败先用 `python src/ilife798_pc.py probe` 验证网关。
- 已知取舍：登录窗一次只处理一个通道（两个都要就登录两次）；主题只有深色一套。
- **本项目已停止维护**，上述问题不会再修；协议一旦变更，请自行处理或转向上面的原项目。

## 免责声明

仅供个人学习与自用，请遵守目标服务的使用条款；因使用本脚本产生的任何后果由使用者自行承担。

## License

MIT
