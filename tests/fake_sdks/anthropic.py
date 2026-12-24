"""Stands in for the Anthropic SDK. Reads $FAKE/stop_reason, logs requests to $FAKE/requests."""

import json
import os
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

FAKE = Path(os.environ["FAKE"])


class APIError(Exception):
    pass


class NotFoundError(APIError):
    pass


class APIConnectionError(APIError):
    pass


class AuthenticationError(APIError):
    pass


class Anthropic:
    def __init__(self, api_key):
        self.messages = self

    def create(self, model, max_tokens, messages):
        with open(FAKE / "requests", "a") as requests:
            requests.write(json.dumps({"model": model, "prompt": messages[0]["content"]}) + "\n")
        if model.startswith("claude-3-"):
            raise NotFoundError(f"404 not_found_error: model: {model}")
        if max_tokens > 21333:  # About where the real SDK refuses to wait without streaming.
            raise ValueError("Streaming is required for operations that may take longer than 10 minutes")
        return self._answer()

    def stream(self, model, max_tokens, messages):
        self.create(model, 1, messages)
        return nullcontext(SimpleNamespace(get_final_message=self._answer))

    def _answer(self):
        stop = FAKE / "stop_reason"
        # Current models think first, and that block has no text.
        thinking = SimpleNamespace(type="thinking", thinking="")
        text = SimpleNamespace(type="text", text="The summary")
        return SimpleNamespace(
            content=[thinking, text], stop_reason=stop.read_text() if stop.exists() else "end_turn"
        )
