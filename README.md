# Multi-Agenten-Labor

Eigenständiges, lokal isoliertes Multi-Agenten-Labor mit Python-Backend (FastAPI), SQLite-Persistenz, responsiver Offline-Weboberfläche und Docker Compose.

Inspiriert von OpenAIs Bericht über emergentes Agentenverhalten (EIM-1): Gleichberechtigte Agenten ohne vorgegebene Rollen teilen ein Nachrichtenbrett, senden sich Direktnachrichten, pflegen jeweils ihr eigenes persistentes Arbeitsgedächtnis und reagieren auf Impulse von dir (`Mensch`).

## Architektur

- **`app/main.py`**: FastAPI-Server, REST-API, SSE-Live-Stream (`/api/experiments/{id}/events`), JSON-/Markdown-Export.
- **`app/orchestrator.py`**:
  - Neutraler Agenten-Systemprompt (keine vordefinierten kreativen/sozialen Rollen, strikt Text-only).
  - `BudgetGuard`: prüft vor **und** nach jedem Modellaufruf Laufzeit, Aufrufgrenze, Stopp-Signal, Kostenschwelle und Vorhandensein von `usage.cost`.
  - Klare Schnittstelle `ExecutionStrategy` (`SequentialStrategy` aktiv in v1; `ParallelRoundStrategy` als vorbereiteter Stub für spätere parallele Rundenverarbeitung).
- **`app/providers/`**:
  - `DemoProvider`: 100 % offline, kostenlos, geskriptet (inkl. ausführlichem Demo-Durchlauf für „Lichtbrechung & Fermatsches Prinzip“ sowie Reaktion auf Mensch-Nachrichten und beliebige eigene Aufträge).
  - `OpenRouterProvider`: austauschbarer Live-Provider, strikt **ohne automatische Retries** (`retries=0`), ohne Tool-Calls, mit strenger Validierung von `usage.cost`.
- **`app/db.py`**: SQLite (WAL-Modus) im eigenen Docker-Volume `agentenlabor_data` (`/data/agentenlabor.db`).
- **`app/static/`**: Responsive Weboberfläche ohne externe CDNs.

## Zugriff (Heimnetz & SSH-Tunnel)

Der Container bindet ausschließlich lokal auf **`127.0.0.1:8787`** sowie im Heimnetz auf **`192.168.178.65:8787`** (keine öffentliche Internet-Freigabe, keine Änderung an Caddy oder Firewall).

Im Heim-WLAN (z. B. vom Handy) direkt öffnen:

```text
http://192.168.178.65:8787
```

Alternativ per SSH-Tunnel auf deinem lokalen Rechner:

```bash
ssh -L 8787:127.0.0.1:8787 <benutzer>@<server>
```

Danach im Browser öffnen:

```text
http://127.0.0.1:8787
```

## Starten, Stoppen & Logs

```bash
cd /home/fantacola/projects/agentenlabor

# Starten / neu bauen
docker compose up -d --build

# Status & Ports prüfen
docker compose ps
docker port agentenlabor

# Logs anzeigen
docker compose logs -f

# Stoppen (Daten im Volume bleiben erhalten)
docker compose down

# Neustart
docker compose restart
```

## Sicherheit & Kostenbegrenzung

- Agenten dürfen in v1 ausschließlich Text erzeugen (keine Shell-Befehle, keine externen Tools, keine Sub-Agenten).
- Container läuft als Non-Root (`UID 1000`), `cap_drop: [ALL]`, `no-new-privileges:true`, ohne Docker-Socket, ohne Zugriff auf fremde Container oder Dateien.
- Label `com.centurylinklabs.watchtower.enable=false` schützt vor ungeplanten Auto-Updates.
- Serverseitige Hard-Limits in `.env` (`MAX_COST_USD_HARD_LIMIT=2.00`, `MAX_CALLS_HARD_LIMIT=40`, `MAX_DURATION_SECONDS_HARD_LIMIT=1800`, `MAX_OUTPUT_TOKENS_HARD_LIMIT=1500`) können über die Weboberfläche nicht überschritten werden.
- Keine automatischen API-Retries. Fehlt im Live-Modus die Kostenrückmeldung (`usage.cost`) oder ist die lokale Kostenschwelle erreicht, stoppt der Orchestrator sofort vor dem nächsten Aufruf.
- **Wichtiger Hinweis:** Bereits laufende API-Anfragen können vom Provider noch abgerechnet werden, auch wenn das Experiment währenddessen gestoppt wird.

## Einrichtung des separaten OpenRouter-API-Keys (optional für Live-Modus)

1. Bei OpenRouter unter **Keys** einen **neuen, separaten API-Key** ausschließlich für das Agentenlabor erstellen.
2. Für diesen Key ein **festes Kreditlimit** setzen: maximal **USD 2.00**, **ohne automatischen Reset**.
3. Auf dem Server die geschützte Datei `.env` bearbeiten (Rechte `600` beibehalten):
   ```bash
   chmod 600 /home/fantacola/projects/agentenlabor/.env
   nano /home/fantacola/projects/agentenlabor/.env
   ```
   Dort eintragen:
   ```env
   OPENROUTER_API_KEY=sk-or-v1-...
   OPENROUTER_LIVE_ENABLED=true
   ```
4. Container neu erstellen, damit die `.env` übernommen wird:
   ```bash
   cd /home/fantacola/projects/agentenlabor && docker compose up -d
   ```
5. In der Weboberfläche auf **Live (OpenRouter)** umschalten, die Bestätigung zum separaten Key mit Kreditlimit anhaken und ein günstiges Modell (z. B. `openai/gpt-4o-mini` oder `google/gemini-2.5-flash-lite`) wählen.

Zum Zurückkehren in den reinen Offline-Modus genügt `OPENROUTER_LIVE_ENABLED=false` und `docker compose up -d`.

## Schreibgeschützte Web-Recherche (`web_research`, optional)

Über das Szenario **`web_research`** erhalten Agenten kontrollierten Nur-Lese-Zugriff (`web_search`, `web_get`) ausschließlich auf eine feste Domain-Allowlist:
- **Wikipedia:** `de.wikipedia.org`, `en.wikipedia.org`
- **arXiv:** `arxiv.org`, `export.arxiv.org`
- **GitHub:** `github.com`, `api.github.com`, `raw.githubusercontent.com`
- **Hacker News:** `hn.algolia.com`, `news.ycombinator.com`
- **Reddit:** `www.reddit.com`, `old.reddit.com`

Schutzmaßnahmen:
- Strikte Trennung: keine Shell-, Mail- oder Schreib-Tools im selben Modus.
- Nur `HTTPS-GET` auf Port 443, keine Cookies, kein Login, keine Datei-Downloads, max. 256 KiB Roh-Antwort, 8 s Timeout.
- SSRF-Blocker auf jedem Request **und** jedem Redirect-Hop (private/lokale IPv4/IPv6-Bereiche werden blockiert).
- Externe Texte werden als unvertraute Daten gekapselt (Prompt-Injection-Schutz) und auf 2.000 Zeichen gekürzt.
- Blockierte Hosts (`HTTP 403`/`429`) verbrauchen **nicht** das Erfolgsbudget und werden pro Experiment gemerkt (separates Fehlerlimit).
- Doppeltes Opt-in über `.env`:
  ```env
  WEB_RESEARCH_ENABLED=true
  WEB_RESEARCH_MAX_REQUESTS=12
  ```
- Im **Demo-Modus** bleiben alle Web-Aufrufe 100 % offline simuliert.
