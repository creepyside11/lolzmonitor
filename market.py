import asyncio
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from statistics import median

import httpx

API = "https://api.lzt.market"
TRON_API = "https://system-api.tronaccs.market"
TRON_CATEGORY = "telegram"
RUB_CODES = {"rub", "rur", "₽"}
CATEGORIES = {
    "telegram": ("Telegram", 24), "supercell": ("Supercell", 15),
    "steam": ("Steam", 1), "warface": ("Warface", 4),
    "roblox": ("Roblox", 31), "minecraft": ("Minecraft", 28),
    "hytale": ("Hytale", 8), "fortnite": ("Fortnite", None),
    "riot": ("Riot Games", 13), "epicgames": ("Epic Games", 9),
    "ea": ("EA", 3), "uplay": ("Ubisoft", 5),
    "socialclub": ("Rockstar", 7), "battlenet": ("Battle.net", 11),
    "escape-from-tarkov": ("Escape from Tarkov", 18),
    "world-of-tanks": ("World of Tanks", 14), "wot-blitz": ("WoT Blitz", None),
    "mihoyo": ("HoYoverse", 17), "discord": ("Discord", 22),
    "tiktok": ("TikTok", 20), "instagram": ("Instagram", 10),
    "chatgpt": ("ИИ и подписки", 6), "capcut": ("CapCut", None),
    "vpn": ("VPN", 19), "gifts": ("Подарки", 30),
}
CATEGORY_NAMES = {number: label for label, number in CATEGORIES.values() if number}
OWN_STATES = {
    "active": "В продаже", "paid": "Продано", "sold": "Продано",
    "closed": "Закрыто", "deleted": "Удалено", "draft": "Черновик",
    "awaiting": "Ожидает публикации", "checking": "На проверке", "on_market": "В продаже",
}
TRON_UNAVAILABLE_FILTERS = {"origins", "min_profit", "fee", "extra", "comparables", "only_profitable"}

ORIGINS = {"self_registration", "personal", "autoreg"}
ORIGIN_LABELS = {
    "self_registration": "саморегистрация",
    "personal": "личная регистрация",
    "autoreg": "авторегистрация",
}
FIELDS = {
    "countries": ("Страны", "Коды через запятую, например US,KZ."),
    "origins": ("Происхождение", "Допустимые значения через запятую: self_registration, personal, autoreg."),
    "sellers": ("Продавцы", "Числовые ID через запятую или * для поиска по всем продавцам."),
    "keywords": ("Слова в названии", "Слова через запятую или * для поиска без ключевых слов."),
    "price_min": ("Цена от", "Минимальная цена закупки в рублях."),
    "price_max": ("Цена до", "Максимальная цена закупки в рублях."),
    "min_profit": ("Минимальная прибыль", "Минимальная расчётная прибыль в рублях."),
    "fee": ("Сбор при продаже", "Ставка в процентах. Введи актуальный сбор для своей категории, например 5."),
    "extra": ("Доп. расход", "Дополнительный расход на один лот в рублях."),
    "interval": ("Интервал", "Интервал проверки от 30 до 3600 секунд."),
    "comparables": ("Минимум аналогов", "Количество сопоставимых предложений от 2 до 10."),
    "alerts": ("Лотов за проверку", "Максимум уведомлений за одну проверку, от 1 до 10."),
    "only_profitable": ("Только с расчётной прибылью", "Введи «да» или «нет». Для фильтра нужна ставка сбора."),
}


def defaults():
    return {
        "category": "telegram", "countries": ["US", "KZ"], "origins": ["self_registration", "personal"],
        "sellers": [], "keywords": [], "price_min": 0, "price_max": 15_000,
        "min_profit": 1_000, "fee": None, "extra": 0, "interval": 60,
        "comparables": 3, "alerts": 4, "enabled": False, "only_profitable": False,
    }


def switch_category(rules, category):
    previous = rules["category"]
    if previous == category:
        return rules
    saved = {
        **rules.get("category_filters", {}),
        previous: {name: rules[name] for name in FIELDS},
    }
    settings = saved.get(category)
    if settings is None:
        settings = defaults()
        if category != "telegram":
            settings.update(origins=["personal", "autoreg"], price_max=1_000_000)
    return {
        **rules, **{name: settings[name] for name in FIELDS},
        "category": category, "category_filters": saved,
    }


def category_title(category):
    return CATEGORIES.get(category, (category, None))[0]


def minor_units(value):
    try:
        amount = Decimal(str(value).strip().replace(",", "."))
        if not amount.is_finite() or not 0 <= amount <= 1_000_000_000:
            return None
        return int((amount * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError):
        return None


def rub(amount):
    if amount is None:
        return "—"
    text = f"{Decimal(amount) / 100:.2f}".rstrip("0").rstrip(".")
    return f"{text.replace('.', ',')} ₽"


def bounded_int(value, low, high):
    result = int(value)
    if not low <= result <= high:
        raise ValueError(f"Введи целое число от {low} до {high}.")
    return result


def entries(raw, convert, optional=False, limit=20):
    if optional and raw == "*":
        return []
    parts = list(dict.fromkeys(convert(x.strip()) for x in raw.split(",") if x.strip()))
    if not 1 <= len(parts) <= limit:
        raise ValueError(f"Укажи от 1 до {limit} значений через запятую.")
    return parts


def change_setting(rules, key, raw, market="lzt"):
    raw = raw.strip()
    if key == "countries":
        value = entries(raw, str.upper, optional=market == "tronaccs", limit=5)
        if not all(re.fullmatch(r"[A-Z]{2}", code) for code in value):
            raise ValueError("Используй двухбуквенные коды стран, например US,KZ.")
    elif key == "origins":
        value = entries(raw, str.lower)
        available = ORIGINS if rules.get("category", "telegram") == "telegram" else {"personal", "autoreg"}
        if not set(value) <= available:
            raise ValueError("Доступны " + ", ".join(sorted(available)) + ".")
    elif key == "sellers":
        value = entries(raw, lambda x: bounded_int(x, 1, 2**53), optional=True)
    elif key == "keywords":
        value = entries(raw, str.casefold, optional=True)
        if any(len(x) > 40 for x in value):
            raise ValueError("Длина ключевого слова ограничена 40 символами.")
    elif key == "only_profitable":
        if raw.casefold() not in {"да", "нет"}:
            raise ValueError("Введи «да» или «нет».")
        value = raw.casefold() == "да"
        if value and rules["fee"] is None:
            raise ValueError("Сначала укажи ставку сбора.")
    elif key in {"interval", "comparables", "alerts"}:
        low, high = {"interval": (30, 3600), "comparables": (2, 10), "alerts": (1, 10)}[key]
        value = bounded_int(raw, low, high)
    elif key in {"price_min", "price_max", "min_profit", "fee", "extra"}:
        value = minor_units(raw)
        if value is None or value > (10_000 if key == "fee" else 10_000_000):
            raise ValueError("Некорректная сумма или процент.")
        if key == "price_min" and value > rules["price_max"]:
            raise ValueError("Минимальная цена выше максимальной.")
        if key == "price_max" and value < max(1, rules["price_min"]):
            raise ValueError("Максимальная цена ниже допустимой.")
    else:
        raise ValueError("Неизвестная настройка.")
    return {**rules, key: value}


def short_text(value, limit=120):
    return " ".join(str(value or "").split())[:limit]


def positive_int(value):
    if not re.fullmatch(r"[0-9]{1,16}", str(value)):
        return None
    return int(value) or None


def first_value(obj, *keys):
    return next((obj[k] for k in keys if k in obj and obj[k] is not None), None)


@dataclass(frozen=True)
class Lot:
    id: int
    title: str
    cents: int
    country: str
    origin: str
    seller: int | None
    delivery: str
    age_band: str = ""
    warranty: str = ""
    category: str = "telegram"

    @property
    def url(self):
        return f"https://lzt.market/{self.id}"


def delivery_kind(item, title):
    raw = first_value(item, "telegram_login_method", "telegram_login_type", "delivery_type")
    value = short_text(raw, 50).casefold() if raw is not None else title.casefold()
    code = bool(re.search(r"\b(?:sms|otp|code|смс|код\w*)\b", value))
    file = bool(re.search(r"\b(?:tdata|session|сесси\w*)\b", value))
    return {(True, False): "код", (False, True): "файлы", (True, True): "код и файлы"}.get((code, file), "")


def parse_lot(item, country, category="telegram"):
    if not isinstance(item, dict):
        return None
    lot_id = positive_int(item.get("item_id"))
    currency = short_text(first_value(item, "price_currency", "currency")).casefold()
    price = minor_units(item.get("price"))
    origin = short_text(first_value(item, "item_origin", "origin")).casefold()
    observed = short_text(first_value(item, "telegram_country_code", "telegram_country", "country_code")).upper()
    if (
        lot_id is None or price is None or price <= 0 or origin not in ORIGINS
        or (currency and currency not in RUB_CODES)
        or (category == "telegram" and re.fullmatch(r"[A-Z]{2}", observed) and observed != country)
    ):
        return None
    seller = item.get("seller") if isinstance(item.get("seller"), dict) else {}
    seller_id = positive_int(first_value(item, "user_id", "seller_id")) or positive_int(seller.get("user_id"))
    title = short_text(item.get("title")) or f"Лот {lot_id}"
    warranty = short_text(first_value(item, "guarantee_type", "warranty_type"), 32).casefold()
    if category != "telegram":
        return Lot(lot_id, title, price, "", origin, seller_id, "", warranty=warranty, category=category)
    age = first_value(item, "telegram_age_days", "age_days")
    if age is None:
        age_hint = re.search(r"(?:возраст|отл[её]жка|age)\D{0,7}([0-9]{1,4})\s*(?:дн|дней|day)", title.casefold())
        age = age_hint[1] if age_hint else None
    age = positive_int(age)
    bands = ((7, "до недели"), (30, "неделя–месяц"), (90, "1–3 месяца"),
             (365, "3–12 месяцев"), (10_000, "от года"))
    age_band = next((name for limit, name in bands if age is not None and age <= limit), "")
    return Lot(lot_id, title, price, country, origin, seller_id, delivery_kind(item, title), age_band, warranty)


def matches(lot, rules, market="lzt"):
    return (
        rules["price_min"] <= lot.cents <= rules["price_max"]
        and (market == "tronaccs" or lot.origin in rules["origins"])
        and (not rules["sellers"] or lot.seller in rules["sellers"])
        and all(word in lot.title.casefold() for word in rules["keywords"])
    )


@dataclass(frozen=True)
class Quote:
    minimum: int | None
    proposed: int | None
    net: int | None
    count: int

    def interest(self, rules):
        if self.net is None:
            return "не рассчитано"
        return "проходит порог" if self.net >= rules["min_profit"] else "ниже порога прибыли"


def quote_for(lot, pool, rules):
    nearby = [
        other for other in pool
        if lot.id != other.id and other.category == lot.category
        and other.country == lot.country and other.origin == lot.origin
        and (lot.seller is None or lot.seller != other.seller)
        and other.age_band == lot.age_band and other.warranty == lot.warranty
        and (
            bool(lot.delivery) and other.delivery == lot.delivery
            if lot.category == "telegram" else other.title.casefold() == lot.title.casefold()
        )
    ]
    prices = {}
    for other in sorted(nearby, key=lambda x: x.cents):
        if other.seller is not None:
            prices.setdefault(other.seller, other.cents)
    count = len(prices)
    if count < rules["comparables"]:
        return Quote(min(prices.values(), default=None), None, None, count)
    lowest = sorted(prices.values())[:max(5, rules["comparables"])]
    proposed = int(median(lowest))
    fee = rules["fee"]
    retained = None if fee is None else proposed * (10_000 - fee) // 10_000
    net = None if retained is None else retained - lot.cents - rules["extra"]
    return Quote(lowest[0], proposed, net, count)


class MarketError(Exception):
    pass


@dataclass(frozen=True)
class MarketProfile:
    name: str
    balance: int | None
    identity: str | None


@dataclass(frozen=True)
class OwnListing:
    id: int
    title: str
    category: str
    price: str
    status: str


def listing_rows(data, label="LZT"):
    items = data.get("items")
    if isinstance(items, dict):
        items = items.values()
    elif not isinstance(items, list):
        raise MarketError(f"{label} вернул объявления в неизвестном формате.")
    return [item for item in items if isinstance(item, dict)]


class Market:
    api = API
    label = "LZT"
    categories = CATEGORIES

    def __init__(self, http):
        self.http = http

    @staticmethod
    def item_url(lot_id):
        return f"https://lzt.market/{lot_id}"

    async def get(self, token, resource, params=None):
        try:
            response = await self.http.get(
                self.api + resource, params=params,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
        except httpx.RequestError as exc:
            raise MarketError(f"{self.label} не отвечает. Повтори попытку позже.") from exc

        if response.status_code in {401, 403}:
            raise MarketError(f"{self.label} отклонил API-токен или доступ к этому разделу.")
        if response.status_code == 429:
            raise MarketError(f"{self.label} ограничил частоту запросов. Увеличь интервал проверки.")
        if not response.is_success:
            raise MarketError(f"{self.label} вернул ошибку HTTP {response.status_code}.")
        try:
            data = response.json()
        except ValueError as exc:
            raise MarketError(f"{self.label} вернул ответ в неожиданном формате.") from exc
        if not isinstance(data, dict) or data.get("error") or data.get("errors"):
            raise MarketError(f"{self.label} отклонил запрос. Проверь токен и параметры фильтра.")
        return data

    async def profile(self, token):
        profile = await self.get_profile(token)
        return profile.name, profile.balance

    async def get_profile(self, token):
        data = await self.get(token, "/me")
        user = data.get("user", data.get("profile", data))
        if not isinstance(user, dict):
            raise MarketError("LZT вернул профиль в неизвестном формате.")
        market = user.get("market") if isinstance(user.get("market"), dict) else {}
        username = short_text(user.get("username"), 64)
        user_id = positive_int(first_value(user, "user_id", "id"))
        if user_id is not None:
            identity = f"id:{user_id}"
        else:
            identity = f"username:{username.casefold()}" if username else None
        name = username or short_text(user.get("name"), 64) or "Профиль LZT"
        fields = (
            (user, ("market_balance", "balance", "balance_rub")),
            (market, ("balance", "available")),
            (data, ("market_balance", "balance")),
        )
        balance = None
        for obj, keys in fields:
            raw = first_value(obj, *keys)
            if isinstance(raw, dict):
                if str(raw.get("currency", "rub")).lower() not in RUB_CODES:
                    continue
                raw = first_value(raw, "rub", "RUB", "amount", "value", "available")
            balance = minor_units(raw)
            if balance is not None:
                break
        currency = short_text(first_value(user, "balance_currency", "currency")).lower()
        if currency and currency not in RUB_CODES:
            balance = None
        return MarketProfile(name, balance, identity)

    async def listings(self, token, country, origins, order, category="telegram"):
        if category not in CATEGORIES:
            raise MarketError("Выбери категорию LZT.")
        query = [("order_by", order), ("currency", "rub")]
        if category == "telegram" and country:
            query.append(("country[]", country.lower()))
        query += [("origin[]", value) for value in origins]
        data = await self.get(token, "/" + category, params=query)
        parsed = [parse_lot(item, country, category) for item in listing_rows(data)]
        return [lot for lot in parsed if lot is not None]

    async def catalog_batches(self, token, rules):
        category = rules["category"]
        countries = rules["countries"] if category == "telegram" else [""]
        for country in countries:
            recent, low = await asyncio.gather(
                self.listings(token, country, rules["origins"], "pdate_to_down", category),
                self.listings(token, country, rules["origins"], "price_to_up", category),
            )
            yield recent, list({lot.id: lot for lot in [*recent, *low]}.values())

    async def own_listings(self, token, after=None):
        params = {"order_by": "pdate_to_down"}
        if after is not None:
            params["after"] = after
        data = await self.get(token, "/user/items", params=params)
        rows = {}
        for item in listing_rows(data):
            lot_id = positive_int(item.get("item_id"))
            if lot_id is None:
                continue
            category_id = positive_int(item.get("category_id"))
            category = CATEGORY_NAMES.get(category_id) or short_text(item.get("category_title"), 35)
            rows[lot_id] = own_listing(item, lot_id, category or "Категория не указана")
        pagination = data.get("pagination") if isinstance(data.get("pagination"), dict) else {}
        cursor = first_value(data, "next_cursor", "nextCursor", "next_after", "nextAfter", "nextPage")
        if cursor is None:
            cursor = first_value(pagination, "next_cursor", "nextCursor", "after")
        if not isinstance(cursor, (int, str)) or isinstance(cursor, bool) or len(str(cursor)) > 250:
            cursor = None
        return list(rows.values()), str(cursor) if cursor is not None and str(cursor) != after else None


def own_listing(item, lot_id, category):
    currency = short_text(first_value(item, "price_currency", "currency"), 8)
    cents = minor_units(item.get("price"))
    if currency and currency.casefold() not in RUB_CODES:
        price = "—" if cents is None else f"{Decimal(cents) / 100:g} {currency.upper()}"
    else:
        price = rub(cents)
    state = short_text(first_value(item, "item_state", "status"), 24).casefold()
    return OwnListing(
        lot_id, short_text(item.get("title"), 85) or f"Лот #{lot_id}",
        category, price, OWN_STATES.get(state, "Статус не указан"),
    )


class TronAccsMarket(Market):
    api = TRON_API
    label = "TronAccs"
    categories = {TRON_CATEGORY: CATEGORIES[TRON_CATEGORY]}

    @staticmethod
    def item_url(lot_id):
        return f"https://tronaccs.market/telegram/{lot_id}"

    async def get(self, token, resource, params=None):
        data = await super().get(token, resource, params)
        if data.get("status") != "ok":
            raise MarketError("TronAccs отклонил запрос. Проверь токен и его права.")
        return data

    async def get_profile(self, token):
        data = await self.get(token, "/me")
        user = data.get("user")
        if not isinstance(user, dict):
            raise MarketError("TronAccs вернул профиль в неизвестном формате.")
        name = short_text(user.get("username"), 64)
        user_id = positive_int(user.get("user_id"))
        currency = short_text(user.get("currency")).casefold()
        balance = minor_units(user.get("balance")) if currency in RUB_CODES else None
        account = f"id:{user_id}" if user_id else f"username:{name.casefold()}" if name else None
        return MarketProfile(name or "Профиль TronAccs", balance, f"tronaccs:{account}" if account else None)

    async def recent_listings(self, token, rules):
        params = {
            "category": TRON_CATEGORY, "orderBy": "time_add", "orderType": "DESC",
            "priceFrom": rules["price_min"] / 100, "priceTo": rules["price_max"] / 100,
        }
        lots = {}
        for page in range(1, 4):
            data = await self.get(token, "/items", {**params, "page": page})
            items = listing_rows(data, self.label)
            if not items:
                break
            for item in items:
                lot_id = positive_int(item.get("item_id"))
                cost = minor_units(first_value(item, "price_fees", "price"))
                country = short_text(first_value(item, "telegram_counrty", "telegram_country")).upper()
                if not re.fullmatch(r"[A-Z]{2}", country):
                    country = ""
                if (
                    lot_id is None or not cost
                    or short_text(item.get("price_currency")).casefold() not in RUB_CODES
                    or item.get("category") not in (None, TRON_CATEGORY)
                    or (rules["countries"] and country not in rules["countries"])
                ):
                    continue
                title = short_text(item.get("title")) or f"Лот {lot_id}"
                lots.setdefault(lot_id, Lot(
                    lot_id, title, cost, country, "", positive_int(item.get("seller_id")), "",
                ))
        return list(lots.values())

    async def catalog_batches(self, token, rules):
        yield await self.recent_listings(token, rules), []

    async def own_listings(self, token, after=None):
        page = positive_int(after) or 1
        data = await self.get(token, "/me/items", {
            "category": TRON_CATEGORY, "page": page, "orderBy": "time_add", "orderType": "DESC",
        })
        items = listing_rows(data, self.label)
        rows = {}
        for item in items:
            lot_id = positive_int(item.get("item_id"))
            if lot_id is not None:
                rows[lot_id] = own_listing(item, lot_id, category_title(TRON_CATEGORY))
        return list(rows.values()), str(page + 1) if items else None
