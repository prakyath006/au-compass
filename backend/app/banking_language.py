"""Conservative terminology normalisation for local planning and assessment."""

import re


_TERMINOLOGY = (
    (r"औसत मासिक बैलेंस|मासिक औसत शेष|मासिक औसत बैलेंस", "monthly average balance"),
    (r"शहरी शाखा|अरबन शाखा", "urban branch"),
    (r"कोर शाखा", "core branch"),
    (r"ग्रामीण शाखा", "rural branch"),
    (r"\bmonthly-payout\b", "monthly payout"),
    (r"\bquarterly-payout\b", "quarterly payout"),
    (r"एफ\.?\s*डी|सावधि जमा", "fixed deposit"),
    (r"साल\s+(?:का|की)|वर्ष\s+(?:का|की)|\bsaal\s+(?:ka|ki)\b", "years old"),
    (r"पात्र\s*(?:हूँ|हूं|है)|(?:प्रकाशित )?शर्तें पूरी", "qualify"),
    (r"\beligible\s+(?:hoon|hun|hu)|\bconditions\s+meet\b", "qualify"),
    (r"ब्याज\s+दर|सालाना\s+दर|वार्षिक\s+दर", "interest rate"),
    (r"कितना ब्याज|ब्याज मिलेगा", "how much interest"),
    (r"घरेलू", "domestic"),
    (r"रिटेल|खुदरा", "retail"),
    (r"वरिष्ठ नागरिक", "senior citizen"),
    (r"पे[\-– ]?आउट|pay[\- ]?out", "payout"),
    (r"अंतरालों|अंतराल", "intervals"),
    (r"महीन[ेा]|मास", "months"),
    (r"\bmahine\b", "months"),
    (r"दिन|\bdin\b", "days"),
    (r"ब्याज|\bbyaj\b", "interest"),
    (r"\bbhej(?:na|ne)?\b", "transfer"),
)


def normalize_banking_language(query: str) -> str:
    for pattern, replacement in _TERMINOLOGY:
        query = re.sub(pattern, lambda match: f" {replacement} ", query, flags=re.IGNORECASE)
    return " ".join(query.split())
