"""Model backends. Agents only see `LLM.complete(role, system, prompt) -> str`.

- ReplayLLM: returns stored answers from a folder (`<role>_<n>.md`). Lets the
  whole flow and CI run with no API key and makes runs reproducible.
- AnthropicLLM: Claude via the Anthropic Python SDK.
Every call is appended to the run's transcript (JSONL) for later fine-tuning.
"""
from __future__ import annotations

import json
import time
from collections import defaultdict
from pathlib import Path


class LLM:
    name = "base"

    def __init__(self, transcript: Path | None = None):
        self.transcript = transcript

    def complete(self, role: str, system: str, prompt: str) -> str:
        t0 = time.time()
        out = self._complete(role, system, prompt)
        if self.transcript:
            with self.transcript.open("a") as f:
                f.write(json.dumps({"ts": t0, "backend": self.name, "role": role,
                                    "system": system, "prompt": prompt,
                                    "response": out, "secs": round(time.time() - t0, 2)}) + "\n")
        return out

    def _complete(self, role: str, system: str, prompt: str) -> str:  # pragma: no cover
        raise NotImplementedError


class ReplayLLM(LLM):
    name = "replay"

    def __init__(self, folder: Path, transcript: Path | None = None):
        super().__init__(transcript)
        self.folder = Path(folder)
        self.count: dict[str, int] = defaultdict(int)

    def _complete(self, role: str, system: str, prompt: str) -> str:
        self.count[role] += 1
        f = self.folder / f"{role}_{self.count[role]}.md"
        if not f.exists():
            raise RuntimeError(f"replay model has no answer {f.name}; "
                               "use a live model or add the file")
        return f.read_text()


class AnthropicLLM(LLM):
    """Claude backend. Credentials: `ant auth login` or ANTHROPIC_API_KEY."""
    name = "anthropic"

    def __init__(self, model: str = "claude-opus-5-5", effort: str = "high",
                 transcript: Path | None = None):
        super().__init__(transcript)
        import anthropic  # imported lazily so replay mode needs no SDK

        self.client = anthropic.Anthropic()
        self.model = model
        self.effort = effort

    def _complete(self, role: str, system: str, prompt: str) -> str:
        with self.client.beta.messages.stream(
            model=self.model,
            max_tokens=64000,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            thinking={"type": "adaptive"},
            output_config={"effort": self.effort},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        ) as stream:
            msg = stream.get_final_message()
        if msg.stop_reason == "refusal":
            raise RuntimeError(f"model refused ({role}): {msg.stop_details}")
        return "".join(b.text for b in msg.content if b.type == "text")


def make_llm(kind: str, replay_dir: Path | None, transcript: Path, model: str | None) -> LLM:
    if kind == "replay":
        if replay_dir is None:
            raise ValueError("--model replay needs a replay folder")
        return ReplayLLM(replay_dir, transcript)
    if kind == "anthropic":
        return AnthropicLLM(model=model or "claude-opus-5-5", transcript=transcript)
    raise ValueError(f"unknown model backend {kind}")
