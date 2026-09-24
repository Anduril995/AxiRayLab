"""用户级JSONL会话记录；与光学项目分离，成功消息成对原子保存。"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from typing import Annotated, Literal

from pydantic import Field

from axiraylab.config import settings_lock
from axiraylab.contracts import Contract, new_id

SessionID = Annotated[str, Field(pattern=r'^CHAT-[0-9a-f]{32}$')]
MAX_SESSION_BYTES = 512 * 1024


class ChatSessionID(Contract):
    session_id: SessionID


class ChatSend(Contract):
    session_id: SessionID | None = None
    expected_turn: int = Field(default=0, ge=0)
    provider: Literal['QWEN_LOCAL', 'ONLINE_API'] = 'QWEN_LOCAL'
    text: str = Field(min_length=1, max_length=12000)


def now():
    return datetime.now(timezone.utc).isoformat()


class ChatHistory:
    def __init__(self, paths):
        self.root = paths.root / 'chat_sessions'
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, session_id):
        ChatSessionID(session_id=session_id)
        path = self.root / (session_id + '.jsonl')
        if path.is_symlink():
            raise ValueError('E_CHAT_PATH: 会话路径无效')
        return path

    def read(self, session_id):
        path = self.path(session_id)
        try:
            with path.open('rb') as stream:
                raw = stream.read(MAX_SESSION_BYTES + 1)
            if len(raw) > MAX_SESSION_BYTES:
                raise ValueError()
            rows = [json.loads(line) for line in raw.splitlines()]
            meta = rows[0]
            if (meta['type'] != 'session_meta' or meta['version'] != 1 or meta['id'] != session_id
                    or meta['provider'] not in ('QWEN_LOCAL', 'ONLINE_API')
                    or not isinstance(meta['timestamp'], str) or not isinstance(meta['title'], str)
                    or not isinstance(meta['identity'], dict)):
                raise ValueError()
            for index, row in enumerate(rows[1:], 1):
                if (row['type'] != 'turn' or row['turn'] != index
                        or not isinstance(row['user'], str) or not isinstance(row['assistant'], str)
                        or not isinstance(row['timestamp'], str) or not isinstance(row['model'], str)):
                    raise ValueError()
            return rows
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            raise ValueError('E_CHAT_HISTORY: 会话无法读取，原文件已保留') from None

    def describe(self, rows):
        meta = rows[0]
        return {**meta, 'turns': len(rows) - 1, 'updated_at': rows[-1]['timestamp'],
                'messages': [message for row in rows[1:] for message in (
                    {'role': 'user', 'content': row['user']}, {'role': 'assistant', 'content': row['assistant']})]}

    def list(self):
        sessions, unreadable = [], 0
        # 最近100个会话供界面展示；历史文件不自动清理。
        paths = sorted(self.root.glob('CHAT-*.jsonl'), key=lambda p: p.stat().st_mtime, reverse=True)
        for path in paths[:100]:
            try:
                info = self.describe(self.read(path.stem))
                sessions.append({k: v for k, v in info.items() if k != 'messages'})
            except ValueError:
                unreadable += 1
        return {'sessions': sessions, 'unreadable': unreadable, 'directory': str(self.root)}

    def prepare(self, params, identity):
        if params.session_id is None:
            if params.expected_turn != 0:
                raise ValueError('E_CHAT_CONFLICT: 新会话版本无效')
            rows = [{'type': 'session_meta', 'version': 1, 'id': new_id('CHAT'),
                     'timestamp': now(), 'title': ' '.join(params.text.split())[:48],
                     'provider': params.provider, 'identity': identity}]
        else:
            rows = self.read(params.session_id)
            if len(rows) - 1 != params.expected_turn:
                raise ValueError('E_CHAT_CONFLICT: 会话已更新，请重新打开')
            if rows[0]['provider'] != params.provider or rows[0]['identity'] != identity:
                raise ValueError('E_CHAT_MODEL_CHANGED: 当前模型与会话不同，请新建对话或恢复原模型配置')
            if self.path(params.session_id).stat().st_size > MAX_SESSION_BYTES - 85000:
                raise ValueError('E_CHAT_FULL: 本会话已达存储上限，请新建对话；历史仍保留')
        messages = self.describe(rows)['messages']
        limit = 6000 if params.provider == 'QWEN_LOCAL' else 24000
        while messages and (len(messages) >= 32 or sum(len(m['content']) for m in messages) + len(params.text) > limit):
            messages = messages[2:]
        messages.append({'role': 'user', 'content': params.text})
        return rows, messages

    def append(self, rows, params, reply):
        path = self.path(rows[0]['id'])
        with settings_lock(self.root):
            if path.exists():
                current = self.read(rows[0]['id'])
                if current != rows:
                    raise ValueError('E_CHAT_CONFLICT: 会话已更新，请重新打开')
            elif params.session_id is not None:
                raise ValueError('E_CHAT_CONFLICT: 会话文件已移动或删除')
            rows = rows + [{'type': 'turn', 'turn': len(rows), 'timestamp': now(), 'user': params.text,
                            'assistant': reply['text'], 'model': reply['model']}]
            data = ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows).encode('utf-8')
            if len(data) > MAX_SESSION_BYTES:
                raise ValueError('E_CHAT_FULL: 请新建对话；历史仍保留')
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(dir=self.root, prefix='.chat-', delete=False) as stream:
                    temporary = stream.name
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, path)
            finally:
                if temporary and os.path.exists(temporary):
                    os.unlink(temporary)
        return self.describe(rows)
