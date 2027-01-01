"""Dependency-free search tokenization and synonym expansion helpers."""
from __future__ import annotations

import re
from typing import List, Set

_STOP_WORDS: Set[str] = {
    "a", "an", "the", "to", "for", "with", "in", "on", "of", "by", "at",
    "something", "anything", "thing", "item", "stuff", "object", "part",
    "that", "which", "used", "my", "i", "need", "find", "looking", "is",
    "it", "are", "do", "does", "can", "you", "me", "some", "get",
}

_PLAIN_SYNONYMS = {
    "cut": ["knife", "blade", "cutter", "scissors", "shear", "saw"],
    "cardboard": ["box", "utility", "cutter", "knife"],
    "tape": ["adhesive", "masking", "duct", "packing"],
    "light": ["led", "lamp", "flashlight", "bulb", "torch"],
    "power": ["battery", "charger", "converter", "supply", "usb", "adapter"],
    "wire": ["cable", "lead", "jumper", "cord", "harness"],
    "screw": ["bolt", "nut", "fastener", "driver"],
    "glue": ["adhesive", "epoxy", "cement", "tape"],
    "hot": ["heat", "rework", "solder", "thermal"],
    "charge": ["charger", "charging", "tp4056", "usb", "battery"],
}


def split_query_tokens(query: str) -> tuple[List[str], List[str]]:
    """Return (primary tokens typed by the user, synonym expansions)."""
    raw = [t.strip("-_.") for t in re.findall(r"[\w\-_.]+", query.lower())]
    raw = [t for t in raw if t]
    primary = [t for t in raw if t not in _STOP_WORDS and len(t) > 1]
    if not primary:
        primary = [t for t in raw if len(t) > 0]
    primary = list(dict.fromkeys(primary))
    seen: Set[str] = set(primary)
    synonyms: List[str] = []
    for tok in primary:
        for syn in _PLAIN_SYNONYMS.get(tok, ()):
            if syn not in seen:
                seen.add(syn)
                synonyms.append(syn)
    return primary, synonyms


def extract_meaningful_tokens(query: str) -> List[str]:
    primary, synonyms = split_query_tokens(query)
    return primary + synonyms
