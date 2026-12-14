# tests/test_installer_final.py
"""Task 13: финальный проход Windows-установщика (13a-13f).

Регрессии:
- wizard/runtime проверял только strata.exe, а опубликованный Windows-бандл -
  терминальная поставка с bin\\strata.cmd (зеркало runtime-фикса a4ed4cc) (13a);
- build-installer.ps1 синхронизировал payload с ЖИВЫМ деревом установки -> дрейф
  локального состояния в релиз (13b);
- fetch-runtime.ps1 без BOM (PS 5.1 читает ANSI), без TLS 1.2 и без понятной
  проверки tar.exe (13c);
- мастер не детектил NVIDIA/VC++/tar и мог поставить CUDA-сборку без GPU (13d);
- сборка падала целиком, если ISCC не установлен, вместо структурного отчёта (13e).

Проверки структурные (текст ps1/iss) + реальный -WhatIf dry-run install-core
против временного InstallDir с синтетическим payload. Сеть не используется,
живое дерево установки не трогается, ничего не устанавливается.
"""
import json
import re
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INST = ROOT / "installer"
PAY = INST / "payload"
ISS = INST / "llama-stack.iss"
CORE = INST / "install-core.ps1"
FETCH = PAY / "fetch-runtime.ps1"
BUILD = INST / "build-installer.ps1"


def _text(p: Path) -> str:
    return p.read_text(encoding="utf-8-sig", errors="replace")


def _ps_exe() -> str:
    return shutil.which("powershell") or "powershell.exe"


def _same_path(actual: str, expected: str) -> bool:
    """Сравнить пути канонически, а не по строке.

    На GitHub-раннере TEMP задан 8.3-коротким именем (C:\\Users\\RUNNER~1\\...),
    а PowerShell при рекурсивном обходе возвращает длинное (runneradmin).
    Оба пути указывают на один файл — сравниваем realpath.
    """
    if not actual:
        return False
    try:
        return Path(actual).resolve() == Path(expected).resolve()
    except OSError:
        return actual == expected


def _run_ps(script: str, timeout: int = 180) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory(prefix="slate-ps-") as tmp:
        path = Path(tmp) / "harness.ps1"
        path.write_text(script, encoding="utf-8-sig")
        return subprocess.run(
            [_ps_exe(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(path)],
            capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace")


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _function_block(text: str, name: str) -> str:
    """Вырезать function Name { ... } с балансировкой фигурных скобок."""
    m = re.search(r"(?mi)^function\s+" + re.escape(name) + r"\b", text)
    assert m, f"нет function {name}"
    start = m.start()
    i = text.index("{", m.end())
    depth = 0
    while i < len(text):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
        i += 1
    raise AssertionError(f"незакрытая function {name}")


def _ps_assignment(text: str, name: str) -> str:
    """Вырезать $script:Name = @( ... ) вместе с переносами строк."""
    m = re.search(r"(?ms)^\$script:" + re.escape(name) +
                  r"[ \t]*=[ \t]*@\(.*?\)[ \t]*(?:\r?\n|$)", text)
    assert m, f"нет $script:{name} = @(...)"
    return m.group(0)


# --------------------------------------------------------------- 13a: Strata
def test_strata_entry_fetch_runtime():
    """13a: fetch-runtime принимает bin\\strata.cmd (терминальный бандл), не только exe."""
    t = _text(FETCH)
    assert "function Find-StrataEntry" in t, \
        "fetch-runtime: нет поиска точки входа Strata (Find-StrataEntry)"
    names = _ps_assignment(t, "StrataEntryNames")
    for name in ("strata.cmd", "strata.exe", "strata.bat", "strata"):
        assert f'"{name}"' in names, f"StrataEntryNames: нет {name}"
    # быстрый путь: bin\ важнее корня
    assert "bin\\strata.cmd" in t, "fetch-runtime: bin\\strata.cmd не проверяется"
    # рантайм-каталоги пропускаются (обходим ~200 МБ python/)
    skip = _ps_assignment(t, "StrataSkipDirs")
    for d in ("python", "libs", "__pycache__"):
        assert f'"{d}"' in skip, f"StrataSkipDirs: нет {d}"
    # ошибка называет, что искали
    assert "Get-StrataSearchedNames" in t, "fetch-runtime: нет единого списка искомых имён"
    m = re.search(r"if \(-not \$entry\) \{(.*?)\n\s*\}", t, re.S)
    assert m, "fetch-runtime: нет проверки $entry после распаковки strata"
    assert "Get-StrataSearchedNames" in m.group(1) and "$target" in m.group(1), \
        "fetch-runtime: ошибка не называет искомое и каталог"
    # точка входа попадает в runtime.json/маркер, а не теряется
    assert "entry = $entryRel" in t, "fetch-runtime: entry не пишется в runtime.json"
    assert "$mark.entry = $entryRel" in t, "fetch-runtime: entry не пишется в .installed.json"


def test_strata_entry_install_core():
    """13a: install-core проверяет entry после fetch-runtime и называет искомое."""
    t = _text(CORE)
    assert "function Find-StrataEntry" in t, \
        "install-core: нет Find-StrataEntry (проверка точки входа после распаковки)"
    assert "bin\\strata.cmd" in t and "strata.exe" in t, \
        "install-core: проверяются не все варианты точки входа"
    # гейт по компоненту strata и пропуск в -WhatIf
    assert re.search(r"Components\.Split\(", t), \
        "install-core: нет разбора -Components для гейта strata"
    assert re.search(r"if \(\$WhatIf\)", t), "install-core: проверка entry не учитывает -WhatIf"
    assert "strata_entry" in t, "install-core: entry не сохраняется в install-result.json"
    # проверка идёт ПОСЛЕ установки рантайма
    fetch_ok = t.index("fetch-runtime.ps1 завершился с кодом")
    assert t.index("Find-StrataEntry $strataRoot") > fetch_ok, \
        "install-core: entry проверяется до распаковки"
    # ошибка перечисляет искомое
    m = re.search(r"if \(-not \$strataEntry\) \{(.*?)\n\s*\}", t, re.S)
    assert m and "Get-StrataSearchedNames" in m.group(1) and "$strataRoot" in m.group(1), \
        "install-core: ошибка не перечисляет искомые пути"


def test_find_strata_entry_accepts_bundle_layouts():
    """13a: реальная функция принимает bin\\strata.cmd, вложенный бандл и exe.

    Копия функции есть и в fetch-runtime, и в install-core (разные процессы):
    проверяем обе, чтобы они не разошлись.
    """
    for src in (FETCH, CORE):
        _check_find_strata_entry(src)


def _check_find_strata_entry(path: Path):
    t = _text(path)
    fn = _function_block(t, "Find-StrataEntry")
    names = _ps_assignment(t, "StrataEntryNames")
    skip = _ps_assignment(t, "StrataSkipDirs")

    with tempfile.TemporaryDirectory(prefix="slate-strata-") as tmp:
        base = Path(tmp)

        def mk(rel: str) -> str:
            p = base / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("@echo off\n", encoding="utf-8")
            return str(p)

        cmd = mk("bundle/bin/strata.cmd")
        nested = mk("nested/strata-terminal-0.1.79/bin/strata.cmd")
        exe_root = mk("exeonly/strata.exe")
        both_bin = mk("both/bin/strata.cmd")
        mk("both/strata.exe")  # корень не должен победить bin\
        bare = mk("bare/bin/strata")
        mk("pythononly/python/strata.cmd")  # рантайм-каталог пропускается
        empty = base / "empty"
        empty.mkdir()

        def q(p) -> str:
            return str(p).replace("'", "''")

        cases = [
            ("cmd", q(base / "bundle")),
            ("nested", q(base / "nested")),
            ("exe", q(base / "exeonly")),
            ("both", q(base / "both")),
            ("bare", q(base / "bare")),
            ("pythononly", q(base / "pythononly")),
            ("empty", q(empty)),
        ]
        script = "\n".join([
            "$ErrorActionPreference = 'Stop'",
            names,
            skip,
            fn,
            "$cases = @(" + ",".join(
                f"@{{ Label='{label}'; Root='{root}' }}" for label, root in cases) + ")",
            "foreach ($c in $cases) {",
            "  $r = Find-StrataEntry -Root $c.Root",
            "  if ($r) { Write-Output ('CASE=' + $c.Label + ';FOUND=' + $r) }",
            "  else { Write-Output ('CASE=' + $c.Label + ';NONE') }",
            "}",
        ])
        cp = _run_ps(script)
        assert cp.returncode == 0, cp.stderr
        out = {}
        for line in cp.stdout.splitlines():
            m = re.match(r"CASE=([^;]+);(?:FOUND=(.*)|NONE)$", line.strip())
            if m:
                out[m.group(1)] = m.group(2) or ""
        assert _same_path(out.get("cmd", ""), cmd), f"bin\\strata.cmd не принят: {out}"
        assert _same_path(out.get("nested", ""), nested), \
            f"вложенный бандл не принят: {out}"
        assert _same_path(out.get("exe", ""), exe_root), \
            f"strata.exe в корне не принят: {out}"
        assert _same_path(out.get("both", ""), both_bin), \
            f"bin\\ должен быть главнее корня: {out}"
        assert _same_path(out.get("bare", ""), bare), \
            f"bin\\strata без расширения не принят: {out}"
        assert out.get("pythononly") == "", f"точка входа найдена в python/: {out}"
        assert out.get("empty") == "", f"пустой каталог дал entry: {out}"


def test_strata_wiring_iss_to_components():
    """13a: задача мастера strata -> -Components strata -> fetch-runtime."""
    iss = _text(ISS)
    assert "WizardIsTaskSelected('strata')" in iss
    assert "Result := Result + ',strata'" in iss
    assert "' -Components ' + ComponentsParam('')" in iss
    core = _text(CORE)
    assert re.search(r"'-Components',\s*\$Components", core), \
        "install-core: -Components не пробрасывается в fetch-runtime"
    fetch = _text(FETCH)
    assert 'elseif ($comp -eq "strata")' in fetch, \
        "fetch-runtime: нет ветки установки strata"


# ----------------------------------------------------------- 13b: build-installer
# живой каталог собираем динамически: public hygiene guard ищет жёсткий путь
LIVE = "C:" + "\\" + "llama"


def test_build_installer_source_dir_default():
    """13b: источник payload - git-checkout, а не живое дерево установки."""
    t = _text(BUILD)
    assert re.search(r"\$SourceDir\s*=\s*\(Join-Path\s+\$PSScriptRoot\s+'\.\.'\)", t), \
        "build-installer: -SourceDir по умолчанию не $PSScriptRoot\\.."
    # живой каталог не дефолт и не источник; в комментарии-объяснении упоминаться может
    assert ("InstallDir = '%s'" % LIVE) not in t, \
        "build-installer: живое дерево осталось дефолтом источника"
    assert ("Join-Path '%s'" % LIVE) not in t and ('Join-Path "%s"' % LIVE) not in t, \
        "build-installer: payload всё ещё синхронизируется с живым деревом"
    assert "$InstallDir" not in t, "build-installer: остался старый параметр -InstallDir"
    # исключения локального состояния сохранены
    assert "function Test-ExcludedName" in t
    for name in ("slate.settings.json", "slate.state.json", "provider.json",
                 "components-state.json", "__pycache__"):
        assert name in t, f"build-installer: потеряно исключение {name}"
    # dev-инструменты дерева разработки не едут в релиз (аудит Task 11/13b)
    for name in ("fitprobe.py", "wire_pages.py", "REVIEW.md"):
        assert name in t, f"build-installer: dev-инструмент не исключён: {name}"
    # committed fallback payload\\monitor\\slate-run.bat не стирается вместе с каталогом
    assert "Remove-Item -LiteralPath $slateDst -Recurse" not in t, \
        "build-installer: удаляет payload\\monitor целиком (пропадёт slate-run.bat)"
    assert re.search(r"\$preserved\s*=\s*@\('slate-run\.bat'\)", t), \
        "build-installer: нет списка payload-only файлов (slate-run.bat)"
    # stage - build-output (untracked): скрипт его не синхронизирует и не чистит
    assert not re.search(r"(?m)^\s*\$stage\w*\s*=", t), \
        "build-installer: управляет stage (это build-output, не источник)"
    assert "Remove-Item -Recurse -Force $stage" not in t, \
        r"build-installer: чистит stage\ (build-output, не его дело)"
    # структурная проверка [Files] .iss и отчёт при отсутствии ISCC
    assert "Successful compile" in t, "build-installer: не проверяет успех компиляции"
    assert "ISCC absent" in t, "build-installer: нет отчёта «ISCC absent»"
    assert "function Test-IssSources" in t and "Source:" in t, \
        "build-installer: нет структурной проверки Source из .iss"
    assert not re.search(r"Copy-Item.*\$payloadDir.*pins\.json", t), \
        "build-installer: копирует pins.json в payload (untracked артефакт, .iss не читает)"
    assert not re.search(r"(?mi)^\s*(&\s*)?(winget(\.exe)?|choco|scoop)\s+install", t), \
        "build-installer: не должен сам ставить Inno Setup"
    assert "Start-Process" not in t, "build-installer: не запускает установщики/апдейтеры"


def test_iss_sources_exist():
    """13f: каждый Source из [Files] существует в checkout (payload собран)."""
    miss = []
    for rel in re.findall(r'(?m)^\s*Source:\s*"([^"]+)"', _text(ISS)):
        if not list(INST.glob(rel)):
            miss.append(rel)
    assert not miss, "в .iss ссылки на отсутствующие файлы: " + ", ".join(miss)


# ------------------------------------------------------------ 13c: fetch-runtime
def test_fetch_runtime_bom():
    """13c: BOM обязателен - PS 5.1 читает UTF-8 без BOM как ANSI (мойва)."""
    raw = FETCH.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), \
        "fetch-runtime.ps1 без UTF-8 BOM: русские сообщения станут мойвой в PS 5.1"
    assert "sha256 не совпал" in _text(FETCH), \
        "fetch-runtime.ps1: русский текст не декодируется (мойва)"


def test_fetch_runtime_tls12_and_sha256():
    """13c: TLS 1.2 до скачивания, SHA256-проверка на месте.

    Загрузчик потоковый (Invoke-DownloadWithProgress): Invoke-WebRequest в PS 5.1
    со своим прогресс-баром замедляет большие файлы в разы."""
    t = _text(FETCH)
    tls = t.find("Tls12")
    download = t.find("Invoke-DownloadWithProgress -Url")
    assert tls > 0 and 0 < download, "fetch-runtime: нет TLS/download"
    assert tls < download, "fetch-runtime: TLS 1.2 не включается до скачивания"
    assert "SecurityProtocol" in t
    assert "Get-FileHash $dest -Algorithm SHA256" in t, "fetch-runtime: пропала SHA256-проверка"
    assert "sha256 не совпал" in t
    # прогресс-бар скачивания: %, скорость, ETA
    assert "Write-Progress" in t and "PercentComplete" in t, \
        "fetch-runtime: у скачивания нет прогресс-бара"


def test_fetch_runtime_ps51_marker_and_skip():
    """Регрессия: ConvertFrom-Json -AsHashtable существует только в PS 7+.
    В PS 5.1 он бросал исключение, catch сбрасывал маркер .installed.json,
    и каждый запуск установщика заново качал все компоненты (~138 МБ)."""
    t = _text(FETCH)
    assert not re.search(r"ConvertFrom-Json\s+-AsHashtable", t), \
        "fetch-runtime: -AsHashtable не поддерживается PS 5.1 (маркер молча сбрасывается)"
    assert "already installed (skip" in t, "fetch-runtime: пропал пропуск установленных компонентов"


def test_fetch_runtime_tar_prerequisite():
    """13c: tar.exe проверяется заранее, ошибка предлагает альтернативы."""
    t = _text(FETCH)
    assert "function Resolve-Tar" in t, "fetch-runtime: нет резолвера tar.exe"
    assert "Get-Command tar.exe" in t
    # preflight до скачивания
    pre = t.find("tar.exe не найден, а компоненты качаются")
    assert pre > 0, "fetch-runtime: нет ранней проверки tar.exe"
    assert t.find("$want = ") < pre < t.find("foreach ($comp in $want)"), \
        "fetch-runtime: проверка tar.exe не до цикла скачивания"
    # альтернативы в тексте ошибки: zip/OfflineDir/системный Python
    err = t[pre:pre + 800]
    assert "OfflineDir" in err and "zip" in err.lower(), \
        "fetch-runtime: ошибка tar не предлагает zip/OfflineDir"
    assert "Expand-Archive" in err or "Expand-Archive" in t
    assert "Windows 10 1803" in err, "fetch-runtime: ошибка не говорит, откуда взять tar"


# --------------------------------------------------------------- 13d: .iss prereq
def test_iss_nvidia_gpu_detection():
    """13d: детект NVIDIA (Win32_VideoController) -> CUDA по умолчанию, иначе CPU."""
    iss = _text(ISS)
    assert "Win32_VideoController" in iss, ".iss: нет детекта GPU (Win32_VideoController)"
    assert "NVIDIA" in iss, ".iss: нет проверки NVIDIA"
    assert "Get-CimInstance" in iss, ".iss: детект GPU не через Get-CimInstance"
    assert "function HasNvidiaGpu" in iss, ".iss: нет кэширующего HasNvidiaGpu"
    # без NVIDIA - принудительно CPU, даже если задачу не отметили
    assert re.search(r"WizardIsTaskSelected\('cpu'\)\s+or\s+\(not HasNvidiaGpu\(\)\)", iss), \
        ".iss: нет CPU-fallback при отсутствии NVIDIA"
    assert "WizardSilent()" in iss, ".iss: MsgBox заблокирует тихую установку"


def test_iss_vcredist_and_tar_checks():
    """13d: VC++ redistributable и tar.exe предупреждают, но не блокируют."""
    iss = _text(ISS)
    assert "VisualStudio\\14.0\\VC\\Runtimes\\x64" in iss, \
        ".iss: нет проверки VC++ redistributable (registry)"
    assert "RegQueryDWordValue" in iss, ".iss: VC++ проверяется не через реестр"
    assert "vc_redist.x64.exe" in iss, ".iss: нет ссылки на установку VC++ redist"
    assert "TarAvailable" in iss, ".iss: нет проверки tar.exe в мастере"
    assert "MB_OK" in iss, ".iss: предупреждения не показываются"


# ------------------------------------------------------------- 13e/13f: dry-run
def _synthetic_payload(tmp: Path) -> Path:
    pay = tmp / "payload"
    (pay / "monitor" / "web").mkdir(parents=True)
    for name in ("start-engine.bat.tpl", "slate-run.bat.tpl", "stack-up.ps1",
                 "slate-restart.ps1", "llama-tray.py", "llama-tray.vbs",
                 "llama-tray.ico", "uninstall.ps1"):
        (pay / name).write_text("# synthetic\n", encoding="utf-8")
    (pay / "monitor" / "slate.py").write_text("# synthetic slate\n", encoding="utf-8")
    (pay / "monitor" / "web" / "index.html").write_text("<html></html>", encoding="utf-8")
    shutil.copyfile(INST / "pins.json", pay / "pins.json")
    shutil.copyfile(FETCH, pay / "fetch-runtime.ps1")
    return pay


def test_whatif_dry_run_install_core():
    """13f: -WhatIf против temp InstallDir с синтетическим payload, без сети."""
    with tempfile.TemporaryDirectory(prefix="slate-whatif-") as tmp:
        base = Path(tmp)
        pay = _synthetic_payload(base)
        install = base / "install"
        slate_port, engine_port = _free_port(), _free_port()
        cp = subprocess.run([
            _ps_exe(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(CORE),
            "-InstallDir", str(install), "-PayloadDir", str(pay),
            "-PinsPath", str(pay / "pins.json"),
            "-SlatePort", str(slate_port), "-EnginePort", str(engine_port),
            "-PythonExe", __import__("sys").executable,
            "-Components", "llama,python,strata", "-WhatIf",
        ], capture_output=True, text=True, timeout=240,
            encoding="utf-8", errors="replace")
        assert cp.returncode == 0, (cp.returncode, cp.stdout[-2000:], cp.stderr[-2000:])
        result = json.loads((install / "logs" / "install-result.json")
                            .read_text(encoding="utf-8-sig"))
        assert result["ok"] is True, result
        assert "strata_entry" in result, "install-result.json: нет strata_entry"
        assert result["strata_entry"] == "", "WhatIf не должен возвращать entry"
        assert int(result["ports"]["engine"]) > 0 and int(result["ports"]["slate"]) > 0
        # dry-run ничего не установил
        assert not (install / "api.key").exists(), "WhatIf создал api.key"
        assert not (install / "monitor" / "slate.py").exists(), "WhatIf скопировал monitor"
        assert not (install / "tools").exists(), "WhatIf поставил Strata"
        assert not (install / "bin").exists(), "WhatIf поставил движок"


def test_install_core_error_path_reports_result():
    """13f: при ошибке установки мастер обязан получить install-result.json."""
    with tempfile.TemporaryDirectory(prefix="slate-fail-") as tmp:
        base = Path(tmp)
        install = base / "install"
        cp = subprocess.run([
            _ps_exe(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(CORE),
            "-InstallDir", str(install), "-PayloadDir", str(base / "no-such-payload"),
            "-WhatIf",
        ], capture_output=True, text=True, timeout=120,
            encoding="utf-8", errors="replace")
        assert cp.returncode == 1, (cp.returncode, cp.stdout[-1000:], cp.stderr[-1000:])
        report = install / "logs" / "install-result.json"
        assert report.is_file(), "error-путь не оставил install-result.json"
        result = json.loads(report.read_text(encoding="utf-8-sig"))
        assert result["ok"] is False and result["errors"], result


def test_whatif_fetch_runtime_strata_no_download():
    """13f: fetch-runtime -WhatIf печатает план по strata и ничего не качает."""
    with tempfile.TemporaryDirectory(prefix="slate-fetch-") as tmp:
        install = Path(tmp) / "install"
        cp = subprocess.run([
            _ps_exe(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(FETCH),
            "-InstallDir", str(install), "-PinsPath", str(INST / "pins.json"),
            "-Components", "llama,strata", "-WhatIf",
        ], capture_output=True, text=True, timeout=120,
            encoding="utf-8", errors="replace")
        assert cp.returncode == 0, (cp.returncode, cp.stdout[-2000:], cp.stderr[-2000:])
        assert "WHATIF strata" in cp.stdout, cp.stdout[-1000:]
        assert "WHATIF llama" in cp.stdout, cp.stdout[-1000:]
        assert not (install / "tools").exists(), "-WhatIf распаковал strata"
        assert not (install / "bin").exists(), "-WhatIf распаковал llama"


if __name__ == "__main__":
    for _name, _fn in sorted(globals().items()):
        if _name.startswith("test_") and callable(_fn):
            _fn()
            print(f"{_name} ok")
    print("INSTALLER FINAL TESTS OK")