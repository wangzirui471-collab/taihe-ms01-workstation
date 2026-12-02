"""SQLite store for manual pose annotations (multi-instance schema).

One row per (image, keypoint count, instance index). Saving a whole image
replaces its rows atomically. The old single-instance table is migrated in
place by adding instance=0, so existing projects keep working.
"""
import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS annotations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    image TEXT NOT NULL,
    kpt INTEGER NOT NULL,
    instance INTEGER NOT NULL DEFAULT 0,
    points TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    updated_at TEXT NOT NULL,
    UNIQUE(image, kpt, instance)
)
"""


def ensure_schema(connection):
    columns = [row[1] for row in connection.execute('PRAGMA table_info(annotations)')]
    if not columns:
        connection.execute(SCHEMA)
    elif 'instance' not in columns:
        connection.execute('ALTER TABLE annotations RENAME TO annotations_legacy')
        connection.execute(SCHEMA)
        connection.execute('INSERT INTO annotations(image,kpt,instance,points,source,updated_at) '
                           'SELECT image,kpt,0,points,source,updated_at FROM annotations_legacy')
        connection.execute('DROP TABLE annotations_legacy')
    connection.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_annotations_unique '
                       'ON annotations(image,kpt,instance)')
    connection.commit()


def connect(path):
    folder = Path(path).parent
    folder.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), timeout=10)
    connection.execute('PRAGMA journal_mode=WAL')
    connection.execute('PRAGMA busy_timeout=5000')
    ensure_schema(connection)
    return connection


def rows_to_json(rows):
    return [{'image': image, 'kpt': kpt, 'instance': instance,
             'points': json.loads(points), 'source': source, 'updated_at': updated}
            for image, kpt, instance, points, source, updated in rows]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=('init', 'save', 'replace-image', 'image', 'dump', 'stats', 'list'))
    parser.add_argument('database')
    parser.add_argument('image', nargs='?')
    parser.add_argument('kpt', nargs='?', type=int)
    parser.add_argument('instance', nargs='?', type=int)
    parser.add_argument('source', nargs='?')
    parser.add_argument('points_file', nargs='?')
    parser.add_argument('--out')
    parser.add_argument('--rows')
    args = parser.parse_args()
    try:
        connection = connect(args.database)
    except Exception as error:
        print(json.dumps({'ok': False, 'error': str(error)}, ensure_ascii=False))
        return 1
    try:
        if args.command == 'init':
            count = connection.execute('SELECT COUNT(*) FROM annotations').fetchone()[0]
            print(json.dumps({'ok': True, 'database': str(Path(args.database)), 'count': count},
                             ensure_ascii=False))
            return 0
        if args.command == 'save':
            if not args.image or args.kpt is None or not args.points_file:
                raise ValueError('save needs image, kpt and points_file')
            points = json.loads(Path(args.points_file).read_text(encoding='utf-8'))
            if not isinstance(points, list):
                raise ValueError('points must be a list')
            now = datetime.now().isoformat(timespec='seconds')
            connection.execute(
                'INSERT INTO annotations(image,kpt,instance,points,source,updated_at) VALUES(?,?,?,?,?,?) '
                'ON CONFLICT(image,kpt,instance) DO UPDATE SET points=excluded.points, '
                'source=excluded.source, updated_at=excluded.updated_at',
                (args.image, int(args.kpt), int(args.instance or 0), json.dumps(points, ensure_ascii=False),
                 args.source or 'manual', now))
            connection.commit()
            count = connection.execute('SELECT COUNT(*) FROM annotations').fetchone()[0]
            print(json.dumps({'ok': True, 'count': count, 'image': args.image,
                              'kpt': args.kpt, 'instance': int(args.instance or 0),
                              'updated_at': now}, ensure_ascii=False))
            return 0
        if args.command == 'replace-image':
            if not args.image or not (args.rows or args.points_file):
                raise ValueError('replace-image needs image and rows_file')
            rows = json.loads(Path(args.rows or args.points_file).read_text(encoding='utf-8'))
            if not isinstance(rows, list):
                raise ValueError('rows must be a list')
            now = datetime.now().isoformat(timespec='seconds')
            connection.execute('DELETE FROM annotations WHERE image=?', (args.image,))
            for row in rows:
                kpt = int(row.get('kpt', 0))
                instance = int(row.get('instance', 0))
                points = row.get('points')
                if kpt not in (21, 33) or not isinstance(points, list):
                    raise ValueError('Invalid annotation row')
                connection.execute(
                    'INSERT INTO annotations(image,kpt,instance,points,source,updated_at) VALUES(?,?,?,?,?,?)',
                    (args.image, kpt, instance, json.dumps(points, ensure_ascii=False),
                     row.get('source') or 'manual', now))
            connection.commit()
            count = connection.execute('SELECT COUNT(*) FROM annotations').fetchone()[0]
            print(json.dumps({'ok': True, 'count': count, 'image': args.image, 'rows': len(rows)},
                             ensure_ascii=False))
            return 0
        if args.command in ('image', 'dump'):
            if not args.out:
                raise ValueError(args.command + ' needs --out')
            if args.command == 'image':
                if not args.image:
                    raise ValueError('image needs a name')
                rows = connection.execute(
                    'SELECT image,kpt,instance,points,source,updated_at FROM annotations '
                    'WHERE image=? ORDER BY kpt DESC,instance', (args.image,)).fetchall()
            else:
                rows = connection.execute(
                    'SELECT image,kpt,instance,points,source,updated_at FROM annotations '
                    'ORDER BY image,kpt DESC,instance').fetchall()
            payload = rows_to_json(rows)
            Path(args.out).write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
            print(json.dumps({'ok': True, 'count': len(payload), 'out': args.out}, ensure_ascii=False))
            return 0
        if args.command == 'stats':
            rows = connection.execute(
                'SELECT kpt,COUNT(*) FROM annotations GROUP BY kpt ORDER BY kpt').fetchall()
            images = connection.execute('SELECT COUNT(DISTINCT image) FROM annotations').fetchone()[0]
            total = connection.execute('SELECT COUNT(*) FROM annotations').fetchone()[0]
            print(json.dumps({'ok': True, 'total': total, 'images': images,
                              'body': sum(count for kpt, count in rows if kpt == 33),
                              'hand': sum(count for kpt, count in rows if kpt == 21)},
                             ensure_ascii=False))
            return 0
        rows = connection.execute(
            'SELECT image,kpt,instance,source,updated_at FROM annotations ORDER BY image,kpt DESC,instance').fetchall()
        print(json.dumps({'ok': True, 'count': len(rows),
                          'rows': [{'image': image, 'kpt': kpt, 'instance': instance,
                                    'source': source, 'updated_at': updated}
                                   for image, kpt, instance, source, updated in rows]},
                         ensure_ascii=False))
        return 0
    except Exception as error:
        print(json.dumps({'ok': False, 'error': str(error)}, ensure_ascii=False))
        return 1
    finally:
        connection.close()


if __name__ == '__main__':
    raise SystemExit(main())
