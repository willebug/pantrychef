import json
import re
from fractions import Fraction
from typing import Any, Dict, List, Optional

import httpx
from bs4 import BeautifulSoup

try:
    from recipe_scrapers import scrape_html
    HAS_RECIPE_SCRAPERS = True
except Exception:
    HAS_RECIPE_SCRAPERS = False

COMMON_UNITS = {
    "cup", "cups", "c",
    "tbsp", "tablespoon", "tablespoons",
    "tsp", "teaspoon", "teaspoons",
    "oz", "ounce", "ounces",
    "lb", "lbs", "pound", "pounds",
    "g", "gram", "grams", "kg",
    "ml", "l", "liter", "liters",
    "clove", "cloves",
    "can", "cans",
    "jar", "jars",
    "package", "packages", "pkg", "pkgs",
    "bag", "bags",
    "bunch", "bunches",
    "head", "heads",
    "slice", "slices",
    "piece", "pieces", "pcs",
    "spear", "spears",
    "stalk", "stalks",
    "pinch", "dash", "dozen",
}

PREP_WORDS = re.compile(
    r"\b(fresh|dried|chopped|diced|minced|sliced|shredded|grated|melted|softened|"
    r"large|medium|small|extra-large|boneless|skinless|organic|raw|cooked|ripe|"
    r"frozen|canned|drained|rinsed|packed|divided|to taste|optional|finely|roughly|thinly)\b",
    re.IGNORECASE,
)

UNICODE_FRACTIONS = {
    "¼": "1/4", "½": "1/2", "¾": "3/4",
    "⅓": "1/3", "⅔": "2/3",
    "⅛": "1/8", "⅜": "3/8", "⅝": "5/8", "⅞": "7/8",
}


def _parse_qty_token(tok: str) -> Optional[float]:
    for u, ascii_f in UNICODE_FRACTIONS.items():
        tok = tok.replace(u, f" {ascii_f}")
    tok = tok.strip()
    if not tok:
        return None
    parts = tok.split()
    total = 0.0
    for p in parts:
        try:
            if "/" in p:
                total += float(Fraction(p))
            else:
                total += float(p)
        except Exception:
            return None
    return round(total, 3) if total > 0 else None


def parse_ingredient_line(line: str) -> Dict[str, Any]:
    raw = str(line or "").strip()
    # Strip parenthetical notes like (16 oz) or (optional)
    cleaned = re.sub(r"\([^)]*\)", "", raw).strip()
    # Replace unicode fractions
    for u, ascii_f in UNICODE_FRACTIONS.items():
        cleaned = cleaned.replace(u, f" {ascii_f}")

    # Match leading quantity (e.g. "1 1/2", "2.5", "1/2", "2-3")
    m = re.match(r"^\s*(\d+(?:\s+\d+/\d+|\.\d+|/\d+)?)(?:\s*-\s*\d+(?:\.\d+|/\d+)?)?\s+(.*)$", cleaned)
    qty = 1.0
    rest = cleaned
    if m:
        parsed = _parse_qty_token(m.group(1))
        if parsed:
            qty = parsed
        rest = m.group(2).strip()

    # Check if first word of rest is a unit
    words = rest.split()
    unit = "pcs"
    if words and words[0].lower().rstrip(".,") in COMMON_UNITS:
        u_raw = words[0].lower().rstrip(".,")
        unit_map = {
            "tablespoon": "tbsp", "tablespoons": "tbsp",
            "teaspoon": "tsp", "teaspoons": "tsp",
            "ounce": "oz", "ounces": "oz",
            "pound": "lb", "pounds": "lb", "lbs": "lb",
            "cups": "cup", "c": "cup",
            "gram": "g", "grams": "g",
            "piece": "pcs", "pieces": "pcs",
        }
        unit = unit_map.get(u_raw, u_raw)
        rest = " ".join(words[1:]).strip()
    else:
        unit = "portion"

    # Strip "of " at start and trailing prep notes after comma
    rest = re.sub(r"^of\s+", "", rest, flags=re.IGNORECASE)
    rest = rest.split(",")[0].strip()
    name = PREP_WORDS.sub("", rest)
    name = re.sub(r"\s+", " ", name).strip(" ,.-").lower()

    if not name:
        name = raw.lower()[:60]

    return {"name": name, "qty": round(qty, 2), "unit": unit, "raw": raw}


def _parse_iso_minutes(val: Any, default: int = 15) -> int:
    if isinstance(val, (int, float)):
        return max(1, int(val))
    if not val:
        return default
    s = str(val)
    # ISO 8601 duration like PT1H30M or PT25M
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?", s, re.IGNORECASE)
    if m:
        hrs = int(m.group(1) or 0)
        mins = int(m.group(2) or 0)
        total = hrs * 60 + mins
        return total if total > 0 else default
    digits = re.search(r"(\d+)", s)
    return int(digits.group(1)) if digits else default


def _parse_servings(val: Any) -> int:
    if isinstance(val, (int, float)):
        return max(1, int(val))
    if isinstance(val, list) and val:
        val = val[0]
    if val:
        m = re.search(r"(\d+)", str(val))
        if m:
            return max(1, min(24, int(m.group(1))))
    return 4


def _infer_cuisine(text: str) -> str:
    t = text.lower()
    if any(k in t for k in ["italian", "pasta", "risotto", "parmesan", "marinara", "tuscan"]):
        return "Italian"
    if any(k in t for k in ["mexican", "taco", "enchilada", "quesadilla", "fajita", "salsa", "cilantro"]):
        return "Mexican"
    if any(k in t for k in ["asian", "teriyaki", "soy sauce", "stir-fry", "stir fry", "sesame", "ramen", "thai", "curry"]):
        return "Asian-Inspired"
    if any(k in t for k in ["mediterranean", "greek", "feta", "chickpea", "hummus", "shakshuka"]):
        return "Mediterranean"
    if any(k in t for k in ["bbq", "grill", "smoked", "cookout"]):
        return "Summer BBQ"
    if any(k in t for k in ["thanksgiving", "turkey", "stuffing", "pumpkin"]):
        return "Thanksgiving"
    if any(k in t for k in ["christmas", "holiday", "gingerbread", "eggnog"]):
        return "Christmas"
    return "American Comfort"


def _infer_meal_time(text: str) -> str:
    t = text.lower()
    if any(k in t for k in ["breakfast", "pancake", "waffle", "oat", "omelet", "frittata", "brunch"]):
        return "Breakfast"
    if any(k in t for k in ["salad", "sandwich", "panini", "wrap", "soup", "lunch"]):
        return "Lunch"
    if any(k in t for k in ["snack", "dip", "appetizer", "crostini", "bruschetta", "bites", "dessert", "cookie"]):
        return "Snacks"
    return "Dinner"


def guess_recipe_emoji(title: str, meal_time: str = "Dinner", blob: str = "") -> str:
    t = f"{title} {blob}".lower()
    rules = [
        (["soup", "stew", "chili", "gumbo", "chowder"], "🍲"),
        (["pasta", "spaghetti", "gnocchi", "lasagna", "penne", "fettuccine", "orzo"], "🍝"),
        (["taco", "quesadilla", "fajita", "burrito", "enchilada"], "🌮"),
        (["noodle", "ramen", "stir-fry", "stir fry", "pad thai", "lo mein"], "🍜"),
        (["salad", "slaw", "greens"], "🥗"),
        (["pizza", "flatbread"], "🍕"),
        (["burger", "slider"], "🍔"),
        (["sandwich", "panini", "melt", "wrap", "toast"], "🥪"),
        (["chocolate", "fudge", "brownie", "cocoa", "mocha", "truffle"], "🍫"),
        (["ice cream", "gelato", "sundae", "sorbet", "milkshake"], "🍨"),
        (["cone", "soft serve", "frozen yogurt"], "🍦"),
        (["shaved ice", "snow cone", "granita"], "🍧"),
        (["pie", "tart", "cobbler", "crumble", "galette"], "🥧"),
        (["cupcake", "muffin"], "🧁"),
        (["cake", "cheesecake", "torte"], "🍰"),
        (["cookie", "biscotti", "macaron"], "🍪"),
        (["donut", "doughnut", "churro"], "🍩"),
        (["pudding", "custard", "flan", "mousse", "creme brulee"], "🍮"),
        (["pancake", "waffle", "french toast", "brunch"], "🥞"),
        (["egg", "frittata", "omelet", "shakshuka", "hash"], "🍳"),
        (["salmon", "shrimp", "fish", "scallop", "tuna", "crab", "seafood"], "🐟"),
        (["chicken", "turkey", "wing", "roast"], "🍗"),
        (["steak", "beef", "rib", "pork", "bacon", "sausage"], "🥩"),
        (["oat", "porridge", "bowl"], "🥣"),
        (["bread", "biscuit", "roll"], "🥐"),
    ]
    for keywords, em in rules:
        if any(k in t for k in keywords):
            return em
    meal_defaults = {
        "Breakfast": "🍳",
        "Lunch": "🥗",
        "Dinner": "🍽️",
        "Snacks": "🥨",
        "Brunch": "🥞",
        "Dessert": "🍰",
    }
    return meal_defaults.get(meal_time, "🍽️")


def _extract_jsonld_recipe(html: str) -> Optional[Dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    scripts = soup.find_all("script", type="application/ld+json")
    for s in scripts:
        try:
            data = json.loads(s.string or "{}")
        except Exception:
            continue
        candidates = []
        if isinstance(data, list):
            candidates.extend(data)
        elif isinstance(data, dict):
            if "@graph" in data and isinstance(data["@graph"], list):
                candidates.extend(data["@graph"])
            candidates.append(data)
        for item in candidates:
            if not isinstance(item, dict):
                continue
            t = item.get("@type")
            types = t if isinstance(t, list) else [t]
            if any(str(x).lower() == "recipe" for x in types if x):
                return item
    return None


def _num_from_nut(val: Any) -> int:
    if not val:
        return 0
    m = re.search(r"(\d+(?:\.\d+)?)", str(val))
    return int(round(float(m.group(1)))) if m else 0


async def clip_recipe_from_url(url: str) -> Dict[str, Any]:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    async with httpx.AsyncClient(follow_redirects=True, timeout=15.0, headers=headers) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        html = resp.text

    title = ""
    description = ""
    raw_ingredients: List[str] = []
    steps: List[str] = []
    prep_time = 15
    cook_time = 20
    servings = 4
    nutrition = {"kcal": 420, "protein": 22, "carbs": 38, "fat": 16, "fiber": 4}

    used_scraper = False
    if HAS_RECIPE_SCRAPERS:
        try:
            scraper = scrape_html(html, org_url=url, wild_mode=True)
            title = scraper.title() or ""
            raw_ingredients = scraper.ingredients() or []
            inst = scraper.instructions_list() if hasattr(scraper, "instructions_list") else []
            if not inst and scraper.instructions():
                inst = [x.strip() for x in scraper.instructions().split("\n") if x.strip()]
            steps = inst
            prep_time = _parse_iso_minutes(getattr(scraper, "prep_time", lambda: 15)(), 15)
            cook_time = _parse_iso_minutes(getattr(scraper, "cook_time", lambda: 20)(), 20)
            servings = _parse_servings(scraper.yields())
            try:
                description = scraper.description() or ""
            except Exception:
                pass
            try:
                nuts = scraper.nutrients() or {}
                if nuts:
                    nutrition = {
                        "kcal": _num_from_nut(nuts.get("calories")) or 420,
                        "protein": _num_from_nut(nuts.get("proteinContent")) or 20,
                        "carbs": _num_from_nut(nuts.get("carbohydrateContent")) or 35,
                        "fat": _num_from_nut(nuts.get("fatContent")) or 15,
                        "fiber": _num_from_nut(nuts.get("fiberContent")) or 4,
                    }
            except Exception:
                pass
            if title and raw_ingredients:
                used_scraper = True
        except Exception:
            used_scraper = False

    if not used_scraper:
        ld = _extract_jsonld_recipe(html)
        if not ld:
            raise ValueError("Could not find structured recipe data (JSON-LD) on this page.")
        title = str(ld.get("name") or "Clipped Recipe").strip()
        description = str(ld.get("description") or "").strip()[:220]
        raw_ingredients = [str(i) for i in (ld.get("recipeIngredient") or [])]
        raw_inst = ld.get("recipeInstructions") or []
        if isinstance(raw_inst, str):
            steps = [x.strip() for x in raw_inst.split("\n") if x.strip()]
        elif isinstance(raw_inst, list):
            for s in raw_inst:
                if isinstance(s, str):
                    steps.append(s.strip())
                elif isinstance(s, dict):
                    if s.get("text"):
                        steps.append(str(s["text"]).strip())
                    elif isinstance(s.get("itemListElement"), list):
                        for sub in s["itemListElement"]:
                            if isinstance(sub, dict) and sub.get("text"):
                                steps.append(str(sub["text"]).strip())
        prep_time = _parse_iso_minutes(ld.get("prepTime"), 15)
        cook_time = _parse_iso_minutes(ld.get("cookTime") or ld.get("totalTime"), 20)
        servings = _parse_servings(ld.get("recipeYield"))
        nuts = ld.get("nutrition") or {}
        if isinstance(nuts, dict) and nuts:
            nutrition = {
                "kcal": _num_from_nut(nuts.get("calories")) or 420,
                "protein": _num_from_nut(nuts.get("proteinContent")) or 20,
                "carbs": _num_from_nut(nuts.get("carbohydrateContent")) or 35,
                "fat": _num_from_nut(nuts.get("fatContent")) or 15,
                "fiber": _num_from_nut(nuts.get("fiberContent")) or 4,
            }

    if not raw_ingredients:
        raise ValueError("No ingredients found in the clipped recipe.")

    structured_ings = [parse_ingredient_line(line) for line in raw_ingredients]
    blob = f"{title} {description} {' '.join(i['name'] for i in structured_ings)}"

    inferred_meal = _infer_meal_time(blob)
    return {
        "title": title,
        "chef": None,
        "cuisine": _infer_cuisine(blob),
        "mealTime": inferred_meal,
        "prepTime": prep_time,
        "cookTime": cook_time,
        "servings": servings,
        "emoji": guess_recipe_emoji(title, inferred_meal, blob),
        "description": description or f"Clipped from {url}",
        "ingredients": structured_ings,
        "steps": steps or ["Follow clipped recipe instructions."],
        "tags": ["clipped"],
        "nutrition": nutrition,
        "sourceUrl": url,
    }


def _mealdb_to_recipe(meal: Dict[str, Any]) -> Dict[str, Any]:
    title = str(meal.get("strMeal") or "Discovered Recipe").strip()
    area = str(meal.get("strArea") or "")
    cat = str(meal.get("strCategory") or "")
    raw_inst = str(meal.get("strInstructions") or "").strip()
    steps = [s.strip() for s in re.split(r"\r?\n+", raw_inst) if len(s.strip()) > 4]
    if len(steps) == 1 and len(steps[0]) > 200:
        steps = [s.strip() for s in re.split(r"(?<=[.!?])\s+", steps[0]) if len(s.strip()) > 5]

    structured_ings: List[Dict[str, Any]] = []
    for idx in range(1, 21):
        ing = str(meal.get(f"strIngredient{idx}") or "").strip()
        meas = str(meal.get(f"strMeasure{idx}") or "").strip()
        if ing:
            line = f"{meas} {ing}".strip()
            structured_ings.append(parse_ingredient_line(line))

    blob = f"{title} {area} {cat} {' '.join(i['name'] for i in structured_ings)}"
    cuisine_map = {
        "Italian": "Italian",
        "Mexican": "Mexican",
        "Chinese": "Asian-Inspired",
        "Japanese": "Asian-Inspired",
        "Thai": "Asian-Inspired",
        "Vietnamese": "Asian-Inspired",
        "Indian": "Asian-Inspired",
        "Greek": "Mediterranean",
        "Spanish": "Mediterranean",
        "Moroccan": "Mediterranean",
        "Turkish": "Mediterranean",
        "American": "American Comfort",
        "British": "American Comfort",
        "Canadian": "American Comfort",
    }
    cuisine = cuisine_map.get(area, _infer_cuisine(blob))
    meal_time = "Breakfast" if cat.lower() == "breakfast" else "Snacks" if cat.lower() in ("dessert", "starter", "side") else _infer_meal_time(blob)

    return {
        "title": title,
        "chef": None,
        "cuisine": cuisine,
        "mealTime": meal_time,
        "prepTime": 15,
        "cookTime": 25,
        "servings": 4,
        "emoji": guess_recipe_emoji(title, meal_time, blob),
        "description": f"{area} {cat} recipe discovered online.".strip(),
        "ingredients": structured_ings or [{"name": title.lower(), "qty": 1, "unit": "portion"}],
        "steps": steps or ["Prepare ingredients and cook according to taste."],
        "tags": ["discovered", area.lower(), cat.lower()],
        "nutrition": {"kcal": 440, "protein": 26, "carbs": 42, "fat": 16, "fiber": 5},
        "sourceUrl": meal.get("strSource") or meal.get("strYoutube") or f"https://www.themealdb.com/meal/{meal.get('idMeal','')}",
    }


async def discover_online_recipes(
    existing_titles: List[str],
    query: Optional[str] = None,
    pantry_items: Optional[List[str]] = None,
    limit: int = 6,
) -> List[Dict[str, Any]]:
    existing_norm = {t.strip().lower() for t in existing_titles}
    meals: List[Dict[str, Any]] = []

    async with httpx.AsyncClient(timeout=12.0) as client:
        if query and query.strip():
            r = await client.get("https://www.themealdb.com/api/json/v1/1/search.php", params={"s": query.strip()})
            meals.extend((r.json() or {}).get("meals") or [])
        elif pantry_items:
            # Try top 2 pantry items via filter.php?i= then lookup full details
            seen_ids = set()
            for item in pantry_items[:2]:
                r = await client.get("https://www.themealdb.com/api/json/v1/1/filter.php", params={"i": item})
                for m in ((r.json() or {}).get("meals") or [])[:5]:
                    mid = m.get("idMeal")
                    if mid and mid not in seen_ids:
                        seen_ids.add(mid)
                        det = await client.get("https://www.themealdb.com/api/json/v1/1/lookup.php", params={"i": mid})
                        meals.extend((det.json() or {}).get("meals") or [])
        if not meals:
            for _ in range(min(limit, 6)):
                r = await client.get("https://www.themealdb.com/api/json/v1/1/random.php")
                meals.extend((r.json() or {}).get("meals") or [])

    results: List[Dict[str, Any]] = []
    seen_titles = set(existing_norm)
    for m in meals:
        parsed = _mealdb_to_recipe(m)
        t_low = parsed["title"].lower()
        if t_low not in seen_titles:
            seen_titles.add(t_low)
            results.append(parsed)
        if len(results) >= limit:
            break
    return results


async def lookup_barcode_openfoodfacts(barcode: str) -> Dict[str, Any]:
    clean_code = re.sub(r"[^0-9A-Za-z]", "", barcode or "")
    if not clean_code:
        raise ValueError("Invalid barcode")

    url = f"https://world.openfoodfacts.org/api/v2/product/{clean_code}.json"
    headers = {"User-Agent": "PantryChef/1.0 (Self-Hosted Home Kitchen Hub)"}
    async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        data = resp.json()

    if data.get("status") != 1 or not data.get("product"):
        raise LookupError(f"Product not found for barcode {clean_code}")

    prod = data["product"]
    raw_name = str(prod.get("product_name") or prod.get("generic_name") or "").strip()
    brand = str(prod.get("brands") or "").split(",")[0].strip()
    qty_str = str(prod.get("quantity") or "").strip()
    cats = " ".join(str(c) for c in (prod.get("categories_tags") or [])).lower()

    if not raw_name:
        raw_name = brand or f"Item {clean_code}"

    # Clean product name into a recipe-friendly pantry name
    lower_name = raw_name.lower()
    if brand and lower_name.startswith(brand.lower()):
        lower_name = lower_name[len(brand):].strip(" -:,")
    cleaned = clean_ingredient_for_barcode(lower_name or raw_name)

    # Guess storage zone from Open Food Facts categories
    zone = "Pantry"
    if any(k in cats for k in ["frozen", "ice-cream"]):
        zone = "Freezer"
    elif any(k in cats for k in ["dairy", "milk", "cheese", "yogurt", "meat", "poultry", "seafood", "fresh", "eggs", "refrigerated"]):
        zone = "Fridge"
    elif any(k in cats for k in ["spice", "herb", "seasoning", "condiment", "sauce"]):
        zone = "Spice Rack"

    return {
        "barcode": clean_code,
        "productName": raw_name,
        "brand": brand,
        "quantity": qty_str,
        "suggestedName": cleaned,
        "suggestedZone": zone,
        "imageUrl": prod.get("image_front_small_url") or prod.get("image_url"),
    }


def clean_ingredient_for_barcode(text: str) -> str:
    s = re.sub(r"\([^)]*\)", "", text)
    s = re.sub(r"\b\d+(\.\d+)?\s*(oz|fl oz|lb|lbs|g|kg|ml|l|ct|count|pack)\b", "", s, flags=re.IGNORECASE)
    s = PREP_WORDS.sub("", s)
    s = re.sub(r"[^a-zA-Z\s-]", " ", s)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s or text.strip().lower()[:50]
