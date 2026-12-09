# 项目维护约定

- 每次更新本项目后，都要实际构建一次 Windows GUI EXE，并用 `--smoke` 和示例账号离屏启动验证。仅跑源码测试不算完成打包。
- 从仓库根目录运行 `python -m PyInstaller --clean --noconfirm ilife798_gui.spec`；如使用项目虚拟环境，优先用 `.venv/Scripts/python.exe`，安装依赖时可设 `PYTHONUTF8=1`。
- 产物位于 `dist/ILife798/ILife798.exe`，启动及分发时保留 `dist/ILife798/` 整个目录。默认只在本地构建，不自动推送或发布 Release。
