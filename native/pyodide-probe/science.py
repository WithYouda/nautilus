"""Fixed local computation, CSV, and PNG fixture for the Pyodide probe."""
import json
import sys
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
from matplotlib import pyplot as plt

workspace = Path("/work")
workspace.mkdir(exist_ok=True)
values = np.array([1.0, 2.0, 3.0, 4.0])
csv_path = workspace / "data.csv"
pd.DataFrame({"x": [0, 1, 2, 3], "value": values}).to_csv(csv_path, index=False)
table = pd.read_csv(csv_path)

figure, axes = plt.subplots(figsize=(4, 3))
axes.plot(table["x"], table["value"], marker="o")
axes.set(xlabel="x", ylabel="value", title="Local scientific computation")
figure.tight_layout()
png_path = workspace / "chart.png"
figure.savefig(png_path, format="png")
plt.close(figure)
png = png_path.read_bytes()
assert png.startswith(b"\x89PNG\r\n\x1a\n"), "Invalid PNG signature"

print(json.dumps({
    "versions": {"python": sys.version.split()[0], "numpy": np.__version__, "pandas": pd.__version__,
                 "matplotlib": matplotlib.__version__},
    "sum": float(values.sum()),
    "mean": float(values.mean()),
    "csv_rows": len(table),
    "csv_sum": float(table["value"].sum()),
    "png_path": str(png_path),
    "png_signature_hex": png[:8].hex(),
    "png_bytes": len(png),
}))
