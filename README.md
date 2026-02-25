# Sugar Scanner MVP

Lunchfoto-analysetool die het suikergehalte van je maaltijd schat met behulp van Claude Vision AI.

## Quick Start

```bash
# 1. Installeer dependencies
cd backend
pip install -r requirements.txt

# 2. Stel je API key in
export ANTHROPIC_API_KEY="sk-ant-..."

# 3. Start de server
uvicorn main:app --reload --port 8000
```

Open http://localhost:8000 in je browser.

## Hoe het werkt

1. Upload een foto van je lunch (of maak er een met je camera)
2. Optioneel: geef een hint ("boterham met hagelslag") en portiegrootte
3. Claude Vision herkent ingredienten en schat porties
4. Het systeem matcht naar een voedingsdatabase (55 NL producten)
5. Je krijgt een suikerschatting met range, bronnen en uitleg
6. Je kunt ingredienten corrigeren voor een herberekening

## Projectstructuur

```
sugar-scanner/
├── backend/
│   ├── main.py              # FastAPI server + alle logica
│   └── requirements.txt
├── frontend/
│   └── index.html           # Single-page app (HTML/JS/CSS)
├── data/
│   └── nutrition_db.json    # Voedingsdatabase (55 NL items)
├── docs/
│   └── ARCHITECTURE.md      # Systeemontwerp
└── README.md
```

## API Endpoints

### POST /api/analyze
Foto upload + analyse. Retourneert volledige suikerschatting.

### POST /api/correct
Herberekening na gebruikerscorrecties op ingredienten/porties.

### GET /api/health
Health check.

## Voedingsdatabase
55 Nederlandse producten uit NEVO, USDA en Open Food Facts. Bevat o.a.:
hagelslag, stroop, ontbijtkoek, pindakaas, diverse broodsoorten,
zuivel, fruit, dranken, sauzen, en meer.

## Technische keuzes

- **Claude Sonnet 4.5** voor Vision (snelheid + kosten balance)
- **2-staps prompt**: eerst extract (wat zie je?), dan estimate (hoeveel suiker?)
- **Guardrails**: suiker <= carbs, portie-limieten, kcal plausibiliteit
- **Confidence scoring**: combinatie van herkenningszekerheid + database matchkwaliteit
