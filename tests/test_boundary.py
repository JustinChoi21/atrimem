"""Boundary check (REQ-008) — at least ten synthetic samples per kind, and no false alarms.

Every sample is made up. Token-shaped samples are assembled at run time from harmless pieces so no
string in this file looks like a credential to a secret scanner, and resident registration numbers
get their check digit at run time from an obviously made-up birth date and serial. The random
samples come from a fixed seed, so every run checks the same strings.
"""

import datetime as dt
import random
import time
import uuid
from collections.abc import Callable

import pytest

from atrium.core.domain.boundary import SensitiveKind, find_sensitive, luhn_valid

_RRN_WEIGHTS = (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5)


def _kinds(text: str) -> set[SensitiveKind]:
    return {finding.kind for finding in find_sensitive(text)}


def _check_digit(first_twelve: str, offset: int = 11) -> str:
    total = sum(
        int(digit) * weight for digit, weight in zip(first_twelve, _RRN_WEIGHTS, strict=True)
    )
    return str((offset - total % 11) % 10)


def _rrn(birth: str, rest: str, *, offset: int = 11, separator: str = "-") -> str:
    """A made-up registration number: `birth` (YYMMDD), the six digits after it, its check digit."""
    return f"{birth}{separator}{rest}{_check_digit(birth + rest, offset)}"


def _wrong_check(birth: str, rest: str) -> str:
    """The same number with a check digit that does not fit (for either check digit form)."""
    right = {_check_digit(birth + rest), _check_digit(birth + rest, 13)}
    wrong = next(digit for digit in "0123456789" if digit not in right)
    return f"{birth}-{rest}{wrong}"


def _full_width(text: str) -> str:
    """The same text in full-width digits, hyphens and spaces, as East Asian keyboards type it."""
    return text.translate({ord(c): ord(c) + 0xFEE0 for c in "0123456789-"} | {ord(" "): 0x3000})


_ALNUM = "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0"
_UPPER = "Q7R8S9T0U1V2W3X4"

SECRET_TOKENS = [
    "s" + "k-" + _ALNUM[:32],
    "my key is s" + "k-proj-" + _ALNUM,
    "s" + "k_live_" + _ALNUM[:24],
    "r" + "k_test_" + _ALNUM[:24],
    "token gh" + "p_" + _ALNUM[:36],
    "github" + "_pat_" + _ALNUM + "_x",
    "gl" + "pat-" + _ALNUM[:20],
    "xo" + "xb-" + "1234567890-" + _ALNUM[:12],
    "AK" + "IA" + _UPPER,
    "AI" + "za" + _ALNUM[:35],
    "Bearer ey" + "J" + _ALNUM[:12] + ".ey" + "J" + _ALNUM[:16] + "." + _ALNUM[:20],
]

_DASHES = "-" * 5
PRIVATE_KEYS = [
    f"{_DASHES}BEGIN {kind}PRIVATE KEY{_DASHES}\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASC"
    for kind in ("", "RSA ", "EC ", "DSA ", "OPENSSH ", "ENCRYPTED ")
] + [
    f"키 붙여넣기: {_DASHES}BEGIN RSA PRIVATE KEY{_DASHES}",
    f"{_DASHES}BEGIN PGP PRIVATE KEY BLOCK{_DASHES}",
    f"see below\n\n{_DASHES}BEGIN OPENSSH PRIVATE KEY{_DASHES}\nb3BlbnNzaC1rZXk",
    f"> {_DASHES}BEGIN EC PRIVATE KEY{_DASHES}",
]

PASSWORDS = [
    "password: Hunter2-Sample!",
    "Password = s3cr3tPass",
    "pwd: abc12345",
    "passcode: 908172",
    "passwd=Tr0ub4dor&3",
    "The password is Spring2026!",
    "비밀번호: qwer1234!",
    "비번은 sample#2026",
    "패스워드: Example!9",
    "암호: zx12cv34",
    "서버 비밀번호 = Admin@2026",
    "비밀번호: Abc123!@ (지난주 변경)",
    "password is v2-Secret.9",
    # Review of #90 — the copula, a note in brackets, a quoted value and a birthday are passwords.
    "비밀번호는 Hunter2!이다",
    "비밀번호는 qwer1234입니다",
    "비번은 abc123!이에요",
    "password: Hunter2!이고 아이디는 x",
    "비밀번호: Hunter2!(임시)",
    "비밀번호 : 'Hunter2!'이다",
    "비밀번호: 1990.05.12",
    "비밀번호: 31.12.1990",
    "password: 2026/11/23.",
]

CARD_NUMBERS = [
    "4111111111111111",
    "card 4012 8888 8888 1881",
    "5555-5555-5555-4444",
    "5105105105105100",
    "Amex 378282246310005",
    "371449635398431",
    "6011111111111117",
    "카드번호 3530 1113 3330 0000",
    "4242424242424242 exp 12/30",
    "6011000990139424",
    "Amex 3782 822463 10005",
    "Diners 3056 930902 5904",
    "30569309025904",
    "4111 1111 1111 1111 003",
    "4111111111111111003",
    "국내전용 카드 9410-1234-5678-9002",
    "카드번호4111111111111111로 결제",
    "Diners 38520000023237",
    _full_width("4111 1111 1111 1111"),
    _full_width("카드 4111111111111111"),
    _full_width("4111-1111-1111-1111"),
    "\u0664" + "\u0661" * 15,  # Arabic-Indic digits for 4111111111111111
]

SSNS = [
    "SSN 123-45-6789",
    "234-56-7890",
    "ssn: 345-67-8901",
    "456-78-9012",
    "567-89-0123",
    "078-05-1120",
    "주민번호 대신 SSN 219-09-9999",
    "512-34-5678 on the W-9",
    "665-12-3456",
    "001-01-0001",
]

RESIDENT_REGISTRATION_NUMBERS = [
    _rrn("900101", "100000"),
    f"주민등록번호: {_rrn('850315', '212345')}",
    f"고객 {_rrn('000229', '300000')} 확인",  # 2000 is a leap year
    f"RRN {_rrn('011231', '412345')}",
    f"외국인등록번호 {_rrn('950505', '512345', offset=13)}",
    f"외국인 {_rrn('950505', '612345')}",
    f"{_rrn('050607', '712345', offset=13)} 등록",
    _full_width(_rrn("770707", "100000")),
    # Labelled: no hyphen, or a number issued from October 2020 that carries no check digit.
    f"주민번호 {_rrn('900101', '100000', separator='')}",
    "주민등록번호: 211231-4000000",
    "주민번호는 201001-3000001",
    "resident registration number: 991212-2000000",
    "주민 번호 : 880808-1111111",
    "외국인등록번호: 211231-8000000",
]

PASSPORT_NUMBERS = [
    "passport no. M00000000",
    "여권번호: M12345678",
    "여권 번호는 M123A4567",
    "Passport number is X00000001",
    "passport: AB1234567",
    "passportId: AB1234567",
    "passport_no=C0000000",
    "여권 S00000000 만료 2030-01-01",
    "passport 000000001",
    "PASSPORT # Z9999999",
    "여권M00000000",
]

BANK_ACCOUNTS = [
    "account number 123456789",
    "Acct #: 000123456789",
    "routing number 021000021",
    "ABA 011000015",
    "checking account 4455667788",
    "savings no. 12345678",
    "IBAN DE89370400440532013000",
    "IBAN: GB29 NWBK 6016 1331 9268 19",
    "계좌번호: 110-123-456789",
    "입금 계좌 국민 123456-01-234567",
    "계좌 우리 1002-123-456789",
    "라우팅 번호 021000021",
    "account 2026-11-23 0123456789",
    "계좌번호 2012-11-123456",
]

# Issue #114 — an account written with its secret. Every account, domain and secret is made up.
CREDENTIAL_PAIRS = [
    "Example Portal Login ID: jdoe / Sample#2026 | Example Mail ID: jdoe2 / Fake!pass9",
    "ID: sample-user / Hunter2-Sample",
    "User ID: demo01 / Example!42",
    "Username: test.user / Sample2026x",
    "아이디: test01 / Fake!pass9",
    "로그인 아이디는 sample_user / Example#77",
    "아이디: test01/Fake!pass9",
    "ID/PW: demo / Sample#2026",
    "아이디/비번: user01/sample1234!",
    "ID: jdoe / PW: Fake!pass9",
    "| Login ID | jdoe / Fake!pass9 |",
    "계정: sample-user / Hunter2#Sample",
    "account: demo / Spring2026!",
    "user: demo / abc****12!",  # a partly masked secret next to an account still counts
    # Issue #142 — after a weaker label a symbol is enough; a stronger label takes letters + digits.
    "account: demo / qw!r1234",
    "계정: demo / ab**cd12",
    "ID: demo / qwer1234",
    "아이디: demo / qwer1234",
    "`ID: demo / qwer1234`",
    # A password word right before the value is as strong as the `ID/PW` pair form.
    "계정: demo / PW: qwer1234",
    "account: demo / password=qwer1234",
    "로그인: demo / 비번: qwer1234",
    "user: demo / 비밀번호: qwer1234",
    "jdoe@example.com / abc****12! (jdoe) / 192.0.2.10",
    "test.user@example.org / Sample#2026",
    "EXAMPLE\\jdoe / Fake!pass9",
    "corp.example.com\\sample_user / Sample2026x",
]

PRODUCT_KEYS = [
    "Product Key: ABCDE-12345-FGHIJ-67890-KLMNO",
    "product key AAAAA-11111-BBBBB-22222-CCCCC",
    "License key: AB12-CD34-EF56-GH78",
    "licence-key = SAMPLE-1234-ABCD-5678",
    "activation key: 1A2B3C4D-5E6F7A8B-9C0D1E2F-3A4B5C6D",
    "serial key ab12cd34ef56gh78ij90",
    "제품 키: ABCDE-12345-FGHIJ-67890-KLMNO",
    "제품키 AAAAA-11111-BBBBB-22222-CCCCC",
    "라이선스 키는 AB12-CD34-EF56-GH78",
    "라이센스 키: SAMPLE1234ABCD5678",
    "Product ID: 00000-00000-00000-AA000",
    "Product ID\t00000-00000-00000-AA000",
    "product id 12345-ABCDE-12345-ABCDE-12345",
]

NORMAL_TEXT = [
    "Meeting on 2026-11-18 at 10:30 about the renewal.",
    "Call 010-1234-5678 after lunch.",
    "Phone +1 512-555-0100 (front desk).",
    "Invoice INV-2026-0042 total $1,234.56 is due Friday.",
    "Version 3.34.0 adds the trigram tokenizer.",
    "Order 1234567890 shipped yesterday.",
    "고객사에서 회의록을 보내 주기로 했다.",
    "비밀번호는 각자 비밀번호 관리자에 둔다.",
    "Reset your password: see the wiki page.",
    "Our account manager will follow up next week.",
    "We moved the routing table to the new router.",
    "Savings of 20% this quarter on software.",
    "계좌 정보는 재무 담당에게 물어보세요.",
    "Use the sk-learn notes in the data folder.",
    "AKIA is the prefix our scanner looks for; no key here.",
    "Ticket ABC-123-45 is about the login page.",
    "신규고객 3곳, 계약 갱신 2건, 회의 4회.",
    "Budget 2026: 12,000 USD for contractors.",
    "The PRIVATE KEY section of the runbook explains rotation.",
    "Password rules: at least twelve characters.",
    # Issue #87 — shapes the old rules flagged. Each digit sample passes the Luhn check.
    "Order 263-6457224-6439742 shipped",
    "id 20250413071405",
    "id 20221215070940171",
    "at 1682431488000",
    "2021-12-17 2022-11-21",
    "90934068-5740-46e8-9350-7d5d8c108cc3",
    "운송장 057212429919189",
    "암호는 AES-256으로",
    "비밀번호는 2026-11-23에 바꿨다",
    "password: 1Password에 저장",
    "비밀번호는 v2.1.0에서 바뀐 규칙을 따른다.",
    "password: v2.1.0",
    "계좌 이체 2026-11-23 완료",
    "checking 2026-11-23",
    "account 2026-11-23 review",
    # Issue #100 — dates, phone numbers, UUID digit runs and ids that look like the new kinds.
    "생일 1990-01-01, 입사 2026-11-24",
    "회의 2026.11.24 (화) 10:00",
    "기한 261124-1200",
    "Call 010-1234-5678 or 02-123-4567.",
    "+82 10-1234-5678",
    "번호 010 1234 5678",
    "90101234-5678-9012-3456-789012345678",
    "ref 12345678-1234-1234-1234-123456789012",
    "Order A12345678 shipped",
    "Ticket M12345678 is about the login page.",
    "booking AB1234567 confirmed",
    "Invoice M123A4567",
    "session s1234567890",
    "build 20261124-1234567",
    "id 900101-12345678",
    "ref x900101-1234567",
    "ref 900101-1234567-2",
    f"lot {_wrong_check('900101', '100000')}",
    "주민번호 900230-1234567",  # February 30
    "주민번호 900101-9000000",  # 9 is not a gender and century digit here
    "주민등록번호 앞자리만: 900101",
    "여권 사진 두 장 준비",
    "passport photo A1234567",
    "Passport renewal is due 2030-01-01.",
    "여권 만료일 20300101",
    "We use passport.js for login.",
    # Issue #114 — prose about accounts, paths, dates, ratios, code, URLs and versions.
    "ID / PW는 Bitwarden에",
    "ID / PW: 각자 관리",
    "아이디/비밀번호 확인 필요",
    "계정 아이디/비밀번호는 담당자에게 받는다.",
    "로그인 ID와 비밀번호를 다시 확인해 주세요 / 내일까지",
    "2026/11/25",
    "기한 2026/11/25 / 2026/12/01",
    "src/app / tests",
    "user: src/app2024",
    "account: org/team-2",
    "ID: example.com/user01",
    "login: https://example.com/login2 for the staff",
    "3 / 4",
    "ID 3 / 4",
    "비율은 3 / 4 정도",
    "user = total / count2",
    "ratio = user_id / page_size2",
    "user guide / docs2026",
    "ID: me / you",
    "ID: 2026/11/25",
    "a@example.com / b@example.org",
    "a@example.com / example.org",
    "a@example.com / v1.2.3",
    "a@example.com / 2026-11-25",
    "see https://example.com/a/b1 / docs",
    "C:\\Users\\jdoe / backup2026",
    "Version 3.34.0 / 3.35.1",
    "user: v1.2.3 / v1.3.0",
    "서울 / 부산 / 대구 출장",
    "계정 2개 / 3개 남음",
    "license key: read-only-mode-flag",
    "license key: 2026-11-25",
    "product key: see the vault",
    "Product ID 1234 is out of stock.",
    "device id 90934068-5740-46e8-9350-7d5d8c108cc3",
    "ABCDE-12345-FGHIJ-67890-KLMNO",
    # Issue #142 — product pairs after a weaker label: letters and digits alone are not a secret.
    "계정: Google / Office365",
    "account: Adobe / Photoshop2024",
    "login: Slack / Teams365",
    "로그인: Naver / Line2",
    "| Account | Microsoft / Office365 |",
    "user는 Apple / iCloud2025 사용",
    "로그에 `계정: Google / Office365` 줄이 남았다",
]


@pytest.mark.parametrize(
    ("samples", "kind"),
    [
        (SECRET_TOKENS, SensitiveKind.SECRET_TOKEN),
        (PRIVATE_KEYS, SensitiveKind.PRIVATE_KEY),
        (PASSWORDS, SensitiveKind.PASSWORD),
        (CARD_NUMBERS, SensitiveKind.CARD_NUMBER),
        (SSNS, SensitiveKind.SSN),
        (BANK_ACCOUNTS, SensitiveKind.BANK_ACCOUNT),
        (RESIDENT_REGISTRATION_NUMBERS, SensitiveKind.RESIDENT_REGISTRATION_NUMBER),
        (PASSPORT_NUMBERS, SensitiveKind.PASSPORT_NUMBER),
        (CREDENTIAL_PAIRS, SensitiveKind.CREDENTIAL_PAIR),
        (PRODUCT_KEYS, SensitiveKind.PRODUCT_KEY),
    ],
)
def test_each_kind_is_found_in_at_least_ten_samples(
    samples: list[str], kind: SensitiveKind
) -> None:
    assert len(samples) >= 10
    missed = [sample for sample in samples if kind not in _kinds(sample)]
    assert not missed, f"{kind.value} not found in: {missed}"


def test_normal_sentences_raise_no_alarm() -> None:
    assert len(NORMAL_TEXT) >= 10
    flagged = {text: _kinds(text) for text in NORMAL_TEXT if _kinds(text)}
    assert not flagged


def test_card_number_must_pass_luhn() -> None:
    assert luhn_valid("4111111111111111")
    assert not luhn_valid("4111111111111112")
    assert SensitiveKind.CARD_NUMBER not in _kinds("4111 1111 1111 1112")


def test_card_number_needs_thirteen_to_nineteen_digits() -> None:
    assert SensitiveKind.CARD_NUMBER not in _kinds("424242424242")  # 12 digits
    assert SensitiveKind.CARD_NUMBER not in _kinds("42424242424242424242")  # 20 digits


@pytest.mark.parametrize(
    "text", ["000-12-3456", "666-12-3456", "912-34-5678", "123-00-4567", "123-45-0000"]
)
def test_impossible_ssn_numbers_are_not_flagged(text: str) -> None:
    assert SensitiveKind.SSN not in _kinds(text)


def test_findings_never_carry_the_matched_text() -> None:
    findings = find_sensitive("SSN 123-45-6789 and card 4111111111111111")
    assert [f.kind for f in findings] == [SensitiveKind.CARD_NUMBER, SensitiveKind.SSN]
    assert all("123" not in repr(f) for f in findings)


def test_identity_number_findings_name_the_kind_only() -> None:
    number = _rrn("900101", "100000")
    findings = find_sensitive(f"주민번호 {number}, 여권번호 M00000000")
    assert [f.kind for f in findings] == [
        SensitiveKind.RESIDENT_REGISTRATION_NUMBER,
        SensitiveKind.PASSPORT_NUMBER,
    ]
    assert all(number[:6] not in repr(f) and "M00000000" not in repr(f) for f in findings)


def test_credential_findings_name_the_kind_only() -> None:
    findings = find_sensitive("ID: jdoe / Fake!pass9 · product key ABCDE-12345-FGHIJ-67890-KLMNO")
    assert [f.kind for f in findings] == [SensitiveKind.CREDENTIAL_PAIR, SensitiveKind.PRODUCT_KEY]
    assert all("jdoe" not in repr(f) and "ABCDE" not in repr(f) for f in findings)


@pytest.mark.parametrize(
    "text",
    [
        "user guide / docs2026",  # a weaker label needs a separator
        "account: org/team-2",  # and a slash with spaces around it
        "ID: example.com/user01",  # a host name before an unspaced slash is a URL path
        "ID: jdoe / sample",  # no digit or symbol
        "ID: jdoe / Ab1!",  # shorter than six
        "ID: jdoe / sample/path1",  # another slash: a path
        "계정: demo / Hunter2-Sample",  # after a weaker label, `-` is not a symbol
        "account: demo / qwer1234",  # and letters and digits alone are not a secret
    ],
)
def test_a_credential_pair_needs_a_label_a_separator_and_a_secret_shaped_value(text: str) -> None:
    assert SensitiveKind.CREDENTIAL_PAIR not in _kinds(text)


def test_a_product_key_needs_its_label() -> None:
    key = "ABCDE-12345-FGHIJ-67890-KLMNO"
    assert SensitiveKind.PRODUCT_KEY not in _kinds(f"ref {key}")
    assert SensitiveKind.PRODUCT_KEY in _kinds(f"product key {key}")
    assert SensitiveKind.PRODUCT_KEY not in _kinds("Product ID: 1234-5678-9012-3456")


def test_an_unlabelled_registration_number_needs_its_check_digit() -> None:
    assert SensitiveKind.RESIDENT_REGISTRATION_NUMBER in _kinds(_rrn("900101", "100000"))
    assert SensitiveKind.RESIDENT_REGISTRATION_NUMBER not in _kinds(
        _wrong_check("900101", "100000")
    )
    labelled = f"주민번호 {_wrong_check('900101', '100000')}"
    assert SensitiveKind.RESIDENT_REGISTRATION_NUMBER in _kinds(labelled)


def test_an_unlabelled_registration_number_needs_its_hyphen() -> None:
    bare = _rrn("900101", "100000", separator="")
    assert SensitiveKind.RESIDENT_REGISTRATION_NUMBER not in _kinds(f"at {bare}")
    assert SensitiveKind.RESIDENT_REGISTRATION_NUMBER in _kinds(f"주민등록번호 {bare}")


@pytest.mark.parametrize(
    "text",
    [
        "1234567812345670",  # passes Luhn, but no issuer starts with 1
        "3782822463100003",  # American Express prefix with 16 digits
        "2026112314000000",  # no issuer uses 2026
        "4111 1111-1111 1111",  # separators change midway
        "4111 111111 111111",  # not a card grouping
        "A4111111111111111",
        "4111111111111111x",
        "ID-4111111111111111",
        "4111111111111111-01",
        "0.4111111111111111",
    ],
)
def test_card_number_needs_issuer_length_grouping_and_clear_edges(text: str) -> None:
    assert SensitiveKind.CARD_NUMBER not in _kinds(text)


_SEED = 87
_SAMPLES_PER_SHAPE = 10_000


def _digits(rng: random.Random, count: int) -> str:
    return "".join(rng.choice("0123456789") for _ in range(count))


def _moment(rng: random.Random) -> dt.datetime:
    return dt.datetime(2015, 1, 1) + dt.timedelta(seconds=rng.randrange(20 * 365 * 86_400))


_RANDOM_SHAPES: dict[str, Callable[[random.Random], str]] = {
    "uuid": lambda rng: f"ref {uuid.UUID(int=rng.getrandbits(128), version=4)}",
    "uuid hex": lambda rng: f"ref {uuid.UUID(int=rng.getrandbits(128), version=4).hex}",
    "timestamp id": lambda rng: f"id {_moment(rng):%Y%m%d%H%M%S}",
    "timestamp id ms": lambda rng: f"id {_moment(rng):%Y%m%d%H%M%S}{_digits(rng, 3)}",
    "unix ms": lambda rng: f"at {int(_moment(rng).timestamp() * 1000)}",
    "iso timestamp": lambda rng: f"at {_moment(rng):%Y-%m-%dT%H:%M:%S}Z",
    "date pair": lambda rng: f"{_moment(rng):%Y-%m-%d} {_moment(rng):%Y-%m-%d}",
    "order 3-7-7": lambda rng: f"Order {_digits(rng, 3)}-{_digits(rng, 7)}-{_digits(rng, 7)}",
    "mobile phone": lambda rng: f"Call 010-{_digits(rng, 4)}-{_digits(rng, 4)}",
    "phone +82": lambda rng: f"+82 10-{_digits(rng, 4)}-{_digits(rng, 4)}",
    "landline": lambda rng: (
        f"Tel 0{rng.randint(2, 6)}{_digits(rng, 1)}-{_digits(rng, 4)}-{_digits(rng, 4)}"
    ),
    "uuid digits": lambda rng: f"ref {uuid.UUID(int=rng.getrandbits(128)).int}",
    "dated serial": lambda rng: f"build {_moment(rng):%Y%m%d}-{_digits(rng, 7)}",
    "short date time": lambda rng: f"at {_moment(rng):%y%m%d-%H%M%S}",
    "letter id": lambda rng: f"ticket {rng.choice('ABMSX')}{_digits(rng, rng.randint(6, 9))}",
    "two letter id": lambda rng: f"booking {rng.choice(['AB', 'KE', 'OZ'])}{_digits(rng, 7)}",
}


@pytest.mark.parametrize("shape", sorted(_RANDOM_SHAPES))
def test_random_ids_timestamps_and_order_numbers_raise_no_alarm(shape: str) -> None:
    rng = random.Random(f"{_SEED}-{shape}")
    samples = [_RANDOM_SHAPES[shape](rng) for _ in range(_SAMPLES_PER_SHAPE)]
    flagged = [text for text in samples if find_sensitive(text)]
    assert not flagged, f"{len(flagged)} of {len(samples)} flagged, e.g. {flagged[:3]}"


def test_fifteen_digit_numbers_only_collide_with_fifteen_digit_issuers() -> None:
    # A bare 15-digit run is the American Express (34 · 37) and Maestro shape, so a tracking number
    # with one of those prefixes that passes Luhn still reads as a card (about 0.2% of them).
    rng = random.Random(f"{_SEED}-waybill")
    samples = [_digits(rng, 15) for _ in range(_SAMPLES_PER_SHAPE)]
    flagged = [text for text in samples if SensitiveKind.CARD_NUMBER in _kinds(text)]
    maestro = {"5018", "5020", "5038", "5893", "6304", "6759", "6761", "6762", "6763"}
    assert all(text[:2] in {"34", "37"} or text[:4] in maestro for text in flagged)
    assert len(flagged) < _SAMPLES_PER_SHAPE // 200


_DATE_RUN = "2026-11-23 "
_DATE_RUN_SMALL = 24_000  # about 260 KB
_DATE_RUN_SCALE = 4  # the large run is this many times longer
# Linear time grows about 4x for a 4x longer text; quadratic time would grow about 16x.
# The bound sits between the two: a slow CI runner cannot fail it, the old quadratic scan would.
_MAX_GROWTH = 8.0


def _best_scan_seconds(text: str) -> float:
    best = float("inf")
    for _ in range(3):
        started = time.perf_counter()
        assert find_sensitive(text) == []
        best = min(best, time.perf_counter() - started)
    return best


def test_a_long_run_of_dates_after_an_account_label_is_checked_in_linear_time() -> None:
    small = _best_scan_seconds("account " + _DATE_RUN * _DATE_RUN_SMALL)
    large = _best_scan_seconds("account " + _DATE_RUN * (_DATE_RUN_SMALL * _DATE_RUN_SCALE))
    assert large < max(small, 0.005) * _MAX_GROWTH


_LABEL_GAP_SMALL = 60_000


@pytest.mark.parametrize(
    "label", ["주민", "외국인", "여권", "passport", "RRN", "resident registration"]
)
def test_a_long_gap_after_an_identity_label_is_checked_in_linear_time(label: str) -> None:
    small = _best_scan_seconds(f"{label}{' ' * _LABEL_GAP_SMALL}x")
    large = _best_scan_seconds(f"{label}{' ' * (_LABEL_GAP_SMALL * _DATE_RUN_SCALE)}x")
    assert large < max(small, 0.005) * _MAX_GROWTH


@pytest.mark.parametrize(
    "shape",
    [
        lambda n: f"ID{' ' * n}x",
        lambda n: "ID: a / " * n,
        lambda n: "a@" + "a." * n,
        lambda n: "product key: " + "ABCD-" * n,
    ],
    ids=["label gap", "repeated pairs", "dotted address", "key groups"],
)
def test_credential_and_key_shapes_are_checked_in_linear_time(shape: Callable[[int], str]) -> None:
    small = _best_scan_seconds(shape(_LABEL_GAP_SMALL // 8))
    large = _best_scan_seconds(shape(_LABEL_GAP_SMALL // 8 * _DATE_RUN_SCALE))
    assert large < max(small, 0.005) * _MAX_GROWTH


def test_six_dash_seven_ids_only_collide_when_date_gender_and_check_digit_all_fit() -> None:
    # An id written YYMMDD-GNNNNNN with a real date, a gender digit and the right check digit cannot
    # be told apart from a registration number by its shape; such ids are rare and the import
    # preview names the page.
    rng = random.Random(f"{_SEED}-six-seven")
    samples = [f"ref {_digits(rng, 6)}-{_digits(rng, 7)}" for _ in range(_SAMPLES_PER_SHAPE)]
    flagged = [text for text in samples if find_sensitive(text)]
    assert len(flagged) < _SAMPLES_PER_SHAPE // 100
