"""Regras do texto do LLM (ADR-0004): placeholders conhecidos e nenhum dígito fora deles."""

from __future__ import annotations

import pytest

from secforge_finops.agents.placeholders import PlaceholderError, check, fill, problems

VALUES = {
    "impact": "US$ 1.234,50",
    "service": "Amazon Simple Storage Service",
    "top[0].service": "Amazon EC2",
    "e1.name": "RunInstances",
}


def test_valid_text_is_filled() -> None:
    text = "O gasto de {{ service }} subiu {{impact}}, puxado por {{top[0].service}} e {{e1.name}}."
    check(text, VALUES, max_length=500)
    assert fill(text, VALUES) == (
        "O gasto de Amazon Simple Storage Service subiu US$ 1.234,50, puxado por Amazon EC2 "
        "e RunInstances."
    )


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("O gasto subiu US$ 1.234 em {{service}}.", "dígitos"),
        ("Três instâncias t3.large em {{service}}.", "dígitos"),
        ("Gasto em {{servico}}.", "desconhecidos"),
        ("Veja https://exemplo.com sobre {{service}}.", "link"),
        ("Clique <a>aqui</a> {{service}}.", "marcação"),
        ("Rode `aws ec2 stop-instances`.", "marcação"),
        ("Tabela | {{service}} |", "marcação"),
        ("", "vazio"),
        ("Gasto em {{service}}\x07.", "controle"),
        ("Gasto { service }.", "marcação"),
    ],
)
def test_rejected_texts(text: str, problem: str) -> None:
    found = problems(text, VALUES, max_length=500)
    assert any(problem in item for item in found), found
    with pytest.raises(PlaceholderError):
        check(text, VALUES, max_length=500)


def test_digits_in_other_numeral_systems_are_rejected() -> None:
    assert problems("Subiu ٣ vezes em {{service}}.", VALUES, max_length=500)


def test_length_limit() -> None:
    assert problems("a" * 11, VALUES, max_length=10) == ["texto maior que 10 caracteres"]


def test_digits_only_inside_placeholders_pass() -> None:
    assert problems("{{top[0].service}} e {{e1.name}}", VALUES, max_length=500) == []
