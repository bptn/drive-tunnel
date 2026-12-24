"""Run on the Mac of the person who manages Drive Tunnel. It never prints a code or a key.

    python3 installer/master.py codes        make the file with 10 unlock codes, once
    python3 installer/master.py seal FILE    lock this Mac's Google connection and Ergo key for the codes in it

The codes file is the master list. Take a line out and the next installer no longer opens with that code.
"""

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import drive_tunnel  # noqa: E402
import sealed  # noqa: E402
import tidy  # noqa: E402

CODES = Path(os.environ.get("DRIVE_TUNNEL_CODES") or Path.home() / "Documents/Drive Tunnel Codes.txt")
TOP = """DRIVE TUNNEL UNLOCK CODES
Keep this file private. Do not put it in Google Drive, in chat or in the code.

Give each computer its own code, and write down which one got it.
To stop a code: take out its line and make a new installer. Also replace the Ergo key,
because a computer that was already unlocked keeps the key it has.

"""


def make_codes(count: int = 10) -> None:
    lines = [f"{number:>2}.  {sealed.new_code()}   Computer: ____________________" for number in range(1, count + 1)]
    try:
        with open(os.open(CODES, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
            file.write(TOP + "\n".join(lines) + "\n")
    except FileExistsError:
        raise SystemExit(f"{CODES} is already there, so it was left alone.") from None
    print(f"Made {count} codes in {CODES}")


def read_codes() -> list:
    try:
        text = CODES.read_text(encoding="utf-8")
    except OSError:
        raise SystemExit(f"There is no codes file at {CODES}. Make it first: python3 installer/master.py codes") from None
    codes = re.findall(r"\b[0-9A-Z]{5}(?:-[0-9A-Z]{5}){3}\b", text)
    if not codes or len(set(codes)) != len(codes) or any(sealed.plain_code(code) != code for code in codes):
        raise SystemExit("The codes file has no codes, the same code twice, or a code that was changed.")
    return codes


def seal(target: Path) -> None:
    codes, client = read_codes(), drive_tunnel.load_client()
    try:
        key = tidy.read_key()
    except tidy.KeyTrouble:
        raise SystemExit("There is no Ergo key on this Mac to put in the installer.") from None
    details = {"client_id": client["client_id"], "client_secret": client["client_secret"], "ergo_key": key}
    text = sealed.seal(details, codes)
    if any(sealed.open_with(text, code) != details for code in codes) or any(value in text for value in details.values()):
        raise SystemExit("The locked file did not pass its check, so it was not written.")
    target.write_text(text, encoding="utf-8")
    print(f"Locked for {len(codes)} codes, and each one was tried.")


if __name__ == "__main__":
    if sys.argv[1:] == ["codes"]:
        make_codes()
    elif len(sys.argv) == 3 and sys.argv[1] == "seal":
        seal(Path(sys.argv[2]))
    else:
        raise SystemExit(__doc__)
