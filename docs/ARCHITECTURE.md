# Sugar Scanner - MVP Systeemontwerp

## Architectuurdiagram

```
                    +------------------+
                    |   Frontend (SPA) |
                    |   HTML/JS/CSS    |
                    +--------+---------+
                             |
                     Upload foto + optionele info
                             |
                    +--------v---------+
                    |   FastAPI Backend |
                    +--------+---------+
                             |
              +--------------+--------------+
              |              |              |
     +--------v----+  +-----v------+  +----v--------+
     | /analyze    |  | /nutrition |  | /explain    |
     | Claude      |  | DB Lookup  |  | Confidence  |
     | Vision API  |  | + Mapping  |  | + Warnings  |
     +--------+----+  +-----+------+  +----+--------+
              |              |              |
              +--------------+--------------+
                             |
                    +--------v---------+
                    | Voedingsdatabase  |
                    | (NEVO/USDA/OFF)  |
                    +------------------+
```

## Pipeline Modules

### A. Image Analysis (Claude Vision)
- Stap 1 (Extract): Ingredienten + confidence + portie-range
- Stap 2 (Estimate): Mapping naar nutrition + suikers + warnings

### B. Portion Estimation
- Heuristiek op basis van standaard porties
- User input (klein/medium/groot) als override
- Onzekerheidsrange per item

### C. Nutrition Mapping
- Ingebouwde database met NL + internationale producten
- Fuzzy matching voor synoniemen
- Fallback naar "closest generic item"

### D. Sugar Estimation
- Totale suikers = som van alle ingredienten
- Toegevoegde suikers = heuristiek op basis van producttype
- "Verdachte" bronnen krijgen extra aandacht

### E. Validation & Guardrails
- Suiker <= totale koolhydraten
- Plausibiliteitscheck op kcal
- Max portie constraints
- Confidence scoring

## Tech Stack
- **Backend**: Python 3 + FastAPI
- **AI**: Claude Vision API (claude-opus-4-6)
- **Frontend**: Vanilla HTML/JS (geen framework nodig voor MVP)
- **Database**: In-memory JSON (voedingsdata)
- **Deployment**: Lokaal draaibaar

## API Endpoints
1. `POST /api/analyze` - Hoofdendpoint: foto + optionele info -> volledige analyse
2. `POST /api/correct` - Correctie: gebruiker past ingredienten/porties aan
3. `GET /api/health` - Health check
