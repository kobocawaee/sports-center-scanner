"""產生測試用的會員 QR code 圖檔，可以用手機顯示後對著鏡頭掃。

用法：python tools/make_qr.py M000001 [M000002 ...]   → 產生 qr_M000001.png …
"""

import sys

import qrcode


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    for member_no in sys.argv[1:]:
        path = f"qr_{member_no}.png"
        qrcode.make(member_no, box_size=12, border=4).save(path)
        print("已產生", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
