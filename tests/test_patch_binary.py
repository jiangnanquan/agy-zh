from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("patch_binary", ROOT / "scripts" / "patch_binary.py")
assert SPEC is not None and SPEC.loader is not None
patch_binary = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(patch_binary)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class SourceSelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="agy-zh-test-")
        self.root = Path(self.temp_dir.name)
        self.target = self.root / "agy"
        self.legacy_backup = self.root / "agy.zh-backup"
        self.manifest = {
            "_meta": {
                "agy_version": "1.1.17",
                "sha256": digest(b"official-1.1.17"),
            }
        }

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def patch_paths(self):
        return mock.patch.multiple(
            patch_binary,
            TARGET=self.target,
            LEGACY_BACKUP=self.legacy_backup,
        )

    def test_newer_target_is_rejected_before_old_backup(self) -> None:
        self.target.write_bytes(b"newer-1.1.18")
        versioned_backup = self.root / "agy.zh-backup-1.1.17"
        versioned_backup.write_bytes(b"official-1.1.17")

        def fake_run(*args: str, check: bool = True):
            if args[:4] == ("codesign", "--verify", "--deep", "--strict"):
                return subprocess.CompletedProcess(args, 0, "", "")
            if args == (str(self.target), "--version"):
                return subprocess.CompletedProcess(args, 0, "1.1.18\n", "")
            raise AssertionError(f"unexpected command: {args}")

        with self.patch_paths(), mock.patch.object(patch_binary, "run", side_effect=fake_run):
            with self.assertRaisesRegex(RuntimeError, "1.1.18"):
                patch_binary.select_existing_source(self.manifest)

    def test_supported_adhoc_target_uses_versioned_pristine_backup(self) -> None:
        self.target.write_bytes(b"localized-1.1.17")
        versioned_backup = self.root / "agy.zh-backup-1.1.17"
        versioned_backup.write_bytes(b"official-1.1.17")

        def fake_run(*args: str, check: bool = True):
            if args[:4] == ("codesign", "--verify", "--deep", "--strict"):
                return subprocess.CompletedProcess(args, 0, "", "")
            if args == (str(self.target), "--version"):
                return subprocess.CompletedProcess(args, 0, "1.1.17\n", "")
            raise AssertionError(f"unexpected command: {args}")

        with (
            self.patch_paths(),
            mock.patch.object(patch_binary, "run", side_effect=fake_run),
            mock.patch.object(patch_binary, "signature_details", return_value="Signature=adhoc"),
            mock.patch.object(patch_binary, "validate_source") as validate_source,
        ):
            selected = patch_binary.select_existing_source(self.manifest)

        self.assertEqual(selected, versioned_backup)
        validate_source.assert_called_once_with(versioned_backup, self.manifest)

    def test_invalid_current_signature_requires_explicit_restore(self) -> None:
        self.target.write_bytes(b"damaged")
        versioned_backup = self.root / "agy.zh-backup-1.1.17"
        versioned_backup.write_bytes(b"official-1.1.17")
        failed = subprocess.CompletedProcess(("codesign",), 1, "", "invalid signature")

        with self.patch_paths(), mock.patch.object(patch_binary, "run", return_value=failed):
            with self.assertRaisesRegex(RuntimeError, "显式运行 --restore"):
                patch_binary.select_existing_source(self.manifest)

    def test_prune_old_backups_keeps_latest_two(self) -> None:
        # Create 4 versions: 1.1.15, 1.1.16, 1.2.0, 1.3.1
        b1 = self.root / "agy.zh-backup-1.1.15"
        b2 = self.root / "agy.zh-backup-1.1.16"
        b3 = self.root / "agy.zh-backup-1.2.0"
        b4 = self.root / "agy.zh-backup-1.3.1"
        legacy = self.root / "agy.zh-backup"
        broken = self.root / "agy.zh-broken-2026"
        other = self.root / "other-file"

        for p in (b1, b2, b3, b4, legacy, broken, other):
            p.write_bytes(b"data")

        with self.patch_paths():
            purged = patch_binary.prune_old_backups(keep=2)

        self.assertIn(b1, purged)
        self.assertIn(b2, purged)
        self.assertIn(legacy, purged)
        self.assertIn(broken, purged)
        self.assertFalse(b1.exists())
        self.assertFalse(b2.exists())
        self.assertFalse(legacy.exists())
        self.assertFalse(broken.exists())

        # The newest two must be retained
        self.assertTrue(b3.exists())
        self.assertTrue(b4.exists())
        # Unrelated file must be untouched
        self.assertTrue(other.exists())


class ManifestContractTests(unittest.TestCase):
    def test_offsets_are_unique_and_translations_fit(self) -> None:
        manifest = json.loads((ROOT / "i18n" / "binary-translations.json").read_text())
        offsets = [int(item["offset"], 0) for item in manifest["patches"]]
        self.assertEqual(len(offsets), len(set(offsets)))
        for item in manifest["patches"]:
            self.assertLessEqual(
                len(item["zh"].encode("utf-8")),
                len(item["en"].encode("utf-8")),
                item["context"],
            )

    def test_settings_surface_has_labels_descriptions_and_display_values(self) -> None:
        manifest = json.loads((ROOT / "i18n" / "binary-translations.json").read_text())
        settings_items = {
            item["en"]: item for item in manifest["patches"]
            if item["context"].startswith("/settings")
        }

        labels = {
            "Agent Mode",
            "Animation Speed",
            "Artifact Review",
            "Color Scheme",
            "Color Scheme › Dark",
            "Color Scheme › Light",
            "Conversation Picker Grouping",
            "Copy on Select",
            "Editor",
            "Editor Mode",
            "Editor Mode › Insert First",
            "Enable Telemetry",
            "Non-Workspace Access",
            "Notifications",
            "Queued Messages",
            "Rendering Mode",
            "Sandbox Mode",
            "Show Active Tasks",
            "Show Feedback Survey",
            "Show Tips",
            "Tool Permission",
            "Usage Indicators",
            "Use AI Credits",
            "Verbosity",
        }
        descriptions = {
            item["context"] for item in manifest["patches"]
            if item["context"].startswith("/settings")
            and item["context"].endswith("说明")
            and "快捷键" not in item["context"]
        }

        self.assertTrue(labels.issubset(settings_items))
        self.assertEqual(len(descriptions), 36)
        self.assertIn("asks for review", settings_items)
        self.assertIn("native terminal (inline)", settings_items)
        self.assertIn("Save", settings_items)
        self.assertIn("Cancel", settings_items)

        config_tokens = {
            "default",
            "on",
            "off",
            "fast",
            "high",
            "always-proceed",
            "colorblind-friendly light",
        }
        self.assertTrue(config_tokens.isdisjoint(settings_items))

    def test_recent_menu_descriptions_are_covered(self) -> None:
        manifest = json.loads((ROOT / "i18n" / "binary-translations.json").read_text())
        contexts = {item["context"] for item in manifest["patches"]}
        self.assertIn("/goal 命令说明", contexts)
        self.assertIn("/schedule 命令说明", contexts)
        self.assertIn("/voice 命令说明", contexts)
        self.assertIn("/browser 技能说明", contexts)
        self.assertIn("/boost 技能说明", contexts)
        self.assertIn("/remote-control 命令说明", contexts)
        self.assertIn("/plugin 命令说明", contexts)
        self.assertIn("/migrate-workflows 技能说明", contexts)
        self.assertIn("/generative_ui 技能说明", contexts)
        self.assertIn("/projects 命令说明", contexts)
        self.assertIn("/compact 命令说明", contexts)
        self.assertIn("/swarm (native_swarm) 技能说明", contexts)
        self.assertIn("/swarm_pane 技能说明", contexts)
        self.assertIn("/conversations 技能说明", contexts)
        self.assertIn("/thinking 命令说明", contexts)
        self.assertIn("/theme 命令说明", contexts)
        self.assertIn("/upgrade 命令说明", contexts)

        skill_manifest = json.loads((ROOT / "i18n" / "skill-translations.json").read_text())
        skill_paths = {item["path"] for item in skill_manifest["patches"]}
        self.assertIn("skills/migrate-workflows/SKILL.md", skill_paths)
        self.assertIn("skills/generative_ui/SKILL.md", skill_paths)
        self.assertIn("skills/permissioned-github/SKILL.md", skill_paths)
        self.assertIn("skills/native_swarm/SKILL.md", skill_paths)
        self.assertIn("skills/native_swarm_sizing/SKILL.md", skill_paths)
        self.assertIn("skills/swarm_pane/SKILL.md", skill_paths)
        self.assertIn("skills/conversations/SKILL.md", skill_paths)

    def test_usage_client_surface_is_covered_without_server_payloads(self) -> None:
        manifest = json.loads((ROOT / "i18n" / "binary-translations.json").read_text())
        usage_items = {
            item["en"]: item for item in manifest["patches"]
            if item["context"].startswith("/usage")
        }

        client_text = {
            "Models & Quota",
            "Account:",
            "Loading quota summary...",
            "Disabled",
            "Quota exhausted",
            "Quota available",
            "Scroll",
            "Page",
            "Bottom",
            "Top",
            "Close",
        }
        self.assertTrue(client_text.issubset(usage_items))

        server_text = {
            "GEMINI MODELS",
            "CLAUDE AND GPT MODELS",
            "Weekly Limit Remaining",
            "Five Hour Limit Remaining",
            "Models within this group:",
        }
        self.assertTrue(server_text.isdisjoint(usage_items))

    def test_cli_help_surface_is_covered(self) -> None:
        manifest = json.loads((ROOT / "i18n" / "binary-translations.json").read_text())
        cli_contexts = {
            item["context"] for item in manifest["patches"]
            if item["context"].startswith("CLI ")
        }
        expected_cli_contexts = {
            "CLI --agent 参数说明",
            "CLI -c 参数说明",
            "CLI --continue 参数说明",
            "CLI --conversation 参数说明",
            "CLI --dangerously-skip-permissions 参数说明",
            "CLI --disable-slash-commands 参数说明",
            "CLI --effort 参数说明",
            "CLI -i 参数说明",
            "CLI --input-format 参数说明",
            "CLI --json-schema 参数说明",
            "CLI --log-file 参数说明",
            "CLI --mode 参数说明",
            "CLI --model 参数说明",
            "CLI --new-project 参数说明",
            "CLI --output-format 参数说明",
            "CLI -p 参数说明",
            "CLI --print 参数说明",
            "CLI --print-timeout 参数说明",
            "CLI --project 参数说明",
            "CLI --prompt 参数说明",
            "CLI --prompt-interactive 参数说明",
            "CLI --remote-control 参数说明",
            "CLI --sandbox 参数说明",
            "CLI agent/agents 子命令说明",
            "CLI changelog 子命令说明",
            "CLI help 子命令说明",
            "CLI install 子命令说明",
            "CLI mcp 子命令说明",
            "CLI mic-serve 子命令说明",
            "CLI models 子命令说明",
            "CLI plugin 子命令说明",
            "CLI plugins 子命令说明",
            "CLI remote-control 子命令说明",
            "CLI update 子命令说明",
        }
        self.assertTrue(expected_cli_contexts.issubset(cli_contexts))


if __name__ == "__main__":
    unittest.main()
