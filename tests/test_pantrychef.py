import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import clipper, db, main, ocr  # noqa: E402


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    db_file = tmp_path / "test_pantrychef.db"
    monkeypatch.setattr(db, "DB_PATH", str(db_file))
    monkeypatch.setattr(db, "DEFAULT_KITCHEN_NAME", "My Kitchen")
    db.init_db()
    return db_file


def test_parse_ingredient_line():
    res = clipper.parse_ingredient_line("1 1/2 cups shredded cheddar cheese")
    assert res["qty"] == 1.5
    assert res["unit"] == "cup"
    assert "cheddar cheese" in res["name"]


def test_guess_recipe_emoji_desserts_and_meals():
    assert clipper.guess_recipe_emoji("Fudge Chocolate Layer Cake", "Snacks") == "🍫"
    assert clipper.guess_recipe_emoji("Classic Apple Pie", "Snacks") == "🥧"
    assert clipper.guess_recipe_emoji("Vanilla Bean Ice Cream", "Snacks") == "🍨"
    assert clipper.guess_recipe_emoji("Chicken Noodle Soup", "Dinner") == "🍲"


def test_parse_receipt_ingredients():
    sample = """
    ALDI STORE #123
    SUBTOTAL $24.50
    TAX $1.20
    2 lbs Chicken Breast $6.99
    1 dozen Large Eggs $2.49
    THANK YOU
    """
    items = ocr.parse_receipt_ingredients(sample)
    assert "chicken breast" in items
    assert "eggs" in items
    assert not any("subtotal" in i or "thank" in i for i in items)


def test_parse_recipe_card_long_steps():
    card = """
    Grandma's Chocolate Chip Cookies
    Ingredients:
    2 cups all-purpose flour
    1 cup butter
    1 cup chocolate chips
    Directions:
    1. Preheat oven to 350F and line two baking sheets.
    2. Cream butter and sugars together until light and fluffy,
    then beat in eggs and vanilla.
    3. Fold in flour and chocolate chips, scoop onto sheets, and bake 12 minutes until golden.
    """
    parsed = ocr.parse_recipe_card_text(card)
    assert parsed["title"] == "Grandma's Chocolate Chip Cookies"
    assert len(parsed["ingredients"]) == 3
    assert len(parsed["steps"]) == 3
    assert "until light and fluffy" in parsed["steps"][1]


def test_api_bootstrap_crud_and_parse(temp_db, monkeypatch):
    monkeypatch.delenv("APP_PIN", raising=False)
    with TestClient(main.app) as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

        boot = client.get("/api/bootstrap")
        assert boot.status_code == 200
        data = boot.json()
        assert len(data["recipes"]) == 54
        assert data["state"]["kitchen_name"] == "My Kitchen"

        # Update state
        put_res = client.put("/api/state", json={"kitchen_name": "Test Kitchen"})
        assert put_res.status_code == 200
        assert put_res.json()["state"]["kitchen_name"] == "Test Kitchen"

        # Create + edit + delete custom recipe
        new_rec = {
            "title": "Test Brownie Pie",
            "cuisine": "American Comfort",
            "mealTime": "Snacks",
            "servings": 8,
            "emoji": "🥧",
            "ingredients": [{"name": "chocolate", "qty": 8, "unit": "oz"}],
            "steps": ["Bake at 350F for 30 minutes."],
        }
        c_res = client.post("/api/recipes", json=new_rec)
        assert c_res.status_code == 200
        rid = c_res.json()["recipe"]["id"]

        u_res = client.put(f"/api/recipes/{rid}", json={"title": "Updated Brownie Pie"})
        assert u_res.status_code == 200
        assert u_res.json()["recipe"]["title"] == "Updated Brownie Pie"

        d_res = client.delete(f"/api/recipes/{rid}")
        assert d_res.status_code == 200

        # Parse text endpoint
        p_res = client.post("/api/recipes/parse-text", json={"text": "Quick Soup\nIngredients:\n1 cup broth\nDirections:\n1. Boil for 5 minutes."})
        assert p_res.status_code == 200
        assert p_res.json()["recipe"]["title"] == "Quick Soup"

        # Alexa endpoint
        a_res = client.post("/api/alexa", json={"request": {"type": "LaunchRequest"}})
        assert a_res.status_code == 200
        assert "Test Kitchen" in a_res.json()["response"]["outputSpeech"]["text"]


def test_optional_app_pin_auth(temp_db, monkeypatch):
    monkeypatch.setenv("APP_PIN", "4321")
    with TestClient(main.app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/bootstrap").status_code == 401
        assert client.post("/api/auth/login", json={"pin": "0000"}).status_code == 401
        assert client.post("/api/auth/login", json={"pin": "4321"}).status_code == 200
        assert client.get("/api/bootstrap").status_code == 200
