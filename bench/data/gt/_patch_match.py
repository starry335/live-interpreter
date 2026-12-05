import pathlib
p=pathlib.Path(r"D:\livetran\bench\gt\build_gt.py"); s=p.read_text(encoding="utf-8")
s=s.replace('    64: [("b_mewtype", "無限大ミュータイプ")],',
            '    64: [("b_mewtype", "無限大ミュータイプ"), ("p_ritsu", "峰月律")],')
s=s.replace('    153: [("b_popipa", "ポッピンパーティー"), ("b_pastel", "パスパレ")],',
            '    153: [("b_popipa", "ポッピンパーティー"), ("b_pastel", "パスパレ"), ("b_roselia", "ロゼリア")],')
p.write_text(s,encoding="utf-8")
q=pathlib.Path(r"D:\livetran\bench\tools\score_mentions.py"); t=q.read_text(encoding="utf-8")
t=t.replace('''import argparse
import json
from pathlib import Path''','''import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, r"D:\\livetran\\bangdream-hotword-bench\\skill\\scripts")
import common  # noqa: E402''')
t=t.replace('''            written = any(form in texts[unit.index] for form in table)''',
'''            if task == "zh":
                written = any(common._zh_contains(texts[unit.index], form) for form in table)
            else:
                written = any(common.surface_at_boundary(texts[unit.index], form) for form in table)''')
q.write_text(t,encoding="utf-8")
print("patched matchers + GT labels")
