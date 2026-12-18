"""Live India scrape targets, verified against the real BookMyShow and District payloads.

BMS_REGIONS: BookMyShow `regionCode` values that returned venues for Avengers: Doomsday
             (ET00439706) on 2026-12-18. Value = fallback state when a venue address
             doesn't name a state.
DISTRICT_CITIES: District city slugs whose Avengers: Doomsday page returned HTTP 200.
"""

from __future__ import annotations

import re

BMS_REGIONS: dict[str, str] = {
    "MUMBAI": "Maharashtra",
    "PUNE": "Maharashtra",
    "NCR": "Delhi NCR",
    "BANG": "Karnataka",
    "HYD": "Telangana",
    "CHEN": "Tamil Nadu",
    "KOLK": "West Bengal",
    "AHD": "Gujarat",
    "CHD": "Chandigarh",
    "KOCH": "Kerala",
    "JAIP": "Rajasthan",
    "LUCK": "Uttar Pradesh",
    "VIJA": "Andhra Pradesh",
    "PATN": "Bihar",
    "BHUB": "Odisha",
}

DISTRICT_CITIES: list[str] = [
    "ahmedabad", "amritsar", "aurangabad", "bengaluru", "bhopal", "bhubaneswar",
    "chandigarh", "chennai", "coimbatore", "dehradun", "faridabad", "ghaziabad",
    "goa", "guwahati", "hyderabad", "indore", "jaipur", "jalandhar", "kochi",
    "kolhapur", "kolkata", "kozhikode", "lucknow", "ludhiana", "madurai", "mohali",
    "mumbai", "mysuru", "nagpur", "nashik", "new-delhi", "noida", "patna",
    "puducherry", "pune", "raipur", "rajkot", "ranchi", "siliguri", "surat",
    "thiruvananthapuram", "thrissur", "trichy", "vadodara", "vijayawada",
]

# Canonical state names used across the tracker.
INDIAN_STATES_AND_UTS: list[str] = [
    "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh", "Goa",
    "Gujarat", "Haryana", "Himachal Pradesh", "Jharkhand", "Karnataka", "Kerala",
    "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya", "Mizoram", "Nagaland",
    "Odisha", "Punjab", "Rajasthan", "Sikkim", "Tamil Nadu", "Telangana", "Tripura",
    "Uttar Pradesh", "Uttarakhand", "West Bengal", "Delhi NCR", "Chandigarh",
    "Jammu & Kashmir", "Puducherry", "Ladakh", "Andaman & Nicobar",
    "Dadra & Nagar Haveli and Daman & Diu", "Lakshadweep",
]

# City / district names that imply a state (checked before the state names themselves).
CITY_TO_STATE_ALIASES: dict[str, str] = {
    "delhi": "Delhi NCR",
    "new delhi": "Delhi NCR",
    "gurugram": "Haryana",
    "gurgaon": "Haryana",
    "faridabad": "Haryana",
    "panchkula": "Haryana",
    "noida": "Uttar Pradesh",
    "ghaziabad": "Uttar Pradesh",
    "mohali": "Punjab",
    "navi mumbai": "Maharashtra",
    "thane": "Maharashtra",
}

_ALIAS_PATTERNS = [
    (re.compile(rf"\b{re.escape(k)}\b", re.IGNORECASE), v)
    for k, v in sorted(CITY_TO_STATE_ALIASES.items(), key=lambda kv: -len(kv[0]))
]
_STATE_PATTERNS = [
    (re.compile(rf"\b{re.escape(s)}\b", re.IGNORECASE), s)
    for s in sorted(INDIAN_STATES_AND_UTS, key=lambda s: -len(s))
]


def infer_state(text: str, default: str = "Unknown") -> str:
    """Infer an Indian state/UT from a free-text address or venue string."""
    if not text:
        return default
    for pattern, state in _ALIAS_PATTERNS:
        if pattern.search(text):
            return state
    for pattern, state in _STATE_PATTERNS:
        if pattern.search(text):
            return state
    return default
