import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import footage
import requests
import topics
from footage import _matches_species
from script_gen import bird_search_terms


class TopicRotationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.history_path = Path(self.temp_dir.name) / "history.json"
        self.history_path.write_text(json.dumps({"used": [], "day": 0}), encoding="utf-8")
        self.history_patch = patch.object(topics, "HISTORY", self.history_path)
        self.history_patch.start()

    def tearDown(self):
        self.history_patch.stop()
        self.temp_dir.cleanup()

    def test_used_ducks_do_not_reset_while_other_categories_are_untried(self):
        ducks = topics.TOPICS["Ducks and waterfowl"]
        self.history_path.write_text(
            json.dumps({"used": ducks, "day": 0}),
            encoding="utf-8",
        )

        category, topic = topics.pick_topic()

        self.assertNotEqual(category, "Ducks and waterfowl")
        self.assertNotIn(topics._species(topic), {topics._species(item) for item in ducks})

    def test_restored_duck_species_are_selectable(self):
        restored = {
            "Northern Pintail", "Northern Shoveler", "Eurasian Wigeon", "Gadwall",
            "Common Pochard", "Red-crested Pochard", "Garganey", "Ruddy Shelduck",
            "Common Shelduck",
        }
        pool = {topics._species(topic) for topic in topics.TOPICS["Ducks and waterfowl"]}

        self.assertTrue({species.casefold() for species in restored}.issubset(pool))

    def test_exact_45_species_and_scientific_names_are_in_rotation(self):
        species = [name for category in topics.TOPICS.values() for name in category]

        self.assertEqual(len(species), 45)
        self.assertEqual(len({name.casefold() for name in species}), 45)
        self.assertEqual(len(topics.SPECIES_SCIENTIFIC_NAMES), 45)
        self.assertEqual(topics.scientific_name("Common Crane"), "Grus grus")

    def test_scientific_name_is_used_for_search_and_footage_matching(self):
        self.assertIn("Spatula clypeata", bird_search_terms("Northern Shoveler"))
        self.assertTrue(
            _matches_species(
                {"type": "film", "tags": "Spatula clypeata"},
                "Northern Shoveler",
            )
        )

    def test_generic_group_tags_do_not_match_a_different_species(self):
        for tag, species in (
            ("flamingo", "Greater Flamingo"),
            ("pelican", "Dalmatian Pelican"),
            ("wagtail", "White Wagtail"),
        ):
            with self.subTest(tag=tag, species=species):
                self.assertFalse(_matches_species({"type": "film", "tags": tag}, species))

    def test_full_pool_rollover_starts_new_cycle_after_success(self):
        all_topics = [topic for category in topics.TOPICS.values() for topic in category]
        self.history_path.write_text(
            json.dumps({"used": all_topics, "day": 7}),
            encoding="utf-8",
        )
        _, topic = topics.pick_topic()

        topics.mark_used(topic)

        history = topics._load()
        self.assertEqual([topics._species(topic)], [topics._species(item) for item in history["used"]])


class PixabayRetryTests(unittest.TestCase):
    def test_rate_limit_retries_after_server_delay(self):
        class FakeResponse:
            def __init__(self, status_code, data=None, headers=None):
                self.status_code = status_code
                self.data = data
                self.headers = headers or {}

            def raise_for_status(self):
                if self.status_code >= 400:
                    raise requests.HTTPError(response=self)

            def json(self):
                return self.data

        with tempfile.TemporaryDirectory() as temp_dir:
            rate_limited = FakeResponse(429, headers={"Retry-After": "2"})
            success = FakeResponse(200, data={"hits": []})
            with (
                patch.object(footage, "CACHE_DIR", Path(temp_dir)),
                patch.object(footage, "_last_api_request_at", 0),
                patch("footage.requests.get", side_effect=[rate_limited, success]) as get,
                patch("footage.time.sleep") as sleep,
            ):
                result = footage._search_videos("mallard", "test-key", "popular")

        self.assertEqual(result, {"hits": []})
        self.assertEqual(get.call_count, 2)
        sleep.assert_any_call(2.0)


if __name__ == "__main__":
    unittest.main()
