import os
import json
import logging
from datetime import datetime, date, timedelta
from typing import Dict, List, Tuple
from aiogram import Bot, Dispatcher, Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, User
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.exceptions import TelegramBadRequest
from aiogram.enums import ParseMode

# ==================== КОНФИГУРАЦИЯ ====================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# Имена файлов
ADMIN_FILE = "admin.txt"
BREAD_FILE = "bread.txt"
SLOTS_FILE = "slots.json"  # Автогенерация — не редактировать вручную
ORDERS_FILE = "orders.json"  # Автогенерация — не редактировать вручную


# ==================== ЗАГРУЗКА КОНФИГУРАЦИИ ====================

def load_admin_config() -> Dict:
    """Загрузка токена и админов из admin.txt"""
    config = {"BOT_TOKEN": "", "ADMIN_IDS": []}

    if not os.path.exists(ADMIN_FILE):
        raise FileNotFoundError(f"Файл {ADMIN_FILE} не найден. Создайте его по инструкции.")

    try:
        with open(ADMIN_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    key, value = line.split("=", 1)
                    key, value = key.strip(), value.strip()
                    if key == "BOT_TOKEN":
                        config["BOT_TOKEN"] = value
                    elif key == "ADMIN_IDS":
                        config["ADMIN_IDS"] = [
                            int(x.strip()) for x in value.split(",")
                            if x.strip().isdigit()
                        ]

        if not config["BOT_TOKEN"]:
            raise ValueError("BOT_TOKEN не указан в admin.txt")
        if not config["ADMIN_IDS"]:
            raise ValueError("ADMIN_IDS не указаны в admin.txt")

        logger.info(f"Загружены админы: {config['ADMIN_IDS']}")
        return config

    except Exception as e:
        logger.error(f"Ошибка загрузки {ADMIN_FILE}: {e}")
        raise


def load_bread_catalog() -> List[Tuple[str, int]]:
    """Загрузка каталога из bread.txt с защитой от ошибок"""
    if not os.path.exists(BREAD_FILE):
        logger.warning(f"Файл {BREAD_FILE} не найден. Создаю пример...")
        with open(BREAD_FILE, "w", encoding="utf-8") as f:
            f.write("Камут на закваске;450\nРжаной с тмином;380\n")
        return [("Камут на закваске", 450), ("Ржаной с тмином", 380)]

    catalog = []
    try:
        with open(BREAD_FILE, "r", encoding="utf-8") as f:
            for line_num, line in enumerate(f, 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if ";" not in line:
                    logger.warning(f"{BREAD_FILE}:{line_num} — пропущена строка без ';': {line}")
                    continue

                name, price_str = line.split(";", 1)
                name = name.strip()
                price_str = price_str.strip()

                if len(name) == 0 or len(name) > 64:
                    logger.warning(f"{BREAD_FILE}:{line_num} — название слишком длинное: '{name}'")
                    continue
                if not price_str.isdigit() or int(price_str) <= 0:
                    logger.warning(f"{BREAD_FILE}:{line_num} — некорректная цена: '{price_str}'")
                    continue

                catalog.append((name, int(price_str)))

        if not catalog:
            logger.warning(f"{BREAD_FILE} пуст. Использую пример.")
            return [("Камут на закваске", 450), ("Ржаной с тмином", 380)]

        return catalog

    except Exception as e:
        logger.error(f"Ошибка загрузки {BREAD_FILE}: {e}")
        return [("Камут на закваске", 450), ("Ржаной с тмином", 380)]


def load_slots() -> Dict[str, Dict[str, int]]:
    """Загрузка слотов (автогенерация при отсутствии файла)"""
    if not os.path.exists(SLOTS_FILE):
        save_slots({})
        return {}

    try:
        with open(SLOTS_FILE, "r", encoding="utf-8") as f:
            slots = json.load(f)

        # Очистка от прошедших дат
        today = date.today().isoformat()
        return {d: v for d, v in slots.items() if d >= today and isinstance(v, dict)}

    except Exception as e:
        logger.error(f"Ошибка загрузки {SLOTS_FILE}: {e}")
        return {}


def save_slots(slots: Dict[str, Dict[str, int]]):
    """Сохранение слотов"""
    try:
        today = date.today().isoformat()
        slots = {d: v for d, v in slots.items() if d >= today}
        with open(SLOTS_FILE, "w", encoding="utf-8") as f:
            json.dump(slots, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error(f"Ошибка сохранения {SLOTS_FILE}: {e}")


def load_orders() -> Dict[str, dict]:
    """Загрузка заказов (автогенерация при отсутствии файла)"""
    if not os.path.exists(ORDERS_FILE):
        return {}

    try:
        with open(ORDERS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"Ошибка загрузки {ORDERS_FILE}: {e}")
        return {}


def save_orders(orders: Dict[str, dict]):
    """Сохранение заказов"""
    try:
        with open(ORDERS_FILE, "w", encoding="utf-8") as f:
            json.dump(orders, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error(f"Ошибка сохранения {ORDERS_FILE}: {e}")


# ==================== FSM СОСТОЯНИЯ ====================

class UserStates(StatesGroup):
    choosing_date = State()
    choosing_bread = State()
    entering_quantity = State()
    in_cart = State()
    changing_quantity_select = State()
    changing_quantity_enter = State()


class AdminStates(StatesGroup):
    adding_slot_date = State()
    adding_slot_count = State()
    editing_slot_count = State()


# ==================== ХЕЛПЕРЫ ====================

def parse_european_date(date_str: str) -> str:
    """Преобразует дд-мм-гггг или дд.мм.гггг в ГГГГ-ММ-ДД"""
    date_str = date_str.strip().replace("/", ".").replace("-", ".")
    for fmt in ("%d.%m.%Y", "%d.%m.%y"):
        try:
            return datetime.strptime(date_str, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"Неверный формат даты: {date_str}. Используйте дд.мм.гггг")


def format_date_for_user(date_iso: str) -> str:
    """Преобразует ГГГГ-ММ-ДД в дд.мм.гггг для пользователя"""
    try:
        d = datetime.strptime(date_iso, "%Y-%m-%d")
        return d.strftime("%d.%m.%Y")
    except:
        return date_iso


def get_available_dates() -> List[str]:
    """Список доступных дат с местами (только будущие)"""
    slots = load_slots()
    today = date.today().isoformat()
    return sorted([
        d for d, s in slots.items()
        if d >= today and s.get("booked", 0) < s.get("total", 0)
    ])[:10]


def get_cart_text(cart: Dict[str, int], date_iso: str) -> str:
    """Текст корзины для пользователя"""
    slots = load_slots().get(date_iso, {"total": 0, "booked": 0})
    bread_catalog = {name: price for name, price in load_bread_catalog()}

    lines = [f"🍞 <b>Ваш заказ на {format_date_for_user(date_iso)}</b>", ""]

    total = 0
    for bread_name, qty in cart.items():
        price = bread_catalog.get(bread_name, 0)
        lines.append(f"• {bread_name} — {price} ₽ × {qty} шт = {price * qty} ₽")
        total += price * qty

    free = slots["total"] - slots["booked"]
    lines.append(f"\nСвободно мест: {free} из {slots['total']}")
    lines.append(f"<b>Итого: {total} ₽</b>")

    return "\n".join(lines)


def generate_order_id(user_id: int) -> str:
    """Генерация уникального ID заказа"""
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    return f"ORD{user_id}{timestamp}"


# ==================== ОСНОВНОЙ КОД БОТА ====================

config = load_admin_config()
bot = Bot(token=config["BOT_TOKEN"])
storage = MemoryStorage()
dp = Dispatcher(storage=storage)
router = Router()
admin_ids = set(config["ADMIN_IDS"])


def is_admin(user_id: int) -> bool:
    return user_id in admin_ids


# ==================== ПОЛЬЗОВАТЕЛЬСКИЙ ИНТЕРФЕЙС ====================

@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    dates = get_available_dates()

    if not dates:
        await message.answer(
            "🕗 Пока нет свободных дат для заказа.\n"
            "Загляните позже или напишите пекарю."
        )
        return

    kb = InlineKeyboardBuilder()
    slots = load_slots()
    for date_iso in dates:
        slot = slots[date_iso]
        free = slot["total"] - slot["booked"]
        kb.button(
            text=f"{format_date_for_user(date_iso)} ({free} мест)",
            callback_data=f"date_{date_iso}"
        )
    kb.adjust(1)

    await message.answer(
        "👋 Здравствуйте! Это домашняя пекарня на закваске.\n"
        "Выберите дату получения хлеба:",
        reply_markup=kb.as_markup()
    )
    await state.set_state(UserStates.choosing_date)


@router.callback_query(F.data.startswith("date_"))
async def choose_date(callback: CallbackQuery, state: FSMContext):
    date_iso = callback.data.split("_", 1)[1]
    slots = load_slots()

    if date_iso not in slots or slots[date_iso]["booked"] >= slots[date_iso]["total"]:
        await callback.answer("❌ На эту дату нет свободных мест", show_alert=True)
        return

    await state.update_data(chosen_date=date_iso, cart={})
    await show_bread_menu(callback.message, state)
    await callback.answer()


async def show_bread_menu(message: Message, state: FSMContext):
    data = await state.get_data()
    date_iso = data.get("chosen_date", "")

    kb = InlineKeyboardBuilder()
    for name, price in load_bread_catalog():
        kb.button(text=f"{name} — {price} ₽", callback_data=f"bread_{name}")
    kb.button(text="⬅️ Вернуться к выбору даты", callback_data="back_to_dates")
    kb.adjust(1)

    text = f"Выберите хлеб для заказа на {format_date_for_user(date_iso)}:"
    try:
        if isinstance(message, CallbackQuery):
            await message.message.edit_text(text, reply_markup=kb.as_markup())
        else:
            await message.answer(text, reply_markup=kb.as_markup())
    except TelegramBadRequest:
        await message.answer(text, reply_markup=kb.as_markup())

    await state.set_state(UserStates.choosing_bread)


@router.callback_query(F.data == "back_to_dates")
async def back_to_dates(callback: CallbackQuery, state: FSMContext):
    await cmd_start(callback.message, state)
    await callback.answer()


@router.callback_query(F.data.startswith("bread_"))
async def choose_bread(callback: CallbackQuery, state: FSMContext):
    bread_name = callback.data.split("_", 1)[1]
    await state.update_data(selected_bread=bread_name)

    await callback.message.edit_text(
        f"Сколько буханок «{bread_name}» хотите заказать?\n"
        "Введите число:"
    )
    await state.set_state(UserStates.entering_quantity)
    await callback.answer()


@router.message(UserStates.entering_quantity)
async def process_quantity(message: Message, state: FSMContext):
    data = await state.get_data()
    bread_name = data.get("selected_bread")
    date_iso = data.get("chosen_date")
    cart = data.get("cart", {})

    if not bread_name or not date_iso:
        await message.answer("❌ Ошибка данных. Начните заново /start")
        await state.clear()
        return

    if not message.text or not message.text.isdigit():
        await message.answer("Пожалуйста, введите число цифрами:")
        return

    qty = int(message.text)
    if qty <= 0:
        await message.answer("Количество должно быть больше 0. Сколько буханок?")
        return

    # Проверка свободных мест
    slots = load_slots()
    slot = slots.get(date_iso, {"total": 0, "booked": 0})
    current_booked = slot["booked"]
    cart_total = sum(cart.values())
    old_qty = cart.get(bread_name, 0)
    new_total = cart_total - old_qty + qty

    if new_total > slot["total"] - current_booked:
        free = slot["total"] - current_booked
        await message.answer(
            f"❌ На {format_date_for_user(date_iso)} доступно только {free} свободных мест.\n"
            f"Ваш заказ займёт {new_total} мест. Укажите меньшее количество:"
        )
        return

    # Обновление корзины
    cart[bread_name] = qty
    await state.update_data(cart=cart)
    await show_cart(message, state)


async def show_cart(message: Message, state: FSMContext):
    data = await state.get_data()
    cart = data.get("cart", {})
    date_iso = data.get("chosen_date")

    if not cart or not date_iso:
        await message.answer("Корзина пуста.")
        await show_bread_menu(message, state)
        return

    kb = InlineKeyboardBuilder()
    kb.button(text="➕ Добавить хлеб", callback_data="cart_add_bread")
    kb.button(text="✏️ Изменить заказ", callback_data="cart_change_menu")
    kb.button(text="✅ Готово", callback_data="cart_confirm")
    kb.adjust(1)

    text = get_cart_text(cart, date_iso)
    try:
        if isinstance(message, CallbackQuery):
            await message.message.edit_text(text, reply_markup=kb.as_markup(), parse_mode=ParseMode.HTML)
        else:
            await message.answer(text, reply_markup=kb.as_markup(), parse_mode=ParseMode.HTML)
    except TelegramBadRequest:
        await message.answer(text, reply_markup=kb.as_markup(), parse_mode=ParseMode.HTML)

    await state.set_state(UserStates.in_cart)


@router.callback_query(F.data == "cart_add_bread")
async def cart_add_bread(callback: CallbackQuery, state: FSMContext):
    await show_bread_menu(callback.message, state)
    await callback.answer()


@router.callback_query(F.data == "cart_change_menu")
async def cart_change_menu(callback: CallbackQuery, state: FSMContext):
    kb = InlineKeyboardBuilder()
    kb.button(text="🔄 Изменить количество", callback_data="cart_change_qty")
    kb.button(text="❌ Отмена", callback_data="cart_cancel_order")
    kb.button(text="⬅️ Назад в корзину", callback_data="back_to_cart")
    kb.adjust(1)

    await callback.message.edit_text(
        "Выберите действие:",
        reply_markup=kb.as_markup()
    )
    await callback.answer()


@router.callback_query(F.data == "cart_change_qty")
async def cart_change_qty_start(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    cart = data.get("cart", {})

    if not cart:
        await callback.answer("Корзина пуста", show_alert=True)
        return

    kb = InlineKeyboardBuilder()
    for bread_name in cart.keys():
        kb.button(text=bread_name, callback_data=f"changeqty_{bread_name}")
    kb.button(text="⬅️ Назад", callback_data="cart_change_menu")
    kb.adjust(1)

    await callback.message.edit_text(
        "Выберите хлеб, количество которого хотите изменить:",
        reply_markup=kb.as_markup()
    )
    await state.set_state(UserStates.changing_quantity_select)
    await callback.answer()


@router.callback_query(F.data.startswith("changeqty_"))
async def cart_change_qty_select(callback: CallbackQuery, state: FSMContext):
    bread_name = callback.data.split("_", 1)[1]
    await state.update_data(changing_bread=bread_name)

    await callback.message.edit_text(
        f"Укажите новое количество для «{bread_name}»:\n"
        f"(0 — чтобы удалить из заказа)"
    )
    await state.set_state(UserStates.changing_quantity_enter)
    await callback.answer()


@router.message(UserStates.changing_quantity_enter)
async def cart_change_qty_enter(message: Message, state: FSMContext):
    data = await state.get_data()
    bread_name = data.get("changing_bread")
    date_iso = data.get("chosen_date")
    cart = data.get("cart", {})

    if not bread_name or not date_iso:
        await message.answer("❌ Ошибка данных.")
        await show_cart(message, state)
        return

    if not message.text or not message.text.isdigit():
        await message.answer("Введите число цифрами:")
        return

    new_qty = int(message.text)
    if new_qty < 0:
        await message.answer("Количество не может быть отрицательным. Введите 0 для удаления:")
        return

    # Проверка мест
    slots = load_slots()
    slot = slots.get(date_iso, {"total": 0, "booked": 0})
    current_booked = slot["booked"]
    cart_total = sum(cart.values())
    old_qty = cart.get(bread_name, 0)
    new_total = cart_total - old_qty + new_qty

    if new_total > slot["total"] - current_booked:
        free = slot["total"] - current_booked
        await message.answer(
            f"❌ На {format_date_for_user(date_iso)} доступно только {free} мест.\n"
            f"Ваш заказ займёт {new_total} мест. Укажите меньшее количество:"
        )
        return

    # Обновление корзины
    if new_qty == 0:
        cart.pop(bread_name, None)
    else:
        cart[bread_name] = new_qty

    if not cart:
        await message.answer("Корзина пуста. Выберите дату:")
        await state.clear()
        await cmd_start(message, state)
        return

    await state.update_data(cart=cart)
    await show_cart(message, state)


@router.callback_query(F.data == "cart_cancel_order")
async def cart_cancel_order(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("❌ Заказ отменён")
    await cmd_start(callback.message, state)
    await callback.answer()


@router.callback_query(F.data == "back_to_cart")
async def back_to_cart(callback: CallbackQuery, state: FSMContext):
    await show_cart(callback.message, state)
    await callback.answer()


@router.callback_query(F.data == "cart_confirm")
async def cart_confirm(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    cart = data.get("cart", {})
    date_iso = data.get("chosen_date")
    user = callback.from_user

    if not cart or not date_iso:
        await callback.answer("Корзина пуста", show_alert=True)
        return

    # Финальная проверка
    slots = load_slots()
    slot = slots.get(date_iso)
    if not slot or sum(cart.values()) > slot["total"] - slot["booked"]:
        await callback.answer("❌ Нет свободных мест", show_alert=True)
        await cmd_start(callback.message, state)
        return

    # Создание заказа
    order_id = generate_order_id(user.id)
    bread_catalog = {name: price for name, price in load_bread_catalog()}
    total_price = sum(bread_catalog.get(name, 0) * qty for name, qty in cart.items())

    order = {
        "order_id": order_id,
        "user_id": user.id,
        "username": user.username,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "date": date_iso,
        "cart": cart,
        "total_price": total_price,
        "created_at": datetime.now().isoformat(),
        "status": "pending",
        "chat_id": callback.message.chat.id  # Для отправки уведомлений
    }

    # Сохранение
    orders = load_orders()
    orders[order_id] = order
    save_orders(orders)

    # Бронирование мест
    slot["booked"] += sum(cart.values())
    save_slots(slots)

    await state.clear()

    # Уведомление пользователя
    await callback.message.edit_text(
        f"🙏 Спасибо за заказ #{order_id}!\n"
        f"Дата получения: {format_date_for_user(date_iso)}\n\n"
        "Ваш заказ передан пекарю. Обычно подтверждение приходит в течение 2 часов. "
        "Следите за уведомлениями от бота! 🍞"
    )

    # Уведомление админа
    await notify_admin_new_order(order)
    await callback.answer()


async def notify_admin_new_order(order: dict):
    """Отправка заказа админу/в группу"""
    user_display = f"@{order['username']}" if order['username'] else (
            f"{order['first_name'] or ''} {order['last_name'] or ''}".strip() or f"ID{order['user_id']}"
    )

    bread_catalog = {name: price for name, price in load_bread_catalog()}
    cart_lines = []
    for name, qty in order["cart"].items():
        price = bread_catalog.get(name, 0)
        cart_lines.append(f"• {name} — {price} ₽ × {qty} шт = {price * qty} ₽")

    text = (
            f"🆕 <b>Новый заказ #{order['order_id']}</b>\n\n"
            f"Пользователь: {user_display}\n"
            f"Время заказа: {datetime.fromisoformat(order['created_at']).strftime('%d.%m.%Y %H:%M')}\n"
            f"Дата получения: {format_date_for_user(order['date'])}\n\n"
            f"Состав заказа:\n" + "\n".join(cart_lines) + f"\n\n"
                                                          f"<b>Итого: {order['total_price']} ₽</b>"
    )

    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Подтвердить", callback_data=f"admin_confirm_{order['order_id']}")
    kb.button(text="❌ Отменить", callback_data=f"admin_cancel_{order['order_id']}")
    kb.adjust(2)

    # Отправка всем админам + в группу (если бот там есть)
    sent = False
    for admin_id in admin_ids:
        try:
            await bot.send_message(
                chat_id=admin_id,
                text=text,
                reply_markup=kb.as_markup(),
                parse_mode=ParseMode.HTML
            )
            sent = True
        except Exception as e:
            logger.warning(f"Не удалось отправить админу {admin_id}: {e}")

    # Попытка отправить в группу (если бот добавлен)
    if not sent:
        try:
            await bot.send_message(
                chat_id=order["chat_id"],
                text=text,
                reply_markup=kb.as_markup(),
                parse_mode=ParseMode.HTML
            )
        except Exception as e:
            logger.warning(f"Не удалось отправить в чат {order['chat_id']}: {e}")


# ==================== АДМИН-ИНТЕРФЕЙС ====================

@router.message(Command("admin"))
async def cmd_admin(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("🔒 Только для администраторов пекарни")
        return

    kb = InlineKeyboardBuilder()
    kb.button(text="➕ Добавить слоты", callback_data="admin_add_slots")
    kb.button(text="📋 Активные слоты", callback_data="admin_list_slots")
    kb.adjust(1)

    await message.answer(
        "👩‍🍳 <b>Панель пекаря</b>\n"
        "Выберите действие:",
        reply_markup=kb.as_markup(),
        parse_mode=ParseMode.HTML
    )


@router.callback_query(F.data == "admin_add_slots")
async def admin_add_slots_date(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    await callback.message.edit_text(
        "📅 Укажите дату в формате <b>дд.мм.гггг</b>\n"
        "Пример: 25.02.2026"
    )
    await state.set_state(AdminStates.adding_slot_date)
    await callback.answer()


@router.message(AdminStates.adding_slot_date)
async def admin_add_slots_date_process(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("Нет доступа")
        await state.clear()
        return

    try:
        date_iso = parse_european_date(message.text)
        date_obj = datetime.strptime(date_iso, "%Y-%m-%d").date()

        if date_obj < date.today():
            await message.answer("Дата не может быть в прошлом. Укажите дату:")
            return
        if (date_obj - date.today()).days > 90:
            await message.answer("Максимум 90 дней вперёд. Укажите дату:")
            return

        await state.update_data(slot_date=date_iso)
        await message.answer(
            f"Хорошо, дата: {format_date_for_user(date_iso)}\n"
            "Сколько мест сделать доступными?"
        )
        await state.set_state(AdminStates.adding_slot_count)

    except ValueError as e:
        await message.answer(f"❌ {e}\nПопробуйте ещё раз (дд.мм.гггг):")


@router.message(AdminStates.adding_slot_count)
async def admin_add_slots_count_process(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("Нет доступа")
        await state.clear()
        return

    if not message.text or not message.text.isdigit():
        await message.answer("Введите число цифрами:")
        return

    count = int(message.text)
    if count <= 0 or count > 100:
        await message.answer("Количество должно быть от 1 до 100:")
        return

    data = await state.get_data()
    date_iso = data.get("slot_date")

    if not date_iso:
        await message.answer("Ошибка: потеряна дата. Начните заново /admin")
        await state.clear()
        return

    # Сохранение слота
    slots = load_slots()
    if date_iso in slots:
        slots[date_iso]["total"] = count
        action = "обновлён"
    else:
        slots[date_iso] = {"total": count, "booked": 0}
        action = "создан"

    save_slots(slots)
    await state.clear()

    await message.answer(
        f"✅ Слот на {format_date_for_user(date_iso)} {action}.\n"
        f"Доступно мест: {count}"
    )


@router.callback_query(F.data == "admin_list_slots")
async def admin_list_slots(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    slots = load_slots()
    if not slots:
        await callback.message.edit_text("📭 Нет активных слотов")
        return

    kb = InlineKeyboardBuilder()
    today = date.today().isoformat()

    for date_iso in sorted(slots.keys()):
        if date_iso < today:
            continue
        slot = slots[date_iso]
        free = slot["total"] - slot["booked"]
        kb.button(
            text=f"{format_date_for_user(date_iso)} ({free}/{slot['total']})",
            callback_data=f"admin_slot_{date_iso}"
        )

    kb.button(text="➕ Добавить слот", callback_data="admin_add_slots")
    kb.button(text="⬅️ Назад", callback_data="admin_back")
    kb.adjust(1)

    await callback.message.edit_text(
        "📅 <b>Активные слоты</b>",
        reply_markup=kb.as_markup(),
        parse_mode=ParseMode.HTML
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin_slot_"))
async def admin_edit_slot(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    date_iso = callback.data.split("_", 2)[2]
    slots = load_slots()
    slot = slots.get(date_iso)

    if not slot:
        await callback.answer("Слот не найден", show_alert=True)
        return

    kb = InlineKeyboardBuilder()
    kb.button(text="✏️ Изменить количество", callback_data=f"admin_editcount_{date_iso}")
    kb.button(text="🗑️ Удалить слот", callback_data=f"admin_delete_{date_iso}")
    kb.button(text="⬅️ Назад к списку", callback_data="admin_list_slots")
    kb.adjust(1)

    free = slot["total"] - slot["booked"]
    await callback.message.edit_text(
        f"Слот на {format_date_for_user(date_iso)}:\n"
        f"Всего мест: {slot['total']}\n"
        f"Забронировано: {slot['booked']}\n"
        f"Свободно: {free}",
        reply_markup=kb.as_markup()
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin_editcount_"))
async def admin_edit_slot_count_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    date_iso = callback.data.split("_", 2)[2]
    await state.update_data(editing_slot_date=date_iso)

    await callback.message.edit_text(
        f"Укажите новое количество мест для {format_date_for_user(date_iso)}:"
    )
    await state.set_state(AdminStates.editing_slot_count)
    await callback.answer()


@router.message(AdminStates.editing_slot_count)
async def admin_edit_slot_count_process(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("Нет доступа")
        await state.clear()
        return

    if not message.text or not message.text.isdigit():
        await message.answer("Введите число цифрами:")
        return

    new_total = int(message.text)
    if new_total < 0 or new_total > 100:
        await message.answer("Количество должно быть от 0 до 100:")
        return

    data = await state.get_data()
    date_iso = data.get("editing_slot_date")

    slots = load_slots()
    slot = slots.get(date_iso)
    if not slot:
        await message.answer("Ошибка: слот не найден")
        await state.clear()
        return

    if new_total < slot["booked"]:
        await message.answer(
            f"Нельзя уменьшить ниже {slot['booked']} — столько уже забронировано.\n"
            f"Укажите число ≥ {slot['booked']}:"
        )
        return

    slot["total"] = new_total
    save_slots(slots)
    await state.clear()

    await message.answer(
        f"✅ Количество мест на {format_date_for_user(date_iso)} изменено на {new_total}"
    )


@router.callback_query(F.data.startswith("admin_delete_"))
async def admin_delete_slot(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    date_iso = callback.data.split("_", 2)[2]
    slots = load_slots()

    if date_iso not in slots:
        await callback.answer("Слот не найден", show_alert=True)
        return

    slot = slots[date_iso]
    if slot["booked"] > 0:
        await callback.answer(
            f"Нельзя удалить слот с активными заказами ({slot['booked']} шт)!",
            show_alert=True
        )
        return

    del slots[date_iso]
    save_slots(slots)

    await callback.message.edit_text(
        f"✅ Слот на {format_date_for_user(date_iso)} удалён"
    )
    await callback.answer()


@router.callback_query(F.data == "admin_back")
async def admin_back(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    await cmd_admin(callback.message)
    await callback.answer()


@router.callback_query(F.data.startswith("admin_confirm_"))
async def admin_confirm_order(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    order_id = callback.data.split("_", 2)[2]
    orders = load_orders()
    order = orders.get(order_id)

    if not order:
        await callback.answer("Заказ не найден", show_alert=True)
        return

    if order["status"] != "pending":
        await callback.answer(f"Заказ уже {order['status']}", show_alert=True)
        return

    # Подтверждение
    order["status"] = "confirmed"
    order["confirmed_at"] = datetime.now().isoformat()
    orders[order_id] = order
    save_orders(orders)

    # Уведомление пользователя (в духе мамы-пекаря)
    try:
        await bot.send_message(
            chat_id=order["user_id"],
            text=(
                    f"✨ Здравствуйте! Ваш заказ #{order_id} подтверждён!\n\n"
                    f"Дата получения: {format_date_for_user(order['date'])}\n"
                    f"Состав:\n" +
                    "\n".join(f"• {name} × {qty}" for name, qty in order['cart'].items()) +
                    f"\n\nПриходите в указанное время — хлеб будет тёплым и ароматным! 🍞\n"
                    f"Спасибо, что выбираете нашу домашнюю пекарню!"
            )
        )
    except Exception as e:
        logger.warning(f"Не удалось уведомить пользователя {order['user_id']}: {e}")

    # Обновление сообщения админа
    bread_catalog = {name: price for name, price in load_bread_catalog()}
    cart_lines = [
        f"• {name} — {bread_catalog.get(name, 0)} ₽ × {qty} шт"
        for name, qty in order["cart"].items()
    ]

    await callback.message.edit_text(
        f"✅ <b>Заказ #{order_id} ПОДТВЕРЖДЁН</b>\n\n"
        f"Пользователь: {order.get('username', 'неизвестен')}\n"
        f"Дата получения: {format_date_for_user(order['date'])}\n"
        f"Состав:\n" + "\n".join(cart_lines) + f"\n\n"
                                               f"<b>Итого: {order['total_price']} ₽</b>",
        parse_mode=ParseMode.HTML
    )
    await callback.answer("Заказ подтверждён ✅")


@router.callback_query(F.data.startswith("admin_cancel_"))
async def admin_cancel_order(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    order_id = callback.data.split("_", 2)[2]
    orders = load_orders()
    order = orders.get(order_id)

    if not order:
        await callback.answer("Заказ не найден", show_alert=True)
        return

    if order["status"] == "cancelled":
        await callback.answer("Заказ уже отменён", show_alert=True)
        return

    # Отмена: освобождение мест
    slots = load_slots()
    date_iso = order["date"]
    if date_iso in slots:
        slots[date_iso]["booked"] = max(0, slots[date_iso]["booked"] - sum(order["cart"].values()))
        save_slots(slots)

    # Обновление статуса
    order["status"] = "cancelled"
    order["cancelled_at"] = datetime.now().isoformat()
    orders[order_id] = order
    save_orders(orders)

    # Уведомление пользователя (в духе мамы-пекаря)
    try:
        await bot.send_message(
            chat_id=order["user_id"],
            text=(
                f"🙏 Здравствуйте! К сожалению, заказ #{order_id} на "
                f"{format_date_for_user(order['date'])} отменён.\n\n"
                "Возможно, не хватило ингредиентов или возникли технические сложности. "
                "Пожалуйста, выберите другую дату — я буду рада вас угостить свежим хлебом! 🍞"
            )
        )
    except Exception as e:
        logger.warning(f"Не удалось уведомить пользователя {order['user_id']}: {e}")

    # Обновление сообщения админа
    bread_catalog = {name: price for name, price in load_bread_catalog()}
    cart_lines = [
        f"• {name} — {bread_catalog.get(name, 0)} ₽ × {qty} шт"
        for name, qty in order["cart"].items()
    ]

    await callback.message.edit_text(
        f"❌ <b>Заказ #{order_id} ОТМЕНЁН</b>\n\n"
        f"Пользователь: {order.get('username', 'неизвестен')}\n"
        f"Дата получения: {format_date_for_user(order['date'])}\n"
        f"Состав:\n" + "\n".join(cart_lines) + f"\n\n"
                                               f"<b>Итого: {order['total_price']} ₽</b>",
        parse_mode=ParseMode.HTML
    )
    await callback.answer("Заказ отменён ❌")


# ==================== ЗАПУСК БОТА ====================

async def main():
    dp.include_router(router)
    logger.info("✅ Бот запущен! Для админки: /admin")
    await dp.start_polling(bot)


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
