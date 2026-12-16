from config import RUNTIME_DIR

AUTO_TAVEX_IMPORT_FLAG = RUNTIME_DIR / "auto_tavex_import.enabled"


def is_auto_tavex_import_enabled():
    return AUTO_TAVEX_IMPORT_FLAG.exists()
