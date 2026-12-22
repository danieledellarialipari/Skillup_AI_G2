"""Review suite del LipariBank — prima versione (Gino).

Si lancia con il path da rivedere:

    uv run python code_review_suite.py src/main/java/com/lipari/bank/movement/

Chiama i reviewer configurati e scrive `review-report.md`.
"""

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass
from pathlib import Path

from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions,
                              TextBlock, query)

# Su Windows la console e' cp1252 e un semplice print di una freccia o di
# un accento fa esplodere lo script a fine run, dopo che il lavoro e' gia'
# stato fatto: il report c'e' sul disco e sembra che sia andato tutto storto.
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

# I nomi devono corrispondere ai file in .claude/agents/ del repository.
REVIEWERS = [
    "code-reviewer",
]

CORRELATION_ID = "review-local"


@dataclass
class Esito:
    reviewer: str
    testo: str
    errore: str | None = None


async def esegui(reviewer: str, target: str) -> Esito:
    """Lancia un reviewer sul target e restituisce quello che ha scritto."""
    pezzi: list[str] = []
    try:
        async for msg in query(
            prompt=(
                f"Usa il subagent {reviewer} per la review di {target}. "
                f"Per ogni rilievo indica severity, file, riga e la correzione proposta."
            ),
            options=ClaudeAgentOptions(
                cwd=".",
                setting_sources=["project"],   # carica i subagent dalla .claude/
                allowed_tools=["Read", "Grep", "Glob", "Edit"],
            ),
        ):
            if isinstance(msg, AssistantMessage):
                for blocco in msg.content:
                    if isinstance(blocco, TextBlock):
                        pezzi.append(blocco.text)
    except Exception as exc:  # il reviewer puo' fallire, il report esce lo stesso
        return Esito(reviewer=reviewer, testo="", errore=str(exc))
    return Esito(reviewer=reviewer, testo="".join(pezzi))


async def main(target: str) -> int:
    esiti: list[Esito] = []
    for reviewer in REVIEWERS:
        print(f"[{reviewer}] parto...", flush=True)
        esiti.append(await esegui(reviewer, target))

    report = rendi_report(target, esiti)
    Path("review-report.md").write_text(report, encoding="utf-8")
    print(report)
    return 0


def rendi_report(target: str, esiti: list[Esito]) -> str:
    """Mette in fila quello che hanno detto i reviewer."""
    righe = [f"# Review di `{target}`", "", f"correlationId: `{CORRELATION_ID}`", ""]
    for e in esiti:
        righe.append(f"## {e.reviewer}")
        righe.append("")
        if e.errore:
            righe.append(f"_Il reviewer non ha risposto: {e.errore}_")
        else:
            righe.append(e.testo.strip() or "_Nessun rilievo._")
        righe.append("")
    return "\n".join(righe)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("uso: python code_review_suite.py <path da rivedere>")
        raise SystemExit(2)
    raise SystemExit(asyncio.run(main(sys.argv[1])))
