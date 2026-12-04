import asyncio
import fcntl
import json
import logging
import os
import re
import sqlite3
from contextlib import suppress
from dataclasses import asdict
from itertools import count
from pathlib import Path
from urllib.parse import urlsplit
from time import monotonic

import httpx
from dotenv import load_dotenv
from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, MenuButtonWebApp, Update, WebAppInfo
from telegram.error import TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from market import (
    FIELDS, ORIGIN_LABELS, TRON_UNAVAILABLE_FILTERS, Market, MarketError, TronAccsMarket,
    category_title, change_setting, matches, positive_int, quote_for, rub, short_text, switch_category,
)
from storage import Store
from miniapp import start_web

LOG = logging.getLogger("lzt_monitor")
ROOT = Path(__file__).resolve().parent
MAX_PROFILES = 10
TOKEN_ACTIONS = {"add-token": "lzt", "add-tron-token": "tronaccs"}
MARKET_CLASSES = {"lzt": Market, "tronaccs": TronAccsMarket}


def button(text, data):
    return InlineKeyboardButton(text, callback_data=data)


def keyboard(rows):
    return InlineKeyboardMarkup(rows)


MENU = keyboard([
    [button("👤 Профили", "accounts"), button("💰 Баланс", "balance")],
    [button("🗂 Категории", "categories"), button("📋 Мои объявления", "own")],
    [button("⚙️ Фильтры и сборы", "settings"), button("🔎 Проверить лоты", "scan")],
    [button("📡 Мониторинг", "monitor"), button("🕒 Последние лоты", "history")],
])
BACK = keyboard([[button("🏠 В меню", "menu")]])


def display_setting(rules, key):
    value = rules[key]
    if key == "fee":
        return "нужна ставка" if value is None else rub(value).replace(" ₽", "%")
    if key in {"price_min", "price_max", "min_profit", "extra"}:
        return rub(value)
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, list):
        return ", ".join(map(str, value)) or "любые"
    return str(value)


class Tracker:
    def __init__(self, owner, tokens, store, ai_key, ai_model, web_url):
        self.owner = owner
        self.tokens = {**tokens, **store.saved_tokens()}
        self.tronaccs_profiles = store.tronaccs_profiles()
        self.store = store
        self.ai_key = ai_key
        self.ai_model = ai_model
        self.web_info = WebAppInfo(web_url)
        self.web_runner = None
        self.http = None
        self.market = None
        self.tronaccs = None
        self.task = None
        self.pending_input = None
        self.own_view = None
        self.scan_lock = asyncio.Lock()
        self.next_scan = {}
        self.last_error = {}

    async def start(self, app):
        self.http = httpx.AsyncClient(timeout=12, follow_redirects=False)
        self.market = Market(self.http)
        self.tronaccs = TronAccsMarket(self.http)
        self.web_runner = await start_web(self, app.bot, app.bot.token)
        LOG.warning("Веб-интерфейс слушает порт %s.", os.getenv("PORT", "3000"))
        self.task = asyncio.create_task(self.watch(app.bot), name="market-monitor")
        await app.bot.set_my_commands([
            BotCommand("start", "Главное меню"),
            BotCommand("accounts", "Профили LZT и TronAccs"),
            BotCommand("balance", "Баланс выбранного профиля"),
            BotCommand("categories", "Категории мониторинга"),
            BotCommand("myads", "Мои объявления"),
            BotCommand("settings", "Фильтры, сборы и прибыль"),
            BotCommand("scan", "Проверить новые объявления"),
            BotCommand("draft", "Черновик по ID лота"),
            BotCommand("cancel", "Отменить ввод"),
        ])
        await self.set_web_button(app.bot)

    async def set_web_button(self, bot):
        try:
            await bot.set_chat_menu_button(self.owner, MenuButtonWebApp("LolzMonitor", self.web_info))
        except TelegramError as exc:
            LOG.warning("Кнопка меню Telegram: %s", type(exc).__name__)

    async def stop(self, _app):
        if self.web_runner is not None:
            await self.web_runner.cleanup()
            self.web_runner = None
        if self.task is not None:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
            self.task = None
        if self.http is not None:
            await self.http.aclose()
            self.http = None

    def authorized(self, update):
        return (
            update.effective_user is not None and update.effective_user.id == self.owner
            and update.effective_chat is not None and update.effective_chat.type == "private"
        )

    async def reply(self, update, text, markup=BACK):
        if markup is MENU:
            first = (InlineKeyboardButton("📊 Открыть LolzMonitor", web_app=self.web_info),)
            markup = InlineKeyboardMarkup((first, *MENU.inline_keyboard))
        await update.effective_message.reply_text(
            text, reply_markup=markup, disable_web_page_preview=True, do_quote=False,
        )

    def selected(self):
        alias = self.store.active()
        if alias is None or alias not in self.tokens:
            raise MarketError("Подключи или выбери профиль в разделе «Профили».")
        return alias

    def market_key(self, alias):
        return "tronaccs" if alias in self.tronaccs_profiles else "lzt"

    def market_for(self, alias):
        return self.tronaccs if self.market_key(alias) == "tronaccs" else self.market

    def filter_fields(self, alias, rules):
        blocked = set()
        if rules["category"] != "telegram":
            blocked.add("countries")
        if self.market_key(alias) == "tronaccs":
            blocked.update(TRON_UNAVAILABLE_FILTERS)
        return [key for key in FIELDS if key not in blocked]

    async def command(self, update, context):
        if not self.authorized(update):
            return
        command = update.effective_message.text.split()[0].split("@")[0]
        action = {
            "/start": "menu", "/cancel": "menu", "/accounts": "accounts",
            "/balance": "balance", "/settings": "settings", "/scan": "scan",
            "/categories": "categories", "/myads": "own",
            "/draft": "draft:" + (context.args[0] if context.args else ""),
        }[command]
        self.pending_input = None
        if command == "/start":
            await self.set_web_button(context.bot)
            action = {
                ("add_lzt",): "add-token", ("add_tron",): "add-tron-token",
            }.get(tuple(context.args), action)
        await self.dispatch(update, context.bot, action)

    async def callback(self, update, context):
        query = update.callback_query
        if not self.authorized(update):
            await query.answer()
            return
        await query.answer()
        self.pending_input = None
        await self.dispatch(update, context.bot, query.data)

    async def text_input(self, update, _context):
        if not self.authorized(update):
            return
        if self.pending_input is None:
            await self.reply(update, "Выбери действие в меню.", MENU)
            return
        alias, key = self.pending_input
        if key in TOKEN_ACTIONS:
            await self.connect_token(update, TOKEN_ACTIONS[key])
            return
        rules = self.store.get_rules(alias)
        try:
            changed = change_setting(rules, key, update.effective_message.text, self.market_key(alias))
        except (ValueError, OverflowError) as exc:
            message = str(exc)
            if not message or message.startswith("invalid literal"):
                message = "Введи число в допустимом диапазоне."
            await self.reply(update, f"{message}\n{FIELDS[key][1]}")
            return
        self.store.save_rules(alias, changed)
        self.pending_input = None
        await self.show_settings(update, alias)

    async def dispatch(self, update, bot, action):
        try:
            if action == "menu":
                await self.reply(update, "📊 LolzMonitor · мониторинг и оценка цен", MENU)
            elif action == "accounts":
                await self.show_accounts(update)
            elif action in TOKEN_ACTIONS:
                self.pending_input = (None, action)
                market_label = MARKET_CLASSES[TOKEN_ACTIONS[action]].label
                await self.reply(update, f"Пришли API-токен {market_label} одним сообщением. Отмена — /cancel.")
            elif action.startswith("add:"):
                alias = action.removeprefix("add:")
                if alias not in self.tokens:
                    raise MarketError("Токен этого профиля отсутствует в настройках запуска.")
                name, balance = await self.market_for(alias).profile(self.tokens[alias])
                self.store.add(alias, name)
                await self.reply(update, f"Подключён профиль {name}.\nБаланс: {rub(balance)}", MENU)
            elif action.startswith("use:"):
                alias = action.removeprefix("use:")
                if alias not in self.tokens or self.store.get_rules(alias) is None:
                    raise MarketError("Этот профиль больше не доступен.")
                self.store.select(alias)
                await self.reply(update, f"Выбран профиль {alias}.", MENU)
            elif action == "balance":
                alias = self.selected()
                market = self.market_for(alias)
                name, balance = await market.profile(self.tokens[alias])
                text = f"{market.label} · {name}\nДоступный баланс: {rub(balance)}"
                if balance is None:
                    text += f"\n{market.label} не вернул распознаваемый баланс в рублях."
                await self.reply(update, text, MENU)
            elif action == "categories":
                await self.show_categories(update, self.selected())
            elif action.startswith("category:"):
                alias = self.selected()
                category = action.removeprefix("category:")
                if category not in self.market_for(alias).categories:
                    raise MarketError("Категория не найдена.")
                async with self.scan_lock:
                    rules = self.store.get_rules(alias)
                    self.store.save_rules(alias, switch_category(rules, category))
                    self.next_scan.pop(alias, None)
                    self.last_error.pop(alias, None)
                await self.show_categories(update, alias)
            elif action == "own":
                await self.show_own_listings(update, self.selected(), reset=True)
            elif action.startswith("own:"):
                page = positive_int(action.removeprefix("own:"))
                if page is None:
                    raise MarketError("Страница объявлений не найдена.")
                await self.show_own_listings(update, self.selected(), page)
            elif action == "settings":
                await self.show_settings(update, self.selected())
            elif action.startswith("set:"):
                key = action.removeprefix("set:")
                if key not in FIELDS:
                    raise MarketError("Такой настройки нет.")
                alias = self.selected()
                rules = self.store.get_rules(alias)
                if key not in self.filter_fields(alias, rules):
                    raise MarketError("Этот фильтр недоступен для выбранной площадки или категории.")
                self.pending_input = (alias, key)
                help_text = FIELDS[key][1]
                if key == "countries" and self.market_key(alias) == "tronaccs":
                    help_text += " Введи * для всех стран."
                if key == "origins" and rules["category"] != "telegram":
                    help_text = "Укажи происхождение через запятую. Доступны personal и autoreg."
                await self.reply(update, help_text)
            elif action == "monitor":
                await self.show_monitor(update, self.selected())
            elif action == "toggle":
                alias = self.selected()
                rules = self.store.get_rules(alias)
                self.set_enabled(alias, not rules["enabled"])
                await self.show_monitor(update, alias)
            elif action == "scan":
                alias = self.selected()
                result = await self.scan(bot, alias, manual=True)
                await self.reply(update, f"{alias}: совпало по основным фильтрам {result[0]}. В историю добавлено {result[1]}.", MENU)
            elif action == "history":
                await self.show_history(update, self.selected())
            elif action.startswith("draft:"):
                reference = action.removeprefix("draft:")
                alias, separator, raw_id = reference.partition(":")
                if not separator:
                    alias, raw_id = self.selected(), reference
                if alias not in self.tokens:
                    raise MarketError("Этот профиль больше не доступен.")
                await self.show_draft(update, alias, raw_id)
            else:
                await self.reply(update, "Открой главное меню.", MENU)
        except MarketError as exc:
            await self.reply(update, str(exc), MENU)

    async def show_accounts(self, update):
        active = self.store.active()
        connected = {row["alias"]: row["label"] for row in self.store.profiles()}
        rows = [[button("➕ LZT", "add-token"), button("➕ TronAccs", "add-tron-token")]]
        for alias in sorted(self.tokens):
            if alias in connected:
                prefix = "✓ " if alias == active else ""
                rows.append([button(f"{prefix}{alias} · {connected[alias]}", f"use:{alias}")])
            else:
                rows.append([button(f"Добавить {alias}", f"add:{alias}")])
        rows.append([button("🏠 В меню", "menu")])
        text = "Выбери профиль для баланса, настроек и истории."
        if not self.tokens:
            text = "Выбери площадку и пришли её API-токен."
        await self.reply(update, text, keyboard(rows))

    async def connect_token(self, update, market_key):
        market = self.tronaccs if market_key == "tronaccs" else self.market
        source = update.effective_message
        token = re.sub(r"^Bearer\s+", "", source.text.strip(), flags=re.IGNORECASE)
        deletion_note = ""
        try:
            await source.delete()
        except TelegramError:
            deletion_note = "\nУдали сообщение с токеном из чата."

        if not re.fullmatch(r"[!-~]{8,512}", token):
            await self.reply(update, f"Нужен API-токен {market.label} без пробелов. Пришли его ещё раз." + deletion_note)
            return
        try:
            profile = await market.get_profile(token)
            if profile.identity is None:
                raise MarketError(f"{market.label} не вернул имя или ID профиля. Проверь права токена.")
            alias = self.store.alias_for_identity(profile.identity)
            if alias is None:
                alias = next((name for name, known in self.tokens.items()
                              if self.market_key(name) == market_key and known == token), None)
            if alias not in self.tokens and len(self.tokens) >= MAX_PROFILES:
                raise MarketError(f"Достигнут лимит в {MAX_PROFILES} подключённых профилей.")
            if alias is None:
                used = set(self.tokens) | {row["alias"] for row in self.store.profiles()}
                prefix = "TRON" if market_key == "tronaccs" else "LZT"
                alias = next(f"{prefix}_{index}" for index in count(1) if f"{prefix}_{index}" not in used)
            self.store.save_token(alias, profile.name, profile.identity, token)
        except MarketError as exc:
            await self.reply(update, str(exc) + deletion_note)
            return
        except (OSError, ValueError, sqlite3.Error) as exc:
            LOG.error("Не удалось сохранить API-токен: %s", type(exc).__name__)
            await self.reply(update, "Не удалось сохранить профиль. Проверь доступность папки данных." + deletion_note)
            return
        self.tokens[alias] = token
        if market_key == "tronaccs":
            self.tronaccs_profiles.add(alias)
        self.pending_input = None
        self.own_view = None
        self.next_scan.pop(alias, None)
        self.last_error.pop(alias, None)
        await self.reply(update, f"Подключён профиль {profile.name} на {market.label}.\nБаланс: {rub(profile.balance)}" + deletion_note, MENU)

    async def show_categories(self, update, alias):
        current = self.store.get_rules(alias)["category"]
        market = self.market_for(alias)
        items = [button(f"{'✅ ' if category == current else ''}{name}", f"category:{category}")
                 for category, (name, _category_id) in market.categories.items()]
        rows = [items[i:i + 2] for i in range(0, len(items), 2)]
        rows.append([button("⚙️ Фильтры категории", "settings"), button("🏠 В меню", "menu")])
        await self.reply(update, f"🗂 Категории {market.label}\nПрофиль {alias} · {category_title(current)}", keyboard(rows))

    async def show_own_listings(self, update, alias, page=1, reset=False):
        page_size = 6
        market = self.market_for(alias)
        if reset or self.own_view is None or self.own_view["alias"] != alias:
            items, cursor = await market.own_listings(self.tokens[alias])
            self.own_view = {"alias": alias, "items": items, "cursor": cursor}
            page = 1

        view = self.own_view
        page = min(page, len(view["items"]) // page_size + 1)
        start = (page - 1) * page_size
        while start + page_size > len(view["items"]) and view["cursor"] is not None:
            incoming, cursor = await market.own_listings(self.tokens[alias], view["cursor"])
            seen = {lot.id for lot in view["items"]}
            extra = [lot for lot in incoming if lot.id not in seen]
            view["items"].extend(extra)
            view["cursor"] = cursor if extra else None

        total = len(view["items"])
        if start >= total > 0:
            page = (total + page_size - 1) // page_size
            start = (page - 1) * page_size
        page_items = view["items"][start:start + page_size]
        text = f"📋 Мои объявления · {market.label} · {alias}\nСтраница {page}"
        if not page_items:
            text += "\n\n📭 Объявлений пока нет."
        rows = []
        for lot in page_items:
            text += f"\n\n#{lot.id} · {lot.title}\n{lot.category} · {lot.price} · {lot.status}"
            rows.append([InlineKeyboardButton(f"↗ Открыть #{lot.id}", url=market.item_url(lot.id))])
        pager = []
        if page > 1:
            pager.append(button("⬅ Назад", f"own:{page - 1}"))
        if start + page_size < total or view["cursor"] is not None:
            pager.append(button("Дальше ➡", f"own:{page + 1}"))
        if pager:
            rows.append(pager)
        rows.append([button("🔄 Обновить", "own"), button("🏠 В меню", "menu")])
        await self.reply(update, text, keyboard(rows))

    async def show_settings(self, update, alias):
        rules = self.store.get_rules(alias)
        rows = [[button(f"{FIELDS[name][0]} · {display_setting(rules, name)}"[:95], f"set:{name}")]
                for name in self.filter_fields(alias, rules)]
        rows.append([button("🗂 Категории", "categories"), button("🏠 В меню", "menu")])
        await self.reply(update, f"⚙️ {alias} · {category_title(rules['category'])}\nНажми на параметр, чтобы изменить.", keyboard(rows))

    def set_enabled(self, alias, enabled):
        rules = self.store.get_rules(alias)
        self.store.save_rules(alias, {**rules, "enabled": enabled})
        self.next_scan.pop(alias, None)

    async def show_monitor(self, update, alias):
        rules = self.store.get_rules(alias)
        status = "включён" if rules["enabled"] else "на паузе"
        text = f"📡 {alias} · {category_title(rules['category'])}\nМониторинг {status}. Опрос раз в {rules['interval']} сек."
        if alias in self.last_error:
            text += "\nПоследняя ошибка: " + self.last_error[alias]
        rows = [[button("Пауза" if rules["enabled"] else "Включить мониторинг", "toggle")],
                [button("🏠 В меню", "menu")]]
        await self.reply(update, text, keyboard(rows))

    async def show_history(self, update, alias):
        category = self.store.get_rules(alias)["category"]
        offers = self.store.history(alias, category=category)
        if not offers:
            await self.reply(update, "Пока нет лотов в истории. Запусти проверку.", MENU)
            return
        rows = [[button(f"#{entry['lot']['id']} · {rub(entry['lot']['cents'])}", f"draft:{alias}:{entry['lot']['id']}")]
                for entry in offers]
        rows.append([button("🏠 В меню", "menu")])
        await self.reply(update, f"🕒 Последние лоты · {category_title(category)} · {alias}", keyboard(rows))

    async def show_draft(self, update, alias, raw_id):
        lot_id = positive_int(raw_id)
        entry = self.store.offer(alias, lot_id) if lot_id else None
        if entry is None:
            await self.reply(update, "Лот должен быть в истории этого профиля. Открой «Последние лоты».", MENU)
            return

        text = self.offer_text(alias, entry)
        if self.market_key(alias) == "lzt":
            draft = await self.make_draft(entry["lot"])
            text += "\n\nЧерновик к проверке\n" + draft
        await self.reply(update, text, self.offer_buttons(alias, lot_id, details=False))

    async def make_draft(self, lot):
        if self.ai_key:
            return await self.write_draft(lot)
        origin = ORIGIN_LABELS[lot["origin"]]
        delivery = lot["delivery"] or "уточнить"
        title = category_title(lot.get("category", "telegram"))
        location = f" · {lot['country']}" if lot.get("country") else ""
        return (f"{title}{location}\n"
                f"По данным объявления происхождение — {origin}. "
                f"Формат выдачи — {delivery}. Гарантию уточнить перед публикацией.")

    async def write_draft(self, lot):
        facts = {
            "category": category_title(lot.get("category", "telegram")),
            "country": lot["country"] or None,
            "declared_origin": ORIGIN_LABELS[lot["origin"]],
            "declared_delivery": lot["delivery"] or None,
        }
        try:
            answer = await self.http.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.ai_key}"},
                json={
                    "model": self.ai_model,
                    "max_completion_tokens": 550,
                    "messages": [
                        {"role": "system", "content": "Сделай короткий русский черновик карточки: заголовок и 2 предложения. Используй только переданные характеристики. Они заявлены в объявлении. Не обещай качество, гарантию, верификацию или доступ. Не включай реквизиты или инструкции входа. Недостающие сведения отметь для ручной проверки."},
                        {"role": "user", "content": json.dumps(facts, ensure_ascii=False)},
                    ],
                },
            )
            answer.raise_for_status()
            content = answer.json()["choices"][0]["message"]["content"]
        except (httpx.HTTPError, KeyError, TypeError, IndexError, ValueError) as exc:
            raise MarketError("Не удалось сформировать черновик через OpenAI. Проверь API-ключ и модель.") from exc
        if not isinstance(content, str) or not content.strip():
            raise MarketError("OpenAI вернул пустой черновик.")
        return content.strip()[:1200]

    def offer_buttons(self, alias, lot_id, details=True):
        market = self.market_for(alias)
        rows = [[InlineKeyboardButton(f"↗ Открыть лот на {market.label}", url=market.item_url(lot_id))]]
        if details and self.market_key(alias) == "lzt":
            rows.append([button("📝 Посмотреть черновик", f"draft:{alias}:{lot_id}")])
        return keyboard(rows)

    def offer_text(self, alias, entry):
        lot, quote = entry["lot"], entry["quote"]
        status = entry["interest"]
        category = category_title(lot.get("category", "telegram"))
        country = f" · {lot['country']}" if lot.get("country") else ""
        if self.market_key(alias) == "tronaccs":
            return (f"🔎 TronAccs · {alias} · {category}{country} · лот #{lot['id']}\n"
                    f"{lot['title']}\nЦена лота: {rub(lot['cents'])}")
        return (
            f"🔎 {alias} · {category}{country} · лот #{lot['id']}\n"
            f"{lot['title']}\n"
            f"Цена лота: {rub(lot['cents'])}\n"
            f"Минимум похожих: {rub(quote['minimum'])}\n"
            f"Оценка выставления: {rub(quote['proposed'])}\n"
            f"Ожидаемая прибыль: {rub(quote['net'])} · {status}\n"
            f"Похожих предложений у разных продавцов: {quote['count']}\n"
            f"Формат по объявлению: {lot['delivery'] or 'не указан'}"
        )

    async def scan(self, bot, alias, manual=False):
        async with self.scan_lock:
            rules = self.store.get_rules(alias)
            if not manual and not rules["enabled"]:
                return 0, 0
            now = monotonic()
            if now < self.next_scan.get(alias, 0):
                if not manual:
                    return 0, 0
                raise MarketError("Проверка уже недавно выполнялась. Подожди до следующего интервала.")
            self.next_scan[alias] = now + rules["interval"]
            try:
                result = await self.scan_catalog(bot, alias, rules)
            except MarketError as exc:
                self.last_error[alias] = str(exc)
                self.next_scan[alias] = now + max(rules["interval"], 120)
                raise
            self.last_error.pop(alias, None)
            return result

    async def scan_catalog(self, bot, alias, rules):
        found = new = 0
        token = self.tokens[alias]
        category = rules["category"]
        market_key = self.market_key(alias)
        async for recent, pool in self.market_for(alias).catalog_batches(token, rules):
            for lot in recent:
                if not matches(lot, rules, market_key):
                    continue
                found += 1
                quote = quote_for(lot, pool, rules)
                if market_key == "lzt" and rules["only_profitable"] and (quote.net is None or quote.net < rules["min_profit"]):
                    continue
                new += int(self.store.remember(alias, {
                    "lot": asdict(lot), "quote": asdict(quote), "interest": quote.interest(rules),
                }))
        for entry in self.store.pending(alias, rules["alerts"], category=category):
            lot_id = entry["lot"]["id"]
            await bot.send_message(
                self.owner, self.offer_text(alias, entry), reply_markup=self.offer_buttons(alias, lot_id),
                disable_web_page_preview=True,
            )
            self.store.sent(alias, lot_id)
        return found, new

    async def watch(self, bot):
        while True:
            for profile in self.store.profiles():
                alias = profile["alias"]
                if alias in self.tokens:
                    try:
                        await self.scan(bot, alias)
                    except (MarketError, TelegramError) as exc:
                        LOG.warning("Мониторинг %s: %s", alias, type(exc).__name__)
            await asyncio.sleep(5)


def environment():
    load_dotenv(ROOT / ".env")
    token = os.environ.get("BOT_TOKEN", "").strip()
    owner = positive_int(os.environ.get("TG_OWNER_ID"))
    if not token or owner is None:
        raise SystemExit("Заполни BOT_TOKEN и числовой TG_OWNER_ID в .env.")
    prefix = "LZT_TOKEN__"
    tokens = {
        name.removeprefix(prefix): value.strip()
        for name, value in os.environ.items()
        if name.startswith(prefix)
        and re.fullmatch(r"[A-Z0-9_]{1,24}", name.removeprefix(prefix)) and value.strip()
    }
    if len(tokens) > MAX_PROFILES:
        raise SystemExit(f"Укажи до {MAX_PROFILES} профилей LZT на один экземпляр бота.")
    return token, owner, tokens


async def on_error(_update, context):
    LOG.error("Ошибка обработки Telegram: %s", type(context.error).__name__)


def main():
    os.umask(0o077)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    token, owner, tokens = environment()
    web_url = os.getenv("WEBAPP_URL", "https://lolzmonitor.bothost.tech/").strip()
    parsed_url = urlsplit(web_url)
    if parsed_url.scheme != "https" or not parsed_url.netloc or parsed_url.username:
        raise SystemExit("WEBAPP_URL должен быть публичным HTTPS-адресом мини-аппа.")
    data_dir = Path(os.environ.get("LZT_DATA_DIR", str(ROOT / "data"))).expanduser()
    data_dir.mkdir(parents=True, exist_ok=True)
    with (data_dir / "bot.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Бот уже запущен с этой папкой данных.") from None
        store = Store(data_dir / "tracker.sqlite3")
        try:
            tracker = Tracker(owner, tokens, store, os.environ.get("OPENAI_API_KEY", "").strip(),
                              os.environ.get("OPENAI_MODEL", "gpt-4.1-mini"), web_url)
            app = (Application.builder().token(token).post_init(tracker.start)
                   .post_stop(tracker.stop).post_shutdown(tracker.stop).build())
            app.add_handler(CommandHandler(
                ["start", "cancel", "accounts", "balance", "categories", "myads", "settings", "scan", "draft"], tracker.command,
            ))
            app.add_handler(CallbackQueryHandler(tracker.callback))
            app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, tracker.text_input))
            app.add_error_handler(on_error)
            app.run_polling(allowed_updates=["message", "callback_query"])
        finally:
            store.db.close()


if __name__ == "__main__":
    main()
