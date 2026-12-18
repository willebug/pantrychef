import io
import re
from typing import Any, Dict, List

import pytesseract
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from .clipper import parse_ingredient_line

RECEIPT_NOISE = re.compile(
    r"\b(subtotal|total|tax|change|cash|visa|mastercard|debit|credit|balance|loyalty|"
    r"savings|discount|coupon|thank you|receipt|store|manager|cashier|register|qty|price|"
    r"date|time|tel|phone|www\.|http)\b",
    re.IGNORECASE,
)

UNIT_WORDS = re.compile(
    r"\b(cups?|tbsp|tablespoons?|tsp|teaspoons?|oz|fl oz|ounces?|lbs?|pounds?|grams?|g|kg|"
    r"ml|liters?|l|cloves?|cans?|jars?|packages?|pkgs?|bags?|bunches?|bunch|heads?|slices?|"
    r"pieces?|pinch|pinches|dash|dozen|fresh|dried|chopped|diced|minced|sliced|large|medium|small|"
    r"organic|raw|cooked|ripe|frozen|canned)\b",
    re.IGNORECASE,
)

ING_HEADER_RE = re.compile(r"^(ingredients|what you need|you will need|for the \w+)\s*[:\-]?\s*(.*)$", re.IGNORECASE)
STEP_HEADER_RE = re.compile(r"^(instructions|directions|method|steps|preparation|to make|how to make)\s*[:\-]?\s*(.*)$", re.IGNORECASE)
NUMBERED_STEP_RE = re.compile(r"^\s*\d+[.)]\s+\S")


def ocr_image_bytes(image_bytes: bytes) -> str:
    img = Image.open(io.BytesIO(image_bytes))
    img = ImageOps.exif_transpose(img)
    img = img.convert("L")
    img = ImageOps.autocontrast(img)
    img = ImageEnhance.Contrast(img).enhance(1.5)
    img = img.filter(ImageFilter.SHARPEN)

    # Normalize resolution: upscale small cards, cap huge 12MP+ photos
    if img.width < 1500:
        scale = 1500 / max(1, img.width)
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.Resampling.LANCZOS)
    elif img.width > 2600:
        scale = 2600 / img.width
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.Resampling.LANCZOS)

    text = pytesseract.image_to_string(img, config="--oem 3 --psm 3")
    if len(text.strip()) < 40:
        alt = pytesseract.image_to_string(img, config="--oem 3 --psm 6")
        if len(alt.strip()) > len(text.strip()):
            text = alt
    return text


def parse_receipt_ingredients(raw_text: str) -> List[str]:
    results: List[str] = []
    seen = set()
    for line in raw_text.splitlines():
        line = line.strip()
        if not line or len(line) < 3:
            continue
        if RECEIPT_NOISE.search(line):
            continue
        s = re.sub(r"\$\s*\d+(\.\d{1,2})?", "", line)
        s = re.sub(r"\b\d{5,}\b", "", s)
        s = re.sub(r"^[\s\-*•0-9.]+", "", s)
        s = re.sub(r"\([^)]*\)", "", s)
        s = re.sub(r"\b\d+([/.]\d+)?\b", "", s)
        s = UNIT_WORDS.sub("", s)
        s = re.sub(r"[^a-zA-Z\s-]", " ", s)
        s = re.sub(r"\s+", " ", s).strip().lower()
        if len(s) >= 3 and s not in seen:
            seen.add(s)
            results.append(s)
    return results


def _join_wrapped_steps(raw_step_lines: List[str]) -> List[str]:
    if not raw_step_lines:
        return []
    steps: List[str] = []
    buf = ""
    for line in raw_step_lines:
        if NUMBERED_STEP_RE.match(line):
            if buf:
                steps.append(buf.strip())
            buf = re.sub(r"^\s*\d+[.)]\s*", "", line).strip()
        else:
            if not buf:
                buf = line
            elif buf.endswith((".", "!", "?")):
                steps.append(buf.strip())
                buf = line
            else:
                buf = f"{buf} {line}".strip()
    if buf:
        steps.append(buf.strip())
    return [s for s in steps if len(s) > 2]


def parse_recipe_card_text(raw_text: str) -> Dict[str, Any]:
    lines = [l.strip() for l in raw_text.splitlines() if l.strip()]
    if not lines:
        return {"title": "Scanned Recipe Card", "ingredients": [], "steps": [], "rawText": raw_text}

    title = lines[0][:100]
    ing_lines: List[str] = []
    step_lines: List[str] = []

    mode = "auto"
    for line in lines[1:]:
        m_ing = ING_HEADER_RE.match(line)
        if m_ing:
            mode = "ingredients"
            if m_ing.group(2).strip():
                ing_lines.append(m_ing.group(2).strip())
            continue

        m_step = STEP_HEADER_RE.match(line)
        if m_step:
            mode = "steps"
            if m_step.group(2).strip():
                step_lines.append(m_step.group(2).strip())
            continue

        if mode == "ingredients":
            # Detect if recipe transitioned into numbered or long prose instructions without a header
            if NUMBERED_STEP_RE.match(line) or len(line.split()) >= 10:
                mode = "steps"
                step_lines.append(line)
            else:
                ing_lines.append(line)
        elif mode == "steps":
            step_lines.append(line)
        else:
            # Auto mode: once we hit numbered steps or a prose sentence (>= 8 words), lock into steps
            if NUMBERED_STEP_RE.match(line) or len(line.split()) >= 8:
                mode = "steps"
                step_lines.append(line)
            else:
                ing_lines.append(line)

    parsed_ings = [parse_ingredient_line(l) for l in ing_lines]
    clean_steps = _join_wrapped_steps(step_lines)

    return {
        "title": title,
        "ingredients": parsed_ings,
        "steps": clean_steps,
        "rawText": raw_text,
    }
