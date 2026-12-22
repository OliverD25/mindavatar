import importlib
import importlib.util
import os
import sys
import time
from pathlib import Path
from typing import Any, NamedTuple, Protocol

MODEL_NAME = "large-v3"


class SpokenWord(NamedTuple):
    start_s: float
    end_s: float
    text: str


class Transcriber(Protocol):
    def transcribe(self, audio: Path, language: str | None) -> list[SpokenWord]: ...


def cuda_library_folders() -> list[Path]:
    spec = importlib.util.find_spec("nvidia")
    roots = list(spec.submodule_search_locations or []) if spec else []
    return sorted(b for r in roots for b in Path(r).glob("*/bin") if b.is_dir())


def make_cuda_libraries_findable() -> None:
    # On Windows, CTranslate2 looks for cuBLAS and cuDNN in the DLL search path, but the
    # nvidia-* wheels put them in their own folders inside site-packages. Linux finds them
    # through the wheels' rpath, so nothing is needed there.
    if sys.platform != "win32":
        return
    for folder in cuda_library_folders():
        os.add_dll_directory(str(folder))
        if str(folder) not in os.environ.get("PATH", "").split(os.pathsep):
            os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH", "")


class WhisperTranscriber:
    """faster-whisper large-v3 on the GPU. The model loads on the first call, once."""

    def __init__(self, model_name: str = MODEL_NAME) -> None:
        self._model_name = model_name
        self._model: Any = None
        self.load_seconds = 0.0

    def _load(self) -> Any:
        if self._model is None:
            make_cuda_libraries_findable()
            module = importlib.import_module("faster_whisper")
            began = time.monotonic()
            self._model = module.WhisperModel(
                self._model_name, device="cuda", compute_type="float16"
            )
            self.load_seconds = time.monotonic() - began
        return self._model

    def _segments(self, model: Any, audio: Path, language: str | None) -> Any:
        options: dict[str, Any] = {"word_timestamps": True, "vad_filter": True}
        try:
            segments, _ = model.transcribe(str(audio), language=language, **options)
        except ValueError:
            # A language code Whisper does not know is better guessed than fatal.
            if language is None:
                raise
            segments, _ = model.transcribe(str(audio), language=None, **options)
        return segments

    def transcribe(self, audio: Path, language: str | None) -> list[SpokenWord]:
        model = self._load()
        words: list[SpokenWord] = []
        for segment in self._segments(model, audio, language):
            for word in segment.words or []:
                text = str(word.word).strip()
                if text:
                    words.append(SpokenWord(float(word.start), float(word.end), text))
        return words
