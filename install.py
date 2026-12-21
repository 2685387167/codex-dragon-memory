"""从仓库根目录安装插件，并验证 Codex 已启用它。"""

import argparse
import shutil
import sqlite3
import sys
from pathlib import Path


def main():
    """使用本机 Codex CLI 完成市场注册、安装和状态核对。"""
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='安装龙娘人设与记忆，默认保留原有用户设置。')
    parser.add_argument('--with-memory-notices', action='store_true',
                        help='添加用户级记忆变更提示，首次使用需在 Codex 设置中信任。')
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        print("需要 Python 3.11 或更新版本。", file=sys.stderr)
        return 1

    codex = shutil.which("codex")
    if codex is None:
        print("找不到 Codex CLI，请安装后确认终端可以运行 codex。", file=sys.stderr)
        return 1

    root = Path(__file__).resolve().parent
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(root / 'plugin/app'), str(root / 'plugin/skills/dragon-memory/scripts')]
    from notices import configure_notices, notice_status
    from store import Store
    from updates import Updates

    try:
        store = Store()
        version = Updates(root / 'plugin', store).install_local(root)
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"安装未完成。{error}", file=sys.stderr)
        return 1

    print(f"「龙娘人设与记忆」{version} 已安装并启用，安装源已保存。")
    if args.with_memory_notices:
        try:
            configure_notices(store.home, True, notice_status(store.home)['version'])
        except (OSError, ValueError) as error:
            print(f"插件已安装，未能添加记忆变更提示。{error}", file=sys.stderr)
            return 2
        print('记忆变更提示已配置。请在「设置 → 钩子」核对用户配置中的 dragon_memory / memory_changes，首次使用需点击「信任」。')
    else:
        print('可选的「记忆变更提示」可向已有聊天提供人设改动行和变更记忆的简短原文。安装保留已有选择，可在「全局记忆」页添加或移除。')
    print("请打开新的 Codex 聊天，输入「打开龙娘人设与记忆管理面板」。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

