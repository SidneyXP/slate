# Bug report: `strata.exe --serve` access violation (0xC0000005) on any unknown argument; custom Qwen4 `.strata` pack never reaches model load

Status: draft, ready to send to the Strata maintainers. Not filed.
Date: 2026-12-14
Product: Strata Control 0.1.79, engine component `strata-q4-lite` 0.1.79
(`windows-x86_64-cuda-cuda13`, build `bda530469671+cuda13.0`, entrypoint `strata.exe`)
Severity: blocking on this machine (the model cannot be served at all)
Data loss: none seen; the crash happens before the model is read
Reproducibility: 100%, including a model-free command with two arguments

---

## 1. Summary

While trying to serve a custom Qwen4-35B-A3B `.strata` pack we hit four separate
problems. The first one is the actual crash and can be reproduced without any
model at all.

**A. Hard crash on the unknown-argument path (primary defect).**
`strata.exe --serve` terminates with exception `0xC0000005` (access violation)
whenever it meets an unknown argument. It prints

```
unknown argument: <flag>
strata generate --pack DIR --tokens "1,2,3" [options]
```

followed by 175 lines of help text that are cut off mid-word
(`... universal (Ultra / Balanced / GGUF, default`), and then dies. The exit
status is `0xC0000005`; the launcher reports
`the engine process ended: exit code 0xC0000005: access violation`.
The crash does not depend on the flag name or value, on the model, or on the GPU:
`strata.exe --serve --no-such-flag-xyz` reproduces it.

**B. `--tokenizer` is forwarded from the launcher to the engine.**
`strata launch ... --set tokenizer=<file>` writes `--tokenizer <file>` into the
engine argv (`launch/<profile>.json`, keys `args` and `user_args`). A
`--tokenizer` option exists on the server side, so this is a natural workaround
for problem C; the engine does not accept it, so the workaround always lands in
problem A.

**C. The custom pack's tokenizer is not found, and no converter is offered.**
Without the `--set tokenizer` workaround, the server stops before starting the
engine:

```
server.py: error: the model's tokenizer is missing (...\packs\<model>\tokenizer\vocab.json); run setup again
```

(exit code 2). That `packs\<model>\tokenizer` directory does not exist on this
machine (`C:\llama\packs` does not exist at all). The tokenizer directory that
ships with the published files contains `tokenizer.json` and `tiktoken.model`
but no `vocab.json`. The prepared pack does contain a complete shape tokenizer at
`<pack>/tokenizer` (`vocab.json`, `merges.txt`, `token_type.json`, plus a small
metadata `tokenizer.json`). The message `run setup again` does not say which tool
converts the HF layout into the shape layout for a Qwen4 pack.

**D. The failure note names the wrong cause.**
With drafting off (`--mtp off --drafting off`) the launcher's failure note quotes
the last lines of the engine log. Those lines are inside the `--draft-fallback`
help paragraph (`mtp = load both, the MTP drafts if DFlash2 cannot start ...`), so
the note reads as if the MTP drafter were the cause. The real cause
(`unknown argument: --tokenizer`) is printed at the top of the engine output, far
above the quoted block.

---

## 2. Environment

| Item | Value |
| --- | --- |
| OS | Windows 11 Pro, build 26300 |
| CPU | AMD Ryzen 7 9800X3D (8 cores) |
| RAM | 61.6 GiB |
| GPU | NVIDIA GeForce RTX 5080, 16303 MiB, compute capability 12.0 (`sm_120`) |
| NVIDIA driver | 617.42 |
| Engine driver floor | 580.65 (`engine-component.json` -> `min_driver.nvidia`) - satisfied |
| Strata Control | 0.1.79, terminal bundle, own Python 3.12.15 (build 20261009), bundle commit `68d642db54d4e41054f74ff09d9d173dbcaa446d` |
| Engine component | id `strata-q4-lite`, version `0.1.79`, platform `windows-x86_64`, backend `cuda`, variant `cuda13` |
| Engine build | `bda530469671+cuda13.0` (`BUILD.json` commit `bda530469671`, CUDA `13.0`, `ptx: true`) |
| Engine archs | `sm_75`, `sm_86`, `sm_89`, `sm_120`, `compute_120` |
| Engine entrypoint | `strata.exe` (`engine-component.json`), feature `strata_on_main` |
| `strata.exe` SHA-256 | `ecf8efc4d11e4a7799895ac23f958cbcfb02744642ea7df308c6be6bb1656154` (matches `engine-component.json`) |
| Engine self-report | `strata.exe --version` -> `strata 0.1.79`, exit 0 |
| PE version resource | empty (`0.0.0.0` in Windows Error Reporting) |

Driver 617.42 is above the 580.65 floor. The crash described here happens before
any CUDA or model work starts (see section 9), so the driver is not the likely
variable.

---

## 3. Model artifacts

Custom pack built from the published Strata Qwen4-35B-A3B files, with the
repository's `tokenizer/` directory placed beside it.

| File / directory | Size (bytes) | Notes |
| --- | --- | --- |
| `Qwen4-35B-A3B-Balanced-v3.strata` | 24,869,666,816 | digest `f310c85c4e2530466ee5a27a54252ef8490d74609a8ca1c516a1f2545f10ed77` |
| `Qwen4-35B-A3B-PLE-Q4.gguf` | 11,520,226,288 | PLE companion |
| `main/balanced/Balanced.gguf` | 3,586,473,984 | produced by the preparation step |
| `main/balanced/profile.bin` | 81,944 | expert profile |
| `main/balanced/pack/dense.bin` | 1,826,836,992 | prepared pack |
| `main/balanced/pack/native_experts.txt` | 320,762 | prepared pack |
| `main/balanced/pack/index.txt` | 77,174 | prepared pack |
| `main/balanced/pack/conversions.json` | 139,642 | prepared pack |
| `main/balanced/pack/compat-bf16.json` | 36,255 | prepared pack |

`main/balanced/Balanced.gguf.prepared.json` (written by Strata at
`2026-12-14T05:40:46`) records:

```json
{"tool": "qwen4_main_gguf", "version": 1, "at": "2026-12-14T05:40:46",
 "source": {"size": 24869666816, "digest": "f310c85c4e2530466ee5a27a54252ef8490d74609a8ca1c516a1f2545f10ed77"}}
```

### Tokenizer layouts

Published `tokenizer/` directory beside the pack - **no `vocab.json`**:

| File | Size |
| --- | --- |
| `tokenizer.json` | 13,305,274 |
| `tiktoken.model` | 4,827,458 |
| `tokenizer_config.json` | 8,645 |
| `chat_template.jinja` | 11,897 |
| `generation_config.json` | 201 |
| `SHA256SUMS.txt` | 425 |

Prepared shape tokenizer at `main/balanced/pack/tokenizer/` - complete:

| File | Size |
| --- | --- |
| `vocab.json` | 5,737,005 |
| `merges.txt` | 3,600,844 |
| `token_type.json` | 744,960 |
| `tokenizer.json` | 536 (metadata: `pre: qwen4`, `vocab_size: 248320`) |
| `chat_template.jinja` | 11,670 |

The server's check needs the shape layout (`vocab.json`). The published HF
layout cannot satisfy it, and for Qwen4 the server's local auto-generation path
does not cover Qwen4 (it covers Hy4-Flash, Inkling-2-Mini and Ling-3.2-Air).
This is problem C.

---

## 4. Reproduction

### 4.1 Minimal, model-free (recommended first test)

Any unknown argument on the serve path is enough. No model is loaded; the process
dies in argument handling before it touches any model file.

1. Open a shell in the control's working directory:
   `C:\llama\tools\strata` (the `cwd` the launcher writes into the run config).
2. Run the engine with one unknown flag:

   ```
   <engine>\strata.exe --serve --no-such-flag-xyz
   ```

   where `<engine>` is
   `<user>\AppData\Local\Strata\components\shapes\q4_lite\engine\0.1.79-windows-x86_64-cuda-cuda13`.
3. Observe:
   - first line `unknown argument: --no-such-flag-xyz`
   - then 175 lines of `strata generate ...` help, the last one ending
     `... (Ultra / Balanced / GGUF, default` with no trailing newline
   - process exit status `0xC0000005` (PowerShell: `-1073741819`)

Notes:

- `strata.exe --no-such-flag-xyz` (without `--serve`) behaves identically.
- `strata.exe --help` prints 312 lines and exits 0, so the help writer itself
  works; only the error path is broken.
- `strata.exe --serve --help` prints the `strata generate` help too - this binary
  does not document serve-mode flags at all, which made it impossible to tell
  from the CLI whether `--tokenizer` was meant to be valid.

### 4.2 Full reproduction with the custom pack

The variants below share the same run config (one user, no parallel Strata
launches). `<pack>` below is the `.strata` file above.

1. **No tokenizer override** (fresh profile):

   ```
   strata launch --no-tui --yes --port 8081 --model-path <pack>
   ```

   Result: server exits 2 before any engine start:

   ```
   server.py: error: the model's tokenizer is missing (<data>\packs\<model>\tokenizer\vocab.json); run setup again
   ```

   `<data>\packs` does not exist here. This is problem C.

2. **Tokenizer override, drafting off** (the run that produced the crash logs):

   ```
   strata launch --no-tui --yes --port 8081 --model-path <pack> --mtp off --drafting off --set tokenizer=<model>\tokenizer\tokenizer.json
   ```

   The server passes its tokenizer check, builds the engine argv below, the engine
   prints the unknown-argument text and dies. The server then exits 1 and the host
   log records `the server ended on its own (exit code 1)`.

3. **Direct engine, no launcher** (isolates the crash from the control layer):

   Run `strata.exe` with the exact `args_derived` list from
   `launch/balanced-128k.json` (section 4.3), from the same `cwd`. Result:
   `unknown argument: --tokenizer`, same truncated help, exit `0xC0000005`.

4. **The other binary in the component** (same argument list):

   ```
   <engine>\strata-q4-lite.exe --pack <pack-dir> --native ... --tokenizer ...
   ```

   Result: `strata-q4-lite: unknown option --pack`, exit 2. Its own no-argument
   usage is:

   ```
   usage: strata-q4-lite --model FILE.strata [--ple-gguf PLE.gguf] (--ids ... | --jobs ... --out DIR | --info)
   ```

   so this binary is a different (offline) tool, not the server. Question 1 in
   section 10 is about which binary is authoritative for this shape.

### 4.3 Engine argv written by the launcher (redacted)

From `launch/balanced-128k.json` -> `args` / `args_derived` / `user_args`
(`launch_set`: `--spec`, `--tokenizer`; `drafting: "off"`):

```
--pack <model>\main\balanced\pack
--native <model>\main\balanced\Balanced.gguf
--native-dense-gguf <model>\main\balanced\Balanced.gguf
--ple-gguf <model>\Qwen4-35B-A3B-PLE-Q4.gguf
--expert-profile <model>\main\balanced\profile.bin
--ple-io direct
--expert-cache auto
--kv-grow
--prefill 4096
--kv int8
--max-context 131072
--spec 0
--tokenizer <model>\tokenizer\tokenizer.json
```

The engine log shows the full start line, with `--serve` first and the server's
own tail appended:

```
[strata] 2026-12-14 06:19:33 engine started: <user>\AppData\Local\Strata\components\shapes\q4_lite\engine\0.1.79-windows-x86_64-cuda-cuda13\strata.exe --serve --pack <model>\main\balanced\pack --native <model>\main\balanced\Balanced.gguf --native-dense-gguf <model>\main\balanced\Balanced.gguf --ple-gguf <model>\Qwen4-35B-A3B-PLE-Q4.gguf --expert-profile <model>\main\balanced\profile.bin --ple-io direct --expert-cache auto --kv-grow --prefill 4096 --kv int8 --max-context 131072 --spec 0 --tokenizer <model>\tokenizer\tokenizer.json --conversation-cache-min-free-mib 8192 --conversation-cache-mib 8960
```

`--conversation-cache-min-free-mib` / `--conversation-cache-mib` are appended by
the server; their values differ slightly between runs (9216 vs 8960 MiB). The rest
of the argv is identical in all five engine starts.

The adjacent `tokenizer` config key is correct and does pass the server check:

```json
"tokenizer": "<model>\\main\\balanced\\pack\\tokenizer"
```

---

## 5. Observed sequence (2026-12-14, local time)

| # | Time | Variant | Server exit | Engine exit | Outcome |
| --- | --- | --- | --- | --- | --- |
| 1 | 05:34:16 | no tokenizer override | 2 | - | `vocab.json` missing, no engine started |
| 2 | 05:41:06 | + `--set tokenizer` | 1 | `0xC0000005` | engine crash, no dump recorded |
| 3 | 05:50:22 | same | 1 | `0xC0000005` | engine crash, dump `strata.exe.10664.dmp` |
| 4 | 06:03:14 | same | 1 | `0xC0000005` | engine crash, dump `strata.exe.46432.dmp` |
| 5 | 06:13:11 | `--mtp off --drafting off` | 1 | `0xC0000005` | engine crash, dump `strata.exe.2944.dmp` |
| 6 | 06:19:35 | `--mtp off --drafting off`, `--spec 0` | 1 | `0xC0000005` | engine crash, dump `strata.exe.39600.dmp` |

Windows recorded four Application Error events (ID 1000). The newest one:

```
AppName=strata.exe
AppVersion=0.0.0.0
ModuleName=strata.exe
ModuleVersion=0.0.0.0
ExceptionCode=c0000005
FaultingOffset=00000000008bde91
ProcessId=0x9ab0
AppPath=<user>\AppData\Local\Strata\components\shapes\q4_lite\engine\0.1.79-windows-x86_64-cuda-cuda13\strata.exe
```

That is an access violation inside `strata.exe` itself, at `strata.exe+0x8bde91`.
Four crash dumps of about 236 MB each exist for 05:50, 06:03, 06:13 and 06:19.

---

## 6. Log excerpts (paths redacted)

### 6.1 Server: tokenizer check (attempt 1)

```
usage: server.py [-h] [--engine {mock,strata}] ... [--tokenizer TOKENIZER] ...
server.py: error: the model's tokenizer is missing (<data>\packs\<model>\tokenizer\vocab.json); run setup again
```

### 6.2 Server: engine death (attempt 6)

```
[strata] Qwen4-35B-A3B: The engine keeps 8 GiB of RAM free for the system and your programs (...)
loading the model (the first start takes a minute or two) ...
[strata] conversation cache: 8960 MiB of this PC's 62 GiB of RAM (...)
[strata] starting the engine: reading the model's weights ...
Traceback (most recent call last):
  ...
  File "C:\llama\tools\strata\serve\server.py", line 10240, in _main
    engine = start_engine_or_fallback(cfg, exe, effort_end, env, lazy, tok, ...)
  File "C:\llama\tools\strata\serve\server.py", line 9505, in start_engine_or_fallback
    return StrataEngine(exe, engine_args(cfg, exe) + extra, cwd=cfg.get("cwd"), ...)
  File "C:\llama\tools\strata\serve\server.py", line 1069, in __init__
    raise EngineDied(why + (f" (see {log})" if log else "") + note +
serve.server_parts.engines.EngineDied: the engine exited before it was ready (see <user>\AppData\Local\Strata\launch\balanced-128k.engine.log)
the engine process ended: exit code 0xC0000005: access violation
the engine log's last lines:
    --draft mtp|dflash2  the draft source (default mtp); dflash2 needs --draft-model PACK (tools/dflash2_pack.py)
                         and loads no MTP layer (--draft-fallback mtp keeps it as the fallback) (opt-in, Flash-Next, CUDA / HIP)
    --draft-tap output|block-input  which tensor of each target layer PACK reads (...)
    --draft-fallback mtp|none  with --draft dflash2 (default none): none = the MTP layer is not loaded at all, DFlash2 is the only drafter and a DFlash2 that cannot start is an error;
                         mtp = load both, the MTP drafts if DFlash2 cannot start (--draft auto always loads both)
                         (the MTP layer's ~0.9 GiB of VRAM goes to the expert cache; --mtp DIR is still needed for DIR/draft_vocab.bin)
    ...
    --loop-coda SET      Qwen4-35B-A3B-Loop.safetensors only: universal (Ultra / Balanced / GGUF, default
```

The `mtp = load both ...` line is plain help text, not a diagnosis. Drafting was
off in this run (no `[strata] Drafting:` line, no `--mtp` in argv).

### 6.3 Engine log tail (attempt 6)

```
unknown argument: --tokenizer
strata generate --pack DIR --tokens "1,2,3" [options]

  --pack DIR           the pack directory (default pack/full)
  ...
  --loop-coda SET      Qwen4-35B-A3B-Loop.safetensors only: universal (Ultra / Balanced / GGUF, default
```

The file is 87,305 bytes and ends at that `default` with no newline (last byte is
`t`). The next start's `[strata] ... engine started:` line is glued onto that
partial line, which is how we noticed the write is truncated:

```
  --loop-coda SET      ... default[strata] 2026-12-14 06:19:33 engine started: ...
```

### 6.4 Host log (six attempts)

```
2026-12-14T05:34:16 [strata runtime] profile launch-balanced-128k: the server ended on its own (exit code 2); this host leaves in 10 s
2026-12-14T05:41:06 [strata runtime] profile launch-balanced-128k: the server ended on its own (exit code 1); this host leaves in 10 s
2026-12-14T05:50:22 [strata runtime] profile launch-balanced-128k: the server ended on its own (exit code 1); this host leaves in 10 s
2026-12-14T06:03:14 [strata runtime] profile launch-balanced-128k: the server ended on its own (exit code 1); this host leaves in 10 s
2026-12-14T06:13:11 [strata runtime] profile launch-balanced-128k: the server ended on its own (exit code 1); this host leaves in 10 s
2026-12-14T06:19:35 [strata runtime] profile launch-balanced-128k: the server ended on its own (exit code 1); this host leaves in 10 s
```

---

## 7. Expected vs actual

| Situation | Expected | Actual |
| --- | --- | --- |
| Unknown flag given to `strata.exe --serve` | `unknown argument: <flag>` and exit 2, as `strata-q4-lite.exe` does (`unknown option --pack`, exit 2) | 175 lines of truncated help, then `0xC0000005` |
| Help output on that error path | Complete text, terminated by a newline | Cut mid-word after 175 help lines, no trailing newline |
| `--tokenizer` (a server option) | Accepted by the server and kept out of engine argv, or rejected at launch with a clear message | Written into engine argv by `--set`, rejected by the engine, crash |
| Custom `.strata` pack tokenizer | Discovered from the pack (it contains a complete shape tokenizer), or a documented conversion from the HF layout | Server looks in a non-existent `packs\<model>\tokenizer`; `run setup again` does not name a converter |
| Failure report | Points at `unknown argument: --tokenizer` | Quotes the `--draft-fallback` help paragraph, suggesting MTP |
| Model start | Loads the pack | Never reached in any of the five engine starts |

---

## 8. Impact

The machine cannot serve this pack through the normal `strata launch` path: every
engine start ends on the argument-error path before the weights are touched. The
same crash also hits any other typo or unsupported flag on `--serve`, so it will
mask unrelated configuration mistakes and make the CLI hard to debug.

---

## 9. Analysis (inference, not a debugger session)

- The crash is in the argument-error path, not in the tokenizer value or the
  model: `strata.exe --serve --no-such-flag-xyz` waits for nothing, touches no
  model file, and still dies with the same truncated output and the same
  `0xC0000005`. The faulting module is `strata.exe` itself
  (`strata.exe+0x8bde91`).
- `--help` prints 312 complete lines and exits 0, so the full help table can be
  written. The error path prints a shorter table (175 lines) and stops at a fixed
  offset, which looks like a sizing/write bug in that shorter path (for example a
  buffer length that does not match the text). We did not debug the binary; this
  is only an inference from the two behaviours.
- Because the crash precedes CUDA and model initialization, `sm_120` / CUDA 13.0
  / driver 617.42 are unlikely to be involved in the exception itself. We still
  ask for confirmation that this build is supported on this driver (section 10).
- The `--tokenizer` leak is on the launcher side: the run config's
  `args_written` already contains `--tokenizer`, while the tokenizer itself is
  also stored correctly in the config's `tokenizer` key. The server option is
  documented in `server.py`'s own `--help`; the engine does not accept it.
- One secondary inconsistency: the run config records
  `custom_bytes: 3586473984` (the prepared `Balanced.gguf`) while
  `custom_source` is the 24,869,666,816-byte `.strata` pack. Any fit/VRAM
  estimate based on `custom_bytes` will be about 7x too small for this model.

We did not run a full model load without the offending flag while collecting this
report, because that means a 24.9 GB pack load and several minutes of GPU work;
we preferred to leave the machine in a known state. If it helps, we can run it
and report the result.

---

## 10. Questions for the Strata team

1. **Which binary is authoritative for serving shape `q4_lite`?**
   `engine-component.json` names `strata.exe` as the entrypoint (feature
   `strata_on_main`), but `strata-q4-lite.exe` in the same directory rejects
   `--pack` (`unknown option --pack`, exit 2) and describes itself as
   `strata-q4-lite --model FILE.strata ...`. Is `strata-q4-lite.exe` only the
   offline tool, and should a launcher always use `strata.exe` for serve?

2. **Why does the unknown-argument path crash, and why is the help truncated?**
   Any unknown flag (`--tokenizer`, `--no-such-flag-xyz`) produces 176 lines of
   output (175 of them help) that stop mid-word and then `0xC0000005`, while
   `--help` prints 312 complete lines and exits 0. Is this a known bug in the
   short usage writer in `bda530469671+cuda13.0`? Do you have a PDB/symbol
   archive for that build so the faulting offset `0x8bde91` can be resolved? We
   can send the four `strata.exe.*.dmp` files (about 236 MB each) and the WER
   event data.

3. **Is `--tokenizer` a serve flag?**
   `server.py --help` lists `--tokenizer`, and the server uses it to find the
   pack tokenizer. The engine rejects it. Should `strata launch --set
   tokenizer=...` write the config's `tokenizer` key instead of engine argv (the
   way `--idle-unload` is kept out of engine argv)? What is the supported way to
   point a custom pack at a tokenizer?

4. **Custom `.strata` packs and `vocab.json`.**
   Should `strata launch --model-path <pack>` look for the tokenizer in
   `<pack>/tokenizer` (the preparation step writes a complete shape tokenizer
   there) instead of `<data>/packs/<tag>/tokenizer` (which does not exist here)?
   Which tool converts the published `tokenizer/` layout (`tokenizer.json` +
   `tiktoken.model`, no `vocab.json`) into the shape layout? Is
   `--export-tokenizer` supported by this build? The `run setup again` hint does
   not cover custom packs.

5. **`sm_120` / CUDA 13.0 stability on driver 617.42.**
   Is `bda530469671+cuda13.0` fully supported on RTX 5080 (`sm_120`, 16 GB) with
   driver 617.42? We believe the crash is pre-GPU, but we would like to know
   whether this combination is a supported servicing target, and whether the
   `strata_on_main` route has known limits on 16 GB cards at
   `--max-context 131072` with `--kv int8`.

6. **Failure note content.**
   Could the launcher quote the first error line (`unknown argument: ...`) instead
   of, or before, the tail of the help text? With `--mtp off --drafting off` the
   current note points at the MTP/DFlash2 help paragraph and sends the reader in
   the wrong direction.

---

## 11. What already works (ruled out)

The failure is inside `strata.exe`; the control plane that drives it is working:

- Strata Control 0.1.79 installs and reports its version; the engine component
  `strata-q4-lite` 0.1.79 resolves from `component:strata-q4-lite`, its
  `engine-component.json` carries an ed25519 signature and the recorded build id,
  and the local `strata.exe` SHA-256 matches the hash recorded there.
- `strata launch` assembles the argv, writes `launch/<profile>.json`, starts the
  server on port 8081, and reports the server/engine exit codes correctly.
- `status`/lifecycle handling is consistent: the host records "the server ended
  on its own (exit code ...)" for every attempt.
- `strata.exe --version`, `--help`, and `strata-q4-lite.exe` (no arguments) all
  behave normally; only the unknown-argument path of `strata.exe` is broken.

The calling integration in this setup is Slate, a separate control plane that
only invokes `strata launch` and then polls status; its install, version, status,
launch-argv assembly and lifecycle handling were verified working. It was
excluded as a cause by reproducing the crash with a direct `strata.exe`
invocation and no control process running.

---

## 12. Attachments

Paths redacted to `<user>`; all under
`<user>\AppData\Local\Strata\`.

| Attachment | Size | What it shows |
| --- | --- | --- |
| `runtime\launch-balanced-128k.server.log` | 24,558 B | tokenizer error, five `EngineDied` tracebacks, quoted help tail |
| `launch\balanced-128k.engine.log` | 87,305 B | five start lines, `unknown argument: --tokenizer`, truncated help |
| `runtime\launch-balanced-128k.host.log` | 816 B | exit code per attempt |
| `launch\balanced-128k.json` | 3,631 B | exact engine argv, `user_args`, `launch_set`, `drafting` |
| `install\strata-qwen4-35b-a3b-custom-qwen4-35b-a3b-balanced.json` | 2,390 B | install-time run config (`tokenizer` key, `custom_bytes`) |
| `install\strata-...-balanced.json.bak` | 2,374 B | previous copy of the same config |
| `components\...\engine-component.json` | 2,425 B | entrypoint, build id, archs, driver floor, signature |
| `components\...\BUILD.json` | 262 B | commit, CUDA version, arch list, PTX flag |
| `main\balanced\Balanced.gguf.prepared.json` | 181 B | preparation tool/version and source digest |
| Directory listing of `<model>\tokenizer\` | - | HF layout, no `vocab.json` |
| Directory listing of `<model>\main\balanced\pack\tokenizer\` | - | complete shape tokenizer |
| Console transcript: `strata.exe --serve --no-such-flag-xyz` | - | model-free crash reproduction (175 help lines, `0xC0000005`) |
| Console transcript: `strata-q4-lite.exe` with the same argv | - | `unknown option --pack`, exit 2 |
| Windows Event ID 1000/1001 records | - | `c0000005` in `strata.exe+0x8bde91`, PID `0x9ab0`, APPCRASH reports for all four dumps |
| `strata.exe.10664.dmp`, `strata.exe.46432.dmp`, `strata.exe.2944.dmp`, `strata.exe.39600.dmp` | ~236 MB each | user-mode crash dumps; available on request |

Not attached: the 24.9 GB model pack and the 11.5 GB PLE companion (too large);
their sizes and the pack digest are in sections 3 and 4.

---

## 13. Privacy note

Personal path components were replaced with `<user>` and `<model>` / `<data>`.
The report contains no user name, machine name, account identifiers, API keys or
model licence data. Times are local to the test machine. Logs and dumps can be
provided in full to the maintainers on request.
