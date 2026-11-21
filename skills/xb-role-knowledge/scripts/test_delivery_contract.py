"""Single-skill regression for concise no-match delivery and scope dates."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import role_knowledge as rk
import deterministic_test as dt


class DeliveryContractTests(unittest.TestCase):
    def setUp(self):
        self.request = {
            "schema_version": 1, "current_specialist": "xb-data", "job_family": "data",
            "role": "数据工程师", "task_family": "数据复核", "lifecycle_stage": "运行与恢复",
            "proficiency_mode": "S1_working", "problem": "核对当前任务的责任与资料",
            "signals": ["待核对"], "actual_constraints": [], "knowledge_requirement": "optional",
            "required_unit_ids": [], "max_units": 1,
        }
        self.packet = rk.build_packet(self.request, [], [])
        requirements = self.packet["delivery_requirements"]
        routing = requirements["routing"]
        self.audit = "\n".join([
            routing["current_specialist"], routing["task_family"], routing["problem"],
            routing["lifecycle_stage"], requirements["status_statement"],
            *[branch[field] for branch in requirements["responsibility_branches"]
              for field in ("hypothesis", "discriminator", "next_action")],
            *requirements["reality_feedback"].values(), requirements["completion_boundary"],
        ])
        self.visible = {
            "status": "当前没有匹配的岗位知识。",
            "limitation": "以下建议尚未经过该岗位知识校准。",
            "next_action": "请先核对这份表由谁复核，并保留现有文件。",
            "feedback": "你取得复核人的回复后，再核对责任与所需资料。",
            "completion_boundary": "现实效果仍待验证。",
        }
        self.answer = "\n".join(self.visible.values())
        self.record = {
            "record_type": "NoMatchDeliveryRecord",
            "packet_digest": rk.canonical_digest(rk.comparable_packet(self.packet)),
            "answer_sha256": hashlib.sha256(self.answer.encode("utf-8")).hexdigest(),
            "audit_text": self.audit, "visible_excerpts": copy.deepcopy(self.visible),
        }

    def test_daily_answer_without_machine_fields_passes(self):
        self.assertNotIn("xb-data", self.answer)
        self.assertNotIn("no_match", self.answer)
        rk.validate_no_match_delivery(self.packet, self.answer, self.record)

    def test_existing_full_audit_still_passes(self):
        rk.validate_no_match_delivery(self.packet, self.audit)

    def test_short_answer_without_internal_evidence_fails(self):
        with self.assertRaises(rk.RoleKnowledgeError):
            rk.validate_no_match_delivery(self.packet, self.answer)

    def test_answer_tampering_fails(self):
        with self.assertRaises(rk.RoleKnowledgeError):
            rk.validate_no_match_delivery(self.packet, self.answer + "新增结论", self.record)

    def test_different_packet_fails(self):
        changed = copy.deepcopy(self.packet)
        changed["request"]["problem"] = "另一个问题"
        other = rk.build_packet(changed["request"], [], [])
        with self.assertRaises(rk.RoleKnowledgeError):
            rk.validate_no_match_delivery(other, self.answer, self.record)

    def test_missing_internal_branch_fails(self):
        self.record["audit_text"] = self.audit.replace(
            self.packet["delivery_requirements"]["responsibility_branches"][1]["hypothesis"], "")
        with self.assertRaises(rk.RoleKnowledgeError):
            rk.validate_no_match_delivery(self.packet, self.answer, self.record)

    def test_excerpt_not_in_answer_fails(self):
        self.record["visible_excerpts"]["next_action"] = "联系财务确认另一份材料。"
        with self.assertRaises(rk.RoleKnowledgeError):
            rk.validate_no_match_delivery(self.packet, self.answer, self.record)

    def test_missing_limit_notice_fails_even_after_rehash(self):
        self.answer = self.answer.replace(self.visible["limitation"], "")
        self.record["answer_sha256"] = hashlib.sha256(self.answer.encode("utf-8")).hexdigest()
        with self.assertRaises(rk.RoleKnowledgeError):
            rk.validate_no_match_delivery(self.packet, self.answer, self.record)

    def test_feedback_cannot_be_a_status_placeholder(self):
        self.record["visible_excerpts"]["feedback"] = self.visible["status"]
        with self.assertRaises(rk.RoleKnowledgeError):
            rk.validate_no_match_delivery(self.packet, self.answer, self.record)

    def test_cli_daily_and_invalid_record(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "packet.json").write_text(json.dumps(self.packet, ensure_ascii=False), encoding="utf-8")
            (root / "answer.txt").write_bytes(self.answer.encode("utf-8"))
            record = root / "record.json"
            record.write_text(json.dumps(self.record, ensure_ascii=False), encoding="utf-8")
            command = [sys.executable, "-B", str(Path(rk.__file__)), "verify-no-match",
                       "--packet", str(root / "packet.json"), "--answer", str(root / "answer.txt"),
                       "--record", str(record)]
            result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.record["answer_sha256"] = "0" * 64
            record.write_text(json.dumps(self.record, ensure_ascii=False), encoding="utf-8")
            result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=20)
            self.assertEqual(result.returncode, 2)
            self.assertIn("E_RK_INERT", result.stderr)

    def test_project_scope_date_boundary_and_identity(self):
        catalog = json.loads(rk.builtin_path().read_text(encoding="utf-8"))
        unit = copy.deepcopy(catalog["units"][0])
        unit["origin"] = "project"
        unit["source_packet"] = {"rule_scope_digest": "sha256:" + "1" * 64,
                                 "packet_file": "knowledge/packets/local.json",
                                 "authority_decided_at": "2026-11-20T00:00:00Z"}
        for day, expected in (("2026-11-19", False), ("2026-11-20", True), ("2026-11-21", True)):
            with self.subTest(day=day):
                request = dt.request_for(unit, actual_constraints=[{
                    "kind": "rule_scope", "value": unit["source_packet"]["rule_scope_digest"],
                    "evidence_ref": unit["source_packet"]["packet_file"], "evidence_date": day,
                }])
                matched, _ = rk.match_units([unit], request, [])
                self.assertEqual(bool(matched), expected)
        request["actual_constraints"][0]["evidence_ref"] = "knowledge/packets/other.json"
        self.assertEqual(rk.match_units([unit], request, [])[0], [])

    def test_cli_preserves_crlf_bytes_for_hash(self):
        answer = self.answer.replace("\n", "\r\n")
        self.record["answer_sha256"] = hashlib.sha256(answer.encode("utf-8")).hexdigest()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "packet.json").write_text(json.dumps(self.packet, ensure_ascii=False), encoding="utf-8")
            (root / "answer.txt").write_bytes(answer.encode("utf-8"))
            (root / "record.json").write_text(json.dumps(self.record, ensure_ascii=False), encoding="utf-8")
            result = subprocess.run([
                sys.executable, "-B", str(Path(rk.__file__)), "verify-no-match",
                "--packet", str(root / "packet.json"), "--answer", str(root / "answer.txt"),
                "--record", str(root / "record.json"),
            ], capture_output=True, text=True, encoding="utf-8", timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
