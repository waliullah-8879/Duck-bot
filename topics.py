"""Topic pool + database-backed no-repeat rotation for migratory birds and waterfowl."""
import json
import os
from pathlib import Path
import random

import db

_DEFAULT_HISTORY = Path(__file__).parent / "history.json"
HISTORY = _DEFAULT_HISTORY

birds = [
    ("Ducks and waterfowl", [
        ("Mallard", "Anas platyrhynchos"),
        ("Northern Pintail", "Anas acuta"),
        ("Northern Shoveler", "Spatula clypeata"),
        ("Common Teal", "Anas crecca"),
        ("Eurasian Wigeon", "Mareca penelope"),
        ("Gadwall", "Mareca strepera"),
        ("Common Pochard", "Aythya ferina"),
        ("Red-crested Pochard", "Netta rufina"),
        ("Tufted Duck", "Aythya fuligula"),
        ("Garganey", "Spatula querquedula"),
        ("Ruddy Shelduck", "Tadorna ferruginea"),
        ("Bar-headed Goose", "Anser indicus"),
        ("Greylag Goose", "Anser anser"),
        ("Common Shelduck", "Tadorna tadorna"),
        ("Greater White-fronted Goose", "Anser albifrons"),
    ]),
    ("Cranes, flamingos and pelicans", [
        ("Common Crane", "Grus grus"),
        ("Demoiselle Crane", "Anthropoides virgo"),
        ("Houbara Bustard", "Chlamydotis macqueenii"),
        ("Greater Flamingo", "Phoenicopterus roseus"),
        ("Lesser Flamingo", "Phoeniconaias minor"),
        ("Great White Pelican", "Pelecanus onocrotalus"),
        ("Dalmatian Pelican", "Pelecanus crispus"),
    ]),
    ("Gulls, cormorants, storks and spoonbills", [
        ("Black-headed Gull", "Chroicocephalus ridibundus"),
        ("Brown-headed Gull", "Chroicocephalus brunnicephalus"),
        ("Common Cormorant", "Phalacrocorax carbo"),
        ("Great Cormorant", "Phalacrocorax carbo"),
        ("Eurasian Spoonbill", "Platalea leucorodia"),
        ("Black Stork", "Ciconia nigra"),
        ("White Stork", "Ciconia ciconia"),
        ("Osprey", "Pandion haliaetus"),
    ]),
    ("Shorebirds and waders", [
        ("Eurasian Curlew", "Numenius arquata"),
        ("Common Snipe", "Gallinago gallinago"),
        ("Little Stint", "Calidris minuta"),
        ("Green Sandpiper", "Tringa ochropus"),
        ("Wood Sandpiper", "Tringa glareola"),
        ("Common Greenshank", "Tringa nebularia"),
        ("Black-tailed Godwit", "Limosa limosa"),
        ("Kentish Plover", "Anarhynchus alexandrinus"),
    ]),
    ("Migratory songbirds", [
        ("Yellow Wagtail", "Motacilla flava"),
        ("White Wagtail", "Motacilla alba"),
        ("Barn Swallow", "Hirundo rustica"),
        ("Sand Martin", "Riparia riparia"),
        ("Bluethroat", "Luscinia svecica"),
        ("Common Starling", "Sturnus vulgaris"),
        ("Common Chiffchaff", "Phylloscopus collybita"),
    ]),
]

TOPICS = {category: [name for name, _ in species] for category, species in birds}
ORDER = [category for category, _ in birds]
SPECIES_SCIENTIFIC_NAMES = {
    name.casefold(): scientific_name
    for _, species in birds
    for name, scientific_name in species
}


def _species(topic: str) -> str:
    return topic.split(":", 1)[0].strip().casefold()


def scientific_name(species: str) -> str | None:
    return SPECIES_SCIENTIFIC_NAMES.get(_species(species))


def _species_category_map() -> dict[str, tuple[str, str]]:
    return {
        name.casefold(): (name, category)
        for category, species in birds
        for name, _ in species
    }


def _db_enabled() -> bool:
    default_db = Path(os.getenv("DUCKBOT_DB", str(Path(__file__).parent / "duckbot.db")))
    return HISTORY == _DEFAULT_HISTORY or db.DB_PATH != default_db


def _load():
    if HISTORY.exists():
        return json.loads(HISTORY.read_text(encoding="utf-8"))
    return {"used": [], "day": 0}


def _choose_least_recently_used(candidates: list[str], stats: dict[str, dict]) -> str:
    """Pick from candidates prioritizing lowest times_posted and oldest last_posted_at."""
    if not stats:
        return random.choice(candidates)

    def sort_key(topic: str) -> tuple[int, str]:
        row = stats.get(_species(topic)) or {}
        return (int(row.get("times_posted", 0)), row.get("last_posted_at") or "")

    best_key = min(sort_key(t) for t in candidates)
    tied = [t for t in candidates if sort_key(t) == best_key]
    return random.choice(tied)


def pick_topic(override: str | None = None, exclude_species=(), category_offset: int = 0):
    """Return an unused topic, optionally excluding species unavailable this run."""
    if override:
        return "custom", override
    h = _load()
    used = {_species(t) for t in h["used"]}
    excluded = {_species(t) for t in exclude_species}

    use_db = _db_enabled()
    cooldown: set[str] = set()
    stats: dict[str, dict] = {}
    if use_db:
        db.seed_from_history(h.get("used", []), _species_category_map())
        cooldown = db.get_cooldown_species()
        stats = db.get_species_stats()

    # Pass 1: Untried in current cycle, not excluded this run, and not in no-footage cooldown
    for offset in range(len(ORDER)):
        cat = ORDER[(h["day"] + category_offset + offset) % len(ORDER)]
        available = [
            t for t in TOPICS[cat]
            if _species(t) not in excluded and _species(t) not in cooldown
        ]
        pool = [t for t in available if _species(t) not in used]
        if pool:
            return cat, _choose_least_recently_used(pool, stats)

    # Pass 2: All remaining untried species are excluded or in cooldown; roll over across
    # non-excluded, non-cooldown species ordered by least-recently-posted in DB.
    available_pairs = [
        (cat, t)
        for offset in range(len(ORDER))
        for cat in [ORDER[(h["day"] + category_offset + offset) % len(ORDER)]]
        for t in TOPICS[cat]
        if _species(t) not in excluded and _species(t) not in cooldown
    ]
    if available_pairs:
        if use_db and stats:
            best_pair = min(
                available_pairs,
                key=lambda pair: (
                    int((stats.get(_species(pair[1])) or {}).get("times_posted", 0)),
                    (stats.get(_species(pair[1])) or {}).get("last_posted_at") or "",
                    random.random(),
                ),
            )
            return best_pair
        return random.choice(available_pairs)

    # Pass 3: Last resort (ignore cooldown, respect only current-run exclusions)
    fallback_pairs = [
        (cat, t)
        for offset in range(len(ORDER))
        for cat in [ORDER[(h["day"] + category_offset + offset) % len(ORDER)]]
        for t in TOPICS[cat]
        if _species(t) not in excluded
    ]
    if fallback_pairs:
        return random.choice(fallback_pairs)

    raise RuntimeError("No untried species remain for this run.")


def mark_used(topic: str, also_used=()):
    h = _load()
    used_species = {_species(item) for item in h["used"]}
    all_species = {_species(t) for topics in TOPICS.values() for t in topics}
    extra_species = {_species(item) for item in also_used}
    if all_species.issubset(used_species) or all_species.issubset(used_species | extra_species):
        h["used"] = []
        used_species.clear()
    for item in (*also_used, topic):
        if _species(item) not in used_species:
            h["used"].append(item)
            used_species.add(_species(item))
    h["day"] += 1
    HISTORY.write_text(json.dumps(h, indent=2), encoding="utf-8")
