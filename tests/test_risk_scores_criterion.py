"""Acceptance criterion 5: security risk scores cover every locked L1.

Entries name their capability as `capability` (commands/assess.md, like the
other per-capability files); older evidence used `id`. Both must count.
"""
import json
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "python"))

import validate_evidence as ve  # noqa: E402

TMP = Path(__file__).parent / "_tmp_risk_scores"
L1 = "# L1 capabilities\n\nBC-001: Payments\nBC-002: Customers\n"


def criterion5(entries):
    shutil.rmtree(TMP, ignore_errors=True)
    (TMP / "discovery").mkdir(parents=True)
    (TMP / "security").mkdir(parents=True)
    (TMP / "discovery/l1-capabilities.md").write_text(L1, encoding="utf-8")
    (TMP / "security/risk-scores.json").write_text(json.dumps({"capabilities": entries}), encoding="utf-8")
    return next(r for r in ve.check(TMP) if r["id"] == 5)


class Criterion5(unittest.TestCase):
    def tearDown(self):
        shutil.rmtree(TMP, ignore_errors=True)

    def test_capability_key_passes(self):
        result = criterion5([{"capability": "BC-001", "composite": 0.6},
                             {"capability": "BC-002", "composite": 0.3}])
        self.assertEqual(result["status"], "pass", result)

    def test_old_id_key_still_passes(self):
        result = criterion5([{"id": "BC-001", "composite": 0.6}, {"id": "BC-002", "composite": 0.3}])
        self.assertEqual(result["status"], "pass", result)

    def test_mixed_keys_pass(self):
        self.assertEqual(criterion5([{"capability": "BC-001"}, {"id": "BC-002"}])["status"], "pass")

    def test_capability_is_preferred_over_id(self):
        result = criterion5([{"capability": "BC-001", "id": "row-1"}, {"capability": "BC-002", "id": "row-2"}])
        self.assertEqual(result["status"], "pass", result)

    def test_a_missing_capability_still_fails(self):
        result = criterion5([{"capability": "BC-001"}])
        self.assertEqual(result["status"], "fail")
        self.assertIn("BC-002", result["detail"])

    def test_malformed_entries_are_reported_not_counted(self):
        result = criterion5(["BC-001", {"capability": None}, {"id": "BC-001"}, {"capability": "BC-002"}])
        self.assertEqual(result["status"], "pass", result)  # the status still follows coverage
        self.assertEqual(result["detail"], "2 scored; 2 malformed entries skipped")
        result = criterion5([{"name": "no key"}, {"capability": "BC-001"}])
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["detail"], "missing: ['BC-002']; 1 malformed entry skipped")

    def test_clean_file_has_no_malformed_note(self):
        self.assertEqual(criterion5([{"capability": "BC-001"}, {"capability": "BC-002"}])["detail"], "2 scored")


if __name__ == "__main__":
    unittest.main()
