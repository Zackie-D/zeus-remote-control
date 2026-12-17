"""Patch a single Remote-SSH host entry without reformatting JSON with comments."""

import fcntl
import json
import os
from pathlib import Path
import re
import stat
import tempfile

KEY = "remote.SSH.serverInstallPath"
STRING = r'"(?:\\.|[^"\\])*"'


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("VS Code 设置中存在重复键")
        result[key] = value
    return result


def parse(raw):
    # Preserve offsets so edits can use original comments, indentation and EOLs.
    def mask(m):
        text = m.group()
        return text if text.startswith('"') else " " * len(text)

    text = re.sub(STRING + r"|//[^\r\n]*|/\*[\s\S]*?\*/", mask, raw)
    text = re.sub(STRING + r"|,(?=\s*[\]}])", mask, text)
    data = json.loads(text, object_pairs_hook=unique)
    if not isinstance(data, dict) or not isinstance(data.get(KEY, {}), dict):
        raise ValueError("VS Code 安装路径配置不是对象")
    if any(not isinstance(v, str) for v in data.get(KEY, {}).values()):
        raise ValueError("VS Code 安装路径格式不受支持")
    return text, data


def members(text, opening):
    decoder = json.JSONDecoder()

    def next_char(i):
        return re.compile(r"\s*").match(text, i).end()

    i = next_char(opening + 1)
    items = {}
    while text[i] != "}":
        key, end = decoder.raw_decode(text, i)
        start = next_char(next_char(end) + 1)
        _, end = decoder.raw_decode(text, start)
        items[key] = (i, start, end)
        i = next_char(end)
        if text[i] == ",":
            i = next_char(i + 1)
    return items


def patched(raw, alias, expected, target):
    text, data = parse(raw)
    paths = data.get(KEY, {})
    if paths.get(alias) != expected:
        raise ValueError("此主机的安装路径已被用户修改")
    if expected == target:
        return raw
    opening = text.index("{")
    top = members(text, opening)
    if KEY in top:
        opening = top[KEY][1]
    if expected is None:
        if KEY not in top:
            key, value, other = KEY, {alias: target}, top
        else:
            key, value, other = alias, target, paths
        entry = json.dumps(key) + ": " + json.dumps(value) + ("," if other else "")
        new = raw[: opening + 1] + entry + raw[opening + 1 :]
    else:
        entries = members(text, opening)
        start, value, end = entries[alias]
        if target is None:
            # When removing the last item, account for an optional trailing comma.
            following = re.match(r"\s*,", text[end:])
            if following:
                comma = end + following.end() - 1
                new = raw[:start] + raw[end:comma] + raw[comma + 1 :]
            else:
                rest = re.match(
                    r"\s*,",
                    re.sub(
                        r"//[^\r\n]*|/\*[\s\S]*?\*/",
                        lambda m: " " * len(m.group()),
                        raw[end:],
                    ),
                )
                if rest:
                    comma = end + rest.end() - 1
                    new = raw[:start] + raw[end:comma] + raw[comma + 1 :]
                else:
                    new = raw[:start] + raw[end:]
                if len(entries) > 1:
                    comma = text.rindex(",", opening, start)
                    new = new[:comma] + new[comma + 1 :]
        else:
            new = raw[:value] + json.dumps(target) + raw[end:]
    if target is None:
        del paths[alias]
    else:
        paths[alias] = target
    data[KEY] = paths
    if parse(new)[1] != data:
        raise ValueError("无法安全合并 VS Code 配置")
    return new


def read_file(path):
    if path.is_symlink():
        raise ValueError("VS Code 设置为符号链接，已保留")
    if not path.exists():
        return None
    st = path.stat()
    if (
        not stat.S_ISREG(st.st_mode)
        or st.st_uid != os.getuid()
        or st.st_nlink != 1
        or st.st_size > 4 * 1024 * 1024
    ):
        raise ValueError("无法安全更新 VS Code 设置")
    return path.read_bytes()


def source(raw):
    return (raw or b"").decode("utf-8-sig") if raw and raw.strip() else "{}"


def get(path, alias):
    return parse(source(read_file(path)))[1].get(KEY, {}).get(alias)


def change(path, alias, expected, target, state, *, move_to=None):
    with (state.parent / "settings.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        before = read_file(path)
        original = source(before)
        result = patched(original, alias, expected, target)
        if move_to is not None:
            # Move the owned entry in one write. Never replace another host's setting.
            result = patched(result, move_to, None, expected)
        if result == original:
            return
        if before:
            # A single private recovery copy, never placed in the repository.
            backup = state / "vscode-before-adaptation.bak"
            if not backup.exists():
                with backup.open("xb") as f:
                    os.fchmod(f.fileno(), 0o600)
                    f.write(before)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            if before and before.startswith(b"\xef\xbb\xbf"):
                f.write(b"\xef\xbb\xbf")
            f.write(result.encode())
            os.fchmod(
                f.fileno(), path.stat().st_mode & 0o777 if before is not None else 0o600
            )
        try:
            if read_file(path) != before:
                raise ValueError("VS Code 设置正在编辑，保留原文件")
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)
