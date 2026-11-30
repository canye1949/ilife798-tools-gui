# -*- coding: utf-8 -*-
"""本机 exe 更新：路径 / release 解析 / 解压定位 / 部署备份 / 旧备份裁剪 / 自检 / 本地打包。

gh 与 PyInstaller、exe 自检全部打桩：跑测试不会真下载 42 MB、不会覆盖真目录。
"""
import os
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import ilife798_exe as exe_mod

ok = True


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


class FakeCompleted:
    def __init__(self, returncode=0, stdout=b"", stderr=b""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def make_runner(tag=b"v2026.11.29-23\n", smoke="status=OK", fail=None):
    """按 argv 分派：release list / release download / PyInstaller / exe --smoke。"""

    def run(argv, **kwargs):
        argv = [str(a) for a in argv]
        joined = " ".join(argv)
        if fail and fail in joined:
            return FakeCompleted(1, b"", b"boom")
        if "release" in argv and "list" in argv:
            return FakeCompleted(0, tag, b"")
        if "release" in argv and "download" in argv:
            dest = argv[argv.index("--dir") + 1]
            os.makedirs(dest, exist_ok=True)
            path = os.path.join(dest, "ilife798-exe-v2026.11.29-23-win64.zip")
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("ILife798/ILife798.exe", b"fake-exe")
                archive.writestr("ILife798/_internal/x.dll", b"dll")
            return FakeCompleted(0, b"", b"")
        if "-m" in argv and "PyInstaller" in argv:
            base = os.path.join(kwargs.get("cwd") or os.getcwd(), "dist", "ILife798")
            os.makedirs(base, exist_ok=True)
            with open(os.path.join(base, "ILife798.exe"), "wb") as handle:
                handle.write(b"built-exe")
            return FakeCompleted(0, b"", b"")
        if argv[0].endswith("ILife798.exe"):
            png = argv[argv.index("--smoke") + 1]
            with open(png + ".txt", "w", encoding="utf-8") as handle:
                handle.write(smoke)
            return FakeCompleted(0, b"", b"")
        return FakeCompleted(0, b"", b"")

    return run


TMP = tempfile.mkdtemp(prefix="ilife798-exe-")

print("== 路径 ==")
check("默认目标目录", exe_mod.target_dir(), "C:/ilife798/exe/ILife798")
check("显式路径优先", exe_mod.target_dir("D:/x/y/"), "D:/x/y")
os.environ["ILIFE798_EXE_DIR"] = TMP + "/custom"
check("环境变量可覆盖", exe_mod.target_dir(), TMP.replace("\\", "/") + "/custom")
os.environ.pop("ILIFE798_EXE_DIR")

print()
print("== release 解析 ==")
got = exe_mod.latest_release(runner=make_runner())
check("拿到 tag", got["tag"], "v2026.11.29-23")
check("tag 去掉了换行", "\n" in got["tag"], False)
check("list 失败要报错", exe_mod.latest_release(runner=make_runner(fail="release list"))["ok"], False)
check("空输出要报错", exe_mod.latest_release(runner=make_runner(tag=b""))["ok"], False)

print()
print("== 下载与解压 ==")
dl = exe_mod.download_exe("v2026.11.29-23", os.path.join(TMP, "dl"), runner=make_runner())
check("下载成功", dl["ok"], True)
check("找到 zip", dl["zip"].endswith("-win64.zip"), True)
check("下载失败要报错", exe_mod.download_exe("x", os.path.join(TMP, "dl2"),
                                          runner=make_runner(fail="release download"))["ok"], False)

unpacked = exe_mod.extract(dl["zip"], os.path.join(TMP, "unpack"))
check("解压 ok", unpacked["ok"], True)
app_dir = exe_mod.find_app_dir(unpacked["dir"])
check("定位到 ILife798 目录", app_dir.endswith("ILife798") or app_dir.endswith("ILife798/"), True)
check("里面真有 exe", os.path.isfile(os.path.join(app_dir, "ILife798.exe")), True)
check("解压坏包要报错", exe_mod.extract(os.path.join(TMP, "nope.zip"), os.path.join(TMP, "u2"))["ok"], False)

flat = os.path.join(TMP, "flat")
os.makedirs(flat, exist_ok=True)
open(os.path.join(flat, "ILife798.exe"), "wb").close()
check("摊平的包也能定位", exe_mod.find_app_dir(flat), flat)

print()
print("== 运行占用预检 ==")
busy_dir = os.path.join(TMP, "busy-target")
os.makedirs(busy_dir, exist_ok=True)
open(os.path.join(busy_dir, "ILife798.exe"), "wb").close()
check("没占用时返回空", exe_mod.busy_target(busy_dir, runner=make_runner(), platform="nt"), "")
check("tasklist 命中就报占用",
      exe_mod.busy_target(busy_dir, runner=lambda argv, **kw: FakeCompleted(
          0, b"ILife798.exe  22608 Console  1  12,345 K", b""), platform="nt"), "ILife798.exe")
check("tasklist 起不来当作没占用",
      exe_mod.busy_target(busy_dir, runner=lambda argv, **kw: (_ for _ in ()).throw(OSError("no tasklist")),
                          platform="nt"), "")
check("非 Windows 直接当作没占用", exe_mod.busy_target(busy_dir, platform="posix"), "")
occupied = exe_mod.update(target=busy_dir, runner=lambda argv, **kw: FakeCompleted(
    0, b"ILife798.exe  22608 Console  1  12,345 K", b""), platform="nt")
check("占用时 update 提前失败", occupied["ok"], False)
check("失败原因说清楚", "正在运行" in occupied["error"], True)

print()
print("== 部署 ==")
check("源目录没 exe 要报错",
      exe_mod.deploy(os.path.join(TMP, "nope"), os.path.join(TMP, "t0"))["ok"], False)

target = os.path.join(TMP, "target")
os.makedirs(target, exist_ok=True)
with open(os.path.join(target, "old.txt"), "w", encoding="utf-8") as handle:
    handle.write("old")
dry = exe_mod.deploy(app_dir, target, dry_run=True)
check("dry-run ok", dry["ok"], True)
check("dry-run 不备份", dry["backup"], "")
check("dry-run 不动目录", os.path.exists(os.path.join(target, "old.txt")), True)

real = exe_mod.deploy(app_dir, target, keep=3, stamp="20261130-000000")
check("部署 ok", real["ok"], True)
check("新 exe 到位", os.path.isfile(os.path.join(target, "ILife798.exe")), True)
check("旧目录没被留下", os.path.exists(os.path.join(target, "old.txt")), False)
check("生成了备份", os.path.isdir(target + ".bak-20261130-000000"), True)
check("备份里有旧文件", os.path.exists(os.path.join(target + ".bak-20261130-000000", "old.txt")), True)

print()
print("== 旧备份裁剪 ==")
for index in range(5):
    os.makedirs(target + ".bak-20261129-00000%d" % index, exist_ok=True)
kept_before = len(exe_mod.list_backups(target))
check("先有 6 份备份", kept_before, 6)
exe_mod.prune_backups(target, keep=3)
check("只留 3 份", len(exe_mod.list_backups(target)), 3)
check("最旧的被删掉", os.path.isdir(target + ".bak-20261129-000000"), False)
check("最新的还在", os.path.isdir(target + ".bak-20261130-000000"), True)

print()
print("== 自检 ==")
exe_path = os.path.join(target, "ILife798.exe")
check("status=OK 通过", exe_mod.smoke(exe_path, workdir=TMP, runner=make_runner())["ok"], True)
bad = exe_mod.smoke(exe_path, workdir=TMP, runner=make_runner(smoke="status=FAIL"))
check("非 OK 要失败", bad["ok"], False)
check("失败带原因", "自检没通过" in bad["error"], True)

print()
print("== 本地打包 ==")
work = os.path.join(TMP, "build-work")
os.makedirs(work, exist_ok=True)
built = exe_mod.build_local(work, runner=make_runner())
check("打包成功", built["ok"], True)
check("产物目录", os.path.basename(built["dir"]), "ILife798")
check("打包失败要报错", exe_mod.build_local(work, runner=make_runner(fail="PyInstaller"))["ok"], False)

print()
print("== 完整流程 ==")
final = os.path.join(TMP, "final")
result = exe_mod.update(target=final, runner=make_runner())
check("update ok", result["ok"], True)
check("来源是 release", result["tag"], "v2026.11.29-23")
check("自检通过", result["smoke"], True)
check("目标里有 exe", os.path.isfile(os.path.join(final, "ILife798.exe")), True)

built_target = os.path.join(TMP, "built-target")
result = exe_mod.update(build=True, target=built_target, repo_dir=work, runner=make_runner())
check("--build 流程 ok", result["ok"], True)
check("--build 来源标记", result["tag"], "local-build")

preview = exe_mod.update(target=os.path.join(TMP, "preview"), dry_run=True, runner=make_runner())
check("dry-run 整体不落地", preview["dry_run"], True)
check("dry-run 不创建目标", os.path.exists(os.path.join(TMP, "preview")), False)

print()
if ok:
    print("EXE PASS")
else:
    print("EXE FAIL")
    sys.exit(1)
