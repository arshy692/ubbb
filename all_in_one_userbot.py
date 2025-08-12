"""
all_in_one_userbot.py
Single script that runs:
 - a userbot (logs in as your user) for commands: .cal, .gcn, auto-replies
 - a control bot (BotFather token) to manage filters: /setfilter, /delfilter, /listfilters
"""

import asyncio
import json
import os
import ast
import math
import aiohttp
from typing import Any
from telethon import TelegramClient, events, functions
from telethon.tl.types import InputPeerUser

# ========== CONFIG ==========
API_ID = 27026950                 # <-- your API ID (int)
API_HASH = "056e1b43948e1092cc9b492c7aa5b1a1"      # <-- your API hash (str)
OWNER_ID = 6153815912            # <-- your numeric Telegram user id (int)
BOT_TOKEN = "8445451630:AAE0BkiGoiP8muEyAdsK0gguwa0Yp1P5UoQ" # <-- your BotFather token (str)
SESSION_USER = "user_session"
SESSION_BOT = "control_bot_session"
FILTERS_FILE = "filters.json"
MAX_FILTERS = 20
# ============================

# ---------- safe expression evaluator (AST based) ----------
ALLOWED_MATH_NAMES = {k: getattr(math, k) for k in dir(math) if not k.startswith("__")}
ALLOWED_CONSTS = {"pi": math.pi, "e": math.e}

class SafeEval(ast.NodeVisitor):
    def __init__(self):
        self._ops = {
            ast.Add: lambda a,b: a+b,
            ast.Sub: lambda a,b: a-b,
            ast.Mult: lambda a,b: a*b,
            ast.Div: lambda a,b: a/b,
            ast.Pow: lambda a,b: a**b,
            ast.Mod: lambda a,b: a % b,
            ast.FloorDiv: lambda a,b: a // b,
        }

    def visit(self, node):
        if isinstance(node, ast.Expression):
            return self.visit(node.body)
        return super().visit(node)

    def visit_BinOp(self, node):
        left = self.visit(node.left)
        right = self.visit(node.right)
        op = type(node.op)
        if op in self._ops:
            return self._ops[op](left, right)
        raise ValueError(f"Operator {op} not allowed")

    def visit_UnaryOp(self, node):
        operand = self.visit(node.operand)
        if isinstance(node.op, ast.UAdd):
            return +operand
        if isinstance(node.op, ast.USub):
            return -operand
        raise ValueError("Unary operator not allowed")

    def visit_Num(self, node):
        return node.n

    def visit_Constant(self, node):
        if isinstance(node.value, (int, float)):
            return node.value
        raise ValueError("Only int/float constants allowed")

    def visit_Name(self, node):
        name = node.id
        if name in ALLOWED_MATH_NAMES:
            return ALLOWED_MATH_NAMES[name]
        if name in ALLOWED_CONSTS:
            return ALLOWED_CONSTS[name]
        raise ValueError(f"Name {name} not allowed")

    def visit_Call(self, node):
        if isinstance(node.func, ast.Name):
            fname = node.func.id
            if fname in ALLOWED_MATH_NAMES:
                func = ALLOWED_MATH_NAMES[fname]
            else:
                raise ValueError(f"Function {fname} not allowed")
        else:
            raise ValueError("Only direct function calls allowed")
        args = [self.visit(a) for a in node.args]
        return func(*args)

    def generic_visit(self, node):
        raise ValueError(f"Expression contains forbidden node {type(node).__name__}")

def safe_eval_expr(expr: str) -> Any:
    try:
        tree = ast.parse(expr, mode='eval')
        evaluator = SafeEval()
        value = evaluator.visit(tree)
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value
    except Exception as e:
        raise ValueError(f"Invalid expression: {e}")

# ---------- filters persistence ----------
_filters_lock = asyncio.Lock()

async def load_filters():
    async with _filters_lock:
        if not os.path.exists(FILTERS_FILE):
            return {}
        try:
            with open(FILTERS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

async def save_filters(filters: dict):
    async with _filters_lock:
        with open(FILTERS_FILE, "w", encoding="utf-8") as f:
            json.dump(filters, f, ensure_ascii=False, indent=2)

# ---------- clients ----------
user_client = TelegramClient(SESSION_USER, API_ID, API_HASH)
bot_client = TelegramClient(SESSION_BOT, API_ID, API_HASH)

# ---------- userbot handlers ----------
@user_client.on(events.NewMessage(pattern=r"^\.cal\s+(.+)", outgoing=True))
async def handler_calculator(event):
    if event.sender_id != OWNER_ID:
        return
    expr = event.pattern_match.group(1).strip()
    try:
        result = safe_eval_expr(expr)
        await event.edit(f"🧮 `{expr}` = `{result}`")
    except Exception as e:
        await event.edit(f"❌ Error: {e}")

@user_client.on(events.NewMessage(pattern=r"^\.gcn\s*$", outgoing=True))
async def handler_create_group(event):
    if event.sender_id != OWNER_ID:
        return
    title = "Private Group"
    try:
        created = await user_client(functions.channels.CreateChannelRequest(
            title=title,
            about="Private group created by userbot",
            megagroup=True
        ))
        chat = created.chats[0]
        exported = await user_client(functions.messages.ExportChatInviteRequest(peer=chat))
        link = exported.link
        await event.edit(f"✅ Group created: {title}\nInvite link: {link}")
    except Exception as e:
        await event.edit(f"❌ Error creating group: {e}")

@user_client.on(events.NewMessage(pattern=r"^\.purge$", outgoing=True))
async def handler_purge(event):
    if event.sender_id != OWNER_ID:
        return
    await event.delete()
    async for msg in user_client.iter_messages(event.chat_id, from_user='me'):
        await msg.delete()

@user_client.on(events.NewMessage(pattern=r"^\.help$", outgoing=True))
async def handler_help(event):
    if event.sender_id != OWNER_ID:
        return
    help_text = (
        "**Available Commands:**\n"
        "🧮 `.cal <expression>` - Calculate math expressions\n"
        "👥 `.gcn` - Create private group & get invite link\n"
        "💬 `.keyword` - Send a quick text from saved filters\n"
        "💱 `.convert <amount> <from> <to>` - Convert currency\n"
        "🗑 `.purge` - Delete all your messages from this point\n"
        "ℹ `.help` - Show this help message"
    )
    await event.edit(help_text)

@user_client.on(events.NewMessage(pattern=r"^\.convert\s+([\d.]+)\s+(\w+)\s+(\w+)", outgoing=True))
async def handler_currency_convert(event):
    if event.sender_id != OWNER_ID:
        return
    amount, from_currency, to_currency = event.pattern_match.groups()
    try:
        async with aiohttp.ClientSession() as session:
            url = f"https://api.exchangerate.host/convert?from={from_currency.upper()}&to={to_currency.upper()}&amount={amount}"
            async with session.get(url) as resp:
                data = await resp.json()
        if "result" in data and data["result"] is not None:
            result = data["result"]
            await event.edit(f"💱 {amount} {from_currency.upper()} = {result:.2f} {to_currency.upper()}")
        else:
            await event.edit("❌ Conversion failed.")
    except Exception as e:
        await event.edit(f"❌ Error: {e}")

@user_client.on(events.NewMessage(outgoing=True))
async def handler_auto_reply(event):
    if event.sender_id != OWNER_ID:
        return
    text = (event.raw_text or "").strip().lower()
    if not text:
        return
    filters = await load_filters()
    resp = filters.get(text)
    if resp:
        await event.edit(resp)

# ---------- control bot handlers ----------
@bot_client.on(events.NewMessage(pattern=r"^/setfilter\s+(\S+)\s+(.+)", incoming=True))
async def bot_setfilter(event):
    if event.sender_id != OWNER_ID:
        return
    key = event.pattern_match.group(1).strip().lower()
    value = event.pattern_match.group(2).strip()
    filters = await load_filters()
    if key not in filters and len(filters) >= MAX_FILTERS:
        await event.reply(f"❌ Can't add more than {MAX_FILTERS} filters. Delete some first.")
        return
    filters[key] = value
    await save_filters(filters)
    await event.reply(f"✅ Set filter `{key}` → `{value}`")

@bot_client.on(events.NewMessage(pattern=r"^/delfilter\s+(\S+)", incoming=True))
async def bot_delfilter(event):
    if event.sender_id != OWNER_ID:
        return
    key = event.pattern_match.group(1).strip().lower()
    filters = await load_filters()
    if key in filters:
        del filters[key]
        await save_filters(filters)
        await event.reply(f"🗑 Deleted filter `{key}`")
    else:
        await event.reply("❌ No such filter.")

@bot_client.on(events.NewMessage(pattern=r"^/listfilters\s*$", incoming=True))
async def bot_listfilters(event):
    if event.sender_id != OWNER_ID:
        return
    filters = await load_filters()
    if not filters:
        await event.reply("No filters set.")
        return
    lines = [f"`{k}` → `{v}`" for k, v in filters.items()]
    text = "\n".join(lines)
    await event.reply(text)

# ---------- startup ----------
async def on_start_notify():
    try:
        await user_client.send_message("me", "✅ Userbot + control bot started.")
    except Exception:
        pass

# ---------- main ----------
async def main():
    await user_client.start()
    await bot_client.start(bot_token=BOT_TOKEN)
    await on_start_notify()
    print("Both user client and control bot started.")
    await asyncio.gather(
        user_client.run_until_disconnected(),
        bot_client.run_until_disconnected()
    )

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Shutting down...")
