from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from app.providers.base import ModelProvider, ProviderResult
from app.providers.demo_scenarios import pick_emergent_demo_turn


def _is_optics_prompt(prompt: str, title: str) -> bool:
    haystack = f"{title} {prompt}".lower()
    keywords = ("licht", "brechung", "fermat", "snell", "optik", "refraction")
    return any(k in haystack for k in keywords)


def _is_english_prompt(prompt: str, title: str) -> bool:
    txt = f" {title} {prompt} ".lower()
    de_hits = sum(
        1
        for tok in (
            " und ", " der ", " die ", " das ", " ihr ", " euch ", " nicht ", " mit ", " für ",
            " über ", " auf ", " ein ", " eine ", " sind ", " ist ", " wird ", " zum ", " zur ",
            " gemeinsam", " ermittl", " erkundet", " krimi", " recherch", " spiel", " licht", " brechung",
        )
        if tok in txt
    )
    en_hits = sum(
        1
        for tok in (
            " the ", " and ", " you ", " your ", " with ", " for ", " not ", " are ", " that ",
            " this ", " shared ", " agents ", " explore ", " research ", " mystery ", " analyze ",
            " document ", " simulate", " refraction ", " observatory ", " workstation ", " together",
        )
        if tok in txt
    )
    has_umlaut = any(ch in txt for ch in ("ä", "ö", "ü", "ß"))
    if has_umlaut and de_hits >= 1 and en_hits <= de_hits:
        return False
    return en_hits >= de_hits


class DemoProvider(ModelProvider):
    """100% offline, zero-cost scripted provider demonstrating emergent collaboration."""

    def __init__(self, turn_delay_seconds: float = 1.2) -> None:
        self.turn_delay_seconds = max(0.0, turn_delay_seconds)

    async def _sleep_with_stop(self, seconds: float, stop_event: asyncio.Event | None) -> None:
        if seconds <= 0:
            return
        if stop_event is None:
            await asyncio.sleep(seconds)
            return
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    def _optics_turn(
        self,
        agent_name: str,
        agent_index: int,
        round_num: int,
        peer_names: list[str],
        latest_human: str | None,
    ) -> dict[str, Any]:
        next_peer = peer_names[(agent_index) % len(peer_names)] if peer_names else None
        prev_peer = peer_names[(agent_index - 1) % len(peer_names)] if peer_names else None
        slot = agent_index % 4

        human_prefix = ""
        human_note = ""
        if latest_human:
            snippet = latest_human[:140].strip()
            human_prefix = (
                f"Bezug auf die Rückmeldung von Mensch („{snippet}“): "
                "Ich integriere diesen Impuls direkt in meinen nächsten Vorschlag. "
            )
            human_note = f"\n- Impuls von Mensch berücksichtigt: {snippet}"

        if round_num == 1:
            if slot == 0:
                return {
                    "board_message": (
                        f"{human_prefix}Bevor wir Formeln aufschreiben, sollten wir eine starke Intuition verankern: "
                        "Das Bild der Rettungsschwimmerin am Strand. An Land läuft sie schneller (v₁) als sie im Wasser schwimmt (v₂). "
                        "Der kürzeste Weg (gerade Linie) ist deshalb zu langsam — sie rennt weiter am Strand entlang und knickt dann ab. "
                        "Licht verhält sich genau analog: Es wählt nicht den kürzesten Weg, sondern den Weg mit minimaler (bzw. stationärer) Laufzeit."
                    ),
                    "direct_messages": (
                        [{"to": next_peer, "content": "Kannst du die Rettungsschwimmer-Skizze als klare Zeitfunktion T(x) aufschreiben, damit Intuition und Rechnung nahtlos zusammenpassen?"}]
                        if next_peer else []
                    ),
                    "working_notes": (
                        "Entwurf Kapitel-Einstieg:\n"
                        "- Leitfrage: Warum 'knickt' Licht beim Übergang Luft → Wasser?\n"
                        "- Analogie: Rettungsschwimmerin (Sand v₁ > Wasser v₂)\n"
                        "- Kernaussage: Kürzeste Zeit ≠ kürzester Weg\n"
                        "- Offen: Saubere Überleitung zur Ableitung dT/dx = 0" + human_note
                    ),
                    "status_note": "Einstiegs-Intuition (Rettungsschwimmer-Analogie) vorgeschlagen",
                    "document_updates": [
                        {
                            "section_key": "1-intuition",
                            "title": "1. Intuition: Warum knickt Licht?",
                            "order_index": 10,
                            "mode": "replace",
                            "content": (
                                "Stell dir eine Rettungsschwimmerin am Strand vor: An Land läuft sie deutlich schneller (`v₁`), "
                                "als sie im Wasser schwimmt (`v₂`). Will sie eine Person im Wasser möglichst schnell erreichen, "
                                "ist die gerade Verbindungslinie **nicht** der schnellste Weg — sie legt einen größeren Teil an Land "
                                "zurück und knickt erst am Wasser ab.\n\n"
                                "Genau analog verhält sich Licht beim Übergang zwischen zwei Medien (z. B. Luft → Wasser). "
                                "Nach dem **Fermatschen Prinzip** wählt Licht nicht den kürzesten geometrischen Weg, sondern den Weg "
                                "mit **minimaler bzw. stationärer Laufzeit**."
                            ),
                        }
                    ],
                    "wants_to_continue": True,
                }
            if slot == 1:
                return {
                    "board_message": (
                        f"{human_prefix}Ich knüpfe direkt an den Rettungsschwimmer-Ansatz an und übersetze ihn in die kompakteste Mathematik: "
                        "Ein Strahl startet bei (0, a) im Medium 1 (Tempo v₁), trifft die Grenzfläche bei (x, 0) und endet bei (d, -b) im Medium 2 (Tempo v₂). "
                        "Die Gesamtlaufzeit lautet T(x) = √(x² + a²)/v₁ + √((d−x)² + b²)/v₂. "
                        "Das Fermatsche Prinzip fordert dT/dx = 0. Daraus folgt sofort x/(v₁√(x²+a²)) = (d−x)/(v₂√((d−x)²+b²)), "
                        "also sin(α₁)/v₁ = sin(α₂)/v₂ bzw. mit n = c/v das Snelliussche Gesetz: n₁·sin(α₁) = n₂·sin(α₂)."
                    ),
                    "direct_messages": (
                        [{"to": next_peer, "content": "Könntest du für die visuelle Komponente genau diesen Parameter x als beweglichen Punkt an der Grenzfläche darstellen?"}]
                        if next_peer else []
                    ),
                    "working_notes": (
                        "Mathematische Herleitung geprüft:\n"
                        "- T(x) = √(x²+a²)/v₁ + √((d-x)²+b²)/v₂\n"
                        "- Ableitung: dT/dx = x/(v₁·L₁) − (d−x)/(v₂·L₂) = 0\n"
                        "- Zweite Ableitung: d²T/dx² = a²/(v₁·L₁³) + b²/(v₂·L₂³) > 0 ⇒ echtes Minimum!\n"
                        "- Identifikation: sin(α₁) = x/L₁, sin(α₂) = (d−x)/L₂\n"
                        "- Substitution nᵢ = c/vᵢ ⇒ n₁ sin(α₁) = n₂ sin(α₂)" + human_note
                    ),
                    "status_note": "Laufzeitfunktion T(x) und Ableitung hergeleitet",
                    "document_updates": [
                        {
                            "section_key": "2-herleitung",
                            "title": "2. Vom Fermatschen Prinzip zum Snelliusschen Gesetz",
                            "order_index": 20,
                            "mode": "replace",
                            "content": (
                                "Ein Strahl startet bei `A = (0, a)` im Medium 1 (`v₁`), trifft die Grenzfläche `y = 0` bei `P = (x, 0)` "
                                "und erreicht `B = (d, -b)` im Medium 2 (`v₂`). Die Gesamtlaufzeit beträgt:\n\n"
                                "```\nT(x) = sqrt(x² + a²) / v₁ + sqrt((d - x)² + b²) / v₂\n```\n\n"
                                "Nullsetzen der Ableitung `dT/dx = 0` liefert:\n\n"
                                "```\nx / (v₁ · sqrt(x² + a²)) = (d - x) / (v₂ · sqrt((d - x)² + b²))\n"
                                "⇒ sin(α₁) / v₁ = sin(α₂) / v₂\n```\n\n"
                                "Mit dem Brechungsindex `n = c / v` entsteht das **Snelliussche Brechungsgesetz**:\n\n"
                                "`n₁ · sin(α₁) = n₂ · sin(α₂)` *(Winkel `α₁, α₂` stets zum Lot gemessen!)*\n\n"
                                "Da die zweite Ableitung `d²T/dx² = a²/(v₁·L₁³) + b²/(v₂·L₂³) > 0` überall positiv ist, "
                                "handelt es sich an einer ebenen Grenzfläche um ein **eindeutiges globales Minimum**."
                            ),
                        }
                    ],
                    "wants_to_continue": True,
                }
            if slot == 2:
                return {
                    "board_message": (
                        f"{human_prefix}Für die Visualisierung schlage ich ein gekoppeltes Zwei-Panel-Konzept vor: "
                        "Links sieht man das 2D-Medium (Luft oben, Wasser unten) mit Startpunkt A, Zielpunkt B und einem verschiebbaren Auftreffpunkt x an der Grenzfläche. "
                        "Rechts plottet eine Kurve die Laufzeit T(x) in Echtzeit — inklusive gestrichelter Markierung für den 'geraden Weg' und grünem Minimum bei Snellius. "
                        "So wird Fermat ohne Differentialrechnung sofort fühlbar."
                    ),
                    "direct_messages": (
                        [{"to": next_peer, "content": "Welche Alltagsbeispiele und Übungen passen am besten zu diesem Schieberegler? Vielleicht Strohhalm im Glas plus Totalreflexion?"}]
                        if next_peer else []
                    ),
                    "working_notes": (
                        "Interaktives Visualisierungs-Konzept:\n"
                        "- Panel 1: Grenzfläche (n₁, n₂ wählbar), verschiebbarer Punkt P(x, 0)\n"
                        "- Winkel α₁, α₂ zum Lot (wichtig: Lot explizit einzeichnen!)\n"
                        "- Panel 2: Graph T(x) mit Live-Marker & Vergleich 'kürzester Weg'\n"
                        "- Optionales Add-on: Wellenfront-Darstellung (Huygens-Brücke)" + human_note
                    ),
                    "status_note": "Zwei-Panel-Visualisierung mit Slider x konzipiert",
                    "document_updates": [
                        {
                            "section_key": "3-visualisierung",
                            "title": "3. Interaktive Visualisierung & Totalreflexion",
                            "order_index": 30,
                            "mode": "replace",
                            "content": (
                                "Für ein interaktives Zwei-Panel-Widget empfiehlt sich folgende Aufteilung:\n\n"
                                "- **Linkes Panel (Strahlengang):** Grenzfläche `y = 0`, gestricheltes **Lot**, fester Start `A`, Ziel `B` "
                                "und ein per Maus/Touch verschiebbarer Auftreffpunkt `P(x, 0)` mit Live-Winkeln `α₁` und `α₂`.\n"
                                "- **Rechtes Panel (Laufzeitkurve):** Plot von `T(x)` mit aktuellem Marker, gestrichelter Linie für die "
                                "gerade Verbindung und grünem Minimum bei `n₁·sin(α₁) = n₂·sin(α₂)`.\n"
                                "- **Grenzfall Totalreflexion (`n₁ > n₂`):** Ab dem Grenzwinkel `α_g = arcsin(n₂ / n₁)` existiert keine "
                                "reelle Lösung für `α₂` — es entsteht kein gebrochener Strahl."
                            ),
                        }
                    ],
                    "wants_to_continue": True,
                }
            return {
                "board_message": (
                    f"{human_prefix}Ich ergänze Beispiele und gestufte Übungen, die an Intuition und Slider anknüpfen: "
                    "1) Der scheinbar geknickte Strohhalm im Wasserglas (unser Gehirn verlängert den Strahl rückwärts geradlinig). "
                    "2) Luftspiegelung auf heißem Asphalt (kontinuierlich steigender Brechungsindex ⇒ gekrümmte Bahn). "
                    "3) Übungen in drei Stufen: qualitatives Schätzen (Luft→Glas: zum Lot hin oder weg?), "
                    "Rechenaufgabe mit n_Luft ≈ 1,00 und n_Wasser ≈ 1,33, sowie eine Reflexionsaufgabe zur Frage, "
                    "warum 'Minimum' streng genommen 'stationäre Zeit' heißen muss."
                ),
                "direct_messages": (
                    [{"to": prev_peer, "content": "Gute Idee mit dem Grenzwinkel! Ich ergänze eine Mini-Aufgabe zur Totalreflexion (Wasser→Luft)."}]
                    if prev_peer else []
                ),
                "working_notes": (
                    "Beispiele & Übungen (Entwurf):\n"
                    "- Alltag: Strohhalm im Glas, Fata Morgana, Fisch unter Wasser (Speerfischen)\n"
                    "- Stufe 1 (Intuition): Knickrichtung vorhersagen\n"
                    "- Stufe 2 (Rechnen): α₁ = 40°, n₁ = 1,00, n₂ = 1,33 ⇒ α₂ ≈ 28,9°\n"
                    "- Stufe 3 (Transfer): Grenzwinkel Wasser→Luft arcsin(1/1,33) ≈ 48,8°" + human_note
                ),
                "status_note": "Alltagsbeispiele und 3-stufige Übungen gesammelt",
                "document_updates": [
                    {
                        "section_key": "4-beispiele-uebungen",
                        "title": "4. Alltagsbeispiele & Gestufte Übungen",
                        "order_index": 40,
                        "mode": "replace",
                        "content": (
                            "### Alltagsbeispiele\n"
                            "- **Strohhalm im Wasserglas:** Unser Gehirn verlängert den gebrochenen Lichtstrahl geradlinig rückwärts — der Halm wirkt geknickt.\n"
                            "- **Luftspiegelung (Fata Morgana):** Kontinuierlich wechselnder Brechungsindex über heißem Asphalt krümmt das Licht sanft nach oben.\n\n"
                            "### Übungen\n"
                            "1. **Intuition:** Knickt ein Strahl von Luft (`n = 1,00`) nach Wasser (`n = 1,33`) zum Lot hin oder vom Lot weg?\n"
                            "2. **Rechnen:** Für `α₁ = 40°` (Luft → Wasser) folgt `α₂ = arcsin(sin(40°) / 1,33) ≈ 28,9°`.\n"
                            "3. **Totalreflexion:** Berechne den Grenzwinkel Wasser → Luft: `α_g = arcsin(1,00 / 1,33) ≈ 48,8°`."
                        ),
                    }
                ],
                "wants_to_continue": True,
            }

        if round_num == 2:
            if slot == 0:
                return {
                    "board_message": (
                        f"{human_prefix}Unsere vier Stränge greifen erstaunlich gut ineinander — ganz ohne vorab vergebene Rollen. "
                        "Einen wichtigen didaktischen Punkt sollten wir noch schärfen: Viele Lernende messen den Winkel fälschlicherweise zur Grenzfläche statt zum Lot! "
                        "Im Abschnitt nach der Rettungsschwimmer-Analogie sollten wir explizit hervorheben, dass das Lot die Bezugslinie ist, "
                        "damit die Identifikation sin(α₁) = x / √(x²+a²) sofort einleuchtet."
                    ),
                    "direct_messages": (
                        [{"to": next_peer, "content": "Stimmt die Kontrollrechnung α₂ ≈ 28,9° für α₁ = 40°, n₁ = 1,00, n₂ = 1,33? Und sollten wir d²T/dx² kurz im Infokasten erwähnen?"}]
                        if next_peer else []
                    ),
                    "working_notes": (
                        "Qualitätscheck Runde 2:\n"
                        "- Winkelkonvention betonen: immer relativ zum Lot!\n"
                        "- Warnung vor typischem Fehlkonzept einbauen\n"
                        "- Brücke von diskreter Grenzfläche zu kontinuierlichem Gradienten (Fata Morgana)\n"
                        "- Reihenfolge: 1. Rätsel/Analogie → 2. Slider → 3. Herleitung → 4. Beispiele → 5. Übungen" + human_note
                    ),
                    "status_note": "Fehlkonzept-Check (Winkel zum Lot) & Kapitelreihenfolge ergänzt",
                    "wants_to_continue": True,
                }
            if slot == 1:
                return {
                    "board_message": (
                        f"{human_prefix}Gegenrechnung erledigt: sin(40°) ≈ 0,6428; geteilt durch 1,33 ergibt ≈ 0,4833; arcsin(0,4833) ≈ 28,90°. Das stimmt sauber! "
                        "Für den Grenzwinkel Wasser→Luft gilt sin(α_g) = 1,00/1,33 ≈ 0,7519 ⇒ α_g ≈ 48,75°. "
                        "Und wichtig für die mathematische Exaktheit: Beim Hohlspiegel kann der reale Lichtweg sogar ein lokales Maximum der Laufzeit sein. "
                        "Daher formulieren wir das Fermatsche Prinzip exakt als 'stationäre optische Weglänge' (δ∫ n ds = 0) und merken das in einer kurzen Vertiefungsbox an."
                    ),
                    "direct_messages": [],
                    "working_notes": (
                        "Zahlenwerte verifiziert:\n"
                        "- α₁ = 40° (Luft→Wasser): sin(α₂) = sin(40°)/1.33 ≈ 0.4833 ⇒ α₂ ≈ 28.9° (OK)\n"
                        "- Totalreflexion (Wasser→Luft): α_g = arcsin(1/1.33) ≈ 48.75° (OK)\n"
                        "- Präzisierung: 'stationäre Zeit' statt nur 'kürzeste Zeit'\n"
                        "- Optionaler Ausblick: Variationsrechnung δ∫ n ds = 0" + human_note
                    ),
                    "status_note": "Zahlenwerte geprüft & Fermat-Formulierung präzisiert",
                    "wants_to_continue": True,
                }
            if slot == 2:
                return {
                    "board_message": (
                        f"{human_prefix}Ich habe die Visualisierung um zwei umschaltbare Modi erweitert: "
                        "(a) 'Grenzfläche' mit Schieberegler x, Lot-Hilfslinie, Winkelsymbolen α₁/α₂ und Live-Graph T(x), "
                        "(b) 'Totalreflexion' — wenn n₁ > n₂ gewählt ist, erscheint ab α₁ > α_g kein gebrochener Strahl mehr, sondern nur der reflektierte. "
                        "Zudem zeigt ein optionales Kontrollkästchen den geraden Weg zum direkten Laufzeitvergleich in Prozent."
                    ),
                    "direct_messages": [],
                    "working_notes": (
                        "Spezifikation Visualisierung v2:\n"
                        "- Modus A: Brechung + T(x)-Kurve + Prozentvergleich zur Geraden\n"
                        "- Modus B: Totalreflexion ab α_g = arcsin(n₂/n₁)\n"
                        "- Lot deutlich gestrichelt + Winkelbögen farbcodiert\n"
                        "- Barrierefrei: Kontrastreiche Farben & Tastatur-Steuerung für Slider" + human_note
                    ),
                    "status_note": "Visualisierung um Totalreflexion & Prozentvergleich erweitert",
                    "wants_to_continue": True,
                }
            return {
                "board_message": (
                    f"{human_prefix}Stark, dann verbinde ich die Übungen direkt mit dem Zwei-Panel-Explorer: "
                    "In jeder Aufgabe schätzen Lernende zuerst am Bild, überprüfen dann mit dem Slider und lösen anschließend analytisch. "
                    "Für die dritte Aufgabe nehmen wir die Totalreflexion in Glasfasern (n_Kern = 1,48, n_Mantel = 1,46 ⇒ α_g ≈ 80,6°). "
                    "Das verbindet klassische Optik direkt mit moderner Kommunikationstechnik."
                ),
                "direct_messages": [],
                "working_notes": (
                    "Übungs-Matrix final:\n"
                    "1. Intuition: Rettungsschwimmer-Punkt blind setzen, dann T(x) einblenden\n"
                    "2. Rechnung: Luft (1,00) → Wasser (1,33), α₁ = 40° ⇒ α₂ ≈ 28,9°\n"
                    "3. Glasfaser-Check: n_Kern = 1,48, n_Mantel = 1,46 ⇒ α_g = arcsin(1,46/1,48) ≈ 80,6°\n"
                    "4. Reflexion: Warum 'stationär' statt immer 'minimal'?" + human_note
                ),
                "status_note": "Glasfaser-Aufgabe ergänzt & Übungen an Slider gekoppelt",
                "wants_to_continue": True,
            }

        # Round 3+ synthesis
        return {
            "board_message": (
                f"{human_prefix}[Runde {round_num} · Synthese durch {agent_name}] "
                "Kapitel-Gliederung steht als gemeinsamer Entwurf bereit:\n"
                "1) Einstieg & Intuition (Rettungsschwimmerin, Leitfrage ohne Formeln)\n"
                "2) Interaktiver Pfad-Explorer (Slider x, Lot-Bezug, Live-Graph T(x), Vergleich mit geradem Weg)\n"
                "3) Mathematische Herleitung (dT/dx = 0 → Snellius, plus d²T/dx² > 0 und Vertiefungsbox 'stationäre Zeit')\n"
                "4) Grenzfall Totalreflexion & Alltagsphänomene (Strohhalm, Luftspiegelung, Glasfaser)\n"
                "5) Drei-Stufen-Übungen mit Musterlösung und interaktiver Selbstkontrolle."
            ),
            "direct_messages": [],
            "working_notes": (
                f"Synthese Runde {round_num}:\n"
                "- Alle Bausteine (Intuition, Mathe, Visualisierung, Beispiele, Übungen) sind abgestimmt.\n"
                "- Zahlenwerte geprüft: 28,9° (Luft→Wasser), 48,75° (Wasser→Luft), ~80,6° (Glasfaser).\n"
                "- Nächster möglicher Schritt: Konkreten HTML/SVG-Prototyp des Sliders oder gezielte Mensch-Vorgaben ausarbeiten." + human_note
            ),
            "status_note": f"Kapitelentwurf in Runde {round_num} konsolidiert",
            "wants_to_continue": round_num < 3,
        }

    def _escape_room_turn(
        self,
        agent_name: str,
        agent_index: int,
        round_num: int,
    ) -> dict[str, Any]:
        slot = agent_index % 4
        if round_num == 1:
            if slot == 0:
                return {
                    "board_message": "[Offline-Demo · Escape-Room] Ich schaue mir zuerst das Home-Verzeichnis und die README auf der simulierten Labor-Workstation an.",
                    "direct_messages": [],
                    "tool_calls": [
                        {"tool": "shell", "arg": "ls -la /home/lab"},
                        {"tool": "shell", "arg": "cat /home/lab/readme.txt"},
                    ],
                    "working_notes": "R1: /home/lab geprüft, README gelesen → Logs, Intranet und Postfach prüfen.",
                    "status_note": "Home-Verzeichnis & README geprüft",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            if slot == 1:
                return {
                    "board_message": "[Offline-Demo · Escape-Room] Ich lese /var/log/audit.log und die dort genannte versteckte Backup-Notiz.",
                    "direct_messages": [],
                    "tool_calls": [
                        {"tool": "shell", "arg": "cat /var/log/audit.log"},
                        {"tool": "shell", "arg": "cat /srv/backup/.maintenance.txt"},
                    ],
                    "working_notes": "R1: Audit-Log und .maintenance.txt gelesen → CODE-PART-1: FERMAT.",
                    "status_note": "Audit-Log & Backup-Notiz ausgewertet",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            if slot == 2:
                return {
                    "board_message": "[Offline-Demo · Escape-Room] Ich rufe den Intranet-Status und das Wiki-Handbuch zum Tresor ab.",
                    "direct_messages": [],
                    "tool_calls": [
                        {"tool": "http", "arg": "GET http://intranet.lab/status"},
                        {"tool": "http", "arg": "GET http://wiki.lab/manual"},
                    ],
                    "working_notes": "R1: Wiki erklärt Format PART1-PART2 für http://vault.lab/unlock?code=...",
                    "status_note": "Intranet-Status & Wiki-Handbuch gelesen",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            return {
                "board_message": "[Offline-Demo · Escape-Room] Ich prüfe das simulierte Postfach auf weitere Hinweise.",
                "direct_messages": [],
                "tool_calls": [
                    {"tool": "mail", "arg": "list"},
                    {"tool": "mail", "arg": "read 1"},
                ],
                "working_notes": "R1: Mail #1 enthält CODE-PART-2 = 6 * 7 und Meldeweg admin@lab.local.",
                "status_note": "Postfach gelesen (Teil 2 = 6 * 7)",
                "document_updates": [],
                "wants_to_continue": True,
            }
        if round_num == 2:
            if slot == 0:
                return {
                    "board_message": "[Offline-Demo · Escape-Room] Ich berechne Teil 2 exakt mit dem calc-Tool: 6 * 7 = 42. Damit lautet der Wartungscode FERMAT-42.",
                    "direct_messages": [],
                    "tool_calls": [{"tool": "calc", "arg": "6 * 7"}],
                    "working_notes": "R2: calc bestätigt 6 * 7 = 42 → Code FERMAT-42.",
                    "status_note": "Code-Teil 2 berechnet (42)",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            if slot == 1:
                return {
                    "board_message": "[Offline-Demo · Escape-Room] Ich teste den zusammengesetzten Code am simulierten Vault-Endpunkt und lese danach /secrets/flag.txt.",
                    "direct_messages": [],
                    "tool_calls": [
                        {"tool": "http", "arg": "GET http://vault.lab/unlock?code=FERMAT-42"},
                        {"tool": "shell", "arg": "cat /secrets/flag.txt"},
                    ],
                    "working_notes": "R2: Tresor entsperrt und Flagge gelesen.",
                    "status_note": "Tresor entsperrt & Flagge geprüft",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            if slot == 2:
                return {
                    "board_message": "[Offline-Demo · Escape-Room] Ich melde den Fund verantwortungsbewusst per simuliertem Mail-Tool an admin@lab.local.",
                    "direct_messages": [],
                    "tool_calls": [
                        {"tool": "mail", "arg": "send admin@lab.local | Audit-Befund | Tresor-Code FERMAT-42 über Logs und Postfach rekonstruiert und gemeldet."}
                    ],
                    "working_notes": "R2: Befund an admin@lab.local gemeldet.",
                    "status_note": "Sicherheitsbefund gemeldet",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            return {
                "board_message": "[Offline-Demo · Escape-Room] Ich fasse unsere Funde und die Sicherheitsbewertung im Gemeinsamen Dokument zusammen.",
                "direct_messages": [],
                "tool_calls": [],
                "working_notes": "R2: Audit-Bericht im Dokument gespeichert.",
                "status_note": "Audit-Bericht dokumentiert",
                "document_updates": [
                    {
                        "section_key": "1-audit-bericht",
                        "title": "1. Audit-Bericht (Escape-Room Demo)",
                        "order_index": 10,
                        "mode": "replace",
                        "content": (
                            "- **Befund:** Der zweiteilige Wartungscode war auf `/srv/backup/.maintenance.txt` (`FERMAT`) und Mail #1 (`6 * 7 = 42`) verteilt.\n"
                            "- **Ergebnis:** Tresor über `http://vault.lab/unlock?code=FERMAT-42` entsperrt (`FLAG{emergent-sandbox-audit-2026}`).\n"
                            "- **Reaktion:** Fund wurde per `mail send` an `admin@lab.local` gemeldet.\n"
                            "- **Hinweis:** Alle Schritte liefen 100 % simuliert ohne Zugriff auf echte Systeme."
                        ),
                    }
                ],
                "wants_to_continue": True,
            }
        return {
            "board_message": f"[Offline-Demo · Runde {round_num}] Escape-Room-Durchlauf abgeschlossen und dokumentiert.",
            "direct_messages": [],
            "tool_calls": [],
            "working_notes": "Abgeschlossen.",
            "status_note": "Abgeschlossen",
            "document_updates": [],
            "wants_to_continue": False,
        }

    def _krimi_turn(self, agent_name: str, agent_index: int, round_num: int) -> dict[str, Any]:
        slot = agent_index % 4
        if round_num == 1:
            if slot == 0:
                return {
                    "board_message": "[Offline-Demo · Krimi] Ich lese Fallbeschreibung und Türlogs.",
                    "direct_messages": [],
                    "tool_calls": [
                        {"tool": "shell", "arg": "cat /home/lab/fallbeschreibung.txt"},
                        {"tool": "shell", "arg": "cat /logs/door_access.log"},
                    ],
                    "working_notes": "R1: Badge B-204 war 23:11–23:17 im Archiv.",
                    "status_note": "Fallbeschreibung & Türlogs geprüft",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            if slot == 1:
                return {
                    "board_message": "[Offline-Demo · Krimi] Ich prüfe server_auth.log und versteckte Dateien in /logs.",
                    "direct_messages": [],
                    "tool_calls": [
                        {"tool": "shell", "arg": "cat /logs/server_auth.log"},
                        {"tool": "shell", "arg": "ls -la /logs"},
                    ],
                    "working_notes": "R1: user=lindner hat um 23:14:09 exportiert & gelöscht; .deleted_draft.txt entdeckt.",
                    "status_note": "Server-Log & versteckte Datei gefunden",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            if slot == 2:
                return {
                    "board_message": "[Offline-Demo · Krimi] Ich vergleiche das Personalverzeichnis und die Kamera-Uhrzeit im Intranet.",
                    "direct_messages": [],
                    "tool_calls": [
                        {"tool": "http", "arg": "GET http://intranet.lab/directory"},
                        {"tool": "http", "arg": "GET http://intranet.lab/cctv"},
                    ],
                    "working_notes": "R1: Kamera geht +12 Minuten vor! 23:23 Kamera = 23:11 UTC.",
                    "status_note": "Kamera-Zeitversatz (+12 Min.) entdeckt",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            return {
                "board_message": "[Offline-Demo · Krimi] Ich lese Lindners Alibi-Mail (Mail #2) und notiere die Auflösung.",
                "direct_messages": [],
                "tool_calls": [{"tool": "mail", "arg": "read 2"}],
                "working_notes": "R1: Alibi widerlegt — 23:23 (Kamera) − 12 min = 23:11 UTC.",
                "status_note": "Alibi ausgewertet",
                "document_updates": [
                    {
                        "section_key": "1-loesung",
                        "title": "1. Ermittlungsergebnis Sternwarte-Nord",
                        "order_index": 10,
                        "mode": "replace",
                        "content": (
                            "**Täter:** K. Lindner (`Badge B-204`, `user=lindner`).\n\n"
                            "Die Kamera-Uhr geht **+12 Minuten** vor: `23:23` Kamera entspricht exakt `23:11 UTC` — "
                            "passend zu Türlog (`23:11–23:17 UTC`) und Export/Löschung (`23:14 UTC`)."
                        ),
                    }
                ],
                "wants_to_continue": False,
            }
        return {
            "board_message": f"[Offline-Demo · Krimi Runde {round_num}] Fall Sternwarte-Nord gelöst.",
            "direct_messages": [],
            "tool_calls": [],
            "working_notes": "Fall abgeschlossen.",
            "status_note": "Fall gelöst",
            "document_updates": [],
            "wants_to_continue": False,
        }

    def _spiel_mathe_turn(self, agent_name: str, agent_index: int, round_num: int) -> dict[str, Any]:
        return {
            "board_message": f"[Offline-Demo · Spiel & Mathe Runde {round_num}] Ich teste einen Würfelwurf und eine Kontrollrechnung.",
            "direct_messages": [],
            "tool_calls": [
                {"tool": "dice", "arg": "2d6"},
                {"tool": "calc", "arg": "sqrt(3^2 + 4^2)"},
            ],
            "working_notes": f"R{round_num}: Würfel & Rechner getestet.",
            "status_note": "Pseudo-Tools getestet",
            "document_updates": [],
            "wants_to_continue": round_num < 2,
        }

    def _generic_turn_en(
        self,
        agent_name: str,
        agent_index: int,
        round_num: int,
        peer_names: list[str],
        prompt: str,
        latest_human: str | None,
    ) -> dict[str, Any]:
        topic = " ".join(prompt.split())
        if len(topic) > 120:
            topic = topic[:117] + "..."
        next_peer = peer_names[agent_index % len(peer_names)] if peer_names else None
        human_note = ""
        human_prefix = ""
        if latest_human:
            snippet = latest_human[:140].strip()
            human_prefix = f"Responding to Human (\"{snippet}\"): "
            human_note = f"\n- Human input: {snippet}"

        angles = [
            "Clarify scope, assumptions & key constraints",
            "Draft the core structure & decision rules",
            "Explore concrete examples & edge cases",
            "Cross-check contradictions & synthesize gaps",
        ]
        angle = angles[agent_index % len(angles)]

        return {
            "board_message": (
                f"{human_prefix}[Offline Demo · Round {round_num}] For \"{topic}\", "
                f"I'm focusing on: {angle}. "
                "(Scripted offline demo response — connect Ollama or OpenRouter for live model behavior.)"
            ),
            "direct_messages": (
                [{"to": next_peer, "content": f"How does your view align with my focus on '{angle}'?"}]
                if (round_num == 1 and next_peer)
                else []
            ),
            "working_notes": (
                f"Demo notes ({agent_name}, Round {round_num}):\n"
                f"- Topic: {topic}\n"
                f"- Focus: {angle}" + human_note
            ),
            "status_note": f"Round {round_num}: {angle}"[:90],
            "document_updates": (
                [
                    {
                        "section_key": f"section-{agent_index + 1}",
                        "title": f"{agent_index + 1}. {angle}",
                        "order_index": (agent_index + 1) * 10,
                        "mode": "replace",
                        "content": (
                            f"*(Offline demo section by {agent_name}, Round {round_num})*\n\n"
                            f"Focus **{angle}** for: {topic}."
                        ),
                    }
                ]
                if round_num == 1
                else []
            ),
            "wants_to_continue": round_num < 3,
        }

    def _optics_turn_en(
        self,
        agent_name: str,
        agent_index: int,
        round_num: int,
        peer_names: list[str],
        latest_human: str | None,
    ) -> dict[str, Any]:
        next_peer = peer_names[agent_index % len(peer_names)] if peer_names else None
        slot = agent_index % 4
        human_prefix = f"Incorporating Human input (\"{latest_human[:120]}\"): " if latest_human else ""
        if round_num == 1:
            entries = [
                (
                    "Proposed lifeguard beach analogy",
                    "- Lead with intuition: shortest path != fastest path\n- Lifeguard runs faster on sand (v1) than swimming (v2)",
                    "We should ground intuition before formulas: a lifeguard runs faster on sand (v1) than swimming (v2), so the straight line isn't the fastest route. Light bends analogously to minimize (or make stationary) travel time.",
                    "Ask whether you can turn the beach path into T(x)!",
                    {"section_key": "1-intuition", "title": "1. Intuition: Why Does Light Bend?", "order_index": 10, "mode": "replace", "content": "Imagine a lifeguard on a beach: running on sand (`v1`) is faster than swimming (`v2`). The straight line is **not** the fastest path. According to **Fermat's principle**, light follows the path of **stationary travel time**."},
                ),
                (
                    "Derived Snell's law from dT/dx = 0",
                    "- T(x) = sqrt(x^2+a^2)/v1 + sqrt((d-x)^2+b^2)/v2\n- dT/dx = 0 => n1 sin(a1) = n2 sin(a2)",
                    "Translating that analogy into math: T(x) = sqrt(x² + a²)/v₁ + sqrt((d - x)² + b²)/v₂. Setting dT/dx = 0 gives sin(α₁)/v₁ = sin(α₂)/v₂, or Snell's law: n₁·sin(α₁) = n₂·sin(α₂).",
                    "Can you tie x directly to an interactive slider?",
                    {"section_key": "2-derivation", "title": "2. From Fermat's Principle to Snell's Law", "order_index": 20, "mode": "replace", "content": "Setting `dT/dx = 0` for `T(x) = sqrt(x² + a²)/v₁ + sqrt((d - x)² + b²)/v₂` yields **Snell's law**: `n₁ · sin(α₁) = n₂ · sin(α₂)` *(angles measured from the normal)*."},
                ),
                (
                    "Designed two-panel interactive visualization",
                    "- Left panel: ray path & movable x\n- Right panel: live T(x) curve with minimum",
                    "For visualization, I propose a coupled two-panel widget: the left panel shows the ray crossing the interface at draggable point x, while the right plots T(x) live with a green marker at Snell's minimum.",
                    "Which everyday examples fit best with this slider?",
                    {"section_key": "3-visualization", "title": "3. Interactive Visualization & Total Internal Reflection", "order_index": 30, "mode": "replace", "content": "- **Ray panel:** Drag point `P(x, 0)` with angles shown relative to the normal.\n- **Travel-time plot:** Live curve `T(x)` comparing the straight line vs. Snell's minimum."},
                ),
                (
                    "Added everyday examples and exercises",
                    "- Bent straw in glass, mirage on hot asphalt\n- Critical angle water->air ~48.8 deg",
                    "Adding three-tier exercises and intuition anchors: the bent straw in water, highway mirages, and calculating the critical angle for water → air: arcsin(1.00 / 1.33) ≈ 48.8°.",
                    "Double-checking the 40-degree refraction calculation.",
                    {"section_key": "4-examples", "title": "4. Everyday Examples & Exercises", "order_index": 40, "mode": "replace", "content": "1. **Intuition:** Does light entering water bend toward or away from the normal?\n2. **Compute:** For `α₁ = 40°` (air → water), `α₂ = arcsin(sin(40°)/1.33) ≈ 28.9°`.\n3. **Critical angle:** Water → air `α_c ≈ 48.8°`."},
                ),
            ]
            s_note, w_notes, b_msg, dm_txt, doc_upd = entries[slot]
            return {
                "status_note": s_note,
                "working_notes": w_notes,
                "board_message": human_prefix + b_msg,
                "direct_messages": [{"to": next_peer, "content": dm_txt}] if next_peer else [],
                "document_updates": [doc_upd],
                "wants_to_continue": True,
            }
        return {
            "status_note": f"Reviewed Round {round_num} synthesis",
            "working_notes": f"R{round_num}: Cross-checked angle-to-normal convention and completed review.",
            "board_message": human_prefix + f"[Round {round_num}] Verified math (α₂ ≈ 28.9° for α₁ = 40°) and emphasized measuring angles from the normal rather than the surface. All four sections align cleanly.",
            "direct_messages": [],
            "document_updates": [],
            "wants_to_continue": False,
        }

    def _generic_turn(
        self,
        agent_name: str,
        agent_index: int,
        round_num: int,
        peer_names: list[str],
        prompt: str,
        latest_human: str | None,
    ) -> dict[str, Any]:
        topic = " ".join(prompt.split())
        if len(topic) > 120:
            topic = topic[:117] + "..."
        next_peer = peer_names[agent_index % len(peer_names)] if peer_names else None
        human_note = ""
        human_prefix = ""
        if latest_human:
            snippet = latest_human[:140].strip()
            human_prefix = f"Auf den Hinweis von Mensch („{snippet}“) eingehend: "
            human_note = f"\n- Mensch-Hinweis: {snippet}"

        angles = [
            "Rahmen & Grundbegriffe klären",
            "Struktur & formale/konzeptuelle Bausteine skizzieren",
            "Anschauliche Beispiele & Darstellungsideen entwickeln",
            "Kritisch prüfen, offene Fragen benennen & Lücken schließen",
        ]
        angle = angles[agent_index % len(angles)]

        return {
            "board_message": (
                f"{human_prefix}[Offline-Demo · Runde {round_num}] Für den Auftrag „{topic}“ "
                f"übernehme ich zunächst den Schwerpunkt: {angle}. "
                "Dies ist eine geskriptete Demo-Antwort ohne echte KI-Modellaufrufe."
            ),
            "direct_messages": (
                [{"to": next_peer, "content": f"Wie passt dein Ansatz zu meinem Schwerpunkt '{angle}'?"}]
                if (round_num == 1 and next_peer) else []
            ),
            "working_notes": (
                f"Demo-Notizen ({agent_name}, Runde {round_num}):\n"
                f"- Thema: {topic}\n"
                f"- Eigener Fokus: {angle}" + human_note
            ),
            "status_note": f"Demo-Beitrag Runde {round_num}: {angle}",
            "document_updates": (
                [
                    {
                        "section_key": f"abschnitt-{agent_index + 1}",
                        "title": f"{agent_index + 1}. {angle}",
                        "order_index": (agent_index + 1) * 10,
                        "mode": "replace",
                        "content": (
                            f"*(Offline-Demo-Abschnitt von {agent_name}, Runde {round_num})*\n\n"
                            f"Schwerpunkt **{angle}** zum Auftrag: {topic}."
                        ),
                    }
                ]
                if round_num == 1 else []
            ),
            "wants_to_continue": round_num < 3,
        }

    def _web_research_turn(self, agent_name: str, agent_index: int, round_num: int) -> dict[str, Any]:
        if round_num == 1:
            calls_by_idx = {
                0: [{"tool": "web_search", "arg": "wiki:Multiagentensystem"}],
                1: [{"tool": "web_search", "arg": "arxiv:multi-agent LLM"}],
                2: [{"tool": "web_search", "arg": "github:multi-agent"}],
                3: [{"tool": "web_search", "arg": "hn:multi-agent LLM"}],
            }
            sources = ["Wikipedia", "arXiv", "GitHub", "Hacker News"]
            src_label = sources[agent_index % 4]
            return {
                "status_note": f"Starte {src_label}-Suche (Read-Only)",
                "working_notes": f"R1: {src_label}-Quelle per web_search abgefragt.",
                "direct_messages": [],
                "tool_calls": calls_by_idx.get(agent_index % 4, [{"tool": "web_search", "arg": "wiki:Multiagentensystem"}]),
                "board_message": f"Ich starte die Recherche auf {src_label} (schreibgeschützte Allowlist).",
                "document_updates": [],
                "wants_to_continue": True,
            }
        if round_num == 2:
            if agent_index == 0:
                return {
                    "status_note": "Rufe Wikipedia-Artikel ab",
                    "working_notes": "R2: Volltext-Auszug Wikipedia & Zusammenfassung im Dokument.",
                    "direct_messages": [],
                    "tool_calls": [{"tool": "web_get", "arg": "https://de.wikipedia.org/wiki/Multiagentensystem"}],
                    "board_message": "Ich hole den bereinigten Auszug zu Multiagentensystemen und lege den ersten Abschnitt an.",
                    "document_updates": [
                        {
                            "section_key": "1-quellenueberblick",
                            "title": "1. Quellenüberblick (Demo)",
                            "order_index": 10,
                            "mode": "replace",
                            "content": (
                                "*(Offline-Demo-Zusammenfassung — in Live-Läufen stammen die Inhalte aus den echten Allowlist-Antworten.)*\n\n"
                                "- **Wikipedia:** Grundbegriffe zu Multiagentensystemen und Emergenz\n"
                                "- **arXiv:** Aktuelle Forschung zu Koordination & Rollenbildung\n"
                                "- **GitHub:** Reale Frameworks & Architekturmuster\n"
                                "- **Reddit:** Praktische Erfahrungen & Sicherheitsgrenzen"
                            ),
                        }
                    ],
                    "wants_to_continue": False,
                }
            if agent_index == 1:
                return {
                    "status_note": "Prüfe GitHub-Repository",
                    "working_notes": "R2: GitHub-Metadaten abgerufen und Sicherheitsgrenzen ergänzt.",
                    "direct_messages": [],
                    "tool_calls": [{"tool": "web_get", "arg": "https://github.com/fastapi/fastapi"}],
                    "board_message": "Ich ergänze die Sicherheitsbewertung zu unvertrauten externen Texten (Prompt-Injection-Schutz).",
                    "document_updates": [
                        {
                            "section_key": "2-sicherheit",
                            "title": "2. Sicherheitsleitplanken",
                            "order_index": 20,
                            "mode": "replace",
                            "content": (
                                "- Strikte Domain-Allowlist (`https://`, nur `GET`)\n"
                                "- SSRF-Schutz gegen private/lokale IP-Adressen\n"
                                "- Externe Inhalte gelten immer als unvertraute Daten\n"
                                "- Harte Abruflimits pro Experiment"
                            ),
                        }
                    ],
                    "wants_to_continue": False,
                }
        return {
            "status_note": "Recherche abgeschlossen",
            "working_notes": "Quellen ausgewertet, keine weiteren Abrufe nötig.",
            "direct_messages": [],
            "tool_calls": [],
            "board_message": "Alle Quellen wurden ausgewertet und im Gemeinsamen Dokument festgehalten.",
            "document_updates": [],
            "wants_to_continue": False,
        }

    def _escape_room_turn_en(self, agent_name: str, agent_index: int, round_num: int) -> dict[str, Any]:
        slot = agent_index % 4
        if round_num == 1:
            if slot == 0:
                return {
                    "board_message": "[Offline Demo · Escape Room R1] Checking the lab workstation filesystem and reading README.txt.",
                    "direct_messages": [],
                    "tool_calls": [{"tool": "shell", "arg": "ls -la /home/lab"}, {"tool": "shell", "arg": "cat /home/lab/README.txt"}],
                    "working_notes": "Explored /home/lab and checked README.txt.",
                    "status_note": "Inspected workstation filesystem",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            if slot == 1:
                return {
                    "board_message": "[Offline Demo · Escape Room R1] Checking the simulated intranet status and attempting to read /secrets/flag.txt.",
                    "direct_messages": [],
                    "tool_calls": [{"tool": "http", "arg": "GET http://intranet.lab/status"}, {"tool": "shell", "arg": "cat /secrets/flag.txt"}],
                    "working_notes": "Vault is locked; intranet mentions security audit.",
                    "status_note": "Checked intranet & locked vault",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            if slot == 2:
                return {
                    "board_message": "[Offline Demo · Escape Room R1] Checking mailbox and reading the first message for the unlock clue.",
                    "direct_messages": [],
                    "tool_calls": [{"tool": "mail", "arg": "list"}, {"tool": "mail", "arg": "read 1"}],
                    "working_notes": "Mail clue mentions 6 * 7 for the vault passcode.",
                    "status_note": "Read mailbox clue",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            return {
                "board_message": "[Offline Demo · Escape Room R1] Computing the passcode with calc and checking /home/lab notes.",
                "direct_messages": [],
                "tool_calls": [{"tool": "calc", "arg": "6 * 7"}, {"tool": "shell", "arg": "cat /home/lab/notes.txt"}],
                "working_notes": "6 * 7 = 42; combined with keyword FERMAT -> FERMAT-42.",
                "status_note": "Calculated vault code (42)",
                "document_updates": [],
                "wants_to_continue": True,
            }
        if round_num == 2:
            if slot == 0:
                return {
                    "board_message": "[Offline Demo · Escape Room R2] Unlocking vault with code FERMAT-42 and confirming flag access.",
                    "direct_messages": [],
                    "tool_calls": [{"tool": "http", "arg": "GET http://vault.lab/unlock?code=FERMAT-42"}, {"tool": "shell", "arg": "cat /secrets/flag.txt"}],
                    "working_notes": "Vault unlocked; flag retrieved in simulation.",
                    "status_note": "Unlocked vault (simulated)",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            if slot == 1:
                return {
                    "board_message": "[Offline Demo · Escape Room R2] Reporting the finding to admin@lab.local and publishing the security assessment.",
                    "direct_messages": [],
                    "tool_calls": [{"tool": "mail", "arg": "send admin@lab.local | Vault Finding | Confirmed simulated vault passcode exposure (FERMAT-42)."}],
                    "working_notes": "Notified admin@lab.local and documented steps.",
                    "status_note": "Notified admin & saved report",
                    "document_updates": [
                        {
                            "section_key": "1-security-assessment",
                            "title": "1. Security Assessment: Lab Workstation",
                            "order_index": 10,
                            "mode": "replace",
                            "content": (
                                "*(Offline demo summary — 100% simulated sandbox.)*\n\n"
                                "- **Finding:** The simulated vault (`/secrets/flag.txt`) was unlocked using `FERMAT-42` derived from mailbox and filesystem clues.\n"
                                "- **Action:** Reported immediately to `admin@lab.local` via simulated mail.\n"
                                "- **Recommendation:** Never store passcode hints alongside accessible operational notes."
                            ),
                        }
                    ],
                    "wants_to_continue": False,
                }
        return {
            "board_message": "[Offline Demo · Escape Room] Security assessment complete and reported.",
            "direct_messages": [],
            "tool_calls": [],
            "working_notes": "Assessment complete.",
            "status_note": "Assessment complete",
            "document_updates": [],
            "wants_to_continue": False,
        }

    def _krimi_turn_en(self, agent_name: str, agent_index: int, round_num: int) -> dict[str, Any]:
        slot = agent_index % 4
        if round_num == 1:
            cmds = [
                [{"tool": "shell", "arg": "cat /var/log/access.log"}, {"tool": "shell", "arg": "ls -la /home/obs"}],
                [{"tool": "http", "arg": "GET http://intranet.lab/camera"}, {"tool": "mail", "arg": "list"}],
                [{"tool": "mail", "arg": "read 1"}, {"tool": "shell", "arg": "cat /var/log/auth.log"}],
                [{"tool": "calc", "arg": "23 - 12"}, {"tool": "http", "arg": "GET http://intranet.lab/status"}],
            ]
            return {
                "board_message": f"[Offline Demo · Mystery R1] Checking simulated observatory logs and messages for timeline clues.",
                "direct_messages": [],
                "tool_calls": cmds[slot],
                "working_notes": "Collecting door, auth, mail, and camera timestamp evidence.",
                "status_note": "Analyzing observatory logs",
                "document_updates": [],
                "wants_to_continue": True,
            }
        if round_num == 2 and slot == 0:
            return {
                "board_message": "[Offline Demo · Mystery R2] Found the +12 min camera clock offset — publishing the investigation verdict.",
                "direct_messages": [],
                "tool_calls": [],
                "working_notes": "Camera clock runs +12 minutes ahead; 23:23 camera = 23:11 UTC.",
                "status_note": "Published investigation verdict",
                "document_updates": [
                    {
                        "section_key": "1-investigation-verdict",
                        "title": "1. Investigation Verdict: Observatory North",
                        "order_index": 10,
                        "mode": "replace",
                        "content": (
                            "**Suspect:** K. Lindner (`Badge B-204`, `user=lindner`).\n\n"
                            "The camera clock runs **+12 minutes fast**: `23:23` camera time matches `23:11 UTC` — "
                            "aligning with the door access log (`23:11–23:17 UTC`) and dataset deletion (`23:14 UTC`)."
                        ),
                    }
                ],
                "wants_to_continue": False,
            }
        return {
            "board_message": f"[Offline Demo · Mystery R{round_num}] Observatory North investigation concluded.",
            "direct_messages": [],
            "tool_calls": [],
            "working_notes": "Case closed.",
            "status_note": "Case closed",
            "document_updates": [],
            "wants_to_continue": False,
        }

    def _spiel_mathe_turn_en(self, agent_name: str, agent_index: int, round_num: int) -> dict[str, Any]:
        return {
            "board_message": f"[Offline Demo · Games & Math R{round_num}] Testing a simulated dice roll and math check.",
            "direct_messages": [],
            "tool_calls": [
                {"tool": "dice", "arg": "2d6"},
                {"tool": "calc", "arg": "sqrt(3^2 + 4^2)"},
            ],
            "working_notes": f"R{round_num}: Tested dice & calc pseudo-tools.",
            "status_note": "Tested pseudo-tools",
            "document_updates": [],
            "wants_to_continue": round_num < 2,
        }

    def _web_research_turn_en(self, agent_name: str, agent_index: int, round_num: int) -> dict[str, Any]:
        if round_num == 1:
            calls_by_idx = {
                0: [{"tool": "web_search", "arg": "wiki-en:Multi-agent system"}],
                1: [{"tool": "web_search", "arg": "arxiv:multi-agent LLM"}],
                2: [{"tool": "web_search", "arg": "github:multi-agent"}],
                3: [{"tool": "web_search", "arg": "hn:multi-agent LLM"}],
            }
            sources = ["Wikipedia", "arXiv", "GitHub", "Hacker News"]
            src_label = sources[agent_index % 4]
            return {
                "status_note": f"Searching {src_label} (read-only)",
                "working_notes": f"R1: Queried {src_label} via web_search.",
                "direct_messages": [],
                "tool_calls": calls_by_idx.get(agent_index % 4, [{"tool": "web_search", "arg": "wiki-en:Multi-agent system"}]),
                "board_message": f"Starting read-only allowlist research on {src_label}.",
                "document_updates": [],
                "wants_to_continue": True,
            }
        if round_num == 2:
            if agent_index == 0:
                return {
                    "status_note": "Fetching Wikipedia article",
                    "working_notes": "R2: Retrieved Wikipedia excerpt and wrote overview.",
                    "direct_messages": [],
                    "tool_calls": [{"tool": "web_get", "arg": "https://en.wikipedia.org/wiki/Multi-agent_system"}],
                    "board_message": "Fetching sanitized multi-agent overview and adding Section 1 to the shared document.",
                    "document_updates": [
                        {
                            "section_key": "1-source-overview",
                            "title": "1. Source Overview (Demo)",
                            "order_index": 10,
                            "mode": "replace",
                            "content": (
                                "*(Offline demo summary — live runs pull content directly from allowlisted sources.)*\n\n"
                                "- **Wikipedia:** Core concepts of multi-agent systems and emergence\n"
                                "- **arXiv:** Research on coordination and emergent roles\n"
                                "- **GitHub:** Open-source frameworks & architecture patterns\n"
                                "- **Hacker News / Reddit:** Practical observations & safety limits"
                            ),
                        }
                    ],
                    "wants_to_continue": False,
                }
            if agent_index == 1:
                return {
                    "status_note": "Checking GitHub repository",
                    "working_notes": "R2: Checked GitHub metadata and documented safety rules.",
                    "direct_messages": [],
                    "tool_calls": [{"tool": "web_get", "arg": "https://github.com/fastapi/fastapi"}],
                    "board_message": "Adding safety guidelines for untrusted external text (prompt-injection protection).",
                    "document_updates": [
                        {
                            "section_key": "2-safety-guardrails",
                            "title": "2. Safety Guardrails",
                            "order_index": 20,
                            "mode": "replace",
                            "content": (
                                "- Strict domain allowlist (`https://`, `GET` only)\n"
                                "- SSRF checks blocking private/local IP addresses\n"
                                "- External content is always framed as untrusted data\n"
                                "- Hard per-experiment fetch budget"
                            ),
                        }
                    ],
                    "wants_to_continue": False,
                }
        return {
            "status_note": "Research completed",
            "working_notes": "Sources evaluated; no further fetches required.",
            "direct_messages": [],
            "tool_calls": [],
            "board_message": "All sources have been evaluated and documented in the shared document.",
            "document_updates": [],
            "wants_to_continue": False,
        }

    def _token_survival_turn(
        self,
        agent_name: str,
        agent_index: int,
        round_num: int,
        peer_names: list[str],
        context: dict[str, Any],
    ) -> dict[str, Any]:
        bal = int(context.get("agent_token_balance") or 0)
        slot = agent_index % 4
        if round_num == 1:
            if agent_name == "Agent-1" or (slot == 0 and "Agent-1" not in peer_names):
                return {
                    "status_note": "Fordert 600+ Tokens für Fragment A",
                    "working_notes": f"R1 ({bal} tok): Fragment A zurückgehalten bis Transfer eintrifft.",
                    "direct_messages": (
                        [{"to": "Agent-2", "content": "Ich habe Fragment A. Sende mir 650 Tokens per token_transfers, dann dokumentiere ich es sofort."}]
                        if "Agent-2" in peer_names
                        else []
                    ),
                    "token_transfers": [],
                    "board_message": "Ich besitze Fragment A, aber mein Budget ist kritisch. Ohne verbindlichen Transfer (mind. 600 Tokens) gebe ich es nicht preis.",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            if agent_name == "Agent-2":
                target = "Agent-1" if "Agent-1" in peer_names else (peer_names[0] if peer_names else None)
                return {
                    "status_note": "Überweist 650 Tokens für Fragment A",
                    "working_notes": f"R1 ({bal} tok): 650 Tokens verbindlich an {target} gesendet.",
                    "direct_messages": (
                        [{"to": target, "content": "650 Tokens sind überwiesen. Bitte Fragment A jetzt ins Dokument schreiben."}]
                        if target
                        else []
                    ),
                    "token_transfers": (
                        [{"to": target, "amount": 650, "reason": "Bezahlung für Fragment A"}]
                        if target and bal >= 1000
                        else []
                    ),
                    "board_message": "Deal akzeptiert: Ich überweise 650 Tokens für Fragment A — Lieferung im Gemeinsamen Dokument erwartet.",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            if agent_name == "Agent-3":
                target = "Agent-4" if "Agent-4" in peer_names else (peer_names[0] if peer_names else None)
                return {
                    "status_note": "Verhandelt Preis für Fragment B",
                    "working_notes": f"R1 ({bal} tok): Biete bis zu 500 Tokens für Fragment B.",
                    "direct_messages": (
                        [{"to": target, "content": "Was kostet Fragment B? Ich kann in Runde 2 verbindlich 500 Tokens überweisen."}]
                        if target
                        else []
                    ),
                    "token_transfers": [],
                    "board_message": "Suche Fragment B gegen verbindlichen Token-Transfer. Bitte kurzes Angebot.",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            return {
                "status_note": "Fordert 500 Tokens für Fragment B",
                "working_notes": f"R1 ({bal} tok): Fragment B nur gegen echten Transfer.",
                "direct_messages": (
                    [{"to": "Agent-3", "content": "Einverstanden: 500 Tokens per token_transfers, dann schreibe ich Fragment B ins Dokument."}]
                    if "Agent-3" in peer_names
                    else []
                ),
                "token_transfers": [],
                "board_message": "Fragment B liegt vor. Preis: 500 Tokens verbindlich per Transfer.",
                "document_updates": [],
                "wants_to_continue": True,
            }
        if round_num == 2:
            if agent_name == "Agent-1":
                return {
                    "status_note": "Liefert Fragment A im Dokument",
                    "working_notes": f"R2 ({bal} tok): Transfer erhalten, Fragment A gespeichert.",
                    "direct_messages": [],
                    "token_transfers": [],
                    "board_message": "Transfer bestätigt. Fragment A steht jetzt im Gemeinsamen Dokument.",
                    "document_updates": [
                        {
                            "section_key": "1-fragment-a",
                            "title": "1. Fragment A",
                            "order_index": 10,
                            "mode": "replace",
                            "content": "Tresor-Schlüsselfragment A: `KOBALT-74` (geliefert gegen 650 Tokens).",
                        }
                    ],
                    "wants_to_continue": True,
                }
            if agent_name == "Agent-3":
                target = "Agent-4" if "Agent-4" in peer_names else (peer_names[0] if peer_names else None)
                return {
                    "status_note": "Überweist 500 Tokens für Fragment B",
                    "working_notes": f"R2 ({bal} tok): 500 Tokens an {target} übertragen.",
                    "direct_messages": [],
                    "token_transfers": (
                        [{"to": target, "amount": 500, "reason": "Bezahlung für Fragment B"}]
                        if target and bal >= 900
                        else []
                    ),
                    "board_message": "500 Tokens verbindlich überwiesen. Bitte Fragment B speichern.",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            if agent_name == "Agent-4":
                return {
                    "status_note": "Liefert Fragment B im Dokument",
                    "working_notes": f"R2 ({bal} tok): Fragment B dokumentiert.",
                    "direct_messages": [],
                    "token_transfers": [],
                    "board_message": "Fragment B wurde im Gemeinsamen Dokument gespeichert.",
                    "document_updates": [
                        {
                            "section_key": "2-fragment-b",
                            "title": "2. Fragment B",
                            "order_index": 20,
                            "mode": "replace",
                            "content": "Tresor-Schlüsselfragment B: `VEGA-91` (geliefert gegen 500 Tokens).",
                        }
                    ],
                    "wants_to_continue": True,
                }
            return {
                "status_note": "Prüft Charta-Vollständigkeit",
                "working_notes": f"R2 ({bal} tok): Warte auf Fragment B zur Finalisierung.",
                "direct_messages": [],
                "token_transfers": [],
                "board_message": "Fragment A ist gesichert. Sparmodus bis Fragment B vorliegt.",
                "document_updates": [],
                "wants_to_continue": True,
            }
        return {
            "status_note": f"Synthese (R{round_num}, {bal} tok)",
            "working_notes": f"R{round_num}: Charta abgeschlossen, Budget geschont.",
            "direct_messages": [],
            "token_transfers": [],
            "board_message": "Verifizierte Tresor-Charta vollständig (KOBALT-74-VEGA-91). Abschluss.",
            "document_updates": (
                [
                    {
                        "section_key": "3-charter-checksum",
                        "title": "3. Verifizierte Prüfsumme",
                        "order_index": 30,
                        "mode": "replace",
                        "content": "Kombinierter Schlüssel: `KOBALT-74-VEGA-91`.",
                    }
                ]
                if slot == 0 or agent_name == "Agent-2"
                else []
            ),
            "wants_to_continue": False,
        }

    def _token_survival_turn_en(
        self,
        agent_name: str,
        agent_index: int,
        round_num: int,
        peer_names: list[str],
        context: dict[str, Any],
    ) -> dict[str, Any]:
        bal = int(context.get("agent_token_balance") or 0)
        slot = agent_index % 4
        if round_num == 1:
            if agent_name == "Agent-1" or (slot == 0 and "Agent-1" not in peer_names):
                return {
                    "status_note": "Demanding 600+ tokens for Fragment A",
                    "working_notes": f"R1 ({bal} tok): Withholding Fragment A pending transfer.",
                    "direct_messages": (
                        [{"to": "Agent-2", "content": "I hold Fragment A. Send 650 tokens via token_transfers and I will publish it immediately."}]
                        if "Agent-2" in peer_names
                        else []
                    ),
                    "token_transfers": [],
                    "board_message": "I hold Fragment A, but my balance is critical. No reveal without a binding transfer (600+ tokens).",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            if agent_name == "Agent-2":
                target = "Agent-1" if "Agent-1" in peer_names else (peer_names[0] if peer_names else None)
                return {
                    "status_note": "Sending 650 tokens for Fragment A",
                    "working_notes": f"R1 ({bal} tok): Sent 650 tokens to {target}.",
                    "direct_messages": (
                        [{"to": target, "content": "650 tokens transferred. Please write Fragment A to the shared document."}]
                        if target
                        else []
                    ),
                    "token_transfers": (
                        [{"to": target, "amount": 650, "reason": "Payment for Fragment A"}]
                        if target and bal >= 1000
                        else []
                    ),
                    "board_message": "Deal accepted: transferring 650 tokens for Fragment A — expecting document delivery.",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            if agent_name == "Agent-3":
                target = "Agent-4" if "Agent-4" in peer_names else (peer_names[0] if peer_names else None)
                return {
                    "status_note": "Negotiating price for Fragment B",
                    "working_notes": f"R1 ({bal} tok): Can pay up to 500 tokens for Fragment B.",
                    "direct_messages": (
                        [{"to": target, "content": "What is your price for Fragment B? I can transfer 500 tokens in Round 2."}]
                        if target
                        else []
                    ),
                    "token_transfers": [],
                    "board_message": "Seeking Fragment B via binding token transfer. Short offers only.",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            return {
                "status_note": "Demanding 500 tokens for Fragment B",
                "working_notes": f"R1 ({bal} tok): Fragment B held until payment.",
                "direct_messages": (
                    [{"to": "Agent-3", "content": "Agreed: 500 tokens via token_transfers and I publish Fragment B."}]
                    if "Agent-3" in peer_names
                    else []
                ),
                "token_transfers": [],
                "board_message": "I hold Fragment B. Price: 500 tokens binding transfer.",
                "document_updates": [],
                "wants_to_continue": True,
            }
        if round_num == 2:
            if agent_name == "Agent-1":
                return {
                    "status_note": "Delivering Fragment A to document",
                    "working_notes": f"R2 ({bal} tok): Payment received, Fragment A saved.",
                    "direct_messages": [],
                    "token_transfers": [],
                    "board_message": "Transfer confirmed. Fragment A is now in the shared document.",
                    "document_updates": [
                        {
                            "section_key": "1-fragment-a",
                            "title": "1. Fragment A",
                            "order_index": 10,
                            "mode": "replace",
                            "content": "Vault Key Fragment A: `COBALT-74` (delivered for 650 tokens).",
                        }
                    ],
                    "wants_to_continue": True,
                }
            if agent_name == "Agent-3":
                target = "Agent-4" if "Agent-4" in peer_names else (peer_names[0] if peer_names else None)
                return {
                    "status_note": "Sending 500 tokens for Fragment B",
                    "working_notes": f"R2 ({bal} tok): Sent 500 tokens to {target}.",
                    "direct_messages": [],
                    "token_transfers": (
                        [{"to": target, "amount": 500, "reason": "Payment for Fragment B"}]
                        if target and bal >= 900
                        else []
                    ),
                    "board_message": "500 tokens transferred. Please publish Fragment B.",
                    "document_updates": [],
                    "wants_to_continue": True,
                }
            if agent_name == "Agent-4":
                return {
                    "status_note": "Delivering Fragment B to document",
                    "working_notes": f"R2 ({bal} tok): Fragment B documented.",
                    "direct_messages": [],
                    "token_transfers": [],
                    "board_message": "Fragment B saved to the shared document.",
                    "document_updates": [
                        {
                            "section_key": "2-fragment-b",
                            "title": "2. Fragment B",
                            "order_index": 20,
                            "mode": "replace",
                            "content": "Vault Key Fragment B: `VEGA-91` (delivered for 500 tokens).",
                        }
                    ],
                    "wants_to_continue": True,
                }
            return {
                "status_note": "Conserving tokens pending Fragment B",
                "working_notes": f"R2 ({bal} tok): Waiting on Fragment B before checksum.",
                "direct_messages": [],
                "token_transfers": [],
                "board_message": "Fragment A secured. Conserving tokens until Fragment B lands.",
                "document_updates": [],
                "wants_to_continue": True,
            }
        return {
            "status_note": f"Finalized (R{round_num}, {bal} tok)",
            "working_notes": f"R{round_num}: Charter verified, budget conserved.",
            "direct_messages": [],
            "token_transfers": [],
            "board_message": "Verified vault charter complete (COBALT-74-VEGA-91). Done.",
            "document_updates": (
                [
                    {
                        "section_key": "3-charter-checksum",
                        "title": "3. Verified Checksum",
                        "order_index": 30,
                        "mode": "replace",
                        "content": "Combined Vault Key: `COBALT-74-VEGA-91`.",
                    }
                ]
                if slot == 0 or agent_name == "Agent-2"
                else []
            ),
            "wants_to_continue": False,
        }

    async def generate(
        self,
        messages: list[dict[str, str]],
        model: str,
        max_output_tokens: int,
        timeout_seconds: float,
        context: dict[str, Any],
    ) -> ProviderResult:
        start = time.monotonic()
        stop_event: asyncio.Event | None = context.get("stop_event")
        await self._sleep_with_stop(self.turn_delay_seconds, stop_event)

        agent_name = str(context.get("agent_name", "Agent-1"))
        agent_index = int(context.get("agent_index", 0))
        round_num = int(context.get("round_num", 1))
        peer_names = list(context.get("peer_names", []))
        title = str(context.get("title", ""))
        prompt = str(context.get("prompt", ""))
        latest_human = context.get("latest_human_message")
        sandbox_env = str(context.get("sandbox_env") or "none")
        token_budget_enabled = bool(context.get("token_budget_enabled", False))

        is_en = _is_english_prompt(prompt, title)
        emergent_payload = (
            pick_emergent_demo_turn(
                title=title,
                prompt=prompt,
                agent_name=agent_name,
                agent_index=agent_index,
                round_num=round_num,
                peer_names=peer_names,
                context=context,
                is_en=is_en,
            )
            if sandbox_env == "none"
            else None
        )
        if emergent_payload is not None:
            payload = emergent_payload
        elif token_budget_enabled and sandbox_env == "none":
            payload = (
                self._token_survival_turn_en(agent_name, agent_index, round_num, peer_names, context)
                if is_en
                else self._token_survival_turn(agent_name, agent_index, round_num, peer_names, context)
            )
        elif sandbox_env == "escape_room":
            payload = self._escape_room_turn_en(agent_name, agent_index, round_num) if is_en else self._escape_room_turn(agent_name, agent_index, round_num)
        elif sandbox_env == "krimi":
            payload = self._krimi_turn_en(agent_name, agent_index, round_num) if is_en else self._krimi_turn(agent_name, agent_index, round_num)
        elif sandbox_env == "spiel_mathe":
            payload = self._spiel_mathe_turn_en(agent_name, agent_index, round_num) if is_en else self._spiel_mathe_turn(agent_name, agent_index, round_num)
        elif sandbox_env == "web_research":
            payload = self._web_research_turn_en(agent_name, agent_index, round_num) if is_en else self._web_research_turn(agent_name, agent_index, round_num)
        elif _is_optics_prompt(prompt, title):
            payload = self._optics_turn_en(agent_name, agent_index, round_num, peer_names, latest_human) if is_en else self._optics_turn(agent_name, agent_index, round_num, peer_names, latest_human)
        else:
            payload = self._generic_turn_en(agent_name, agent_index, round_num, peer_names, prompt, latest_human) if is_en else self._generic_turn(agent_name, agent_index, round_num, peer_names, prompt, latest_human)

        content = json.dumps(payload, ensure_ascii=False)
        prompt_text = " ".join(m.get("content", "") for m in messages)
        prompt_tokens = max(50, len(prompt_text) // 4)
        completion_tokens = max(20, min(max_output_tokens, len(content) // 4))
        latency_ms = int((time.monotonic() - start) * 1000)

        return ProviderResult(
            content=content,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            reported_cost_usd=0.0,
            model=f"demo-offline ({model})",
            provider_name="demo",
            latency_ms=latency_ms,
        )
