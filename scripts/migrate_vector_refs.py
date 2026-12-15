"""一次性遷移 CLI：把專案檔的 `VOUT[k]` 元素引用改為 base 名＋Take（第 5 步）。

預設 dry-run（只報告不寫檔）；加 `--write` 才寫回。寫回前比對遷移前後的 Verilog assign 行，
不同就拒寫。未指定檔案時處理 `output/*.json` 與根目錄 `powerseq.json` 中含 rails 的專案檔。

用法：
    python scripts/migrate_vector_refs.py            # dry-run
    python scripts/migrate_vector_refs.py --write    # 寫回
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_SRC = str(ROOT / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from codegen.verilog_generator import generate_verilog
from core.config_models import PowerSeqConfig
from core.vector_ref_migration import NoDimVectorError, migrate_config


def _assign_lines(cfg: PowerSeqConfig) -> list[str]:
    return [line for line in generate_verilog(cfg).splitlines() if line.strip().startswith("assign")]


def _default_paths() -> list[Path]:
    paths = sorted((ROOT / "output").glob("*.json")) + [ROOT / "powerseq.json"]
    return [p for p in paths if p.exists()]


def process(path: Path, write: bool) -> int:
    """回傳 0 表示成功（含無需遷移），1 表示拒絕（錯誤）。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("rails"), list):
        print(f"skip   {path.name}: 不是專案檔")
        return 0
    cfg = PowerSeqConfig.from_dict(data)
    try:
        before = _assign_lines(cfg)
    except Exception as exc:  # 無法產生 Verilog 的專案不靜默遷移
        print(f"ERROR  {path.name}: 無法產生 Verilog（{exc}），略過")
        return 1
    migrated = copy.deepcopy(cfg)
    try:
        count = migrate_config(migrated)
    except NoDimVectorError as exc:
        print(f"ERROR  {path.name}: {exc}")
        return 1
    if count == 0:
        print(f"ok     {path.name}: 無需遷移")
        return 0
    if _assign_lines(migrated) != before:
        print(f"ERROR  {path.name}: 遷移後 Verilog assign 行會改變，拒絕寫入")
        return 1
    print(f"{'write' if write else 'dry'}    {path.name}: {count} 筆引用")
    if write:
        path.write_text(json.dumps(migrated.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", type=Path, help="要處理的專案檔（預設：output/*.json、powerseq.json）")
    parser.add_argument("--write", action="store_true", help="寫回檔案（預設只 dry-run）")
    args = parser.parse_args(argv)
    paths = args.files or _default_paths()
    failures = sum(process(p, args.write) for p in paths)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
