"""将已核对归属的 Windows 本地路径移入系统回收站并核验恢复凭据。"""

from __future__ import annotations

import os
import stat
import struct
from pathlib import Path
from time import sleep

_RECYCLE_ON_DELETE = 0x00080000
_ADD_UNDO_RECORD = 0x20000000
_TRANSFER_RECYCLE = 0x80


def _indexed_origin(index: Path) -> Path:
    for attempt in range(5):
        try:
            data = index.read_bytes()
            break
        except PermissionError:
            if attempt == 4:
                raise
            sleep(0.05)  # Shell 完成操作后可能仍短暂持有索引。
    try:
        version, _, _ = struct.unpack_from("<QQQ", data)
        if version == 1:
            encoded = data[24:]
        elif version == 2:
            length, = struct.unpack_from("<I", data, 24)
            encoded = data[28:28 + length * 2]
        else:
            raise ValueError(f"不支持的回收索引版本 {version}")
        return Path(encoded.decode("utf-16-le").split("\0", 1)[0])
    except (struct.error, ValueError) as exc:
        raise OSError(f"无法读取回收站索引：{index}") from exc


def _shell_recycle(path: Path, recycle_root: Path) -> Path:
    import pythoncom
    import winerror
    from win32com.server.policy import DesignatedWrapPolicy
    from win32com.shell import shell, shellcon

    class RecycleProgress(DesignatedWrapPolicy):
        _com_interfaces_ = [shell.IID_IFileOperationProgressSink]
        _public_methods_ = ["PreDeleteItem", "PostDeleteItem"]

        def __init__(self):
            self.destination = None
            self._wrap_(self)

        def PreDeleteItem(self, flags, item):
            source = Path(item.GetDisplayName(shellcon.SIGDN_FILESYSPATH))
            if not flags & _TRANSFER_RECYCLE or source != path:
                raise pythoncom.com_error(winerror.E_ABORT, "拒绝不可恢复或超出范围的操作", None, None)

        def PostDeleteItem(self, _flags, _item, result, created):
            if result >= 0 and created is not None:
                self.destination = Path(created.GetDisplayName(shellcon.SIGDN_FILESYSPATH))

    try:
        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
        try:
            # 显式要求回收，保留不可回收警告。不启用一律确认或永久删除。
            flags = (_RECYCLE_ON_DELETE | _ADD_UNDO_RECORD | shellcon.FOFX_EARLYFAILURE
                     | shellcon.FOF_NOERRORUI | shellcon.FOF_SILENT
                     | shellcon.FOF_NO_CONNECTED_ELEMENTS | shellcon.FOF_WANTNUKEWARNING)
            operation = pythoncom.CoCreateInstance(shell.CLSID_FileOperation, None,
                                                    pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IFileOperation)
            operation.SetOperationFlags(flags)
            item = shell.SHCreateItemFromParsingName(str(path), None, shell.IID_IShellItem)
            progress = RecycleProgress()
            operation.DeleteItem(item, pythoncom.WrapObject(progress, shell.IID_IFileOperationProgressSink))
            operation.PerformOperations()
            destination = progress.destination
            if operation.GetAnyOperationsAborted() or destination is None:
                raise OSError(f"Windows 未确认目标可恢复：{path}")
        finally:
            pythoncom.CoUninitialize()
    except pythoncom.com_error as exc:
        raise OSError(f"Windows 回收失败：{path}，HRESULT=0x{exc.hresult & 0xffffffff:08X}") from exc
    if destination.parent != recycle_root or not destination.name.startswith("$R"):
        raise OSError(f"回收结果未落到本卷的当前用户回收站：{destination}")
    return destination


def recycle_path(path: Path) -> dict:
    """移入系统回收站，返回原始路径及可恢复的索引和数据路径。"""
    path = Path(path)
    if not path.is_absolute() or path == Path(path.anchor):
        raise ValueError(f"回收目标必须是明确的文件或目录绝对路径：{path}")
    info = path.lstat()
    if (path.resolve(strict=True) != path or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode))):
        raise ValueError(f"无法回收非普通文件、符号链接或联接点：{path}")
    if os.name != "nt":
        raise OSError("此入口需要 Windows 系统回收站")

    try:
        import win32api
        import win32con
        import win32security
    except ImportError as exc:
        raise OSError("Windows 回收站需要当前环境的 pywin32") from exc

    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        sid, _ = win32security.GetTokenInformation(token, win32security.TokenUser)
    finally:
        token.Close()
    recycle_root = Path(path.anchor) / "$Recycle.Bin" / win32security.ConvertSidToStringSid(sid)
    if not recycle_root.is_dir():
        raise OSError(f"系统回收站不可访问，保留原件：{path}")
    destination = _shell_recycle(path, recycle_root)
    index = destination.with_name("$I" + destination.name[2:])
    is_dir = stat.S_ISDIR(info.st_mode)
    data_ok = destination.is_dir() if is_dir else destination.is_file() and destination.stat().st_size == info.st_size
    try:
        original = _indexed_origin(index)
    except OSError as exc:
        raise OSError(f"未能读取回收站恢复记录：{path} -> {index}") from exc
    if path.exists() or not data_ok or original != path:
        raise OSError(f"未核实原路径与回收站恢复记录：{path} -> {destination}")
    return {"original_path": str(path), "recycle_index_path": str(index),
            "recycle_data_path": str(destination), "can_restore": True}
