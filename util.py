# -*- coding: utf-8 -*-
"""公共小工具"""
import re
import unicodedata
from datetime import date, timedelta

import db


def norm_name(s):
    """名称标准化: 全角转半角、统一小写、去掉空格/括号/标点

    例: '示例电动电镀外后视镜(左侧)' -> '示例电动电镀外后视镜左侧'
    """
    s = unicodedata.normalize("NFKC", str(s))
    s = s.lower()
    s = re.sub(r"[\s()（）\[\]【】{}《》<>\"'“”‘’,，、;；:：\-—_/|]+", "", s)
    return s


def name_bag(s):
    """名称的字符集合指纹: 与文字顺序无关

    例: '示例电动电镀外后视镜左侧' 与 '示例左侧电动电镀外后视镜'
        标准化后字符完全相同 -> 指纹相同 -> 判定为同一物料
    """
    return "".join(sorted(norm_name(s)))


def find_item_by_name(table, name):
    """在档案表(products/parts)中查找与给定名称"相同或仅文字顺序不同"的记录

    返回 (row_dict, 'exact'|'bag') 或 (None, None)
    """
    assert table in ("products", "parts")
    target_norm = norm_name(name)
    target_bag = name_bag(name)
    rows = db.query(f"SELECT id, sku, name FROM {table}")
    for r in rows:
        if norm_name(r["name"]) == target_norm:
            return r, "exact"
    # 顺序无关匹配: 仅对足够长的名称启用, 避免短名称误判
    if len(target_norm) >= 3:
        for r in rows:
            if name_bag(r["name"]) == target_bag:
                return r, "bag"
    return None, None


# ---------------------------------------------------------------
# 零部件件号自动命名 (新规则)
#   规则: 开头一组词的拼音首字母(取第1个字母) + 末尾一组词的拼音缩写 + 两位序号
#   例:   示例后视镜外壳 -> 示例(shì取s) + 外壳(wk) + 01 = swk01
#   同名零部件自动复用同一件号; 不同零部件同前缀时序号顺延 (swk01/swk02)
# ---------------------------------------------------------------

try:
    from pypinyin import lazy_pinyin as _lazy_pinyin
except ImportError:
    _lazy_pinyin = None

_PART_NOUNS = [
    "挡风玻璃", "后视镜", "反光镜", "镜面", "镜片", "雨刮器", "密封条", "密封圈", "密封垫",
    "装饰罩", "灯罩", "固定架", "托架", "连接器", "调节器", "控制器", "传感器", "继电器",
    "保险丝", "保险杠", "挡泥板", "门把手", "仪表盘", "安全带", "线束", "插头", "端子",
    "衬套", "垫圈", "弹簧", "卡扣", "铰链", "壳体", "外壳", "电机", "轴承", "齿轮", "总成",
    "支架", "护板", "面板", "底板", "顶棚", "地毯", "座椅", "头枕", "饰条", "胶条", "大灯",
    "尾灯", "雾灯", "转向灯", "刹车灯", "阅读灯", "顶灯", "示廓灯", "喇叭", "开关",
    "螺母", "螺栓", "玻璃", "格栅", "罩", "座", "盖", "垫", "环", "管", "阀", "泵", "带",
    "条", "板", "壳", "体", "架", "灯", "刷", "套",
]


def pinyin_initials(text):
    """汉字 -> 拼音首字母缩写, 如 '外壳' -> 'wk'; 英文/数字保留原字符小写"""
    if _lazy_pinyin is not None:
        return "".join(p[0] for p in _lazy_pinyin(text))
    # 无 pypinyin 时的兜底
    return "".join(c.lower() if ord(c) < 128 else "w" for c in text)


def _segment_name(name):
    """把零部件名称切出(开头一组词, 末尾一组词): 基于常用零部件名词表
    开头组: 取最靠左的名词之前的文字; 末尾组: 取结束位置最靠右、且更长的名词
    """
    best_first = None  # (位置, 名词)
    best_last = None   # (位置, 名词)
    for noun in _PART_NOUNS:
        pos = name.find(noun)
        if pos == -1:
            continue
        if best_first is None or pos < best_first[0] or (
            pos == best_first[0] and len(noun) > len(best_first[1])
        ):
            best_first = (pos, noun)
        lpos = name.rfind(noun)
        end = lpos + len(noun)
        last_end = best_last[0] + len(best_last[1]) if best_last else -1
        if best_last is None or end > last_end or (
            end == last_end and len(noun) > len(best_last[1])
        ):
            best_last = (lpos, noun)
    if best_last is None:
        # 未识别出名词: 首字作为开头组, 末字作为末尾组
        return name[:1], name[-1:] if name else ""
    first_word = name[:best_first[0]] if best_first else ""
    return first_word, best_last[1]


def _sku_prefix(name):
    """按规则生成件号前缀: 开头组首字母 + 末尾组拼音缩写"""
    norm = norm_name(name)
    fw, lw = _segment_name(norm)
    if not lw:
        return "wz"
    if not fw or fw == lw:
        return pinyin_initials(lw)
    return (pinyin_initials(fw)[:1] + pinyin_initials(lw)).lower()


def auto_part_sku(name):
    """按新规则生成零部件件号; 同名零部件复用已有件号

    返回 (件号, reused: 是否复用已有件号)
    """
    existing, _ = find_item_by_name("parts", name)
    if existing:
        return existing["sku"], True
    prefix = _sku_prefix(name)
    max_n = 0
    for s in db.query("SELECT sku FROM parts"):
        m = re.match(r"^" + re.escape(prefix) + r"(\d+)$", s["sku"])
        if m:
            max_n = max(max_n, int(m.group(1)))
    return f"{prefix}{max_n + 1:02d}", False


def fq(v):
    """数字显示格式化: 10.0 -> '10', 10.5 -> '10.5'"""
    if v is None:
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return str(int(f)) if f == int(f) else f"{f:.2f}"


def num(s):
    """表单数字 -> float (空返回 None, 非法报错)"""
    if s is None:
        return None
    s = str(s).strip()
    if s == "":
        return None
    try:
        return float(s)
    except ValueError:
        raise ValueError(f"数字格式不正确: {s}")


def order_status_cn(status):
    return {"pending": "待确认", "confirmed": "已确认", "delivered": "已交货"}.get(status, status)


def today_iso():
    return date.today().isoformat()


def after_days(n):
    """今天 + n 天的日期字符串"""
    return (date.today() + timedelta(days=n)).isoformat()


def enrich_order(row):
    """给订单行补充中文状态字段"""
    row["status_cn"] = order_status_cn(row.get("status"))
    return row


def get_settings():
    """读取系统参数 (装配周期/缓冲天数), 未设置时用默认值"""
    values = {"assembly_days": 2, "buffer_days": 0}
    for r in db.query("SELECT key, value FROM settings"):
        try:
            values[r["key"]] = int(r["value"])
        except (TypeError, ValueError):
            pass
    return values
