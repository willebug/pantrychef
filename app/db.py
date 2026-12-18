import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

DB_PATH = os.environ.get("PANTRYCHEF_DB", os.path.join(os.path.dirname(__file__), "..", "db", "pantrychef.db"))
SEED_PATH = os.environ.get("PANTRYCHEF_SEED", os.path.join(os.path.dirname(__file__), "..", "data", "recipes_enriched.json"))
DEFAULT_KITCHEN_NAME = os.environ.get("KITCHEN_NAME", "My Kitchen")

DEFAULT_AISLE_ORDER = [
    "Produce",
    "Meat & Seafood",
    "Dairy & Eggs",
    "Bakery & Bread",
    "Pantry & Dry Goods",
    "Spices & Condiments",
    "Frozen",
    "Other",
]

DEFAULT_PANTRY = [
    {"name": "chicken breast", "zone": "Fridge", "status": "in_stock", "qty": 1.5, "unit": "lb", "expires_at": None, "is_staple": False},
    {"name": "eggs", "zone": "Fridge", "status": "in_stock", "qty": 12, "unit": "whole", "expires_at": None, "is_staple": True},
    {"name": "tomatoes", "zone": "Fridge", "status": "in_stock", "qty": 4, "unit": "whole", "expires_at": None, "is_staple": False},
    {"name": "cheese", "zone": "Fridge", "status": "in_stock", "qty": 8, "unit": "oz", "expires_at": None, "is_staple": True},
    {"name": "rice", "zone": "Pantry", "status": "in_stock", "qty": 4, "unit": "cup", "expires_at": None, "is_staple": True},
    {"name": "garlic", "zone": "Pantry", "status": "in_stock", "qty": 8, "unit": "cloves", "expires_at": None, "is_staple": True},
    {"name": "olive oil", "zone": "Pantry", "status": "in_stock", "qty": 16, "unit": "tbsp", "expires_at": None, "is_staple": True},
]

DEFAULT_QUICK_STAPLES = [
    "chicken breast", "eggs", "rice", "pasta", "garlic", "tomatoes",
    "spinach", "cheese", "beans", "avocado", "oats", "berries",
    "tortillas", "bread", "soy sauce", "lemon", "olive oil", "broccoli",
]

DEFAULT_STATE = {
    "kitchen_name": DEFAULT_KITCHEN_NAME,
    "custom_cuisines": [],
    "custom_meal_times": [],
    "quick_staples": DEFAULT_QUICK_STAPLES,
    "pantry": DEFAULT_PANTRY,
    "weekly_plan": {},
    "checked_groceries": {},
    "aisle_order": DEFAULT_AISLE_ORDER,
    "selected_cuisine": "All",
    "selected_meal_time": "All",
    "chef_only": False,
    "readiness_filter": "all",
    "sort_by": "overall",
    "active_rotation_ids": [],
    "hidden_recipe_ids": [],
    "upgraded_recipes": {},
    "taste_profile": {
        "likedIngredients": [],
        "dislikedIngredients": [],
        "likedMeals": [],
        "dislikedMeals": [],
        "strictHideDisliked": False,
        "dietaryTags": [],
    },
    "timers": [],
}


@contextmanager
def get_conn():
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS recipes (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                chef TEXT,
                cuisine TEXT NOT NULL,
                meal_time TEXT NOT NULL,
                prep_time INTEGER NOT NULL DEFAULT 15,
                cook_time INTEGER NOT NULL DEFAULT 20,
                servings INTEGER NOT NULL DEFAULT 2,
                emoji TEXT NOT NULL DEFAULT '🍽️',
                description TEXT NOT NULL DEFAULT '',
                ingredients_json TEXT NOT NULL,
                steps_json TEXT NOT NULL,
                tags_json TEXT NOT NULL DEFAULT '[]',
                nutrition_json TEXT NOT NULL DEFAULT '{}',
                source_url TEXT,
                is_custom INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS household_state (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cook_notes (
                id TEXT PRIMARY KEY,
                recipe_id TEXT NOT NULL,
                author TEXT NOT NULL DEFAULT 'Household',
                note TEXT NOT NULL,
                rating INTEGER,
                created_at REAL NOT NULL
            )
            """
        )

        # Seed recipes if empty, or heal mojibake on existing built-in recipes
        count = conn.execute("SELECT COUNT(*) AS c FROM recipes").fetchone()["c"]
        if os.path.exists(SEED_PATH):
            with open(SEED_PATH, "r", encoding="utf-8") as f:
                seed_recipes = json.load(f)
            if count == 0:
                now = time.time()
                for r in seed_recipes:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO recipes
                        (id, title, chef, cuisine, meal_time, prep_time, cook_time, servings, emoji, description,
                         ingredients_json, steps_json, tags_json, nutrition_json, source_url, is_custom, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                        """,
                        (
                            r["id"],
                            r["title"],
                            r.get("chef"),
                            r.get("cuisine", "American Comfort"),
                            r.get("mealTime", "Dinner"),
                            int(r.get("prepTime", 15)),
                            int(r.get("cookTime", 20)),
                            int(r.get("servings", 2)),
                            r.get("emoji", "🍽️"),
                            r.get("description", ""),
                            json.dumps(r.get("ingredients", [])),
                            json.dumps(r.get("steps", [])),
                            json.dumps(r.get("tags", [])),
                            json.dumps(r.get("nutrition", {})),
                            r.get("sourceUrl"),
                            now,
                        ),
                    )
                default_rot = [r["id"] for r in seed_recipes[:24]]
                _set_state_key(conn, "active_rotation_ids", default_rot)
            else:
                for r in seed_recipes:
                    conn.execute(
                        """
                        UPDATE recipes
                        SET title = ?, chef = ?, emoji = ?, description = ?, steps_json = ?
                        WHERE id = ? AND is_custom = 0
                        """,
                        (
                            r["title"],
                            r.get("chef"),
                            r.get("emoji", "🍽️"),
                            r.get("description", ""),
                            json.dumps(r.get("steps", [])),
                            r["id"],
                        ),
                    )

        # Ensure all default state keys exist
        for k, v in DEFAULT_STATE.items():
            row = conn.execute("SELECT 1 FROM household_state WHERE key = ?", (k,)).fetchone()
            if not row:
                _set_state_key(conn, k, v)


def _set_state_key(conn: sqlite3.Connection, key: str, value: Any):
    conn.execute(
        """
        INSERT INTO household_state (key, value_json, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
        """,
        (key, json.dumps(value), time.time()),
    )


def _row_to_recipe(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"],
        "chef": row["chef"],
        "cuisine": row["cuisine"],
        "mealTime": row["meal_time"],
        "prepTime": row["prep_time"],
        "cookTime": row["cook_time"],
        "servings": row["servings"],
        "emoji": row["emoji"],
        "description": row["description"],
        "ingredients": json.loads(row["ingredients_json"]),
        "steps": json.loads(row["steps_json"]),
        "tags": json.loads(row["tags_json"]),
        "nutrition": json.loads(row["nutrition_json"]),
        "sourceUrl": row["source_url"],
        "isCustom": bool(row["is_custom"]),
    }


def get_bootstrap_data() -> Dict[str, Any]:
    with get_conn() as conn:
        recipe_rows = conn.execute("SELECT * FROM recipes ORDER BY is_custom DESC, created_at ASC").fetchall()
        recipes = [_row_to_recipe(r) for r in recipe_rows]

        state_rows = conn.execute("SELECT key, value_json FROM household_state").fetchall()
        hh_state = {r["key"]: json.loads(r["value_json"]) for r in state_rows}

        # Prune expired timers that finished > 1 hour ago
        now = time.time()
        timers = [t for t in hh_state.get("timers", []) if t.get("endsAt", 0) > now - 3600]
        hh_state["timers"] = timers

        note_rows = conn.execute("SELECT * FROM cook_notes ORDER BY created_at DESC").fetchall()
        cook_notes: Dict[str, List[Dict[str, Any]]] = {}
        for nr in note_rows:
            cook_notes.setdefault(nr["recipe_id"], []).append(
                {
                    "id": nr["id"],
                    "author": nr["author"],
                    "note": nr["note"],
                    "rating": nr["rating"],
                    "createdAt": nr["created_at"],
                }
            )

        return {
            "recipes": recipes,
            "state": hh_state,
            "cookNotes": cook_notes,
        }


def update_household_state(patch: Dict[str, Any]) -> Dict[str, Any]:
    with get_conn() as conn:
        for k, v in patch.items():
            if k in DEFAULT_STATE:
                _set_state_key(conn, k, v)
        state_rows = conn.execute("SELECT key, value_json FROM household_state").fetchall()
        return {r["key"]: json.loads(r["value_json"]) for r in state_rows}


def insert_recipe(recipe: Dict[str, Any]) -> Dict[str, Any]:
    rid = recipe.get("id") or f"custom-{uuid.uuid4().hex[:8]}"
    now = time.time()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO recipes
            (id, title, chef, cuisine, meal_time, prep_time, cook_time, servings, emoji, description,
             ingredients_json, steps_json, tags_json, nutrition_json, source_url, is_custom, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (
                rid,
                recipe["title"],
                recipe.get("chef"),
                recipe.get("cuisine", "American Comfort"),
                recipe.get("mealTime", "Dinner"),
                int(recipe.get("prepTime", 15)),
                int(recipe.get("cookTime", 20)),
                int(recipe.get("servings", 2)),
                recipe.get("emoji", "🍽️"),
                recipe.get("description", ""),
                json.dumps(recipe.get("ingredients", [])),
                json.dumps(recipe.get("steps", [])),
                json.dumps(recipe.get("tags", [])),
                json.dumps(recipe.get("nutrition", {})),
                recipe.get("sourceUrl"),
                now,
            ),
        )
        # Also prepend to active rotation so it appears immediately
        row = conn.execute("SELECT value_json FROM household_state WHERE key = 'active_rotation_ids'").fetchone()
        rot = json.loads(row["value_json"]) if row else []
        if rid not in rot:
            rot.insert(0, rid)
            _set_state_key(conn, "active_rotation_ids", rot)

        saved = conn.execute("SELECT * FROM recipes WHERE id = ?", (rid,)).fetchone()
        return _row_to_recipe(saved)


def delete_custom_recipe(recipe_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM recipes WHERE id = ? AND is_custom = 1", (recipe_id,))
        return cur.rowcount > 0


def update_recipe(recipe_id: str, recipe: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        existing = conn.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
        if not existing:
            return None
        conn.execute(
            """
            UPDATE recipes
            SET title = ?, cuisine = ?, meal_time = ?, prep_time = ?, cook_time = ?,
                servings = ?, emoji = ?, description = ?, ingredients_json = ?, steps_json = ?
            WHERE id = ?
            """,
            (
                recipe.get("title", existing["title"]),
                recipe.get("cuisine", existing["cuisine"]),
                recipe.get("mealTime", existing["meal_time"]),
                int(recipe.get("prepTime", existing["prep_time"])),
                int(recipe.get("cookTime", existing["cook_time"])),
                int(recipe.get("servings", existing["servings"])),
                recipe.get("emoji") or existing["emoji"],
                recipe.get("description", existing["description"]),
                json.dumps(recipe.get("ingredients")) if "ingredients" in recipe else existing["ingredients_json"],
                json.dumps(recipe.get("steps")) if "steps" in recipe else existing["steps_json"],
                recipe_id,
            ),
        )
        saved = conn.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
        return _row_to_recipe(saved)


def add_cook_note(recipe_id: str, author: str, note: str, rating: Optional[int] = None) -> Dict[str, Any]:
    nid = f"note-{uuid.uuid4().hex[:8]}"
    now = time.time()
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO cook_notes (id, recipe_id, author, note, rating, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (nid, recipe_id, author or "Household", note, rating, now),
        )
    return {
        "id": nid,
        "recipeId": recipe_id,
        "author": author or "Household",
        "note": note,
        "rating": rating,
        "createdAt": now,
    }
