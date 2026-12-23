"""Console: o resumo em texto simples, para o log do agendador ou o terminal."""

from __future__ import annotations

from typing import TextIO

from secforge_finops.notifiers.digest import SUMMARY_NOTE, Digest


def render(digest: Digest) -> str:
    status = "atenção" if digest.alert else "sem alertas"
    if digest.partial:
        status += ", parcial"
    out = [f"# {digest.title}", "", f"{digest.subtitle} · {status}"]
    if digest.summary:
        out += ["", digest.summary, f"({SUMMARY_NOTE})"]
    for section in digest.sections:
        out += ["", f"## {section.title}", ""]
        out += [f"- {fact.label}: {fact.value}" for fact in section.facts]
        if section.facts and (section.items or section.empty):
            out.append("")
        for item in section.items:
            out.append(f"- {item.text}")
            if item.detail:
                out.append(f"  {item.detail}")
        if section.more:
            out.append(f"- e mais {section.more}")
        if not section.items and section.empty:
            out.append(section.empty)
    if digest.notes:
        out += ["", "Notas:", *[f"- {note}" for note in digest.notes]]
    return "\n".join(out) + "\n"


class ConsoleNotifier:
    name = "console"

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream

    def send(self, digest: Digest) -> None:
        self._stream.write(render(digest))
        self._stream.flush()
