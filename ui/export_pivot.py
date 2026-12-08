"""Write compact Excel PivotTables into the workbook produced by XlsxWriter."""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl.xml import functions as ET
from xlsxwriter.utility import xl_range

_SHEET_NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
_REL_NS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
_PACKAGE_NS = 'http://schemas.openxmlformats.org/package/2006/relationships'
_CONTENT_NS = 'http://schemas.openxmlformats.org/package/2006/content-types'
_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.'


@dataclass(frozen=True)
class PivotValue:
    """A sum or a calculation over the sums in an Excel PivotTable cell."""

    caption: str
    source: str
    number_format: str = '#,##0.00#'
    divisor: str | None = None
    multiplier: int = 1
    unavailable_when: str | None = None
    infinity_when_zero: bool = False

    @property
    def field(self) -> str:
        return f'{self.caption} calculation' if self.formula else self.source

    @property
    def formula(self) -> str | None:
        result = f"'{self.source}'"
        if self.divisor:
            result = f"{self.multiplier}*{result}/'{self.divisor}'"
            if self.infinity_when_zero:
                result = f"IF('{self.divisor}'=0,-1,{result})"
        if self.unavailable_when:
            result = f"IF('{self.unavailable_when}'>0,0/0,{result})"
        if self.infinity_when_zero:
            result = f"IF('{self.source}'=0,0/0,{result})"
        return result if self.divisor or self.unavailable_when else None

    def display(self, totals: dict[str, float]) -> float | str:
        if self.unavailable_when and totals.get(self.unavailable_when, 0) > 0:
            return '—'
        amount = totals.get(self.source, 0)
        if not self.divisor:
            return amount if self.source in totals else '—'
        divisor = totals.get(self.divisor, 0)
        if self.infinity_when_zero:
            return (amount * self.multiplier / divisor if divisor else -1) if amount else '—'
        return amount * self.multiplier / divisor if divisor else '—'


@dataclass(eq=False)
class PivotSource:
    name: str
    dimensions: tuple[str, ...]
    rows: list[dict[str, str | float | None]]
    values: list[PivotValue]

    @property
    def headers(self) -> tuple[str, ...]:
        return tuple(self.rows[0])

    @property
    def fields(self) -> tuple[str, ...]:
        return (*self.headers, *(v.field for v in self.values if v.formula))


@dataclass
class _Layout:
    sheet_number: int
    name: str
    source: PivotSource
    hierarchy: tuple[str, ...]
    selected: dict[str, str]
    header_row: int
    labels: list[str]


class PivotWorkbook:
    """Render the initial view, then attach the native pivot parts after XlsxWriter closes."""

    def __init__(self, book, formats):
        self.book = book
        self.formats = formats
        self.number_formats = {}
        self.layouts: list[_Layout] = []

    def add_sheet(self, name, source, hierarchy, selected, *, heading, sort_by):
        sheet = self.book.add_worksheet(name)
        sheet.set_column(0, 0, 32)
        sheet.write_string(0, 0, heading, self.formats['section'])
        if not source.rows:
            sheet.write_string(1, 0, 'No saved data matches the exported scope.')
            return

        for i, (field, selection) in enumerate(selected.items(), start=2):
            sheet.write_string(i, 0, field, self.formats['meta_key'])
            sheet.write_string(i, 1, selection, self.formats['meta_val'])

        totals: dict[str, float] = {}
        groups: dict[str, dict[str, float]] = {}
        numeric_fields = tuple(field for field in source.headers if field not in source.dimensions)
        for record in source.rows:
            if any(record[field] != selection for field, selection in selected.items()):
                continue
            group = groups.setdefault(record[hierarchy[0]], {})
            for field in numeric_fields:
                amount = record[field]
                if amount is not None:
                    group[field] = group.get(field, 0) + amount
                    totals[field] = totals.get(field, 0) + amount
        labels = sorted(groups, key=lambda label: (-groups[label].get(sort_by, 0), label))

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

    def write_sources(self) -> None:
        for source in dict.fromkeys(layout.source for layout in self.layouts):
            sheet = self.book.add_worksheet(source.name)
            sheet.hide()
            for col, field in enumerate(source.headers):
                sheet.write_string(0, col, field)
            n_dimensions = len(source.dimensions)
            for row, record in enumerate(source.rows, start=1):
                cells = tuple(record.values())
                for col, label in enumerate(cells[:n_dimensions]):
                    sheet.write_string(row, col, label)
                sheet.write_row(row, n_dimensions, cells[n_dimensions:])

    def attach(self, stream: io.BytesIO) -> bytes:
        if not self.layouts:
            return stream.getvalue()
        result = io.BytesIO()
        with ZipFile(stream) as original, ZipFile(result, 'w', ZIP_DEFLATED) as output:
            content_types = ET.fromstring(original.read('[Content_Types].xml'))
            workbook = ET.fromstring(original.read('xl/workbook.xml'))
            relations = ET.fromstring(original.read('xl/_rels/workbook.xml.rels'))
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
                '[Content_Types].xml': content_types,
                'xl/workbook.xml': workbook,
                'xl/_rels/workbook.xml.rels': relations,
            }
            for member in original.infolist():
                node = updated.get(member.filename)
                output.writestr(member.filename, ET.tostring(node) if node is not None else original.read(member))
        return result.getvalue()


def _relationship(root, rel_id, kind, target):
    ET.SubElement(root, f'{{{_PACKAGE_NS}}}Relationship', Id=rel_id, Type=f'{_REL_NS}/{kind}', Target=target)


def _write_relationship(output, part, kind, target):
    root = ET.Element(f'{{{_PACKAGE_NS}}}Relationships')
    _relationship(root, 'rId1', kind, target)
    path = PurePosixPath(part)
    output.writestr(str(path.parent / '_rels' / (path.name + '.rels')), ET.tostring(root))


def _write_part(output, content_types, path, kind, root):
    ET.SubElement(content_types, f'{{{_CONTENT_NS}}}Override', PartName='/' + path, ContentType=f'{_MIME}{kind}+xml')
    output.writestr(path, ET.tostring(root))


def _write_cache(output, content_types, cache_id, source):
    fields = source.fields
    headers = source.headers
    shared = {field: {} for field in source.dimensions}
    records = ET.Element('pivotCacheRecords', xmlns=_SHEET_NS, count=str(len(source.rows)))
    for row in source.rows:
        record = ET.SubElement(records, 'r')
        for field in headers:
            value = row[field]
            if field in shared:
                ids = shared[field]
                ET.SubElement(record, 'x', v=str(ids.setdefault(value, len(ids))))
            elif value is None:
                ET.SubElement(record, 'm')
            else:
                ET.SubElement(record, 'n', v=str(value))

    cache = ET.Element('pivotCacheDefinition', {
        'xmlns': _SHEET_NS, f'{{{_REL_NS}}}id': 'rId1',
        'recordCount': str(len(source.rows)), 'createdVersion': '6',
        'refreshedVersion': '6', 'minRefreshableVersion': '3',
    })
    worksheet = ET.SubElement(cache, 'cacheSource', type='worksheet')
    ref = xl_range(0, 0, len(source.rows), len(headers) - 1)
    ET.SubElement(worksheet, 'worksheetSource', sheet=source.name, ref=ref)
    cache_fields = ET.SubElement(cache, 'cacheFields', count=str(len(fields)))
    for field in headers:
        entry = ET.SubElement(cache_fields, 'cacheField', name=field, numFmtId='0')
        if field in shared:
            items = ET.SubElement(entry, 'sharedItems', count=str(len(shared[field])))
            for value in shared[field]:
                ET.SubElement(items, 's', v=value)
        else:
            contains_blank = any(row[field] is None for row in source.rows)
            contains_number = any(row[field] is not None for row in source.rows)
            ET.SubElement(entry, 'sharedItems', containsSemiMixedTypes='1' if contains_blank else '0', containsString='0',
                          containsNumber='1' if contains_number else '0', containsBlank='1' if contains_blank else '0')
    for value in source.values:
        if value.formula:
            ET.SubElement(cache_fields, 'cacheField', name=value.field, databaseField='0', formula=value.formula)

    path = f'xl/pivotCache/pivotCacheDefinition{cache_id}.xml'
    records_name = f'pivotCacheRecords{cache_id}.xml'
    _write_part(output, content_types, f'xl/pivotCache/{records_name}', 'pivotCacheRecords', records)
    _write_part(output, content_types, path, 'pivotCacheDefinition', cache)
    _write_relationship(output, path, 'pivotCacheRecords', records_name)
    return shared


def _write_table(output, content_types, layout, cache_id, shared, number_formats):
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
        ET.SubElement(pages, 'pageField', fld=str(indices[field]), hier='-1', item=str(shared[field][selected]))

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
