"""独立的用户级记忆变更提示。仅在明确选择时编辑 hooks.json，不写信任记录。"""

import hashlib
import json
import os
import tempfile
import tomllib
from pathlib import Path


EVENT = 'UserPromptSubmit'
HANDLER = {'type': 'mcp_tool', 'server': 'dragon_memory', 'tool': 'memory_changes',
           'input': {'session': '${session_id}'}, 'timeout': 1}
GROUP = {'hooks': [HANDLER]}
STALE = '钩子配置已在别处更改，请重新打开「全局记忆」后再试。'


def unique_keys(pairs):
    """拒绝有重复键的文件，避免重写时丢失用户原有设置。"""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('hooks.json 含重复字段，请先检查用户配置。')
        result[key] = value
    return result


def contains_handler(value):
    """识别自定义的同名工具调用，避免重复添加或删除用户修改过的规则。"""
    if isinstance(value, dict):
        if all(value.get(key) == HANDLER[key] for key in ('type', 'server', 'tool')):
            return True
        return any(contains_handler(item) for item in value.values())
    return isinstance(value, list) and any(contains_handler(item) for item in value)


def read_config(home):
    """区分未配置、标准分组和自定义配置，不将其他钩子或命令返回给面板。"""
    path = home / 'hooks.json'
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError('hooks.json 不是普通文件，请在 Codex 设置中管理。')
    raw = path.read_bytes() if path.exists() else None
    config = home / 'config.toml'
    try:
        document = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique_keys) if raw is not None else {}
        settings = tomllib.loads(config.read_text(encoding='utf-8-sig')) if config.is_file() else {}
    except (json.JSONDecodeError, tomllib.TOMLDecodeError, UnicodeError) as error:
        raise ValueError('无法解析已有的用户配置，请检查 hooks.json 和 config.toml。') from error
    if not isinstance(document, dict) or not isinstance(document.get('hooks', {}), dict):
        raise ValueError('hooks.json 结构不兼容，已保留原文件。')
    groups = document.get('hooks', {}).get(EVENT, [])
    if not isinstance(groups, list) or any(not isinstance(g, dict) or not isinstance(g.get('hooks'), list)
                                          for g in groups):
        raise ValueError('已有 UserPromptSubmit 配置格式不兼容，已保留原文件。')
    matches = [group for group in groups if contains_handler(group)]
    if contains_handler(settings.get('hooks', {})) or (matches and matches != [GROUP]):
        state = 'custom'
    else:
        state = 'configured' if matches else 'missing'
    version = hashlib.sha256(raw).hexdigest() if raw is not None else 'absent'
    return {'state': state, 'version': version}, document, raw


def notice_status(home):
    """只报告规则是否存在，实际启用与信任状态由 Codex 管理。"""
    return read_config(home)[0]


def configure_notices(home, add, version):
    """增删唯一的标准分组。保留其他分组的顺序，并在写入前复核配置。"""
    state, document, raw = read_config(home)
    if state['state'] == 'custom':
        raise ValueError('已有自定义记忆变更钩子，请在 Codex 设置中管理。')
    if (state['state'] == 'configured') == add:
        return state
    if state['version'] != version:
        raise ValueError(STALE)
    events = document.setdefault('hooks', {})
    groups = events.setdefault(EVENT, [])
    if add:
        groups.append(GROUP)
    else:
        groups.remove(GROUP)
        if not groups:
            del events[EVENT]

    path = home / 'hooks.json'
    home.mkdir(parents=True, exist_ok=True)
    if raw is None:
        # 损坏的模板不能影响服务启动、已有规则移除或检查报告的显示。
        data = Path(__file__).with_name('memory-notices.json').read_bytes()
        if json.loads(data, object_pairs_hook=unique_keys) != document:
            raise ValueError('提示模板与标准配置不一致，请先核对插件安装。')
    else:
        data = (json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')
    with tempfile.TemporaryDirectory(dir=home, prefix='.memory-notices-') as tmp:
        staged = Path(tmp) / 'hooks.json'
        staged.write_bytes(data)
        staged.chmod(0o600)
        if read_config(home)[0] != state:
            raise ValueError(STALE)
        if raw is None and os.name != 'nt':
            os.link(staged, path)
        elif raw is None:
            staged.rename(path)
        else:
            staged.replace(path)
    return notice_status(home)
