#!/usr/bin/env python3
"""
One-line launcher for Verificador de Notas UNETI v4.1:
Runs fast mock-API self-tests, checks dependencies, and starts the app immediately.
"""

from __future__ import annotations

import argparse
import importlib
import sys
import unittest
from pathlib import Path


def parse_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(description="Verificador de Notas UNETI v4.1 Launcher")
    parser.add_argument("--test-only", action="store_true", help="Ejecuta solo las pruebas unitarias/mock y termina")
    parser.add_argument("--skip-tests", action="store_true", help="Omite las pruebas iniciales y abre la aplicación")
    parser.add_argument("--mock", action="store_true", help="Inicia en Modo Mock sin conectar al servidor real")
    parser.add_argument("--dev", action="store_true", help="Inicia con Modo Desarrollador activado")
    parser.add_argument("--allow-multi", action="store_true", help="Permite ejecutar una instancia adicional")
    return parser.parse_known_args(argv)


def check_python_version() -> bool:
    if sys.version_info < (3, 10):
        print(f"Error: Python 3.10+ es requerido (actual: {sys.version.split()[0]})")
        return False
    return True


def run_self_tests() -> bool:
    print("Ejecutando auto-pruebas (core + mock API)...")
    tests_dir = Path(__file__).resolve().parent / "tests"
    suite = unittest.defaultTestLoader.discover(start_dir=str(tests_dir), pattern="test_*.py")
    runner = unittest.TextTestRunner(verbosity=1)
    result = runner.run(suite)
    return result.wasSuccessful()


def check_gui_dependencies() -> bool:
    missing = []
    for mod in ("PySide6", "requests", "keyring"):
        try:
            importlib.import_module(mod)
        except ImportError:
            missing.append(mod)

    if missing:
        print(f"Faltan dependencias: {', '.join(missing)}")
        print("Instálelas ejecutando: pip install -r requirements.txt")
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    args, unknown = parse_args(sys.argv[1:] if argv is None else argv)

    if not check_python_version():
        return 1

    if not args.skip_tests:
        if not run_self_tests():
            print("Auto-pruebas fallidas. Abortando lanzamiento.")
            return 1

    if args.test_only:
        print("Auto-pruebas completadas exitosamente.")
        return 0

    if not check_gui_dependencies():
        return 1

    from main import main as launch_gui

    forward_args = list(unknown)
    if args.mock:
        forward_args.append("--mock")
    if args.dev:
        forward_args.append("--dev")

    return launch_gui(forward_args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
