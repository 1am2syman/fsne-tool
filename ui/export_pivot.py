"""Write compact standalone Excel PivotTables into the workbook produced by XlsxWriter."""

from __future__ import annotations

import io
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl.xml import functions as ET
from xlsxwriter.utility import xl_range

_SHEET_NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
_REL_NS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
_PACKAGE_NS = 'http://schemas.openxmlformats.org/package/2006/relationships'
_CONTENT_NS = 'http://schemas.openxmlformats.org/package/2006/content-types'
_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.'
_ATTR_ESCAPE = {'"': '&quot;'}


def _xml_attr(text: str) -> str:
    return escape(text, _ATTR_ESCAPE)


def _num_str(value: float) -> str:
    if value == 0:
        return '0'
    if isinstance(value, int):
        return str(value)
    if value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    return repr(value)


@dataclass(frozen=True)
class PivotValue:
    """A sum or a calculation over the sums in an Excel PivotTable cell."""

    caption: str
    source: str
    number_format: str = '#,##0.00#'
    divisor: str | None = None
    multiplier: int = 1
    infinity_when_zero: bool = False
    sum_fields: tuple[str, ...] = ()

    @property
    def field(self) -> str:
        return f'{self.caption} calculation' if self.formula else self.source

    @property
    def formula(self) -> str | None:
        if self.sum_fields:
            return '+'.join(f"'{name}'" for name in self.sum_fields)
        if not self.divisor:
            return None
        numerator = f"{self.multiplier}*'{self.source}'" if self.multiplier != 1 else f"'{self.source}'"
        result = f"{numerator}/'{self.divisor}'"
        if self.infinity_when_zero:
            return f"IF('{self.source}'=0,0/0,IF('{self.divisor}'=0,-1,{result}))"
        return result

    def display(self, totals: dict[str, float]) -> float | str:
        if self.sum_fields:
            present = [totals[name] for name in self.sum_fields if name in totals]
            return sum(present) if present else '—'
        amount = totals.get(self.source, 0)
        if not self.divisor:
            return amount if self.source in totals else '—'
        divisor = totals.get(self.divisor, 0)
        if self.infinity_when_zero:
            return (amount * self.multiplier / divisor if divisor else -1) if amount else '—'
        return amount * self.multiplier / divisor if divisor else '—'


@dataclass(eq=False)
class PivotSource:
    """Tabular pivot source stored as compact column headers + positional row tuples."""

    name: str
    dimensions: tuple[str, ...]
    headers: tuple[str, ...]
    rows: list[tuple[str | float | int | None, ...]]
    values: list[PivotValue]

    @property
    def fields(self) -> tuple[str, ...]:
        return (*self.headers, *(v.field for v in self.values if v.formula))


@dataclass
class _Layout:
    sheet_number: int
    name: str
    source: PivotSource
    hierarchy: tuple[str, ...]
    selected: dict[str, str | None]
    header_row: int
    labels: list[str]


class PivotWorkbook:
    """Render the initial view, then attach standalone pivot parts after XlsxWriter closes."""

    def __init__(self, book, formats):
        self.book = book
        self.formats = formats
        self.number_formats = {}
        self.layouts: list[_Layout] = []

    def add_sheet(
        self,
        name: str,
        source: PivotSource,
        hierarchy: tuple[str, ...],
        selected: dict[str, str | None],
        *,
        heading: str,
        sort_by: str | Sequence[str],
        empty_note: str = 'No saved data matches the exported scope.',
    ) -> None:
        sheet = self.book.add_worksheet(name)
        sheet.set_column(0, 0, 32)
        sheet.write_string(0, 0, heading, self.formats['section'])
        if not source.rows:
            sheet.write_string(1, 0, empty_note)
            return

        for i, (field, selection) in enumerate(selected.items(), start=2):
            sheet.write_string(i, 0, field, self.formats['meta_key'])
            sheet.write_string(i, 1, '(All)' if selection is None else selection, self.formats['meta_val'])

        col_idx = {field: i for i, field in enumerate(source.headers)}
        filter_checks = tuple((col_idx[field], selection) for field, selection in selected.items() if selection is not None)
        top_idx = col_idx[hierarchy[0]]
        n_dims = len(source.dimensions)
        numeric_cols = tuple((i, source.headers[i]) for i in range(n_dims, len(source.headers)))

        totals: dict[str, float] = {}
        groups: dict[str, dict[str, float]] = {}
        for record in source.rows:
            matched = True
            for fi, expected in filter_checks:
                if record[fi] != expected:
                    matched = False
                    break
            if not matched:
                continue
            top_val = str(record[top_idx])
            group = groups.get(top_val)
            if group is None:
                group = {}
                groups[top_val] = group
            for ci, field in numeric_cols:
                amount = record[ci]
                if amount is not None:
                    group[field] = group.get(field, 0.0) + amount  # type: ignore[operator]
                    totals[field] = totals.get(field, 0.0) + amount  # type: ignore[operator]

        sort_fields = (sort_by,) if isinstance(sort_by, str) else tuple(sort_by)
        labels = sorted(groups, key=lambda label: (-sum(groups[label].get(f, 0.0) for f in sort_fields), label))

        header_row = len(selected) + 3
        sheet.freeze_panes(header_row + 1, 1)
        sheet.set_row(header_row, 24)
        sheet.write_string(header_row, 0, ' / '.join(hierarchy), self.formats['header'])
        for col, value in enumerate(source.values, start=1):
            if value.number_format not in self.number_formats:
                self.number_formats[value.number_format] = self.book.add_format({'num_format': value.number_format})
            sheet.set_column(col, col, max(14, len(value.caption) + 3), self.number_formats[value.number_format])
            sheet.write_string(header_row, col, value.caption, self.formats['header'])

        for row, (label, sums) in enumerate(
            [*((label, groups[label]) for label in labels), ('Grand Total', totals)], start=header_row + 1,
        ):
            is_total = row == header_row + len(labels) + 1
            sheet.write_string(row, 0, label, self.formats['header'] if is_total else None)
            for col, value in enumerate(source.values, start=1):
                result = value.display(sums)
                if isinstance(result, str):
                    sheet.write_string(row, col, result)
                else:
                    sheet.write_number(row, col, result, self.number_formats[value.number_format])
        self.layouts.append(_Layout(sheet.index + 1, name, source, hierarchy, selected, header_row, labels))

    def attach(
        self,
        stream: io.BytesIO,
        *,
        patches: dict[str, Callable[[bytes], bytes]] | None = None,
        compresslevel: int = 6,
    ) -> bytes:
        if not self.layouts and not patches:
            return stream.getvalue()
        result = io.BytesIO()
        patch_map = patches or {}
        with ZipFile(stream) as original, ZipFile(result, 'w', ZIP_DEFLATED, compresslevel=compresslevel) as output:
            content_types = ET.fromstring(original.read('[Content_Types].xml'))
            workbook = ET.fromstring(original.read('xl/workbook.xml'))
            relations = ET.fromstring(original.read('xl/_rels/workbook.xml.rels'))
            if self.layouts:
                caches = ET.SubElement(workbook, f'{{{_SHEET_NS}}}pivotCaches')
                sources = {}
                for layout in self.layouts:
                    source = layout.source
                    if source not in sources:
                        cache_id = len(sources) + 1
                        shared = _write_cache(output, content_types, cache_id, source)
                        sources[source] = (cache_id, shared)
                        rel_id = f'rId{len(relations) + 1}'
                        _relationship(relations, rel_id, 'pivotCacheDefinition', f'pivotCache/pivotCacheDefinition{cache_id}.xml')
                        ET.SubElement(caches, f'{{{_SHEET_NS}}}pivotCache', {
                            'cacheId': str(cache_id), f'{{{_REL_NS}}}id': rel_id,
                        })
                    cache_id, shared = sources[source]
                    _write_table(output, content_types, layout, cache_id, shared, self.number_formats)

            updated = {
                '[Content_Types].xml': ET.tostring(content_types),
                'xl/workbook.xml': ET.tostring(workbook),
                'xl/_rels/workbook.xml.rels': ET.tostring(relations),
            }
            for member in original.infolist():
                name = member.filename
                if name in updated:
                    output.writestr(name, updated[name])
                elif name in patch_map:
                    output.writestr(name, patch_map[name](original.read(name)))
                else:
                    output.writestr(name, original.read(name))
        return result.getvalue()


def _relationship(root, rel_id, kind, target):
    ET.SubElement(root, f'{{{_PACKAGE_NS}}}Relationship', Id=rel_id, Type=f'{_REL_NS}/{kind}', Target=target)


def _write_relationship(output, part, kind, target):
    root = ET.Element(f'{{{_PACKAGE_NS}}}Relationships')
    _relationship(root, 'rId1', kind, target)
    path = PurePosixPath(part)
    output.writestr(str(path.parent / '_rels' / (path.name + '.rels')), ET.tostring(root))


def _write_part_bytes(output, content_types, path, kind, raw: bytes):
    ET.SubElement(content_types, f'{{{_CONTENT_NS}}}Override', PartName='/' + path, ContentType=f'{_MIME}{kind}+xml')
    output.writestr(path, raw)


def _write_part(output, content_types, path, kind, root):
    _write_part_bytes(output, content_types, path, kind, ET.tostring(root))


def _write_cache(output, content_types, cache_id: int, source: PivotSource) -> dict[str, dict[str, int]]:
    headers = source.headers
    n_dims = len(source.dimensions)
    n_cols = len(headers)
    shared_maps: list[dict[str, int]] = [{} for _ in range(n_dims)]
    has_blank = [False] * n_cols
    has_number = [False] * n_cols

    parts = [f'<pivotCacheRecords xmlns="{_SHEET_NS}" count="{len(source.rows)}">']
    append = parts.append
    num_str = _num_str
    for row in source.rows:
        cells = ['<r>']
        c_append = cells.append
        for ci in range(n_dims):
            val = row[ci]
            sval = val if isinstance(val, str) else str(val)
            ids = shared_maps[ci]
            idx = ids.get(sval)
            if idx is None:
                idx = len(ids)
                ids[sval] = idx
            c_append(f'<x v="{idx}"/>')
        for ci in range(n_dims, n_cols):
            val = row[ci]
            if val is None:
                has_blank[ci] = True
                c_append('<m/>')
            else:
                has_number[ci] = True
                c_append(f'<n v="{num_str(val)}"/>')  # type: ignore[arg-type]
        c_append('</r>')
        append(''.join(cells))
    append('</pivotCacheRecords>')
    records_bytes = ''.join(parts).encode('utf-8')

    shared = {field: shared_maps[i] for i, field in enumerate(source.dimensions)}
    fields = source.fields
    ref = xl_range(0, 0, len(source.rows), n_cols - 1)
    def_parts = [
        (
            f'<pivotCacheDefinition xmlns="{_SHEET_NS}" xmlns:r="{_REL_NS}" r:id="rId1" '
            f'saveData="1" recordCount="{len(source.rows)}" createdVersion="6" '
            f'refreshedVersion="6" minRefreshableVersion="3">'
            f'<cacheSource type="worksheet"><worksheetSource sheet="{_xml_attr(source.name)}" ref="{ref}"/></cacheSource>'
            f'<cacheFields count="{len(fields)}">'
        ),
    ]
    d_append = def_parts.append
    for ci, field in enumerate(headers):
        fname = _xml_attr(field)
        if ci < n_dims:
            ids = shared_maps[ci]
            items = ''.join(f'<s v="{_xml_attr(v)}"/>' for v in ids)
            d_append(f'<cacheField name="{fname}" numFmtId="0"><sharedItems count="{len(ids)}">{items}</sharedItems></cacheField>')
        else:
            b = '1' if has_blank[ci] else '0'
            n = '1' if has_number[ci] else '0'
            d_append(
                f'<cacheField name="{fname}" numFmtId="0">'
                f'<sharedItems containsSemiMixedTypes="{b}" containsString="0" containsNumber="{n}" containsBlank="{b}"/>'
                f'</cacheField>',
            )
    for value in source.values:
        if value.formula:
            d_append(
                f'<cacheField name="{_xml_attr(value.field)}" databaseField="0" formula="{_xml_attr(value.formula)}"/>',
            )
    d_append('</cacheFields></pivotCacheDefinition>')
    cache_bytes = ''.join(def_parts).encode('utf-8')

    path = f'xl/pivotCache/pivotCacheDefinition{cache_id}.xml'
    records_name = f'pivotCacheRecords{cache_id}.xml'
    _write_part_bytes(output, content_types, f'xl/pivotCache/{records_name}', 'pivotCacheRecords', records_bytes)
    _write_part_bytes(output, content_types, path, 'pivotCacheDefinition', cache_bytes)
    _write_relationship(output, path, 'pivotCacheRecords', records_name)
    return shared


def _write_table(output, content_types, layout: _Layout, cache_id: int, shared, number_formats):
    values = layout.source.values
    fields = layout.source.fields
    row_fields = layout.hierarchy
    page_fields = layout.selected
    indices = {field: i for i, field in enumerate(fields)}
    value_fields = {v.field for v in values}
    top = row_fields[0]
    # Row items index the display order of pivot-field items; pivot-field items index the cache.
    top_items = list(dict.fromkeys([*layout.labels, *shared[top]]))
    pivot = ET.Element('pivotTableDefinition', {
        'xmlns': _SHEET_NS, 'name': layout.name.replace('-', '_'), 'cacheId': str(cache_id),
        'dataCaption': 'Values', 'compact': '1', 'outline': '1', 'showDrill': '1',
        'compactData': '1', 'outlineData': '1', 'rowHeaderCaption': ' / '.join(row_fields),
        'updatedVersion': '6', 'createdVersion': '6', 'minRefreshableVersion': '3',
        'useAutoFormatting': '1', 'showError': '1', 'errorCaption': '—', 'missingCaption': '—',
        'pageOverThenDown': '0', 'multipleFieldFilters': '0',
    })
    ref = xl_range(layout.header_row, 0, layout.header_row + len(layout.labels) + 1, len(values))
    ET.SubElement(pivot, 'location', ref=ref, firstHeaderRow='1', firstDataRow='1', firstDataCol='1',
                  rowPageCount=str(len(page_fields)), colPageCount='1')
    pivot_fields = ET.SubElement(pivot, 'pivotFields', count=str(len(fields)))
    for field in fields:
        if field in row_fields or field in page_fields:
            is_row = field in row_fields
            entry = ET.SubElement(pivot_fields, 'pivotField', axis='axisRow' if is_row else 'axisPage', showAll='0')
            item_values = top_items if field == top else shared[field]
            items = ET.SubElement(entry, 'items', count=str(len(item_values) + 1))
            for item in item_values:
                entry_attrs = {'x': str(shared[field][item])}
                if is_row and field != row_fields[-1]:
                    entry_attrs['sd'] = '0'
                ET.SubElement(items, 'item', entry_attrs)
            ET.SubElement(items, 'item', t='default')
        else:
            entry = ET.SubElement(pivot_fields, 'pivotField', showAll='0')
            if field in value_fields:
                entry.set('dataField', '1')

    axes = ET.SubElement(pivot, 'rowFields', count=str(len(row_fields)))
    for field in row_fields:
        ET.SubElement(axes, 'field', x=str(indices[field]))
    items = ET.SubElement(pivot, 'rowItems', count=str(len(layout.labels) + 1))
    for i, _ in enumerate(layout.labels):
        ET.SubElement(ET.SubElement(items, 'i'), 'x', v=str(i))
    ET.SubElement(ET.SubElement(items, 'i', t='grand'), 'x')
    ET.SubElement(ET.SubElement(pivot, 'colFields', count='1'), 'field', x='-2')
    items = ET.SubElement(pivot, 'colItems', count=str(len(values)))
    for i, _ in enumerate(values):
        ET.SubElement(ET.SubElement(items, 'i', i=str(i)), 'x', v=str(i))
    pages = ET.SubElement(pivot, 'pageFields', count=str(len(page_fields)))
    for field, selected in page_fields.items():
        attrs = {'fld': str(indices[field]), 'hier': '-1'}
        if selected is not None:
            attrs['item'] = str(shared[field][selected])
        ET.SubElement(pages, 'pageField', attrs)

    data = ET.SubElement(pivot, 'dataFields', count=str(len(values)))
    for value in values:
        fmt = number_formats[value.number_format].num_format_index
        ET.SubElement(data, 'dataField', fld=str(indices[value.field]), name=value.caption,
                      subtotal='sum', baseField='0', baseItem='0', numFmtId=str(fmt))
    ET.SubElement(pivot, 'pivotTableStyleInfo', name='PivotStyleLight16', showRowHeaders='1', showColHeaders='1')

    number = layout.sheet_number
    path = f'xl/pivotTables/pivotTable{number}.xml'
    _write_part(output, content_types, path, 'pivotTable', pivot)
    _write_relationship(output, path, 'pivotCacheDefinition', f'../pivotCache/pivotCacheDefinition{cache_id}.xml')
    _write_relationship(output, f'xl/worksheets/sheet{number}.xml', 'pivotTable', f'../pivotTables/pivotTable{number}.xml')
