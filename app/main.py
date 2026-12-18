import hashlib
import hmac
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Header, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from .clipper import clip_recipe_from_url, discover_online_recipes, lookup_barcode_openfoodfacts
from .ocr import ocr_image_bytes, parse_receipt_ingredients, parse_recipe_card_text
from .db import (
    add_cook_note,
    delete_custom_recipe,
    get_bootstrap_data,
    init_db,
    insert_recipe,
    update_household_state,
    update_recipe,
)

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")


class ConnectionManager:
    def __init__(self):
        self.active: List[WebSocket] = []

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active.append(ws)

    def disconnect(self, ws: WebSocket):
        if ws in self.active:
            self.active.remove(ws)

    async def broadcast(self, message: Dict[str, Any]):
        dead = []
        for ws in list(self.active):
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


ws_manager = ConnectionManager()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="PantryChef Household Hub", lifespan=lifespan)

PUBLIC_API_PATHS = {"/api/health", "/api/auth/status", "/api/auth/login", "/api/auth/logout", "/api/alexa"}


def _get_app_pin() -> str:
    return os.environ.get("APP_PIN", "").strip()


def _sign_session(pin: str) -> str:
    return hmac.new(pin.encode("utf-8"), b"pantrychef-session-v1", hashlib.sha256).hexdigest()


@app.middleware("http")
async def pin_auth_middleware(request: Request, call_next):
    pin = _get_app_pin()
    path = request.url.path
    if pin and path.startswith("/api/") and path not in PUBLIC_API_PATHS:
        cookie = request.cookies.get("pantrychef_session", "")
        if not hmac.compare_digest(cookie, _sign_session(pin)):
            return JSONResponse({"detail": "PIN required", "authRequired": True}, status_code=401)
    return await call_next(request)


class PinLoginRequest(BaseModel):
    pin: str


class ClipRequest(BaseModel):
    url: str


class ParseTextRequest(BaseModel):
    text: str


class DiscoverRequest(BaseModel):
    query: Optional[str] = None
    usePantry: bool = True
    limit: int = 6


class NoteRequest(BaseModel):
    author: Optional[str] = "Household"
    note: str
    rating: Optional[int] = None


class TimerCreateRequest(BaseModel):
    label: str
    durationSeconds: int
    recipeId: Optional[str] = None


class CastRequest(BaseModel):
    recipeId: str
    servings: Optional[int] = None


class DeductRequest(BaseModel):
    ingredients: List[str]


@app.get("/api/health")
async def health():
    return {"status": "ok", "time": time.time()}


@app.get("/api/auth/status")
async def auth_status(request: Request):
    pin = _get_app_pin()
    if not pin:
        return {"authRequired": False, "authenticated": True}
    cookie = request.cookies.get("pantrychef_session", "")
    authed = hmac.compare_digest(cookie, _sign_session(pin))
    return {"authRequired": True, "authenticated": authed}


@app.post("/api/auth/login")
async def auth_login(req: PinLoginRequest):
    pin = _get_app_pin()
    if not pin:
        return {"ok": True}
    if not hmac.compare_digest(req.pin.strip(), pin):
        raise HTTPException(status_code=401, detail="Incorrect PIN")
    resp = JSONResponse({"ok": True})
    resp.set_cookie(
        key="pantrychef_session",
        value=_sign_session(pin),
        httponly=True,
        samesite="lax",
        max_age=60 * 60 * 24 * 30,
    )
    return resp


@app.post("/api/auth/logout")
async def auth_logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("pantrychef_session")
    return resp


@app.get("/api/bootstrap")
async def bootstrap():
    return JSONResponse(
        content=get_bootstrap_data(),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@app.put("/api/state")
async def put_state(patch: Dict[str, Any], x_client_id: Optional[str] = Header(default=None)):
    updated = update_household_state(patch)
    await ws_manager.broadcast({"type": "state_updated", "state": updated, "clientId": x_client_id})
    return {"ok": True, "state": updated}


@app.post("/api/recipes")
async def create_recipe(recipe: Dict[str, Any]):
    if not recipe.get("title"):
        raise HTTPException(status_code=400, detail="Recipe title is required")
    saved = insert_recipe(recipe)
    await ws_manager.broadcast({"type": "recipes_updated", "recipe": saved})
    return {"ok": True, "recipe": saved}


@app.post("/api/recipes/clip")
async def clip_recipe(req: ClipRequest):
    url = (req.url or "").strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Please enter a valid http/https URL")
    try:
        clipped = await clip_recipe_from_url(url)
        saved = insert_recipe(clipped)
        await ws_manager.broadcast({"type": "recipes_updated", "recipe": saved})
        return {"ok": True, "recipe": saved}
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Could not clip recipe: {exc}")


@app.post("/api/recipes/discover")
async def discover_recipes_online(req: DiscoverRequest):
    data = get_bootstrap_data()
    existing_titles = [r["title"] for r in data.get("recipes", [])]
    pantry_items = []
    if req.usePantry:
        for p in data.get("state", {}).get("pantry", []):
            name = p.get("name") if isinstance(p, dict) else str(p)
            status = p.get("status", "in_stock") if isinstance(p, dict) else "in_stock"
            if name and status != "out":
                pantry_items.append(name)
    try:
        candidates = await discover_online_recipes(
            existing_titles=existing_titles,
            query=req.query,
            pantry_items=pantry_items,
            limit=max(1, min(12, req.limit)),
        )
        return {"ok": True, "recipes": candidates}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Online discovery failed: {exc}")


@app.delete("/api/recipes/{recipe_id}")
async def remove_recipe(recipe_id: str):
    deleted = delete_custom_recipe(recipe_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Custom recipe not found")
    await ws_manager.broadcast({"type": "recipe_deleted", "recipeId": recipe_id})
    return {"ok": True}


@app.put("/api/recipes/{recipe_id}")
async def edit_recipe(recipe_id: str, recipe: Dict[str, Any]):
    updated = update_recipe(recipe_id, recipe)
    if not updated:
        raise HTTPException(status_code=404, detail="Recipe not found")
    await ws_manager.broadcast({"type": "recipes_updated", "recipe": updated})
    return {"ok": True, "recipe": updated}


@app.post("/api/recipes/{recipe_id}/notes")
async def create_note(recipe_id: str, req: NoteRequest):
    if not req.note.strip():
        raise HTTPException(status_code=400, detail="Note cannot be empty")
    note = add_cook_note(recipe_id, req.author or "Household", req.note.strip(), req.rating)
    await ws_manager.broadcast({"type": "note_added", "note": note})
    return {"ok": True, "note": note}


@app.post("/api/pantry/deduct")
async def deduct_pantry(req: DeductRequest):
    data = get_bootstrap_data()
    pantry = data["state"].get("pantry", [])
    used_lower = {i.strip().lower() for i in req.ingredients if i}
    changed = 0
    for item in pantry:
        name = (item.get("name") if isinstance(item, dict) else str(item)).lower()
        if any(u in name or name in u for u in used_lower):
            if isinstance(item, dict) and not item.get("is_staple"):
                if item.get("status") == "in_stock":
                    item["status"] = "low"
                    changed += 1
                elif item.get("status") == "low":
                    item["status"] = "out"
                    changed += 1
    updated = update_household_state({"pantry": pantry})
    await ws_manager.broadcast({"type": "state_updated", "state": updated})
    return {"ok": True, "changed": changed, "state": updated}


@app.post("/api/timers")
async def create_timer(req: TimerCreateRequest):
    data = get_bootstrap_data()
    timers = data["state"].get("timers", [])
    now = time.time()
    new_timer = {
        "id": f"tmr-{uuid.uuid4().hex[:6]}",
        "label": req.label,
        "durationSeconds": max(1, int(req.durationSeconds)),
        "endsAt": now + max(1, int(req.durationSeconds)),
        "recipeId": req.recipeId,
    }
    timers.append(new_timer)
    updated = update_household_state({"timers": timers})
    await ws_manager.broadcast({"type": "timers_updated", "timers": updated["timers"]})
    return {"ok": True, "timer": new_timer, "timers": updated["timers"]}


@app.delete("/api/timers/{timer_id}")
async def delete_timer(timer_id: str):
    data = get_bootstrap_data()
    timers = [t for t in data["state"].get("timers", []) if t.get("id") != timer_id]
    updated = update_household_state({"timers": timers})
    await ws_manager.broadcast({"type": "timers_updated", "timers": updated["timers"]})
    return {"ok": True, "timers": updated["timers"]}


@app.get("/api/barcode/{code}")
async def lookup_barcode(code: str):
    try:
        info = await lookup_barcode_openfoodfacts(code)
        return {"ok": True, "product": info}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Barcode lookup failed: {exc}")


@app.post("/api/ocr/ingredients")
async def ocr_ingredients(file: UploadFile = File(...)):
    try:
        raw_bytes = await file.read()
        text = ocr_image_bytes(raw_bytes)
        items = parse_receipt_ingredients(text)
        return {"ok": True, "items": items, "rawText": text}
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Could not read receipt photo: {exc}")


@app.post("/api/ocr/recipe")
async def ocr_recipe_card(files: List[UploadFile] = File(...)):
    try:
        texts = []
        for f in files:
            raw_bytes = await f.read()
            if raw_bytes:
                texts.append(ocr_image_bytes(raw_bytes))
        combined = "\n".join(texts)
        parsed = parse_recipe_card_text(combined)
        return {"ok": True, "recipe": parsed}
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Could not read recipe card photo: {exc}")


@app.post("/api/recipes/parse-text")
async def parse_pasted_recipe(req: ParseTextRequest):
    raw = (req.text or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="Please paste recipe text first")
    parsed = parse_recipe_card_text(raw)
    return {"ok": True, "recipe": parsed}


def _alexa_response(speech: str, end_session: bool = False):
    return {
        "version": "1.0",
        "response": {
            "outputSpeech": {"type": "PlainText", "text": speech},
            "shouldEndSession": end_session,
        },
    }


@app.post("/api/alexa")
async def alexa_skill_webhook(payload: Dict[str, Any]):
    req = payload.get("request", {})
    req_type = req.get("type", "")
    data = get_bootstrap_data()
    hh_state = data.get("state", {})
    kitchen = hh_state.get("kitchen_name", "Tara's Kitchen")
    recipes = data.get("recipes", [])

    if req_type == "LaunchRequest":
        return _alexa_response(
            f"Welcome to {kitchen} PantryChef! You can ask what's for dinner, what meals are ready, or say add chicken to pantry."
        )

    if req_type == "SessionEndedRequest":
        return _alexa_response("Happy cooking!", end_session=True)

    if req_type == "IntentRequest":
        intent = req.get("intent", {})
        name = intent.get("name", "")
        slots = intent.get("slots", {})

        if name in ("WhatsForDinnerIntent", "ReadyMealsIntent"):
            pantry_names = {
                (p.get("name") if isinstance(p, dict) else str(p)).lower()
                for p in hh_state.get("pantry", [])
                if not isinstance(p, dict) or p.get("status", "in_stock") != "out"
            }
            ready = []
            for r in recipes:
                ings = [(i.get("name") if isinstance(i, dict) else str(i)).lower() for i in r.get("ingredients", [])]
                if ings and all(any(pn in ing or ing in pn for pn in pantry_names) for ing in ings):
                    ready.append(r["title"])
            if ready:
                top3 = ", ".join(ready[:3])
                return _alexa_response(f"In {kitchen}, you have {len(ready)} meals ready to cook right now, including {top3}.")
            return _alexa_response(f"In {kitchen}, you don't have a 100 percent pantry match yet. Check the app for recipes missing just one or two items.")

        if name == "AddPantryItemIntent":
            ing_val = (slots.get("ingredient", {}).get("value") or "").strip().lower()
            if not ing_val:
                return _alexa_response("What ingredient would you like to add to the pantry?")
            pantry = hh_state.get("pantry", [])
            zone = "Fridge" if any(k in ing_val for k in ["chicken", "beef", "milk", "egg", "cheese", "butter", "yogurt", "spinach", "tomato"]) else "Pantry"
            pantry.insert(0, {"name": ing_val, "zone": zone, "status": "in_stock", "qty": 1, "unit": "portion", "expires_at": None, "is_staple": False})
            updated = update_household_state({"pantry": pantry})
            await ws_manager.broadcast({"type": "state_updated", "state": updated})
            return _alexa_response(f"Added {ing_val} to {kitchen}'s {zone}.")

        if name in ("ReadStepIntent", "NextStepIntent"):
            if recipes:
                first = recipes[0]
                steps = first.get("steps", [])
                if steps:
                    return _alexa_response(f"For {first['title']}, step one: {steps[0]}")
            return _alexa_response("No active recipe found.")

    return _alexa_response(f"I didn't catch that. Try asking {kitchen} what's for dinner.")


@app.post("/api/cast")
async def cast_to_kitchen(req: CastRequest):
    await ws_manager.broadcast({
        "type": "cast_recipe",
        "recipeId": req.recipeId,
        "servings": req.servings,
    })
    return {"ok": True}


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws_manager.connect(ws)
    try:
        while True:
            msg = await ws.receive_text()
            if msg == "ping":
                await ws.send_text("pong")
    except WebSocketDisconnect:
        ws_manager.disconnect(ws)
    except Exception:
        ws_manager.disconnect(ws)


@app.get("/")
@app.get("/cook")
@app.get("/cook/{recipe_id}")
async def serve_spa(recipe_id: Optional[str] = None):
    index_path = os.path.join(STATIC_DIR, "index.html")
    if not os.path.exists(index_path):
        return JSONResponse({"error": "Frontend not built yet"}, status_code=404)
    return FileResponse(index_path)
