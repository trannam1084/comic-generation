"""Private request-scoped diagnostics; no global last result or public story logging."""

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import mkdtemp
from uuid import uuid4

_CURRENT = ContextVar("comic_run_recorder", default=None)


class RecordingError(RuntimeError):
    """Safe error: paths, raw outputs and underlying write errors are private."""

    def __init__(self):
        super().__init__("Không ghi được diagnostic private; dừng lần chạy.")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _hash(value):
    return hashlib.sha256(value.encode("utf-8", errors="surrogatepass")).hexdigest()


def source_identity(root: Path) -> dict:
    """Read local Git identity only; extracted source without Git remains unavailable."""
    try:
        commit = subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "HEAD"], stderr=subprocess.DEVNULL,
            timeout=2, text=True,
        ).strip()
        dirty = bool(subprocess.check_output(
            ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
            stderr=subprocess.DEVNULL, timeout=2,
        ))
        return {"commit": commit, "tracked_changes": dirty}
    except (OSError, subprocess.SubprocessError):
        return {"commit": None, "tracked_changes": None}


def _validation(report, raw_allowed):
    if report is None:
        return None
    data = report.model_dump(mode="json")
    if raw_allowed:
        return data
    return {k: v for k, v in data.items() if k not in {"raw_output", "pydantic_errors", "issues"}} | {
        "issues": [{k: i[k] for k in ("code", "severity", "location")} for i in data["issues"]],
        "raw_sha256": _hash(report.raw_output) if report.raw_output is not None else None,
    }


class RunRecorder:
    """One private directory per request. Writes fail closed; incomplete runs stay incomplete."""

    def __init__(self, root: Path, *, served_roots: tuple[Path, ...], source: dict,
                 summary: object, raw_allowed: bool = False, run_id: str | None = None):
        self.run_id = run_id if run_id is not None else uuid4().hex
        self.raw_allowed = raw_allowed
        self._failed = False
        try:
            root = Path(root).absolute()
            if any(p.is_symlink() for p in (root, *root.parents)):
                raise RecordingError()
            canonical = root.resolve()
            for served in served_roots:
                served = Path(served).resolve()
                if canonical.is_relative_to(served) or served.is_relative_to(canonical):
                    raise RecordingError()
            root.mkdir(parents=True, mode=0o700, exist_ok=True)
            os.chmod(root, 0o700)
            self.directory = Path(mkdtemp(prefix=f"run-{self.run_id}-", dir=root))
            self.data = {
                "schema_version": "real-run-diagnostics-v2", "run_id": self.run_id,
                "started_utc": _now(), "finished_utc": None, "source": source,
                "raw_capture_authorized": raw_allowed,
                "input_sha256": _hash(summary) if isinstance(summary, str) else None,
                "controller_status": "not_reached", "attempt_count": 0,
                "initial_attempts": 0, "repair_attempts": 0,
                "sdxl_generate_invocations": 0, "sdxl_scene_calls": 0,
                "flux_generate_invocations": 0, "flux_scene_calls": 0,
                "internal_model_generate_count": None, "configuration": None,
                "attempts": [], "gates": {k: {"status": "not_reached", "executed": False,
                    "execution_state": "not_reached"} for k in
                    ("character", "content", "language")},
                "outcome": "in_progress", "semantic_validity": "not_checked",
                "output_provenance": None, "events": [],
            }
            if raw_allowed and isinstance(summary, str):
                self.data["original_summary"] = summary
            self._write()
        except Exception as exc:
            raise RecordingError() from exc

    def _write(self):
        """Atomic 0600 JSON, no unsafe exception text in the display contract."""
        if self._failed:
            raise RecordingError()
        temporary = self.directory / (uuid4().hex + ".tmp")
        try:
            encoded = json.dumps(self.data, ensure_ascii=True, allow_nan=False, indent=2).encode("utf-8")
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(temporary, flags, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(encoded)
                stream.flush()
            os.replace(temporary, self.directory / "diagnostics.json")
        except Exception as exc:
            self._failed = True
            raise RecordingError() from exc
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass  # Private partial temp stays 0600; never expose its path in cleanup errors.

    def controller(self, result=None, *, attempts=(), status="controller_exception"):
        """Capture the existing result once, without another backend/controller invocation."""
        attempts = result.attempts if result is not None else attempts
        self.data["controller_status"] = result.status if result is not None else status
        self.data["attempt_count"] = len(attempts)
        self.data["initial_attempts"] = sum(a.generation_kind == "initial" for a in attempts)
        self.data["repair_attempts"] = sum(a.generation_kind == "repair" for a in attempts)
        records = []
        for attempt in attempts:
            row = {
                "attempt_index": attempt.attempt_index, "kind": attempt.generation_kind,
                "raw_sha256": _hash(attempt.raw_output) if attempt.raw_output is not None else None,
                "raw_output_preservation": attempt.raw_output_preservation,
                "validation_report": _validation(attempt.validation_report, self.raw_allowed),
                "backend_metadata": attempt.backend_metadata, "metadata_status": attempt.metadata_status,
                "failure_category": attempt.failure_category, "backend_wall_seconds": attempt.elapsed_seconds,
                "feedback": None,
            }
            if self.raw_allowed:
                row["raw_output"] = attempt.raw_output
            if attempt.feedback is not None:
                feedback = attempt.feedback.model_dump(mode="json")
                row["feedback_sha256"] = _hash(json.dumps(feedback, ensure_ascii=False, sort_keys=True))
                row["feedback"] = feedback if self.raw_allowed else {
                    "attempt_index": attempt.feedback.attempt_index,
                    "original_summary_sha256": _hash(attempt.feedback.original_summary),
                    "previous_raw_sha256": _hash(attempt.feedback.previous_raw_output),
                    "errors": [{k: i[k] for k in ("code", "severity", "location")} for i in feedback["errors"]],
                    "story_fields": "redacted; exact capture requires --record-private-raw",
                }
            records.append(row)
        self.data["attempts"] = records
        if result is not None:
            self.data["controller_wall_seconds"] = result.elapsed_seconds
            self.data["controller_failure_category"] = result.failure_category
        self._write()

    def gate_started(self, name):
        self.data["gates"][name] = {"status": "running", "executed": True,
                                     "execution_state": "running"}
        self._write()

    def gate_error(self, name):
        # Do not persist arbitrary exception messages or call failure a completed check.
        self.data["gates"][name] = {"status": "error", "executed": True,
                                     "execution_state": "error"}
        self._write()

    def gate(self, name, report):
        data = report.model_dump(mode="json")
        # Rule evidence quotes and ending spans are private story text too.
        if not self.raw_allowed:
            for issue in data.get("issues", []):
                issue.pop("evidence", None)
            if isinstance(data.get("ending"), dict):
                quote = data["ending"].pop("quote", None)
                data["ending"]["quote_sha256"] = _hash(quote) if quote is not None else None
        data.update(executed=True, execution_state="completed")
        if name in {"character", "content"}:
            abstentions = data.get("abstentions", [])
            data["status"] = ("blocked" if data.get("blocked") else
                "abstained" if name == "character" and not data.get("checked_comparisons", 0) else
                "not_blocked_with_abstentions" if name == "content" and abstentions else
                "checked_with_abstentions" if abstentions else "checked_not_blocked")
        self.data["gates"][name] = data
        if name in {"character", "content"} and data.get("semantic_validity") == "failed":
            self.data["semantic_validity"] = "failed"
        self._write()

    def event(self, kind, data):
        if kind == "configuration":
            self.data["configuration"] = data
        elif kind == "language_advisory":
            gate = self.data["gates"].get("language", {})
            if gate.get("status") == "uncertain" and gate.get("execution_state") == "completed":
                gate["strict_policy_blocked"] = gate.get("blocked", False)
                gate["blocked"] = False
                gate["status"] = "uncertain_advisory"
                gate["operator_override"] = True
        elif kind == "flux_generate":
            self.data["flux_generate_invocations"] += 1
        elif kind == "flux_call":
            self.data["flux_scene_calls"] += 1
        elif kind == "sdxl_generate":
            self.data["sdxl_generate_invocations"] += 1
        elif kind == "sdxl_call":
            self.data["sdxl_scene_calls"] += 1
        elif kind == "output":
            self.data["output_provenance"] = data
        self.data["events"].append({"kind": kind, "utc": _now(), "data": data})
        self._write()

    def finish(self, outcome):
        self.data["outcome"] = outcome
        self.data["finished_utc"] = _now()
        self._write()

    def public_summary(self):
        """No hashes, raw, quotes, paths or arbitrary backend diagnostics."""
        gates = []
        for name, value in self.data["gates"].items():
            status = value.get("status")
            if status is None:
                status = "blocked" if value.get("blocked") else "not_blocked; semantic not_checked"
            elif value.get("blocked"):
                status += "; blocked"
            gates.append(f"{name}={status}")
        return (f"run_id={self.run_id}\ncontroller={self.data['controller_status']}; "
                f"initial={self.data['initial_attempts']}; repairs={self.data['repair_attempts']}\n"
                + "\n".join(gates) + f"\nsemantic_validity={self.data['semantic_validity']}")


def record_output(storyboard, prompts, images, comic_path):
    """Hash actual artifacts without saving source images or inventing PNG provenance."""
    recorder = _CURRENT.get()
    if recorder is None:
        return
    files = [comic_path] + [comic_path.parent / f"panel_{i}.png" for i in range(1, 5)]
    data = {
        "files": [{"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
                  for p in files if p.is_file()],
        "storyboard_sha256": _hash(storyboard.model_dump_json()),
        "final_prompts_sha256": _hash(json.dumps([{"scene_index": p.scene_index, "prompt": p.prompt,
            "negative_prompt": p.negative_prompt, "character_ids": p.character_ids} for p in prompts],
            ensure_ascii=False, sort_keys=True)),
        "images": [{"scene_index": i.scene_index, "seed": i.seed, "backend": i.backend,
                    "elapsed_seconds": i.elapsed_sec,
                    "pixels_sha256": hashlib.sha256(i.image.tobytes()).hexdigest(),
                    "parameters": {k: i.params[k] for k in ("repo_id", "revision", "dtype", "variant",
                        "scheduler", "num_inference_steps", "guidance_scale", "height", "width", "device", "quantization", "offload",
                        "max_sequence_length", "negative_prompt_policy", "execution_mode", "expected_scheduler",
                        "peak_allocated_vram_bytes", "process_max_rss_bytes", "quantization_verification") if k in i.params}}
                   for i in images],
    }
    # Exact source PNGs are private evidence, opt-in together with story/raw retention.
    # Keep the original panels/comic files contract separate from these additional files.
    data["source_image_pngs"] = []
    if recorder.raw_allowed:
        directory = recorder.directory / "source_images"
        try:
            directory.mkdir(mode=0o700)
            for image in images:
                target = directory / f"scene_{image.scene_index}.png"
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
                with os.fdopen(fd, "wb") as stream:
                    image.image.save(stream, format="PNG")
                mode = next((e["data"].get("execution_mode") for e in reversed(recorder.data["events"])
                    if e["kind"] == image.backend + "_generate"), "not_available")
                data["source_image_pngs"].append({"scene_index": image.scene_index, "backend": image.backend,
                    "execution_mode": mode, "path": str(target), "sha256": hashlib.sha256(target.read_bytes()).hexdigest()})
        except Exception as exc:
            raise RecordingError() from exc
    recorder.event("output", data)


@contextmanager
def observe_run(recorder):
    """Scope wraps the synchronous pipeline call, not Gradio generator scheduling."""
    token = _CURRENT.set(recorder)
    try:
        yield recorder
    finally:
        _CURRENT.reset(token)


def record_event(kind, data):
    recorder = _CURRENT.get()
    if recorder is not None:
        recorder.event(kind, data)


def record_controller(result=None, *, attempts=(), status="controller_exception"):
    recorder = _CURRENT.get()
    if recorder is not None:
        recorder.controller(result, attempts=attempts, status=status)


def record_gate(name, report):
    recorder = _CURRENT.get()
    if recorder is not None:
        recorder.gate(name, report)


def observe_gate(name, check, *args):
    """Invoke the unchanged gate once; distinguish unreached, exception and completion."""
    recorder = _CURRENT.get()
    if recorder is not None:
        recorder.gate_started(name)
    try:
        report = check(*args)
    except Exception:
        if recorder is not None:
            recorder.gate_error(name)
        raise
    record_gate(name, report)
    return report
