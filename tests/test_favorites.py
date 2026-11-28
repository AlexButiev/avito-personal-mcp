import pytest

from avito_personal_mcp.favorites import normalize_favorite

HREF = "/nizhniy_novgorod/tovary_dlya_kompyutera/zhestkiy_disk_wd_14tbtb_100_8183352498?context=x"


@pytest.mark.parametrize("noise", [["+400 бонусов"], []])
def test_normalize_favorite_skips_cashback_badge_link(noise) -> None:
    # Observed: the first listing link wraps the cashback badge, not the title.
    result = normalize_favorite(
        {
            "marker": "item-8183352498",
            "lines": [
                "+400 бонусов",
                "Жёсткий диск WD 14тб/TB (100%)",
                "20 000 ₽",
                "Нижегородская обл., Нижний Новгород, ул. Богдановича, 4к1",
                "р-н Нижегородский",
                "25 ноября, 7:19",
            ],
            "links": [
                {"href": HREF, "text": "+400 бонусов"},
                {"href": HREF, "text": "Жёсткий диск WD 14тб/TB (100%)"},
            ],
            "noise": noise,
        },
        "https://www.avito.ru",
    )

    assert result["title"] == "Жёсткий диск WD 14тб/TB (100%)"
    assert result["price"] == "20 000 ₽"
    assert result["location"] == (
        "Нижегородская обл., Нижний Новгород, ул. Богдановича, 4к1 р-н Нижегородский"
    )
    assert result["date"] == "25 ноября, 7:19"


def test_normalize_favorite_does_not_use_badge_as_title_fallback() -> None:
    result = normalize_favorite(
        {
            "marker": "item-8183352498",
            "lines": ["+1 200 бонусов", "Диск", "20 000 ₽"],
            "links": [{"href": HREF, "text": "+1 200 бонусов"}],
            "noise": ["+1 200 бонусов"],
        },
        "https://www.avito.ru",
    )
    assert result["title"] == "Диск"


def test_normalize_favorite_with_location_and_date() -> None:
    result = normalize_favorite(
        {
            "marker": "item-2320509622",
            "lines": [
                "Дубовая шепа и руководство по использованию",
                "350 ₽",
                "Волгоградская обл., Нехаевский р-н,",
                "Нехаевское сельское поселение, станица Нехаевская",
                "07 июля, 21:42",
            ],
            "links": [
                {
                    "href": "/nehaevskaya/produkty_pitaniya/dubovaya_shepa_2320509622?context=x",
                    "text": None,
                },
                {
                    "href": "/nehaevskaya/produkty_pitaniya/dubovaya_shepa_2320509622?context=x",
                    "text": "Дубовая шепа и руководство по использованию",
                },
            ],
        },
        "https://www.avito.ru",
    )

    assert result == {
        "id": 2320509622,
        "title": "Дубовая шепа и руководство по использованию",
        "url": "https://www.avito.ru/nehaevskaya/produkty_pitaniya/dubovaya_shepa_2320509622?context=x",
        "price": "350 ₽",
        "location": (
            "Волгоградская обл., Нехаевский р-н, "
            "Нехаевское сельское поселение, станица Нехаевская"
        ),
        "date": "07 июля, 21:42",
    }


def test_normalize_favorite_inactive_card_without_location() -> None:
    result = normalize_favorite(
        {
            "marker": "item-7655256815",
            "lines": ["Клюква,варенье", "159 ₽", "Найти похожие"],
            "links": [
                {
                    "href": "/syktyvkar/produkty_pitaniya/klyukvavarene_7655256815?context=x",
                    "text": "Клюква,варенье",
                },
                {
                    "href": "/selection-items?ids=7655256815&type=similar",
                    "text": "Найти похожие",
                },
            ],
        },
        "https://www.avito.ru",
    )

    assert result["id"] == 7655256815
    assert result["title"] == "Клюква,варенье"
    assert result["price"] == "159 ₽"
    assert result["location"] is None
    assert result["date"] is None
