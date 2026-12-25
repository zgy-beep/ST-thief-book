# -*- coding: utf-8 -*-
"""集中解析项目路径与运行时数据目录。

目录约定：
    <repo>/src/desktop_bar/   代码
    <repo>/data/              运行时数据（配置 / 密钥 / 自动保存事务 / 阅读位置 / pid / 日志）
    <repo>/start_desktop.bat  双击入口

数据目录可用环境变量 ST_THIEF_DATA_DIR 覆盖，测试据此隔离真实数据。
配置、密钥、待确认事务、位置、pid、热键日志必须来自同一个权威根目录。
旧版本把运行时文件写在仓库根目录，首次启动时自动复制进 data/（保留原件）。
"""

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

# src/desktop_bar/paths.py -> parents[2] == 仓库根
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("ST_THIEF_DATA_DIR") or (PROJECT_ROOT / "data"))
FALLBACK_CONFIG_NAME = ".st_thief_bar_config.json"
MIGRATION_LEDGER_NAME = ".thief_bar_migration.json"
_fallback_active = False

CONFIG_NAME = "thief_bar_config.json"
TOKEN_NAME = "thief_bar_bridge.token"
PENDING_NAME = "thief_bar_pending_reply.json"
POSITION_NAME = "thief_bar_position.json"
WINDOW_POSITION_NAME = "thief_bar_window_position.json"
PID_NAME = "thief_bar.pid"
HOTKEY_LOG_NAME = "bar_hotkey_helper.log"

# 与配置同一权威根目录的运行时文件。主备目录切换/迁移时必须整体搬运，
# 不能只搬配置而把密钥、待确认事务、位置、PID、日志留在另一边。
RUNTIME_NAMES = (
    TOKEN_NAME,
    PENDING_NAME,
    POSITION_NAME,
    WINDOW_POSITION_NAME,
    PID_NAME,
    HOTKEY_LOG_NAME,
    HOTKEY_LOG_NAME + ".old",
)

# 旧版本平铺在仓库根目录的运行时文件；只搬这些，不碰源码与示例配置。
LEGACY_NAMES = (
    CONFIG_NAME,
    TOKEN_NAME,
    POSITION_NAME,
    WINDOW_POSITION_NAME,
    PID_NAME,
    HOTKEY_LOG_NAME,
    HOTKEY_LOG_NAME + ".old",
)


def dir_writable(path: Path) -> bool:
    """探测目录是否真实可写（真正建临时文件再删，不只看存在位）。"""
    try:
        Path(path).mkdir(parents=True, exist_ok=True)
        fd, probe = tempfile.mkstemp(prefix=".tb_probe_", dir=str(path))
        os.close(fd)
        os.unlink(probe)
        return True
    except OSError:
        return False


def home_dir() -> Path:
    """用户主目录；尊重 HOME 环境变量（测试据此隔离）。"""
    return Path(os.environ.get("HOME") or os.path.expanduser("~"))


def fallback_config_path() -> Path:
    return home_dir() / FALLBACK_CONFIG_NAME


def config_freshness(fp):
    """返回 (savedAt, mtime_ns)；文件不存在或不是有效配置时返回 None。"""
    try:
        path = Path(fp)
        if not path.is_file():
            return None
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return None
        stamp = data.get("savedAt")
        if isinstance(stamp, bool) or not isinstance(stamp, (int, float)):
            stamp = 0.0
        return (float(stamp), path.stat().st_mtime_ns)
    except (OSError, ValueError, TypeError):
        return None


def is_fallback_newer(primary_dir) -> bool:
    """主目录可写时，若 HOME 备用配置存在且更新/主配置缺失，则备用根优先。"""
    primary = Path(primary_dir)
    home = home_dir()
    if primary == home:
        return False
    fallback_f = config_freshness(fallback_config_path())
    if fallback_f is None:
        return False
    primary_f = config_freshness(primary / CONFIG_NAME)
    return primary_f is None or fallback_f > primary_f


def _file_fingerprint(path):
    """运行时小文件的稳定内容指纹（大小 + SHA-256），避免仅凭 mtime 误判。"""
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            size += len(chunk)
            digest.update(chunk)
    return f"{size}:{digest.hexdigest()}"


def load_migration_ledger(directory):
    """读取目标根的迁移记录与待确认事务完成标记。损坏时按空记录处理。"""
    empty = {"version": 1, "files": {}, "completed_pending": {}}
    try:
        fp = Path(directory) / MIGRATION_LEDGER_NAME
        if not fp.is_file():
            return empty
        with open(fp, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return empty
        files = data.get("files")
        done = data.get("completed_pending")
        return {
            "version": 1,
            "files": files if isinstance(files, dict) else {},
            "completed_pending": done if isinstance(done, dict) else {},
        }
    except (OSError, ValueError, TypeError):
        return empty


def save_migration_ledger(directory, ledger):
    """原子写入迁移记录；失败不影响主流程，但本次不会被当成已持久化。"""
    tmp = None
    try:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        fp = directory / MIGRATION_LEDGER_NAME
        fd, tmp = tempfile.mkstemp(prefix=".tb_ledger_", dir=str(directory))
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(ledger, f, ensure_ascii=False, indent=2)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp, fp)
        tmp = None
        return True
    except OSError:
        return False
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _pending_request_id(fp):
    try:
        with open(fp, "r", encoding="utf-8") as f:
            data = json.load(f)
        rid = data.get("requestId") if isinstance(data, dict) else None
        return rid if isinstance(rid, str) and rid else None
    except (OSError, ValueError, TypeError):
        return None


def mark_pending_completed(directory, pending, outcome="committed"):
    """持久化待确认事务的完成/关闭标记；迁移时据此阻止旧草稿复活。"""
    try:
        rid = pending.get("requestId") if isinstance(pending, dict) else None
        if not isinstance(rid, str) or not rid:
            return False
        ledger = load_migration_ledger(directory)
        ledger["completed_pending"][rid] = {
            "status": str(outcome or "completed"),
            "at": time.time(),
        }
        return save_migration_ledger(directory, ledger)
    except Exception:
        return False


def pending_is_completed(directory, request_id):
    if not isinstance(request_id, str) or not request_id:
        return False
    ledger = load_migration_ledger(directory)
    return request_id in ledger["completed_pending"]


def migrate_runtime_files(source_dir, target_dir, names=RUNTIME_NAMES):
    """把 source_dir 缺失的运行时文件复制到 target_dir。

    保留原文件（可恢复），绝不覆盖目标已有文件，也不静默删除来源。
    迁移记录按 source 根记录已处理文件的内容指纹：同一份来源文件被目标
    确认/删除后，后续重启不会把它重新复制回来；若来源文件本身更新出新
    内容，仍会按正常迁移规则处理。已确认/关闭的 requestId 单独成墓碑，
    即使备份根保留旧草稿也不会复活。
    """
    copied = []
    try:
        source = Path(source_dir)
        target = Path(target_dir)
    except TypeError:
        return copied
    if source == target or not source.is_dir():
        return copied
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        return copied
    ledger = load_migration_ledger(target)
    source_ledger = load_migration_ledger(source)
    changed = False
    # 合并两边的完成标记：任一根确认过的 requestId 都不能被旧草稿唤醒。
    done = ledger["completed_pending"]
    for rid, meta in source_ledger.get("completed_pending", {}).items():
        if rid not in done:
            done[rid] = meta
            changed = True
    # 目标根现有 pending 若已完成，清理目标残留，避免 _restore_pending_reply 恢复。
    target_pending = target / PENDING_NAME
    if target_pending.is_file():
        trid = _pending_request_id(target_pending)
        if trid and trid in done:
            try:
                os.remove(target_pending)
                changed = True
            except OSError:
                pass
    try:
        source_key = str(source.resolve())
    except OSError:
        source_key = str(source)
    records = ledger["files"].get(source_key)
    if not isinstance(records, dict):
        records = {}
        ledger["files"][source_key] = records
        changed = True
    for name in names:
        src = source / name
        dst = target / name
        if not src.is_file():
            continue
        if name == PENDING_NAME:
            rid = _pending_request_id(src)
            if rid and rid in done:
                # 已完成的旧草稿：记录该来源指纹，不复制也不删除来源。
                try:
                    fp = _file_fingerprint(src)
                    if records.get(name) != fp:
                        records[name] = fp
                        changed = True
                except OSError:
                    pass
                continue
        try:
            fp = _file_fingerprint(src)
        except OSError:
            continue
        if records.get(name) == fp:
            # 这一份来源内容早已迁移/处理过；目标缺失说明它已被确认删除，不能复活。
            continue
        if dst.exists():
            # 目标已有文件：不覆盖，但记下来源指纹，目标日后删除时旧内容不会回灌。
            records[name] = fp
            changed = True
            continue
        try:
            shutil.copy2(str(src), str(dst))
            copied.append(name)
            records[name] = fp
            changed = True
        except OSError as err:
            print(f"[Data] 迁移 {name} 失败（保留原文件）: {err}", file=sys.stderr, flush=True)
    if changed:
        save_migration_ledger(target, ledger)
    return copied


def resolve_data_dir(preferred=None) -> Path:
    """统一解析启动/保存共用的数据目录。

    1. 主目录可写且没有更新的 HOME 备用配置 → 主目录；
    2. 主目录不可写 → HOME；
    3. 主目录可写但 HOME 备用配置更新（此前回退期间保存过）→ HOME。
    选择哪个根目录，配置/密钥/事务/位置/pid/热键日志全部跟随该根。
    """
    global DATA_DIR, _fallback_active
    primary = Path(preferred or DATA_DIR)
    home = home_dir()
    if dir_writable(primary):
        if is_fallback_newer(primary):
            _fallback_active = True
            return home
        _fallback_active = False
        return primary
    if home != primary and dir_writable(home):
        _fallback_active = True
        print(f"[Data] 数据目录不可写，回退到 {home}", file=sys.stderr, flush=True)
        return home
    if home != primary:
        _fallback_active = True
    return home


def ensure_data_dir():
    """创建数据目录，并迁移旧版根目录/另一运行根的缺失文件。绝不覆盖已有文件。"""
    global DATA_DIR, _fallback_active
    primary = Path(DATA_DIR)
    home = home_dir()
    chosen = resolve_data_dir(primary)
    DATA_DIR = chosen
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    migrate_legacy_data()
    # 整体迁移另一运行根的缺失运行时文件（保留原件）。
    other = home if chosen != home else primary
    if other != chosen:
        # 主目录不可写且 HOME 还没有备用配置：把主配置复制到备用根，保证设置不丢。
        if chosen == home:
            fallback_cfg = home / FALLBACK_CONFIG_NAME
            primary_cfg = primary / CONFIG_NAME
            if not fallback_cfg.exists() and primary_cfg.is_file():
                try:
                    shutil.copy2(str(primary_cfg), str(fallback_cfg))
                except OSError as err:
                    print(f"[Data] 复制主配置到备用位置失败: {err}", file=sys.stderr, flush=True)
        migrate_runtime_files(other, chosen)
    return DATA_DIR


def migrate_legacy_data():
    """返回实际迁移的文件名列表；复制而非移动，旧文件原样保留可恢复。"""
    migrated = []
    if DATA_DIR == PROJECT_ROOT:
        return migrated
    for name in LEGACY_NAMES:
        source = PROJECT_ROOT / name
        target = DATA_DIR / name
        if not source.is_file() or target.exists():
            continue
        try:
            shutil.copy2(str(source), str(target))
            migrated.append(name)
        except OSError as err:
            print(f"[Data] 迁移 {name} 失败（继续使用旧位置）: {err}", file=sys.stderr, flush=True)
    return migrated


def config_path() -> Path:
    if _fallback_active:
        return fallback_config_path()
    return DATA_DIR / CONFIG_NAME


def token_path() -> Path:
    return DATA_DIR / TOKEN_NAME


def pending_reply_path() -> Path:
    return DATA_DIR / PENDING_NAME


def position_path() -> Path:
    return DATA_DIR / POSITION_NAME


def window_position_path() -> Path:
    return DATA_DIR / WINDOW_POSITION_NAME


def pid_path() -> Path:
    return DATA_DIR / PID_NAME


def hotkey_log_path() -> Path:
    return DATA_DIR / HOTKEY_LOG_NAME


def launcher_path() -> Path:
    return PROJECT_ROOT / "start_desktop.bat"
