"""Download the open research dataset used in Milestone 1 into data/raw/ghosh2024/.

Source: https://huggingface.co/datasets/sohomghosh/Indian_IPO_datasets  (CC BY-NC-SA 4.0)
Hashes are recorded in data/processed/source_registry.jsonl by the pipeline.
"""
from pathlib import Path
from urllib.request import urlopen

BASE = "https://huggingface.co/datasets/sohomghosh/Indian_IPO_datasets/resolve/main"
FILES = {
    "README.md": "README.md",
    "ipo_mainline_final_data_v18.xlsx": "ipo_mainline_final_data_v18.xlsx",
    "SME_data_final_v11.xlsx": "SME_data_final_v11.xlsx",
    "GMP_data/GMP_Mainline_2019_2024YTD_Investorgrain_CLEAN.xlsx": "GMP_Mainline_2019_2024YTD_Investorgrain_CLEAN.xlsx",
}
OUT = Path(__file__).resolve().parents[1] / "data" / "raw" / "ghosh2024"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for remote, local in FILES.items():
        target = OUT / local
        if target.exists():
            print("exists ", target.name)
            continue
        with urlopen(f"{BASE}/{remote}", timeout=120) as r:
            target.write_bytes(r.read())
        print("fetched", target.name, target.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
