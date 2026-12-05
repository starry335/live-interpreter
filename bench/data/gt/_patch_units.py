import pathlib
p=pathlib.Path(r"D:\livetran\bench\gt\build_gt.py"); s=p.read_text(encoding="utf-8")
s=s.replace('''    out = ROOT / "gt" / "dense20_rows.json"''',
'''    units_out = []
    for unit in UNITS:
        idx = unit["idx"]
        units_out.append({
            "idx": idx,
            "start": round(unit["start"], 2),
            "end": round(unit["end"], 2),
            "ja_ref": JA_FIX.get(idx) or unit["ja"],
            "zh_ref": ZH_FIX.get(idx) or unit["zh"],
            "groups": [group for group, _ in LABELS.get(idx, [])],
        })
    (ROOT / "gt" / "dense20_units.json").write_text(
        json.dumps(units_out, ensure_ascii=False, indent=1), encoding="utf-8")
    out = ROOT / "gt" / "dense20_rows.json"''')
p.write_text(s,encoding="utf-8")
q=pathlib.Path(r"D:\livetran\bench\tools\score_mentions.py"); t=q.read_text(encoding="utf-8")
t=t.replace('''def load_gt(path: Path) -> list[Unit]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    units: dict[tuple[float, float], Unit] = {}
    for row in rows:
        key = (row["chunk_start_s"], row["chunk_end_s"])
        unit = units.get(key)
        if unit is None:
            unit = units[key] = Unit(len(units), *key)
        unit.groups.add(row["group"])
    return list(units.values())''',
'''def load_units(path: Path) -> list[Unit]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    units = []
    for row in rows:
        unit = Unit(int(row["idx"]), float(row["start"]), float(row["end"]))
        unit.groups = set(row.get("groups") or [])
        units.append(unit)
    units.sort(key=lambda unit: unit.index)
    return units''')
t=t.replace('ap.add_argument("--gt", default=r"D:\\livetran\\bench\\gt\\dense20_rows.json")',
            'ap.add_argument("--units", default=r"D:\\livetran\\bench\\gt\\dense20_units.json")')
t=t.replace('units = load_gt(Path(args.gt))','units = load_units(Path(args.units))')
q.write_text(t,encoding="utf-8")
print("patched units file")
