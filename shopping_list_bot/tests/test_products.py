import pytest

from ..shopping_bot.products import Product, name_key, parse_products


def test_multiline_quantities_units_and_defaults():
    assert parse_products("Молоко — 2 л\nЯйця — 10 шт\nХліб\n- Філе — 0,5 кг") == [
        Product("Молоко", "2", "л"), Product("Яйця", "10", "шт"),
        Product("Хліб", "1", "шт"), Product("Філе", "0.5", "кг"),
    ]
    assert parse_products("Кока-кола — 1.250 l") == [Product("Кока-кола", "1.25", "л")]
    assert name_key("  МОЛОКО   2% ") == name_key("молоко 2%")


@pytest.mark.parametrize("text", [
    "", "Молоко — 0 л", "Молоко — -1 л", "Молоко — 10000 л",
    "Молоко — 1.1234 л", "Молоко — NaN", "Молоко — 2 відра",
    "/list", "x" * 81, "\n".join("Хліб" for _ in range(21)),
])
def test_invalid_input_is_rejected(text):
    with pytest.raises(ValueError):
        parse_products(text)
