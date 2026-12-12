"""Topic pool + simple no-repeat rotation for migratory birds and waterfowl."""
import json
from pathlib import Path
import random

HISTORY = Path(__file__).parent / "history.json"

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


def _load():
    if HISTORY.exists():
        return json.loads(HISTORY.read_text(encoding="utf-8"))
    return {"used": [], "day": 0}


def pick_topic(override: str | None = None, exclude_species=(), category_offset: int = 0):
    """Return an unused topic, optionally excluding species unavailable this run."""
    if override:
        return "custom", override
    h = _load()
    used = {_species(t) for t in h["used"]}
    excluded = {_species(t) for t in exclude_species}

    for offset in range(len(ORDER)):
        cat = ORDER[(h["day"] + category_offset + offset) % len(ORDER)]
        available = [t for t in TOPICS[cat] if _species(t) not in excluded]
        pool = [t for t in available if _species(t) not in used]
        if pool:
            return cat, random.choice(pool)

    all_species = {_species(t) for topics in TOPICS.values() for t in topics}
    available = [
        (cat, t)
        for offset in range(len(ORDER))
        for cat in [ORDER[(h["day"] + category_offset + offset) % len(ORDER)]]
        for t in TOPICS[cat]
        if _species(t) not in excluded
    ]
    if available and all_species.issubset(used):
        cat, topic = random.choice(available)
        return cat, topic

    raise RuntimeError("No untried species remain for this run.")


def mark_used(topic: str, also_used=()):
    h = _load()
    used_species = {_species(item) for item in h["used"]}
    all_species = {_species(t) for topics in TOPICS.values() for t in topics}
    if all_species.issubset(used_species):
        h["used"] = []
        used_species.clear()
    for item in (*also_used, topic):
        if _species(item) not in used_species:
            h["used"].append(item)
            used_species.add(_species(item))
    h["day"] += 1
    HISTORY.write_text(json.dumps(h, indent=2), encoding="utf-8")
