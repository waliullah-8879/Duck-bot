"""Download stock video clips from Pixabay (https://pixabay.com/api/docs/)."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import os
from pathlib import Path
import random
import re
import time

import requests

import db
from topics import scientific_name

API = "https://pixabay.com/api/videos/"
CACHE_DIR = Path(__file__).parent / ".cache" / "pixabay"
CACHE_TTL = 24 * 60 * 60
CACHE_VERSION = 5
MIN_SPECIES_CLIPS = 1
API_MIN_REQUEST_INTERVAL = 0.75
_last_api_request_at = 0.0

EXCLUDED_TAGS = {
    # Animation, 3D CGI, renders, cartoons
    "animation", "animated", "cartoon", "cartoons", "3d", "cgi", "render", "rendered",
    "rendering", "illustration", "drawing", "vector", "graphic", "graphics", "motion graphics",
    "character", "characters", "puppet", "mascot", "costume", "model", "claymation",
    "origami", "figure", "figurine", "statue", "sculpture", "clipart",
    # Toys, plush, fake/artificial items
    "toy", "toys", "plush", "stuffed", "rubber duck", "bath toy", "fake", "artificial",
    # AI generated / synthetic
    "ai generated", "synthetic",
    # Holiday / novelty / comical / dance themes
    "santa", "christmas", "xmas", "dancing", "dance", "fitness",
    "holiday", "festive", "decoration", "decorative", "ornament",
    # Domestic pets & non-birds
    "dog", "dogs", "puppy", "puppies", "cat", "cats", "kitten", "kittens", "pet", "pets",
    # Culinary / food
    "recipe", "roast", "cooked", "cooking", "meat", "dish",
}

# Hard-coded Pixabay clip IDs that are known cartoons/animations regardless of their tags.
BLOCKED_CLIP_IDS: set[int] = {
    385453,  # 3D yellow dancing duck with Santa hat
    385454,  # 3D green mallard duck with Santa hat
}

SCIENTIFIC_NAME_ALIASES = {
    # Ducks & Waterfowl
    "mallard": {"anas platyrhynchos", "mallard duck", "mallard", "wild duck", "drake"},
    "northern pintail": {"anas acuta", "northern pintail", "pintail duck"},
    "northern shoveler": {"anas clypeata", "northern shoveler", "shoveler duck"},
    "eurasian wigeon": {"mareca penelope", "eurasian wigeon", "wigeon duck"},
    "gadwall": {"mareca strepera", "gadwall", "gadwall duck"},
    "common pochard": {"aythya ferina", "common pochard", "pochard duck"},
    "red-crested pochard": {"netta rufina", "red-crested pochard"},
    "wood duck": {"aix sponsa", "wood duck", "carolina duck"},
    "mandarin duck": {"aix galericulata", "mandarin duck", "mandarin"},
    "common merganser": {"mergus merganser", "goosander", "merganser"},
    "common teal": {"anas crecca", "eurasian teal", "teal duck", "green winged teal"},
    "tufted duck": {"aythya fuligula", "tufted duck"},
    "garganey": {"spatula querquedula", "garganey"},
    "ruddy shelduck": {"tadorna ferruginea", "ruddy shelduck"},
    "common shelduck": {"tadorna tadorna", "common shelduck"},
    # Geese & Swans
    "canada goose": {"branta canadensis", "canada goose", "canadian goose"},
    "greylag goose": {"anser anser", "graylag goose", "greylag goose", "greylag"},
    "egyptian goose": {"alopochen aegyptiaca", "egyptian goose"},
    "black swan": {"cygnus atratus", "black swan"},
    "mute swan": {"cygnus olor", "mute swan", "white swan"},
    # Waterbirds & Waders
    "greater flamingo": {"phoenicopterus roseus", "greater flamingo"},
    "great white pelican": {"pelecanus onocrotalus", "white pelican", "great white pelican"},
    "dalmatian pelican": {"pelecanus crispus", "dalmatian pelican"},
    "white stork": {"ciconia ciconia", "white stork"},
    "black stork": {"ciconia nigra", "black stork"},
    "grey heron": {"ardea cinerea", "grey heron", "gray heron", "heron"},
    "great egret": {"ardea alba", "great egret", "white egret", "egret"},
    "common kingfisher": {"alcedo atthis", "kingfisher", "common kingfisher"},
    # Cormorants
    "common cormorant": {"phalacrocorax carbo", "great cormorant", "cormorant"},
    "great cormorant": {"phalacrocorax carbo", "great cormorant", "cormorant"},
    # Passerines
    "yellow wagtail": {"motacilla flava", "western yellow wagtail", "yellow wagtail"},
    "white wagtail": {"motacilla alba", "white wagtail"},
    "barn swallow": {"hirundo rustica", "barn swallow", "swallow"},
    "common starling": {"sturnus vulgaris", "european starling", "starling"},
}


class NoMatchingFootageError(RuntimeError):
    pass


def _best_file(hit: dict):
    videos = hit.get("videos") or {}
    for variant in ("medium", "small", "tiny", "large"):
        video_file = videos.get(variant)
        if video_file and video_file.get("url"):
            return video_file
    return None


def _normalize_words(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def _is_real_wildlife_video(hit: dict) -> bool:
    if hit.get("id") in BLOCKED_CLIP_IDS:
        return False
    video_type = str(hit.get("type", "")).strip().lower()
    if video_type and video_type != "film":
        return False
    if hit.get("isAiGenerated"):
        return False

    tags = hit.get("tags", "")
    if isinstance(tags, list):
        tags = ",".join(str(tag) for tag in tags)
    all_text = f"{tags} {hit.get('name', '')} {hit.get('description', '')}"
    normalized = f" {_normalize_words(all_text)} "
    if any(f" {tag} " in normalized for tag in EXCLUDED_TAGS):
        return False
    return True


def _matches_species(hit: dict, species: str) -> bool:
    if not _is_real_wildlife_video(hit):
        return False
    tags = hit.get("tags", "")
    if isinstance(tags, list):
        tags = ",".join(str(tag) for tag in tags)
    normalized_tags = f" {_normalize_words(str(tags))} "
    normalized_species = _normalize_words(species)
    aliases = {normalized_species}
    aliases.update(
        _normalize_words(alias)
        for alias in SCIENTIFIC_NAME_ALIASES.get(normalized_species, set())
    )
    scientific = scientific_name(species)
    if scientific:
        aliases.add(_normalize_words(scientific))
    return any(alias and f" {alias} " in normalized_tags for alias in aliases)


def _download_clip(url: str, dest: Path, attempts: int = 3) -> bool:
    for attempt in range(attempts):
        try:
            with requests.get(url, stream=True, timeout=(15, 120)) as response:
                response.raise_for_status()
                with dest.open("wb") as fh:
                    for chunk in response.iter_content(1 << 20):
                        if chunk:
                            fh.write(chunk)
            if dest.stat().st_size:
                return True
        except requests.RequestException:
            pass

        dest.unlink(missing_ok=True)
        if attempt + 1 < attempts:
            print(f"[footage] Download interrupted; retrying ({attempt + 1}/{attempts - 1}).")
            time.sleep(2 ** attempt)
    return False


def _retry_after_seconds(response: requests.Response, attempt: int) -> float:
    retry_after = response.headers.get("Retry-After")
    if retry_after:
        try:
            return max(0.0, float(retry_after))
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(retry_after)
                return max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
    return min(60.0 * (2 ** attempt), 300.0)


def _search_videos(term: str, key: str, order: str, retries: int = 3) -> dict:
    global _last_api_request_at

    cache_key = f"v{CACHE_VERSION}:{term.casefold()}:film:animals:200:{order}:safe"
    cache_name = hashlib.sha256(cache_key.encode("utf-8")).hexdigest() + ".json"
    cache_file = CACHE_DIR / cache_name
    try:
        if time.time() - cache_file.stat().st_mtime < CACHE_TTL:
            return json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pass

    for attempt in range(retries):
        try:
            wait = API_MIN_REQUEST_INTERVAL - (time.monotonic() - _last_api_request_at)
            if wait > 0:
                time.sleep(wait)
            _last_api_request_at = time.monotonic()
            response = requests.get(
                API,
                params={
                    "key": key,
                    "q": term,
                    "video_type": "film",
                    "category": "animals",
                    "per_page": 200,
                    "order": order,
                    "safesearch": "true",
                },
                timeout=30,
            )
            response.raise_for_status()
            data = response.json()
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(data), encoding="utf-8")
            return data
        except requests.RequestException as exc:
            response = exc.response
            if response is not None and response.status_code == 429:
                if attempt + 1 == retries:
                    raise RuntimeError(
                        "Pixabay API rate limit exceeded (HTTP 429) after "
                        f"{retries} attempts; retry after the quota resets."
                    ) from None
                delay = _retry_after_seconds(response, attempt)
                print(f"[footage] Pixabay rate limit reached; retrying in {delay:g}s.")
                time.sleep(delay)
                continue
            if attempt + 1 == retries:
                status = response.status_code if response is not None else "network error"
                raise RuntimeError(f"Pixabay video search failed ({status}); check PIXABAY_API_KEY and network access.") from None
            time.sleep(1.5 * (attempt + 1))


def fetch_clips(
    terms: list[str],
    workdir: Path,
    species: str,
    group: str = "",
    want: int = 12,
    clip_records: list[dict] | None = None,
) -> list[Path]:
    """Download authentic wildlife video clips strictly matching the topic species.

    Uses the database to prioritize never-before-used clips (then least-recently-used)
    so videos do not repeat the same footage across runs.
    NEVER downloads generic or unmatched birds. If no exact clips are found,
    raises NoMatchingFootageError so main.py tries the next topic.
    """
    key = os.getenv("PIXABAY_API_KEY", "").strip()
    if not key:
        raise RuntimeError("Set PIXABAY_API_KEY in your .env file before downloading footage.")

    candidates: list[dict] = []
    seen: set[int] = set()
    candidate_cap = max(want * 4, 48)

    def _unused_count() -> int:
        if not candidates:
            return 0
        usage = db.get_clip_usage([int(c["id"]) for c in candidates])
        return sum(1 for c in candidates if usage.get(int(c["id"]), (0, ""))[0] == 0)

    def collect(search_terms: list[str]) -> None:
        for order in ("popular", "latest"):
            for term in search_terms:
                for hit in _search_videos(term, key, order).get("hits", []):
                    video_id = hit.get("id")
                    if video_id is None or video_id in seen:
                        continue
                    if not _is_real_wildlife_video(hit):
                        continue
                    if not _matches_species(hit, species):
                        continue
                    video_file = _best_file(hit)
                    if not video_file:
                        continue
                    seen.add(video_id)
                    candidates.append({
                        "id": int(video_id),
                        "url": video_file["url"],
                        "duration": int(hit.get("duration") or 0),
                    })
                    if len(candidates) >= candidate_cap:
                        return
                # Stop querying more terms once we have plenty of fresh unused clips
                if len(candidates) >= want and _unused_count() >= want:
                    return

    collect(terms)

    if len(candidates) < MIN_SPECIES_CLIPS:
        raise NoMatchingFootageError(
            f"Pixabay returned only {len(candidates)} exact wildlife clips for {species!r}; "
            "at least one exact clip is required to avoid unmatched footage."
        )

    usage = db.get_clip_usage([c["id"] for c in candidates])
    ranked = sorted(
        candidates,
        key=lambda c: (
            usage.get(c["id"], (0, ""))[0],   # fewest times_used first (0 = never used)
            usage.get(c["id"], (0, ""))[1],   # oldest last_used_at first
            random.random(),                  # break ties randomly for visual variety
        ),
    )

    clips: list[Path] = []
    reused_count = 0
    for cand in ranked:
        if len(clips) >= want:
            break
        dest = workdir / f"clip_{len(clips):02d}.mp4"
        if _download_clip(cand["url"], dest):
            clips.append(dest)
            if usage.get(cand["id"], (0, ""))[0] > 0:
                reused_count += 1
            if clip_records is not None:
                clip_records.append(cand)

    if len(clips) < MIN_SPECIES_CLIPS:
        raise NoMatchingFootageError(
            f"Pixabay returned only {len(clips)} exact wildlife clips for {species!r}; "
            "at least one exact clip is required to avoid unmatched footage."
        )

    fresh_count = len(clips) - reused_count
    print(
        f"[footage] Collected {len(clips)} authentic clips matching {species!r} exclusively "
        f"({fresh_count} fresh, {reused_count} least-recently-used)."
    )
    return clips
