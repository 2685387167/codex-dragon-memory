"""启动异常时显示一次系统提醒。此模块只在出现异常时加载。"""

import hashlib
import os
import shutil
import subprocess
import sys
import threading


TITLE = '龙娘人设与记忆 · 启动安全提醒'


def warning_text(warnings):
    """只显示插件预定义的文字，拒绝把配置文件、外部命令或异常原文拼进弹窗。"""
    try:
        from startup_security import MESSAGES
        known = set(MESSAGES.values())
    except (ImportError, OSError, SyntaxError, ValueError, TypeError, AttributeError):
        known = set()
    reasons = dict.fromkeys(item for item in warnings if item in known)
    if not reasons or any(item not in known for item in warnings):
        reasons['这次启动未能完成安全检查。'] = None
    return '\n'.join('• ' + reason for reason in reasons) + (
        '\n\n如已使用记忆变更提示，请先在 Codex「设置 → 钩子」暂停 memory_changes。'
        '\n核对服务和插件来源，处理后重启 Codex 复查。'
        '\n\n可在插件的「更新记录」查看本次检查结果。')


def show_dialog(message):
    """用系统对话框显示提醒。只传固定文案，关闭对话框不会授权或修改配置。"""
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        show = ctypes.WinDLL('user32', use_last_error=True).MessageBoxW
        show.argtypes = (wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT)
        show.restype = ctypes.c_int
        # 警告图标、确定按钮和前台提示，不锁定 Codex 窗口。
        return bool(show(None, message, TITLE, 0x30 | 0x10000))
    if sys.platform == 'darwin':
        script = ('on run argv\n'
                  'display alert (item 1 of argv) message (item 2 of argv) as warning\n'
                  'end run')
        args = ['/usr/bin/osascript', '-e', script, TITLE, message]
    elif os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'):
        if zenity := shutil.which('zenity', path='/usr/bin:/bin'):
            args = [zenity, '--warning', '--no-markup', '--title', TITLE, '--text', message]
        elif kdialog := shutil.which('kdialog', path='/usr/bin:/bin'):
            args = [kdialog, '--title', TITLE, '--sorry', message]
        else:
            return False
    else:
        return False
    return subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, check=False).returncode == 0


def claim_alert(data_dir, pid, instance, get_instance):
    """按宿主启动实例原子占位。标记独立于检查数据库，跨进程、跨版本共用。"""
    directory = data_dir / 'startup-alerts'
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    token = hashlib.sha256(instance.encode('utf-8')).hexdigest()[:24]
    marker = directory / f'{pid}-{token}.shown'
    try:
        marker.touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        return False

    # 仅在下一次异常时清理已退出宿主的空标记，不清理并发运行的其他宿主。
    if instance and directory.resolve() == directory.absolute():
        try:
            for old in directory.glob('*.shown'):
                owner, _, previous = old.stem.partition('-')
                if (old == marker or not owner.isdecimal() or len(owner) > 10 or len(previous) != 24
                        or not all(ch in '0123456789abcdef' for ch in previous)
                        or old.is_symlink() or old.stat().st_size != 0):
                    continue
                created = get_instance(int(owner))
                if not created or hashlib.sha256(created.encode('utf-8')).hexdigest()[:24] != previous:
                    old.unlink(missing_ok=True)
        except (OSError, ValueError, OverflowError):
            pass
    return True


def notify_once(data_dir, pid, instance, warnings, get_instance):
    """仅异常时占位。弹窗在独立线程中等待，主服务可以继续接收和处理请求。"""
    if not warnings:
        return

    def deliver():
        """系统无法显示时保留原有面板与日志提醒，不循环重试。"""
        try:
            if show_dialog(warning_text(warnings)):
                return
        except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
            pass
        if sys.stderr:
            print('启动安全提醒未能显示，请查看插件面板。', file=sys.stderr)

    if claim_alert(data_dir, pid, instance, get_instance):
        worker = threading.Thread(target=deliver, name='startup-alert', daemon=True)
        worker.start()
        return worker
