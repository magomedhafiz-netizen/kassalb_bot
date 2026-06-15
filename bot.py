import os
import re
import logging
from datetime import datetime, timedelta
import calendar
from telegram import Update
from telegram.ext import Application, MessageHandler, filters, ContextTypes
import gspread
from google.oauth2.service_account import Credentials
import json

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.environ["BOT_TOKEN"]
SHEET_ID = os.environ["SHEET_ID"]
GOOGLE_CREDS = os.environ["GOOGLE_CREDS"]

# Категории расходов — ключевые слова
EXPENSE_CATEGORIES = {
    "🏠 Аренда":       ["аренда", "аренду", "офис", "помещение"],
    "📦 Закуп товара": ["закуп", "товар", "закупка", "поставщик", "склад"],
    "👤 Зарплата":     ["зарплата", "зп", "зарп", "оклад", "сотрудник", "алише", "работник"],
    "🚚 Доставка":     ["доставка", "доставку", "курьер", "логистика", "привоз"],
    "🛍️ Упаковка":    ["упаковка", "пакет", "пакеты", "коробка", "скотч", "упак"],
    "🔧 Прочее":       [],  # fallback
}

MONTHS_RU = {
    "январь": 1, "января": 1,
    "февраль": 2, "февраля": 2,
    "март": 3, "марта": 3,
    "апрель": 4, "апреля": 4,
    "май": 5, "мая": 5,
    "июнь": 6, "июня": 6,
    "июль": 7, "июля": 7,
    "август": 8, "августа": 8,
    "сентябрь": 9, "сентября": 9,
    "октябрь": 10, "октября": 10,
    "ноябрь": 11, "ноября": 11,
    "декабрь": 12, "декабря": 12,
}

def get_sheet():
    creds_dict = json.loads(GOOGLE_CREDS)
    scopes = ["https://spreadsheets.google.com/feeds", "https://www.googleapis.com/auth/drive"]
    creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
    client = gspread.authorize(creds)
    return client.open_by_key(SHEET_ID).sheet1

def ensure_header(sheet):
    values = sheet.get_all_values()
    if not values or values[0][0] != "Дата":
        sheet.insert_row(["Дата", "Тип", "Категория", "Сумма", "Описание", "Баланс"], 1)

def get_balance(sheet):
    records = sheet.get_all_values()
    for row in reversed(records[1:]):
        if len(row) >= 6 and row[5]:
            try:
                return float(row[5])
            except:
                pass
    return None

def add_row(sheet, type_, category, amount, description, balance):
    now = datetime.now().strftime("%d.%m.%Y %H:%M")
    sheet.append_row([now, type_, category, amount, description, balance])

def detect_category(text):
    lower = text.lower()
    for cat, keywords in EXPENSE_CATEGORIES.items():
        if cat == "🔧 Прочее":
            continue
        for kw in keywords:
            if kw in lower:
                return cat
    return "🔧 Прочее"

def fmt(n):
    return f"{n:,.0f}".replace(",", " ")

def parse_period(text):
    """Returns (date_from, date_to) as datetime objects or None"""
    lower = text.lower().strip()
    today = datetime.now()

    # неделя
    if "неделя" in lower or "неделю" in lower:
        return today - timedelta(days=7), today

    # месяц по названию: июнь, июня
    for month_name, month_num in MONTHS_RU.items():
        if month_name in lower:
            year = today.year
            last_day = calendar.monthrange(year, month_num)[1]
            return datetime(year, month_num, 1), datetime(year, month_num, last_day, 23, 59, 59)

    # диапазон дат: 01.06-16.06 или 01.06.2024-16.06.2024
    range_match = re.search(r"(\d{2}\.\d{2}(?:\.\d{4})?)\s*[-–]\s*(\d{2}\.\d{2}(?:\.\d{4})?)", lower)
    if range_match:
        def parse_date(s):
            if len(s) == 5:
                s += f".{today.year}"
            return datetime.strptime(s, "%d.%m.%Y")
        try:
            return parse_date(range_match.group(1)), parse_date(range_match.group(2)).replace(hour=23, minute=59, second=59)
        except:
            pass

    return None, None

def build_stats(sheet, date_from, date_to):
    records = sheet.get_all_values()
    total_income = 0
    expenses_by_cat = {}
    rows_found = 0

    for row in records[1:]:
        if len(row) < 6:
            continue
        try:
            row_date = datetime.strptime(row[0], "%d.%m.%Y %H:%M")
        except:
            continue
        if not (date_from <= row_date <= date_to):
            continue
        rows_found += 1
        type_ = row[1]
        category = row[2]
        try:
            amount = float(row[3])
        except:
            continue
        if type_ == "ПРИХОД":
            total_income += amount
        elif type_ == "РАСХОД":
            expenses_by_cat[category] = expenses_by_cat.get(category, 0) + amount

    total_expense = sum(expenses_by_cat.values())
    profit = total_income - total_expense

    if rows_found == 0:
        return None

    lines = [
        f"📊 Статистика {date_from.strftime('%d.%m')}–{date_to.strftime('%d.%m.%Y')}\n",
        f"➕ Приход: {fmt(total_income)}",
        f"➖ Расход: {fmt(total_expense)}",
    ]
    if expenses_by_cat:
        lines.append("\nПо категориям:")
        for cat, amt in sorted(expenses_by_cat.items(), key=lambda x: -x[1]):
            lines.append(f"  {cat}: {fmt(amt)}")
    lines.append(f"\n💰 Итого: {fmt(profit)}")
    return "\n".join(lines)

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    if not text:
        return

    sheet = get_sheet()
    ensure_header(sheet)
    lower = text.lower()

    # СТАРТ
    start_match = re.match(r"^(старт|начало)[:\s]+([0-9\s]+)", lower)
    if start_match:
        amount = float(re.sub(r"\s", "", start_match.group(2)))
        add_row(sheet, "СТАРТ", "—", amount, "Начальный баланс", amount)
        await update.message.reply_text(f"✅ Начальный баланс: {fmt(amount)}")
        return

    # БАЛАНС
    if lower in ["баланс", "остаток", "сколько", "итого"]:
        balance = get_balance(sheet)
        if balance is None:
            await update.message.reply_text("❌ Сначала установи баланс:\nстарт 45000")
        else:
            await update.message.reply_text(f"💰 Текущий остаток: {fmt(balance)}")
        return

    # СТАТИСТИКА
    if lower.startswith("статистика") or lower.startswith("стат"):
        query = re.sub(r"^(статистика|стат)\s*", "", lower).strip()
        if not query:
            query = "неделя"
        date_from, date_to = parse_period(query)
        if date_from is None:
            await update.message.reply_text(
                "❓ Укажи период:\n"
                "• <b>статистика неделя</b>\n"
                "• <b>статистика июнь</b>\n"
                "• <b>статистика 01.06-16.06</b>",
                parse_mode="HTML"
            )
            return
        result = build_stats(sheet, date_from, date_to)
        if result is None:
            await update.message.reply_text("Нет данных за этот период.")
        else:
            await update.message.reply_text(result)
        return

    # СВОДКА (сегодня)
    if lower in ["сводка", "день", "отчет", "отчёт"]:
        today = datetime.now()
        date_from = today.replace(hour=0, minute=0, second=0)
        date_to = today.replace(hour=23, minute=59, second=59)
        result = build_stats(sheet, date_from, date_to)
        balance = get_balance(sheet)
        if result is None:
            await update.message.reply_text("Сегодня записей нет.")
        else:
            msg = result
            if balance is not None:
                msg += f"\n\n💰 Остаток сейчас: {fmt(balance)}"
            await update.message.reply_text(msg)
        return

    # ПРИХОД
    income_match = re.match(r"^(\+|плюс|приход|выручка)[:\s]*([0-9\s]+)(.*)?$", lower)
    if income_match:
        amount = float(re.sub(r"\s", "", income_match.group(2)))
        orig_desc = re.sub(r"^(\+|плюс|приход|выручка)[:\s]*[0-9\s]+", "", text, flags=re.IGNORECASE).strip() or "—"
        balance = (get_balance(sheet) or 0) + amount
        add_row(sheet, "ПРИХОД", "💰 Выручка", amount, orig_desc, balance)
        await update.message.reply_text(
            f"➕ Приход: {fmt(amount)}\n"
            f"📝 {orig_desc}\n"
            f"💰 Остаток: {fmt(balance)}"
        )
        return

    # РАСХОД
    expense_match = re.match(r"^(-|минус|расход|трата)[:\s]*([0-9\s]+)(.*)?$", lower)
    if expense_match:
        amount = float(re.sub(r"\s", "", expense_match.group(2)))
        orig_desc = re.sub(r"^(-|минус|расход|трата)[:\s]*[0-9\s]+", "", text, flags=re.IGNORECASE).strip() or "—"
        category = detect_category(orig_desc)
        current = get_balance(sheet)
        if current is None:
            await update.message.reply_text("❌ Сначала установи баланс:\nстарт 45000")
            return
        balance = current - amount
        add_row(sheet, "РАСХОД", category, amount, orig_desc, balance)
        await update.message.reply_text(
            f"➖ Расход: {fmt(amount)}\n"
            f"{category}\n"
            f"📝 {orig_desc}\n"
            f"💰 Остаток: {fmt(balance)}"
        )
        return

    # ПОМОЩЬ
    await update.message.reply_text(
        "❓ Не понял. Примеры:\n\n"
        "▶️ <b>старт 45000</b> — начальный баланс\n\n"
        "➕ <b>+12000 выручка</b> — приход\n"
        "➖ <b>-3500 аренда</b> — расход\n\n"
        "💰 <b>баланс</b> — текущий остаток\n"
        "📊 <b>сводка</b> — итог за сегодня\n\n"
        "📈 Статистика:\n"
        "<b>статистика неделя</b>\n"
        "<b>статистика июнь</b>\n"
        "<b>статистика 01.06-16.06</b>",
        parse_mode="HTML"
    )

def main():
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    logger.info("Bot started")
    app.run_polling()

if __name__ == "__main__":
    main()
