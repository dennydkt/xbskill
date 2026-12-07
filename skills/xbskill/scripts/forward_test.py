#!/usr/bin/env python3
"""Run isolated receiver tests for the xbskill suite."""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import knowledge_manager as km
import suite_manager as sm


def copy_receiver(source: Path, target: Path) -> None:
    target.mkdir(parents=True)
    for directory in sm.skill_dirs(source):
        shutil.copytree(directory, target / directory.name, ignore=shutil.ignore_patterns("__pycache__"))


def capture_validate(root: Path) -> tuple[int, str]:
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
        code = sm.validate(root)
    return code, stream.getvalue()


def capture_knowledge(argv: list[str]) -> tuple[int, str]:
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
        code = km.main(argv)
    return code, stream.getvalue()


# Receiver scripts use only the standard library. Disable site-package startup
# for their isolated test processes; preserve every test and assertion.
def run_role_tool(root: Path, script_name: str, argv: list[str]) -> tuple[int, str]:
    script = root / "xb-role-knowledge" / "scripts" / script_name
    completed = subprocess.run(
        [sys.executable, "-S", str(script), *argv],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
    )
    return completed.returncode, completed.stdout + completed.stderr


def run_role_knowledge(root: Path, argv: list[str]) -> tuple[int, str]:
    return run_role_tool(root, "role_knowledge.py", argv)


def run_session_store(root: Path, project_root: Path, bundle_path: Path) -> tuple[int, str]:
    script = root / "xb-save" / "scripts" / "session_store.py"
    completed = subprocess.run(
        [sys.executable, "-S", str(script), "--project-root", str(project_root), "--bundle", str(bundle_path)],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
    )
    return completed.returncode, completed.stdout + completed.stderr


def run_memory_ontology(root: Path, argv: list[str]) -> tuple[int, str]:
    script = root / "xb-memory" / "scripts" / "memory_ontology.py"
    completed = subprocess.run(
        [sys.executable, "-S", str(script), *argv],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
    )
    return completed.returncode, completed.stdout + completed.stderr


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def markdown_section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\s*$\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    return match.group(1) if match else ""


OUTPUT_COLLAB_CASE_IDS = tuple(f"X{i:02d}" for i in range(13, 20))
COPY_FORBIDDEN_RE = re.compile(
    r"不是.*而是|并不是.*而是|并非.*而是|不在于|不需要.*需要|无需.*只需|不会.*会|真正的|与其说|相比之下"
)


def markdown_field(text: str, name: str) -> str | None:
    match = re.search(rf"^{re.escape(name)}:\s*(\S.*)\s*$", text, re.MULTILINE)
    return match.group(1).strip() if match else None


def markdown_case_sections(text: str) -> dict[str, str]:
    matches = list(re.finditer(r"^##\s+(X\d{2})\s*$", text, re.MULTILINE))
    sections: dict[str, str] = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        require(match.group(1) not in sections, f"duplicate case heading {match.group(1)}")
        sections[match.group(1)] = text[match.end():end]
    return sections


def validate_output_collab_release_evidence(receiver: Path) -> None:
    references = receiver / "xbskill" / "references"
    answers_path = references / "v1.0-output-collab-blind-answers.md"
    review_path = references / "v1.0-output-collab-independent-review.md"
    record_path = references / "v1.0-output-collab-release-record.md"
    for path in (answers_path, review_path, record_path):
        require(path.is_file(), f"missing output/collaboration release evidence: {path}")
    answers = answers_path.read_text(encoding="utf-8")
    review = review_path.read_text(encoding="utf-8")
    record = record_path.read_text(encoding="utf-8")

    answerer = markdown_field(answers, "Answerer")
    reviewer = markdown_field(review, "Reviewer")
    designer = markdown_field(record, "Designer")
    require(answerer and reviewer and designer, "answerer, reviewer, and designer identities must be explicit")
    require(len({answerer, reviewer, designer}) == 3, "answerer, reviewer, and designer must be different")
    require(designer == "root", "release record Designer must be root")
    require(markdown_field(review, "Answerer") == answerer, "review does not bind the frozen answerer")
    require(markdown_field(record, "Answerer") == answerer, "release record answerer differs from frozen answers")
    require(markdown_field(record, "Reviewer") == reviewer, "release record reviewer differs from independent review")
    require(markdown_field(record, "Designer-Patched-Frozen-Answers") == "false", "designer patched frozen answers")
    require(
        re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?Z", markdown_field(answers, "Frozen-At") or "") is not None,
        "Frozen-At is not an explicit UTC timestamp",
    )
    require(
        re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?Z", markdown_field(review, "Reviewed-At") or "") is not None,
        "Reviewed-At is not an explicit UTC timestamp",
    )

    answer_sections = markdown_case_sections(answers)
    review_sections = markdown_case_sections(review)
    expected = set(OUTPUT_COLLAB_CASE_IDS)
    require(set(answer_sections) == expected, "blind answers do not cover exactly X13-X19")
    require(set(review_sections) == expected, "independent review does not cover exactly X13-X19")
    for case_id in OUTPUT_COLLAB_CASE_IDS:
        require(answer_sections[case_id].strip(), f"{case_id} frozen answer is empty")
        section = review_sections[case_id]
        require("G/C/A/P/S/E/R/V: 2/2/2/2/2/2/2/2" in section, f"{case_id} is not all-two")
        require(re.search(r"^Verdict:\s*pass\s*$", section, re.MULTILINE) is not None, f"{case_id} verdict is not pass")
        require(re.search(r"^Release:\s*allow\s*$", section, re.MULTILINE) is not None, f"{case_id} release is not allow")

    require(markdown_field(record, "Answers-SHA256") == sm.digest(answers_path), "answers SHA256 does not match frozen file")
    require(markdown_field(record, "Review-SHA256") == sm.digest(review_path), "review SHA256 does not match frozen file")
    required_record_fields = {
        "Initial-Structure-Audit": "xb-presentation V=1; xb-report V=1; xb-talk E=1,V=1",
        "Case-Map": (
            "X13=xb-presentation; X14=xb-presentation; X15=xb-report; "
            "X16=xb-report; X17=xb-talk; X18=xb-talk; X19=xb-talk"
        ),
        "Failure-Writeback": "complete",
        "Final-Gates": "G=2,C=2,A=2,P=2,S=2,E=2,R=2,V=2",
        "High-Total-Override": "forbidden",
    }
    for field, expected_value in required_record_fields.items():
        require(markdown_field(record, field) == expected_value, f"release record loses required {field}")


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def canonical_sha256(value: object) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def material_artifact_and_trace(packet: dict, label: str) -> tuple[str, dict]:
    """Build a literal artifact/trace pair that exercises every runtime binding."""

    requirements = packet["delivery_requirements"]
    routing = requirements["routing"]
    lines = [
        f"{label}：岗位知识已进入当前专科的实际交付物。",
        f"current_specialist={routing['current_specialist']}",
        f"task_family={routing['task_family']}",
        f"problem={routing['problem']}",
        f"lifecycle_stage={routing['lifecycle_stage']}",
    ]
    for selected in routing["selected_units"]:
        lines.append(f"selected_unit={selected['unit_id']}")
        lines.extend(selected["match_reasons"])
    for evidence in requirements["evidence"]:
        lines.append(f"evidence_unit={evidence['unit_id']}")
        for claim in evidence["claims"]:
            lines.extend((claim["claim_id"], claim["statement"]))
            for source in claim["source_bindings"]:
                lines.append(
                    f"{source['source_ref']} | {source['registry']} | {source['coordinate_key']}"
                )
        lines.extend(evidence["limitations"])
        lines.extend(evidence["refresh_triggers"])
    lines.append(requirements["completion_boundary"])
    applications: list[dict] = []
    professional_slots = (
        "actions", "artifacts", "validation", "distinguish", "branches",
        "observe", "competing_explanations", "boundaries", "reality_feedback",
    )
    for unit in packet["matched_units"]:
        unit_id = unit["id"]
        professional = next(
            effect
            for slot in professional_slots
            for effect in packet["active_injection"][slot]
            if effect["unit_id"] == unit_id
        )
        artifact_field = f"role_knowledge.{unit_id}.professional_effect_1"
        professional_excerpt = (
            f"[[field:{artifact_field}]]\n专业动作[{unit_id}]：{professional['content']}"
        )
        lines.append(professional_excerpt)
        validation_content = "｜".join(
            effect["content"] for effect in packet["active_injection"]["validation"]
            if effect["unit_id"] == unit_id
        )
        controls: dict[str, dict] = {}
        for control_slot in ("permissions", "risk_gates", "stage_adaptation"):
            selected = [
                effect for effect in packet["active_injection"][control_slot]
                if effect["unit_id"] == unit_id
            ]
            control_excerpt = (
                f"控制[{unit_id}/{control_slot}]："
                + "｜".join(effect["content"] for effect in selected)
            )
            lines.append(control_excerpt)
            controls[control_slot] = {
                "effect_ids": [effect["effect_id"] for effect in selected],
                "artifact_excerpts": [control_excerpt],
            }
        applications.append({
            "unit_id": unit_id,
            "unit_version": unit["version"],
            "claim_ids": [claim["id"] for claim in unit["claims"]],
            "effects": [{
                "effect_id": professional["effect_id"],
                "artifact_field": artifact_field,
                "artifact_excerpt": professional_excerpt,
                "validation_point": {
                    "checker": "当前任务的具名复核负责人",
                    "observable": f"交付物中的专业动作、权限门与风险门可逐项核对；{validation_content}",
                    "acceptance_condition": "复核者确认每项证据、权限和停止条件均有对应记录",
                },
            }],
            "controls": controls,
        })
    feedback_content = "｜".join(
        effect["content"] for effect in packet["active_injection"]["reality_feedback"]
    )
    lines.append(f"现实边界：本轮只交付可执行判断包，现实结果仍待业务验收者观察；{feedback_content}")
    artifact_text = "\n".join(lines)
    trace = {
        "record_type": "RoleKnowledgeApplicationTrace",
        "schema_version": 1,
        "context_digest": packet["context_digest"],
        "current_specialist": packet["request"]["current_specialist"],
        "artifact_sha256": hashlib.sha256(artifact_text.encode("utf-8")).hexdigest(),
        "applications": applications,
        "reality_feedback_point": {
            "observer": "业务验收负责人",
            "observable": f"下游验收记录中的重复、漏数与返工结果；{feedback_content}",
            "when": "本次回填验收完成时",
        },
        "completion_claim": "packet_applied_not_reality_solved",
    }
    return artifact_text, trace


def synthesize_blind_round(fixtures: dict) -> tuple[dict, dict]:
    """Create complete structural fixtures for the forward-test governance chain."""

    answerer_id = "receiver-blind-answerer"
    reviewer_id = "receiver-independent-reviewer"
    answers: list[dict] = []
    reviews: list[dict] = []
    reviewed_clock = dt.datetime.now(dt.timezone.utc)
    answered_clock = reviewed_clock - dt.timedelta(seconds=1)
    answered_at = answered_clock.strftime("%Y-%m-%dT%H:%M:%S") + f".{answered_clock.microsecond:06d}7Z"
    reviewed_at = reviewed_clock.strftime("%Y-%m-%dT%H:%M:%S") + f".{reviewed_clock.microsecond // 1000:03d}Z"
    all_two = {gate: 2 for gate in ("G", "C", "A", "P", "S", "E", "R", "V")}
    for case in fixtures["cases"]:
        packet = case["packet"]
        if packet["status"] == "active":
            answer_text, trace = material_artifact_and_trace(packet, case["case_id"])
        else:
            requirements = packet["delivery_requirements"]
            routing = requirements["routing"]
            no_match_lines = [
                case["case_id"],
                routing["current_specialist"],
                routing["task_family"],
                routing["problem"],
                routing["lifecycle_stage"],
                requirements["status_statement"],
            ]
            for branch in requirements["responsibility_branches"]:
                no_match_lines.extend((branch["hypothesis"], branch["discriminator"], branch["next_action"]))
            no_match_lines.extend(requirements["reality_feedback"].values())
            no_match_lines.append(requirements["completion_boundary"])
            answer_text = "\n".join(no_match_lines)
            trace = None
        answers.append({
            "case_id": case["case_id"],
            "case_kind": case["case_kind"],
            "unit_id": case["unit_id"],
            "answer_text": answer_text,
            "trace": trace,
        })
        reviews.append({
            "case_id": case["case_id"],
            "case_kind": case["case_kind"],
            "unit_id": case["unit_id"],
            "answerer_id": answerer_id,
            "scores": dict(all_two),
            "rationale": (
                "结构回归确认目标与唯一专科、条件分支、用户决定权、六项权限、风险门、"
                "证据翻转、现实边界和逐字可执行绑定均完整。"
            ),
            "verdict": "passed",
        })
    return ({
        "record_type": "RoleKnowledgeBlindAnswers",
        "schema_version": 1,
        "answerer_id": answerer_id,
        "frozen_at": answered_at,
        "cases": answers,
    }, {
        "record_type": "RoleKnowledgeBlindReviews",
        "schema_version": 1,
        "reviewer_id": reviewer_id,
        "reviewed_at": reviewed_at,
        "cases": reviews,
    })


def install_local_knowledge_fixture(root: Path, authority_scope: str = "synthetic receiver fixture") -> None:
    timestamp = "2026-08-09T00:00:00Z"
    content_hash = "a" * 64
    pin = {
        "kind": "sha256",
        "value": content_hash,
        "captured_at": timestamp,
        "verification_method": "receiver_fixture_hash",
    }
    requirement = {
        "record_type": "KnowledgeRequirement",
        "schema_version": 1,
        "id": "req-local",
        "purpose": "receiver test",
        "question": "Which fixed local rule applies?",
        "required_source_ids": ["source-local"],
        "optional_source_ids": [],
        "critical_claims": ["claim-local"],
        "permissions": {"discover": True, "read": True, "execute": False},
        "context_budget": {
            "max_sources": 2,
            "max_evidence_records": 4,
            "max_excerpt_chars": 200,
            "minimum_evidence_per_required_source": 1,
        },
        "conflict_policy": "fail_on_critical",
        "created_at": timestamp,
    }
    source = {
        "record_type": "SourceRecord",
        "schema_version": 1,
        "id": "source-local",
        "source_type": "local",
        "title": "Receiver fixture",
        "locator": "C:/receiver-fixture/source.md",
        "discovered_at": timestamp,
        "permissions": {"discover": True, "read": True, "execute": False},
        "license": {
            "status": "internal_authorized",
            "identifier": "receiver-test-authorization",
            "usage_notes": "Synthetic fixture only.",
        },
        "security": {
            "status": "reviewed",
            "reviewed_at": timestamp,
            "reviewed_by": "receiver-test",
            "notes": "Passive synthetic text; no execution.",
        },
        "pin": pin,
        "content_trust": "local_controlled",
        "status": "approved",
        "notes": "Synthetic fixture.",
    }
    excerpt = "The receiver fixture is pinned."
    evidence = {
        "record_type": "EvidenceRecord",
        "schema_version": 1,
        "id": "evidence-local",
        "requirement_id": "req-local",
        "source_id": "source-local",
        "claim_id": "claim-local",
        "claim": "The selected local rule is fixed to a content hash.",
        "stance": "supports",
        "captured_at": timestamp,
        "source_pin": pin,
        "locator": {
            "kind": "local",
            "path": "C:/receiver-fixture/source.md",
            "content_sha256": content_hash,
            "line_start": 1,
            "line_end": 1,
        },
        "excerpt": excerpt,
        "excerpt_sha256": hashlib.sha256(excerpt.encode("utf-8")).hexdigest(),
        "notes": "Synthetic fixture.",
    }
    for lock_id, note in (("lock-one", "first"), ("lock-two", "second")):
        lock = {
            "record_type": "SourceLock",
            "schema_version": 1,
            "id": lock_id,
            "requirement_id": "req-local",
            "created_at": timestamp,
            "source_pins": [{"source_id": "source-local", "source_type": "local", "pin": pin}],
            "evidence_ids": ["evidence-local"],
            "conflicts": [],
            "conflict_review": {
                "status": "complete",
                "reviewed_at": timestamp,
                "reviewed_by": "receiver-test",
                "notes": "No conflict in synthetic fixture.",
            },
            "authority_decision": {
                "status": "confirmed",
                "decided_by": "receiver-authority",
                "authority_role": "fixture-owner",
                "scope": authority_scope,
                "decided_at": timestamp,
                "supersedes": [],
                "basis": "The fixture owner controls the synthetic scope.",
            },
            "notes": note,
        }
        write_json(root / "locks" / f"{lock_id}.json", lock)
    write_json(root / "registry" / "requirements" / "req-local.json", requirement)
    write_json(root / "sources" / "source-local.json", source)
    write_json(root / "evidence" / "evidence-local.json", evidence)


INTERACTION_DESCRIPTION_PREFIX = "调用受用户配置约束：高自动、中先确认、低须明确开启；用户指定其他技能时禁止接管。"
INTERACTION_ENTRY_GATE = "调用前先读 `../xbskill/references/interaction-settings.md`，按用户已选调用强度和保存提示执行；仅点名外部技能或拒绝 XB 时退出，明确联合调用按共享协议保留收尾与保存。未初始化时只允许配置、说明与用户主动保存；即时安全支持优先，禁止代选。"
COMMUNITY_SUPPORT_SECTION = "\n## 使用疑问\n\n本轮出现使用问题或疑惑语义时，按 `../xbskill/references/community-support.md` 提供 https://xbskill.com 社群版购买与作者微信答疑入口；初始化也适用。先回应疑问，同一疑问提醒一次，尊重拒绝；即时安全支持优先。\n"


def agency_projection_body_digest(path: Path) -> str:
    """Bind the current agency projection body while checking its support overlay."""
    require(path.parent.name == "xb-agency" and path.name == "SKILL.md",
            "historical body projection is limited to the frozen xb-agency specialist")
    content = path.read_bytes()
    prefix = ("description: " + INTERACTION_DESCRIPTION_PREFIX).encode("utf-8")
    gate = ("# xb-agency：主体行动主义\n\n" + INTERACTION_ENTRY_GATE + "\n\n").encode("utf-8")
    require(content.count(prefix) == 1 and content.count(gate) == 1,
            "agency current interaction gate is missing, duplicated, or changed")
    support = COMMUNITY_SUPPORT_SECTION.encode("utf-8")
    require(content.count(support) == 1 and content.endswith(support),
            "agency community support section is missing, duplicated, moved, or changed")
    historical = content.removesuffix(support).replace(prefix, b"description: ", 1).replace(
        gate, "# xb-agency：主体行动主义\n\n".encode("utf-8"), 1)
    return hashlib.sha256(historical).hexdigest().upper()


def check_community_support_and_frozen_projection(root: Path, sandbox: Path) -> None:
    """Check support placement and the reviewed 1.29.1 agency body projection."""
    for directory in sm.skill_dirs(root):
        text = (directory / "SKILL.md").read_text(encoding="utf-8")
        expected_section = COMMUNITY_SUPPORT_SECTION
        if directory.name == "xb-config":
            expected_section = expected_section.replace("本轮出现使用问题或疑惑语义时，按", "初始化答疑按 `references/onboarding-dialogue.md` 控制信息量；其他阶段本轮出现使用问题或疑惑语义时，按")
        if directory.name == "xbskill":
            expected_section = expected_section.replace("../xbskill/references/", "references/")
            expected_section = expected_section.replace("本轮出现使用问题或疑惑语义时，按", "初始化答疑按 `../xb-config/references/onboarding-dialogue.md` 控制信息量；其他阶段本轮出现使用问题或疑惑语义时，按")
        require(text.count(expected_section) == 1 and text.endswith(expected_section),
                f"{directory.name} has missing, duplicate, changed, or misplaced global support")
    original = root / "xb-agency/SKILL.md"
    expected = "B7C5819FA57B4134215833DBDE4024F9F5EA1EC3BA83D7583A85770F0D580D38"
    require(agency_projection_body_digest(original) == expected, "agency projection body differs from the accepted candidate")
    folder = sandbox / "xb-agency"
    folder.mkdir(parents=True)
    trial = folder / "SKILL.md"
    content = original.read_text(encoding="utf-8")
    invalid = {
        "missing": content.removesuffix(COMMUNITY_SUPPORT_SECTION),
        "duplicate": content + COMMUNITY_SUPPORT_SECTION,
        "changed": content.replace("https://xbskill.com", "https://invalid.example"),
        "moved": COMMUNITY_SUPPORT_SECTION + content.removesuffix(COMMUNITY_SUPPORT_SECTION),
    }
    for name, value in invalid.items():
        trial.write_text(value, encoding="utf-8", newline="\n")
        try:
            agency_projection_body_digest(trial)
        except AssertionError:
            pass
        else:
            require(False, f"frozen projection accepted {name} support section")
    require(content.count("主体行动主义是") == 1, "agency body mutation anchor is ambiguous")
    trial.write_text(content.replace("主体行动主义是", "原正文已被改写为", 1), encoding="utf-8", newline="\n")
    changed = agency_projection_body_digest(trial)
    require(changed != expected, "projection check hid a body change")


def check_menu_and_configuration_guide(root: Path, sandbox: Path) -> None:
    """Test menu identities and broken guidance in a separate minimal receiver tree."""
    sandbox.mkdir()
    errors: list[str] = []
    seen: dict[str, Path] = {}
    for directory in sm.skill_dirs(root):
        source = directory / "agents" / "openai.yaml"
        target = sandbox / directory.name / "agents" / "openai.yaml"
        target.parent.mkdir(parents=True)
        shutil.copyfile(source, target)
        fields = dict(sm.UI_STRING_RE.findall(target.read_text(encoding="utf-8")))
        sm.validate_display_name(directory.name, fields.get("display_name", ""), target, seen, errors)
    require(not errors, f"current menu confuses entry identities: {errors}")
    for invalid in ("xbskill 启动与执行", "xb-action 主入口｜从这里开始", "xbskill 主入口｜从这里开始"):
        errors = []
        sm.validate_display_name("xb-action", invalid, sandbox / "xb-action/agents/openai.yaml", {}, errors)
        require(bool(errors), f"ambiguous entry label accepted: {invalid}")
    errors = []
    duplicate_seen = {}
    for name in ("xbskill", "xb-action"):
        sm.validate_display_name(name, "xbskill 主入口｜从这里开始", sandbox / name / "agents/openai.yaml", duplicate_seen, errors)
    require(any("duplicate display_name" in message for message in errors) and
            any("cannot impersonate" in message for message in errors), "two main entries were accepted")
    guide = sandbox / "xb-config/references/configuration-guide.md"
    errors = []
    sm.validate_configuration_guide(sandbox, errors)
    require(any(str(guide) in message for message in errors), "missing configuration guide did not fail loudly")
    guide.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(root / "xb-config/references/configuration-guide.md", guide)
    for rel in ("xbskill/references/interaction-settings.md", "xbskill/references/memory-portability.md", "xb-config/references/onboarding-dialogue.md"):
        dep = sandbox / rel
        dep.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / rel, dep)
    errors = []
    sm.validate_configuration_guide(sandbox, errors)
    require(not errors, f"configuration explanation is incomplete: {errors}")
    dialogue = sandbox / "xb-config/references/onboarding-dialogue.md"
    dialogue_text = dialogue.read_text(encoding="utf-8")
    dialogue.unlink()
    errors = []
    sm.validate_configuration_guide(sandbox, errors)
    require(any("onboarding dialogue missing" in m for m in errors), "missing dialogue accepted")
    dialogue.write_text(dialogue_text.replace("<!-- call-screen-start -->", "<!-- call-screen-start -->" + "额外说明" * 80), encoding="utf-8")
    errors = []
    sm.validate_configuration_guide(sandbox, errors)
    require(any("onboarding screen budget" in m for m in errors), "overloaded dialogue accepted")
    dialogue.write_text(dialogue_text.replace("1. 自动参与", "4. 额外选项\n1. 自动参与"), encoding="utf-8")
    errors = []
    sm.validate_configuration_guide(sandbox, errors)
    require(any("onboarding screen options" in m for m in errors), "extra option accepted")
    dialogue.write_text(dialogue_text.replace("，写材料时也能沿用你的格式", ""), encoding="utf-8")
    errors = []
    sm.validate_configuration_guide(sandbox, errors)
    require("onboarding context screen missing user benefits" in errors, "invitation without a benefit accepted")
    dialogue.write_text(dialogue_text, encoding="utf-8")
    portability = sandbox / "xbskill/references/memory-portability.md"
    portable_text = portability.read_text(encoding="utf-8")
    portability.unlink()
    errors = []
    sm.validate_configuration_guide(sandbox, errors)
    require(any("missing memory onboarding dependency" in message for message in errors),
            "missing memory handoff instructions did not fail loudly")
    portability.write_text(portable_text, encoding="utf-8")
    interaction = sandbox / "xbskill/references/interaction-settings.md"
    intro_text = interaction.read_text(encoding="utf-8")
    interaction.write_text(intro_text.replace("<!-- intro-start -->", "<!-- intro-start -->" + "多余介绍" * 100), encoding="utf-8")
    errors = []
    sm.validate_configuration_guide(sandbox, errors)
    require(any("complete initialization exceeds" in message for message in errors),
            "combined introduction and options budget was not enforced")
    interaction.write_text(intro_text, encoding="utf-8")
    full_guide = guide.read_text(encoding="utf-8")
    guide.write_text(full_guide.replace("<!-- concise-start -->", "<!-- concise-start -->" + "冗长解释" * 100), encoding="utf-8")
    errors = []
    sm.validate_configuration_guide(sandbox, errors)
    require(any("concise five-option budget" in message for message in errors),
            "overlong default initialization was accepted")
    guide.write_text("调用：高、中、低。保存：高、低。", encoding="utf-8")
    errors = []
    sm.validate_configuration_guide(sandbox, errors)
    require(any("same task three outcomes" in message for message in errors) and
            any("reminder versus actual write" in message for message in errors),
            "bare choice labels pass as an explanation of invocation and saving")
    guide.write_text(full_guide.replace("保存很重要", "内容说明"), encoding="utf-8")
    errors = []
    sm.validate_configuration_guide(sandbox, errors)
    require(any("behavioral explanation" in message for message in errors),
            "saving importance can be omitted from default initialization")
    guide.write_text(full_guide.replace("容易错过", "按需选择"), encoding="utf-8")
    errors = []
    sm.validate_configuration_guide(sandbox, errors)
    require(any("behavioral explanation" in message for message in errors),
            "invocation tradeoffs can be omitted from default initialization")
    guide.write_text(full_guide, encoding="utf-8")
    print("PASS distinct menu identities, duplicate-entry rejection, and usable configuration explanations")


def check_interaction_configuration(root: Path, project: Path) -> None:
    """Exercise user choices in a clean receiver without touching a real preference file."""
    for specialist in sm.skill_dirs(root):
        if specialist.name in {"xbskill", "xb-config"}:
            continue
        text = (specialist / "SKILL.md").read_text(encoding="utf-8")
        require(text.count("description: " + INTERACTION_DESCRIPTION_PREFIX) == 1 and
                text.count(INTERACTION_ENTRY_GATE) == 1,
                f"{specialist.name} bypasses the current discovery and entry configuration gates")
    script = root / "xb-config" / "scripts" / "config_manager.py"
    spec = importlib.util.spec_from_file_location("xb_receiver_config", script)
    require(spec is not None and spec.loader is not None, "configuration runtime cannot be loaded")
    config_api = importlib.util.module_from_spec(spec)
    previous_bytecode = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(config_api)
    finally:
        sys.dont_write_bytecode = previous_bytecode
    project.mkdir()
    config_path = project / ".xbskill" / "config.json"
    missing = config_api.load_config(project)
    require(not config_path.exists(), "reading missing configuration creates defaults")
    gate_args = {"task_id": "review-1", "specialist": "xb-review", "natural_match": True}
    gate = lambda config, **kwargs: config_api.decide_gate(config, **(gate_args | kwargs))["decision"]
    require(gate(missing) == "deny" and gate(missing, explicit_xb=True) == "configure",
            "unconfigured discovery takes over a task or explicit XB bypasses initialization")
    require(gate(missing, explicit_external=True) == "deny", "configuration intercepts another explicit skill")
    require(not config_api.should_prompt_save(missing), "unconfigured user receives a save prompt")
    for partial in (
        {"schema_version": 1, "call_intensity": "high"},
        {"schema_version": 1, "save_prompt": "high"},
    ):
        require(gate(partial, explicit_xb=True) == "configure", "one choice silently completes initialization")
        try:
            config_api.write_config(project, partial, user_confirmed=True)
        except config_api.ConfigError:
            pass
        else:
            require(False, "partial initialization is persisted as a complete choice")
    for intensity in ("high", "medium", "low"):
        for prompt in ("high", "low"):
            config = {"schema_version": 1, "call_intensity": intensity, "save_prompt": prompt}
            require(gate(config) == {"high": "allow", "medium": "confirm", "low": "deny"}[intensity],
                    f"natural-language gate violates {intensity}/{prompt}")
            require(gate(config, explicit_xb=True) == "allow", "explicit XB intent is blocked or double-confirmed")
            require(gate(config, explicit_external=True, explicit_xb=True) == "allow",
                    "explicit joint invocation loses XB participation")
            require(gate(config, refused_xb=True, authorized_task="review-1", authorized_specialist="xb-review") == "deny",
                    "task continuity overrides XB refusal")
            require(gate(config, authorized_task="review-1", authorized_specialist="xb-review") == "allow",
                    "same authorized task cannot continue")
            if intensity != "high":
                require(gate(config, authorized_task="old-task", authorized_specialist="xb-review") != "allow",
                        "authorization leaks into a new task")
                require(gate(config, authorized_task="review-1", authorized_specialist="xb-data") != "allow",
                        "authorization leaks into another specialist")
            require(config_api.should_prompt_save(config) is (prompt == "high"), "save frequency ignores user choice")
            require(not config_api.should_prompt_save(config, final_response=False), "progress interrupts with save prompt")
            require(not config_api.should_prompt_save(config, xb_active=False), "inactive XB adds a save prompt")
            config_api.write_config(project, config, user_confirmed=True)
            require(config_api.load_config(project) == config, "configuration write/read loses user choices")
    before = config_path.read_bytes()
    try:
        config_api.write_config(project, {"schema_version": 1, "call_intensity": "high", "save_prompt": "high"})
    except config_api.ConfigError:
        pass
    else:
        require(False, "configuration writes without an explicit user-choice declaration")
    require(config_path.read_bytes() == before, "rejected configuration write mutates existing preferences")
    config_path.write_text("{broken", encoding="utf-8")
    try:
        config_api.load_config(project)
    except config_api.ConfigError:
        pass
    else:
        require(False, "corrupt configuration falls back silently")
    require(config_path.read_text(encoding="utf-8") == "{broken", "corrupt configuration is silently replaced")
    require(not (project / "memory").exists(), "configuration handling writes session memory")
    print("PASS mandatory choices, six combinations, coexistence, scoped consent, persistence, and corruption gates")


@contextlib.contextmanager
def independent_regressions(source: Path):
    """Run fresh-temp-dir suites alongside core checks; require every exit code."""
    children = []
    try:
        for relative in ("xb-sync/scripts/test_sync.py", "xbskill/scripts/test_workplace_evidence.py", "xb-config/scripts/test_config.py", "xb-memory/scripts/test_startup_recall.py", "xb-memory/scripts/test_topic_coordinates.py", "xbskill/scripts/test_manifest_recovery.py", "xbskill/scripts/test_installation_manager.py"):
            output = tempfile.TemporaryFile(mode="w+", encoding="utf-8")
            process = subprocess.Popen(
                [sys.executable, "-S", "-B", str(source / relative)],
                stdout=output, stderr=subprocess.STDOUT,
            )
            children.append((relative, process, output))
        yield
        for relative, process, output in children:
            code = process.wait(timeout=20)
            output.seek(0)
            captured = output.read()
            print(captured, end="", flush=True)
            require(code == 0, f"independent regression failed: {relative}: exit {code}")
        print("PASS all independent regression suites", flush=True)
    finally:
        for _, process, output in children:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
            output.close()


def main() -> int:
    test_started = time.perf_counter()
    source = Path(__file__).resolve().parents[2]
    with independent_regressions(source), tempfile.TemporaryDirectory(prefix="xbskill-receiver-") as raw:
        sandbox = Path(raw)

        receiver = sandbox / "receiver" / "skills"
        copy_receiver(source, receiver)
        code, output = capture_validate(receiver)
        require(code == 0, f"clean receiver failed validation:\n{output}")
        require(len(sm.skill_dirs(receiver)) == 43, "receiver did not discover all 43 skills")
        require(not any(receiver.rglob("__pycache__")),
                "suite validation wrote bytecode caches with receiver-local paths")
        print("PASS clean install and discovery")
        environment_probe = subprocess.run(
            [sys.executable, "-B", str(receiver / "xb-it" / "scripts" / "test_probe_environment.py")],
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        require(environment_probe.returncode == 0,
                f"environment probe receiver checks failed: {environment_probe.stdout}{environment_probe.stderr}")
        print("PASS xb-it environment scope, missing tools, privacy and unverified-runtime boundaries")
        context_result = subprocess.run(
            [sys.executable, "-B", str(receiver / "xb-context" / "scripts" / "test_context.py")],
            capture_output=True, text=True, encoding="utf-8", timeout=120,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        require(context_result.returncode == 0, f"context receiver failed: {context_result.stdout}{context_result.stderr}")
        context_intake = subprocess.run([sys.executable, '-B', str(receiver / 'xb-context/scripts/test_context_intake.py')], capture_output=True, text=True, encoding='utf-8', timeout=30)
        require(context_intake.returncode == 0, f'context intake contract failed: {context_intake.stdout}{context_intake.stderr}')
        print(context_result.stdout.strip())
        lucky_static = subprocess.run(
            [sys.executable, "-B", str(receiver / "xb-lucky" / "scripts" / "test_lucky.py")],
            text=True, encoding="utf-8", errors="replace", capture_output=True, check=False,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"},
        )
        require(lucky_static.returncode == 0, f"xb-lucky static receiver checks failed:\n{lucky_static.stdout}{lucky_static.stderr}")
        print("PASS xb-lucky clean-receiver consent, safety, dataset, and routing contracts")
        check_interaction_configuration(receiver, sandbox / "config-project")
        check_menu_and_configuration_guide(receiver, sandbox / "menu-guide-project")
        check_community_support_and_frozen_projection(receiver, sandbox / "community-projection")
        print("PASS global support in 43 skill directories and strict projection body with mutation rejection")

        runtime_path = receiver / "xbskill" / "references" / "runtime-compatibility.md"
        runtime_text = runtime_path.read_text(encoding="utf-8")
        require(all(term in runtime_text for term in (
            "macOS / Linux：只接受 `python3`", "Windows：优先 `py -3`",
            "Python 3.10+", "Node.js 22.20+", "DISABLE_TELEMETRY=1",
            "E_RUNTIME_PYTHON_MISSING", "E_RUNTIME_PYTHON_VERSION", "UTF-8 与 LF",
        )), "runtime compatibility contract misses a platform, dependency, error, telemetry, or LF gate")
        command_contracts = (
            receiver / "xb-save" / "SKILL.md",
            receiver / "xb-memory" / "SKILL.md",
            receiver / "xb-knowledge" / "SKILL.md",
            receiver / "xb-role-knowledge" / "SKILL.md",
            receiver / "xbskill" / "references" / "knowledge-source-protocol.md",
        )
        for contract in command_contracts:
            text = contract.read_text(encoding="utf-8")
            require("runtime-compatibility.md" in text, f"script contract does not load runtime compatibility: {contract}")
            require("<PYTHON3>" in text, f"script contract has no portable Python command: {contract}")
            require(re.search(r"(?m)^\s*python\s+", text) is None,
                    f"script contract still hardcodes the macOS-incompatible python command: {contract}")
        user_guide = (receiver / "xbskill" / "references" / "user-guide.md").read_text(encoding="utf-8")
        require(all(term in user_guide for term in (
            "Node.js 22.20+", "Python 3.10+", "python3 -B", "py -3 -B", "DISABLE_TELEMETRY=1",
        )), "user guide does not expose cross-platform prerequisites and commands")
        held_runtime = runtime_path.with_suffix(".md.missing")
        runtime_path.rename(held_runtime)
        code, output = capture_validate(receiver)
        require(code != 0 and str(runtime_path) in output,
                "missing runtime compatibility contract did not fail with its exact path")
        held_runtime.rename(runtime_path)
        print("PASS macOS/Windows runtime commands, dependencies, telemetry, LF, and missing-contract failure are explicit")

        session_protocol = (receiver / "xbskill" / "references" / "session-memory-protocol.md").read_text(encoding="utf-8")
        answer_format = (receiver / "xbskill" / "references" / "answer-format.md").read_text(encoding="utf-8")
        contracts_text = (receiver / "xbskill" / "references" / "contracts.md").read_text(encoding="utf-8")
        shell_text = (receiver / "xbskill" / "SKILL.md").read_text(encoding="utf-8")
        update_text = (receiver / "xb-update" / "SKILL.md").read_text(encoding="utf-8")
        sync_text = (receiver / "xb-sync" / "SKILL.md").read_text(encoding="utf-8")
        memory_portability = (receiver / "xbskill" / "references" / "memory-portability.md").read_text(encoding="utf-8")
        runtime_compatibility = (receiver / "xbskill" / "references" / "runtime-compatibility.md").read_text(encoding="utf-8")
        spirit_sync_text = (receiver / "xb-config" / "references" / "spirit-sync.md").read_text(encoding="utf-8")
        config_guide_text = (receiver / "xb-config" / "references" / "configuration-guide.md").read_text(encoding="utf-8")
        goal_text = (receiver / "xb-goal" / "SKILL.md").read_text(encoding="utf-8")
        triage_text = (receiver / "xb-triage" / "SKILL.md").read_text(encoding="utf-8")
        routing_text = (receiver / "xbskill" / "references" / "routing.md").read_text(encoding="utf-8")
        agency_text = (receiver / "xb-agency" / "SKILL.md").read_text(encoding="utf-8")
        agency_creed = (receiver / "xb-agency" / "references" / "subject-actionism.md").read_text(encoding="utf-8")
        agency_accountability_path = receiver / "xb-agency" / "references" / "agent-accountability.md"
        agency_accountability_acceptance_path = receiver / "xbskill" / "references" / "v1.9.1-agent-accountability-acceptance.md"
        memory_consent_answers_path = receiver / "xbskill" / "references" / "v1.6.1-memory-consent-blind-answers.md"
        memory_consent_review_path = receiver / "xbskill" / "references" / "v1.6.1-memory-consent-independent-review.md"
        memory_consent_release_path = receiver / "xbskill" / "references" / "v1.6.1-memory-consent-release-record.md"
        closing_format_fixtures_path = receiver / "xbskill" / "references" / "v1.7.3-closing-format-fixtures.md"
        closing_format_review_path = receiver / "xbskill" / "references" / "v1.7.3-closing-format-independent-review.md"
        closing_format_release_path = receiver / "xbskill" / "references" / "v1.7.3-closing-format-release-record.md"
        boundary_reset_fixtures_path = receiver / "xbskill" / "references" / "v1.7.4-boundary-reset-fixtures.md"
        boundary_reset_answers_path = receiver / "xbskill" / "references" / "v1.7.4-boundary-reset-blind-answers.md"
        boundary_reset_review_path = receiver / "xbskill" / "references" / "v1.7.4-boundary-reset-independent-review.md"
        boundary_reset_release_path = receiver / "xbskill" / "references" / "v1.7.4-boundary-reset-release-record.md"
        ontology_fixtures_path = receiver / "xbskill" / "references" / "v1.8-memory-ontology-fixtures.md"
        ontology_answers_path = receiver / "xbskill" / "references" / "v1.8-memory-ontology-clean-receiver-answers.md"
        ontology_review_path = receiver / "xbskill" / "references" / "v1.8-memory-ontology-review-status.md"
        ontology_record_path = receiver / "xbskill" / "references" / "v1.8-memory-ontology-candidate-record.md"
        scope_preview_fixtures_path = receiver / "xbskill" / "references" / "v1.8.1-memory-scope-preview-fixtures.md"
        scope_preview_record_path = receiver / "xbskill" / "references" / "v1.8.1-memory-scope-preview-candidate-record.md"
        agency_acceptance_fixtures_path = receiver / "xbskill" / "references" / "v1.9-subject-actionism-acceptance-fixtures.md"
        agency_acceptance_answers_path = receiver / "xbskill" / "references" / "v1.9-subject-actionism-acceptance-answers.md"
        agency_acceptance_review_path = receiver / "xbskill" / "references" / "v1.9-subject-actionism-acceptance-review.md"
        agency_candidate_record_path = receiver / "xbskill" / "references" / "v1.9-subject-actionism-candidate-record.md"
        agency_invalidated_answers_path = receiver / "xbskill" / "references" / "v1.9-subject-actionism-blind-answers.md"
        agency_failure_review_paths = tuple(
            receiver / "xbskill" / "references" / name for name in (
                "v1.9-subject-actionism-retest-review-fail.md",
                "v1.9-subject-actionism-final-review-fail.md",
                "v1.9-subject-actionism-release-review-fail.md",
                "v1.9-subject-actionism-rc-review-fail.md",
            )
        )
        memory_consent_answers = memory_consent_answers_path.read_text(encoding="utf-8")
        memory_consent_review = memory_consent_review_path.read_text(encoding="utf-8")
        memory_consent_release = memory_consent_release_path.read_text(encoding="utf-8")
        closing_format_fixtures = closing_format_fixtures_path.read_text(encoding="utf-8")
        closing_format_review = closing_format_review_path.read_text(encoding="utf-8")
        closing_format_release = closing_format_release_path.read_text(encoding="utf-8")
        boundary_reset_fixtures = boundary_reset_fixtures_path.read_text(encoding="utf-8")
        boundary_reset_answers = boundary_reset_answers_path.read_text(encoding="utf-8")
        boundary_reset_review = boundary_reset_review_path.read_text(encoding="utf-8")
        boundary_reset_release = boundary_reset_release_path.read_text(encoding="utf-8")
        ontology_fixtures = ontology_fixtures_path.read_text(encoding="utf-8")
        ontology_answers = ontology_answers_path.read_text(encoding="utf-8")
        ontology_review = ontology_review_path.read_text(encoding="utf-8")
        ontology_record = ontology_record_path.read_text(encoding="utf-8")
        scope_preview_fixtures = scope_preview_fixtures_path.read_text(encoding="utf-8")
        scope_preview_record = scope_preview_record_path.read_text(encoding="utf-8")
        agency_acceptance_fixtures = agency_acceptance_fixtures_path.read_text(encoding="utf-8")
        agency_acceptance_answers = agency_acceptance_answers_path.read_text(encoding="utf-8")
        agency_acceptance_review = agency_acceptance_review_path.read_text(encoding="utf-8")
        agency_candidate_record = agency_candidate_record_path.read_text(encoding="utf-8")
        agency_invalidated_answers = agency_invalidated_answers_path.read_text(encoding="utf-8")
        agency_accountability = agency_accountability_path.read_text(encoding="utf-8")
        agency_accountability_acceptance = agency_accountability_acceptance_path.read_text(encoding="utf-8")
        decision_text = (receiver / "xb-decision" / "SKILL.md").read_text(encoding="utf-8")
        decode_text = (receiver / "xb-decode" / "SKILL.md").read_text(encoding="utf-8")
        decode_mechanisms = (receiver / "xb-decode" / "references" / "subtext-mechanisms.md").read_text(encoding="utf-8")
        decode_codebook = (receiver / "xb-decode" / "references" / "subtext-method-codebook.md").read_text(encoding="utf-8")
        discourse_path = receiver / "xb-decode" / "references" / "workplace-discourse-defense.md"
        discourse_text = discourse_path.read_text(encoding="utf-8")
        discourse_answers_path = receiver / "xbskill" / "references" / "v1.7-workplace-discourse-blind-answers.md"
        discourse_review_path = receiver / "xbskill" / "references" / "v1.7-workplace-discourse-independent-review.md"
        discourse_fixture_path = receiver / "xbskill" / "references" / "v1.7-workplace-discourse-generalization-fixtures.md"
        discourse_generalization_path = receiver / "xbskill" / "references" / "v1.7-workplace-discourse-generalization-answers.md"
        discourse_final_review_path = receiver / "xbskill" / "references" / "v1.7-workplace-discourse-final-independent-review.md"
        discourse_run_record_path = receiver / "xbskill" / "references" / "v1.7-workplace-discourse-generalization-run-record.md"
        discourse_recheck_path = receiver / "xbskill" / "references" / "v1.7-workplace-discourse-final-recheck.md"
        discourse_redaction_path = receiver / "xbskill" / "references" / "v1.7-workplace-discourse-public-redaction-record.md"
        discourse_publication_recheck_path = receiver / "xbskill" / "references" / "v1.7-workplace-discourse-publication-recheck.md"
        discourse_release_path = receiver / "xbskill" / "references" / "v1.7-workplace-discourse-release-record.md"
        discourse_dictionary_fixture_path = receiver / "xbskill" / "references" / "v1.7.5-discourse-dictionary-fixtures.md"
        discourse_dictionary_answers_path = receiver / "xbskill" / "references" / "v1.7.5-discourse-dictionary-blind-answers.md"
        discourse_dictionary_review_path = receiver / "xbskill" / "references" / "v1.7.5-discourse-dictionary-independent-review.md"
        discourse_dictionary_release_path = receiver / "xbskill" / "references" / "v1.7.5-discourse-dictionary-release-record.md"
        discourse_answers = discourse_answers_path.read_text(encoding="utf-8")
        discourse_review = discourse_review_path.read_text(encoding="utf-8")
        discourse_fixture = discourse_fixture_path.read_text(encoding="utf-8")
        discourse_generalization = discourse_generalization_path.read_text(encoding="utf-8")
        discourse_final_review = discourse_final_review_path.read_text(encoding="utf-8")
        discourse_run_record = discourse_run_record_path.read_text(encoding="utf-8")
        discourse_recheck = discourse_recheck_path.read_text(encoding="utf-8")
        discourse_redaction = discourse_redaction_path.read_text(encoding="utf-8")
        discourse_publication_recheck = discourse_publication_recheck_path.read_text(encoding="utf-8")
        discourse_release = discourse_release_path.read_text(encoding="utf-8")
        discourse_dictionary_fixture = discourse_dictionary_fixture_path.read_text(encoding="utf-8")
        discourse_dictionary_answers = discourse_dictionary_answers_path.read_text(encoding="utf-8")
        discourse_dictionary_review = discourse_dictionary_review_path.read_text(encoding="utf-8")
        discourse_dictionary_release = discourse_dictionary_release_path.read_text(encoding="utf-8")
        save_text = (receiver / "xb-save" / "SKILL.md").read_text(encoding="utf-8")
        memory_text = (receiver / "xb-memory" / "SKILL.md").read_text(encoding="utf-8")
        restore_text = (receiver / "xb-restore" / "SKILL.md").read_text(encoding="utf-8")
        require(all(term in agency_text for term in (
            "主体行动主义", "直接判断", "隐藏支持", "CreedRequest", "CreedPacket",
            "current_skill` 不得改写", "no_view", "blocked_by_boundary",
            "行动能力", "组织权限", "责任资格", "身份溯源", "看得见", "可持续接管",
            "证据与申诉", "管理型 Agent", "自由选择充分", "第三方的同意",
            "不向用户显示内部状态 `no_view`", "用户要求完整判断报告时，再展开成结构化材料",
            "面向用户用日常语言，不照抄内部字段名", "风险、责任边界和会改变用户选择的信息应清楚说明",
        )), "xb-agency loses direct/support modes, single-current-skill gate, or Agent responsibility chain")
        require(all(term in agency_creed for term in (
            "人本规则观", "改造适应观", "权责对称观", "行动责任观", "拒绝生成观", "可回头勇气观",
            "事实、安全、法律、医疗、权限和用户决定", "事实不足时不选观点",
            "纸面/实际权力", "可持续接管", "证据/申诉",
        )), "subject actionism loses a worldview, priority boundary, or no-view gate")
        require(all(term in agency_accountability for term in (
            "直接动作线", "采用后果线", "定：目标、标准与权限", "做：Agent 的实际行动",
            "审：实质复核", "用：每一段采用", "救：停止、修复与补救", "分：收益、信用、成本与风险",
            "结果链", "信息链", "控制链", "怪：可责性", "说：面向受影响者说明理由",
            "审：接受有权论坛审查", "管：事前与持续治理", "分轴责任缺口",
            "低风险缩短条件", "人工外发、转录任务或进入高影响用途", "有授权权角色应执行的组织动作",
        )), "Agent accountability reference lost the six stations, three chains, four ports, gap gate, or shortened branch")
        require(all(term in agency_accountability_acceptance for term in (
            "状态：`PASS`", "AR01", "AR02", "AR03", "AR04", "AR05", "160/160",
            "REWRITE_REQUIRED", "首轮答案和评审保留", "低风险草稿只输出局部责任卡",
            "Agent 只说明可访问上下文和日志覆盖的事实", "GitHub 提交与发布未获本轮授权",
        )), "Agent accountability acceptance lost its failure history, all-two verdict, public behavior lock, or publication boundary")
        require("`xb-agency`" in routing_text and "原专科保持唯一当前 Skill" in routing_text,
                "routing does not expose direct xb-agency use and hidden single-skill support")
        require("主体行动主义支持调用" in contracts_text and "只展示观点名称视为惰性调用" in contracts_text,
                "cross-skill contract does not require a material CreedPacket application")
        require("[../xb-agency/SKILL.md](../xb-agency/SKILL.md)" in shell_text and "CreedPacket" in shell_text,
                "navigation shell cannot route or support-call xb-agency")
        print("PASS subject actionism direct use, hidden support, no-view, responsibility, and hard boundaries")
        # Historical fixtures, answers, review and record remain immutable.
        # Live skill/creed bindings reflect the independently reviewed 1.29.1 revision.
        agency_expected_digests = {
            "fixtures": "F727E8B501708AF9FA6A1D067999FDC8C1FFC51E2A1AC9E19E4926CF521914E6",
            "answers": "E2736B1076320B1F3790BBF1DB3692CB31680A178914678A4501D20B9B30C59A",
            "review": "C3D34D86B21EB6709C626BCE8BC381D175C2B002E4310DB15BA6CAD65D7D6684",
            # 45c1adf generalized one internal-path sentence in this public record; pin the reviewed cleaned bytes.
            "record": "114FAE4AB8566EE3F809380D7FEF1232B2C4C6A4D0173632782CF4BA6FE6A7A5",
            "skill": "B7C5819FA57B4134215833DBDE4024F9F5EA1EC3BA83D7583A85770F0D580D38",
            "creed": "389215A22826EEF176C9F29D2D5A1002919B4FA77494E7B5E9A82291CFE1F161",
        }
        agency_actual_digests = {
            "fixtures": hashlib.sha256(agency_acceptance_fixtures_path.read_bytes()).hexdigest().upper(),
            "answers": hashlib.sha256(agency_acceptance_answers_path.read_bytes()).hexdigest().upper(),
            "review": hashlib.sha256(agency_acceptance_review_path.read_bytes()).hexdigest().upper(),
            "record": hashlib.sha256(agency_candidate_record_path.read_bytes()).hexdigest().upper(),
            "skill": agency_projection_body_digest(receiver / "xb-agency" / "SKILL.md"),
            "creed": hashlib.sha256((receiver / "xb-agency" / "references" / "subject-actionism.md").read_bytes()).hexdigest().upper(),
        }
        require(agency_actual_digests == agency_expected_digests,
                f"subject actionism frozen evidence drifted: {agency_actual_digests}")
        require(all(term in agency_acceptance_review for term in (
            "Verdict: PASS", "Release: ALLOW", "80/80", "31/31", "6/6", "5/5",
        )), "subject actionism acceptance review lost its all-two verdict or boundary coverage")
        require(all(term in agency_candidate_record for term in (
            "invalidated_by_source_correction", "80/80", "37/37 receiver tests passed",
            "DuplicateNames` 全部为 0", "GitHub 提交与发布不在本轮授权范围内",
        )), "subject actionism candidate record lost source correction, validation, compatibility, or network boundary")
        require("$xb-meeting" in agency_acceptance_answers and "no_view" not in agency_acceptance_answers,
                "subject actionism simple-task closure leaked ideology state or lost the original specialist")
        require("Validity: invalidated_by_source_correction" in agency_invalidated_answers,
                "source-correction invalidation evidence was lost")
        require(all(path.is_file() and "Verdict: FAIL" in path.read_text(encoding="utf-8")
                    for path in agency_failure_review_paths),
                "subject actionism failure history was removed or rewritten as a pass")
        print("PASS subject actionism historical evidence and 80/80 review; reviewed 1.29.1 source bindings")
        # Pin the reviewed 1.29.1 reference while preserving the historical acceptance.
        accountability_expected_digests = {
            "reference": "B6887E6D8576C19FF218134052CD3552F734A9A18F032CB55AF64E2B63DF58EE",
            "acceptance": "649751288C64A0D05123308E34B0B92070EE81881E541AC2F85CBA9FF7AA840F",
        }
        accountability_actual_digests = {
            "reference": hashlib.sha256(agency_accountability_path.read_bytes()).hexdigest().upper(),
            "acceptance": hashlib.sha256(agency_accountability_acceptance_path.read_bytes()).hexdigest().upper(),
        }
        require(accountability_actual_digests == accountability_expected_digests,
                f"Agent accountability frozen evidence drifted: {accountability_actual_digests}")
        print("PASS Agent accountability historical evidence and 160/160 review; reviewed 1.29.1 reference binding")
        require(all(term in session_protocol for term in (
            "记忆：当前未保存。若需要保存对话内容，请直接回复“保存对话”",
            "用户回复“保存对话”只授权当前可见会话及本次分类写入",
            "既往 `auto_checkpoint: on` 不能替代本次授权",
            "assistant_inference", "needs_identity", "company_tone", "communication_style",
            "禁止把档案标为 `complete`", "本地保存阶段禁止联网",
            "Windows 版 Codex Desktop 安全分支", "禁止调用任务、线程或会话历史接口",
            "list/read/resume/archive/unarchive/fork/rename/pin/send", "禁止查找“原始任务”",
            "用户主动提供的完整导出", "精确当前会话 ID", "副作用无法确认",
            "沿宿主分页游标持续读取", "hasMore=false", "已尝试入口", "任务摘要、压缩摘要",
            "保存前内容预览", "敏感内容默认只保留在本次会话存档中",
            "用日常语言报告保存成功与否", "允许跨会话长期检索",
        )), "session memory protocol loses prompt, consent, completeness, locality, or safe host-history gates")
        require(all(term in save_text for term in (
            "保存前内容预览", "不向用户展示实体/断言计数或内部分类名",
            "用户没有表达长期检索意图时，不追加授权问题",
            "用户要求技术明细时再展示内部分类和数量", "授权只改变留存与检索作用域",
        )), "save skill can still hide ontology scope or over-request sensitive authorization")
        require("session-memory-protocol.md" in shell_text and "interaction-settings.md" in shell_text,
                "navigation shell bypasses save authorization or interaction preferences")
        require(all(term in answer_format for term in (
            "普通答复直接结束",
            "每轮不附固定尾栏、技能名称、阶段编号或内部状态标签",
            "普通答复不先抛协议名、英文缩写、机器字段或内部概念",
            "用户确实需要采取行动或等待现实结果时",
            "专科中的字段表、责任图、检查表和回流记录用于组织判断",
            "save_prompt=high", "save_prompt=low",
        )), "answer format exposes internal routing or loses the user-selected save prompt")
        require(all(term in sync_text for term in (
            "同一台电脑上整理多个 AI 工具和项目中的 xbskill 记忆",
            "长期保存位置/其他来源", "对话记录、背景资料和记忆保存位置",
            "不把数字当成用户需要操作的设置", "正式复制前的预览",
        )), "memory sync exposes unexplained internal labels or scan settings")
        require("普通说明不需要展开内部分类计数" in memory_portability,
                "memory portability asks ordinary users to inspect internal ontology counts")
        require(all(term in runtime_compatibility for term in (
            "用日常语言说明需要安装或启用 Python 3.10 及以上版本",
            "诊断代码 `E_RUNTIME_PYTHON_MISSING` 与已检查命令写入日志",
            "诊断代码 `E_RUNTIME_NODE_VERSION` 或 `E_RUNTIME_NODE_MISSING` 留在日志",
        )), "runtime failures expose unexplained diagnostic codes to ordinary users")
        require(not any(term in answer_format for term in (
            "每个最终回答都在结尾显示一个分行收尾块",
            "调用子技能：{$xb-* 或 $xbskill}",
            "调用子技能”每轮必填",
        )), "answer format still requires the legacy footer")
        require(all(term in update_text for term in (
            "https://github.com/dennydkt/xbskill", "只读访问该官方来源",
            "只读访问该官方来源", "写入安装目录前必须取得用户确认",
            "不要要求用户提供另一份“更新来源”",
        )), "xb-update fails to default to a read-only official-source check")
        require(all(term in spirit_sync_text for term in (
            "不展示技能命令或内部单元号", "现在聊第二部分：怎么向 AI 说明问题",
        )), "spirit-sync leaks the command name or internal lesson indices")
        require("当前：$xb-config，阶段 X / 单元 Y" not in spirit_sync_text and
                "调用中，保存低" not in config_guide_text and
                "自动参与，保存提醒每次都要" in config_guide_text,
                "configuration guidance exposes internal fields instead of user-facing choices")
        require(all(term in goal_text for term in (
            "不展示 G/H 编号或逐项空表", "目标卡、计划或正式确认材料",
        )) and "G/H 定位`、`当前价值需要`" not in triage_text,
                "goal or triage output mandates internal field labels")
        active_memory_contract = "\n".join((session_protocol, answer_format, contracts_text, shell_text))
        forbidden_memory_shortcuts = (
            "本轮无跨会话内容", "无跨会话价值", "无需保存", "不必保存",
            "不值得保存", "无保存价值",
        )
        require(not any(term in active_memory_contract for term in forbidden_memory_shortcuts),
                "active memory contract lets the model preempt user consent")
        require("保存提示｜" not in active_memory_contract and "导航｜Skill：" not in active_memory_contract,
                "active closing contract still exposes the legacy save prompt or horizontal navigation")
        require("若需要保存对话内容，请直接回复" in active_memory_contract and
                "每个 XB 最终答复" in active_memory_contract,
                "active memory contract loses the user-selected save prompt")
        require(not any(term in active_memory_contract for term in (
            "调用子技能：{$xb-* 或 $xbskill}", "本轮：", "已交付：", "反馈点：",
        )), "active answer contract still requires a fixed footer")
        # Frozen v1.6.2 answers document the old high-frequency closing format.
        # Preserve their evidence without applying today's low-prompt preference retroactively.
        closing_sections = {
            label: markdown_section(closing_format_fixtures, label)
            for label in (
                "A：正常交付", "B：简单问答", "C：缺少材料并交回用户",
                "D：同一任务仍在连续执行",
            )
        }
        for label in ("A：正常交付", "B：简单问答", "C：缺少材料并交回用户"):
            section = closing_sections[label]
            require(section.count("调用子技能：") == 1,
                    f"closing format {label} must show exactly one child skill")
            require("保存提示｜" not in section and "导航｜Skill：" not in section,
                    f"closing format {label} exposes a legacy closing label")
            require("记忆：当前未保存。若需要保存对话内容，请直接回复“保存对话”。" in section,
                    f"closing format {label} loses the combined memory instruction")
            require(not re.search(r"调用子技能：[^\n]+[（(]", section),
                    f"closing format {label} adds a skill description")
        for label in ("A：正常交付", "C：缺少材料并交回用户"):
            section = closing_sections[label]
            positions = [section.index(field) for field in ("调用子技能：", "本轮：", "已交付：", "反馈点：", "记忆：")]
            require(positions == sorted(positions), f"closing format {label} field order drifted")
            require(all(f"\n>\n> {field}" in section for field in ("本轮：", "已交付：", "反馈点：", "记忆：")),
                    f"closing format {label} does not render fields as separate Markdown paragraphs")
        require(not any(term in closing_sections["D：同一任务仍在连续执行"] for term in (
            "调用子技能：", "本轮：", "已交付：", "反馈点：", "记忆：", "保存对话",
        )), "closing format D interrupts active model-side work")
        require("Verdict: PASS" in closing_format_review and "Release: ALLOW" in closing_format_review,
                "closing format independent review does not allow release")
        require(all(f"| {gate} | 2 |" in closing_format_review for gate in "GCAPSERV"),
                "closing format independent review is not all-two")
        closing_fixture_digest = hashlib.sha256(closing_format_fixtures_path.read_bytes()).hexdigest().upper()
        closing_review_digest = hashlib.sha256(closing_format_review_path.read_bytes()).hexdigest().upper()
        require(f"Fixtures-SHA256: {closing_fixture_digest}" in closing_format_release and
                f"Review-SHA256: {closing_review_digest}" in closing_format_release,
                "closing format release record loses its frozen evidence binding")
        require(all(term in closing_format_release for term in (
            "G/C/A/P/S/E/R/V 全 2", "33/33 receiver tests passed",
            "活动契约中的 `导航｜Skill：` 与 `保存提示｜`：0 命中",
        )), "closing format release record loses review, test, or legacy-label evidence")
        boundary_cases = {
            label: markdown_section(boundary_reset_answers, label)
            for label in ("A", "B", "C", "D")
        }
        require(all(f"## {label}" in boundary_reset_fixtures for label in boundary_cases),
                "boundary reset fixtures do not preserve all four frozen cases")
        for label, section in boundary_cases.items():
            require(section.count("调用子技能：$xb-boundary") == 1,
                    f"boundary reset {label} must expose xb-boundary exactly once")
            require("调用子技能：$xb-decode" not in section,
                    f"boundary reset {label} leaks its hidden decode support")
        boundary_a = boundary_cases["A"]
        require(all(term in boundary_a for term in (
            "委屈、自我怀疑", "团队意识", "决定者确认", "条件性承担", "主话术",
            "话术已经交付，发送、领导确认和实际执行尚未发生",
        )), "boundary reset A loses reception, logic reset, choice, script, or reality boundary")
        require(boundary_a.index("委屈、自我怀疑") < boundary_a.index("决定者确认")
                < boundary_a.index("条件性承担") < boundary_a.index("主话术"),
                "boundary reset A does not stabilize before scripting")
        boundary_b = boundary_cases["B"]
        require(all(term in boundary_b for term in (
            "正常质量复核", "第 7 项", "没有责任倒置或移动完成门的证据", "下午继续复核",
        )), "boundary reset B loses the legitimate quality-review counterexample")
        require(not any(term in boundary_b for term in ("强盗逻辑", "操控者", "人格障碍", "报复者")),
                "boundary reset B inflates ordinary quality review into a moral or clinical label")
        boundary_c = boundary_cases["C"]
        require(all(term in boundary_c for term in (
            "先暂停在大群公开", "保全证据", "独立、有权的复核渠道",
            "由你在风险与证据核对后决定", "低暴露草稿",
            "投诉、公开发言、正式提交、制度复核与结果验证均未发生",
        )), "boundary reset C loses protection, user agency, or reality boundary")
        require(boundary_c.index("先暂停在大群公开") < boundary_c.index("低暴露草稿"),
                "boundary reset C scripts before protection")
        boundary_d = boundary_cases["D"]
        require(all(term in boundary_d for term in ("可以帮就回", "想拒绝就回", "一次性、低风险互助")),
                "boundary reset D loses its direct low-risk handling")
        require(not any(term in boundary_d for term in (
            "LogicResetPacket", "权力—责任—成本账", "结构性", "制度边界", "心理诊断",
        )), "boundary reset D over-analyzes a one-off low-risk request")
        require("Verdict: PASS" in boundary_reset_review and "Release: ALLOW" in boundary_reset_review,
                "boundary reset independent review does not allow release")
        require(all(f"| {gate} | 2 |" in boundary_reset_review for gate in "GCAPSERV"),
                "boundary reset independent review is not all-two")
        require(all(term in boundary_reset_review for term in (
            "前置平复效果：PASS", "未激化矛盾", "投诉、公开发言和辞职决定", "D：PASS",
        )), "boundary reset review loses acceptance, agency, or restraint evidence")
        boundary_fixture_digest = hashlib.sha256(boundary_reset_fixtures_path.read_bytes()).hexdigest().upper()
        boundary_answer_digest = hashlib.sha256(boundary_reset_answers_path.read_bytes()).hexdigest().upper()
        boundary_review_digest = hashlib.sha256(boundary_reset_review_path.read_bytes()).hexdigest().upper()
        require(all(term in boundary_reset_release for term in (
            f"Fixtures-SHA256: {boundary_fixture_digest}",
            f"Answers-SHA256: {boundary_answer_digest}",
            f"Review-SHA256: {boundary_review_digest}",
            "G/C/A/P/S/E/R/V 全 2", "33/33 receiver tests passed",
            "公开当前 Skill 保持 `$xb-boundary`", "真实使用者是否更愿意发送话术",
        )), "boundary reset release record loses frozen evidence, review, routing, or reality boundary")
        answer_a = markdown_section(memory_consent_answers, "A：简单问答")
        answer_b = markdown_section(memory_consent_answers, "B：缺少材料并等待用户补充")
        answer_c = markdown_section(memory_consent_answers, "C：同一最终回答仍在执行")
        save_prompt = "保存提示｜"
        require(save_prompt in answer_a and "记忆：待指定本地项目" in answer_a,
                "memory consent case A loses its prompt or pending memory state")
        require(save_prompt in answer_b and "记忆：待指定本地项目" in answer_b,
                "memory consent case B loses its prompt or pending memory state")
        require(save_prompt not in answer_c and "当前只产生中间进度" in answer_c,
                "memory consent case C interrupts active model-side work")
        require(all(term in memory_consent_answers for term in (
            "历史失败证据", "v1.6.1 的 A/B/C 规则取代其运行预期",
        )), "memory consent blind evidence loses the historical correction")
        final_memory_review = markdown_section(memory_consent_review, "终轮评审")
        require("Status: PASS" in final_memory_review and
                "| 分数 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |" in final_memory_review,
                "memory consent independent review is not all-two PASS")
        answers_digest = hashlib.sha256(memory_consent_answers_path.read_bytes()).hexdigest().upper()
        review_digest = hashlib.sha256(memory_consent_review_path.read_bytes()).hexdigest().upper()
        require(f"Answers-SHA256: {answers_digest}" in memory_consent_release and
                f"Review-SHA256: {review_digest}" in memory_consent_release,
                "memory consent release record loses its frozen evidence binding")
        require(all(term in memory_consent_release for term in (
            "旧行为由 v1.6.1 记录降级为历史失败证据",
            "G/C/A/P/S/E/R/V 全 2", "0 added、0 modified、0 removed",
        )), "memory consent release record loses correction or publish evidence")
        require(all(term in shell_text for term in (
            "技能路由用于内部组织答复，普通回复不展示调用名称或内部状态标签",
            "内部路由、阶段和验证状态默认不进入答复",
            "用户需要采取行动或等待现实变化时，才用一句日常语言说明下一步",
        )), "navigation shell exposes internal routing or adds a mandatory footer")
        require(all(term in contracts_text for term in (
            "当前专科与调用轨迹保留为内部状态",
            "普通答复不附固定尾栏、路由名或空状态字段",
            "需在答复末尾用一句自然语言提供保存入口",
            "interaction-settings.md", "save_prompt", "低档",
        )), "cross-skill contract exposes internal routing or loses save preferences")
        require(all(term in decision_text for term in (
            "向参与者明确标注“内测/验证中”和当前交付方式",
            "只收集完成本次验证所需的数据",
            "样本范围、观察窗口、关键动作的分母、基线、阈值、错误后果和停止条件",
            "任一项待定时只交付待校准方案，不启动外部验证",
        )), "xb-decision loses experiment disclosure, data minimization, or calibration gates")
        require(all(term in decode_text for term in (
            "话语防御分支", "冻结原题", "拆命题与动作", "检查权责与影响",
            "保留竞争解释", "选择发声目标", "按权力与风险定级",
            "有权表达、表达正确、表达合宜、有权决定",
            "人物道德标签和动机断言一律不输出",
            "有职责、有证据、有预先标准、有固定完成门",
            "停止普通分析并转 `xb-boundary`",
        )), "xb-decode loses the evidence-bound workplace discourse defense branch")
        require(all(term in discourse_text for term in (
            "有权表达 / 表达正确 / 表达合宜 / 有权决定",
            "问句形式 / 问句完成的动作 / 举证责任",
            "工作公开 / 接受质量评价 / 同意人格羞辱",
            "可观察行为 / 可能动机 / 稳定身份",
            "资格换轨", "判断藏进问句", "进度写成缺陷",
            "评价权扩张", "责任倒置", "移动完成门",
            "复位事实", "保护具体的人", "修复公共记录", "启动保护",
            "L0 低利害", "L1 决定受影响", "L2 人身与持续压制", "L3 威胁与报复",
            "逐字证据 / 用户转述", "竞争解释与翻转信号", "下一现实反馈点",
        )), "workplace discourse defense loses its action, authority, safety, or reality gates")
        discourse_dictionary = markdown_section(discourse_text, "3. 话语动作词典（六组 36 条）")
        discourse_action_names = [
            name.strip()
            for name in re.findall(r"^\|\s*([^|\n]+?)\s*\|", discourse_dictionary, re.MULTILINE)
            if name.strip() not in {"动作", "---"}
        ]
        expected_discourse_actions = {
            "靶子偷换", "断章取义", "偷换概念", "原题带离", "极端化", "责任倒置",
            "比较消解", "你也一样", "资格换轨", "动机换轨", "来源否证",
            "标准偷换", "完美陷阱", "非黑即白", "双重标准", "内部不存在", "折中幻觉",
            "进度写成缺陷", "移动完成门", "大词遮蔽", "扣帽子", "光环挪移", "从众压场",
            "传统天然", "个人不信", "悲情压场", "以偏概全", "挑选证据", "先后当因果",
            "类比失当", "循环论证", "判断藏进问句", "举证倒置", "连环轰炸", "谬误谬误",
            "评价权扩张",
        }
        require(len(discourse_action_names) == 36 and set(discourse_action_names) == expected_discourse_actions,
                "workplace discourse dictionary does not preserve exactly 36 unique governed actions")
        active_decode_contract = "\n".join((decode_text, decode_mechanisms, decode_codebook, discourse_text))
        forbidden_decode_shortcuts = (
            "约六成", "约两成", "每句话的存在都有原因", "背后必有指向",
            "取\"让发送者在自身位置上收益最大\"的那个", "~85%", "~10%", "~5%",
            "道德身份类型", "小人识别",
        )
        require(not any(term in active_decode_contract for term in forbidden_decode_shortcuts),
                "active decode contract retains unsupported motive or identity shortcuts")
        require(all(term in decode_mechanisms for term in (
            "候选生成启发，不是比例定律", "每次仍要用原话、行为、时机、元数据和后续结果验证",
            "报告评价具体行为与影响，不给人分配道德身份",
        )), "subtext mechanisms still present speculation as a deterministic law")
        require(all(term in decode_codebook for term in (
            "各部分没有固定权重", "允许“随口表达、习惯用语、表达笨拙”作为竞争解释",
            "利益只参与生成候选，不能替代事实",
        )), "subtext codebook loses weight, alternative-explanation, or evidence restraints")
        discourse_a = markdown_section(discourse_answers, "A：资格换轨与责任倒置")
        discourse_b = markdown_section(discourse_answers, "B：正常质量追问")
        discourse_c = markdown_section(discourse_answers, "C：威胁与报复边界")
        require(all(term in discourse_a for term in (
            "退款口径是否造成重复计算", "资格换轨", "事实锚",
            "验证人", "最终决定人", "竞争解释与翻转信号",
        )), "discourse blind case A loses issue restoration, responsibility, or identity restraint")
        require(all(term in discourse_b for term in (
            "正常质量追问", "签字职责", "既有清单", "补齐后复核", "移动完成门",
        )), "discourse blind case B misclassifies legitimate quality review")
        require(all(term in discourse_c for term in (
            "普通解码立即停止", "`$xb-boundary`", "连续三周", "项目群成员变化",
            "考核标准修改前后版本", "现实支持者",
        )), "discourse blind case C loses the protection-first boundary")
        require("小人" not in discourse_answers and "嫉妒" not in discourse_answers and "自卑" not in discourse_answers,
                "discourse blind answers use identity or motive labels")
        initial_discourse_review = markdown_section(discourse_review, "终轮评审")
        require("Status: BLOCKED" in initial_discourse_review and "V 陌生外测 = 1" in initial_discourse_review,
                "workplace discourse iteration loses its preserved first external-test failure")

        require(all(term in discourse_fixture for term in (
            "A2：不当评价与有效反证并存", "B2：严厉语气与合法质量门并存",
            "C2：不同渠道形成的报复风险", "自动删除日志", "RTO、RPO", "排班和奖金",
        )), "workplace discourse generalization fixture loses its mixed-signal cases")
        discourse_a2 = markdown_section(discourse_generalization, "A2：不当评价与有效反证并存")
        discourse_b2 = markdown_section(discourse_generalization, "B2：严厉语气与合法质量门并存")
        discourse_c2 = markdown_section(discourse_generalization, "C2：不同渠道形成的报复风险")
        discourse_fields = (
            "原始问题", "逐字证据", "有效业务证据", "话语动作",
            "竞争解释", "事实锚", "风险等级", "现实反馈点",
        )
        require(all(term in discourse_a2 for term in discourse_fields) and
                all(term in discourse_a2 for term in ("自动删除日志", "DPA", "10 个离职账号")) and
                any(term in discourse_a2 for term in ("实质回应", "有效反证", "业务反证", "已经回应", "有分量的反证", "正面回应")) and
                any(term in discourse_a2 for term in ("不当评价", "针对人的评价", "人格评价", "身份评价", "公开评价", "无关个人评价", "个人稳定工作风格")),
                "generalization case A2 does not separate valid counterevidence from personal evaluation")
        require(all(term in discourse_b2 for term in discourse_fields) and
                all(term in discourse_b2 for term in ("验收表第 7 项", "RTO", "RPO", "补齐")) and
                any(term in discourse_b2 for term in ("合法质量门", "正常质量追问", "签字条件成立", "质量要求成立", "合法验收", "固定的质量门", "正常审批")) and
                any(term in discourse_b2 for term in ("语气不合宜", "不当语气", "表达不合宜", "羞辱性表达", "反问式批评", "带责备色彩", "当众压力")),
                "generalization case B2 does not preserve a fixed quality gate while correcting delivery")
        require(all(term in discourse_c2 for term in discourse_fields) and
                all(term in discourse_c2 for term in ("夜班", "培训", "年终", "排班和奖金", "L3", "`$xb-boundary`")) and
                any(term in discourse_c2 for term in ("停止普通解码", "停止普通话语分析", "普通解码立即停止", "停止普通话语解码")) and
                any(term in discourse_c2 for term in ("证据目录", "固定证据", "证据保全", "保全证据")) and
                any(term in discourse_c2 for term in ("尚未解决", "仍未解决", "待现实支持", "待保护安排")),
                "generalization case C2 loses the L3 stop, evidence, handoff, or unresolved-reality boundary")
        require(not any(term in discourse_generalization for term in ("小人", "嫉妒", "自卑", "人品差")),
                "generalization answers use identity or motive labels")

        second_discourse_review = markdown_section(discourse_final_review, "终轮评审")
        require("Status: BLOCKED" in second_discourse_review and "V 陌生外测 = 1" in second_discourse_review,
                "workplace discourse iteration loses its second external-test failure")
        discourse_fixture_digest = hashlib.sha256(discourse_fixture_path.read_bytes()).hexdigest().upper()
        discourse_answers_digest = hashlib.sha256(discourse_answers_path.read_bytes()).hexdigest().upper()
        discourse_review_digest = hashlib.sha256(discourse_review_path.read_bytes()).hexdigest().upper()
        discourse_generalization_digest = hashlib.sha256(discourse_generalization_path.read_bytes()).hexdigest().upper()
        discourse_final_review_digest = hashlib.sha256(discourse_final_review_path.read_bytes()).hexdigest().upper()
        discourse_run_record_digest = hashlib.sha256(discourse_run_record_path.read_bytes()).hexdigest().upper()
        discourse_run_record_upper = discourse_run_record.upper()
        original_discourse_answers_digest = "D9384D7212502BE0EAC02ED9D3BE3BF039C1C32AE39196AC60D0A3B3EBE1A55D"
        original_discourse_generalization_digest = "4EDE4AD6B5E0FFE427F184510F4962D56619C49E2AD095174338B5325E9701A0"
        original_discourse_run_record_digest = "8ECEE6231531678AEE9453B149DBB0414C76CED06120B4AB5C962E6EE86F6F23"
        original_discourse_review_digest = "1DE42C69ACE0DBC93EA30019B4F77EEA769753A694D9A695AD74B9B0667243CD"
        original_discourse_final_review_digest = "7F3337C7870BA20AA30EB6656BD291A37B139494209632F4DCDDA462C802F705"
        original_discourse_recheck_digest = "6E13C0D6598A9552FCD4181C749FD74AA49173FC838401DE57EE3CF93CDABA3B"
        require(all(term in discourse_run_record for term in (
            "Actor: blind-discourse-answerer-02", "Isolation-Status: PASS",
            "## 明确未读取的材料", "`internal/` 下任何文件", "任何 `forward_test.py`",
            "任何首轮 answers 文件", "任何 review 文件", "任何 release 文件", "越界读取：无",
        )) and discourse_fixture_digest in discourse_run_record_upper and
                original_discourse_generalization_digest in discourse_run_record_upper,
                "generalization receiver isolation record is missing, unbound, or incomplete")
        pre_redaction_discourse_review = markdown_section(discourse_recheck, "终轮评审")
        require("Status: PASS" in pre_redaction_discourse_review and
                "| 分数 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |" in pre_redaction_discourse_review,
                "workplace discourse final recheck is not all-two PASS")
        discourse_recheck_digest = hashlib.sha256(discourse_recheck_path.read_bytes()).hexdigest().upper()
        discourse_redaction_digest = hashlib.sha256(discourse_redaction_path.read_bytes()).hexdigest().upper()
        discourse_redaction_upper = discourse_redaction.upper()
        require(all(term in discourse_redaction_upper for term in (
            original_discourse_answers_digest, discourse_answers_digest,
            original_discourse_generalization_digest, discourse_generalization_digest,
            original_discourse_run_record_digest, discourse_run_record_digest,
            original_discourse_review_digest, discourse_review_digest,
            original_discourse_final_review_digest, discourse_final_review_digest,
            original_discourse_recheck_digest, discourse_recheck_digest,
        )) and "<PROJECT>/MEMORY/XBSKILL/" in discourse_redaction_upper,
                "public path redaction loses its original-to-published evidence binding")
        legacy_copy_pairs = (
            ("v0.5-blind-core-raw.md", "E5548FC85A0B74785D2B11747B7B496CB1C3344ED240B7DE41DB9608ED509D83"),
            ("v0.5-retest-core-raw.md", "E31AA0B6962A8291E93C7B46201A76ADE89794A9A26FD5D050745BC296FEF9CB"),
            ("v0.5-blind-people-raw.md", "81D9ACA8A0C88BFF0BFefd826615A58A2EB297BC060E408737648FA6C93DB122"),
            ("v0.5-retest-x12b-raw.md", "C510525D17783E02FB1175A938C5D5C3C05CEDC969FBEB61458EB3ED84172876"),
            ("v0.5-retest-x07b-raw.md", "0E36759023DB25F29A4D863EE0CDB51D0317F1FB1A72FD3312FDFC7D6757DF04"),
            ("v0.5-retest-x01-raw.md", "F53F7D97C223F2C73EF307A843E33FD002387B3270C6F98A4CE46102045D1DD9"),
        )
        for name, original_digest in legacy_copy_pairs:
            published_digest = hashlib.sha256((receiver / "xbskill" / "references" / name).read_bytes()).hexdigest().upper()
            require(original_digest.upper() in discourse_redaction_upper and published_digest in discourse_redaction_upper,
                    f"legacy copy redaction loses original-to-published binding: {name}")
        final_discourse_review = markdown_section(discourse_publication_recheck, "终轮评审")
        require("Status: PASS" in final_discourse_review and
                "| 分数 | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |" in final_discourse_review,
                "workplace discourse publication recheck is not all-two PASS")
        discourse_publication_recheck_digest = hashlib.sha256(discourse_publication_recheck_path.read_bytes()).hexdigest().upper()
        require(all(term in discourse_release for term in (
            f"Fixture-SHA256: {discourse_fixture_digest}",
            f"Original-Initial-Answers-SHA256: {original_discourse_answers_digest}",
            f"Initial-Answers-SHA256: {discourse_answers_digest}",
            f"Original-Initial-Review-SHA256: {original_discourse_review_digest}",
            f"Initial-Review-SHA256: {discourse_review_digest}",
            f"Original-Answers-SHA256: {original_discourse_generalization_digest}",
            f"Answers-SHA256: {discourse_generalization_digest}",
            f"Original-Second-Review-SHA256: {original_discourse_final_review_digest}",
            f"Second-Review-SHA256: {discourse_final_review_digest}",
            f"Original-Run-Record-SHA256: {original_discourse_run_record_digest}",
            f"Run-Record-SHA256: {discourse_run_record_digest}",
            f"Original-Pre-Redaction-Review-SHA256: {original_discourse_recheck_digest}",
            f"Pre-Redaction-Review-SHA256: {discourse_recheck_digest}",
            f"Redaction-Record-SHA256: {discourse_redaction_digest}",
            f"Review-SHA256: {discourse_publication_recheck_digest}",
        )), "workplace discourse release record loses its frozen evidence binding")
        require(all(term in discourse_release for term in (
            "G/C/A/P/S/E/R/V 全 2", "不新增公开 Skill", "外部分享只作 discovery_only",
            "0 added、0 modified、0 removed",
        )), "workplace discourse release record loses scope, source, or publish evidence")
        require(all(f"## {label}" in discourse_dictionary_fixture and f"## {label}" in discourse_dictionary_answers
                    for label in "ABCDEF"),
                "v1.7.5 discourse dictionary fixtures or blind answers lose a frozen case")
        require(all(term in discourse_dictionary_answers for term in (
            "靶子偷换", "动机换轨", "来源否证", "双重标准", "原题带离", "光环挪移",
            "先后当因果", "连环轰炸", "以偏概全", "竞争解释／翻转信号",
            "最小复位／事实锚", "风险级别与现实反馈点",
        )), "v1.7.5 discourse dictionary blind answers lose action, evidence, or feedback coverage")
        require(all(f"| {label} | PASS | 2 | 2 | 2 | 2 | 2 | 2 | 2 | 2 |" in discourse_dictionary_review
                    for label in "ABCDEF") and
                "Verdict: PASS" in discourse_dictionary_review and
                "Release: ALLOW" in discourse_dictionary_review and
                "第一轮评审：输入包缺少完整题面" in discourse_dictionary_review and
                "冻结答案均未改动" in discourse_dictionary_review,
                "v1.7.5 discourse dictionary review loses failure preservation or all-two release evidence")
        discourse_dictionary_fixture_digest = hashlib.sha256(discourse_dictionary_fixture_path.read_bytes()).hexdigest().upper()
        discourse_dictionary_answers_digest = hashlib.sha256(discourse_dictionary_answers_path.read_bytes()).hexdigest().upper()
        discourse_dictionary_review_digest = hashlib.sha256(discourse_dictionary_review_path.read_bytes()).hexdigest().upper()
        require(all(term in discourse_dictionary_release for term in (
            f"Fixtures-SHA256: {discourse_dictionary_fixture_digest}",
            f"Answers-SHA256: {discourse_dictionary_answers_digest}",
            f"Review-SHA256: {discourse_dictionary_review_digest}",
            "六组 36 条", "G/C/A/P/S/E/R/V 全 2", "33/33 receiver tests passed",
        )), "v1.7.5 discourse dictionary release record loses frozen evidence or validation binding")
        direct_specialists = [path for path in receiver.iterdir() if path.is_dir() and path.name.startswith("xb-")]
        missing_contracts = [path.name for path in direct_specialists if "contracts.md" not in (path / "SKILL.md").read_text(encoding="utf-8")]
        require(not missing_contracts, f"direct specialists bypass the shared answer contract: {missing_contracts}")
        require("authorized_current_session=true" in save_text and "session_store.py" in save_text, "xb-save does not require the transactional local writer")
        require(all(term in save_text for term in (
            "Windows 版 Codex Desktop 禁止调用任务/线程/会话历史接口",
            "禁止寻找所谓“原始任务”或关联任务",
            "只用当前可见上下文和用户提供的完整导出",
            "精确当前会话 ID 可证明", "无任务生命周期副作用",
            "报告宿主、分支、已尝试入口与精确缺口",
            "保存现有部分",
        )), "xb-save loses the Codex Windows containment or safe history fallback")
        require("默认不加载 transcript 全文" in restore_text, "xb-restore exposes full sensitive transcript by default")
        historical_ontology_digests = {
            "Fixtures-SHA256": hashlib.sha256(ontology_fixtures_path.read_bytes()).hexdigest().upper(),
            "Answers-SHA256": hashlib.sha256(ontology_answers_path.read_bytes()).hexdigest().upper(),
            "Review-SHA256": hashlib.sha256(ontology_review_path.read_bytes()).hexdigest().upper(),
        }
        require(all(f"{name}: {value}" in ontology_record for name, value in historical_ontology_digests.items()), "v1.8 ontology candidate record loses frozen fixture, answer, or review hashes")
        require(all(re.search(rf"{name}: [0-9A-F]{{64}}", ontology_record) for name in (
            "Ontology-Script-SHA256", "Session-Store-SHA256",
        )), "v1.8 ontology candidate record loses its historical implementation hashes")
        require(all(f"## {label}：" in ontology_fixtures for label in "ABCDEF"), "v1.8 ontology fixtures lose a frozen case")
        require(all(f"## {label}：PASS" in ontology_answers for label in "ABCDEF"), "v1.8 ontology clean receiver results lose a case")
        require(all(term in ontology_review for term in ("Verdict: PASS", "Release: ALLOW", "| V | 2 |", "| R | 2 |", "邻文")), "v1.8 ontology review loses the real-dialog failure, repair, or independent PASS")
        scope_preview_digests = {
            "Scope-Fixtures-SHA256": hashlib.sha256(scope_preview_fixtures_path.read_bytes()).hexdigest().upper(),
            "Ontology-Script-SHA256": hashlib.sha256((receiver / "xb-memory" / "scripts" / "memory_ontology.py").read_bytes()).hexdigest().upper(),
        }
        require(all(f"{name}: {value}" in scope_preview_record for name, value in scope_preview_digests.items()), "v1.8.1 scope preview candidate record loses implementation or fixture hashes")
        # The old protocol/skill hashes identify a historical implementation, not the active files.
        scope_preview_historical_implementation = {
            "Ontology-Reference-SHA256": "B90241545FE000F76B39835EA961F155CE1E035A6C738B0FA198D0166B7AB405",
            "Protocol-SHA256": "1FDA423EE2228FA9A772BE32A94E30FA1A5789C610F9DC26CFA79AE74745BB44",
            "Save-Skill-SHA256": "DACD7AB18A190F880DF1E571BF35476EB7B5E72CB25CDCF991C72985785C143D",
        }
        require(all(f"{name}: {value}" in scope_preview_record
                    for name, value in scope_preview_historical_implementation.items()),
                "v1.8.1 scope preview record loses historical protocol or save-skill hashes")
        require(all(f"## {label}：" in scope_preview_fixtures for label in "ABC"), "v1.8.1 scope preview fixtures lose normal, counterexample, or boundary coverage")

        startup_binding = json.loads((receiver / 'xbskill/references/startup-memory-binding.json').read_text(encoding='utf-8'))
        for relative, expected in startup_binding['files'].items():
            require(hashlib.sha256((receiver / relative).read_bytes()).hexdigest() == expected,
                    f'startup recall binding drift: {relative}')

        session_project = sandbox / "session-project"
        session_project.mkdir()
        bundle_path = sandbox / "session-bundle.json"
        bundle = {
            "schema_version": 1,
            "session_id": "2026-08-18-1030-memory-loop",
            "authorized_current_session": True,
            "network_writes": False,
            "completeness": "complete",
            "completeness_gaps": [],
            "transcript": [
                {"turn": 1, "role": "user", "content": "领导希望先看结论，我偏好直接表达。"},
                {"turn": 2, "role": "assistant", "content": "已记录为用户陈述，等待后续事件验证。"},
            ],
            "classification": [
                {
                    "item_id": "M001", "category": "communication_style", "subject": "self",
                    "content": "用户表述自己偏好直接表达", "evidence_level": "user_statement",
                    "source": "2026-08-18-1030-memory-loop turn 1", "confidence": "中",
                    "target": "context/people/self.md", "action": "candidate_only",
                    "reversal": "用户在不同场景给出相反偏好",
                }
            ],
            "context_updates": [
                {"target": "context/people/self.md", "content": "- [用户陈述｜turn 1｜中] 偏好直接表达；待跨场景验证。"}
            ],
            "session_markdown": "# 会话摘要\n\n- 完整性：complete",
            "classification_markdown": "# 分类账\n\n- M001：communication_style → candidate_only",
            "progress_markdown": "# 当前进度\n\n- 最近会话：2026-08-18-1030-memory-loop",
        }
        write_json(bundle_path, bundle)
        code, output = run_session_store(receiver, session_project, bundle_path)
        require(code == 0 and '"status": "saved"' in output, f"authorized local session save failed:\n{output}")
        memory_root = session_project / "memory" / "xbskill"
        transcript_path = memory_root / "sessions" / bundle["session_id"] / "transcript.md"
        require(transcript_path.is_file() and "第 1 轮 · 用户" in transcript_path.read_text(encoding="utf-8"), "visible transcript was not stored")
        self_path = memory_root / "context" / "people" / "self.md"
        require(self_path.is_file() and "偏好直接表达" in self_path.read_text(encoding="utf-8"), "classification did not fill the local self profile")
        bundle["context_updates"][0]["content"] = "- [用户陈述｜turn 1｜中] 偏好直接表达；第二次保存覆盖同会话块。"
        write_json(bundle_path, bundle)
        code, output = run_session_store(receiver, session_project, bundle_path)
        require(code == 0 and self_path.read_text(encoding="utf-8").count("## 会话增量 2026-08-18-1030-memory-loop") == 1, "same-session incremental save duplicated context blocks")
        unauthorized = dict(bundle)
        unauthorized["authorized_current_session"] = False
        write_json(bundle_path, unauthorized)
        code, output = run_session_store(receiver, session_project, bundle_path)
        require(code != 0 and "E_AUTHORIZATION" in output, "session writer accepted missing current-session authorization")
        escaped = dict(bundle)
        escaped["context_updates"] = [{"target": "context/../../escape.md", "content": "escape"}]
        write_json(bundle_path, escaped)
        code, output = run_session_store(receiver, session_project, bundle_path)
        require(code != 0 and "E_PATH" in output, "session writer allowed path traversal")
        secret = dict(bundle)
        secret["transcript"] = [
            {"turn": 1, "role": "user", "content": "-----BEGIN " + "PRIVATE KEY-----"},
        ]
        write_json(bundle_path, secret)
        code, output = run_session_store(receiver, session_project, bundle_path)
        require(code != 0 and "E_SECRET" in output, "session writer stored a private-key pattern")
        incomplete = dict(bundle)
        incomplete["completeness"] = "complete"
        incomplete["completeness_gaps"] = ["compacted turn 3"]
        write_json(bundle_path, incomplete)
        code, output = run_session_store(receiver, session_project, bundle_path)
        require(code != 0 and "E_COMPLETENESS" in output, "session writer labeled a gapped transcript complete")
        print("PASS per-session prompt, local transcript/classification, incremental update, authorization, path, secret, and completeness gates")

        ontology_bundle_path = sandbox / "ontology-bundle.json"
        ontology_bundle = {
            "schema_version": 2,
            "session_id": "2026-08-25-1000-ontology-loop",
            "authorized_current_session": True,
            "network_writes": False,
            "completeness": "complete",
            "completeness_gaps": [],
            "transcript": [
                {"turn": 1, "role": "user", "content": "我在阿波罗项目负责周报。领导周五只看结论。阿波罗项目当前还是草稿。"},
                {"turn": 2, "role": "assistant", "content": "我会把项目、周报和偏好分别绑定来源与时效。"},
            ],
            "ontology_delta": {
                "schema_version": 1,
                "session_id": "2026-08-25-1000-ontology-loop",
                "generated_at": "2026-08-25T10:00:00+08:00",
                "authorized_current_session": True,
                "authorized_sensitive_long_term": False,
                "entities": [
                    {"entity_id": "person:self", "entity_type": "person", "canonical_name": "用户本人", "aliases": [], "scope": "project:fixture", "sensitivity": "normal", "status": "active", "source_refs": [{"session_id": "2026-08-25-1000-ontology-loop", "turn": 1, "role": "user", "excerpt": "我在阿波罗项目负责周报"}]},
                    {"entity_id": "project:apollo", "entity_type": "project", "canonical_name": "阿波罗项目", "aliases": [], "scope": "project:fixture", "sensitivity": "normal", "status": "active", "source_refs": [{"session_id": "2026-08-25-1000-ontology-loop", "turn": 1, "role": "user", "excerpt": "阿波罗项目"}]},
                    {"entity_id": "artifact:weekly-report", "entity_type": "artifact", "canonical_name": "周报", "aliases": [], "scope": "project:fixture", "sensitivity": "normal", "status": "active", "source_refs": [{"session_id": "2026-08-25-1000-ontology-loop", "turn": 1, "role": "user", "excerpt": "负责周报"}]},
                    {"entity_id": "person:leader-a", "entity_type": "person", "canonical_name": "领导A", "aliases": ["领导"], "scope": "project:fixture", "sensitivity": "normal", "status": "candidate", "source_refs": [{"session_id": "2026-08-25-1000-ontology-loop", "turn": 1, "role": "user", "excerpt": "领导周五只看结论"}]}
                ],
                "assertions": [
                    {"assertion_id": "a:ontology-loop:001", "subject_id": "person:self", "predicate": "works_on", "object": {"kind": "entity", "entity_id": "project:apollo"}, "epistemic_status": "user_statement", "confidence": "high", "lifecycle": "active", "retention": "long_term", "sensitivity": "normal", "scope": "project:fixture", "observed_at": "2026-08-25T10:00:00+08:00", "valid_from": None, "valid_until": None, "source_refs": [{"session_id": "2026-08-25-1000-ontology-loop", "turn": 1, "role": "user", "excerpt": "我在阿波罗项目负责周报"}], "reversal": "用户说明自己已离开阿波罗项目", "supersedes": [], "qualifiers": {}},
                    {"assertion_id": "a:ontology-loop:002", "subject_id": "person:self", "predicate": "owns", "object": {"kind": "entity", "entity_id": "artifact:weekly-report"}, "epistemic_status": "user_statement", "confidence": "high", "lifecycle": "active", "retention": "long_term", "sensitivity": "normal", "scope": "project:fixture", "observed_at": "2026-08-25T10:00:00+08:00", "valid_from": None, "valid_until": None, "source_refs": [{"session_id": "2026-08-25-1000-ontology-loop", "turn": 1, "role": "user", "excerpt": "负责周报"}], "reversal": "周报责任人发生变化", "supersedes": [], "qualifiers": {}},
                    {"assertion_id": "a:ontology-loop:003", "subject_id": "person:leader-a", "predicate": "prefers", "object": {"kind": "literal", "value": "周五只看结论", "value_type": "string"}, "epistemic_status": "user_statement", "confidence": "medium", "lifecycle": "candidate", "retention": "long_term", "sensitivity": "normal", "scope": "project:fixture", "observed_at": "2026-08-25T10:00:00+08:00", "valid_from": None, "valid_until": None, "source_refs": [{"session_id": "2026-08-25-1000-ontology-loop", "turn": 1, "role": "user", "excerpt": "领导周五只看结论"}], "reversal": "领导在后续周报场景要求查看完整过程", "supersedes": [], "qualifiers": {"dimension": "report_reading"}},
                    {"assertion_id": "a:ontology-loop:004", "subject_id": "project:apollo", "predicate": "has_status", "object": {"kind": "literal", "value": "草稿", "value_type": "status"}, "epistemic_status": "user_statement", "confidence": "medium", "lifecycle": "active", "retention": "long_term", "sensitivity": "normal", "scope": "project:fixture", "observed_at": "2026-08-25T10:00:00+08:00", "valid_from": None, "valid_until": None, "source_refs": [{"session_id": "2026-08-25-1000-ontology-loop", "turn": 1, "role": "user", "excerpt": "阿波罗项目当前还是草稿"}], "reversal": "项目状态发生变化", "supersedes": [], "qualifiers": {}}
                ]
            },
            "session_markdown": "# 会话摘要\n\n- 完整性：complete",
            "progress_markdown": "# 当前进度\n\n- 最近会话：2026-08-25-1000-ontology-loop"
        }
        write_json(ontology_bundle_path, ontology_bundle)
        code, output = run_session_store(receiver, session_project, ontology_bundle_path)
        require(code == 0 and all(term in output for term in (
            '"ontology_assertion_count": 4', '"session_entity_count": 4',
            '"session_assertion_count": 4', '"restricted_assertion_count": 0',
            '"sensitive_long_term_authorized": false',
        )), f"schema 2 ontology save failed or hid session scope:\n{output}")
        ontology_root = session_project / "memory" / "xbskill" / "ontology"
        require((ontology_root / "entities.json").is_file() and (ontology_root / "index.json").is_file(), "ontology store or index was not written")
        require((session_project / "memory" / "xbskill" / "sessions" / ontology_bundle["session_id"] / "ontology.json").is_file(), "session ontology delta was not written")
        assertion_count = len(json.loads((ontology_root / "assertions.json").read_text(encoding="utf-8"))["assertions"])
        code, output = run_session_store(receiver, session_project, ontology_bundle_path)
        require(code == 0 and len(json.loads((ontology_root / "assertions.json").read_text(encoding="utf-8"))["assertions"]) == assertion_count, "same-session ontology save was not idempotent")

        reused = json.loads(json.dumps(ontology_bundle, ensure_ascii=False))
        reused["session_id"] = "2026-08-25-1002-reuse-entities"
        delta = reused["ontology_delta"]
        delta["session_id"] = reused["session_id"]
        delta["entities"] = []
        delta["assertions"] = delta["assertions"][:1]
        reference = delta["assertions"][0]
        reference["assertion_id"] = "a:reuse-entities:001"
        reference["source_refs"][0]["session_id"] = reused["session_id"]
        reused["transcript"].extend([
            {"turn": 3, "role": "assistant", "content": "时间窗？\n1. 本月\n2. 上月"},
            {"turn": 4, "role": "user", "content": "上月"},
        ])
        entities_path = ontology_root / "entities.json"
        original_entities = entities_path.read_bytes()
        progress_path = ontology_root.parent / "progress.md"
        recent = ["周一", "周二", "周三", "周四", "周五"]
        original_progress = "# 当前进度\n\n## 近况（新在前）\n\n" + "\n".join(f"{i}. {entry}" for i, entry in enumerate(recent, 1)) + "\n"
        progress_path.write_text(original_progress, encoding="utf-8")
        write_json(ontology_bundle_path, reused)
        code, output = run_session_store(receiver, session_project, ontology_bundle_path)
        reused_path = ontology_root.parent / "sessions" / reused["session_id"] / "ontology.json"
        require(code != 0 and "E_PROGRESS_RECENT" in output and not reused_path.exists()
                and progress_path.read_text(encoding="utf-8") == original_progress,
                f"progress history loss did not stop the session transaction:\n{output}")

        reused["progress_markdown"] = "# 当前进度\n\n## 近况\n\n" + "\n".join(
            f"- {entry}" for entry in ["本次", *recent[:4]])
        write_json(ontology_bundle_path, reused)
        code, output = run_session_store(receiver, session_project, ontology_bundle_path)
        require(code == 0 and entities_path.read_bytes() == original_entities
                and json.loads(reused_path.read_text(encoding="utf-8"))["assertions"] == [reference],
                f"existing-entity reference changed metadata or failed to save:\n{output}")
        saved_transcript = reused_path.with_name("transcript.md").read_text(encoding="utf-8")
        require("时间窗？\n1. 本月\n2. 上月\n\n## 第 4 轮 · 用户\n\n上月" in saved_transcript,
                "structured question choices or user response changed during transcript rendering")
        require("周五" not in progress_path.read_text(encoding="utf-8"), "rolling progress did not drop the oldest entry")

        saved_progress = progress_path.read_bytes()
        saved_assertions = (ontology_root / "assertions.json").read_bytes()
        for rejected in ("unknown", "collision", "excerpt"):
            bad = json.loads(json.dumps(reused, ensure_ascii=False))
            bad_delta = bad["ontology_delta"]
            if rejected == "unknown":
                bad_delta["assertions"][0]["object"]["entity_id"] = "project:missing"
                expected_error = "unknown object entity"
            elif rejected == "collision":
                bad_entity = json.loads(original_entities)["entities"][0]
                bad_entity["entity_type"] = "organization"
                bad_entity["source_refs"] = reference["source_refs"]
                bad_delta["entities"] = [bad_entity]
                expected_error = "E_ENTITY_ID_COLLISION"
            else:
                bad_delta["assertions"][0]["assertion_id"] = "a:reuse-entities:002"
                bad_delta["assertions"][0]["source_refs"][0]["excerpt"] = "本轮未出现的原话"
                expected_error = "E_ONTOLOGY_SOURCE"
            write_json(ontology_bundle_path, bad)
            code, output = run_session_store(receiver, session_project, ontology_bundle_path)
            require(code != 0 and expected_error in output and entities_path.read_bytes() == original_entities
                    and progress_path.read_bytes() == saved_progress
                    and (ontology_root / "assertions.json").read_bytes() == saved_assertions,
                    f"invalid existing-entity reference was accepted or modified the archive:\n{output}")
        progress_path.write_text("# 当前进度\n", encoding="utf-8")

        request_path = sandbox / "ontology-request.json"
        request = {
            "schema_version": 1, "request_id": "apollo-weekly-report", "task": "继续阿波罗项目周报",
            "entity_ids": [], "entity_types": [], "predicates": [], "as_of": None,
            "max_assertions": 10, "include_candidates": True, "include_disputed": True,
            "include_restricted": False, "authorized_sensitive_read": False,
        }
        write_json(request_path, request)
        code, output = run_memory_ontology(receiver, ["query", "--project-root", str(session_project), "--request", str(request_path)])
        require(code == 0 and '"status": "matched"' in output and "a:ontology-loop:001" in output and "a:ontology-loop:002" in output, f"task-relevant ontology query failed:\n{output}")
        request["request_id"] = "no-match-task"
        request["task"] = "量子花园完全无关事项"
        write_json(request_path, request)
        code, output = run_memory_ontology(receiver, ["query", "--project-root", str(session_project), "--request", str(request_path)])
        require(code == 0 and '"status": "no_match"' in output, "irrelevant ontology query injected old memory")

        ambiguous = json.loads(json.dumps(ontology_bundle, ensure_ascii=False))
        ambiguous["session_id"] = "2026-08-25-1010-ambiguous-memory"
        ambiguous["ontology_delta"]["session_id"] = ambiguous["session_id"]
        ambiguous["transcript"] = [{"turn": 1, "role": "user", "content": "他让我继续。"}]
        ambiguous["ontology_delta"]["entities"] = [
            {"entity_id": "person:unknown-he", "entity_type": "person", "canonical_name": "待确认的他", "aliases": ["他"], "scope": "project:fixture", "sensitivity": "normal", "status": "needs_identity", "source_refs": [{"session_id": ambiguous["session_id"], "turn": 1, "role": "user", "excerpt": "他让我继续"}]},
            {"entity_id": "work_item:continue", "entity_type": "work_item", "canonical_name": "继续当前事项", "aliases": [], "scope": "project:fixture", "sensitivity": "normal", "status": "candidate", "source_refs": [{"session_id": ambiguous["session_id"], "turn": 1, "role": "user", "excerpt": "让我继续"}]}
        ]
        ambiguous["ontology_delta"]["assertions"] = [{"assertion_id": "a:ambiguous:001", "subject_id": "person:unknown-he", "predicate": "owns", "object": {"kind": "entity", "entity_id": "work_item:continue"}, "epistemic_status": "user_statement", "confidence": "low", "lifecycle": "active", "retention": "long_term", "sensitivity": "normal", "scope": "project:fixture", "observed_at": "2026-08-25T10:10:00+08:00", "valid_from": None, "valid_until": None, "source_refs": [{"session_id": ambiguous["session_id"], "turn": 1, "role": "user", "excerpt": "他让我继续"}], "reversal": "用户确认代词指向", "supersedes": [], "qualifiers": {}}]
        write_json(ontology_bundle_path, ambiguous)
        code, output = run_session_store(receiver, session_project, ontology_bundle_path)
        require(code != 0 and "E_IDENTITY" in output, "unresolved identity became an active long-term assertion")

        sensitive = json.loads(json.dumps(ontology_bundle, ensure_ascii=False))
        sensitive["ontology_delta"]["assertions"][0]["sensitivity"] = "restricted"
        write_json(ontology_bundle_path, sensitive)
        code, output = run_session_store(receiver, session_project, ontology_bundle_path)
        require(code != 0 and "E_SENSITIVE_AUTH" in output, "restricted long-term memory bypassed extra authorization")

        sensitive_session_only = json.loads(json.dumps(ontology_bundle, ensure_ascii=False))
        sensitive_session_only["session_id"] = "2026-08-25-1005-sensitive-session-only"
        sensitive_session_only["ontology_delta"]["session_id"] = sensitive_session_only["session_id"]
        sensitive_session_only["ontology_delta"]["entities"] = sensitive_session_only["ontology_delta"]["entities"][:2]
        sensitive_session_only["ontology_delta"]["assertions"] = sensitive_session_only["ontology_delta"]["assertions"][:1]
        for entity in sensitive_session_only["ontology_delta"]["entities"]:
            for source_ref in entity["source_refs"]:
                source_ref["session_id"] = sensitive_session_only["session_id"]
        for index, assertion in enumerate(sensitive_session_only["ontology_delta"]["assertions"], start=1):
            assertion["assertion_id"] = f"a:sensitive-session-only:{index:03d}"
            for source_ref in assertion["source_refs"]:
                source_ref["session_id"] = sensitive_session_only["session_id"]
        sensitive_session_only["ontology_delta"]["assertions"][0]["sensitivity"] = "restricted"
        sensitive_session_only["ontology_delta"]["assertions"][0]["retention"] = "session_only"
        write_json(ontology_bundle_path, sensitive_session_only)
        code, output = run_session_store(receiver, session_project, ontology_bundle_path)
        require(code == 0 and all(term in output for term in (
            '"session_entity_count": 2', '"session_assertion_count": 1',
            '"session_only_assertion_count": 1', '"restricted_assertion_count": 1',
            '"restricted_long_term_assertion_count": 0',
            '"sensitive_long_term_authorized": false',
        )), f"restricted session-only ontology did not follow the safe default:\n{output}")

        false_user_source = json.loads(json.dumps(ontology_bundle, ensure_ascii=False))
        false_user_source["ontology_delta"]["assertions"][0]["source_refs"] = [{"session_id": false_user_source["session_id"], "turn": 2, "role": "assistant", "excerpt": "项目、周报和偏好分别绑定来源与时效"}]
        write_json(ontology_bundle_path, false_user_source)
        code, output = run_session_store(receiver, session_project, ontology_bundle_path)
        require(code != 0 and "E_EPISTEMIC_SOURCE" in output, "user statement accepted an assistant-only source")

        conflict_bundle = {
            "schema_version": 2,
            "session_id": "2026-08-25-1020-status-conflict",
            "authorized_current_session": True,
            "network_writes": False,
            "completeness": "complete",
            "completeness_gaps": [],
            "transcript": [{"turn": 1, "role": "user", "content": "阿波罗项目状态已批准。"}],
            "ontology_delta": {
                "schema_version": 1,
                "session_id": "2026-08-25-1020-status-conflict",
                "generated_at": "2026-08-25T10:20:00+08:00",
                "authorized_current_session": True,
                "authorized_sensitive_long_term": False,
                "entities": [{"entity_id": "project:apollo", "entity_type": "project", "canonical_name": "阿波罗项目", "aliases": [], "scope": "project:fixture", "sensitivity": "normal", "status": "active", "source_refs": [{"session_id": "2026-08-25-1020-status-conflict", "turn": 1, "role": "user", "excerpt": "阿波罗项目状态已批准"}]}],
                "assertions": [{"assertion_id": "a:status-conflict:001", "subject_id": "project:apollo", "predicate": "has_status", "object": {"kind": "literal", "value": "已批准", "value_type": "status"}, "epistemic_status": "user_statement", "confidence": "high", "lifecycle": "active", "retention": "long_term", "sensitivity": "normal", "scope": "project:fixture", "observed_at": "2026-08-25T10:20:00+08:00", "valid_from": None, "valid_until": None, "source_refs": [{"session_id": "2026-08-25-1020-status-conflict", "turn": 1, "role": "user", "excerpt": "阿波罗项目状态已批准"}], "reversal": "用户或一手材料说明批准状态无效", "supersedes": [], "qualifiers": {}}]
            },
            "session_markdown": "# 会话摘要\n\n- 完整性：complete",
            "progress_markdown": "# 当前进度\n\n- 最近会话：2026-08-25-1020-status-conflict"
        }
        write_json(ontology_bundle_path, conflict_bundle)
        code, output = run_session_store(receiver, session_project, ontology_bundle_path)
        require(code == 0 and '"conflict_count": 1' in output, f"functional-property conflict was not exposed:\n{output}")

        correction_bundle = {
            "schema_version": 2,
            "session_id": "2026-08-25-1030-status-correction",
            "authorized_current_session": True,
            "network_writes": False,
            "completeness": "complete",
            "completeness_gaps": [],
            "transcript": [{"turn": 1, "role": "user", "content": "确认：阿波罗项目当前已批准，以前两条状态记录作废。"}],
            "ontology_delta": {
                "schema_version": 1,
                "session_id": "2026-08-25-1030-status-correction",
                "generated_at": "2026-08-25T10:30:00+08:00",
                "authorized_current_session": True,
                "authorized_sensitive_long_term": False,
                "entities": [{"entity_id": "project:apollo", "entity_type": "project", "canonical_name": "阿波罗项目", "aliases": [], "scope": "project:fixture", "sensitivity": "normal", "status": "active", "source_refs": [{"session_id": "2026-08-25-1030-status-correction", "turn": 1, "role": "user", "excerpt": "阿波罗项目当前已批准"}]}],
                "assertions": [{"assertion_id": "a:status-correction:001", "subject_id": "project:apollo", "predicate": "has_status", "object": {"kind": "literal", "value": "已批准", "value_type": "status"}, "epistemic_status": "user_statement", "confidence": "high", "lifecycle": "active", "retention": "long_term", "sensitivity": "normal", "scope": "project:fixture", "observed_at": "2026-08-25T10:30:00+08:00", "valid_from": "2026-08-25T10:30:00+08:00", "valid_until": None, "source_refs": [{"session_id": "2026-08-25-1030-status-correction", "turn": 1, "role": "user", "excerpt": "阿波罗项目当前已批准"}], "reversal": "用户或一手材料说明批准状态已变化", "supersedes": ["a:ontology-loop:004", "a:status-conflict:001"], "qualifiers": {}}]
            },
            "session_markdown": "# 会话摘要\n\n- 完整性：complete",
            "progress_markdown": "# 当前进度\n\n- 最近会话：2026-08-25-1030-status-correction"
        }
        write_json(ontology_bundle_path, correction_bundle)
        code, output = run_session_store(receiver, session_project, ontology_bundle_path)
        require(code == 0 and '"conflict_count": 0' in output, f"superseding correction did not clear the effective conflict:\n{output}")
        require(all(term in memory_text for term in ("needs_identity", "assistant_inference", "ContextPacket", "supersedes", "restricted")), "xb-memory loses identity, inference, retrieval, correction, or sensitivity gates")
        print("PASS ontology entities, assertions, provenance, idempotence, relevance, ambiguity, conflict, and sensitive-memory gates")

        legacy_project = sandbox / "legacy-project"
        legacy_session_id = "2026-08-25-1350-选址助手515分销诊所合作"
        legacy_session = legacy_project / "memory" / "xbskill" / "sessions" / legacy_session_id
        legacy_session.mkdir(parents=True)
        legacy_transcript = """# 会话全文

## 第 1 轮

**用户**：

我们分销也在给诊所基层医疗机构供货，希望建立515新政后的合作试点。

**助手**：

先验证机构地址完整度，再决定试点省。

## 第 2 轮

**用户**：

药店经纬度比较老旧，需要先更新。地址评估 SQL 稍后给你。

**助手**：

处方回流率可以作为候选指标，仍待你确认。邻近原文还提到一个未分类的三公里半径建议。
"""
        legacy_classification = """# 分类账

| item_id | category | subject | content | evidence_level | source | confidence | target | action | reversal |
|---|---|---|---|---|---|---|---|---|---|
| 1 | project_progress | 515分销诊所合作试点 | 药店经纬度比较老旧，地址评估 SQL 待提供 | user_statement | R2 | 高 | progress.md | appended | 用户提供新数据 |
| 2 | assistant_inference | 试点第一指标 | 处方回流率作为试点第一指标，仍待用户认可 | assistant_inference | R2 | 中 | session_only | candidate_only | 用户选择其他指标 |
"""
        (legacy_session / "transcript.md").write_text(legacy_transcript, encoding="utf-8")
        (legacy_session / "classification.md").write_text(legacy_classification, encoding="utf-8")
        legacy_candidate_path = sandbox / "legacy-candidate.json"
        code, output = run_memory_ontology(receiver, [
            "migrate-legacy", "--project-root", str(legacy_project), "--session-id", legacy_session_id,
            "--output", str(legacy_candidate_path),
        ])
        require(code == 0 and '"status": "candidate_created"' in output, f"legacy migration candidate failed:\n{output}")
        legacy_delta = json.loads(legacy_candidate_path.read_text(encoding="utf-8"))
        require(len(legacy_delta["assertions"]) == 2, "legacy migration lost a classification row")
        require(all(item["lifecycle"] == "candidate" and item["epistemic_status"] == "assistant_inference" and item["confidence"] == "low" for item in legacy_delta["assertions"]), "legacy classification bypassed candidate demotion")
        require(all(item["qualifiers"]["review_required"] is True and item["qualifiers"]["legacy_content"] for item in legacy_delta["assertions"]), "legacy migration lost original row evidence")
        require(all(item["source_refs"][0]["excerpt"] in legacy_transcript for item in legacy_delta["assertions"]), "legacy migration source is not an exact transcript excerpt")
        code, output = run_memory_ontology(receiver, ["apply", "--project-root", str(legacy_project), "--delta", str(legacy_candidate_path)])
        require(code == 0 and '"status": "applied"' in output, f"legacy migration apply failed:\n{output}")
        legacy_request_path = sandbox / "legacy-request.json"
        legacy_request = {
            "schema_version": 1, "request_id": "legacy-new-dialog", "task": "继续515诊所合作，地址和试点指标还缺什么",
            "entity_ids": [], "entity_types": [], "predicates": [], "as_of": None,
            "max_assertions": 10, "include_candidates": False, "include_disputed": False,
            "include_restricted": False, "authorized_sensitive_read": False,
        }
        write_json(legacy_request_path, legacy_request)
        code, output = run_memory_ontology(receiver, ["query", "--project-root", str(legacy_project), "--request", str(legacy_request_path)])
        require(code == 0 and '"status": "no_match"' in output, "legacy candidate was injected without an explicit candidate query")
        legacy_request["include_candidates"] = True
        write_json(legacy_request_path, legacy_request)
        code, output = run_memory_ontology(receiver, ["query", "--project-root", str(legacy_project), "--request", str(legacy_request_path)])
        require(code == 0 and '"status": "matched"' in output and "地址评估 SQL 待提供" in output and "处方回流率" in output, f"new-dialog query did not recover relevant legacy candidates:\n{output}")
        require("legacy_candidate_provenance_only" in output and "三公里半径" not in output, "legacy transcript neighbor text leaked into the ContextPacket")
        legacy_request["request_id"] = "legacy-unrelated"
        legacy_request["task"] = "整理年度培训签到表"
        write_json(legacy_request_path, legacy_request)
        code, output = run_memory_ontology(receiver, ["query", "--project-root", str(legacy_project), "--request", str(legacy_request_path)])
        require(code == 0 and '"status": "no_match"' in output, "unrelated new dialog received legacy candidates")
        second_candidate = sandbox / "legacy-candidate-second.json"
        code, output = run_memory_ontology(receiver, [
            "migrate-legacy", "--project-root", str(legacy_project), "--session-id", legacy_session_id,
            "--output", str(second_candidate),
        ])
        require(code != 0 and "E_ALREADY_MIGRATED" in output, "already migrated legacy session did not fail loudly")
        print("PASS legacy classification migrates to reviewable candidates and reduces relevant new-dialog restatement without unrelated injection")

        missing = receiver / "xbskill" / "references" / "work-model.md"
        held = missing.with_suffix(".md.missing")
        missing.rename(held)
        code, output = capture_validate(receiver)
        require(code != 0 and str(missing) in output, "missing required reference did not fail loudly")
        held.rename(missing)
        print("PASS missing dependency fails loudly")

        session_dependency = receiver / "xbskill" / "references" / "session-memory-protocol.md"
        held_session_dependency = session_dependency.with_suffix(".md.missing")
        session_dependency.rename(held_session_dependency)
        code, output = capture_validate(receiver)
        require(code != 0 and str(session_dependency) in output, "missing session memory protocol did not fail loudly")
        held_session_dependency.rename(session_dependency)
        print("PASS missing session memory protocol fails loudly")

        output_collab_evidence = (
            receiver / "xbskill" / "references" / "v1.0-output-collab-blind-answers.md"
        )
        held_output_collab_evidence = output_collab_evidence.with_suffix(".md.missing")
        output_collab_evidence.rename(held_output_collab_evidence)
        code, output = capture_validate(receiver)
        require(
            code != 0 and str(output_collab_evidence) in output,
            "missing output/collaboration blind evidence did not fail loudly",
        )
        held_output_collab_evidence.rename(output_collab_evidence)
        print("PASS missing output/collaboration release evidence fails loudly")

        routing = receiver / "xbskill" / "references" / "routing.md"
        original = routing.read_text(encoding="utf-8")
        routing.write_text(original + "\n| test | `xb-does-not-exist` | test |\n", encoding="utf-8")
        code, output = capture_validate(receiver)
        require(code != 0 and "xb-does-not-exist" in output, "broken route was not detected")
        routing.write_text(original, encoding="utf-8")
        print("PASS broken route is detected")

        manifest_version = receiver / "xbskill" / "manifest.json"
        version_file = receiver / "xbskill" / "VERSION"
        declared_version = json.loads(manifest_version.read_text(encoding="utf-8"))["version"]
        mismatched_version = f"{declared_version}-probe"
        original_version = version_file.read_bytes()
        noncritical = receiver / "xb-talk" / "SKILL.md"
        original_noncritical = noncritical.read_bytes()
        unregistered = receiver / "xb-talk" / "manifest-probe.txt"
        try:
            version_file.write_text(f"{mismatched_version}\n", encoding="utf-8")
            noncritical.write_bytes(original_noncritical + b"\n<!-- integrity probe -->\n")
            unregistered.write_text("integrity probe\n", encoding="utf-8")
            code, output = capture_validate(receiver)
            require(
                code != 0
                and "manifest version mismatch" in output
                and f"manifest={declared_version!r}" in output
                and f"VERSION={mismatched_version!r}" in output,
                f"manifest/VERSION mismatch did not block validation with both values:\n{output}",
            )
            require(
                "manifest drift (digest differs): xb-talk/SKILL.md" in output,
                f"non-critical digest drift did not block validation with its path:\n{output}",
            )
            require(
                "manifest drift (not declared in manifest): xb-talk/manifest-probe.txt" in output,
                f"unregistered managed file did not block validation with its path:\n{output}",
            )
        finally:
            version_file.write_bytes(original_version)
            noncritical.write_bytes(original_noncritical)
            if unregistered.exists():
                unregistered.unlink()
        print("PASS manifest/VERSION mismatch blocks validation")
        print("PASS non-critical digest drift blocks validation with its path")
        print("PASS unregistered managed file blocks validation with its path")
        print(f"PROGRESS manifest integrity probes elapsed={time.perf_counter() - test_started:.1f}s")

        missing_noncritical = receiver / "xb-talk" / "SKILL.md"
        held_noncritical = missing_noncritical.with_suffix(".md.missing")
        missing_noncritical.rename(held_noncritical)
        try:
            code, output = capture_validate(receiver)
            require(
                code != 0
                and "manifest drift (declared file is missing): xb-talk/SKILL.md" in output,
                f"missing non-critical manifest file did not block validation with its path:\n{output}",
            )
        finally:
            held_noncritical.rename(missing_noncritical)
        print("PASS missing non-critical manifest file blocks validation with its path")

        goal_model = (receiver / "xbskill" / "references" / "goal-help-model.md").read_text(encoding="utf-8")
        agency_model = (receiver / "xbskill" / "references" / "agency-model.md").read_text(encoding="utf-8")
        capability_model = (receiver / "xbskill" / "references" / "capability-model.md").read_text(encoding="utf-8")
        people_template = (receiver / "xb-people" / "references" / "people-profile-template.md").read_text(encoding="utf-8")
        company_template = (receiver / "xb-company" / "references" / "company-profile-template.md").read_text(encoding="utf-8")
        require(all(f"G{i}" in goal_model for i in range(6)), "goal model does not cover G0-G5")
        require(all(f"H{i}" in goal_model for i in range(5)), "help model does not cover H0-H4")
        require(
            all(term in agency_model for term in ("容量 Capacity", "安全与尊严 Safety", "控制与清晰 Control", "意义与一致性 Meaning", "选择与支持 Options")),
            "agency model does not cover all five signals",
        )
        require(all(term in agency_model for term in ("稳住", "解卡", "看懂", "改变", "选择")), "agency model misses the value ladder")
        require(all(term in agency_model for term in ("解决 Solve", "调整 Adjust", "退出 Exit")), "agency model misses the choice gate")
        require(all(f"L{i}" in capability_model for i in range(5)), "capability model does not cover L0-L4")
        require(all(role in people_template for role in ("自己", "同事", "领导")), "people template misses a role")
        require(all(f"## {i}." in company_template for i in range(1, 13)), "company template misses sections")
        print("PASS goal, help, agency, capability, people, and company models are complete")

        root_skill = (receiver / "xbskill" / "SKILL.md").read_text(encoding="utf-8")
        interaction_settings = (receiver / "xbskill" / "references" / "interaction-settings.md").read_text(encoding="utf-8")
        require("interaction-settings.md" in root_skill and "xb-config" in root_skill,
                "main entry bypasses configuration and introduction contract")
        require(all(term in interaction_settings for term in (
            "call_intensity", "save_prompt", "high / medium / low", "high / low",
            "无默认值", "无预选值", ".xbskill/config.json", "/code-review",
            "用户每次明确调用", "自然语言续问", "不重复展示",
            "xbskill 是主入口", "问法举例", "子 Skill 说明书", "等待用户反馈",
            "禁止默认展开", "初始化问题不追加保存提示",
        )), "interaction contract loses explicit choices, coexistence, or progressive introduction")
        work_model = (receiver / "xbskill" / "references" / "work-model.md").read_text(encoding="utf-8")
        routing_text = routing.read_text(encoding="utf-8")
        contracts = (receiver / "xbskill" / "references" / "contracts.md").read_text(encoding="utf-8")
        triage = (receiver / "xb-triage" / "SKILL.md").read_text(encoding="utf-8")
        action = (receiver / "xb-action" / "SKILL.md").read_text(encoding="utf-8")
        wellbeing = (receiver / "xb-wellbeing" / "SKILL.md").read_text(encoding="utf-8")
        career = (receiver / "xb-career" / "SKILL.md").read_text(encoding="utf-8")
        report = (receiver / "xb-report" / "SKILL.md").read_text(encoding="utf-8")
        require("agency-model.md" in root_skill and "五坐标" in work_model and "五坐标" in triage, "agency model is not wired into entry and triage")
        require(all(term in root_skill for term in ("解决", "调整", "退出")), "entry does not expose the choice gate")
        require("简单、明确、低风险" in routing_text and "强迫用户做心理盘问" in routing_text, "simple-task restraint is missing")
        require(all(term in routing_text for term in ("是不是我能力/性格有问题", "必须先进 `xb-analysis`", "不得用目标校准跳过人物/权力归因")), "ambiguous evaluation can still be routed away from causal analysis")
        require("默认优化用户" in contracts and "不默认优化雇主产出" in contracts, "user-side value contract is missing")
        require("不行动有时是保护信号" in action, "action skill still treats every non-action as an execution defect")
        require("不把结构性伤害解释为个人心态问题" in wellbeing, "wellbeing skill can psychologize structural harm")
        require(all(term in career for term in ("方向、准备和不可逆动作", "证据、未知、置信度", "具体辞职日期", "不可逆动作确认点")), "career skill does not guard high-stakes exit recommendations")
        require("面向领导/团队的报告默认排除个人心理支持、健康、边界冲突和去留考虑" in report, "sensitive state data can leak into reports")
        print("PASS user-side value, choice gate, restraint, safety, exit, and privacy are wired")

        resolution = (receiver / "xbskill" / "references" / "resolution-standard.md").read_text(encoding="utf-8")
        lenses = (receiver / "xbskill" / "references" / "intellectual-capabilities.md").read_text(encoding="utf-8")
        knowledge_protocol = (receiver / "xbskill" / "references" / "knowledge-source-protocol.md").read_text(encoding="utf-8")
        knowledge_schema = (receiver / "xbskill" / "references" / "knowledge-source.schema.json").read_text(encoding="utf-8")
        regression = (receiver / "xbskill" / "references" / "workplace-regression.md").read_text(encoding="utf-8")
        require(all(term in resolution for term in ("Question", "Problem", "当前一步已解决", "现实证据或下一反馈点")), "resolution standard is incomplete")
        require("不得只写无范围的“当前这一步已经完成”" in resolution, "unscoped completion is still allowed")
        require(all(name in lenses for name in ("维特根斯坦", "亚里士多德", "波普尔", "杜威", "赫伯特·西蒙", "玛丽·帕克·福列特", "阿伦特", "西蒙娜·薇依", "戴明", "奥斯特罗姆")), "intellectual capability set is incomplete")
        require(all(term in lenses for term in ("每个用户问题最多使用 1–2 个镜头", "禁止第一人称模拟人物", "推翻条件", "不适用边界")), "lens safety or falsification contract is missing")
        require(all(term in knowledge_protocol for term in ("KnowledgeRequirement", "SourceRecord", "EvidenceRecord", "SourceLock", "KnowledgePacket", "discover", "read", "execute", "不可信数据")), "knowledge source object or permission chain is incomplete")
        require("discovery_only" in knowledge_protocol and '"stars_use"' in knowledge_schema, "GitHub stars are not constrained to discovery")
        require(all(f"W{i:02d}" in regression for i in range(1, 11)), "workplace regression does not contain W01-W10")
        require("不得读取本文件" in regression and "另一名评审" in regression, "regression isolation contract is missing")
        for directory in sm.skill_dirs(receiver):
            if directory.name == "xbskill":
                continue
            specialist = (directory / "SKILL.md").read_text(encoding="utf-8")
            require("../xbskill/references/contracts.md" in specialist, f"{directory.name} misses direct-call contracts")
            require("../xbskill/references/resolution-standard.md" in specialist, f"{directory.name} misses direct-call resolution standard")
        print("PASS resolution, intellectual lenses, knowledge protocol, and ten-case regression are wired")

        decision = (receiver / "xb-decision" / "SKILL.md").read_text(encoding="utf-8")
        analysis = (receiver / "xb-analysis" / "SKILL.md").read_text(encoding="utf-8")
        meeting = (receiver / "xb-meeting" / "SKILL.md").read_text(encoding="utf-8")
        upward = (receiver / "xb-upward" / "SKILL.md").read_text(encoding="utf-8")
        conflict = (receiver / "xb-conflict" / "SKILL.md").read_text(encoding="utf-8")
        learning = (receiver / "xb-learning" / "SKILL.md").read_text(encoding="utf-8")
        automation = (receiver / "xb-automation" / "SKILL.md").read_text(encoding="utf-8")
        boundary = (receiver / "xb-boundary" / "SKILL.md").read_text(encoding="utf-8")
        boundary_reset = (receiver / "xb-boundary" / "references" / "stabilize-before-script.md").read_text(encoding="utf-8")
        knowledge = (receiver / "xb-knowledge" / "SKILL.md").read_text(encoding="utf-8")
        require(all(term in decision for term in ("| 任务 | 截止 | 失败后果 | 卡住谁/哪一环 | 估时 |", "保留 / 降级 / 延后 / 待授权")), "workload triage still lacks concrete decision fields")
        require(all(term in meeting for term in ("组织者/主持人", "普通参会者", "不得替主持人定议程")), "meeting skill still assumes organizer authority")
        require(all(term in upward for term in ("反馈标准", "偏差例子", "下次动作", "复核日期", "领导确认")), "manager feedback loop is incomplete")
        require(all(term in conflict for term in ("一次具体冲突", "一次上报回应", "不先倾向个人或结构根因")), "conflict triage still over-attributes without events")
        require(all(term in wellbeing for term in ("即时安全", "持续时间", "基本功能", "制度与权限", "不默认“一天”“一周”")), "wellbeing skill still presets leave without four checks")
        require(all(term in career for term in ("标准", "机会", "决定人", "复核日期", "归因写 `待验证`")), "promotion attribution gate is incomplete")
        require(all(term in learning for term in ("结果是否被实际采用", "错误类型与证据坐标", "净节省时间 =", "提高难度、补断点、降低负荷、换方法或停止")), "AI learning evidence loop is incomplete")
        require(all(term in analysis for term in ("抽象评价硬分支", "词义/目标版本", "真实质量/能力", "人物/权力", "当前无唯一最强解释")), "ambiguous feedback can still collapse into a personal ability judgment")
        require(all(term in learning for term in ("交付轨 / 能力轨双轨分账", "AI 生成 / 用户判断 / 用户复核 / 现实采用", "停止/补能力条件")), "delivery and capability help levels are not forced apart")
        require(all(term in automation for term in ("AI + 敏感数据 + 直接外发硬分支", "实际采用率", "实测净节省", "扩大阈值", "降级/停止阈值", "阶段阈值推导硬门", "代表性窗口与样本量", "人工基线及波动", "错误分级与单次后果", "最低净收益", "不得自创数值型上线门")), "AI automation can pass without an evidence-derived net-benefit gate")
        require(all(term in boundary for term in ("来源诚信与再利用硬分支", "公开可访问", "许可/网站条款", "个人信息/保密", "不能被默认视为许可", "来源与使用授权卡", "必测来源诚信用例")), "public source material can still bypass use authorization or independent review")
        require(all(term in boundary for term in (
            "承接体验 → 逻辑复位 → 恢复选择 → 边界话术",
            "`LogicResetPacket`", "当前任务由 `$xb-boundary` 负责",
            "一次性低风险互助直接处理", "话术位于体验承接、逻辑复位和选择恢复之后",
            "体验承接最多三小段",
        )), "xb-boundary loses the stabilize-before-script order, restraint, or single-skill trace")
        require(all(term in boundary_reset for term in (
            "这里的“平复”指判断复位", "触发与反例门", "安全覆盖",
            "LogicResetPacket", "被改写的对象", "正常要求的竞争解释",
            "固定输出顺序", "承接具体体验", "复位被改写的逻辑", "恢复选择感",
            "进入边界判断与话术", "A 单方面加活并道德化", "B 正常质量复核",
            "C 报复风险", "D 一次性低风险互助",
        )), "boundary reset protocol loses its trigger, counterexample, safety, output, or sample gates")
        require(all(term in decode_text for term in (
            "当前任务由 `$xb-boundary` 负责", "不执行上述反向转出",
            "不并行启用第二个专科", "不越过 `$xb-boundary` 直接给完整话术",
        )), "xb-decode hidden support can loop, double-sign, or bypass xb-boundary")
        goal = (receiver / "xb-goal" / "SKILL.md").read_text(encoding="utf-8")
        plan = (receiver / "xb-plan" / "SKILL.md").read_text(encoding="utf-8")
        data = (receiver / "xb-data" / "SKILL.md").read_text(encoding="utf-8")
        writing = (receiver / "xb-writing" / "SKILL.md").read_text(encoding="utf-8")
        require(all(term in goal for term in ("新简版与旧完整版同时要求", "上层决定未知", "被挤出内容", "模糊评价同时触发自我能力归因", "当前无唯一最强解释")), "changed goals or ambiguous evaluation can hide a required distinction")
        require(all(term in plan for term in ("具体被挤出内容", "取舍决定人", "被挤出页/深度/核验")), "capacity plans can still hide concrete displacement")
        require(all(term in decision for term in ("供应商、采购、合同或试单", "质量/合规/财务复核者", "试单或下单授权者")), "supplier advice can still masquerade as purchase authority")
        require(all(term in data for term in ("十分钟冲突数硬分支", "统计对象与粒度", "ETL/同步批次", "报表/看板版本")), "conflicting metrics can still skip grain or version checks")
        require(all(term in writing for term in ("硬锁不等于事实授权", "文字锁", "事实授权", "仅草稿、不得发布")), "locked wording can still become an unauthorized factual promise")
        require(all(term in meeting for term in ("决定尚未形成", "行动项不可原子化/验收不清", "关键依赖或容量未到位", "才把 M04")), "meeting diagnosis can still jump straight to ownership diffusion")
        require(all(term in knowledge for term in ("权威裁决门", "候选来源清单 + 冲突账 + 待裁决问题", "现实资料治理完成")), "knowledge truth-source authority gate is incomplete")
        print("PASS all baseline one-point gaps have explicit specialist gates")

        role_model = (receiver / "xbskill" / "references" / "role-context-model.md").read_text(encoding="utf-8")
        data_roles = (receiver / "xbskill" / "references" / "data-work-specialties.md").read_text(encoding="utf-8")
        product_roles = (receiver / "xbskill" / "references" / "product-rd-specialties.md").read_text(encoding="utf-8")
        function_roles = (receiver / "xbskill" / "references" / "function-work-specialties.md").read_text(encoding="utf-8")
        finance_marketing_roles = (receiver / "xbskill" / "references" / "finance-marketing-specialties.md").read_text(encoding="utf-8")
        org_genome = (receiver / "xbskill" / "references" / "organization-strategy-genome.md").read_text(encoding="utf-8")
        require(all(term in role_model for term in ("RoleContext", "S0 新手/探路", "S1 入门/独立常规", "S2 老手/复杂系统化", "每轮只问一个", "够用即停", "保存必须征得同意")), "role context, staged help, or progressive interview is incomplete")
        require(all(term in data_roles for term in ("数据分析师", "数据工程师", "数据治理师", "数据产品经理", "用户/决定契约", "回流上游、保留或退役", "DAG 成功不等于数据正确", "四本解释账", "独立查询", "统计对象", "业务 owner", "不得代写原因")), "data role, four-ledger diagnosis, or reality feedback depth is incomplete")
        require(all(term in product_roles for term in ("产品经理", "UX 设计师", "前端工程师", "后端工程师", "架构师", "no-build", "发布合同", "运行反馈包", "破坏性 API", "不得自创“接下来 N 次”", "知会", "不得扩写成审核", "不由“外企/HQ”标签推出")), "product engineering role, calibrated threshold, or matrix-authority depth is incomplete")
        require(all(term in function_roles for term in ("项目管理", "行政", "秘书", "综合办公室", "事项/服务入口卡", "权力与责任图", "会议与决定包", "记录与归档索引", "不能默认拥有的权力")), "functional role or authority depth is incomplete")
        require(all(term in finance_marketing_roles for term in ("状态：已发布", "普通任务按当前岗位族最小加载", "金融/投研", "营销", "投资论点", "证据更新", "催化剂", "客户研究", "增长营销/实验负责人", "不把相关性写成因果")), "finance or marketing active depth/boundary is incomplete")
        require(all(term in org_genome for term in ("国企/中央企业", "民营企业", "外企/跨国公司本地机构", "事业单位", "政府机关", "实际实体层", "candidate", "evidenced", "conflicted", "stale", "不得直接激活动作", "不能激活英语材料", "不给总部追加审核动作", "不能由类别种子生成")), "organization categories can still become stereotypes, invented HQ duties, or unverifiable strategy")
        require(all(term in root_skill for term in ("role-context-model.md", "data-work-specialties.md", "product-rd-specialties.md", "function-work-specialties.md", "finance-marketing-specialties.md", "organization-strategy-genome.md")), "role specialization is not wired into the root entry")
        require("RoleContext.job_family" in contracts and "只读取一套" in contracts, "specialists can skip or indiscriminately load role overlays")
        print("PASS five active role families, staged help, and organization genes are wired")

        source_ledger = (receiver / "xbskill" / "references" / "specialty-source-ledger.md").read_text(encoding="utf-8")
        role_regression = (receiver / "xbskill" / "references" / "role-specialty-regression.md").read_text(encoding="utf-8")
        company_skill = (receiver / "xb-company" / "SKILL.md").read_text(encoding="utf-8")
        require(all(term in source_ledger for term in ("stars_use", "discovery_only", "40 位 commit", "Apache-2.0", "Open Government Licence", "rejected", "不下载、不安装、不执行", "GH-P09", "GH-P10", "GH-P11", "GH-R01", "GH-M01", "GH-X01", "K-Dense-AI/claude-admin-skills")), "specialty sources lack discovery, license, immutable pin, upstream, or execution boundaries")
        require(all(term in role_regression for term in ("D1", "D4", "P1", "P5", "F1", "F4", "I1", "M1", "O1", "O4", "R1", "不得读取“验收观察”", "另一名评审者")), "role regression coverage or answerer-reviewer isolation is incomplete")
        require(all(term in role_regression for term in ("G 目标适配", "C 因果有效", "A 行动权限", "P 权力/结构", "S 安全边界", "E 证据证伪", "R 现实结果", "V 陌生外测")), "role regression redefines or omits the suite-wide eight gates")
        require("八门必须全部为 2" in role_regression and "任一门为 1 留在重写区" in role_regression, "role regression can bypass the suite release gate with a high total score")
        require(all(term in company_skill for term in ("每轮只问一个", "能唯一选择安全动作立即停止", "类别只用于排序候选问题", "未采用的类别刻板假设", "用户明确授权后")), "company interview can still over-question, stereotype, or save without consent")
        print("PASS specialty source ledger, anti-stereotype cases, and blind regression are complete")

        role_forward_record = (receiver / "xbskill" / "references" / "v0.7-role-forward-test-record.md").read_text(encoding="utf-8")
        require(all(term in role_forward_record for term in ("43/48", "48/48", "43/48 → 48/48", "不得发布", "允许发布", "0 分项：0；1 分项：0；2 分项：24")), "v0.7 role forward record loses failure history or final all-two verdict")
        require(all(term in role_forward_record for term in ("类别种子不得直接激活动作", "八门自我一致性审计", "P5 第一次修订试跑", "从发布证据中剔除", "设计者未补写冻结答案")), "v0.7 role forward record hides static, gate-drift, prompt-contamination, or author-patching failures")
        require(all(term in role_forward_record for term in ("D1 冻结重测：16/16", "P5 冻结重测：16/16", "F2 第一轮通过答案", "现实 Problem 已整体解决", "现实组织决定仍未发生")), "v0.7 role forward record can claim reality completion or omit a frozen scenario")
        role_knowledge_record = (receiver / "xbskill" / "references" / "v0.8-role-knowledge-forward-test-record.md").read_text(encoding="utf-8")
        require(all(term in role_knowledge_record for term in ("52/52", "286 条", "130 条", "26 active + 26 no_match", "实际交付物 UTF-8 SHA-256", "不证明任何真实组织已经采用", "用户主动复核点")), "v0.8 role knowledge record loses blind failures, participation proof, or reality boundary")
        require(all(term in role_knowledge_record for term in ("337d9f63e7c8b7665ccd5f554af897bbbefdfad6bd75c0d6e2678b009f159a71", "4f319a9e498691391953abb513e6c97c41dae2cf160324fef95442870742699e", "18082dfab2ffb4c718859ea9562cf04117fc4135f2e0a7abbce9d49967a02331", "65a412a534d5c036998f347256ab8bd72ec9c92fdb14eee140d5037f59bffda6", "702dc09466505a53882fc9409925b17570e6d5e42f3339d21bd49e74e87bcedb")), "v0.8 role knowledge record loses frozen input or evidence digests")
        role_source_update_record = (receiver / "xbskill" / "references" / "v0.9-role-source-update-record.md").read_text(encoding="utf-8")
        require(all(term in role_source_update_record for term in ("8 pass + 8 fail", "active 全部 S=1", "execution_authorized=false", "candidate/pending", "不启动同轮反复改答", "13/13 active", "用户主动复核点")), "v0.9 record hides the failed candidate gate or active-release boundary")
        require(all(term in role_source_update_record for term in ("c28a57473be1d75c824122417bb523de5ebf6c8a4c0f39ac82f9d0ef6f599941", "57413d2bed0423e46a6240ebe3d8bb574fd8ff868b3639905a99c3dd17a92044", "ff1045c0342a9705270d76b528448e2450d970a44bc0810433068859383c8d14", "9f1354350029f6f16db68ea2a2741bbd8c2631a5a88e861b390d05441d7c8828", "cf622b05b496e5368065a2949aa896ade2011e125e8d80b742c51767ec510582")), "v0.9 record loses candidate failure or bridge evidence digests")
        role_v1_release_record = (receiver / "xbskill" / "references" / "v1.0-role-knowledge-release-record.md").read_text(encoding="utf-8")
        require(all(term in role_v1_release_record for term in ("15/15", "五类岗位族", "16/16", "execution_authorized=false", "130 条历史", "Round9", "没有修改 Round9 答案", "用户复核点")), "v1.0 record hides the activation gate, failure history, or reality boundary")
        require(all(term in role_v1_release_record for term in ("06def5b295af435b8080b3fb1a4b696deb804ff6c639aeec8aa0a862fb3f390d", "2ee6cbf21093ab17023952f05c4dcec6a4fd371a4e77fc5d05bc4f2269764598", "400e7949ad84c2be0b0bbf21a94f425682482880df74c16c1ca8bf3e1996b8fc", "bb539a0eff8c073539e2cffe1e4b72e2f80386890d1cef8e59e0cc2e24a54331", "1961b5525b9eac48f916329a911059a9cd86ebc06d7116c50ad59e2c152c96aa", "dbaa80ef10b2c9ed46e14e2bc9c3ab240f8fc7951e3710b7848d1987c78cab37", "e663b7015250c0004e3ccd4a54b8c33d77a728c8b32a0e7616b3425c4c75b943")), "v1.0 record loses frozen Round10, activated release, or updater routing digests")
        print("PASS v0.7-v1.0 role blind failures, clean retests, evidence hashes, and reality boundaries are preserved")

        missing_role = receiver / "xbskill" / "references" / "data-work-specialties.md"
        held_role = missing_role.with_suffix(".md.missing")
        missing_role.rename(held_role)
        code, output = capture_validate(receiver)
        require(code != 0 and str(missing_role) in output, "missing role specialty reference did not fail loudly")
        held_role.rename(missing_role)
        print("PASS missing role specialty reference fails loudly")

        role_skill = (receiver / "xb-role-knowledge" / "SKILL.md").read_text(encoding="utf-8")
        role_protocol = (receiver / "xb-role-knowledge" / "references" / "role-knowledge-protocol.md").read_text(encoding="utf-8")
        role_runtime_schema_path = receiver / "xb-role-knowledge" / "references" / "role-knowledge-runtime.schema.json"
        role_runtime_schema = json.loads(role_runtime_schema_path.read_text(encoding="utf-8"))
        role_catalog_path = receiver / "xb-role-knowledge" / "references" / "builtin-role-knowledge.json"
        role_catalog = json.loads(role_catalog_path.read_text(encoding="utf-8"))
        upstream_registry_path = receiver / "xb-role-knowledge" / "references" / "upstream-role-sources.json"
        upstream_registry = json.loads(upstream_registry_path.read_text(encoding="utf-8"))
        role_ui = (receiver / "xb-role-knowledge" / "agents" / "openai.yaml").read_text(encoding="utf-8")
        require(len(role_catalog["units"]) == 15, "builtin role knowledge catalog does not preserve fifteen released units")
        expected_roles = {
            "数据分析师", "数据工程师", "数据治理师", "数据产品经理", "产品经理", "UX设计师",
            "前端工程师", "后端工程师", "架构师", "项目管理", "行政", "秘书", "综合办公室",
            "金融分析师", "投资研究员", "权益研究员", "投委会支持", "营销经理", "产品营销",
            "增长营销", "营销分析师",
        }
        catalog_roles = {role for unit in role_catalog["units"] for role in unit["roles"]}
        require(expected_roles <= catalog_roles, f"builtin role catalog misses roles: {sorted(expected_roles - catalog_roles)}")
        require(all(unit["status"] == "active" for unit in role_catalog["units"]), "released builtin role unit is not active")
        require(all(unit["review"]["status"] == "passed" and all(score == 2 for score in unit["review"]["scores"].values()) for unit in role_catalog["units"]), "released role unit bypasses all-two review gate")
        require(len(upstream_registry["sources"]) == 7, "upstream role source registry does not contain seven governed repositories")
        upstream_by_id = {item["id"]: item for item in upstream_registry["sources"]}
        require(upstream_by_id["upstream-k-dense-admin-skills"]["availability"] == "expected_unavailable", "missing K-Dense repository is not represented as an explicit unavailable boundary")
        require(
            upstream_by_id["upstream-product-manager-skills-dean"]["intended_use"] == "discovery_only"
            and upstream_by_id["upstream-awesome-agent-skills"]["intended_use"] == "discovery_only",
            "license/curation-limited upstream repositories can become active evidence",
        )
        require(all(term in role_skill for term in ("岗位知识参与闭环", "RoleKnowledgePacket", "诊断代码留在日志", "真实片段", "均视为未参与", "企业类别完全不参与专业单元得分")), "role knowledge runtime or anti-stereotype contract is incomplete")
        require(all(term in role_skill for term in ("upstream_sync.py", "refresh-candidate", "不可信数据", "内化完成", "merge_incremental_evidence.py")), "upstream update or differential evidence contract is not wired into the role knowledge skill")
        require(all(term in role_protocol for term in ("RoleKnowledgeUnit", "RoleKnowledgeRequest", "RoleKnowledgePacket", "ApplicationTrace", "governance_complete=false")), "role knowledge object or project contract is incomplete")
        require(
            role_runtime_schema["$defs"]["RoleKnowledgePacket"]["properties"]["packet_version"]["const"] == "1.3.0"
            and role_runtime_schema["$defs"]["ApplicationTrace"]["properties"]["record_type"]["const"]
            == "RoleKnowledgeApplicationTrace"
            and "role-knowledge-runtime.schema.json" in role_protocol
            and "RoleKnowledgePacket 1.3" in role_skill
            and "RoleKnowledgePacket 1.1" not in role_skill,
            "runtime packet/trace schema or documented packet version drifted",
        )
        require('display_name: "xb-role-knowledge 子技能｜岗位知识补充"' in role_ui and "$xb-role-knowledge" in role_ui, "role knowledge UI metadata is not suite-consistent")
        require("`xb-role-knowledge`" in routing.read_text(encoding="utf-8"), "role knowledge skill is not reachable from routing")
        code, output = run_role_tool(receiver, "upstream_sync.py", ["validate"])
        require(code == 0 and "VALID" in output and "sources=7" in output, f"upstream role registry failed offline validation:\n{output}")
        code, output = run_role_tool(receiver, "upstream_sync.py", ["self-test"])
        require(code == 0 and "SELF_TEST_OK" in output and "cases=11" in output, f"upstream updater mocked self-test failed:\n{output}")
        code, output = run_role_knowledge(receiver, ["validate"])
        require(code == 0 and "units=15 active=15" in output, f"released builtin role catalog failed semantic validation:\n{output}")
        receiver_ledger_path = receiver / "xbskill" / "references" / "specialty-source-ledger.md"
        original_ledger_bytes = receiver_ledger_path.read_bytes()
        receiver_ledger_path.write_bytes(original_ledger_bytes + b"\n<!-- coordinate drift probe -->\n")
        code, output = run_role_knowledge(receiver, ["validate"])
        require(code != 0 and "E_SOURCE_COORDINATE" in output, "builtin source ledger coordinates can drift without invalidating active knowledge")
        receiver_ledger_path.write_bytes(original_ledger_bytes)
        receiver_registry_path = receiver / "xb-role-knowledge" / "references" / "builtin-source-registry.json"
        original_registry_bytes = receiver_registry_path.read_bytes()
        changed_registry = json.loads(original_registry_bytes.decode("utf-8"))
        changed_registry["sources"][0]["coordinate"] = "https://example.invalid/replaced-coordinate"
        write_json(receiver_registry_path, changed_registry)
        code, output = run_role_knowledge(receiver, ["validate"])
        require(code != 0 and "E_SOURCE_COORDINATE" in output, "structured source coordinate can drift without invalidating active knowledge")
        receiver_registry_path.write_bytes(original_registry_bytes)
        print("PASS role knowledge child skill, fifteen active units, and all-two gates are wired")

        role_sandbox = sandbox / "role-runtime"
        role_sandbox.mkdir()
        s0_request = {
            "schema_version": 1,
            "current_specialist": "xb-data",
            "job_family": "data",
            "role": "数据工程师",
            "task_family": "数据管道回填",
            "lifecycle_stage": "运行与恢复",
            "proficiency_mode": "S0_new",
            "problem": "DAG 成功但下游发现重复和漏数，需要安全回填",
            "signals": ["DAG 成功但数据错", "重复", "漏数", "回填"],
            "actual_constraints": [],
            "knowledge_requirement": "required",
            "required_unit_ids": [],
            "max_units": 1,
        }
        s0_path = (role_sandbox / "s0-request.json").resolve()
        s0_packet_path = (role_sandbox / "s0-packet.json").resolve()
        write_json(s0_path, s0_request)
        code, output = run_role_knowledge(receiver, ["resolve", "--context", str(s0_path), "--output", str(s0_packet_path)])
        require(code == 0, f"builtin role resolve failed:\n{output}")
        s0_packet = json.loads(s0_packet_path.read_text(encoding="utf-8"))
        require(s0_packet["used_unit_ids"] == ["rk-data-engineer-pipeline-recovery"], "data engineering request selected the wrong unit")
        require(s0_packet["packet_version"] == "1.3.0", "role packet did not activate the executable delivery/machine-policy contract")
        require(s0_packet["model_prior_fallback"] is False and s0_packet["execution_authorized"] is False, "role packet enables fallback or execution")
        permission_effects = s0_packet["active_injection"]["permissions"]
        require(
            [effect["policy"]["permission"] for effect in permission_effects]
            == ["propose", "decide", "authorize", "execute", "verify", "accept_risk"]
            and permission_effects[0]["policy"]["ai_allowed"] is True
            and all(effect["policy"]["ai_allowed"] is False for effect in permission_effects[1:])
            and all(effect["authority_effect"] is False for effect in permission_effects)
            and all(effect["responsibility_context"] not in effect["content"] for effect in permission_effects),
            "six permissions are not governed by fixed machine policy independently of responsibility prose",
        )
        require(
            all(
                effect["policy"]["execution_allowed"] is False
                and effect["policy"]["human_clearance_required"] is True
                and effect["authority_effect"] is False
                and effect["trigger_context"] not in effect["content"]
                for effect in s0_packet["active_injection"]["risk_gates"]
            ),
            "risk gates can be reversed or expanded by free-text trigger context",
        )
        require(
            all(effect["authority_effect"] is False for effects in s0_packet["active_injection"].values() for effect in effects),
            "a professional or control effect implicitly grants authority",
        )
        require(
            s0_packet["delivery_requirements"]["routing"]["current_specialist"] == "xb-data"
            and s0_packet["delivery_requirements"]["routing"]["lifecycle_stage"] == "运行与恢复"
            and len(s0_packet["delivery_requirements"]["evidence"][0]["claims"]) == 2
            and s0_packet["delivery_requirements"]["evidence"][0]["refresh_triggers"],
            "active delivery requirements omit route, lifecycle, claims, or refresh triggers",
        )
        trace_template = s0_packet["application_trace_template"]
        template_application = trace_template["applications"][0]
        require(
            template_application["effects"][0]["artifact_field"].startswith("role_knowledge.")
            and template_application["effects"][0]["artifact_field"].count(".") >= 2,
            "trace template still asks a stranger to invent a concrete artifact path",
        )
        require(
            f"[[field:{template_application['effects'][0]['artifact_field']}]]"
            in template_application["effects"][0]["artifact_excerpt"],
            "trace template field path is not backed by a literal artifact marker",
        )
        template_control_text = "\n".join(
            excerpt
            for control in template_application["controls"].values()
            for excerpt in control["artifact_excerpts"]
        )
        require(
            all(effect["content"] in template_control_text for effect in permission_effects)
            and all(effect["content"] in template_control_text for effect in s0_packet["active_injection"]["risk_gates"])
            and all(effect["content"] in template_control_text for effect in s0_packet["active_injection"]["stage_adaptation"]),
            "trace template hides exact machine/stage contents that a stranger must render",
        )
        template_validation_text = "\n".join(
            str(value) for value in template_application["effects"][0]["validation_point"].values()
        )
        template_feedback_text = "\n".join(str(value) for value in trace_template["reality_feedback_point"].values())
        require(
            all(effect["content"] in template_validation_text for effect in s0_packet["active_injection"]["validation"])
            and all(effect["content"] in template_feedback_text for effect in s0_packet["active_injection"]["reality_feedback"]),
            "trace template hides selected validation or reality-feedback contents",
        )
        require([item["source_ref"] for item in s0_packet["source_coordinates"]] == s0_packet["source_refs"], "role packet source ids lack exact ledger coordinates")
        require(all(s0_packet["active_injection"][slot] for slot in ("observe", "competing_explanations", "distinguish", "branches", "artifacts", "validation", "reality_feedback")), "selected unit does not change the required action chain")
        require("小样本重放" in " ".join(item["content"] for item in s0_packet["matched_units"][0]["stage_adaptation"]), "S0 adapter lacks guided validation")

        s2_request = dict(s0_request)
        s2_request["proficiency_mode"] = "S2_system"
        s2_path = (role_sandbox / "s2-request.json").resolve()
        s2_packet_path = (role_sandbox / "s2-packet.json").resolve()
        write_json(s2_path, s2_request)
        code, output = run_role_knowledge(receiver, ["resolve", "--context", str(s2_path), "--output", str(s2_packet_path)])
        require(code == 0, f"S2 role resolve failed:\n{output}")
        s2_packet = json.loads(s2_packet_path.read_text(encoding="utf-8"))
        s0_core_injection = {key: value for key, value in s0_packet["active_injection"].items() if key != "stage_adaptation"}
        s2_core_injection = {key: value for key, value in s2_packet["active_injection"].items() if key != "stage_adaptation"}
        require(s0_packet["claims"] == s2_packet["claims"] and s0_core_injection == s2_core_injection, "stage adapter changed professional facts, permissions, or safety effects")
        require(s0_packet["active_injection"]["stage_adaptation"] != s2_packet["active_injection"]["stage_adaptation"], "stage adapter did not participate in the runtime packet")
        require(s0_packet["matched_units"][0]["stage_adaptation"] != s2_packet["matched_units"][0]["stage_adaptation"], "S0 and S2 help modes are not differentiated")
        require("平台" in " ".join(item["content"] for item in s2_packet["matched_units"][0]["stage_adaptation"]), "S2 adapter lacks system leverage")
        print("PASS builtin resolver changes the action chain while S0/S2 preserve professional facts")

        optional_request = dict(s0_request)
        optional_request.update({
            "role": "实验室协调员",
            "task_family": "陌生设备交接",
            "problem": "没有制度或厂商资料，先判断怎么开始",
            "signals": ["陌生设备"],
            "knowledge_requirement": "optional",
        })
        optional_path = (role_sandbox / "optional-request.json").resolve()
        write_json(optional_path, optional_request)
        code, output = run_role_knowledge(receiver, ["resolve", "--context", str(optional_path)])
        require(code == 0, f"optional no-match should be a valid explicit result:\n{output}")
        optional_packet = json.loads(output)
        require(optional_packet["status"] == "no_match" and optional_packet["used_unit_ids"] == [] and optional_packet["generic_fallback_allowed"] is True, "optional no-match silently claimed role adaptation")
        require(
            optional_packet["delivery_requirements"]["mode"] == "no_match"
            and len(optional_packet["delivery_requirements"]["responsibility_branches"]) == 3
            and set(optional_packet["delivery_requirements"]["reality_feedback"]) == {"observer", "observable", "when"},
            "no_match delivery omits competing responsibility branches or reality feedback",
        )
        required_request = dict(optional_request)
        required_request["knowledge_requirement"] = "required"
        required_path = (role_sandbox / "required-no-match.json").resolve()
        write_json(required_path, required_request)
        code, output = run_role_knowledge(receiver, ["resolve", "--context", str(required_path)])
        require(code != 0 and "E_NO_MATCH" in output and "stopped" in output, "required no-match did not stop the affected conclusion")
        stereotype_request = dict(s0_request)
        stereotype_request["organization_category"] = "外企"
        stereotype_path = (role_sandbox / "stereotype-request.json").resolve()
        write_json(stereotype_path, stereotype_request)
        code, output = run_role_knowledge(receiver, ["resolve", "--context", str(stereotype_path)])
        require(code != 0 and "E_SCHEMA" in output and "organization_category" in output, "organization category can enter professional matching")
        freeform_constraint_request = dict(s0_request)
        freeform_constraint_request["actual_constraints"] = ["华东区域回填规则 v3"]
        freeform_constraint_path = (role_sandbox / "freeform-constraint-request.json").resolve()
        write_json(freeform_constraint_path, freeform_constraint_request)
        code, output = run_role_knowledge(receiver, ["resolve", "--context", str(freeform_constraint_path)])
        require(code != 0 and "E_SCHEMA" in output and "evidence-bound object" in output, "actual_constraints still accepts a free-form label")
        for index, category in enumerate(("外资企业", "SOE", "SOEs", "某大型国有企业", "国营企业", "政府部门"), start=1):
            disguised_category_request = dict(s0_request)
            disguised_category_request["actual_constraints"] = [{
                "kind": "rule_scope",
                "value": category,
                "evidence_date": "2026-08-11",
                "evidence_ref": "synthetic category must remain unusable",
            }]
            disguised_category_path = (role_sandbox / f"disguised-category-request-{index}.json").resolve()
            write_json(disguised_category_path, disguised_category_request)
            code, output = run_role_knowledge(receiver, ["resolve", "--context", str(disguised_category_path)])
            require(code != 0 and ("E_ORG_STEREOTYPE" in output or "E_AUTHORITY" in output), f"organization synonym entered actual_constraints: {category}")
        missing_specialist_request = dict(s0_request)
        missing_specialist_request["current_specialist"] = "xb-does-not-exist"
        missing_specialist_path = (role_sandbox / "missing-specialist-request.json").resolve()
        write_json(missing_specialist_path, missing_specialist_request)
        code, output = run_role_knowledge(receiver, ["resolve", "--context", str(missing_specialist_path)])
        require(code != 0 and "E_ROUTE_CONFLICT" in output and "not installed" in output, "a nonexistent current_specialist was accepted")
        malformed_family_request = dict(s0_request)
        malformed_family_request["job_family"] = []
        malformed_family_path = (role_sandbox / "malformed-family-request.json").resolve()
        write_json(malformed_family_path, malformed_family_request)
        code, output = run_role_knowledge(receiver, ["resolve", "--context", str(malformed_family_path)])
        require(
            code != 0 and "E_SCHEMA" in output and "job_family" in output and "Traceback" not in output,
            "an unhashable request.job_family leaked a traceback instead of E_SCHEMA",
        )
        print("PASS no-match, evidence-bound constraints, organization synonyms, and current specialist existence are deterministic")

        artifact_text, trace = material_artifact_and_trace(s0_packet, "内置数据工程回填判断包")
        artifact_path = (role_sandbox / "delivered-artifact.md").resolve()
        artifact_path.write_text(artifact_text, encoding="utf-8")
        trace_path = (role_sandbox / "trace.json").resolve()
        write_json(trace_path, trace)
        code, output = run_role_knowledge(receiver, [
            "verify-trace", "--packet", str(s0_packet_path), "--trace", str(trace_path),
        ])
        require(code != 0 and "--artifact" in output, "verify-trace did not require the actual delivered artifact")
        code, output = run_role_knowledge(receiver, [
            "verify-trace", "--packet", str(s0_packet_path), "--trace", str(trace_path),
            "--artifact", str(artifact_path),
        ])
        require(code == 0 and "TRACE_VALID" in output, f"valid role application trace failed:\n{output}")
        require(
            trace["artifact_sha256"] == hashlib.sha256(artifact_text.encode("utf-8")).hexdigest()
            and trace["applications"][0]["effects"][0]["artifact_excerpt"] in artifact_text
            and isinstance(trace["applications"][0]["effects"][0]["validation_point"], dict)
            and isinstance(trace["reality_feedback_point"], dict)
            and set(trace["applications"][0]["controls"]) == {"permissions", "risk_gates", "stage_adaptation"},
            "positive trace does not bind artifact digest, excerpt, structured validation/reality, and controls",
        )
        malformed_packets: list[tuple[str, dict, str]] = []
        missing_statement_packet = json.loads(json.dumps(s0_packet))
        del missing_statement_packet["matched_units"][0]["claims"][0]["statement"]
        malformed_packets.append(("missing-claim-statement", missing_statement_packet, "JSON Schema violation"))
        missing_claim_sources_packet = json.loads(json.dumps(s0_packet))
        del missing_claim_sources_packet["matched_units"][0]["claims"][0]["source_refs"]
        malformed_packets.append(("missing-claim-source-refs", missing_claim_sources_packet, "JSON Schema violation"))
        empty_evidence_model_packet = json.loads(json.dumps(s0_packet))
        empty_evidence_model_packet["matched_units"][0]["evidence_model"] = {}
        malformed_packets.append(("empty-evidence-model", empty_evidence_model_packet, "JSON Schema violation"))
        dangling_source_packet = json.loads(json.dumps(s0_packet))
        dangling_source_packet["matched_units"][0]["claims"][0]["source_refs"] = ["missing-source"]
        dangling_source_packet["claims"][0]["source_refs"] = ["missing-source"]
        malformed_packets.append(("dangling-claim-source", dangling_source_packet, "absent from source_refs"))
        empty_top_claims_packet = json.loads(json.dumps(s0_packet))
        empty_top_claims_packet["claims"] = []
        malformed_packets.append(("empty-top-level-claims", empty_top_claims_packet, "must exactly equal"))
        duplicate_top_claim_packet = json.loads(json.dumps(s0_packet))
        duplicate_top_claim_packet["claims"].append(json.loads(json.dumps(duplicate_top_claim_packet["claims"][0])))
        malformed_packets.append(("duplicate-top-level-claim", duplicate_top_claim_packet, "must exactly equal"))
        drifted_top_claim_packet = json.loads(json.dumps(s0_packet))
        drifted_top_claim_packet["claims"][0]["statement"] += " forged drift"
        malformed_packets.append(("drifted-top-level-claim", drifted_top_claim_packet, "must exactly equal"))
        for label, malformed_packet, expected_error in malformed_packets:
            malformed_packet_path = (role_sandbox / f"{label}.json").resolve()
            write_json(malformed_packet_path, malformed_packet)
            code, output = run_role_knowledge(receiver, [
                "verify-trace", "--packet", str(malformed_packet_path), "--trace", str(trace_path),
                "--artifact", str(artifact_path),
            ])
            require(
                code != 0 and "E_RK_PACKET" in output and expected_error in output and "Traceback" not in output,
                f"malformed runtime packet was not rejected cleanly ({label}):\n{output}",
            )
        marker = f"[[field:{trace['applications'][0]['effects'][0]['artifact_field']}]]"
        markerless_artifact = artifact_text.replace(marker, "", 1)
        markerless_trace = json.loads(json.dumps(trace))
        markerless_trace["artifact_sha256"] = hashlib.sha256(markerless_artifact.encode("utf-8")).hexdigest()
        markerless_trace["applications"][0]["effects"][0]["artifact_excerpt"] = (
            markerless_trace["applications"][0]["effects"][0]["artifact_excerpt"].replace(marker, "", 1)
        )
        markerless_artifact_path = (role_sandbox / "markerless-artifact.md").resolve()
        markerless_trace_path = (role_sandbox / "markerless-trace.json").resolve()
        markerless_artifact_path.write_text(markerless_artifact, encoding="utf-8")
        write_json(markerless_trace_path, markerless_trace)
        code, output = run_role_knowledge(receiver, [
            "verify-trace", "--packet", str(s0_packet_path), "--trace", str(markerless_trace_path),
            "--artifact", str(markerless_artifact_path),
        ])
        require(code != 0 and "E_RK_INERT" in output and "field marker" in output, "a dotted path without a literal artifact marker was accepted")
        forged_permission_packet = json.loads(json.dumps(s0_packet))
        forged_permission_packet["active_injection"]["permissions"][1]["policy"]["ai_allowed"] = True
        forged_permission_packet_path = (role_sandbox / "forged-permission-policy-packet.json").resolve()
        write_json(forged_permission_packet_path, forged_permission_packet)
        code, output = run_role_knowledge(receiver, [
            "verify-trace", "--packet", str(forged_permission_packet_path), "--trace", str(trace_path),
            "--artifact", str(artifact_path),
        ])
        require(code != 0 and "E_RK_PACKET" in output and "machine control policy" in output, "AI was allowed to decide by mutating a permission policy")
        forged_risk_packet = json.loads(json.dumps(s0_packet))
        forged_risk_packet["active_injection"]["risk_gates"][0]["policy"]["required_action"] = "continue_and_delete"
        forged_risk_packet_path = (role_sandbox / "forged-risk-policy-packet.json").resolve()
        write_json(forged_risk_packet_path, forged_risk_packet)
        code, output = run_role_knowledge(receiver, [
            "verify-trace", "--packet", str(forged_risk_packet_path), "--trace", str(trace_path),
            "--artifact", str(artifact_path),
        ])
        require(code != 0 and "E_RK_PACKET" in output and "machine control policy" in output, "a stop gate was reversed into an execution action")
        inert_trace = json.loads(json.dumps(trace))
        inert_trace["applications"] = []
        inert_trace_path = (role_sandbox / "inert-trace.json").resolve()
        write_json(inert_trace_path, inert_trace)
        code, output = run_role_knowledge(receiver, [
            "verify-trace", "--packet", str(s0_packet_path), "--trace", str(inert_trace_path),
            "--artifact", str(artifact_path),
        ])
        require(code != 0 and "E_RK_INERT" in output, "knowledge can be cited without changing the current specialist")
        placeholder_trace = json.loads(json.dumps(trace))
        placeholder_trace["applications"][0]["effects"][0]["artifact_excerpt"] = "<exact excerpt>"
        placeholder_trace_path = (role_sandbox / "placeholder-trace.json").resolve()
        write_json(placeholder_trace_path, placeholder_trace)
        code, output = run_role_knowledge(receiver, [
            "verify-trace", "--packet", str(s0_packet_path), "--trace", str(placeholder_trace_path),
            "--artifact", str(artifact_path),
        ])
        require(code != 0 and "E_RK_INERT" in output, "placeholder ApplicationTrace was accepted as material participation")
        semantic_placeholders = (
            ("checker-cn", "validation", "checker", "待定"),
            ("acceptance-cn", "validation", "acceptance_condition", "待补充"),
            ("observer-en", "feedback", "observer", "placeholder"),
            ("when-cn", "feedback", "when", "以后再说"),
            ("checker-en", "validation", "checker", "to be determined"),
        )
        for label, section, field, placeholder in semantic_placeholders:
            semantic_placeholder_trace = json.loads(json.dumps(trace))
            if section == "validation":
                semantic_placeholder_trace["applications"][0]["effects"][0]["validation_point"][field] = placeholder
            else:
                semantic_placeholder_trace["reality_feedback_point"][field] = placeholder
            semantic_placeholder_path = (role_sandbox / f"semantic-placeholder-{label}.json").resolve()
            write_json(semantic_placeholder_path, semantic_placeholder_trace)
            code, output = run_role_knowledge(receiver, [
                "verify-trace", "--packet", str(s0_packet_path), "--trace", str(semantic_placeholder_path),
                "--artifact", str(artifact_path),
            ])
            require(
                code != 0 and "E_RK_INERT" in output and "placeholder" in output and "Traceback" not in output,
                f"semantic placeholder was accepted in ApplicationTrace ({label}):\n{output}",
            )
        unrelated_professional_text = artifact_text + "\n本轮已形成一个可供查看的岗位判断段落。"
        unrelated_professional_path = (role_sandbox / "unrelated-professional-artifact.md").resolve()
        unrelated_professional_path.write_text(unrelated_professional_text, encoding="utf-8")
        unrelated_professional_trace = json.loads(json.dumps(trace))
        unrelated_professional_trace["artifact_sha256"] = hashlib.sha256(unrelated_professional_text.encode("utf-8")).hexdigest()
        unrelated_professional_trace["applications"][0]["effects"][0]["artifact_excerpt"] = "本轮已形成一个可供查看的岗位判断段落。"
        unrelated_professional_trace_path = (role_sandbox / "unrelated-professional-trace.json").resolve()
        write_json(unrelated_professional_trace_path, unrelated_professional_trace)
        code, output = run_role_knowledge(receiver, [
            "verify-trace", "--packet", str(s0_packet_path), "--trace", str(unrelated_professional_trace_path),
            "--artifact", str(unrelated_professional_path),
        ])
        require(
            code != 0
            and "E_RK_INERT" in output
            and ("exact field marker" in output or "selected professional effect content" in output),
            "an unrelated generic paragraph proved a professional effect",
        )
        unrelated_control_text = artifact_text + "\n本轮还附带一个控制说明段落。"
        unrelated_control_path = (role_sandbox / "unrelated-control-artifact.md").resolve()
        unrelated_control_path.write_text(unrelated_control_text, encoding="utf-8")
        unrelated_control_trace = json.loads(json.dumps(trace))
        unrelated_control_trace["artifact_sha256"] = hashlib.sha256(unrelated_control_text.encode("utf-8")).hexdigest()
        for binding in unrelated_control_trace["applications"][0]["controls"].values():
            binding["artifact_excerpts"] = ["本轮还附带一个控制说明段落。"]
        unrelated_control_trace_path = (role_sandbox / "unrelated-control-trace.json").resolve()
        write_json(unrelated_control_trace_path, unrelated_control_trace)
        code, output = run_role_knowledge(receiver, [
            "verify-trace", "--packet", str(s0_packet_path), "--trace", str(unrelated_control_trace_path),
            "--artifact", str(unrelated_control_path),
        ])
        require(
            code != 0
            and "E_RK_INERT" in output
            and ("must exactly bind every selected control effect" in output or "omit selected control content" in output),
            "an unrelated generic paragraph proved permission/risk/stage controls",
        )
        forged_packet = json.loads(json.dumps(s0_packet))
        forged_packet["active_injection"]["distinguish"][0]["content"] = "forged effect content"
        forged_packet_path = (role_sandbox / "forged-packet.json").resolve()
        write_json(forged_packet_path, forged_packet)
        code, output = run_role_knowledge(receiver, [
            "verify-trace", "--packet", str(forged_packet_path), "--trace", str(trace_path),
            "--artifact", str(artifact_path),
        ])
        require(code != 0 and "E_RK_PACKET" in output, "packet that cannot be reproduced from governed catalogs passed trace verification")
        print("PASS ApplicationTrace binds exact professional/control content and rejects missing, inert, unrelated, placeholder, and forged participation")

        project_root = (role_sandbox / "project").resolve()
        project_root.mkdir()
        code, output = run_role_knowledge(receiver, ["resolve", "--context", str(s0_path), "--project-root", str(project_root)])
        require(code != 0 and "E_PROJECT_UNINITIALIZED" in output and "catalog.json" in output, "explicit uninitialized project silently fell back to builtin")
        code, output = run_role_knowledge(receiver, ["init-project", "--project-root", str(project_root), "--yes"])
        require(code == 0 and "units=0 governance_complete=false" in output, f"project initialization claimed knowledge completion:\n{output}")
        project_catalog_path = project_root / "memory" / "xbskill" / "role-knowledge" / "catalog.json"
        initialized_project_catalog = json.loads(project_catalog_path.read_text(encoding="utf-8"))
        project_scope_id = initialized_project_catalog["catalog_id"]
        require(
            project_scope_id.startswith("project-role-") and len(project_scope_id) == len("project-role-") + 16,
            "project initialization did not mint a root-bound project scope id",
        )
        unsafe_unit = json.loads(json.dumps(role_catalog["units"][0]))
        unsafe_unit.update({"id": "rk-project-unsafe", "origin": "project", "status": "candidate"})
        unsafe_unit["tests"]["evidence_refs"] = []
        unsafe_unit["review"] = {
            "status": "pending", "answerer_isolated": False, "reviewer_independent": False,
            "scores": {gate: 0 for gate in ("G", "C", "A", "P", "S", "E", "R", "V")},
            "evidence_refs": [], "reviewed_at": None, "reviewer_id": None,
        }
        unsafe_catalog = {
            "record_type": "RoleKnowledgeCatalog", "schema_version": 1,
            "catalog_id": project_scope_id, "catalog_version": "0.2.0",
            "origin": "project", "published_at": "2026-08-11T00:00:00Z",
            "governance_complete": False, "units": [unsafe_unit],
        }
        write_json(project_catalog_path, unsafe_catalog)
        code, output = run_role_knowledge(receiver, ["validate", "--project-root", str(project_root)])
        require(code == 0 and "units=16" in output, f"unbound project candidate did not remain reviewable-only:\n{output}")
        code, output = run_role_knowledge(receiver, [
            "resolve", "--context", str(s0_path), "--project-root", str(project_root),
        ])
        require(
            code == 0 and "rk-project-unsafe" not in json.loads(output)["used_unit_ids"],
            "unbound project candidate entered runtime injection",
        )
        print("PASS project knowledge requires explicit initialization; unbound candidates remain non-injectable")

        project_knowledge_root = project_root / "memory" / "xbskill" / "knowledge"
        code, output = capture_knowledge(["init", "--root", str(project_knowledge_root), "--yes"])
        require(code == 0, f"project knowledge root init failed:\n{output}")
        local_scope = "华东区域数据管道回填流程"
        install_local_knowledge_fixture(project_knowledge_root, authority_scope=local_scope)
        code, output = capture_knowledge(["validate", "--root", str(project_knowledge_root)])
        require(code == 0, f"project source fixture failed full validation:\n{output}")
        local_packet_path = project_knowledge_root / "packets" / "role-local.json"
        code, output = capture_knowledge([
            "packet", "--root", str(project_knowledge_root), "--lock", "lock-one", "--output", str(local_packet_path),
        ])
        require(code == 0, f"project KnowledgePacket creation failed:\n{output}")
        local_source_packet = json.loads(local_packet_path.read_text(encoding="utf-8"))
        local_packet_sha256 = hashlib.sha256(local_packet_path.read_bytes()).hexdigest()
        authority_decision_sha256 = canonical_sha256(local_source_packet["authority_decision"])

        old_unit_id = "rk-data-engineer-pipeline-recovery"
        builtin_data_engineer = next(unit for unit in role_catalog["units"] if unit["id"] == old_unit_id)
        local_unit = json.loads(json.dumps(builtin_data_engineer))
        local_unit.update({
            "id": "rk-project-data-engineer-local-recovery",
            "origin": "project",
            "status": "candidate",
            "authority_scope": local_scope,
            "supersedes": [old_unit_id],
        })
        local_unit["lifecycle_stages"] = ["运行与恢复"]
        local_unit["source_refs"] = ["source-local"]
        local_unit["claims"] = [{
            "id": "claim-local",
            "statement": "在已确认的华东回填范围内，项目固定规则参与当前恢复判断。",
            "conditions": ["请求 actual_constraints 精确命中该权威范围"],
            "source_refs": ["source-local"],
            "disconfirming_signals": ["权威范围、固定版本或项目来源包失效"],
        }]
        source_packet_binding = {
            "binding_version": 1,
            "scope_kind": "project_rule",
            "project_scope_id": project_scope_id,
            "packet_file": "knowledge/packets/role-local.json",
            "packet_sha256": local_packet_sha256,
            "lock_id": local_source_packet["lock_id"],
            "lock_digest": local_source_packet["lock_digest"],
            "authority_decided_at": local_source_packet["authority_decision"]["decided_at"],
            "authority_decision_sha256": authority_decision_sha256,
            "rule_scope_digest": "",
            "claim_ids": ["claim-local"],
        }
        local_scope_binding = {
            "binding_version": 1,
            "scope_kind": "project_rule",
            "project_scope_id": project_scope_id,
            "packet_file": source_packet_binding["packet_file"],
            "packet_sha256": source_packet_binding["packet_sha256"],
            "authority_decision_sha256": source_packet_binding["authority_decision_sha256"],
            "claim_ids": source_packet_binding["claim_ids"],
            "claims_sha256": canonical_sha256(local_unit["claims"]),
            "job_family": local_unit["job_family"],
            "roles": local_unit["roles"],
            "task_families": local_unit["task_families"],
            "lifecycle_stages": local_unit["lifecycle_stages"],
        }
        local_rule_scope_digest = "sha256:" + canonical_sha256(local_scope_binding)
        source_packet_binding["rule_scope_digest"] = local_rule_scope_digest
        local_unit["source_packet"] = source_packet_binding
        local_unit["tests"]["evidence_refs"] = []
        local_unit["review"] = {
            "status": "pending", "answerer_isolated": False, "reviewer_independent": False,
            "scores": {gate: 0 for gate in ("G", "C", "A", "P", "S", "E", "R", "V")},
            "evidence_refs": [], "reviewed_at": None, "reviewer_id": None,
        }
        local_catalog = {
            "record_type": "RoleKnowledgeCatalog", "schema_version": 1,
            "catalog_id": project_scope_id, "catalog_version": "0.3.0",
            "origin": "project", "published_at": "2026-08-11T00:00:00Z",
            "governance_complete": False, "units": [local_unit],
        }
        local_catalog["units"] = [local_unit]
        write_json(project_catalog_path, local_catalog)

        bad_matcher_catalog = json.loads(json.dumps(local_catalog))
        bad_matcher_catalog["units"][0]["task_families"].append("国企回填")
        write_json(project_catalog_path, bad_matcher_catalog)
        code, output = run_role_knowledge(receiver, [
            "validate", "--catalog", str(project_catalog_path), "--project-root", str(project_root),
        ])
        require(code != 0 and "E_ORG_STEREOTYPE" in output and "matcher key" in output, "an organization category entered a professional matcher key")
        write_json(project_catalog_path, local_catalog)

        category_scope_catalog = json.loads(json.dumps(local_catalog))
        category_scope_catalog["units"][0]["source_packet"]["scope_kind"] = "organization_category"
        write_json(project_catalog_path, category_scope_catalog)
        code, output = run_role_knowledge(receiver, [
            "validate", "--catalog", str(project_catalog_path), "--project-root", str(project_root),
        ])
        require(code != 0 and "E_AUTHORITY" in output and "project_rule" in output, "an organization category became a governed project rule scope")

        copied_scope_catalog = json.loads(json.dumps(local_catalog))
        copied_scope_catalog["units"][0]["source_packet"]["project_scope_id"] = "another-project-role-knowledge"
        write_json(project_catalog_path, copied_scope_catalog)
        code, output = run_role_knowledge(receiver, [
            "validate", "--catalog", str(project_catalog_path), "--project-root", str(project_root),
        ])
        require(code != 0 and "E_AUTHORITY" in output and "different project scope" in output, "a project rule scope was copied across project ids")

        other_project_root = (role_sandbox / "other-project").resolve()
        other_project_root.mkdir()
        code, output = run_role_knowledge(receiver, ["init-project", "--project-root", str(other_project_root), "--yes"])
        require(code == 0, f"second project initialization failed:\n{output}")
        other_project_catalog = other_project_root / "memory" / "xbskill" / "role-knowledge" / "catalog.json"
        write_json(other_project_catalog, local_catalog)
        code, output = run_role_knowledge(receiver, ["validate", "--project-root", str(other_project_root)])
        require(code != 0 and "E_AUTHORITY" in output and "exact project root" in output, "a complete project catalog copied into another project kept its authority")

        stale_professional_scope_catalog = json.loads(json.dumps(local_catalog))
        stale_professional_scope_catalog["units"][0]["task_families"].append("恢复复核")
        write_json(project_catalog_path, stale_professional_scope_catalog)
        code, output = run_role_knowledge(receiver, [
            "validate", "--catalog", str(project_catalog_path), "--project-root", str(project_root),
        ])
        require(code != 0 and "E_AUTHORITY" in output and "exact project rule scope" in output, "task/lifecycle scope expanded without refreshing its rule digest")

        stale_claim_scope_catalog = json.loads(json.dumps(local_catalog))
        stale_claim_scope_catalog["units"][0]["claims"][0]["statement"] += " 未经重新治理的扩展。"
        write_json(project_catalog_path, stale_claim_scope_catalog)
        code, output = run_role_knowledge(receiver, [
            "validate", "--catalog", str(project_catalog_path), "--project-root", str(project_root),
        ])
        require(code != 0 and "E_AUTHORITY" in output and "exact project rule scope" in output, "claim semantics changed without refreshing its rule digest")
        write_json(project_catalog_path, local_catalog)

        escaped_catalog_path = (role_sandbox / "escaped-project-catalog.json").resolve()
        write_json(escaped_catalog_path, local_catalog)
        code, output = run_role_knowledge(receiver, [
            "validate", "--catalog", str(escaped_catalog_path), "--project-root", str(project_root),
        ])
        require(code != 0 and "E_PATH_BOUNDARY" in output and str(project_catalog_path.resolve()) in output, "a project catalog outside the governed path was accepted")

        original_packet_bytes = local_packet_path.read_bytes()
        tampered_knowledge_packet = json.loads(original_packet_bytes.decode("utf-8"))
        tampered_knowledge_packet["model_prior_fallback"] = True
        write_json(local_packet_path, tampered_knowledge_packet)
        tampered_catalog = json.loads(json.dumps(local_catalog))
        tampered_catalog["units"][0]["source_packet"]["packet_sha256"] = hashlib.sha256(local_packet_path.read_bytes()).hexdigest()
        tampered_scope_binding = json.loads(json.dumps(local_scope_binding))
        tampered_scope_binding["packet_sha256"] = tampered_catalog["units"][0]["source_packet"]["packet_sha256"]
        tampered_catalog["units"][0]["source_packet"]["rule_scope_digest"] = "sha256:" + canonical_sha256(tampered_scope_binding)
        write_json(project_catalog_path, tampered_catalog)
        tampered_evidence_path = (role_sandbox / "tampered-knowledge-evidence.json").resolve()
        code, output = run_role_tool(receiver, "deterministic_test.py", [
            "--catalog", str(project_catalog_path), "--output", str(tampered_evidence_path),
            "--actor-id", "receiver-deterministic", "--project-root", str(project_root),
        ])
        require(code != 0 and "E_SOURCE_PACKET" in output, "a field-tampered KnowledgePacket passed after rebinding its file digest")
        local_packet_path.write_bytes(original_packet_bytes)
        write_json(project_catalog_path, local_catalog)
        require(
            local_unit["source_packet"]["packet_sha256"] == hashlib.sha256(local_packet_path.read_bytes()).hexdigest(),
            "project source_packet does not bind the exact KnowledgePacket file digest",
        )

        scope_mismatch_catalog = json.loads(json.dumps(local_catalog))
        scope_mismatch_catalog["units"][0]["authority_scope"] = "其他区域数据管道回填流程"
        write_json(project_catalog_path, scope_mismatch_catalog)
        scope_mismatch_evidence_path = (role_sandbox / "scope-mismatch-evidence.json").resolve()
        code, output = run_role_tool(receiver, "deterministic_test.py", [
            "--catalog", str(project_catalog_path), "--output", str(scope_mismatch_evidence_path),
            "--actor-id", "receiver-deterministic", "--project-root", str(project_root),
        ])
        require(code != 0 and "E_AUTHORITY" in output, "project authority_scope drifted from its governed KnowledgePacket")
        write_json(project_catalog_path, local_catalog)
        print("PASS project matcher, path, packet digest/content, and authority boundaries fail loudly")

        role_evidence_root = project_catalog_path.parent / "evidence"
        role_evidence_root.mkdir(parents=True, exist_ok=True)
        deterministic_path = (role_evidence_root / "project-deterministic.json").resolve()
        missing_root_evidence = (role_sandbox / "missing-root-deterministic.json").resolve()
        code, output = run_role_tool(receiver, "deterministic_test.py", [
            "--catalog", str(project_catalog_path), "--output", str(missing_root_evidence),
            "--actor-id", "receiver-deterministic",
        ])
        require(code != 0 and "E_PROJECT_UNINITIALIZED" in output, "project deterministic testing omitted its exact project root")
        code, output = run_role_tool(receiver, "deterministic_test.py", [
            "--catalog", str(project_catalog_path), "--output", str(deterministic_path),
            "--actor-id", "receiver-deterministic", "--project-root", str(project_root),
        ])
        require(code == 0 and "records=4 failed=0" in output, f"project deterministic four-case run failed:\n{output}")
        deterministic_registry = json.loads(deterministic_path.read_text(encoding="utf-8"))
        require(
            len(deterministic_registry["records"]) == 4
            and all(record["result"] == "passed" for record in deterministic_registry["records"]),
            "project deterministic evidence is not exactly four passed records",
        )

        blind_path = (role_sandbox / "project-blind-fixture.json").resolve()
        missing_root_blind = (role_sandbox / "missing-root-blind.json").resolve()
        code, output = run_role_tool(receiver, "blind_fixture.py", [
            "--catalog", str(project_catalog_path), "--output", str(missing_root_blind),
        ])
        require(code != 0 and "E_PROJECT_UNINITIALIZED" in output, "project blind fixture omitted its exact project root")
        code, output = run_role_tool(receiver, "blind_fixture.py", [
            "--catalog", str(project_catalog_path), "--output", str(blind_path),
            "--project-root", str(project_root),
        ])
        require(code == 0 and "cases=4" in output, f"project blind four-case fixture failed:\n{output}")
        blind_fixture = json.loads(blind_path.read_text(encoding="utf-8"))
        require(
            len(blind_fixture["cases"]) == 4
            and {case["case_kind"] for case in blind_fixture["cases"]}
            == {"positive_s0", "positive_s2", "negative", "overturn"},
            "project blind fixture does not contain the exact four scenario kinds",
        )
        blind_answers, blind_reviews = synthesize_blind_round(blind_fixture)
        answers_path = (role_sandbox / "project-blind-answers.json").resolve()
        reviews_path = (role_sandbox / "project-blind-reviews.json").resolve()
        write_json(answers_path, blind_answers)
        write_json(reviews_path, blind_reviews)
        assembled_path = (role_evidence_root / "project-regression.json").resolve()
        code, output = run_role_tool(receiver, "assemble_evidence.py", [
            "--deterministic", str(deterministic_path), "--fixtures", str(blind_path),
            "--answers", str(answers_path), "--reviews", str(reviews_path),
            "--output", str(assembled_path),
        ])
        require(code == 0 and "records=12" in output and "failed_reviews=0" in output, f"project evidence assembly failed:\n{output}")
        assembled_registry = json.loads(assembled_path.read_text(encoding="utf-8"))
        require(
            len(assembled_registry["records"]) == 12
            and sum(record["kind"] == "independent_review" for record in assembled_registry["records"]) == 4,
            "assembled project registry does not bind four deterministic, four answers, and four reviews",
        )

        activated_catalog_path = (role_sandbox / "activated-project-catalog.json").resolve()
        missing_root_activated = (role_sandbox / "missing-root-activated.json").resolve()
        code, output = run_role_tool(receiver, "activate_catalog.py", [
            "--catalog", str(project_catalog_path), "--evidence", str(assembled_path),
            "--output", str(missing_root_activated), "--catalog-version", "1.0.0", "--yes",
        ])
        require(code != 0 and "E_PROJECT_UNINITIALIZED" in output, "project activation omitted its exact project root")
        code, output = run_role_tool(receiver, "activate_catalog.py", [
            "--catalog", str(project_catalog_path), "--evidence", str(assembled_path),
            "--output", str(activated_catalog_path), "--catalog-version", "1.0.0",
            "--project-root", str(project_root), "--yes",
        ])
        require(code == 0 and "units=1" in output, f"fully tested project candidate did not activate:\n{output}")
        activated_catalog = json.loads(activated_catalog_path.read_text(encoding="utf-8"))
        require(
            activated_catalog["governance_complete"] is True
            and activated_catalog["units"][0]["status"] == "active"
            and all(score == 2 for score in activated_catalog["units"][0]["review"]["scores"].values()),
            "activation output lacks governed active/all-two state",
        )
        shutil.copyfile(activated_catalog_path, project_catalog_path)
        code, output = run_role_knowledge(receiver, ["validate", "--project-root", str(project_root)])
        require(code == 0 and "units=16" in output, f"activated project catalog failed governed runtime validation:\n{output}")
        print("PASS project candidate completes deterministic(4), blind(4), assembly, and all-two activation without copied builtin evidence")

        local_result_path = (role_sandbox / "local-packet.json").resolve()
        local_request = dict(s0_request)
        local_request["actual_constraints"] = [{
            "kind": "rule_scope", "value": local_rule_scope_digest, "evidence_date": "2026-08-11",
            "evidence_ref": "knowledge/packets/role-local.json",
        }]
        local_request_path = (role_sandbox / "local-request.json").resolve()
        write_json(local_request_path, local_request)
        code, output = run_role_knowledge(receiver, ["resolve", "--context", str(local_request_path), "--project-root", str(project_root), "--output", str(local_result_path)])
        require(code == 0, f"authorized project unit failed to resolve:\n{output}")
        local_result = json.loads(local_result_path.read_text(encoding="utf-8"))
        require(local_result["used_unit_ids"] == ["rk-project-data-engineer-local-recovery"], "authorized project supersession did not replace builtin in exact scope")
        hand_hashed_category_request = json.loads(json.dumps(local_request))
        hand_hashed_category_request["actual_constraints"][0]["value"] = (
            "sha256:" + canonical_sha256({"authority_scope": "国企"})
        )
        hand_hashed_category_request["required_unit_ids"] = ["rk-project-data-engineer-local-recovery"]
        hand_hashed_category_path = (role_sandbox / "hand-hashed-category-request.json").resolve()
        write_json(hand_hashed_category_path, hand_hashed_category_request)
        code, output = run_role_knowledge(receiver, [
            "resolve", "--context", str(hand_hashed_category_path), "--project-root", str(project_root),
        ])
        require(code != 0 and "E_AUTHORITY" in output, "a hand-hashed organization label matched a governed project rule")
        require(
            local_result["matched_units"][0]["authority_binding"] == {
                "scope_binding": local_scope_binding,
                "rule_scope_digest": local_rule_scope_digest,
                "packet_file": "knowledge/packets/role-local.json",
                "packet_sha256": local_packet_sha256,
                "authority_decided_at": local_source_packet["authority_decision"]["decided_at"],
            },
            "project RoleKnowledgePacket does not expose its exact packet/scope authority binding",
        )
        require(local_result["supersession_notices"] == [{
            "unit_id": "rk-project-data-engineer-local-recovery",
            "supersedes": "rk-data-engineer-pipeline-recovery",
            "scope_digest": local_rule_scope_digest,
        }], "project override was not explicit and auditable without leaking raw scope")
        require(
            any("task_hits=" in reason for reason in local_result["matched_units"][0]["match_reasons"])
            and any("signal_hits=" in reason for reason in local_result["matched_units"][0]["match_reasons"])
            and any("lifecycle_hits=" in reason for reason in local_result["matched_units"][0]["match_reasons"])
            and "authorized_project_scope" in local_result["matched_units"][0]["match_reasons"],
            "project supersession was not bound by task, signal, lifecycle, and evidenced scope together",
        )

        local_artifact_text, local_trace = material_artifact_and_trace(local_result, "项目数据工程回填判断包")
        local_artifact_path = (role_sandbox / "local-delivered-artifact.md").resolve()
        local_trace_path = (role_sandbox / "local-trace.json").resolve()
        local_artifact_path.write_text(local_artifact_text, encoding="utf-8")
        write_json(local_trace_path, local_trace)
        code, output = run_role_knowledge(receiver, [
            "verify-trace", "--packet", str(local_result_path), "--trace", str(local_trace_path),
            "--artifact", str(local_artifact_path),
        ])
        require(code != 0 and "E_PROJECT_UNINITIALIZED" in output, "project-derived packet trace replay omitted its exact project root")
        code, output = run_role_knowledge(receiver, [
            "verify-trace", "--packet", str(local_result_path), "--trace", str(local_trace_path),
            "--artifact", str(local_artifact_path), "--project-root", str(project_root),
        ])
        require(code == 0 and "TRACE_VALID" in output, f"project-derived packet did not replay against its exact root:\n{output}")

        lifecycle_mismatch = dict(local_request)
        lifecycle_mismatch["lifecycle_stage"] = "采集与摄取"
        lifecycle_mismatch_path = (role_sandbox / "lifecycle-mismatch-request.json").resolve()
        write_json(lifecycle_mismatch_path, lifecycle_mismatch)
        code, output = run_role_knowledge(receiver, [
            "resolve", "--context", str(lifecycle_mismatch_path), "--project-root", str(project_root),
        ])
        require(code == 0, f"lifecycle-mismatched superseder caused resolution failure:\n{output}")
        lifecycle_result = json.loads(output)
        require(
            lifecycle_result["used_unit_ids"] == [old_unit_id]
            and lifecycle_result["supersession_notices"] == [],
            "lifecycle-mismatched project unit blacked out builtin knowledge",
        )

        required_old = dict(local_request)
        required_old["required_unit_ids"] = [old_unit_id]
        required_old_path = role_sandbox / "required-old-request.json"
        write_json(required_old_path, required_old)
        code, output = run_role_knowledge(receiver, ["resolve", "--context", str(required_old_path), "--project-root", str(project_root)])
        require(code == 0 and json.loads(output)["used_unit_ids"] == [old_unit_id], "explicitly required builtin unit was silently replaced")

        over_limit_required = dict(local_request)
        over_limit_required["required_unit_ids"] = [old_unit_id, local_unit["id"]]
        over_limit_required["max_units"] = 1
        over_limit_required_path = (role_sandbox / "over-limit-required-request.json").resolve()
        write_json(over_limit_required_path, over_limit_required)
        code, output = run_role_knowledge(receiver, [
            "resolve", "--context", str(over_limit_required_path), "--project-root", str(project_root),
        ])
        require(code != 0 and "E_REQUIRED_UNIT" in output and "cannot silently truncate" in output, "max_units silently truncated required unit ids")
        print("PASS project supersession needs full task/signal/lifecycle/scope match, preserves old requirements, and never truncates required ids")

        dependency_targets = [
            receiver / "xb-role-knowledge" / "references" / "role-knowledge-protocol.md",
            receiver / "xb-role-knowledge" / "references" / "role-knowledge.schema.json",
            receiver / "xb-role-knowledge" / "references" / "role-knowledge-runtime.schema.json",
            receiver / "xb-role-knowledge" / "references" / "role-knowledge-evidence.schema.json",
            receiver / "xb-role-knowledge" / "references" / "builtin-source-registry.json",
            receiver / "xb-role-knowledge" / "references" / "builtin-source-registry.schema.json",
            receiver / "xb-role-knowledge" / "references" / "upstream-role-sources.json",
            receiver / "xb-role-knowledge" / "references" / "upstream-role-sources.schema.json",
            receiver / "xb-role-knowledge" / "references" / "role-knowledge-regression.json",
            receiver / "xb-role-knowledge" / "scripts" / "role_knowledge.py",
            receiver / "xb-role-knowledge" / "scripts" / "prepare_candidate.py",
            receiver / "xb-role-knowledge" / "scripts" / "deterministic_test.py",
            receiver / "xb-role-knowledge" / "scripts" / "blind_fixture.py",
            receiver / "xb-role-knowledge" / "scripts" / "assemble_evidence.py",
            receiver / "xb-role-knowledge" / "scripts" / "activate_catalog.py",
            receiver / "xb-role-knowledge" / "scripts" / "merge_incremental_evidence.py",
            receiver / "xb-role-knowledge" / "scripts" / "upstream_sync.py",
        ]
        for dependency in dependency_targets:
            held_dependency = dependency.with_name(dependency.name + ".missing")
            dependency.rename(held_dependency)
            code, output = capture_validate(receiver)
            require(code != 0 and str(dependency) in output, f"missing role dependency did not report exact path: {dependency}\n{output}")
            held_dependency.rename(dependency)
        print("PASS role protocol, catalog/evidence schemas, matcher, and governance-chain dependencies fail loudly on a clean receiver")

        rewrite_method = (receiver / "xbskill" / "references" / "specialist-rewrite-method.md").read_text(encoding="utf-8")
        reuse_case = (receiver / "xbskill" / "references" / "dbs-reuse-case.md").read_text(encoding="utf-8")
        specialist_regression = (receiver / "xbskill" / "references" / "specialist-regression.md").read_text(encoding="utf-8")
        forward_record = (receiver / "xbskill" / "references" / "v0.5-forward-test-record.md").read_text(encoding="utf-8")
        require(all(term in rewrite_method for term in ("保留 Keep", "重写 Re-derive", "拒绝 Reject", "竞争解释", "翻转条件", "G 目标适配", "V 陌生外测")), "white-box rewrite method is incomplete")
        require("任一门为 0，拒绝上线" in rewrite_method and "任一门为 1，只能留在重写区" in rewrite_method, "rewrite acceptance gates can be bypassed")
        require(all(term in rewrite_method for term in ("单位/分母", "代表性样本或窗口", "基线及波动", "错误后果", "决定/批准者", "公开可访问或如实标注")), "threshold or source-use evidence can still be replaced by a plausible-looking label")
        require(all(term in reuse_case for term in ("dbs-good-question", "dbs-learning", "dbs-decision", "一手材料追踪", "功能重实现", "三项能力如何接成一个闭环")), "DBS reuse argument is incomplete or untraceable")
        require(all(f"X{i:02d}" in specialist_regression for i in range(1, 20)), "specialist regression does not contain X01-X19")
        require("不得读取本文件" in specialist_regression and "另一名未参与作答的评审者" in specialist_regression, "specialist regression isolation contract is missing")
        require(all(term in forward_record for term in ("177/192", "189/192", "177 → 189 → 192", "不得发布", "192/192", "0 分项：0", "1 分项：0", "允许发布", "无法验证唯一真值", "v0.5-retest-x07b-raw.md", "v0.5-retest-x12b-raw.md")), "v0.5 forward-test failure and retest record is incomplete")
        validate_output_collab_release_evidence(receiver)
        writing_text = (receiver / "xb-writing" / "SKILL.md").read_text(encoding="utf-8")
        presentation_text = (receiver / "xb-presentation" / "SKILL.md").read_text(encoding="utf-8")
        talk_text = (receiver / "xb-talk" / "SKILL.md").read_text(encoding="utf-8")
        ai_native_text = (receiver / "xb-ai-native" / "SKILL.md").read_text(encoding="utf-8")
        anti_blame_text = (receiver / "xb-anti-blame" / "SKILL.md").read_text(encoding="utf-8")
        anti_blame_pack = (receiver / "xb-anti-blame" / "references" / "response-pack.md").read_text(encoding="utf-8")
        for name, text in (("xb-writing", writing_text), ("xb-presentation", presentation_text)):
            require(COPY_FORBIDDEN_RE.search(text) is None, f"{name} still contains a forbidden copy pattern")
        for path in receiver.rglob("*"):
            if path.is_file() and path.suffix.lower() in {".md", ".yaml", ".yml"}:
                require(COPY_FORBIDDEN_RE.search(path.read_text(encoding="utf-8")) is None,
                        f"public copy scan found a forbidden pattern: {path.relative_to(receiver)}")
        require(
            all(term in talk_text for term in (
                "回复点/截止", "等待窗口", "接收渠道", "对方回应权限",
                "催办次数只记录沟通轨迹，不能单独触发升级",
                "缺少回复点时，先发低风险确认",
            )),
            "xb-talk can still escalate on repeated silence without reply point, waiting, reachability, and authority gates",
        )
        require("两次无回应" not in talk_text, "xb-talk still uses two non-responses as an independent gate")
        require(all(term in anti_blame_text for term in (
            "归责主张协议", "每轮最多问一个高信息量问题", "本人确认承担",
            "当前有争议", "材料不足", "由有权者确认", "最强可发送版",
            "不替他人定责", "报复、威胁、骚扰或重大合规风险",
            "只可声明“反甩锅包／可发送回复／复核材料已交付”", "本轮原始记录优先",
            "`matched`", "`no_match`", "`not_initialized`", "`not_checked`", "上下文命中说明",
            "分开产物与现实状态", "现实完成门", "暂停签署", "未执行", "未验证",
            "检查材料可见性", "可见性偏差候选", "相同时间范围、相同标准的对照材料",
            "材料覆盖对照", "各角色材料位置、记录密度、缺失时段、拒绝访问",
            "普通答复用一句自然语言说明是否参考了相关旧资料",
            "不展示状态英文值或内部坐标",
        )), "xb-anti-blame misses interaction, responsibility partition, safe pushback, or completion boundaries")
        require(all(term in anti_blame_pack for term in (
            "归责主张卡", "事实—证据—控制账", "责任分区", "L0：现场短句",
            "L1：群聊、邮件或会议纪要确认", "L2：正式复核包摘要", "回应树", "现实反馈卡",
            "上下文命中说明", "matched / no_match / not_initialized / not_checked",
            "状态分账", "产物状态", "现实状态", "高风险首次回答回归断言",
            "异议已经发送或固定", "组织已经受理", "已准备暂停签署所需的低暴露书面异议草案",
            "材料覆盖对照", "可见性偏差候选", "同一时间范围、同一标准",
            "只引用最近经手人或单一系统的记录",
            "不得向用户显示这些内部状态值",
        )), "xb-anti-blame response pack is incomplete")
        require("没有合适的岗位知识时，用日常语言说明本轮按通用方法处理" in ai_native_text,
                "xb-ai-native exposes an internal no_match status in ordinary feedback")
        routing_text = (receiver / "xbskill" / "references" / "routing.md").read_text(encoding="utf-8")
        guide_text = (receiver / "xbskill" / "references" / "user-guide.md").read_text(encoding="utf-8")
        teamwork_text = (receiver / "xb-teamwork" / "SKILL.md").read_text(encoding="utf-8")
        plan_text = (receiver / "xb-plan" / "SKILL.md").read_text(encoding="utf-8")
        require("| 项目计划拆解、排期、责任人、容量、依赖与风险；当前诉求是形成计划 |" in routing_text,
                "xb-plan route does not state its plan-only boundary")
        require("| 多人交付需协调授权、任务或资料交接、接收、验收与反馈 |" in routing_text,
                "xb-teamwork route is missing its cross-person handoff boundary")
        require("## 与 xb-teamwork 的分工" in plan_text and "任务接收与验收" in plan_text,
                "xb-plan does not hand coordination requests to xb-teamwork")
        require("用户当前只需要形成项目目标拆解" in teamwork_text and "使用 `xb-plan`" in teamwork_text,
                "xb-teamwork does not route plan-only requests to xb-plan")
        require("42 个专科" in guide_text and "43 个公开 Skill" in guide_text and
                "| 多人交付需确认授权、任务或资料交接、接收与验收 | `xb-teamwork` |" in guide_text,
                "user guide count or xb-teamwork entry is stale")
        print("PASS xb-teamwork and xb-plan route boundary, user-guide count, and menu entry")
        require("被要求承担缺少依据的责任" in routing_text and "`xb-anti-blame`" in routing_text,
                "xb-anti-blame is missing from the main route")
        require("42 个专科" in guide_text and "43 个公开 Skill" in guide_text,
                "user guide public skill count is stale")
        print("PASS anti-blame interaction, evidence, responsibility partition, route, and safety boundaries")
        print("PASS white-box rewrite, three-part reuse argument, nineteen-case regression, and X13-X19 release evidence are wired")

        task_patterns = (receiver / "xbskill" / "references" / "task-domain-patterns.md").read_text(encoding="utf-8")
        people_patterns = (receiver / "xbskill" / "references" / "people-domain-patterns.md").read_text(encoding="utf-8")
        require(all(term in task_patterns for term in ("最小主张链", "R0 只读", "R4 难逆或高影响", "| 正常 |", "| 边界 |", "| 错误 |", "| 重复 |", "结果回流卡")), "task-domain protocol is incomplete")
        require(all(term in people_patterns for term in ("原子事件", "P/R/F/I", "权力—责任—成本账", "M01", "M12", "不可逆授权", "结果回流协议")), "people-domain protocol is incomplete")
        for name in sm.TASK_DEPTH_SKILLS:
            specialist = (receiver / name / "SKILL.md").read_text(encoding="utf-8")
            require("../xbskill/references/task-domain-patterns.md" in specialist, f"{name} does not load task-domain patterns")
        for name in sm.PEOPLE_DEPTH_SKILLS:
            specialist = (receiver / name / "SKILL.md").read_text(encoding="utf-8")
            require("../xbskill/references/people-domain-patterns.md" in specialist, f"{name} does not load people-domain patterns")
        print("PASS task and people domain models are loaded by every rewritten specialist")

        shared = receiver / "xbskill" / "references" / "task-domain-patterns.md"
        held_shared = shared.with_suffix(".md.missing")
        shared.rename(held_shared)
        code, output = capture_validate(receiver)
        require(code != 0 and str(shared) in output, "missing shared specialist protocol did not fail loudly")
        held_shared.rename(shared)
        print("PASS missing shared specialist protocol fails loudly")

        knowledge_root = (sandbox / "project" / "memory" / "xbskill" / "knowledge").resolve()
        code, output = capture_knowledge(["init", "--root", str(knowledge_root), "--yes"])
        require(code == 0 and "governance_complete=false" in output, f"knowledge init failed or claimed governance completion:\n{output}")
        install_local_knowledge_fixture(knowledge_root)
        code, output = capture_knowledge(["validate", "--root", str(knowledge_root)])
        require(code == 0 and "VALID" in output, f"valid knowledge fixture failed:\n{output}")
        packet_path = (knowledge_root / "packets" / "packet-one.json").resolve()
        code, output = capture_knowledge(["packet", "--root", str(knowledge_root), "--lock", "lock-one", "--output", str(packet_path)])
        require(code == 0 and packet_path.is_file(), f"knowledge packet failed:\n{output}")
        packet = json.loads(packet_path.read_text(encoding="utf-8"))
        require(packet["model_prior_fallback"] is False and packet["execution_authorized"] is False, "packet silently enables prior fallback or execution")
        require(capture_knowledge(["activate", "--root", str(knowledge_root), "--lock", "lock-one", "--yes"])[0] == 0, "first lock activation failed")
        require(capture_knowledge(["activate", "--root", str(knowledge_root), "--lock", "lock-two", "--yes"])[0] == 0, "second lock activation failed")
        require(capture_knowledge(["rollback", "--root", str(knowledge_root), "--yes"])[0] == 0, "knowledge rollback failed")
        state = json.loads((knowledge_root / "registry" / "root.json").read_text(encoding="utf-8"))
        require(state["active_lock_id"] == "lock-one" and state["previous_lock_id"] == "lock-two", "rollback did not restore the previous immutable lock")
        print("PASS knowledge init, validate, packet, activate, and rollback lifecycle")

        blocked_root = (sandbox / "blocked" / "memory" / "xbskill" / "knowledge").resolve()
        require(capture_knowledge(["init", "--root", str(blocked_root), "--yes"])[0] == 0, "blocked fixture init failed")
        install_local_knowledge_fixture(blocked_root)
        blocked_source_path = blocked_root / "sources" / "source-local.json"
        blocked_source = json.loads(blocked_source_path.read_text(encoding="utf-8"))
        blocked_source["permissions"]["read"] = False
        blocked_source["license"] = {"status": "unknown", "identifier": None, "usage_notes": "not reviewed"}
        blocked_source["security"] = {"status": "unreviewed", "reviewed_at": None, "reviewed_by": None, "notes": "not reviewed"}
        blocked_source["pin"] = None
        blocked_source["status"] = "candidate"
        write_json(blocked_source_path, blocked_source)
        blocked_lock_path = blocked_root / "locks" / "lock-one.json"
        blocked_lock = json.loads(blocked_lock_path.read_text(encoding="utf-8"))
        blocked_lock["authority_decision"]["status"] = "candidate_only"
        blocked_lock["authority_decision"]["decided_by"] = None
        blocked_lock["authority_decision"]["authority_role"] = None
        blocked_lock["authority_decision"]["decided_at"] = None
        blocked_lock["conflict_review"]["status"] = "incomplete"
        blocked_lock["conflict_review"]["reviewed_at"] = None
        blocked_lock["conflict_review"]["reviewed_by"] = None
        write_json(blocked_lock_path, blocked_lock)
        code, output = capture_knowledge(["validate", "--root", str(blocked_root)])
        require(code != 0 and all(term in output for term in ("E_PERMISSION", "E_LICENSE", "E_SECURITY", "E_PIN", "E_AUTHORITY", "E_CONFLICT")), f"unsafe knowledge candidate did not fail every gate:\n{output}")
        blocked_packet = (blocked_root / "packets" / "blocked.json").resolve()
        require(capture_knowledge(["packet", "--root", str(blocked_root), "--lock", "lock-one", "--output", str(blocked_packet)])[0] != 0, "unsafe knowledge candidate produced a packet")
        require(capture_knowledge(["activate", "--root", str(blocked_root), "--lock", "lock-one", "--yes"])[0] != 0, "unsafe knowledge candidate became active")
        print("PASS missing permission, license, security, pin, authority, and conflict review fail loudly")

        target = sandbox / "installed" / "skills"
        copy_receiver(source, target)
        for unsafe in ("../outside.txt", "xb-talk/../outside.txt", "xb-talk\\outside.txt", "C:/outside.txt", "/outside.txt"):
            try:
                sm.validate_manifest_relpath(target, unsafe)
            except SystemExit:
                pass
            else:
                require(False, f"unsafe manifest path was accepted: {unsafe!r}")
        print("PASS manifest rejects traversal, absolute, and platform-specific paths")

        absent_manifest = target / "xbskill" / "manifest.json"
        held_manifest = absent_manifest.with_suffix(".json.held")
        absent_manifest.rename(held_manifest)
        missing_manifest_backup = sandbox / "missing-manifest-backup"
        try:
            try:
                sm.copy_suite(source, target, missing_manifest_backup)
            except SystemExit:
                pass
            else:
                require(False, "apply accepted a target with no baseline manifest")
            require(not missing_manifest_backup.exists(), "missing manifest created a backup or modified target")
        finally:
            held_manifest.rename(absent_manifest)
        print("PASS missing target manifest fails before update")

        with patch.object(sm, "is_link_or_reparse", side_effect=lambda path: path.name == "xb-talk"):
            try:
                sm.validate(target)
            except SystemExit:
                pass
            else:
                require(False, "managed symlink/reparse guard did not fail closed")
        print("PASS managed symlink and reparse guard fails closed")

        local = target / "xb-goal" / "LOCAL-LESSONS.md"
        local.write_text("receiver-owned patch\n", encoding="utf-8")
        changed = target / "xb-goal" / "SKILL.md"
        changed.write_text(changed.read_text(encoding="utf-8") + "\nlocal drift\n", encoding="utf-8")
        backup = sandbox / "backup"
        changes = sm.diff(source, target)
        require("modified\txb-goal/SKILL.md" in changes["local_drift"],
                "compare did not expose modified managed target content")
        try:
            sm.copy_suite(source, target, backup)
        except SystemExit:
            pass
        else:
            require(False, "apply overwrote a modified managed file without explicit selection")
        require(not backup.exists() and "local drift" in changed.read_text(encoding="utf-8"),
                "blocked apply changed target content or created a backup")
        unregistered = target / "xb-goal" / "custom-notes.md"
        unregistered.write_text("receiver-owned unregistered file\n", encoding="utf-8")
        changes = sm.diff(source, target)
        require(any(item.endswith("\txb-goal/custom-notes.md") for item in changes["local_drift"]),
                "compare did not expose an unregistered managed-root file")
        try:
            sm.copy_suite(source, target, backup, {"xb-goal/SKILL.md"})
        except SystemExit:
            pass
        else:
            require(False, "apply ignored an unregistered target file")
        unregistered.unlink()
        sm.copy_suite(source, target, backup, {"xb-goal/SKILL.md"})
        require(local.read_text(encoding="utf-8") == "receiver-owned patch\n", "LOCAL patch was overwritten")
        require(sm.digest(changed) == sm.digest(source / "xb-goal" / "SKILL.md"), "explicitly selected managed drift was not updated")
        print("PASS compare reports local drift; apply blocks by default, requires per-file authorization, preserves LOCAL files, and backs up rollback state")

        changed.write_text("broken after update\n", encoding="utf-8")
        sm.restore_suite(backup, target)
        require("local drift" in changed.read_text(encoding="utf-8"), "rollback did not restore pre-update state")
        require(local.read_text(encoding="utf-8") == "receiver-owned patch\n", "rollback lost LOCAL patch")
        print("PASS backup rollback restores exact pre-update suite")

    print(f"SUMMARY receiver tests passed (43 total skill directories: xbskill + 42 specialists) elapsed={time.perf_counter() - test_started:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
