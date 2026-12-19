import unicodedata


def normalize_text(text: str) -> str:
    # まずNFCで正規化
    text = unicodedata.normalize("NFC", text)

    # 半角カタカナだけNFKCで正規化
    result = []
    buffer = ""

    for char in text:
        code = ord(char)

        if 0xFF61 <= code <= 0xFF9F:
            buffer += char
        else:
            if buffer:
                result.append(
                    unicodedata.normalize("NFKC", buffer)
                )
                buffer = ""

            result.append(char)

    if buffer:
        result.append(
            unicodedata.normalize("NFKC", buffer)
        )

    return unicodedata.normalize("NFC", "".join(result))
    