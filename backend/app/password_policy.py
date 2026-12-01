"""Rules for newly created passwords. Existing credentials are verified separately."""


def bcrypt_input_supported(password: str) -> bool:
    try:
        return "\x00" not in password and len(password.encode("utf-8")) <= 72
    except UnicodeEncodeError:
        return False


def new_password_error(password: str, confirmation: str | None) -> str | None:
    if len(password) < 12:
        return "Mật khẩu phải có ít nhất 12 ký tự."
    if not bcrypt_input_supported(password):
        return "Mật khẩu tối đa 72 byte UTF-8 và không được chứa ký tự NUL."
    if not any(char.isalpha() for char in password) or not any(
        not char.isalpha() and not char.isspace() for char in password
    ):
        return "Mật khẩu phải có chữ cái và ít nhất một ký tự khác ngoài khoảng trắng."
    if password != confirmation:
        return "Mật khẩu xác nhận chưa khớp."
    return None
