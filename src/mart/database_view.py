"""Inspect an existing mart without writing workspace files."""

import json
from contextlib import closing, contextmanager
from pathlib import Path

from .engine import MartEngine, _ident
from .model import model_from_dict, validate_column_roles
from .storage import WorkspaceBusyError, WorkspaceStore


PAGE_SIZE = 50


def saved_workspaces(registry):
    root = Path(registry).resolve()
    if not root.exists():
        return []
    found = []
    for path in root.iterdir():
        try:
            if not path.is_dir() or path.resolve() != path:
                continue
            store = WorkspaceStore(path)
            if (store.database.is_file() and store.database.resolve() == store.database
                    and store.marker.resolve() == store.marker):
                store.validate()
                found.append(path)
        except (OSError, ValueError, AttributeError):
            continue
    return sorted(found, key=lambda path: path.name.casefold())


def _literal(value):
    return "'" + value.replace("'", "''") + "'"


def _json_text(expression, column):
    pointer = '/' + column.replace('~', '~0').replace('/', '~1')
    return 'json_extract_string(' + expression + ', ' + _literal(pointer) + ')'


class DatabaseView:
    def __init__(self, path):
        self.engine = MartEngine(WorkspaceStore(path))

    @contextmanager
    def _read(self):
        import duckdb
        with self.engine.workspace.lock(read_only=True):
            try:
                connection = self.engine._connect()
            except (duckdb.IOException, duckdb.ConnectionException) as error:
                detail = str(error).casefold()
                if any(message in detail for message in ('could not set lock', 'being used by another process', 'different configuration')):
                    raise WorkspaceBusyError('Database is in use') from error
                raise
            with closing(connection) as db:
                # Keep metadata, totals and rows in one read snapshot per request.
                db.execute('BEGIN TRANSACTION')
                yield db

    @staticmethod
    def _model(db):
        row = db.execute("SELECT value FROM mart_meta WHERE key='model'").fetchone()
        if row is None:
            raise ValueError('This workspace has no loaded data.')
        model = model_from_dict(json.loads(row[0]))
        validate_column_roles(model)
        return model

    @staticmethod
    def _stamp(db):
        meta = dict(db.execute("SELECT key,value FROM mart_meta WHERE key IN ('workspace_id','revision')").fetchall())
        return meta['workspace_id'], int(meta['revision'])

    def stamp(self):
        with self._read() as db:
            return self._stamp(db)

    def overview(self):
        with self._read() as db:
            catalog = self.engine._catalog(db)
            model = self._model(db)
            stamp = self._stamp(db)
            user_fields = {d.name: self._user_fields(db, d.name) for d in model.dimensions}
            history = db.execute('SELECT revision,scope,row_count FROM mart_history ORDER BY revision DESC LIMIT 50').fetchall()
            fact_count = db.execute('SELECT count(*) FROM ' + _ident('fact_' + model.fact_table)).fetchone()[0]
        tables = ['fact_' + model.fact_table, *('dim_' + dim.name for dim in model.dimensions)]
        return {
            'model': model, 'tables': tables, 'stamp': stamp, 'scopes': catalog['scopes'], 'fact_count': fact_count,
            'columns': [item for item in catalog['columns'] if item[0] in tables],
            'keys': [item for item in catalog['constraints'] if item[0] in tables],
            'user_fields': user_fields,
            'history': [(revision, json.loads(scope), count) for revision, scope, count in history],
        }

    @staticmethod
    def _fact_columns(model, field_search, show_all):
        keys = dict.fromkeys((model.period_column, *model.partition_columns, *model.row_key_columns))
        key_fields = [(name, _json_text('t.payload', name)) for name in keys]
        measures = model.measures
        if field_search:
            token = field_search.casefold()
            measures = tuple(m for m in measures if token in m.name.casefold() or token in m.column.casefold())
        elif not show_all:
            measures = measures[:6]
        used = {name.casefold() for name in keys}
        fields = key_fields + [(m.name if m.name.casefold() not in used else f'{m.name} ({m.column})',
                                't.' + _ident(m.name)) for m in measures]
        if show_all and not field_search:
            fields += [(name, 't.' + _ident(name)) for name in ('dim_' + d.name + '_sk' for d in model.dimensions)]
        return fields, [expression for _, expression in key_fields], bool(field_search and not measures)

    @staticmethod
    def _user_fields(db, dimension):
        exists = db.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='main' AND table_name='mart_user_fields'").fetchone()[0]
        if not exists:
            return []
        return [name for (name,) in db.execute('SELECT name FROM mart_user_fields WHERE dimension=? ORDER BY name', [dimension]).fetchall()]

    @staticmethod
    def _dimension_columns(db, dim):
        columns = ('sk', *dim.key_columns, *dim.attributes)
        fields = [(name, 't.' + _ident(name)) for name in columns]
        joins = []
        names = DatabaseView._user_fields(db, dim.name)
        if names:
            joins.append('LEFT JOIN mart_dimensions m ON m.dimension=' + _literal(dim.name) + ' AND m.sk=t.sk')
        for index, name in enumerate(names):
            alias = 'u' + str(index)
            joins.append('LEFT JOIN mart_user_values ' + alias + ' ON ' + alias + '.dimension=m.dimension AND '
                         + alias + '.natural_key=m.natural_key AND ' + alias + '.name=' + _literal(name))
            fields.append((managed_label(dim, name), alias + '.value'))
        return fields, ' '.join(joins)

    def page(self, table, *, period=None, search='', field_search='', show_all=False, offset=0):
        with self._read() as db:
            model = self._model(db)
            stamp = self._stamp(db)
            joins, terms, args = '', [], []
            no_measures = False
            unmapped_sql = '0'
            if table == 'fact_' + model.fact_table:
                fields, search_fields, no_measures = self._fact_columns(model, field_search, show_all)
                order = 't.scope, t.row_key'
                if period is not None:
                    terms.append(_json_text('t.scope', model.period_column) + ' = ?')
                    args.append(period)
            else:
                dimension = next((d for d in model.dimensions if 'dim_' + d.name == table), None)
                if dimension is None:
                    raise ValueError('Unknown mart table.')
                fields, joins = self._dimension_columns(db, dimension)
                managed = fields[1 + len(dimension.key_columns) + len(dimension.attributes):]
                if managed:
                    missing = ' OR '.join(f"({expr} IS NULL OR {expr} = '')" for _, expr in managed)
                    unmapped_sql = 'COUNT(*) FILTER (WHERE ' + missing + ')'
                search_fields = [expr for name, expr in fields if name != 'sk']
                order = 't.sk'
            if search and search_fields:
                terms.append('(' + ' OR '.join(f'contains(lower(CAST({expr} AS VARCHAR)), lower(?))' for expr in search_fields) + ')')
                args.extend([search] * len(search_fields))
            source = ' FROM ' + _ident(table) + ' t ' + joins
            where = ' WHERE ' + ' AND '.join(terms) if terms else ''
            count, unmapped = db.execute('SELECT COUNT(*), ' + unmapped_sql + source + where, args).fetchone()
            offset = min(max(offset, 0), ((count - 1) // PAGE_SIZE) * PAGE_SIZE) if count else 0
            rows = db.execute('SELECT ' + ', '.join(expr for _, expr in fields) + source + where
                              + ' ORDER BY ' + order + ' LIMIT ? OFFSET ?', [*args, PAGE_SIZE, offset]).fetchall()
            return {'columns': tuple(name for name, _ in fields), 'rows': rows, 'total': count, 'offset': offset,
                    'stamp': stamp, 'no_measures': no_measures, 'unmapped': unmapped}

    def verify(self, period):
        with self._read() as db:
            model = self._model(db)
            stamp = self._stamp(db)
            where = ' WHERE ' + _json_text('scope', model.period_column) + ' = ?' if period is not None else ''
            args = [period] if period is not None else []
            recorded = db.execute('SELECT scope,controls,contributors FROM mart_scopes' + where + ' ORDER BY scope', args).fetchall()
            groups = db.execute('SELECT scope,' + self.engine._fact_controls_sql(model) + ' FROM '
                                + _ident('fact_' + model.fact_table) + where + ' GROUP BY scope', args).fetchall()
        actual = {scope: self.engine._format_fact_controls(model, values) for scope, *values in groups}
        empty = self.engine._format_fact_controls(model, (0, *([None] * len(model.measures))))
        checked = []
        for scope, controls, names in recorded:
            expected, current = json.loads(controls), actual.pop(scope, empty)
            checked.append(({'scope': json.loads(scope), 'expected': expected, 'actual': current, 'matches': expected == current}, json.loads(names)))
        untracked = sum(values['rows'] for values in actual.values())
        return {'stamp': stamp, 'period': period, 'scopes': [item for item, _ in checked], 'files': checked,
                'matches': bool(checked) and untracked == 0 and all(item['matches'] for item, _ in checked),
                'untracked_rows': untracked}


def managed_label(dimension, name):
    fixed = {column.casefold() for column in ('sk', *dimension.key_columns, *dimension.attributes)}
    return f'{name} (Excel)' if name.casefold() in fixed else name
