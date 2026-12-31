from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class HabitSpec:
    canonical_item: str
    category: str
    default_unit: str


EXPENSE_CATEGORY_KEYWORDS: dict[str, str] = {
    # Transport
    "auto": "transport",
    "rickshaw": "transport",
    "cab": "transport",
    "taxi": "transport",
    "uber": "transport",
    "ola": "transport",
    "rapido": "transport",
    "metro": "transport",
    "train": "transport",
    "bus": "transport",
    "flight": "transport",
    "petrol": "transport",
    "diesel": "transport",
    "fuel": "transport",
    "gas": "transport",
    "parking": "transport",
    "toll": "transport",
    # Food & Drinks
    "coffee": "food",
    "chai": "food",
    "tea": "food",
    "latte": "food",
    "breakfast": "food",
    "lunch": "food",
    "dinner": "food",
    "snacks": "food",
    "snack": "food",
    "meal": "food",
    "pizza": "food",
    "burger": "food",
    "biryani": "food",
    "dosa": "food",
    "thali": "food",
    "salad": "food",
    "sandwich": "food",
    "dessert": "food",
    "icecream": "food",
    "swiggy": "food",
    "zomato": "food",
    "restaurant": "food",
    "cafe": "food",
    "drinks": "food",
    "beer": "food",
    "juice": "food",
    # Groceries
    "groceries": "groceries",
    "grocery": "groceries",
    "blinkit": "groceries",
    "zepto": "groceries",
    "instamart": "groceries",
    "bigbasket": "groceries",
    "milk": "groceries",
    "fruits": "groceries",
    "veggies": "groceries",
    "vegetables": "groceries",
    "bread": "groceries",
    "eggs": "groceries",
    "waterbottle": "groceries",
    # Bills & Utilities
    "rent": "bills",
    "wifi": "bills",
    "internet": "bills",
    "broadband": "bills",
    "electricity": "bills",
    "power": "bills",
    "phone": "bills",
    "recharge": "bills",
    "mobile": "bills",
    "cylinder": "bills",
    "maid": "bills",
    "waterbill": "bills",
    "subscription": "bills",
    # Shopping & Personal
    "amazon": "shopping",
    "flipkart": "shopping",
    "clothes": "shopping",
    "shoes": "shopping",
    "shirt": "shopping",
    "book": "shopping",
    "books": "shopping",
    "gift": "shopping",
    "haircut": "personal",
    "salon": "personal",
    "laundry": "personal",
    "skincare": "personal",
    # Health
    "medicine": "health",
    "medicines": "health",
    "meds": "health",
    "pharmacy": "health",
    "doctor": "health",
    "dentist": "health",
    "checkup": "health",
    "protein": "health",
    "supplements": "health",
    # Entertainment
    "movie": "entertainment",
    "movies": "entertainment",
    "cinema": "entertainment",
    "netflix": "entertainment",
    "spotify": "entertainment",
    "concert": "entertainment",
    "games": "entertainment",
    "game": "entertainment",
}

HABIT_SPECS: dict[str, HabitSpec] = {
    # Fitness & Movement
    "gym": HabitSpec("gym", "fitness", "min"),
    "workout": HabitSpec("workout", "fitness", "min"),
    "exercise": HabitSpec("exercise", "fitness", "min"),
    "lift": HabitSpec("lift", "fitness", "min"),
    "lifting": HabitSpec("lift", "fitness", "min"),
    "cardio": HabitSpec("cardio", "fitness", "min"),
    "run": HabitSpec("run", "fitness", "min"),
    "ran": HabitSpec("run", "fitness", "min"),
    "running": HabitSpec("run", "fitness", "min"),
    "jog": HabitSpec("jog", "fitness", "min"),
    "walk": HabitSpec("walk", "fitness", "steps"),
    "walked": HabitSpec("walk", "fitness", "steps"),
    "walking": HabitSpec("walk", "fitness", "steps"),
    "steps": HabitSpec("walk", "fitness", "steps"),
    "cycle": HabitSpec("cycle", "fitness", "km"),
    "cycling": HabitSpec("cycle", "fitness", "km"),
    "swim": HabitSpec("swim", "fitness", "min"),
    "swimming": HabitSpec("swim", "fitness", "min"),
    "yoga": HabitSpec("yoga", "fitness", "min"),
    "stretch": HabitSpec("stretch", "fitness", "min"),
    "stretching": HabitSpec("stretch", "fitness", "min"),
    "mobility": HabitSpec("mobility", "fitness", "min"),
    "pushups": HabitSpec("pushups", "fitness", "reps"),
    "pushup": HabitSpec("pushups", "fitness", "reps"),
    "pullups": HabitSpec("pullups", "fitness", "reps"),
    "squats": HabitSpec("squats", "fitness", "reps"),
    "plank": HabitSpec("plank", "fitness", "sec"),
    # Mindfulness
    "meditate": HabitSpec("meditate", "mindfulness", "min"),
    "meditated": HabitSpec("meditate", "mindfulness", "min"),
    "meditation": HabitSpec("meditate", "mindfulness", "min"),
    "breathwork": HabitSpec("breathwork", "mindfulness", "min"),
    "journal": HabitSpec("journal", "mindfulness", "count"),
    "journaled": HabitSpec("journal", "mindfulness", "count"),
    "journaling": HabitSpec("journal", "mindfulness", "min"),
    "gratitude": HabitSpec("gratitude", "mindfulness", "count"),
    # Learning & Focus
    "read": HabitSpec("read", "reading", "pages"),
    "reading": HabitSpec("read", "reading", "min"),
    "study": HabitSpec("study", "learning", "min"),
    "studied": HabitSpec("study", "learning", "min"),
    "code": HabitSpec("code", "learning", "min"),
    "coding": HabitSpec("code", "learning", "min"),
    "practice": HabitSpec("practice", "learning", "min"),
    "duolingo": HabitSpec("duolingo", "learning", "min"),
    # Health & Recovery
    "water": HabitSpec("water", "hydration", "glasses"),
    "hydrate": HabitSpec("water", "hydration", "glasses"),
    "sleep": HabitSpec("sleep", "recovery", "hrs"),
    "slept": HabitSpec("sleep", "recovery", "hrs"),
    "nap": HabitSpec("nap", "recovery", "min"),
    "cold shower": HabitSpec("cold shower", "recovery", "count"),
    "no sugar": HabitSpec("no sugar", "nutrition", "count"),
    "no junk": HabitSpec("no junk", "nutrition", "count"),
    "vitamins": HabitSpec("vitamins", "health", "count"),
    "floss": HabitSpec("floss", "health", "count"),
    "flossed": HabitSpec("floss", "health", "count"),
    "skincare": HabitSpec("skincare", "health", "count"),
}


def infer_expense_category(item_text: str) -> tuple[str, bool]:
    """Infer an expense category from item words. Returns (category, is_known)."""
    normalized = item_text.lower().strip()
    if normalized in EXPENSE_CATEGORY_KEYWORDS:
        return EXPENSE_CATEGORY_KEYWORDS[normalized], True

    tokens = [t.strip(".,!?:;()[]{}") for t in normalized.split()]
    for token in tokens:
        if token in EXPENSE_CATEGORY_KEYWORDS:
            return EXPENSE_CATEGORY_KEYWORDS[token], True

    return "other", False


def lookup_habit_spec(item_text: str) -> HabitSpec | None:
    """Lookup habit metadata from an item phrase."""
    normalized = item_text.lower().strip()
    if normalized in HABIT_SPECS:
        return HABIT_SPECS[normalized]

    tokens = [t.strip(".,!?:;()[]{}") for t in normalized.split()]
    for token in tokens:
        if token in HABIT_SPECS:
            return HABIT_SPECS[token]

    return None
