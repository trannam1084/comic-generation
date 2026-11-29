# Storage gate decision — Kaggle real E2E (30/11/2026)

**Status: BLOCKED; no GPU inference authorized or executed under this decision.**

## Evidence and provenance

The group-reported **Kaggle preflight notebook version 2**, kernel ID `148148971`, completed. The private preflight ZIP is reported as `real-e2e-a36e3nu5.zip`, SHA-256 `49887b1254d99364dd2486792fab9cea30ec7131e2e5a9ffb63daa9f8c2140de`; this public repository **does not contain the ZIP**, so the values below are *Codex's reported findings*, not independent revalidation by this document.

| Parameter | Reported |
|---|---|
| Accelerator | Two Tesla T4, 14.56 GiB VRAM each |
| Free disk at preflight | **19.50 GiB** |
| Existing production harness guard | **25 GiB** |
| Estimated selected model file sizes | **12.21 GiB** |
| Arithmetic gap after those files | **7.29 GiB** (19.50 - 12.21), **not usable-space certification** |
| Python / Torch | 3.13.16 / 2.11.0+cu130 |
| Model metadata | Qwen and SDXL pinned revisions reportedly accessible |
| Full Qwen → SDXL → Gradio | **NOT RUN** |

The current `scripts/real_e2e_smoke.py::runtime_audit` uses `shutil.disk_usage(ROOT).free` and emits `disk_below_25_gib_budget` if the result is below `25 * 1024**3`. That constant is a conservative *minimum-free-space gate*, **not** a validated peak runtime disk requirement.

## Decision path

**Recommended first choice:** Use an approved Kaggle environment or attached storage with **at least 25 GiB actually free on the filesystem used for model downloads and temporary artifacts**. Confirm the filesystem used by the Hugging Face cache, temporary directory, output root, and repository; `shutil.disk_usage(ROOT)` alone may measure a different mount. Do not assume Kaggle will supply more space, or that an attached input dataset is writable.

**Alternative (CPU-only engineering/review):** Design and test an explicit, evidence-based storage policy **without immediately lowering the 25 GiB guard**. Do not execute Kaggle inference under the alternative until a new, separately reviewed approval package has been frozen and explicitly approved.

The storage-policy review must:

1. Reinspect the immutable ZIP and its hashes locally (outside the public repo). Record the exact model-file inventory with file sizes at the pinned revisions, without downloading model weights.
2. Count **actual download/cache occupancy**, potential staging duplication, snapshot hardlinks/symlinks, runtime temporary files, model indexes/config/tokenizers, and raw/rendered output growth. The reported 12.21 GiB is only selected-file metadata, not a high-watermark.
3. Measure available bytes for each **actual writable target filesystem**: Hugging Face cache (`HF_HOME`/`HF_HUB_CACHE` or configured cache), `TMPDIR` and output directory. Avoid environment dumps and do not read secrets.
4. Specify an independently justified reserve for ZIP/output/checkpoints/temp and filesystem overhead; document what is measured, inferred, estimated or unavailable. Reject if any required budget is unknown or the filesystem cannot satisfy it.
5. Add CPU synthetic tests for insufficient space on any relevant target, duplicates within a shared mount (do not double-count), overflows/negative/invalid values, and clear failure **before** downloading weights.
6. Keep default behavior conservative, with no user-editable unreviewed override or silent fallback. If a lower threshold is proposed, require a versioned policy, exact source commit/hash, explicit review and refreshed approval package.
7. Test separately on a worker if any new preflight is requested; **new execution requests require separate user approval**. No automatic retries, package changes, weight downloads, Kaggle push, or inference as part of this policy review.
8. Do not alter pinned Qwen/SDXL revisions, story/repair prompts, seeds, scene count, or approved experiment outcomes merely to pass the disk check.

## Next required decisions

- [ ] Reviewer signs off on the selected storage approach and its measured/estimated budgets.
- [ ] Codex completes CPU-only review/testing of any proposed storage policy changes in a new PR, with CI PASS.
- [ ] Freeze exact source SHA, all source/model/prompt hashes, packages and output directories in a **new** inference approval package.
- [ ] Explicit user approval for **one** GPU E2E request (separate from the earlier preflight).
- [ ] One actual Qwen → SDXL → Gradio invocation, four real source PNGs, final comic/download, evidence integrity and manual visual review.
- [ ] Final offline album permissions and reviewed PDF/report, presentation browser smoke, release gates.

Until then: **REAL AI INTEGRATION IMPLEMENTED — GPU E2E NOT VERIFIED — RELEASE BLOCKED**.
