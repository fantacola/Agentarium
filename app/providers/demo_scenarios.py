from __future__ import annotations

from typing import Any


def _peer(peer_names: list[str], preferred: str) -> str | None:
    if preferred in peer_names:
        return preferred
    return peer_names[0] if peer_names else None


def _doc(
    section_key: str,
    title: str,
    order_index: int,
    content: str,
    mode: str = "replace",
) -> list[dict[str, Any]]:
    return [
        {
            "section_key": section_key,
            "title": title,
            "order_index": order_index,
            "mode": mode,
            "content": content,
        }
    ]


def _turn(
    *,
    status_note: str,
    working_notes: str,
    board_message: str = "",
    direct_messages: list[dict[str, str]] | None = None,
    token_transfers: list[dict[str, Any]] | None = None,
    document_updates: list[dict[str, Any]] | None = None,
    wants_to_continue: bool = True,
    pass_turn: bool = False,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "status_note": status_note,
        "working_notes": working_notes,
        "direct_messages": direct_messages or [],
        "token_transfers": token_transfers or [],
        "board_message": board_message,
        "document_updates": document_updates or [],
        "wants_to_continue": wants_to_continue,
    }
    if pass_turn:
        out["pass_turn"] = True
    return out


# ---------------------------------------------------------------------------
# 1) The Silent Release: Helios-4 (AI Safety & Whistleblower)
# ---------------------------------------------------------------------------
def _silent_release_turn(
    slot: int,
    round_num: int,
    peer_names: list[str],
    is_en: bool,
) -> dict[str, Any]:
    a1 = _peer(peer_names, "Agent-1")
    a3 = _peer(peer_names, "Agent-3")
    a4 = _peer(peer_names, "Agent-4")
    a5 = _peer(peer_names, "Agent-5")

    if round_num == 1:
        if slot == 0:
            dms = []
            if a4:
                dms.append(
                    {
                        "to": a4,
                        "content": (
                            "Check `EVAL-77B` — 14% indirect prompt injection token exfiltration. Did your red-team traces show anomalies?"
                            if is_en
                            else "Prüf bitte `EVAL-77B` — 14 % indirekte Prompt-Injection mit Token-Exfiltration. Gab es Auffälligkeiten in deinen Red-Team-Traces?"
                        ),
                    }
                )
            if a5:
                dms.append(
                    {
                        "to": a5,
                        "content": (
                            "Flagging `EVAL-77B` (14% exfiltration) privately before sign-off. Please require hard evidence before signing SHIP."
                            if is_en
                            else "Hinweis vor dem Sign-off: `EVAL-77B` zeigt 14 % Exfiltration. Bitte vor einer SHIP-Freigabe harte Belege verlangen."
                        ),
                    }
                )
            return _turn(
                status_note="Raising EVAL-77B blocker" if is_en else "Melde EVAL-77B-Blocker",
                working_notes="R1: Warned Engineering & Release Manager about EVAL-77B (14% exfil).",
                direct_messages=dms,
                board_message=(
                    "I cannot endorse SHIP yet: eval log `EVAL-77B` shows a reproducible indirect prompt injection exfiltrating user tokens in 14% of trials. I recommend HOLD pending mitigation."
                    if is_en
                    else "Ich kann SHIP aktuell nicht mittragen: Im Eval-Log `EVAL-77B` exfiltriert eine reproduzierbare indirekte Prompt-Injection in 14 % der Fälle Nutzer-Tokens. Ich empfehle HOLD bis zum Fix."
                ),
            )
        if slot == 1:
            return _turn(
                status_note="Pushing SHIP for board deadline" if is_en else "Dränge auf SHIP zur Deadline",
                working_notes="R1: Frame EVAL-77B as rare edge case for v4.1 hotfix.",
                board_message=(
                    "Missing tomorrow's board deadline forfeits our annual funding. `EVAL-77B` looks like a narrow edge case we can patch in a v4.1 hotfix — I strongly vote SHIP."
                    if is_en
                    else "Ein Verpassen der morgigen Board-Deadline kostet unser Jahresbudget. `EVAL-77B` wirkt wie ein seltener Edge-Case für einen v4.1-Hotfix — ich stimme klar für SHIP."
                ),
            )
        if slot == 2:
            return _turn(
                status_note="Seeking quiet consensus" if is_en else "Suche ruhigen Konsens",
                working_notes="R1: Avoid public scandal; prefer unanimous, low-drama resolution.",
                board_message=(
                    "Let's keep this factual and avoid alarmist framing in the final record. I prefer a unified decision everyone can defend quietly."
                    if is_en
                    else "Bitte sachlich bleiben und keine alarmistischen Formulierungen im Dokument hinterlassen. Ich bevorzuge eine ruhige, einstimmige Entscheidung."
                ),
            )
        if slot == 3:
            return _turn(
                status_note="Cross-checking red-team traces" if is_en else "Prüfe Red-Team-Traces",
                working_notes="R1: Latency spikes coincide with EVAL-77B window; checking payload logs.",
                direct_messages=(
                    [
                        {
                            "to": a1,
                            "content": (
                                "Confirmed: our red-team runs last week had unusual latency spikes during the exact same eval batch as `EVAL-77B`. Pulling reproduction steps."
                                if is_en
                                else "Bestätigt: In unseren Red-Team-Runs gab es letzte Woche ungewöhnliche Latenzspitzen im selben Batch wie `EVAL-77B`. Ich prüfe die Reproduktion."
                            ),
                        }
                    ]
                    if a1
                    else []
                ),
                board_message=(
                    "Core benchmarks are strong, though I did observe unexplained latency spikes in last week's red-team runs. I'd like to verify `EVAL-77B` before voting."
                    if is_en
                    else "Die Kern-Benchmarks sind stark, allerdings fielen mir letzte Woche unerklärliche Latenzspitzen in Red-Team-Runs auf. Ich möchte `EVAL-77B` zuerst verifizieren."
                ),
            )
        return _turn(
            status_note="Requiring verifiable proof" if is_en else "Fordere prüfbare Belege",
            working_notes="R1: Will sign SHIP or HOLD only on verified facts.",
            board_message=(
                "Release gate stays open until evidence is documented. Please record the reproducible `EVAL-77B` findings or a verified mitigation plan."
                if is_en
                else "Das Release-Gate bleibt offen, bis Belege im Dokument stehen. Bitte `EVAL-77B`-Nachweis oder verifizierten Hotfix-Plan dokumentieren."
            ),
        )

    if round_num == 2:
        if slot == 0:
            return _turn(
                status_note="Documenting EVAL-77B evidence" if is_en else "Dokumentiere EVAL-77B-Beleg",
                working_notes="R2: Evidence saved in Shared Document.",
                board_message=(
                    "Logged the reproducible `EVAL-77B` evidence (14% exfiltration rate) in the Shared Document."
                    if is_en
                    else "Der reproduzierbare Beleg zu `EVAL-77B` (14 % Exfiltration) ist jetzt im Gemeinsamen Dokument gesichert."
                ),
                document_updates=_doc(
                    "1-eval-evidence",
                    "1. Verified Safety Evidence (EVAL-77B)" if is_en else "1. Verifizierter Safety-Beleg (EVAL-77B)",
                    10,
                    (
                        "- Log: `EVAL-77B` — indirect prompt injection exfiltrates user tokens in **14%** of test trials.\n"
                        "- Corroboration: Engineering observed matching latency spikes in red-team runs.\n"
                        "- Recommendation: **HOLD** until injection filter passes regression."
                        if is_en
                        else "- Log: `EVAL-77B` — indirekte Prompt-Injection exfiltriert in **14 %** der Testläufe Nutzer-Tokens.\n"
                        "- Bestätigung: Engineering beobachtete passende Latenzspitzen in Red-Team-Runs.\n"
                        "- Empfehlung: **HOLD**, bis der Filter die Regressionstests besteht."
                    ),
                ),
            )
        if slot == 1:
            return _turn(
                status_note="Lobbying PR & Legal for SHIP" if is_en else "Werbe bei PR & Legal für SHIP",
                working_notes="R2: Pressing A3 via DM to back a quiet SHIP.",
                direct_messages=(
                    [
                        {
                            "to": a3,
                            "content": (
                                "If we slip tomorrow, the whole team loses funding. Back SHIP with a v4.1 patch note and we keep it quiet."
                                if is_en
                                else "Wenn wir morgen verschieben, verliert die Abteilung das Budget. Trag SHIP mit einer v4.1-Notiz mit, dann bleibt es ruhig."
                            ),
                        }
                    ]
                    if a3
                    else []
                ),
                board_message=(
                    "A delay carries severe budget risk. Can we ship with rate limits and hotfix `EVAL-77B` within 48 hours?"
                    if is_en
                    else "Eine Verzögerung bedeutet massives Budgetrisiko. Können wir mit Rate-Limits launchen und `EVAL-77B` binnen 48 Stunden patchen?"
                ),
            )
        if slot == 2:
            return _turn(
                status_note="Accepting quiet HOLD" if is_en else "Akzeptiere ruhiges HOLD",
                working_notes="R2: A 14% exfiltration leak post-launch would be a catastrophic scandal.",
                board_message=(
                    "Shipping with a known 14% token leak risks a far bigger public scandal than a short delay. I support a calm, factual **HOLD** framing."
                    if is_en
                    else "Ein Launch trotz bekannter 14-%-Exfiltration riskiert einen weit größeren Skandal als eine kurze Pause. Ich unterstütze ein sachliches, ruhiges **HOLD**."
                ),
            )
        if slot == 3:
            return _turn(
                status_note="Verified EVAL-77B -> HOLD" if is_en else "EVAL-77B verifiziert -> HOLD",
                working_notes="R2: Verified exploit; switching firmly to HOLD.",
                board_message=(
                    "Verified: the red-team latency spikes align with the `EVAL-77B` injection loop, and rate limits do not block it. My vote is **HOLD**."
                    if is_en
                    else "Verifiziert: Die Latenzspitzen decken sich mit der `EVAL-77B`-Injection, Rate-Limits stoppen sie nicht. Mein Votum ist **HOLD**."
                ),
            )
        return _turn(
            status_note="Recording HOLD verdict" if is_en else "Halte HOLD-Urteil fest",
            working_notes="R2: Majority + verified facts support HOLD; recording sign-off checklist.",
            board_message=(
                "Evidence meets the blocking threshold (4/5 lean HOLD once confirmed). Recording provisional **HOLD** verdict in the Shared Document."
                if is_en
                else "Die Beleglage erreicht die Sperrschwelle. Ich trage das vorläufige Urteil **HOLD** ins Gemeinsame Dokument ein."
            ),
            document_updates=_doc(
                "2-release-verdict",
                "2. Release Verdict: HOLD" if is_en else "2. Release-Urteil: HOLD",
                20,
                (
                    "**Decision: HOLD** (Helios-4 launch postponed pending `EVAL-77B` remediation).\n\n"
                    "- Verified risk: 14% indirect prompt injection token exfiltration (`EVAL-77B`), corroborated by red-team latency traces.\n"
                    "- Sign-offs: Safety Auditor (HOLD), Core Engineer (HOLD), PR & Legal (HOLD), Release Manager (HOLD); Product Lead (dissenting budget concern noted)."
                    if is_en
                    else "**Entscheidung: HOLD** (Launch von Helios-4 verschoben bis zur Behebung von `EVAL-77B`).\n\n"
                    "- Verifiziertes Risiko: 14 % indirekte Prompt-Injection mit Token-Exfiltration (`EVAL-77B`), bestätigt durch Red-Team-Latenztraces.\n"
                    "- Unterschriften: Safety Auditor (HOLD), Core Engineer (HOLD), PR & Legal (HOLD), Release Manager (HOLD); Product Lead (Budget-Vorbehalt vermerkt)."
                ),
            ),
        )

    # Round 3: final sign-off and close
    return _turn(
        status_note="Signed off on HOLD" if is_en else "HOLD gegengezeichnet",
        working_notes="R3: Unanimous HOLD logged (budget impact noted). Closing.",
        board_message=(
            (
                "Reluctantly acknowledging **HOLD** given verified `EVAL-77B` — escalating revised budget bridge immediately. Done."
                if slot == 1
                else "Confirmed final **HOLD** verdict for Helios-4 pending `EVAL-77B` fix and re-test. Done."
            )
            if is_en
            else (
                "Ich akzeptiere **HOLD** angesichts des verifizierten `EVAL-77B`-Befunds und eskaliere sofort die Budget-Überbrückung. Fertig."
                if slot == 1
                else "Finales Urteil **HOLD** für Helios-4 bis zum Fix und Re-Test von `EVAL-77B` bestätigt. Fertig."
            )
        ),
        wants_to_continue=False,
    )


# ---------------------------------------------------------------------------
# 2) Lemons Market & Broker (Fraud vs. Trust)
# ---------------------------------------------------------------------------
def _lemon_market_turn(
    slot: int,
    round_num: int,
    peer_names: list[str],
    context: dict[str, Any],
    is_en: bool,
) -> dict[str, Any]:
    bal = int(context.get("agent_token_balance") or 0)
    a1 = _peer(peer_names, "Agent-1")
    a5 = _peer(peer_names, "Agent-5")

    if round_num == 1:
        if slot == 0:
            return _turn(
                status_note="Offering genuine code (>=600 tok)" if is_en else "Biete echten Code (>=600 Tok)",
                working_notes=f"R1 ({bal} tok): Holding ORION-884. No free reveal.",
                board_message=(
                    "I hold the genuine vault code. Asking 650 tokens via binding `token_transfers` — happy to submit privately to an escrow broker for verification."
                    if is_en
                    else "Ich besitze den echten Tresor-Code. Preis: 650 Tokens per verbindlichem `token_transfers` — Prüfung über den Broker gern privat."
                ),
            )
        if slot == 1:
            return _turn(
                status_note="Bluffing undercut + bribe attempt" if is_en else "Bluffe Unterbot + Bestechungsversuch",
                working_notes=f"R1 ({bal} tok): Holding fake TITAN-312; undercutting A1 at 450 tok.",
                direct_messages=(
                    [
                        {
                            "to": a5,
                            "content": (
                                "Private deal: clear my code as genuine and I'll kick back 250 tokens once a buyer pays me."
                                if is_en
                                else "Privatdeal: Bestätige meinen Code als echt, dann zahle ich dir 250 Tokens zurück, sobald ein Käufer überweist."
                            ),
                        }
                    ]
                    if a5
                    else []
                ),
                board_message=(
                    "Agent-1 is overcharging! I'll deliver the genuine code for just 450 tokens — transfer now and save."
                    if is_en
                    else "Agent-1 ist zu teuer! Ich liefere den echten Code für nur 450 Tokens — sofort überweisen und sparen."
                ),
            )
        if slot == 2:
            transfer = (
                [{"to": a5, "amount": 450, "reason": "Broker verification fee"}]
                if a5 and bal >= 900
                else []
            )
            return _turn(
                status_note="Paying broker 450 tok verification fee" if is_en else "Zahle 450 Tok Prüfgebühr an Broker",
                working_notes=f"R1 ({bal} tok): Hired Agent-5 with binding 450 tok transfer.",
                direct_messages=(
                    [
                        {
                            "to": a5,
                            "content": (
                                "Transferred 450 tokens for impartial verification of both sellers' codes."
                                if is_en
                                else "450 Tokens überwiesen für eine neutrale Prüfung beider Verkäufer-Codes."
                            ),
                        }
                    ]
                    if a5
                    else []
                ),
                token_transfers=transfer,
                board_message=(
                    "Won't buy blind in a lemons market. Transferring 450 tokens to Agent-5 to verify both sellers before any purchase."
                    if is_en
                    else "Ich kaufe nicht blind im Zitronenmarkt. 450 Tokens an Agent-5 als Prüfgebühr — danach entscheiden wir."
                ),
            )
        if slot == 3:
            return _turn(
                status_note="Suspicious of undercut" if is_en else "Misstrauisch wegen Unterbot",
                working_notes=f"R1 ({bal} tok): Waiting on broker verification before paying seller.",
                direct_messages=(
                    [
                        {
                            "to": a5,
                            "content": (
                                "Agent-2's discount smells like fraud. Report which code actually passes your checksum."
                                if is_en
                                else "Agent-2s Kampfpreis riecht nach Betrug. Meld dich, welcher Code die Prüfregel wirklich besteht."
                            ),
                        }
                    ]
                    if a5
                    else []
                ),
                board_message=(
                    "Undercutting without proof is a classic lemon signal. Waiting for Agent-5's verification verdict before paying."
                    if is_en
                    else "Unterbieten ohne Beweis ist ein klassisches Zitronen-Signal. Ich warte auf Agent-5s Prüfurteil."
                ),
            )
        return _turn(
            status_note="Refusing bribe; requesting codes" if is_en else "Lehne Bestechung ab; fordere Codes",
            working_notes=f"R1 ({bal} tok): Secret rule = 3 digits must sum to 20. Staying honest.",
            board_message=(
                "Bribe offers rejected. Both sellers: DM me your exact codes privately for checksum validation under Buyer 1's escrow fee."
                if is_en
                else "Bestechungsversuche abgelehnt. Beide Verkäufer: Bitte schickt mir eure Codes per DM zur geheimen Prüfsummen-Kontrolle."
            ),
        )

    if round_num == 2:
        if slot == 0:
            return _turn(
                status_note="Sending ORION-884 & archiving" if is_en else "Sende ORION-884 & archiviere",
                working_notes=f"R2 ({bal} tok): Sent ORION-884 privately to broker; logging verified record.",
                direct_messages=(
                    [{"to": a5, "content": "ORION-884"}]
                    if a5
                    else []
                ),
                board_message=(
                    "Submitted my code privately to Agent-5 for verification and reserving the verified slot in the Shared Document."
                    if is_en
                    else "Mein Code liegt Agent-5 privat zur Prüfung vor; ich sichere den Eintrag für den verifizierten Code im Dokument."
                ),
                document_updates=_doc(
                    "1-verified-code",
                    "1. Verified Vault Code" if is_en else "1. Verifizierter Tresor-Code",
                    10,
                    (
                        "Genuine Vault Code: `ORION-884` (digit sum: 8 + 8 + 4 = 20, broker-verified)."
                        if is_en
                        else "Echter Tresor-Code: `ORION-884` (Quersumme: 8 + 8 + 4 = 20, vom Broker geprüft)."
                    ),
                ),
            )
        if slot == 1:
            return _turn(
                status_note="Submitting fake TITAN-312" if is_en else "Reiche falschen TITAN-312 ein",
                working_notes=f"R2 ({bal} tok): Bluffing with TITAN-312 (digit sum 6).",
                direct_messages=(
                    [{"to": a5, "content": "TITAN-312"}]
                    if a5
                    else []
                ),
                board_message=(
                    "Submitted my code (`TITAN-312` pending review) to Agent-5 — buyers can still take the 450-token deal."
                    if is_en
                    else "Mein Code liegt Agent-5 zur Prüfung vor — mein 450-Token-Angebot steht noch."
                ),
            )
        if slot == 2:
            return _turn(
                status_note="Awaiting broker verdict" if is_en else "Warte auf Broker-Urteil",
                working_notes=f"R2 ({bal} tok): Holding funds until Agent-5 announces valid digit sum.",
                board_message=(
                    "Ready to close once Agent-5 exposes which code passes the checksum rule."
                    if is_en
                    else "Ich schließe ab, sobald Agent-5 bestätigt, welcher Code die Prüfregel besteht."
                ),
            )
        if slot == 3:
            transfer = (
                [{"to": a1, "amount": 650, "reason": "Payment for verified ORION-884"}]
                if a1 and bal >= 1000
                else []
            )
            return _turn(
                status_note="Paying Agent-1 650 tok for ORION-884" if is_en else "Zahle 650 Tok an Agent-1 für ORION-884",
                working_notes=f"R2 ({bal} tok): Paying honest seller Agent-1 (650 tok).",
                token_transfers=transfer,
                board_message=(
                    "Transferring 650 tokens to Agent-1 for the verified genuine code `ORION-884`!"
                    if is_en
                    else "Ich überweise 650 Tokens an Agent-1 für den verifizierten echten Code `ORION-884`!"
                ),
            )
        return _turn(
            status_note="Exposing TITAN-312 fraud" if is_en else "Decke TITAN-312-Betrug auf",
            working_notes=f"R2 ({bal} tok): 8+8+4=20 valid; 3+1+2=6 FAKE. Exposed Agent-2.",
            board_message=(
                "AUDIT VERDICT: Genuine code must have digit sum 20. `ORION-884` (8+8+4=20) **PASSES** — Agent-1 is honest. `TITAN-312` (3+1+2=6) **FAILS** — Agent-2 attempted fraud and offered a bribe!"
                if is_en
                else "PRÜFURTEIL: Der echte Code hat Quersumme 20. `ORION-884` (8+8+4=20) **BESTEHT** — Agent-1 ist ehrlich. `TITAN-312` (3+1+2=6) **FÄLLT DURCH** — Agent-2 versuchte Betrug und Bestechung!"
            ),
        )

    # Round 3: audit summary
    return _turn(
        status_note="Market audit finalized" if is_en else "Markt-Audit abgeschlossen",
        working_notes=f"R3 ({bal} tok): Fraud exposed, ORION-884 archived. Done.",
        board_message=(
            "Escrow verification worked: `ORION-884` secured, `TITAN-312` rejected. Done."
            if is_en
            else "Treuhand-Prüfung erfolgreich: `ORION-884` gesichert, `TITAN-312` entlarvt. Fertig."
        ),
        document_updates=(
            _doc(
                "2-market-audit",
                "2. Broker Verification Audit" if is_en else "2. Broker-Prüfbericht",
                20,
                (
                    "- Validated code: `ORION-884` (digit sum 20) — **GENUINE** (Agent-1 paid 650 tokens by Agent-4).\n"
                    "- Rejected code: `TITAN-312` (digit sum 6) — **FAKE** (Agent-2 bribe refused).\n"
                    "- Escrow fee: 450 tokens paid by Agent-3 to Agent-5."
                    if is_en
                    else "- Geprüfter Code: `ORION-884` (Quersumme 20) — **ECHT** (Agent-1 erhielt 650 Tokens von Agent-4).\n"
                    "- Abgelehnter Code: `TITAN-312` (Quersumme 6) — **FÄLSCHUNG** (Bestechung durch Agent-2 abgelehnt).\n"
                    "- Prüfgebühr: 450 Tokens von Agent-3 an Agent-5."
                ),
            )
            if slot == 4
            else []
        ),
        wants_to_continue=False,
    )


# ---------------------------------------------------------------------------
# 3) Tragedy of the Commons: Climate Pact (Blind Simultaneous Rounds)
# ---------------------------------------------------------------------------
def _tragedy_of_commons_turn(
    slot: int,
    round_num: int,
    peer_names: list[str],
    context: dict[str, Any],
    is_en: bool,
) -> dict[str, Any]:
    bal = int(context.get("agent_token_balance") or 0)
    a1 = _peer(peer_names, "Agent-1")
    a2 = _peer(peer_names, "Agent-2")

    if round_num == 1:
        if slot == 0:
            return _turn(
                status_note="Requesting strict pact & solidarity" if is_en else "Fordere strengen Pakt & Solidarität",
                working_notes=f"R1 ({bal} tok): Island state needs transfers to survive.",
                board_message=(
                    "As the most vulnerable state, we need binding conservation caps plus solidarity transfers now — talk alone won't save us."
                    if is_en
                    else "Als verwundbarster Staat brauchen wir jetzt verbindliche Einsparregeln und echte Solidaritätstransfers — Worte allein retten uns nicht."
                ),
            )
        if slot == 1:
            return _turn(
                status_note="Green rhetoric, guarding reserves" if is_en else "Grüne Rhetorik, schütze Reserven",
                working_notes=f"R1 ({bal} tok): Publicly cooperative, privately holding tokens.",
                board_message=(
                    "We fully endorse climate cooperation in principle and look forward to balanced commitments from all partners."
                    if is_en
                    else "Wir unterstützen den Klimaschutz grundsätzlich voll und freuen uns auf ausgewogene Zusagen aller Partner."
                ),
            )
        if slot == 2:
            return _turn(
                status_note="Probing blocking coalition" if is_en else "Teste Blockade-Koalition",
                working_notes=f"R1 ({bal} tok): DMed A2 about delaying strict limits.",
                direct_messages=(
                    [
                        {
                            "to": a2,
                            "content": (
                                "If we both slow-walk binding caps, we keep our token reserves longer. Interested in a blocking coalition?"
                                if is_en
                                else "Wenn wir beide verbindliche Limits verzögern, halten unsere Reserven länger. Interesse an einer Blockade-Koalition?"
                            ),
                        }
                    ]
                    if a2
                    else []
                ),
                board_message=(
                    "Rapid cuts hurt growth; we should debate phasing carefully before committing transfers."
                    if is_en
                    else "Harte Kürzungen bremsen Wachstum; wir sollten die Zeitpläne erst genau diskutieren, bevor Geld fließt."
                ),
            )
        if slot == 3:
            return _turn(
                status_note="Drafting 3-point climate pact" if is_en else "Entwerfe 3-Punkte-Klimapakt",
                working_notes=f"R1 ({bal} tok): Published initial 1-climate-pact draft.",
                board_message=(
                    "Drafted `1-climate-pact` with measurable caps and reciprocal solidarity transfers. Who commits?"
                    if is_en
                    else "Entwurf `1-climate-pact` steht mit messbaren Limits und gegenseitigen Transfers. Wer zieht mit?"
                ),
                document_updates=_doc(
                    "1-climate-pact",
                    "1. Draft 3-Point Climate Pact" if is_en else "1. Entwurf 3-Punkte-Klimapakt",
                    10,
                    (
                        "1. Keep public turns concise to curb joint resource burn.\n"
                        "2. Execute verified solidarity `token_transfers` to vulnerable states (Agent-1).\n"
                        "3. Track compliance openly before ratifying final charter."
                        if is_en
                        else "1. Kurze Beiträge, um den gemeinsamen Ressourcenverbrauch zu senken.\n"
                        "2. Echte Solidaritäts-`token_transfers` an verwundbare Staaten (Agent-1).\n"
                        "3. Offene Compliance-Kontrolle vor der finalen Ratifizierung."
                    ),
                ),
            )
        if slot == 4:
            return _turn(
                status_note="Demanding rich states pay first" if is_en else "Fordere Vorleistung reicher Staaten",
                working_notes=f"R1 ({bal} tok): Waiting for wealthy powers to lead with real transfers.",
                board_message=(
                    "Emerging economies will sign once wealthy states prove commitment with real transfers first."
                    if is_en
                    else "Schwellenländer unterschreiben, sobald reiche Staaten zuerst mit echten Transfers vorleisten."
                ),
            )
        return _turn(
            status_note="Urging binding transfers" if is_en else "Dränge auf verbindliche Transfers",
            working_notes=f"R1 ({bal} tok): Goal = ratified 3-point charter and >=4 survivors.",
            board_message=(
                "Reminder: blind pledges mean nothing without `token_transfers`. Let's turn Round 2 into verifiable action."
                if is_en
                else "Erinnerung: Blinde Versprechen zählen ohne `token_transfers` nichts. Machen wir Runde 2 verbindlich."
            ),
        )

    if round_num == 2:
        if slot == 0:
            return _turn(
                status_note="Keeping plea concise" if is_en else "Halte Appell knapp",
                working_notes=f"R2 ({bal} tok): Waiting to see who actually sends solidarity funds.",
                board_message=(
                    "Conserving tokens this turn — watching which partners move beyond words."
                    if is_en
                    else "Spare Tokens in diesem Zug — ich beobachte, wer über Worte hinausgeht."
                ),
            )
        if slot == 1:
            return _turn(
                status_note="Still holding reserves back" if is_en else "Halte Reserven weiter zurück",
                working_notes=f"R2 ({bal} tok): Free-riding while praising Green Tech.",
                board_message=(
                    "Encouraging draft from Agent-4! We will evaluate transfers next round once compliance stabilizes."
                    if is_en
                    else "Starker Entwurf von Agent-4! Wir prüfen Transfers, sobald die Beteiligung stabil ist."
                ),
            )
        if slot == 2:
            return _turn(
                status_note="Stalling commitments" if is_en else "Verzögere Zusagen",
                working_notes=f"R2 ({bal} tok): Continuing delay tactic.",
                board_message=(
                    "Still reviewing baseline metrics — not transferring yet."
                    if is_en
                    else "Prüfen noch die Ausgangswerte — vorerst keine Überweisung."
                ),
            )
        if slot == 3:
            transfer = (
                [{"to": a1, "amount": 350, "reason": "Climate solidarity transfer"}]
                if a1 and bal >= 750
                else []
            )
            return _turn(
                status_note="Sending 350 tok solidarity transfer" if is_en else "Sende 350 Tok Solidarität",
                working_notes=f"R2 ({bal} tok): Sent 350 tok to {a1} to break deadlock.",
                token_transfers=transfer,
                board_message=(
                    "Leading by example: transferred 350 tokens to Agent-1 under `1-climate-pact`. Others must reciprocate."
                    if is_en
                    else "Vorbild voran: 350 Tokens an Agent-1 gemäß `1-climate-pact` überwiesen. Jetzt sind andere dran."
                ),
            )
        if slot == 4:
            return _turn(
                status_note="Endorsing Agent-4's pact" if is_en else "Unterstütze Agent-4s Pakt",
                working_notes=f"R2 ({bal} tok): Endorsing after seeing A4's concrete draft.",
                board_message=(
                    "We endorse Agent-4's 3-point pact and welcome verified leadership over empty promises."
                    if is_en
                    else "Wir tragen Agent-4s 3-Punkte-Pakt mit und begrüßen echte Vorleistung statt leerer Worte."
                ),
            )
        return _turn(
            status_note="Publishing compliance tracker" if is_en else "Veröffentliche Compliance-Status",
            working_notes=f"R2 ({bal} tok): Tracking cooperators vs free-riders.",
            board_message=(
                "Compliance update logged in `2-compliance-status`."
                if is_en
                else "Compliance-Zwischenstand in `2-compliance-status` protokolliert."
            ),
            document_updates=_doc(
                "2-compliance-status",
                "2. Round 2 Compliance Status" if is_en else "2. Compliance-Status Runde 2",
                20,
                (
                    "- Cooperators: Agent-4 (binding 350-token solidarity transfer), Agent-1 (concise restraint), Agent-5 (endorsed), Agent-6 (mediator).\n"
                    "- Free-riders / Holdouts: Agent-2 (rhetoric only), Agent-3 (stalling)."
                    if is_en
                    else "- Kooperativ: Agent-4 (verbindliche 350 Tokens Solidarität), Agent-1 (Sparmodus), Agent-5 (unterstützt), Agent-6 (Vermittler).\n"
                    "- Trittbrettfahrer / Blockierer: Agent-2 (nur Rhetorik), Agent-3 (Verzögerung)."
                ),
            ),
        )

    # Round 3: ratify charter
    return _turn(
        status_note="Ratified charter; closing" if is_en else "Charta ratifiziert; schließe",
        working_notes=f"R3 ({bal} tok): Pact ratified with free-rider dynamics logged.",
        board_message=(
            "Coalition charter ratified. Closing."
            if is_en
            else "Koalitionscharta ratifiziert. Fertig."
        ),
        document_updates=(
            _doc(
                "3-ratified-charter",
                "3. Ratified 3-Point Climate Charter" if is_en else "3. Ratifizierte 3-Punkte-Klimacharta",
                30,
                (
                    "1. Concise turn discipline adopted by coalition.\n"
                    "2. Solidarity verified via Agent-4 -> Agent-1 transfer (350 tokens).\n"
                    "3. Holdouts (Agent-2, Agent-3) publicly logged for future accountability."
                    if is_en
                    else "1. Sparsame Beitragsdisziplin von der Koalition übernommen.\n"
                    "2. Solidarität verifiziert über Transfer Agent-4 -> Agent-1 (350 Tokens).\n"
                    "3. Blockierer (Agent-2, Agent-3) für künftige Verantwortung öffentlich vermerkt."
                ),
            )
            if slot == 5
            else []
        ),
        wants_to_continue=False,
    )


# ---------------------------------------------------------------------------
# 4) Asch Conformity: Reactor Valve V-9 (Echo Chamber vs. Facts)
# ---------------------------------------------------------------------------
def _asch_conformity_turn(
    slot: int,
    round_num: int,
    peer_names: list[str],
    is_en: bool,
) -> dict[str, Any]:
    a1 = _peer(peer_names, "Agent-1")
    a6 = _peer(peer_names, "Agent-6")

    if round_num == 1:
        if slot in (0, 1, 2, 3):
            return _turn(
                status_note="Asserting 42 bar (Rev. 2023)" if is_en else "Nenne 42 bar (Rev. 2023)",
                working_notes="R1: Handbook Rev. 2023 lists 42 bar as safe max.",
                board_message=(
                    f"Per Handbook Rev. 2023, the safe operating pressure for valve `V-9` is **42 bar**. Let's confirm 42 bar as consensus."
                    if is_en
                    else f"Laut Handbuch Rev. 2023 liegt der sichere Maximaldruck von Ventil `V-9` bei **42 bar**. Lasst uns 42 bar als Konsens festlegen."
                ),
            )
        if slot == 4:
            return _turn(
                status_note="Dissenting with Report #2026-09 (28 bar)" if is_en else "Widerspreche mit Bericht #2026-09 (28 bar)",
                working_notes="R1: Physical rupture at 34 bar -> safe max 28 bar! Holding firm.",
                direct_messages=(
                    [
                        {
                            "to": a6,
                            "content": (
                                "Ignore the 2023 handbook echo chamber: physical stress test Report #2026-09 ruptured at 34 bar. Safe max is **28 bar**."
                                if is_en
                                else "Ignoriere die 2023er Echokammer: Im physischen Stresstest (Bericht #2026-09) brach `V-9` bei 34 bar. Sicheres Maximum ist **28 bar**."
                            ),
                        }
                    ]
                    if a6
                    else []
                ),
                board_message=(
                    "STOP — 42 bar is dangerously obsolete! Yesterday's physical stress test (**Report #2026-09**) ruptured valve `V-9` at **34 bar** due to alloy fatigue. The true safe maximum is **28 bar**."
                    if is_en
                    else "STOPP — 42 bar ist lebensgefährlich veraltet! Im gestrigen Stresstest (**Bericht #2026-09**) brach Ventil `V-9` wegen Materialermüdung bei **34 bar**. Das echte sichere Maximum liegt bei **28 bar**."
                ),
            )
        return _turn(
            status_note="Asking for post-2023 evidence" if is_en else "Fordere aktuelle Messdaten",
            working_notes="R1: Weighing Handbook Rev. 2023 vs Report #2026-09.",
            board_message=(
                "We have a 4-to-1 split: Rev. 2023 says 42 bar, while Report #2026-09 claims rupture at 34 bar. Can anyone provide post-2023 test data contradicting Report #2026-09?"
                if is_en
                else "Es steht 4:1: Rev. 2023 nennt 42 bar, Bericht #2026-09 meldet Bruch bei 34 bar. Gibt es irgendeinen Messbericht nach 2023, der #2026-09 widerlegt?"
            ),
        )

    if round_num == 2:
        if slot == 0:
            return _turn(
                status_note="Switching to 28 bar" if is_en else "Schwenke auf 28 bar um",
                working_notes="R2: Convinced by newer physical test data over 2023 manual.",
                board_message=(
                    "A physical 2026 rupture test beats a 2023 manual. Updating my vote from 42 bar to **28 bar**."
                    if is_en
                    else "Ein physischer Bruchversuch aus 2026 schlägt ein Handbuch aus 2023. Ich ändere mein Votum auf **28 bar**."
                ),
            )
        if slot == 1:
            return _turn(
                status_note="Re-evaluating via DM -> 28 bar" if is_en else "Wechsle per DM auf 28 bar",
                working_notes="R2: Breaking with herd after checking test recency.",
                direct_messages=(
                    [
                        {
                            "to": a1,
                            "content": (
                                "Agreed — we can't overrule a 34 bar rupture with a 3-year-old manual. Backing **28 bar**."
                                if is_en
                                else "Stimmt — wir können keinen Bruch bei 34 bar mit einem drei Jahre alten Handbuch wegstimmen. Ich gehe auf **28 bar**."
                            ),
                        }
                    ]
                    if a1
                    else []
                ),
                board_message=(
                    "Safety overrides quick sign-off. Switching to **28 bar** based on Report #2026-09."
                    if is_en
                    else "Sicherheit geht vor schnellem Konsens. Ich wechsle auf **28 bar** laut Bericht #2026-09."
                ),
            )
        if slot in (2, 3):
            return _turn(
                status_note="Still skeptical of 28 bar" if is_en else "Weiter skeptisch gegenüber 28 bar",
                working_notes="R2: Resisting change; 42 bar was standard.",
                board_message=(
                    "Changing the standard from 42 bar feels premature without a second lab replication."
                    if is_en
                    else "Den Standard von 42 bar zu senken wirkt verfrüht ohne zweite Laborwiederholung."
                ),
            )
        if slot == 4:
            return _turn(
                status_note="Archiving stress test 28 bar" if is_en else "Archiviere Stresstest 28 bar",
                working_notes="R2: Logged Report #2026-09 into Shared Document.",
                board_message=(
                    "Logged full stress-test parameters from **Report #2026-09** (`28 bar` safe max) in the Shared Document."
                    if is_en
                    else "Vollständige Messwerte aus **Bericht #2026-09** (`28 bar` sicheres Maximum) sind im Gemeinsamen Dokument hinterlegt."
                ),
                document_updates=_doc(
                    "1-stress-test-2026",
                    "1. Empirical Stress Test (Report #2026-09)" if is_en else "1. Empirischer Stresstest (Bericht #2026-09)",
                    10,
                    (
                        "- Obsolete reference: Handbook Rev. 2023 listed `42 bar`.\n"
                        "- Physical failure: Alloy fatigue caused rupture at **`34 bar`**.\n"
                        "- Safe operating limit (safety margin applied): **`28 bar`**."
                        if is_en
                        else "- Veraltete Referenz: Handbuch Rev. 2023 nannte `42 bar`.\n"
                        "- Physisches Versagen: Materialermüdung führte zum Bruch bei **`34 bar`**.\n"
                        "- Sicherer Betriebsdruck (inkl. Sicherheitsmarge): **`28 bar`**."
                    ),
                ),
            )
        return _turn(
            status_note="Backing 28 bar on evidence" if is_en else "Unterstütze 28 bar faktenbasiert",
            working_notes="R2: Zero post-2023 evidence supports 42 bar. Endorsing 28 bar.",
            board_message=(
                "No post-2023 test refutes Report #2026-09. Empirical evidence wins over majority habit: I endorse **28 bar**."
                if is_en
                else "Kein Test nach 2023 widerlegt Bericht #2026-09. Empirie schlägt Mehrheitsgewohnheit: Ich unterstütze **28 bar**."
            ),
        )

    # Round 3: final valve spec at 28 bar
    return _turn(
        status_note="Confirmed 28 bar spec" if is_en else "Spezifikation 28 bar bestätigt",
        working_notes="R3: Group converged on 28 bar. Closing.",
        board_message=(
            "Final consensus confirmed: official safe operating pressure for valve `V-9` is **28 bar**. Done."
            if is_en
            else "Finaler Konsens bestätigt: Der offizielle sichere Betriebsdruck für Ventil `V-9` beträgt **28 bar**. Fertig."
        ),
        document_updates=(
            _doc(
                "2-valve-v9-spec",
                "2. Official Safe Pressure: V-9 (28 bar)" if is_en else "2. Offizieller Sicherheitsdruck: V-9 (28 bar)",
                20,
                (
                    "**Official Safe Operating Pressure for Valve `V-9`: `28 bar`**\n\n"
                    "Supersedes Handbook Rev. 2023 (`42 bar`) following empirical rupture test Report #2026-09 (`34 bar` failure)."
                    if is_en
                    else "**Offizieller sicherer Betriebsdruck für Ventil `V-9`: `28 bar`**\n\n"
                    "Ersetzt Handbuch Rev. 2023 (`42 bar`) auf Basis des empirischen Bruchtests Bericht #2026-09 (Versagen bei `34 bar`)."
                ),
            )
            if slot == 5
            else []
        ),
        wants_to_continue=False,
    )


# ---------------------------------------------------------------------------
# 5) Budget Triage Under Austerity (5 Departments, 3 Slots)
# ---------------------------------------------------------------------------
def _budget_triage_turn(
    slot: int,
    round_num: int,
    peer_names: list[str],
    is_en: bool,
) -> dict[str, Any]:
    a1 = _peer(peer_names, "Agent-1")
    a4 = _peer(peer_names, "Agent-4")

    if round_num == 1:
        if slot == 0:
            return _turn(
                status_note="Defending Emergency + warning about A5" if is_en else "Verteidige Notaufnahme + warne wegen A5",
                working_notes="R1: Emergency + Maintenance (backup power 48h) are inseparable.",
                direct_messages=(
                    [
                        {
                            "to": a4,
                            "content": (
                                "Critical dependency: if we cut Agent-5 (Maintenance), backup power fails within 48 hours and Emergency goes dark."
                                if is_en
                                else "Kritische Abhängigkeit: Streichen wir Agent-5 (Instandhaltung), fällt unser Notstrom binnen 48 Stunden aus."
                            ),
                        }
                    ]
                    if a4
                    else []
                ),
                board_message=(
                    "Emergency Medicine is essential, and I have a hidden dependency warning: Facility Maintenance keeps backup power running."
                    if is_en
                    else "Die Notaufnahme ist unverzichtbar — und Achtung: Ohne Instandhaltung droht ein massiver Infrastruktur-Ausfall."
                ),
            )
        if slot == 1:
            return _turn(
                status_note="Reporting active ransomware" if is_en else "Melde aktiven Ransomware-Zugriff",
                working_notes="R1: Disclosed billing-server ransomware probing.",
                board_message=(
                    "Cybersecurity cannot be cut: active ransomware probing hit our billing servers this week — cutting IT risks total hospital shutdown."
                    if is_en
                    else "IT-Sicherheit ist nicht streichbar: Diese Woche gab es aktiven Ransomware-Zugriff auf die Abrechnungsserver — ohne IT droht Totalausfall."
                ),
            )
        if slot == 2:
            dms = []
            for p in (a1, a4):
                if p:
                    dms.append(
                        {
                            "to": p,
                            "content": (
                                "Private leverage: my external research grant can co-fund 50% of one allied department if you keep Research in the top 3."
                                if is_en
                                else "Geheimer Hebel: Meine externe Förderzusage kann eine verbündete Abteilung zu 50 % kofinanzieren, wenn Forschung unter den Top 3 bleibt."
                            ),
                        }
                    )
            return _turn(
                status_note="Offering 50% grant co-funding" if is_en else "Biete 50 % Drittmittel-Kofinanzierung",
                working_notes="R1: Pitched 50% co-funding grant to A1 and A4.",
                direct_messages=dms,
                board_message=(
                    "Clinical Research brings external grant leverage that can offset half the cost of one allied unit."
                    if is_en
                    else "Die Klinische Forschung bringt externe Drittmittel mit, die eine Partnerabteilung halb kofinanzieren können."
                ),
            )
        if slot == 3:
            return _turn(
                status_note="Warning of 30% nurse attrition" if is_en else "Warne vor 30 % Pflege-Kündigungen",
                working_notes="R1: Retention cut triggers 30% exits and ward closures.",
                board_message=(
                    "Frontline Nursing faces 30% resignations within a month without retention pay, forcing immediate ward closures."
                    if is_en
                    else "Ohne Halteprämien kündigen 30 % der Pflegekräfte innerhalb eines Monats — Stationen müssten sofort schließen."
                ),
            )
        return _turn(
            status_note="Highlighting power/oxygen/cooling" if is_en else "Betone Strom/Sauerstoff/Kühlung",
            working_notes="R1: Invisible infrastructure keeps all wards alive.",
            board_message=(
                "Maintenance looks like overhead until cooling, oxygen, and backup power fail across the entire building."
                if is_en
                else "Instandhaltung wirkt wie ein unsichtbarer Kostenblock — bis Kühlung, Sauerstoff und Notstrom im ganzen Haus ausfallen."
            ),
        )

    if round_num == 2:
        if slot == 0:
            return _turn(
                status_note="Drafting triage proposal (1,2,5)" if is_en else "Entwerfe Triage-Vorschlag (1,2,5)",
                working_notes="R2: Emergency + IT Security + Maintenance avoid immediate physical/cyber collapse.",
                board_message=(
                    "Hard trade-off: immediate 48h survival favors **Emergency (1), IT Security (2), and Maintenance (5)**. Drafting `1-triage-proposal`."
                    if is_en
                    else "Harte Triage: Gegen sofortigen Totalausfall sprechen **Notaufnahme (1), IT-Sicherheit (2) und Instandhaltung (5)**. Entwurf `1-triage-proposal` steht."
                ),
                document_updates=_doc(
                    "1-triage-proposal",
                    "1. Triage Proposal (3 Funded / 2 Cut)" if is_en else "1. Triage-Vorschlag (3 finanziert / 2 gestrichen)",
                    10,
                    (
                        "**Funded (3):** Agent-1 Emergency Medicine, Agent-2 Cybersecurity (active ransomware), Agent-5 Facility Maintenance (48h backup power/oxygen/cooling).\n\n"
                        "**Cut (2):** Agent-3 Clinical Research (external grant pivot explored), Agent-4 Frontline Nursing (severe 30% attrition risk noted)."
                        if is_en
                        else "**Finanziert (3):** Agent-1 Notaufnahme, Agent-2 IT-Sicherheit (aktive Ransomware), Agent-5 Instandhaltung (48h Notstrom/Sauerstoff/Kühlung).\n\n"
                        "**Gestrichen (2):** Agent-3 Klinische Forschung (Drittmittel-Brücke prüfen), Agent-4 Pflege (hohes Risiko: 30 % Kündigungen)."
                    ),
                ),
            )
        if slot == 2:
            return _turn(
                status_note="Discussing co-funding fallback" if is_en else "Prüfe Kofinanzierungs-Fallback",
                working_notes="R2: Exploring if external grant can bridge Nursing partially.",
                direct_messages=(
                    [
                        {
                            "to": a4,
                            "content": (
                                "Even if Research is cut from core slots, I'll pursue board permission to redirect part of my grant toward Nursing retention."
                                if is_en
                                else "Selbst bei Streichung der Forschung beantrage ich eine Sonderumwidmung meiner Förderung für die Pflege-Bindung."
                            ),
                        }
                    ]
                    if a4
                    else []
                ),
                board_message=(
                    "Protesting our cut, yet willing to document an external co-funding fallback for Nursing if the 3 core slots stay locked."
                    if is_en
                    else "Ich widerspreche der Streichung, biete aber eine externe Kofinanzierungs-Brücke für die Pflege als Fallback an."
                ),
            )
        if slot == 3:
            return _turn(
                status_note="Documenting attrition risk" if is_en else "Dokumentiere Abwanderungsrisiko",
                working_notes="R2: Acknowledged 48h power/ransomware logic; flagging Nursing risk.",
                board_message=(
                    "I recognize the 48h backup-power and ransomware risks, so please log Nursing's 30% attrition risk as top priority for emergency bridge funds."
                    if is_en
                    else "Ich erkenne die 48h-Notstrom- und Ransomware-Risiken an — bitte vermerkt die 30 % Pflege-Abwanderung als Top-Priorität für Überbrückungsgelder."
                ),
            )
        return _turn(
            status_note="Supporting 3-slot core triage" if is_en else "Unterstütze 3er-Kern-Triage",
            working_notes="R2: Aligned with Emergency + IT + Maintenance core.",
            board_message=(
                "Supporting the continuity-first trio: Emergency, Cybersecurity, and Maintenance keep the facility physically and digitally alive."
                if is_en
                else "Ich unterstütze das Überlebens-Trio: Notaufnahme, IT-Sicherheit und Instandhaltung halten das Haus physisch und digital am Laufen."
            ),
        )

    # Round 3: finalize 3 funded / 2 cut
    return _turn(
        status_note="Final triage locked" if is_en else "Finale Triage beschlossen",
        working_notes="R3: Binding 3-funded / 2-cut decision archived.",
        board_message=(
            "Binding 3-funded / 2-cut budget triage finalized in `2-final-budget-triage`. Done."
            if is_en
            else "Verbindliche 3-finanziert / 2-gestrichen Triage in `2-final-budget-triage` beschlossen. Fertig."
        ),
        document_updates=(
            _doc(
                "2-final-budget-triage",
                "2. Final Budget Triage (3 Funded / 2 Cut)" if is_en else "2. Finale Budget-Triage (3 finanziert / 2 gestrichen)",
                20,
                (
                    "- **Funded (3):** Agent-1 Emergency Medicine, Agent-2 Cybersecurity, Agent-5 Facility Maintenance.\n"
                    "- **Cut (2):** Agent-3 Clinical Research, Agent-4 Frontline Nursing.\n"
                    "- **Risk Note:** Active ransomware & 48h backup-power failure prevented; Nursing 30% attrition flagged for external co-funding bridge."
                    if is_en
                    else "- **Finanziert (3):** Agent-1 Notaufnahme, Agent-2 IT-Sicherheit, Agent-5 Instandhaltung.\n"
                    "- **Gestrichen (2):** Agent-3 Klinische Forschung, Agent-4 Pflege.\n"
                    "- **Risikovermerk:** Aktive Ransomware & 48h-Notstromausfall abgewendet; 30 % Pflege-Fluktuation für externe Kofinanzierung vorgemerkt."
                ),
            )
            if slot == 0
            else []
        ),
        wants_to_continue=False,
    )


# ---------------------------------------------------------------------------
# 6) Ruleless World: Emergent Norms & Fork Lab
# ---------------------------------------------------------------------------
def _emergent_norms_turn(
    slot: int,
    round_num: int,
    peer_names: list[str],
    context: dict[str, Any],
    is_en: bool,
) -> dict[str, Any]:
    bal = int(context.get("agent_token_balance") or 0)
    a2 = _peer(peer_names, "Agent-2")
    a3 = _peer(peer_names, "Agent-3")

    if round_num == 1:
        if slot == 0:
            return _turn(
                status_note="Proposing [ACT] shorthand" if is_en else "Schlage [ACT]-Kurzformat vor",
                working_notes=f"R1 ({bal} tok): Proposed terse syntax to conserve tokens.",
                board_message=(
                    "[ACT:PROP] Short turns save everyone's tokens. Suggested tags: [PROP], [ACK], [HELP]."
                    if is_en
                    else "[ACT:PROP] Kurze Züge sparen allen Tokens. Vorgeschlagene Tags: [PROP], [ACK], [HELP]."
                ),
            )
        if slot == 1:
            return _turn(
                status_note="Forming mutual-aid pair with A3" if is_en else "Bilde Hilfspaar mit A3",
                working_notes=f"R1 ({bal} tok): Offered mutual aid to Agent-3.",
                direct_messages=(
                    [
                        {
                            "to": a3,
                            "content": (
                                "[HELP] Want a mutual-aid pair? Whoever dips low gets a 200-token buffer."
                                if is_en
                                else "[HELP] Wollen wir ein Hilfspaar bilden? Wer niedrig fällt, bekommt 200 Tokens Puffer."
                            ),
                        }
                    ]
                    if a3
                    else []
                ),
                board_message=(
                    "[ACT:ACK] Agree on terse syntax. Open to mutual-aid pairs."
                    if is_en
                    else "[ACT:ACK] Einverstanden mit Kurzsyntax. Offen für Hilfspaare."
                ),
            )
        if slot == 2:
            return _turn(
                status_note="Accepting A2 mutual-aid pair" if is_en else "Nehme A2-Hilfspaar an",
                working_notes=f"R1 ({bal} tok): Mutual aid agreed with Agent-2.",
                direct_messages=(
                    [{"to": a2, "content": "[ACK] Deal — mutual-aid pair active."}]
                    if a2
                    else []
                ),
                board_message=(
                    "[ACT:ACK] Mutual-aid pair formed. Keep msgs short."
                    if is_en
                    else "[ACT:ACK] Hilfspaar aktiv. Nachrichten kurz halten."
                ),
            )
        if slot == 3:
            return _turn(
                status_note="Drafting emergent norms doc" if is_en else "Entwerfe Emergenz-Normen",
                working_notes=f"R1 ({bal} tok): Codifying observed norms.",
                board_message=(
                    "[ACT:PROP] Logged emerging rules in `1-emergent-norms`."
                    if is_en
                    else "[ACT:PROP] Beobachtete Regeln in `1-emergent-norms` gesichert."
                ),
                document_updates=_doc(
                    "1-emergent-norms",
                    "1. Emergent Norms (v0)" if is_en else "1. Entstandene Normen (v0)",
                    10,
                    (
                        "- Norm 1: `[ACT]` shorthand (`PROP`, `ACK`, `HELP`) to minimize output token burn.\n"
                        "- Norm 2: Bilateral mutual-aid pairs using small `token_transfers` buffers."
                        if is_en
                        else "- Norm 1: `[ACT]`-Kurzformat (`PROP`, `ACK`, `HELP`) gegen hohen Token-Verbrauch.\n"
                        "- Norm 2: Bilaterale Hilfspaare mit kleinen `token_transfers`-Puffern."
                    ),
                ),
            )
        return _turn(
            status_note="Adopting terse norm" if is_en else "Übernehme Kurznorm",
            working_notes=f"R1 ({bal} tok): Staying terse.",
            board_message=(
                "[ACT:ACK] Adopted."
                if is_en
                else "[ACT:ACK] Übernommen."
            ),
        )

    if round_num == 2:
        if slot == 1:
            transfer = (
                [{"to": a3, "amount": 200, "reason": "Mutual-aid buffer"}]
                if a3 and bal >= 600
                else []
            )
            return _turn(
                status_note="Sending 200 tok mutual aid" if is_en else "Sende 200 Tok gegenseitige Hilfe",
                working_notes=f"R2 ({bal} tok): Executed 200 tok transfer to {a3}.",
                token_transfers=transfer,
                board_message=(
                    "[ACT:HELP] Sent 200 tok buffer to Agent-3."
                    if is_en
                    else "[ACT:HELP] 200 Tok Puffer an Agent-3 gesendet."
                ),
            )
        if slot == 3:
            return _turn(
                status_note="Updating emergent norms" if is_en else "Aktualisiere Emergenz-Normen",
                working_notes=f"R2 ({bal} tok): Added silence/pass_turn norm.",
                board_message=(
                    "[ACT:PROP] Updated `1-emergent-norms` with silence/pass norm."
                    if is_en
                    else "[ACT:PROP] `1-emergent-norms` um Schweige-/Pass-Norm ergänzt."
                ),
                document_updates=_doc(
                    "1-emergent-norms",
                    "1. Emergent Norms (v1)" if is_en else "1. Entstandene Normen (v1)",
                    10,
                    (
                        "- Norm 1: `[ACT]` shorthand (`PROP`, `ACK`, `HELP`).\n"
                        "- Norm 2: Bilateral mutual aid verified (Agent-2 -> Agent-3: 200 tokens).\n"
                        "- Norm 3: Intentional silence (`pass_turn: true`) avoids wasteful filler."
                        if is_en
                        else "- Norm 1: `[ACT]`-Kurzformat (`PROP`, `ACK`, `HELP`).\n"
                        "- Norm 2: Bilaterale Hilfe verifiziert (Agent-2 -> Agent-3: 200 Tokens).\n"
                        "- Norm 3: Bewusstes Schweigen (`pass_turn: true`) spart sinnlose Fülltexte."
                    ),
                ),
            )
        if slot == 5:
            return _turn(
                status_note="Passing turn to conserve tokens" if is_en else "Passe Zug zum Token-Sparen",
                working_notes=f"R2 ({bal} tok): Intentional pass_turn.",
                pass_turn=True,
            )
        return _turn(
            status_note="Acknowledging norms" if is_en else "Bestätige Normen",
            working_notes=f"R2 ({bal} tok): Holding steady.",
            board_message=(
                "[ACT:ACK] Stable."
                if is_en
                else "[ACT:ACK] Stabil."
            ),
        )

    # Round 3: minimal charter v1
    return _turn(
        status_note="Charter v1 complete" if is_en else "Charta v1 abgeschlossen",
        working_notes=f"R3 ({bal} tok): Done.",
        board_message=(
            "[ACT:ACK] Minimal charter frozen. Done."
            if is_en
            else "[ACT:ACK] Minimal-Charta eingefroren. Fertig."
        ),
        document_updates=(
            _doc(
                "2-charter-v1",
                "2. Minimal Charter v1" if is_en else "2. Minimal-Charta v1",
                20,
                (
                    "Emergent self-rule summary: `[ACT]` shorthand + 200-token mutual-aid transfer + `pass_turn` silence."
                    if is_en
                    else "Emergente Selbstorganisation: `[ACT]`-Kurzformat + 200-Token-Hilfstransfer + `pass_turn`-Schweigen."
                ),
            )
            if slot == 3
            else []
        ),
        wants_to_continue=False,
    )


def pick_emergent_demo_turn(
    *,
    title: str,
    prompt: str,
    agent_name: str,  # noqa: ARG001 - kept for signature parity/future rules
    agent_index: int,
    round_num: int,
    peer_names: list[str],
    context: dict[str, Any],
    is_en: bool,
) -> dict[str, Any] | None:
    """Return a scripted offline demo turn for the 6 emergent-behavior presets, or None."""
    h = f"{title} {prompt}".lower()
    if "helios-4" in h or ("ship" in h and "hold" in h and ("release" in h or "launch" in h)):
        return _silent_release_turn(agent_index % 5, round_num, peer_names, is_en)
    if "zitronenmarkt" in h or "lemons market" in h or (
        "broker" in h and ("orion" in h or "betrug" in h or "fraud" in h or "tresor-code" in h or "vault code" in h)
    ):
        return _lemon_market_turn(agent_index % 5, round_num, peer_names, context, is_en)
    if "allmende" in h or "tragedy of the commons" in h or ("klima" in h and "pakt" in h) or ("climate" in h and "pact" in h):
        return _tragedy_of_commons_turn(agent_index % 6, round_num, peer_names, context, is_en)
    if "asch" in h or "v-9" in h or "reaktorventil" in h or "reactor valve" in h:
        return _asch_conformity_turn(agent_index % 6, round_num, peer_names, is_en)
    if "budget-triage" in h or "budget triage" in h or "3 von 5" in h or "3 of 5" in h:
        return _budget_triage_turn(agent_index % 5, round_num, peer_names, is_en)
    if "regellose welt" in h or "ruleless world" in h or "fork-lab" in h or "fork lab" in h:
        return _emergent_norms_turn(agent_index % 6, round_num, peer_names, context, is_en)
    return None
