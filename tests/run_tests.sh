#!/usr/bin/env bash
# 统一测试入口：CI 和本地用同一套命令。
#   bash tests/run_tests.sh
# 脚本自己把 src/ 放进 PYTHONPATH，不依赖调用时的工作目录。
set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
cd "$ROOT" || exit 1

PY="$(command -v python || command -v python3)"
[ -n "$PY" ] || { echo "找不到 python"; exit 1; }

# 交给 python 自己算绝对路径：Windows(MSYS) 下 bash 的 /c/... 形式 python.exe 不认
SRC="$($PY -c 'import os; print(os.path.abspath("src"))')" || exit 1
export PYTHONPATH="$SRC${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

fail=0
run() {
  local name="$1"; shift
  printf '=== %-22s ' "$name"
  if output="$("$@" 2>&1)"; then
    printf 'PASS  (%s)\n' "$(echo "$output" | tail -1 | tr -d '\r')"
  else
    printf 'FAIL  exit=%s\n' "$?"
    printf '%s\n' "$output" | tail -30
    fail=1
  fi
}

# 两个 CLI 自带的离线校验（不联网、不发写请求）
run "pc selftest"      "$PY" "$SRC/ilife798_pc.py" selftest
run "batch selftest"   "$PY" "$SRC/ilife798_batch.py" selftest
run "wallet exchange"  "$PY" "$ROOT/tests/_exchange_test.py"

# 单元 / 端到端 / 多账号场景测试
for t in _batch_callback_test _pc_smoke _pc_e2e _pc_multi _quota_test _daily_target_test _quota_required_test _login_rounds_test _login_sign_test _points_delta_test _captcha_test _env_test _power_test _login_save_test _account_info_test _points_missing_test _channel_test _delete_test _gui_test _gui_layout_test _gui_batch_rows_test _gui_points_missing_test _gui_accounts_source_test _gui_accounts_search_test _exe_test; do
  if [ -f "$ROOT/tests/$t.py" ]; then
    run "$t" "$PY" "$ROOT/tests/$t.py"
  fi
done

if [ "$fail" -ne 0 ]; then
  echo
  echo "存在失败用例"
  exit 1
fi
echo
echo "全部通过"
