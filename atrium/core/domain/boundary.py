"""Boundary check — secrets and sensitive identifiers never enter brain data (REQ-008).

The write function runs `find_sensitive` on every free-text value of a command (str · markdown
fields, reasons, external reference ids, urls and labels) and refuses the command when it finds
anything. The patterns are shapes, not knowledge of any real value:

- `secret_token`: well-known API key and access token prefixes, and JSON web tokens
- `private_key`: a PEM private key block header
- `password`: a password written out (`password: …`, `비밀번호: …`) with a value that looks
  like one — printable ASCII, at least six long, with a digit or a symbol, not followed directly by
  a Korean particle (`AES-256으로`, `1Password에`; the copula `이다` · `입니다` does not count), and
  not a `v`-prefixed version number
- `card_number`: a payment card number — a known issuer prefix with that issuer's length, written
  in one run or in card groups (4-4-4-4, 4-4-4-4-3, 4-6-5, 4-6-4, one separator throughout), not
  touching other letters or digits, that passes the Luhn check. Full-width and other Unicode digits
  count as digits
- `ssn`: a US social security number written `AAA-GG-SSSS` with valid number ranges
- `bank_account`: an account, routing, IBAN or 계좌 label followed by the number — a date after
  the label (`checking 2026-11-23`) is not an account number
- `resident_registration_number`: a Korean resident (or foreigner) registration number
  `YYMMDD-GNNNNNN` — a real birth date, a gender and century digit from 1 to 8. Written with a
  hyphen and not touching other letters, digits or hyphens, it counts when its check digit is
  right; after a label (`주민등록번호`, `주민번호`, `외국인등록번호`, `RRN`) it counts with or
  without the hyphen and whatever its last digit, since numbers issued from October 2020 carry no
  check digit
- `passport_number`: a passport label (`여권`, `passport`) directly followed by a passport-shaped
  value — one or two letters and six to nine digits, the Korean `M123A4567` form, or nine digits.
  The same shape without the label is an order or ticket id, not a passport number
- `credential_pair`: an account written with its secret as `<user> / <secret>` (#114) — after an
  account label (`ID`, `Login ID`, `User ID`, `Username`, `아이디`, `로그인 아이디`, `ID/PW`, and
  the weaker `Login`, `User`, `Account`, `계정`, `로그인`), as `<domain>\\<user> / <secret>`, or as
  `<email> / <secret>`. The secret is one run of printable ASCII, at least six long, with a letter
  and a digit or a symbol other than `.` `-` `_`; a partly masked one (`abc****12!`) still counts.
  After a weaker label a separator (`:`, a table cell border, `은` · `는`) is needed, and only the
  stronger ID labels take a slash without spaces around it. Not a secret: a value with another `/`
  in it (a path), an email, a URL, a host name, a date or a version number
- `product_key`: a product or license key after its label (`product key`, `license key`,
  `activation key`, `제품 키`, `라이선스 키`) — hyphenated groups of four to eight letters and
  digits, or one run of at least sixteen, with a digit in it — and a `Product ID` written in the
  five-character groups 5-5-5-5 or 5-5-5-5-5. The same groups without a label are not refused

A finding names its kind only — never the matched text, so refusals and logs do not repeat it.
"""

import datetime as dt
import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum


class SensitiveKind(StrEnum):
    SECRET_TOKEN = "secret_token"
    PRIVATE_KEY = "private_key"
    PASSWORD = "password"
    CARD_NUMBER = "card_number"
    SSN = "ssn"
    BANK_ACCOUNT = "bank_account"
    RESIDENT_REGISTRATION_NUMBER = "resident_registration_number"
    PASSPORT_NUMBER = "passport_number"
    CREDENTIAL_PAIR = "credential_pair"
    PRODUCT_KEY = "product_key"


@dataclass(frozen=True, slots=True)
class Finding:
    kind: SensitiveKind


_SECRET_TOKEN = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"sk-(?:[a-z]+-)*[A-Za-z0-9_-]{20,}"  # API secret keys (`sk-…`, `sk-proj-…`)
    r"|(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}"  # payment provider secret keys
    r"|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"  # code host tokens
    r"|glpat-[A-Za-z0-9_-]{20,}"
    r"|xox[abposr]-[A-Za-z0-9-]{10,}"  # chat workspace tokens
    r"|(?:AKIA|ASIA)[0-9A-Z]{16}"  # cloud access key ids
    r"|AIza[0-9A-Za-z_-]{35}"  # cloud API keys
    r"|eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"  # JSON web tokens
    r")"
)
_PRIVATE_KEY = re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----")
# A label, a separator, then one run of printable ASCII that has a digit or a symbol in it and is
# at least six long — so "password: see the wiki" is a sentence, not a password. The value is ASCII
# only: Korean right after it is a particle ("암호는 AES-256으로"), which makes it a sentence too —
# unless it is the copula or one of its forms ("Hunter2!이다", "qwer1234입니다", "abc123!이에요",
# "Hunter2!이고", "…임"), which says what the value is.
_PASSWORD = re.compile(
    r"(?:\b(?:password|passwd|passcode|pwd)\b|비밀번호|비번|패스워드|암호)"
    r"\s*(?:[:=]|is|은|는|:)\s*"
    r"(?P<value>[!-~]+)",
    re.IGNORECASE,
)
_PASSWORD_MIN_LENGTH = 6
_PASSWORD_VALUE = re.compile(r"[0-9!@#$%^&*()_+=\[\]{};'\"\\|,<>/?~`-]")
_HANGUL_SYLLABLE = re.compile(r"[가-힣]")
_COPULA_FIRST_SYLLABLES = frozenset("이입예야임")
# A value that ends in an opening bracket or quote ("Hunter2!(임시)") is followed by a note, not by
# a particle.
_OPENING_PUNCTUATION = "([{<"
_TRAILING_PUNCTUATION = ".,;:!?)]"
# A version number written with a `v` (v3.34.0). Bare dotted numbers are not exempt: 1990.05.12 is a
# birthday, and a password can be one.
_VERSION = re.compile(r"[vV][0-9]+(?:\.[0-9]+){1,3}")
# A calendar date (2026-11-23, 2026.11.23, 2026/11/23, 11/23/2026) — after an account label it is a
# date, not an account number.
_DATE = re.compile(
    r"(?:(?:19|20)[0-9]{2}(?P<ymd>[-./ ])(?:0?[1-9]|1[0-2])(?P=ymd)(?:0?[1-9]|[12][0-9]|3[01])"
    r"|(?:0?[1-9]|1[0-2])(?P<mdy>[-./])(?:0?[1-9]|[12][0-9]|3[01])(?P=mdy)(?:19|20)[0-9]{2})"
    r"(?![0-9])"
)
# One run of digits, or card groups with one separator throughout. Letters, digits, hyphens or a
# decimal point on either side mean the digits are part of something else (an id, a UUID, a number).
_CARD_CANDIDATE = re.compile(
    r"(?<![A-Za-z0-9_-])(?<![0-9][.,])"
    r"(?:[0-9]{13,19}"
    r"|[0-9]{4}(?P<a>[ -])[0-9]{4}(?P=a)[0-9]{4}(?P=a)[0-9]{4}(?:(?P=a)[0-9]{3})?"
    r"|[0-9]{4}(?P<b>[ -])[0-9]{6}(?P=b)[0-9]{4,5})"
    r"(?![A-Za-z0-9_-])(?![.,][0-9])"
)
# Issuer prefix ranges (inclusive, compared on the first len(low) digits) and the card lengths that
# issuer uses — from the public IIN tables (ISO/IEC 7812). "9" is the national range, used by
# domestic-only cards (Korean 국내전용 cards among them).
_CARD_ISSUERS: tuple[tuple[str, str, frozenset[int]], ...] = (
    ("4", "4", frozenset({13, 16, 19})),  # Visa
    ("51", "55", frozenset({16})),  # Mastercard
    ("2221", "2720", frozenset({16})),  # Mastercard 2-series
    ("34", "34", frozenset({15})),  # American Express
    ("37", "37", frozenset({15})),
    ("6011", "6011", frozenset(range(16, 20))),  # Discover
    ("644", "649", frozenset(range(16, 20))),
    ("65", "65", frozenset(range(16, 20))),
    ("62", "62", frozenset(range(16, 20))),  # UnionPay
    ("3528", "3589", frozenset(range(16, 20))),  # JCB
    ("300", "305", frozenset({14})),  # Diners Club
    ("36", "36", frozenset({14, 16})),
    ("38", "39", frozenset({14, *range(16, 20)})),
    ("2200", "2204", frozenset(range(16, 20))),  # Mir
    ("5018", "5018", frozenset(range(13, 20))),  # Maestro
    ("5020", "5020", frozenset(range(13, 20))),
    ("5038", "5038", frozenset(range(13, 20))),
    ("5893", "5893", frozenset(range(13, 20))),
    ("6304", "6304", frozenset(range(13, 20))),
    ("6759", "6759", frozenset(range(13, 20))),
    ("6761", "6763", frozenset(range(13, 20))),
    ("9", "9", frozenset({16})),  # national (domestic-only) cards
)
_SSN = re.compile(r"(?<![\d-])(?P<area>\d{3})-(?P<group>\d{2})-(?P<serial>\d{4})(?![\d-])")
_SSN_AREA_INVALID = frozenset({"000", "666"})
_SSN_AREA_RESERVED_FIRST_DIGIT = "9"
_BANK_ACCOUNT = re.compile(
    r"(?:"
    r"\b(?:account|acct|routing|aba|checking|savings)\b\s*(?:number|no\.?|num|#)?\s*[:#]?\s*"
    r"(?P<number>\d[\d -]{4,}\d)"
    r"|\biban\b\s*:?\s*[A-Z]{2}\d{2}(?:\s?[A-Z0-9]){10,30}"
    r"|(?:계좌|입금\s*계좌|라우팅)\s*(?:번호)?\s*[:\uff1a]?\s*(?:[가-힣A-Za-z]+\s*)?"
    r"(?P<kr_number>\d[\d -]{6,}\d)"
    r")",
    re.IGNORECASE,
)
# A resident registration number: six birth-date digits, a hyphen, the gender and century digit and
# six more. Letters, digits, hyphens or a decimal point on either side mean it is part of something
# else (an id, a UUID, a longer number).
_RRN_DIGITS = r"(?P<birth>[0-9]{6})-?(?P<gender>[1-8])(?P<serial>[0-9]{6})"
_RRN_EDGE_BEFORE = r"(?<![A-Za-z0-9_-])(?<![0-9][.,])"
_RRN_EDGE_AFTER = r"(?![A-Za-z0-9_-])(?![.,][0-9])"
_RRN_HYPHENATED = re.compile(
    _RRN_EDGE_BEFORE
    + r"(?P<birth>[0-9]{6})-(?P<gender>[1-8])(?P<serial>[0-9]{6})"
    + _RRN_EDGE_AFTER
)
# A label, an optional separator or topic particle, then the number with or without its hyphen.
_LABEL_SEPARATOR = r"\s*(?:(?:[:=#]|is|은|는)\s*)?"
_RRN_LABELLED = re.compile(
    r"(?:주민\s*(?:등록\s*)?번호|주민등록|외국인\s*등록\s*번호|(?<![A-Za-z])RRN(?![A-Za-z])"
    r"|\bresident\s+registration(?:\s+(?:number|no\.?))?)"
    + _LABEL_SEPARATOR
    + _RRN_EDGE_BEFORE
    + _RRN_DIGITS
    + _RRN_EDGE_AFTER,
    re.IGNORECASE,
)
# The gender digit gives the century: 1, 2 and 5, 6 (foreigners) for births in the 1900s, 3, 4 and
# 7, 8 for births from 2000.
_RRN_CENTURY = {
    "1": 1900,
    "2": 1900,
    "3": 2000,
    "4": 2000,
    "5": 1900,
    "6": 1900,
    "7": 2000,
    "8": 2000,
}
_RRN_WEIGHTS = (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5)
_RRN_CHECK_MODULUS = 11
_RRN_CHECK_OFFSET = 11
# Foreigner registration numbers (5 to 8) were issued with their own check digit: 13 - sum mod 11.
_FOREIGNER_CHECK_OFFSET = 13
_FOREIGNER_GENDER_DIGITS = frozenset("5678")
# A passport label, then a passport-shaped value: letters and digits (most countries, the older
# Korean M12345678), the newer Korean letter-digits-letter-digits form, or nine digits (US).
_PASSPORT = re.compile(
    r"(?:여권(?:\s*번호)?|(?<![A-Za-z])passport(?:[\s_-]*(?:number|num|no\.?|id|#))?)"
    + _LABEL_SEPARATOR
    + r"(?<![A-Za-z0-9])(?:[A-Z]{1,2}[0-9]{6,9}|[A-Z][0-9]{3}[A-Z][0-9]{4}|[0-9]{9})"
    r"(?![A-Za-z0-9])",
    re.IGNORECASE,
)
# An account label, optionally written as a pair with the password word (`ID/PW`, `아이디/비번`),
# a separator (a table cell border counts), the user, a slash and the secret — which may carry its
# own password word (`ID: jdoe / PW: …`). The stronger labels name an id outright; the weaker ones
# (`user`, `account`, `login`, `계정`, `로그인`) also start sentences and paths, so after them a
# separator is needed (`user guide / docs2026` is prose), the slash must have spaces around it
# (`account: org/team-2` is a path) and the secret must carry a symbol (`계정: Google / Office365`
# names two products) unless a password word stands right before it (`계정: demo / PW: …`).
_STRONG_ACCOUNT_LABEL = (
    r"(?:(?:login|log-?in|user|account|로그인|사용자)[\s_-]*)?(?:id|아이디)|user[\s_-]?name"
)
_WEAK_ACCOUNT_LABEL = r"login|log-?in|user|account|계정|로그인"
_PASSWORD_WORD = r"pw|pwd|pass(?:word)?|passwd|비번|비밀번호|패스워드|암호"
_ACCOUNT_USER = r"[A-Za-z0-9][A-Za-z0-9._@+\\-]*"
_SECRET_VALUE = r"(?P<secret>[!-~]+)"
_CREDENTIAL_LABELLED = re.compile(
    r"(?<![A-Za-z0-9_])(?:(?P<strong>"
    + _STRONG_ACCOUNT_LABEL
    + r")|(?:"
    + _WEAK_ACCOUNT_LABEL
    + r"))(?:\s*/\s*(?P<pair>"
    + _PASSWORD_WORD
    + r"))?(?![A-Za-z0-9_])"
    r"\s*(?:(?P<separator>[:\uff1a|]|is|은|는)\s*)?"
    r"(?P<user>" + _ACCOUNT_USER + r")(?P<slash>\s*/\s*)"
    r"(?:(?P<inline>" + _PASSWORD_WORD + r")\s*[:\uff1a=]\s*)?" + _SECRET_VALUE,
    re.IGNORECASE,
)
# No label: a Windows domain account (`CORP\\jdoe`) or an email address, then a spaced slash.
_CREDENTIAL_UNLABELLED = re.compile(
    r"(?<![!-~])(?:[A-Za-z0-9][A-Za-z0-9.-]*\\[A-Za-z0-9._$-]+"
    r"|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})"
    r"\s+/\s+" + _SECRET_VALUE
)
_SECRET_MIN_LENGTH = 6
_SECRET_LETTER = re.compile(r"[A-Za-z]")
# A symbol that words and names do not carry (`.` `-` `_` do: e-mail, read_only). `*` is one, so a
# partly masked value carries it.
_SECRET_SYMBOLS = r"!@#$%^&*()+=\[\]{};:'\"\\|,<>?~`"
_SECRET_SYMBOL = re.compile("[" + _SECRET_SYMBOLS + "]")
# A digit or such a symbol.
_SECRET_MARK = re.compile("[0-9" + _SECRET_SYMBOLS + "]")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://|www\.", re.IGNORECASE)
_HOST_NAME = re.compile(r"(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}")
_DOTTED_VERSION = re.compile(r"[vV]?[0-9]+(?:\.[0-9]+){1,3}")
# Punctuation that closes a sentence, a bracket, a quote, a table cell or a Markdown code span.
_SECRET_TRAILING = ".,;:)]}>'\"|`"
# A product or license key label, then hyphenated groups or one long run with a digit in it; or a
# Product ID in the five-character groups that system uses. Checked on NFKC text, so a full-width
# colon after the label is a colon.
_PRODUCT_KEY = re.compile(
    r"(?:(?<![A-Za-z])(?:product|license|licence|activation|serial)[\s_-]*key"
    r"|제품\s*키|라이[선센]스\s*키|정품\s*키|시리얼\s*키)"
    + _LABEL_SEPARATOR
    + r"(?<![A-Za-z0-9-])(?P<key>[A-Za-z0-9]{4,8}(?:-[A-Za-z0-9]{4,8}){3,}|[A-Za-z0-9]{16,})"
    r"(?![A-Za-z0-9-])"
    r"|(?<![A-Za-z])product[\s_-]*id"
    + _LABEL_SEPARATOR
    + r"(?<![A-Za-z0-9-])(?P<product_id>[A-Za-z0-9]{5}(?:-[A-Za-z0-9]{5}){3,4})(?![A-Za-z0-9-])",
    re.IGNORECASE,
)
_KEY_DIGIT = re.compile(r"[0-9]")
_ACCOUNT_DIGITS = re.compile(r"\d[\d -]{4,}\d")
_DATE_SEPARATORS = " -"
_NON_ASCII_DIGIT = re.compile(r"(?![0-9])\d")


def luhn_valid(digits: str) -> bool:
    """The Luhn checksum used by payment card numbers."""
    total = 0
    for position, char in enumerate(reversed(digits)):
        value = int(char)
        if position % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def _known_issuer(digits: str) -> bool:
    """A real issuer uses this prefix with this many digits."""
    return any(
        low <= digits[: len(low)] <= high and len(digits) in lengths
        for low, high, lengths in _CARD_ISSUERS
    )


def _with_ascii_digits(text: str) -> str:
    """Full-width digits, separators and spaces (NFKC), and any other decimal digit, as ASCII."""
    text = unicodedata.normalize("NFKC", text)
    return _NON_ASCII_DIGIT.sub(lambda digit: str(unicodedata.decimal(digit.group())), text)


def _has_card_number(text: str) -> bool:
    for match in _CARD_CANDIDATE.finditer(_with_ascii_digits(text)):
        digits = re.sub(r"[ -]", "", match.group())
        if _known_issuer(digits) and luhn_valid(digits):
            return True
    return False


def _has_ssn(text: str) -> bool:
    for match in _SSN.finditer(text):
        area, group, serial = match["area"], match["group"], match["serial"]
        if area in _SSN_AREA_INVALID or area.startswith(_SSN_AREA_RESERVED_FIRST_DIGIT):
            continue
        if group != "00" and serial != "0000":
            return True
    return False


def _particle_follows(text: str, value: str, end: int) -> bool:
    """A Korean particle other than the copula is attached to the value ending at `end`."""
    if value.endswith(tuple(_OPENING_PUNCTUATION)):
        return False
    syllable = _HANGUL_SYLLABLE.match(text, end)
    return syllable is not None and syllable.group() not in _COPULA_FIRST_SYLLABLES


def _has_password(text: str) -> bool:
    for match in _PASSWORD.finditer(text):
        value = match["value"]
        if len(value) < _PASSWORD_MIN_LENGTH or _PASSWORD_VALUE.search(value) is None:
            continue
        if _particle_follows(text, value, match.end()):
            continue
        if _VERSION.fullmatch(value.rstrip(_TRAILING_PUNCTUATION)) is not None:
            continue
        return True
    return False


def _is_date_run(number: str) -> bool:
    """`number` is one or more dates, with nothing account-shaped left after them."""
    position, dates = 0, 0
    while (date := _DATE.match(number, position)) is not None:
        position, dates = date.end(), dates + 1
        while position < len(number) and number[position] in _DATE_SEPARATORS:
            position += 1
    return dates > 0 and _ACCOUNT_DIGITS.fullmatch(number, position) is None


def _has_bank_account(text: str) -> bool:
    for match in _BANK_ACCOUNT.finditer(text):
        number = match["number"] or match["kr_number"]
        if number is not None and _is_date_run(number):
            continue
        return True
    return False


def _birth_date_valid(birth: str, gender: str) -> bool:
    """`birth` (YYMMDD) is a real date in the century the gender digit gives."""
    year = _RRN_CENTURY[gender] + int(birth[:2])
    try:
        dt.date(year, int(birth[2:4]), int(birth[4:6]))
    except ValueError:
        return False
    return True


def _rrn_check_digit_valid(digits: str) -> bool:
    """The last digit is the check digit of the twelve before it (either form for foreigners)."""
    total = sum(int(digit) * weight for digit, weight in zip(digits, _RRN_WEIGHTS, strict=False))
    offsets = [_RRN_CHECK_OFFSET]
    if digits[6] in _FOREIGNER_GENDER_DIGITS:
        offsets.append(_FOREIGNER_CHECK_OFFSET)
    remainder = total % _RRN_CHECK_MODULUS
    return any((offset - remainder) % 10 == int(digits[12]) for offset in offsets)


def _has_resident_registration_number(text: str) -> bool:
    text = _with_ascii_digits(text)
    for match in _RRN_LABELLED.finditer(text):
        if _birth_date_valid(match["birth"], match["gender"]):
            return True
    for match in _RRN_HYPHENATED.finditer(text):
        digits = match["birth"] + match["gender"] + match["serial"]
        if _birth_date_valid(match["birth"], match["gender"]) and _rrn_check_digit_valid(digits):
            return True
    return False


def _has_passport_number(text: str) -> bool:
    return _PASSPORT.search(_with_ascii_digits(text)) is not None


def _secret_like(value: str, *, needs_symbol: bool = False) -> bool:
    """`value` reads as a password (or a partly masked one), not a word, path, address or date.

    With `needs_symbol`, letters and digits alone are not enough: `Office365` is a product name.
    """
    value = value.rstrip(_SECRET_TRAILING)
    if len(value) < _SECRET_MIN_LENGTH or "/" in value:
        return False
    mark = _SECRET_SYMBOL if needs_symbol else _SECRET_MARK
    if _SECRET_LETTER.search(value) is None or mark.search(value) is None:
        return False
    return not (
        _EMAIL.fullmatch(value)
        or _URL.match(value)
        or _HOST_NAME.fullmatch(value)
        or _DOTTED_VERSION.fullmatch(value)
        or _DATE.fullmatch(value)
    )


def _has_credential_pair(text: str) -> bool:
    for match in _CREDENTIAL_LABELLED.finditer(text):
        weak = match["strong"] is None and match["pair"] is None
        if weak and match["separator"] is None:
            continue
        if match["slash"] == "/" and (weak or _HOST_NAME.fullmatch(match["user"]) is not None):
            continue
        # A password word right before the value is as strong as the `ID/PW` pair form.
        needs_symbol = weak and match["inline"] is None
        if _secret_like(match["secret"], needs_symbol=needs_symbol):
            return True
    return any(_secret_like(match["secret"]) for match in _CREDENTIAL_UNLABELLED.finditer(text))


def _has_product_key(text: str) -> bool:
    for match in _PRODUCT_KEY.finditer(_with_ascii_digits(text)):
        key = match["key"]
        if key is None:
            return True
        if _KEY_DIGIT.search(key) is not None and _SECRET_LETTER.search(key) is not None:
            return True
    return False


def find_sensitive(text: str) -> list[Finding]:
    """Every kind of sensitive value found in `text`, in a fixed order, each kind at most once."""
    checks = (
        (SensitiveKind.PRIVATE_KEY, _PRIVATE_KEY.search(text) is not None),
        (SensitiveKind.SECRET_TOKEN, _SECRET_TOKEN.search(text) is not None),
        (SensitiveKind.PASSWORD, _has_password(text)),
        (SensitiveKind.BANK_ACCOUNT, _has_bank_account(text)),
        (SensitiveKind.CARD_NUMBER, _has_card_number(text)),
        (SensitiveKind.SSN, _has_ssn(text)),
        (SensitiveKind.RESIDENT_REGISTRATION_NUMBER, _has_resident_registration_number(text)),
        (SensitiveKind.PASSPORT_NUMBER, _has_passport_number(text)),
        (SensitiveKind.CREDENTIAL_PAIR, _has_credential_pair(text)),
        (SensitiveKind.PRODUCT_KEY, _has_product_key(text)),
    )
    return [Finding(kind) for kind, found in checks if found]
