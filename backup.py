# -*- coding: utf-8 -*-
"""数据自动备份

- 每 3 天自动备份一次数据库完整快照 (SQLite backup API, 一致性好)
- 备份文件保存在 backups/ 文件夹: scrm_backup_YYYYMMDD_HHMMSS.db
- 每次备份自动在 backups/备份说明.md 中追加一条记录 (备份时间 + 文件名 + 方式)
- 触发时机: ① 系统启动时检查; ② 运行期间每小时检查; ③ 设置页"立即备份"手动触发
"""
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta

import db

BACKUP_DIR = os.path.join(db.BASE_DIR, "backups")
DOC_NAME = "备份说明.md"
INTERVAL_DAYS = 3          # 每 3 天备份一次
CHECK_SECONDS = 3600       # 运行期间每 1 小时检查一次


def backup_dir():
    os.makedirs(BACKUP_DIR, exist_ok=True)
    return BACKUP_DIR


def fmt_size(n):
    if n is None:
        return ""
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.2f} MB"


def _snapshot(dest):
    """用 SQLite backup API 生成一致性的数据库快照"""
    src = sqlite3.connect(db.DB_PATH)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    # 清除可能残留的 WAL 侧文件 (快照完成后数据已完整写入主文件)
    for suf in ("-wal", "-shm"):
        side = dest + suf
        if os.path.exists(side):
            try:
                os.remove(side)
            except OSError:
                pass


def list_backups():
    files = [f for f in os.listdir(backup_dir())
             if f.startswith("scrm_backup_") and f.endswith(".db")]
    return sorted(files)


def last_backup_time():
    files = list_backups()
    if not files:
        return None
    latest = files[-1]  # 文件名按时间排序, 取最新
    try:
        ts = latest[len("scrm_backup_"):-3]
        return datetime.strptime(ts, "%Y%m%d_%H%M%S")
    except ValueError:
        return None


def should_backup(now=None):
    """距上次备份满 3 天(或从未备份)则应备份"""
    now = now or datetime.now()
    last = last_backup_time()
    if last is None:
        return True
    return (now - last) >= timedelta(days=INTERVAL_DAYS)


def next_backup_time():
    """下次自动备份时间 (显示用)"""
    last = last_backup_time()
    if last is None:
        return "首次启动即备份"
    nxt = last + timedelta(days=INTERVAL_DAYS)
    if nxt <= datetime.now():
        return "已到期，下次启动/检查时自动备份"
    return nxt.strftime("%Y-%m-%d %H:%M:%S")


def _doc_path():
    return os.path.join(backup_dir(), DOC_NAME)


def _ensure_doc():
    path = _doc_path()
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write("# 数据备份说明\n\n")
            f.write("本文件夹存放订单库存系统的备份文件。备份文件是数据库的完整快照（含全部表结构与数据）。\n\n")
            f.write("恢复方法：停止系统后，把最新备份文件复制为 `data/scrm.db`，然后重新启动系统即可。\n\n")
            f.write("## 备份记录\n\n")
            f.write("| 备份时间 | 备份文件 | 方式 | 文件大小 | 说明 |\n")
            f.write("|---|---|---|---|---|\n")


def do_backup(reason="自动", note=""):
    """执行一次备份并追加说明文档记录; 返回 dict(时间, 文件名, 路径, 大小)"""
    now = datetime.now()
    stamp = now.strftime("%Y%m%d_%H%M%S")
    filename = f"scrm_backup_{stamp}.db"
    path = os.path.join(backup_dir(), filename)
    _snapshot(path)
    size = os.path.getsize(path)
    _ensure_doc()
    with open(_doc_path(), "a", encoding="utf-8") as f:
        detail = "自动备份（每 3 天一次）" if reason == "自动" else "手动备份"
        if note:
            detail += f"；{note}"
        f.write(f"| {now.strftime('%Y-%m-%d %H:%M:%S')} | {filename} | {reason} | {fmt_size(size)} | {detail} |\n")
    return {"time": now.strftime("%Y-%m-%d %H:%M:%S"),
            "filename": filename,
            "path": path,
            "size": size,
            "size_f": fmt_size(size)}


_lock = threading.Lock()


def auto_backup_if_due():
    """到期则自动备份 (加锁, 避免重复备份); 返回结果 dict 或 None"""
    with _lock:
        if should_backup():
            return do_backup(reason="自动")
    return None


def start_backup_watcher():
    """运行期间每 1 小时检查一次, 满 3 天自动备份"""
    def loop():
        while True:
            time.sleep(CHECK_SECONDS)  # 先睡再查, 避免与启动时的立即检查重复
            try:
                auto_backup_if_due()
            except Exception:
                pass

    t = threading.Thread(target=loop, daemon=True)
    t.start()
    return t
