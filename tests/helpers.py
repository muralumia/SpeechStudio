def upload(c, body, name="речь.wav", **params):
    return c.post(
        "/api/v1/jobs",
        params={"name": name, **params},
        content=body,
        headers={"Content-Type": "application/octet-stream"},
    )


class TestAdapter:
    def transcribe(self, s, wav, folder, lang, seconds, check, report):
        import wave

        with wave.open(str(wav)) as audio:
            assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (1, 2, 16000)
        return {
            "language": "ru",
            "backend": "test-only",
            "segments": [{"start_ms": 0, "end_ms": round(seconds * 1000), "text": "Проверка"}],
        }
