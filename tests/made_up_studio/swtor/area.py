def objects(rows):
    return [dict(r, fields={int(k): v for k, v in r["fields"].items()}) for r in rows]
