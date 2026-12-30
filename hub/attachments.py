"""Validate explicitly selected browser files. Never open a client-supplied path."""
import base64
from pathlib import Path

from .settings import HubError


TEXT = {'.txt', '.md', '.csv', '.json', '.py', '.js', '.ts', '.tsx', '.jsx', '.html', '.css',
        '.xml', '.yaml', '.yml', '.toml', '.log', '.sql', '.rs', '.go', '.java', '.c', '.h', '.cpp'}
IMAGES = {'.png': bytes.fromhex('89504E470D0A1A0A'), '.jpg': bytes.fromhex('FFD8FF'),
          '.jpeg': bytes.fromhex('FFD8FF'), '.webp': b'RIFF'}


def prepare(prompt, files):
    if not isinstance(files, list) or len(files) > 6 or not isinstance(prompt, str):
        raise HubError('invalid_attachment', '每次最多添加 6 个文件')
    size, images = 0, []
    for entry in files:
        name = entry.get('name') if isinstance(entry, dict) else None
        if (not isinstance(name, str) or not 1 <= len(name) <= 180 or not name.isprintable()
                or any(c in name for c in ('/', chr(92), ':'))
                or name.lower() in ('auth.json', 'credentials.json') or name.lower().startswith('.env')):
            raise HubError('invalid_attachment', '请检查文件名，不能添加认证或环境文件')
        try:
            data = base64.b64decode(entry['data'], validate=True)
        except (ValueError, KeyError, TypeError):
            raise HubError('invalid_attachment', '附件读取失败') from None
        size += len(data)
        if not data or size > 6 * 1024 * 1024:
            raise HubError('invalid_attachment', '附件不能为空，合计最多 6 MB')
        suffix = Path(name).suffix.lower()
        if suffix in IMAGES and data.startswith(IMAGES[suffix]) and (suffix != '.webp' or data[8:12] == b'WEBP'):
            images.append((suffix, entry['data']))
        elif suffix in TEXT and len(data) <= 256 * 1024:
            try:
                text = data.decode('utf-8-sig')
            except UnicodeError:
                raise HubError('invalid_attachment', '文本附件需使用 UTF-8 编码') from None
            prompt += chr(10).join(['', '', '[文本附件：' + name + ']', text, '[附件结束]'])
        else:
            raise HubError('invalid_attachment', '仅支持 PNG、JPEG、WebP 或 256 KB 以内的 UTF-8 文本和代码')
    return prompt, images
