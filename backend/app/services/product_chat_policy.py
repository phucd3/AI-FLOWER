"""Detect contact and direct payment details in product conversations."""

import re
import unicodedata


POLICY_MESSAGE = (
    "Vui lòng trao đổi về sản phẩm và giao hàng trong AI FLOWER. "
    "Hãy bỏ thông tin liên hệ hoặc thanh toán ngoài hệ thống khỏi nội dung."
)

DIGIT_WORDS = dict(zip(
    "khong linh mot hai ba bar tu bon nam lam sau bay tam chin".split(),
    "00123344556789",
))
TOKEN = re.compile(r"[0-9]+|[^\W\d_]+")
SEPARATORS = re.compile(r"[\s.,:;()\[\]+/|_‐‑–—-]*")
DATE_TIME = re.compile(r"(?<!\w)(?:[0-9]{1,2}[/.-][0-9]{1,2}[/.-][0-9]{4}|[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{1,2}:[0-9]{2})(?!\w)")
INTERNATIONAL_PHONE = re.compile(r"[1-9][0-9]{7,14}")
LOCAL_PHONE = re.compile(r"(?:0|(?:00)?84)(?:2[0-9]{9}|[35789][0-9]{8})")
CHANNELS = r"(?:z\W*a\W*l\W*o|f\W*a\W*c\W*e\W*b\W*o\W*o\W*k|f\W*b|instagram|messenger|telegram|whatsapp|tiktok|gmail)"
CONTACT = re.compile(
    rf"\b(?:{CHANNELS}|so dien thoai|s\W*d\W*t|hotline|(?:gui|cho xin|lien he qua) (?:email|e-mail)|"
    r"(?:ib|inbox|lien he|noi chuyen) rieng|(?:ket ban|gui tin|nhan tin) cho toi tren|"
    r"dia chi (?:cua )?(?:shop|cua hang)|(?:shop|cua hang) o dau|vi tri (?:shop|cua hang)|"
    r"chuyen khoan (?:truc tiep|(?:cho|vao) shop)|chuyen tien (?:truc tiep|(?:cho|vao) shop)|"
    r"so tai khoan|tai khoan ngan hang|s\W*t\W*k|"
    r"(?:thanh toan|dat hang|chot don|mua|tra tien|dat coc|dat|chot|coc) (?:qua kenh khac|rieng|ngoai(?: he thong| san)?))\b"
)
EXTERNAL_ADDRESS = re.compile(r"\b(?:so nha|ngo|ngach|duong so|toa nha|chung cu|phuong|quan|huyen)\s+[0-9]+\b")
HANDLE = re.compile(r"(?<![\w.])@[a-z0-9_][a-z0-9_.-]{1,}\b")
EMAIL = re.compile(
    r"\b[a-z0-9._%+-]+\s*(?:@|\(\s*(?:a cong|at)\s*\)|\[\s*(?:a cong|at)\s*\]|\s(?:a cong|at)\s)"
    r"\s*[a-z0-9-]+(?: [a-z0-9-]+)*?\s*(?:\.|\(?\s*cham\s*\)?|\[\s*dot\s*\]|\(\s*dot\s*\))\s*[a-z]{2,}\b"
)
LINK = re.compile(r"\b(?:https?\s*:\s*/\s*/|www\s*\.|(?:[a-z0-9-]+\s*\.\s*)+(?:vn|com|org|net|me|io|link|site|online|app)\b)")


def normalize(content: str) -> str:
    parts = []
    for char in unicodedata.normalize("NFD", unicodedata.normalize("NFKC", content).casefold()):
        category = unicodedata.category(char)
        if category.startswith("M") or category == "Cf":
            continue
        if category == "Cc" and not char.isspace():
            continue
        if category == "Nd":
            char = str(unicodedata.decimal(char))
        parts.append(" " if char.isspace() else ("d" if char == "đ" else char))
    return " ".join("".join(parts).split())


def _number_runs(text: str):
    start = end = 0
    digits = ""
    for token in TOKEN.finditer(text):
        word = token.group()
        number = word if word.isascii() and word.isdecimal() else DIGIT_WORDS.get(word)
        if number is None or not SEPARATORS.fullmatch(text[end:token.start()]):
            if digits:
                yield start, end, digits
            digits = ""
        if number is not None:
            if not digits:
                start = token.start()
            digits += number
        end = token.end()
    if digits:
        yield start, end, digits


def violates(content: str) -> bool:
    text = normalize(content)
    if any(pattern.search(text) for pattern in (CONTACT, EXTERNAL_ADDRESS, LINK, EMAIL, HANDLE)):
        return True
    text = DATE_TIME.sub("#", text)
    for start, end, digits in _number_runs(text):
        if (start and text[start - 1].isalpha()) or (end < len(text) and text[end].isalpha()):
            continue
        if LOCAL_PHONE.fullmatch(digits) or (start and text[start - 1] == "+" and INTERNATIONAL_PHONE.fullmatch(digits)):
            return True
    return False


def _fragment(content: str) -> str:
    text = normalize(content)
    runs = list(_number_runs(text))
    if len(runs) != 1:
        return ""
    start, end, digits = runs[0]
    if 1 <= len(digits) <= 10 and SEPARATORS.fullmatch(text[:start]) and SEPARATORS.fullmatch(text[end:]):
        return digits
    return ""


def violates_with_history(content: str, recent_contents) -> bool:
    # History is newest first. Discussing a price or date in a sentence breaks
    # the run. Only adjacent, bare number fragments can form a split phone.
    text = normalize(content)
    if len(text) <= 80:
        combined = text
        for previous in recent_contents[:2]:
            fragment = normalize(previous)
            if len(fragment) > 80:
                break
            combined = fragment + " " + combined
            if EMAIL.search(combined):
                return True

    digits = _fragment(content)
    if not digits:
        return False
    for previous in recent_contents:
        fragment = _fragment(previous)
        if not fragment:
            break
        digits = fragment + digits
        if LOCAL_PHONE.fullmatch(digits):
            return True
        if len(digits) >= 14:
            break
    return False
