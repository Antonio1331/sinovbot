import random
import secrets
from urllib.parse import quote
from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQuery,
    InlineQueryResultArticle,
    InputTextMessageContent,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
)
from sqlalchemy import desc, func, select

from database import async_session, get_setting, set_setting
from locales import t
from models import Attempt, Quiz, SponsorChannel, SubLog, User
from presets import PRESET_QUESTIONS
from stickers import send_ny_sticker

router = Router()


class RegState(StatesGroup):
    waiting_name = State()


class SettingsState(StatesGroup):
    waiting_new_name = State()


class CreateQuizState(StatesGroup):
    answering = State()


class PlayQuizState(StatesGroup):
    answering = State()


# --- Клавиатуры и ссылки ---

def lang_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🇺🇿 O‘zbekcha", callback_data="lang:uz"),
            InlineKeyboardButton(text="🇷🇺 Русский", callback_data="lang:ru"),
        ]
    ])


def main_menu_kb(lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t(lang, "btn_create"), callback_data="menu:create")],
        [InlineKeyboardButton(text=t(lang, "btn_my_quizzes"), callback_data="menu:my")],
        [InlineKeyboardButton(text=t(lang, "btn_settings"), callback_data="menu:settings")],
    ])


def options_kb(opts: list[str], prefix: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=opt, callback_data=f"{prefix}:{idx}")]
        for idx, opt in enumerate(opts)
    ])


def make_share_url(link: str, lang: str) -> str:
    text = t(lang, "share_text")
    return f"https://t.me/share/url?url={quote(link)}&text={quote(text)}"


# --- Вспомогательные функции ---

async def get_or_create_user(tg_user) -> User:
    async with async_session() as session:
        res = await session.execute(select(User).where(User.tg_id == tg_user.id))
        user = res.scalar_one_or_none()
        if not user:
            default_lang = "uz" if (tg_user.language_code or "").startswith("uz") else "ru"
            user = User(
                tg_id=tg_user.id,
                username=tg_user.username,
                display_name=(tg_user.first_name or "Player")[:25],
                language=default_lang,
                is_registered=False,
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)
        return user


async def start_quiz_intro(message: Message, bot: Bot, user: User, slug: str) -> None:
    async with async_session() as session:
        res = await session.execute(select(Quiz).where(Quiz.slug == slug))
        quiz = res.scalar_one_or_none()
        if not quiz:
            await message.answer(t(user.language, "quiz_not_found"), reply_markup=main_menu_kb(user.language))
            return

        bot_info = await bot.get_me()
        link = f"https://t.me/{bot_info.username}?start=q_{slug}"

        if quiz.creator_id == user.tg_id:
            await message.answer(
                t(user.language, "own_quiz_warn", link=link),
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text=t(user.language, "btn_share_inline"), url=make_share_url(link, user.language))],
                    [InlineKeyboardButton(text=t(user.language, "btn_back_menu"), callback_data="menu:home")],
                ]),
            )
            return

        c_res = await session.execute(select(User).where(User.tg_id == quiz.creator_id))
        creator = c_res.scalar_one_or_none()
        creator_name = creator.display_name if creator else "Friend"
        santa_price = await get_setting(session, "santa_price_stars")

        await send_ny_sticker(bot, message.chat.id, index=1)
        await message.answer(
            t(user.language, "play_intro", creator=creator_name, total=len(quiz.questions)),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text=t(user.language, "btn_play_normal"), callback_data=f"play_norm:{slug}")],
                [InlineKeyboardButton(text=t(user.language, "btn_play_santa", price=santa_price), callback_data=f"buy_santa:{slug}")],
            ]),
        )


# --- /start и Регистрация ---

@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject, state: FSMContext, bot: Bot):
    await state.clear()
    user = await get_or_create_user(message.from_user)
    if user.is_banned:
        return

    pending_slug = None
    if command.args and command.args.startswith("q_"):
        pending_slug = command.args[2:].strip()

    if not user.is_registered:
        await state.update_data(pending_slug=pending_slug)
        await send_ny_sticker(bot, message.chat.id, index=0)
        await message.answer(t("ru", "choose_lang"), parse_mode="HTML", reply_markup=lang_kb())
        return

    if pending_slug:
        await start_quiz_intro(message, bot, user, pending_slug)
        return

    await send_ny_sticker(bot, message.chat.id, index=0)
    await message.answer(
        t(user.language, "menu", name=user.display_name),
        parse_mode="HTML",
        reply_markup=main_menu_kb(user.language),
    )


@router.callback_query(F.data.startswith("lang:"))
async def cb_choose_lang(callback: CallbackQuery, state: FSMContext):
    lang = callback.data.split(":")[1]
    async with async_session() as session:
        res = await session.execute(select(User).where(User.tg_id == callback.from_user.id))
        user = res.scalar_one()
        user.language = lang
        await session.commit()

    await state.set_state(RegState.waiting_name)
    tg_name = (callback.from_user.first_name or "Player")[:25]
    await callback.message.edit_text(
        t(lang, "ask_name"),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=t(lang, "use_tg_name", name=tg_name), callback_data="reg_name_tg")]
        ]),
    )
    await callback.answer()


@router.callback_query(RegState.waiting_name, F.data == "reg_name_tg")
async def cb_reg_use_tg_name(callback: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()
    pending_slug = data.get("pending_slug")
    tg_name = (callback.from_user.first_name or "Player")[:25]

    async with async_session() as session:
        res = await session.execute(select(User).where(User.tg_id == callback.from_user.id))
        user = res.scalar_one()
        user.display_name = tg_name
        user.is_registered = True
        await session.commit()

    await state.clear()
    await callback.message.delete()
    if pending_slug:
        await start_quiz_intro(callback.message, bot, user, pending_slug)
    else:
        await callback.message.answer(
            t(user.language, "menu", name=user.display_name),
            parse_mode="HTML",
            reply_markup=main_menu_kb(user.language),
        )
    await callback.answer()


@router.message(RegState.waiting_name)
async def msg_reg_name(message: Message, state: FSMContext, bot: Bot):
    user = await get_or_create_user(message.from_user)
    raw = (message.text or "").strip()
    if not raw or len(raw) > 25:
        await message.answer(t(user.language, "name_too_long"))
        return

    data = await state.get_data()
    pending_slug = data.get("pending_slug")

    async with async_session() as session:
        res = await session.execute(select(User).where(User.tg_id == message.from_user.id))
        db_user = res.scalar_one()
        db_user.display_name = raw
        db_user.is_registered = True
        await session.commit()

    await state.clear()
    if pending_slug:
        await start_quiz_intro(message, bot, db_user, pending_slug)
    else:
        await message.answer(
            t(db_user.language, "menu", name=db_user.display_name),
            parse_mode="HTML",
            reply_markup=main_menu_kb(db_user.language),
        )


# --- Главное меню и Настройки ---

@router.callback_query(F.data == "menu:home")
async def cb_menu_home(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    user = await get_or_create_user(callback.from_user)
    await callback.message.edit_text(
        t(user.language, "menu", name=user.display_name),
        parse_mode="HTML",
        reply_markup=main_menu_kb(user.language),
    )
    await callback.answer()


@router.message(Command("settings"))
async def cmd_settings(message: Message, state: FSMContext):
    await state.clear()
    user = await get_or_create_user(message.from_user)
    await message.answer(
        t(user.language, "settings_text", name=user.display_name),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=t(user.language, "btn_switch_lang"), callback_data="set_switch_lang")],
            [InlineKeyboardButton(text=t(user.language, "btn_change_name"), callback_data="set_change_name")],
            [InlineKeyboardButton(text=t(user.language, "btn_back_menu"), callback_data="menu:home")],
        ]),
    )


@router.callback_query(F.data == "menu:settings")
async def cb_settings(callback: CallbackQuery):
    user = await get_or_create_user(callback.from_user)
    await callback.message.edit_text(
        t(user.language, "settings_text", name=user.display_name),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=t(user.language, "btn_switch_lang"), callback_data="set_switch_lang")],
            [InlineKeyboardButton(text=t(user.language, "btn_change_name"), callback_data="set_change_name")],
            [InlineKeyboardButton(text=t(user.language, "btn_back_menu"), callback_data="menu:home")],
        ]),
    )
    await callback.answer()


@router.callback_query(F.data == "set_switch_lang")
async def cb_switch_lang(callback: CallbackQuery):
    async with async_session() as session:
        res = await session.execute(select(User).where(User.tg_id == callback.from_user.id))
        user = res.scalar_one()
        user.language = "uz" if user.language == "ru" else "ru"
        await session.commit()

    await callback.message.edit_text(
        t(user.language, "settings_text", name=user.display_name),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=t(user.language, "btn_switch_lang"), callback_data="set_switch_lang")],
            [InlineKeyboardButton(text=t(user.language, "btn_change_name"), callback_data="set_change_name")],
            [InlineKeyboardButton(text=t(user.language, "btn_back_menu"), callback_data="menu:home")],
        ]),
    )
    await callback.answer()


@router.callback_query(F.data == "set_change_name")
async def cb_change_name(callback: CallbackQuery, state: FSMContext):
    user = await get_or_create_user(callback.from_user)
    await state.set_state(SettingsState.waiting_new_name)
    await callback.message.edit_text(t(user.language, "ask_name"), parse_mode="HTML")
    await callback.answer()


@router.message(SettingsState.waiting_new_name)
async def msg_new_name(message: Message, state: FSMContext):
    user = await get_or_create_user(message.from_user)
    raw = (message.text or "").strip()
    if not raw or len(raw) > 25:
        await message.answer(t(user.language, "name_too_long"))
        return

    async with async_session() as session:
        res = await session.execute(select(User).where(User.tg_id == message.from_user.id))
        db_user = res.scalar_one()
        db_user.display_name = raw
        await session.commit()

    await state.clear()
    await message.answer(
        t(db_user.language, "name_updated", name=raw),
        parse_mode="HTML",
        reply_markup=main_menu_kb(db_user.language),
    )


# --- Создание теста (10, 15, 20 вопросов из 4 вариантов) ---

@router.callback_query(F.data == "menu:create")
async def cb_menu_create(callback: CallbackQuery):
    user = await get_or_create_user(callback.from_user)
    await callback.message.edit_text(
        t(user.language, "choose_length"),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=t(user.language, "len_10"), callback_data="new_len:10")],
            [InlineKeyboardButton(text=t(user.language, "len_15"), callback_data="new_len:15")],
            [InlineKeyboardButton(text=t(user.language, "len_20"), callback_data="new_len:20")],
            [InlineKeyboardButton(text=t(user.language, "btn_back_menu"), callback_data="menu:home")],
        ]),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("new_len:"))
async def cb_choose_len(callback: CallbackQuery, state: FSMContext):
    length = int(callback.data.split(":")[1])
    if length not in (10, 15, 20):
        return
    user = await get_or_create_user(callback.from_user)
    pool = PRESET_QUESTIONS[user.language]
    selected = random.sample(pool, k=length)
    questions = [{"q": item["q"], "opts": list(item["opts"]), "ans": 0} for item in selected]

    await state.set_state(CreateQuizState.answering)
    await state.update_data(questions=questions, idx=0, lang=user.language)

    q0 = questions[0]
    await callback.message.edit_text(
        t(user.language, "create_step", curr=1, total=length, question=q0["q"]),
        parse_mode="HTML",
        reply_markup=options_kb(q0["opts"], "c_ans"),
    )
    await callback.answer()


@router.callback_query(CreateQuizState.answering, F.data.startswith("c_ans:"))
async def cb_create_answer(callback: CallbackQuery, state: FSMContext, bot: Bot):
    ans_idx = int(callback.data.split(":")[1])
    data = await state.get_data()
    questions: list[dict] = data["questions"]
    idx: int = data["idx"]
    lang: str = data["lang"]

    questions[idx]["ans"] = ans_idx
    next_idx = idx + 1

    if next_idx < len(questions):
        await state.update_data(questions=questions, idx=next_idx)
        q_next = questions[next_idx]
        await callback.message.edit_text(
            t(lang, "create_step", curr=next_idx + 1, total=len(questions), question=q_next["q"]),
            parse_mode="HTML",
            reply_markup=options_kb(q_next["opts"], "c_ans"),
        )
        await callback.answer()
        return

    slug = secrets.token_urlsafe(6)[:8]
    async with async_session() as session:
        quiz = Quiz(
            slug=slug,
            creator_id=callback.from_user.id,
            language=lang,
            questions=questions,
        )
        session.add(quiz)
        await session.commit()

    await state.clear()
    bot_info = await bot.get_me()
    link = f"https://t.me/{bot_info.username}?start=q_{slug}"

    await send_ny_sticker(bot, callback.message.chat.id, index=2)
    await callback.message.edit_text(
        t(lang, "quiz_created", total=len(questions), link=link),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=t(lang, "btn_share_inline"), url=make_share_url(link, lang))],
            [InlineKeyboardButton(text=t(lang, "btn_back_menu"), callback_data="menu:home")],
        ]),
    )
    await callback.answer()


# --- Прохождение теста другом ---

async def begin_play(callback: CallbackQuery, state: FSMContext, slug: str, is_anonymous: bool):
    user = await get_or_create_user(callback.from_user)
    async with async_session() as session:
        res = await session.execute(select(Quiz).where(Quiz.slug == slug))
        quiz = res.scalar_one_or_none()
        if not quiz:
            await callback.message.edit_text(t(user.language, "quiz_not_found"))
            return

    await state.set_state(PlayQuizState.answering)
    await state.update_data(
        quiz_id=quiz.id,
        slug=slug,
        questions=quiz.questions,
        idx=0,
        user_answers=[],
        is_anonymous=is_anonymous,
        lang=user.language,
    )
    q0 = quiz.questions[0]
    await callback.message.edit_text(
        t(user.language, "play_step", curr=1, total=len(quiz.questions), question=q0["q"]),
        parse_mode="HTML",
        reply_markup=options_kb(q0["opts"], "p_ans"),
    )


@router.callback_query(F.data.startswith("play_norm:"))
async def cb_play_normal(callback: CallbackQuery, state: FSMContext):
    slug = callback.data.split(":")[1]
    await begin_play(callback, state, slug, is_anonymous=False)
    await callback.answer()


@router.callback_query(F.data.startswith("buy_santa:"))
async def cb_buy_santa(callback: CallbackQuery, bot: Bot):
    slug = callback.data.split(":")[1]
    user = await get_or_create_user(callback.from_user)
    async with async_session() as session:
        price = int(await get_setting(session, "santa_price_stars"))

    await bot.send_invoice(
        chat_id=callback.from_user.id,
        title=t(user.language, "inv_santa_title"),
        description=t(user.language, "inv_santa_desc"),
        payload=f"santa:{slug}",
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label="Secret Santa", amount=price)],
    )
    await callback.answer()


@router.callback_query(PlayQuizState.answering, F.data.startswith("p_ans:"))
async def cb_play_answer(callback: CallbackQuery, state: FSMContext, bot: Bot):
    ans_idx = int(callback.data.split(":")[1])
    data = await state.get_data()
    questions: list[dict] = data["questions"]
    idx: int = data["idx"]
    user_answers: list[int] = data["user_answers"]
    lang: str = data["lang"]

    user_answers.append(ans_idx)
    next_idx = idx + 1

    if next_idx < len(questions):
        await state.update_data(idx=next_idx, user_answers=user_answers)
        q_next = questions[next_idx]
        await callback.message.edit_text(
            t(lang, "play_step", curr=next_idx + 1, total=len(questions), question=q_next["q"]),
            parse_mode="HTML",
            reply_markup=options_kb(q_next["opts"], "p_ans"),
        )
        await callback.answer()
        return

    score = sum(1 for q, u_ans in zip(questions, user_answers) if q["ans"] == u_ans)
    total = len(questions)
    player = await get_or_create_user(callback.from_user)

    async with async_session() as session:
        attempt = Attempt(
            quiz_id=data["quiz_id"],
            player_id=player.tg_id,
            player_name=player.display_name,
            score=score,
            total=total,
            answers=user_answers,
            is_anonymous=data["is_anonymous"],
            details_unlocked=False,
        )
        session.add(attempt)
        await session.commit()
        await session.refresh(attempt)

    await state.clear()
    await finalize_attempt_view(callback.message, bot, player, attempt.id, notify_author=True)
    await callback.answer()


async def get_unsubscribed_channels(bot: Bot, user_id: int) -> list[SponsorChannel]:
    async with async_session() as session:
        enabled = await get_setting(session, "sub_check_enabled")
        if enabled != "1":
            return []
        res = await session.execute(select(SponsorChannel).where(SponsorChannel.is_active == True))
        channels = res.scalars().all()

        missing = []
        for ch in channels:
            try:
                member = await bot.get_chat_member(chat_id=ch.chat_id, user_id=user_id)
                is_sub = member.status in (
                    ChatMemberStatus.MEMBER,
                    ChatMemberStatus.ADMINISTRATOR,
                    ChatMemberStatus.CREATOR,
                )
            except Exception:
                is_sub = True

            if is_sub:
                log_q = await session.execute(
                    select(SubLog).where(SubLog.user_id == user_id, SubLog.channel_id == ch.id)
                )
                if not log_q.scalar_one_or_none():
                    session.add(SubLog(user_id=user_id, channel_id=ch.id))
                    ch.current_subs += 1
                    if ch.target_subs > 0 and ch.current_subs >= ch.target_subs:
                        ch.is_active = False
            else:
                missing.append(ch)
        await session.commit()
        return missing


async def finalize_attempt_view(message: Message, bot: Bot, player: User, attempt_id: int, notify_author: bool):
    missing = await get_unsubscribed_channels(bot, player.tg_id)
    if missing:
        buttons = [[InlineKeyboardButton(text=f"📢 {ch.title}", url=ch.invite_link)] for ch in missing]
        buttons.append([InlineKeyboardButton(text=t(player.language, "btn_check_sub"), callback_data=f"check_sub:{attempt_id}")])
        await message.edit_text(
            t(player.language, "sub_gate_title"),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )
        return

    async with async_session() as session:
        attempt = await session.get(Attempt, attempt_id)
        quiz = await session.get(Quiz, attempt.quiz_id)
        c_res = await session.execute(select(User).where(User.tg_id == quiz.creator_id))
        creator = c_res.scalar_one_or_none()
        unlock_price = await get_setting(session, "unlock_price_stars")

    creator_name = creator.display_name if creator else "Friend"
    percent = round((attempt.score / attempt.total) * 100)

    await send_ny_sticker(bot, message.chat.id, index=3)
    await message.edit_text(
        t(player.language, "play_finished", creator=creator_name, score=attempt.score, total=attempt.total, percent=percent),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=t(player.language, "btn_create"), callback_data="menu:create")],
            [InlineKeyboardButton(text=t(player.language, "btn_back_menu"), callback_data="menu:home")],
        ]),
    )

    if notify_author and creator:
        c_lang = creator.language
        shown_player = t(c_lang, "santa_name") if attempt.is_anonymous else attempt.player_name
        try:
            await bot.send_message(
                chat_id=creator.tg_id,
                text=t(c_lang, "notify_creator", player=shown_player, score=attempt.score, total=attempt.total, percent=percent),
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text=t(c_lang, "btn_unlock_stars", price=unlock_price), callback_data=f"buy_unlock:{attempt.id}")]
                ]),
            )
        except Exception:
            pass


@router.callback_query(F.data.startswith("check_sub:"))
async def cb_check_sub(callback: CallbackQuery, bot: Bot):
    attempt_id = int(callback.data.split(":")[1])
    player = await get_or_create_user(callback.from_user)
    missing = await get_unsubscribed_channels(bot, player.tg_id)
    if missing:
        await callback.answer(t(player.language, "sub_not_yet"), show_alert=True)
        return
    await finalize_attempt_view(callback.message, bot, player, attempt_id, notify_author=True)
    await callback.answer()


# --- Оплата в Telegram Stars (XTR) и Детализация ответов ---

@router.callback_query(F.data.startswith("buy_unlock:"))
async def cb_buy_unlock(callback: CallbackQuery, bot: Bot):
    attempt_id = int(callback.data.split(":")[1])
    user = await get_or_create_user(callback.from_user)

    async with async_session() as session:
        attempt = await session.get(Attempt, attempt_id)
        if attempt and attempt.details_unlocked:
            await send_attempt_details(callback.message, user.language, attempt_id)
            await callback.answer()
            return
        price = int(await get_setting(session, "unlock_price_stars"))

    await bot.send_invoice(
        chat_id=callback.from_user.id,
        title=t(user.language, "inv_unlock_title"),
        description=t(user.language, "inv_unlock_desc"),
        payload=f"unlock:{attempt_id}",
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label="Unlock Answers", amount=price)],
    )
    await callback.answer()


@router.pre_checkout_query()
async def on_pre_checkout(query: PreCheckoutQuery):
    await query.answer(ok=True)


@router.message(F.successful_payment)
async def on_successful_payment(message: Message, state: FSMContext, bot: Bot):
    payment = message.successful_payment
    payload = payment.invoice_payload
    user = await get_or_create_user(message.from_user)

    async with async_session() as session:
        earned = int(await get_setting(session, "total_stars_earned"))
        await set_setting(session, "total_stars_earned", str(earned + payment.total_amount))

    if payload.startswith("santa:"):
        slug = payload.split(":")[1]
        async with async_session() as session:
            res = await session.execute(select(Quiz).where(Quiz.slug == slug))
            quiz = res.scalar_one_or_none()
        if quiz:
            await state.set_state(PlayQuizState.answering)
            await state.update_data(
                quiz_id=quiz.id,
                slug=slug,
                questions=quiz.questions,
                idx=0,
                user_answers=[],
                is_anonymous=True,
                lang=user.language,
            )
            q0 = quiz.questions[0]
            await message.answer(
                t(user.language, "play_step", curr=1, total=len(quiz.questions), question=q0["q"]),
                parse_mode="HTML",
                reply_markup=options_kb(q0["opts"], "p_ans"),
            )

    elif payload.startswith("unlock:"):
        attempt_id = int(payload.split(":")[1])
        async with async_session() as session:
            attempt = await session.get(Attempt, attempt_id)
            if attempt:
                attempt.details_unlocked = True
                await session.commit()
        await send_attempt_details(message, user.language, attempt_id)


async def send_attempt_details(message: Message, lang: str, attempt_id: int):
    async with async_session() as session:
        attempt = await session.get(Attempt, attempt_id)
        quiz = await session.get(Quiz, attempt.quiz_id)

    shown_player = t(lang, "santa_name") if attempt.is_anonymous else attempt.player_name
    lines = [t(lang, "details_header", player=shown_player, score=attempt.score, total=attempt.total)]

    for i, (q, u_ans) in enumerate(zip(quiz.questions, attempt.answers), start=1):
        correct_idx = q["ans"]
        is_ok = u_ans == correct_idx
        mark = "✅" if is_ok else "❌"
        chosen_text = q["opts"][u_ans]
        right_text = q["opts"][correct_idx]
        if is_ok:
            lines.append(f"{i}. {mark} <b>{q['q']}</b>\n   └ {chosen_text}")
        else:
            lines.append(f"{i}. {mark} <b>{q['q']}</b>\n   └ {chosen_text} <i>(правильно: {right_text})</i>")

    back_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t(lang, "btn_back_my_quizzes"), callback_data=f"my_quiz:{quiz.id}")]
    ])

    full_text = "\n".join(lines)
    if len(full_text) > 4000:
        mid = len(lines) // 2
        await message.answer("\n".join(lines[:mid]), parse_mode="HTML")
        await message.answer("\n".join(lines[mid:]), parse_mode="HTML", reply_markup=back_kb)
    else:
        await message.answer(full_text, parse_mode="HTML", reply_markup=back_kb)


# --- Мои тесты и прохождения (интерактивный список) ---

@router.callback_query(F.data == "menu:my")
async def cb_my_quizzes(callback: CallbackQuery):
    user = await get_or_create_user(callback.from_user)

    async with async_session() as session:
        q_res = await session.execute(
            select(Quiz).where(Quiz.creator_id == user.tg_id).order_by(desc(Quiz.id)).limit(10)
        )
        quizzes = q_res.scalars().all()

        if not quizzes:
            await callback.message.edit_text(
                t(user.language, "my_quizzes_empty"),
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text=t(user.language, "btn_create"), callback_data="menu:create")],
                    [InlineKeyboardButton(text=t(user.language, "btn_back_menu"), callback_data="menu:home")],
                ]),
            )
            await callback.answer()
            return

        buttons = []
        for qz in quizzes:
            cnt = await session.scalar(select(func.count(Attempt.id)).where(Attempt.quiz_id == qz.id)) or 0
            btn_label = t(user.language, "quiz_item_btn", slug=qz.slug, total=len(qz.questions), count=cnt)
            buttons.append([InlineKeyboardButton(text=btn_label, callback_data=f"my_quiz:{qz.id}")])

    buttons.append([InlineKeyboardButton(text=t(user.language, "btn_back_menu"), callback_data="menu:home")])
    await callback.message.edit_text(
        t(user.language, "my_quizzes_list"),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("my_quiz:"))
async def cb_my_quiz_detail(callback: CallbackQuery, bot: Bot):
    quiz_id = int(callback.data.split(":")[1])
    user = await get_or_create_user(callback.from_user)
    bot_info = await bot.get_me()

    async with async_session() as session:
        qz = await session.get(Quiz, quiz_id)
        if not qz or qz.creator_id != user.tg_id:
            await callback.answer(t(user.language, "quiz_not_found"), show_alert=True)
            return

        a_res = await session.execute(
            select(Attempt).where(Attempt.quiz_id == qz.id).order_by(desc(Attempt.score), desc(Attempt.id)).limit(25)
        )
        attempts = a_res.scalars().all()
        unlock_price = await get_setting(session, "unlock_price_stars")

    link = f"https://t.me/{bot_info.username}?start=q_{qz.slug}"
    lines = [t(user.language, "quiz_card_header", slug=qz.slug, total=len(qz.questions), link=link, count=len(attempts))]
    buttons = [[InlineKeyboardButton(text=t(user.language, "btn_share_inline"), url=make_share_url(link, user.language))]]

    if attempts:
        for idx, att in enumerate(attempts, start=1):
            p_name = t(user.language, "santa_name") if att.is_anonymous else att.player_name
            pct = round((att.score / att.total) * 100)
            lines.append(f"{idx}. <b>{p_name}</b> — <b>{att.score}/{att.total}</b> ({pct}%)")

            if att.details_unlocked:
                buttons.append([InlineKeyboardButton(
                    text=f"📋 {p_name} ({att.score}/{att.total})",
                    callback_data=f"view_det:{att.id}"
                )])
            else:
                buttons.append([InlineKeyboardButton(
                    text=f"🔓 {p_name} ({att.score}/{att.total}) — {unlock_price} ⭐",
                    callback_data=f"buy_unlock:{att.id}"
                )])
    else:
        lines.append(t(user.language, "no_attempts_yet"))

    buttons.append([InlineKeyboardButton(text=t(user.language, "btn_back_my_quizzes"), callback_data="menu:my")])
    await callback.message.edit_text(
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("view_det:"))
async def cb_view_det(callback: CallbackQuery):
    attempt_id = int(callback.data.split(":")[1])
    user = await get_or_create_user(callback.from_user)
    await send_attempt_details(callback.message, user.language, attempt_id)
    await callback.answer()


# --- Inline-режим для пересылки друзьям ---

@router.inline_query()
async def on_inline_query(inline_query: InlineQuery, bot: Bot):
    query = inline_query.query.strip()
    if not query.startswith("q_"):
        return
    slug = query[2:]
    user = await get_or_create_user(inline_query.from_user)

    async with async_session() as session:
        res = await session.execute(select(Quiz).where(Quiz.slug == slug))
        quiz = res.scalar_one_or_none()
    if not quiz:
        return

    bot_info = await bot.get_me()
    link = f"https://t.me/{bot_info.username}?start=q_{slug}"

    result = InlineQueryResultArticle(
        id=slug,
        title=t(user.language, "inline_title"),
        description=t(user.language, "inline_desc"),
        input_message_content=InputTextMessageContent(
            message_text=t(user.language, "inline_msg", total=len(quiz.questions)),
            parse_mode="HTML",
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=t(user.language, "inline_btn"), url=link)]
        ]),
    )
    await inline_query.answer([result], cache_time=5, is_personal=True)