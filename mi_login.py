"""Log in to your Xiaomi account and save a session for mi_vacuum.py.

Two methods:
  1) QR code  - scan with your phone's normal camera / Google Lens (or open the printed link
                on your phone) and log in on the Xiaomi page that opens.
  2) Password - username + password, with captcha / verification handled here.
"""
import getpass
import os
import tempfile

from mi_cloud import SESSION_FILE, password_login, qr_login
from platform_util import open_file


def show_qr(image, login_url):
    path = os.path.join(tempfile.gettempdir(), "xiaomi_login_qr.png")
    with open(path, "wb") as f:
        f.write(image)
    print("\nA QR code image has been opened:", path)
    print("Scan it with your phone's normal camera or Google Lens (not the Xiaomi Home scanner),")
    print("then log in on the Xiaomi page that opens on your phone and confirm.")
    print("\nOr open this link on your phone instead:\n ", login_url)
    print("\nWaiting for you to finish on the phone...")
    open_file(path)


def ask_captcha(image):
    path = os.path.join(tempfile.gettempdir(), "xiaomi_captcha.jpg")
    with open(path, "wb") as f:
        f.write(image)
    open_file(path)
    print("\nA captcha image has been opened:", path)
    return input("Type the characters shown in the captcha: ").strip()


def ask_2fa_done(url):
    print("\nXiaomi wants to verify this login. Open this link in your browser, complete the")
    print("verification there (code by email/SMS), then come back here:\n ", url)
    input("\nPress Enter after you have completed the verification...")


if __name__ == "__main__":
    choice = input("Login method: 1 = QR code, 2 = username/password [1]: ").strip() or "1"
    if choice == "2":
        user = input("Xiaomi username (email, phone or account ID): ").strip()
        pw = getpass.getpass("Password (not shown): ")
        session = password_login(user, pw, ask_captcha, ask_2fa_done)
    else:
        session = qr_login(show_qr)
    print(f"\nLogged in as user {session['userId']}. Session saved to {SESSION_FILE}")
    input("Press Enter to exit...")
