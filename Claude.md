# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Working Agreement

1. **Autonomy:** Apply code changes automatically without asking for confirmation. Work in a continuous flow until a task is completed.
2. **Updates:** Only stop to provide updates at critical decision points or high-impact architectural choices.
3. **Method:** Use PSB (Plan, Setup, Build). Do not start building until Setup is verified.

---

## Common Commands

```bash
# Local development setup
pip install -r requirements.txt
playwright install chromium

# Run the full pipeline locally (requires .env file)
# ⚠️  Always run from src/ — modules use relative imports and fail from root
cd src && python main.py

# Test a specific module in isolation (run from src/, no .env needed)
cd src && python -c "from cleaner import clean_html; print(clean_html('<p>Test</p>'))"

# Manually trigger a GitHub Actions run
# → GitHub UI: Actions → "De Dagkrant - Nieuwsbundel" → Run workflow

# Analyze a generated PDF (text extraction)
cd src && python -c "from pypdf import PdfReader; r = PdfReader('../path/to/dagkrant.pdf'); [print(p.extract_text()) for p in r.pages]"
```

**Required `.env` file** (copy from `.env.example`):
```
GMAIL_USER=...
GMAIL_APP_PASSWORD=...      # Gmail App Password (not regular password)
OPENAI_API_KEY=...
TARGET_EMAIL=...
KINDLE_EMAIL=...             # Send to Kindle e-reader (optional)
SMTP_SERVER=smtp.gmail.com
SMTP_PORT=587
```

**No formal test suite.** Testing is done by running the pipeline and inspecting the PDF output. When modifying `cleaner.py`, test changes by feeding raw newsletter HTML through `clean_html()` in isolation and verifying the output still contains the article's real content.

---

## Architecture

The pipeline runs linearly in `src/main.py`. Each article is processed independently — a failure in one article never stops the rest.

```
Gmail IMAP (label: "Nieuwsbrieven")
    ↓  fetcher.py
Fetch emails → deduplicate by subject (>90% similarity) → max 3 per sender
    ↓  main.py
is_website_template()? → skip if true
    ↓  cleaner.py
clean_html() → multi-pass HTML sanitization (see below)
    ↓  main.py
_get_truly_visible_text() < 300 chars? → skip
    ↓  main.py
deduplicate_title() → hide h1/h2 matching subject
    ↓  translator.py
detect_language() → translate_html() if English (gpt-4o-mini)
    ↓  cleaner.py
strip_ai_artifacts() → remove code fences from translator output
    ↓  main.py
FINAL CHECK: _get_truly_visible_text() < 100 chars? → skip
    ↓  translator.py
generate_toc_entry() with content snippet → informative title + description
    ↓  renderer.py
render_cover_page() [Jinja2 → templates/cover.html]
compose_full_html() → single HTML doc with CSS page-break logic
render_pdf() [Playwright Chromium, headless, A4, 60s timeout]
    ↓
send_email_with_pdf() via SMTP → TARGET_EMAIL
send_email_with_pdf() via SMTP → KINDLE_EMAIL (optioneel)
send_email_with_pdf() via SMTP → READWISE_EMAIL (Readwise Reader-feed, standaard aan)
```

### Module responsibilities

| File | Role |
|---|---|
| `src/main.py` | Orchestration. Sender deduplication, content validation (two-pass), PDF page-count check |
| `src/fetcher.py` | Gmail IMAP. Multi-label support (including sublabels like `Nieuwsbrieven/AI Report`). Forwards detection |
| `src/cleaner.py` | HTML sanitization. The largest module (~950 lines). Multi-pass cleaning. **Primary source of content-loss bugs — changes here need careful before/after testing** |
| `src/translator.py` | Language detection (heuristic word-list) + OpenAI translation (gpt-4o-mini). TOC entry generation |
| `src/renderer.py` | Jinja2 cover page, CSS composition, Playwright PDF rendering, SMTP sending (email + Kindle) |
| `templates/cover.html` | Jinja2 template. Receives: `date`, `edition_number`, `newsletter_count`, `toc_entries[]` |

### cleaner.py — cleaning pipeline order

Cleaning runs in strict order; early passes enable later ones:

1. `_remove_ai_artifacts_raw()` — strip code fences (`` ```html ``, including nested/double fences)
2. `_remove_ghost_text_raw()` — remove placeholder/website-template text at string level
3. `_remove_mso_conditionals()` — strip Outlook/MSO conditional comments
4. BeautifulSoup parsing starts
5. `_remove_forwarding_headers()` — email forward metadata
6. `_remove_user_signature()` — Fioretti College-specific disclaimers
7. `_remove_comments()` + `<script>`/`<noscript>`/`<style>`/`<link>` + niet-renderbare media (`iframe`/`audio`/`video`/`embed`/`object`). **`<style>`/`<link>` worden verwijderd omdat globale resets (`body { background }`) anders over het HELE PDF lekken — incl. de voorpagina (oorzaak van de roze cover-bug).**
8. `_remove_html_artifact()` — stray "html" text nodes from nested `<html>` tags
9. `_remove_tracking_pixels()` — 1×1 images
10. `_flatten_nrc_drop_caps()` + `_remove_nrc_promo_footer()` — NRC-specific fixes
11. `_remove_killlisted_elements()` — kill-list patterns (browser-view prompts, social buttons, placeholders, website templates)
12. `_remove_boilerplate_intros()` — known newsletter opening phrases
13. `_remove_advertisements()` — ad blocks + their siblings
14. `_remove_footers()` — unsubscribe sections, addresses, powered-by footers (bottom 40% only)
15. `_remove_empty_containers()` — cleanup orphaned divs/tds

Public utility functions: `is_website_template()`, `deduplicate_title()`, `strip_ai_artifacts()`, `minimal_clean()`.

**`minimal_clean()` — vangnet tegen content-loss:** doet alleen de veilige verwijderingen (scripts/styles/media/comments/tracking, géén kill-list/footers/ads/boilerplate/lege-containers). `main.py` valt hierop terug wanneer `clean_html()` de zichtbare tekst onder de 300-drempel brengt terwijl het origineel wél inhoud had — zo verdwijnt een artikel niet meer doordat de agressieve opschoning het volledig wegvaagt.

### Key thresholds (defined in `main.py`)

| Constant | Value | Purpose |
|---|---|---|
| `_HOURS_BACK` | 192 | Terugkijkvenster weekkrant (8 dagen); verzonden-administratie voorkomt duplicaten |
| `_SEEN_RETENTION_DAYS` | 14 | Bewaartermijn verzonden-administratie (twee edities) |
| `MAX_PER_SENDER` | 5 | Max articles per unique sender per edition |
| min visible text | 300 chars | Articles below this after cleaning are skipped (early check) |
| min final text | 100 chars | Articles below this after ALL processing are skipped (final safety net) |

**Geen artikel- of lengtebeperkingen:** nieuwsbrieven worden volledig weergegeven, zonder afkap. Er is geen maximumaantal artikelen per PDF.

### Schedule & CI

**Workflow file:** `.github/workflows/dagkrant.yml` · **Lokale trigger:** `run_dagkrant.ps1`

**De krant is een weekkrant: elke vrijdag, klaar vóór de print om 12:00** (sinds 20 september 2026; daarvoor een dagkrant, 09:00 dagelijks). Dennis print hem vrijdag om 12:00 en leest hem in het weekend. **Terugkijkvenster: 8 dagen** (7 dagen = één editie, plus 1 dag overlap voor mails die pas na de vorige editie hun label kregen; Dennis labelt handmatig). De **verzonden-administratie** (message-id/URL → verzenddatum, in de Actions-cache onder key `dagkrant-seen-<run_id>`, `restore-keys: dagkrant-seen-` pakt de recentste; lokaal `logs/seen_ids.json`, pad via env `SEEN_IDS_FILE`) voorkomt duplicaten tussen edities. Regels: registratie gebeurt pas ná geslaagde verzending; álle meegewogen mails tellen als gedekt (ook wat door limieten/contentchecks afviel — elke mail krijgt precies één kans); webartikelen (stap 1b) worden op URL geregistreerd; magazine-runs raken de administratie niet aan; zonder administratie (eerste run of verlopen cache) telt alles in het venster mee. **Let op:** GitHub verwijdert Actions-cache-items die 7 dagen niet zijn gebruikt — bij een weekritme is dat krap. Gaat de administratie verloren, dan komt hooguit de overlapdag uit de vorige editie dubbel. **De pijplijn draait altijd in de cloud (GitHub Actions); de pc start die alleen stipt op tijd.**

**Trigger-architectuur (waarom dit zo is):** Een **Windows Taakplanner-taak `Weekkrant-Vrijdag`** op de pc van Dennis (wekelijks, **vrijdag 08:00**) draait `run_dagkrant.ps1`, dat via de GitHub-API `workflow_dispatch` aanroept — die start de cloud-run binnen seconden, zonder GitHub-wachtrij. De krant wordt dus volledig in de cloud opgehaald, vertaald, gerenderd en gemaild. De trigger staat om 08:00 omdat een weekkrant veel artikelen bevat en de cloud-run (vooral het vertalen) een uur of langer kan duren; zo is de krant ruim vóór de print om **12:00** binnen. De taak heeft **StartWhenAvailable**: staat de pc om 08:00 uit, dan vuurt hij alsnog zodra de pc weer aan en ingelogd is. `run_dagkrant.ps1` dispatcht **alleen op vrijdag** (`-Force` om handmatig op een andere dag te testen): op 14 okt 2026 haalde StartWhenAvailable de gemiste run van vrijdag pas op woensdag in — dat had een tweede editie midden in de week opgeleverd (de dagmarkering is per datum en houdt dat niet tegen). *Historie:* de eerdere taak `Dagkrant-1500` (ma/wo/do/vr 14:30) bleek in juli 2026 spoorloos verdwenen (vermoedelijk gewist door een Windows-update); op 17 juli opnieuw geregistreerd als `Dagkrant-0830` (dagelijks 08:30); op 20 september 2026 vervangen door `Weekkrant-Vrijdag`.

*Waarom niet lokaal draaien:* het werknetwerk **blokkeert de mailpoorten** (IMAP 993 / SMTP 587) — getest met `Test-NetConnection`. Alleen HTTPS (443) werkt, precies genoeg om de cloud-run aan te sturen. *Waarom niet GitHub-cron als primair:* die wordt best-effort uitgesteld (geobserveerd: 18:33 CEST i.p.v. op tijd). De eerdere externe trigger (cron-job.org) viel uit — vermoedelijk een verlopen PAT.

**Authenticatie zonder aparte PAT:** `run_dagkrant.ps1` haalt het GitHub-token op uit **Git Credential Manager** (`git credential fill` — hetzelfde `gho_`-token dat `git push` gebruikt; bleek `workflow_dispatch`-rechten te hebben). Geen secret in de repo, geen losse PAT. Werkt non-interactief zolang de taak draait als de ingelogde gebruiker (vandaar `-LogonType Interactive`). Verloopt het token → eenmalig `git push` of `git fetch` doen ververst het via GCM.

**Achtervang + geen dubbele verzending:** de `schedule`-cron (`0 1 * * 5` = vrijdag 03:00 CEST, 02:00 CET in de winter; beheerd via de Planning-kaart in `dashboard.html`) staat sinds 14 okt 2026 **vroeg**: op 9 oktober vuurde de Taakplanner niet en kwam de cron (toen 08:00) pas om 14:29 — ná de print. Met 03:00 is de krant ook bij uren vertraging vóór 12:00 binnen; op een gewone vrijdag verstuurt de cron dus al en slaat de 08:00-dispatch over. Dubbel-verzending is uitgesloten door de **dagmarkering in de Actions-cache** (key `dagkrant-sent-<datum>`, Europe/Amsterdam): op een normale vrijdag verstuurt de 08:00-dispatch en zet de markering; de latere `schedule`-cron ziet de cache-hit en slaat alles over. Beide triggers draaien dezelfde workflow, dus de cache geldt voor allebei. De markering wordt alleen bij `success()` geschreven, zodat een gefaalde run opnieuw mag. Een `concurrency`-group (`dagkrant-edition`) serialiseert gelijktijdige runs.

**Lokale taak beheren** (PowerShell): `Get-ScheduledTaskInfo -TaskName Weekkrant-Vrijdag` (volgende/laatste run + resultaat), `Start-ScheduledTask -TaskName Weekkrant-Vrijdag` (nu triggeren/testen), `Disable-ScheduledTask` / `Enable-ScheduledTask` (tijdelijk uit/aan). Aangemaakt met `Register-ScheduledTask` + `-LogonType Interactive` (geen wachtwoordopslag) en `-StartWhenAvailable`. **Let op:** een taaknaam mag geen `:` bevatten — vandaar `Weekkrant-Vrijdag` i.p.v. een naam met een tijd erin.

Runs on `ubuntu-latest` met Python 3.12; Playwright Chromium wordt gecachet. Secrets (`GMAIL_USER`, `GMAIL_APP_PASSWORD`, `OPENAI_API_KEY`, `TARGET_EMAIL`, `KINDLE_EMAIL`) staan in GitHub repository secrets.

**Debugging:** trigger lokaal → `logs/dagkrant-<datum>.log` (alleen de dispatch-status). De inhoudelijke run → GitHub UI → Actions → klik de run → vouw "Run De Weekkrant" uit. Via de API: `GET /repos/dennisvwieringen-web/Dagkrant-6.0/actions/runs` met het GCM-token.

### Magazine-modus (bundel van één nieuwsbrief over een vast datumbereik)

Naast de wekelijkse editie kan dezelfde workflow ook een **magazine** genereren: **alle edities van precies één nieuwsbrief** binnen een gekozen datumbereik — bv. "elke Oliver Burkeman van mei t/m juli". Getriggerd via `dashboard.html` (kaart "Magazine maken") of direct via `workflow_dispatch` met `mode: magazine`.

**Eén nieuwsbrief per magazine is de definitie, geen toevallige beperking** (vastgesteld 29-07-2026). De nieuwsbriefkeuze is verplicht: zonder keuze stopt `main.py` met een foutmelding in plaats van "alles uit de periode" te bundelen.

- **Inputs:** `mode` (`dagkrant`/`magazine`), `newsletter`, `date_from`/`date_to` (`YYYY-MM-DD`), `title` — gedefinieerd in `.github/workflows/dagkrant.yml`, doorgegeven aan `main.py` als env vars (`MODE`, `MAGAZINE_NEWSLETTER`, `MAGAZINE_FROM`, `MAGAZINE_TO`, `MAGAZINE_TITLE`). `MAGAZINE_SENDER` wordt nog als fallback gelezen zodat een oude aanroep niet stilvalt.
- **Nieuwsbrief-rolmenu:** het dashboard toont een rolmenu met **radio-knoppen** (één keuze). De lijst in `newsletters.json` (repo-root) spiegelt de Gmail-sublabels onder "Nieuwsbrieven" en is vanuit het rolmenu zelf te beheren (+ Toevoegen / ✕ verwijderen schrijft via de GitHub Contents-API terug).
- **Titelconventies:** weekkrant-mail/PDF heet "Weekkrant — <datum>" resp. "Weekkrant <datum>.pdf"; de cover toont masthead "De Weekkrant" en het ISO-weeknummer ("Week 38") als editielabel, de PDF heeft paginanummers in de voet (`render_pdf(footer_label=...)`). Een magazine heet "Magazine — <nieuwsbrief>"; de cover krijgt masthead "Magazine" met de nieuwsbriefnaam als ondertitel. Een handmatige covertitel (`title`-input) overschrijft dit.
- **fetcher.py:** `fetch_newsletters()` accepteert `since_date`/`until_date` (i.p.v. `hours_back`) en `newsletter_label`. **Het filter kijkt uitsluitend naar de Gmail-labelnaam** en slaat niet-matchende folders in hun geheel over (scheelt ook het ophalen van al die mails); een dieper genest sublabel als "Oliver Burkeman/Archief" telt wél mee. Elke nieuwsbrief-dict krijgt een `label`-key (UTF-7-gedecodeerd, zonder "Nieuwsbrieven/"-prefix; zie `_imap_utf7_decode()` voor labels met bv. een ö). **Dedup:** Message-ID's worden pas bij *acceptatie* als gezien gemarkeerd — dezelfde mail hangt vaak onder hoofdlabel én sublabel. IMAP `BEFORE` is exclusief, dus `until_date` = gekozen einddatum + 1 dag.
- **Waarom niet op afzender/onderwerp matchen (bug gevonden 29-07-2026):** het filter matchte eerder op afzender **óf** onderwerp **óf** label als case-insensitive substring. Een magazine "Oliver Burkeman" over 1 mei – 29 juli leverde daardoor 7 artikelen op waarvan er maar 3 van Burkeman waren: de andere 4 waren **Readwise-dagmails die zijn naam in het onderwerp noemden** ("Dagelijkse Readwise: Oliver Burkeman en Ines Minten"). Het Gmail-label is de enige bron die zegt *van wie* een mail is — afzendernaam en onderwerp zeggen alleen waar hij *over* gaat. Niet terugdraaien naar substring-matching.
- **main.py:** in magazine-modus vervalt `MAX_PER_SENDER` (het hele punt is om alles van de gekozen periode/afzender te bundelen) en wordt stap 1b (handmatige "Dagkrant/Lezen"-artikelen) overgeslagen.
- **Cover & mail:** `render_cover_page()` en `send_email_with_pdf()` accepteren optionele overrides (`masthead_title`, `masthead_subtitle`, `edition_label`, `subject`, `body`, `filename`) zodat een magazine een eigen titel/onderwerp/bestandsnaam krijgt i.p.v. "De Weekkrant, Week N".
- **Dagmarkering-cache blijft ongemoeid:** een magazine-run schrijft de `dagkrant-sent-<datum>`-markering **niet** (anders zou een geslaagd magazine de dagelijkse krant van diezelfde dag blokkeren) en negeert 'm bij het bepalen of de run mag starten (anders zou een magazine niet meer werken op een dag dat de dagkrant al verstuurd is). Zie de `if:`-condities in `dagkrant.yml` (`... || github.event.inputs.mode == 'magazine'` resp. `... && github.event.inputs.mode != 'magazine'`).

---

## Known Behaviour & Solved Issues

**Dashboard-saves vermangelden UTF-8 → workflow "kwijt" bij GitHub (solved, juli 2026):** `getFile()` in `dashboard.html` decodeerde base64 met kaal `atob()` (= Latin-1), terwijl `putFile()` als UTF-8 codeert. Elke opslag via het dashboard dubbel-codeerde daardoor alle niet-ASCII-tekens. In `dagkrant.yml` werden em-dashes/lijntekens in de commentaren zo C1-controltekens (U+0080/U+0094) — verboden in YAML — waarna GitHub het bestand niet meer kon parsen en **stilletjes álle triggers deregistreerde** (workflow-`name` valt dan terug op het bestandspad; handmatige dispatch geeft een misleidende 422 "Workflow does not have workflow_dispatch trigger", en ook de schedule-cron vuurt niet meer). Fix: `getFile()` decodeert nu via `TextDecoder('utf-8')`. Herken het patroon: verschijnt de workflow in de Actions-API onder z'n pad i.p.v. z'n naam, dan is de YAML onparseerbaar.

**Substack-style newsletters (Cal Newport, Lenny's Newsletter)** have two previously solved problems worth remembering:

1. **Empty content (solved):** `display:none` preview text and `&nbsp;` spacers inflated the character count past the 300-char threshold. Fixed via `_get_truly_visible_text()` which strips these before counting.
2. **English content not translated (solved):** Substack HTML is one giant nested `<table>`. The old `_split_html()` produced a single chunk larger than GPT-4o-mini's output limit → silent fallback to English. Fixed by making `_split_html()` recursive (descends into oversized elements to find split points). `max_tokens=16000` added to prevent output truncation.
3. **Mixed English/Dutch in one edition — "eerst Engels, daarna Nederlands" (solved):** met meerdere chunks per nieuwsbrief kon één chunk stil onvertaald (Engels) terugkomen — door een API-fout, een `None`/lege respons (`.strip()` op `None` → `AttributeError`), of doordat het model de opdracht negeerde — terwijl de andere chunks wél Nederlands waren. De oude `_translate_chunk()` ving elke fout af met `return html_chunk` (origineel) en verifieerde nooit of er echt vertaald was, dus glipte gedeeltelijk-Engels ongemerkt door (VANGNET B in `main.py` grijpt alléén bij een *lege* vertaling in, niet bij een *Engelse*). Opgelost door `_translate_chunk()` robuust te maken: **retries** (`max_attempts=3`), **`None`/lege respons afvangen**, **truncatie loggen** (`finish_reason=="length"`), en na afloop **verifiëren met `detect_language()`** dat het resultaat Nederlands is — anders opnieuw proberen. De taalverificatie wordt overgeslagen bij chunks met te weinig gewone woorden (`_has_translatable_text()`, drempel 12 woorden) om vals alarm op URL/code-fragmenten te voorkomen. `max_chunk_size` verlaagd van 12000 → 8000 tekens voor meer output-marge.

**Weekkrant-verbeteringen (27 september 2026):**
- **Eigen edities genegeerd:** mails "Dagkrant/Weekkrant/Magazine — …" van `GMAIL_USER` (komen via een Gmail-filter onder "Extra artikelen") worden direct na het ophalen weggefilterd (`_is_own_edition()` in `main.py`).
- **Teasers → volledig artikel:** `expand_teaser()` in `web_article.py`. Korte mail (< 3000 tekens) mét "Lees verder"-link → volledige post ophalen via de **WordPress public REST-API** (`public-api.wordpress.com/rest/v1.1/sites/<host>/posts/slug:<slug>`); Playwright gaf op pedrodebruyckere.blog een botcontrole ("Checking your browser"). Alleen vervangen als het resultaat ≥ 1,2× langer is. Bronregel bovenaan (onderaan belandde hij soms alleen op een pagina).
- **Readwise-rubriek:** `readwise_digest.py` bundelt alle Readwise-mails (afzender `readwise.io`) tot één artikel "Readwise — citaten van de week": citaten uit `table[id^=highlight]`, ontdubbeld, per boek gegroepeerd, zonder knoppen/Location/welkomstblokken. Geen `MAX_PER_SENDER` voor Readwise. `prebuilt=True` → slaat `clean_html()` over. Niet in magazine-modus.
- **Navertalen:** na de blokvertaling zoekt `_translate_residual_english()` losse, duidelijk Engelse alinea's in een Nederlands blok en vertaalt die gebundeld (JSON in/uit).
- **Opmaak:** artikelen < 2000 tekens lopen door onder het vorige (`.flow`); tweede renderronde `find_sparse_breaks()` laat een artikel doorlopen op een pagina die bijna leeg bleef (`.fill`); bijna lege laatste pagina → herrender met `scale` 0,96/0,92.
- **Cleaner:** Readwise-knoppenrij verwijderd op class `highlight-action-row` (een tekstpatroon raakte het hele citaatblok); `_remove_trailing_footer_text()` knipt een mailvoet die als losse tekst in één groot element hangt (WilfredRubens.com: hele artikel in één `<p>`).

**Na de eerste volledige weekkrant (2 oktober 2026):**
- **Afbeeldingen verdwenen (bug):** `_remove_tracking_pixels()` matchte `width:100%` als 1px-pixel (de "1" van 100) — 24 van de 25 AI Report-afbeeldingen en alle Google Workspace-afbeeldingen werden weggegooid; alleen het bijschrift "Bron afbeelding: …" bleef staan. Regex nu verankerd op een echte waarde `0`/`1(px)` gevolgd door `;` of einde.
- **Leesvolgorde:** `_reading_order()` in `main.py` zet artikelen per bron bij elkaar, binnen een bron **oudste eerst**; bronnen op volgorde van hun nieuwste stuk, rubrieken (Readwise) achteraan. Nieuwste-eerst over de hele krant zette AI Report's donderdagnummer 30 pagina's vóór de dinsdag-voorbeschouwing, en deel 2 van een serie vóór deel 1.
- **Inhoudsopgave met paginanummers:** `render_edition()` rendert in rondes tot de opmaak stabiel is (doorloop op lege pagina's + startpagina per artikel via `article_start_pages()` op de "NR. k"-markering), max. 4 rondes.
- **Bronnamen:** `_display_sender()` + `_SENDER_NAMES` ("X, Y of Einstein?" → Pedro De Bruyckere, "WilfredRubens.com over leren en ICT" → Wilfred Rubens). Cover telt "N artikelen uit M bronnen"; datum zonder voorloopnul.
- **Update-nieuwsbrieven samenvatten:** afzenders in `_DIGEST_SENDERS` (Google Workspace) gaan door `summarize_digest()` i.p.v. integraal vertaald te worden (was 7 pagina's licentielijsten en helplinks). Label "samengevat". Mislukt het, dan volgt de normale vertaling.
- **Vertaling:** model `gpt-4.1` (env `TRANSLATION_MODEL`; valt bij "model bestaat niet" terug op `gpt-4o-mini`) — 4o-mini gaf zichtbare fouten. `translate_html()` geeft nu het **vertaalde aandeel** (0..1) terug; het label "vertaald" pas vanaf 20%. "of", "was" en "we" zijn geen Engelse markers meer (ook gewoon Nederlands): daardoor werd een Nederlandse sponsorregel van AI Report als Engels "vertaald".
- **Readwise-rubriek:** vaste kop "Readwise — citaten van de week" (`fixed_toc`), alleen de citaten worden vertaald (`translate_quotes()` met `translate_selector`), boektitels blijven origineel; citaten die alleen "(Location 1,651)" zijn vallen weg.
- **Extra boilerplate weg:** AI Report "Online lezen"/sponsorblok/"Zit je ergens mee", Cal Newport "To read or comment…"/"P.S. If someone forwarded…", Google "Previous Posts:" (`_remove_killed_sections()`) en "We've recently changed how we send these emails", Wilfred Rubens "Mijn bronnen over (generatieve) AI". Bronregel bij opgehaalde blogposts toont alleen het domein.

**Substack-cache via de pc (14 oktober 2026):** Substack weigert de GitHub Actions-servers — op 9 okt gaf **elke** feed HTTP 403 (vanaf de pc werken ze wel; een andere User-Agent helpt niet). Daarom: `fetch_substack_cache.ps1` haalt alle feeds uit `substack_feeds.json` op, houdt posts van de laatste 10 dagen over en zet de ruwe XML als `substack_cache.json` (`{fetched_at, feeds: {url: xml}}`, ±0,7 MB) op de **orphan-branch `substack-cache`** via de Contents-API (GCM-token). Draait via Taakplanner-taak **`Weekkrant-Substack`** (dagelijks 10:00 en 16:00, StartWhenAvailable) en nog eens vlak vóór de vrijdag-dispatch in `run_dagkrant.ps1`. De workflow-stap "Haal Substack-cache op" downloadt het bestand; `substack_feed.py` leest het via `SUBSTACK_CACHE_FILE` en valt per feed terug op live ophalen. Cache ≥ 3 dagen oud → waarschuwing in de log. Een gemiste dag is niet erg: wat na de laatste cache verscheen komt de week erna mee (venster 8 dagen + URL-administratie). Log lokaal: `logs/substack-<datum>.log`.

**Na weekkrant 42 (16 oktober 2026) — OpenAI-tegoed op tijdens de run:**
- **Titel-fallback:** zonder AI-titel `_fallback_title()` (gaststaart " | Naam (Rol)" weg, afkappen op woordgrens met "…") i.p.v. `subject[:50]`; de artikelkop krijgt het volledige onderwerp. Onvertaalde stukken krijgen het label "Engels" in de inhoudsopgave (`_is_english()`).
- **Inhoudsopgave compact vanaf 25 artikelen** (was 37): één regel lekte naar een verder lege pagina 2.
- **Substack-webchroom** (opgehaalde posts): `[aria-label]`-regio's Sidebar content / Recent episodes / Post preview / Paywall / Listen on weg — de zijbalk gaf 7 pagina's met elk één podcastplaatje. Paywall-zinnen ("This post is for paid subscribers") in `_PAID_PROMO_RE`.
- **Linklijsten in podcastposts** (`_remove_link_sections()`): kop als "Where to find…", "Referenced:", "Tools referenced:", "Recommended book:" plus de volgende linkblokken; tijdstempellijsten (≥ 3 regels "(19:07) …"); lege platformlabels ("Spotify:" zonder link, de embed is al weg).
- **Losse kop aan het eind** (`_remove_trailing_headings()`): kop of "…:"-regel zonder tekst erna, bv. na een weggehaalde paywall.
- **Zelfde aflevering dubbel** (`_drop_same_episode()` in `main.py`): twee stukken van dezelfde afzender die ≥ 3 kernwoorden en ≥ 60% van de kortste titel delen → het langste blijft (Lenny-podcastpost + How I AI over dezelfde aflevering).
- **Reeksmails niet meer als duplicaat** (`_is_series_sibling()` in `fetcher.py`): de onderwerp-dedup (> 90% gelijk → nieuwste wint) voegde "Google Workspace updates from October 8/9/12/13" samen tot alleen de nieuwste. Verschillen twee onderwerpen alléén in getallen of maandnamen (EN/NL), dan zijn het verschillende nummers en blijven ze allebei. Een opnieuw verstuurde mail (zelfde onderwerp) wordt nog wel ontdubbeld; dezelfde mail onder hoofd- én sublabel valt al eerder af op Message-ID.
- **Digest-afzenders gebundeld** (`_bundle_digests()` in `main.py`): mails van een `_DIGEST_SENDERS`-afzender worden eerst elk apart samengevat (`summarize_digest`, zodat de invoerlimiet van 40.000 tekens per mail geldt), daarna samengevoegd tot één stuk "Google Workspace — updates van de week" met een `<h2>Updates van 8 oktober</h2>` per mail, oudste eerst, vaste TOC-regel (`fixed_toc`). Digest-afzenders vallen net als Readwise buiten `MAX_PER_SENDER`.

**Substack via RSS (2 oktober 2026):** Substack stopte rond **8–9 augustus 2026** ongemerkt met mailen van vrijwel alle publicaties (niet in spam/prullenbak; alleen recent toegevoegde abonnementen mailden nog). Vermoedelijke oorzaak: Substack stopt met mailen naar lezers die nooit openen — Dennis leest alles via de krant, dus alle mails stonden op ongelezen. Daarom haalt **stap 1c** in `main.py` de posts nu rechtstreeks uit de feeds (`substack_feed.py`, `feedparser`):
- **Lijst:** `substack_feeds.json` (repo-root) — `name` (= Gmail-labelnaam, wordt de afzender in de krant) + `feed` (`https://<naam>.substack.com/feed`, redirect naar eigen domein werkt). Optioneel `"enabled": false`. Toevoegen = één regel erbij.
- **Venster & administratie:** zelfde 8 dagen als de mail; de post-URL (zonder query) is de sleutel in de verzonden-administratie, net als bij webartikelen.
- **Mail wint van RSS:** komt dezelfde post (titel > 90% gelijk) óók als mail binnen, dan valt de RSS-versie weg — de mail bevat bij een betaald abonnement het hele stuk, de feed alleen een voorvertoning.
- **Niet in magazine-modus** (magazine filtert op Gmail-label).
- **Omvang — bewuste keuze van Dennis (3 okt 2026): alles opnemen.** De RSS-posts maken de krant ±90 pagina's dikker (proef: 167 p.; echte editie ±150). Opties als "max 1–2 per Substack" of "lange posts samenvatten" zijn voorgelegd en afgewezen — niet zelf invoeren. Alleen de bestaande `MAX_PER_SENDER` (5) geldt. Ook Roland Grootenboer blijft erin, ondanks zijn mail-afmelding van 2 okt.
- **Substack-extra's weg** (`_remove_substack_extras()` in `cleaner.py`): knoppen op class (`.button-wrapper`, `.subscription-widget*`, `.cta-caption`, `button`) — werkt in elke taal ("Abonneer nu", "Krijg 25% korting"); inhaaldienst-linklijsten ("Catch-up service:", Ian Leslie) — **Dennis wil die niet zien**; wervingsalinea's voor betaalde abonnementen (`_PAID_PROMO_RE`); Lenny's podcastcredits (penname.co).
- **Compacte inhoudsopgave** vanaf 37 artikelen (`.toc-list.compact` in `cover.html`): 50 artikelen passen zo op twee pagina's i.p.v. drie regels op een verder lege derde pagina.
- **Renderrondes:** bij zo'n dikke krant convergeerde de doorloop-op-lege-pagina's niet (elke doorloop maakt elders een nieuwe lege pagina). Doorloop wordt daarom alleen in de eerste `_FILL_ROUNDS` (2) rondes bepaald, daarna trekken alleen de paginanummers bij (`_MAX_RENDERS` = 5).
- Alexander Klöpping heeft geen werkende feed meer (de URL geeft een HTML-pagina) en staat niet in de lijst. AI Report (beehiiv) en Intentioneel Leven zijn van Substack af en komen gewoon per mail.

**Vertalen via Gemini (22 oktober 2026):** het prepaid OpenAI-krediet raakte op (`429 insufficient_quota`); week 43 ging met 13 onvertaalde Engelse artikelen de deur uit. Staat de GitHub-secret **`GEMINI_API_KEY`** (Google AI Studio, gratis laag), dan doet `translator.py` alle AI-aanroepen (vertalen, samenvatten, TOC) via Gemini's OpenAI-compatibele endpoint (`PROVIDER == "gemini"`); zonder die secret: OpenAI zoals voorheen, en `OPENAI_API_KEY` is dan niet meer verplicht. Modellen: `gemini-flash-latest` (vertalen) en `gemini-flash-lite-latest` (TOC, aparte quota), overschrijfbaar via env `TRANSLATION_MODEL`/`TOC_MODEL`; bij "is not found" terugval op `gemini-3.8-flash`. Alle aanroepen lopen via `_create()`: minimaal 0,5 s tussen aanroepen (env `GEMINI_MIN_INTERVAL`; 6,5 s bleek te traag), `reasoning_effort="low"` (wordt weggelaten als het model het weigert), een tijdelijke 429 wordt tot 5× 20 s uitgezeten. Dagquota op (`PerDay` in de fout) of ongeldige key telt als permanent → dezelfde `OpenAIUnavailableError`-route: krant gaat deels Engels de deur uit met waarschuwing op de cover. Vertaalblokken zijn bij Gemini 20.000 i.p.v. 6.000 tekens (minder aanroepen). De gratis limieten staan niet publiek, alleen per project in AI Studio; RPD reset om middernacht Pacific-tijd.

**Vertalen via Claude Haiku (22 oktober 2026, later die dag):** Gemini's gratis laag bleek **20 aanvragen per dag per model** toe te staan (`GenerateRequestsPerDayPerProjectPerModel-FreeTier`, quotaValue 20) — de herdruk van week 43 strandde halverwege; een weekkrant heeft er 60–100 nodig. Nu de voorkeur: staat secret **`ANTHROPIC_API_KEY`**, dan is `PROVIDER == "anthropic"` (wint van Gemini en OpenAI). Model `claude-haiku-5-5` voor vertalen én TOC (env `TRANSLATION_MODEL`/`TOC_MODEL`), terugval `claude-haiku-4-5` bij not_found. `_create_claude()` zet de chat-completion-vormige aanroep om naar de Messages API (officiële `anthropic`-SDK, gepind in requirements.txt) en geeft `choices[0].message.content`/`finish_reason` terug, zodat de rest van translator.py ongewijzigd blijft. Denken uit (`thinking: disabled`), geen `temperature` (Haiku 5.5 weigert afwijkende sampling met 400), JSON voor navertalen via structured outputs (`output_config.format`), `stop_reason == "refusal"` → lege inhoud (origineel blijft). Tegoed op ("credit balance is too low" / 402) en 401/403 = permanent → zelfde waarschuwingsroute. Prepaid: zet in de Anthropic Console automatisch bijvullen aan. **Vertaaltest:** workflow `vertaaltest.yml` (handmatig starten) doet één proefvertaling + TOC met de echte key, zonder Gmail/PDF/mail — draai die na elke wissel van dienst of key.

**Inhoudsopgave altijd op één pagina (22 oktober 2026):** week 43 (31 artikelen) lekte met twee items over naar een verder lege pagina 2 — de vaste `compact`-drempel (>24) was niet genoeg. Nu meet `render_pdf()` de voorpagina in de browser vóór het printen (viewport 680 px = printbreedte, `emulate_media(print)`, grens 985 px ≈ 264 mm) met `_FIT_COVER_JS` en schakelt stapsgewijs: `compact` → `fit-2` (beschrijving op één regel, met zoom tot 0,85) → `fit-3` (geen beschrijvingen) → `fit-4` (drie kolommen) → als laatste zoom tot 0,6. De log meldt de gekozen stap. Getest lokaal: 8 artikelen ongemoeid, 29 → stap 2 zoom 0,9, 45 → stap 4 zoom 0,95; in alle gevallen begint artikel 1 op pagina 2.

**Indeling op onderwerp + analyse week 43 (22 oktober 2026):** op verzoek van Dennis staat de krant per rubriek. `classify_topics()` (translator.py) deelt na de TOC-stap alle artikelen in één aanroep in bij `RUBRIEKEN` (AI & technologie · Onderwijs & leren · Werk & ondernemen · Samenleving & politiek · Mens & cultuur; JSON-schema met enum), main.py sorteert stabiel op rubriek (binnen een rubriek blijft `_reading_order()`), Readwise krijgt "Citaten van de week" en blijft achteraan. Inhoudsopgave toont rubriekkoppen (`.toc-rubriek`), artikelkop toont "Nr. N · rubriek". Mislukt het indelen → gewone volgorde. Niet in magazine-modus. Verder uit de analyse van week 43 (96 p., 31 artikelen): (1) minimale artikellengte na opschonen 700 tekens (`_MIN_ARTICLE_CHARS`, niet voor vaste rubrieken) — betaalmuur-teasers als Lenny's "Community Wisdom" en Molly G kostten een pagina voor drie zinnen; (2) kopjes in artikelen krijgen `break-after: avoid` ("Leestip" stond los onderaan p. 3). Nog open (bewust niet automatisch): promotiemails ("Agent Week: uitnodiging" van AI Report), inhoudelijke dubbeling binnen één bron (Brooke Lacey in twee Lenny-stukken), zeer lange verzamelnummers (AI Report 14 p.), sponsorlogo's in Lenny's How I AI.

**Herdruk (22 oktober 2026):** `workflow_dispatch` met `mode=herdruk` en `reprint_date=<verzenddatum, YYYY-MM-DD>` stelt een eerder verstuurde weekkrant opnieuw samen — bedoeld voor edities waarin de vertaling uitviel (eerste gebruik: week 42 en 43). De verzonden-administratie bewaart per message-id/URL de verzendtijd; de herdruk haalt mails op over [datum − 10 dagen, datum] en houdt precies de items over waarvan de verzenddatum gelijk is aan `reprint_date`. Geen inhoud-duplicaatcheck, geen dagmarkering, de administratie wordt niet bijgewerkt. Werkt zolang de administratie de editie nog kent (bewaartermijn 14 dagen, Actions-cache 7 dagen ongebruikt). RSS-posts komen alleen terug als ze nog in de Substack-cache (10 dagen) staan. Cover: "Week N · herdruk"; mail: "Weekkrant — week N (herdruk, <datum>)".

**Weekkrant-verbeteringen (6 november 2026, n.a.v. week 45 — 158 p., 39 artikelen):**
- **Reclame eruit, in twee stappen.** (1) `_is_promotion()` in `main.py` herkent kortingsmails aan het onderwerp (`_PROMO_SUBJECT_RE`: "31% discount", "full price", "this offer", "black friday" …) en haalt ze **vóór** `MAX_PER_SENDER` weg, zodat ze geen plekken van echte stukken innemen; ze tellen wel als gedekt. Bewust smal gehouden — geen losse woorden als "korting" of "laatste kans" (artikeltitels). Week 45: 7 van de 8 Claude Cowork-kortingsmails. (2) `classify_topics()` geeft per artikel ook `reclame: bool` (kortingsactie, pauze-/evenement-/webinar-aankondiging, ledenupdate, vacature). Zo'n stuk valt alleen weg als het ≤ `_PROMO_MAX_CHARS` (4000) zichtbare tekens heeft — langer is vrijwel altijd inhoud. Beide stappen loggen wat ze weglaten.
- **Hetzelfde stuk in twee talen** (`_drop_same_text()` in `main.py`): Frans Timmermans publiceert elke post in het Nederlands én het Engels; NL kwam via RSS, EN per mail en werd vertaald → twee keer in de krant. Titelcheck en shingle-dedup zien dat niet (andere taal/woordvolgorde). Nu: woordoverlap (Jaccard op woorden ≥ 5 letters) ≥ 0,35 binnen één bron → het niet-vertaalde stuk blijft. Gemeten: dubbel 0,48; andere stukken van één bron ≤ 0,18.
- **Rubriekindeling robuust:** het model gaf in week 45 een lijst van de verkeerde lengte en de hele indeling verviel (koppeling ging op volgorde). Nu draagt elk antwoord een artikelnummer (`{"nr", "rubriek", "reclame"}`); ontbreekt ≤ 25%, dan gaan die naar de laatste rubriek, anders gewone volgorde. Het ruwe antwoord wordt bij een fout gelogd. Tegelijk gerepareerd: de Workspace-bundel (`fixed_toc`, maar niet `prebuilt`) zou als "Citaten van de week" zijn ingedeeld; alleen `prebuilt` (Readwise) staat nu vast achteraan.
- **Eén afzendernaam per bron:** `_unify_sender_names()` geeft alle stukken met hetzelfde Gmail-label (niet "Nieuwsbrieven"/"Extra artikelen") de naam uit de mail — Lenny's mails ("Lenny's Newsletter") en RSS-posts ("Lenny") stonden als twee bronnen 75 pagina's uit elkaar. `fetcher.py` doorzoekt de hoofdfolder "Nieuwsbrieven" daarom als **laatste**, zodat een mail z'n sublabel krijgt. `_display_sender()` haalt "… from <publicatie>" weg ("Molly G. from Lessons" → "Molly G.").

**Weekkrant-verbeteringen (27 november 2026, n.a.v. week 48 — 134 p., 33 artikelen):**
- **Lege pagina met alleen "NR. 16" (oorzaak gevonden):** de schaaltruc voor een bijna lege laatste pagina (`scale` 0,96/0,92) liet Chromium een nieuwsbrief die volledig uit geneste één-kolomstabellen bestaat (Pedro, WordPress-mail) in z'n geheel naar de volgende pagina schuiven; de kop bleef alleen achter. Reproduceerbaar: bij schaal 1 en 0,96 ging het goed, bij 0,94/0,92 niet. Fix: `_flatten_layout_tables()` in `renderer.py` (aangeroepen vanuit `_inline_content()`) zet tabellen waarvan elke rij hooguit één cel heeft om in `div`s (`bgcolor`/`align` → inline style). Meerkoloms tabellen blijven tabel. Proef met 7 tabelrijke mails: 37 → 36 pagina's, opmaak gelijk.
- **Kop nooit los onderaan een pagina:** de artikelkop zit in `.header-keep` (onsplitsbaar, `padding-bottom: 110px` + `margin-bottom: -90px`): onzichtbaar ±4 regels gereserveerd, zichtbare afstand blijft 20px. Past dat niet, dan gaat de kop mee naar de volgende pagina.
- **Niet-geladen afbeeldingen** (leeg kader) worden vóór het printen verwijderd (`_REMOVE_BROKEN_IMAGES_JS`: `complete && naturalWidth === 0`; lazy afbeeldingen blijven).
- **Substack-restanten op class** (`_SUBSTACK_EXTRA_SELECTOR`): `.post-cta`/`.cta-box` ("You're currently a free subscriber… upgrade", "X is free today… pledging a future subscription" + knop), `.paywall`/`.subscription-benefits` (vinkjeslijst "Subscriber-only posts and full archive", Lenny's "Product Pass"), Instagram-embedbalk (`.instagram-likes` e.d.: "651 likes / View on Instagram"; de foto blijft), Lettership-likeknop (`a[href*='/liked/']`) + kill-list "Vond je dit een goed artikel? Laat het … weten:". Dezelfde zinnen ook als tekstpatroon in `_PAID_PROMO_RE`.
- **Voorproefje:** `is_paywalled()` (cleaner) kijkt in de **ruwe** mail naar `.paywall` — een Substack-mail van een betaalde post houdt midden in het verhaal op (Music Speaks, Lenny, Ian Leslie). `nl["is_preview"]` → label "voorproefje" in de inhoudsopgave en een noot onder het stuk ("Hier stopt de gratis voorvertoning…").
- **Sponsorkader AI Report:** `_remove_promo_boxes()` — beehiiv-vak met eigen achtergrondkleur (`td[bgcolor]`), knoprij (`tr.btn_row`) én afbeelding, ≤ 600 tekens. Soms met kop "Sponsor", soms zonder; `_AD_PATTERN` kent nu ook kaal "Sponsor".
- **Tijdstempels uit de feed:** daar is de tijd een link, `(<a>02:06</a>) …` → `get_text(" ")` = "( 02:06 ) …"; `_TIMESTAMP_LINE_RE` staat nu spaties binnen de haakjes toe.
- **Linklijsten met omschrijving:** `_is_link_line()` accepteert nu ook regels "lange omschrijving: https://…" (ook meerdere via `<br>` in één `<p>`, "↳ …"). Lenny's "Referenced:" en How I AI's "Blog and detailed workflow walkthroughs" bleven eerder staan omdat de omschrijving > 50 tekens was.
- **Testen tegen echte mails:** IMAP bleek vanaf de pc te werken (27-11-2026). `fetch_newsletters(..., hours_back=192)` → HTML in een scratchmap, dan `clean_html()` oud vs. nieuw vergelijken (oude versie via `git show HEAD:src/cleaner.py`).

**Weekkrant-verbeteringen (14 oktober 2026, n.a.v. week 41):**
- **Kill-list matcht op tekst mét spaties:** `_remove_killlisted_elements()` gebruikt `get_text(" ", strip=True)`. Met kaal `strip=True` werd `<a>Op de blog</a> of <a>reader</a> lezen` → "Op de blogofreaderlezen", waardoor `\s+`-patronen nooit matchten. Nieuwe patronen: Pfauth like-knop/slotoproep, AI Report "Kopieer de prompt en pas het aan" (verankerd met `^…$` — de woorden komen ook in lopende tekst voor), Wilfred Rubens' voetregel "Deze pagina bevat al mijn bijdragen…".
- **Geen gekleurde wrappers in print:** `_neutralize_wrapper_backgrounds()` in `renderer.py` haalt lichte achtergrondkleuren weg van elementen met > 1200 tekens (plus kleinere blokken in exact dezelfde kleur). AI Report zette ~40 pagina's op roze. Kaders (prompts/citaten) en donkere wrappers (lichte tekst!) blijven.
- **Eén lettertype:** alle artikelinhoud in Georgia (behalve `pre`/`code`), tegen schreefloze inline-fonts (Billy Oppenheimer).
- **TOC bij verzamel-edities (14 okt):** `generate_toc_entry()` krijgt bij ≥ 3 tussenkoppen (h1–h3) die mee, zodat de beschrijving niet alleen het eerste item noemt; prompt verbiedt verzonnen jaartallen.

**Na weekkrant 50 (11 december 2026):**
- **Chatbericht van de vertaler in de krant:** een chunk zonder zichtbare tekst (zero-width-tekens, lege tabelrij) ging naar het model, dat antwoordde "Ik zie alleen zero-width tekens… Heb je de brontekst vergeten?" — en dat kwam als artikeltekst in de PDF. Nu: `_translate_chunk()` stuurt chunks zonder zichtbare tekst (`_visible_text()`) niet meer naar de API, en een antwoord dat op `_CHATTER_RE` matcht (en niet al in de bron stond) wordt verworpen → origineel blijft. Systeemprompt zegt ook: nooit tot de gebruiker richten.
- **Zelfde aflevering dubbel (Lenny + How I AI):** de titels deelden maar 2 kernwoorden. `_drop_same_episode()` accepteert nu ook ≥ 2 gedeelde kernwoorden als de gasten uit de titelstaart van het ene stuk (" | Bill Dettering and Mike Murphy (Hoopsalytics)", `_guest_names()`) allemaal in het andere stuk voorkomen.
- **Engelse titel in de inhoudsopgave:** het TOC-antwoord werd soms niet herkend (markdown als `**TITEL:**`) en dan kwam het ruwe onderwerp terug. Parser tolereert nu markdown/nummering; is het antwoord niet te lezen (`generate_toc_entry()` geeft `parsed: False`), dan één nieuwe poging en anders `_fallback_title()` (gaststaart weg). Niet op `short_title == subject` testen: een geldige Nederlandse titel kan gelijk zijn aan het onderwerp. De echte oorzaak bij Jack Gaul: de snippet bestond alleen uit onzichtbare preheader-opvultekens (U+200C/U+034F), zodat het model weigerde. `_toc_snippet()` haalt die en `display:none`-elementen eruit.
- **Promo weg:** New Yorker-feed ("To support journalism like this, consider subscribing", "special discount", "preferred source in Google", "Continue reading for free", linklijst "New Yorker Favorites"), sponsorregel "Deze aflevering wordt mede mogelijk gemaakt door…", Lenny's "Follow in your favorite podcast app", "Want more from X? Subscribe…", POM's Telegram-oproep.
- **Teaser-label:** `is_paywalled()` geeft ook `True` bij "Continue reading for free" — de New Yorker-feed bevat altijd alleen het begin; zo'n stuk krijgt nu het label "voorproefje".

---

## Key Design Decisions

**Run context is `src/`, not root:** All modules use bare imports (`from fetcher import ...`). Running `python src/main.py` from the repo root fails with `ModuleNotFoundError`. GitHub Actions handles this via `cd src && python main.py`.

**Cleaning before translation:** HTML is always cleaned before sending to OpenAI. This reduces token cost and prevents the translator from adding code-fence artefacts around already-processed content.

**Two-pass visible-text check:** `_get_truly_visible_text()` strips `<style>`, `display:none` elements, and `&nbsp;` spacers before counting characters. The first pass (300 chars) runs after cleaning; the second pass (100 chars) runs after deduplicate_title + translation as a final safety net.

**Language detection bias:** The heuristic requires Dutch to score ≥ 1.3× English markers before classifying as Dutch. When in doubt, it translates — false positives (unnecessary translation) are preferred over leaving English in the output.

**Per-article resilience:** Every article is wrapped in `try/except`. A crash in one article logs the error and continues — the PDF is never blocked by a single bad email.

**Content-loss vangnetten (toon liever imperfect dan niets):** twee fallbacks in `main.py` voorkomen dat goede nieuwsbrieven verdwijnen. **(A)** Brengt `clean_html()` de zichtbare tekst onder de 300-drempel terwijl het origineel ≥300 had, dan valt de pijplijn terug op `minimal_clean()` i.p.v. het artikel te droppen. **(B)** Levert de vertaling (bijna) lege inhoud terwijl het Engelse origineel inhoud had, dan blijft het Engelse origineel staan (`was_translated` weer op `False`). Beide zijn geobserveerd in productie (Wilfred Rubens resp. The New Yorker, 18 juni 2026): zonder de vangnetten werden die artikelen volledig overgeslagen.

**TOC uses content snippet:** `generate_toc_entry()` receives the first 400 chars of visible article text, enabling factual descriptions instead of subject-line guesses. The prompt explicitly forbids clickbait phrases like "Ontdek..." or "Verken...".

**PDF rendering via Playwright:** WeasyPrint was considered but Playwright (Chromium headless) gives better CSS support. HTML is written to a temp file and loaded via `file:///`. Timeout is 60s with a 2-second buffer after `networkidle`. After rendering, pypdf validates the page count.

**Edition numbering:** `(today - 2025-01-01).days + 1` — purely date-based, no state file needed.

**Footer removal is position-aware:** `_remove_footers()` only scans the bottom 40% of elements (min. 30). This prevents footer patterns in article body text from triggering removal. The parent-climb limit (`_find_smallest_killable_parent`) only climbs if the parent adds ≤ 60 chars.

**Kill-list respects mixed containers:** `_remove_killlisted_elements()` checks whether a container also has valuable non-kill content (> 80 chars). If so, only the kill-matching children are removed, preserving article text.

**HTML splitting for translation is recursive:** `_split_html()` descends into child elements when a top-level element exceeds `max_chunk_size` (12K chars). This is essential for Substack/Lenny's-style emails where the entire newsletter is wrapped in one giant nested `<table>`. Without recursion, the whole email becomes a single oversized chunk that exceeds GPT-4o-mini's output limit and silently falls back to the original English.

**AI artifacts are stripped twice:** Once inside `clean_html()` before translation, and once after `translate_html()` via `strip_ai_artifacts()`. The translator (GPT-4o-mini) can introduce new code fences that the initial cleaning pass cannot anticipate.

**Print link colour:** `a { color: #333 !important }` in `compose_full_html()` overrides browser-blue links for print readability.

**Cover TOC uses CSS columns:** `column-count: 2` on `.toc-list` in `cover.html`. Requires `break-inside: avoid` on `.toc-item` — without it Chromium splits individual TOC entries across columns.
