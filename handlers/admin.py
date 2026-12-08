import asyncio
import logging
from datetime import datetime, timedelta
from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramForbiddenError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import func, select

from config import config
from database import async_session, get_setting, set_setting
from models import Attempt, Quiz, SponsorChannel, User

logger = logging.getLogger(__name__)
admin_router = Router()


class AddChannelState(StatesGroup):
    waiting_chat = State()
    waiting_link = State()
    waiting_title = State()
    waiting_limit = State()


class BroadcastState(StatesGroup):
    waiting_post = State()
    waiting_button = State()
    confirm = State()


class PriceState(StatesGroup):
    waiting_santa_price = State()
    waiting_unlock_price = State()


def is_admin(user_id: int) -> bool:
    return user_id in config.admin_ids


async def build_dashboard() -> tuple[str, InlineKeyboardMarkup]:
    day_ago = datetime.utcnow() - timedelta(days=1)
    async with async_session() as session:
        total_users = await session.scalar(select(func.count(User.id))) or 0
        ru_users = await session.scalar(select(func.count(User.id)).where(User.language == "ru")) or 0
        uz_users = await session.scalar(select(func.count(User.id)).where(User.language == "uz")) or 0
        new_24h = await session.scalar(select(func.count(User.id)).where(User.created_at >= day_ago)) or 0
        total_quizzes = await session.scalar(select(func.count(Quiz.id))) or 0
        total_attempts = await session.scalar(select(func.count(Attempt.id))) or 0
        stars = await get_setting(session, "total_stars_earned")

    k_factor = round(total_attempts / total_quizzes, 2) if total_quizzes else 0.0
    text = (
        "🛠 <b>Админ-панель SINOV 27</b>\n\n"
        f"👥 Всего юзеров: <b>{total_users}</b> (+{new_24h} за 24ч)\n"
        f"🇷🇺 RU: <b>{ru_users}</b> | 🇺🇿 UZ: <b>{uz_users}</b>\n"
        f"📝 Создано тестов: <b>{total_quizzes}</b>\n"
        f"🎯 Пройдено тестов: <b>{total_attempts}</b> (K-factor: <b>{k_factor}</b>)\n"
        f"⭐ Заработано Stars: <b>{stars}</b>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📢 Обязательная подписка (ОП)", callback_data="adm:op")],
        [InlineKeyboardButton(text="📨 Рассылка", callback_data="adm:bc")],
        [InlineKeyboardButton(text="⚙️ Цены Stars", callback_data="adm:prices")],
        [InlineKeyboardButton(text="📥 Выгрузить ID (.txt)", callback_data="adm:export")],
    ])
    return text, kb


@admin_router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    await state.clear()
    text, kb = await build_dashboard()
    await message.answer(text, parse_mode="HTML", reply_markup=kb)


@admin_router.callback_query(F.data == "adm:home")
async def cb_adm_home(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.clear()
    text, kb = await build_dashboard()
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
    await callback.answer()


# --- Управление ОП ---

async def build_op_menu() -> tuple[str, InlineKeyboardMarkup]:
    async with async_session() as session:
        enabled = await get_setting(session, "sub_check_enabled") == "1"
        res = await session.execute(select(SponsorChannel).order_by(SponsorChannel.id))
        channels = res.scalars().all()

    status_str = "🟢 ВКЛЮЧЕНА" if enabled else "🔴 ВЫКЛЮЧЕНА"
    text = f"📢 <b>Управление Обязательной Подпиской</b>\n\nГлобальный статус ОП: <b>{status_str}</b>\nКаналов в списке: <b>{len(channels)}</b>"

    builder = InlineKeyboardBuilder()
    builder.button(text=f"Рубильник ОП: {'ВЫКЛ' if enabled else 'ВКЛ'}", callback_data="adm:op_toggle_global")
    for ch in channels:
        icon = "🟢" if ch.is_active else "🔴"
        limit_txt = f"{ch.current_subs}/{ch.target_subs}" if ch.target_subs > 0 else f"{ch.current_subs}/∞"
        builder.button(text=f"{icon} {ch.title} [{limit_txt}]", callback_data=f"adm:op_item:{ch.id}")
    builder.button(text="➕ Добавить канал", callback_data="adm:op_add")
    builder.button(text="⬅️ Назад", callback_data="adm:home")
    builder.adjust(1)
    return text, builder.as_markup()


@admin_router.callback_query(F.data == "adm:op")
async def cb_adm_op(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.clear()
    text, kb = await build_op_menu()
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
    await callback.answer()


@admin_router.callback_query(F.data == "adm:op_toggle_global")
async def cb_op_toggle_global(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    async with async_session() as session:
        cur = await get_setting(session, "sub_check_enabled")
        await set_setting(session, "sub_check_enabled", "0" if cur == "1" else "1")
    text, kb = await build_op_menu()
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm:op_item:"))
async def cb_op_item(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    ch_id = int(callback.data.split(":")[2])
    async with async_session() as session:
        ch = await session.get(SponsorChannel, ch_id)
    if not ch:
        await callback.answer("Канал не найден")
        return

    limit_txt = f"{ch.current_subs}/{ch.target_subs}" if ch.target_subs > 0 else f"{ch.current_subs} (безлимит)"
    text = (
        f"📢 <b>Канал: {ch.title}</b>\n"
        f"Chat ID: <code>{ch.chat_id}</code>\n"
        f"Ссылка: {ch.invite_link}\n"
        f"Подписок: <b>{limit_txt}</b>\n"
        f"Статус: <b>{'Активен' if ch.is_active else 'Отключен'}</b>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⏯ Вкл / Выкл", callback_data=f"adm:op_tog:{ch.id}")],
        [InlineKeyboardButton(text="🔄 Сбросить счетчик", callback_data=f"adm:op_rst:{ch.id}")],
        [InlineKeyboardButton(text="🗑 Удалить канал", callback_data=f"adm:op_del:{ch.id}")],
        [InlineKeyboardButton(text="⬅️ К списку ОП", callback_data="adm:op")],
    ])
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm:op_tog:"))
async def cb_op_tog(callback: CallbackQuery):
    ch_id = int(callback.data.split(":")[2])
    async with async_session() as session:
        ch = await session.get(SponsorChannel, ch_id)
        if ch:
            ch.is_active = not ch.is_active
            await session.commit()
    await cb_op_item(callback)


@admin_router.callback_query(F.data.startswith("adm:op_rst:"))
async def cb_op_rst(callback: CallbackQuery):
    ch_id = int(callback.data.split(":")[2])
    async with async_session() as session:
        ch = await session.get(SponsorChannel, ch_id)
        if ch:
            ch.current_subs = 0
            await session.commit()
    await cb_op_item(callback)


@admin_router.callback_query(F.data.startswith("adm:op_del:"))
async def cb_op_del(callback: CallbackQuery, state: FSMContext):
    ch_id = int(callback.data.split(":")[2])
    async with async_session() as session:
        ch = await session.get(SponsorChannel, ch_id)
        if ch:
            await session.delete(ch)
            await session.commit()
    await cb_adm_op(callback, state)


@admin_router.callback_query(F.data == "adm:op_add")
async def cb_op_add(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.set_state(AddChannelState.waiting_chat)
    await callback.message.edit_text(
        "1️⃣ Перешли сюда любой пост из канала ИЛИ отправь его <code>chat_id</code> (например, <code>-1001234567890</code>) / <code>@username</code>.\n\n"
        "⚠️ <i>Бот должен быть добавлен в администраторы этого канала!</i>",
        parse_mode="HTML",
    )
    await callback.answer()


@admin_router.message(AddChannelState.waiting_chat)
async def msg_op_chat(message: Message, state: FSMContext, bot: Bot):
    chat_target = None
    default_title = "Спонсор"

    if message.forward_origin and getattr(message.forward_origin, "chat", None):
        chat_target = message.forward_origin.chat.id
        default_title = message.forward_origin.chat.title or default_title
    elif message.text:
        raw = message.text.strip()
        chat_target = int(raw) if raw.lstrip("-").isdigit() else raw

    if not chat_target:
        await message.answer("❌ Не удалось определить канал. Перешли пост из канала или введи ID.")
        return

    try:
        chat = await bot.get_chat(chat_target)
        bot_info = await bot.get_me()
        member = await bot.get_chat_member(chat.id, bot_info.id)
        if member.status not in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR):
            await message.answer("❌ Бот не является администратором этого канала! Выдай права админа и отправь снова.")
            return
        default_title = chat.title or default_title
        real_chat_id = chat.id
    except Exception as e:
        await message.answer(f"❌ Ошибка доступа к каналу: <code>{e}</code>", parse_mode="HTML")
        return

    await state.update_data(chat_id=real_chat_id, default_title=default_title)
    await state.set_state(AddChannelState.waiting_link)
    await message.answer("2️⃣ Отправь ссылку для подписки (можно закрытую пригласительную ссылку):")


@admin_router.message(AddChannelState.waiting_link)
async def msg_op_link(message: Message, state: FSMContext):
    link = (message.text or "").strip()
    if not link.startswith(("http://", "https://")):
        await message.answer("❌ Ссылка должна начинаться с http:// или https://")
        return
    data = await state.get_data()
    await state.update_data(invite_link=link)
    await state.set_state(AddChannelState.waiting_title)
    await message.answer(f"3️⃣ Введи название кнопки для канала (или отправь <code>-</code>, чтобы оставить «{data['default_title']}»):", parse_mode="HTML")


@admin_router.message(AddChannelState.waiting_title)
async def msg_op_title(message: Message, state: FSMContext):
    raw = (message.text or "").strip()
    data = await state.get_data()
    title = data["default_title"] if raw == "-" else raw[:64]
    await state.update_data(title=title)
    await state.set_state(AddChannelState.waiting_limit)
    await message.answer("4️⃣ Укажи лимит подписок (число, например <code>500</code>, или <code>0</code> для безлимита):", parse_mode="HTML")


@admin_router.message(AddChannelState.waiting_limit)
async def msg_op_limit(message: Message, state: FSMContext):
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("❌ Введи целое число (например, 0 или 1000):")
        return
    data = await state.get_data()
    async with async_session() as session:
        session.add(SponsorChannel(
            chat_id=data["chat_id"],
            invite_link=data["invite_link"],
            title=data["title"],
            target_subs=int(raw),
            is_active=True,
        ))
        await session.commit()

    await state.clear()
    text, kb = await build_op_menu()
    await message.answer("✅ Канал добавлен!\n\n" + text, parse_mode="HTML", reply_markup=kb)


# --- Рассылка по сегментам (All / RU / UZ) с предпросмотром ---

@admin_router.callback_query(F.data == "adm:bc")
async def cb_adm_bc(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    await callback.message.edit_text(
        "📨 <b>Выбери аудиторию для рассылки:</b>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🌍 Всем пользователям", callback_data="adm:bc_seg:all")],
            [InlineKeyboardButton(text="🇷🇺 Только RU", callback_data="adm:bc_seg:ru")],
            [InlineKeyboardButton(text="🇺🇿 Только UZ", callback_data="adm:bc_seg:uz")],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="adm:home")],
        ]),
    )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm:bc_seg:"))
async def cb_bc_seg(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    seg = callback.data.split(":")[2]
    await state.set_state(BroadcastState.waiting_post)
    await state.update_data(segment=seg)
    await callback.message.edit_text(
        "✍️ Отправь пост для рассылки (текст, фото, видео или кружок).\n\n"
        "<i>Для отмены нажми /admin</i>",
        parse_mode="HTML",
    )
    await callback.answer()


@admin_router.message(BroadcastState.waiting_post)
async def msg_bc_post(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    await state.update_data(from_chat_id=message.chat.id, message_id=message.message_id)
    await state.set_state(BroadcastState.waiting_button)
    await message.answer(
        "🔗 Отправь URL-кнопку в формате:\n<code>Текст кнопки | https://t.me/...</code>\n\nИли нажми «Без кнопки»:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="➡️ Без кнопки", callback_data="adm:bc_skip_btn")]
        ]),
    )


async def show_bc_preview(target_msg: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    markup = None
    if data.get("btn_text") and data.get("btn_url"):
        markup = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=data["btn_text"], url=data["btn_url"])]
        ])

    try:
        await target_msg.answer("👁 <b>Предпросмотр поста:</b>", parse_mode="HTML")
        await bot.copy_message(
            chat_id=target_msg.chat.id,
            from_chat_id=data["from_chat_id"],
            message_id=data["message_id"],
            reply_markup=markup,
        )
    except Exception as e:
        await state.clear()
        await target_msg.answer(
            f"❌ Telegram отклонил этот пост с кнопкой: <code>{e}</code>\nПопробуй заново через /admin.",
            parse_mode="HTML",
        )
        return

    await state.set_state(BroadcastState.confirm)
    await target_msg.answer(
        "🚀 Всё выглядит отлично. Запускаем рассылку?",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Запустить рассылку", callback_data="adm:bc_send")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="adm:home")],
        ]),
    )


@admin_router.callback_query(BroadcastState.waiting_button, F.data == "adm:bc_skip_btn")
async def cb_bc_skip_btn(callback: CallbackQuery, state: FSMContext, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    await state.update_data(btn_text=None, btn_url=None)
    await callback.answer()
    await show_bc_preview(callback.message, state, bot)


@admin_router.message(BroadcastState.waiting_button)
async def msg_bc_btn(message: Message, state: FSMContext, bot: Bot):
    if not is_admin(message.from_user.id):
        return
    raw = (message.text or "").strip()
    if "|" not in raw:
        await message.answer("❌ Неверный формат. Используй: <code>Текст | https://...</code>", parse_mode="HTML")
        return
    btn_text, btn_url = [x.strip() for x in raw.split("|", 1)]
    if not btn_text or not btn_url.startswith(("http://", "https://")):
        await message.answer("❌ Ссылка в кнопке обязательно должна начинаться с <code>https://</code> или <code>http://</code>!", parse_mode="HTML")
        return

    await state.update_data(btn_text=btn_text, btn_url=btn_url)
    await show_bc_preview(message, state, bot)


async def run_broadcast_task(bot: Bot, admin_chat_id: int, data: dict, user_ids: list[int]):
    markup = None
    if data.get("btn_text") and data.get("btn_url"):
        markup = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=data["btn_text"], url=data["btn_url"])]
        ])

    sent, blocked, failed = 0, 0, 0
    last_error = ""

    for uid in user_ids:
        try:
            await bot.copy_message(
                chat_id=uid,
                from_chat_id=data["from_chat_id"],
                message_id=data["message_id"],
                reply_markup=markup,
            )
            sent += 1
        except TelegramForbiddenError:
            blocked += 1
        except Exception as e:
            failed += 1
            last_error = str(e)
            logger.error(f"Broadcast error for {uid}: {e}")
        await asyncio.sleep(0.05)

    report = (
        f"✅ <b>Рассылка завершена!</b>\n\n"
        f"📬 Доставлено: <b>{sent}</b>\n"
        f"🚫 Заблокировали бота: <b>{blocked}</b>\n"
        f"⚠️ Ошибок отправки: <b>{failed}</b>"
    )
    if last_error:
        report += f"\n\nПричина ошибки: <code>{last_error}</code>"

    await bot.send_message(chat_id=admin_chat_id, text=report, parse_mode="HTML")


@admin_router.callback_query(BroadcastState.confirm, F.data == "adm:bc_send")
async def cb_bc_send(callback: CallbackQuery, state: FSMContext, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    data = await state.get_data()
    await state.clear()

    seg = data["segment"]
    async with async_session() as session:
        q = select(User.tg_id).where(User.is_banned.is_not(True))
        if seg in ("ru", "uz"):
            q = q.where(User.language == seg)
        res = await session.execute(q)
        user_ids = list(res.scalars().all())

    if not user_ids:
        await callback.message.edit_text("⚠️ В выбранном сегменте нет пользователей для рассылки.")
        await callback.answer()
        return

    await callback.message.edit_text(f"⏳ Рассылка запущена на <b>{len(user_ids)}</b> пользователей...", parse_mode="HTML")
    await callback.answer()

    asyncio.create_task(run_broadcast_task(bot, callback.message.chat.id, data, user_ids))


# --- Настройки цен Stars ---

@admin_router.callback_query(F.data == "adm:prices")
async def cb_adm_prices(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    async with async_session() as session:
        santa = await get_setting(session, "santa_price_stars")
        unlock = await get_setting(session, "unlock_price_stars")

    await callback.message.edit_text(
        f"⚙️ <b>Текущие цены в Telegram Stars:</b>\n\n"
        f"🎅 Режим «Тайный Санта»: <b>{santa} ⭐</b>\n"
        f"🔓 Открыть ответы друга: <b>{unlock} ⭐</b>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✏️ Изменить цену Тайного Санты", callback_data="adm:set_santa")],
            [InlineKeyboardButton(text="✏️ Изменить цену открытия ответов", callback_data="adm:set_unlock")],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="adm:home")],
        ]),
    )
    await callback.answer()


@admin_router.callback_query(F.data == "adm:set_santa")
async def cb_set_santa(callback: CallbackQuery, state: FSMContext):
    await state.set_state(PriceState.waiting_santa_price)
    await callback.message.edit_text("Введи новую цену «Тайного Санты» в Stars (целое число, например <code>10</code>):", parse_mode="HTML")
    await callback.answer()


@admin_router.message(PriceState.waiting_santa_price)
async def msg_set_santa(message: Message, state: FSMContext):
    raw = (message.text or "").strip()
    if not raw.isdigit() or int(raw) < 1:
        await message.answer("❌ Введи число больше 0:")
        return
    async with async_session() as session:
        await set_setting(session, "santa_price_stars", raw)
    await state.clear()
    await message.answer(f"✅ Цена «Тайного Санты» обновлена: <b>{raw} ⭐</b>", parse_mode="HTML")


@admin_router.callback_query(F.data == "adm:set_unlock")
async def cb_set_unlock(callback: CallbackQuery, state: FSMContext):
    await state.set_state(PriceState.waiting_unlock_price)
    await callback.message.edit_text("Введи новую цену открытия ответов в Stars (целое число, например <code>15</code>):", parse_mode="HTML")
    await callback.answer()


@admin_router.message(PriceState.waiting_unlock_price)
async def msg_set_unlock(message: Message, state: FSMContext):
    raw = (message.text or "").strip()
    if not raw.isdigit() or int(raw) < 1:
        await message.answer("❌ Введи число больше 0:")
        return
    async with async_session() as session:
        await set_setting(session, "unlock_price_stars", raw)
    await state.clear()
    await message.answer(f"✅ Цена открытия ответов обновлена: <b>{raw} ⭐</b>", parse_mode="HTML")


# --- Экспорт ID пользователей ---

@admin_router.callback_query(F.data == "adm:export")
async def cb_adm_export(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    async with async_session() as session:
        res = await session.execute(select(User.tg_id))
        ids = [str(uid) for uid in res.scalars().all()]

    content = "\n".join(ids).encode("utf-8")
    doc = BufferedInputFile(content, filename="sinov27_users.txt")
    await callback.message.answer_document(doc, caption=f"📥 Выгружено ID: {len(ids)}")
    await callback.answer()