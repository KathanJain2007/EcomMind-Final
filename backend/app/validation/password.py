"""Password strength rules for new passwords (sign-up and password reset).

Kept rule-for-rule identical to src/lib/validation/password.ts, so the form
and the API give the same answer. A password is accepted when it:

1. is 10-128 characters long;
2. mixes at least three of: lowercase, UPPERCASE, numbers, symbols;
3. isn't a common password, even with digits/symbols added or letters swapped
   for look-alikes (P@ssw0rd123 counts as "password");
4. doesn't contain the person's name, Gmail username or business name;
5. avoids simple patterns: 4+ repeated characters (aaaa), runs (abcd, 1234,
   4321) or keyboard rows (qwer, asdf).

Existing accounts keep signing in with their old password; these rules apply
when a password is set.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

MIN_LENGTH = 10
MAX_LENGTH = 128

MESSAGES = {
    "too_short": f"Use at least {MIN_LENGTH} characters.",
    "too_long": f"Use at most {MAX_LENGTH} characters.",
    "variety": "Mix at least three of: lowercase, UPPERCASE, numbers and symbols.",
    "common": "This is a common password that's easy to guess.",
    "personal": "Don't use your name, Gmail username or business name in your password.",
    "pattern": "Avoid simple patterns like aaaa, abcd, 1234 or qwerty.",
}

# Bases of the most-used passwords; matched after look-alike swaps and with digits/symbols removed from the ends.
COMMON = {
    "password", "passw", "passwd", "qwerty", "qwertyuiop", "asdfgh", "asdfghjkl", "zxcvbnm", "letmein", "welcome", "admin",
    "administrator", "iloveyou", "monkey", "dragon", "master", "sunshine", "princess", "football", "cricket", "baseball",
    "shadow", "superman", "batman", "trustno", "whatever", "freedom", "starwars", "hello", "charlie", "secret", "login",
    "abc", "abcdef", "india", "bharat", "mumbai", "delhi", "bangalore", "bengaluru", "chennai", "kolkata", "hyderabad",
    "krishna", "ganesh", "jaishriram", "omsairam", "lovely", "sweety", "computer", "internet", "google", "gmail",
    "ecommind", "seller", "business", "shop", "store", "changeme", "default", "test", "testing", "guest", "user",
    "pokemon", "naruto", "liverpool", "chelsea", "arsenal", "manchester", "michael", "jordan", "jennifer",
}
LOOKALIKES = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s", "!": "i", "|": "l", "8": "b"})
KEYBOARD_ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm", "1234567890")
SEQUENCES = ("abcdefghijklmnopqrstuvwxyz", "0123456789")


@dataclass(frozen=True)
class PasswordCheck:
    ok: bool
    issues: list[str] = field(default_factory=list)
    score: int = 0  # 0 weak .. 4 strong, for the strength meter

    @property
    def message(self) -> str | None:
        return MESSAGES[self.issues[0]] if self.issues else None


def _classes(pw: str) -> int:
    return sum(bool(re.search(p, pw)) for p in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]"))


def _personal_tokens(name: str, email: str, business: str) -> set[str]:
    tokens: set[str] = set()
    for part in re.split(r"[^a-z0-9]+", name.lower()):
        if len(part) >= 3:
            tokens.add(part)
    local = email.lower().split("@", 1)[0].split("+", 1)[0]
    if len(local.replace(".", "")) >= 3:
        tokens.add(local.replace(".", ""))
    for part in re.split(r"[^a-z0-9]+", local):
        if len(part) >= 3:
            tokens.add(part)
    for part in re.split(r"[^a-z0-9]+", business.lower()):
        if len(part) >= 4:
            tokens.add(part)
    return tokens


def _has_pattern(pw: str) -> bool:
    low = pw.lower()
    if re.search(r"(.)\1{3,}", low):
        return True
    for i in range(len(low) - 3):
        chunk = low[i:i + 4]
        for seq in SEQUENCES + KEYBOARD_ROWS:
            if chunk in seq or chunk in seq[::-1]:
                return True
    return False


def _is_common(pw: str) -> bool:
    low = pw.lower()
    # Strip padding like "2024!" first, then undo look-alikes inside: "P@ssw0rd2024!" -> "p@ssw0rd" -> "password".
    core = re.sub(r"^[0-9\W_]+|[0-9\W_]+$", "", low).translate(LOOKALIKES)
    letters = re.sub(r"[^a-z]", "", low.translate(LOOKALIKES))
    return core in COMMON or letters in COMMON


def check_password(pw: str, *, name: str = "", email: str = "", business: str = "") -> PasswordCheck:
    issues: list[str] = []
    if len(pw) < MIN_LENGTH:
        issues.append("too_short")
    if len(pw) > MAX_LENGTH:
        issues.append("too_long")
    if _classes(pw) < 3:
        issues.append("variety")
    if _is_common(pw):
        issues.append("common")
    swapped = pw.lower().translate(LOOKALIKES)
    if any(t in pw.lower() or t in swapped for t in _personal_tokens(name, email, business)):
        issues.append("personal")
    if _has_pattern(pw):
        issues.append("pattern")
    score = 0
    if pw:
        score = min(4, (len(pw) >= MIN_LENGTH) + (len(pw) >= 14) + (_classes(pw) >= 3) + (_classes(pw) == 4))
        if issues:
            score = min(score, 1)
    return PasswordCheck(ok=not issues, issues=issues, score=score)
