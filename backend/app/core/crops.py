"""Crop listing reference data.

Districts are the 36 states/UT names' *lower-level* units used during the
India-first pilot; the list below covers major agricultural districts and is
kept as a plain constant so it can move to a table when the catalogue grows.
"""

from enum import StrEnum


class CropGrade(StrEnum):
    A = "A"
    B = "B"
    C = "C"


class ListingStatus(StrEnum):
    ACTIVE = "active"
    CLOSED = "closed"


# Canonical (lowercase) crop slugs accepted by the API.
SUPPORTED_CROPS: frozenset[str] = frozenset(
    {
        "onion",
        "tomato",
        "potato",
        "wheat",
        "rice",
        "paddy",
        "maize",
        "soybean",
        "cotton",
        "sugarcane",
        "groundnut",
        "mustard",
        "gram",
        "tur",
        "moong",
        "urad",
        "jowar",
        "bajra",
        "ragi",
        "banana",
        "mango",
        "grapes",
        "pomegranate",
        "chilli",
        "turmeric",
        "ginger",
        "garlic",
        "cabbage",
        "cauliflower",
        "brinjal",
        "okra",
        "cucumber",
        "carrot",
        "peas",
        "coriander",
        "cumin",
    }
)

# Districts with significant crop production in the pilot states.
SUPPORTED_DISTRICTS: frozenset[str] = frozenset(
    {
        # Maharashtra
        "nashik", "pune", "ahmednagar", "solapur", "jalgaon", "kolhapur",
        "sangli", "satara", "aurangabad", "latur", "nanded", "amravati",
        "akola", "buldhana", "wardha", "nagpur", "yavatmal", "dhule",
        # Karnataka
        "bengaluru rural", "belagavi", "dharwad", "gadag", "kolar",
        "chitradurga", "davanagere", "ballari", "kalaburagi", "mysuru",
        "mandya", "hassan", "tumakuru", "vijayapura", "raichur",
        # Madhya Pradesh
        "indore", "ujjain", "dewas", "sehore", "vidisha", "bhopal",
        "sagar", "jabalpur", "chhindwara", "betul", "hoshangabad", "neemuch",
        # Gujarat
        "rajkot", "junagadh", "amreli", "bhavnagar", "vadodara", "anand",
        "mehsana", "banaskantha", "sabarkantha", "kheda", "gandhinagar",
        # Uttar Pradesh
        "lucknow", "kanpur nagar", "agra", "aligarh", "meerut", "bareilly",
        "moradabad", "gorakhpur", "varanasi", "prayagraj", "mathura",
        "bulandshahr", "muzaffarnagar", "saharanpur", "sitapur", "hardoi",
        # Punjab
        "ludhiana", "amritsar", "jalandhar", "patiala", "bathinda",
        "firozpur", "sangrur", "moga", "barnala", "faridkot",
        # Haryana
        "hisar", "karnal", "rohtak", "sonipat", "panipat", "sirsa",
        "bhiwani", "jind", "kaithal", "kurukshetra", "fatehabad",
        # Rajasthan
        "jaipur", "jodhpur", "kota", "bikaner", "sriganganagar", "alwar",
        "bharatpur", "sikar", "nagaur", "pali", "chittorgarh",
        # Andhra Pradesh / Telangana
        "guntur", "krishna", "kurnool", "prakasam", "west godavari",
        "east godavari", "nellore", "chittoor", "warangal", "karimnagar",
        "nizamabad", "medak", "khammam", "nalgonda",
        # Tamil Nadu / Kerala
        "coimbatore", "erode", "salem", "thanjavur", "tiruchirappalli",
        "madurai", "dindigul", "namakkal", "nilgiris", "thrissur",
        "palakkad", "malappuram", "kottayam", "alappuzha",
        # West Bengal / Bihar / Odisha
        "nadia", "murshidabad", "bardhaman", "hooghly", "birbhum",
        "patna", "gaya", "nalanda", "muzaffarpur", "bhagalpur", "darbhanga",
        "cuttack", "khordha", "ganjam", "sambalpur", "baleshwar",
    }
)


def normalize_crop(value: str) -> str:
    return " ".join(value.strip().lower().split())


def normalize_district(value: str) -> str:
    return " ".join(value.strip().lower().split())
