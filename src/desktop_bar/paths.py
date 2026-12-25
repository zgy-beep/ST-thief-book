# -*- coding: utf-8 -*-
"""集中解析项目路径与运行时数据目录。

目录约定：
    <repo>/src/desktop_bar/   代码
    <repo>/data/              运行时数据（配置 / 密钥 / 阅读位置 / pid / 日志）
    <repo>/start_desktop.bat  双击入口

数据目录可用环境变量 ST_THIEF_DATA_DIR 覆盖，测试据此隔离真实数据。
旧版本把运行时文件写在仓库根目录，首次启动时自动搬进 data/。
"""

import os
import shutil
import sys
from pathlib import Path

# src/desktop_bar/paths.py -> parents[2] == 仓库根
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("ST_THIEF_DATA_DIR") or (PROJECT_ROOT / "data"))

CONFIG_NAME = "thief_bar_config.json"
TOKEN_NAME = "thief_bar_bridge.token"
POSITION_NAME = "thief_bar_position.json"
WINDOW_POSITION_NAME = "thief_bar_window_position.json"
PID_NAME = "thief_bar.pid"
HOTKEY_LOG_NAME = "bar_hotkey_helper.log"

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


def ensure_data_dir():
    """创建数据目录，并把旧版根目录文件一次性迁入。绝不覆盖已存在的新文件。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    migrate_legacy_data()
    return DATA_DIR


def migrate_legacy_data():
    """返回实际迁移的文件名列表；失败时保持旧文件原样，不阻断启动。"""
    moved = []
    for name in LEGACY_NAMES:
        source = PROJECT_ROOT / name
        target = DATA_DIR / name
        if not source.is_file() or target.exists():
            continue
        try:
            shutil.move(str(source), str(target))
            moved.append(name)
        except OSError as err:
            print(f"[Data] 迁移 {name} 失败（继续使用旧位置）: {err}", file=sys.stderr, flush=True)
    return moved


def config_path() -> Path:
    return DATA_DIR / CONFIG_NAME


def token_path() -> Path:
    return DATA_DIR / TOKEN_NAME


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
