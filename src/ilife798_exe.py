# -*- coding: utf-8 -*-
"""本机 exe 的更新与部署：取最新 release 的 exe（或本地打包）→ 换掉 C:/ilife798/exe/ILife798 → 跑 --smoke 自检。

为什么单独一个模块：
    - CI 每次推 main 会打 exe 挂到 release，但**本机那份不会自动更新**；
      以前都是手工解压覆盖，容易忘了更新、也容易留下几份半新半旧的备份；
    - 更新是「删掉正在用的目录再铺新的」，属于不可逆操作，必须能预览、能回滚、能自检；
    - 打包产物 42 MB，解压 + 覆盖 + 自检要几十秒，逻辑集中在一条命令里，
      双平台一致（纯标准库，只依赖 gh CLI 下载）。

用法：
    python ilife798_exe.py                # 取最新 release 的 exe，部署到 C:/ilife798/exe/ILife798 并自检
    python ilife798_exe.py --build        # 改成用本地源码 PyInstaller 打包，再部署
    python ilife798_exe.py --dry-run      # 只看会做什么，不动任何文件
    python ilife798_exe.py --target D:/x  # 换目标目录
    python ilife798_exe.py --keep 5       # 保留 5 份旧备份（默认 3）

约定（与 ilife798_power 一致）：模块里不 print，日志走调用方给的 log 回调；返回 dict，永不抛异常。
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from typing import Dict, List, Optional

#: gh 的可执行文件：默认走 PATH，测试/特殊环境可用 ILIFE798_GH 换掉。
def gh_binary() -> str:
    return os.environ.get("ILIFE798_GH") or "gh"


#: 默认仓库（release 资产从这里取）：可用 ILIFE798_REPO 覆盖。
DEFAULT_REPO = os.environ.get("ILIFE798_REPO") or "canye1949/ilife798-tools"

#: 本机正在用的 exe 目录（和启动脚本、README 里的路径一致）。
DEFAULT_TARGET = "C:/ilife798/exe/ILife798"

#: release 里 exe 压缩包的命名规则（见 .github/workflows/release.yml）。
ASSET_PATTERN = "ilife798-exe-*-win64.zip"

#: 备份前缀：备份放在目标目录同级的 <名字>.bak-<时间戳>。
BACKUP_PREFIX = ".bak-"

#: 默认保留几份旧备份，多了自动删最旧的。
BACKUP_KEEP = 3

#: exe 文件名 / 自检参数（GUI 是窗口程序，Python 的 subprocess.run 会等它退出）。
EXE_NAME = "ILife798.exe"


def target_dir(path: Optional[str] = None) -> str:
    return (path or os.environ.get("ILIFE798_EXE_DIR") or DEFAULT_TARGET).replace("\\", "/").rstrip("/")


def busy_target(target: Optional[str] = None, runner=None, platform: Optional[str] = None) -> str:
    """目标 exe 是否正在运行（Windows 用 tasklist；其它平台一律当作没占用）。

    正在运行时目录改不了名（WinError 32），与其下完 42 MB 才报错，不如一开始就拦住。
    platform 可显式指定（测试在 Linux CI 上也能验 Windows 分支），默认看 os.name。
    """
    if str(platform or os.name).lower() not in ("nt", "windows", "win32"):
        return ""
    exe = os.path.join(target_dir(target), EXE_NAME)
    if not os.path.exists(exe):
        return ""
    call = runner or subprocess.run
    try:
        completed = call(["tasklist", "/FI", "IMAGENAME eq %s" % EXE_NAME],
                         capture_output=True, check=False)
    except Exception:
        return ""
    out = getattr(completed, "stdout", b"") or b""
    if isinstance(out, bytes):
        out = out.decode("utf-8", "replace")
    return EXE_NAME if EXE_NAME.lower() in str(out).lower() else ""


# ---------------------------------------------------------------- gh

def _call(argv: List[str], runner=None) -> Dict[str, object]:
    call = runner or subprocess.run
    try:
        completed = call(argv, capture_output=True, check=False)
    except Exception as exc:
        return {"ok": False, "stdout": "", "error": "命令没跑起来：%s" % exc}
    out = getattr(completed, "stdout", b"") or b""
    err = getattr(completed, "stderr", b"") or b""
    if isinstance(out, bytes):
        out = out.decode("utf-8", "replace")
    if isinstance(err, bytes):
        err = err.decode("utf-8", "replace")
    if getattr(completed, "returncode", 0) != 0:
        return {"ok": False, "stdout": str(out), "error": str(err).strip() or "命令退出码 %s" % completed.returncode}
    return {"ok": True, "stdout": str(out), "error": ""}


def latest_release(repo: Optional[str] = None, runner=None) -> Dict[str, object]:
    """最新 release 的 tag（gh release list -L1）。"""
    argv = [gh_binary(), "release", "list", "--repo", repo or DEFAULT_REPO,
            "-L", "1", "--json", "tagName", "--jq", ".[0].tagName"]
    result = _call(argv, runner)
    tag = str(result.get("stdout") or "").strip().splitlines()[0] if result.get("stdout") else ""
    if not result["ok"] or not tag:
        return {"ok": False, "tag": "", "error": result.get("error") or "没找到 release"}
    return {"ok": True, "tag": tag, "error": ""}


def download_exe(tag: str, dest_dir: str, repo: Optional[str] = None, runner=None) -> Dict[str, object]:
    """下载某个 release 的 exe 压缩包到 dest_dir。"""
    os.makedirs(dest_dir, exist_ok=True)
    argv = [gh_binary(), "release", "download", tag, "--repo", repo or DEFAULT_REPO,
            "--pattern", ASSET_PATTERN, "--dir", dest_dir, "--clobber"]
    result = _call(argv, runner)
    if not result["ok"]:
        return {"ok": False, "zip": "", "error": result.get("error") or "下载失败"}
    found = ""
    for name in sorted(os.listdir(dest_dir)):
        if name.startswith("ilife798-exe-") and name.endswith(".zip"):
            found = os.path.join(dest_dir, name)
            break
    if not found:
        return {"ok": False, "zip": "", "error": "release 里没有 %s" % ASSET_PATTERN}
    return {"ok": True, "zip": found, "error": ""}


# ---------------------------------------------------------------- 文件

def extract(zip_path: str, dest_dir: str, log=None) -> Dict[str, object]:
    """解压 exe 包；返回解压根目录（里面应当有 ILife798/ILife798.exe）。"""
    emit = log or (lambda _message: None)
    os.makedirs(dest_dir, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path) as archive:
            archive.extractall(dest_dir)
    except Exception as exc:
        message = "解压失败：%s" % exc
        emit(message)
        return {"ok": False, "dir": "", "error": message}
    return {"ok": True, "dir": dest_dir, "error": ""}


def find_app_dir(root: str) -> str:
    """在解压结果里找含 ILife798.exe 的目录（包内可能是 ILife798/ 也可能直接摊平）。"""
    if os.path.isfile(os.path.join(root, EXE_NAME)):
        return root
    direct = os.path.join(root, "ILife798")
    if os.path.isfile(os.path.join(direct, EXE_NAME)):
        return direct
    for base, _dirs, files in os.walk(root):
        if EXE_NAME in files:
            return base
    return ""


def list_backups(target: str) -> List[str]:
    """目标目录同级的旧备份，按时间从旧到新。"""
    target = target.rstrip("/")
    parent = os.path.dirname(target)
    name = os.path.basename(target)
    if not os.path.isdir(parent):
        return []
    found = [os.path.join(parent, item) for item in os.listdir(parent)
             if item.startswith(name + BACKUP_PREFIX) and os.path.isdir(os.path.join(parent, item))]
    return sorted(found)


def prune_backups(target: str, keep: int = BACKUP_KEEP, log=None) -> List[str]:
    """只留最新 keep 份备份（keep <= 0 表示不限），返回删掉的路径。"""
    emit = log or (lambda _message: None)
    if keep and keep > 0:
        backups = list_backups(target)
        removed = []
        for old in backups[:max(0, len(backups) - keep)]:
            try:
                shutil.rmtree(old)
                removed.append(old)
                emit("删掉旧备份：%s" % old)
            except Exception as exc:
                emit("旧备份删不掉（忽略）：%s（%s）" % (old, exc))
        return removed
    return []


def deploy(source_dir: str, target: str, dry_run: bool = False, keep: int = BACKUP_KEEP,
           stamp: Optional[str] = None, log=None) -> Dict[str, object]:
    """把 source_dir 铺到 target：旧目录先改名成备份，失败则回滚。dry_run 只回报计划。"""
    emit = log or (lambda _message: None)
    source = source_dir.rstrip("/")
    dest = target.rstrip("/")
    if not os.path.isfile(os.path.join(source, EXE_NAME)):
        message = "源目录里没有 %s：%s" % (EXE_NAME, source)
        emit(message)
        return {"ok": False, "target": dest, "backup": "", "dry_run": bool(dry_run), "error": message}

    plan = "%s → %s（先备份旧目录）" % (source, dest)
    if dry_run:
        emit("dry-run：本应 %s；保留 %d 份旧备份" % (plan, keep))
        return {"ok": True, "target": dest, "backup": "", "dry_run": True, "error": ""}

    os.makedirs(os.path.dirname(dest), exist_ok=True)
    backup = ""
    if os.path.isdir(dest):
        backup = dest + BACKUP_PREFIX + (stamp or time.strftime("%Y%m%d-%H%M%S"))
        if os.path.isdir(backup):
            shutil.rmtree(backup)
        try:
            os.replace(dest, backup)
            emit("旧目录已备份：%s" % backup)
        except Exception as exc:
            message = "旧目录改名失败（可能 exe 正在运行）：%s" % exc
            emit(message)
            return {"ok": False, "target": dest, "backup": "", "dry_run": False, "error": message}

    try:
        shutil.copytree(source, dest)
    except Exception as exc:
        message = "拷贝失败：%s" % exc
        emit(message)
        if backup and os.path.isdir(backup) and not os.path.isdir(dest):
            try:
                os.replace(backup, dest)
                emit("已回滚到旧版本")
            except Exception:
                pass
        return {"ok": False, "target": dest, "backup": backup, "dry_run": False, "error": message}

    removed = prune_backups(dest, keep=keep, log=emit)
    return {"ok": True, "target": dest, "backup": backup, "dry_run": False,
            "pruned": removed, "error": ""}


def build_local(workdir: str, runner=None, log=None) -> Dict[str, object]:
    """用本地源码 PyInstaller 打包（等价 build.bat），返回 dist/ILife798。"""
    emit = log or (lambda _message: None)
    argv = [sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm", "ilife798_gui.spec"]
    emit("本地打包：%s" % " ".join(argv))
    call = runner or subprocess.run
    try:
        completed = call(argv, cwd=workdir, check=False)
    except Exception as exc:
        message = "打包命令没跑起来：%s" % exc
        emit(message)
        return {"ok": False, "dir": "", "error": message}
    if getattr(completed, "returncode", 0) != 0:
        message = "打包失败（exit %s）" % completed.returncode
        emit(message)
        return {"ok": False, "dir": "", "error": message}
    dist = os.path.join(workdir, "dist", "ILife798")
    if not os.path.isfile(os.path.join(dist, EXE_NAME)):
        return {"ok": False, "dir": "", "error": "打包完找不到 dist/ILife798/%s" % EXE_NAME}
    return {"ok": True, "dir": dist, "error": ""}


def smoke(exe_path: str, workdir: Optional[str] = None, source: Optional[str] = None,
          runner=None, log=None) -> Dict[str, object]:
    """跑一次 --smoke：窗口程序用 Python 的 subprocess.run 会等它退出，再读 <png>.txt 里的 status=OK。

    强制 QT_QPA_PLATFORM=offscreen：否则在有桌面的机器上会真弹一个窗口，CI / 无人值守会直接失败。
    没给 workdir 时自己开一个临时目录，跑完删掉（每次留 42 MB 截图目录迟早堆满）。
    """
    emit = log or (lambda _message: None)
    created = "" if workdir else tempfile.mkdtemp(prefix="ilife798-smoke-")
    base = os.path.join(workdir or created, "exe-smoke")
    os.makedirs(os.path.dirname(base), exist_ok=True)
    png = base + ".png"
    argv = [exe_path, "--smoke", png]
    if source and os.path.isfile(source):
        # 用副本：--smoke 会走启动清理（过期账号连凭证一起删），别让它改写仓库里的样例文件
        sample_copy = os.path.join(workdir or created, "smoke-accounts.json")
        try:
            shutil.copyfile(source, sample_copy)
            argv += ["--source", sample_copy]
        except Exception:
            argv += ["--source", source]
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    env.setdefault("PYTHONUTF8", "1")
    call = runner or subprocess.run
    try:
        try:
            completed = call(argv, capture_output=True, check=False, env=env)
        except Exception as exc:
            message = "自检命令没跑起来：%s" % exc
            emit(message)
            return {"ok": False, "output": "", "error": message}
        text_path = png + ".txt"
        output = ""
        if os.path.exists(text_path):
            try:
                output = open(text_path, encoding="utf-8", errors="replace").read()
            except Exception as exc:
                emit("读不了自检输出：%s" % exc)
        if "status=OK" not in output:
            tail = (output or "").strip().splitlines()[-3:]
            message = "exe 自检没通过%s" % (("：" + " / ".join(tail)) if tail else "（没有 status=OK）")
            emit(message)
            return {"ok": False, "output": output, "error": message}
        emit("exe 自检通过")
        return {"ok": True, "output": output, "error": ""}
    finally:
        if created:
            shutil.rmtree(created, ignore_errors=True)


def update(build: bool = False, target: Optional[str] = None, repo: Optional[str] = None,
           dry_run: bool = False, keep: int = BACKUP_KEEP, repo_dir: Optional[str] = None,
           runner=None, log=None, platform: Optional[str] = None) -> Dict[str, object]:
    """完整流程：取源（release 或本地打包）→ 部署 → 自检。"""
    emit = log or (lambda _message: None)
    dest = target_dir(target)
    busy = busy_target(dest, runner=runner, platform=platform)
    if busy:
        message = "%s 正在运行：先关掉窗口再更新（不然旧目录改不了名）" % busy
        emit(message)
        return {"ok": False, "target": dest, "source": "", "tag": "",
                "dry_run": bool(dry_run), "error": message}
    workdir = repo_dir or os.path.dirname(os.path.abspath(__file__))
    workdir = os.path.dirname(workdir) if os.path.basename(workdir) == "src" else workdir

    if build:
        built = build_local(workdir, runner=runner, log=emit)
        if not built["ok"]:
            return {"ok": False, "target": dest, "source": "", "tag": "", "error": built["error"]}
        source, tag = built["dir"], "local-build"
    else:
        latest = latest_release(repo=repo, runner=runner)
        if not latest["ok"]:
            return {"ok": False, "target": dest, "source": "", "tag": "", "error": latest["error"]}
        tag = str(latest["tag"])
        emit("最新 release：%s" % tag)
        temp_root = tempfile.mkdtemp(prefix="ilife798-exe-")
        try:
            downloaded = download_exe(tag, temp_root, repo=repo, runner=runner)
            if not downloaded["ok"]:
                return {"ok": False, "target": dest, "source": "", "tag": tag, "error": downloaded["error"]}
            unpacked = extract(downloaded["zip"], temp_root, log=emit)
            if not unpacked["ok"]:
                return {"ok": False, "target": dest, "source": "", "tag": tag, "error": unpacked["error"]}
            source = find_app_dir(temp_root)
            if not source:
                message = "压缩包里没找到 %s" % EXE_NAME
                emit(message)
                return {"ok": False, "target": dest, "source": "", "tag": tag, "error": message}
            # 必须在临时目录删掉之前铺好，否则拷到一半源就没了
            deployed = deploy(source, dest, dry_run=dry_run, keep=keep, log=emit)
        finally:
            # 临时解压目录不留在磁盘上（exe 包 42 MB，攒几次就是几百 MB）
            shutil.rmtree(temp_root, ignore_errors=True)

    if build:
        deployed = deploy(source, dest, dry_run=dry_run, keep=keep, log=emit)
    result: Dict[str, object] = {"ok": bool(deployed["ok"]), "target": dest, "source": source,
                                 "tag": tag, "backup": deployed.get("backup") or "",
                                 "dry_run": bool(dry_run), "smoke": False,
                                 "error": deployed.get("error") or ""}
    if not deployed["ok"] or dry_run:
        return result
    checked = smoke(os.path.join(dest, EXE_NAME),
                   source=os.path.join(workdir, "samples", "demo-accounts.json"),
                   runner=runner, log=emit)
    result["smoke"] = bool(checked["ok"])
    if not checked["ok"]:
        result.update({"ok": False, "error": checked["error"]})
    return result


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="ilife798_exe", description="更新本机 exe（取最新 release 或本地打包）并自检")
    parser.add_argument("--build", action="store_true", help="用本地源码 PyInstaller 打包（默认取最新 release）")
    parser.add_argument("--target", default="", help="目标目录（默认 %s）" % DEFAULT_TARGET)
    parser.add_argument("--repo", default=DEFAULT_REPO, help="owner/name")
    parser.add_argument("--dry-run", action="store_true", help="只看会做什么，不动文件")
    parser.add_argument("--keep", type=int, default=BACKUP_KEEP, help="保留几份旧备份（默认 %d）" % BACKUP_KEEP)
    parser.add_argument("--quiet", action="store_true", help="不打印过程")
    args = parser.parse_args(argv)

    log = (lambda _message: None) if args.quiet else print
    result = update(build=args.build, target=args.target or None, repo=args.repo,
                    dry_run=args.dry_run, keep=args.keep, log=log)
    if not result["ok"]:
        print("失败：%s" % result["error"])
        return 1
    if result["dry_run"]:
        print("dry-run 结束（没有改动）")
        return 0
    print("已部署 %s → %s（来源 %s）" % (result["tag"], result["target"], result["source"]))
    print("备份：%s" % (result["backup"] or "无（原本就没有旧目录）"))
    print("自检：%s" % ("通过" if result["smoke"] else "未通过"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
