import json
import os

from core.config_models import PowerSeqConfig


def _write_config_file(cfg: PowerSeqConfig, path: str) -> None:
    """Write config to disk by extension. Pure I/O; safe to call off-main-thread."""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xlsm", ".xls"):
        from excel import export_powerseq_to_excel

        export_powerseq_to_excel(cfg, path)
    else:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg.to_dict(), f, indent=2, ensure_ascii=False)
