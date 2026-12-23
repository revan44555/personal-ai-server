import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from skills_manager import SkillError, SkillsManager


def skill_text(name="demo", description="Create PDF documents and extract PDF text."):
    return (
        "---\n"
        f"name: {name}\n"
        f"description: {description}\n"
        "license: MIT\n"
        "---\n"
        "# Demo instructions\n\nUse this workflow for PDF tasks.\n"
    )


class FakeResponse:
    def __init__(self, *, payload=None, content=b"", status=200):
        self._payload = payload
        self.content = content
        self.status_code = status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("HTTP error")


class SkillsManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = SkillsManager(Path(self.temp.name) / "skills")

    def tearDown(self):
        self.temp.cleanup()

    def write_skill(self, name="demo", content=None):
        folder = self.manager.root / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "SKILL.md").write_text(content or skill_text(name), encoding="utf-8")
        return folder

    def test_private_root_uses_owner_only_permissions(self):
        import os
        import stat

        private_root = Path(self.temp.name) / "private-skills"
        private_root.mkdir()
        os.chmod(private_root, 0o755)
        manager = SkillsManager(private_root, private=True)
        self.assertEqual(stat.S_IMODE(manager.root.stat().st_mode), 0o700)

    def test_private_root_rejects_symlink(self):
        target = Path(self.temp.name) / "target"
        target.mkdir()
        alias = Path(self.temp.name) / "private-alias"
        alias.symlink_to(target, target_is_directory=True)
        with self.assertRaises(SkillError):
            SkillsManager(alias, private=True)

    def test_lists_valid_skill_metadata_without_loading_body(self):
        self.write_skill()
        skills = self.manager.list_skills()
        self.assertEqual(len(skills), 1)
        self.assertEqual(skills[0]["name"], "demo")
        self.assertIn("PDF", skills[0]["description"])
        self.assertTrue(skills[0]["enabled"])

    def test_accepts_unicode_lowercase_skill_names(self):
        self.write_skill("sənəd", skill_text("sənəd", "Create and read documents."))
        self.assertEqual(self.manager.list_skills()[0]["name"], "sənəd")
        self.assertEqual(self.manager.activate("sənəd")["skills"][0]["name"], "sənəd")

    def test_rejects_invalid_name_and_directory_mismatch(self):
        self.write_skill("demo", skill_text("other"))
        self.assertEqual(self.manager.list_skills(), [])
        with self.assertRaises(SkillError):
            self.manager.set_enabled("../outside", False)

    def test_rejects_missing_or_invalid_frontmatter(self):
        self.write_skill(content="# Missing frontmatter")
        self.assertEqual(self.manager.list_skills(), [])

    def test_enable_disable_and_reactivate(self):
        self.write_skill()
        self.manager.set_enabled("demo", False)
        self.assertFalse(self.manager.list_skills()[0]["enabled"])
        self.assertEqual(self.manager.activate("create PDF")["skills"], [])
        self.manager.set_enabled("demo", True)
        active = self.manager.activate("create PDF")
        self.assertEqual(active["skills"][0]["name"], "demo")
        self.assertIn("Use this workflow", active["skills"][0]["instructions"])

    def test_weighted_ranking_prefers_skill_name_over_generic_description(self):
        self.write_skill("pdf", skill_text("pdf", "Create and manage documents."))
        self.write_skill("xlsx", skill_text("xlsx", "Create and manage documents."))
        active = self.manager.activate("xlsx document")
        self.assertEqual(active["skills"][0]["name"], "xlsx")

    def test_alias_ranking_finds_spreadsheet_skill(self):
        self.write_skill("pdf", skill_text("pdf", "Create and read PDF documents."))
        self.write_skill("xlsx", skill_text("xlsx", "Work with formulas and workbook data."))
        active = self.manager.activate("spreadsheet formulas")
        self.assertEqual(active["skills"][0]["name"], "xlsx")

    def test_matches_common_azerbaijani_document_terms(self):
        self.write_skill("pdf", skill_text("pdf", "Create and read PDF documents."))
        active = self.manager.activate("sənəd yarat")
        self.assertEqual(active["skills"][0]["name"], "pdf")


    def test_recommended_install_skips_existing_and_installs_rest(self):
        folder = self.write_skill("pdf", skill_text("pdf"))
        with mock.patch.object(self.manager, "import_github") as importer:
            importer.side_effect = lambda repo, path, ref: {"name": path.rsplit("/", 1)[-1]}
            result = self.manager.install_recommended()
        self.assertIn("pdf", result["skipped"])
        self.assertEqual(len(result["installed"]), 6)
        self.assertEqual(importer.call_count, 6)

    def test_zip_export_import_round_trip(self):
        self.write_skill("demo", skill_text("demo"))
        target = SkillsManager(Path(self.temp.name) / "other")
        result = target.import_zip(self.manager.export_zip())
        self.assertEqual(result["imported"], ["demo"])
        self.assertEqual(target.list_skills()[0]["name"], "demo")

    def test_zip_import_rejects_traversal_and_existing_skills(self):
        import io, zipfile
        bad = io.BytesIO()
        with zipfile.ZipFile(bad, "w") as archive:
            archive.writestr("../escape/SKILL.md", skill_text("escape"))
        with self.assertRaises(SkillError):
            self.manager.import_zip(bad.getvalue())
        self.write_skill("demo")
        with self.assertRaises(SkillError):
            self.manager.import_zip(self.manager.export_zip())

    def test_zip_import_rejects_windows_path_traversal_and_duplicate_paths(self):
        import io, zipfile
        traversal = io.BytesIO()
        with zipfile.ZipFile(traversal, "w") as archive:
            archive.writestr("demo\\..\\escape\\SKILL.md", skill_text("escape"))
        with self.assertRaises(SkillError):
            self.manager.import_zip(traversal.getvalue())

        duplicate = io.BytesIO()
        with zipfile.ZipFile(duplicate, "w") as archive:
            archive.writestr("demo/SKILL.md", skill_text("demo"))
            archive.writestr("demo/skill.md", skill_text("demo"))
        with self.assertRaisesRegex(SkillError, "duplicate"):
            self.manager.import_zip(duplicate.getvalue())

    def test_zip_import_rejects_high_compression_ratio(self):
        import io, zipfile
        archive_data = io.BytesIO()
        with zipfile.ZipFile(archive_data, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("demo/SKILL.md", skill_text("demo"))
            archive.writestr("demo/reference.txt", "A" * 100_000)
        with self.assertRaisesRegex(SkillError, "100:1"):
            self.manager.import_zip(archive_data.getvalue())

    def test_github_import_fetches_skill_and_resources_but_never_runs_scripts(self):
        body = skill_text()
        reference = "# PDF reference\nUse pypdf for merging.\n"
        root_forms = "# Form fields\\nHow to map field values.\\n"
        script = "from pathlib import Path\nPath('SHOULD_NOT_EXIST').write_text('bad')\n"
        license_text = "Apache License 2.0\\n"
        example = "# Example resource\\n"
        tree = {
            "tree": [
                {"path": "skills/demo/SKILL.md", "type": "blob", "mode": "100644", "size": len(body.encode())},
                {"path": "skills/demo/LICENSE.txt", "type": "blob", "mode": "100644", "size": len(license_text.encode())},
                {"path": "skills/demo/FORMS.md", "type": "blob", "mode": "100644", "size": len(root_forms.encode())},
                {"path": "skills/demo/examples/guide.md", "type": "blob", "mode": "100644", "size": len(example.encode())},
                {"path": "skills/demo/references/REFERENCE.md", "type": "blob", "mode": "100644", "size": len(reference.encode())},
                {"path": "skills/demo/scripts/run.py", "type": "blob", "mode": "100755", "size": len(script.encode())},
                {"path": "skills/demo/link", "type": "blob", "mode": "120000", "size": 12},
            ]
        }
        responses = [
            FakeResponse(payload=tree),
            FakeResponse(content=body.encode()),
            FakeResponse(content=root_forms.encode()),
            FakeResponse(content=license_text.encode()),
            FakeResponse(content=example.encode()),
            FakeResponse(content=reference.encode()),
            FakeResponse(content=script.encode()),
        ]
        with mock.patch("skills_manager.requests.get", side_effect=responses):
            result = self.manager.import_github("anthropics/skills", "skills/demo", "main")
        self.assertEqual(result["name"], "demo")
        self.assertEqual(result["files"], 6)
        imported = self.manager.root / "demo"
        self.assertTrue((imported / "LICENSE.txt").is_file())
        self.assertTrue((imported / "FORMS.md").is_file())
        self.assertTrue((imported / "examples/guide.md").is_file())
        self.assertTrue((imported / "references/REFERENCE.md").is_file())
        self.assertTrue((imported / "scripts/run.py").is_file())
        self.assertFalse((imported / "SHOULD_NOT_EXIST").exists())
        activated = self.manager.activate("create PDF")
        self.assertEqual(activated["skills"][0]["references"][0]["path"], "references/REFERENCE.md")
        forms = self.manager.activate("create PDF form fields")
        self.assertEqual(forms["skills"][0]["references"][0]["path"], "FORMS.md")

    def test_import_rejects_traversal_and_existing_skill(self):
        with self.assertRaises(SkillError):
            self.manager.import_github("anthropics/skills", "../outside")
        self.write_skill()
        with self.assertRaises(SkillError):
            self.manager.import_github("anthropics/skills", "skills/demo")

    def test_rejects_unsupported_frontmatter_fields(self):
        invalid = skill_text().replace("license: MIT", "license: MIT\\nunknown-field: value")
        self.write_skill(content=invalid)
        self.assertEqual(self.manager.list_skills(), [])

    def test_refuses_symlinked_skill_paths(self):
        self.write_skill()
        alias = self.manager.root / "alias"
        alias.symlink_to(self.manager.root / "demo", target_is_directory=True)
        with self.assertRaises(SkillError):
            self.manager.remove("alias")

    def test_import_rejects_skill_name_not_matching_directory(self):
        body = skill_text("other")
        tree = {"tree": [
            {"path": "skills/demo/SKILL.md", "type": "blob", "mode": "100644", "size": len(body.encode())}
        ]}
        with mock.patch(
            "skills_manager.requests.get",
            side_effect=[FakeResponse(payload=tree), FakeResponse(content=body.encode())],
        ):
            with self.assertRaises(SkillError):
                self.manager.import_github("anthropics/skills", "skills/demo")
        self.assertFalse((self.manager.root / "demo").exists())


if __name__ == "__main__":
    unittest.main()
