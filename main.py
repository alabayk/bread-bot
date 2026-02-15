import os
import json
import logging
from datetime import datetime, date
from typing import Dict, List, Tuple
from aiogram import Bot, Dispatcher, Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, User
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.exceptions import TelegramBadRequest
from aiogram.enums import ParseMode  # ✅ ИСПРАВЛЕНО: добавлен импорт ParseMode

# ==================== КОНФИГУРАЦИЯ ====================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# Имена файлов
ADMIN_FILE = "admin.txt"
BREAD_FILE = "bread.txt"
SLOTS_FILE = "slots.json"
ORDERS_FILE = "orders.json"


# ==================== ЗАГРУЗКА КОНФИГУРАЦИИ ====================

def load_admin_config() -> Dict:
    """Безопасная загрузка настроек админа из INI-подобного формата"""
    config = {"BOT_TOKEN": "", "ADMIN_IDS": [], "ADMIN_GROUP_ID": None}

    if not os.path.exists(ADMIN_FILE):
        logger.error(f"Файл {ADMIN_FILE} не найден! Создайте его по инструкции.")
        raise FileNotFoundError(f"{ADMIN_FILE} не существует")

    try:
        with open(ADMIN_FILE, "r", encoding="utf-8") as f:
            for line_num, line in enumerate(f, 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" not in line:
                    logger.warning(f"{ADMIN_FILE}:{line_num} — пропущена строка без '=': {line}")
                    continue

                key, value = line.split("=", 1)
                key, value = key.strip(), value.strip()

                if key == "BOT_TOKEN":
                    config["BOT_TOKEN"] = value
                elif key == "ADMIN_IDS":
                    ids = []
                    for part in value.split(","):
                        part = part.strip()
                        if part.isdigit() or (part.startswith("-") and part[1:].isdigit()):
                            ids.append(int(part))
                        else:
                            logger.warning(f"{ADMIN_FILE}:{line_num} — некорректный ID: {part}")
                    config["ADMIN_IDS"] = ids
                elif key == "ADMIN_GROUP_ID":
                    if value.lstrip("-").isdigit():
                        config["ADMIN_GROUP_ID"] = int(value)
                    else:
                        logger.warning(f"{ADMIN_FILE}:{line_num} — некорректный GROUP_ID: {value}")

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
    """Загрузка каталога хлеба из CSV-подобного формата с валидацией"""
    if not os.path.exists(BREAD_FILE):
        logger.warning(f"Файл {BREAD_FILE} не найден. Создаю пример...")
        with open(BREAD_FILE, "w", encoding="utf-8") as f:
            f.write("# Название;Цена_в_рублях\nКамут на закваске;450\nРжаной с тмином;380\n")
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

                # Валидация
                if len(name) == 0 or len(name) > 64:
                    logger.warning(f"{BREAD_FILE}:{line_num} — название должно быть 1-64 символа: '{name}'")
                    continue
                if not price_str.isdigit() or int(price_str) <= 0:
                    logger.warning(f"{BREAD_FILE}:{line_num} — некорректная цена: '{price_str}'")
                    continue

                catalog.append((name, int(price_str)))

        if not catalog:
            logger.warning(f"Каталог {BREAD_FILE} пуст или содержит только ошибки. Использую пример.")
            return [("Камут на закваске", 450), ("Ржаной с тмином", 380)]

        logger.info(f"Загружено {len(catalog)} позиций хлеба")
        return catalog

    except Exception as e:
        logger.error(f"Ошибка загрузки {BREAD_FILE}: {e}")
        return [("Камут на закваске", 450), ("Ржаной с тмином", 380)]


def load_slots() -> Dict[str, Dict[str, int]]:
    """Загрузка слотов из JSON с валидацией дат"""
    if not os.path.exists(SLOTS_FILE):
        logger.info(f"Файл {SLOTS_FILE} не найден — создаю пустой")
        save_slots({})
        return {}

    try:
        with open(SLOTS_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)

        slots = {}
        today = date.today().isoformat()
        for date_str, data in raw.items():
            # Валидация формата даты
            try:
                datetime.strptime(date_str, "%Y-%m-%d")
            except ValueError:
                logger.warning(f"Пропущена некорректная дата в слотах: {date_str}")
                continue

            # Пропускаем прошедшие даты
            if date_str < today:
                continue

            # Валидация структуры
            if not isinstance(data, dict) or "total" not in data or "booked" not in data:
                logger.warning(f"Пропущен слот {date_str} с некорректной структурой")
                continue

            total = int(data.get("total", 0))
            booked = int(data.get("booked", 0))
            if total < 0 or booked < 0 or booked > total:
                logger.warning(f"Пропущен слот {date_str} с некорректными числами (total={total}, booked={booked})")
                continue

            slots[date_str] = {"total": total, "booked": booked}

        return slots

    except json.JSONDecodeError as e:
        logger.error(f"Ошибка парсинга {SLOTS_FILE}: {e}. Использую пустые слоты.")
        return {}
    except Exception as e:
        logger.error(f"Ошибка загрузки {SLOTS_FILE}: {e}")
        return {}


def save_slots(slots: Dict[str, Dict[str, int]]):
    """Сохранение слотов в JSON"""
    try:
        # Очистка от устаревших дат
        today = date.today().isoformat()
        slots = {d: v for d, v in slots.items() if d >= today}

        with open(SLOTS_FILE, "w", encoding="utf-8") as f:
            json.dump(slots, f, ensure_ascii=False, indent=2)
        logger.debug(f"Сохранено {len(slots)} слотов")
    except Exception as e:
        logger.error(f"Ошибка сохранения {SLOTS_FILE}: {e}")


def load_orders() -> Dict[str, dict]:
    """Загрузка заказов из JSON"""
    if not os.path.exists(ORDERS_FILE):
        return {}

    try:
        with open(ORDERS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"Ошибка загрузки {ORDERS_FILE}: {e}")
        return {}


def save_orders(orders: Dict[str, dict]):
    """Сохранение заказов в JSON"""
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
    changing_quantity_select_bread = State()
    changing_quantity_enter_new = State()


class AdminStates(StatesGroup):
    adding_slots_date = State()
    adding_slots_count = State()
    editing_slot_count = State()


# ==================== ХЕЛПЕРЫ ====================

def get_available_dates() -> List[str]:
    """Получить список доступных дат с местами (только будущие)"""
    slots = load_slots()
    today = date.today().isoformat()
    available = [
        d for d, s in slots.items()
        if d >= today and s["booked"] < s["total"]
    ]
    return sorted(available)[:10]  # Не более 10 ближайших дат


def get_cart_text(cart: Dict[str, int], date: str) -> str:
    """Форматирование корзины в красивый текст"""
    slots = load_slots()
    slot = slots.get(date, {"total": 0, "booked": 0})
    bread_catalog = {name: price for name, price in load_bread_catalog()}

    lines = [
        f"🍞 <b>Ваш заказ на {date}</b>",
        f"Свободно мест: <b>{slot['total'] - slot['booked']}</b> из {slot['total']}\n"
    ]

    total_price = 0
    for bread_name, qty in sorted(cart.items()):
        price = bread_catalog.get(bread_name, 0)
        lines.append(f"• {bread_name} × {qty} = {price * qty} ₽")
        total_price += price * qty

    lines.append(f"\n<b>Итого: {total_price} ₽</b>")
    return "\n".join(lines)


def generate_order_id(user_id: int) -> str:
    """Генерация уникального ID заказа"""
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    return f"ORD{user_id}{timestamp}"


def get_user_display_name(user: User) -> str:
    """Получить отображаемое имя пользователя"""
    if user.username:
        return f"@{user.username}"
    elif user.first_name and user.last_name:
        return f"{user.first_name} {user.last_name}"
    elif user.first_name:
        return user.first_name
    else:
        return f"ID{user.id}"


# ==================== ОСНОВНОЙ КОД БОТА ====================

config = load_admin_config()
bot = Bot(token=config["BOT_TOKEN"])
storage = MemoryStorage()
dp = Dispatcher(storage=storage)
router = Router()
admin_ids = set(config["ADMIN_IDS"])
admin_group_id = config.get("ADMIN_GROUP_ID")


# Middleware: проверка админа
def is_admin(user_id: int) -> bool:
    return user_id in admin_ids


# ==================== ПОЛЬЗОВАТЕЛЬСКИЕ КОМАНДЫ ====================

@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    available_dates = get_available_dates()

    if not available_dates:
        await message.answer(
            "🕗 К сожалению, сейчас нет свободных дат для заказа.\n"
            "Загляните позже или напишите администратору пекарни."
        )
        return

    kb = InlineKeyboardBuilder()
    slots = load_slots()
    for date_str in available_dates:
        slot = slots[date_str]
        free = slot["total"] - slot["booked"]
        kb.button(text=f"{date_str} ({free} мест)", callback_data=f"date_{date_str}")
    kb.adjust(1)

    await message.answer(
        "👋 Здравствуйте! Это домашняя пекарня на закваске.\n\n"
        "Выберите дату получения хлеба:",
        reply_markup=kb.as_markup()
    )
    await state.set_state(UserStates.choosing_date)


@router.callback_query(F.data.startswith("date_"))
async def choose_date(callback: CallbackQuery, state: FSMContext):
    date_str = callback.data.split("_", 1)[1]
    slots = load_slots()

    if date_str not in slots or slots[date_str]["booked"] >= slots[date_str]["total"]:
        await callback.answer("❌ На эту дату нет свободных мест", show_alert=True)
        return

    await state.update_data(chosen_date=date_str, cart={})
    await show_bread_menu(callback.message, state)
    await callback.answer()


async def show_bread_menu(message: Message, state: FSMContext):
    data = await state.get_data()
    date_str = data.get("chosen_date", "неизвестная дата")

    kb = InlineKeyboardBuilder()
    for name, _ in load_bread_catalog():
        kb.button(text=name, callback_data=f"bread_{name}")
    kb.button(text="⬅️ Вернуться к датам", callback_data="back_to_dates")
    kb.adjust(1)

    text = f"Выберите хлеб для заказа на {date_str}:"
    try:
        if isinstance(message, CallbackQuery):
            await message.message.edit_text(text, reply_markup=kb.as_markup())
        else:
            await message.answer(text, reply_markup=kb.as_markup())
    except TelegramBadRequest:
        if isinstance(message, CallbackQuery):
            await message.message.answer(text, reply_markup=kb.as_markup())
        else:
            await message.answer(text, reply_markup=kb.as_markup())

    await state.set_state(UserStates.choosing_bread)


@router.callback_query(F.data == "back_to_dates")
async def back_to_dates(callback: CallbackQuery, state: FSMContext):
    await cmd_start(callback.message, state)
    await callback.answer()


@router.callback_query(F.data.startswith("bread_"))
async def choose_bread(callback: CallbackQuery, state: FSMContext):
    bread_name = callback.data.split("_", 1)[1]
    data = await state.get_data()
    cart = data.get("cart", {})

    await state.update_data(selected_bread=bread_name, cart=cart)
    await callback.message.edit_text(
        f"Сколько буханок «{bread_name}» хотите заказать?\n"
        "Введите число (максимум 6 штук одного вида):"
    )
    await state.set_state(UserStates.entering_quantity)
    await callback.answer()


@router.message(UserStates.entering_quantity)
async def process_quantity(message: Message, state: FSMContext):
    data = await state.get_data()
    bread_name = data.get("selected_bread")
    date_str = data.get("chosen_date")
    cart = data.get("cart", {})

    if not bread_name or not date_str:
        await message.answer("❌ Ошибка: потеряны данные заказа. Начните заново /start")
        await state.clear()
        return

    # Валидация количества
    if not message.text or not message.text.isdigit():
        await message.answer("Пожалуйста, введите число цифрами (например: 2)")
        return

    qty = int(message.text)
    if qty <= 0:
        await message.answer("Количество должно быть больше 0. Сколько буханок хотите?")
        return
    if qty > 6:
        await message.answer("Максимум 6 буханок одного вида за заказ. Укажите меньшее количество:")
        return

    # Проверка свободных мест в слоте
    slots = load_slots()
    slot = slots.get(date_str, {"total": 0, "booked": 0})
    current_booked = slot["booked"]
    cart_total = sum(cart.values())
    new_total = cart_total - cart.get(bread_name, 0) + qty

    if new_total > slot["total"] - current_booked:
        free = slot["total"] - current_booked
        await message.answer(
            f"❌ На {date_str} доступно только {free} свободных мест.\n"
            f"Ваш текущий заказ займёт {new_total} мест. Укажите меньшее количество:"
        )
        return

    # Обновление корзины
    cart[bread_name] = qty
    await state.update_data(cart=cart)
    await show_cart(message, state)


async def show_cart(message: Message, state: FSMContext):
    data = await state.get_data()
    cart = data.get("cart", {})
    date_str = data.get("chosen_date")

    if not cart or not date_str:
        await message.answer("Корзина пуста. Выберите хлеб для заказа.")
        await show_bread_menu(message, state)
        return

    kb = InlineKeyboardBuilder()
    kb.button(text="➕ Добавить хлеб", callback_data="cart_add_bread")
    kb.button(text="✏️ Изменить количество", callback_data="cart_change_qty")
    kb.button(text="❌ Отменить заказ", callback_data="cart_cancel")
    kb.button(text="✅ Готово", callback_data="cart_confirm")
    kb.adjust(2, 2)

    text = get_cart_text(cart, date_str)
    try:
        if isinstance(message, CallbackQuery):
            await message.message.edit_text(text, reply_markup=kb.as_markup(), parse_mode=ParseMode.HTML)
        else:
            await message.answer(text, reply_markup=kb.as_markup(), parse_mode=ParseMode.HTML)
    except TelegramBadRequest:
        if isinstance(message, CallbackQuery):
            await message.message.answer(text, reply_markup=kb.as_markup(), parse_mode=ParseMode.HTML)
        else:
            await message.answer(text, reply_markup=kb.as_markup(), parse_mode=ParseMode.HTML)

    await state.set_state(UserStates.in_cart)


@router.callback_query(F.data == "cart_add_bread")
async def cart_add_bread(callback: CallbackQuery, state: FSMContext):
    await show_bread_menu(callback.message, state)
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
        kb.button(text=f"{bread_name} ({cart[bread_name]} шт)", callback_data=f"changeqty_{bread_name}")
    kb.button(text="⬅️ Назад в корзину", callback_data="back_to_cart")
    kb.adjust(1)

    await callback.message.edit_text(
        "Выберите хлеб, количество которого хотите изменить:",
        reply_markup=kb.as_markup()
    )
    await state.set_state(UserStates.changing_quantity_select_bread)
    await callback.answer()


@router.callback_query(F.data.startswith("changeqty_"))
async def cart_change_qty_select_bread(callback: CallbackQuery, state: FSMContext):
    bread_name = callback.data.split("_", 1)[1]
    await state.update_data(changing_bread=bread_name)

    data = await state.get_data()
    current_qty = data["cart"].get(bread_name, 1)

    await callback.message.edit_text(
        f"Укажите новое количество для «{bread_name}»:\n"
        f"Текущее: {current_qty} шт.\n"
        f"Введите 0, чтобы удалить из заказа:"
    )
    await state.set_state(UserStates.changing_quantity_enter_new)
    await callback.answer()


@router.message(UserStates.changing_quantity_enter_new)
async def cart_change_qty_enter_new(message: Message, state: FSMContext):
    data = await state.get_data()
    bread_name = data.get("changing_bread")
    date_str = data.get("chosen_date")
    cart = data.get("cart", {})

    if not bread_name or not date_str:
        await message.answer("❌ Ошибка данных. Вернитесь в корзину.")
        await show_cart(message, state)
        return

    # Валидация
    if not message.text or not message.text.isdigit():
        await message.answer("Введите число цифрами:")
        return

    new_qty = int(message.text)
    if new_qty < 0:
        await message.answer("Количество не может быть отрицательным. Введите 0 для удаления:")
        return
    if new_qty > 6:
        await message.answer("Максимум 6 буханок одного вида. Укажите меньшее количество:")
        return

    # Проверка свободных мест
    slots = load_slots()
    slot = slots.get(date_str, {"total": 0, "booked": 0})
    current_booked = slot["booked"]
    cart_total = sum(cart.values())
    old_qty = cart.get(bread_name, 0)
    new_total = cart_total - old_qty + new_qty

    if new_total > slot["total"] - current_booked:
        free = slot["total"] - current_booked
        await message.answer(
            f"❌ На {date_str} доступно только {free} свободных мест.\n"
            f"Ваш заказ займёт {new_total} мест. Укажите меньшее количество:"
        )
        return

    # Обновление корзины
    if new_qty == 0:
        cart.pop(bread_name, None)
    else:
        cart[bread_name] = new_qty

    # Если корзина пуста — возврат к выбору даты
    if not cart:
        await message.answer("Корзина пуста. Выберите дату для заказа:")
        await state.clear()
        await cmd_start(message, state)
        return

    await state.update_data(cart=cart)
    await show_cart(message, state)


@router.callback_query(F.data == "back_to_cart")
async def back_to_cart(callback: CallbackQuery, state: FSMContext):
    await show_cart(callback.message, state)
    await callback.answer()


@router.callback_query(F.data == "cart_cancel")
async def cart_cancel(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("❌ Заказ отменён")
    await cmd_start(callback.message, state)
    await callback.answer()


@router.callback_query(F.data == "cart_confirm")
async def cart_confirm(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    cart = data.get("cart", {})
    date_str = data.get("chosen_date")
    user = callback.from_user

    if not cart or not date_str:
        await callback.answer("Корзина пуста", show_alert=True)
        return

    # Финальная проверка мест
    slots = load_slots()
    slot = slots.get(date_str)
    if not slot or sum(cart.values()) > slot["total"] - slot["booked"]:
        await callback.answer("❌ Нет свободных мест. Обновите страницу", show_alert=True)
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
        "date": date_str,
        "cart": cart,
        "total_price": total_price,
        "created_at": datetime.now().isoformat(),
        "status": "pending"  # pending, confirmed, cancelled
    }

    # Сохранение заказа
    orders = load_orders()
    orders[order_id] = order
    save_orders(orders)

    # Бронирование мест
    slot["booked"] += sum(cart.values())
    save_slots(slots)

    await state.clear()

    # Уведомление пользователя
    await callback.message.edit_text(
        f"✅ Заказ #{order_id} принят!\n"
        f"Дата получения: {date_str}\n"
        f"Состав заказа:\n" +
        "\n".join(f"• {name} × {qty}" for name, qty in cart.items()) +
        f"\n\nИтого: {total_price} ₽\n\n"
        "Ожидайте подтверждения от пекаря. Обычно это занимает до 2 часов."
    )

    # Уведомление админа
    await notify_admin_new_order(order)
    await callback.answer()


async def notify_admin_new_order(order: dict):
    """Отправка уведомления админу о новом заказе"""
    user_display = f"@{order['username']}" if order[
        'username'] else f"{order['first_name'] or ''} {order['last_name'] or ''}".strip() or f"ID{order['user_id']}"

    bread_catalog = {name: price for name, price in load_bread_catalog()}
    cart_text = "\n".join(
        f"• {name} × {qty} = {bread_catalog.get(name, 0) * qty} ₽"
        for name, qty in order["cart"].items()
    )

    text = (
        f"🆕 <b>Новый заказ #{order['order_id']}</b>\n\n"
        f"Пользователь: {user_display}\n"
        f"Дата получения: {order['date']}\n"
        f"Время заказа: {datetime.fromisoformat(order['created_at']).strftime('%d.%m %H:%M')}\n\n"
        f"Состав:\n{cart_text}\n\n"
        f"<b>Итого: {order['total_price']} ₽</b>"
    )

    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Подтвердить", callback_data=f"admin_confirm_{order['order_id']}")
    kb.button(text="❌ Отменить", callback_data=f"admin_cancel_{order['order_id']}")
    kb.adjust(2)

    targets = list(admin_ids)
    if admin_group_id:
        targets.append(admin_group_id)

    for target in targets:
        try:
            await bot.send_message(
                chat_id=target,
                text=text,
                reply_markup=kb.as_markup(),
                parse_mode=ParseMode.HTML
            )
        except Exception as e:
            logger.warning(f"Не удалось отправить уведомление админу {target}: {e}")


# ==================== АДМИН-ИНТЕРФЕЙС ====================

@router.message(Command("admin"))
async def cmd_admin(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("🔒 У вас нет прав администратора")
        return

    kb = InlineKeyboardBuilder()
    kb.button(text="➕ Добавить слоты", callback_data="admin_add_slots")
    kb.button(text="📋 Список слотов", callback_data="admin_list_slots")
    kb.adjust(1)

    await message.answer(
        "🛠 <b>Панель администратора</b>\n"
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
        "📅 Укажите дату слота в формате ГГГГ-ММ-ДД\n"
        "Например: 2026-02-25"
    )
    await state.set_state(AdminStates.adding_slots_date)
    await callback.answer()


@router.message(AdminStates.adding_slots_date)
async def admin_add_slots_date_process(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("Нет доступа")
        await state.clear()
        return

    date_str = message.text.strip()

    # Валидация даты
    try:
        date_obj = datetime.strptime(date_str, "%Y-%m-%d").date()
        today = date.today()
        if date_obj < today:
            await message.answer("Дата не может быть в прошлом. Укажите дату:")
            return
        if (date_obj - today).days > 90:
            await message.answer("Максимум 90 дней вперёд. Укажите дату:")
            return
    except ValueError:
        await message.answer("Неверный формат даты. Укажите ГГГГ-ММ-ДД:")
        return

    await state.update_data(slot_date=date_str)
    await message.answer(f"Хорошо, дата: {date_str}\nСколько мест доступно в этот день?")
    await state.set_state(AdminStates.adding_slots_count)


@router.message(AdminStates.adding_slots_count)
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
        await message.answer("Количество должно быть от 1 до 100. Повторите:")
        return

    data = await state.get_data()
    date_str = data.get("slot_date")

    if not date_str:
        await message.answer("Ошибка: потеряна дата. Начните заново /admin")
        await state.clear()
        return

    # Сохранение слота
    slots = load_slots()
    if date_str in slots:
        slots[date_str]["total"] = count
        action = "обновлён"
    else:
        slots[date_str] = {"total": count, "booked": 0}
        action = "создан"

    save_slots(slots)
    await state.clear()

    await message.answer(
        f"✅ Слот на {date_str} {action}.\n"
        f"Всего мест: {count}\n\n"
        "Для управления слотами: /admin"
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

    for date_str in sorted(slots.keys()):
        if date_str < today:
            continue
        slot = slots[date_str]
        free = slot["total"] - slot["booked"]
        kb.button(
            text=f"{date_str} ({free}/{slot['total']})",
            callback_data=f"admin_slot_{date_str}"
        )

    kb.button(text="➕ Добавить слот", callback_data="admin_add_slots")
    kb.button(text="⬅️ Назад", callback_data="admin_back")
    kb.adjust(1)

    await callback.message.edit_text(
        "📅 <b>Активные слоты</b>\n"
        "Выберите слот для редактирования:",
        reply_markup=kb.as_markup(),
        parse_mode=ParseMode.HTML
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin_slot_"))
async def admin_edit_slot(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    date_str = callback.data.split("_", 2)[2]
    slots = load_slots()
    slot = slots.get(date_str)

    if not slot:
        await callback.answer("Слот не найден", show_alert=True)
        return

    kb = InlineKeyboardBuilder()
    kb.button(text="✏️ Изменить количество", callback_data=f"admin_editcount_{date_str}")
    kb.button(text="🗑️ Удалить слот", callback_data=f"admin_delete_{date_str}")
    kb.button(text="⬅️ Назад к списку", callback_data="admin_list_slots")
    kb.adjust(1)

    free = slot["total"] - slot["booked"]
    await callback.message.edit_text(
        f"Слот на {date_str}:\n"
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

    date_str = callback.data.split("_", 2)[2]
    await state.update_data(editing_slot_date=date_str)

    await callback.message.edit_text(f"Укажите новое количество мест для {date_str}:")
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
    date_str = data.get("editing_slot_date")

    slots = load_slots()
    slot = slots.get(date_str)
    if not slot:
        await message.answer("Ошибка: слот не найден")
        await state.clear()
        return

    # Защита от уменьшения ниже забронированного
    if new_total < slot["booked"]:
        await message.answer(
            f"Нельзя уменьшить ниже {slot['booked']} — столько уже забронировано.\n"
            f"Укажите число ≥ {slot['booked']}:"
        )
        return

    slot["total"] = new_total
    save_slots(slots)
    await state.clear()

    await message.answer(f"✅ Количество мест на {date_str} изменено на {new_total}")


@router.callback_query(F.data.startswith("admin_delete_"))
async def admin_delete_slot(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    date_str = callback.data.split("_", 2)[2]
    slots = load_slots()

    if date_str not in slots:
        await callback.answer("Слот не найден", show_alert=True)
        return

    slot = slots[date_str]
    if slot["booked"] > 0:
        await callback.answer(
            f"Нельзя удалить слот с активными заказами ({slot['booked']} шт)!",
            show_alert=True
        )
        return

    del slots[date_str]
    save_slots(slots)

    await callback.message.edit_text(f"✅ Слот на {date_str} удалён")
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

    # Уведомление пользователя
    try:
        await bot.send_message(
            chat_id=order["user_id"],
            text=(
                f"✅ Ваш заказ #{order_id} подтверждён!\n"
                f"Дата получения: {order['date']}\n"
                f"Приходите в указанное время. Приятного аппетита! 🍞"
            )
        )
    except Exception as e:
        logger.warning(f"Не удалось уведомить пользователя {order['user_id']}: {e}")

    # Обновление сообщения админа
    bread_catalog = {name: price for name, price in load_bread_catalog()}
    cart_text = "\n".join(
        f"• {name} × {qty} = {bread_catalog.get(name, 0) * qty} ₽"
        for name, qty in order["cart"].items()
    )

    await callback.message.edit_text(
        f"✅ <b>Заказ #{order_id} ПОДТВЕРЖДЁН</b>\n\n"
        f"Пользователь: {get_user_display_name(callback.from_user)}\n"
        f"Дата получения: {order['date']}\n"
        f"Время заказа: {datetime.fromisoformat(order['created_at']).strftime('%d.%m %H:%M')}\n\n"
        f"Состав:\n{cart_text}\n\n"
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
    date_str = order["date"]
    if date_str in slots:
        slots[date_str]["booked"] = max(0, slots[date_str]["booked"] - sum(order["cart"].values()))
        save_slots(slots)

    # Обновление статуса
    order["status"] = "cancelled"
    order["cancelled_at"] = datetime.now().isoformat()
    order["cancelled_by"] = callback.from_user.id
    orders[order_id] = order
    save_orders(orders)

    # Уведомление пользователя
    try:
        await bot.send_message(
            chat_id=order["user_id"],
            text=(
                f"❌ Ваш заказ #{order_id} отменён администратором.\n"
                f"Дата: {order['date']}\n"
                f"Если это ошибка — напишите пекарю."
            )
        )
    except Exception as e:
        logger.warning(f"Не удалось уведомить пользователя {order['user_id']}: {e}")

    # Обновление сообщения админа
    bread_catalog = {name: price for name, price in load_bread_catalog()}
    cart_text = "\n".join(
        f"• {name} × {qty} = {bread_catalog.get(name, 0) * qty} ₽"
        for name, qty in order["cart"].items()
    )

    await callback.message.edit_text(
        f"❌ <b>Заказ #{order_id} ОТМЕНЁН</b>\n\n"
        f"Пользователь: {get_user_display_name(callback.from_user)}\n"
        f"Дата получения: {order['date']}\n"
        f"Время заказа: {datetime.fromisoformat(order['created_at']).strftime('%d.%m %H:%M')}\n\n"
        f"Состав:\n{cart_text}\n\n"
        f"<b>Итого: {order['total_price']} ₽</b>",
        parse_mode=ParseMode.HTML
    )
    await callback.answer("Заказ отменён ❌")


# ==================== ЗАПУСК БОТА ====================

async def main():
    dp.include_router(router)
    logger.info("✅ Бот запущен и готов принимать заказы!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())