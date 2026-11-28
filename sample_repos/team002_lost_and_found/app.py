"""ReclaimHub Lost & Found backend module."""
from dataclasses import dataclass, asdict
from typing import List


@dataclass
class LostFoundItem:
    item_id: int
    status: str
    title: str
    category: str
    location: str


ITEMS: List[LostFoundItem] = [
    LostFoundItem(1, "lost", "Silver USB-C Hub", "electronics", "Lecture Hall B"),
    LostFoundItem(2, "found", "Campus Library Card", "documents", "Student Center"),
]


def search_items(query: str = "", category: str = "all") -> list[dict]:
    q = query.strip().lower()
    results = []
    for item in ITEMS:
        if category != "all" and item.category != category:
            continue
        if q and q not in item.title.lower() and q not in item.location.lower():
            continue
        results.append(asdict(item))
    return results
