

from __future__ import annotations

import asyncio
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions,
                              ResultMessage, TextBlock, query)

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

# VARIABILI DI CONFIGURAZIONE
REVIEWERS = ["code-reviewer"]

BUDGET_RUN_USD = 2.00
MAX_TURNS = 30
TIMEOUT_S = 600

GRAVITA = ["bassa", "media", "alta", "critica"]
CATEGORIE = ["sicurezza", "correttezza", "prestazioni", "contratto-api",
             "manutenibilita"]

_RILIEVO = {
    "file": {"type": "string"},
    "riga": {"type": "integer"},
    "categoria": {"type": "string", "enum": CATEGORIE},
    "gravita": {"type": "string", "enum": GRAVITA},
    "problema": {"type": "string"},
    "correzione": {"type": "string"}
}
SCHEMA = {
    "type": "object",
    "properties": {
        "completa": {"type": "boolean"},
        "rilievi": {"type": "array", "items": {
            "type": "object", "properties": _RILIEVO,
            "required": list(_RILIEVO)}},
    },
    "required": ["completa", "rilievi"],
}


@dataclass
class Esito:
    reviewer: str
    stato: str = "incompleto"
    rilievi: list[dict] = field(default_factory=list)
    testo_parziale: str = ""
    costo: float | None = None
    durata: float = 0.0

    @property
    def completo(self) -> bool:
        return self.stato == "success"


async def esegui(reviewer: str, target: str) -> Esito:
    """Lancia un reviewer sul target, con limiti di turni, spesa e tempo."""
    esito = Esito(reviewer)
    pezzi: list[str] = []
    inizio = time.monotonic()
    print(f"[{reviewer}] parto...", flush=True)
    options = ClaudeAgentOptions(
        cwd=".",
        setting_sources=["project"],
        tools=["Read", "Grep", "Glob", "Agent"],          
        allowed_tools=["Read", "Grep", "Glob", "Agent"],  # pre-approvato
        disallowed_tools=["Edit", "Write", "Bash"],       # vietato
        max_turns=MAX_TURNS,
        max_budget_usd=BUDGET_RUN_USD / len(REVIEWERS),
        output_format={"type": "json_schema", "schema": SCHEMA},
    )
    try:
        async with asyncio.timeout(TIMEOUT_S):
            async for msg in query(
                prompt=(f"Usa il subagent {reviewer} per la review di {target}. "
                        "Non modificare nulla. Metti completa=false se la review "
                        "del subagent e' parziale o non ha coperto tutto il target."),
                options=options,
            ):
                if isinstance(msg, AssistantMessage):
                    pezzi += [b.text for b in msg.content
                              if isinstance(b, TextBlock)]
                elif isinstance(msg, ResultMessage):
                    esito.stato = msg.subtype
                    esito.costo = msg.total_cost_usd
                    dati = msg.structured_output
                    if dati is not None:
                        esito.rilievi = dati["rilievi"]
                        if esito.stato == "success" and not dati["completa"]:
                            esito.stato = "review parziale"
                    elif esito.stato == "success":
                        esito.stato = "senza output strutturato"
    except TimeoutError:
        esito.stato = "timeout"
    except Exception as exc:  # dopo un limite l'SDK solleva: teniamo lo stato
        if esito.stato in ("incompleto", "success"):
            esito.stato = f"errore: {exc}"
    esito.durata = time.monotonic() - inizio
    if not esito.completo:
        esito.testo_parziale = "\n".join(pezzi).strip()
    print(f"[{reviewer}] {esito.stato} in {esito.durata:.0f} s", flush=True)
    return esito


def unisci(esiti: list[Esito]) -> list[dict]:
    """Un solo rilievo per (file, riga, categoria): vale la gravita' piu' alta."""
    visti: dict[tuple, dict] = {}
    for e in esiti:
        for r in e.rilievi:
            chiave = (r["file"], r["riga"], r["categoria"])
            prima = visti.get(chiave)
            fonti = (prima["fonti"] if prima else set()) | {e.reviewer}
            if prima is None or GRAVITA.index(r["gravita"]) > GRAVITA.index(prima["gravita"]):
                visti[chiave] = {**r, "fonti": fonti}
            else:
                prima["fonti"] = fonti
    return sorted(visti.values(), key=lambda r: -GRAVITA.index(r["gravita"]))


def rendi_report(target: str, esiti: list[Esito], run_id: str) -> str:
    righe = [f"# Review di `{target}`", "", f"correlationId: `{run_id}`", ""]
    if not all(e.completo for e in esiti):
        righe += ["**ATTENZIONE: review incompleta.**", ""]

    righe += ["## Esecuzione", ""]
    for e in esiti:
        costo = "costo non disponibile" if e.costo is None else f"{e.costo:.2f} $"
        righe.append(f"- {e.reviewer}: {e.stato}, {e.durata:.0f} s, {costo}")

    righe += ["", "## Rilievi", ""]
    rilievi = unisci(esiti)
    for r in rilievi:
        righe.append(
            f"- **{r['gravita']}** `{r['file']}:{r['riga']}` ({r['categoria']}; "
            f"{', '.join(sorted(r['fonti']))}): {r['problema']} "
            f"Correzione: {r['correzione']}")
    if not rilievi:
        righe.append("_Nessun rilievo._" if all(e.completo for e in esiti)
                     else "_Nessun rilievo raccolto: non significa codice pulito._")

    for e in esiti:
        if e.testo_parziale:
            righe += ["", f"## Testo parziale di {e.reviewer}", "", e.testo_parziale]
    return "\n".join(righe) + "\n"


async def main(target: str) -> int:
    run_id = f"review-{uuid.uuid4().hex[:8]}"
    esiti = await asyncio.gather(*(esegui(r, target) for r in REVIEWERS))
    report = rendi_report(target, esiti, run_id)
    Path("review-report.md").write_text(report, encoding="utf-8")
    print(report)
    return 0 if all(e.completo for e in esiti) else 1


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("uso: python code_review_suite.py <path da rivedere>")
        raise SystemExit(2)
    raise SystemExit(asyncio.run(main(sys.argv[1])))