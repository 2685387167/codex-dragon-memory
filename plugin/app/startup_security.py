"""仅在安装和宿主启动时检查本机服务与文件。结果只含预定义的提示，不回传用户配置。"""

import hashlib
import json
import os
import stat
import subprocess
import tomllib
from pathlib import Path


SERVICE = 'dragon_memory'
MAX_BYTES = 16 * 1024 * 1024
READ_ERRORS = (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError)
MESSAGES = {
    'collision': '发现其他配置也声明了 dragon_memory，可能存在同名服务冲突。',
    'service': 'Codex 选用的 dragon_memory 服务与本插件的启动配置不一致。',
    'files': '运行目录、安装源或插件文件与安装时不一致。',
    'unverified': '缺少安装时的校验记录。旧版更新器和手动注册可能没有生成记录，请用可信安装包运行 python install.py。',
    'config': '未能完整核对本机服务配置。',
    'unreadable': '未能读取完整的安装源或插件文件。',
}


def local_path(value):
    """统一 Windows 本地盘路径，兼容 Codex 首次注册市场时记录的长路径前缀。"""
    path = os.fspath(value)
    if os.name == 'nt' and path.startswith('\\\\?\\') and path[5:7] == ':\\':
        path = path[4:]
    return Path(path)


def regular_path(path, *, directory=False):
    """拒绝链接、Windows 目录联接和特殊文件，避免检查时跟随外部路径。"""
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError('插件包含链接或不支持的文件类型。')
    return info.st_size


def package_digest(root, *, source=False):
    """按相对路径和内容计算插件 SHA-256。仅打包源码时跳过本地编译缓存。"""
    digest = hashlib.sha256()
    remaining = MAX_BYTES
    pending = [root]
    paths = []
    count = 0
    while pending:
        directory = pending.pop()
        regular_path(directory, directory=True)
        for path in directory.iterdir():
            count += 1
            if count > 1024:
                raise ValueError('插件文件数量超过限制。')
            if source and (path.name == '__pycache__' or path.suffix in ('.pyc', '.pyo')):
                continue
            if stat.S_ISDIR(path.lstat().st_mode):
                pending.append(path)
            else:
                remaining -= regular_path(path)
                if remaining < 0:
                    raise ValueError('插件文件总大小超过限制。')
                paths.append(path)
    for path in sorted(paths, key=lambda item: item.relative_to(root).as_posix()):
        digest.update(path.relative_to(root).as_posix().encode('utf-8') + b'\0')
        with path.open('rb') as stream:
            digest.update(hashlib.file_digest(stream, 'sha256').digest())
    return digest.hexdigest()


def pin_installation(db, version, snapshot, expected):
    """只有确认安装时才登记摘要。启动检查不会用当前文件重建或覆盖基准。"""
    if package_digest(snapshot / 'plugin') != expected:
        raise ValueError('本地安装源与本次安装包不一致，请重新取得可信安装包。')
    db.execute('''CREATE TABLE IF NOT EXISTS install_integrity (
               version TEXT PRIMARY KEY, source TEXT NOT NULL, digest TEXT NOT NULL)''')
    db.execute('INSERT OR REPLACE INTO install_integrity VALUES (?, ?, ?)',
               (version, str(snapshot.resolve()), expected))


def file_issues(running, snapshot, pin):
    """旧安装缺少基准时仍比对两份文件，明确标出无法完整校验。"""
    if pin and snapshot != local_path(pin['source']):
        return ['files']
    installed = package_digest(running)
    if installed != package_digest(snapshot / 'plugin') or (pin and installed != pin['digest']):
        return ['files']
    return [] if pin else ['unverified']


def json_config(path):
    """仅读取受限大小的本地配置，不解析或执行其中声明的启动命令。"""
    if regular_path(path) > 1024 * 1024:
        raise ValueError('配置文件过大。')
    return json.loads(path.read_text(encoding='utf-8-sig'))


def declares_service(folder):
    """查找标准 MCP 配置及清单中声明的本地配置，排除插件目录外的文件。"""
    manifest = folder / '.codex-plugin' / 'plugin.json'
    config = '.mcp.json'
    if manifest.is_file():
        regular_path(manifest.parent, directory=True)
        config = json_config(manifest).get('mcpServers', config)
    if isinstance(config, dict):
        return SERVICE in config.get('mcpServers', config)
    for name in config if isinstance(config, list) else [config]:
        if not isinstance(name, str) or Path(name).anchor or '..' in Path(name).parts:
            continue
        path = folder / name
        if not path.is_file() or not path.resolve().is_relative_to(folder.resolve()):
            continue
        servers = json_config(path)
        if SERVICE in servers.get('mcpServers', servers):
            return True
    return False


def conflicting_config(home, config):
    """核对用户层及其他已启用插件的本地声明。多版本缓存无法判断来源时以生效配置为准。"""
    if SERVICE in config.get('mcp_servers', {}):
        return True
    for key, options in config.get('plugins', {}).items():
        if not options.get('enabled') or key == 'dragon-memory@dragon-local':
            continue
        name, _, market = key.rpartition('@')
        if any(not item or item in ('.', '..') or Path(item).name != item for item in (name, market)):
            continue
        base = home / 'plugins/cache' / market / name
        if not base.is_dir():
            continue
        regular_path(base, directory=True)
        folders = [item for item in base.iterdir() if item.is_dir()]
        # 只有历史缓存声明同名服务时不能据此断言冲突。优先使用明确指向某版的 latest。
        latest = base / 'latest'
        if latest in folders and latest.resolve().parent == base.resolve():
            folders = [latest.resolve()]
        for folder in folders:
            regular_path(folder, directory=True)
            if not declares_service(folder):
                break
        else:
            if folders:
                return True
    return False


def service_matches(home, running, command):
    """读取生效的单个 MCP 服务。只核对配置，不发起 MCP 调用。"""
    result = subprocess.run(command('mcp', 'get', SERVICE, '--json'), cwd=home,
                            env={**os.environ, 'CODEX_HOME': str(home)}, capture_output=True,
                            check=True, timeout=6, encoding='utf-8')
    entry = json.loads(result.stdout)
    config = entry['transport']
    return (entry['name'] == SERVICE and entry['enabled'] is True
            and config['type'] == 'stdio' and config['command'] == 'python'
            and config['args'] == ['-B', 'app/server.py']
            and not config.get('env') and config.get('env_vars') == ['CODEX_HOME']
            and local_path(config['cwd']) == running)


def inspect_startup(updater, pin):
    """各项检查互不影响。异常只保留类别，不将路径、命令或环境变量写入报告。"""
    issues = []
    running = local_path(updater.plugin_root)
    home = local_path(updater.home)
    try:
        expected = home / 'plugins/cache/dragon-local/dragon-memory' / updater.version
        if running != expected or not service_matches(home, running, updater.codex_command):
            issues.append('service')
    except (*READ_ERRORS, subprocess.SubprocessError):
        issues.append('config')
    try:
        config = tomllib.loads((home / 'config.toml').read_text(encoding='utf-8-sig'))
    except READ_ERRORS:
        return [MESSAGES[key] for key in dict.fromkeys([*issues, 'config', 'unreadable'])]
    try:
        if conflicting_config(home, config):
            issues.append('collision')
    except READ_ERRORS:
        if 'config' not in issues:
            issues.append('config')
    try:
        entry = config['marketplaces']['dragon-local']
        snapshot = local_path(entry['source'])
        if (entry.get('source_type') != 'local' or snapshot.parent != local_path(updater.marketplace_cache)
                or not snapshot.name.startswith(updater.version + '-')):
            issues.append('files' if pin else 'unverified')
        else:
            regular_path(snapshot, directory=True)
            issues.extend(file_issues(running, snapshot, pin))
    except READ_ERRORS:
        issues.append('unreadable')
    return [MESSAGES[key] for key in issues]
