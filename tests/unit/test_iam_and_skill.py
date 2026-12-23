"""Templates IAM coerentes entre si e skill que só cita tools existentes (SPEC §7, §13, F6)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from secforge_finops import onboarding
from secforge_finops.collectors.diagnostics import PROBES
from secforge_finops.mcp_server.server import EXPOSED_TOOLS, PLAN_TOOLS

ROOT = Path(__file__).parents[2]
IAM = ROOT / "src" / "secforge_finops" / "iam"
SKILL = ROOT / "skills" / "finops-aws"
READ_PREFIXES = ("Get", "List", "Describe", "Lookup")


class CfnLoader(yaml.SafeLoader):
    """YAML do CloudFormation: as tags curtas (!Ref, !Equals…) viram dicionários."""


def _tag(loader: yaml.SafeLoader, suffix: str, node: yaml.Node) -> Any:
    if isinstance(node, yaml.ScalarNode):
        value: Any = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_mapping(node, deep=True)  # type: ignore[arg-type]
    return {suffix: value}


CfnLoader.add_multi_constructor("!", _tag)


def policy(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((IAM / name).read_text(encoding="utf-8"))
    return data


def cfn() -> dict[str, Any]:
    data: dict[str, Any] = yaml.load(
        (IAM / "member-account-roles.yaml").read_text(encoding="utf-8"),
        Loader=CfnLoader,  # noqa: S506 - SafeLoader + tags do CloudFormation
    )
    return data


def test_reader_policy_only_reads() -> None:
    for statement in policy("reader-policy.json")["Statement"]:
        assert statement["Effect"] == "Allow"
        for action in statement["Action"]:
            verb = action.split(":", 1)[1]
            assert verb.startswith(READ_PREFIXES), action


def test_doctor_probes_are_covered_by_reader_policy() -> None:
    actions = [a for s in policy("reader-policy.json")["Statement"] for a in s["Action"]]
    patterns = [re.compile("^" + re.escape(a).replace(r"\*", ".*") + "$") for a in actions]
    for label, *_ in PROBES:
        assert any(p.match(label) for p in patterns), label


def test_executor_policy_protects_the_protection_tag() -> None:
    statements = {s["Sid"]: s for s in policy("executor-policy.json")["Statement"]}
    tamper = statements["DenyProtectionTagTampering"]
    assert tamper["Effect"] == "Deny"
    assert tamper["Condition"]["ForAnyValue:StringEquals"]["aws:TagKeys"] == ["finops:protected"]
    assert "ec2:TerminateInstances" not in json.dumps(statements)


def test_cloudformation_matches_the_json_policies() -> None:
    resources = cfn()["Resources"]
    reader = resources["ReaderRole"]["Properties"]
    executor = resources["ExecutorRole"]["Properties"]
    assert reader["RoleName"] == "secforge-finops-reader"
    assert reader["Policies"][0]["PolicyDocument"] == policy("reader-policy.json")
    assert executor["Policies"][0]["PolicyName"] == "secforge-finops-executor"
    assert executor["Policies"][0]["PolicyDocument"] == policy("executor-policy.json")
    assert resources["ExecutorRole"]["Condition"] == "WithExecutor"
    trust = executor["AssumeRolePolicyDocument"]["Statement"][0]
    assert trust["Condition"]["StringEquals"]["sts:ExternalId"] == {"Ref": "ExecutorExternalId"}
    assert cfn()["Parameters"]["CreateExecutor"]["Default"] == "false"


def test_terraform_reads_the_same_json_files() -> None:
    main = (IAM / "terraform" / "main.tf").read_text(encoding="utf-8")
    assert 'file("${path.module}/../reader-policy.json")' in main
    assert '"finops:protected", var.protected_tag_key' in main
    assert 'name   = "secforge-finops-executor"' in main
    assert "count                = var.create_executor ? 1 : 0" in main


def test_render_iam_uses_the_configured_key(tmp_path: Path) -> None:
    written = onboarding.render_iam(tmp_path, "acme:protegido")
    names = {path.relative_to(tmp_path).as_posix() for path in written}
    assert {"reader-policy.json", "member-account-roles.yaml", "terraform/main.tf"} <= names
    rendered = json.loads((tmp_path / "executor-policy.json").read_text(encoding="utf-8"))
    statements = {s["Sid"]: s for s in rendered["Statement"]}
    tamper = statements["DenyProtectionTagTampering"]["Condition"]["ForAnyValue:StringEquals"]
    assert tamper["aws:TagKeys"] == ["acme:protegido"]
    protected = statements["DenyProtected"]["Condition"]["StringEquals"]
    assert protected == {"aws:ResourceTag/acme:protegido": "true"}
    assert "finops:protected" not in (tmp_path / "member-account-roles.yaml").read_text()
    assert not any(name.endswith(".py") for name in names)


def frontmatter(text: str) -> dict[str, str]:
    match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    assert match, "SKILL.md sem frontmatter"
    data: dict[str, str] = yaml.safe_load(match.group(1))
    return data


def skill_texts() -> dict[str, str]:
    return {
        path.relative_to(SKILL).as_posix(): path.read_text(encoding="utf-8")
        for path in SKILL.rglob("*.md")
    }


def test_skill_frontmatter() -> None:
    meta = frontmatter((SKILL / "SKILL.md").read_text(encoding="utf-8"))
    assert meta["name"] == "finops-aws"
    assert "secforge-finops" in meta["description"]
    assert len(meta["description"]) <= 1024


def test_skill_only_mentions_existing_tools() -> None:
    mentioned = set()
    for text in skill_texts().values():
        mentioned |= set(re.findall(r"\b(?:get|list|propose|approve|execute)_[a-z_]+\b", text))
    assert mentioned
    known = {*EXPOSED_TOOLS, *PLAN_TOOLS}
    assert mentioned <= known, mentioned - known


def test_skill_links_exist() -> None:
    for name, text in skill_texts().items():
        for link in re.findall(r"\]\(([^)#]+\.md)\)", text):
            assert (SKILL / Path(name).parent / link).exists(), (name, link)


@pytest.mark.parametrize("verb", ["delete", "stop", "terminate", "release", "modify", "create"])
def test_skill_never_shows_mutating_aws_commands(verb: str) -> None:
    for text in skill_texts().values():
        assert not re.search(rf"\baws [a-z0-9-]+ {verb}-", text)
