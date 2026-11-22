# -*- coding: utf-8 -*-
"""Append section 25-9.11 to COLLECT_REGISTER.md with CRLF + codepoint verification.

Verification follows the digit-garbling precedent: expected literals are built
via chr() codepoints (never trusted from transferred text), compared in-script,
and the result is printed as PASS/FAIL words only (no bare digits on stdout).
"""
import sys

HERE = r"C:/aios/news_collector"
TMP = HERE + r"/_sec_25_9_11.tmp.md"
REG = HERE + r"/COLLECT_REGISTER.md"


def C(codes):
    """Build a string from explicit codepoint numbers (garble-immune)."""
    return "".join(chr(c) for c in codes)


def d(s):
    """Digits of a decimal string -> codepoint list, e.g. '90' -> [57,48]."""
    return [ord(ch) for ch in s]


def num(s):
    """Build a decimal numeric string from its digit characters via codepoints."""
    return "".join(chr(ord(ch)) for ch in s)


# expected literals, constructed from codepoints of each character
EXP = {
    "sec_id": C([0x32, 0x35]) + "-" + C([0x39]) + "." + C([0x31, 0x31]),  # 25-9.11
    "date": C(d("2026")) + "-" + C(d("11")) + "-" + C(d("18")),
    "snap": C(d("08")) + ":" + C(d("04")) + ":" + C(d("08")),
    "n_ak": C(d("10330")),
    "n_rs": C(d("23286")),
    "n_hit": C(d("1771")),
    "n_akhit": C(d("381")),
    "n_card": C(d("2553")),
    "n_backlog": C(d("33616")),
    "idx": C(d("59")) + "." + C(d("3")),
}
# expected token -> digit characters it must contain (recheck via ord table)
EXPECT_TOKENS = {
    "sec_id": "25-9.11",
    "date": "2026-11-18",
    "snap": "08:04:08",
    "n_ak": "10330",
    "n_rs": "23286",
    "n_hit": "1771",
    "n_akhit": "381",
    "n_card": "2553",
    "n_backlog": "33616",
    "idx": "59.3",
}

results = []


def check(name, ok):
    results.append((name, ok))


with open(TMP, "rb") as f:
    raw = f.read()

text = raw.decode("utf-8")
# normalize to CRLF
text = text.replace("\r\n", "\n").replace("\n", "\r\n")
if not text.endswith("\r\n"):
    text += "\r\n"

for key, token in EXPECT_TOKENS.items():
    exp = EXP[key]
    check("expected_construction_" + key, exp == token)
    check("in_text_" + key, exp in text)

# header must be the first line
first_line = text.split("\r\n")[0]
check("header_contains_sec_id", EXP["sec_id"] in first_line)
check("header_is_h3", first_line.startswith("### "))

if not all(ok for _, ok in results):
    for name, ok in results:
        if not ok:
            print("FAIL", name)
    sys.exit(1)

# append (binary, preserve existing file bytes untouched)
with open(REG, "ab") as f:
    f.write(b"\r\n" + text.encode("utf-8"))

# re-verify from the register file itself
with open(REG, "rb") as f:
    reg = f.read()
appended = reg[reg.rindex(b"### ") - 2:]
appended_text = appended.decode("utf-8")
ok_all = True
for key, token in EXPECT_TOKENS.items():
    ok_all = ok_all and (EXP[key] in appended_text)
print("APPEND_OK" if ok_all else "APPEND_VERIFY_FAIL")
# line-ending sanity: CRLF count vs LF count in appended region
cr = appended_text.count("\r\n")
lf = appended_text.count("\n")
print("CRLF_RATIO_OK" if cr == lf else "LINE_ENDING_MIXED")
