"""管理使用者自己的因子记录和离线看板。"""
from .personal_library import main as _library


def main(argv=None):
    return _library("factor", argv)


if __name__ == "__main__":
    raise SystemExit(main())
