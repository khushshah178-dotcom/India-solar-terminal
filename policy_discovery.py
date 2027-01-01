"""
Automated Primary-Source Policy Discovery Scanner (v1.8)
Monitors free Google News RSS scoped to PIB / MNRE / solar / BESS / VGF / ALMM.
Filters out hiring ads, tenders & routine noise and classifies candidates as:
  - NEW_SCHEME (brand-new Cabinet / MNRE scheme not yet in policy_events.json)
  - MILESTONE (material extension / pause / enforcement / hike on an existing scheme)
"""

from __future__ import annotations

import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any

import requests

DISCOVERY_QUERIES = [
    'site:pib.gov.in (MNRE OR "PM-Surya Ghar" OR "PM-KUSUM" OR ALMM OR "solar" OR BESS OR VGF)',
    '(MNRE OR "Union Cabinet") (solar OR BESS OR "energy storage" OR "floating solar" OR "Green Energy Corridor" OR ALMM) (approved OR scheme OR extension OR pause OR mandate)',
]

NOISE_WORDS = [
    "engagement of", "walk-in", "recruitment", "vacancy", "project engineer",
    "research associate", "consultant", "tender", "corrigendum", "e-tender",
    "expression of interest", "advertisement for", "short-term contract",
]

MATERIAL_WORDS = [
    "approved", "cabinet", "scheme", "outlay", "crore", "extension", "extended",
    "pause", "paused", "halted", "no blanket extension", "mandatory", "enforced",
    "waiver", "duty", "tariff", "gst", "vgf", "pli", "almm list",
]


def _is_noise(title: str) -> bool:
    tl = (title or "").lower()
    return any(nw in tl for nw in NOISE_WORDS)


def _is_material(title: str) -> bool:
    tl = (title or "").lower()
    return any(mw in tl for mw in MATERIAL_WORDS)


def _match_existing_scheme(title: str, existing_events: list[dict[str, Any]]) -> str | None:
    tl = (title or "").lower()
    rules = [
        ("surya ghar", "PM-Surya Ghar: Muft Bijli Yojana"),
        ("list-iii", "ALMM List-III (Ingots & Wafers)"),
        ("ingot", "ALMM List-III (Ingots & Wafers)"),
        ("list-ii", "ALMM List-II (Solar Cells) Mandatory"),
        ("list-i ", "ALMM List-I (Modules) Domestic Mandate"),
        ("kusum", "PM-KUSUM (Components A, B & C)"),
        ("surya sarovar", "Pradhan Mantri Surya Sarovar Yojana (PM-SSY)"),
        ("floating solar", "Pradhan Mantri Surya Sarovar Yojana (PM-SSY)"),
        ("92 gwh", "Grid-Scale Energy Storage VGF Scheme (92 GWh)"),
        ("gec-iii", "Green Energy Corridor Phase-III (GEC-III)"),
        ("green energy corridor", "Green Energy Corridor Phase-III (GEC-III)"),
        ("janman", "PM JANMAN & DA-JGUA Solar Power Scheme"),
        ("da-jgua", "PM JANMAN & DA-JGUA Solar Power Scheme"),
        ("pli", "PLI Tranche-II (Integrated + Cell-Module + Module)"),
        ("ists", "ISTS Transmission Charge Waiver (Co-located BESS)"),
        ("bcd", "BCD + AIDC Restructure (Modules 40%, Cells 27.5%)"),
    ]
    existing_titles = {str(e.get("title", "")).strip() for e in existing_events}
    for kw, target in rules:
        if kw in tl and target in existing_titles:
            return target
    return None


def scan_policy_announcements(
    existing_events: list[dict[str, Any]],
    window: str = "30d",
    max_per_query: int = 12,
) -> list[dict[str, Any]]:
    """Fetches deduplicated, noise-filtered PIB/MNRE announcements ready for Tab 8 review."""
    seen_titles: set[str] = set()
    items: list[dict[str, Any]] = []

    for q in DISCOVERY_QUERIES:
        encoded = urllib.parse.quote_plus(f"{q} when:{window}")
        url = f"https://news.google.com/rss/search?q={encoded}&hl=en-IN&gl=IN&ceid=IN:en"
        try:
            r = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code != 200:
                continue
            root = ET.fromstring(r.content)
        except Exception:
            continue

        for elem in root.findall("./channel/item")[:max_per_query]:
            title = (elem.findtext("title") or "").strip()
            link = (elem.findtext("link") or "").strip()
            pub = (elem.findtext("pubDate") or "").strip()
            norm = re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()[:90]
            if not title or norm in seen_titles or _is_noise(title):
                continue
            seen_titles.add(norm)

            matched_scheme = _match_existing_scheme(title, existing_events)
            mat = _is_material(title)
            pub_iso = ""
            try:
                from email.utils import parsedate_to_datetime
                pub_iso = parsedate_to_datetime(pub).strftime("%Y-%m-%d")
            except Exception:
                pub_iso = datetime.utcnow().strftime("%Y-%m-%d")

            items.append(
                {
                    "title": title,
                    "url": link,
                    "date": pub_iso,
                    "classification": "MILESTONE" if matched_scheme else "NEW_SCHEME",
                    "matched_scheme": matched_scheme or "",
                    "is_material": mat,
                }
            )

    items.sort(key=lambda x: (not x["is_material"], x["date"]), reverse=False)
    items.sort(key=lambda x: x["date"], reverse=True)
    return items[:25]
