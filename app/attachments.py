"""Original file bytes and provider upload identities; no text extraction."""
import hashlib
import mimetypes

MAX_FILE_BYTES = 49_000_000
MAX_SESSION_BYTES = 49_000_000


def validate_filename(name):
    if not name or len(name) > 200 or name in ('.', '..') or any(c in name for c in '/\\') or any(ord(c) < 32 for c in name):
        raise ValueError('Use a filename without directory paths or control characters.')
    return name


def descriptor(row):
    return {'name': row['name'], 'attachment_id': row['id'], 'sha256': row['sha256'],
            'size': row['size'], 'mime_type': row['mime_type'],
            'content': '[Original file attached directly to the model; no local text extraction.]'}


def save_file(store, name, data):
    validate_filename(name)
    if not data:
        raise ValueError('The file is empty.')
    if len(data) > MAX_FILE_BYTES:
        raise ValueError('Files must be smaller than 49 MB.')
    sha = hashlib.sha256(data).hexdigest()
    ident = hashlib.sha256(name.encode() + b'\0' + data).hexdigest()
    mime = mimetypes.guess_type(name)[0] or 'application/octet-stream'
    with store.db:
        store.db.execute('INSERT OR IGNORE INTO attachments VALUES (?,?,?,?,?,?,?)',
                         (ident, name, sha, len(data), mime, data, 'local'))
    return descriptor(get_file(store, ident))


def get_file(store, ident):
    row = store.db.execute('SELECT * FROM attachments WHERE id=?', (ident,)).fetchone()
    if row is None:
        raise ValueError('An attached file is unavailable. Add it again before creating the session.')
    return dict(row)


def resolve_sources(store, documents):
    result = []
    total = 0
    for doc in documents:
        if doc.attachment_id:
            source = descriptor(get_file(store, doc.attachment_id))
            if doc.name != source['name']:
                raise ValueError('Attached filename does not match the stored original.')
            total += source['size']
            result.append(source)
        else:
            result.append({'name': doc.name, 'content': doc.content})
            total += len(doc.content.encode())
    if total > MAX_SESSION_BYTES:
        raise ValueError('The combined source files must be smaller than 49 MB.')
    return result
