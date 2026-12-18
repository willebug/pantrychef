# PantryChef — Self-Hosted Household Kitchen Hub

A lightweight, single-container **meal planner, hybrid pantry tracker, recipe clipper, and Echo Show kitchen display** built with FastAPI, SQLite, WebSockets, and Tesseract OCR.

## Highlights
- **Hybrid Low-Friction Pantry**: Track dry goods as `In Stock / Low / Out` staples, track expiry dates on perishables (`Fridge` / `Freezer`), and auto-sort ingredients into the right storage zone.
- **Serving Scaling & Unit Conversion**: Scale any recipe (`2 / 3 / 4 / 5` or custom servings) with clean fractions (`¼`, `⅓`, `½`) and a one-tap **US ↔ Metric (`g`/`ml`)** toggle.
- **4 Ways to Grow Your Recipe Library**:
  - **🔗 Clip from URL** (`recipe-scrapers` + `schema.org/Recipe` JSON-LD)
  - **📋 Paste Recipe** (paste text from `403`/paywalled sites to decode into ingredients & steps)
  - **📸 Scan Recipe Card** (multi-photo Tesseract OCR for physical recipe cards)
  - **🌐 Find New Online** (discover non-duplicate recipes matching your pantry)
- **Barcode & Receipt Scanning**: Look up UPC/EAN barcodes via **Open Food Facts** (camera + manual/USB) or snap a grocery receipt photo for OCR import.
- **Echo Show / Kitchen Display Mode (`/cook`)**: High-contrast, large-button step-by-step view with tap-to-cross-off ingredients, auto-detected clickable server-backed timers, Web Speech TTS, and **📺 Cast to Kitchen** over WebSockets.
- **Real-Time Household Sync**: Pantry updates, weekly plans, aisle-grouped grocery lists, and family cook notes sync live across all devices on your network.
- **Alexa Custom Skill Webhook (`/api/alexa`)**: Supports `WhatsForDinnerIntent`, `ReadyMealsIntent`, `AddPantryItemIntent`, and `ReadStepIntent`.

---

## Quick Start (Docker Compose / Dockge)

### Option A: Pre-Built Multi-Arch Image (Recommended for Dockge / Portainer)
Paste this into Dockge or `compose.yaml` (supports `linux/amd64` and `linux/arm64` / Raspberry Pi):

```yaml
services:
  pantrychef:
    image: ghcr.io/willebug/pantrychef:latest
    container_name: pantrychef
    restart: unless-stopped
    ports:
      - "8088:8088"
    volumes:
      - ./db:/app/db
    environment:
      - KITCHEN_NAME=My Kitchen
      - APP_PIN=
```

### Option B: Build from Source
1. Copy `.env.example` to `.env` and optionally set `KITCHEN_NAME` and `APP_PIN`:
   ```bash
   cp .env.example .env
   ```
2. Start the container:
   ```bash
   docker compose up -d --build
   ```
3. Open `http://<your-server-ip>:8088` (or `/cook` on your Echo Show / kitchen tablet).

### Environment Variables
| Variable | Default | Description |
|---|---|---|
| `KITCHEN_NAME` | `My Kitchen` | Default household kitchen name shown in header & Alexa responses |
| `APP_PIN` | *(empty)* | Optional numeric/text PIN to lock the UI & `/api/*` endpoints |
| `PANTRYCHEF_DB` | `/app/db/pantrychef.db` | SQLite database file path |

---

## HTTPS for Mobile Camera Barcode Scanning
Mobile browsers require **HTTPS** for live camera access (`getUserMedia`). If you run **Nginx Proxy Manager** + **Pi-hole** (or AdGuard Home):
1. Point `pantrychef.home` to your host IP in Local DNS.
2. Add a Proxy Host in Nginx Proxy Manager forwarding to port `8088` with **WebSockets Support** enabled and a custom SSL certificate (or Let's Encrypt DNS challenge).

---

## Running Tests
```bash
pip install pytest
pytest tests/ -v
```
