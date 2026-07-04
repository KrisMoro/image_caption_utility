# Project Context & AI Guidelines: Image Caption Utility

## 1. Objective

Image Caption Utility is a Python/Tkinter desktop utility for browsing local
image folders and editing sidecar `.txt` captions. The project supports manual
caption cleanup, metadata prompt extraction, thumbnail navigation, folder
watching, and optional AI auto-captioning through an OpenAI-compatible vision
endpoint.

The immediate goal is to stabilize the current compact desktop app, add basic
test/smoke coverage, and then migrate toward a cleaner module structure without
breaking existing GUI workflows.

## 2. Infrastructure & Tech Stack

- **Language:** Python 3.13 in the repo virtual environment.
- **Runtime:** Use the repository virtual environment.
  - macOS/Linux: `.venv/bin/python`
  - Windows PowerShell: `.\.venv\Scripts\python.exe`
- **UI:** Tkinter with `tkinterdnd2` for drag-and-drop.
- **Images:** Pillow.
- **Translation:** `deep_translator`.
- **Filesystem watching:** `watchdog` when available.
- **Metadata/cache:** SQLite thumbnail database stored as `thumbs.sqlite` in
  opened image folders.
- **AI captioning:** OpenAI-compatible HTTP API implemented in
  `src/image_caption_utility/captioning.py`
  without the OpenAI Python package.

## 3. Cross-Platform Path Policy

This project may be edited on both macOS and Windows. Treat repository-relative
paths as canonical in code, tests, docs, and agent notes. Absolute paths are
machine-local hints only.

- Refer to project files as `main.py`, `src/image_caption_utility/...`,
  `tests/...`, etc.
- Do not hard-code `/Users/...` or `C:\...` paths into source code.
- When docs need a local path, place it in a clearly marked local environment
  section.
- Prefer `pathlib.Path` for new filesystem code.
- Keep DB paths relative to the opened image folder, matching the current
  `db.py` model.

Known local paths:

| Environment | Purpose | Path |
| --- | --- | --- |
| macOS | Current repo checkout | `/Users/morot/Projects/Python_Projects/image_caption_utility` |
| Windows | Repo checkout | TBD on first Windows session |
| macOS | Wiki LLM vault | `/Users/morot/Library/CloudStorage/OneDrive-Личная/Obsidian/Wiki LLM/` |
| Windows | Wiki LLM vault | TBD on first Windows session |

## 4. Current Directory Structure

```text
image_caption_utility/
├── AGENTS.md                       # Repo-local context for coding agents
├── README.md                       # User-facing feature and run notes
├── GUI_control_hierarchy.md        # UI layout map
├── main.py                         # Thin compatibility launcher
├── auto_caption_settings.yaml      # Active profile + shared caption-prompt + app settings
├── auto_caption_settings.example.yaml # Sanitized settings template
├── llm_endpoints/                  # Per-endpoint LLM profile .yaml files
├── src/
│   └── image_caption_utility/
│       ├── __init__.py
│       ├── app.py                  # Tkinter application shell and workflow
│       ├── captioning.py           # LLM settings dialog and caption workers
│       ├── db.py                   # SQLite image metadata and thumbnail cache
│       ├── metadata.py             # Embedded prompt/caption extraction
│       ├── thumbnails.py           # Virtualized thumbnail grid
│       └── ui/
│           └── __init__.py         # Placeholder for planned UI split
├── tests/
│   ├── __init__.py
│   └── test_imports.py             # Import/settings smoke tests
├── requirements.txt
├── screen.png
└── LICENSE
```

## 5. Candidate Target Structure

This is a migration direction, not the current state. Move one module at a time
only after smoke tests exist.

```text
image_caption_utility/
├── src/
│   └── image_caption_utility/
│       ├── app.py                  # Tk app orchestration
│       ├── db.py                   # SQLite and metadata cache
│       ├── thumbnails.py           # Thumbnail worker/grid logic
│       ├── metadata.py             # Image embedded-text extraction
│       ├── captioning.py           # LLM request/response core
│       └── ui/
│           ├── main_window.py
│           └── settings_dialog.py
├── tests/
├── main.py                         # Thin launcher
├── AGENTS.md
└── requirements.txt
```

## 6. Development Approach

- Use a branch for structural work. Current structure/context branch:
  `project-structure-context`.
- Prefer small, behavior-preserving steps over large rewrites.
- Add or update smoke tests before moving modules.
- Keep GUI behavior stable: caption autosave, navigation, filtering, thumbnail
  selection, delete/rename/move, and batch auto-captioning are core workflows.
- Keep repo context updated after meaningful project decisions.
- Do not copy secrets into Wiki LLM, docs, examples, tests, or logs.
- Keep `auto_caption_settings.yaml` tracked for now because it is currently part
  of app functionality. Later work may move runtime settings to user-local
  storage or template-based initialization.

## 7. Key Components

| Module | Description | Current test status |
| --- | --- | --- |
| `main.py` | Thin compatibility launcher that adds `src/` to `sys.path` and runs the app | smoke tested |
| `src/image_caption_utility/app.py` | Tkinter UI, image navigation, file operations, filtering, folder watcher, app lifecycle, title/path updates, list-view length display, and file-operation logging | smoke import only |
| `src/image_caption_utility/captioning.py` | YAML-backed LLM/app settings, image data URL encoding, `/models`, `/chat/completions`, three-output caption parsing/saving, caption worker logging, reasoning-noise stripping, and single-request UI detach/stop-waiting behavior | smoke tested |
| `src/image_caption_utility/metadata.py` | Extracts embedded text from EXIF, PNG info chunks, and ComfyUI prompt JSON | smoke import only |
| `src/image_caption_utility/db.py` | SQLite DB for image rows, caption cache, thumbnail cache, and sidecar completeness state (`0/1/2`) | smoke import only |
| `src/image_caption_utility/thumbnails.py` | Virtualized thumbnail grid, scrolling, keyboard navigation, thumbnail worker polling, and red/yellow/green completeness dots | smoke import only |
| `src/image_caption_utility/logging_utils.py` | Rotating file logger setup plus uncaught exception hooks for app and worker threads | smoke import via `main` |

## 8. Known Patterns & Gotchas

1. **Use the venv:** Always run Python commands through the repo virtualenv:
   `.venv/bin/python` on macOS/Linux or `.\.venv\Scripts\python.exe` on Windows.
2. **Bytecode cache sandboxing:** In Codex/sandboxed runs, set
   `PYTHONPYCACHEPREFIX=/private/tmp/image-caption-pycache-check` to avoid
   Python writing bytecode outside the workspace. On Windows, use a temp path
   under `$env:TEMP`.
3. **GUI verification:** Full verification requires a desktop Tk session. Import
   smoke tests are useful but do not validate dialogs, drag-and-drop, or image
   rendering.
4. **Config state:** `auto_caption_settings.yaml` is tracked for now and stores
   the selected LLM profile plus app-level options such as dataset picker
   defaults and shared system/user caption prompts.
   Per-endpoint configs live in `llm_endpoints/` and can contain local
   endpoint values. Do not duplicate secrets into docs or wiki pages.
5. **Generated state:** `thumbs.sqlite` is generated inside opened image folders
   and should not be committed.
6. **Requirements encoding:** `requirements.txt` has been observed as UTF-16 LE;
   normalize this before improving install/package workflows.
7. **Metadata extraction history:** `main.py` previously referenced a missing
   `extract_text_nodes`; current code uses `extract_caption()`.
8. **Threading:** `captioning.py`, `thumbnails.py`, and watchdog integration use
   background threads. UI updates must return to the Tk main thread via
   `root.after`.
9. **Structured caption contract:** The current prompt expects a strict
   `BLOCK 1 / BLOCK 2 / BLOCK 3` response. If the model returns an incomplete
   three-block reply, the app now raises a visible error and logs it instead of
   silently mixing partial text with fallback tag generations. Increase
   `max_tokens` in the endpoint profile before treating it as a parsing bug.
   Some reasoning-capable models may still append thinking text; the parser now
   strips common trailing reasoning noise (`<think>`, `Reasoning:`, etc.) after
   the structured answer when possible.
10. **Caption completeness state:** `db.py` stores `has_caption` as
    `0 = no txt`, `1 = txt exists but tag/ponytags incomplete`, `2 = all three
    sidecars exist and are non-empty`. Thumbnail dots use red/yellow/green for
    these states.
11. **List length column:** The list view length column now shows
    `txt/tag/ponytags` byte sizes, not just `.txt` length.
12. **Logging:** Runtime logs are written to
    `logs/image_caption_utility.log`. File saves, rename/move/delete actions,
    LLM processing start/finish, and uncaught exceptions should leave traces
    there.
13. **Path model:** `db.py` stores image paths relative to the opened folder with
    forward slashes, even on macOS/Windows-style displays.
14. **Tkinter/macOS residual issue:** The thumbnail grid still has unreliable
    trackpad gesture scrolling on macOS/Tkinter even after event-binding
    improvements. Treat this as an open UI bug, not a resolved behavior.
15. **Do not casually rewrite tracked settings:** Preserve
    `auto_caption_settings.yaml` unless the task is explicitly about settings
    migration or sanitization.
16. **Prompt policy split:** The active shared prompt now explicitly separates
    roles across blocks:
    `BLOCK 1` is visibility-first current-frame description;
    `BLOCK 2` is SDXL/Illustrious-oriented training tags;
    `BLOCK 3` is Pony-oriented training tags.
    Canonical identity traits such as recurring hair accents or character
    markings may stay consistent in tag blocks for LoRA utility, but Block 1
    should not claim they are clearly visible unless the current frame supports
    that.
17. **Single auto-caption stop behavior:** The `Auto-caption` button now turns
    into `Stop waiting` for single-image generation. This detaches the UI from
    the in-flight request without force-cancelling the backend HTTP call. Late
    results may still be saved to sidecars, but should not overwrite the active
    editor state unexpectedly.
18. **Caption editor layout:** The lower-left work area now uses editable
    `TXT`, `TAG`, and `PONY` tabs. The right-side notebook is again reserved
    for `EXIF` and `Translate`. `Save` / `Cancel` now operate on all three
    sidecar editors, not only `.txt`.

## 9. Verification

Compile all Python modules on macOS/Linux:

```bash
PYTHONPYCACHEPREFIX=/private/tmp/image-caption-pycache-check .venv/bin/python -m py_compile main.py src/image_caption_utility/*.py src/image_caption_utility/ui/*.py tests/*.py
```

Compile all Python modules on Windows PowerShell:

```powershell
$env:PYTHONPYCACHEPREFIX = "$env:TEMP\image-caption-pycache-check"
.\.venv\Scripts\python.exe -m py_compile main.py .\src\image_caption_utility\*.py .\src\image_caption_utility\ui\*.py .\tests\*.py
```

Non-GUI import smoke check on macOS/Linux:

```bash
PYTHONPYCACHEPREFIX=/private/tmp/image-caption-pycache-check .venv/bin/python - <<'PY'
import main
print("import main OK")
PY
```

Non-GUI import smoke check on Windows PowerShell:

```powershell
$env:PYTHONPYCACHEPREFIX = "$env:TEMP\image-caption-pycache-check"
.\.venv\Scripts\python.exe -c "import main; print('import main OK')"
```

Run the desktop app on macOS/Linux:

```bash
.venv/bin/python main.py
```

Run the desktop app on Windows PowerShell:

```powershell
.\.venv\Scripts\python.exe main.py
```

Run smoke tests on macOS/Linux:

```bash
PYTHONPYCACHEPREFIX=/private/tmp/image-caption-pycache-check .venv/bin/python -m unittest discover -s tests
```

Run smoke tests on Windows PowerShell:

```powershell
$env:PYTHONPYCACHEPREFIX = "$env:TEMP\image-caption-pycache-check"
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

## 10. Wiki LLM

Canonical project memory lives in the user's Wiki LLM vault:

```text
/Users/morot/Library/CloudStorage/OneDrive-Личная/Obsidian/Wiki LLM/
```

Project page:

```text
wiki/projects/image-caption-utility.md
```

The vault path is machine-local; use the path from the Cross-Platform Path
Policy section for the current environment.

When project decisions change, update the repo `AGENTS.md` and the Wiki LLM
project page or log as appropriate.
