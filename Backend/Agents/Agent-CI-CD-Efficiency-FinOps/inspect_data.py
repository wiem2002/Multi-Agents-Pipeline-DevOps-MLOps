import json, glob
import pandas as pd

def load_any(path):
    with open(path, encoding="utf-8") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError:
            f.seek(0)
            return [json.loads(l) for l in f if l.strip()]

for name in ["repositories", "runs"]:
    path = f"data/raw/{name}.json"
    data = load_any(path)
    print("=" * 60)
    print(path, "| type:", type(data).__name__, "| taille:", len(data))
    if isinstance(data, dict):
        print("clés du dict:", list(data.keys())[:15])
        first = next(iter(data.values()))
        if isinstance(first, list) and first:
            first = first[0]
    else:
        first = data[0]
    print("exemple (tronqué):")
    print(json.dumps(first, indent=2, default=str)[:1800])

for p in glob.glob("data/raw/*.csv"):
    df = pd.read_csv(p)
    print("=" * 60)
    print(p, df.shape)
    print(df.head(3).to_string())