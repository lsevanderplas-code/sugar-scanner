# Sugar Scanner deployen naar Render.com

## Wat je nodig hebt
- Een GitHub account (gratis: github.com)
- Een Render account (gratis: render.com)
- Je Anthropic API key

## Stap 1: Zet de code op GitHub

1. Ga naar github.com en log in
2. Klik rechtsboven op "+" → "New repository"
3. Naam: `sugar-scanner`
4. Kies "Private" (zodat je code niet openbaar is)
5. Klik "Create repository"
6. Upload alle bestanden uit de sugar-scanner map
   (sleep ze naar de GitHub pagina, of gebruik de "uploading an existing file" link)
   LET OP: upload NIET het .env bestand (daar staat je API key in!)

## Stap 2: Deploy op Render

1. Ga naar render.com en maak een account (kan met je GitHub account)
2. Klik "New" → "Web Service"
3. Verbind je GitHub account en selecteer je `sugar-scanner` repo
4. Vul in:
   - Name: `sugar-scanner`
   - Runtime: `Docker`
   - Instance Type: `Free` (of `Starter` voor snellere respons)
5. Klik "Advanced" en voeg een Environment Variable toe:
   - Key: `ANTHROPIC_API_KEY`
   - Value: (plak hier je API key)
6. Klik "Create Web Service"

## Stap 3: Wacht ~5 minuten

Render bouwt je app automatisch. Als het groen wordt ("Live"),
klik op de URL bovenaan (bijv. https://sugar-scanner.onrender.com).

Dat is je link die je kunt delen!

## Kosten
- Render Free: gratis, maar de server slaapt na 15 min inactiviteit
  (eerste bezoek duurt dan ~30 sec langer)
- Render Starter ($7/maand): altijd aan, snellere respons
- Anthropic API: betaal per gebruik (~$0.01-0.05 per foto-analyse)

## Problemen?
- "Build failed": check of alle bestanden correct zijn geupload
- "Application error": check of de ANTHROPIC_API_KEY correct is ingesteld
- Trage eerste load: normaal bij het gratis plan (server moet opstarten)
