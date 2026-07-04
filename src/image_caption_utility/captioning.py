"""Automatic image-caption generation via an external LLM.

Self-contained module: holds the LLM connection settings, a small settings
dialog, and the logic that sends the current image to an OpenAI-compatible
vision endpoint and returns a plain-text English description.

Borrowed in spirit from the Ideogram-Json-Captioner project, but trimmed down:
we only need a normal English caption (no JSON schema), and we talk to the
endpoint directly over HTTP so no extra dependency is required.

Public surface used by ``app.py``::

    captioner = AutoCaptioner(app)
    captioner.generate_for_current()   # button command
    captioner.open_settings()          # button command for LLM connection settings
"""

from __future__ import annotations

import base64
import io
import json
import mimetypes
import os
import re
import threading
import urllib.request
import urllib.error
from dataclasses import dataclass, asdict, fields
from pathlib import Path
from tkinter import (
    Toplevel, Frame, Label, Entry, Button, Text, StringVar,
    END, NORMAL, DISABLED, WORD, BOTH, X, LEFT, RIGHT,
)
from tkinter import ttk, messagebox

from PIL import Image
from .logging_utils import get_logger


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

logger = get_logger("captioning")

_SETTINGS_NAME = "auto_caption_settings.yaml"
_APP_SECTION = "app"
_PROMPTS_SECTION = "prompts"
_SECTION = "llm"
_PROFILE_DIR = "llm_endpoints"
_DEFAULT_PROFILE = "default"
_YAML_EXT = ".yaml"

DEFAULT_SYSTEM_PROMPT = (
    "You write factual image captions in English for image datasets. "
    "Return one polished plain-text caption only. No markdown, no JSON, no "
    "bullet points. Describe the main subjects, setting, style, lighting, "
    "camera/viewpoint, and notable objects without guessing identities."
)

DEFAULT_USER_PROMPT = (
    "Write a detailed but clean description of this image in English. Keep it "
    "useful for recreating the image, but avoid unsupported proper names or "
    "speculation."
)

DEFAULT_TAG_SYSTEM_PROMPT = (
    "You write booru-style image tags for image datasets. Return one plain-text "
    "comma-separated tag list only. No sentences, no markdown, no explanations."
)

DEFAULT_TAG_USER_PROMPT = (
    "Describe this image as concise booru tags. Use lowercase comma-separated "
    "tags, include subject, appearance, clothing, pose, setting, style, and "
    "technical tags when clearly visible."
)

DEFAULT_PONY_TAG_SYSTEM_PROMPT = (
    "You write ponybooru-style image tags for image datasets. Return one plain-text "
    "comma-separated tag list only. No sentences, no markdown, no explanations."
)

DEFAULT_PONY_TAG_USER_PROMPT = (
    "Describe this image as ponybooru tags. Use lowercase comma-separated tags, "
    "prefer My Little Pony and pony-specific taxonomy when relevant, and still "
    "include composition, setting, style, and technical tags that are clearly visible."
)

CAPTION_OUTPUT_EXTENSIONS = {
    "txt": ".txt",
    "tag": ".tag",
    "ponytags": ".ponytags",
}


@dataclass(frozen=True)
class CaptionOutputs:
    txt: str
    tag: str
    ponytags: str


def settings_path() -> str:
    """Path to the tracked YAML settings file stored in the repository root."""
    return str(repo_root() / _SETTINGS_NAME)


def repo_root() -> Path:
    package_dir = Path(__file__).resolve().parent
    return package_dir.parent.parent


def endpoint_profiles_dir() -> str:
    """Directory containing per-endpoint LLM profile YAML files."""
    return str(repo_root() / _PROFILE_DIR)


def _profile_path(profile_name: str) -> Path:
    return Path(endpoint_profiles_dir()) / f"{profile_name}{_YAML_EXT}"


def _validate_profile_name(profile_name: str) -> str:
    name = (profile_name or "").strip()
    if not name:
        raise ValueError("Profile name cannot be empty.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _.-]*", name):
        raise ValueError(
            "Profile name may contain only letters, numbers, spaces, dots, dashes, and underscores."
        )
    if name in {".", ".."}:
        raise ValueError("Profile name is invalid.")
    return name


def available_endpoint_profiles() -> list[str]:
    """Return sorted profile names from the endpoint-profile directory."""
    profile_dir = Path(endpoint_profiles_dir())
    if not profile_dir.exists():
        return []
    return sorted(
        path.stem
        for path in profile_dir.glob(f"*{_YAML_EXT}")
        if path.is_file()
    )


def _strip_yaml_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        inner = value[1:-1]
        if value[0] == "'":
            return inner.replace("''", "'")
        return bytes(inner, "utf-8").decode("unicode_escape")
    return value


def _load_settings_document(path: str | None = None) -> dict[str, dict[str, str]]:
    path = path or settings_path()
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}

    document: dict[str, dict[str, str]] = {}
    current_section: str | None = None
    index = 0
    while index < len(lines):
        raw_line = lines[index]
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            index += 1
            continue
        section_match = re.fullmatch(r"([A-Za-z0-9_]+):\s*", stripped)
        if section_match and not raw_line.startswith(" "):
            current_section = section_match.group(1)
            document.setdefault(current_section, {})
            index += 1
            continue
        if current_section is None:
            index += 1
            continue
        key_match = re.fullmatch(r"  ([A-Za-z0-9_]+):\s*(.*)", raw_line)
        if not key_match:
            index += 1
            continue
        key, value = key_match.groups()
        if value == "|":
            block_lines: list[str] = []
            index += 1
            while index < len(lines):
                block_line = lines[index]
                if block_line.startswith("    "):
                    block_lines.append(block_line[4:])
                    index += 1
                    continue
                if block_line == "":
                    block_lines.append("")
                    index += 1
                    continue
                break
            document[current_section][key] = "\n".join(block_lines).rstrip("\n")
            continue
        document[current_section][key] = _strip_yaml_quotes(value)
        index += 1
    return document


def _format_yaml_scalar(value: str) -> str:
    return value if value else '""'


def _dump_settings_document(document: dict[str, dict[str, str]], path: str | None = None) -> str:
    path = path or settings_path()
    lines: list[str] = []
    preferred_order = [_APP_SECTION, _PROMPTS_SECTION, _SECTION]
    ordered_names = []
    for section_name in preferred_order:
        if section_name in document:
            ordered_names.append(section_name)
    for section_name in document:
        if section_name not in ordered_names:
            ordered_names.append(section_name)

    for section_name in ordered_names:
        section = document.get(section_name, {})
        if not section:
            continue
        lines.append(f"{section_name}:")
        for key, value in section.items():
            value = value or ""
            if "\n" in value:
                lines.append(f"  {key}: |")
                lines.extend(f"    {line}" for line in value.splitlines())
            else:
                lines.append(f"  {key}: {_format_yaml_scalar(value)}")
        lines.append("")
    Path(path).write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return path


def _coerce_str(value, default: str) -> str:
    if value is None:
        return default
    return str(value)


def _load_yaml_section(path: str, section_name: str) -> dict[str, str]:
    document = _load_settings_document(path)
    section = document.get(section_name)
    if not isinstance(section, dict):
        return {}
    return {str(key): _coerce_str(value, "") for key, value in section.items()}


def _dump_yaml_section(path: str, section_name: str, values: dict[str, str]) -> str:
    document = _load_settings_document(path)
    document[section_name] = values
    return _dump_settings_document(document, path)


@dataclass
class AppSettings:
    selected_profile: str = _DEFAULT_PROFILE
    dataset_start_dir: str = ""

    @classmethod
    def load(cls, path: str | None = None) -> "AppSettings":
        path = path or settings_path()
        defaults = cls()
        document = _load_settings_document(path)
        if _APP_SECTION not in document:
            return defaults

        sec = document[_APP_SECTION]
        selected = sec.get("selected_profile", defaults.selected_profile).strip()
        try:
            selected = _validate_profile_name(selected or _DEFAULT_PROFILE)
        except ValueError:
            selected = _DEFAULT_PROFILE
        return cls(
            selected_profile=selected,
            dataset_start_dir=sec.get("dataset_start_dir", defaults.dataset_start_dir).strip(),
        )

    def save(self, path: str | None = None) -> str:
        path = path or settings_path()
        document = _load_settings_document(path)
        document[_APP_SECTION] = {
            "selected_profile": self.selected_profile,
            "dataset_start_dir": self.dataset_start_dir,
        }
        return _dump_settings_document(document, path)


@dataclass
class PromptSettings:
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    user_prompt: str = DEFAULT_USER_PROMPT

    @classmethod
    def load(cls, path: str | None = None) -> "PromptSettings":
        path = path or settings_path()
        defaults = cls()
        document = _load_settings_document(path)
        if _PROMPTS_SECTION not in document:
            return defaults

        sec = document[_PROMPTS_SECTION]
        return cls(
            system_prompt=sec.get("system_prompt", defaults.system_prompt),
            user_prompt=sec.get("user_prompt", defaults.user_prompt),
        )

    def save(self, selected_profile: str, path: str | None = None) -> str:
        path = path or settings_path()
        app_settings = AppSettings.load(path)
        app_settings.selected_profile = selected_profile
        document = _load_settings_document(path)
        document[_APP_SECTION] = {
            "selected_profile": app_settings.selected_profile,
            "dataset_start_dir": app_settings.dataset_start_dir,
        }
        document[_PROMPTS_SECTION] = {
            "system_prompt": self.system_prompt,
            "user_prompt": self.user_prompt,
        }
        return _dump_settings_document(document, path)


def load_active_settings() -> tuple["AppSettings", "LLMSettings", "PromptSettings"]:
    app_settings = AppSettings.load()
    profile_path = _profile_path(app_settings.selected_profile)
    return app_settings, LLMSettings.load(str(profile_path)), PromptSettings.load()


@dataclass
class LLMSettings:
    base_url: str = "http://127.0.0.1:8000/v1"
    api_key: str = ""
    model: str = ""
    max_tokens: int = 1000
    temperature: float = 0.2
    timeout: float = 180.0
    # Sampling sent on every request so the result does not depend on the
    # server's launch-time defaults (aggressive penalties can produce garbage).
    top_p: float = 0.9
    presence_penalty: float = 0.0
    repeat_penalty: float = 1.0
    # auto | original | png | jpeg : how the image is encoded before sending
    vision_image_format: str = "auto"

    @classmethod
    def load(cls, path: str | None = None) -> "LLMSettings":
        path = path or settings_path()
        defaults = cls()
        if not os.path.exists(path):
            return defaults
        sec = _load_yaml_section(path, _SECTION)
        if not sec:
            return defaults

        values = asdict(defaults)
        for f in fields(cls):
            if f.name not in sec:
                continue
            raw = sec[f.name]
            try:
                if f.type == "int" or f.name == "max_tokens":
                    values[f.name] = int(raw)
                elif f.type == "float" or f.name in ("temperature", "timeout"):
                    values[f.name] = float(raw)
                else:
                    values[f.name] = raw
            except (TypeError, ValueError):
                pass  # keep default on malformed value
        return cls(**values)

    def save(self, path: str | None = None) -> str:
        path = path or settings_path()
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        return _dump_yaml_section(
            path,
            _SECTION,
            {k: str(v) for k, v in asdict(self).items()},
        )


# ---------------------------------------------------------------------------
# Image encoding + HTTP call
# ---------------------------------------------------------------------------

def _image_to_data_url(path: str, vision_image_format: str = "auto") -> str:
    """Encode an image file as a base64 ``data:`` URL for the chat payload."""
    fmt = (vision_image_format or "auto").lower().strip()
    suffix = os.path.splitext(path)[1].lower()

    convert_to: str | None = None
    if fmt == "png":
        convert_to = "PNG"
    elif fmt in ("jpeg", "jpg"):
        convert_to = "JPEG"
    elif fmt == "auto" and suffix == ".webp":
        # Many endpoints choke on webp; re-encode to PNG by default.
        convert_to = "PNG"

    if convert_to is None:
        mime, _ = mimetypes.guess_type(path)
        mime = mime or "application/octet-stream"
        with open(path, "rb") as fh:
            b64 = base64.b64encode(fh.read()).decode("utf-8")
        return f"data:{mime};base64,{b64}"

    with Image.open(path) as image:
        if convert_to == "JPEG":
            if image.mode not in ("RGB", "L"):
                image = image.convert("RGB")
            mime = "image/jpeg"
        else:
            if image.mode not in ("RGB", "RGBA"):
                image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
            mime = "image/png"
        buffer = io.BytesIO()
        image.save(buffer, format=convert_to)
        b64 = base64.b64encode(buffer.getvalue()).decode("utf-8")
    return f"data:{mime};base64,{b64}"


def _chat_completions_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    if base.endswith("/v1"):
        return base + "/chat/completions"
    return base + "/v1/chat/completions"


def _models_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/models"):
        return base
    if base.endswith("/v1"):
        return base + "/models"
    return base + "/v1/models"


def list_models(settings: "LLMSettings", timeout: float = 5.0) -> list[str]:
    """Return model ids exposed by the endpoint (empty list on failure)."""
    request = urllib.request.Request(_models_url(settings.base_url))
    if settings.api_key.strip():
        request.add_header("Authorization", f"Bearer {settings.api_key.strip()}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, json.JSONDecodeError, OSError):
        return []
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return []
    ids = []
    for item in data:
        if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip():
            ids.append(item["id"].strip())
    return ids


def caption_output_path(image_path: str, kind: str) -> str:
    """Return the sidecar path for one generated caption output."""
    try:
        extension = CAPTION_OUTPUT_EXTENSIONS[kind]
    except KeyError as exc:
        raise ValueError(f"Unknown caption output kind: {kind}") from exc
    return os.path.splitext(image_path)[0] + extension


def caption_output_paths(image_path: str) -> dict[str, str]:
    """Return all generated sidecar paths for an image."""
    return {
        kind: caption_output_path(image_path, kind)
        for kind in CAPTION_OUTPUT_EXTENSIONS
    }


def missing_caption_outputs(image_path: str) -> list[str]:
    """Return caption outputs that are missing or blank on disk."""
    missing: list[str] = []
    for kind, path in caption_output_paths(image_path).items():
        if not os.path.exists(path):
            missing.append(kind)
            continue
        try:
            if not Path(path).read_text(encoding="utf-8").strip():
                missing.append(kind)
        except OSError:
            missing.append(kind)
    return missing


def write_caption_outputs(image_path: str, outputs: CaptionOutputs):
    """Persist all generated caption outputs next to the image."""
    payloads = {
        "txt": outputs.txt,
        "tag": outputs.tag,
        "ponytags": outputs.ponytags,
    }
    for kind, path in caption_output_paths(image_path).items():
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(payloads[kind])


def _clean_block_content(text: str) -> str:
    lines = text.strip().splitlines()
    while lines and re.fullmatch(r"[-\s]+", lines[0]):
        lines.pop(0)
    while lines and re.fullmatch(r"[-\s]+", lines[-1]):
        lines.pop()
    return "\n".join(lines).strip()


def _strip_trailing_reasoning_noise(text: str) -> str:
    """Drop common reasoning/meta tails that some models append after the answer."""
    cleaned = text.strip()
    cut_patterns = (
        r"\n\s*<think\b",
        r"\n\s*</think>",
        r"\n\s*```(?:thinking|reasoning|analysis)?\b",
        r"\n\s*(?:thinking|reasoning|analysis|notes?|explanation)\s*:",
    )
    for pattern in cut_patterns:
        match = re.search(pattern, cleaned, flags=re.IGNORECASE)
        if match:
            cleaned = cleaned[:match.start()].rstrip()
    return cleaned


def parse_caption_outputs(response_text: str) -> CaptionOutputs | None:
    """Parse a 3-block LLM response into txt/tag/ponytags outputs.

    Expected markers look like ``[BLOCK 1: ...]``, ``[BLOCK 2: ...]``,
    ``[BLOCK 3: ...]`` with arbitrary titles after the number.
    """
    matches = list(
        re.finditer(r"\[\s*BLOCK\s*([123])\s*:[^\]]*\]", response_text, flags=re.IGNORECASE)
    )
    if len(matches) < 3:
        return None

    sections: dict[str, str] = {}
    for index, match in enumerate(matches):
        block_id = match.group(1)
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(response_text)
        sections[block_id] = _strip_trailing_reasoning_noise(
            _clean_block_content(response_text[start:end])
        )

    if not all(sections.get(block_id) for block_id in ("1", "2", "3")):
        return None
    return CaptionOutputs(
        txt=sections["1"],
        tag=sections["2"],
        ponytags=sections["3"],
    )


def _expects_block_output(prompts: PromptSettings) -> bool:
    system_prompt = prompts.system_prompt.upper()
    return "[BLOCK 1" in system_prompt and "[BLOCK 2" in system_prompt and "[BLOCK 3" in system_prompt


def _request_caption(
    settings: LLMSettings,
    system_prompt: str,
    user_prompt: str,
    image_path: str,
) -> str:
    """Send the image to the LLM and return one plain-text response.

    Raises RuntimeError with a user-facing message on any failure.
    """
    model = settings.model.strip()
    if not model:
        # Servers like llama-server expose exactly one model; auto-pick it so
        # the user doesn't have to type the gguf filename by hand.
        available = list_models(settings)
        if available:
            model = available[0]
        else:
            raise RuntimeError(
                "No model name is configured and none could be fetched from the "
                "server. Open LLM settings and set the model (or check the URL)."
            )

    image_url = _image_to_data_url(image_path, settings.vision_image_format)
    payload = {
        "model": model,
        "temperature": settings.temperature,
        "top_p": settings.top_p,
        "presence_penalty": settings.presence_penalty,
        # llama.cpp's name; OpenAI-style servers ignore unknown keys.
        "repeat_penalty": settings.repeat_penalty,
        "max_tokens": settings.max_tokens,
        "messages": [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_prompt},
                    {"type": "image_url", "image_url": {"url": image_url}},
                ],
            },
        ],
    }
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        _chat_completions_url(settings.base_url),
        data=data,
        method="POST",
    )
    request.add_header("Content-Type", "application/json")
    if settings.api_key.strip():
        request.add_header("Authorization", f"Bearer {settings.api_key.strip()}")

    try:
        with urllib.request.urlopen(request, timeout=settings.timeout) as response:
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        raise RuntimeError(f"LLM request failed: HTTP {exc.code}. {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Cannot reach LLM at {settings.base_url}: {exc.reason}"
        ) from exc

    try:
        parsed = json.loads(body)
        choice = parsed["choices"][0]
        message = choice["message"]
        content = message.get("content")
    except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"Unexpected LLM response: {body[:500]}") from exc

    if isinstance(content, list):  # some servers return content parts
        content = "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    caption = (content or "").strip().strip('"').strip()
    if caption:
        return caption

    # Reasoning models may leave content empty and put text in reasoning_content.
    # That text is the model's thinking, not a finished caption, so we don't use
    # it — but we point the user at the real cause.
    if (message.get("reasoning_content") or "").strip():
        raise RuntimeError(
            "The model returned only reasoning/thinking text and no caption. "
            "This is usually a reasoning model or an aggressive sampling setup. "
            "Try a non-reasoning vision model, or relaunch the server without "
            "high presence/repeat penalties."
        )
    finish = choice.get("finish_reason")
    raise RuntimeError(
        f"LLM returned an empty caption (finish_reason={finish}). Check the model "
        "and the server's sampling settings."
    )


def generate_caption(settings: LLMSettings, prompts: PromptSettings, image_path: str) -> str:
    """Generate the detailed plain-text caption used by the main editor."""
    return _request_caption(
        settings,
        prompts.system_prompt,
        prompts.user_prompt,
        image_path,
    )


def generate_caption_outputs(
    settings: LLMSettings,
    prompts: PromptSettings,
    image_path: str,
) -> CaptionOutputs:
    """Generate all caption variants required by the app."""
    combined = _request_caption(
        settings,
        prompts.system_prompt,
        prompts.user_prompt,
        image_path,
    )
    parsed = parse_caption_outputs(combined)
    if parsed is not None:
        return parsed
    if _expects_block_output(prompts):
        logger.error(
            "Structured caption response could not be parsed for %s. Response head: %r",
            image_path,
            combined[:500],
        )
        raise RuntimeError(
            "The model returned an incomplete or malformed 3-block response. "
            "No files were written to avoid mixing partial text with fallback tags. "
            "Increase max_tokens in the LLM profile and try again."
        )

    # Fallback for simpler prompts that ask for only one caption.
    return CaptionOutputs(
        txt=combined,
        tag=_request_caption(
            settings,
            DEFAULT_TAG_SYSTEM_PROMPT,
            DEFAULT_TAG_USER_PROMPT,
            image_path,
        ),
        ponytags=_request_caption(
            settings,
            DEFAULT_PONY_TAG_SYSTEM_PROMPT,
            DEFAULT_PONY_TAG_USER_PROMPT,
            image_path,
        ),
    )


# ---------------------------------------------------------------------------
# Settings dialog
# ---------------------------------------------------------------------------

class _SettingsDialog(Toplevel):
    """Modal dialog for editing and saving LLM connection settings."""

    def __init__(
        self,
        parent,
        profile_name: str,
        settings: LLMSettings,
        on_saved,
    ):
        super().__init__(parent)
        self.title("LLM Connection Settings")
        self.transient(parent)
        self.resizable(False, False)
        self._on_saved = on_saved
        self._profile_name = StringVar(value=profile_name)

        self._base_url = StringVar(value=settings.base_url)
        self._api_key = StringVar(value=settings.api_key)
        self._model = StringVar(value=settings.model)
        self._max_tokens = StringVar(value=str(settings.max_tokens))
        self._temperature = StringVar(value=str(settings.temperature))
        self._top_p = StringVar(value=str(settings.top_p))
        self._presence_penalty = StringVar(value=str(settings.presence_penalty))
        self._repeat_penalty = StringVar(value=str(settings.repeat_penalty))
        self._timeout = StringVar(value=str(settings.timeout))
        self._fmt = StringVar(value=settings.vision_image_format)

        body = Frame(self)
        body.pack(fill=BOTH, expand=True, padx=10, pady=10)

        row = 0
        Label(body, text="Endpoint profile").grid(row=row, column=0, sticky="w", pady=3)
        profile_row = Frame(body)
        profile_row.grid(row=row, column=1, sticky="ew", pady=3)
        profile_row.grid_columnconfigure(0, weight=1)
        self._profile_combo = ttk.Combobox(profile_row, textvariable=self._profile_name)
        self._profile_combo["values"] = available_endpoint_profiles()
        self._profile_combo.grid(row=0, column=0, sticky="ew")
        Button(profile_row, text="Load", command=self._load_profile).grid(
            row=0, column=1, padx=(4, 0)
        )
        row += 1
        row = self._entry(body, row, "OpenAI-compatible base URL", self._base_url)
        row = self._entry(body, row, "API key", self._api_key, show="*")

        # Model: editable combobox + Refresh (leave blank to auto-detect).
        Label(body, text="Model name").grid(row=row, column=0, sticky="w", pady=3)
        model_row = Frame(body)
        model_row.grid(row=row, column=1, sticky="ew", pady=3)
        model_row.grid_columnconfigure(0, weight=1)
        self._model_combo = ttk.Combobox(model_row, textvariable=self._model)
        self._model_combo.grid(row=0, column=0, sticky="ew")
        Button(model_row, text="Refresh", command=self._refresh_models).grid(
            row=0, column=1, padx=(4, 0)
        )
        Label(body, text="(blank = auto-detect)", fg="gray").grid(
            row=row + 1, column=1, sticky="w"
        )
        row += 2

        row = self._entry(body, row, "Max tokens", self._max_tokens)
        row = self._entry(body, row, "Temperature", self._temperature)
        row = self._entry(body, row, "Top-p", self._top_p)
        row = self._entry(body, row, "Presence penalty", self._presence_penalty)
        row = self._entry(body, row, "Repeat penalty", self._repeat_penalty)
        row = self._entry(body, row, "Timeout (s)", self._timeout)

        Label(body, text="Image format").grid(row=row, column=0, sticky="w", pady=3)
        ttk.Combobox(
            body, textvariable=self._fmt, state="readonly", width=28,
            values=("auto", "original", "png", "jpeg"),
        ).grid(row=row, column=1, sticky="ew", pady=3)
        row += 1

        body.grid_columnconfigure(1, weight=1)

        btns = Frame(self)
        btns.pack(fill=X, padx=10, pady=(0, 10))
        Button(btns, text="Save", width=10, command=self._save).pack(side=RIGHT, padx=2)
        Button(btns, text="Cancel", width=10, command=self.destroy).pack(side=RIGHT, padx=2)
        Button(btns, text="Test connection", command=self._test).pack(side=LEFT, padx=2)

        self.grab_set()
        self._base_url_focus()

    def _base_url_focus(self):
        self.after(100, self.focus_force)

    def _set_fields_from_settings(self, settings: "LLMSettings"):
        self._base_url.set(settings.base_url)
        self._api_key.set(settings.api_key)
        self._model.set(settings.model)
        self._max_tokens.set(str(settings.max_tokens))
        self._temperature.set(str(settings.temperature))
        self._top_p.set(str(settings.top_p))
        self._presence_penalty.set(str(settings.presence_penalty))
        self._repeat_penalty.set(str(settings.repeat_penalty))
        self._timeout.set(str(settings.timeout))
        self._fmt.set(settings.vision_image_format)

    def _current_settings(self) -> "LLMSettings":
        """Snapshot the connection fields (URL/key) for probing the server."""
        return LLMSettings(
            base_url=self._base_url.get().strip() or "http://127.0.0.1:8000/v1",
            api_key=self._api_key.get().strip(),
        )

    def _load_profile(self):
        try:
            profile_name = _validate_profile_name(self._profile_name.get())
        except ValueError as exc:
            messagebox.showerror("Invalid profile", str(exc), parent=self)
            return

        profile_path = _profile_path(profile_name)
        if not profile_path.exists():
            messagebox.showinfo(
                "New profile",
                "This profile does not exist yet. Adjust the fields and click Save to create it.",
                parent=self,
            )
            self._set_fields_from_settings(LLMSettings())
            return

        self._set_fields_from_settings(LLMSettings.load(str(profile_path)))
        messagebox.showinfo(
            "Profile loaded",
            f'Loaded endpoint profile "{profile_name}".',
            parent=self,
        )

    def _refresh_models(self):
        models = list_models(self._current_settings())
        if not models:
            messagebox.showwarning(
                "No models",
                "Could not fetch models. Check the base URL and that the server is running.",
                parent=self,
            )
            return
        self._model_combo["values"] = models
        if not self._model.get().strip():
            self._model.set(models[0])

    def _test(self):
        models = list_models(self._current_settings())
        if models:
            messagebox.showinfo(
                "Connection OK",
                "Server reachable. Available models:\n  " + "\n  ".join(models),
                parent=self,
            )
            self._model_combo["values"] = models
        else:
            messagebox.showerror(
                "Connection failed",
                "Could not reach the server or list its models.\n"
                "Check the base URL (e.g. http://127.0.0.1:8080/v1) and that the "
                "server is running.",
                parent=self,
            )

    def _entry(self, parent, row, label, var, show=None):
        Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=3)
        Entry(parent, textvariable=var, width=40, show=show).grid(
            row=row, column=1, sticky="ew", pady=3
        )
        return row + 1

    def _save(self):
        try:
            profile_name = _validate_profile_name(self._profile_name.get())
            max_tokens = int(self._max_tokens.get().strip())
            temperature = float(self._temperature.get().strip())
            top_p = float(self._top_p.get().strip())
            presence_penalty = float(self._presence_penalty.get().strip())
            repeat_penalty = float(self._repeat_penalty.get().strip())
            timeout = float(self._timeout.get().strip())
        except ValueError as exc:
            if "Profile name" not in str(exc):
                exc = ValueError(
                    "Max tokens must be an integer; temperature, top-p, penalties and "
                    "timeout must be numbers."
                )
            messagebox.showerror(
                "Invalid value",
                str(exc),
                parent=self,
            )
            return

        settings = LLMSettings(
            base_url=self._base_url.get().strip() or "http://127.0.0.1:8000/v1",
            api_key=self._api_key.get().strip(),
            model=self._model.get().strip(),
            max_tokens=max_tokens,
            temperature=temperature,
            top_p=top_p,
            presence_penalty=presence_penalty,
            repeat_penalty=repeat_penalty,
            timeout=timeout,
            vision_image_format=self._fmt.get().strip() or "auto",
        )
        try:
            settings.save(str(_profile_path(profile_name)))
        except OSError as exc:
            messagebox.showerror("Save failed", str(exc), parent=self)
            return
        self._profile_combo["values"] = available_endpoint_profiles()
        self._on_saved(profile_name, settings)
        self.destroy()


# ---------------------------------------------------------------------------
# Controller wiring into the main app
# ---------------------------------------------------------------------------

class AutoCaptioner:
    """Glue between the main app and the captioning logic.

    Owns the loaded settings and provides the two button commands. Generation
    runs on a worker thread so the Tk UI stays responsive; the result is
    applied back on the main thread via ``root.after``.
    """

    def __init__(self, app):
        self.app = app
        self.app_settings, self.settings, self.prompts = load_active_settings()
        self._busy = False
        self.button: Button | None = None  # "Auto-caption", set by main.py
        self.batch_button: Button | None = None  # "Caption all", set by main.py
        self._batch_running = False
        self._batch_cancel = False
        self._batch_errors_detail: list[str] = []
        self._next_request_id = 0
        self._active_request_id: int | None = None
        self._detached_request_ids: set[int] = set()
        self._latest_request_by_path: dict[str, int] = {}

    # -- button commands ---------------------------------------------------

    def open_settings(self):
        _SettingsDialog(
            self.app.root,
            self.app_settings.selected_profile,
            self.settings,
            self._apply_settings,
        )

    def _apply_settings(
        self,
        profile_name: str,
        settings: LLMSettings,
    ):
        self.app_settings.selected_profile = profile_name
        self.settings = settings

    def generate_for_current(self):
        if self._active_request_id is not None:
            self.stop_waiting_for_current()
            return
        if self._busy:
            return
        if not getattr(self.app, "current_image", None):
            messagebox.showinfo("No image", "Open an image first.")
            return

        rel_path = self.app.current_image
        image_path = self.app.db._abs(rel_path)
        self._next_request_id += 1
        request_id = self._next_request_id
        self._active_request_id = request_id
        self._latest_request_by_path[rel_path] = request_id
        self._set_busy(True)
        threading.Thread(
            target=self._worker,
            args=(request_id, self.settings, self.prompts, rel_path, image_path),
            daemon=True,
        ).start()

    def stop_waiting_for_current(self):
        request_id = self._active_request_id
        if request_id is None:
            return
        self._detached_request_ids.add(request_id)
        self._active_request_id = None
        self._set_busy(False)
        logger.info("Detached UI waiting for LLM caption request %s", request_id)

    # -- worker ------------------------------------------------------------

    def _worker(
        self,
        request_id: int,
        settings: LLMSettings,
        prompts: PromptSettings,
        rel_path: str,
        image_path: str,
    ):
        try:
            logger.info("Starting LLM caption generation for %s", image_path)
            outputs = generate_caption_outputs(settings, prompts, image_path)
            logger.info("LLM caption generation finished for %s", image_path)
            self.app.root.after(0, self._on_success, request_id, rel_path, image_path, outputs)
        except Exception as exc:  # surface any failure to the user
            logger.exception("LLM caption generation failed for %s", image_path)
            self.app.root.after(0, self._on_error, request_id, rel_path, image_path, str(exc))

    def _on_success(
        self,
        request_id: int,
        rel_path: str,
        image_path: str,
        outputs: CaptionOutputs,
    ):
        detached = request_id in self._detached_request_ids
        if self._active_request_id == request_id:
            self._active_request_id = None
            self._set_busy(False)
        self._detached_request_ids.discard(request_id)
        if self._latest_request_by_path.get(rel_path) != request_id:
            logger.info(
                "Discarding superseded LLM caption result for %s (request %s)",
                image_path,
                request_id,
            )
            return
        # Still on the same image: show it in the editor for review/save.
        if not detached and self.app.current_image == rel_path:
            self._persist_to_image(rel_path, image_path, outputs, False)
            self.app.pending_caption_outputs = None
            self.app._set_caption_editors(outputs)
            return
        # User moved on: persist the caption to the original image directly,
        # so the result is never lost.
        self._persist_to_image(
            rel_path,
            image_path,
            outputs,
            notify=True,
            refresh_editor=self.app.current_image != rel_path,
        )

    def _persist_to_image(
        self,
        rel_path: str,
        image_path: str,
        outputs: CaptionOutputs,
        notify: bool = True,
        refresh_editor: bool = True,
    ) -> bool:
        """Write generated outputs to sidecar files and sync the main caption state.

        Returns True on success. With ``notify`` an info box is shown (used for
        single background generations); the batch run keeps it quiet.
        """
        app = self.app
        try:
            write_caption_outputs(image_path, outputs)
            logger.info(
                "Saved LLM outputs for %s (.txt/.tag/.ponytags)",
                image_path,
            )
        except OSError as exc:
            logger.exception("Failed to save LLM outputs for %s", image_path)
            if notify:
                messagebox.showerror(
                    "Auto-caption save failed",
                    f"Could not write caption for {os.path.basename(image_path)}: {exc}",
                )
            return False

        # Keep the DB / list / thumbnail dot aligned with what's on disk.
        try:
            app.db.update_caption(rel_path, outputs.txt)
        except Exception:
            pass
        try:
            app.thumb_view.refresh_caption_dot(rel_path)
        except Exception:
            pass
        if app.file_list.exists(rel_path):
            vals = app.file_list.item(rel_path, "values")
            disp = vals[0] if vals else app._reldisp(rel_path)
            lengths = app.db.get_caption_lengths()
            app.file_list.item(
                rel_path,
                values=(disp, app._caption_lengths_text(lengths.get(rel_path, (0, 0, 0)))),
            )
        if app._sort_state.get("col") == "len":
            app._apply_current_sort()
        # If this image happens to be the one currently open, refresh the editor.
        if refresh_editor and app.current_image == rel_path:
            app._set_caption_editors(outputs)

        if notify:
            messagebox.showinfo(
                "Auto-caption saved",
                f"Caption for {os.path.basename(image_path)} was generated and "
                "saved while you worked on another image.",
            )
        return True

    # -- batch: caption all images without a caption -----------------------

    def generate_for_all_missing(self):
        # If a batch is already running, this button acts as Stop.
        if self._batch_running:
            self._batch_cancel = True
            if self.batch_button is not None:
                self.batch_button.config(text="Stopping…", state=DISABLED)
            return
        if self._busy:
            return

        app = self.app
        if not app.all_image_files:
            messagebox.showinfo("No images", "Open a folder first.")
            return
        try:
            missing = {
                rp for rp in app.all_image_files
                if missing_caption_outputs(app.db._abs(rp))
            }
        except Exception as exc:
            messagebox.showerror("Auto-caption", f"Could not query the database: {exc}")
            return
        targets = [rp for rp in app.all_image_files if rp in missing]
        if not targets:
            messagebox.showinfo("Auto-caption", "All images already have a caption.")
            return
        if not messagebox.askyesno(
            "Caption all missing",
            f"Generate captions for {len(targets)} image(s) without a caption?\n"
            "This may take a while. You can keep working; click the button again to stop.",
        ):
            return

        self._busy = True
        self._batch_running = True
        self._batch_cancel = False
        if self.button is not None:
            self.button.config(state=DISABLED)
        if self.batch_button is not None:
            self.batch_button.config(text="Stop", state=NORMAL)
        threading.Thread(
            target=self._batch_worker,
            args=(self.settings, self.prompts, targets),
            daemon=True,
        ).start()

    def _batch_worker(
        self,
        settings: LLMSettings,
        prompts: PromptSettings,
        targets: list[str],
    ):
        total = len(targets)
        done = 0
        errors = 0
        for rp in targets:
            if self._batch_cancel:
                break
            image_path = self.app.db._abs(rp)
            try:
                logger.info("Starting batch LLM caption generation for %s", image_path)
                outputs = generate_caption_outputs(settings, prompts, image_path)
                logger.info("Batch LLM caption generation finished for %s", image_path)
            except Exception as exc:
                logger.exception("Batch LLM caption generation failed for %s", image_path)
                errors += 1
                self.app.root.after(0, self._batch_note_error, os.path.basename(image_path), str(exc))
            else:
                self.app.root.after(0, self._persist_to_image, rp, image_path, outputs, False)
            done += 1
            self.app.root.after(0, self._batch_progress, done, total)
        self.app.root.after(0, self._batch_done, done, total, errors, self._batch_cancel)

    def _batch_progress(self, done: int, total: int):
        # Reuse the thumbnail progress widgets; override the label wording.
        self.app._set_thumb_progress(done, total)
        if done < total:
            self.app.thumb_progress_label.config(
                text=f"Captioning {done}/{total} ({total - done} left)"
            )

    def _batch_note_error(self, name: str, message: str):
        # Keep a short rolling note in the label; full summary comes at the end.
        self._batch_errors_detail.append(f"{name}: {message}")

    def _batch_done(self, done: int, total: int, errors: int, cancelled: bool):
        self.app._set_thumb_progress(total, total)  # hide the bar/label
        self._busy = False
        self._batch_running = False
        if self.button is not None:
            self.button.config(state=NORMAL)
        if self.batch_button is not None:
            self.batch_button.config(text="Caption all", state=NORMAL)
        ok = done - errors
        summary = (
            f"{'Stopped. ' if cancelled else ''}Captioned {ok} image(s)"
            + (f", {errors} failed." if errors else ".")
        )
        if self._batch_errors_detail:
            summary += "\n\nFailures:\n" + "\n".join(self._batch_errors_detail[:10])
            if len(self._batch_errors_detail) > 10:
                summary += f"\n… and {len(self._batch_errors_detail) - 10} more."
        self._batch_errors_detail = []
        (messagebox.showwarning if errors else messagebox.showinfo)(
            "Auto-caption batch", summary
        )

    def _on_error(self, request_id: int, rel_path: str, image_path: str, message: str):
        detached = request_id in self._detached_request_ids
        if self._active_request_id == request_id:
            self._active_request_id = None
            self._set_busy(False)
        self._detached_request_ids.discard(request_id)
        if self._latest_request_by_path.get(rel_path) != request_id:
            logger.info(
                "Ignoring superseded LLM caption error for %s (request %s): %s",
                image_path,
                request_id,
                message,
            )
            return
        if detached:
            messagebox.showwarning(
                "Background auto-caption failed",
                f"{os.path.basename(image_path)}: {message}",
            )
            return
        messagebox.showerror("Auto-caption failed", message)

    def _set_busy(self, busy: bool):
        self._busy = busy
        if self.button is not None:
            self.button.config(
                state=NORMAL,
                text="Stop waiting" if busy else "Auto-caption",
            )
