import os
import json
import hmac
import hashlib
import asyncio
import secrets
from urllib.parse import parse_qsl
from datetime import datetime
from zoneinfo import ZoneInfo

import aiosqlite
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import (
    Message, InlineKeyboardMarkup, InlineKeyboardButton,
    WebAppInfo
)

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
WEBAPP_URL = os.getenv("WEBAPP_URL", "").rstrip("/")
DB = "qorbobo.db"
TZ = ZoneInfo("Asia/Tashkent")
UNLOCK = datetime(2027, 1, 1, 0, 0, tzinfo=TZ)

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN sozlamasi kiritilmagan")

bot = Bot(BOT_TOKEN)
dp = Dispatcher()
app = FastAPI()
app.mount("/static", StaticFiles(directory="static"), name="static")


async def init_db():
    async with aiosqlite.connect(DB) as db:
        await db.execute("""
        CREATE TABLE IF NOT EXISTS gifts (
            id TEXT PRIMARY KEY,
            owner_id INTEGER NOT NULL,
            title TEXT,
            letter TEXT,
            created TEXT
        )
        """)
        await db.execute("""
        CREATE TABLE IF NOT EXISTS answers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gift_id TEXT NOT NULL,
            answer TEXT NOT NULL,
            revealed_name TEXT,
            created TEXT
        )
        """)
        await db.commit()


def verify_init_data(init_data: str):
    if not init_data:
        raise HTTPException(401, "Telegram orqali kiring")

    try:
        values = dict(parse_qsl(init_data))
        received_hash = values.pop("hash")
        check_string = "\n".join(
            f"{k}={v}" for k, v in sorted(values.items())
        )
        secret = hmac.new(
            b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256
        ).digest()
        calculated = hmac.new(
            secret, check_string.encode(), hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(calculated, received_hash):
            raise ValueError()

        user = json.loads(values["user"])
        return user
    except Exception:
        raise HTTPException(401, "Telegram ma'lumotlari tasdiqlanmadi")


class GiftInput(BaseModel):
    init_data: str
    title: str = "Sirli sovg‘a"
    letter: str = ""


class AnswerInput(BaseModel):
    init_data: str
    gift_id: str
    answer: str
    reveal_name: bool = False


@app.get("/")
async def home():
    return FileResponse("static/index.html")


@app.post("/api/gifts")
async def create_gift(data: GiftInput):
    user = verify_init_data(data.init_data)
    gift_id = secrets.token_urlsafe(9)

    async with aiosqlite.connect(DB) as db:
        await db.execute(
            "INSERT INTO gifts VALUES (?, ?, ?, ?, ?)",
            (
                gift_id, user["id"], data.title[:100],
                data.letter[:2000], datetime.now(TZ).isoformat()
            )
        )
        await db.commit()

    return {
        "gift_id": gift_id,
        "share_link": (
            f"https://t.me/QorBoboNewYearBot?start=answer_{gift_id}"
        )
    }


@app.post("/api/answers")
async def send_answer(data: AnswerInput):
    user = verify_init_data(data.init_data)
    answer = data.answer.strip()

    if not answer or len(answer) > 1000:
        raise HTTPException(400, "Javob 1–1000 belgidan iborat bo‘lsin")

    async with aiosqlite.connect(DB) as db:
        cursor = await db.execute(
            "SELECT owner_id FROM gifts WHERE id = ?",
            (data.gift_id,)
        )
        gift = await cursor.fetchone()

        if not gift:
            raise HTTPException(404, "Sovg‘a topilmadi")

        name = None
        if data.reveal_name:
            name = user.get("first_name", "Do‘st")[:80]

        await db.execute(
            """INSERT INTO answers
            (gift_id, answer, revealed_name, created)
            VALUES (?, ?, ?, ?)""",
            (data.gift_id, answer, name, datetime.now(TZ).isoformat())
        )
        await db.commit()

    try:
        await bot.send_message(
            gift[0],
            "🎁 QORBOBO xaltangizga yangi javob qo‘shildi!"
        )
    except Exception:
        pass

    return {"ok": True, "message": "Javob sovg‘aga qo‘shildi!"}


@app.get("/api/gifts/{gift_id}")
async def get_gift(gift_id: str, init_data: str):
    user = verify_init_data(init_data)

    async with aiosqlite.connect(DB) as db:
        cursor = await db.execute(
            "SELECT owner_id, title, letter FROM gifts WHERE id = ?",
            (gift_id,)
        )
        gift = await cursor.fetchone()

        if not gift:
            raise HTTPException(404, "Sovg‘a topilmadi")

        cursor = await db.execute(
            "SELECT COUNT(*) FROM answers WHERE gift_id = ?",
            (gift_id,)
        )
        count = (await cursor.fetchone())[0]

        if user["id"] != gift[0]:
            return {"title": gift[1], "count": count}

        if datetime.now(TZ) < UNLOCK:
            return {
                "title": gift[1],
                "letter": gift[2],
                "count": count,
                "locked": True
            }

        cursor = await db.execute(
            """SELECT answer, revealed_name FROM answers
            WHERE gift_id = ? ORDER BY id""",
            (gift_id,)
        )
        answers = await cursor.fetchall()

    return {
        "title": gift[1],
        "letter": gift[2],
        "count": count,
        "locked": False,
        "answers": [
            {"answer": a[0], "name": a[1] or "Anonim do‘st"}
            for a in answers
        ]
    }


@dp.message(CommandStart())
async def start(message: Message):
    parts = (message.text or "").split(maxsplit=1)
    payload = parts[1] if len(parts) > 1 else ""

    if payload.startswith("answer_") and WEBAPP_URL:
        gift_id = payload.replace("answer_", "", 1)
        url = f"{WEBAPP_URL}/?gift={gift_id}&mode=answer"
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="🎁 Javob yozish",
                web_app=WebAppInfo(url=url)
            )
        ]])
        await message.answer(
            "🎄 Sizni sirli sovg‘aga javob yozishga taklif qilishdi!",
            reply_markup=keyboard
        )
        return

    text = (
        "🎅 Ho-ho-ho! Assalomu alaykum!\n"
        "🎄 QORBOBO olamiga xush kelibsiz!\n"
        "🎁 Bu yerda sizni sehrli sovg‘alar va sirli tilaklar kutmoqda!"
    )

    if WEBAPP_URL:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="🎁 QORBOBO’ni ochish",
                web_app=WebAppInfo(url=WEBAPP_URL)
            )
        ]])
        await message.answer(text, reply_markup=keyboard)
    else:
        await message.answer(text)


async def run_bot():
    await dp.start_polling(bot)


@app.on_event("startup")
async def startup():
    await init_db()
    app.state.bot_task = asyncio.create_task(run_bot())


@app.on_event("shutdown")
async def shutdown():
    task = getattr(app.state, "bot_task", None)
    if task:
        task.cancel()
    await bot.session.close()
