"""Cheap keyword filters that run before any model call, so we only pay to score plausible jobs.

These are deliberately loose: the scoring model makes the real judgment (including
whether a "remote" role is actually open to someone where you live).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .profile import SearchPreferences

NON_US_TERMS = (
    "canada", "toronto", "vancouver", "montreal", "uk", "united kingdom", "london", "ireland", "dublin",
    "germany", "berlin", "france", "paris", "spain", "netherlands", "amsterdam", "poland", "portugal",
    "india", "bangalore", "bengaluru", "hyderabad", "singapore", "australia", "sydney", "japan", "tokyo",
    "brazil", "mexico", "argentina", "colombia", "emea", "apac", "latam", "europe", "israel", "tel aviv",
)
US_TERMS = ("us", "u.s.", "usa", "united states", "north america", "americas", "anywhere")


@dataclass
class FilterResult:
    keep: bool
    reason: str = ""


def _contains_word(text: str, term: str) -> bool:
    return re.search(rf"(?<![a-z]){re.escape(term)}(?![a-z])", text) is not None


def title_matches(title: str, prefs: SearchPreferences) -> FilterResult:
    lowered = title.lower()
    for term in prefs.title_exclude:
        if _contains_word(lowered, term.lower()):
            return FilterResult(False, f"title contains '{term}'")
    for term in prefs.title_include:
        if _contains_word(lowered, term.lower()):
            return FilterResult(True)
    return FilterResult(False, "title doesn't match any target keyword")


def location_matches(location: str, remote: bool, prefs: SearchPreferences) -> FilterResult:
    lowered = (location or "").lower()
    if any(_contains_word(lowered, term.lower()) for term in prefs.location_terms):
        return FilterResult(True)
    if prefs.allow_remote_us and (remote or "remote" in lowered):
        if any(_contains_word(lowered, term) for term in US_TERMS):
            return FilterResult(True)
        if any(_contains_word(lowered, term) for term in NON_US_TERMS):
            return FilterResult(False, "remote, but outside the US")
        # "Remote" with no country, or remote tied to a US city: let the model decide.
        return FilterResult(True)
    if not lowered.strip():
        return FilterResult(True)  # no location listed; the model will check the description
    return FilterResult(False, f"location '{location}' doesn't match your locations and isn't remote")


def company_allowed(company: str, prefs: SearchPreferences) -> bool:
    lowered = company.lower()
    return not any(excluded.lower() in lowered for excluded in prefs.exclude_companies)


def prefilter(job: dict[str, Any], prefs: SearchPreferences) -> FilterResult:
    if not company_allowed(job["company"], prefs):
        return FilterResult(False, "excluded company")
    title = title_matches(job["title"], prefs)
    if not title.keep:
        return title
    return location_matches(job.get("location") or "", bool(job.get("remote")), prefs)
