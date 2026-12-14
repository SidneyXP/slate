# -*- coding: utf-8 -*-
"""Платформенные различия Slate: имена исполняемых файлов и точек входа.

Windows — основной контур (installer/*.ps1, bin/llama-server.exe,
bin/strata.cmd). На macOS/Linux установка идёт через installer/mac/
(fetch-runtime.py): у бинарников нет расширения (.exe), а точка входа
бандла Strata — extensionless bin/strata.

Модуль намеренно ничего не импортирует из Slate (без циклов) и не трогает
реальную ОС: переопределение платформы (set_platform) нужно тестам, чтобы
проверить имена путей/entry для чужой платформы без её наличия. Системные
вызовы (сигналы, taskkill) по-прежнему идут в настоящую ОС и тестируются
подменой этих вызовов.
"""
import os
import sys

# "" — реальная платформа (sys.platform); иначе "nt" / "darwin" / "linux".
_OVERRIDE = ""


def platform_name():
    """Каноническое имя платформы: nt / darwin / linux (или как есть)."""
    value = str(_OVERRIDE or sys.platform or "").lower()
    if value.startswith("win"):
        return "nt"
    if value.startswith("darwin"):
        return "darwin"
    if value.startswith("linux"):
        return "linux"
    return value


def set_platform(value=""):
    """Переопределить платформу (тесты/кросс-проверки); "" — вернуть реальную."""
    global _OVERRIDE
    _OVERRIDE = str(value or "").strip().lower()


def is_windows():
    return platform_name() == "nt"


def is_macos():
    return platform_name() == "darwin"


def exe_name(base):
    """'llama-server' -> 'llama-server.exe' на Windows, иначе без расширения."""
    base = str(base or "")
    if is_windows():
        return base if base.lower().endswith(".exe") else base + ".exe"
    if base.lower().endswith(".exe"):
        return base[:-4]
    return base


def llama_server_path(home):
    """Путь к llama-server: HOME/bin/llama-server[.exe]."""
    return os.path.join(home, "bin", exe_name("llama-server"))


def strata_entry_names():
    """Точки входа бандла Strata в порядке предпочтения для платформы.

    Windows: терминальная поставка — bin/strata.cmd, старые сборки — strata.exe.
    macOS/Linux: extensionless bin/strata (tar.gz), .cmd/.exe — запасные.
    Одни и те же файлы принимаются на всех платформах, меняется только ранг.
    """
    if is_windows():
        return ("strata.cmd", "strata.exe", "strata.bat", "strata")
    return ("strata", "strata.cmd", "strata.exe", "strata.bat")


def python_exe_rel():
    """Путь к интерпретатору внутри runtime/python относительно его корня.

    astral install_only: Windows — python.exe в корне, POSIX — bin/python3.
    """
    if is_windows():
        return ("python.exe",)
    return ("bin", "python3")