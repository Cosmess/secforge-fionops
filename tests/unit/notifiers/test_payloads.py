"""Snapshots das mensagens de cada canal e o escape de texto vindo da AWS (SPEC §11)."""

from __future__ import annotations

import json
from email import message_from_bytes, policy
from email.message import EmailMessage

from syrupy.assertion import SnapshotAssertion

from secforge_finops.notifiers import console, slack, teams
from secforge_finops.notifiers.digest import Digest, run_digest
from secforge_finops.notifiers.email import build_message, render_html, render_text
from tests.unit.notifiers import samples


def digest() -> Digest:
    return run_digest(samples.run_report(summary="Resumo da semana."), max_items=5)


def test_slack_payload(snapshot: SnapshotAssertion) -> None:
    assert slack.payload(digest(), "#finops") == snapshot


def test_teams_payload(snapshot: SnapshotAssertion) -> None:
    assert teams.payload(digest()) == snapshot


def test_email_text_and_html(snapshot: SnapshotAssertion) -> None:
    assert render_text(digest()) == snapshot(name="text")
    assert render_html(digest()) == snapshot(name="html")


def test_console_text(snapshot: SnapshotAssertion) -> None:
    assert console.render(digest()) == snapshot


def test_slack_escapes_mentions_and_links() -> None:
    text = json.dumps(slack.payload(digest(), "#finops"), ensure_ascii=False)
    assert "<!channel>" not in text
    assert "<script>" not in text
    assert "&lt;!channel&gt;" in text
    assert "&amp; co" in text
    assert "<https" not in text


def test_teams_breaks_markdown_links() -> None:
    text = json.dumps(teams.payload(digest()), ensure_ascii=False)
    assert "[clique](" not in text
    assert "\\\\[clique\\\\](https://evil.example)" in text
    # O JSON continua válido e com a estrutura esperada, mesmo com aspas no nome.
    card = teams.payload(digest())["attachments"][0]
    assert card["contentType"] == "application/vnd.microsoft.card.adaptive"
    assert card["content"]["type"] == "AdaptiveCard"


def test_email_html_is_autoescaped() -> None:
    html = render_html(digest())
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "&lt;!channel&gt;" in html


def test_email_message_is_multipart_with_single_line_subject() -> None:
    message = build_message(
        digest(),
        sender="finops@example.com",
        recipients=("a@example.com", "b@example.com"),
        subject_prefix="[FinOps]",
    )
    parsed = message_from_bytes(message.as_bytes(), policy=policy.default)
    assert isinstance(parsed, EmailMessage)
    assert parsed["Subject"] == "[FinOps] FinOps AWS — resumo semanal (atenção)"
    assert parsed["To"] == "a@example.com, b@example.com"
    assert parsed["Auto-Submitted"] == "auto-generated"
    assert parsed.get_content_type() == "multipart/alternative"
    kinds = [part.get_content_type() for part in parsed.iter_parts()]
    assert kinds == ["text/plain", "text/html"]


def test_summary_always_carries_origin_note() -> None:
    for text in (
        json.dumps(slack.payload(digest(), "#x"), ensure_ascii=False),
        json.dumps(teams.payload(digest()), ensure_ascii=False),
        render_text(digest()),
        render_html(digest()),
        console.render(digest()),
    ):
        assert "Resumo escrito por LLM com placeholders" in text
