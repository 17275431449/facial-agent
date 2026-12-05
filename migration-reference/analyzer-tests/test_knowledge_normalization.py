import unittest
from dataclasses import replace
from pathlib import Path

from facial_agent.knowledge_import import load_source_material, shared_build_inputs
from facial_agent.knowledge_types import content_digest, MISSING_CAUSE_PREFIX


class KnowledgeNormalizationTests(unittest.TestCase):
    def test_new_version_uses_explicit_missing_cause_without_changing_legacy_digest(self):
        source = Path(__file__).resolve().parents[1] / 'import_materials/020b32c6/knowledge_data.py.source'
        old = load_source_material(source, 'legacy', normalize_missing_causes=False)
        new = load_source_material(source, 'normalized-v2')
        self.assertEqual(old.content_sha256, '1d49f49929e3515044d15a60bb5606f3d0793e6f836538f8d1425dc42c33ecad')
        self.assertNotEqual(new.content_sha256, old.content_sha256)
        self.assertEqual(new.source_sha256, old.source_sha256)
        self.assertEqual(len(new.items), 20)
        self.assertTrue(any(item.cause_available is False for item in new.items))
        for before, after in zip(old.items, new.items):
            self.assertEqual(after.cause_available, bool(after.cause))
            self.assertEqual(after.improve_method, before.improve_method)
            if before.cause.startswith(MISSING_CAUSE_PREFIX):
                self.assertEqual(after.cause, '')
            else:
                self.assertEqual(after.cause, before.cause)
        for row in shared_build_inputs(new):
            self.assertEqual(row['version'], 2)
            self.assertTrue(row['item_id'].endswith(':v2'))
            self.assertNotIn(MISSING_CAUSE_PREFIX, row['body'])
        invalid = list(new.items)
        invalid[0] = replace(invalid[0], cause='', cause_available=True)
        with self.assertRaises(ValueError):
            replace(new, items=tuple(invalid), content_sha256=content_digest(invalid)).validate()


if __name__ == '__main__':
    unittest.main()
