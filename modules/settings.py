# -*- coding: utf-8 -*-
"""模块: 系统参数设置 (交期测算用: 装配周期 / 缓冲天数) + 数据备份"""
import db
import backup
from util import get_settings


def _page(form, query):
    return ("settings.html", {
        "settings": get_settings(),
        "last_backup": (backup.last_backup_time() or "").strftime("%Y-%m-%d %H:%M:%S") if backup.last_backup_time() else "（从未备份，首次启动自动备份）",
        "backup_count": len(backup.list_backups()),
        "backup_dir": backup.backup_dir(),
        "next_backup": backup.next_backup_time(),
        "backup_msg": query.get("msg", ""),
    }, "系统设置", "settings")


def _save(form, query):
    for key in ("assembly_days", "buffer_days"):
        val = form.get(key, "").strip()
        try:
            int(val)
        except ValueError:
            raise ValueError(f"参数 {key} 必须是整数天数")
        db.execute(
            "INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, val),
        )
    return ("redirect", "/settings")


def _backup(form, query):
    result = backup.do_backup(reason="手动")
    return ("settings.html", {
        "settings": get_settings(),
        "last_backup": result["time"],
        "backup_count": len(backup.list_backups()),
        "backup_dir": backup.backup_dir(),
        "next_backup": backup.next_backup_time(),
        "backup_msg": f"✅ 备份完成：{result['filename']}（{result['time']}，{result['size_f']}）",
    }, "系统设置", "settings")


routes = [
    ("GET", "/settings", _page),
    ("POST", "/settings/save", _save),
    ("POST", "/settings/backup", _backup),
]
