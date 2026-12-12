"""本の問題ファイル（static/rekishi_book.bin）を、鍵を使って取り出す・作りなおす。

  HISTORY_CONTENT_KEY=... python tools/book_tool.py export book.json   # 復号して JSON に書き出す
  HISTORY_CONTENT_KEY=... python tools/book_tool.py import book.json   # JSON を暗号化して bin を作りなおす

書き出した book.json は市販教材の内容なので、リポジトリには入れないこと（.gitignore 済み）。
"""
import base64
import json
import os
from pathlib import Path
import sys
import zlib

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

BIN = Path(__file__).resolve().parent.parent / "static" / "rekishi_book.bin"
AAD = b"chokomana-history-book"


def key():
    raw = os.environ["HISTORY_CONTENT_KEY"].strip()
    value = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    if len(value) != 32:
        raise SystemExit("HISTORY_CONTENT_KEY が正しくありません")
    return value


def main(action, path):
    if action == "export":
        blob = BIN.read_bytes()
        data = zlib.decompress(AESGCM(key()).decrypt(blob[5:17], blob[17:], AAD))
        Path(path).write_text(json.dumps(json.loads(data), ensure_ascii=False, indent=1), encoding="utf-8")
    elif action == "import":
        items = json.loads(Path(path).read_text(encoding="utf-8"))
        nonce = os.urandom(12)
        data = zlib.compress(json.dumps(items, ensure_ascii=False, separators=(",", ":")).encode(), 9)
        BIN.write_bytes(b"CMHK1" + nonce + AESGCM(key()).encrypt(nonce, data, AAD))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
