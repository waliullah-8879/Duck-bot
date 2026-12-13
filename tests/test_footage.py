import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import footage


class SparseFootageTests(unittest.TestCase):
    def test_one_exact_clip_is_enough_when_pixabay_stock_is_sparse(self):
        hit = {
            "id": 1,
            "type": "film",
            "tags": "gadwall",
            "videos": {"medium": {"url": "https://example.test/gadwall.mp4"}},
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            with (
                patch.dict(os.environ, {"PIXABAY_API_KEY": "test-key"}),
                patch.object(footage, "_search_videos", return_value={"hits": [hit]}),
                patch.object(footage, "_download_clip", return_value=True),
            ):
                clips = footage.fetch_clips(
                    ["Gadwall"],
                    Path(temp_dir),
                    "Gadwall",
                )

        self.assertEqual(len(clips), 1)


if __name__ == "__main__":
    unittest.main()
