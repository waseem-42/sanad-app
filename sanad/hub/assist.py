"""General helper tools for Jarvis (2026-11-26 upgrade): exact maths and the clipboard.

Every function here is blocking (run it with asyncio.to_thread) and returns text the LLM reads or Jarvis says.
Current facts from the web (prices, scores, news) come from Claude's own web search (brain.Brain.web_lookup), not
from here. No search-engine scraping: Bing / DuckDuckGo answer programs with junk results or a bot check, and
Wikipedia's API wants contact details in the User-Agent (tried 2026-11-26).
The clipboard functions are the only ones that touch the PC: tests/conftest.py fakes them.
"""
import ast
import logging
import math
import re

log = logging.getLogger("assist")


# ------------------------------------------------------------ calculate (no eval: a tiny AST walker)
_FUNCS = {"sqrt": math.sqrt, "sin": lambda x: math.sin(math.radians(x)), "cos": lambda x: math.cos(math.radians(x)),
          "tan": lambda x: math.tan(math.radians(x)), "log": math.log10, "log10": math.log10, "ln": math.log,
          "abs": abs, "round": round, "floor": math.floor, "ceil": math.ceil, "exp": math.exp,
          "factorial": math.factorial}
_CONSTS = {"pi": math.pi, "e": math.e}
_BIN = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
        ast.Div: lambda a, b: a / b, ast.FloorDiv: lambda a, b: a // b, ast.Mod: lambda a, b: a % b,
        ast.Pow: lambda a, b: a ** b}


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.Name) and node.id in _CONSTS:
        return _CONSTS[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        v = _eval(node.operand)
        return v if isinstance(node.op, ast.UAdd) else -v
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        a, b = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and (abs(b) > 1000 or abs(a) > 1e6):
            raise ValueError("number too big")
        return _BIN[type(node.op)](a, b)
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS
            and len(node.args) in (1, 2) and not node.keywords):
        args = [_eval(a) for a in node.args]
        if node.func.id == "factorial" and (args[0] > 170 or args[0] != int(args[0])):
            raise ValueError("factorial too big")
        return _FUNCS[node.func.id](*[int(a) if node.func.id == "factorial" else a for a in args])
    raise ValueError("not a math expression")


def nice_number(v: float) -> str:
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        v = int(v)
    if isinstance(v, int):
        return f"{v:,}"
    return f"{v:,.6g}" if abs(v) >= 1e-4 else f"{v:.3g}"


def calculate(expression: str) -> str:
    """'15% of 240' / '2^10' / 'sqrt(81) * 3' / '1,250 * 12' -> '15% of 240 = 36'."""
    raw = str(expression or "").strip()
    e = raw.lower().replace("×", "*").replace("÷", "/").replace("^", "**").replace(",", "")
    e = re.sub(r"(\d+(?:\.\d+)?)\s*%\s*of\s*", r"(\1/100)*", e)       # 15% of 240
    e = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", e)
    e = re.sub(r"\b(?:times|x)\b", "*", e)
    e = re.sub(r"\bdivided by\b", "/", e).replace("plus", "+").replace("minus", "-")
    e = re.sub(r"\bsquare root of\s*(\d+(?:\.\d+)?)", r"sqrt(\1)", e)
    e = re.sub(r"\bto the power of\b", "**", e)
    e = e.strip(" =?")
    if not e or len(e) > 200:
        return "Calculate failed: I need a math expression."
    try:
        v = _eval(ast.parse(e, mode="eval"))
    except ZeroDivisionError:
        return "Calculate failed: that divides by zero."
    except (ValueError, SyntaxError, TypeError, OverflowError) as ex:
        return f"Calculate failed: {ex}."
    return f"{raw} = {nice_number(v)}"


# ------------------------------------------------------------ clipboard (text only)
def read_clipboard(limit: int = 4000) -> str:
    import win32clipboard
    import win32con
    win32clipboard.OpenClipboard()
    try:
        if not win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            return "The clipboard has no text (maybe a picture or files)."
        text = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT) or ""
    finally:
        win32clipboard.CloseClipboard()
    text = text.strip()
    if not text:
        return "The clipboard is empty."
    more = f" [cut: {len(text)} characters in total]" if len(text) > limit else ""
    return "Clipboard text: " + text[:limit] + more


def copy_to_clipboard(text: str) -> str:
    import win32clipboard
    import win32con
    text = str(text or "")
    if not text.strip():
        return "Copy failed: nothing to copy."
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
    finally:
        win32clipboard.CloseClipboard()
    return "Copied to the clipboard."
