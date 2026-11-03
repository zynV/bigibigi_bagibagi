from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal

MAX_QUANTITY = Decimal("9999")
UNITS = {"шт": "шт", "шт.": "шт", "pcs": "шт", "кг": "кг", "kg": "кг",
         "г": "г", "g": "г", "л": "л", "l": "л", "мл": "мл", "ml": "мл",
         "уп": "уп", "уп.": "уп", "пач": "пач", "пач.": "пач", "бан": "бан", "бан.": "бан"}
AMOUNT = re.compile(r"(\d+(?:[.,]\d{1,3})?)\s*([a-zа-яіїєґ.]+)?", re.IGNORECASE)


@dataclass(frozen=True)
class Product:
    name: str
    quantity: str
    unit: str


def quantity_text(value: Decimal) -> str:
    if not value.is_finite() or not 0 < value <= MAX_QUANTITY:
        raise ValueError("Кількість має бути більшою за 0 і не перевищувати 9999.")
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def name_key(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().replace("’", "'").split())


def parse_products(text: str) -> list[Product]:
    lines = [line.strip().removeprefix("- ").strip() for line in text.splitlines() if line.strip()]
    if not 1 <= len(lines) <= 20:
        raise ValueError("Надішліть від 1 до 20 продуктів, кожен з нового рядка.")
    result = []
    for line in lines:
        parts = re.split(r"\s+[—–-]\s*", line, maxsplit=1)
        name = " ".join(parts[0].split())
        if not name or len(name) > 80 or name.startswith("/"):
            raise ValueError("Назва продукту має містити від 1 до 80 символів.")
        amount, unit = "1", "шт"
        if len(parts) == 2:
            match = AMOUNT.fullmatch(parts[1].strip())
            if not match or (match[2] and match[2].casefold() not in UNITS):
                raise ValueError("Приклад: Молоко — 2 л. Одиниці: шт, кг, г, л, мл, уп, пач, бан.")
            amount = quantity_text(Decimal(match[1].replace(",", ".")))
            unit = UNITS.get((match[2] or "шт").casefold(), "шт")
        result.append(Product(name, amount, unit))
    return result
