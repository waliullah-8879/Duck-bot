from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import db
import footage
import script_gen
import topics


class DatabaseAndDeduplicationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.db_path = self.root / "test_duckbot.db"
        self.history_path = self.root / "history.json"
        self.history_path.write_text(json.dumps({"used": [], "day": 0}), encoding="utf-8")

        self.db_patch = patch.object(db, "DB_PATH", self.db_path)
        self.history_patch = patch.object(topics, "HISTORY", self.history_path)
        self.db_patch.start()
        self.history_patch.start()

    def tearDown(self):
        self.history_patch.stop()
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def test_rollover_does_not_crash_when_only_unused_species_has_no_footage(self):
        """Reproduces Screenshot 4: 44/45 used, last unused species ('Little Stint') excluded."""
        all_species = [t for cat in topics.TOPICS.values() for t in cat]
        used_44 = [t for t in all_species if t != "Little Stint"]
        self.history_path.write_text(json.dumps({"used": used_44, "day": 59}), encoding="utf-8")

        # First pick should select the sole remaining unused species
        cat0, topic0 = topics.pick_topic()
        self.assertEqual(topic0, "Little Stint")

        # Simulate Little Stint returning 0 Pixabay clips -> excluded in this run
        cat1, topic1 = topics.pick_topic(exclude_species=["Little Stint"], category_offset=1)
        self.assertNotEqual(topic1, "Little Stint")
        self.assertIn(cat1, topics.TOPICS)

    def test_cooldown_species_are_skipped_by_pick_topic(self):
        db.record_no_footage("Little Stint", "Shorebirds and waders", cooldown_days=14)
        cooldown = db.get_cooldown_species()
        self.assertIn("little stint", cooldown)

        all_species = [t for cat in topics.TOPICS.values() for t in cat]
        used_44 = [t for t in all_species if t != "Little Stint"]
        self.history_path.write_text(json.dumps({"used": used_44, "day": 59}), encoding="utf-8")

        # Since Little Stint is in cooldown, pick_topic skips it and rolls over safely
        _, chosen = topics.pick_topic()
        self.assertNotEqual(chosen, "Little Stint")

        # Once cooldown expires (15 days in future), it becomes eligible again
        future = datetime.now(timezone.utc) + timedelta(days=15)
        self.assertNotIn("little stint", db.get_cooldown_species(now=future))

    def test_unused_clips_are_prioritized_before_previously_used_clips(self):
        # Record clip 101 and 102 as already used for Mallard
        db.record_published_video(
            species="Mallard",
            category="Ducks and waterfowl",
            topic="Mallard",
            title="Mallard video 1",
            narration="First narration",
            template_idx=0,
            clip_records=[
                {"id": 101, "url": "https://example.test/101.mp4", "duration": 10},
                {"id": 102, "url": "https://example.test/102.mp4", "duration": 10},
            ],
            audio_mode="voice",
        )

        # Pixabay returns used clips 101, 102 FIRST, and fresh clip 103 LAST
        hits = [
            {"id": 101, "type": "film", "tags": "mallard", "duration": 10, "videos": {"medium": {"url": "https://example.test/101.mp4"}}},
            {"id": 102, "type": "film", "tags": "mallard", "duration": 10, "videos": {"medium": {"url": "https://example.test/102.mp4"}}},
            {"id": 103, "type": "film", "tags": "mallard", "duration": 12, "videos": {"medium": {"url": "https://example.test/103.mp4"}}},
        ]

        selected_meta = []
        with (
            patch.dict(os.environ, {"PIXABAY_API_KEY": "test-key"}),
            patch.object(footage, "_search_videos", return_value={"hits": hits}),
            patch.object(footage, "_download_clip", return_value=True),
        ):
            clips = footage.fetch_clips(
                ["Mallard"],
                self.root,
                "Mallard",
                want=1,
                clip_records=selected_meta,
            )

        self.assertEqual(len(clips), 1)
        self.assertEqual(selected_meta[0]["id"], 103)

    def test_script_avoids_repeating_templates_and_detects_duplicate_video_signature(self):
        # Publish Mallard with template 0
        s0 = script_gen._fallback("Mallard: wetland plumage")
        idx0 = s0["template_idx"]
        sig = db.record_published_video(
            species="Mallard",
            category="Ducks and waterfowl",
            topic="Mallard",
            title=s0["title"],
            narration=s0["narration"],
            template_idx=idx0,
            clip_records=[{"id": 501, "url": "https://example.test/501.mp4", "duration": 8}],
            audio_mode="voice",
        )
        self.assertTrue(db.has_video_signature(sig))

        # Next fallback script for Mallard must pick a different template index & different narration
        s1 = script_gen._fallback("Mallard: wetland plumage")
        self.assertNotEqual(s1["template_idx"], idx0)
        self.assertNotEqual(s1["narration"], s0["narration"])


if __name__ == "__main__":
    unittest.main()
