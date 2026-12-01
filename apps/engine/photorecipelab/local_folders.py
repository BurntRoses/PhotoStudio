"""Open a known workspace folder with the host file manager."""
import os
import platform
import subprocess
from pathlib import Path

from .operations import WorkflowError


def open_folder(folder: Path, root: Path) -> None:
    target = folder.resolve()
    if not target.is_relative_to(root.resolve()) or not target.is_dir():
        raise WorkflowError('任务文件夹不存在')
    try:
        system = platform.system()
        if system == 'Windows':
            os.startfile(str(target))
        else:
            command = 'open' if system == 'Darwin' else 'xdg-open'
            subprocess.run([command, str(target)], check=True, timeout=5,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        raise WorkflowError('无法打开文件夹，请检查系统文件管理器') from exc
