#!/usr/bin/env python3
"""
Patche l'extension VS Code « oai-compatible-copilot » pour que le bouton
« stop » annule réellement le flux HTTP (reader.cancel()) au lieu de
simplement sortir de la boucle de lecture.

Corrige : le modèle continue à décoder après un stop
(VS Code -> Lemonade / LM Studio / tout backend OpenAI-compatible).

Usage :
    python3 patch-oaicopilot-stop.py            # applique le patch
    python3 patch-oaicopilot-stop.py --restore  # restaure les .bak

Le patch est idempotent (ré-appliquable sans risque) et crée des .bak.
"""

import glob
import os
import re
import shutil
import sys

EXT_PATTERN = "johnny-zhao.oai-compatible-copilot-*"

FILES = [
    "out/openai/openaiApi.js",
    "out/openai/openaiResponsesApi.js",
    "out/ollama/ollamaApi.js",
    "out/gemini/geminiApi.js",
    "out/anthropic/anthropicApi.js",
]

MARKER = "await reader.cancel()"

PATTERN = re.compile(
    r"([ \t]*)if \(token\.isCancellationRequested\) \{\n([ \t]*)break;"
)


def repl(match):
    indent, break_indent = match.group(1), match.group(2)
    return (
        f"{indent}if (token.isCancellationRequested) {{\n"
        f"{break_indent}await reader.cancel().catch(() => {{}});\n"
        f"{break_indent}break;"
    )


def find_extension_dirs():
    bases = [os.path.join(os.path.expanduser("~"), ".vscode", "extensions")]
    userprofile = os.environ.get("USERPROFILE")
    if userprofile:  # Windows exécuté depuis Git Bash / WSL
        bases.append(os.path.join(userprofile, ".vscode", "extensions"))

    dirs = set()
    for base in bases:
        for path in glob.glob(os.path.join(base, EXT_PATTERN)):
            if os.path.isdir(path):
                dirs.add(os.path.realpath(path))
    return sorted(dirs)


def patch_file(path):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    if MARKER in text:
        return "deja patche"
    count = len(PATTERN.findall(text))
    if count == 0:
        return "introuvable"
    shutil.copy2(path, path + ".bak")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(PATTERN.sub(repl, text))
    return f"patche ({count} occ.)"


def restore_file(path):
    bak = path + ".bak"
    if os.path.exists(bak):
        shutil.copy2(bak, path)
        return "restaure"
    return "pas de .bak"


def main():
    restore = "--restore" in sys.argv
    dirs = find_extension_dirs()
    if not dirs:
        print("Extension 'oai-compatible-copilot' introuvable.")
        print("Recherchee dans : ~/.vscode/extensions (et USERPROFILE si defini)")
        return 1

    for ext_dir in dirs:
        print(f"\n=== {ext_dir} ===")
        for rel in FILES:
            path = os.path.join(ext_dir, rel)
            if not os.path.exists(path):
                print(f"  SKIP (absent) : {rel}")
                continue
            status = restore_file(path) if restore else patch_file(path)
            print(f"  {status:16} : {rel}")

    if not restore:
        print("\n-> Rechargez VS Code : Ctrl+Shift+P -> 'Developer: Reload Window'")
    return 0


if __name__ == "__main__":
    sys.exit(main())
