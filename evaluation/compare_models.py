"""Compares the candidate embedding models on this project's kind of text. Needs no database or queue.

Run with `just compare`. Models that are not downloaded yet are downloaded first.

The test sentences are small and hand-written, so treat the results as a guide, not a benchmark.
"""

import time
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Final

import numpy as np

from app.config import EMBEDDING_MODELS
from app.embedding import Embedder
from app.parsing import CompanyUpsert, parse_message

FEED: Final = Path(__file__).parent.parent / "data" / "feed.jsonl"
NEIGHBOURS: Final = 5

# The same business described in English and in Malay. Several are close to each other on purpose.
PAIRS: Final = (
    ("Bakery selling bread and cakes", "Kedai yang menjual roti dan kek"),
    ("Coffee shop serving drinks and light meals", "Kedai kopi yang menghidangkan minuman dan makanan ringan"),
    ("Catering for weddings and corporate events", "Katering untuk majlis perkahwinan dan acara korporat"),
    ("Road freight transport by lorry", "Pengangkutan barang melalui jalan raya menggunakan lori"),
    ("Warehousing and storage of goods", "Perkhidmatan gudang dan penyimpanan barang"),
    ("Courier and parcel delivery", "Perkhidmatan kurier dan penghantaran bungkusan"),
    ("Oil palm plantation", "Ladang kelapa sawit"),
    ("Poultry farming and egg production", "Penternakan ayam dan pengeluaran telur"),
    ("Fishing and seafood supply", "Perikanan dan pembekalan makanan laut"),
    ("Software development and technology consulting", "Pembangunan perisian dan perundingan teknologi"),
    ("Repair of computers and mobile phones", "Membaiki komputer dan telefon bimbit"),
    ("Accounting and tax services", "Perkhidmatan perakaunan dan percukaian"),
    ("Law firm providing legal advice", "Firma guaman yang memberi nasihat undang-undang"),
    ("Private kindergarten and childcare centre", "Tadika swasta dan pusat jagaan kanak-kanak"),
    ("Tuition centre for school students", "Pusat tuisyen untuk pelajar sekolah"),
    ("Construction of residential buildings", "Pembinaan bangunan kediaman"),
    ("Car repair and maintenance workshop", "Bengkel membaiki dan menyelenggara kereta"),
    ("Dental clinic", "Klinik pergigian"),
)

# For checking whether matches follow the business or only the place name. Per language: the word for "in", then
# businesses.
BUSINESSES: Final = {
    "English": (
        "in",
        (
            "Operating cafes and coffee shops",
            "Retail of mobile phones and accessories",
            "Trucking services for construction materials",
            "Poultry farming and egg production",
            "Management consulting for small businesses",
            "Software development for accounting",
        ),
    ),
    "Malay": (
        "di",
        (
            "Tadika swasta dan taska",
            "Hotel butik",
            "Perkhidmatan perakaunan dan cukai",
            "Kedai roti dan kek",
            "Bengkel membaiki kereta",
            "Ladang kelapa sawit",
        ),
    ),
}
PLACES: Final = ("Kuantan", "Ipoh", "Seremban", "Johor Bahru", "Kota Kinabalu", "Klang Valley")

# Takes texts and returns one normalised vector per row, so a dot product is the cosine similarity.
Embed = Callable[[list[str]], np.ndarray]


def feed_descriptions() -> dict[str, str]:
    """Each distinct description in the feed, with the industry most often given for it."""
    industries: defaultdict[str, Counter] = defaultdict(Counter)
    for line in FEED.read_bytes().split(b"\n"):
        message = parse_message(line)
        if isinstance(message, CompanyUpsert) and message.nature_of_business and message.industry:
            industries[message.nature_of_business][message.industry] += 1
    return {text: counts.most_common(1)[0][0] for text, counts in industries.items()}


def cross_language(embed: Embed) -> tuple[int, float]:
    """Finds each sentence's translation among all sentences of the other language, in both directions.

    Returns how many translations ranked first, and the mean reciprocal rank (1.0 when all rank first).
    """
    english = embed([pair[0] for pair in PAIRS])
    malay = embed([pair[1] for pair in PAIRS])
    similarity = english @ malay.T
    ranks = np.concatenate(
        [1 + (matrix > matrix.diagonal()[:, None]).sum(axis=1) for matrix in (similarity, similarity.T)]
    )
    return int((ranks == 1).sum()), float((1 / ranks).mean())


def industry_agreement(vectors: np.ndarray, industries: np.ndarray) -> float:
    """The share of each description's nearest other descriptions that are in the same industry."""
    similarity = vectors @ vectors.T
    np.fill_diagonal(similarity, -np.inf)
    nearest = np.argsort(-similarity, axis=1)[:, :NEIGHBOURS]
    return float((industries[nearest] == industries[:, None]).mean())


def business_over_place(embed: Embed, word: str, businesses: tuple[str, ...]) -> float:
    """How often the same business elsewhere is closer than a different business in the same place."""
    vectors = np.stack(
        [embed([f"{business} {word} {place}" for place in PLACES]) for business in businesses]
    )  # Indexed by business, then place.
    wins = []
    for b in range(len(businesses)):
        for p in range(len(PLACES)):
            query = vectors[b, p]
            same_business = np.delete(vectors[b], p, axis=0) @ query
            same_place = np.delete(vectors[:, p], b, axis=0) @ query
            wins.append(same_business[:, None] > same_place[None, :])
    return float(np.mean(wins))


def evaluate(model_key: str, descriptions: dict[str, str]) -> dict[str, str]:
    embedder = Embedder([model_key])

    def embed(texts: list[str]) -> np.ndarray:
        return np.stack([embedder.embed(text)[model_key] for text in texts])

    embed(["warm up"])  # The first call is slower, so it is not timed.
    start = time.perf_counter()
    vectors = embed(list(descriptions))  # One text at a time, as the consumer does.
    milliseconds = (time.perf_counter() - start) / len(descriptions) * 1000

    first, reciprocal_rank = cross_language(embed)
    places = {language: business_over_place(embed, *group) for language, group in BUSINESSES.items()}
    agreement = industry_agreement(vectors, np.array(list(descriptions.values())))
    return {
        "Dimensions": str(EMBEDDING_MODELS[model_key].dimensions),
        "Translations ranked first": f"{first} of {2 * len(PAIRS)}",
        "Mean reciprocal rank": f"{reciprocal_rank:.3f}",
        f"Same industry in top {NEIGHBOURS}": f"{agreement:.1%}",
        **{f"Business beats place ({language})": f"{share:.1%}" for language, share in places.items()},
        "Milliseconds per text": f"{milliseconds:.0f}",
    }


def main() -> None:
    descriptions = feed_descriptions()
    results = {key: evaluate(key, descriptions) for key in EMBEDDING_MODELS}

    print(f"\n{len(descriptions)} distinct descriptions from the feed\n")
    print("| Measure | " + " | ".join(results) + " |")
    print("|---" * (len(results) + 1) + "|")
    for measure in next(iter(results.values())):
        print(f"| {measure} | " + " | ".join(result[measure] for result in results.values()) + " |")


if __name__ == "__main__":
    main()
