"""Translate public English summaries locally using the Argos English–Arabic model."""
import hashlib
import os
import re
import urllib.error
import urllib.request
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

MODEL_URL = "https://argos-net.com/v1/translate-en_ar-1_0.argosmodel"
MODEL_SHA256 = "e2a6e84337f7ebbb55f9dc61dcba3a861c0d786ae5a46fa198fd8d6473f5c775"
ASSETS = ("sentencepiece.model", "model/model.bin", "model/shared_vocabulary.txt")
ARABIC = re.compile(r"[\u0621-\u064a]")
LATIN = re.compile(r"[a-z]", re.I)


def mostly_arabic(text):
    return len(ARABIC.findall(text)) >= max(2, len(LATIN.findall(text)))


def prepare(folder):
    if all((folder / name).is_file() for name in ASSETS):
        return
    with TemporaryDirectory() as temporary:
        archive = Path(temporary) / "en-ar.zip"
        for url in (MODEL_URL, MODEL_URL + "?download=1"):
            request = urllib.request.Request(url, headers={"User-Agent": "TalentsSeaEvents/2.0"})
            digest = hashlib.sha256()
            try:
                with urllib.request.urlopen(request, timeout=25) as response, archive.open("wb") as target:
                    while chunk := response.read(1024 * 1024):
                        digest.update(chunk)
                        target.write(chunk)
                        if target.tell() > 100_000_000:
                            raise ValueError("حجم نموذج الترجمة غير متوقع")
                if digest.hexdigest() != MODEL_SHA256:
                    raise ValueError("تعذر التحقق من نسخة نموذج الترجمة")
                break
            except (urllib.error.URLError, TimeoutError):
                if url != MODEL_URL:
                    raise
        with ZipFile(archive) as package:
            for name in ASSETS:
                target = folder / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(package.read("en_ar/" + name))


@lru_cache(maxsize=1)
def engine(folder):
    import ctranslate2
    import sentencepiece
    tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(folder / "sentencepiece.model"))
    translator = ctranslate2.Translator(str(folder / "model"), device="cpu", intra_threads=2)
    return tokenizer, translator


@lru_cache(maxsize=256)
def arabic_summary(text):
    if not text:
        return None
    if mostly_arabic(text):
        return text
    directory = os.environ.get("TALENTS_TRANSLATION_MODEL")
    if not directory:
        return None
    try:
        tokenizer, translator = engine(Path(directory))
        result, = translator.translate_batch([tokenizer.encode(text, out_type=str)], max_decoding_length=160)
        translated = tokenizer.decode(result.hypotheses[0]).strip()
    except (RuntimeError, OSError, ValueError, ImportError):
        return None
    if not mostly_arabic(translated):
        return None
    return translated


if __name__ == "__main__":
    import sys
    prepare(Path(sys.argv[1]))
