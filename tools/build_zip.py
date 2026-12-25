#!/usr/bin/env python3
"""Збирає zip/<скіл>.zip для агентів на безкоштовному Claude. Запускати після кожної правки скілів."""
import os
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILLS = os.path.join(ROOT, "plugins", "travelon-agent", "skills")
for name in sorted(os.listdir(SKILLS)):
    out = os.path.join(ROOT, "zip", name + ".zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for base, dirs, files in os.walk(os.path.join(SKILLS, name)):
            dirs[:] = sorted(d for d in dirs if d != "__pycache__")
            for f in sorted(files):
                p = os.path.join(base, f)
                info = zipfile.ZipInfo(os.path.relpath(p, SKILLS), (2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, open(p, "rb").read())
    print(name + ".zip")
