"""项目内许可过滤的确定性稀疏检索；所有内容均视为不可信文本。"""
import getpass
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from axiraylab.contracts import canonical, content_hash, new_id
from axiraylab.integration_contracts import SourceAsset

MAX_DOCUMENT = 256*1024


def tokens(text):
    parts = re.findall(r'[A-Za-z0-9_]+(?:[.:-][A-Za-z0-9_]+)*|[\u3400-\u9fff]+', text)
    result = []
    for part in parts:
        if '\u3400' <= part[0] <= '\u9fff':
            result.extend(part[i:i+2] for i in range(len(part)-1))
            if len(part) == 1:
                result.append(part)
        else:
            result.append(part.lower())
    return result


def chunks(text):
    """按空行、标题和完整代码块分段；超长块拒绝，行号对应原文。"""
    output, lines, section, start, fence = [], [], '', 1, ''
    def flush(end):
        nonlocal lines
        if lines and any(line.strip() for line in lines):
            body = '\n'.join(lines)
            if len(body) > 5000:
                raise ValueError('E_DOCUMENT_BLOCK_SIZE: 请将超长段落/表格/代码分为完整小块')
            output.append({'section': section, 'line_start': start, 'line_end': end, 'text': body,
                           'content_hash': hashlib.sha256(body.encode('utf-8')).hexdigest()})
        lines = []
    all_lines = text.splitlines()
    for number, line in enumerate(all_lines, 1):
        if not fence and line.startswith('#'):
            flush(number-1)
            section = line.lstrip('#').strip()[:256]
        if not lines:
            start = number
        lines.append(line)
        marker = re.match(r'^(`{3,}|~{3,})', line.strip())
        if marker:
            if not fence:
                fence = marker[0]
            elif marker[0][0] == fence[0] and len(marker[0]) >= len(fence) and not line.strip()[len(marker[0]):].strip():
                fence = ''
        if not fence and not line.strip():
            flush(number)
    if fence:
        raise ValueError('E_DOCUMENT_UNCLOSED_CODE_BLOCK')
    flush(len(all_lines))
    if not output or len(output) > 256:
        raise ValueError('E_DOCUMENT_CHUNKS: 需要1—256个非空片段')
    return output


def preview(path):
    source = Path(path)
    if source.suffix.lower() not in ('.txt', '.md') or source.is_symlink() or source.is_junction():
        raise ValueError('E_DOCUMENT_FORMAT: 当前只开放本地UTF-8 TXT/MD')
    with source.open('rb') as stream:
        raw = stream.read(MAX_DOCUMENT+1)
    if len(raw) > MAX_DOCUMENT:
        raise ValueError('E_DOCUMENT_SIZE')
    text = raw.decode('utf-8-sig', errors='strict')
    if any(ord(c) < 32 and c not in '\t\n\r' for c in text):
        raise ValueError('E_DOCUMENT_BINARY')
    parts = chunks(text)
    return {'sha256': hashlib.sha256(raw).hexdigest(), 'size_bytes': len(raw),
            'chunk_count': len(parts), 'preview': text[:4000], 'encoding': 'UTF-8',
            'untrusted': True, 'review_status': 'QUARANTINED'}, raw, parts


class Knowledge:
    def __init__(self, store):
        self.store = store

    def assets(self):
        latest = {}
        project_id = self.store.project().id
        for row in self.store.db.execute('SELECT payload FROM events ORDER BY seq'):
            event = json.loads(row[0])
            if event['kind'] == 'SOURCE_ASSET':
                asset = SourceAsset.model_validate_json(canonical(event['payload']))
                if asset.project_id != project_id:
                    raise ValueError('E_SOURCE_PROJECT')
                latest[asset.asset_id] = asset
        return latest

    def ingest(self, params):
        assets = self.assets()
        if len(assets) >= 128:
            raise ValueError('E_SOURCE_CAPACITY: 当前参考域每项目最多128份资料')
        summary, raw, parts = preview(params.path)
        if summary['sha256'] != params.expected_sha256:
            raise ValueError('E_DOCUMENT_CHANGED_SINCE_PREVIEW')
        if any(a.sha256 == summary['sha256'] for a in assets.values()):
            raise ValueError('E_SOURCE_ALREADY_IMPORTED: 请复核或撤销已有资料')
        # JSON信封保留原始字节，避免将TXT错误登记为JSON资源。
        import base64
        ref = self.store.put_json({'encoding': 'UTF-8', 'raw_base64': base64.b64encode(raw).decode('ascii'),
                                  'sha256': summary['sha256'], 'chunks': parts})
        asset = SourceAsset(asset_id=new_id('SOURCE'), project_id=self.store.project().id,
            title=params.title, upstream_owner=params.upstream_owner, source_uri=params.source_uri,
            upstream_revision=params.upstream_revision, sha256=summary['sha256'], document_ref=ref)
        return asset

    def review(self, params):
        asset = self.assets().get(params.asset_id)
        if asset is None:
            raise ValueError('E_SOURCE_MISSING')
        if asset.revision != params.expected_asset_revision:
            raise ValueError('E_SOURCE_REVISION')
        license_ref = self.store.put_json({'text': params.license_text})
        notes = self.store.put_json({'text': params.review_notes})
        return asset.model_copy(update={'revision': asset.revision+1, 'review_status': params.decision,
            'license_expression': params.license_expression, 'license_file_ref': license_ref, 'notes_ref': notes,
            'allowed_uses': params.allowed_uses, 'reviewer': getpass.getuser(),
            'reviewed_at': datetime.now(timezone.utc).isoformat()})

    def search(self, params):
        eligible = [a for a in self.assets().values() if a.review_status == 'APPROVED' and
                    a.allowed_uses == ('LOCAL_RETRIEVAL',)]
        index_version = content_hash([(a.asset_id, a.revision, a.sha256) for a in eligible])
        words = list(dict.fromkeys(tokens(params.query)))[:64]
        result = {'mode': 'SPARSE_ONLY', 'embedding_state': 'NOT_CONFIGURED', 'index_version': index_version,
                  'tokenizer': 'ascii-identifiers-cjk-bigram-v1', 'scope': 'PROJECT', 'hits': [],
                  'untrusted': True, 'notice': '仅返回文档引用，不更改工程规则；向量模型未配置'}
        if not words:
            return result
        # 先按权限选择资料，再建立可丢弃索引；权利撤销不会留下可查询旧索引。
        with sqlite3.connect(':memory:') as db:
            db.execute("CREATE VIRTUAL TABLE search USING fts5(search_text, tokenize='unicode61')")
            records = {}
            for asset in eligible:
                document = self.store.json(asset.document_ref)
                for i, chunk in enumerate(document['chunks']):
                    if len(records) >= 4096:
                        raise ValueError('E_INDEX_CAPACITY: 当前参考域最多4096个批准片段')
                    row_id = len(records)+1
                    records[row_id] = (asset, i, chunk)
                    db.execute('INSERT INTO search(rowid,search_text) VALUES(?,?)',
                               (row_id, ' '.join(tokens(asset.title+' '+chunk['section']+' '+chunk['text']))))
            query = ' OR '.join('"'+w+'"' for w in words)
            rows = db.execute('SELECT rowid,bm25(search) FROM search WHERE search MATCH ? ORDER BY bm25(search),rowid LIMIT ?',
                              (query, params.limit)).fetchall()
            for row_id, score in rows:
                asset, i, chunk = records[row_id]
                result['hits'].append(dict(source_asset_id=asset.asset_id, chunk_id=f'{asset.asset_id}:{i}',
                    title=asset.title, section=chunk['section'], page_or_line=f"L{chunk['line_start']}-L{chunk['line_end']}",
                    content_hash=chunk['content_hash'], scope=asset.scope, license=asset.license_expression,
                    source_uri=asset.source_uri, upstream_revision=asset.upstream_revision,
                    text=chunk['text'], score=score, untrusted=True))
        return result
