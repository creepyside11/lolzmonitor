import hmac
import json
import os
import re
import time
from dataclasses import asdict
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web
from telegram.error import TelegramError

from market import MarketError, category_title, change_setting, minor_units, positive_int


PUBLIC = Path(__file__).resolve().parent / "web"
MAX_AUTH_AGE = 3600
PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' https://telegram.org; "
        "style-src 'self'; img-src 'self'; font-src 'self'; connect-src 'self'; "
        "base-uri 'none'; form-action 'none'; object-src 'none'; "
        "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}
ASSETS = {
    "logo.png", "market-banner.webp", "radar-background.webp", "onest.woff", "OFL-Onest.txt",
}


def reject(message, status=400):
    return web.json_response({"error": message}, status=status)


def telegram_identity(init_data, secret, now=None):
    if not init_data or len(init_data) > 12_000:
        return None
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True, max_num_fields=32)
        fields = dict(pairs)
        if len(pairs) != len(fields):
            return None
        signature = fields.pop("hash")
        if not re.fullmatch(r"[a-f0-9]{64}", signature):
            return None
        check_string = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
        expected = hmac.digest(secret, check_string.encode(), "sha256").hex()
        if not hmac.compare_digest(signature, expected):
            return None
        age = (time.time() if now is None else now) - int(fields["auth_date"])
        if not -30 <= age <= MAX_AUTH_AGE:
            return None
        user = json.loads(fields["user"])
        user_id = user.get("id") if isinstance(user, dict) else None
        if type(user_id) is int and user_id > 0:
            return user_id
    except (ValueError, KeyError, TypeError):
        return None
    return None


@web.middleware
async def response_headers(request, handler):
    try:
        response = await handler(request)
    except web.HTTPException as exc:
        response = exc
    response.headers.update(PAGE_HEADERS)
    response.headers["Cache-Control"] = "no-store" if request.path.startswith("/api/") else "no-cache"
    return response


async def index(_request):
    return web.FileResponse(PUBLIC / "index.html")


async def frontend_file(request):
    name = request.match_info.get("file") or request.path.lstrip("/")
    if name not in ASSETS and name not in {"app.js", "style.css"}:
        raise web.HTTPNotFound()
    return web.FileResponse(PUBLIC / ("assets" if name in ASSETS else "") / name)


async def health(_request):
    return web.json_response({"ok": True})


class MiniEndpoints:
    def __init__(self, tracker, bot, token):
        self.tracker = tracker
        self.bot = bot
        self.secret = hmac.digest(b"WebAppData", token.encode(), "sha256") if token else b""

    def secure(self, action):
        async def handler(request):
            if self.tracker is None:
                return reject("Открой мини-апп из чата бота в Telegram.", 401)
            user_id = telegram_identity(request.headers.get("X-Telegram-Init-Data", ""), self.secret)
            if user_id is None:
                return reject("Сеанс Telegram истёк или не подтверждён. Закрой и открой мини-апп заново.", 401)
            if user_id != self.tracker.owner:
                return reject("Панель доступна только владельцу бота.", 403)
            try:
                return web.json_response(await action(request))
            except MarketError as exc:
                return reject(str(exc), 422)
            except ValueError as exc:
                message = str(exc)
                if message.startswith("invalid literal"):
                    message = "В числовом поле должно быть число."
                return reject(message or "Проверь данные запроса.")
            except TelegramError:
                return reject("Telegram временно не отвечает. Проверь историю и повтори позже.", 502)
        return handler

    async def payload(self, request):
        if request.content_type != "application/json":
            raise ValueError("Ожидается JSON-запрос.")
        try:
            body = await request.json()
        except (ValueError, UnicodeError) as exc:
            raise ValueError("Некорректный JSON-запрос.") from exc
        if not isinstance(body, dict):
            raise ValueError("Ожидается объект JSON.")
        return body

    def active_for(self, body):
        alias = self.tracker.selected()
        if body.get("alias") != alias:
            raise ValueError("Активный профиль изменился. Открой нужный профиль заново.")
        return alias

    async def state(self, _request):
        store = self.tracker.store
        labels = {row["alias"]: row["label"] for row in store.profiles()}
        profiles = [
            {
                "alias": alias, "label": labels.get(alias, alias), "connected": alias in labels,
                "market": self.tracker.market_key(alias),
            }
            for alias in sorted(self.tracker.tokens)
        ]
        selected = store.active()
        active = selected if selected in self.tracker.tokens and selected in labels else None
        rules = store.get_rules(active) if active else None
        category = rules["category"] if rules else "telegram"
        return {
            "active": active,
            "bot_username": getattr(self.bot, "username", None),
            "profiles": profiles,
            "rules": rules,
            "category_label": category_title(category),
            "offers": store.history(active, limit=30, category=category) if active else [],
            "last_error": self.tracker.last_error.get(active, ""),
        }

    async def balance(self, _request):
        alias = self.tracker.selected()
        market = self.tracker.market_for(alias)
        _name, balance = await market.profile(self.tracker.tokens[alias])
        return {
            "alias": alias,
            "value": balance,
            "error": "" if balance is not None else f"{market.label} не вернул баланс в рублях.",
        }

    async def own(self, request):
        alias = self.active_for(request.query)
        market = self.tracker.market_for(alias)
        after = request.query.get("after")
        if after is not None and not 1 <= len(after) <= 250:
            raise ValueError("Страница объявлений не найдена.")
        items, cursor = await market.own_listings(self.tracker.tokens[alias], after)
        return {
            "alias": alias, "after": cursor,
            "items": [asdict(lot) for lot in items],
        }

    async def profile(self, request):
        alias = (await self.payload(request)).get("alias")
        if not isinstance(alias, str) or alias not in self.tracker.tokens:
            raise ValueError("В настройках запуска нет такого профиля.")
        if self.tracker.store.get_rules(alias) is None:
            label, _balance = await self.tracker.market_for(alias).profile(self.tracker.tokens[alias])
            self.tracker.store.add(alias, label)
        else:
            self.tracker.store.select(alias)
        return {"active": alias}

    async def monitor(self, request):
        body = await self.payload(request)
        alias = self.active_for(body)
        enabled = body.get("enabled")
        if type(enabled) is not bool:
            raise ValueError("Укажи новый статус мониторинга.")
        self.tracker.set_enabled(alias, enabled)
        return {"enabled": enabled}

    async def rules(self, request):
        body = await self.payload(request)
        alias = self.active_for(body)
        values = body.get("values")
        rules = self.tracker.store.get_rules(alias)
        if not isinstance(values, dict) or set(values) - set(self.tracker.filter_fields(alias, rules)):
            raise ValueError("Неизвестные параметры фильтров.")
        if any(not isinstance(value, str) or len(value) > 250 for value in values.values()):
            raise ValueError("Формат одного из полей не поддерживается.")

        if body.get("category", rules["category"]) != rules["category"]:
            raise ValueError("Категория изменилась в боте. Открой настройки заново.")
        order = ["countries", "origins", "sellers", "keywords", "price_min", "price_max",
                 "min_profit", "fee", "extra", "interval", "comparables", "alerts", "only_profitable"]
        incoming_min = minor_units(values.get("price_min"))
        if incoming_min is not None and incoming_min > rules["price_max"] and "price_max" in values:
            pos = order.index("price_min")
            order[pos:pos + 2] = ["price_max", "price_min"]

        for key in order:
            if key not in values:
                continue
            if key == "fee" and not values[key].strip():
                rules = {**rules, "fee": None}
            else:
                rules = change_setting(rules, key, values[key], self.tracker.market_key(alias))
        if rules["only_profitable"] and rules["fee"] is None:
            raise ValueError("Для фильтра по прибыли укажи сбор с продажи.")
        self.tracker.store.save_rules(alias, rules)
        return {"rules": rules}

    async def scan(self, request):
        alias = self.active_for(await self.payload(request))
        found, added = await self.tracker.scan(self.bot, alias, manual=True)
        return {"found": found, "added": added}

    async def draft(self, request):
        lot_id = positive_int((await self.payload(request)).get("id"))
        alias = self.tracker.selected()
        if self.tracker.market_key(alias) == "tronaccs":
            raise ValueError("Черновики доступны для профилей LZT.")
        entry = self.tracker.store.offer(alias, lot_id) if lot_id else None
        if entry is None:
            raise ValueError("В истории выбранного профиля нет такого лота.")
        return {"text": await self.tracker.make_draft(entry["lot"])}


def create_web_app(tracker=None, bot=None, token=""):
    app = web.Application(middlewares=[response_headers], client_max_size=16_384)
    app.router.add_get("/", index)
    app.router.add_get("/healthz", health)
    app.router.add_get("/style.css", frontend_file)
    app.router.add_get("/app.js", frontend_file)
    app.router.add_get("/assets/{file}", frontend_file)

    api = MiniEndpoints(tracker, bot, token)
    for name in ("state", "balance", "own"):
        app.router.add_get(f"/api/{name}", api.secure(getattr(api, name)))
    for name in ("profile", "monitor", "rules", "scan", "draft"):
        app.router.add_post(f"/api/{name}", api.secure(getattr(api, name)))
    return app


async def start_web(tracker, bot, token):
    server = web.AppRunner(create_web_app(tracker, bot, token), access_log=None)
    await server.setup()
    try:
        await web.TCPSite(server, "0.0.0.0", int(os.getenv("PORT", "3000"))).start()
    except Exception:
        await server.cleanup()
        raise
    return server


if __name__ == "__main__":
    web.run_app(create_web_app(), host="127.0.0.1", port=int(os.getenv("PORT", "3000")), access_log=None)
