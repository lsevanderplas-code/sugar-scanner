"""
Sugar Scanner MVP - Backend (FastAPI)
=====================================
Analyseert lunchfoto's op suikergehalte via Claude Vision API.

Pipeline:
  1. Foto upload → Claude Vision (ingrediëntherkenning + portie-schatting)
  2. Mapping naar voedingsdatabase (NEVO/USDA/OFF)
  3. Suikerschatting + onzekerheidsanalyse
  4. Validatie + uitleg genereren

Start: uvicorn main:app --reload --port 8000
"""

import base64
import json
import math
import os
import re
from io import BytesIO
from pathlib import Path
from typing import Optional

import anthropic
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, UploadFile, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image

# Laad .env bestand (als het bestaat)
load_dotenv()

# ──────────────────────────────────────────────────────────
# App setup
# ──────────────────────────────────────────────────────────
app = FastAPI(
    title="Sugar Scanner",
    description="Lunchfoto → suikerschatting",
    version="1.0.0-mvp",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve frontend
FRONTEND_DIR = Path(__file__).parent.parent / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

# ──────────────────────────────────────────────────────────
# Voedingsdatabase laden
# ──────────────────────────────────────────────────────────
DB_PATH = Path(__file__).parent.parent / "data" / "nutrition_db.json"
with open(DB_PATH, "r", encoding="utf-8") as f:
    NUTRITION_DB = json.load(f)

# Build lookup index: naam → db_key
NAME_INDEX: dict[str, str] = {}
for key, item in NUTRITION_DB["items"].items():
    for name in item["names"]:
        NAME_INDEX[name.lower().strip()] = key


def find_db_match(ingredient_name: str) -> tuple[Optional[str], Optional[dict]]:
    """Zoek een ingrediënt in de database met fuzzy matching."""
    name = ingredient_name.lower().strip()

    # Exacte match
    if name in NAME_INDEX:
        key = NAME_INDEX[name]
        return key, NUTRITION_DB["items"][key]

    # Substring match
    for db_name, key in NAME_INDEX.items():
        if db_name in name or name in db_name:
            return key, NUTRITION_DB["items"][key]

    # Woord-overlap match
    name_words = set(name.split())
    best_match = None
    best_score = 0
    for db_name, key in NAME_INDEX.items():
        db_words = set(db_name.split())
        overlap = len(name_words & db_words)
        if overlap > best_score and overlap >= 1:
            best_score = overlap
            best_match = key

    if best_match:
        return best_match, NUTRITION_DB["items"][best_match]

    return None, None


# ──────────────────────────────────────────────────────────
# Claude Vision prompts
# ──────────────────────────────────────────────────────────
EXTRACT_PROMPT = """Je bent een expert voedingsanalist gespecialiseerd in Nederlandse en Europese keuken.
Analyseer deze foto van een maaltijd ZEER ZORGVULDIG.

STAP 1 - KIJK GOED: Beschrijf eerst voor jezelf wat je ziet.
- Wat zijn de kleuren, texturen en vormen?
- Is het warm of koud eten?
- Zit het op een bord, in een bakje, op brood?

STAP 2 - IDENTIFICEER: Benoem elk ingrediënt/product.

BELANGRIJKE HERKENNINGSREGELS (voorkom fouten!):
- KAAS is geel/oranje, glad, vaak in plakken → NIET verwarren met ananas of mango
- ANANAS heeft een ruwe schil, is geel van binnen met zichtbare ringen/structuur
- BROOD is bruin/wit, heeft een korst en kruimelstructuur
- HAGELSLAG zijn kleine donkere/gekleurde korrels/staafjes op brood
- BOTER/MARGARINE is een dun laagje, niet zichtbaar als apart item
- SAUS/DRESSING is vloeibaar, glanzend, vaak in kleine hoeveelheden
- Bij twijfel tussen twee items: kies de MEEST WAARSCHIJNLIJKE optie voor een Nederlandse lunch

CONTEXT: Dit is waarschijnlijk een Nederlandse maaltijd. Typische lunchitems zijn:
boterhammen met beleg (kaas, ham, pindakaas, hagelslag), salades, soep, broodjes,
wraps, yoghurt, fruit, crackers, etc.

Geef een JSON-array met objecten:
- "name": ingrediënt naam (Nederlands, lowercase, specifiek: "jonge kaas" niet "kaas-achtig")
- "confidence": 0.0-1.0 (wees EERLIJK - bij twijfel: lager dan 0.5)
- "estimated_grams": beste schatting in gram (gebruik bordgrootte/hand als referentie)
- "grams_range": [min, max] in gram
- "category": een van: brood, zuivel, vleeswaren, vis, groente, fruit, saus, dranken, zoet_beleg, hartig_beleg, koek, snoep, gebak, soep, granen, ontbijtgranen, eiwit, vet, toevoeging, overig
- "is_packaged": true als verpakt product zichtbaar
- "brand": merknaam als leesbaar (anders null)
- "visual_description": korte beschrijving van wat je ZIET ("gele plak op brood", "bruine korrels")

STRENGE REGELS:
- Identificeer ALLEEN wat je daadwerkelijk ZIET - verzin NIETS
- Bij twijfel: confidence < 0.4 en geef beide opties in visual_description
- Gebruik de visuele kenmerken (kleur, textuur, vorm) als primaire basis
- DOE GEEN AANNAMES over ingrediënten die niet zichtbaar zijn
- Een standaard bord is ~26cm, een sneetje brood ~12x10cm

Antwoord ALLEEN met de JSON-array, geen andere tekst."""

EXTRACT_WITH_HINT_PROMPT = """Je bent een expert voedingsanalist gespecialiseerd in Nederlandse en Europese keuken.
Analyseer deze foto van een maaltijd ZEER ZORGVULDIG.

De gebruiker zegt dat dit is: "{hint}"
Portiegrootte indicatie: {portion_size}

STAP 1 - KIJK GOED: Beschrijf eerst voor jezelf wat je ziet.
STAP 2 - VERGELIJK met de hint: klopt de hint met wat je ziet?

BELANGRIJKE HERKENNINGSREGELS (voorkom fouten!):
- KAAS is geel/oranje, glad, vaak in plakken → NIET verwarren met ananas of mango
- ANANAS heeft een ruwe schil, is geel van binnen met zichtbare ringen/structuur
- BROOD is bruin/wit, heeft een korst en kruimelstructuur
- HAGELSLAG zijn kleine donkere/gekleurde korrels/staafjes op brood
- Bij twijfel: vertrouw de hint van de gebruiker (zij weten wat ze eten!)

CONTEXT: Dit is waarschijnlijk een Nederlandse maaltijd.

Geef een JSON-array met objecten:
- "name": ingrediënt naam (Nederlands, lowercase, specifiek)
- "confidence": 0.0-1.0 (hoger als hint bevestigt wat je ziet)
- "estimated_grams": schatting in gram
- "grams_range": [min, max] in gram (pas aan: klein=75%, medium=100%, groot=150%)
- "category": een van: brood, zuivel, vleeswaren, vis, groente, fruit, saus, dranken, zoet_beleg, hartig_beleg, koek, snoep, gebak, soep, granen, ontbijtgranen, eiwit, vet, toevoeging, overig
- "is_packaged": true als verpakt product zichtbaar
- "brand": merknaam als leesbaar (anders null)
- "visual_description": korte beschrijving van wat je ZIET

STRENGE REGELS:
- De hint van de gebruiker is een sterke indicatie - gebruik deze actief
- Maar als je iets EXTRA ziet dat niet in de hint staat, voeg het toe
- Bij twijfel tussen twee items: als de hint er een noemt, kies die
- Identificeer ALLEEN wat zichtbaar is - verzin niets extra's

Antwoord ALLEEN met de JSON-array, geen andere tekst."""


# ──────────────────────────────────────────────────────────
# Sugar estimation heuristieken
# ──────────────────────────────────────────────────────────
# Categorieën met hoog risico op toegevoegde suiker
HIGH_SUGAR_CATEGORIES = {
    "zoet_beleg", "snoep", "dranken", "koek", "gebak",
    "ontbijtgranen", "saus", "toevoeging"
}

# Categorieën waar suiker vrijwel geheel natuurlijk is
NATURAL_SUGAR_CATEGORIES = {
    "fruit", "zuivel", "groente"
}


def estimate_nutrition_for_item(
    item: dict,
    db_key: Optional[str],
    db_entry: Optional[dict],
) -> dict:
    """Bereken voedingswaarden voor één ingrediënt."""
    grams = item.get("estimated_grams", 100)
    grams_range = item.get("grams_range", [grams * 0.7, grams * 1.3])
    confidence = item.get("confidence", 0.5)

    if db_entry:
        per100 = db_entry["per_100g"]
        factor = grams / 100.0
        factor_low = grams_range[0] / 100.0
        factor_high = grams_range[1] / 100.0

        nutrition = {
            "kcal": round(per100["kcal"] * factor, 1),
            "carbs_g": round(per100["carbs_g"] * factor, 1),
            "sugars_g": round(per100["sugars_g"] * factor, 1),
            "sugars_range_g": [
                round(per100["sugars_g"] * factor_low, 1),
                round(per100["sugars_g"] * factor_high, 1),
            ],
            "added_sugars_g": round(per100["added_sugars_g"] * factor, 1),
            "added_sugars_range_g": [
                round(per100["added_sugars_g"] * factor_low, 1),
                round(per100["added_sugars_g"] * factor_high, 1),
            ],
            "protein_g": round(per100["protein_g"] * factor, 1),
            "fat_g": round(per100["fat_g"] * factor, 1),
            "fiber_g": round(per100["fiber_g"] * factor, 1),
            "salt_g": round(per100["salt_g"] * factor, 2),
        }

        return {
            "db_match": db_key,
            "db_source": db_entry.get("source", "unknown"),
            "sugar_note": db_entry.get("sugar_note"),
            "nutrition": nutrition,
            "match_quality": "exact" if confidence > 0.7 else "approximate",
        }
    else:
        # Geen DB match → generieke schatting op basis van categorie
        category = item.get("category", "overig")
        factor = grams / 100.0

        # Conservatieve generieke waarden per categorie
        generic = _generic_nutrition(category)
        nutrition = {k: round(v * factor, 1) for k, v in generic.items()}
        nutrition["sugars_range_g"] = [
            round(nutrition["sugars_g"] * 0.5, 1),
            round(nutrition["sugars_g"] * 2.0, 1),
        ]
        nutrition["added_sugars_range_g"] = [0, round(nutrition["sugars_g"] * 1.5, 1)]

        return {
            "db_match": None,
            "db_source": "generic_estimate",
            "sugar_note": "Geen exacte match in database - generieke schatting",
            "nutrition": nutrition,
            "match_quality": "generic",
        }


def _generic_nutrition(category: str) -> dict:
    """Generieke voedingswaarden per 100g als fallback."""
    defaults = {
        "brood": {"kcal": 260, "carbs_g": 48, "sugars_g": 4, "added_sugars_g": 2, "protein_g": 9, "fat_g": 3, "fiber_g": 3, "salt_g": 1},
        "zuivel": {"kcal": 65, "carbs_g": 5, "sugars_g": 5, "added_sugars_g": 0, "protein_g": 3.5, "fat_g": 3, "fiber_g": 0, "salt_g": 0.1},
        "vleeswaren": {"kcal": 120, "carbs_g": 1, "sugars_g": 0.5, "added_sugars_g": 0.3, "protein_g": 18, "fat_g": 5, "fiber_g": 0, "salt_g": 2},
        "vis": {"kcal": 120, "carbs_g": 0, "sugars_g": 0, "added_sugars_g": 0, "protein_g": 20, "fat_g": 4, "fiber_g": 0, "salt_g": 1},
        "groente": {"kcal": 25, "carbs_g": 4, "sugars_g": 2, "added_sugars_g": 0, "protein_g": 1.5, "fat_g": 0.3, "fiber_g": 2, "salt_g": 0},
        "fruit": {"kcal": 55, "carbs_g": 13, "sugars_g": 10, "added_sugars_g": 0, "protein_g": 0.6, "fat_g": 0.2, "fiber_g": 2, "salt_g": 0},
        "saus": {"kcal": 150, "carbs_g": 12, "sugars_g": 8, "added_sugars_g": 5, "protein_g": 1, "fat_g": 10, "fiber_g": 0, "salt_g": 1.5},
        "dranken": {"kcal": 40, "carbs_g": 10, "sugars_g": 9, "added_sugars_g": 5, "protein_g": 0.2, "fat_g": 0, "fiber_g": 0, "salt_g": 0},
        "zoet_beleg": {"kcal": 350, "carbs_g": 65, "sugars_g": 55, "added_sugars_g": 50, "protein_g": 3, "fat_g": 8, "fiber_g": 1, "salt_g": 0.1},
        "hartig_beleg": {"kcal": 250, "carbs_g": 10, "sugars_g": 3, "added_sugars_g": 1, "protein_g": 12, "fat_g": 18, "fiber_g": 2, "salt_g": 1},
        "koek": {"kcal": 400, "carbs_g": 65, "sugars_g": 30, "added_sugars_g": 25, "protein_g": 5, "fat_g": 15, "fiber_g": 1, "salt_g": 0.5},
        "snoep": {"kcal": 450, "carbs_g": 65, "sugars_g": 45, "added_sugars_g": 40, "protein_g": 4, "fat_g": 18, "fiber_g": 1, "salt_g": 0.3},
        "gebak": {"kcal": 380, "carbs_g": 50, "sugars_g": 20, "added_sugars_g": 15, "protein_g": 6, "fat_g": 18, "fiber_g": 1, "salt_g": 0.5},
        "ontbijtgranen": {"kcal": 400, "carbs_g": 60, "sugars_g": 18, "added_sugars_g": 12, "protein_g": 9, "fat_g": 12, "fiber_g": 6, "salt_g": 0.2},
        "granen": {"kcal": 130, "carbs_g": 27, "sugars_g": 0.5, "added_sugars_g": 0, "protein_g": 3, "fat_g": 0.5, "fiber_g": 1, "salt_g": 0},
        "soep": {"kcal": 40, "carbs_g": 6, "sugars_g": 3, "added_sugars_g": 1.5, "protein_g": 1.5, "fat_g": 1, "fiber_g": 0.5, "salt_g": 0.8},
        "eiwit": {"kcal": 140, "carbs_g": 1, "sugars_g": 0.5, "added_sugars_g": 0, "protein_g": 12, "fat_g": 10, "fiber_g": 0, "salt_g": 0.3},
        "vet": {"kcal": 500, "carbs_g": 0.3, "sugars_g": 0.2, "added_sugars_g": 0, "protein_g": 0.5, "fat_g": 55, "fiber_g": 0, "salt_g": 0.5},
        "toevoeging": {"kcal": 300, "carbs_g": 75, "sugars_g": 70, "added_sugars_g": 70, "protein_g": 0, "fat_g": 0, "fiber_g": 0, "salt_g": 0},
    }
    return defaults.get(category, {"kcal": 100, "carbs_g": 15, "sugars_g": 5, "added_sugars_g": 2, "protein_g": 3, "fat_g": 3, "fiber_g": 1, "salt_g": 0.3})


# ──────────────────────────────────────────────────────────
# Validatie & guardrails
# ──────────────────────────────────────────────────────────
def validate_and_adjust(items_with_nutrition: list[dict]) -> tuple[list[dict], list[str]]:
    """Valideer voedingswaarden en corrigeer onplausibele waarden."""
    warnings = []

    for item in items_with_nutrition:
        n = item.get("nutrition_data", {}).get("nutrition", {})
        name = item.get("name", "onbekend")

        # Regel 1: suiker kan niet > totale carbs
        if n.get("sugars_g", 0) > n.get("carbs_g", 0) * 1.05:
            warnings.append(
                f"⚠️ {name}: suiker ({n['sugars_g']}g) > koolhydraten ({n['carbs_g']}g) - gecorrigeerd"
            )
            n["sugars_g"] = n["carbs_g"]

        # Regel 2: toegevoegde suiker kan niet > totale suiker
        if n.get("added_sugars_g", 0) > n.get("sugars_g", 0) * 1.05:
            warnings.append(
                f"⚠️ {name}: toegevoegde suiker ({n['added_sugars_g']}g) > totale suiker ({n['sugars_g']}g) - gecorrigeerd"
            )
            n["added_sugars_g"] = n["sugars_g"]

        # Regel 3: kcal plausibiliteitscheck (macro's → kcal)
        calc_kcal = (
            n.get("carbs_g", 0) * 4
            + n.get("protein_g", 0) * 4
            + n.get("fat_g", 0) * 9
        )
        if n.get("kcal", 0) > 0 and abs(calc_kcal - n["kcal"]) / max(n["kcal"], 1) > 0.3:
            warnings.append(
                f"ℹ️ {name}: berekende kcal ({calc_kcal:.0f}) wijkt af van database ({n['kcal']})"
            )

        # Regel 4: portie-limieten
        grams = item.get("estimated_grams", 0)
        category = item.get("category", "overig")
        max_portions = {
            "brood": 200, "zuivel": 500, "vleeswaren": 100, "groente": 500,
            "fruit": 400, "saus": 100, "dranken": 750, "zoet_beleg": 60,
            "koek": 200, "snoep": 150, "gebak": 200, "soep": 600,
        }
        max_g = max_portions.get(category, 500)
        if grams > max_g:
            warnings.append(
                f"⚠️ {name}: portie ({grams}g) lijkt hoog voor {category} (max verwacht: {max_g}g)"
            )

    return items_with_nutrition, warnings


# ──────────────────────────────────────────────────────────
# Explanation generator
# ──────────────────────────────────────────────────────────
def generate_explanation(items_with_nutrition: list[dict]) -> dict:
    """Genereer uitleg over suikerbronnen en aannames."""
    sugar_sources = []
    assumptions = []
    total_sugars = 0
    total_added = 0

    for item in items_with_nutrition:
        n = item.get("nutrition_data", {}).get("nutrition", {})
        name = item["name"]
        sugars = n.get("sugars_g", 0)
        added = n.get("added_sugars_g", 0)

        total_sugars += sugars
        total_added += added

        if sugars > 1:
            sugar_sources.append({
                "item": name,
                "sugars_g": sugars,
                "added_sugars_g": added,
                "type": "toegevoegd" if added > sugars * 0.5 else "natuurlijk" if added < sugars * 0.2 else "mix",
            })

        # Track aannames
        nd = item.get("nutrition_data", {})
        if nd.get("match_quality") == "generic":
            assumptions.append(f"'{name}' niet gevonden in database - generieke schatting gebruikt")
        elif nd.get("match_quality") == "approximate":
            assumptions.append(f"'{name}' gematcht op '{nd.get('db_match')}' (niet exact)")

    # Sorteer op suikergehalte
    sugar_sources.sort(key=lambda x: x["sugars_g"], reverse=True)

    return {
        "main_sugar_sources": sugar_sources[:5],
        "assumptions": assumptions,
        "total_sugars_g": round(total_sugars, 1),
        "total_added_sugars_g": round(total_added, 1),
        "added_sugar_reliability": _assess_added_sugar_reliability(items_with_nutrition),
    }


def _assess_added_sugar_reliability(items: list[dict]) -> str:
    """Beoordeel hoe betrouwbaar de schatting van toegevoegde suikers is."""
    generic_count = sum(1 for i in items if i.get("nutrition_data", {}).get("match_quality") == "generic")
    total = len(items)

    if generic_count == 0:
        return "redelijk_betrouwbaar"
    elif generic_count / max(total, 1) < 0.3:
        return "matig_betrouwbaar"
    else:
        return "onzeker"


# ──────────────────────────────────────────────────────────
# Confidence scoring
# ──────────────────────────────────────────────────────────
def calculate_confidence(items_with_nutrition: list[dict]) -> float:
    """Bereken overall confidence score (0-1)."""
    if not items_with_nutrition:
        return 0.0

    factors = []

    # Factor 1: gemiddelde herkennings-confidence
    avg_conf = sum(i.get("confidence", 0.5) for i in items_with_nutrition) / len(items_with_nutrition)
    factors.append(avg_conf)

    # Factor 2: database match kwaliteit
    match_scores = []
    for i in items_with_nutrition:
        mq = i.get("nutrition_data", {}).get("match_quality", "generic")
        match_scores.append({"exact": 1.0, "approximate": 0.6, "generic": 0.3}.get(mq, 0.3))
    factors.append(sum(match_scores) / len(match_scores))

    # Factor 3: aantal items (meer items = meer onzekerheid)
    item_penalty = max(0.5, 1.0 - len(items_with_nutrition) * 0.05)
    factors.append(item_penalty)

    return round(sum(factors) / len(factors), 2)


# ──────────────────────────────────────────────────────────
# Image processing
# ──────────────────────────────────────────────────────────
def process_image(image_bytes: bytes) -> tuple[str, str]:
    """Verwerk en optimaliseer afbeelding. Retourneert (base64, media_type)."""
    img = Image.open(BytesIO(image_bytes))

    # Bepaal media type
    fmt = img.format or "JPEG"
    media_type_map = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp", "GIF": "image/gif"}
    media_type = media_type_map.get(fmt, "image/jpeg")

    # Resize als te groot (max 1568px langste zijde voor Claude)
    max_dim = 1568
    if max(img.size) > max_dim:
        ratio = max_dim / max(img.size)
        new_size = (int(img.size[0] * ratio), int(img.size[1] * ratio))
        img = img.resize(new_size, Image.LANCZOS)

    # Convert RGBA → RGB
    if img.mode == "RGBA":
        background = Image.new("RGB", img.size, (255, 255, 255))
        background.paste(img, mask=img.split()[3])
        img = background

    # Encode
    buffer = BytesIO()
    save_fmt = "JPEG" if fmt not in ("PNG", "WEBP") else fmt
    img.save(buffer, format=save_fmt, quality=85)
    b64 = base64.standard_b64encode(buffer.getvalue()).decode("utf-8")

    if save_fmt == "JPEG":
        media_type = "image/jpeg"
    elif save_fmt == "PNG":
        media_type = "image/png"
    elif save_fmt == "WEBP":
        media_type = "image/webp"

    return b64, media_type


# ──────────────────────────────────────────────────────────
# API Endpoints
# ──────────────────────────────────────────────────────────
@app.get("/api/health")
async def health():
    return {"status": "ok", "version": "1.0.0-mvp"}


@app.post("/api/analyze")
async def analyze_image(
    image: UploadFile = File(...),
    hint: Optional[str] = Form(None),
    portion_size: Optional[str] = Form("medium"),
):
    """
    Hoofdendpoint: analyseer een foto en retourneer suikerschatting.

    - image: foto van een maaltijd (JPEG/PNG/WEBP)
    - hint: optionele beschrijving ("boterham met hagelslag")
    - portion_size: klein / medium / groot
    """
    # 1. Valideer input
    if not image.content_type or not image.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Alleen afbeeldingen (JPEG/PNG/WEBP) worden geaccepteerd")

    image_bytes = await image.read()
    if len(image_bytes) > 20 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Afbeelding mag maximaal 20MB zijn")

    # 2. Process image
    b64_image, media_type = process_image(image_bytes)

    # 3. Claude Vision - Stap 1: Extract ingrediënten
    client = anthropic.Anthropic()

    if hint and hint.strip():
        prompt = EXTRACT_WITH_HINT_PROMPT.format(
            hint=hint.strip(),
            portion_size=portion_size or "medium"
        )
    else:
        prompt = EXTRACT_PROMPT

    try:
        response = client.messages.create(
            model="claude-sonnet-4-5",  # Sonnet voor snelheid + kosten in MVP
            max_tokens=4096,
            temperature=0.2,  # Lager = consistenter, minder hallucinaties
            messages=[{
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": media_type,
                            "data": b64_image,
                        },
                    },
                    {"type": "text", "text": prompt},
                ],
            }],
        )
    except anthropic.APIError as e:
        raise HTTPException(status_code=502, detail=f"Claude API fout: {str(e)}")

    # 4. Parse Claude response
    raw_text = response.content[0].text.strip()

    # Strip markdown code fences als die er zijn
    if raw_text.startswith("```"):
        raw_text = re.sub(r"^```(?:json)?\s*", "", raw_text)
        raw_text = re.sub(r"\s*```$", "", raw_text)

    try:
        detected_items = json.loads(raw_text)
    except json.JSONDecodeError:
        # Probeer JSON te extracten uit de tekst
        json_match = re.search(r"\[.*\]", raw_text, re.DOTALL)
        if json_match:
            try:
                detected_items = json.loads(json_match.group())
            except json.JSONDecodeError:
                raise HTTPException(
                    status_code=500,
                    detail="Kon de analyse niet verwerken. Probeer het opnieuw."
                )
        else:
            raise HTTPException(
                status_code=500,
                detail="Kon de analyse niet verwerken. Probeer het opnieuw."
            )

    if not isinstance(detected_items, list):
        raise HTTPException(status_code=500, detail="Onverwacht analyseresultaat")

    # 5. Map naar database + bereken nutritie
    items_with_nutrition = []
    for item in detected_items:
        name = item.get("name", "onbekend")
        db_key, db_entry = find_db_match(name)

        nutrition_data = estimate_nutrition_for_item(item, db_key, db_entry)
        item["nutrition_data"] = nutrition_data
        items_with_nutrition.append(item)

    # 6. Valideer
    items_with_nutrition, validation_warnings = validate_and_adjust(items_with_nutrition)

    # 7. Bereken totalen
    totals = {
        "sugars_g": 0, "added_sugars_g": 0, "kcal": 0,
        "carbs_g": 0, "protein_g": 0, "fat_g": 0,
        "fiber_g": 0, "salt_g": 0,
        "sugars_range_g": [0, 0],
        "added_sugars_range_g": [0, 0],
    }
    for item in items_with_nutrition:
        n = item.get("nutrition_data", {}).get("nutrition", {})
        for key in ["sugars_g", "added_sugars_g", "kcal", "carbs_g", "protein_g", "fat_g", "fiber_g", "salt_g"]:
            totals[key] = round(totals[key] + n.get(key, 0), 1)
        for key in ["sugars_range_g", "added_sugars_range_g"]:
            rng = n.get(key, [0, 0])
            totals[key][0] = round(totals[key][0] + rng[0], 1)
            totals[key][1] = round(totals[key][1] + rng[1], 1)

    # 8. Genereer uitleg
    explanation = generate_explanation(items_with_nutrition)
    explanation["warnings"] = validation_warnings

    # 9. Confidence
    confidence = calculate_confidence(items_with_nutrition)

    # 10. Bouw response
    api_response = {
        "detected_items": [
            {
                "name": item["name"],
                "confidence": item.get("confidence", 0.5),
                "estimated_grams": item.get("estimated_grams"),
                "grams_range": item.get("grams_range"),
                "category": item.get("category"),
                "is_packaged": item.get("is_packaged", False),
                "brand": item.get("brand"),
                "db_match": item["nutrition_data"]["db_match"],
                "db_source": item["nutrition_data"]["db_source"],
                "match_quality": item["nutrition_data"]["match_quality"],
                "sugar_note": item["nutrition_data"].get("sugar_note"),
                "nutrition": item["nutrition_data"]["nutrition"],
            }
            for item in items_with_nutrition
        ],
        "nutrition_total": totals,
        "explanation": explanation,
        "confidence_overall": confidence,
        "disclaimer": "Dit is een schatting, geen medisch of dieetadvies. Werkelijke waarden kunnen afwijken.",
    }

    return api_response


@app.post("/api/correct")
async def correct_analysis(corrections: dict):
    """
    Herberekening na gebruikerscorrecties.

    Input: {
        "items": [
            {"name": "...", "estimated_grams": ..., "category": "...", "remove": false},
            ...
        ],
        "add_items": [
            {"name": "...", "estimated_grams": ..., "category": "..."}
        ]
    }
    """
    corrected_items = corrections.get("items", [])
    add_items = corrections.get("add_items", [])

    # Filter verwijderde items
    active_items = [i for i in corrected_items if not i.get("remove", False)]
    active_items.extend(add_items)

    items_with_nutrition = []
    for item in active_items:
        name = item.get("name", "onbekend")
        db_key, db_entry = find_db_match(name)

        # Gebruik gecorrigeerde grams als beschikbaar
        item["confidence"] = 0.9  # Gebruiker heeft gecorrigeerd
        nutrition_data = estimate_nutrition_for_item(item, db_key, db_entry)
        item["nutrition_data"] = nutrition_data
        items_with_nutrition.append(item)

    # Valideer en bereken
    items_with_nutrition, warnings = validate_and_adjust(items_with_nutrition)

    totals = {
        "sugars_g": 0, "added_sugars_g": 0, "kcal": 0,
        "carbs_g": 0, "protein_g": 0, "fat_g": 0,
        "fiber_g": 0, "salt_g": 0,
        "sugars_range_g": [0, 0],
        "added_sugars_range_g": [0, 0],
    }
    for item in items_with_nutrition:
        n = item.get("nutrition_data", {}).get("nutrition", {})
        for key in ["sugars_g", "added_sugars_g", "kcal", "carbs_g", "protein_g", "fat_g", "fiber_g", "salt_g"]:
            totals[key] = round(totals[key] + n.get(key, 0), 1)
        for key in ["sugars_range_g", "added_sugars_range_g"]:
            rng = n.get(key, [0, 0])
            totals[key][0] = round(totals[key][0] + rng[0], 1)
            totals[key][1] = round(totals[key][1] + rng[1], 1)

    explanation = generate_explanation(items_with_nutrition)
    explanation["warnings"] = warnings
    confidence = calculate_confidence(items_with_nutrition)

    return {
        "detected_items": [
            {
                "name": item["name"],
                "confidence": item.get("confidence", 0.9),
                "estimated_grams": item.get("estimated_grams"),
                "grams_range": item.get("grams_range"),
                "category": item.get("category"),
                "db_match": item["nutrition_data"]["db_match"],
                "db_source": item["nutrition_data"]["db_source"],
                "match_quality": item["nutrition_data"]["match_quality"],
                "sugar_note": item["nutrition_data"].get("sugar_note"),
                "nutrition": item["nutrition_data"]["nutrition"],
            }
            for item in items_with_nutrition
        ],
        "nutrition_total": totals,
        "explanation": explanation,
        "confidence_overall": confidence,
        "disclaimer": "Dit is een schatting, geen medisch of dieetadvies.",
    }


@app.get("/")
async def serve_frontend():
    index_path = FRONTEND_DIR / "index.html"
    if index_path.exists():
        return FileResponse(str(index_path))
    return {"message": "Sugar Scanner API - gebruik /docs voor API documentatie"}
