# -*- coding: utf-8 -*-
"""极简模板引擎 (零依赖)

支持的语法:
    {{ 变量名 }}              变量替换, 支持点路径如 {{ order.customer_name }}
    {% for x in list %} ... {% endfor %}
    {% if 变量 %} ... {% else %} ... {% endif %}
    {% if 变量 == '值' %} / != / > / < / >= / <=

实现: 先把 token 解析成语法树 (text/var/for/if), 再递归求值,
循环变量在求值时绑定, 因此支持任意嵌套 (for 套 if 等)。
"""
import os
import re

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
_cache = {}

VAR_RE = re.compile(r"\{\{\s*([\w.]+)\s*\}\}")
BLOCK_RE = re.compile(r"\{\%\s*(for|endfor|if|else|endif)\b([^%]*?)\s*\%\}")
_CMP = {
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    ">": lambda a, b: a > b,
    "<": lambda a, b: a < b,
    ">=": lambda a, b: a >= b,
    "<=": lambda a, b: a <= b,
}


def _resolve(path, ctx):
    parts = path.split(".")
    val = ctx
    for p in parts:
        if isinstance(val, dict):
            val = val.get(p, "")
        elif val is None:
            return ""
        else:
            try:
                val = val[p]
            except (KeyError, IndexError, TypeError):
                try:
                    val = getattr(val, p, "")
                except Exception:
                    return ""
    return val


def _truthy(v):
    if v is None:
        return False
    if isinstance(v, str):
        return v != ""
    if isinstance(v, (int, float)):
        return v != 0
    return bool(v)


def _eval_cond(expr, ctx):
    m = re.match(r"^\s*([\w.]+)\s*(==|!=|>=|<=|>|<)\s*(.+?)\s*$", expr)
    if m:
        name, op, lit = m.group(1), m.group(2), m.group(3)
        val = _resolve(name, ctx)
        if (lit.startswith('"') and lit.endswith('"')) or (
            lit.startswith("'") and lit.endswith("'")
        ):
            lit = lit[1:-1]
        else:
            try:
                lit = float(lit)
                if lit == int(lit):
                    lit = int(lit)
            except ValueError:
                pass
        try:
            return _CMP[op](val, lit)
        except TypeError:
            return _CMP[op](str(val), str(lit))
    return _truthy(_resolve(expr.strip(), ctx))


def _parse(tokens, i=0, stop=None):
    """把 token 流解析成语法树节点列表: ('text',s) ('var',path) ('for',name,path,body) ('if',cond,then,else)"""
    nodes = []
    while i < len(tokens):
        tok = tokens[i]
        if tok.startswith("{{"):
            nodes.append(("var", tok[2:-2].strip()))
            i += 1
        elif tok.startswith("{%"):
            inner = tok[2:-2].strip()
            tag, _, arg = inner.partition(" ")
            arg = arg.strip()
            if tag == "for":
                name, _, items_path = arg.partition(" in ")
                body, i = _parse(tokens, i + 1, stop="endfor")
                nodes.append(("for", name.strip(), items_path.strip(), body))
            elif tag == "if":
                then_nodes, i = _parse(tokens, i + 1, stop="else/endif")
                else_nodes = []
                if i < len(tokens) and tokens[i].startswith("{%") and tokens[i][2:-2].strip() == "else":
                    else_nodes, i = _parse(tokens, i + 1, stop="endif")
                nodes.append(("if", arg, then_nodes, else_nodes))
            else:
                if stop and tag in stop.split("/"):
                    return nodes, i
                i += 1
        else:
            nodes.append(("text", tok))
            i += 1
    return nodes, i


def _eval_nodes(nodes, ctx):
    out = []
    for node in nodes:
        kind = node[0]
        if kind == "text":
            out.append(node[1])
        elif kind == "var":
            val = _resolve(node[1], ctx)
            out.append("" if val is None else str(val))
        elif kind == "for":
            _, name, items_path, body = node
            items = _resolve(items_path, ctx)
            if not isinstance(items, list):
                items = []
            for item in items:
                out.append(_eval_nodes(body, {**ctx, name: item}))
        elif kind == "if":
            _, cond_raw, then_nodes, else_nodes = node
            content = then_nodes if _eval_cond(cond_raw, ctx) else else_nodes
            out.append(_eval_nodes(content, ctx))
    return "".join(out)


def render(template_name, ctx):
    """渲染模板文件 -> HTML 字符串"""
    path = os.path.join(TEMPLATE_DIR, template_name)
    if path not in _cache:
        with open(path, encoding="utf-8") as f:
            _cache[path] = f.read()
    parts = BLOCK_RE.split(_cache[path])
    tokens = []
    pending = None
    for i, p in enumerate(parts):
        if i % 3 == 0:
            segs = VAR_RE.split(p)
            for j, s in enumerate(segs):
                if j % 2 == 0:
                    tokens.append(s)
                else:
                    tokens.append("{{" + s + "}}")
        elif i % 3 == 1:
            pending = p
        else:
            tokens.append("{% " + (pending or "") + " " + p + " %}")
            pending = None
    nodes, _ = _parse(tokens)
    return _eval_nodes(nodes, ctx)


def render_page(template_name, ctx, title, nav):
    """渲染页面: 内容套进 base.html 公共布局"""
    ctx = {**ctx, "nav": nav}
    inner = render(template_name, ctx)
    return render("base.html", {**ctx, "content": inner, "page_title": title})
